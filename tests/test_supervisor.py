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


def submit(hub, prompt, timeout=10):
    return hub("tasks", "submit", "--platform", "openjarvis", "--approve",
               "--timeout", str(timeout), prompt)["id"]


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
    try:
        hub("supervisor", "start")
        assert hub("tasks", "show", first)["state"] == "interrupted"
        assert hub("tasks", "show", second)["state"] == "blocked"
        assert hub("supervisor", "status")["active"] == 0
        assert calls.read_text().splitlines() == ["started"]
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
    assert hub("tasks", "list") == []
    assert not (tmp_path / "calls").exists()
