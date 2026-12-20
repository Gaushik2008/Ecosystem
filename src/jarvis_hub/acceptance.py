"""Opt-in owner-machine runtime checks; results do not include credentials or raw output."""
from __future__ import annotations

import json
import os
import secrets
import subprocess
import tempfile
import threading
import time

from jarvis_hub import dashboard_chat, providers
from jarvis_hub.dispatch import _clean_env

PROVIDERS = ("openjarvis", "claude_code_fcc", "freebuff", "codex")
LIMITATION = ("A matching challenge proves this configured execution path returned the requested "
              "text; it does not independently attest model identity, provider account, privacy "
              "or broader reasoning performance.")


def register(sub):
    p = sub.add_parser("acceptance", help="opt-in live runtime checks (may use provider quota)")
    p.add_argument("--local-chat", action="store_true", help="check the selected local Ollama model")
    p.add_argument("--provider", action="append", choices=PROVIDERS, default=[],
                   help="check one configured foreground provider; repeat for multiple providers")
    p.add_argument("--approve", action="store_true",
                   help="explicitly allow the listed live checks and possible quota usage")
    p.add_argument("--timeout", type=int, choices=range(5, 301), default=120,
                   metavar="SECONDS", help="provider timeout, 5–300 seconds (default 120)")
    p.add_argument("--json", action="store_true", help="structured check outcomes (no model output)")


def _challenge():
    token = "ECOSYSTEM-" + secrets.token_hex(8).upper()
    prompt = ("This is an operator-approved connectivity check. Do not use tools, "
              "read any files, write files, access the network via tools, or change anything. "
              f"Reply with exactly this text and nothing else: {token}")
    return token, prompt


def _row(target, start, status, reason, **fields):
    return {"target": target, "status": status, "reason": reason,
            "elapsed_ms": round((time.monotonic() - start) * 1000), **fields}


def check_local():
    start = time.monotonic()
    token, prompt = _challenge()
    parts = []
    try:
        model = dashboard_chat.stream_reply([{"role": "user", "content": prompt}],
                                            parts.append, threading.Event())
        matched = "".join(parts).strip() == token
        return _row("ollama", start, "passed" if matched else "failed",
                    "challenge_matched" if matched else "unexpected_response", model=model)
    except (OSError, ValueError, RuntimeError):
        return _row("ollama", start, "failed", "local_chat_unavailable_or_invalid_response")


def check_provider(pid, timeout, launch):
    start = time.monotonic()
    token, prompt = _challenge()
    try:
        if not providers.PROVIDERS[pid].available(interactive=False):
            return _row(pid, start, "failed", "provider_not_detected")
        # Never test a provider inside a user's project. A git worktree is
        # necessary for CLIs that require a trusted repository. This is not an
        # OS sandbox: installed clients may still have their usual privileges.
        with tempfile.TemporaryDirectory(prefix="ecosystem-acceptance-") as cwd:
            if pid == "codex":
                done = subprocess.run(["git", "init", "--quiet", "--template=", cwd],
                                      cwd=cwd, env=_clean_env({"GIT_CONFIG_NOSYSTEM": "1",
                                                               "GIT_CONFIG_GLOBAL": os.devnull}),
                                      check=False, capture_output=True, timeout=10)
                if done.returncode:
                    return _row(pid, start, "failed", "scratch_git_init_failed")
            plan = providers.build_plan(pid, prompt, cwd)
            if not plan.argv or plan.mode == "handoff":
                return _row(pid, start, "failed", "provider_not_executable")
            task_id, state, result = launch(plan, prompt, timeout, yes=True, require_output=True)
            if state != "succeeded" or result is None or not result.ok:
                return _row(pid, start, "failed", "provider_execution_failed", task_id=task_id)
            matched = isinstance(result.output, str) and result.output.strip() == token
            return _row(pid, start, "passed" if matched else "failed",
                        "challenge_matched" if matched else "unexpected_response", task_id=task_id)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return _row(pid, start, "failed", "provider_unavailable_or_invalid_configuration")


def command(args, launch):
    requested = list(dict.fromkeys(args.provider))
    if not args.local_chat and not requested:
        print("Select --local-chat and/or --provider. No checks were run.")
        return 2
    if not args.approve:
        print("Live checks may use quota. No checks were run; repeat with --approve to explicitly allow them.")
        return 2
    if requested and os.environ.get("JARVIS_HUB_ALLOW_RUN") != "1":
        print("Provider checks require JARVIS_HUB_ALLOW_RUN=1. No checks were run.")
        return 2
    rows = [check_local()] if args.local_chat else []
    rows.extend(check_provider(pid, args.timeout, launch) for pid in requested)
    passed = all(r["status"] == "passed" for r in rows)
    report = {"version": 1, "passed": passed, "checks": rows, "limitation": LIMITATION}
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for row in rows:
            print(f"{row['status'].upper():6} {row['target']}: {row['reason']} ({row['elapsed_ms']} ms)")
        print(LIMITATION)
    return 0 if passed else 1
