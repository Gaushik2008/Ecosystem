"""Small local JSON files with exclusive writer locks and atomic replacement."""

import errno
import json
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


def default_state_dir() -> Path:
    return Path(os.environ.get("JARVIS_HUB_HOME") or Path.home() / ".jarvis-hub").expanduser()


class LockBusy(OSError):
    """A concurrent process holds the requested lock."""


def ensure_private_dir(path: Path) -> None:
    base = default_state_dir().expanduser().absolute()
    if not base.exists():
        base.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name == "posix":
            os.chmod(base, 0o700)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "posix" and path.expanduser().absolute().is_relative_to(base):
        os.chmod(path, 0o700)


@contextmanager
def writer_lock(path: Path, *, wait: float = 0):
    ensure_private_dir(path.parent)
    with path.open("a+b") as handle:
        deadline = time.monotonic() + wait
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EAGAIN, errno.EACCES, errno.EDEADLK):
                    raise
                if time.monotonic() >= deadline:
                    raise LockBusy(f"Cannot lock {path}. Another operation may be running.") from exc
                time.sleep(0.01)
        yield  # Closing the file releases the OS lock, including after a crash.


def save_json(path: Path, data: dict) -> None:
    ensure_private_dir(path.parent)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as f:
        tmp = Path(f.name)
        try:
            json.dump(data, f, indent=2, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
