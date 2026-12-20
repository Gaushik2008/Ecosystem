"""Local, deliberately narrow natural-language computer request parser.

Only recognized, explicit grammars produce a preview. No LLM or inferred
privileged operation is involved. The permission broker still validates every
argument and requires approval plus a separate execution action.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from jarvis_hub.computer_use.contracts import ToolError


def parse_intent(text: str) -> tuple[str, dict]:
    if not isinstance(text, str) or not text.strip() or len(text) > 4096:
        raise ToolError("invalid_request", "Enter a computer request (1–4096 characters).")
    text = text.strip()
    lower = text.casefold()
    if lower in {"system info", "show system info", "show system information", "check system status"}:
        return "system.info", {}
    if lower in {"list managed processes", "show managed processes"}:
        return "terminal.list", {}
    if lower in {"list browser tabs", "show browser tabs"}:
        return "browser.tabs", {}
    if lower in {"list installed apps", "show installed apps"}:
        return "desktop.list_apps", {}
    if lower in {"list windows", "show windows"}:
        return "desktop.windows", {}
    if match := re.fullmatch(r"(?:open|visit)\s+(https?://\S+)", text, re.I):
        url = match[1]
        try:
            if urlsplit(url).hostname:
                return "browser.open", {"url": url}
        except ValueError:
            pass
    if match := re.fullmatch(r"(?:read|read file)\s+(.+)", text, re.I):
        return "filesystem.read", {"path": match[1]}
    if match := re.fullmatch(r"(?:list files in|list directory)\s+(.+)", text, re.I):
        return "filesystem.list", {"path": match[1]}
    if match := re.fullmatch(r"(?:run command|execute command):\s*(.+)", text, re.I):
        return "terminal.exec", {"command": match[1]}
    raise ToolError("unsupported_intent",
                    "Use an explicit request such as 'show system info', 'open https://example.com', "
                    "'read /path/to/file', 'list files in /path', or 'run command: command'. "
                    "For other operations, use Computer controls.")
