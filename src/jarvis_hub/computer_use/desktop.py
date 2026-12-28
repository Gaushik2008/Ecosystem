"""Desktop environment, application, window, accessibility and input tools."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from jarvis_hub.computer_use.contracts import (
    PreparedOperation, ToolContext, ToolDefinition, ToolError, build_prepared,
)
def desktop_capabilities():
    from jarvis_hub.computer_use.engine import desktop_capabilities as _dc
    return _dc()
from jarvis_hub.computer_use.paths import resolve_path, check_write_allowed, ensure_directory

try:
    import gi  # type: ignore
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi  # type: ignore
    _ATSPI_AVAILABLE = True
except Exception:
    Atspi = None
    _ATSPI_AVAILABLE = False


def _run(cmd: List[str], *, timeout: float = 3.0, env=None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              env=env or os.environ)
    except (OSError, subprocess.TimeoutExpired):
        return subprocess.CompletedProcess(cmd, 124, "", "timeout or unavailable")


def _probe_x11() -> bool:
    if not os.environ.get("DISPLAY"):
        return False
    result = _run(["xprop", "-root", "_NET_SUPPORTED"], timeout=2.0)
    return result.returncode == 0


def _app_dirs() -> List[Path]:
    dirs = []
    extra = os.environ.get("JARVIS_HUB_APP_DIRS")
    if extra:
        for item in extra.split(os.pathsep):
            if item:
                dirs.append(Path(item))
    dirs.append(Path.home() / ".local/share/applications")
    dirs.append(Path("/usr/local/share/applications"))
    dirs.append(Path("/usr/share/applications"))
    return dirs


def _parse_desktop_file(path: Path) -> Optional[Dict[str, Any]]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    entry: Dict[str, str] = {}
    in_entry = False
    for line in text.splitlines():
        if line.strip() == "[Desktop Entry]":
            in_entry = True
            continue
        if line.startswith("[") and line.strip() != "[Desktop Entry]":
            in_entry = False
            continue
        if not in_entry or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        entry[key] = value
    if entry.get("Type") != "Application" or entry.get("NoDisplay") == "true" or entry.get("Hidden") == "true":
        return None
    name = entry.get("Name")
    exec_line = entry.get("Exec")
    if not name or not exec_line:
        return None
    return {"id": path.stem, "name": name[:120], "exec": exec_line[:500], "path": str(path)}


def _list_apps() -> List[Dict[str, Any]]:
    apps: List[Dict[str, Any]] = []
    seen = set()
    for directory in _app_dirs():
        if not directory.is_dir():
            continue
        try:
            entries = sorted(directory.iterdir())
        except OSError:
            continue
        for path in entries:
            if path.suffix != ".desktop":
                continue
            parsed = _parse_desktop_file(path)
            if parsed is None or parsed["id"] in seen:
                continue
            seen.add(parsed["id"])
            apps.append(parsed)
            if len(apps) >= 300:
                return apps
    return apps


def _safe_exec_argv(exec_line: str) -> List[str]:
    import shlex
    try:
        parts = shlex.split(exec_line)
    except ValueError:
        raise ToolError("invalid_arguments", "Application Exec line is invalid.")
    cleaned = []
    for part in parts:
        if part.startswith("%"):
            continue
        cleaned.append(part)
    if not cleaned:
        raise ToolError("invalid_arguments", "Application has no executable.")
    executable = cleaned[0]
    if os.path.isabs(executable):
        if not os.path.isfile(executable) or not os.access(executable, os.X_OK):
            raise ToolError("not_found", "Application executable is not available.", status=404)
    else:
        if shutil.which(executable) is None:
            raise ToolError("not_found", "Application executable is not available.", status=404)
    return cleaned


def _atspi_windows() -> List[Dict[str, Any]]:
    if not _ATSPI_AVAILABLE:
        return []
    out = []
    try:
        desktop = Atspi.get_desktop(0)
        for app_index in range(desktop.get_child_count()):
            app_obj = desktop.get_child_at_index(app_index)
            app_name = app_obj.get_name() or "unknown"
            for win_index in range(app_obj.get_child_count()):
                win_obj = app_obj.get_child_at_index(win_index)
                role = str(win_obj.get_role_name() or "")
                if role.lower() not in ("frame", "dialog", "window") and "window" not in role.lower():
                    continue
                out.append({
                    "id": f"atspi:{app_index}:{win_index}",
                    "source": "atspi",
                    "application": app_name[:120],
                    "title": (win_obj.get_name() or "")[:300],
                    "role": role[:64],
                    "child_count": win_obj.get_child_count(),
                })
                if len(out) >= 100:
                    return out
    except Exception:
        return out
    return out


def _x11_windows() -> List[Dict[str, Any]]:
    if not _probe_x11() or not shutil.which("xwininfo"):
        return []
    result = _run(["xwininfo", "-root", "-tree"], timeout=3.0)
    out = []
    for line in result.stdout.splitlines():
        match = re.match(r"\s*(0x[0-9a-fA-F]+)\s+\"([^\"]*)\":", line)
        if not match:
            continue
        wid, title = match.group(1), match.group(2)
        out.append({"id": f"x11:{wid}", "source": "x11", "window_id": wid,
                    "title": title[:300]})
        if len(out) >= 100:
            return out
    return out


def _find_atspi_node(target_id: str):
    if not target_id.startswith("atspi:"):
        return None
    parts = target_id.split(":")
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        return None
    try:
        desktop = Atspi.get_desktop(0)
        app_obj = desktop.get_child_at_index(int(parts[1]))
        return app_obj.get_child_at_index(int(parts[2]))
    except Exception:
        return None


# -- prepare helpers ---------------------------------------------------------
def _prep_capabilities(args: Dict[str, Any]) -> PreparedOperation:
    if args:
        raise ToolError("invalid_arguments", "desktop.capabilities takes no arguments.")
    return build_prepared("desktop.capabilities", {}, desktop_capabilities(),
                          "Detect desktop environment and capabilities",
                          "desktop.read", "low", False)


def _prep_list_apps(args: Dict[str, Any]) -> PreparedOperation:
    if args:
        raise ToolError("invalid_arguments", "desktop.list_apps takes no arguments.")
    return build_prepared("desktop.list_apps", {}, {"operation": "list_apps"},
                          "List installed desktop applications", "desktop.read", "low", False)


def _prep_windows(args: Dict[str, Any]) -> PreparedOperation:
    if args:
        raise ToolError("invalid_arguments", "desktop.windows takes no arguments.")
    return build_prepared("desktop.windows", {}, {"operation": "windows"},
                          "Inspect accessible desktop windows", "desktop.read", "low", False)


def _prep_inspect_window(args: Dict[str, Any]) -> PreparedOperation:
    window_id = args.get("window_id")
    if not isinstance(window_id, str) or not window_id or len(window_id) > 128:
        raise ToolError("invalid_arguments", "window_id is required.")
    normalized = {"window_id": window_id}
    scope = {"window_id": window_id, "operation": "inspect_window"}
    return build_prepared("desktop.inspect_window", normalized, scope,
                          f"Inspect window {window_id}", "desktop.read", "low", False)


def _prep_launch(args: Dict[str, Any]) -> PreparedOperation:
    app_id = args.get("app_id")
    if not isinstance(app_id, str) or not app_id or len(app_id) > 128:
        raise ToolError("invalid_arguments", "app_id is required.")
    app = next((item for item in _list_apps() if item["id"] == app_id), None)
    if app is None:
        raise ToolError("not_found", "Application is not installed or not visible.", status=404)
    argv = _safe_exec_argv(app["exec"])
    normalized = {"app_id": app_id, "name": app["name"], "argv": argv}
    scope = {"app_id": app_id, "name": app["name"], "argv": argv, "operation": "launch"}
    return build_prepared("desktop.launch", normalized, scope,
                          f"Launch application {app['name']}", "desktop.launch", "medium", True)


def _prep_click(args: Dict[str, Any]) -> PreparedOperation:
    if "x" in args or "y" in args:
        x = args.get("x")
        y = args.get("y")
        if type(x) is not int or type(y) is not int:
            raise ToolError("invalid_arguments", "x and y must be integers.")
        if not (-10000 <= x <= 10000 and -10000 <= y <= 10000):
            raise ToolError("invalid_arguments", "Coordinates are outside the allowed range.")
        button = args.get("button", "left")
        if button not in ("left", "middle", "right"):
            raise ToolError("invalid_arguments", "button must be left, middle or right.")
        normalized = {"x": x, "y": y, "button": button, "method": "coordinate"}
        scope = {"x": x, "y": y, "button": button, "method": "coordinate",
                 "operation": "click"}
        summary = f"Coordinate click at ({x}, {y}) using X11 fallback"
    else:
        role = args.get("role")
        name = args.get("name")
        action = args.get("action", "click")
        if not isinstance(role, str) or not role or len(role) > 128:
            raise ToolError("invalid_arguments", "role is required for accessibility clicks.")
        if name is not None and (not isinstance(name, str) or len(name) > 256):
            raise ToolError("invalid_arguments", "name must be a string.")
        if action not in ("click", "activate", "press"):
            raise ToolError("invalid_arguments", "action must be click, activate or press.")
        normalized = {"role": role, "name": name, "action": action, "method": "accessibility"}
        scope = {"role": role, "name": name, "action": action, "method": "accessibility",
                 "operation": "click"}
        summary = f"Accessibility action {action} on role={role!r} name={name!r}"
    return build_prepared("desktop.click", normalized, scope, summary,
                          "desktop.input", "medium", True)


def _prep_type(args: Dict[str, Any]) -> PreparedOperation:
    text = args.get("text")
    if not isinstance(text, str) or not text or len(text) > 2000 or "\x00" in text:
        raise ToolError("invalid_arguments", "text must be 1-2000 characters without NUL.")
    clear = bool(args.get("clear", False))
    role = args.get("role")
    name = args.get("name")
    method = "accessibility" if role else "keyboard"
    normalized = {"text": text, "clear": clear, "role": role, "name": name, "method": method}
    scope = {"text_length": len(text), "text_sha256": __import__("hashlib").sha256(
        text.encode("utf-8")).hexdigest(), "clear": clear, "role": role, "name": name,
        "method": method, "operation": "type"}
    summary = (f"Type {len(text)} character(s) via {method}" +
               (f" into {role!r}/{name!r}" if role else ""))
    return build_prepared("desktop.type", normalized, scope, summary, "desktop.input", "medium", True)


def _prep_key(args: Dict[str, Any]) -> PreparedOperation:
    keys = args.get("keys")
    if not isinstance(keys, str) or not keys or len(keys) > 64:
        raise ToolError("invalid_arguments", "keys must be a non-empty string (max 64).")
    if not re.fullmatch(r"[A-Za-z0-9+_-]+", keys):
        raise ToolError("invalid_arguments", "keys contains unsupported characters.")
    normalized = {"keys": keys}
    scope = {"keys": keys, "operation": "key"}
    return build_prepared("desktop.key", normalized, scope, f"Send key combination {keys}",
                          "desktop.input", "medium", True)


def _prep_screenshot(args: Dict[str, Any]) -> PreparedOperation:
    path = resolve_path(args.get("path"))
    check_write_allowed(path)
    ensure_directory(path.parent, must_exist=True)
    window_id = args.get("window_id")
    if window_id is not None:
        if not isinstance(window_id, str) or not window_id or len(window_id) > 128:
            raise ToolError("invalid_arguments", "window_id must be a string.")
    normalized = {"path": str(path), "window_id": window_id}
    scope = {"path": str(path), "window_id": window_id, "operation": "screenshot"}
    return build_prepared("desktop.screenshot", normalized, scope,
                          f"Capture screenshot to {path}", "desktop.screenshot", "medium", True)


# -- exec helpers ------------------------------------------------------------
def _exec_capabilities(args: Dict[str, Any], ctx: ToolContext) -> Dict[str, Any]:
    return {"environment": desktop_capabilities(), "atspi_available": _ATSPI_AVAILABLE,
            "x11_available": _probe_x11(), "application_dirs": [str(p) for p in _app_dirs()]}


def _exec_list_apps(args: Dict[str, Any], ctx: ToolContext) -> Dict[str, Any]:
    apps = _list_apps()
    return {"applications": apps, "count": len(apps)}


def _exec_windows(args: Dict[str, Any], ctx: ToolContext) -> Dict[str, Any]:
    windows = _atspi_windows() + _x11_windows()
    return {"windows": windows, "count": len(windows), "untrusted_titles": True}


def _exec_inspect_window(op: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
    window_id = op.arguments["window_id"]
    if window_id.startswith("atspi:"):
        node = _find_atspi_node(window_id)
        if node is None:
            raise ToolError("not_found", "Window is no longer available.", status=404)
        children = []
        for i in range(min(node.get_child_count(), 100)):
            child = node.get_child_at_index(i)
            children.append({"role": str(child.get_role_name() or "")[:64],
                             "name": (child.get_name() or "")[:120],
                             "child_count": child.get_child_count()})
        return {"window_id": window_id, "source": "atspi", "title": (node.get_name() or "")[:300],
                "role": str(node.get_role_name() or "")[:64], "children": children,
                "child_count": node.get_child_count(), "untrusted_content": True}
    if window_id.startswith("x11:"):
        wid = window_id.split(":", 1)[1]
        if not re.fullmatch(r"0x[0-9a-fA-F]+", wid):
            raise ToolError("invalid_arguments", "Invalid X11 window id.")
        result = _run(["xprop", "-id", wid], timeout=3.0)
        props = {}
        for line in result.stdout.splitlines()[:80]:
            if "=" in line:
                key, value = (part.strip() for part in line.split("=", 1))
                props[key[:80]] = value[:200]
        info = _run(["xwininfo", "-id", wid], timeout=3.0)
        return {"window_id": window_id, "source": "x11", "properties": props,
                "details": info.stdout[:2000], "untrusted_content": True}
    raise ToolError("invalid_arguments", "Unknown window id format.")


def _exec_launch(op: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
    argv = op.arguments["argv"]
    env = {k: os.environ[k] for k in ("PATH", "HOME", "USER", "LANG", "DISPLAY",
                                      "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
           if k in os.environ}
    try:
        proc = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True, close_fds=True)
    except FileNotFoundError:
        raise ToolError("not_found", "Application executable was not found.", status=404) from None
    except OSError as exc:
        raise ToolError("execution_failed", f"Cannot launch application: {exc.strerror}", status=500) from None
    return {"app_id": op.arguments["app_id"], "name": op.arguments["name"],
            "pid": proc.pid, "argv": argv, "launched": True}


def _find_atspi_target(role: str, name: Optional[str]):
    if not _ATSPI_AVAILABLE:
        return None
    matches = []
    try:
        desktop = Atspi.get_desktop(0)
        for app_index in range(desktop.get_child_count()):
            app_obj = desktop.get_child_at_index(app_index)
            for win_index in range(app_obj.get_child_count()):
                win_obj = app_obj.get_child_at_index(win_index)
                stack = [win_obj]
                while stack:
                    node = stack.pop()
                    try:
                        node_role = str(node.get_role_name() or "")
                        node_name = node.get_name() or ""
                    except Exception:
                        continue
                    if node_role.lower() == role.lower() and (name is None or name.lower() in node_name.lower()):
                        matches.append(node)
                        if len(matches) >= 5:
                            return matches[0]
                    try:
                        for i in range(node.get_child_count()):
                            stack.append(node.get_child_at_index(i))
                    except Exception:
                        pass
    except Exception:
        return None
    return matches[0] if matches else None


def _exec_click(op: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
    caps = desktop_capabilities()
    if op.arguments["method"] == "accessibility":
        if not caps["atspi"]:
            raise ToolError("unsupported_capability", "Accessibility API is not available.", status=409)
        node = _find_atspi_target(op.arguments["role"], op.arguments.get("name"))
        if node is None:
            raise ToolError("not_found", "No accessible element matches the request.", status=404)
        action_iface = node.get_action_iface() if hasattr(node, "get_action_iface") else None
        if action_iface is None:
            raise ToolError("unsupported_capability", "Element does not support actions.", status=409)
        action_name = op.arguments["action"]
        index = 0
        for i in range(action_iface.get_n_actions()):
            if action_name.lower() in str(action_iface.get_action_name(i)).lower():
                index = i
                break
        ok = action_iface.do_action(index)
        if not ok:
            raise ToolError("execution_failed", "Accessibility action was not accepted.", status=500)
        return {"method": "accessibility", "role": op.arguments["role"],
                "name": op.arguments.get("name"), "action": action_name, "performed": True,
                "used_coordinates": False}
    # Coordinate fallback.
    if not caps["x11_input"]:
        raise ToolError("unsupported_capability",
                        "Coordinate input is not available on this desktop session.", status=409)
    if not shutil.which("xdotool"):
        raise ToolError("unsupported_capability", "xdotool is required for coordinate input.", status=409)
    x, y = op.arguments["x"], op.arguments["y"]
    button = {"left": "1", "middle": "2", "right": "3"}[op.arguments["button"]]
    result = _run(["xdotool", "mousemove", "--sync", str(x), str(y), "click", button], timeout=5.0)
    if result.returncode != 0:
        raise ToolError("execution_failed", "Coordinate click failed.", status=500)
    return {"method": "coordinate", "x": x, "y": y, "button": op.arguments["button"],
            "used_coordinates": True, "warning": "Coordinate fallback used; accessibility was preferred."}


def _exec_type(op: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
    caps = desktop_capabilities()
    text = op.arguments["text"]
    if op.arguments["method"] == "accessibility" and op.arguments.get("role"):
        if not caps["atspi"]:
            raise ToolError("unsupported_capability", "Accessibility API is not available.", status=409)
        node = _find_atspi_target(op.arguments["role"], op.arguments.get("name"))
        if node is None:
            raise ToolError("not_found", "No accessible element matches the request.", status=404)
        editable = node.get_editable_text_iface() if hasattr(node, "get_editable_text_iface") else None
        if editable is None:
            raise ToolError("unsupported_capability", "Element is not editable via accessibility.", status=409)
        if op.arguments.get("clear"):
            editable.set_text_contents("")
        editable.insert_text(editable.get_caret_offset(), text, len(text))
        return {"method": "accessibility", "characters": len(text), "used_coordinates": False}
    if not caps["x11_input"]:
        raise ToolError("unsupported_capability", "Keyboard input is not available.", status=409)
    if not shutil.which("xdotool"):
        raise ToolError("unsupported_capability", "xdotool is required for keyboard input.", status=409)
    args = ["xdotool", "type", "--clearmodifiers", "--"]
    if op.arguments.get("clear"):
        args = ["xdotool", "key", "--clearmodifiers", "ctrl+a", "BackSpace", "type", "--clearmodifiers", "--"]
    args.append(text)
    # Rebuild correctly when clear is requested.
    if op.arguments.get("clear"):
        args = ["xdotool", "key", "--clearmodifiers", "ctrl+a", "BackSpace"]
        result = _run(args, timeout=5.0)
        if result.returncode != 0:
            raise ToolError("execution_failed", "Could not clear the field.", status=500)
        args = ["xdotool", "type", "--clearmodifiers", "--", text]
    result = _run(args, timeout=10.0)
    if result.returncode != 0:
        raise ToolError("execution_failed", "Keyboard input failed.", status=500)
    return {"method": "keyboard", "characters": len(text), "used_coordinates": False,
            "warning": "X11 keyboard fallback used."}


def _exec_key(op: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
    caps = desktop_capabilities()
    if not caps["x11_input"] or not shutil.which("xdotool"):
        raise ToolError("unsupported_capability", "Keyboard input is not available.", status=409)
    result = _run(["xdotool", "key", "--clearmodifiers", op.arguments["keys"]], timeout=5.0)
    if result.returncode != 0:
        raise ToolError("execution_failed", "Key combination failed.", status=500)
    return {"keys": op.arguments["keys"], "performed": True, "used_coordinates": False}


def _exec_screenshot(op: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
    caps = desktop_capabilities()
    if not caps["screenshot"]["supported"]:
        raise ToolError("unsupported_capability",
                        "Screenshot capture is not supported on this desktop session: " +
                        str(caps["screenshot"]["reason"]), status=409)
    path = Path(op.arguments["path"])
    check_write_allowed(path)
    ensure_directory(path.parent, must_exist=True)
    tool = "import" if shutil.which("import") else "scrot"
    window_id = op.arguments.get("window_id")
    if caps["screenshot"]["backend"].startswith("wayland"):
        raise ToolError("unsupported_capability", "Wayland screenshot backend not implemented.", status=409)
    if tool == "import":
        cmd = ["import", "-window", (window_id.split(":", 1)[1] if window_id and window_id.startswith("x11:") else "root"), str(path)]
    else:
        cmd = ["scrot", str(path)]
    result = _run(cmd, timeout=10.0)
    if result.returncode != 0 or not path.exists():
        raise ToolError("execution_failed", "Screenshot capture failed.", status=500)
    data = path.read_bytes()
    import hashlib
    return {"path": str(path), "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "backend": caps["screenshot"]["backend"]}


# Task-mode input is scoped to an observed accessibility window and exact element path.
# Unlike global X11 input, it never depends on whichever app happens to have focus.
_TARGET_FIELDS = {
    "window_id": {"type": "string", "pattern": r"atspi:[0-9]+:[0-9]+", "maxLength": 60},
    "application": {"type": "string", "minLength": 1, "maxLength": 120},
    "title": {"type": "string", "maxLength": 300},
    "pid": {"type": "integer", "minimum": 1},
    "element_path": {"type": "array", "minItems": 1, "maxItems": 20,
                     "items": {"type": "integer", "minimum": 0, "maximum": 10000}},
    "role": {"type": "string", "minLength": 1, "maxLength": 64},
    "name": {"type": "string", "minLength": 1, "maxLength": 120},
}
_CLICK_ROLES = {"push button", "button", "menu item", "check menu item", "radio menu item",
                "check box", "radio button", "link", "toggle button", "page tab", "list item"}
_TYPE_ROLES = {"text", "entry", "text field"}


def _window_identity(window_id):
    node = _find_atspi_node(window_id)
    if node is None:
        raise ToolError("not_found", "Accessible window is no longer available.", status=404)
    try:
        app = node.get_application()
        return node, {"window_id": window_id, "application": str(app.get_name() or "")[:120],
                      "title": str(node.get_name() or "")[:300], "pid": int(app.get_process_id())}
    except Exception:
        raise ToolError("unsupported_capability", "Could not verify window identity.", status=409) from None


def _scoped_node(args):
    node, identity = _window_identity(args["window_id"])
    if any(args[key] != value for key, value in identity.items()):
        raise ToolError("scope_mismatch", "Accessible window identity changed.", status=409)
    try:
        for index in args["element_path"]:
            node = node.get_child_at_index(index)
        if (str(node.get_role_name() or "") != args["role"] or
                str(node.get_name() or "") != args["name"]):
            raise ValueError
        states = node.get_state_set()
        if not states.contains(Atspi.StateType.SHOWING) or not states.contains(Atspi.StateType.ENABLED):
            raise ValueError
    except Exception:
        raise ToolError("scope_mismatch", "The proposed accessibility target changed or is not enabled.", status=409) from None
    return node


def _prep_targets(args):
    return build_prepared("desktop.inspect_targets", dict(args), dict(args),
                          "Inspect accessible elements in the approved window", "desktop.read", "low", False)


def _exec_targets(op, ctx):
    root, identity = _window_identity(op.arguments["window_id"])
    elements, queue, count = [], [(root, [])], 0
    while queue and count < 1200 and len(elements) < 100:
        if ctx.cancelled():
            raise ToolError("cancelled", "Inspection cancelled.")
        node, path = queue.pop()
        count += 1
        try:
            name, role = str(node.get_name() or ""), str(node.get_role_name() or "")
            states = node.get_state_set()
            if (path and 0 < len(name) <= 120 and role in _CLICK_ROLES | _TYPE_ROLES
                    and states.contains(Atspi.StateType.SHOWING) and states.contains(Atspi.StateType.ENABLED)):
                elements.append({"element_path": path, "role": role, "name": name})
            if len(path) < 20:
                for index in reversed(range(min(100, node.get_child_count()))):
                    child = node.get_child_at_index(index)
                    if child is not None and len(queue) < 1200:
                        queue.append((child, path + [index]))
        except Exception:
            continue
    return {**identity, "elements": elements, "truncated": bool(queue), "untrusted_content": True}


def _prep_target(args, typing=False):
    roles = _TYPE_ROLES if typing else _CLICK_ROLES
    if args["role"] not in roles:
        raise ToolError("invalid_arguments", "Target role is not supported in task mode.")
    if typing and re.search(r"password|passcode|secret|token|api.key|credential|otp", args["name"], re.I):
        raise ToolError("invalid_arguments", "Task mode cannot type into credential fields.")
    _scoped_node(args)  # bind the identity at preview and verify again at execution
    tool = "desktop.target_type" if typing else "desktop.target_click"
    scope = {key: value for key, value in args.items() if key != "text"}
    if typing:
        scope["text_length"] = len(args["text"])
        scope["text_sha256"] = __import__("hashlib").sha256(args["text"].encode()).hexdigest()
    return build_prepared(tool, dict(args), scope, f"{'Set text in' if typing else 'Click'} {args['name']} in {args['application']}",
                          "desktop.input", "medium", True)


def _exec_target_click(op, ctx):
    if ctx.cancelled():
        raise ToolError("cancelled", "Input cancelled.")
    node = _scoped_node(op.arguments)
    iface = node.get_action_iface()
    if not iface:
        raise ToolError("unsupported_capability", "Target has no accessible action.", status=409)
    for index in range(iface.get_n_actions()):
        if str(iface.get_action_name(index)).lower() in ("click", "activate", "press"):
            if ctx.cancelled():
                raise ToolError("cancelled", "Input cancelled.")
            if iface.do_action(index):
                return {"performed": True, "method": "accessibility", "target": op.scope}
            break
    raise ToolError("execution_failed", "Target did not accept the intended click.", status=409)


def _exec_target_type(op, ctx):
    if ctx.cancelled():
        raise ToolError("cancelled", "Input cancelled.")
    node = _scoped_node(op.arguments)
    iface = node.get_editable_text_iface()
    if not iface:
        raise ToolError("unsupported_capability", "Target is not editable.", status=409)
    if ctx.cancelled() or not iface.set_text_contents(op.arguments["text"]):
        raise ToolError("execution_failed", "Target did not accept the text.", status=409)
    # Verify without returning the field contents.
    text_iface = node.get_text_iface()
    if not text_iface or text_iface.get_text(0, -1) != op.arguments["text"]:
        raise ToolError("verification_failed", "Text could not be verified in the target.", status=409)
    return {"performed": True, "verified": True, "characters": len(op.arguments["text"]), "method": "accessibility"}


def _target_tools():
    return [
        ToolDefinition("desktop.inspect_targets", "desktop", "List named accessible controls with exact window identity and element paths.",
                       {"type": "object", "additionalProperties": False, "required": ["window_id"],
                        "properties": {"window_id": _TARGET_FIELDS["window_id"]}},
                       "desktop.read", "low", False, _prep_targets, _exec_targets),
        ToolDefinition("desktop.target_click", "desktop", "Click an exact accessible target listed by desktop.inspect_targets; never global coordinates.",
                       {"type": "object", "additionalProperties": False, "required": list(_TARGET_FIELDS),
                        "properties": _TARGET_FIELDS}, "desktop.input", "medium", True, _prep_target, _exec_target_click),
        ToolDefinition("desktop.target_type", "desktop", "Replace text in an exact named accessible field; no credential fields.",
                       {"type": "object", "additionalProperties": False, "required": [*list(_TARGET_FIELDS), "text"],
                        "properties": {**_TARGET_FIELDS, "text": {"type": "string", "minLength": 1, "maxLength": 2000}}},
                       "desktop.input", "medium", True, lambda a: _prep_target(a, True), _exec_target_type),
    ]


_EMPTY = {"type": "object", "additionalProperties": False, "properties": {}}
_CAP_SCHEMA = _EMPTY


def build_tools(engine=None) -> List[ToolDefinition]:
    return _target_tools() + [
        ToolDefinition("desktop.capabilities", "desktop", "Detect the desktop environment and supported capabilities.",
                       _CAP_SCHEMA, "desktop.read", "low", False, _prep_capabilities, _exec_capabilities),
        ToolDefinition("desktop.list_apps", "desktop", "List installed desktop applications from .desktop files.",
                       _EMPTY, "desktop.read", "low", False, _prep_list_apps, _exec_list_apps),
        ToolDefinition("desktop.windows", "desktop", "Inspect accessible windows via AT-SPI and X11.",
                       _EMPTY, "desktop.read", "low", False, _prep_windows, _exec_windows),
        ToolDefinition("desktop.inspect_window", "desktop", "Inspect one accessible window and its children.",
                       {"type": "object", "additionalProperties": False, "required": ["window_id"],
                        "properties": {"window_id": {"type": "string", "minLength": 1, "maxLength": 128}}},
                       "desktop.read", "low", False, _prep_inspect_window, _exec_inspect_window),
        ToolDefinition("desktop.launch", "desktop", "Launch an application selected from installed .desktop files.",
                       {"type": "object", "additionalProperties": False, "required": ["app_id"],
                        "properties": {"app_id": {"type": "string", "minLength": 1, "maxLength": 128}}},
                       "desktop.launch", "medium", True, _prep_launch, _exec_launch),
        ToolDefinition("desktop.click", "desktop",
                       "Click using accessibility APIs first; coordinate input is an explicit fallback.",
                       {"type": "object", "additionalProperties": False,
                        "properties": {"role": {"type": "string", "minLength": 1, "maxLength": 128},
                                       "name": {"type": "string", "maxLength": 256},
                                       "action": {"type": "string", "enum": ["click", "activate", "press"]},
                                       "x": {"type": "integer", "minimum": -10000, "maximum": 10000},
                                       "y": {"type": "integer", "minimum": -10000, "maximum": 10000},
                                       "button": {"type": "string", "enum": ["left", "middle", "right"]}}},
                       "desktop.input", "medium", True, _prep_click, _exec_click),
        ToolDefinition("desktop.type", "desktop",
                       "Type text using an accessibility target first, with X11 keyboard fallback.",
                       {"type": "object", "additionalProperties": False, "required": ["text"],
                        "properties": {"text": {"type": "string", "minLength": 1, "maxLength": 2000},
                                       "clear": {"type": "boolean"},
                                       "role": {"type": "string", "minLength": 1, "maxLength": 128},
                                       "name": {"type": "string", "maxLength": 256}}},
                       "desktop.input", "medium", True, _prep_type, _exec_type),
        ToolDefinition("desktop.key", "desktop", "Send a validated key combination through X11 when available.",
                       {"type": "object", "additionalProperties": False, "required": ["keys"],
                        "properties": {"keys": {"type": "string", "minLength": 1, "maxLength": 64,
                                                "pattern": r"[A-Za-z0-9+_-]+"}}},
                       "desktop.input", "medium", True, _prep_key, _exec_key),
        ToolDefinition("desktop.screenshot", "desktop", "Capture an authorized screenshot to a file.",
                       {"type": "object", "additionalProperties": False, "required": ["path"],
                        "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 4096},
                                       "window_id": {"type": "string", "minLength": 1, "maxLength": 128}}},
                       "desktop.screenshot", "medium", True, _prep_screenshot, _exec_screenshot),
    ]

