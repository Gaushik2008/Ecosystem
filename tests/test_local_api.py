"""Integration tests for the authenticated local communication layer."""
import copy
import hashlib
import http.client
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from jarvis_hub import artifacts, checkpoints, db, preferences, tasks
from jarvis_hub.companion import CompanionClient, CompanionError
from jarvis_hub.storage import writer_lock
from jarvis_hub.dashboard_sessions import Sessions
from jarvis_hub.local_api import LocalApi
from test_dashboard import fake_ollama, hub, request, serving  # noqa: F401


def fake_provider(tmp_path, monkeypatch, *, sleep=0.0, output="synthetic-provider-response",
                  marker=None, artifact=None):
    """Install a deterministic `jarvis` executable on PATH for real dispatch."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    marker_text = str(marker) if marker is not None else ""
    artifact_text = artifact or ""
    script = bin_dir / "jarvis"
    script.write_text(
        f"#!{sys.executable}\n"
        "import pathlib, sys, time\n"
        "args = sys.argv[1:]\n"
        f"marker = {marker_text!r}\n"
        "if marker:\n"
        "    with open(marker, 'a', encoding='utf-8') as handle:\n"
        "        handle.write('started\\n')\n"
        f"artifact = {artifact_text!r}\n"
        "if artifact:\n"
        "    pathlib.Path(artifact).write_text('report data', encoding='utf-8')\n"
        f"print({output!r})\n"
        f"time.sleep({float(sleep)!r})\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    script.chmod(0o700)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    return script


def wait_task(server, task_id, states, timeout=8):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        code, row, _ = request(server, "/v1/tasks/" + task_id)
        assert code == 200, row
        last = row
        if row["state"] in states:
            return row
        time.sleep(0.03)
    pytest.fail(f"Task did not reach {states}; last={last}")


def approve_task(server, task, **options):
    code, approval, _ = request(server, "/v1/approvals", "POST",
                                {"platform": "openjarvis", "task": task, **options})
    assert code == 201, approval
    code, approved, _ = request(
        server, f"/v1/approvals/{approval['id']}/approve", "POST",
        {"scope_digest": approval["scope_digest"]},
    )
    assert code == 200, approved
    return approved


def submit(server, approval_id, session_id=None):
    body = {"approval_id": approval_id}
    if session_id is not None:
        body["session_id"] = session_id
    return request(server, "/v1/tasks", "POST", body)


def read_sse(response, *, stop=None, timeout=6, limit=200):
    deadline = time.monotonic() + timeout
    events = []
    event = None
    event_id = None
    data = []
    while len(events) < limit and time.monotonic() < deadline:
        line = response.readline()
        if not line:
            break
        text = line.decode("utf-8", "replace").rstrip("\r\n")
        if not text:
            if data:
                item = {"event": event or "message", "id": event_id,
                        "data": json.loads("\n".join(data))}
                events.append(item)
                if stop is not None and stop(item):
                    return events
            event = event_id = None
            data = []
            continue
        if text.startswith(":"):
            continue
        field, _, value = text.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if field == "event":
            event = value
        elif field == "id":
            event_id = value
        elif field == "data":
            data.append(value)
    return events


def test_task_approval_scope_single_use_and_execution(hub, tmp_path, monkeypatch):
    fake_provider(tmp_path, monkeypatch)
    assert request(hub, "/v1/approvals", "POST", {"platform": "openjarvis", "task": "x"},
                   auth=False)[0] == 401
    assert request(hub, "/v1/approvals", "POST", {"platform": "openjarvis", "task": "x",
                                                   "argv": ["rm"]})[0] == 400
    code, approval, _ = request(hub, "/v1/approvals", "POST", {
        "platform": "openjarvis", "task": "check fixture", "cwd": str(tmp_path),
    })
    assert code == 201
    assert approval["state"] == "pending" and approval["kind"] == "task"
    assert approval["scope"]["cwd"] == os.path.realpath(tmp_path)
    assert approval["scope"]["argv"][0] == "jarvis"
    assert len(approval["scope_digest"]) == 64
    assert approval["expires_at"]
    assert request(hub, "/v1/approvals/" + approval["id"], auth=False)[0] == 401
    # Bad digest and wrong state fail closed.
    assert request(hub, f"/v1/approvals/{approval['id']}/approve", "POST",
                   {"scope_digest": "0" * 64})[0] == 409
    assert request(hub, f"/v1/approvals/{approval['id']}/approve", "POST",
                   {"scope_digest": approval["scope_digest"], "confirm": True})[0] == 400
    code, approved, _ = request(hub, f"/v1/approvals/{approval['id']}/approve", "POST",
                                {"scope_digest": approval["scope_digest"]})
    assert code == 200 and approved["state"] == "approved"
    # Repeated approval is idempotent for the same scope, but does not mint another token.
    code, again, _ = request(hub, f"/v1/approvals/{approval['id']}/approve", "POST",
                             {"scope_digest": approval["scope_digest"]})
    assert code == 200 and again["state"] == "approved"
    assert submit(hub, approval["id"], session_id=str(uuid.uuid4()))[0] == 404
    assert request(hub, "/v1/tasks", "POST", {"approval_id": approval["id"],
                                               "platform": "openjarvis"})[0] == 400
    code, task, _ = submit(hub, approval["id"])
    assert code == 202 and task["id"]
    assert task["approval_id"] == approval["id"]
    final = wait_task(hub, task["id"], {"succeeded"})
    assert final["result"]["ok"] is True
    assert final["output"].strip() == "synthetic-provider-response"
    assert final["result"]["exit_code"] == 0
    assert [ev["state"] for ev in final["events"]] == [
        "created", "awaiting_approval", "approved", "running", "succeeded"]
    # The one-time approval cannot be replayed.
    assert submit(hub, approval["id"])[0] == 409
    code, consumed, _ = request(hub, "/v1/approvals/" + approval["id"])
    assert code == 200 and consumed["state"] == "consumed"
    assert consumed["task_id"] == task["id"]
    assert request(hub, f"/v1/approvals/{approval['id']}/approve", "POST",
                   {"scope_digest": approval["scope_digest"]})[0] == 409
    # Pending and denied approvals cannot start tasks.
    _, pending, _ = request(hub, "/v1/approvals", "POST",
                            {"platform": "openjarvis", "task": "pending", "cwd": str(tmp_path)})
    assert submit(hub, pending["id"])[0] == 409
    assert request(hub, f"/v1/approvals/{pending['id']}/deny", "POST", {})[0] == 200
    assert submit(hub, pending["id"])[0] == 409
    assert request(hub, f"/v1/approvals/{pending['id']}/deny", "POST", {})[0] == 200
    # Logs expose engine events plus retained output only for API-submitted tasks.
    code, logs, _ = request(hub, f"/v1/tasks/{task['id']}/logs")
    assert code == 200 and logs["output_available"] is True
    assert logs["output"].strip() == "synthetic-provider-response"
    assert logs["result"]["ok"] is True
    assert any(ev["category"] == "verification" for ev in logs["events"]) is False
    assert {ev["state"] for ev in logs["events"]} >= {"approved", "running", "succeeded"}
    assert request(hub, "/v1/tasks/" + "0" * 8 + "-0000-0000-0000-" + "0" * 12 + "/logs")[0] == 404


def test_approval_validation_expiry_and_platform_limits(hub, tmp_path):
    def create(body):
        return request(hub, "/v1/approvals", "POST", body)

    for body in [
        {"platform": "desktop_assistant", "task": "x", "cwd": str(tmp_path)},
        {"platform": "review", "task": "x", "cwd": str(tmp_path)},
        {"platform": "unknown", "task": "x", "cwd": str(tmp_path)},
        {"platform": "openjarvis", "task": "", "cwd": str(tmp_path)},
        {"platform": "openjarvis", "task": "x\0bad", "cwd": str(tmp_path)},
        {"platform": "openjarvis", "task": "x" * 4097, "cwd": str(tmp_path)},
        {"platform": "openjarvis", "task": "x", "cwd": str(tmp_path / "missing")},
        {"platform": "openjarvis", "task": "x", "project": "missing"},
        {"platform": "openjarvis", "task": "x", "project": "a", "cwd": str(tmp_path)},
        {"platform": "openjarvis", "task": "x", "cwd": str(tmp_path), "timeout": True},
        {"platform": "openjarvis", "task": "x", "cwd": str(tmp_path), "timeout": 0},
        {"platform": "openjarvis", "task": "x", "cwd": str(tmp_path), "timeout": 3601},
        {"platform": "openjarvis", "task": "x", "cwd": str(tmp_path), "expected_artifact": "../x"},
    ]:
        assert create(body)[0] == 400, body
    api = LocalApi(Sessions(), approval_ttl=0.02)
    record = api.create_task_approval({"platform": "openjarvis", "task": "expiring",
                                       "cwd": str(tmp_path)})
    api.approve(record["id"], {"scope_digest": record["scope_digest"]})
    time.sleep(0.05)
    from jarvis_hub.dashboard_sessions import SessionError
    with pytest.raises(SessionError, match="expired"):
        api.submit_task({"approval_id": record["id"]})
    assert api.get_approval(record["id"])["state"] == "expired"
    api.close()


def test_projects_providers_models_and_health_diagnostics(hub, fake_ollama, tmp_path, monkeypatch):
    # Project registration and selection.
    project = tmp_path / "project-one"
    project.mkdir()
    code, added, _ = request(hub, "/v1/projects", "POST", {"path": str(project), "name": "one"})
    assert code == 201 and added["name"] == "one"
    assert request(hub, "/v1/projects", "POST", {"path": str(tmp_path / "nope")})[0] == 400
    code, rows, _ = request(hub, "/v1/projects")
    assert code == 200 and rows["projects"][0]["name"] == "one"
    assert rows["projects"][0]["current"] is False
    assert request(hub, "/v1/projects/select", "POST", {"name": "one"})[0] == 200
    assert preferences.load()["project"] == "one"
    approval = create = request(hub, "/v1/approvals", "POST", {
        "platform": "openjarvis", "task": "project task", "project": "one"})
    assert create[0] == 201 and approval[1]["scope"]["project"] == "one"
    assert approval[1]["scope"]["cwd"] == os.path.realpath(project)

    # Provider discovery/readiness and model selection.
    code, providers, _ = request(hub, "/v1/providers")
    assert code == 200 and providers["providers"]
    for row in providers["providers"]:
        assert row["inference_verified"] is False
        assert "capabilities" in row and "foreground_supported" in row
        assert set(row["capabilities"]).isdisjoint({"shell", "filesystem"})
    ids = {row["id"] for row in providers["providers"]}
    assert {"openjarvis", "claude_code_fcc", "freebuff", "desktop_assistant"} <= ids
    desktop = request(hub, "/v1/providers/desktop_assistant")[1]
    assert desktop["foreground_supported"] is False
    assert request(hub, "/v1/providers/missing")[0] == 404
    code, models, _ = request(hub, "/v1/models")
    assert code == 200 and models["models"] == ["fixture"] and models["version"] == 1
    assert request(hub, "/v1/models/select", "POST", {"model": "unsafe:cloud"})[0] == 400
    assert request(hub, "/v1/models/select", "POST", {"model": "fixture"})[0] == 200
    assert preferences.selected_model() == "fixture"
    assert request(hub, "/v1/models/select", "POST", {"model": None})[0] == 200
    assert preferences.selected_model() is None

    # Health and diagnostics are authenticated and never expose the token.
    for path in ("/v1/health", "/v1/diagnostics"):
        assert request(hub, path, auth=False)[0] == 401
    code, health, _ = request(hub, "/v1/health")
    assert code == 200 and health["status"] in ("ok", "degraded")
    assert health["version"] == 1 and health["loopback_only"] is True
    assert hub.token not in json.dumps(health)
    monkeypatch.setattr("jarvis_hub.doctor.run_checks",
                        lambda **kwargs: [("Fixture check", "ok", "synthetic")])
    monkeypatch.setattr("jarvis_hub.metrics.snapshot", lambda: {"version": 1})
    code, diagnostics, _ = request(hub, "/v1/diagnostics")
    assert code == 200 and diagnostics["version"] == 1
    assert diagnostics["checks"] == [{"label": "Fixture check", "status": "ok", "detail": "synthetic"}]
    assert diagnostics["health"]["version"] == 1
    assert hub.token not in json.dumps(diagnostics)


def test_security_boundaries_reject_origins_csrf_rebinding_and_malformed(hub):
    assert request(hub, "/v1/health", auth=False)[0] == 401
    assert request(hub, "/v1/events", auth=False)[0] == 401
    assert request(hub, "/v1/health", headers={"Host": "evil.invalid"})[0] == 403
    assert request(hub, "/v1/approvals", "POST", {"platform": "openjarvis", "task": "x"},
                   headers={"Origin": "http://149.0.0.1:" + str(hub.server_port)})[0] == 403
    assert request(hub, "/v1/health", headers={"Origin": "null"})[0] == 403
    assert request(hub, "/v1/health", headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert request(hub, "/v1/health", headers={"Sec-Fetch-Site": "same-site"})[0] == 403
    assert request(hub, "/v1/health", headers={"X-Forwarded-For": "127.0.0.1"})[0] == 403
    assert request(hub, "/v1/health", headers={"Forwarded": "for=127.0.0.1"})[0] == 403
    assert request(hub, "/v1/health", headers={"Origin": hub.origin,
                                               "Sec-Fetch-Site": "same-origin"})[0] == 200
    assert request(hub, "/v1/health?token=" + hub.token)[0] == 400
    assert request(hub, "/v1/health", "PUT", {})[0] == 405
    assert request(hub, "/v1/health", "PATCH", {})[0] == 405
    assert request(hub, "/v1/health", "OPTIONS")[0] == 405
    assert request(hub, "/v1/unknown")[0] == 404
    assert request(hub, "/v1/approvals", "POST", raw=b'{"platform":"a","platform":"b"}')[0] == 400
    assert request(hub, "/v1/approvals", "POST", raw=b'{"x":NaN}')[0] == 400
    assert request(hub, "/v1/approvals", "POST", raw=b"{" * 500)[0] == 400
    assert request(hub, "/v1/approvals", "POST", raw=b"x" * (32 * 1024 + 1))[0] == 413
    assert request(hub, "/v1/approvals", "POST", {"platform": "openjarvis", "task": "x"},
                   headers={"Content-Type": "text/plain"})[0] == 415
    assert request(hub, "/v1/approvals", "POST", {"platform": "openjarvis", "task": "x"},
                   headers={"Transfer-Encoding": "chunked"})[0] == 400
    # Invalid SSE cursors fail closed before opening a stream.
    assert request(hub, "/v1/events", headers={"Last-Event-ID": "abc"})[0] == 400
    unknown = str(uuid.uuid4())
    assert request(hub, f"/v1/tasks/{unknown}/events")[0] == 404
    assert request(hub, f"/v1/tasks/{unknown}/events",
                   headers={"Last-Event-ID": "-1"})[0] == 400
    assert request(hub, f"/v1/workflows/{unknown}/events")[0] == 404


def test_two_clients_share_session_task_progress_results_and_cancel(hub, tmp_path, monkeypatch):
    marker = tmp_path / "started.marker"
    fake_provider(tmp_path, monkeypatch, sleep=30, marker=marker)
    client_a = CompanionClient(hub.server_port, hub.token)
    client_b = CompanionClient(hub.server_port, hub.token)

    session = client_a.create_session()
    sid = session["id"]
    assert client_a.submit(sid, "Research shared state", mode="plan")["turns"]
    # Both independent authenticated clients see the same conversation.
    assert client_b.list_sessions()["sessions"][0]["id"] == sid
    shared = client_b.get_session(sid)
    assert shared["turns"][0]["input"] == "Research shared state"
    assert shared["task_ids"] == []

    approval = client_a.create_task_approval("openjarvis", "long running shared task",
                                             cwd=str(tmp_path))
    # Approval by the second client is the structured authorization.
    approved = client_b.approve(approval["id"], approval["scope_digest"])
    assert approved["state"] == "approved"
    submitted = client_a.submit_task(approval["id"], session_id=sid)
    task_id = submitted["id"]
    assert submitted["session_id"] == sid
    # Both clients see the task attached to the same conversation.
    assert task_id in client_a.get_session(sid)["task_ids"]
    assert task_id in client_b.get_session(sid)["task_ids"]
    assert client_b.get_task(task_id)["id"] == task_id

    # Stream live progress from the API in a reader thread.
    streamed = []
    stream_headers = {"Authorization": "Bearer " + hub.token,
                      "Accept": "text/event-stream"}

    def collect():
        conn = http.client.HTTPConnection("127.0.0.1", hub.server_port, timeout=8)
        try:
            conn.request("GET", f"/v1/tasks/{task_id}/events", headers=stream_headers)
            response = conn.getresponse()
            assert response.status == 200
            streamed.extend(read_sse(response, stop=lambda item: item["event"] == "task_complete",
                                     timeout=8))
        finally:
            conn.close()

    reader = threading.Thread(target=collect, daemon=True)
    reader.start()
    deadline = time.monotonic() + 6
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert marker.exists()
    running = wait_task(hub, task_id, {"running"})
    assert running["state"] == "running"
    # The second client cancels the first client's running task.
    cancelled = client_b.cancel_task(task_id)
    assert cancelled["cancellation_requested"] is True
    final = wait_task(hub, task_id, {"cancelled"})
    reader.join(8)
    assert not reader.is_alive()
    assert any(ev["event"] == "task_complete" and ev["data"]["task"]["state"] == "cancelled"
               for ev in streamed)
    assert any(ev["data"].get("state") == "cancelled" for ev in streamed if ev["event"] == "task")
    logs = client_a.task_logs(task_id)
    assert any(ev["category"] == "cancellation_requested" for ev in logs["events"])
    assert any(ev["state"] == "cancelled" for ev in logs["events"])
    assert logs["result"]["cancelled"] is True
    # Cancellation is idempotent for terminal work.
    again = client_a.cancel_task(task_id)
    assert again["state"] == "cancelled" and again["cancellation_requested"] is False
    assert client_a.get_task(task_id)["state"] == "cancelled"


def test_task_artifact_retrieval_and_logs(hub, tmp_path, monkeypatch):
    fake_provider(tmp_path, monkeypatch, artifact="out.txt")
    approval = approve_task(hub, "write fixture artifact", cwd=str(tmp_path),
                            expected_artifact="out.txt")
    code, task, _ = submit(hub, approval["id"])
    assert code == 202
    final = wait_task(hub, task["id"], {"succeeded"})
    assert final["result"]["verification"]["status"] == "passed"
    sha = hashlib.sha256(b"report data").hexdigest()
    assert final["result"]["verification"]["sha256"] == sha
    code, listing, _ = request(hub, f"/v1/tasks/{task['id']}/artifacts")
    assert code == 200 and listing["artifacts"] == [{
        "name": "out.txt", "sha256": sha, "size_bytes": len(b"report data"),
        "download": f"/v1/tasks/{task['id']}/artifacts/content",
    }]
    code, content, headers = request(hub, f"/v1/tasks/{task['id']}/artifacts/content")
    assert code == 200 and content == b"report data"
    assert headers["Content-Type"].startswith("text/plain")
    assert headers["X-Content-SHA256"] == sha
    assert headers["Cache-Control"] == "no-store"
    # Invalid/tampered artifact retrieval fails closed; no arbitrary path read.
    assert request(hub, f"/v1/tasks/{task['id']}/artifacts/content", auth=False)[0] == 401
    other = approve_task(hub, "no artifact task", cwd=str(tmp_path))
    _, other_task, _ = submit(hub, other["id"])
    wait_task(hub, other_task["id"], {"succeeded"})
    assert request(hub, f"/v1/tasks/{other_task['id']}/artifacts/content")[0] == 404
    assert request(hub, f"/v1/tasks/{other_task['id']}/artifacts")[1]["artifacts"] == []


def seed_workflow(tmp_path, monkeypatch, *, state="running"):
    monkeypatch.setenv("JARVIS_HUB_HOME", str(tmp_path / "state"))
    root = tmp_path / "workspace"
    root.mkdir(exist_ok=True)
    output = root / "result.txt"
    output.write_text("report data", encoding="utf-8")
    wid = str(uuid.uuid4())
    tid1, tid2 = str(uuid.uuid4()), str(uuid.uuid4())
    with db.connect() as conn:
        db.create_workflow(conn, wid=wid, binding="x", timeout_per_step=30, steps=[
            {"step": 1, "status": "succeeded", "depends_on": [], "task_id": tid1,
             "platform": "openjarvis"},
            {"step": 2, "status": "planned", "depends_on": [1], "task_id": tid2,
             "platform": "openjarvis"},
        ], state=state)
        digest = hashlib.sha256(output.read_bytes()).hexdigest()
        with db.transaction(conn):
            artifacts.publish(conn, wid, 1, 2, str(root), output.name, digest,
                              provider_id="openjarvis", producer_task="write report",
                              consumer_task="review report")
    return wid, root, output


def test_workflow_status_cancel_logs_artifacts_and_stream(hub, tmp_path, monkeypatch):
    wid, root, output = seed_workflow(tmp_path, monkeypatch)
    # Hold the workflow ownership lock so the read-only view treats it as live.
    with writer_lock(checkpoints._lock_path(wid)):
        code, rows, _ = request(hub, "/v1/workflows")
        assert code == 200 and any(row["id"] == wid for row in rows["workflows"])
        code, detail, _ = request(hub, "/v1/workflows/" + wid)
        assert code == 200 and detail["state"] == "running" and len(detail["steps"]) == 2
        assert "binding" not in detail
        assert request(hub, "/v1/workflows/" + "0" * 8 + "-0000-0000-0000-" + "0" * 12)[0] == 404
        code, logs, _ = request(hub, f"/v1/workflows/{wid}/logs")
        assert code == 200 and logs["workflow_id"] == wid and isinstance(logs["events"], list)
        code, listing, _ = request(hub, f"/v1/workflows/{wid}/artifacts")
        assert code == 200 and len(listing["artifacts"]) == 1
        artifact = listing["artifacts"][0]
        assert artifact["producer_step"] == 1 and artifact["consumer_step"] == 2
        assert "content" not in artifact and artifact["download"].endswith(artifact["id"])
        code, content, headers = request(hub, artifact["download"])
        assert code == 200 and content == b"report data"
        assert headers["X-Content-SHA256"] == hashlib.sha256(b"report data").hexdigest()
        # Cancellation changes the workflow state and rejects unauthorized/nonexistent work.
        assert request(hub, f"/v1/workflows/{wid}/cancel", "POST", {}, auth=False)[0] == 401
        code, cancelled, _ = request(hub, f"/v1/workflows/{wid}/cancel", "POST", {})
        assert code == 200 and cancelled["state"] == "cancelling"
        assert request(hub, f"/v1/workflows/{wid}/cancel", "POST", {})[1]["state"] == "cancelling"
    # Workflow SSE emits a snapshot and closes for a terminal workflow.
    with db.connect() as conn:
        conn.execute("UPDATE workflows SET state='cancelled' WHERE id=?", (wid,))
    conn = http.client.HTTPConnection("127.0.0.1", hub.server_port, timeout=5)
    try:
        conn.request("GET", f"/v1/workflows/{wid}/events",
                     headers={"Authorization": "Bearer " + hub.token,
                              "Accept": "text/event-stream"})
        response = conn.getresponse()
        assert response.status == 200
        events = read_sse(response, stop=lambda item: item["event"] == "workflow_complete",
                          timeout=5)
    finally:
        conn.close()
    assert events[0]["event"] == "workflow" and events[0]["data"]["workflow"]["state"] == "cancelled"
    assert events[-1]["event"] == "workflow_complete"
    # Tampering with stored artifact bytes fails closed.
    with db.connect() as conn:
        conn.execute("UPDATE workflow_artifacts SET content=? WHERE workflow_id=?",
                     (b"tampered", wid))
    assert request(hub, artifact["download"])[0] == 404


def test_replay_concurrency_and_concurrent_tasks_and_global_sse(hub, tmp_path, monkeypatch):
    fake_provider(tmp_path, monkeypatch, sleep=0.05, output="concurrent-ok")
    approval = approve_task(hub, "concurrent single-use", cwd=str(tmp_path))
    barrier = threading.Barrier(8)

    def attempt():
        barrier.wait(3)
        return submit(hub, approval["id"])[0]

    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(lambda _: attempt(), range(8)))
    assert codes.count(202) == 1 and codes.count(409) == 7
    _, tasks_payload, _ = request(hub, "/v1/tasks")
    matching = [row for row in tasks_payload["foreground"] + tasks_payload["background"]
                if row["state"] not in ("cancelled",)]
    assert len(matching) == 1
    task_id = matching[0]["id"]
    wait_task(hub, task_id, {"succeeded"})

    # Two independent authorized tasks can run and progress concurrently; the
    # global SSE endpoint reports their events to another authenticated client.
    conn = http.client.HTTPConnection("127.0.0.1", hub.server_port, timeout=6)
    try:
        conn.request("GET", "/v1/events",
                     headers={"Authorization": "Bearer " + hub.token,
                              "Accept": "text/event-stream"})
        response = conn.getresponse()
        assert response.status == 200
        assert response.readline().startswith(b": connected")
        work_a, work_b = tmp_path / "work-a", tmp_path / "work-b"
        work_a.mkdir()
        work_b.mkdir()
        second = approve_task(hub, "parallel task two", cwd=str(work_a))
        third = approve_task(hub, "parallel task three", cwd=str(work_b))

        def run(approval_id):
            return submit(hub, approval_id)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f2 = pool.submit(run, second["id"])
            f3 = pool.submit(run, third["id"])
            results = [f2.result(), f3.result()]
        ids = []
        for code, row, _ in results:
            assert code == 202
            ids.append(row["id"])
        for ident in ids:
            wait_task(hub, ident, {"succeeded"})
        events = read_sse(
            response,
            stop=lambda item: item["event"] == "task" and item["data"]["category"] == "state"
            and item["data"]["state"] == "succeeded"
            and item["data"]["entity_id"] in ids,
            timeout=6,
        )
        seen = {ev["data"]["entity_id"] for ev in events if ev["event"] == "task"}
        assert seen & set(ids), "global stream missed task progress"
        assert any(ev["data"].get("state") == "succeeded" for ev in events)
    finally:
        conn.close()
    for ident in ids:
        code, logs, _ = request(hub, f"/v1/tasks/{ident}/logs")
        assert code == 200 and logs["result"]["ok"] is True
        assert logs["output"].strip() == "concurrent-ok"


def test_concurrent_cancel_is_safe_and_sse_requires_auth(hub, tmp_path, monkeypatch):
    marker = tmp_path / "cancel.marker"
    fake_provider(tmp_path, monkeypatch, sleep=30, marker=marker)
    approval = approve_task(hub, "cancel concurrently", cwd=str(tmp_path))
    _, task, _ = submit(hub, approval["id"])
    task_id = task["id"]
    deadline = time.monotonic() + 5
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert marker.exists()
    barrier = threading.Barrier(2)

    def cancel():
        barrier.wait(3)
        return request(hub, f"/v1/tasks/{task_id}/cancel", "POST", {})

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: cancel(), range(2)))
    assert all(code == 200 for code, _, _ in responses)
    assert any(row["cancellation_requested"] for _, row, _ in responses)
    assert wait_task(hub, task_id, {"cancelled"})["state"] == "cancelled"
    # Unauthenticated SSE attempts never open an event stream.
    for path in ("/v1/events", f"/v1/tasks/{task_id}/events",
                 f"/v1/workflows/{uuid.uuid4()}/events"):
        status, body, headers = request(hub, path, auth=False)
        assert status == 401 and body["error"]
        assert headers["Content-Type"].startswith("application/json")


@pytest.mark.skipif(os.name == "nt", reason="Node executable fixture")
def test_node_doit_client_shares_state_with_real_api(hub, tmp_path, monkeypatch):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node not installed")
    version = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=3).stdout.strip()
    if not version.startswith("v") or int(version[1:].split(".")[0]) < 18:
        pytest.skip("Node 18+ required for native client test")
    fake_provider(tmp_path, monkeypatch, output="node-client-output")
    bridge = (Path(__file__).parents[1] / "src/jarvis_hub/runners/doit/client.mjs").as_uri()
    script = f"""
import {{ createCompanion }} from {json.dumps(bridge)};
const client = createCompanion({{port:Number(process.env.HUB_TEST_PORT),token:process.env.HUB_TEST_TOKEN}});
const session = await client.createSession();
const approval = await client.createApproval({{platform:"openjarvis", task:"node shared task", cwd:process.env.HUB_TEST_CWD}});
const approved = await client.approve(approval.id, approval.scope_digest);
const task = await client.submitTask(approval.id, session.id);
const events = [];
for await (const event of client.streamTask(task.id)) {{
  events.push(event);
  if (event.event === "task_complete") break;
}}
const final = await client.getTask(task.id);
const shared = await client.getSession(session.id);
const logs = await client.taskLogs(task.id);
const health = await client.health();
console.log(JSON.stringify({{approved: approved.state, taskId: task.id, final, shared, logs, health,
  events: events.map(e => e.event)}}));
"""
    result = subprocess.run(
        [node, "--input-type=module", "-e", script],
        env={**os.environ, "HUB_TEST_PORT": str(hub.server_port),
             "HUB_TEST_TOKEN": hub.token, "HUB_TEST_CWD": str(tmp_path)},
        capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert hub.token not in result.stdout and hub.token not in result.stderr
    payload = json.loads(result.stdout)
    assert payload["approved"] == "approved"
    assert payload["final"]["state"] == "succeeded"
    assert payload["final"]["output"].strip() == "node-client-output"
    assert payload["taskId"] in payload["shared"]["task_ids"]
    assert payload["logs"]["output_available"] is True
    assert "task_complete" in payload["events"] and "task" in payload["events"]
    assert payload["health"]["version"] == 1
    # The Python client sees the exact state produced through the DO.IT client.
    companion = CompanionClient(hub.server_port, hub.token)
    assert companion.get_task(payload["taskId"])["state"] == "succeeded"
    assert payload["taskId"] in companion.get_session(payload["shared"]["id"])["task_ids"]


def test_specialist_task_approval_is_bound_and_gated(hub, tmp_path, monkeypatch):
    fake_provider(tmp_path, monkeypatch)
    data = {"platform": "openjarvis", "task": "Review fixture", "cwd": str(tmp_path),
            "specialist": "code-reviewer"}
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "0")
    assert request(hub, "/v1/approvals", "POST", data)[0] == 403
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    assert request(hub, "/v1/approvals", "POST", {**data, "specialist": "../bad"})[0] == 400
    assert request(hub, "/v1/approvals", "POST", {**data, "task": "Review my password"})[0] == 400
    code, approval, _ = request(hub, "/v1/approvals", "POST", data)
    assert code == 201
    assert approval["scope"]["specialist"] == "code-reviewer"
    assert "Selected specialist: Code Reviewer" in approval["scope"]["task"]
    assert submit(hub, approval["id"])[0] == 409
    assert request(hub, f"/v1/approvals/{approval['id']}/approve", "POST",
                   {"scope_digest": approval["scope_digest"]})[0] == 200
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "0")
    assert submit(hub, approval["id"])[0] == 403
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    code, task, _ = submit(hub, approval["id"])
    assert code == 202
    final = wait_task(hub, task["id"], {"succeeded"})
    assert final["result"]["ok"] is True
    assert submit(hub, approval["id"])[0] == 409


def test_conversation_auto_route_and_bound_execution(hub, tmp_path, monkeypatch):
    from jarvis_hub import ecosystem
    marker = tmp_path / "started"
    fake_provider(tmp_path, monkeypatch, marker=marker, sleep=.4)
    monkeypatch.setattr(ecosystem, "_provider_ready",
                        lambda pid: (pid == "openjarvis", pid == "openjarvis"))
    preferences.add_project(str(tmp_path), "demo")
    _, first, _ = request(hub, "/v1/sessions", "POST", {})
    _, other, _ = request(hub, "/v1/sessions", "POST", {})
    sid = first["id"]
    body = {"platform":"auto","task":"Fix fixture tests","project":"demo","session_id":sid}
    code, approval, _ = request(hub, "/v1/approvals", "POST", body)
    assert code == 201 and approval["scope"]["platform"] == "openjarvis"
    assert approval["scope"]["session_id"] == sid and approval["scope"]["project"] == "demo"
    assert approval["route"]["inference_verified"] is False
    assert not marker.exists()
    path = f"/v1/sessions/{sid}/work"
    assert request(hub, path, auth=False)[0] == 401
    assert request(hub, path)[1]["approvals"][0]["id"] == approval["id"]
    assert request(hub, f"/v1/sessions/{other['id']}/work")[1]["approvals"] == []
    assert request(hub, "/v1/sessions")[1]["sessions"][-1]["title"] == "Fix fixture tests"
    assert submit(hub, approval["id"], sid)[0] == 409
    assert request(hub, f"/v1/approvals/{approval['id']}/approve", "POST",
                   {"scope_digest":approval["scope_digest"]})[0] == 200
    assert submit(hub, approval["id"])[0] == 409
    assert submit(hub, approval["id"], other["id"])[0] == 409
    assert not marker.exists()
    code, task, _ = submit(hub, approval["id"], sid)
    assert code == 202 and task["session_id"] == sid
    assert request(hub, f"/v1/sessions/{sid}", "DELETE")[0] == 409
    wait_task(hub, task["id"], {"succeeded"})
    for _ in range(100):
        work = request(hub, path)[1]
        if work["tasks"][0].get("output"):
            break
        time.sleep(.01)
    assert work["approvals"][0]["state"] == "consumed"
    assert "synthetic-provider-response" in work["tasks"][0]["output"]
    assert marker.read_text().splitlines() == ["started"]
    assert submit(hub, approval["id"], sid)[0] == 409
    assert request(hub, f"/v1/sessions/{other['id']}/work")[1]["tasks"] == []


def test_automatic_route_refuses_sensitive_and_unavailable_and_respects_choice(hub, monkeypatch):
    from jarvis_hub import ecosystem
    body = {"platform":"auto", "task":"Fix fixture tests"}
    assert request(hub, "/v1/approvals", "POST", body)[0] == 409
    assert request(hub, "/v1/approvals", "POST", {**body,"task":"Read my private credentials"})[0] == 400
    monkeypatch.setattr(ecosystem, "_provider_ready", lambda pid:(pid in ("codex","openjarvis"), False))
    preferences.set_provider("openjarvis")
    code, row, _ = request(hub, "/v1/approvals", "POST", body)
    assert code == 201 and row["scope"]["platform"] == "openjarvis"
    assert row["route"]["method"] == "User routing preference"
    preferences.set_provider("freebuff")
    assert request(hub, "/v1/approvals", "POST", body)[0] == 409
    preferences.set_provider(None)
    assert request(hub, "/v1/approvals", "POST", body)[0] == 201


def test_deleted_conversation_cannot_authorize_or_start(hub):
    _, session, _ = request(hub, "/v1/sessions", "POST", {})
    sid = session["id"]
    _, row, _ = request(hub, "/v1/approvals", "POST", {
        "platform":"openjarvis","task":"Inspect fixture","session_id":sid})
    assert request(hub, f"/v1/sessions/{sid}", "DELETE")[0] == 200
    assert request(hub, f"/v1/approvals/{row['id']}/approve", "POST",
                   {"scope_digest":row["scope_digest"]})[0] == 409
    assert submit(hub, row["id"], sid)[0] == 404


def test_background_approval_binds_persistence_priority_and_launch_identity(hub, tmp_path, monkeypatch):
    from jarvis_hub import supervisor
    binary = fake_provider(tmp_path, monkeypatch)
    monkeypatch.setattr(supervisor, "status", lambda: {"running": True, "accepting": True})
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    calls = []
    tid = str(uuid.uuid4())
    def rpc(data):
        calls.append(data)
        return {"id": tid, "platform": "openjarvis", "state": "queued", "payload_persisted": data["durable"]}
    monkeypatch.setattr(supervisor, "rpc", rpc)
    body = {"kind": "background", "task": "Compare fixture tools", "platform": "openjarvis",
            "cwd": str(tmp_path), "priority": 4, "durable": True}
    assert request(hub, "/v1/background/status")[1]["accepting"]
    assert request(hub, "/v1/approvals", "POST", {**body, "priority": True})[0] == 400
    assert request(hub, "/v1/approvals", "POST", {**body, "durable": "yes"})[0] == 400
    assert request(hub, "/v1/approvals", "POST", {**body, "platform": "codex"})[0] == 400
    code, approval, _ = request(hub, "/v1/approvals", "POST", body)
    assert code == 201 and approval["kind"] == "background"
    assert approval["scope"]["durable"] and approval["scope"]["priority"] == 4
    aid = approval["id"]
    assert submit(hub, aid)[0] == 409
    assert not calls
    assert request(hub, f"/v1/approvals/{aid}/approve", "POST", {"scope_digest": "0"*64})[0] == 409
    assert request(hub, f"/v1/approvals/{aid}/approve", "POST",
                   {"scope_digest": approval["scope_digest"]})[0] == 200
    binary.write_text(binary.read_text() + "\n# changed binary")
    assert submit(hub, aid)[0] == 409 and not calls
    code, approval, _ = request(hub, "/v1/approvals", "POST", body)
    assert code == 201
    aid = approval["id"]
    assert request(hub, f"/v1/approvals/{aid}/approve", "POST",
                   {"scope_digest": approval["scope_digest"]})[0] == 200
    code, queued, _ = submit(hub, aid)
    assert code == 202 and queued["id"] == tid and queued["payload_persisted"]
    assert len(calls) == 1 and calls[0]["priority"] == 4 and calls[0]["durable"] is True
    assert submit(hub, aid)[0] == 409 and len(calls) == 1
    assert request(hub, f"/v1/approvals/{aid}")[1]["task_id"] == tid

    # Lost acknowledgement must never cause automated replay.
    code, approval, _ = request(hub, "/v1/approvals", "POST", body)
    assert code == 201
    aid = approval["id"]
    assert request(hub, f"/v1/approvals/{aid}/approve", "POST",
                   {"scope_digest": approval["scope_digest"]})[0] == 200
    def lost_reply(data):
        calls.append(data)
        raise OSError("Connection went away")
    monkeypatch.setattr(supervisor, "rpc", lost_reply)
    assert submit(hub, aid)[0] == 503
    assert submit(hub, aid)[0] == 409 and len(calls) == 2


def test_background_dashboard_real_supervisor(hub, tmp_path, monkeypatch):
    """End-to-end API queue submission/cancellation against the actual daemon."""
    import socket
    from jarvis_hub import supervisor
    if os.name != "posix":
        pytest.skip("POSIX supervisor only")
    try:
        with socket.socket(socket.AF_UNIX):
            pass
    except (OSError, AttributeError):
        pytest.skip("Unix domain sockets unavailable")
    fake_provider(tmp_path, monkeypatch, sleep=2)
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    try:
        supervisor.control("start")
        assert request(hub, "/v1/background/status")[1]["accepting"]
        status, row, _ = request(hub, "/v1/approvals", "POST",
            {"kind": "background", "platform": "openjarvis", "task": "Compare fixture tools",
             "cwd": str(tmp_path), "priority": 3, "durable": True})
        assert status == 201 and row["scope"]["durable"]
        assert request(hub, f"/v1/approvals/{row['id']}/approve", "POST",
                       {"scope_digest": row["scope_digest"]})[0] == 200
        code, queued, _ = submit(hub, row["id"])
        assert code == 202 and queued["payload_persisted"]
        tid = queued["id"]
        result = wait_task(hub, tid, {"succeeded"}, timeout=10)
        assert result["state"] == "succeeded" and "output" not in result
        assert submit(hub, row["id"])[0] == 409
    finally:
        supervisor.control("stop")
