"""Install Ecosystem into OpenJarvis through its supported configuration hooks.

Only three supported OpenJarvis mechanisms are used:
* ``[tools.mcp]`` external MCP server configuration (stdio server ``jarvis-hub mcp``).
* ``[tools] enabled`` and ``[agent] default_agent = "native_react"`` settings.
* ``$OPENJARVIS_HOME/agents/native_react/system_prompt.md`` prompt override.

No OpenJarvis source file is changed.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

MARKER = "ecosystem_orchestration_v1"
SERVER_NAME = "ecosystem"
SERVERS_FILE = "ecosystem-mcp.json"
MAX_CONFIG_BYTES = 2 * 1024 * 1024


def openjarvis_config_path(explicit: Optional[str] = None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = (os.environ.get("OPENJARVIS_CONFIG") or "").strip()
    if env:
        return Path(env).expanduser().resolve()
    home = (os.environ.get("OPENJARVIS_HOME") or "").strip()
    base = Path(home).expanduser() if home else Path.home() / ".openjarvis"
    return (base / "config.toml").resolve()


def _tool_names() -> List[str]:
    from jarvis_hub.mcp_server import TOOLS

    return [tool["name"] for tool in TOOLS]


def _read_text(path: Path, limit: int = MAX_CONFIG_BYTES) -> str:
    if path.is_symlink() and not path.is_file():
        raise ValueError(f"{path} is not a regular file.")
    if not path.exists():
        return ""
    with path.open("rb") as handle:
        raw = handle.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f"{path} is too large.")
    return raw.decode("utf-8")


def _atomic_write(path: Path, text: str, mode: int = 0o600) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if os.name == "posix":
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _parse_scalar(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def _section_bounds(lines: List[str], section: str) -> Optional[Tuple[int, int]]:
    start = None
    for index, raw in enumerate(lines):
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            if start is not None:
                return start, index
            if line[1:-1].strip() == section:
                start = index
    if start is not None:
        return start, len(lines)
    return None


def _get_section_value(lines: List[str], section: str, key: str) -> Optional[str]:
    bounds = _section_bounds(lines, section)
    if bounds is None:
        return None
    start, end = bounds
    for raw in lines[start + 1:end]:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        if name.strip() == key:
            return _parse_scalar(value)
    return None


def _set_section_value(lines: List[str], section: str, key: str, literal: str) -> List[str]:
    bounds = _section_bounds(lines, section)
    newline = f"{key} = {literal}"
    if bounds is None:
        result = list(lines)
        while result and result[-1].strip() == "":
            result.pop()
        result.extend(["", f"[{section}]", newline])
        return result
    start, end = bounds
    result = list(lines)
    for index in range(start + 1, end):
        stripped = result[index].strip()
        if stripped.startswith("#") or "=" not in stripped:
            continue
        name = stripped.split("=", 1)[0].strip()
        if name == key:
            result[index] = newline
            return result
    insert_at = end
    while insert_at > start + 1 and result[insert_at - 1].strip() == "":
        insert_at -= 1
    result.insert(insert_at, newline)
    return result


def _toml_string(value: str) -> str:
    return json.dumps(value)


def _parse_tool_list(raw: str) -> List[str]:
    """Accept both a comma-separated string and a TOML array of tool names."""
    raw = (raw or "").strip()
    if not raw:
        return []
    if raw.startswith("["):
        try:
            data = json.loads(raw)
        except ValueError:
            data = []
        if isinstance(data, list):
            return [item.strip() for item in data if isinstance(item, str) and item.strip()]
        quoted = re.findall(r'"((?:[^"\\]|\\.)*)"|\'([^\']*)\'', raw)
        return [a or b for a, b in quoted if (a or b).strip()]
    return [part.strip() for part in raw.split(",") if part.strip()]


def _existing_servers(home: Path, raw: str) -> List[dict]:
    if not raw:
        return []
    stripped = raw.strip()
    if stripped.startswith("[") or stripped.startswith("{"):
        data = json.loads(stripped)
    else:
        path = Path(stripped).expanduser()
        if not path.is_absolute():
            resolved = (home / path).resolve()
            try:
                resolved.relative_to(home.resolve())
            except ValueError:
                raise ValueError("Existing MCP servers path escapes the OpenJarvis config directory.") from None
            path = resolved
        if not path.is_file() or path.stat().st_size > MAX_CONFIG_BYTES:
            raise ValueError(f"Existing MCP servers file is missing or invalid: {path}")
        data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
        raise ValueError("Existing MCP servers configuration must be a JSON array of objects.")
    return data


def prompt_text() -> str:
    return f"""<!-- {MARKER} -->
You are a ReAct agent. For each step, respond with exactly one of:

1. To think and act:
Thought: <your reasoning>
Action: <tool_name>
Action Input: <json arguments>

2. To give a final answer:
Thought: <your reasoning>
Final Answer: <your answer>

# Ecosystem orchestration (jarvis-hub MCP)

You are the conversational front door. Ecosystem tools route, execute, track and verify work.
- For a task that changes a project or workspace (example: "Audit BriefReady and fix confirmed bugs."):
  1. Call platform_delegate with only the task text. The cwd argument is optional: Ecosystem uses the active
     project workspace automatically, so never guess or ask for a path. platform_delegate returns the
     resolved directory, ranks suitable agents and shows the execution plan and trade-offs.
  2. Show the user the recommendation and the plan. Ask for explicit approval.
  3. Only after the user approves, call platform_run with the same platform, task and directory from the plan,
     and confirm=true.
  4. Report the real task id, state, output and verification evidence from the tool result. Never invent results.
- For slash-style commands, always call ecosystem_command with the full command text. Do not answer from memory.
  Commands: /agents [use <id>|auto|info <id>], /agency [list|search|show|prompt], /models [use <id>|auto], /tasks [list|show <id>],
  /workflows [list|show <id>], /projects [add <path> [name]|use <name>|remove <name>|current], /history,
  /review [<workflow-id>], /status, /doctor, /settings [show|set provider|model|workspace <value>|reset],
  /services [status|up <names>|down <names>], /logs [<task-id>].
- /agency list/search/show/prompt provides specialist guidance only; it does not launch agents or grant permissions.
- /agents use <id> selects a provider manually; /agents auto returns to automatic routing.
- /models use <id> switches the model for OpenJarvis launches. The engine list is live.
- Service start or stop always needs explicit user approval. After the user agrees, call service_up or service_down
  with confirm=true. Never call them without asking.
- Configuration and memory changes made through ecosystem_command (/settings set|reset, /projects add|use|remove,
  /agents use|auto, /models use|auto, /memory save|delete) require confirm=true and JARVIS_HUB_ALLOW_RUN=1.
  Ask the user for explicit approval first.
- Report tool errors exactly as returned. If run is disabled, explain that JARVIS_HUB_ALLOW_RUN=1 is required.

{{skill_examples}}{{tool_descriptions}}"""


def install(config_path: Optional[str] = None, *, force: bool = False) -> Dict[str, Any]:
    path = openjarvis_config_path(config_path)
    home = path.parent
    text = _read_text(path)
    lines = text.splitlines()

    # Validate prompt ownership before changing any file so a refused install
    # leaves the existing OpenJarvis configuration untouched.
    prompt_path = home / "agents" / "native_react" / "system_prompt.md"
    unmanaged_prompt = False
    if prompt_path.exists():
        if not prompt_path.is_file():
            raise ValueError(f"Prompt override at {prompt_path} is not a regular file.")
        if MARKER not in prompt_path.read_text(encoding="utf-8", errors="replace"):
            if not force:
                raise ValueError(
                    f"Existing prompt override at {prompt_path} is not managed by Ecosystem. "
                    "Re-run with --force to back it up and replace it."
                )
            unmanaged_prompt = True

    server_raw = _get_section_value(lines, "tools.mcp", "servers")
    merge_error = None
    try:
        servers = _existing_servers(home, server_raw or "")
    except (OSError, ValueError) as exc:
        if not force:
            raise ValueError(f"Cannot merge existing OpenJarvis MCP servers: {exc}. Re-run with --force to replace.") from exc
        merge_error = str(exc)
        servers = []

    tool_names = _tool_names()
    servers = [item for item in servers
               if not (item.get("name") == SERVER_NAME
                       or (item.get("command") == "jarvis-hub" and item.get("args") == ["mcp"]))]
    servers.append({"name": SERVER_NAME, "command": "jarvis-hub", "args": ["mcp"],
                    "include_tools": tool_names})
    servers_file = home / SERVERS_FILE
    servers_text = json.dumps(servers, indent=2) + "\n"
    _atomic_write(servers_file, servers_text, 0o600)

    existing_tools_raw = _get_section_value(lines, "tools", "enabled") or ""
    existing_tools = _parse_tool_list(existing_tools_raw)
    merged_tools = list(dict.fromkeys([*existing_tools, *tool_names]))

    lines = _set_section_value(lines, "tools", "enabled", json.dumps(merged_tools))
    lines = _set_section_value(lines, "tools.mcp", "enabled", "true")
    lines = _set_section_value(lines, "tools.mcp", "servers", _toml_string(SERVERS_FILE))
    lines = _set_section_value(lines, "agent", "default_agent", _toml_string("native_react"))
    config_text = "\n".join(lines).rstrip() + "\n"

    if os.name == "posix" and path.exists():
        backup = path.with_name(path.name + ".pre-ecosystem.bak")
        if not backup.exists():
            shutil.copy2(path, backup)
            os.chmod(backup, 0o600)
    _atomic_write(path, config_text, 0o600)

    if unmanaged_prompt:
        backup = prompt_path.with_name(prompt_path.name + ".pre-ecosystem.bak")
        if not backup.exists():
            shutil.copy2(prompt_path, backup)
            if os.name == "posix":
                os.chmod(backup, 0o600)
    _atomic_write(prompt_path, prompt_text(), 0o600)

    return {
        "config": str(path),
        "servers_file": str(servers_file),
        "prompt_file": str(prompt_path),
        "default_agent": "native_react",
        "tools": tool_names,
        "mcp_servers": [item.get("name", "") for item in servers],
        "merge_error": merge_error,
    }


def status(config_path: Optional[str] = None) -> Dict[str, Any]:
    path = openjarvis_config_path(config_path)
    home = path.parent
    text = _read_text(path)
    lines = text.splitlines()
    prompt_path = home / "agents" / "native_react" / "system_prompt.md"
    prompt_ok = False
    if prompt_path.is_file():
        try:
            prompt_ok = MARKER in prompt_path.read_text(encoding="utf-8")
        except OSError:
            prompt_ok = False
    tools_enabled = _parse_tool_list(_get_section_value(lines, "tools", "enabled") or "")
    return {
        "config": str(path),
        "config_exists": path.is_file(),
        "mcp_enabled": (_get_section_value(lines, "tools.mcp", "enabled") or "").lower() == "true",
        "mcp_servers": _get_section_value(lines, "tools.mcp", "servers") or "",
        "default_agent": _get_section_value(lines, "agent", "default_agent") or "",
        "prompt_override": prompt_ok,
        "ecosystem_tools_enabled": all(name in tools_enabled for name in _tool_names()),
    }


LAUNCHER_MARKER = "jarvis-hub managed launcher v1"


def _find_real_jarvis(target: Path, state_path: Path, real_jarvis: Optional[str]) -> Path:
    if real_jarvis:
        real = Path(real_jarvis).expanduser().resolve()
        if not real.is_file():
            raise ValueError(f"OpenJarvis executable not found: {real}")
        return real
    if state_path.is_file():
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
            saved = data.get("real_jarvis") if isinstance(data, dict) else None
            if isinstance(saved, str) and Path(saved).is_file():
                return Path(saved).resolve()
        except (OSError, ValueError):
            pass
    if target.is_symlink():
        resolved = target.resolve()
        if resolved.is_file():
            return resolved
    if target.is_file():
        text = target.read_text(encoding="utf-8", errors="replace")
        if LAUNCHER_MARKER in text:
            raise ValueError("Launcher is already managed but its real OpenJarvis path is unknown. Pass --real-jarvis.")
        return target.resolve()
    raise ValueError("No OpenJarvis executable found. Pass --real-jarvis PATH.")


def _python_for(real: Path) -> str:
    try:
        first = real.read_text(encoding="utf-8", errors="replace").splitlines()[0]
    except (OSError, IndexError):
        first = ""
    if first.startswith("#!"):
        parts = first[2:].strip().split()
        if parts and Path(parts[0]).is_file():
            return parts[0]
    candidate = real.parent / "python"
    if candidate.is_file():
        return str(candidate)
    return sys.executable


def install_launcher(target: Optional[str] = None, real_jarvis: Optional[str] = None,
                     config_path: Optional[str] = None) -> Dict[str, Any]:
    """Install a native-OpenJarvis launcher with overview and deterministic commands."""
    target_path = Path(target).expanduser() if target else Path.home() / ".local" / "bin" / "jarvis"
    state_path = openjarvis_config_path(config_path).parent / "ecosystem-launcher.json"
    real = _find_real_jarvis(target_path, state_path, real_jarvis)
    if not target_path.is_symlink() and target_path.exists() and target_path.resolve() == real:
        raise ValueError("The launcher target is the real OpenJarvis executable.")
    python = _python_for(real)
    bridge = Path(__file__).with_name("openjarvis_launcher.py").resolve()
    script = f"""#!/usr/bin/env bash
# {LAUNCHER_MARKER}
# Native OpenJarvis launcher with live Ecosystem overview and deterministic slash commands.
REAL_JARVIS={shlex.quote(str(real))}
PYTHON={shlex.quote(python)}
BRIDGE={shlex.quote(str(bridge))}
if [ "$#" -eq 0 ]; then
  exec "$PYTHON" "$BRIDGE" --real "$REAL_JARVIS"
fi
if [ "$1" = "dashboard" ]; then
  shift
  exec jarvis-hub dashboard "$@"
fi
# Ecosystem verbs that OpenJarvis does not define; every other verb stays OpenJarvis.
case "$1" in
  tasks) shift; exec jarvis-hub tasks "$@" ;;
  models|logs) exec jarvis-hub command "/$1" "${{@:2}}" ;;
  eco) shift; exec jarvis-hub "$@" ;;
esac
if [ "$1" = "chat" ]; then
  exec "$PYTHON" "$BRIDGE" --real "$REAL_JARVIS" "$@"
fi
exec "$REAL_JARVIS" "$@"
"""
    _atomic_write(target_path, script, 0o755)
    state = {"real_jarvis": str(real), "python": python, "bridge": str(bridge), "target": str(target_path)}
    _atomic_write(state_path, json.dumps(state, indent=2) + "\n", 0o600)
    return state


__all__ = ["install", "install_launcher", "status", "openjarvis_config_path", "prompt_text", "MARKER"]
