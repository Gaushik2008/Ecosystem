"""Real local HTTP computer-use tests with scratch files and harmless subprocesses."""
import json
import os
import sys
import time
from pathlib import Path

import pytest
from jarvis_hub.computer_use.audit import AuditLog
from jarvis_hub.computer_use import service, permissions
from test_dashboard import hub, request  # noqa: F401


def create(hub, tool, arguments):
    code, row, _ = request(hub, "/v1/tools/approvals", "POST", {"tool":tool,"arguments":arguments})
    assert code == 201, row
    return row


def approve(hub, row):
    return request(hub, f"/v1/tools/approvals/{row['id']}/approve", "POST",
                   {"scope_digest":row["scope_digest"]})


def execute(hub, row):
    return request(hub, "/v1/tools/execute", "POST", {"approval_id":row["id"]})


def wait_run(hub, run_id):
    for _ in range(200):
        code, result, _ = request(hub, f"/v1/tools/runs/{run_id}")
        assert code == 200
        if result["state"] in service.TERMINAL_RUNS:
            return result
        time.sleep(.02)
    pytest.fail("Tool run did not finish")


def test_tool_discovery_approval_execute_and_auditable_file_edit(hub, tmp_path):
    status, caps, _ = request(hub, "/v1/tools/capabilities")
    assert status == 200 and {"terminal","filesystem","browser","desktop","system"} <= set(caps["groups"])
    assert request(hub, "/v1/tools/capabilities", auth=False)[0] == 401
    assert request(hub, "/v1/tools/approvals", "POST", {"tool":"missing","arguments":{}})[0] == 404
    assert request(hub, "/v1/tools/approvals", "POST", {"tool":"filesystem.read","arguments":{}})[0] == 400
    path = tmp_path / "approved.txt"
    row = create(hub, "filesystem.create", {"path": str(path), "content":"Local fixture only"})
    assert not path.exists()
    assert execute(hub,row)[0] == 409
    assert request(hub, f"/v1/tools/approvals/{row['id']}/approve", "POST", {"scope_digest":"0"*64})[0] == 409
    assert approve(hub,row)[0] == 200
    assert not path.exists()
    code, result, _ = execute(hub,row)
    assert code == 202 and result["approval"]["state"] == "consumed"
    done = wait_run(hub,result["run"]["id"])
    assert done["state"] == "succeeded" and path.read_text() == "Local fixture only"
    assert execute(hub,row)[0] == 409
    read = create(hub,"filesystem.read",{"path":str(path)})
    assert approve(hub,read)[0] == 200
    _, run, _ = execute(hub,read)
    done = wait_run(hub,run["run"]["id"])
    assert done["result"]["result"]["content"] == "Local fixture only"
    assert "result" not in request(hub,"/v1/tools/runs")[1]["runs"][0]
    audit = request(hub,"/v1/tools/audit")[1]
    assert audit["verification"]["ok"] and audit["verification"]["events"] >= 10
    assert "Local fixture only" not in str(audit["events"])


def test_terminal_exit_status_cancel_and_emergency_latch(hub,tmp_path):
    assert request(hub,"/v1/tools/approvals","POST",
                   {"tool":"terminal.exec","arguments":{"argv":["sudo","true"]}})[0] == 403
    def run(code):
        row = create(hub,"terminal.exec", {"argv":[sys.executable,"-c",code], "cwd":str(tmp_path)})
        assert approve(hub,row)[0] == 200
        status,result,_ = execute(hub,row)
        assert status == 202
        return result["run"]["id"]
    done = wait_run(hub,run("print('safe fixture')"))
    assert done["state"] == "succeeded" and done["result"]["result"]["stdout"].strip() == "safe fixture"
    failed = wait_run(hub,run("raise SystemExit(7)"))
    assert failed["state"] == "failed"
    assert failed["result"]["error"]["code"] == "nonzero_exit"
    assert failed["result"]["result"]["exit_code"] == 7
    running = run("import time; time.sleep(8)")
    pending = create(hub,"terminal.list",{})
    assert request(hub,"/v1/tools/emergency-stop","POST",{})[1]["active"] is True
    assert wait_run(hub,running)["state"] == "cancelled"
    assert approve(hub,pending)[0] == 423
    assert request(hub,"/v1/tools/approvals","POST",{"tool":"terminal.list","arguments":{}})[0] == 423
    assert request(hub,"/v1/tools/emergency-stop/reset","POST",{})[1]["active"] is False
    assert approve(hub,pending)[0] == 409
    assert execute(hub,pending)[0] == 409


def test_tool_capacity_and_audit_tamper_detection(hub,monkeypatch,tmp_path):
    monkeypatch.setattr(permissions,"MAX_APPROVALS",2)
    first = create(hub,"terminal.list",{})
    second = create(hub,"terminal.list",{})
    assert request(hub,"/v1/tools/approvals","POST",{"tool":"terminal.list","arguments":{}})[0] == 429
    assert approve(hub,first)[0] == 200
    assert request(hub,"/v1/tools/approvals","POST",{"tool":"terminal.list","arguments":{}})[0] == 429
    assert request(hub,f"/v1/tools/approvals/{second['id']}/deny","POST",{})[0] == 200
    assert create(hub,"terminal.list",{})["state"] == "pending"
    log = hub.tools.audit
    assert log.verify()["ok"]
    records = log.path.read_text().splitlines()
    row = json.loads(records[0]); row["event"] = "changed"
    records[0] = json.dumps(row)
    log.path.write_text("\n".join(records)+"\n")
    assert not log.verify()["ok"]
    monkeypatch.setattr(permissions,"MAX_APPROVALS",3)
    assert request(hub, "/v1/tools/approvals", "POST",
                   {"tool": "terminal.list", "arguments": {}})[0] == 503
    code, state, _ = request(hub, "/v1/tools/emergency-stop", "POST", {})
    assert code == 200 and state["active"] and not state["audit_recorded"]
    assert request(hub, "/v1/tools/emergency-stop/reset", "POST", {})[0] == 503


def test_nonobject_audit_record_is_corrupt(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    log.append("test")
    with log.path.open("a") as fh:
        fh.write("[]\n")
    assert not log.verify()["ok"]


def test_legacy_audit_chain_still_verifies(tmp_path):
    path = tmp_path / "legacy.jsonl"
    payload = {"seq":1,"event":"legacy","prev_hash":"0"*64}
    payload["hash"] = AuditLog._hash_record("0"*64,payload)
    path.write_text(json.dumps(payload)+"\n")
    path.chmod(0o600)
    log = AuditLog(path)
    assert log.verify()["ok"]
    log.append("new")
    assert log.verify()["ok"] and log.verify()["events"] == 2


def test_computer_request_is_bound_to_conversation_and_companion(hub, tmp_path):
    from jarvis_hub.companion import CompanionClient, CompanionError
    client = CompanionClient(hub.server_port, hub.token)
    sid = client.create_session()["id"]
    other = client.create_session()["id"]
    path = tmp_path / "note.txt"
    path.write_text("Only this file is requested.")
    assert request(hub, f"/v1/sessions/{sid}/computer-request", "POST",
                   {"text":"Do anything you think is needed"})[0] == 400
    row = client.request_computer(sid, f"read {path}")
    assert row["scope"]["session_id"] == sid and row["tool"] == "filesystem.read"
    assert client.session_work(sid)["tool_approvals"][0]["id"] == row["id"]
    assert client.session_work(other)["tool_approvals"] == []
    client.approve_tool(row["id"],row["scope_digest"])
    with pytest.raises(CompanionError):
        client.execute_tool(row["id"],other)
    with pytest.raises(CompanionError):
        client.execute_tool(row["id"])
    run = client.execute_tool(row["id"],sid)["run"]
    assert wait_run(hub,run["id"])["state"] == "succeeded"
    assert "Only this file is requested." in client.session_work(sid)["tool_runs"][0]["output"]
    assert client.session_work(other)["tool_runs"] == []
    assert client.get_session(sid)["turns"] == []  # operation content never enters model context
    denied = client.request_computer(sid, "show system info")
    client.approve_tool(denied["id"],denied["scope_digest"])
    assert client.deny_tool(denied["id"])["state"] == "denied"
    with pytest.raises(CompanionError):
        client.execute_tool(denied["id"],sid)
