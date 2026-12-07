"""Command line: jarvis-hub recommend | plan | run | doctor | mcp | config"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from jarvis_hub import __version__
from jarvis_hub.dispatch import build_plan, run_plan
from jarvis_hub.doctor import render, run_checks
from jarvis_hub.profiles import DEFAULT_PROFILES
from jarvis_hub.router import recommend

CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


def _snippet(kind: str) -> str:
    cmd, args = "jarvis-hub", ["mcp"]
    if kind == "openjarvis":
        servers = json.dumps([{"name": "hub", "command": cmd, "args": args}])
        return ("# add to ~/.openjarvis/config.toml\n[tools.mcp]\nenabled = true\n"
                f"servers = '{servers}'\n")
    if kind == "freebuff":
        return json.dumps({"mcpServers": {"hub": {"command": cmd, "args": args}}},
                          indent=2) + "\n# save as <project>/.agents/mcp.json (check Freebuff's docs for the exact schema)\n"
    raise SystemExit(f"unknown config target: {kind}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="jarvis-hub", description=__doc__)
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("recommend", help="rank platforms for a task (read-only)")
    r.add_argument("task")
    r.add_argument("--top", type=int, default=3)
    r.add_argument("--json", action="store_true")

    for name in ("plan", "run"):
        p = sub.add_parser(name, help=("show" if name == "plan" else "execute") + " the launch plan")
        p.add_argument("--platform", required=True, choices=list(DEFAULT_PROFILES))
        p.add_argument("--cwd", default=os.getcwd())
        p.add_argument("task")
        if name == "run":
            p.add_argument("--yes", action="store_true", help="skip the interactive confirmation")
            p.add_argument("--timeout", type=int, default=600)

    sub.add_parser("doctor", help="check installed tools and services")
    sub.add_parser("mcp", help="run the MCP server on stdio")
    c = sub.add_parser("config", help="print a config snippet")
    c.add_argument("target", choices=["openjarvis", "freebuff"])

    a = ap.parse_args(argv)
    if a.cmd == "recommend":
        rec = recommend(a.task, overrides_path=os.environ.get("JARVIS_HUB_OVERRIDES"))
        print(json.dumps(rec.to_dict(), indent=2) if a.json else rec.render(top_n=a.top))
        return 0
    if a.cmd == "plan":
        print(build_plan(a.platform, a.task, a.cwd).describe())
        return 0
    if a.cmd == "run":
        plan = build_plan(a.platform, a.task, a.cwd)
        print(plan.describe())
        if plan.argv is None:
            return 1
        if not a.yes and input("Run this now? [y/N] ").strip().lower() != "y":
            print("Cancelled.")
            return 1
        res = run_plan(plan, cwd=a.cwd, timeout=a.timeout)
        print(res.output)
        if not res.ok:
            print(res.note, file=sys.stderr)
        return 0 if res.ok else 1
    if a.cmd == "doctor":
        checks = run_checks()
        print(render(checks))
        return 1 if any(s == "fail" for _, s, _ in checks) else 0
    if a.cmd == "mcp":
        from jarvis_hub.mcp_server import serve
        serve()
        return 0
    if a.cmd == "config":
        print(_snippet(a.target))
        return 0
    return 2
