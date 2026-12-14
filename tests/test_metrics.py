import json
import uuid

import pytest

from jarvis_hub import cli, db, mcp_server, metrics


def test_empty_metrics_do_not_create_files(tmp_path, capsys):
    assert cli.main(["metrics"]) == 0
    assert "No execution database" in capsys.readouterr().out
    result = mcp_server.call_tool("execution_metrics", {})["structuredContent"]
    assert result["database_present"] is False
    assert result["queue_wait"] == {"samples": 0, "mean_seconds": None}
    assert not list(tmp_path.iterdir())
    assert mcp_server.call_tool("execution_metrics", {"id": "private"})["isError"]


def test_metrics_use_recorded_events_without_recovery(tmp_path, capsys, monkeypatch):
    with db.connect() as conn:
        now = 10
        monkeypatch.setattr(db.time, "time", lambda: now)
        tid, _ = db.create_task(conn, kind="background", platform="openjarvis", state="queued",
                                digest="private", durable_payload={"task": "private", "cwd": str(tmp_path)})
        now = 12
        db.claim_next_queued_task(conn, "private-worker")
        now = 13
        db.transition_task(conn, tid, "running")
        now = 17
        db.transition_task(conn, tid, "succeeded")
        second, _ = db.create_task(conn, kind="foreground", platform="openjarvis", digest="private",
                                   state="approved")
        db.transition_task(conn, second, "running")
        now = 19
        db.transition_task(conn, second, "failed")
        db.create_task(conn, kind="background", platform="openjarvis", digest="private", state="queued")
        db.recover_background_tasks(conn)
        db.create_task(conn, kind="foreground", platform="openjarvis", digest="private", state="running")
        assert cli.main(["metrics", "--json"]) == 0
        report = json.loads(capsys.readouterr().out)
        assert report == mcp_server.call_tool("execution_metrics", {})["structuredContent"]
        assert report["tasks"]["background"]["succeeded"] == 1
        assert report["tasks"]["background"]["blocked"] == 1
        assert report["tasks"]["foreground"]["running"] == 1
        assert report["task_recovery_events"] == 1
        assert report["providers"]["openjarvis"] == {
            "succeeded": 1, "failed": 1, "timed_out": 0, "success_rate": 0.5}
        assert report["queue_wait"] == {"samples": 1, "mean_seconds": 2}
        assert report["execution"] == {"samples": 2, "mean_seconds": 3}
        assert cli.main(["metrics"]) == 0
        assert "50.0%" in capsys.readouterr().out
        assert db.list_tasks(conn, kind="foreground")[-1]["state"] == "running"
        conn.execute("DELETE FROM runtime_events WHERE state IN ('queued', 'running')")
        report = metrics.snapshot()
        assert report["execution"]["samples"] == report["queue_wait"]["samples"] == 0
        assert report["execution"]["mean_seconds"] is None


def test_metrics_never_publish_untrusted_labels_or_private_data(tmp_path):
    wid = str(uuid.uuid4())
    with db.connect() as conn:
        tid, _ = db.create_task(conn, kind="background", platform="private-provider", state="queued",
                                digest="private-binding", durable_payload={"task": "private-task"})
        db.record_event(conn, "task", tid, "private-category", detail={"key": "private-secret"})
        db.create_workflow(conn, wid=wid, binding="private-workflow", timeout_per_step=10,
                           state="private-state", steps=[{"step": 1, "status": "succeeded"},
                                                       {"step": 2, "status": "private-status"}])
    before = db.db_path().read_bytes()
    result = mcp_server.call_tool("execution_metrics", {})
    report = result["structuredContent"]
    assert report["workflows"]["other"] == report["workflow_steps"]["other"] == 1
    assert report["workflow_steps"]["succeeded"] == 1
    assert report["providers"]["other"]["success_rate"] is None
    output = json.dumps(result) + metrics.render(report)
    for value in ("private", tid, wid, str(tmp_path)):
        assert value not in output
    assert db.db_path().read_bytes() == before


@pytest.mark.parametrize("future", [False, True])
def test_unreadable_or_incompatible_metrics_fail_closed(future, capsys):
    if future:
        with db.connect() as conn:
            conn.execute("UPDATE schema_migrations SET version=? WHERE version=?",
                         (db.SCHEMA_VERSION + 1, db.SCHEMA_VERSION))
    else:
        db.db_path().write_bytes(b"private")
        db.db_path().chmod(0o600)
    assert cli.main(["metrics", "--json"]) == 1
    captured = capsys.readouterr()
    assert not captured.out and captured.err.strip() == "Execution metrics unavailable."
    result = mcp_server.call_tool("execution_metrics", {})
    assert result["isError"] and "private" not in json.dumps(result)
