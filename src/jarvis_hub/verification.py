"""Verify a trusted, relative output path while the caller owns the workspace."""
from __future__ import annotations

import hashlib
import os
import stat
from contextlib import ExitStack

MAX_BYTES = 8 * 1024 * 1024


class VerificationError(ValueError):
    """Only fixed reason labels may cross the reporting boundary."""


def validate_path(value: str) -> str:
    if (os.name != "posix" or not isinstance(value, str) or not value.isprintable()
            or len(value.encode("utf-8")) > 512 or "\\" in value or ":" in value
            or value.count("/") >= 32 or any(p in {"", ".", ".."} for p in value.split("/"))):
        raise VerificationError("unsafe")
    return value


def _identity(info):
    return info.st_dev, info.st_ino


def _metadata(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise VerificationError("unsafe")
    if info.st_size > MAX_BYTES:
        raise VerificationError("too_large")
    return _identity(info), info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _read(root, path, expected_root):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    parts = validate_path(path).split("/")
    with ExitStack() as stack:
        def open_at(name, parent, *, directory=False):
            fd = os.open(name, flags | (os.O_DIRECTORY if directory else 0), dir_fd=parent)
            stack.callback(os.close, fd)
            return fd

        parent = open_at(root, None, directory=True)
        workspace = _identity(os.fstat(parent))
        if expected_root is not None and workspace != expected_root:
            raise VerificationError("unstable")
        chain = [(None, root, workspace)]
        for part in parts[:-1]:
            try:
                child = open_at(part, parent, directory=True)
            except FileNotFoundError:
                return workspace, None
            chain.append((parent, part, _identity(os.fstat(child))))
            parent = child

        name = parts[-1]
        try:
            info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            return workspace, None
        before = _metadata(info)
        fd = open_at(name, parent)
        if _metadata(os.fstat(fd)) != before:
            raise VerificationError("unstable")
        digest = hashlib.sha256()
        size = 0
        while chunk := os.read(fd, min(65536, MAX_BYTES + 1 - size)):
            size += len(chunk)
            if size > MAX_BYTES:
                raise VerificationError("too_large")
            digest.update(chunk)
        # A writer may replace the file or a parent while the descriptor stays valid.
        if (size != info.st_size or _metadata(os.fstat(fd)) != before
                or _metadata(os.stat(name, dir_fd=parent, follow_symlinks=False)) != before):
            raise VerificationError("unstable")
        for base, component, identity in reversed(chain):
            current = os.stat(component, dir_fd=base, follow_symlinks=False)
            if not stat.S_ISDIR(current.st_mode) or _identity(current) != identity:
                raise VerificationError("unstable")
        return workspace, {"sha256": digest.hexdigest(), "size_bytes": size}


def _snapshot(root, path, expected_root=None):
    try:
        return _read(root, path, expected_root)
    except (OSError, NotImplementedError, AttributeError):
        raise VerificationError("unsafe") from None


class ArtifactCheck:
    def __init__(self, root: str, path: str):
        self.root = root
        self.path = path
        self.workspace, self.before = _snapshot(root, path)

    def verify(self) -> dict:
        _, after = _snapshot(self.root, self.path, self.workspace)
        if after is None:
            raise VerificationError("missing")
        if not after["size_bytes"]:
            raise VerificationError("empty")
        if after == self.before:
            raise VerificationError("unchanged")
        return {"status": "passed", **after}
