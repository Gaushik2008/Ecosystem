"""Evidence-based project and deadline intelligence.

Builds a read-only graph from registered project directories and the user's
explicit planner items. Only a bounded allow-list of metadata files is opened
(README title, manifest summary, directory presence and read-only git status).
Secrets, dependency trees, generated output and file contents outside those
allow-listed summaries are never scanned. Missing information stays ``None`` or
empty; deadlines/status are never invented.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from datetime import date
from pathlib import Path
from typing import Any

from jarvis_hub import memory, preferences

MAX_TEXT_FILE = 32 * 1024
MAX_README_BYTES = 8192
_HIDDEN_OR_GENERATED = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build",
                        "target", ".next", ".cache", "coverage", ".pytest_cache", ".mypy_cache"}
_SECRET_NAME = re.compile(r"(?i)(?:^\.env(?:\.|$)|secret|credential|private[_-]?key|id_rsa|\.pem$|\.key$|token|password)")
_SECRET_VALUE = re.compile(
    r"(?i)(?:api[_-]?key|secret|password|passwd|token|authorization|bearer|private[_-]?key)\s*[:=]\s*\S+|"
    r"\b(?:sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----)")
_ALLOWED_ROOT = {
    "package.json", "package-lock.json", "pyproject.toml", "setup.cfg", "setup.py",
    "requirements.txt", "requirements-dev.txt", "cargo.toml", "go.mod", "pom.xml",
    "build.gradle", "build.gradle.kts", "composer.json", "gemfile", "makefile",
    "readme", "readme.md", "readme.rst", "readme.txt", "license", "license.md",
}
_CACHE: dict[str, Any] = {"key": None, "at": 0.0, "graph": None}
_CACHE_SECONDS = 5.0


def _safe_text(value: str, limit: int = 200) -> str:
    value = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", value)
    value = re.sub(r"\s+", " ", value).strip()
    if _SECRET_VALUE.search(value) or memory._contains_sensitive(value):
        return ""
    return value[:limit]


def _child(root: Path, name: str) -> Path | None:
    """Resolve a direct child only if it stays inside the project root."""
    try:
        candidate = (root / name).resolve()
        if root.resolve() not in candidate.parents and candidate != root.resolve():
            return None
        return candidate
    except (OSError, RuntimeError):
        return None


def _read_text(path: Path, limit: int = MAX_README_BYTES) -> str | None:
    try:
        if path.is_symlink() or not path.is_file():
            return None
        stat = path.stat()
        if stat.st_size > MAX_TEXT_FILE * 4:
            return None
        with path.open("rb") as handle:
            raw = handle.read(limit + 1)
        if len(raw) > limit:
            raw = raw[:limit]
        return raw.decode("utf-8", "replace")
    except OSError:
        return None


def _readme(root: Path) -> dict:
    for name in ("README.md", "README.rst", "README.txt", "README"):
        path = _child(root, name)
        if path is None or not path.is_file():
            continue
        text = _read_text(path, MAX_README_BYTES)
        if not text:
            continue
        title = None
        for line in text.splitlines()[:40]:
            cleaned = line.strip().strip("#=*").strip()
            if cleaned:
                title = _safe_text(cleaned, 140)
                if title:
                    break
        summary_lines = []
        for line in text.splitlines()[1:40]:
            cleaned = _safe_text(line, 180)
            if cleaned and not cleaned.startswith(("![", "[!", "<", "```")):
                summary_lines.append(cleaned)
            if len(summary_lines) >= 2:
                break
        return {"present": True, "file": name, "title": title or None,
                "summary": " ".join(summary_lines)[:320] or None}
    return {"present": False, "file": None, "title": None, "summary": None}


def _manifest(root: Path) -> dict:
    manifests = []
    details: dict[str, Any] = {}
    try:
        candidates = sorted(p.name for p in root.iterdir()
                            if p.is_file() and not p.is_symlink()
                            and p.name.lower() in _ALLOWED_ROOT and not _SECRET_NAME.search(p.name))
    except OSError:
        candidates = []
    for actual in candidates:
        path = _child(root, actual)
        if path is None or not path.is_file():
            continue
        name = actual.lower()
        if name == "package.json":
            text = _read_text(path, MAX_TEXT_FILE)
            try:
                data = json.loads(text) if text else None
            except ValueError:
                data = None
            if isinstance(data, dict):
                manifests.append(actual)
                details["name"] = _safe_text(str(data.get("name", "")), 80) or None
                details["version"] = _safe_text(str(data.get("version", "")), 40) or None
                scripts = data.get("scripts")
                details["scripts"] = sorted(k for k in scripts if isinstance(k, str))[:20] if isinstance(scripts, dict) else []
                details["has_tests"] = bool(
                    any(k in details["scripts"] for k in ("test", "test:unit", "tests"))
                    or _child(root, "tests") and _child(root, "tests").is_dir())
                deps = data.get("dependencies") if isinstance(data.get("dependencies"), dict) else {}
                dev = data.get("devDependencies") if isinstance(data.get("devDependencies"), dict) else {}
                details["dependency_count"] = len(deps) + len(dev)
        elif name == "pyproject.toml":
            text = _read_text(path, MAX_TEXT_FILE)
            if text is not None:
                manifests.append(actual)
                for key in ("name", "version"):
                    m = re.search(r'(?m)^\s*' + key + r'\s*=\s*"([^"]{1,80})"', text)
                    if m and key not in details:
                        details[key] = _safe_text(m.group(1), 80)
                details["has_pytest"] = "pytest" in text.lower()
                details["has_tests"] = bool(_child(root, "tests") and _child(root, "tests").is_dir()) or details["has_pytest"]
        elif name in ("requirements.txt", "requirements-dev.txt", "setup.cfg", "setup.py", "cargo.toml",
                      "go.mod", "pom.xml", "build.gradle", "build.gradle.kts", "composer.json", "gemfile", "makefile"):
            if path.is_file():
                manifests.append(actual)
                if name == "requirements.txt":
                    text = _read_text(path, MAX_TEXT_FILE) or ""
                    deps = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
                    details["dependency_count"] = len(deps)
    return {"present": bool(manifests), "files": manifests, **details}


def _tests(root: Path) -> dict:
    tests_dir = _child(root, "tests")
    if tests_dir is None or not tests_dir.is_dir():
        return {"directory": False, "files": 0}
    count = 0
    try:
        for entry in os.scandir(tests_dir):
            if count >= 500:
                break
            if entry.name.startswith("."):
                continue
            if entry.is_file(follow_symlinks=False) and entry.name.endswith((".py", ".js", ".ts", ".tsx", ".mjs", ".cjs")):
                count += 1
    except OSError:
        pass
    return {"directory": True, "files": count}


def _git(root: Path) -> dict:
    """Read-only bounded git metadata; no fetch/push/write operations."""
    if not (root / ".git").exists():
        return {"repository": False, "branch": None, "dirty": None, "last_commit": None,
                "commit_count": None, "error": None}
    result: dict[str, Any] = {"repository": True, "branch": None, "dirty": None,
                              "last_commit": None, "commit_count": None, "error": None}
    base = ["git", "-C", str(root), "-c", "core.quotepath=off"]
    env = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", ""),
           "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}
    try:
        def run(args: list[str], timeout: float = 2.5) -> str:
            proc = subprocess.run([*base, *args], capture_output=True, text=True, timeout=timeout,
                                  env=env, stdin=subprocess.DEVNULL)
            if proc.returncode != 0:
                raise OSError(proc.stderr.strip()[:100] or "git failed")
            return proc.stdout
        result["branch"] = _safe_text(run(["branch", "--show-current"]).strip(), 120) or None
        status = run(["status", "--porcelain", "--untracked-files=no"])
        result["dirty"] = bool(status.strip()) if status is not None else None
        parts = run(["log", "-1", "--format=%cI%x1f%s"]).strip().split("\x1f", 1)
        if len(parts) == 2:
            result["last_commit"] = {"date": parts[0][:40], "subject": _safe_text(parts[1], 140) or ""}
        count = run(["rev-list", "--count", "HEAD"]).strip()
        result["commit_count"] = int(count) if count.isdigit() else None
    except (OSError, subprocess.SubprocessError, ValueError):
        result["error"] = "git metadata unavailable"
    return result


def _docs(root: Path) -> dict:
    docs = _child(root, "docs")
    files = 0
    if docs is not None and docs.is_dir():
        try:
            for entry in os.scandir(docs):
                if files >= 500:
                    break
                if entry.is_file(follow_symlinks=False) and not entry.name.startswith(".") and not _SECRET_NAME.search(entry.name):
                    files += 1
        except OSError:
            pass
    return {"directory": docs is not None and docs.is_dir(), "files": files}


def inspect_project(name: str, path: str, *, today: date | None = None) -> dict:
    """Return a bounded, read-only evidence summary for one project."""
    today = today or date.today()
    if not isinstance(name, str) or not isinstance(path, str) or "\0" in path:
        return {"name": str(name), "exists": False, "error": "invalid project entry"}
    root = Path(os.path.realpath(os.path.expanduser(path)))
    if not root.is_dir():
        return {"name": name, "path": str(root), "exists": False,
                "health": {"state": "missing", "reasons": ["directory missing"]},
                "deadlines": [], "items": []}
    readme = _readme(root)
    manifest = _manifest(root)
    tests = _tests(root)
    git = _git(root)
    docs = _docs(root)
    reasons = []
    if git.get("error"):
        reasons.append("git metadata unavailable")
    if git.get("repository") and git.get("dirty"):
        reasons.append("uncommitted tracked changes")
    if not readme["present"] and not manifest["present"]:
        reasons.append("no README or manifest found")
    state = "attention" if reasons else "ok"
    try:
        entries = sorted(p.name for p in root.iterdir() if not p.name.startswith("."))[:60]
    except OSError:
        entries = []
    # Top-level names only; never expose secret-looking or dependency/generated folders.
    visible = [e for e in entries
               if not _SECRET_NAME.search(e) and e not in _HIDDEN_OR_GENERATED][:40]
    return {
        "name": name, "path": str(root), "exists": True,
        "folder": root.name,
        "readme": readme, "manifest": manifest, "tests": tests, "docs": docs,
        "git": git, "top_level": visible,
        "health": {"state": state, "reasons": reasons},
        "deadlines": [], "items": [], "inspected_at": round(time.time(), 3),
    }


def _item_project(item: dict, projects: dict[str, dict]) -> str | None:
    """Link only explicit item metadata (repo field) or exact project name."""
    extra = item.get("x") if isinstance(item.get("x"), dict) else {}
    repo = extra.get("repo") if isinstance(extra, str) else extra.get("repo") or ""
    title = str(item.get("t") or "").casefold()
    for name, row in projects.items():
        if isinstance(repo, str) and repo.strip():
            repo_text = repo.strip().casefold()
            if repo_text in (name.casefold(), row.get("folder", "").casefold(),
                             row.get("path", "").casefold(), str(row.get("path", "")).casefold()):
                return name
        if re.search(r"(?<!\w)" + re.escape(name.casefold()) + r"(?!\w)", title):
            return name
    return None


def _link_items(projects: dict[str, dict], items: list[dict] | None, today: date) -> None:
    if items is None:
        try:
            from jarvis_hub import hq_store
            items = hq_store.get_state().get("items") or []
        except Exception:
            items = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = _item_project(item, projects)
        if name is None:
            continue
        row = projects[name]
        due = item.get("d") if isinstance(item.get("d"), str) and item.get("d") else None
        x = item.get("x") if isinstance(item.get("x"), dict) else {}
        status_fields = {k: x.get(k) for k in ("submission", "interview", "followup") if x.get(k)}
        record = {"id": item.get("id"), "kind": item.get("k"), "title": item.get("t"),
                  "status": item.get("st"), "due": due, "dates": status_fields}
        if due:
            try:
                d = date.fromisoformat(due)
                record["overdue"] = d < today
            except ValueError:
                pass
        row["items"].append(record)
        if due:
            row["deadlines"].append({"item_id": item.get("id"), "title": item.get("t"),
                                     "kind": item.get("k"), "due": due,
                                     "overdue": bool(record.get("overdue"))})
        for field, value in status_fields.items():
            row["deadlines"].append({"item_id": item.get("id"), "title": item.get("t"),
                                     "kind": field, "due": value, "overdue": None})


def graph(*, refresh: bool = False, today: date | None = None) -> dict:
    """Return the project/deadline graph from actual registered paths and items."""
    now = time.time()
    data = preferences.load()
    signature = json.dumps({"projects": data.get("projects"), "today": str(today or date.today())},
                           sort_keys=True)
    if (not refresh and _CACHE["graph"] is not None and _CACHE["key"] == signature
            and now - _CACHE["at"] < _CACHE_SECONDS):
        return _CACHE["graph"]
    today = today or date.today()
    nodes: list[dict] = []
    projects: dict[str, dict] = {}
    for name, path in sorted(data.get("projects", {}).items()):
        row = inspect_project(name, path, today=today)
        projects[name] = row
        nodes.append(row)
    _link_items(projects, None, today)
    edges = []
    for row in nodes:
        for deadline in row.get("deadlines", []):
            edges.append({"from": f"project:{row['name']}", "to": f"deadline:{deadline['item_id']}",
                          "kind": deadline["kind"], "due": deadline["due"]})
    result = {
        "version": 1,
        "generated_at": round(now, 3),
        "active_project": data.get("project"),
        "projects": nodes,
        "edges": edges,
        "deadlines": [dict(d, project=row["name"]) for row in nodes for d in row.get("deadlines", [])],
        "notes": ["Read-only local inspection; missing values are unknown, never estimated."],
    }
    _CACHE.update(key=signature, at=now, graph=result)
    return result


def query(text: str) -> dict:
    """Match a user query to registered projects without scanning unrelated ones."""
    if not isinstance(text, str) or not text.strip():
        return {"matched": [], "summary": ""}
    text_l = text.casefold()
    try:
        data = preferences.load()
        projects = data.get("projects", {})
    except Exception:
        return {"matched": [], "summary": ""}
    generic = bool(re.search(r"\b(?:my projects?|project status|all projects|workspace)\b", text_l))
    # Cheapest check first: only inspect project directories when the query names
    # one or asks for the inventory. Ordinary chat must not run git or disk scans.
    names = []
    for name, path in projects.items():
        folder = Path(str(path)).name if isinstance(path, str) else ""
        if any(n and re.search(r"(?<!\w)" + re.escape(n.casefold()) + r"(?!\w)", text_l)
               for n in (name, folder)):
            names.append(name)
    if not names and not generic:
        return {"matched": [], "summary": ""}
    try:
        if generic and not names:
            rows = graph()["projects"]
            matched = rows[:10]
        else:
            today = date.today()
            matched = [inspect_project(name, projects[name], today=today) for name in sorted(names)]
            _link_items({row["name"]: row for row in matched}, None, today)
    except Exception:
        return {"matched": [], "summary": ""}
    lines = []
    for row in matched[:6]:
        if not row.get("exists"):
            lines.append(f"{row['name']}: directory missing")
            continue
        git = row.get("git") or {}
        bits = [f"branch={git.get('branch') or 'unknown'}",
                f"dirty={'yes' if git.get('dirty') else 'no' if git.get('dirty') is not None else 'unknown'}"]
        m = row.get("manifest") or {}
        if m.get("name"):
            bits.append("package=" + str(m["name"])[:60])
        if row.get("deadlines"):
            bits.append("deadlines=" + ", ".join(f"{d['due']} {str(d['title'])[:60]}" for d in row["deadlines"][:4]))
        lines.append(f"{row['name']}: " + "; ".join(bits))
    summary = ("\n\nLocal project facts (registered paths, read-only observations; missing is unknown):\n"
               + "\n".join(lines))[:1600] if lines else ""
    return {"matched": [{"name": r["name"], "exists": r["exists"],
                         "branch": (r.get("git") or {}).get("branch"),
                         "dirty": (r.get("git") or {}).get("dirty"),
                         "health": r.get("health")} for r in matched[:10]],
            "summary": summary}


__all__ = ["inspect_project", "graph", "query"]
