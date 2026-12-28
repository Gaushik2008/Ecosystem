"""Task-scoped authorization; never derived from model output or a screen."""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat

from .contracts import ToolError, build_prepared, validate_schema, sha256_bytes
from .paths import check_read_allowed, check_write_allowed, open_directory_no_symlinks, open_regular_at

MODES = {"manual", "smart", "unattended"}
READ_ONLY = {"system.info", "system.models", "desktop.capabilities"}
FILES = {"filesystem.list", "filesystem.read", "filesystem.create"}
REPORTS = {".txt", ".md", ".csv", ".json"}
TEXT = REPORTS | {".log", ".py", ".js", ".ts", ".html", ".css", ".java", ".c", ".cpp", ".tsv"}
SENSITIVE = re.compile(r"password|passwd|credential|secret|token|api[_-]?key|id_rsa|private[_-]?key", re.I)


def denied(message):
    return ToolError("permission_denied", message, status=403)


def safe_name(name):
    return bool(name and not name.startswith(".") and not SENSITIVE.search(name)
                and all(c.isprintable() for c in name) and "\\" not in name)


@dataclass(frozen=True)
class TaskPolicy:
    mode: str = "manual"
    root: str | None = None
    identity: tuple | None = None

    @classmethod
    def grant(cls, mode="manual", workspace=None, confirmed=False):
        if not isinstance(mode, str) or mode not in MODES:
            raise ToolError("invalid_arguments", "Unknown execution mode.")
        if mode == "manual":
            return cls()
        if confirmed is not True:
            raise denied("Explicit task scope authorization is required.")
        if workspace is None or workspace == "":
            if mode == "unattended":
                raise denied("Choose a dedicated existing workspace folder.")
            return cls(mode)
        if not isinstance(workspace, str) or len(workspace) > 4096:
            raise denied("Invalid workspace folder.")
        raw = os.path.expanduser(workspace)
        root = Path(raw)
        home = Path.home()
        if (not root.is_absolute() or str(root) != raw or
                len(root.parts) < 3 or root == home or root in home.parents or
                any(not safe_name(p) for p in root.parts[1:])):
            raise denied("Select a specific, non-hidden, absolute workspace folder.")
        check_write_allowed(root)
        with open_directory_no_symlinks(root) as fd:
            info = os.fstat(fd)
            if info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise denied("Workspace must be owned by the current user and not group/world writable.")
            return cls(mode, str(root), (info.st_dev, info.st_ino))

    def prepare(self, engine, plan):
        if self.mode == "manual":
            return None
        name, args = plan["tool"], plan["arguments"]
        if name in READ_ONLY:
            op = engine.prepare(name, args)
            return op if not op.mutating else None
        if not self.root or name not in FILES:
            return None
        tool = engine.get(name)
        validate_schema(tool.input_schema, args, "$")
        root = Path(self.root)
        raw = args["path"]
        candidate = Path(raw)
        if raw == "." and name == "filesystem.list":
            candidate = root
        elif str(candidate) != raw or ".." in candidate.parts:
            return None
        elif not candidate.is_absolute():
            candidate = root / candidate
        if name == "filesystem.list":
            if candidate != root:
                return None
        elif candidate.parent != root or not safe_name(candidate.name):
            return None
        elif candidate.suffix.lower() not in (REPORTS if name == "filesystem.create" else TEXT):
            return None
        if name == "filesystem.create" and (args.get("overwrite", False) or len(args["content"].encode()) > 12000):
            return None
        check_read_allowed(candidate)
        if name == "filesystem.create":
            check_write_allowed(candidate)
        normalized = {**args, "path": str(candidate)}
        scope = {"task_policy": {"root": self.root, "identity": list(self.identity)},
                 "path": str(candidate), "operation": name}
        return build_prepared(name, normalized, scope, f"{name} within {root}",
                              tool.capability, tool.risk, tool.mutating)


def execute_folder(op, ctx):
    """Descriptor-relative operations cannot escape the originally granted directory."""
    grant = op.scope["task_policy"]
    root, path = Path(grant["root"]), Path(op.arguments["path"])
    if op.tool not in FILES or (path != root if op.tool == "filesystem.list" else
                              path.parent != root or not safe_name(path.name)):
        raise denied("Operation outside task scope.")
    with open_directory_no_symlinks(root) as fd:
        info = os.fstat(fd)
        if [info.st_dev, info.st_ino] != grant["identity"] or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise denied("Authorized workspace changed.")
        if ctx.cancelled():
            raise ToolError("cancelled", "Task stopped.")
        if op.tool == "filesystem.list":
            entries = []
            with os.scandir(fd) as it:
                for index, entry in enumerate(it):
                    if index >= 500 or ctx.cancelled():
                        break
                    if not safe_name(entry.name) or Path(entry.name).suffix.lower() not in TEXT:
                        continue
                    st = entry.stat(follow_symlinks=False)
                    if stat.S_ISREG(st.st_mode) and st.st_nlink == 1:
                        entries.append({"name": entry.name, "size_bytes": st.st_size})
            return {"entries": entries, "path": str(root), "untrusted_names": True}
        if op.tool == "filesystem.read":
            if path.suffix.lower() not in TEXT:
                raise denied("Not an authorized text type.")
            file_fd, st = open_regular_at(fd, path.name)
            try:
                if st.st_nlink != 1:
                    raise denied("Hard-linked files are excluded from automatic tasks.")
                limit = min(op.arguments.get("max_bytes", 12000), 12000)
                raw = b""
                while len(raw) <= limit:
                    if ctx.cancelled():
                        raise ToolError("cancelled", "Task stopped.")
                    chunk = os.read(file_fd, limit + 1 - len(raw))
                    if not chunk:
                        break
                    raw += chunk
                after = os.fstat(file_fd)
                if (after.st_nlink != 1 or after.st_size != st.st_size or
                        after.st_mtime_ns != st.st_mtime_ns or after.st_ctime_ns != st.st_ctime_ns):
                    raise denied("File changed during read.")
            finally:
                os.close(file_fd)
            if len(raw) > limit or b"\0" in raw:
                raise denied("File is too large or binary for automatic reading.")
            try:
                content = raw.decode("utf-8")
            except UnicodeDecodeError:
                raise denied("Only UTF-8 text is authorized.") from None
            return {"path": str(path), "content": content, "sha256": sha256_bytes(raw),
                    "read_bytes": len(raw), "truncated": False, "untrusted_content": True}
        if path.suffix.lower() not in REPORTS or op.arguments.get("overwrite", False):
            raise denied("Only creation of new report files is authorized.")
        data = op.arguments["content"].encode()
        if len(data) > 12000:
            raise denied("Report exceeds automatic write limit.")
        # Publish complete bytes atomically with a descriptor-relative hard link.
        import uuid
        temporary = ".jarvis-task-" + uuid.uuid4().hex
        out = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        try:
            with os.fdopen(out, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if ctx.cancelled():
                raise ToolError("cancelled", "Task stopped.")
            try:
                os.link(temporary, path.name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
            except FileExistsError:
                raise denied("Automatic tasks never overwrite existing files.") from None
        finally:
            os.unlink(temporary, dir_fd=fd)
        return {"path": str(path), "bytes": len(data), "sha256": sha256_bytes(data), "created": True}
