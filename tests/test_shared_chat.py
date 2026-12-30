import os
import tempfile
import time
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from jarvis_hub import continuity, dashboard_sessions, hq_reminders, model_router


class SharedChatTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, JARVIS_HUB_HOME=tmp.name, JARVIS_HUB_REQUIRE_ENCRYPTED_STORAGE="0")
        env.start()
        self.addCleanup(env.stop)
        from jarvis_hub.dashboard_chat import stream_reply
        self.original = stream_reply
        model = patch("jarvis_hub.dashboard_chat.stream_reply", side_effect=self.capture)
        model.start()
        self.addCleanup(model.stop)
        self.restart()

    def restart(self, temporary=False):
        self.hub = dashboard_sessions.Sessions()
        self.sid = self.hub.create(temporary=temporary)["id"]

    def capture(self, messages, emit, stop):
        self.messages = messages
        emit("Understood.")
        return "test-local"

    def ask(self, text):
        self.hub.submit(self.sid, text, "chat")
        for _ in range(300):
            t = self.hub.get(self.sid)["turns"][-1]
            if t["state"] != "running":
                self.assertEqual(t["state"], "succeeded", t)
                return t["output"]
            time.sleep(.01)
        self.fail("chat timeout")

    def test_restart_and_clear(self):
        self.ask("Before consent")
        self.ask("continuity on")
        self.ask("Atlas uses green icons")
        self.restart()
        self.ask("What color did we choose for Atlas?")
        self.assertIn("green icons", str(self.messages))
        self.assertNotIn("Before consent", str(self.messages))
        self.ask("continuity clear")
        self.restart()
        self.ask("Atlas?")
        self.assertEqual(len(self.messages), 1)

    def test_temporary_and_credentials(self):
        self.ask("continuity on")
        self.ask("My password is sample-only")
        self.ask("Atlas uses blue")
        self.restart(True)
        self.ask("temporary detail")
        self.assertEqual(len(self.messages), 1)
        self.restart()
        self.ask("Atlas?")
        self.assertNotIn("password", str(self.messages))
        self.assertNotIn("temporary detail", str(self.messages))
        self.assertIn("uses blue", str(self.messages))

    def test_explicit_recall_reads_but_does_not_resave(self):
        self.ask("continuity on")
        self.ask("Atlas uses green icons")
        self.restart()
        with patch("jarvis_hub.memory.recall_for_chat", return_value=("private reference", ["a"])):
            self.hub.submit(self.sid, "Remember Atlas?", "chat", use_memory=True)
            for _ in range(300):
                if self.hub.get(self.sid)["turns"][-1]["state"] != "running":
                    break
                time.sleep(.01)
        self.assertIn("green icons", str(self.messages))
        self.assertIn("private reference", str(self.messages))
        self.assertEqual(len(continuity.read(None, "new")[0]), 1)

    def test_separation(self):
        self.ask("continuity on")
        self.ask("Atlas uses blue")
        self.assertEqual(continuity.read("other", "new")[0], [])
        self.hub.delete(self.sid)
        self.assertEqual(continuity.read(None, "new")[0], [])

    def test_proactive(self):
        self.ask("proactive on")
        now = datetime(2027, 5, 10, 12).timestamp()
        item = dict(id="abc", k="project", t="Atlas", d="2027-05-10", st=0)
        with patch("jarvis_hub.hq_store.get_state", return_value={"items": [item]}):
            self.assertIn("Atlas", str(hq_reminders.proactive_tick(now)))
            self.assertEqual(hq_reminders.proactive_tick(now), [])
        self.ask("proactive off")
        self.assertFalse(hq_reminders.settings()["proactive"])

    def test_grounding(self):
        item = dict(k="project", t="Atlas prototype", d="2027-02-01", st=0)
        cfg = {"projects": {"Atlas": "/hidden"}, "project": "Atlas"}
        ref = continuity.grounding("How should I approach Atlas?", cfg, [item])
        self.assertIn("2027-02-01", ref)
        self.assertNotIn("/hidden", ref)

    def test_cloud_gets_only_public_request(self):
        self.ask("continuity on")
        self.ask("Atlas uses green icons")
        query = "Compare BFS and DFS"
        with patch.object(model_router, "route", return_value=dict(
                provider="nvidia", model="strong", local=False)) as route, patch(
                "jarvis_hub.nim.chat", return_value=SimpleNamespace(ok=True, text="done")) as call:
            self.ask("Ask NVIDIA " + query)
            route.assert_called_once_with(query, mode="deep")
            self.assertEqual(call.call_args.args, (query,))
            self.assertNotIn("Atlas", str(call.call_args))

    def test_deep_local_selection(self):
        import io
        import threading
        from jarvis_hub import dashboard_chat as chat
        from contextlib import ExitStack
        with ExitStack() as stack:
            stack.enter_context(patch("jarvis_hub.dashboard_chat.stream_reply", self.original))
            stack.enter_context(patch.object(chat, "local_ollama", return_value=("http://127.0.0.1:11434", "fast")))
            stack.enter_context(patch.object(chat.ecosystem, "_fetch_ollama_models", return_value=["fast", "deep", "x:cloud"]))
            opener = stack.enter_context(patch.object(chat, "build_opener"))
            for candidate, expected in [("deep", "deep"), ("missing", "fast"), ("x:cloud", "fast")]:
                with patch.dict(os.environ, JARVIS_HUB_DEEP_MODEL=candidate):
                    opener.return_value.open.return_value = io.BytesIO(b'{"message":{"content":"ok"},"done":true}')
                    self.assertEqual(chat.stream_reply([dict(role="user", content="Solve this")],
                                                       lambda _: None, threading.Event()), expected)
