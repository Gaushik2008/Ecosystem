"""Exercise the installed CLI boundary with a disposable local OpenJarvis stand-in."""

import json
import os
from pathlib import Path
import subprocess
import socket
import sys
import time
import uuid

import pytest


pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX executable and file lock fixture")


def eventually(read, expected):
    deadline = time.monotonic() + 8
    while True:
        current = read()
        if current == expected:
            return
        if time.monotonic() >= deadline:
            pytest.fail(f"Expected {expected!r}, last observed {current!r}")
        time.sleep(0.05)


@pytest.fixture
def client(tmp_path):
    try:
        with socket.socket(socket.AF_UNIX):
            pass
    except (OSError, AttributeError):
        pytest.skip("Unix domain sockets unavailable on this host")
    binary = tmp_path / "jarvis"
    binary.write_text(f"""#!{sys.executable}
import fcntl, sys, time
with open("calls", "a") as calls:
    fcntl.flock(calls, fcntl.LOCK_EX | fcntl.LOCK_NB)
    print("started", file=calls, flush=True)
    if sys.argv[-1].startswith("wait"):
        time.sleep(30)
    print("synthetic-provider-response")
""")
    binary.chmod(0o700)
    env = dict(PATH=str(tmp_path), HOME=str(tmp_path), JARVIS_HUB_HOME=str(tmp_path / "state"),
               PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"), JARVIS_HUB_ALLOW_RUN="1")

    def invoke(*args):
        p = subprocess.run([sys.executable, "-m", "jarvis_hub", *args, "--json"], cwd=tmp_path,
                           env=env, capture_output=True, text=True, input="", timeout=12)
        assert p.returncode == 0, p.stderr
        return json.loads(p.stdout)

    return invoke, env


@pytest.fixture
def hub(client):
    invoke, _ = client
    try:
        invoke("supervisor", "start", "--workers", "1")
        eventually(lambda: invoke("supervisor", "status")["running"], True)
        yield invoke
    finally:
        invoke("supervisor", "stop")
        eventually(lambda: invoke("supervisor", "status")["running"], False)


def submit(hub, prompt, timeout=10, durable=False, priority=0):
    args = ["tasks", "submit", "--platform", "openjarvis", "--approve", "--timeout", str(timeout),
            "--priority", str(priority)]
    if durable:
        args.append("--persist-payload")
    return hub(*args, prompt)["id"]


def test_cross_terminal_cancel_preserves_other_processes(hub, tmp_path):
    import fcntl

    unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        active = submit(hub, "wait for synthetic-example-42", timeout=20)
        calls = tmp_path / "calls"
        eventually(lambda: calls.exists() and calls.stat().st_size > 0, True)
        queued = submit(hub, "compare books")
        states = {row["id"]: row["state"] for row in hub("tasks", "list")}
        assert states[active] == "running" and states[queued] == "queued"
        for task_id in (queued, active):
            hub("tasks", "cancel", task_id)
            eventually(lambda: hub("tasks", "show", task_id)["state"], "cancelled")
            assert hub("tasks", "cancel", task_id)["state"] == "cancelled"
        # The fake runner holds this lock until it actually exits.
        with calls.open() as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            assert stream.read().splitlines() == ["started"]
        assert unrelated.poll() is None
    finally:
        unrelated.terminate()
        unrelated.wait(timeout=5)


def test_timeout_releases_worker_and_history_is_private(hub, tmp_path):
    timed = submit(hub, "wait for synthetic-example-42", timeout=1)
    eventually(lambda: hub("tasks", "show", timed)["state"], "timed_out")
    done = submit(hub, "compare tools synthetic-example-42")
    eventually(lambda: hub("tasks", "show", done)["state"], "succeeded")
    assert hub("tasks", "cancel", done)["state"] == "succeeded"
    assert (tmp_path / "calls").read_text().splitlines() == ["started", "started"]
    for path in (tmp_path / "state").rglob("*"):
        if path.is_file():
            content = path.read_bytes()
            assert b"synthetic-example-42" not in content
            assert b"synthetic-provider-response" not in content


def test_abrupt_supervisor_exit_does_not_replay(client, tmp_path):
    import fcntl
    hub, env = client
    (tmp_path / "state" / "supervisor").mkdir(parents=True, mode=0o700)
    with subprocess.Popen([sys.executable, "-m", "jarvis_hub.supervisor", "1"],
                          env=env, cwd=tmp_path) as owner:
        try:
            eventually(lambda: hub("supervisor", "status")["running"], True)
            first = submit(hub, "wait for shutdown")
            calls = tmp_path / "calls"
            eventually(lambda: calls.exists() and calls.stat().st_size > 0, True)
            second = submit(hub, "compare books")
        finally:
            owner.kill()
            owner.wait(timeout=5)

    def released():
        with calls.open() as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except BlockingIOError:
                return False

    eventually(released, True)
    assert hub("tasks", "show", first)["state"] == "interrupted"
    assert hub("tasks", "show", second)["state"] == "blocked"
    try:
        hub("supervisor", "start")
        assert hub("tasks", "show", first)["state"] == "interrupted"
        assert hub("tasks", "show", second)["state"] == "blocked"
        assert hub("supervisor", "status")["active"] == 0
        assert calls.read_text().splitlines() == ["started"]
    finally:
        hub("supervisor", "stop")


def test_opt_in_durable_queue_recovers_only_unstarted_work(client, tmp_path):
    import fcntl
    hub, env = client
    (tmp_path / "state" / "supervisor").mkdir(parents=True, mode=0o700)
    with subprocess.Popen([sys.executable, "-m", "jarvis_hub.supervisor", "1"],
                          env=env, cwd=tmp_path) as owner:
        try:
            eventually(lambda: hub("supervisor", "status")["running"], True)
            first = submit(hub, "wait for shutdown")
            calls = tmp_path / "calls"
            eventually(lambda: calls.exists() and calls.stat().st_size > 0, True)
            second = submit(hub, "compare durable-example-72", durable=True, priority=7)
            db_file = tmp_path / "state" / "ecosystem.db"
            assert hub("tasks", "show", second)["state"] == "queued"
            assert hub("tasks", "show", second)["priority"] == 7
            assert db_file.exists()
            import sqlite3
            with sqlite3.connect(db_file) as conn:
                stored = conn.execute("SELECT payload_json FROM task_payloads WHERE task_id=?", (second,)).fetchone()
            assert stored is not None and "durable-example-72" in stored[0]
            assert db_file.stat().st_mode & 0o077 == 0
        finally:
            owner.kill()
            owner.wait(timeout=5)

    def released():
        with calls.open() as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except BlockingIOError:
                return False

    eventually(released, True)
    assert hub("tasks", "show", first)["state"] == "interrupted"
    assert hub("tasks", "show", second)["state"] == "queued"
    assert hub("tasks", "show", second)["priority"] == 7
    try:
        hub("supervisor", "start")
        eventually(lambda: hub("tasks", "show", second)["state"], "succeeded")
        assert hub("tasks", "show", first)["state"] == "interrupted"
        assert calls.read_text().splitlines() == ["started", "started"]
        with sqlite3.connect(db_file) as conn:
            assert conn.execute("SELECT COUNT(*) FROM task_payloads WHERE task_id=?", (second,)).fetchone()[0] == 0
    finally:
        hub("supervisor", "stop")


def test_submission_policy_and_changed_limits(hub, client, tmp_path):
    _, env = client
    for options, enabled in [([], "1"), (["--approve"], "0"), (["--approve", "--timeout", "0"], "1")]:
        result = subprocess.run([sys.executable, "-m", "jarvis_hub", "tasks", "submit",
                                 "--platform", "openjarvis", *options, "compare tools"],
                                env=dict(env, JARVIS_HUB_ALLOW_RUN=enabled), cwd=tmp_path,
                                capture_output=True, timeout=5)
        assert result.returncode != 0
    private = subprocess.run([sys.executable, "-m", "jarvis_hub", "tasks", "submit",
                              "--platform", "openjarvis", "--approve", "--persist-payload",
                              "fix confidential code case42"], env=env, cwd=tmp_path,
                             capture_output=True, timeout=5)
    assert private.returncode != 0
    assert hub("tasks", "list") == []
    assert not (tmp_path / "state" / "supervisor" / "payloads.json").exists()
    assert not (tmp_path / "calls").exists()


def test_higher_priority_queued_task_runs_first(client, tmp_path):
    hub, _ = client
    order = tmp_path / "priority-order"
    (tmp_path / "jarvis").write_text(
        f"#!{sys.executable}\nimport sys,time\n"
        f"prompt=sys.argv[-1]\n"
        f"if prompt.startswith('wait'):\n time.sleep(30)\n"
        f"else:\n open({str(order)!r},'a').write(prompt+'\\n')\n")
    try:
        hub("supervisor", "start")
        blocker = submit(hub, "wait for priority scheduler")
        eventually(lambda: hub("tasks", "show", blocker)["state"], "running")
        low = submit(hub, "low-priority-example", priority=1)
        high = submit(hub, "high-priority-example", priority=9)
        assert hub("tasks", "show", high)["priority"] == 9
        assert hub("tasks", "show", low)["priority"] == 1
        hub("tasks", "cancel", blocker)
        eventually(lambda: hub("tasks", "show", low)["state"], "succeeded")
        eventually(lambda: hub("tasks", "show", high)["state"], "succeeded")
        assert order.read_text().splitlines() == ["high-priority-example", "low-priority-example"]
    finally:
        hub("supervisor", "stop")


def test_same_workspace_waits_and_changed_provider_blocks(client, tmp_path):
    hub, _ = client
    try:
        hub("supervisor", "start", "--workers", "2")
        first = submit(hub, "wait for review")
        eventually(lambda: (tmp_path / "calls").exists(), True)
        second = submit(hub, "compare tools")
        assert hub("tasks", "show", second)["state"] == "queued"
        health = hub("supervisor", "status")
        assert health["utilization"] == 0.5 and health["queued"] == 1
        with (tmp_path / "jarvis").open("a") as executable:
            executable.write("\n# changed provider\n")
        hub("tasks", "cancel", first)
        eventually(lambda: hub("tasks", "show", second)["state"], "blocked")
        report = hub("tasks", "watch", second)
        assert report["queue_seconds"] >= 0 and report["execution_seconds"] >= 0
        assert [e["state"] for e in report["events"]] == [
            "submitted", "approved", "queued", "running", "blocked"]
        assert (tmp_path / "calls").read_text().splitlines() == ["started"]
    finally:
        hub("supervisor", "stop")


def test_graceful_stop_cancels_pending_and_active(client, tmp_path):
    hub, _ = client
    try:
        hub("supervisor", "start")
        first = submit(hub, "wait for stop")
        eventually(lambda: (tmp_path / "calls").exists(), True)
        second = submit(hub, "compare books")
    finally:
        hub("supervisor", "stop")
    assert [hub("tasks", "show", key)["state"] for key in (first, second)] == ["cancelled"] * 2
    assert (tmp_path / "calls").read_text().splitlines() == ["started"]


def test_history_failure_preserves_unknown_format(tmp_path):
    from jarvis_hub import supervisor
    folder = supervisor.directory()
    folder.mkdir(mode=0o700)
    path = folder / "history.json"
    data = b'{"version":3,"tasks":[]}'
    path.write_bytes(data)
    path.chmod(0o600)
    with pytest.raises(ValueError, match="Invalid supervisor history"):
        supervisor.Queue(1)
    assert path.read_bytes() == data


@pytest.mark.skipif(os.name != "posix", reason="POSIX metadata permissions are required")
def test_history_rejects_permissive_file_and_symlink(tmp_path):
    from jarvis_hub import supervisor
    folder = supervisor.directory()
    folder.mkdir(parents=True, mode=0o700)
    path = folder / "history.json"
    data = b'{"version":3,"tasks":[]}'
    path.write_bytes(data)
    path.chmod(0o644)
    with pytest.raises(ValueError, match="Invalid supervisor history"):
        supervisor.history()
    assert path.read_bytes() == data

    path.unlink()
    target = folder / "history-backup.json"
    target.write_bytes(data)
    target.chmod(0o600)
    path.symlink_to(target.name)
    with pytest.raises(ValueError, match="Invalid supervisor history"):
        supervisor.history()
    assert target.read_bytes() == data
    assert path.is_symlink()


def test_terminal_history_is_saved_after_durable_payload_cleanup(tmp_path):
    from jarvis_hub import db, supervisor
    queue = supervisor.Queue(1)
    try:
        task_id, _ = db.create_task(
            queue.conn,
            kind="background",
            platform="openjarvis",
            state="running",
            digest="0" * 64,
            timeout=120,
            durable_payload={"task": "private queued prompt", "cwd": str(tmp_path)},
            initial_events=("submitted", "approved", "queued", "running"),
        )
        queue._refresh()
        row = next(r for r in queue.rows if r["id"] == task_id)
        assert task_id in queue.payloads
        queue.move(row, "succeeded")
        assert task_id not in queue.payloads
        assert db.get_task(queue.conn, task_id)["state"] == "succeeded"
        assert db.list_durable_payloads(queue.conn) == {}
    finally:
        queue.close()


def test_history_v1_migrates_to_v2_with_default_priority(tmp_path):
    from jarvis_hub import db, supervisor
    task_id = str(uuid.uuid4())
    states = ["submitted", "approved", "queued", "running", "succeeded"]
    events = [{"state": state, "at": float(index + 1)} for index, state in enumerate(states)]
    row = {"id": task_id, "platform": "openjarvis", "state": "succeeded",
           "created_at": 1.0, "updated_at": 5.0, "events": events, "timeout": 120}
    folder = supervisor.directory()
    folder.mkdir(parents=True, mode=0o700)
    path = folder / "history.json"
    path.write_text(json.dumps({"version": 1, "tasks": [row]}))
    path.chmod(0o600)
    assert supervisor.history()[0]["priority"] == 0
    queue = supervisor.Queue(1)
    try:
        assert queue.rows[0]["priority"] == 0
        assert db.get_task(queue.conn, task_id)["priority"] == 0
    finally:
        queue.close()


def test_pre_priority_durable_payload_migrates_without_losing_queued_work(tmp_path):
    from jarvis_hub import db, supervisor
    task_id = str(uuid.uuid4())
    events = [{"state": state, "at": float(index + 1)}
              for index, state in enumerate(("submitted", "approved", "queued"))]
    row = {"id": task_id, "platform": "openjarvis", "state": "queued",
           "created_at": 1.0, "updated_at": 3.0, "events": events, "timeout": 120}
    request = {"op": "submit", "platform": "openjarvis", "approve": True, "task": "compare tools",
               "cwd": str(tmp_path), "timeout": 120, "binding": "0" * 64, "durable": True}
    folder = supervisor.directory()
    folder.mkdir(parents=True, mode=0o700)
    history_path = folder / "history.json"
    history_path.write_text(json.dumps({"version": 1, "tasks": [row]}))
    history_path.chmod(0o600)
    payload_path = folder / "payloads.json"
    payload_path.write_text(json.dumps({"version": 1, "payloads": {task_id: request}}))
    payload_path.chmod(0o600)
    queue = supervisor.Queue(1)
    try:
        assert queue.pending[task_id]["priority"] == 0
        assert queue.rows[0]["priority"] == 0
        assert db.list_durable_payloads(queue.conn)[task_id]["priority"] == 0
    finally:
        queue.close()


@pytest.mark.parametrize(("version", "include_priority"), [(1, True), (2, False)])
def test_durable_payload_schema_version_requires_exact_shape(tmp_path, monkeypatch, version, include_priority):
    from jarvis_hub import supervisor
    monkeypatch.setenv("JARVIS_HUB_HOME", str(tmp_path / "state"))
    folder = supervisor.directory()
    folder.mkdir(parents=True, mode=0o700)
    task_id = str(uuid.uuid4())
    request = {"op": "submit", "platform": "openjarvis", "approve": True, "task": "compare tools",
               "cwd": str(tmp_path), "timeout": 120, "binding": "0" * 64, "durable": True}
    if include_priority:
        request["priority"] = 0
    path = folder / "payloads.json"
    original = json.dumps({"version": version, "payloads": {task_id: request}}).encode()
    path.write_bytes(original)
    path.chmod(0o600)
    with pytest.raises(ValueError, match="Invalid durable queue payloads"):
        supervisor._load_payloads()
    assert path.read_bytes() == original


def test_malformed_durable_payloads_fail_closed_and_are_preserved(tmp_path, monkeypatch):
    from jarvis_hub import supervisor
    folder = supervisor.directory()
    folder.mkdir(parents=True, mode=0o700)
    path = folder / "payloads.json"
    data = b'{"version":3,"payloads":{}}'
    path.write_bytes(data)
    with pytest.raises(ValueError, match="Invalid durable queue payloads"):
        supervisor.Queue(1)
    assert path.read_bytes() == data


def test_durable_payload_permissions_fail_closed(tmp_path):
    from jarvis_hub import supervisor
    folder = supervisor.directory()
    folder.mkdir(parents=True, mode=0o700)
    path = folder / "payloads.json"
    data = b'{"version":1,"payloads":{}}'
    path.write_bytes(data)
    path.chmod(0o644)
    with pytest.raises(ValueError, match="Invalid durable queue payloads"):
        supervisor.Queue(1)
    assert path.read_bytes() == data


def test_provider_launcher_exit_stops_its_remaining_process_group(client, tmp_path):
    hub, env = client
    marker = tmp_path / "orphan"
    child = f"import time; time.sleep(1); open({str(marker)!r}, 'w').close()"
    (tmp_path / "jarvis").write_text(
        f"#!{sys.executable}\nimport subprocess,sys\n"
        f"subprocess.Popen([sys.executable,'-c',{child!r}])\n")
    try:
        hub("supervisor", "start")
        task_id = submit(hub, "compare tools")
        eventually(lambda: hub("tasks", "show", task_id)["state"], "succeeded")
        time.sleep(1.2)
        assert not marker.exists()
    finally:
        hub("supervisor", "stop")


def test_workflow_cancel_from_second_cli_stops_active_provider(client, tmp_path):
    hub, env = client
    marker = tmp_path / "workflow-provider-started"
    (tmp_path / "jarvis").write_text(
        f"#!{sys.executable}\nimport os,sys,time\n"
        f"if sys.argv[-1].startswith('compare tools'):\n"
        f" open({str(marker)!r},'w').write(str(os.getpid()))\n"
        f" while True: time.sleep(0.05)\n"
        "print('synthetic-provider-response')\n")
    (tmp_path / "jarvis").chmod(0o700)
    runner = subprocess.Popen(
        [sys.executable, "-m", "jarvis_hub", "workflow", "--execute", "--json",
         "compare tools", "implement parser"], cwd=tmp_path, env=env,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        runner.stdin.write("yes\n")
        runner.stdin.close()
        runner.stdin = None
        eventually(marker.exists, True)
        workflow_rows = hub("workflows", "list")
        eventually(lambda: hub("workflows", "list")[0]["state"], "running")
        workflow_id = workflow_rows[0]["id"]
        response = hub("workflows", "cancel", workflow_id)
        assert response["state"] == "cancelling"
        stdout, stderr = runner.communicate(timeout=12)
        assert runner.returncode == 1, stderr
        report = json.loads(stdout)
        assert report["workflow_id"] == workflow_id
        assert report["steps"][0]["status"] == "cancelled"
        assert hub("workflows", "show", workflow_id)["state"] == "cancelled"
        task_id = report["steps"][0]["task_id"]
        task = next(row for row in hub("tasks", "list") if row["id"] == task_id)
        assert task["state"] == "cancelled"
    finally:
        if runner.poll() is None:
            runner.kill()
            runner.wait(timeout=5)


def test_foreground_cancel_from_second_terminal_without_daemon(client, tmp_path):
    hub, env = client
    with subprocess.Popen([sys.executable, "-m", "jarvis_hub", "run", "--platform", "openjarvis",
                           "--yes", "--timeout", "8", "wait for cancellation"],
                          cwd=tmp_path, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as owner:
        eventually(lambda: (tmp_path / "calls").exists(), True)
        row, = hub("tasks", "list")
        assert row["state"] == "running"
        assert hub("tasks", "cancel", row["id"])["cancellation_requested"]
        owner.communicate(timeout=4)
        assert owner.returncode == 1
        assert hub("tasks", "cancel", row["id"])["state"] == "cancelled"
        assert not hub("supervisor", "status")["running"]


def test_durable_task_stays_queued_while_previous_worker_drains(hub, tmp_path, monkeypatch):
    from jarvis_hub.workspace import workspace_lock

    monkeypatch.setenv("JARVIS_HUB_HOME", str(tmp_path / "state"))
    with workspace_lock(tmp_path):
        tid = submit(hub, "compare available tools", durable=True)
        for _ in range(3):
            assert hub("tasks", "show", tid)["state"] == "queued"
        assert not (tmp_path / "calls").exists()
    eventually(lambda: hub("tasks", "show", tid)["state"], "succeeded")
    assert (tmp_path / "calls").read_text().splitlines() == ["started"]
