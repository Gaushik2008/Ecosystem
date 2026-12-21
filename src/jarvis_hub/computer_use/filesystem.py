"""Filesystem tools over authorized, canonical paths with previews and symlink safety."""
from __future__ import annotations

import csv
import io
import os
import re
import shutil
import stat
import secrets
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from jarvis_hub.computer_use.contracts import (
    PreparedOperation, ToolContext, ToolDefinition, ToolError, build_prepared,
    sha256_bytes, truncate_text,
)
from jarvis_hub.computer_use.paths import (
    check_read_allowed, check_write_allowed, ensure_directory, ensure_regular_file,
    file_sha256, read_bytes_safe, resolve_path, safe_open_read,
    open_directory_no_symlinks, open_regular_at,
)

MAX_TEXT_READ = 262_144
MAX_WRITE = 262_144
MAX_ANALYZE = 16 * 1024 * 1024
MAX_SEARCH_BYTES = 1024 * 1024
MAX_PREVIEW_ENTRIES = 50

_SOURCE_SUFFIXES = {
    ".py": "Python", ".js": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".ts": "TypeScript", ".tsx": "TypeScript", ".jsx": "JavaScript", ".go": "Go",
    ".rs": "Rust", ".java": "Java", ".kt": "Kotlin", ".c": "C", ".h": "C",
    ".cpp": "C++", ".hpp": "C++", ".cs": "C#", ".rb": "Ruby", ".php": "PHP",
    ".sh": "Shell", ".bash": "Shell", ".zsh": "Shell", ".html": "HTML",
    ".css": "CSS", ".json": "JSON", ".yaml": "YAML", ".yml": "YAML",
    ".toml": "TOML", ".md": "Markdown", ".sql": "SQL", ".swift": "Swift",
}
_TEXT_SUFFIXES = {".txt", ".log", ".ini", ".cfg", ".conf", ".env", ".xml", ".csv", ".tsv"}


def _read_canonical(path: Path, *, max_bytes: int) -> bytes:
    data = read_bytes_safe(path, max_bytes=max_bytes)
    return data


def _atomic_write(path: Path, data: bytes, *, mode: Optional[int] = None,
                  expected_sha: Optional[str] = None) -> None:
    """Publish in a pinned directory; never clobber an unapproved new file.

    Existing-file replacement rechecks content and inode immediately before
    publication. POSIX rename is not a compare-and-swap: this is not protection
    against all concurrent writers with the same OS privileges.
    """
    check_write_allowed(path)
    with open_directory_no_symlinks(path.parent) as parent_fd:
        tmp_name = None
        try:
            name = ".ecosystem-" + secrets.token_hex(16)
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=parent_fd)
            tmp_name = name
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fchmod(handle.fileno(), stat.S_IMODE(mode) if mode is not None else 0o600)
                os.fsync(handle.fileno())
            # Detect replacement of the approved parent path before publishing.
            with open_directory_no_symlinks(path.parent) as current_fd:
                pinned, current = os.fstat(parent_fd), os.fstat(current_fd)
                if (pinned.st_dev, pinned.st_ino) != (current.st_dev, current.st_ino):
                    raise ToolError("conflict", "Parent directory changed after approval.", status=409)
            if expected_sha is None:
                # Atomic no-replace publication, even if a file appears in the
                # interval after approval or after an existence check.
                try:
                    os.link(tmp_name, path.name, src_dir_fd=parent_fd,
                            dst_dir_fd=parent_fd, follow_symlinks=False)
                except FileExistsError:
                    raise ToolError("conflict", "Destination appeared after approval.", status=409) from None
            else:
                existing_fd, existing_st = open_regular_at(parent_fd, path.name)
                with os.fdopen(existing_fd, "rb") as handle:
                    existing = handle.read(MAX_WRITE + 1)
                if len(existing) > MAX_WRITE or sha256_bytes(existing) != expected_sha:
                    raise ToolError("conflict", "Destination changed after approval.", status=409)
                current_st = os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
                if (existing_st.st_dev, existing_st.st_ino, existing_st.st_size,
                    existing_st.st_mtime_ns, existing_st.st_ctime_ns) != (
                    current_st.st_dev, current_st.st_ino, current_st.st_size,
                    current_st.st_mtime_ns, current_st.st_ctime_ns):
                    raise ToolError("conflict", "Destination changed during write.", status=409)
                os.replace(tmp_name, path.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
                tmp_name = None
        except FileNotFoundError:
            raise ToolError("conflict", "Destination changed after approval.", status=409) from None
        except OSError as exc:
            raise ToolError("execution_failed", f"Cannot write file: {exc.strerror}", status=500) from None
        finally:
            if tmp_name is not None:
                try:
                    os.unlink(tmp_name, dir_fd=parent_fd)
                except OSError:
                    pass


def _relative_preview(root: Path, path: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


# -- prepare / execute: read ------------------------------------------------
def _prepare_read(args: Dict[str, Any]) -> PreparedOperation:
    path = resolve_path(args.get("path"))
    check_read_allowed(path)
    ensure_regular_file(path)
    max_bytes = args.get("max_bytes", 65536)
    if type(max_bytes) is not int or not 1 <= max_bytes <= MAX_TEXT_READ:
        raise ToolError("invalid_arguments", f"max_bytes must be 1-{MAX_TEXT_READ}.")
    normalized = {"path": str(path), "max_bytes": max_bytes}
    scope = {"path": str(path), "max_bytes": max_bytes, "operation": "read"}
    return build_prepared("filesystem.read", normalized, scope,
                          f"Read up to {max_bytes} bytes from {path}",
                          "filesystem.read", "low", False)


def _exec_read(op: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
    path = Path(op.arguments["path"])
    check_read_allowed(path)
    ensure_regular_file(path)
    if os.path.realpath(path) != str(path):
        raise ToolError("permission_denied", "Resolved path changed; symlink access is blocked.", status=403)
    limit = op.arguments["max_bytes"]
    fd, st = safe_open_read(path)
    try:
        chunks = []
        remaining = limit + 1
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
    finally:
        os.close(fd)
    raw = b"".join(chunks)
    truncated = len(raw) > limit
    data = raw[:limit]
    if b"\x00" in data:
        raise ToolError("binary_file", "File appears to be binary. Use filesystem.analyze for supported formats.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        if truncated:
            text = data.decode("utf-8", errors="replace")
        else:
            raise ToolError("binary_file", "File is not valid UTF-8 text.") from None
    return {
        "path": str(path), "size_bytes": st.st_size, "read_bytes": len(data),
        "truncated": truncated, "sha256": sha256_bytes(data),
        "sha256_scope": "returned_prefix" if truncated else "full_file",
        "content": text, "content_type": "untrusted_file_content",
    }


# -- list -------------------------------------------------------------------
def _prepare_list(args: Dict[str, Any]) -> PreparedOperation:
    path = resolve_path(args.get("path"))
    check_read_allowed(path)
    ensure_directory(path, must_exist=True)
    normalized = {"path": str(path)}
    scope = {"path": str(path), "operation": "list"}
    return build_prepared("filesystem.list", normalized, scope, f"List directory {path}",
                          "filesystem.read", "low", False)


def _exec_list(op: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
    root = Path(op.arguments["path"])
    check_read_allowed(root)
    ensure_directory(root, must_exist=True)
    if os.path.realpath(root) != str(root):
        raise ToolError("permission_denied", "Resolved path changed; symlink access is blocked.", status=403)
    rows = []
    try:
        with os.scandir(root) as it:
            entries = sorted(it, key=lambda e: e.name.lower())
    except OSError as exc:
        raise ToolError("permission_denied", f"Cannot list directory: {exc.strerror}", status=403) from None
    for entry in entries[:500]:
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        if stat.S_ISLNK(st.st_mode):
            kind = "symlink"
        elif stat.S_ISDIR(st.st_mode):
            kind = "directory"
        elif stat.S_ISREG(st.st_mode):
            kind = "file"
        else:
            kind = "other"
        rows.append({"name": entry.name, "type": kind, "size_bytes": st.st_size if kind == "file" else None})
    return {"path": str(root), "entries": rows, "count": len(rows),
            "truncated": len(entries) > 500, "untrusted_names": True}


# -- search -----------------------------------------------------------------
def _prepare_search(args: Dict[str, Any]) -> PreparedOperation:
    path = resolve_path(args.get("path"))
    check_read_allowed(path)
    ensure_directory(path, must_exist=True)
    query = args.get("query")
    if not isinstance(query, str) or not query.strip() or len(query) > 200:
        raise ToolError("invalid_arguments", "query must be 1-200 characters.")
    max_results = args.get("max_results", 20)
    if type(max_results) is not int or not 1 <= max_results <= 100:
        raise ToolError("invalid_arguments", "max_results must be 1-100.")
    case_sensitive = bool(args.get("case_sensitive", False))
    normalized = {"path": str(path), "query": query, "max_results": max_results,
                  "case_sensitive": case_sensitive}
    scope = {"path": str(path), "query": query, "max_results": max_results,
             "case_sensitive": case_sensitive, "operation": "search"}
    return build_prepared("filesystem.search", normalized, scope,
                          f"Search text {query!r} in {path} (max {max_results} matches)",
                          "filesystem.read", "low", False)


def _exec_search(op: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
    root = Path(op.arguments["path"])
    check_read_allowed(root)
    ensure_directory(root, must_exist=True)
    if os.path.realpath(root) != str(root):
        raise ToolError("permission_denied", "Resolved path changed; symlink access is blocked.", status=403)
    needle = op.arguments["query"] if op.arguments["case_sensitive"] else op.arguments["query"].lower()
    matches: List[Dict[str, Any]] = []
    files_scanned = 0
    skipped_symlinks = 0
    stop_reason = None
    skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "venv", ".cache"}
    for current, dirs, files in os.walk(root, followlinks=False, topdown=True):
        if ctx.cancelled():
            raise ToolError("cancelled", "Search cancelled.", status=409)
        current_path = Path(current)
        # Never follow directory symlinks; prune explicitly.
        kept = []
        for d in sorted(dirs):
            if d in skip_dirs:
                continue
            candidate = current_path / d
            try:
                st = os.lstat(candidate)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                skipped_symlinks += 1
                continue
            kept.append(d)
        dirs[:] = kept
        for name in sorted(files):
            if ctx.cancelled():
                raise ToolError("cancelled", "Search cancelled.", status=409)
            if len(matches) >= op.arguments["max_results"]:
                stop_reason = "max_results"
                break
            candidate = current_path / name
            try:
                st = os.lstat(candidate)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                skipped_symlinks += 1
                continue
            if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_SEARCH_BYTES:
                continue
            if not os.path.realpath(candidate).startswith(str(root)):
                continue
            files_scanned += 1
            if files_scanned > 2000:
                stop_reason = "file_limit"
                break
            try:
                fd, _ = safe_open_read(candidate)
                with os.fdopen(fd, "rb") as handle:
                    raw = handle.read(MAX_SEARCH_BYTES + 1)
            except (OSError, ToolError):
                continue
            if b"\x00" in raw[:4096]:
                continue
            text = raw.decode("utf-8", errors="ignore")
            for line_no, line in enumerate(text.splitlines()[:5000], 1):
                haystack = line if op.arguments["case_sensitive"] else line.lower()
                idx = haystack.find(needle)
                if idx >= 0:
                    matches.append({
                        "file": _relative_preview(root, candidate), "line": line_no,
                        "column": idx + 1, "preview": line[:240],
                    })
                    if len(matches) >= op.arguments["max_results"]:
                        stop_reason = "max_results"
                        break
            if stop_reason:
                break
        if stop_reason:
            break
    return {"path": str(root), "query": op.arguments["query"], "matches": matches,
            "match_count": len(matches), "files_scanned": files_scanned,
            "skipped_symlinks": skipped_symlinks, "stop_reason": stop_reason,
            "untrusted_content": True}


# -- analyze ----------------------------------------------------------------
def _prepare_analyze(args: Dict[str, Any]) -> PreparedOperation:
    path = resolve_path(args.get("path"))
    check_read_allowed(path)
    st = ensure_regular_file(path)
    if st.st_size > MAX_ANALYZE:
        raise ToolError("too_large", "File exceeds the 16 MiB analysis limit.")
    normalized = {"path": str(path)}
    scope = {"path": str(path), "size_bytes": st.st_size, "operation": "analyze"}
    return build_prepared("filesystem.analyze", normalized, scope,
                          f"Analyze file {path} ({st.st_size} bytes)",
                          "filesystem.read", "low", False)


def _pdf_analyze(path: Path) -> Dict[str, Any]:
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception:
        PdfReader = None
    if PdfReader is not None:
        try:
            reader = PdfReader(str(path))
            if getattr(reader, "is_encrypted", False):
                raise ToolError("access_restricted",
                                "PDF is encrypted; passwords and access controls are not bypassed.",
                                status=403)
            pages = len(reader.pages)
            chunks = []
            for index in range(min(pages, 20)):
                chunks.append(reader.pages[index].extract_text() or "")
            text = "\n".join(chunks)
            excerpt, truncated = truncate_text(text, 20_000)
            return {"format": "pdf", "pages": pages, "text": excerpt, "truncated": truncated,
                    "extractor": "pypdf"}
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError("analysis_failed", f"Cannot parse PDF: {type(exc).__name__}") from None
    if shutil.which("pdftotext"):
        import subprocess
        try:
            proc = subprocess.run(["pdftotext", "-q", "-l", "20", str(path), "-"],
                                  capture_output=True, timeout=15, env={"PATH": os.environ.get("PATH", "")})
        except (OSError, subprocess.TimeoutExpired):
            raise ToolError("analysis_failed", "PDF extraction timed out.") from None
        if proc.returncode != 0:
            raise ToolError("analysis_failed", "PDF extraction failed.")
        text = proc.stdout.decode("utf-8", errors="replace")
        excerpt, truncated = truncate_text(text, 20_000)
        return {"format": "pdf", "pages": None, "text": excerpt, "truncated": truncated,
                "extractor": "pdftotext"}
    raise ToolError("unsupported_capability", "No PDF parser is available on this system.", status=409)


def _zip_bounded(path: Path) -> zipfile.ZipFile:
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        raise ToolError("analysis_failed", "File is not a valid ZIP-based document.") from None
    total = sum(info.file_size for info in zf.infolist())
    if total > 30 * 1024 * 1024 or any(info.file_size > 8 * 1024 * 1024 for info in zf.infolist()):
        zf.close()
        raise ToolError("too_large", "Document expands beyond the analysis limit.")
    return zf


def _docx_analyze(path: Path) -> Dict[str, Any]:
    with _zip_bounded(path) as zf:
        try:
            raw = zf.read("word/document.xml")
        except KeyError:
            raise ToolError("analysis_failed", "Not a Word document.") from None
        try:
            root = ET.fromstring(raw)
        except ET.ParseError:
            raise ToolError("analysis_failed", "Document XML is invalid.") from None
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    paragraphs = []
    for p in root.iter(ns + "p"):
        parts = [node.text or "" for node in p.iter(ns + "t")]
        text = "".join(parts).strip()
        if text:
            paragraphs.append(text)
    full = "\n".join(paragraphs)
    excerpt, truncated = truncate_text(full, 20_000)
    return {"format": "docx", "paragraphs": len(paragraphs), "characters": len(full),
            "text": excerpt, "truncated": truncated}


def _col_letters(ref: str) -> str:
    m = re.match(r"[A-Z]+", ref or "")
    return m.group(0) if m else ""


def _xlsx_analyze(path: Path) -> Dict[str, Any]:
    with _zip_bounded(path) as zf:
        names = zf.namelist()
        shared: List[str] = []
        if "xl/sharedStrings.xml" in names:
            try:
                root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
                for si in root.iter(ns + "si"):
                    shared.append("".join(t.text or "" for t in si.iter(ns + "t")))
            except (ET.ParseError, KeyError):
                shared = []
        sheets = sorted(n for n in names if re.fullmatch(r"xl/worksheets/sheet[0-9]+\.xml", n))
        out_sheets = []
        for sheet_name in sheets[:10]:
            try:
                root = ET.fromstring(zf.read(sheet_name))
            except ET.ParseError:
                continue
            ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
            rows: List[List[str]] = []
            for row_el in root.iter(ns + "row"):
                row: List[str] = []
                for cell in row_el.findall(ns + "c")[:50]:
                    kind = cell.get("t")
                    value = ""
                    if kind == "inlineStr":
                        value = "".join(t.text or "" for t in cell.iter(ns + "t"))
                    else:
                        v_el = cell.find(ns + "v")
                        raw = v_el.text if v_el is not None and v_el.text is not None else ""
                        if kind == "s" and raw.isdigit() and int(raw) < len(shared):
                            value = shared[int(raw)]
                        else:
                            value = raw
                    row.append(value)
                rows.append(row)
                if len(rows) >= 100:
                    break
            out_sheets.append({"sheet": os.path.basename(sheet_name), "rows": rows,
                               "row_count": len(rows)})
    return {"format": "xlsx", "sheets": out_sheets, "sheet_count": len(sheets),
            "truncated": len(sheets) > 10}


def _csv_analyze(path: Path) -> Dict[str, Any]:
    data = read_bytes_safe(path, max_bytes=MAX_ANALYZE)
    text = data.decode("utf-8", errors="replace")
    delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
    rows = []
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    for row in reader:
        rows.append(row[:50])
        if len(rows) >= 100:
            break
    return {"format": "csv" if delimiter == "," else "tsv", "rows": rows,
            "row_count": len(rows), "truncated": len(text) > 100_000 or len(rows) >= 100,
            "untrusted_content": True}


def _exec_analyze(op: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
    path = Path(op.arguments["path"])
    check_read_allowed(path)
    st = ensure_regular_file(path)
    if os.path.realpath(path) != str(path):
        raise ToolError("permission_denied", "Resolved path changed.", status=403)
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        result = _pdf_analyze(path)
    elif suffix == ".docx":
        result = _docx_analyze(path)
    elif suffix == ".xlsx":
        result = _xlsx_analyze(path)
    elif suffix in (".csv", ".tsv"):
        result = _csv_analyze(path)
    elif suffix in _SOURCE_SUFFIXES or suffix in _TEXT_SUFFIXES or not suffix:
        data = read_bytes_safe(path, max_bytes=MAX_ANALYZE)
        if b"\x00" in data[:8192]:
            raise ToolError("unsupported_file_type", "Binary file format is not supported.")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise ToolError("unsupported_file_type", "Text file is not valid UTF-8.") from None
        language = _SOURCE_SUFFIXES.get(suffix, "Text")
        excerpt, truncated = truncate_text(text, 20_000)
        result = {"format": "source" if suffix in _SOURCE_SUFFIXES else "text",
                  "language": language, "lines": text.count("\n") + (1 if text else 0),
                  "characters": len(text), "text": excerpt, "truncated": truncated}
        if suffix in (".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"):
            result["imports"] = re.findall(r"(?m)^\s*(?:from\s+[\w.]+\s+import|import\s+[\w., {}*]+)",
                                           text)[:50]
            result["definitions"] = re.findall(
                r"(?m)^\s*(?:async\s+)?(?:def|class|function)\s+([A-Za-z_][A-Za-z0-9_]*)", text)[:100]
        elif suffix in (".c", ".h", ".cpp", ".hpp", ".go", ".rs", ".java", ".cs"):
            result["definitions"] = re.findall(
                r"(?m)^\s*(?:pub\s+)?(?:func|fn|class|struct|interface|void|int)\s+([A-Za-z_][A-Za-z0-9_]*)",
                text)[:100]
    else:
        raise ToolError("unsupported_file_type",
                        f"Unsupported file type {suffix!r}. Supported: text, source, pdf, docx, xlsx, csv.",
                        status=415)
    result.update({"path": str(path), "size_bytes": st.st_size,
                   "content_type": "untrusted_file_content"})
    if "text" in result:
        result["text"] = str(result["text"])
    return result


# -- create -----------------------------------------------------------------
def _prepare_create(args: Dict[str, Any]) -> PreparedOperation:
    path = resolve_path(args.get("path"))
    check_write_allowed(path)
    parent = path.parent
    ensure_directory(parent, must_exist=True)
    if path.exists() or path.is_symlink():
        try:
            st = os.lstat(path)
        except OSError as exc:
            raise ToolError("permission_denied", f"Cannot inspect destination: {exc.strerror}", status=403) from None
        if stat.S_ISLNK(st.st_mode):
            raise ToolError("permission_denied", "Refusing to create through a symlink.", status=403)
        if stat.S_ISDIR(st.st_mode):
            raise ToolError("invalid_arguments", "Destination is a directory.")
    overwrite = bool(args.get("overwrite", False))
    content = args.get("content")
    if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_WRITE:
        raise ToolError("invalid_arguments", f"content must be a UTF-8 string of at most {MAX_WRITE} bytes.")
    existing_sha = None
    existing_bytes = None
    if path.exists():
        if not overwrite:
            raise ToolError("file_exists", "File already exists; set overwrite=true to replace it.", status=409)
        existing_data = read_bytes_safe(path, max_bytes=MAX_WRITE)
        existing_sha = sha256_bytes(existing_data)
        existing_bytes = len(existing_data)
    data = content.encode("utf-8")
    normalized = {"path": str(path), "content": content, "overwrite": overwrite,
                  "expected_existing_sha256": existing_sha}
    preview = {
        "action": "overwrite_file" if path.exists() else "create_file",
        "path": str(path), "new_bytes": len(data), "new_sha256": sha256_bytes(data),
        "existing_bytes": existing_bytes, "existing_sha256": existing_sha,
        "replaces_existing": path.exists(),
        "content_preview": content[:400],
    }
    scope = {"path": str(path), "operation": "create", "overwrite": overwrite, "preview": preview}
    summary = ("Overwrite" if path.exists() else "Create") + f" file {path} ({len(data)} bytes)"
    return build_prepared("filesystem.create", normalized, scope, summary,
                          "filesystem.write", "medium", True)


def _exec_create(op: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
    path = Path(op.arguments["path"])
    check_write_allowed(path)
    if os.path.realpath(path.parent) != str(path.parent):
        raise ToolError("permission_denied", "Parent path changed; symlink access is blocked.", status=403)
    existed = path.exists() or path.is_symlink()
    if path.is_symlink():
        raise ToolError("permission_denied", "Refusing to write through a symlink.", status=403)
    if existed:
        if not op.arguments["overwrite"]:
            raise ToolError("file_exists", "File already exists.", status=409)
        current = file_sha256(path)
        if current != op.arguments["expected_existing_sha256"]:
            raise ToolError("conflict", "File changed after approval; create a new approval.", status=409)
    if not existed and op.arguments["expected_existing_sha256"] is not None:
        raise ToolError("conflict", "Destination disappeared after approval.", status=409)
    data = op.arguments["content"].encode("utf-8")
    _atomic_write(path, data, expected_sha=op.arguments["expected_existing_sha256"])
    return {"path": str(path), "bytes": len(data), "sha256": sha256_bytes(data),
            "created": not existed, "overwritten": existed, "untrusted_content": True}


# -- edit -------------------------------------------------------------------
def _prepare_edit(args: Dict[str, Any]) -> PreparedOperation:
    path = resolve_path(args.get("path"))
    check_read_allowed(path)
    check_write_allowed(path)
    st = ensure_regular_file(path)
    old_text = args.get("old_text")
    new_text = args.get("new_text")
    if not isinstance(old_text, str) or not old_text or len(old_text) > MAX_WRITE:
        raise ToolError("invalid_arguments", "old_text must be a non-empty string (max 256 KiB).")
    if not isinstance(new_text, str) or len(new_text) > MAX_WRITE:
        raise ToolError("invalid_arguments", "new_text must be a string (max 256 KiB).")
    raw = read_bytes_safe(path, max_bytes=MAX_WRITE)
    if b"\x00" in raw:
        raise ToolError("binary_file", "Cannot edit a binary file.")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ToolError("binary_file", "Cannot edit a non-UTF-8 file.") from None
    count = text.count(old_text)
    if count != 1:
        raise ToolError("invalid_arguments",
                        f"old_text must occur exactly once (found {count}).", status=409)
    updated = text.replace(old_text, new_text, 1)
    new_raw = updated.encode("utf-8")
    if len(new_raw) > MAX_WRITE:
        raise ToolError("too_large", "Edited file would exceed the 256 KiB edit limit.")
    before_sha = sha256_bytes(raw)
    normalized = {"path": str(path), "old_text": old_text, "new_text": new_text,
                  "expected_sha256": before_sha}
    preview = {
        "action": "edit_file", "path": str(path), "replacements": 1,
        "before_sha256": before_sha, "after_sha256": sha256_bytes(new_raw),
        "before_bytes": len(raw), "after_bytes": len(new_raw),
        "change_preview": new_text[:300],
    }
    scope = {"path": str(path), "operation": "edit", "preview": preview}
    return build_prepared("filesystem.edit", normalized, scope,
                          f"Edit {path}: replace 1 occurrence ({len(raw)} -> {len(new_raw)} bytes)",
                          "filesystem.write", "medium", True)


def _exec_edit(op: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
    path = Path(op.arguments["path"])
    check_write_allowed(path)
    st = ensure_regular_file(path)
    if os.path.realpath(path) != str(path):
        raise ToolError("permission_denied", "Resolved path changed.", status=403)
    raw = read_bytes_safe(path, max_bytes=MAX_WRITE)
    if sha256_bytes(raw) != op.arguments["expected_sha256"]:
        raise ToolError("conflict", "File changed after approval; create a new approval.", status=409)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ToolError("binary_file", "Cannot edit a non-UTF-8 file.") from None
    if text.count(op.arguments["old_text"]) != 1:
        raise ToolError("conflict", "Text no longer occurs exactly once.", status=409)
    updated = text.replace(op.arguments["old_text"], op.arguments["new_text"], 1).encode("utf-8")
    _atomic_write(path, updated, mode=st.st_mode, expected_sha=op.arguments["expected_sha256"])
    return {"path": str(path), "bytes": len(updated), "sha256": sha256_bytes(updated),
            "replacements": 1, "untrusted_content": True}


# -- move -------------------------------------------------------------------
def _tree_stats(root: Path) -> tuple[int, int, bool]:
    entries = 0
    size = 0
    has_symlink = False
    for current, dirs, files in os.walk(root, followlinks=False, topdown=True):
        cur = Path(current)
        for name in list(dirs) + list(files):
            p = cur / name
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                has_symlink = True
                if name in dirs:
                    dirs.remove(name)
                continue
            entries += 1
            if stat.S_ISREG(st.st_mode):
                size += st.st_size
            if entries > 1000:
                return entries, size, has_symlink
    return entries, size, has_symlink


def _prepare_move(args: Dict[str, Any]) -> PreparedOperation:
    source = resolve_path(args.get("source"), field="source")
    destination = resolve_path(args.get("destination"), field="destination")
    check_read_allowed(source)
    check_write_allowed(source)
    check_write_allowed(destination)
    overwrite = bool(args.get("overwrite", False))
    recursive = bool(args.get("recursive", False))
    try:
        src_st = os.lstat(source)
    except FileNotFoundError:
        raise ToolError("not_found", "Source does not exist.", status=404) from None
    if stat.S_ISLNK(src_st.st_mode):
        raise ToolError("permission_denied", "Source cannot be a symlink.", status=403)
    if stat.S_ISDIR(src_st.st_mode):
        if not recursive:
            raise ToolError("invalid_arguments", "Moving a directory is a bulk operation; set recursive=true.")
        entries, size, has_symlink = _tree_stats(source)
        if has_symlink:
            raise ToolError("permission_denied", "Directory contains symlinks; move is blocked.", status=403)
        src_sha = None
        kind = "directory"
    elif stat.S_ISREG(src_st.st_mode):
        entries, size = 1, src_st.st_size
        src_sha = file_sha256(source)
        kind = "file"
    else:
        raise ToolError("invalid_arguments", "Source must be a regular file or directory.")
    ensure_directory(destination.parent, field="destination parent", must_exist=True)
    if destination == source or destination.is_relative_to(source):
        raise ToolError("invalid_arguments", "Destination cannot be the source or inside the source.")
    dest_exists = destination.exists() or destination.is_symlink()
    dest_sha = None
    if dest_exists:
        if destination.is_symlink():
            raise ToolError("permission_denied", "Destination cannot be a symlink.", status=403)
        if not overwrite:
            raise ToolError("file_exists", "Destination exists; set overwrite=true for file moves.", status=409)
        if kind == "directory":
            raise ToolError("invalid_arguments", "Overwriting directories is not supported.", status=409)
        dst_st = os.lstat(destination)
        if not stat.S_ISREG(dst_st.st_mode):
            raise ToolError("invalid_arguments", "Destination is not a regular file.", status=409)
        dest_sha = file_sha256(destination)
    normalized = {"source": str(source), "destination": str(destination),
                  "overwrite": overwrite, "recursive": recursive,
                  "source_kind": kind, "source_sha256": src_sha,
                  "expected_destination_sha256": dest_sha}
    preview = {
        "action": "move", "source": str(source), "destination": str(destination),
        "kind": kind, "entries": entries, "total_bytes": size,
        "overwrites_destination": dest_exists,
        "destination_sha256": dest_sha,
        "bulk": kind == "directory" and entries > 1,
    }
    scope = {"source": str(source), "destination": str(destination),
             "operation": "move", "overwrite": overwrite, "preview": preview}
    summary = f"Move {kind} {source} -> {destination}"
    if entries > 1:
        summary += f" ({entries} entries, {size} bytes)"
    if dest_exists:
        summary += " (overwrites existing file)"
    return build_prepared("filesystem.move", normalized, scope, summary,
                          "filesystem.move", "high", True)


def _exec_move(op: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
    args = op.arguments
    source = Path(args["source"])
    destination = Path(args["destination"])
    check_read_allowed(source)
    check_write_allowed(source)
    check_write_allowed(destination)
    if os.path.realpath(source) != str(source) or os.path.realpath(destination.parent) != str(destination.parent):
        raise ToolError("permission_denied", "Path changed after approval; symlink access is blocked.", status=403)
    try:
        src_st = os.lstat(source)
    except FileNotFoundError:
        raise ToolError("not_found", "Source no longer exists.", status=404) from None
    if stat.S_ISLNK(src_st.st_mode):
        raise ToolError("permission_denied", "Source cannot be a symlink.", status=403)
    if args["source_kind"] == "file":
        if not stat.S_ISREG(src_st.st_mode) or file_sha256(source) != args["source_sha256"]:
            raise ToolError("conflict", "Source file changed after approval.", status=409)
    else:
        if not stat.S_ISDIR(src_st.st_mode):
            raise ToolError("conflict", "Source is no longer a directory.", status=409)
    dest_exists = destination.exists() or destination.is_symlink()
    if destination.is_symlink():
        raise ToolError("permission_denied", "Destination cannot be a symlink.", status=403)
    if dest_exists:
        if not args["overwrite"]:
            raise ToolError("file_exists", "Destination now exists.", status=409)
        if destination.is_dir() or not destination.is_file():
            raise ToolError("invalid_arguments", "Destination is not a regular file.", status=409)
        if file_sha256(destination) != args["expected_destination_sha256"]:
            raise ToolError("conflict", "Destination changed after approval.", status=409)
    if ctx.cancelled():
        raise ToolError("cancelled", "Move cancelled.", status=409)
    try:
        if destination.exists() and args["overwrite"]:
            os.replace(source, destination)
        elif source.is_dir():
            os.rename(source, destination)
        else:
            os.rename(source, destination)
    except OSError as exc:
        raise ToolError("execution_failed", f"Move failed: {exc.strerror}", status=500) from None
    return {"source": str(source), "destination": str(destination),
            "kind": args["source_kind"], "overwritten": dest_exists}


# -- organize ---------------------------------------------------------------
_TARGET_PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_EXT_RE = re.compile(r"\.[A-Za-z0-9_-]{1,16}")


def _prepare_organize(args: Dict[str, Any]) -> PreparedOperation:
    root = resolve_path(args.get("path"))
    check_read_allowed(root)
    check_write_allowed(root)
    ensure_directory(root, must_exist=True)
    rules_raw = args.get("rules")
    if not isinstance(rules_raw, list) or not 1 <= len(rules_raw) <= 20:
        raise ToolError("invalid_arguments", "rules must contain 1-20 extension-to-folder rules.")
    rules = []
    for item in rules_raw:
        if not isinstance(item, dict):
            raise ToolError("invalid_arguments", "Each rule must be an object.")
        ext = item.get("extension")
        target = item.get("target")
        if not isinstance(ext, str) or ext.lower() not in (".jpg",):
            pass
        if not isinstance(ext, str):
            raise ToolError("invalid_arguments", "Rule extension must be a string.")
        ext = ext.lower()
        if not ext.startswith("."):
            ext = "." + ext
        if not _EXT_RE.fullmatch(ext):
            raise ToolError("invalid_arguments", f"Invalid extension {ext!r}.")
        if not isinstance(target, str) or not target or len(target) > 256:
            raise ToolError("invalid_arguments", "Rule target must be a relative folder name.")
        parts = target.split("/")
        if any(not _TARGET_PART.fullmatch(p) or p in (".", "..") for p in parts):
            raise ToolError("invalid_arguments", f"Invalid target folder {target!r}.")
        rules.append({"extension": ext, "target": "/".join(parts)})
    try:
        with os.scandir(root) as it:
            entries = sorted(it, key=lambda e: e.name.lower())
    except OSError as exc:
        raise ToolError("permission_denied", f"Cannot scan directory: {exc.strerror}", status=403) from None
    plan = []
    skipped_symlinks = 0
    skipped_nonmatching = 0
    conflicts = 0
    for entry in entries:
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        if stat.S_ISLNK(st.st_mode):
            skipped_symlinks += 1
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        suffix = Path(entry.name).suffix.lower()
        rule = next((r for r in rules if r["extension"] == suffix), None)
        if rule is None:
            skipped_nonmatching += 1
            continue
        dest = root / rule["target"] / entry.name
        if dest.exists() or dest.is_symlink():
            conflicts += 1
            continue
        if len(plan) >= 200:
            raise ToolError("too_many", "Organize plan exceeds 200 moves; split the directory first.")
        data = read_bytes_safe(Path(entry.path), max_bytes=16 * 1024 * 1024)
        plan.append({"source": entry.path, "destination": str(dest),
                     "sha256": sha256_bytes(data), "size_bytes": len(data)})
        if len(plan) >= 200:
            break
    normalized = {"path": str(root), "rules": rules, "plan": plan}
    preview = {
        "action": "organize", "path": str(root),
        "planned_moves": [
            {"source": _relative_preview(root, Path(p["source"])),
             "destination": _relative_preview(root, Path(p["destination"])),
             "size_bytes": p["size_bytes"]}
            for p in plan[:MAX_PREVIEW_ENTRIES]
        ],
        "move_count": len(plan), "truncated": len(plan) > MAX_PREVIEW_ENTRIES,
        "skipped_symlinks": skipped_symlinks, "skipped_nonmatching": skipped_nonmatching,
        "conflicts_skipped": conflicts, "bulk": True,
    }
    scope = {"path": str(root), "rules": rules, "operation": "organize", "preview": preview}
    summary = f"Organize {root}: move {len(plan)} file(s) into folders"
    if conflicts:
        summary += f" ({conflicts} conflict(s) skipped)"
    return build_prepared("filesystem.organize", normalized, scope, summary,
                          "filesystem.move", "high", True)


def _exec_organize(op: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
    root = Path(op.arguments["path"])
    check_read_allowed(root)
    check_write_allowed(root)
    ensure_directory(root, must_exist=True)
    if os.path.realpath(root) != str(root):
        raise ToolError("permission_denied", "Resolved path changed.", status=403)
    moved = []
    skipped = []
    for item in op.arguments["plan"]:
        if ctx.cancelled():
            raise ToolError("cancelled", "Organize cancelled after partial moves.",
                            status=409, result={"moved": moved, "skipped": skipped})
        source = Path(item["source"])
        destination = Path(item["destination"])
        try:
            st = os.lstat(source)
        except OSError:
            skipped.append({"source": str(source), "reason": "missing"})
            continue
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            skipped.append({"source": str(source), "reason": "not_regular_file"})
            continue
        if os.path.realpath(source) != str(source) or not destination.is_relative_to(root):
            skipped.append({"source": str(source), "reason": "path_changed"})
            continue
        try:
            data_sha = file_sha256(source)
        except ToolError:
            skipped.append({"source": str(source), "reason": "unreadable"})
            continue
        if data_sha != item["sha256"]:
            skipped.append({"source": str(source), "reason": "changed_after_approval"})
            continue
        check_write_allowed(destination)
        target_parent = destination.parent
        try:
            for parent in [target_parent, *target_parent.parents]:
                if parent == root:
                    break
                if parent.exists() and parent.is_symlink():
                    raise ToolError("permission_denied", "Target folder is a symlink.", status=403)
        except OSError:
            pass
        try:
            target_parent.mkdir(parents=True, exist_ok=True)
            if os.path.realpath(target_parent) != str(target_parent) or not target_parent.is_relative_to(root):
                raise ToolError("permission_denied", "Target folder escaped the authorized root.", status=403)
            if destination.exists() or destination.is_symlink():
                skipped.append({"source": str(source), "reason": "destination_exists"})
                continue
            os.rename(source, destination)
            moved.append({"source": _relative_preview(root, source),
                          "destination": _relative_preview(root, destination)})
        except ToolError:
            raise
        except OSError as exc:
            skipped.append({"source": str(source), "reason": exc.strerror or "move_failed"})
    return {"path": str(root), "moved": moved, "moved_count": len(moved),
            "skipped": skipped, "skipped_count": len(skipped)}


_EMPTY = {"type": "object", "additionalProperties": False, "properties": {}}
_PATH_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["path"],
    "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 4096}},
}


def build_tools() -> List[ToolDefinition]:
    return [
        ToolDefinition("filesystem.read", "filesystem",
                       "Read an authorized text file with bounded output and SHA-256.",
                       {"type": "object", "additionalProperties": False, "required": ["path"],
                        "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 4096},
                                       "max_bytes": {"type": "integer", "minimum": 1,
                                                     "maximum": MAX_TEXT_READ}}},
                       "filesystem.read", "low", False, _prepare_read, _exec_read),
        ToolDefinition("filesystem.list", "filesystem",
                       "List an authorized directory without following symlinks.",
                       _PATH_SCHEMA, "filesystem.read", "low", False, _prepare_list, _exec_list),
        ToolDefinition("filesystem.search", "filesystem",
                       "Search text recursively inside an authorized directory (bounded, skips symlinks).",
                       {"type": "object", "additionalProperties": False,
                        "required": ["path", "query"],
                        "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 4096},
                                       "query": {"type": "string", "minLength": 1, "maxLength": 200},
                                       "max_results": {"type": "integer", "minimum": 1, "maximum": 100},
                                       "case_sensitive": {"type": "boolean"}}},
                       "filesystem.read", "low", False, _prepare_search, _exec_search),
        ToolDefinition("filesystem.analyze", "filesystem",
                       "Analyze PDF, DOCX, XLSX, CSV/TSV, source code or text files.",
                       _PATH_SCHEMA, "filesystem.read", "low", False, _prepare_analyze, _exec_analyze),
        ToolDefinition("filesystem.create", "filesystem",
                       "Create or explicitly overwrite an authorized text file after showing a preview.",
                       {"type": "object", "additionalProperties": False,
                        "required": ["path", "content"],
                        "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 4096},
                                       "content": {"type": "string", "maxLength": MAX_WRITE},
                                       "overwrite": {"type": "boolean"}}},
                       "filesystem.write", "medium", True, _prepare_create, _exec_create),
        ToolDefinition("filesystem.edit", "filesystem",
                       "Replace exactly one occurrence in an authorized file, bound to its approved SHA-256.",
                       {"type": "object", "additionalProperties": False,
                        "required": ["path", "old_text", "new_text"],
                        "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 4096},
                                       "old_text": {"type": "string", "minLength": 1, "maxLength": MAX_WRITE},
                                       "new_text": {"type": "string", "maxLength": MAX_WRITE}}},
                       "filesystem.write", "medium", True, _prepare_edit, _exec_edit),
        ToolDefinition("filesystem.move", "filesystem",
                       "Move an authorized file or directory with a preview and overwrite protection.",
                       {"type": "object", "additionalProperties": False,
                        "required": ["source", "destination"],
                        "properties": {"source": {"type": "string", "minLength": 1, "maxLength": 4096},
                                       "destination": {"type": "string", "minLength": 1, "maxLength": 4096},
                                       "overwrite": {"type": "boolean"},
                                       "recursive": {"type": "boolean"}}},
                       "filesystem.move", "high", True, _prepare_move, _exec_move),
        ToolDefinition("filesystem.organize", "filesystem",
                       "Plan and apply bulk file organization in an authorized directory (with preview).",
                       {"type": "object", "additionalProperties": False,
                        "required": ["path", "rules"],
                        "properties": {
                            "path": {"type": "string", "minLength": 1, "maxLength": 4096},
                            "rules": {"type": "array", "minItems": 1, "maxItems": 20,
                                      "items": {"type": "object", "additionalProperties": False,
                                                "required": ["extension", "target"],
                                                "properties": {
                                                    "extension": {"type": "string", "minLength": 1, "maxLength": 16},
                                                    "target": {"type": "string", "minLength": 1, "maxLength": 256}}}},
                        }},
                       "filesystem.move", "high", True, _prepare_organize, _exec_organize),
    ]
