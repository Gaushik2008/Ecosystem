"""Minimal MCP server over stdio (newline-delimited JSON-RPC 2.0), standard library only.

Exposes: platform_delegate, platform_recommend, platform_plan, platform_run, hub_doctor.
`platform_run` executes external programs, so it refuses unless BOTH the call has
`confirm: true` AND the server was started with JARVIS_HUB_ALLOW_RUN=1.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any, Dict, Optional

from jarvis_hub import __version__
from jarvis_hub.dispatch import build_plan, run_plan
from jarvis_hub.doctor import render, run_checks
from jarvis_hub.profiles import DEFAULT_PROFILES
from jarvis_hub.router import recommend

SUPPORTED = "2025-11-25"
_PLATFORMS = list(DEFAULT_PROFILES)

TOOLS = [
    {
        "name": "platform_delegate",
        "description": ("CALL THIS FIRST for every task the user gives you. It picks the best ready platform "
                        "(OpenJarvis itself, Claude Code via FCC, Freebuff or DO.IT), and returns the pros, cons and "
                        "the choice. Without confirm it only proposes: show the user the choice and ask one yes/no. "
                        "With confirm=true (after the user said yes) it hands the task to the chosen platform. "
                        "If the choice is OpenJarvis, do the task yourself."),
        "inputSchema": {"type": "object", "properties": {
            "task": {"type": "string"}, "cwd": {"type": "string"}, "confirm": {"type": "boolean"}},
            "required": ["task"]},
    },
    {
        "name": "platform_recommend",
        "description": ("Decide which platform should take a task: OpenJarvis, Claude Code via FCC, Freebuff or "
                        "the DO.IT desktop assistant. Returns a ranked comparison with pros, cons and warnings. "
                        "Read-only."),
        "inputSchema": {"type": "object", "properties": {"task": {"type": "string"}}, "required": ["task"]},
    },
    {
        "name": "platform_plan",
        "description": "Show the exact launch plan (command and notes) for a platform. Runs nothing.",
        "inputSchema": {"type": "object", "properties": {
            "platform": {"type": "string", "enum": _PLATFORMS}, "task": {"type": "string"},
            "cwd": {"type": "string"}}, "required": ["platform", "task"]},
    },
    {
        "name": "platform_run",
        "description": ("Launch a task on a platform. Starts an external program that can edit files. Requires "
                        "confirm=true and the server env JARVIS_HUB_ALLOW_RUN=1. Ask the user before calling."),
        "inputSchema": {"type": "object", "properties": {
            "platform": {"type": "string", "enum": _PLATFORMS}, "task": {"type": "string"},
            "cwd": {"type": "string"}, "confirm": {"type": "boolean"}}, "required": ["platform", "task", "confirm"]},
    },
    {
        "name": "hub_doctor",
        "description": "Check which platforms and services are installed and reachable. Read-only.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _text(s: str, error: bool = False) -> Dict[str, Any]:
    return {"content": [{"type": "text", "text": s}], "isError": error}


def _delegate(task: str, args: Dict[str, Any]) -> Dict[str, Any]:
    """Pick the best ready platform and hand the task over (after confirmation)."""
    if not task:
        return _text("No task given.", True)
    rec = recommend(task, overrides_path=os.environ.get("JARVIS_HUB_OVERRIDES"))
    choice = next((s for s in rec.ranked if s.available is not False), rec.best)
    pid = choice.profile.id
    report = rec.render(top_n=2)
    if pid == "openjarvis":
        return _text(f"{report}\n\nDECISION: OpenJarvis (you) is the best fit. Do this task yourself; "
                     "no hand-off needed.")
    cwd = args.get("cwd") or os.getcwd()
    plan = build_plan(pid, task, cwd)
    head = f"{report}\n\nDECISION: hand off to {choice.profile.name}.\n{plan.describe()}"
    if plan.argv is None:
        return _text(f"{head}\n\nThis platform cannot be launched automatically. Tell the user exactly this.")
    if args.get("confirm") is not True:
        return _text(f"{head}\n\nNOT STARTED. Show the user this choice (with the pros and cons) and ask "
                     "yes/no. If they say yes, call platform_delegate again with confirm=true.")
    if os.environ.get("JARVIS_HUB_ALLOW_RUN") != "1":
        return _text(f"{head}\n\nRefused: the server was not started with JARVIS_HUB_ALLOW_RUN=1.", True)
    res = run_plan(plan, cwd=str(cwd))
    body = res.output if res.ok else f"{res.note}\n{res.output}".strip()
    return _text(f"{head}\n\n{body}", not res.ok)


def call_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    args = args or {}
    task = str(args.get("task", "")).strip()
    if name == "hub_doctor":
        return _text(render(run_checks()))
    if name == "platform_recommend":
        if not task:
            return _text("No task given.", True)
        rec = recommend(task, overrides_path=os.environ.get("JARVIS_HUB_OVERRIDES"))
        return _text(rec.render())
    if name == "platform_delegate":
        return _delegate(task, args)
    if name in ("platform_plan", "platform_run"):
        platform = str(args.get("platform", ""))
        if platform not in DEFAULT_PROFILES or not task:
            return _text("Need a valid platform and a task.", True)
        cwd = args.get("cwd") or os.getcwd()
        plan = build_plan(platform, task, cwd)
        if name == "platform_plan":
            return _text(plan.describe())
        if args.get("confirm") is not True:
            return _text("Refused: confirm must be true. Ask the user first.", True)
        if os.environ.get("JARVIS_HUB_ALLOW_RUN") != "1":
            return _text("Refused: the server was not started with JARVIS_HUB_ALLOW_RUN=1.", True)
        res = run_plan(plan, cwd=str(cwd))
        body = res.output if res.ok else f"{res.note}\n{res.output}".strip()
        return _text(f"{plan.describe()}\n\n{body}", not res.ok)
    return _text(f"Unknown tool: {name}", True)


def handle(msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:        # notification: never answer
        return None

    def ok(result: Any) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def err(code: int, text: str) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": text}}

    if method == "initialize":
        want = (msg.get("params") or {}).get("protocolVersion") or SUPPORTED
        return ok({"protocolVersion": want, "capabilities": {"tools": {}},
                   "serverInfo": {"name": "jarvis-hub", "version": __version__}})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method == "tools/call":
        p = msg.get("params") or {}
        try:
            return ok(call_tool(str(p.get("name", "")), p.get("arguments") or {}))
        except Exception as exc:  # keep the server alive
            return ok(_text(f"Tool crashed: {type(exc).__name__}: {exc}", True))
    return err(-32601, f"Method not found: {method}")


def serve(stdin=None, stdout=None) -> None:
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            stdout.write(json.dumps({"jsonrpc": "2.0", "id": None,
                                     "error": {"code": -32700, "message": "Parse error"}}) + "\n")
            stdout.flush()
            continue
        if not isinstance(msg, dict):
            continue
        reply = handle(msg)
        if reply is not None:
            stdout.write(json.dumps(reply) + "\n")
            stdout.flush()


if __name__ == "__main__":
    serve()
