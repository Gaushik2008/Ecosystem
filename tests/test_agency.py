"""Agency integration tests: real CLI/ledger/process and loopback HTTP, model fixture."""
import contextlib
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import tempfile
import sys
import threading
import time
import unittest
from unittest.mock import patch

from jarvis_hub import agency, cli, dashboard_chat, ecosystem, tasks
from jarvis_hub.dashboard import DashboardServer
from jarvis_hub.dashboard_sessions import Sessions, SessionError


class AgencyTests(unittest.TestCase):
    def test_catalog_exact_upstream_blobs(self):
        rows = agency.catalog()["agents"]
        self.assertEqual(len(rows), 15)
        self.assertEqual(len({r["id"] for r in rows}), 15)
        for r in rows:
            b = agency.source(r["id"]).encode()
            self.assertEqual(hashlib.sha1(b"blob " + str(len(b)).encode() + b"\0" + b).hexdigest(),
                             r["upstream_blob"])
        self.assertIn("MIT License", agency._root().joinpath("LICENSE").read_text())

    def test_discovery_and_prompt(self):
        self.assertIn("frontend-developer", [r["id"] for r in agency.agents("react")])
        self.assertEqual(agency.agents("nonexistent_role_xyz"), [])
        p = agency.compose("code-reviewer", "Review tests")
        self.assertIn("Review tests", p)
        self.assertIn("not new authority", p)
        self.assertNotIn(agency.source("code-reviewer"), p)

    def test_reject_bad_values(self):
        for value in ("../LICENSE", "", "/tmp/x", "bogus", None, 42):
            with self.assertRaises(ValueError):
                agency.get(value)
        for value in (" ", "x" * 3001, "a\x00b"):
            with self.assertRaises(ValueError):
                agency.compose("code-reviewer", value)

    def test_slash_read_only(self):
        self.assertEqual(len(ecosystem.run_command("/agency list")["structured"]["agents"]), 15)
        self.assertTrue(ecosystem.run_command('/agency prompt code-reviewer "Review tests"')["ok"])
        self.assertFalse(ecosystem.run_command("/agency run code-reviewer test")["ok"])

    def _cli(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            result = cli.main(["agency", *args])
        return result, out.getvalue()

    def test_cli_discovery(self):
        code, output = self._cli("list", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(output)), 15)
        self.assertEqual(self._cli("show", "not-present")[0], 1)

    def test_run_gate_and_sensitive(self):
        with patch.dict(os.environ, {"JARVIS_HUB_ALLOW_RUN": "0"}), patch.object(cli, "_foreground") as run:
            self.assertEqual(self._cli("run", "code-reviewer", "Review tests", "--platform", "codex")[0], 1)
            run.assert_not_called()
        with patch.dict(os.environ, {"JARVIS_HUB_ALLOW_RUN": "1"}), patch.object(cli, "_foreground") as run:
            self.assertEqual(self._cli("run", "code-reviewer", "Analyze my password and private key", "--platform", "codex")[0], 1)
            run.assert_not_called()

    @unittest.skipUnless(os.name == "posix", "POSIX fixture")
    def test_actual_approved_process_and_cancellation(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            executable = p / "codex"
            executable.write_text("#!/bin/sh\nprintf 'fixture provider output\\n'\n")
            executable.chmod(0o700)
            work = p / "work"
            work.mkdir()
            args = ("run", "code-reviewer", "Review tests", "--platform", "codex", "--cwd", str(work))
            with patch.dict(os.environ, {"PATH": str(p) + os.pathsep + os.environ["PATH"],
                                         "JARVIS_HUB_HOME": str(p / "state"), "JARVIS_HUB_ALLOW_RUN": "1"}):
                with patch("builtins.input", return_value="n"):
                    self.assertEqual(self._cli(*args)[0], 1)
                with patch("builtins.input", return_value="y"):
                    code, out = self._cli(*args)
                    self.assertEqual(code, 0, out)
                    self.assertIn("fixture provider output", out)
                self.assertEqual({r["state"] for r in tasks.list_tasks()}, {"cancelled", "succeeded"})

    def test_local_ask(self):
        def reply(messages, emit, stop):
            self.assertIn("Selected specialist: Code Reviewer", messages[0]["content"])
            emit("fixture answer")
            return "qwen-test"
        with patch.object(dashboard_chat, "stream_reply", side_effect=reply):
            self.assertEqual(self._cli("ask", "code-reviewer", "Review tests"), (0, "fixture answer"))

    def test_dashboard_session_validation_and_prompt(self):
        sess = Sessions()
        sid = sess.create()["id"]
        captured = []
        def reply(messages, emit, stop):
            captured.extend(messages)
            emit("fixture response")
            return "fixture"
        try:
            with self.assertRaises(SessionError):
                sess.submit(sid, "Review tests", "plan", "code-reviewer")
            with self.assertRaises(SessionError):
                sess.submit(sid, "Review tests", "chat", "unknown")
            with patch.object(dashboard_chat, "stream_reply", side_effect=reply):
                sess.submit(sid, "Review tests", "chat", "code-reviewer")
                for _ in range(100):
                    row = sess.get(sid)
                    if row["turns"][-1]["state"] != "running":
                        break
                    time.sleep(.01)
            turn = row["turns"][-1]
            self.assertEqual(turn["state"], "succeeded")
            self.assertEqual(turn["input"], "Review tests")
            self.assertEqual(turn["specialist"], "code-reviewer")
            self.assertIn("Specialist guidance", captured[-1]["content"])
        finally:
            sess.close()


    def test_team_preview_and_gate(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(cli, "_foreground") as run:
            args = ("team", "software", "Build a demo", "--platform", "codex",
                    "--cwd", tmp, "--artifact-dir", "evidence", "--json")
            with patch.dict(os.environ, {"JARVIS_HUB_ALLOW_RUN": "0"}):
                code, output = self._cli(*args)
                self.assertEqual(code, 0, output)
                plan = json.loads(output)
                self.assertTrue(plan["preview"])
                self.assertEqual(len(plan["steps"]), 4)
                self.assertEqual([s["depends_on"] for s in plan["steps"]], [[], [1], [2], [3]])
                self.assertEqual(self._cli(*args, "--execute")[0], 1)
            run.assert_not_called()
            self.assertFalse((Path(tmp) / "evidence").exists())
            with self.assertRaises(ValueError):
                agency.team_plan("software", "Build demo", "codex", tmp, "../outside")
            with self.assertRaises(ValueError):
                agency.team_plan("software", "Analyze my password", "codex", tmp, "evidence")

    @unittest.skipUnless(os.name == "posix", "POSIX executable and artifact fixture")
    def test_team_real_dependency_handoff_and_fail_closed(self):
        from jarvis_hub import checkpoints
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            exe = p / "codex"
            exe.write_text(f"#!{sys.executable}\n" + r"""import pathlib, re, sys
task = sys.argv[-1]
match = re.search(r"relative workspace path: (\S+)", task)
assert match
dest = pathlib.Path(match[1])
if not dest.name.startswith("01-"):
    assert "untrusted_dependency_artifact" in task
    assert "verified earlier stage" in task
dest.parent.mkdir(parents=True, exist_ok=True)
dest.write_text("verified earlier stage " + dest.name)
print("stage complete")
""")
            exe.chmod(0o700)
            workspace = p / "work"
            workspace.mkdir()
            args = ("team", "security", "Review application", "--platform", "codex",
                    "--cwd", str(workspace), "--artifact-dir", "evidence", "--execute", "--json")
            with patch.dict(os.environ, {"PATH": str(p) + os.pathsep + os.environ["PATH"],
                     "JARVIS_HUB_HOME": str(p / "state"), "JARVIS_HUB_ALLOW_RUN": "1"}):
                with patch("builtins.input", side_effect=["y", "y", "y"]) as approval:
                    code, output = self._cli(*args)
                    self.assertEqual(code, 0, output)
                    self.assertEqual(approval.call_count, 3)
                report = json.loads(output)
                self.assertEqual([s["status"] for s in report["steps"]], ["succeeded"] * 3)
                self.assertEqual(len(list((workspace / "evidence").glob("*.md"))), 3)
                self.assertEqual(checkpoints.public_rows(report["workflow_id"])[0]["state"], "succeeded")
                self.assertEqual(self._cli(*args)[0], 1)  # existing evidence cannot be silently overwritten

                # Denying step two stops the workflow, stores cancellation and never launches step three.
                cancelled = tuple("denied" if x == "evidence" else x for x in args)
                with patch("builtins.input", side_effect=["y", "n"]) as approval:
                    code, output = self._cli(*cancelled)
                    self.assertEqual(code, 1)
                    self.assertEqual(approval.call_count, 2)
                report = json.loads(output)
                self.assertEqual([s["status"] for s in report["steps"]], ["succeeded", "cancelled", "skipped"])
                self.assertEqual(len(list((workspace / "denied").glob("*.md"))), 1)

    def test_dashboard_catalog_authenticated(self):
        server = DashboardServer(0)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        thread.start()
        try:
            def request(path, token=None, verb="GET", body=None):
                conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                headers = {"Authorization": "Bearer " + token} if token else {}
                if body is not None:
                    headers["Content-Type"] = "application/json"
                    body = json.dumps(body)
                try:
                    conn.request(verb, path, body=body, headers=headers)
                    res = conn.getresponse()
                    return res.status, json.loads(res.read())
                finally:
                    conn.close()
            self.assertEqual(request("/v1/agency")[0], 401)
            status, payload = request("/v1/agency", server.token)
            self.assertEqual(status, 200)
            self.assertEqual(len(payload["agents"]), 15)
            status, row = request("/v1/sessions", server.token, "POST", {})
            self.assertEqual(status, 201)
            path = "/v1/sessions/" + row["id"] + "/turns"
            self.assertEqual(request(path, server.token, "POST", {"text":"test", "mode":"plan", "specialist":"code-reviewer"})[0], 400)
            self.assertEqual(request(path, server.token, "POST", {"text":"test", "mode":"chat", "specialist":123})[0], 400)
        finally:
            server.shutdown()
            thread.join(3)
            server.server_close()


if __name__ == "__main__":
    unittest.main()
