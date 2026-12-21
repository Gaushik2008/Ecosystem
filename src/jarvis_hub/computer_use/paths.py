"""Canonical path handling and protected path policy for computer-use tools."""
from __future__ import annotations

import os
import stat
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Optional

from jarvis_hub.computer_use.contracts import ToolError, sha256_bytes
from jarvis_hub.computer_use.audit import computer_use_dir

_WRITE_PROTECTED = ("/etc", "/usr", "/bin", "/sbin", "/lib", "/lib64", "/boot",
                    "/proc", "/sys", "/dev", "/root")
_READ_PROTECTED = ("/proc/kcore", "/proc/self/mem", "/dev/mem", "/dev/kmem",
                   "/etc/shadow", "/etc/gshadow", "/etc/sudoers")


def _base_dir() -> str:
    try:
        from jarvis_hub import preferences
        cwd = preferences.resolve_cwd(None)
        if cwd and os.path.isdir(cwd):
            return cwd
    except Exception:
        pass
    return os.getcwd()


def resolve_path(raw: Any, *, field: str = "path", base: Optional[str] = None) -> Path:
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 4096:
        raise ToolError("invalid_arguments", f"{field}: a file path is required.")
    if "\x00" in raw or any((not c.isprintable()) and c not in "\t" for c in raw):
        raise ToolError("invalid_arguments", f"{field}: path contains control characters.")
    expanded = os.path.expanduser(raw)
    if not os.path.isabs(expanded):
        expanded = os.path.join(base or _base_dir(), expanded)
    try:
        resolved = os.path.realpath(expanded)
    except (OSError, ValueError):
        raise ToolError("invalid_arguments", f"{field}: path cannot be resolved.") from None
    if not resolved:
        raise ToolError("invalid_arguments", f"{field}: path cannot be resolved.")
    return Path(resolved)


def _under(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:
        return False


def check_read_allowed(path: Path) -> None:
    text = str(path)
    for root in _READ_PROTECTED:
        if text == root or _under(text, root):
            raise ToolError("permission_denied", "Access to this credential or kernel path is blocked.",
                            status=403)
    home = os.path.realpath(os.path.expanduser("~"))
    ssh = os.path.join(home, ".ssh")
    if _under(text, ssh):
        name = os.path.basename(text)
        if name.startswith("id_") or name in ("authorized_keys", "config", "known_hosts"):
            raise ToolError("permission_denied", "Credential files in ~/.ssh are blocked.", status=403)
    if _under(text, os.path.join(home, ".gnupg")):
        raise ToolError("permission_denied", "Credential files in ~/.gnupg are blocked.", status=403)
    name = os.path.basename(text)
    if name in ("Login Data", "Login Data For Account", "Cookies", "Network Persistent State"):
        raise ToolError("permission_denied", "Browser credential databases are blocked.", status=403)


def check_write_allowed(path: Path) -> None:
    text = str(path)
    if text == "/" or text == os.path.realpath(os.path.expanduser("~")):
        raise ToolError("permission_denied", "Refusing to modify this protected location.", status=403)
    for root in _WRITE_PROTECTED:
        if _under(text, root):
            raise ToolError("permission_denied", f"Writes under {root} are blocked.", status=403)
    audit_root = str(computer_use_dir())
    if _under(text, audit_root):
        raise ToolError("permission_denied", "Computer-use state and audit files are protected.", status=403)
    check_read_allowed(path)


def ensure_regular_file(path: Path, *, field: str = "path") -> os.stat_result:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise ToolError("not_found", f"{field}: file does not exist.", status=404) from None
    except OSError as exc:
        raise ToolError("permission_denied", f"{field}: cannot inspect file: {exc.strerror}", status=403) from None
    if stat.S_ISLNK(st.st_mode):
        raise ToolError("permission_denied", f"{field}: symlinks are not allowed.", status=403)
    if not stat.S_ISREG(st.st_mode):
        raise ToolError("invalid_arguments", f"{field}: not a regular file.")
    return st


def ensure_directory(path: Path, *, field: str = "path", must_exist: bool = True) -> None:
    if path.exists() or path.is_symlink():
        try:
            st = os.lstat(path)
        except OSError as exc:
            raise ToolError("permission_denied", f"{field}: cannot inspect directory: {exc.strerror}",
                            status=403) from None
        if stat.S_ISLNK(st.st_mode):
            raise ToolError("permission_denied", f"{field}: symlinks are not allowed.", status=403)
        if not stat.S_ISDIR(st.st_mode):
            raise ToolError("invalid_arguments", f"{field}: not a directory.")
    elif must_exist:
        raise ToolError("not_found", f"{field}: directory does not exist.", status=404)


def _descriptor_paths_supported() -> bool:
    return (os.name == "posix" and hasattr(os, "O_NOFOLLOW")
            and hasattr(os, "O_DIRECTORY") and os.open in os.supports_dir_fd)


@contextmanager
def open_directory_no_symlinks(path: Path):
    """Pin a canonical directory with descriptor-relative, no-follow traversal.

    Directory descriptors prevent an ancestor symlink swap from redirecting
    a subsequent relative open. Fail closed on unsupported hosts.
    """
    if not _descriptor_paths_supported():
        raise ToolError("unsupported", "Secure directory traversal is not available on this host.",
                        status=501)
    if not path.is_absolute() or ".." in path.parts:
        raise ToolError("invalid_arguments", "Expected an absolute canonical directory.")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = None
    try:
        fd = os.open(path.anchor, flags)
        for part in path.parts[1:]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
    except FileNotFoundError:
        if fd is not None:
            os.close(fd)
        raise ToolError("not_found", "Directory does not exist.", status=404) from None
    except OSError:
        if fd is not None:
            os.close(fd)
        raise ToolError("permission_denied", "Directory is inaccessible or contains a symlink.",
                        status=403) from None
    try:
        yield fd
    finally:
        os.close(fd)


def open_regular_at(parent_fd: int, name: str):
    """Open a regular file without following links or blocking on a FIFO."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
    try:
        prior = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        if stat.S_ISLNK(prior.st_mode):
            raise ToolError("permission_denied", "File is a symlink.", status=403)
        if not stat.S_ISREG(prior.st_mode):
            raise ToolError("invalid_arguments", "Not a regular file.")
        fd = os.open(name, flags, dir_fd=parent_fd)
    except FileNotFoundError:
        raise ToolError("not_found", "File does not exist.", status=404) from None
    except OSError:
        raise ToolError("permission_denied", "File is inaccessible or a symlink.", status=403) from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ToolError("invalid_arguments", "Not a regular file.")
        if (prior.st_dev, prior.st_ino) != (st.st_dev, st.st_ino):
            raise ToolError("conflict", "File changed during open.", status=409)
        return fd, st
    except BaseException:
        os.close(fd)
        raise


def safe_open_read(path: Path):
    """Open a canonical regular file via a pinned, no-follow parent directory."""
    check_read_allowed(path)
    with open_directory_no_symlinks(path.parent) as parent_fd:
        return open_regular_at(parent_fd, path.name)


def read_bytes_safe(path: Path, *, max_bytes: int = 1024 * 1024) -> bytes:
    fd, st = safe_open_read(path)
    try:
        if st.st_size > max_bytes:
            raise ToolError("too_large", f"File exceeds the {max_bytes} byte analysis limit.")
        chunks = []
        remaining = max_bytes + 1
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        data = b"".join(chunks)
        if len(data) > max_bytes:
            raise ToolError("too_large", f"File exceeds the {max_bytes} byte analysis limit.")
        return data
    finally:
        os.close(fd)


def file_sha256(path: Path) -> str:
    return sha256_bytes(read_bytes_safe(path, max_bytes=16 * 1024 * 1024))
