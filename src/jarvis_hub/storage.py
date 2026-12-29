"""Small local JSON files with exclusive writer locks and atomic replacement."""

import errno
import json
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


ENCRYPTED_FSTYPES = frozenset({
    "fuse.gocryptfs", "fuse.cryfs", "fuse.encfs", "fuse.securefs", "fuse.tomb",
    "ecryptfs",
})
_TRUTHY = frozenset({"1", "true", "yes", "on"})
_FALSY = frozenset({"", "0", "false", "no", "off"})


def default_state_dir() -> Path:
    return Path(os.environ.get("JARVIS_HUB_HOME") or Path.home() / ".jarvis-hub").expanduser()


class LockBusy(OSError):
    """A concurrent process holds the requested lock."""


class StorageGuardError(RuntimeError):
    """Encrypted-at-rest storage is required, but the state path is not encrypted."""


def require_encrypted() -> bool:
    raw = os.environ.get("JARVIS_HUB_REQUIRE_ENCRYPTED_STORAGE", "").strip().lower()
    if raw in _TRUTHY:
        return True
    if raw in _FALSY:
        return False
    raise StorageGuardError(
        "JARVIS_HUB_REQUIRE_ENCRYPTED_STORAGE must be 1/true/yes/on or 0/false/no/off; refusing an ambiguous storage policy.")


def _unescape_mount(value: str) -> str:
    return (value.replace("\\040", " ").replace("\\011", "\t").replace("\\012", "\n")
            .replace("\\134", "\\"))


def encrypted_mount_for(path, *, mountinfo: str | None = None) -> dict | None:
    """The longest covering encrypted mount from Linux mountinfo, or None.

    Only real mounted encrypted filesystems count. A marker file or a directory name containing
    'encrypted' is deliberately not enough; other platforms cannot be verified here and fail closed.
    """
    try:
        target = str(Path(path).expanduser().resolve(strict=False))
    except (OSError, RuntimeError):
        return None
    if mountinfo is None:
        try:
            mountinfo = Path("/proc/self/mountinfo").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
    best = None
    for line in mountinfo.splitlines():
        fields = line.split()
        if "-" not in fields:
            continue
        sep = fields.index("-")
        if len(fields) <= sep + 1 or sep < 5:
            continue
        fstype = fields[sep + 1]
        if fstype not in ENCRYPTED_FSTYPES:
            continue
        mount = _unescape_mount(fields[4])
        if target == mount or target.startswith(mount.rstrip("/") + "/"):
            if best is None or len(mount) > len(best["mount"]):
                best = {"mount": mount, "fstype": fstype, "source": _unescape_mount(fields[sep + 2])
                        if len(fields) > sep + 2 else ""}
    return best


def _state_entries(base: Path) -> list[str]:
    try:
        entries = sorted(base.iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    out = []
    for entry in entries:
        if entry.name.endswith(".lock") or entry.name.startswith("."):
            continue
        out.append(entry.name + ("/" if entry.is_dir() else ""))
    return out[:200]


def storage_info(path=None) -> dict:
    """Read-only storage policy report. No directories or files are created."""
    base = Path(path).expanduser().absolute() if path is not None else default_state_dir().expanduser().absolute()
    required = require_encrypted()
    mount = encrypted_mount_for(base)
    encrypted = mount is not None
    entries = _state_entries(base)
    blocked = required and not encrypted
    return {
        "required": required,
        "path": str(base),
        "encrypted": encrypted,
        "fstype": mount["fstype"] if mount else None,
        "mount": mount["mount"] if mount else None,
        "plaintext_files": entries,
        "legacy_plaintext": bool(entries) and not encrypted,
        "blocked": blocked,
        "recovery_required": blocked and bool(entries),
        "safe": not blocked,
        "supported_filesystems": sorted(ENCRYPTED_FSTYPES),
    }


def assert_storage_safe(path=None) -> None:
    """Fail closed before any read/write when encrypted storage is required but not mounted."""
    if not require_encrypted():
        return
    base = Path(path).expanduser().absolute() if path is not None else default_state_dir().expanduser().absolute()
    if encrypted_mount_for(base) is None:
        raise StorageGuardError(
            "Encrypted storage is required (JARVIS_HUB_REQUIRE_ENCRYPTED_STORAGE=1), but the state "
            "directory is not on a supported encrypted mount (for example gocryptfs). Refusing to "
            "create or open unencrypted state. Existing files were not modified. Run "
            "`jarvis-hub storage-check` for a reviewed, non-destructive recovery plan.")


def recovery_plan() -> dict:
    """A reviewed manual migration plan. This function never moves, deletes or creates files."""
    info = storage_info()
    mount = info["mount"] or "/path/to/gocryptfs/mount"
    steps = [
        "Stop JARVIS, the dashboard, the desktop app and any process using the state directory.",
        f"Create and unlock a gocryptfs mount (for example `gocryptfs -init <cipherdir>` then "
        f"`gocryptfs <cipherdir> {mount}`). Keep the passphrase out of shell history if possible.",
        f"Copy the legacy plaintext state read-only from {info['path']} into {mount} with permissions "
        "preserved (`cp -a`), while no JARVIS process is running.",
        "Verify file counts, sizes and `jarvis-hub storage-check --json` against the encrypted mount, "
        "then run the test suite/startup check pointed at the new location.",
        "Rename the old plaintext directory to a backup (for example `.plaintext-backup`), do not "
        "delete it until the encrypted copy has been verified and backed up securely.",
        f"Set JARVIS_HUB_HOME={mount} and JARVIS_HUB_REQUIRE_ENCRYPTED_STORAGE=1, restart, and run "
        "`jarvis-hub storage-check` again. Remove the plaintext backup only after your own review.",
    ]
    return {"automatic": False, "destructive": False, "state": info, "steps": steps}


def ensure_private_dir(path: Path) -> None:
    assert_storage_safe(path)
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
