"""Nonblocking POSIX workspace ownership shared by foreground and supervised runs."""
from __future__ import annotations

import errno
import os
import stat
from contextlib import ExitStack, contextmanager
from pathlib import Path

from jarvis_hub.storage import LockBusy, default_state_dir


def _lock_directory(stack: ExitStack) -> int:
    home = default_state_dir()
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open(home, flags)
    stack.callback(os.close, parent)
    _check_private(parent)
    try:
        os.mkdir("workspace-locks", 0o700, dir_fd=parent)
    except FileExistsError:
        pass
    folder = os.open("workspace-locks", flags, dir_fd=parent)
    stack.callback(os.close, folder)
    _check_private(folder)
    return folder


def _check_private(fd: int) -> None:
    info = os.fstat(fd)
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Workspace lock storage must be private and owned by this user.")


def _identity(path: Path) -> tuple[int, int]:
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError("Workspace must be a directory.")
    return info.st_dev, info.st_ino


@contextmanager
def workspace_lock(cwd: str | Path, *, inherited_fds: list[int] | None = None):
    """Hold shared locks on ancestors and an exclusive lock on the target.

    Never unlink a lock file. Another process could still hold its inode.
    Closing the descriptors also releases partially acquired chains on error.
    """
    if os.name != "posix":
        yield str(cwd)
        return
    import fcntl

    target = Path(cwd).resolve(strict=True)
    chain = [*reversed(target.parents), target]
    identities = [_identity(path) for path in chain]
    with ExitStack() as stack:
        folder = _lock_directory(stack)
        for path, (device, inode) in zip(chain, identities):
            fd = os.open(f"{device:x}-{inode:x}.lock",
                         os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                         0o600, dir_fd=folder)
            stack.callback(os.close, fd)
            if inherited_fds is not None:
                inherited_fds.append(fd)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Expected a regular workspace lock file.")
            _check_private(fd)
            mode = fcntl.LOCK_EX if path == target else fcntl.LOCK_SH
            try:
                fcntl.flock(fd, mode | fcntl.LOCK_NB)
            except OSError as exc:
                if exc.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                    raise LockBusy("An overlapping workspace is already in use.") from exc
                raise
        if Path(cwd).resolve(strict=True) != target or [_identity(path) for path in chain] != identities:
            raise ValueError("Workspace changed during lock acquisition.")
        yield str(target)
