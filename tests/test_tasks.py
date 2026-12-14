import json
import os
import stat
import sys

import pytest

from jarvis_hub import tasks
from jarvis_hub.cli import main


def test_lifecycle_stores_no_task_path_or_output(tmp_path):
    task_id, digest = tasks.create("openjarvis", ["jarvis", "ask", "secret task"], "/private/path", "secret task")
    with tasks.execution_lock(task_id):
        assert tasks.get(task_id)["state"] == "created"
    tasks.transition(task_id, "awaiting_approval")
    tasks.transition(task_id, "approved", digest=digest)
    tasks.transition(task_id, "running", digest=digest)
    done = tasks.transition(task_id, "succeeded", digest=digest, exit_code=0)
    db_file = tmp_path / "ecosystem.db"
    raw = db_file.read_bytes()
    assert done["state"] == "succeeded"
    assert all(text.encode() not in raw for text in ("secret task", "/private/path", "output"))
    assert stat.S_IMODE(db_file.stat().st_mode) == 0o600


def test_invalid_or_changed_approval_cannot_transition(tmp_path):
    task_id, digest = tasks.create("openjarvis", ["jarvis", "ask", "hi"], ".", "hi")
    tasks.transition(task_id, "awaiting_approval")
    with pytest.raises(ValueError, match="parameters changed"):
        tasks.transition(task_id, "approved", digest="0" * 64)
    with pytest.raises(ValueError, match="Invalid task transition"):
        tasks.transition(task_id, "running")


def test_cancel_and_terminal_states(tmp_path):
    task_id, _ = tasks.create("openjarvis", ["jarvis", "ask", "hi"], ".", "hi")
    tasks.transition(task_id, "awaiting_approval")
    tasks.transition(task_id, "cancelled")
    with pytest.raises(ValueError, match="Invalid task transition"):
        tasks.transition(task_id, "running")


def test_corrupt_unknown_version_and_raw_task_records_are_rejected(tmp_path):
    path=tmp_path / "tasks.json"
    path.write_text("{")
    with pytest.raises(ValueError, match="unreadable"):
        tasks.list_tasks()
    path.write_text(json.dumps({"version":2,"tasks":[]}))
    with pytest.raises(ValueError, match="unsupported"):
        tasks.list_tasks()
    path.write_text(json.dumps({"version":1,"tasks":[{"task":"private prompt"}]}))
    with pytest.raises(ValueError, match="unsupported"):
        tasks.list_tasks()


def test_cli_cancel_records_and_lists_without_prompt(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "n")
    assert main(["run", "--platform", "openjarvis", "private task"]) == 1
    output=capsys.readouterr().out
    assert "private task" in output
    row, = tasks.list_tasks()
    assert row["state"] == "cancelled"
    assert "private task" not in json.dumps(row)
    assert main(["tasks", "list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["id"] == row["id"]


def test_cli_success_records_exit_and_result_without_output(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    plan = tasks
    monkeypatch.setattr("jarvis_hub.cli.run_plan", lambda *a, **k: __import__("jarvis_hub.dispatch", fromlist=["RunResult"]).RunResult(True,"synthetic secret output"))
    assert main(["run", "--platform", "openjarvis", "private task"]) == 0
    capsys.readouterr()
    row, = tasks.list_tasks()
    assert row["state"] == "succeeded" and row["exit_code"] == 0
    assert "synthetic secret output" not in json.dumps(row)
    assert main(["tasks", "show", row["id"], "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["state"] == "succeeded"


def test_interrupted_running_task_is_truthfully_recorded(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    def interrupt(*a, **k): raise KeyboardInterrupt
    monkeypatch.setattr("jarvis_hub.cli.run_plan", interrupt)
    assert main(["run", "--platform", "openjarvis", "hi"]) == 130
    assert tasks.list_tasks()[0]["state"] == "interrupted"


def test_restart_marks_running_and_approved_as_interrupted(tmp_path):
    first, first_digest=tasks.create("openjarvis",["jarvis","ask","first"],".","first")
    tasks.transition(first,"awaiting_approval")
    tasks.transition(first,"approved",digest=first_digest)
    second, second_digest=tasks.create("openjarvis",["jarvis","ask","second"],".","second")
    tasks.transition(second,"awaiting_approval")
    tasks.transition(second,"approved",digest=second_digest)
    tasks.transition(second,"running",digest=second_digest)
    assert {item["state"] for item in tasks.list_tasks()} == {"interrupted"}


def test_listing_does_not_interrupt_a_live_foreground_run(tmp_path):
    task_id, digest = tasks.create("openjarvis", ["jarvis", "ask", "live"], ".", "live")
    with tasks.execution_lock(task_id):
        tasks.transition(task_id, "awaiting_approval")
        tasks.transition(task_id, "approved", digest=digest)
        tasks.transition(task_id, "running", digest=digest)
        assert tasks.get(task_id)["state"] == "running"


def test_history_is_bounded_and_never_prunes_active(tmp_path, monkeypatch):
    monkeypatch.setattr(tasks, "MAX_TASKS", 2)
    ids=[]
    for _ in range(2):
        task_id,_=tasks.create("openjarvis",["jarvis","ask","x"],".","x")
        tasks.transition(task_id,"awaiting_approval")
        tasks.transition(task_id,"cancelled")
        ids.append(task_id)
    third,_=tasks.create("openjarvis",["jarvis","ask","x"],".","x")
    with tasks.execution_lock(third):
        assert len(tasks.list_tasks()) == 2
        assert tasks.get(ids[0]) is None
    tasks.transition(third,"awaiting_approval")
    fourth,_=tasks.create("openjarvis",["jarvis","ask","x"],".","x")
    tasks.transition(fourth,"awaiting_approval")
    with pytest.raises(ValueError,match="full of active"):
        tasks.create("openjarvis",["jarvis","ask","x"],".","x")


def test_list_recovers_after_reload_without_replaying(monkeypatch):
    task_id,digest=tasks.create("openjarvis",["jarvis","ask","x"],".","x")
    tasks.transition(task_id,"awaiting_approval")
    tasks.transition(task_id,"approved",digest=digest)
    reloaded=__import__("importlib").reload(tasks)
    assert reloaded.get(task_id)["state"] == "interrupted"


def test_concurrent_writers_keep_valid_records(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    def add(index):
        return tasks.create("openjarvis", ["jarvis", "ask", str(index)], ".", str(index))[0]

    with ThreadPoolExecutor(max_workers=8) as pool:
        ids=list(pool.map(add,range(8)))
    assert len(set(ids)) == 8
    records=tasks.list_tasks()
    assert len(records) == 8 and len({r["id"] for r in records}) == 8


def test_approval_digest_is_keyed_and_not_reusable_across_processes():
    first, digest_a=tasks.create("openjarvis",["jarvis","ask","x"],".","x")
    second, digest_b=tasks.create("openjarvis",["jarvis","ask","x"],".","x")
    assert digest_a != digest_b
    saved = tasks._path().read_bytes()
    assert b'"task"' not in saved and b'"cwd"' not in saved
    assert b'"argv"' not in saved and b'"output"' not in saved


@pytest.mark.parametrize("field,value", [
    ("id", "x" * 36), ("state", []), ("platform", "unknown"), ("created_at", "bad"),
    ("approval_digest", "z" * 64), ("exit_code", True),
])
def test_malformed_history_is_preserved(tmp_path, field, value):
    import uuid
    path = tmp_path / "tasks.json"
    stamp = "2026-12-13T10:00:00+00:00"
    data = {"version": 1, "tasks": [{
        "id": str(uuid.uuid4()), "state": "succeeded", "platform": "openjarvis",
        "created_at": stamp, "updated_at": stamp, "approval_digest": "a" * 64, "exit_code": 0,
    }]}
    data["tasks"][0][field] = value
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="invalid format"):
        tasks.list_tasks()
    assert json.loads(path.read_text()) == data


def test_changed_launch_is_cancelled(monkeypatch):
    from jarvis_hub import cli
    plan = cli.build_plan("openjarvis", "original")
    monkeypatch.setattr(cli, "build_plan", lambda *args: plan)
    monkeypatch.setattr(cli, "run_plan", lambda *a, **kw: pytest.fail("unexpected launch"))

    def confirm(prompt):
        plan.argv[-1] = "changed"
        return "yes"

    monkeypatch.setattr("builtins.input", confirm)
    assert main(["run", "--platform", "openjarvis", "original"]) == 1
    assert tasks.list_tasks()[0]["state"] == "cancelled"


def test_owner_covers_creation_and_abandoned_creation_recovers():
    with tasks.foreground("openjarvis", ["jarvis", "ask", "x"], ".", "x") as (task_id, _):
        assert tasks.get(task_id)["state"] == "created"
    assert tasks.get(task_id)["state"] == "interrupted"


def test_failed_registration_leaves_no_orphan_locks(tmp_path):
    (tmp_path / "tasks.json").write_text("{")
    with pytest.raises(ValueError, match="unreadable"):
        with tasks.foreground("openjarvis", [], ".", "x"):
            pytest.fail("unexpected launch")
    assert not list((tmp_path / "task-locks").iterdir())


@pytest.mark.parametrize("read_history", [tasks.list_tasks, tasks.snapshot_tasks])
@pytest.mark.parametrize("prune", [False, True])
def test_owner_finishes_between_scan_and_lock_probe(read_history, prune, monkeypatch):
    monkeypatch.setattr(tasks, "MAX_TASKS", 1)
    with tasks.foreground("openjarvis", ["jarvis", "ask", "x"], ".", "x") as (task_id, digest):
        tasks.transition(task_id, "awaiting_approval")
        tasks.transition(task_id, "approved", digest=digest)
        tasks.transition(task_id, "running", digest=digest)

    scan = tasks.db.list_tasks

    def finish_after_scan(conn, *, kind):
        rows = scan(conn, kind=kind)
        tasks.transition(task_id, "succeeded", digest=digest, exit_code=0)
        if prune:
            tasks.create("openjarvis", [], ".", "new")
        return rows

    monkeypatch.setattr(tasks.db, "list_tasks", finish_after_scan)
    rows = read_history()
    if prune:
        assert not any(item["id"] == task_id for item in rows)
    else:
        row, = rows
        assert row["state"] == "succeeded"
        assert row["exit_code"] == 0
        assert "recovery_pending" not in row
