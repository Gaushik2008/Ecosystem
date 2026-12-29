"""Private local Ecosystem preferences: provider, model, projects and workspace.

The file is a single JSON document under ``JARVIS_HUB_HOME``. It never holds
secrets. Only reviewed provider IDs and live model IDs accepted by the caller
are stored here.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, Optional

from jarvis_hub.profiles import DEFAULT_PROFILES
from jarvis_hub.storage import assert_storage_safe, default_state_dir, save_json, writer_lock

VERSION = 1
MAX_FILE_BYTES = 256 * 1024
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")
_SELECTABLE = tuple(pid for pid in DEFAULT_PROFILES if pid != "review")


def settings_path() -> Path:
    return default_state_dir() / "ecosystem.json"


def _defaults() -> Dict[str, Any]:
    return {"version": VERSION, "provider": None, "model": None, "project": None,
            "projects": {}, "memoryExtraction": False}


def _valid_name(name: Any) -> bool:
    return isinstance(name, str) and bool(_NAME_RE.fullmatch(name))


def _validate(data: Any) -> Dict[str, Any]:
    legacy = set(_defaults()) - {"memoryExtraction"}
    if isinstance(data, dict) and set(data) == legacy:
        data = {**data, "memoryExtraction": False}
    if not isinstance(data, dict) or set(data) != set(_defaults()):
        raise ValueError("Settings file is damaged. Preserve it and run `jarvis-hub command /settings reset`.")
    if type(data.get("memoryExtraction")) is not bool:
        raise ValueError("Settings file has an invalid memory extraction setting.")
    if data.get("version") != VERSION:
        raise ValueError("Unsupported settings version.")
    provider = data.get("provider")
    if provider is not None and (not isinstance(provider, str) or provider not in _SELECTABLE):
        raise ValueError("Settings file has an unknown provider.")
    model = data.get("model")
    if model is not None and (not isinstance(model, str) or not _MODEL_RE.fullmatch(model)):
        raise ValueError("Settings file has an invalid model id.")
    projects = data.get("projects")
    if not isinstance(projects, dict):
        raise ValueError("Settings file has an invalid project list.")
    cleaned: Dict[str, str] = {}
    for name, path in projects.items():
        if not _valid_name(name) or not isinstance(path, str) or len(path) > 4096:
            raise ValueError("Settings file has an invalid project entry.")
        if "\0" in path or not os.path.isabs(path):
            raise ValueError("Settings file has an invalid project path.")
        cleaned[name] = os.path.normpath(path)
    project = data.get("project")
    if project is not None and (not _valid_name(project) or project not in cleaned):
        raise ValueError("Settings file names an unknown active project.")
    return {"version": VERSION, "provider": provider, "model": model,
            "project": project, "projects": cleaned,
            "memoryExtraction": data["memoryExtraction"]}


def load() -> Dict[str, Any]:
    path = settings_path()
    assert_storage_safe(path.parent)
    if not path.exists():
        return _defaults()
    if path.is_symlink() or not path.is_file():
        raise ValueError("Settings file must be a regular file.")
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_FILE_BYTES + 1)
        if len(raw) > MAX_FILE_BYTES:
            raise ValueError("Settings file is too large.")
        data = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeError, ValueError, RecursionError) as exc:
        raise ValueError("Settings file is damaged.") from exc
    return _validate(data)


def _write(data: Dict[str, Any]) -> Dict[str, Any]:
    clean = _validate(data)
    path = settings_path()
    with writer_lock(path.with_name("ecosystem.lock")):
        save_json(path, clean)
    return clean


def update(mutator) -> Dict[str, Any]:
    path = settings_path()
    with writer_lock(path.with_name("ecosystem.lock")):
        data = load()
        mutator(data)
        clean = _validate(data)
        save_json(path, clean)
    return clean


def selected_provider() -> Optional[str]:
    return load()["provider"]


def set_provider(value: Any) -> Dict[str, Any]:
    if value is None or (isinstance(value, str) and value.strip().lower() in ("", "auto")):
        chosen = None
    elif isinstance(value, str) and value.strip() in _SELECTABLE:
        chosen = value.strip()
    else:
        raise ValueError("Unknown provider. Choose one of: " + ", ".join(_SELECTABLE) + ", auto.")

    def mutate(data: Dict[str, Any]) -> None:
        data["provider"] = chosen

    return update(mutate)


def selected_model() -> Optional[str]:
    model = load()["model"]
    if model is None:
        return None
    if not isinstance(model, str) or not _MODEL_RE.fullmatch(model):
        raise ValueError("Settings file has an invalid model id.")
    return model


def set_model(value: Any) -> Dict[str, Any]:
    if value is None or (isinstance(value, str) and value.strip().lower() in ("", "auto", "default", "clear")):
        chosen = None
    elif isinstance(value, str) and _MODEL_RE.fullmatch(value.strip()):
        chosen = value.strip()
    else:
        raise ValueError("Invalid model id.")

    def mutate(data: Dict[str, Any]) -> None:
        data["model"] = chosen

    return update(mutate)


def projects_snapshot() -> list[Dict[str, Any]]:
    data = load()
    rows = []
    for name, path in sorted(data["projects"].items()):
        rows.append({"name": name, "path": path, "current": name == data["project"],
                     "exists": os.path.isdir(path)})
    return rows


def add_project(path_value: Any, name: Any = None) -> Dict[str, Any]:
    if not isinstance(path_value, str) or not path_value.strip() or "\0" in path_value:
        raise ValueError("Provide a directory path.")
    resolved = os.path.realpath(os.path.expanduser(path_value.strip()))
    if not os.path.isdir(resolved):
        raise ValueError(f"Not an existing directory: {resolved}")
    if name is None or name == "":
        name = Path(resolved).name
    if not _valid_name(name):
        raise ValueError("Project name must use letters, digits, dot, dash or underscore (max 64).")

    def mutate(data: Dict[str, Any]) -> None:
        existing = data["projects"].get(name)
        if existing is not None and existing != resolved:
            raise ValueError(f"Project '{name}' already points to another directory.")
        data["projects"][name] = resolved

    update(mutate)
    return {"name": name, "path": resolved}


def use_project(name: Any) -> Dict[str, Any]:
    if not _valid_name(name):
        raise ValueError("Invalid project name.")
    data = load()
    path = data["projects"].get(name)
    if path is None:
        raise ValueError(f"Unknown project: {name}")
    if not os.path.isdir(path):
        raise ValueError(f"Project directory is missing: {path}")

    def mutate(current: Dict[str, Any]) -> None:
        current["project"] = name

    update(mutate)
    return {"name": name, "path": path}


def remove_project(name: Any) -> Dict[str, Any]:
    if not _valid_name(name):
        raise ValueError("Invalid project name.")

    def mutate(data: Dict[str, Any]) -> None:
        if name not in data["projects"]:
            raise ValueError(f"Unknown project: {name}")
        del data["projects"][name]
        if data["project"] == name:
            data["project"] = None

    update(mutate)
    return {"name": name}


def reset() -> Dict[str, Any]:
    def mutate(data: Dict[str, Any]) -> None:
        data.update(provider=None, model=None, project=None)

    return update(mutate)


def memory_extraction() -> bool:
    return load()["memoryExtraction"]


def set_memory_extraction(enabled: Any) -> bool:
    if type(enabled) is not bool:
        raise ValueError("Memory extraction setting must be true or false.")

    def mutate(data: Dict[str, Any]) -> None:
        data["memoryExtraction"] = enabled

    return update(mutate)["memoryExtraction"]


def resolve_cwd(cwd: Any = None) -> str:
    if cwd is not None and cwd != "":
        if not isinstance(cwd, str) or "\0" in cwd:
            raise ValueError("Invalid working directory.")
        return os.path.abspath(os.path.expanduser(cwd))
    data = load()
    name = data["project"]
    if name is not None:
        return data["projects"][name]
    return os.getcwd()


__all__ = [
    "settings_path", "load", "update", "selected_provider", "set_provider",
    "selected_model", "set_model", "projects_snapshot", "add_project",
    "use_project", "remove_project", "reset", "resolve_cwd",
    "memory_extraction", "set_memory_extraction",
]
