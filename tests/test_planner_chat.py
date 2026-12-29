from datetime import date
import threading
import time
from unittest.mock import patch
from types import SimpleNamespace

from jarvis_hub import planner_chat, chat_commands, dashboard_sessions

ITEMS = [
    dict(k="planner", t="Demo notes", d="2030-06-05", st=0, x={"tm": "17:00"}),
    dict(k="project", t="Demo", d="2030-06-06", st=0),
    dict(k="planner", t="Closed", d="2030-06-03", st=1),
    dict(k="hack", t="Submitted", d="2030-06-04", st=3),
    dict(k="planner", t="Demo2", d="", st=0),
]


def test_planner_queries():
    today = date(2030, 6, 4)
    for q in ("anything pending?", "plan my day", "what should i do now", "What's next?"):
        reply = planner_chat.answer(planner_chat.intent(q), ITEMS, today)
        assert "Demo notes" in reply and "Closed" not in reply and "Submitted" not in reply
    spec = planner_chat.intent("what's pending for Demo?")
    assert "Demo2" not in planner_chat.answer(spec, ITEMS, today)
    follow = planner_chat.intent("what abt tmrw?", spec)
    out = planner_chat.answer(follow, ITEMS, today)
    assert "17:00" in out and "2030-06-06" not in out
    assert planner_chat.intent("what abt tmrw?") is None
    for q in ("what is a project?", "explain deadlines", "delete everything", "do you know me?"):
        assert planner_chat.intent(q) is None


def test_sessions_grounded_and_isolated():
    sessions = dashboard_sessions.Sessions()

    def ask(sid, text):
        sessions.submit(sid, text, "chat")
        for _ in range(200):
            turn = sessions.get(sid)["turns"][-1]
            if turn["state"] != "running":
                assert turn["state"] == "succeeded"
                return turn
            time.sleep(.01)
        raise AssertionError("turn did not finish")

    try:
        with patch("jarvis_hub.hq_store.get_state", return_value={"items": ITEMS}), \
             patch("jarvis_hub.preferences.load", return_value={"memoryExtraction": False}), \
             patch("jarvis_hub.dashboard_chat.stream_reply", return_value="fake") as stream:
            sid = sessions.create()["id"]
            assert "Demo notes" in ask(sid, "anything pending?")["output"]
            assert ask(sid, "and tomorrow?")["model"] == "Local planner"
            stream.assert_not_called()
            ask(sid, "explain recursion")
            assert stream.call_args.args[0] == [{"role": "user", "content": "explain recursion"}]
            ask(sessions.create()["id"], "and tomorrow?")
            assert stream.call_count == 2
    finally:
        sessions.close()


def test_nvidia_explicit_depth():
    with patch("jarvis_hub.model_router.route", return_value={
            "local": False, "provider": "nvidia", "model": "test-deep"}) as route, \
         patch("jarvis_hub.nim.chat", return_value=SimpleNamespace(ok=True, text="ok")) as chat:
        command = chat_commands.parse("Ask NVIDIA deep: explain binary search")
        assert chat_commands.execute(command, threading.Event()) == ("test-deep", "ok")
        route.assert_called_once_with("explain binary search", mode="deep")
        assert chat.call_args.args == ("explain binary search",)
        chat_commands.execute(chat_commands.parse("Ask NVIDIA deep: read my screen"), threading.Event())
        assert chat.call_count == 1
