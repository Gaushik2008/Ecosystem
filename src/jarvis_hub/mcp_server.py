"""Minimal MCP server over stdio (newline-delimited JSON-RPC 2.0), standard library only.

Exposes read-only planning, task/workflow status tools and explicitly approved execution.
`platform_run` executes external programs, so it refuses unless BOTH the call has
`confirm: true` AND the server was started with JARVIS_HUB_ALLOW_RUN=1.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any, Dict, Optional

from jarvis_hub import __version__, planner
from jarvis_hub.delegate import propose
from jarvis_hub.dispatch import build_plan, run_plan
from jarvis_hub.doctor import render, run_checks
from jarvis_hub.profiles import DEFAULT_PROFILES
from jarvis_hub.router import recommend

SUPPORTED = "2025-11-25"
_PLATFORMS = list(DEFAULT_PROFILES)
_NO_LLM = {"type": "boolean", "description": "Use offline keyword classification only."}

TOOLS = [
    {
        "name": "platform_delegate",
        "description": ("Propose a platform, trade-offs and hand-off for a task. Read-only. "
                        "Ask before using platform_run with the proposed platform, task and directory."),
        "inputSchema": {"type": "object", "properties": {
            "task": {"type": "string"}, "cwd": {"type": "string"}, "no_llm": _NO_LLM},
            "required": ["task"], "additionalProperties": False},
    },
    {
        "name": "platform_recommend",
        "description": ("Decide which platform should take a task: OpenJarvis, Claude Code via FCC, Freebuff or "
                        "the DO.IT desktop assistant. Returns a ranked comparison with pros, cons and warnings. "
                        "Read-only."),
        "inputSchema": {"type": "object", "properties": {"task": {"type": "string"}, "no_llm": _NO_LLM},
                        "required": ["task"]},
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
    {
        "name": "supervisor_status",
        "description": "Read local background supervisor health and queue counts.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "task_status",
        "description": "Inspect a background task by ID without changing its state.",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}},
                        "required": ["id"], "additionalProperties": False},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "execution_metrics",
        "description": "Aggregate retained execution outcomes, workflow progress and timing. Read-only.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "task_list",
        "description": "List safe foreground and background task history without changing task state.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "workflow_plan",
        "description": "Preview dependencies and suggested platforms for a goal offline. Never executes.",
        "inputSchema": {"type": "object", "properties": {
            "goal": {"type": "string", "minLength": 1, "maxLength": 4096}},
            "required": ["goal"], "additionalProperties": False},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "workflow_list",
        "description": "List authenticated local workflow checkpoint metadata without changing it.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "workflow_status",
        "description": "Inspect one authenticated workflow checkpoint without changing it or launching agents.",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}},
                        "required": ["id"], "additionalProperties": False},
        "annotations": {"readOnlyHint": True},
    },
]


def _text(s: str, error: bool = False) -> Dict[str, Any]:
    return {"content": [{"type": "text", "text": s}], "isError": error}


def call_tool(name: str, args: Dict[str, Any], *, client: str = "") -> Dict[str, Any]:
    if not isinstance(args, dict):
        return _text("Expected an arguments object.", True)
    if name in {"supervisor_status", "task_status"}:
        from jarvis_hub import supervisor
        try:
            if name == "supervisor_status" and not args:
                result = supervisor.status()
            elif name == "task_status" and set(args) == {"id"} and isinstance(args["id"], str):
                result = next((r for r in supervisor.snapshot() if r["id"] == args["id"]), None)
                if not result:
                    return _text("Background task not found.", True)
            else:
                return _text("Invalid status arguments.", True)
        except (OSError, ValueError):
            return _text("Supervisor state unavailable.", True)
        return {**_text(json.dumps(result)), "structuredContent": result}
    if name == "execution_metrics":
        if args:
            return _text("execution_metrics accepts no arguments.", True)
        from jarvis_hub.metrics import snapshot
        try:
            result = snapshot()
        except (OSError, ValueError):
            return _text("Execution metrics unavailable.", True)
        return {**_text(json.dumps(result)), "structuredContent": result}
    if name == "task_list":
        if args:
            return _text("task_list accepts no arguments.", True)
        from jarvis_hub import supervisor, tasks
        try:
            foreground = tasks.snapshot_tasks()
            for row in foreground:
                row.pop("approval_digest", None)
            result = {"version": 1, "foreground": foreground,
                      "background": supervisor.snapshot()}
        except (OSError, ValueError):
            return _text("Task history unavailable.", True)
        return {**_text(json.dumps(result)), "structuredContent": result}
    if name == "workflow_plan":
        if set(args) != {"goal"}:
            return _text("Expected only a goal.", True)
        try:
            preview = planner.plan(args["goal"])
        except ValueError as exc:
            return _text(str(exc), True)
        return {**_text(planner.render(preview)), "structuredContent": preview}
    if name in {"workflow_list", "workflow_status"}:
        from jarvis_hub import checkpoints
        try:
            if name == "workflow_list" and not args:
                result = checkpoints.public_rows()
            elif name == "workflow_status" and set(args) == {"id"} and isinstance(args["id"], str):
                result = checkpoints.public_rows(args["id"])[0]
            else:
                return _text("Invalid workflow status arguments.", True)
        except (OSError, ValueError):
            return _text("Workflow checkpoint state unavailable or workflow not found.", True)
        return {**_text(json.dumps(result)), "structuredContent": result}
    for field in ("task", "platform", "cwd"):
        if field in args:
            value = args[field]
            if not isinstance(value, str) or not value.strip() or "\0" in value:
                return _text(f"Invalid {field}. Expected non-empty text.", True)
    task = args.get("task", "").strip()
    if name == "hub_doctor":
        return _text(render(run_checks()))
    no_llm = args.get("no_llm", False)
    if not isinstance(no_llm, bool):
        return _text("no_llm must be a boolean.", True)
    if name == "platform_recommend":
        if not task:
            return _text("No task given.", True)
        rec = recommend(task, overrides_path=os.environ.get("JARVIS_HUB_OVERRIDES"),
                        use_llm=False if no_llm else None)
        return _text(rec.render())
    if name == "platform_delegate":
        if not task or set(args) - {"task", "cwd", "no_llm"}:
            return _text("Read-only proposal requires a task and optional cwd.", True)
        proposal = propose(task, args.get("cwd") or os.getcwd(), client=client, no_llm=no_llm)
        return {**_text(proposal.render()), "structuredContent": proposal.to_dict()}
    if name in ("platform_plan", "platform_run"):
        platform = str(args.get("platform", ""))
        if platform not in DEFAULT_PROFILES or not task:
            return _text("Need a valid platform and a task.", True)
        cwd = args.get("cwd") or os.getcwd()
        plan = build_plan(platform, task, cwd)
        if name == "platform_plan":
            return {**_text(plan.describe()), "structuredContent": plan.to_dict()}
        if args.get("confirm") is not True:
            return _text("Refused: confirm must be true. Ask the user first.", True)
        if os.environ.get("JARVIS_HUB_ALLOW_RUN") != "1":
            return _text("Refused: the server was not started with JARVIS_HUB_ALLOW_RUN=1.", True)
        res = run_plan(plan, cwd=str(cwd))
        body = res.output if res.ok else f"{res.note}\n{res.output}".strip()
        return _text(f"{plan.describe()}\n\n{body}", not res.ok)
    return _text(f"Unknown tool: {name}", True)


def handle(msg: Dict[str, Any], *, client: str = "") -> Optional[Dict[str, Any]]:
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:        # notification: never answer
        return None

    def ok(result: Any) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def err(code: int, text: str) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": text}}

    if msg.get("jsonrpc") != "2.0" or not isinstance(method, str) or type(mid) not in (str, int):
        mid = None
        return err(-32600, "Invalid request")
    p = msg.get("params", {})
    if not isinstance(p, dict):
        return err(-32602, "Expected an object for params")
    if method == "initialize":
        want = p.get("protocolVersion") or SUPPORTED
        if not isinstance(want, str):
            return err(-32602, "Invalid protocol version")
        return ok({"protocolVersion": want, "capabilities": {"tools": {}},
                   "serverInfo": {"name": "jarvis-hub", "version": __version__}})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method == "tools/call":
        if not isinstance(p.get("name"), str) or not isinstance(p.get("arguments", {}), dict):
            return err(-32602, "Expected a tool name and optional arguments object")
        try:
            return ok(call_tool(p["name"], p.get("arguments", {}), client=client))
        except Exception as exc:  # keep the server alive
            return ok(_text(f"Tool failed ({type(exc).__name__})", True))
    return err(-32601, f"Method not found: {method}")


def serve(stdin=None, stdout=None) -> None:
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    client = ""
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except (ValueError, RecursionError):
            stdout.write(json.dumps({"jsonrpc": "2.0", "id": None,
                                     "error": {"code": -32700, "message": "Parse error"}}) + "\n")
            stdout.flush()
            continue
        if not isinstance(msg, dict):
            continue
        reply = handle(msg, client=client)
        if msg.get("method") == "initialize" and reply and "result" in reply:
            info = msg.get("params", {}).get("clientInfo")
            # Only used to suggest in-process handling. Never grants permissions.
            name = info.get("name") if isinstance(info, dict) else None
            client = name if isinstance(name, str) else ""
        if reply is not None:
            stdout.write(json.dumps(reply) + "\n")
            stdout.flush()


if __name__ == "__main__":
    serve()
