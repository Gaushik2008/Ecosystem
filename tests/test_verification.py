import hashlib
import os
import sys

import pytest

from jarvis_hub import verification
from jarvis_hub.dispatch import LaunchPlan, run_plan
from jarvis_hub.storage import LockBusy
from jarvis_hub.workspace import workspace_lock

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Requires POSIX directory descriptors")


def run(root, path, code):
    script = "from pathlib import Path; import os; " + code
    plan = LaunchPlan("test", "headless", [sys.executable, "-c", script],
                      cwd=str(root), expected_artifact=path)
    return run_plan(plan, timeout=5)


def failed(result, reason, *, launched=True):
    assert not result.ok and result.error_code == "verification_failed"
    assert result.verification == {"status": "failed", "reason": reason}
    assert result.exit_code == (0 if launched else None)
    assert result.output == ""


@pytest.mark.parametrize("existing", [False, True])
def test_artifact_evidence_under_lock(tmp_path, monkeypatch, existing):
    if existing:
        (tmp_path / "out").mkdir()
        (tmp_path / "out/result").write_bytes(b"old")
    checks = []
    read = verification._read

    def under_lock(*args):
        with pytest.raises(LockBusy), workspace_lock(tmp_path):
            pytest.fail("workspace released during verification")
        checks.append(True)
        return read(*args)

    monkeypatch.setattr(verification, "_read", under_lock)
    result = run(tmp_path, "out/result", "Path('out').mkdir(exist_ok=True); Path('out/result').write_bytes(b'new')")
    assert checks == [True, True]
    assert result.ok and result.exit_code == 0
    assert result.verification == {
        "status": "passed", "size_bytes": 3, "sha256": hashlib.sha256(b"new").hexdigest()}


@pytest.mark.parametrize("path", ["", ".", "..", "../out", "/absolute", "a//b", "a/./b", "a/../b",
                                  "a/", "C:/out", "a\\out", "a\0b", "a\nb", "x/" * 32 + "f",
                                  "é" * 257, True, []])
def test_unsafe_path_blocks_launch(tmp_path, path):
    failed(run(tmp_path, path, "Path('started').touch()"), "unsafe", launched=False)
    assert not (tmp_path / "started").exists()


@pytest.mark.parametrize("kind", ["leaf_symlink", "parent_symlink", "hardlink", "fifo", "directory"])
def test_unsafe_existing_artifact_blocks_launch(tmp_path, kind):
    source = tmp_path / "source"
    source.write_bytes(b"private")
    target = tmp_path / "out"
    if kind == "leaf_symlink":
        target.symlink_to(source)
    elif kind == "parent_symlink":
        target.symlink_to(tmp_path, target_is_directory=True)
    elif kind == "hardlink":
        os.link(source, target)
    elif kind == "fifo":
        os.mkfifo(target)
    else:
        target.mkdir()
    path = "out/source" if kind == "parent_symlink" else "out"
    failed(run(tmp_path, path, "Path('started').touch()"), "unsafe", launched=False)
    assert not (tmp_path / "started").exists()


@pytest.mark.parametrize("code,reason", [
    ("print('verification passed')", "missing"),
    ("Path('out').touch()", "empty"),
    ("Path('out').symlink_to('source')", "unsafe"),
    ("os.link('source','out')", "unsafe"),
    ("os.mkfifo('out')", "unsafe"),
    ("Path('out').mkdir()", "unsafe"),
    ("Path('out').write_bytes(b'12345')", "too_large"),
])
def test_successful_provider_cannot_forge_evidence(tmp_path, code, reason, monkeypatch):
    monkeypatch.setattr(verification, "MAX_BYTES", 4)
    (tmp_path / "source").write_bytes(b"data")
    failed(run(tmp_path, "out", code), reason)


def test_replacing_file_with_same_bytes_is_not_progress(tmp_path):
    (tmp_path / "out").write_bytes(b"same")
    failed(run(tmp_path, "out", "Path('new').write_bytes(b'same'); os.replace('new','out')"), "unchanged")


def test_directory_replacement_during_hash_is_rejected(tmp_path, monkeypatch):
    folder = tmp_path / "artifacts"
    folder.mkdir()
    (folder / "result").write_bytes(b"data")
    read = os.read

    def swap(fd, size):
        result = read(fd, size)
        if result:
            folder.rename(tmp_path / "moved")
            folder.mkdir()
        return result

    monkeypatch.setattr(verification.os, "read", swap)
    with pytest.raises(verification.VerificationError, match="unstable"):
        verification.ArtifactCheck(str(tmp_path.resolve()), "artifacts/result")


def test_provider_failure_preserved(tmp_path):
    result = run(tmp_path, "out", "Path('out').write_bytes(b'valid'); raise SystemExit(7)")
    assert not result.ok and result.error_code == "task_failure"
    assert result.verification is None and result.exit_code == 7


def test_verification_optional_and_visible_in_plan(tmp_path):
    result = run(tmp_path, None, "pass")
    assert result.ok and result.verification is None
    plan = LaunchPlan("test", "headless")
    assert "expected_artifact" not in plan.to_dict()
    plan.expected_artifact = "out/file"
    assert plan.to_dict()["expected_artifact"] == "out/file"
    assert "out/file" in plan.describe()
