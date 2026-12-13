"""Exercise the installed CLI boundary with a disposable local OpenJarvis stand-in."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time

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


def submit(hub, prompt, timeout=10, durable=False):
    args = ["tasks", "submit", "--platform", "openjarvis", "--approve", "--timeout", str(timeout)]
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
            second = submit(hub, "compare durable-example-72", durable=True)
            payload_file = tmp_path / "state" / "supervisor" / "payloads.json"
            assert hub("tasks", "show", second)["state"] == "queued"
            assert payload_file.exists()
            assert b"durable-example-72" in payload_file.read_bytes()
            assert payload_file.stat().st_mode & 0o077 == 0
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
    try:
        hub("supervisor", "start")
        eventually(lambda: hub("tasks", "show", second)["state"], "succeeded")
        assert hub("tasks", "show", first)["state"] == "interrupted"
        assert calls.read_text().splitlines() == ["started", "started"]
        assert not payload_file.exists()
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
    data = b'{"version":2,"tasks":[]}'
    path.write_bytes(data)
    with pytest.raises(ValueError, match="Invalid supervisor history"):
        supervisor.Queue(1)
    assert path.read_bytes() == data


def test_malformed_durable_payloads_fail_closed_and_are_preserved(tmp_path, monkeypatch):
    from jarvis_hub import supervisor
    folder = supervisor.directory()
    folder.mkdir(parents=True, mode=0o700)
    path = folder / "payloads.json"
    data = b'{"version":2,"payloads":{}}'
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
