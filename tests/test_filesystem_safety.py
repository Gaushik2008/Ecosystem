"""Regression tests for descriptor-relative file access and no-clobber writes."""
import os
import threading
from pathlib import Path

import pytest

from jarvis_hub.computer_use import filesystem, paths
from jarvis_hub.computer_use.contracts import ToolContext, ToolError

pytestmark = pytest.mark.skipif(not paths._descriptor_paths_supported(),
                               reason="POSIX directory descriptor support required")


def context():
    stop = threading.Event()
    return ToolContext("test", stop, lambda *args: None, lambda *args: None, stop.is_set)


def test_read_rejects_symlink_ancestor(tmp_path):
    approved = tmp_path / "approved"
    approved.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "file.txt").write_text("unapproved")
    approved.rmdir()
    approved.symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(ToolError, match="symlink"):
        paths.safe_open_read(approved / "file.txt")


def test_read_rejects_final_symlink(tmp_path):
    target = tmp_path / "target.txt"
    target.write_text("unapproved")
    link = tmp_path / "link.txt"
    link.symlink_to(target)
    with pytest.raises(ToolError, match="symlink"):
        paths.safe_open_read(link)


def test_read_refuses_fifo_without_waiting(tmp_path):
    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)
    with pytest.raises(ToolError, match="regular"):
        paths.safe_open_read(fifo)


def test_approved_creation_does_not_clobber_late_file(tmp_path, monkeypatch):
    dst = tmp_path / "new.txt"
    prepared = filesystem._prepare_create({"path": str(dst), "content": "approved"})
    real_link = os.link

    def competing_link(*args, **kwargs):
        dst.write_text("concurrent owner's file")
        return real_link(*args, **kwargs)

    monkeypatch.setattr(os, "link", competing_link)
    with pytest.raises(ToolError) as exc:
        filesystem._exec_create(prepared, context())
    assert exc.value.code == "conflict"
    assert dst.read_text() == "concurrent owner's file"
    assert list(tmp_path.glob(".ecosystem-*")) == []


def test_approved_overwrite_cannot_become_create(tmp_path):
    dst = tmp_path / "existing.txt"
    dst.write_text("original")
    prepared = filesystem._prepare_create(
        {"path": str(dst), "content": "replacement", "overwrite": True})
    dst.unlink()
    with pytest.raises(ToolError) as exc:
        filesystem._exec_create(prepared, context())
    assert exc.value.code == "conflict"
    assert not dst.exists()


def test_atomic_write_rechecks_expected_content(tmp_path):
    dst = tmp_path / "existing.txt"
    dst.write_text("newer content")
    expected = filesystem.sha256_bytes(b"original")
    with pytest.raises(ToolError) as exc:
        filesystem._atomic_write(dst, b"replacement", expected_sha=expected)
    assert exc.value.code == "conflict"
    assert dst.read_text() == "newer content"
    assert list(tmp_path.glob(".ecosystem-*")) == []


def test_ancestor_swap_during_publication_is_not_followed(tmp_path, monkeypatch):
    parent = tmp_path / "approved"
    parent.mkdir()
    other = tmp_path / "outside"
    other.mkdir()
    moved = tmp_path / "original-parent"
    dst = parent / "new.txt"
    prepared = filesystem._prepare_create({"path": str(dst), "content": "approved"})
    real_fsync = os.fsync

    def swap_parent(fd):
        real_fsync(fd)
        parent.rename(moved)
        parent.symlink_to(other, target_is_directory=True)

    monkeypatch.setattr(os, "fsync", swap_parent)
    with pytest.raises(ToolError):
        filesystem._exec_create(prepared, context())
    assert not (other / "new.txt").exists()
    assert not (moved / "new.txt").exists()
    assert list(moved.glob(".ecosystem-*")) == []


def test_legal_create_and_edit_preserve_content(tmp_path):
    dst = tmp_path / "notes.txt"
    op = filesystem._prepare_create({"path": str(dst), "content": "before"})
    filesystem._exec_create(op, context())
    assert dst.read_text() == "before"
    dst.chmod(0o640)
    op = filesystem._prepare_edit({"path": str(dst), "old_text": "before", "new_text": "after"})
    filesystem._exec_edit(op, context())
    assert dst.read_text() == "after"
    assert dst.stat().st_mode & 0o777 == 0o640
