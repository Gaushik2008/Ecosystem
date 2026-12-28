"""Tool registry, validation, permission integration and execution engine."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from jarvis_hub.computer_use.audit import AuditLog
from jarvis_hub.computer_use.contracts import (
    PreparedOperation, ToolContext, ToolDefinition, ToolError, build_prepared,
    validate_schema, canonical_json,
)
from jarvis_hub.computer_use.terminal import TerminalManager, build_tools as build_terminal_tools
from jarvis_hub.computer_use.filesystem import build_tools as build_filesystem_tools
from jarvis_hub.computer_use.browser import BrowserManager, build_tools as build_browser_tools
from jarvis_hub.computer_use.system import build_tools as build_system_tools
from jarvis_hub.computer_use.desktop import build_tools as build_desktop_tools


class ToolEngine:
    def __init__(self, *, audit: Optional[AuditLog] = None,
                 terminal_manager: Optional[TerminalManager] = None,
                 browser_manager: Optional[BrowserManager] = None):
        self.audit = audit or AuditLog()
        self.terminal_manager = terminal_manager or TerminalManager()
        self.browser_manager = browser_manager or BrowserManager()
        self.broker = None
        self._tools: Dict[str, ToolDefinition] = {}
        self._lock = threading.RLock()
        self._desktop_tools = build_desktop_tools(self)
        for builder in (build_terminal_tools, build_filesystem_tools, build_browser_tools,
                        build_system_tools):
            if builder is build_terminal_tools:
                tools = builder(self.terminal_manager)
            elif builder is build_browser_tools:
                tools = builder(self.browser_manager)
            elif builder is build_system_tools:
                tools = builder()
            else:
                tools = builder()
            for tool in tools:
                self.register(tool)
        for tool in self._desktop_tools:
            self.register(tool)

    def register(self, tool: ToolDefinition) -> None:
        with self._lock:
            if tool.name in self._tools:
                raise ValueError(f"Duplicate tool: {tool.name}")
            self._tools[tool.name] = tool

    def get(self, name: str) -> ToolDefinition:
        with self._lock:
            tool = self._tools.get(name)
        if tool is None:
            raise ToolError("not_found", f"Unknown tool: {name}", status=404)
        return tool

    def list_tools(self) -> List[ToolDefinition]:
        with self._lock:
            return list(self._tools.values())

    def prepare(self, tool_name: str, arguments: Any) -> PreparedOperation:
        if not isinstance(arguments, dict):
            raise ToolError("invalid_arguments", "arguments must be a JSON object.")
        tool = self.get(tool_name)
        validate_schema(tool.input_schema, arguments, "$")
        prepared = tool.prepare(arguments)
        if prepared.tool != tool.name:
            raise ToolError("scope_mismatch", "Prepared tool name does not match.")
        # Static permission/protected checks already happened in prepare.
        return prepared

    def execute(self, prepared: PreparedOperation, context: ToolContext) -> Dict[str, Any]:
        tool = self.get(prepared.tool)
        started = time.monotonic()
        try:
            if "task_policy" in prepared.scope:
                from jarvis_hub.computer_use.task_policy import execute_folder
                result = execute_folder(prepared, context)
            else:
                result = tool.execute(prepared, context)
        except ToolError as exc:
            duration = int((time.monotonic() - started) * 1000)
            body = {
                "version": 1, "tool": prepared.tool, "ok": False,
                "state": _state_for_error(exc.code), "error": exc.to_dict(),
                "duration_ms": duration,
            }
            if exc.result:
                body["result"] = exc.result
            self.audit.append("tool.executed", tool=prepared.tool, ok=False,
                              code=exc.code, duration_ms=duration)
            return body
        except Exception as exc:  # noqa: BLE001
            duration = int((time.monotonic() - started) * 1000)
            body = {
                "version": 1, "tool": prepared.tool, "ok": False, "state": "failed",
                "error": {"code": "execution_failed", "message": str(exc)[:500]},
                "duration_ms": duration,
            }
            self.audit.append("tool.executed", tool=prepared.tool, ok=False,
                              code="execution_failed", duration_ms=duration)
            return body
        duration = int((time.monotonic() - started) * 1000)
        body = {
            "version": 1, "tool": prepared.tool, "ok": True, "state": "succeeded",
            "result": result, "risk": prepared.risk, "capability": prepared.capability,
            "mutating": prepared.mutating, "untrusted": True, "duration_ms": duration,
        }
        self.audit.append("tool.executed", tool=prepared.tool, ok=True, duration_ms=duration)
        return body

    def capabilities(self) -> Dict[str, Any]:
        return {
            "version": 1,
            "platform": "linux",
            "tools": [t.public() for t in self.list_tools()],
            "groups": sorted({t.group for t in self.list_tools()}),
            "terminal": {
                "available": True,
                "shell": False,
                "process_management": True,
                "max_managed_processes": 16,
            },
            "filesystem": {
                "available": True,
                "path_safety": "canonical realpath, O_NOFOLLOW, protected system paths",
            },
            "browser": self.browser_manager.capabilities(),
            "desktop": desktop_capabilities(),
            "system": {
                "available": True,
                "process_listing": "names only",
                "model_discovery": "loopback only",
            },
            "permissions": {
                "operation_scoped_approvals": True,
                "emergency_stop": True,
                "audit": "private hash-chained JSONL",
            },
            "router": {"tool_intents": ["browser", "terminal", "filesystem", "desktop", "system"]},
        }

    def emergency_stop(self) -> None:
        self.terminal_manager.stop_all()
        self.browser_manager.emergency_stop()


def _state_for_error(code: str) -> str:
    if code in ("cancelled",):
        return "cancelled"
    if code in ("timed_out",):
        return "timed_out"
    if code in ("permission_denied", "emergency_stop", "robots_disallowed", "origin_not_allowed",
                "access_restricted"):
        return "denied"
    return "failed"


def desktop_capabilities() -> Dict[str, Any]:
    import os as _os
    import shutil as _shutil
    session = _os.environ.get("XDG_SESSION_TYPE") or ("wayland" if _os.environ.get("WAYLAND_DISPLAY")
                                                     else "x11" if _os.environ.get("DISPLAY") else "tty")
    display = bool(_os.environ.get("DISPLAY"))
    wayland = bool(_os.environ.get("WAYLAND_DISPLAY"))
    x11_tools = all(_shutil.which(name) for name in ("xdotool", "xprop", "xwininfo"))
    x11_usable = display and (x11_tools or True)
    atspi = _probe_atspi()
    xwayland = session == "wayland" and display
    screenshot_backend = "none"
    screenshot_supported = False
    if session != "wayland":
        if _shutil.which("import") or _shutil.which("scrot"):
            screenshot_backend = "x11"
            screenshot_supported = True
    else:
        if _shutil.which("grim") or _shutil.which("gnome-screenshot") or _shutil.which("spectacle"):
            screenshot_backend = "wayland"
            screenshot_supported = True
        elif _shutil.which("import") or _shutil.which("scrot"):
            screenshot_backend = "x11_xwayland_partial"
            screenshot_supported = False
    native_wayland_input = bool(_shutil.which("ydotool") or _shutil.which("wtype"))
    return {
        "session_type": session,
        "desktop": _os.environ.get("XDG_CURRENT_DESKTOP", "unknown"),
        "display_available": display,
        "wayland_display_available": wayland,
        "x11_compatibility": x11_usable,
        "xwayland": xwayland,
        "native_wayland_control": native_wayland_input,
        "x11_input": x11_usable and bool(_shutil.which("xdotool")),
        "atspi": atspi,
        "screenshot": {
            "supported": screenshot_supported,
            "backend": screenshot_backend,
            "reason": None if screenshot_supported else (
                "Native Wayland screenshot backend not available; X11/XWayland capture would miss native windows."
                if session == "wayland" else "No X11 screenshot tool found."),
        },
        "input": {
            "accessibility_first": True,
            "coordinate_fallback": x11_usable and bool(_shutil.which("xdotool")),
            "native_wayland": native_wayland_input,
        },
        "accuracy_note": (
            "On Wayland, X11 tools only reach XWayland windows; native Wayland windows and global input "
            "are not accessible unless a native backend such as ydotool/wtype is installed."
            if session == "wayland" else "X11 session."),
    }


def _probe_atspi() -> bool:
    try:
        import gi  # type: ignore
        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi  # type: ignore
        desktop = Atspi.get_desktop(0)
        return desktop.get_child_count() >= 0
    except Exception:
        return False

