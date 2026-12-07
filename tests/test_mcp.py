import json
import subprocess
import sys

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
    assert names == {"platform_delegate", "platform_recommend", "platform_plan", "platform_run", "hub_doctor"}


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


def test_delegate_proposes_first_then_refuses_without_env(monkeypatch):
    monkeypatch.delenv("JARVIS_HUB_ALLOW_RUN", raising=False)
    import jarvis_hub.router as router
    monkeypatch.setattr(router, "default_probes", lambda: {"claude_code_fcc": lambda: True, "freebuff": lambda: True,
                                                          "openjarvis": lambda: True, "desktop_assistant": lambda: True})
    t = "refactor the whole auth module across the codebase and fix the failing tests"
    r = srv.call_tool("platform_delegate", {"task": t})
    txt = r["content"][0]["text"]
    assert not r["isError"] and "DECISION" in txt and "NOT STARTED" in txt
    r2 = srv.call_tool("platform_delegate", {"task": t, "confirm": True})
    assert r2["isError"] and "JARVIS_HUB_ALLOW_RUN" in r2["content"][0]["text"]


def test_delegate_handoff_platform_never_runs():
    r = srv.call_tool("platform_delegate", {"task": "open gmail and play some music", "confirm": True})
    assert "DECISION" in r["content"][0]["text"]
