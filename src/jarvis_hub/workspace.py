"""Canonical workspace path validation, overlap detection, and isolation locks."""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from jarvis_hub.storage import LockBusy, default_state_dir, ensure_private_dir, writer_lock


def canonical_path(path: str | Path) -> Path:
    """Resolve symlinks and relative segments into a canonical absolute Path."""
    raw = os.fspath(path)
    if not raw or "\0" in raw:
        raise ValueError("Invalid workspace path.")
    resolved = Path(os.path.realpath(os.path.abspath(raw)))
    if not resolved.is_dir():
        raise ValueError(f"Workspace directory does not exist: {resolved}")
    return resolved


def paths_overlap(a: str | Path, b: str | Path) -> bool:
    """Return True if canonical paths are identical or one contains the other."""
    ca = canonical_path(a)
    cb = canonical_path(b)
    return ca == cb or ca.is_relative_to(cb) or cb.is_relative_to(ca)


def is_within_allowed(path: str | Path, allowed_roots: tuple[str | Path, ...]) -> bool:
    if not allowed_roots:
        return True
    target = canonical_path(path)
    return any(target == (root := canonical_path(r)) or target.is_relative_to(root) for r in allowed_roots)


def lock_path_for(path: str | Path) -> Path:
    canonical = str(canonical_path(path))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]
    return default_state_dir().expanduser().absolute() / "workspace-locks" / f"{digest}.lock"


@dataclass
class WorkspaceLease:
    step_number: int
    requested_path: Path
    effective_path: Path
    isolation_mode: str
    read_only: bool = False
    is_worktree: bool = False


class WorkspaceCoordinator:
    """Coordinates exclusive workspace locks and optional isolated git worktrees."""

    def __init__(self, isolation_mode: str = "exclusive_lock") -> None:
        if isolation_mode not in ("exclusive_lock", "worktree"):
            raise ValueError(f"Unsupported workspace isolation mode: {isolation_mode}")
        self.isolation_mode = isolation_mode
        self._active: dict[int, WorkspaceLease] = {}
        self._locks: dict[int, object] = {}

    def conflicts(self, path: str | Path, *, read_only: bool = False) -> bool:
        target = canonical_path(path)
        for lease in self._active.values():
            if lease.is_worktree:
                continue
            if lease.effective_path == target or lease.effective_path.is_relative_to(target) or target.is_relative_to(lease.effective_path):
                if not (read_only and lease.read_only):
                    return True
        return False

    def acquire(self, step_number: int, path: str | Path, *, read_only: bool = False) -> WorkspaceLease:
        req = canonical_path(path)
        if self.isolation_mode == "worktree" and not read_only:
            wt = self._create_worktree(req, step_number)
            lease = WorkspaceLease(
                step_number=step_number,
                requested_path=req,
                effective_path=wt,
                isolation_mode=self.isolation_mode,
                read_only=False,
                is_worktree=True,
            )
            self._active[step_number] = lease
            return lease

        if self.conflicts(req, read_only=read_only):
            raise LockBusy(f"Workspace {req} overlaps an active step workspace.")
        lock_file = lock_path_for(req)
        ctx = writer_lock(lock_file, wait=0)
        ctx.__enter__()
        lease = WorkspaceLease(
            step_number=step_number,
            requested_path=req,
            effective_path=req,
            isolation_mode=self.isolation_mode,
            read_only=read_only,
            is_worktree=False,
        )
        self._active[step_number] = lease
        self._locks[step_number] = ctx
        return lease

    def release(self, step_number: int, *, cleanup_worktree: bool = False) -> None:
        lease = self._active.pop(step_number, None)
        ctx = self._locks.pop(step_number, None)
        if ctx is not None:
            ctx.__exit__(None, None, None)
        if cleanup_worktree and lease and lease.is_worktree:
            self._remove_worktree(lease.requested_path, lease.effective_path)

    def _create_worktree(self, repo_dir: Path, step_number: int) -> Path:
        root_proc = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=10,
        )
        if root_proc.returncode != 0:
            raise ValueError(f"Worktree isolation requires a git repository: {repo_dir}")
        wt_base = default_state_dir().expanduser().absolute() / "worktrees"
        ensure_private_dir(wt_base)
        wt_dir = wt_base / f"step-{step_number}-{uuid.uuid4().hex[:8]}"
        add_proc = subprocess.run(
            ["git", "-C", str(repo_dir), "worktree", "add", "--detach", str(wt_dir), "HEAD"],
            capture_output=True, text=True, timeout=20,
        )
        if add_proc.returncode != 0:
            raise ValueError(f"Could not create isolated git worktree: {add_proc.stderr.strip()}")
        return canonical_path(wt_dir)

    @staticmethod
    def _remove_worktree(repo_dir: Path, wt_dir: Path) -> None:
        subprocess.run(
            ["git", "-C", str(repo_dir), "worktree", "remove", "--force", str(wt_dir)],
            capture_output=True, text=True, timeout=20,
        )
        if wt_dir.exists():
            shutil.rmtree(wt_dir, ignore_errors=True)


@contextmanager
def leased_workspace(path: str | Path, step_number: int = 1, isolation_mode: str = "exclusive_lock") -> Iterator[WorkspaceLease]:
    coord = WorkspaceCoordinator(isolation_mode=isolation_mode)
    lease = coord.acquire(step_number, path)
    try:
        yield lease
    finally:
        coord.release(step_number, cleanup_worktree=False)
