"""Cross-process workspace coordination without installed providers."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from jarvis_hub import cli, mcp_server, supervisor, worker
from jarvis_hub.dispatch import build_plan, run_plan
from jarvis_hub.storage import LockBusy
from jarvis_hub.workspace import workspace_lock


pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX flock ownership")


@pytest.fixture
def workspaces(tmp_path, monkeypatch):
    parent = tmp_path / "project"
    child = parent / "src"
    sibling = parent / "docs"
    child.mkdir(parents=True)
    sibling.mkdir()
    binary = tmp_path / "jarvis"
    binary.write_text(f"""#!{sys.executable}
import os, sys, time
from pathlib import Path
Path('called').touch()
if sys.argv[-1] == 'wait':
    time.sleep(20)
if sys.argv[-1] == 'orphan':
    Path('provider.pid').write_text(str(os.getpid()))
    time.sleep(20)
print('ok')
""")
    binary.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    return parent, child, sibling


def test_workspace_lock_detects_overlap_in_both_directions(workspaces, tmp_path):
    parent, child, sibling = workspaces
    alias = tmp_path / "alias"
    alias.symlink_to(child)
    with workspace_lock(alias):
        for other in (parent, child, alias):
            with pytest.raises(LockBusy), workspace_lock(other):
                pytest.fail("overlapping lease")
        with workspace_lock(sibling):
            pass
    with workspace_lock(parent):
        with pytest.raises(LockBusy), workspace_lock(alias):
            pytest.fail("descendant lease")


def test_foreground_conflict_prevents_cli_and_mcp_launch(workspaces, capsys):
    parent, child, _ = workspaces
    plan = build_plan("openjarvis", "test", str(child))
    with workspace_lock(parent):
        result = run_plan(plan)
        assert not result.ok and result.error_code == "workspace_busy" and result.exit_code is None
        assert cli.main(["run", "--platform", "openjarvis", "--yes", "--cwd", str(child), "test"]) == 1
        assert "overlapping workspace" in capsys.readouterr().err
        reply = mcp_server.call_tool("platform_run", {
            "task": "test", "platform": "openjarvis", "cwd": str(child), "confirm": True})
        assert reply["isError"] and "overlapping workspace" in reply["content"][0]["text"]
        assert not (child / "called").exists()
    assert run_plan(plan, timeout=5).ok


def _worker(cwd, task="wait"):
    request = dict(approve=True, platform="openjarvis", cwd=str(cwd), task=task, timeout=30)
    request["binding"] = worker.validate(request)[1]
    proc = subprocess.Popen(supervisor._module("worker"), stdin=subprocess.PIPE)
    proc.stdin.write(json.dumps(request).encode() + b"\n")
    proc.stdin.flush()
    return proc


def test_supervised_worker_blocks_overlapping_foreground_until_cancelled(workspaces):
    parent, child, sibling = workspaces
    with _worker(child) as proc:
        deadline = time.monotonic() + 5
        while not (child / "called").exists():
            assert proc.poll() is None and time.monotonic() < deadline
            time.sleep(0.01)
        plan = build_plan("openjarvis", "test", str(parent))
        assert run_plan(plan).error_code == "workspace_busy"
        assert not (parent / "called").exists()
        # A free workspace is not enough: one inference at a time, so the sibling queues behind the worker.
        queued = run_plan(build_plan("openjarvis", "test", str(sibling)), timeout=1)
        assert queued.error_code == "execution_timeout" and "waiting for the model" in queued.note
        assert not (sibling / "called").exists()
        proc.stdin.close()
        assert proc.wait(timeout=5) == 2
    assert run_plan(build_plan("openjarvis", "test", str(sibling)), timeout=5).ok
    assert run_plan(plan, timeout=5).ok


def test_supervised_worker_refuses_conflicting_parent(workspaces):
    parent, child, _ = workspaces
    with workspace_lock(child), _worker(parent) as proc:
        assert proc.wait(timeout=5) == 4  # supervisor maps this to blocked
    assert not (parent / "called").exists()


def test_workspace_lock_files_are_private_and_reject_symlinks(workspaces, tmp_path):
    parent, _, _ = workspaces
    with workspace_lock(parent):
        pass
    folder = tmp_path / "workspace-locks"
    assert folder.stat().st_mode & 0o077 == 0
    locks = list(folder.glob("*.lock"))
    assert locks and all(path.stat().st_mode & 0o077 == 0 and not path.read_bytes() for path in locks)
    target = tmp_path / "other"
    target.write_text("unchanged")
    locks[0].unlink()
    locks[0].symlink_to(target)
    result = run_plan(build_plan("openjarvis", "test", str(parent)))
    assert not result.ok and not (parent / "called").exists()
    assert target.read_text() == "unchanged"


def test_lock_directory_symlink_does_not_modify_target(workspaces, tmp_path):
    parent, _, _ = workspaces
    target = tmp_path / "other"
    target.mkdir(mode=0o700)
    (tmp_path / "workspace-locks").symlink_to(target)
    assert not run_plan(build_plan("openjarvis", "test", str(parent))).ok
    assert not list(target.iterdir()) and not (parent / "called").exists()


def test_failed_partial_lease_releases_ancestor_locks(workspaces):
    parent, child, _ = workspaces
    with workspace_lock(child):
        with pytest.raises(LockBusy), workspace_lock(child):
            pytest.fail("duplicate lease")
    with workspace_lock(parent):
        pass


def test_workdir_replacement_during_acquisition_refuses_launch(workspaces, monkeypatch):
    import fcntl

    _, child, _ = workspaces
    original = fcntl.flock

    def replace(fd, mode):
        original(fd, mode)
        if mode & fcntl.LOCK_EX:
            child.rename(child.with_name("moved"))
            child.mkdir()

    monkeypatch.setattr(fcntl, "flock", replace)
    result = run_plan(build_plan("openjarvis", "test", str(child)))
    assert not result.ok and not (child / "called").exists()


def test_cancellation_during_lock_prevents_launch(workspaces):
    parent, _, _ = workspaces
    plan = build_plan("openjarvis", "test", str(parent))
    checks = iter([False, True])
    plan.cancelled = lambda: next(checks, True)
    assert run_plan(plan).cancelled
    assert not (parent / "called").exists()


@pytest.mark.parametrize("launcher", ["foreground", "worker"])
def test_hard_killed_launcher_keeps_workspace_excluded_until_provider_exits(
        workspaces, tmp_path, monkeypatch, launcher):
    parent, _, _ = workspaces
    plan = build_plan("openjarvis", "orphan", str(parent))
    if launcher == "worker":
        proc = _worker(parent, "orphan")
    else:
        source = str(Path(__file__).resolve().parents[1] / "src")
        code = (f"import sys; sys.path.insert(0, {source!r}); "
                "from jarvis_hub.dispatch import build_plan, run_plan; "
                f"run_plan(build_plan('openjarvis', 'orphan', {str(parent)!r}), timeout=30)")
        proc = subprocess.Popen([sys.executable, "-c", code], cwd=parent)
    provider_pid = None
    try:
        deadline = time.monotonic() + 5
        pidfile = parent / "provider.pid"
        while not pidfile.exists():
            assert proc.poll() is None and time.monotonic() < deadline
            time.sleep(0.01)
        provider_pid = int(pidfile.read_text())
        proc.kill()
        proc.wait(timeout=5)
        assert run_plan(plan).error_code == "workspace_busy"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        if provider_pid is not None:
            try:
                os.killpg(provider_pid, 9)
            except ProcessLookupError:
                pass
    deadline = time.monotonic() + 5
    while True:
        try:
            with workspace_lock(parent):
                break
        except LockBusy:
            assert time.monotonic() < deadline
            time.sleep(0.01)
