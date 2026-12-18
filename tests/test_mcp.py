import json
import subprocess
import sys

import pytest

import jarvis_hub.mcp_server as srv


def rpc(env_extra=None, *msgs):
    import os
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
    env = dict(os.environ, PYTHONPATH=src, **(env_extra or {}))
    p = subprocess.run([sys.executable, "-m", "jarvis_hub.mcp_server"], input="\n".join(map(json.dumps, msgs)) + "\n",
                       capture_output=True, text=True, timeout=30, env=env)
    return [json.loads(x) for x in p.stdout.splitlines() if x.strip()]


INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}}
NOTIF = {"jsonrpc": "2.0", "method": "notifications/initialized"}


def test_handshake_list_and_notification_silence():
    out = rpc(None, INIT, NOTIF, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert [o["id"] for o in out] == [1, 2]            # notification got no reply
    assert out[0]["result"]["protocolVersion"] == "2025-11-25"
    names = {t["name"] for t in out[1]["result"]["tools"]}
    assert names == {"platform_delegate", "platform_recommend", "platform_plan", "platform_run", "hub_doctor", "workflow_plan",
                     "supervisor_status", "task_status", "task_list", "execution_metrics", "workflow_list", "workflow_status",
                     "ecosystem_command", "service_status", "service_up", "service_down"}


def test_recommend_over_mcp():
    out = rpc(None, INIT, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                           "params": {"name": "platform_recommend", "arguments": {"task": "fix a python bug"}}})
    res = out[1]["result"]
    assert not res["isError"] and "Ranking" in res["content"][0]["text"]


def test_run_refuses_without_confirm_and_without_env():
    a = {"platform": "openjarvis", "task": "hi"}
    assert srv.call_tool("platform_run", a)["isError"]
    assert "confirm" in srv.call_tool("platform_run", dict(a, confirm=False))["content"][0]["text"]
    r = srv.call_tool("platform_run", dict(a, confirm=True))
    assert r["isError"] and "JARVIS_HUB_ALLOW_RUN" in r["content"][0]["text"]


def test_unknown_method_and_bad_json():
    out = rpc(None, {"jsonrpc": "2.0", "id": 9, "method": "nope"})
    assert out[0]["error"]["code"] == -32601
    import os
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
    p = subprocess.run([sys.executable, "-m", "jarvis_hub.mcp_server"], input="{bad\n", capture_output=True,
                       text=True, timeout=30, env=dict(os.environ, PYTHONPATH=src))
    assert json.loads(p.stdout)["error"]["code"] == -32700


def test_plan_is_read_only_and_unknown_tool_errors():
    r = srv.call_tool("platform_plan", {"platform": "desktop_assistant", "task": "open gmail"})
    assert not r["isError"] and "DO.IT" in r["content"][0]["text"]
    assert srv.call_tool("nope", {})["isError"]


def test_delegate_only_proposes_a_specific_launch(monkeypatch, tmp_path):
    import jarvis_hub.router as router
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    monkeypatch.setattr(router, "default_probes", lambda: {"claude_code_fcc": lambda: True})
    args = {"task": "refactor the auth module and fix the tests", "cwd": str(tmp_path)}
    monkeypatch.setattr(srv, "run_plan", lambda *a, **k: pytest.fail("unexpected launch"))
    result = srv.call_tool("platform_delegate", args)
    text = result["content"][0]["text"]
    assert not result["isError"] and "platform_run" in text
    assert "claude_code_fcc" in text and str(tmp_path) in text
    assert srv.call_tool("platform_delegate", dict(args, confirm=True))["isError"]


def test_delegate_handoff_and_local_fallback(monkeypatch):
    import jarvis_hub.router as router
    monkeypatch.setattr(router, "default_probes", lambda: {"freebuff": lambda: False})
    for task, expected in [("open gmail and play some music", "Say or type"),
                           ("fix a bug", "OpenJarvis"),
                           ("refactor confidential files", "local model")]:
        result = srv.call_tool("platform_delegate", {"task": task}, client="openjarvis")
        decision = result["content"][0]["text"].split("DECISION:")[-1]
        assert not result["isError"] and expected in decision and "platform_run" not in decision


def test_cli_delegate_is_a_dry_run(capsys):
    from jarvis_hub.cli import main
    assert main(["delegate", "open Spotify"]) == 0
    assert "Say or type" in capsys.readouterr().out


def test_freebuff_config_is_valid_json(capsys):
    from jarvis_hub.cli import main
    assert main(["config", "freebuff"]) == 0
    assert json.loads(capsys.readouterr().out)["mcpServers"]["hub"]["args"] == ["mcp"]


def test_malformed_requests_do_not_interrupt_subsequent_calls():
    out = rpc(None, dict(INIT, params=[1]), dict(INIT, id=2, method="tools/call", params={"name": []}),
              dict(INIT, id=3, method="ping"))
    assert [o.get("error", {}).get("code") for o in out] == [-32602, -32602, None]
    assert out[-1]["result"] == {}


@pytest.mark.parametrize("bad", [{"task": None}, {"task": [1]}, {"cwd": 1}, {"task": "a\0b"},
                                  {"confirm": 1}, {"platform": {}}])
def test_invalid_launch_arguments_do_not_reach_runner(bad, monkeypatch):
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    monkeypatch.setattr(srv, "run_plan", lambda *a, **kw: pytest.fail("invalid launch"))
    args = {"task": "hello", "platform": "openjarvis", "confirm": True, **bad}
    assert srv.call_tool("platform_run", args)["isError"]


def test_background_tools_are_read_only(tmp_path):
    report = srv.call_tool("supervisor_status", {})
    assert report["structuredContent"]["running"] is False
    for tool in ("task_status", "supervisor_status"):
        assert srv.call_tool(tool, {"id": "bad", "cancel": True})["isError"]
    assert srv.call_tool("task_status", {"id": "bad"})["isError"]
    assert not list(tmp_path.iterdir())


def test_task_list_is_read_only_and_redacts_private_fields(tmp_path):
    from jarvis_hub import tasks
    prompt = "private-task-list-example-42"
    parameters = ["openjarvis", ["jarvis", "ask", prompt], str(tmp_path), prompt,
                  ["openjarvis", None, {}, 120]]
    with tasks.foreground(*parameters) as (task_id, digest):
        tasks.transition(task_id, "awaiting_approval")
        tasks.transition(task_id, "approved", digest=digest)
        tasks.transition(task_id, "running", digest=digest)
        path = tmp_path / "ecosystem.db"
        before = path.read_bytes()
        report = srv.call_tool("task_list", {})
        assert not report["isError"]
        row, = report["structuredContent"]["foreground"]
        assert row["id"] == task_id and row["state"] == "running"
        assert "ownership_unverified" not in row
        assert "approval_digest" not in json.dumps(report)
        assert prompt not in json.dumps(report)
        assert path.read_bytes() == before
        assert report["structuredContent"]["background"] == []
        assert srv.call_tool("task_list", {"limit": 1})["isError"]
        tasks.transition(task_id, "succeeded", digest=digest, exit_code=0)

    abandoned, _ = tasks.create("openjarvis", ["jarvis", "ask"], str(tmp_path),
                                "private-abandoned-task-example-73")
    before = path.read_bytes()
    stale = srv.call_tool("task_list", {})["structuredContent"]["foreground"]
    item = next(row for row in stale if row["id"] == abandoned)
    assert item["state"] == "interrupted"
    assert item.get("recovery_pending") is True
    assert path.read_bytes() == before

    untrusted, _ = tasks.create("openjarvis", ["jarvis", "ask"], str(tmp_path),
                                 "private-lock-example-74")
    lock_dir = tmp_path / "task-locks"
    lock_dir.mkdir(mode=0o700, exist_ok=True)
    target = tmp_path / "unrelated-lock-target"
    target.write_text("leave untouched")
    (lock_dir / f"{untrusted}.lock").symlink_to(target)
    row = next(row for row in srv.call_tool("task_list", {})["structuredContent"]["foreground"]
               if row["id"] == untrusted)
    assert row["ownership_unverified"] is True
    assert target.read_text() == "leave untouched"


def test_workflow_status_tools_are_read_only_and_hide_prompt(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from jarvis_hub import checkpoints

    monkeypatch.setenv("JARVIS_HUB_HOME", str(tmp_path))
    step = SimpleNamespace(number=1, depends_on=(), proposal=SimpleNamespace(platform="openjarvis"))
    with checkpoints.execution(["private-status-example-42"], str(tmp_path), [step], 120, None, False) as wid:
        pass
    path = tmp_path / "ecosystem.db"
    before = path.read_bytes()

    listed = srv.call_tool("workflow_list", {})
    shown = srv.call_tool("workflow_status", {"id": wid})
    assert not listed["isError"] and not shown["isError"]
    row, = listed["structuredContent"]
    report = shown["structuredContent"]
    assert row["id"] == report["id"] == wid
    assert report["state"] == "interrupted" and report["recovery_pending"] is True
    assert "binding" not in json.dumps(report)
    assert "private-status-example-42" not in json.dumps([listed, shown])
    assert path.read_bytes() == before
    assert srv.call_tool("workflow_list", {"execute": True})["isError"]
    assert srv.call_tool("workflow_status", {"id": "missing"})["isError"]


def test_empty_workflow_list_does_not_create_state_files(tmp_path):
    report = srv.call_tool("workflow_list", {})
    assert not report["isError"] and report["structuredContent"] == []
    assert list(tmp_path.iterdir()) == []


def test_empty_task_list_does_not_create_state_files(tmp_path):
    report = srv.call_tool("task_list", {})
    assert report["structuredContent"] == {"version": 1, "foreground": [], "background": []}
    assert list(tmp_path.iterdir()) == []
