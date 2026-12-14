import io
import json
from contextlib import redirect_stdout
import os
import sys
import threading

import pytest

from jarvis_hub import checkpoints, cli, router
from jarvis_hub.dispatch import RunResult

pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX ownership required")


@pytest.fixture
def graph(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    monkeypatch.setattr(router, "default_probes", lambda: {"openjarvis": lambda: True})
    monkeypatch.setattr("jarvis_hub.delegate.sdk_ready", lambda: False)
    monkeypatch.setattr("jarvis_hub.policy.shutil.which", lambda name: sys.executable)
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("unapproved prompt"))
    dirs = [tmp_path / name for name in ("a", "b", "c")]
    for folder in dirs:
        folder.mkdir()
    paths = [str(folder.resolve()) for folder in dirs]
    path = tmp_path / "policy.json"
    policy = dict(version=2, max_workers=2, provider_limit=2, max_steps=3, max_seconds=360,
                  max_retries=0, providers=["openjarvis"], categories=["coding"],
                  directories=paths, network="allow", sensitivity="public", fallback=False,
                  workspaces=paths, priorities=[0, 1, 9])
    args = ["workflow", "--json", "--policy", str(path), "--depends-on", "3=1,2",
            "implement a", "implement b", "implement c"]

    def run(runner, code=0, **changes):
        path.write_text(json.dumps(dict(policy, **changes)))
        monkeypatch.setattr(cli, "run_plan", runner)
        assert cli.main(args) == 0
        scope = json.loads(capsys.readouterr().out)["approval_scope"]
        assert cli.main(args + ["--execute", "--approve-scope", scope]) == code
        if code == 130:
            return
        report = json.loads(capsys.readouterr().out)
        saved, = checkpoints.public_rows(report["workflow_id"])
        assert report["state"] == saved["state"]
        assert [s["status"] for s in report["steps"]] == [s["status"] for s in saved["steps"]]
        return report
    return run, paths


def test_parallel_fan_in_and_priority(graph):
    run, _ = graph
    barrier = threading.Barrier(2, timeout=5)
    finished = []

    def runner(plan, **kwargs):
        name = plan.argv[-1][-1]
        if name == "c":
            assert sorted(finished) == ["a", "b"]
        else:
            barrier.wait()
        finished.append(name)
        return RunResult(True, "done")

    report = run(runner)
    assert report["submission_order"] == [2, 1, 3]
    assert report["state"] == "succeeded"
    assert sorted(finished) == ["a", "b", "c"]


@pytest.mark.parametrize("limit", ["provider_limit", "max_workers", "overlap"])
def test_conflicts_and_limits_serialize(graph, limit):
    run, dirs = graph
    order = []
    lock = threading.Lock()

    def runner(plan, **kwargs):
        assert lock.acquire(blocking=False)
        try:
            order.append(plan.argv[-1][-1])
            threading.Event().wait(0.04)
        finally:
            lock.release()
        return RunResult(True, "done")

    options = {limit: 1} if limit != "overlap" else {"workspaces": [dirs[0], dirs[0], dirs[2]]}
    run(runner, **options)
    assert order == ["b", "a", "c"]


def test_failure_drains_sibling_before_terminal(graph, monkeypatch):
    run, _ = graph
    recorded = threading.Event()
    original = checkpoints.checkpoint

    def record(wid, step, status, *args, **kwargs):
        accepted = original(wid, step, status, *args, **kwargs)
        if status == "failed":
            recorded.set()
        return accepted

    monkeypatch.setattr(checkpoints, "checkpoint", record)
    barrier = threading.Barrier(2, timeout=5)

    def runner(plan, **kwargs):
        barrier.wait()
        if plan.argv[-1].endswith("a"):
            return RunResult(False, "")
        assert recorded.wait(5)
        assert checkpoints.public_rows()[0]["state"] == "running"
        return RunResult(True, "done")

    report = run(runner, 1)
    assert report["state"] == "failed"
    assert [s["status"] for s in report["steps"]] == ["failed", "succeeded", "blocked"]


def test_cancellation_propagates_to_every_live_task(graph):
    run, _ = graph
    barrier = threading.Barrier(2, timeout=5)
    cancelled = threading.Event()

    def runner(plan, **kwargs):
        barrier.wait()
        if plan.argv[-1].endswith("a"):
            wid = checkpoints.public_rows()[0]["id"]
            with redirect_stdout(io.StringIO()):
                assert cli.main(["workflows", "cancel", wid]) == 0
            cancelled.set()
        assert cancelled.wait(5)
        assert plan.cancelled()
        return RunResult(False, "", cancelled=True)

    report = run(runner, 1)
    assert report["state"] == "cancelled"
    assert all(s["status"] == "cancelled" for s in report["steps"])


def test_cancellation_before_dispatch_prevents_launch(graph, monkeypatch):
    run, _ = graph
    from jarvis_hub import scheduler
    original = scheduler.execute

    def cancel(wid, *args):
        with redirect_stdout(io.StringIO()):
            assert cli.main(["workflows", "cancel", wid]) == 0
        return original(wid, *args)

    monkeypatch.setattr(scheduler, "execute", cancel)
    report = run(lambda *_a, **_k: pytest.fail("launched after cancellation"), 1)
    assert report["state"] == "cancelled"


def test_worker_loss_never_replays_from_serial_resume(graph):
    run, _ = graph
    calls = []

    def crash(plan, **kwargs):
        calls.append(plan.argv[-1])
        raise SystemExit(5)

    with pytest.raises(SystemExit):
        run(crash, provider_limit=1)
    row, = checkpoints.public_rows()
    assert row["state"] == "interrupted"
    assert cli.main(["workflows", "resume", row["id"], "--retry-reviewed",
                     "--depends-on", "3=1,2", "implement a", "implement b", "implement c"]) == 1
    assert calls == ["implement b"]


def test_interrupt_signals_workers_before_pool_shutdown(graph, monkeypatch):
    from jarvis_hub import scheduler
    run, _ = graph
    started = threading.Event()
    stopped = threading.Event()

    def interrupt(*args, **kwargs):
        assert started.wait(5)
        raise KeyboardInterrupt

    def runner(plan, **kwargs):
        started.set()
        for _ in range(200):
            if plan.cancelled():
                stopped.set()
                return RunResult(False, "", cancelled=True)
            stopped.wait(0.01)
        pytest.fail("worker was never signalled")

    monkeypatch.setattr(scheduler, "wait", interrupt)
    run(runner, 130, provider_limit=1)
    assert stopped.is_set()
    assert checkpoints.public_rows()[0]["state"] == "cancelled"


def test_marker_failure_does_not_prevent_other_signals(graph, monkeypatch):
    from jarvis_hub import tasks
    run, _ = graph
    barrier = threading.Barrier(2, timeout=5)
    signals = []
    done = threading.Event()

    def signal(task_id):
        signals.append(task_id)
        if len(signals) == 1:
            raise OSError
        return {}

    def runner(plan, **kwargs):
        barrier.wait()
        if plan.argv[-1].endswith("a"):
            wid = checkpoints.public_rows()[0]["id"]
            with pytest.raises(ValueError, match="cancellation"):
                checkpoints.request_cancel(wid)
            assert len(set(signals)) == 2
            checkpoints.request_cancel(wid)
            assert signals[:2] == signals[2:]
            done.set()
        assert done.wait(5)
        return RunResult(False, "", cancelled=True)

    monkeypatch.setattr(tasks, "request_cancel", signal)
    run(runner, 1)


@pytest.mark.parametrize("failure,expected", [
    ("workspace_busy", 3), ("task_failure", 1), ("execution_timeout", 1),
    ("unknown_failure", 1), ("provider_unavailable", 1),
])
def test_retries_only_prelaunch_conflict(graph, monkeypatch, failure, expected):
    from jarvis_hub import db, metrics
    run, _ = graph
    calls = []
    monkeypatch.setattr(cli.random, "uniform", lambda *_: 0.1)

    def runner(plan, **kwargs):
        calls.append(plan.argv[-1])
        return RunResult(False, "workspace_busy", error_code=failure)

    report = run(runner, 1, provider_limit=1, max_retries=2)
    assert calls == ["implement b"] * expected
    assert metrics.snapshot()["retry_events"] == expected - 1
    with db.connect(read_only=True) as conn:
        tid = report["steps"][1]["task_id"]
        assert db.get_task(conn, tid)["failure_class"] == failure
        rows = conn.execute("SELECT detail_json FROM runtime_events WHERE category='retry' ORDER BY id")
        assert [json.loads(r[0])["delay_ms"] for r in rows] == [100, 200][:expected - 1]


def test_retries_stop_on_policy_revocation(graph, tmp_path):
    run, _ = graph
    calls = []

    def runner(plan, **kwargs):
        calls.append(plan.argv[-1])
        (tmp_path / "policy.json").unlink()
        return RunResult(False, "", error_code="workspace_busy")

    run(runner, 1, provider_limit=1, max_retries=2)
    assert calls == ["implement b"]


def test_retry_then_success_preserves_dependencies(graph):
    run, _ = graph
    calls = []

    def runner(plan, **kwargs):
        calls.append(plan.argv[-1][-1])
        if len(calls) == 1:
            return RunResult(False, "", error_code="workspace_busy")
        return RunResult(True, "done")

    run(runner, provider_limit=1, max_retries=1)
    assert calls == ["b", "b", "a", "c"]
