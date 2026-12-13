"""Environment checks. Never prints secret values."""

from __future__ import annotations

import os
import shutil
import time
from typing import List, Tuple

from jarvis_hub import feedback, stack
from jarvis_hub.dispatch import RUNNER

Check = Tuple[str, str, str]  # (label, status ok|warn|fail, detail)


def run_checks(*, service_details: dict | None = None) -> List[Check]:
    c: List[Check] = []

    def has(name: str, label: str, level: str = "fail", hint: str = "") -> None:
        p = shutil.which(name)
        c.append((label, "ok" if p else level, p or f"not on PATH. {hint}".strip()))

    has("node", "Node.js", "warn", "Needed for DO.IT, Freebuff and its SDK runner.")
    has("claude", "Claude Code CLI", "warn", "Install Claude Code first.")
    has("fcc-claude", "fcc-claude (FCC launcher)", "warn", "Install Free Claude Code.")
    has("jarvis", "OpenJarvis CLI (jarvis)", "warn", "Install OpenJarvis (uv sync).")
    issues = []
    services = stack.default_services(issues=issues)
    c.extend(("Stack configuration", "fail", issue.detail) for issue in issues)
    for svc in services:
        if not svc.health_url:
            continue
        started = time.monotonic()
        code = stack.probe(svc.health_url)
        elapsed = round((time.monotonic() - started) * 1000, 2)
        ready = code is not None and 200 <= code < 300
        detail = f"HTTP {code}" if code is not None else "not reachable"
        label = f"{svc.name} {svc.health_url}"
        remedy = None
        if code is None:
            remedy = f"Check stack.json and preview startup with jarvis-hub up --only {svc.name} --dry-run."
        elif not ready:
            remedy = "Check the configured health endpoint and service logs before restarting."
        if service_details is not None:
            service_details[label] = {
                "service": svc.name, "elapsed_ms": elapsed, "http_status": code,
                "error_code": None if ready else ("unreachable" if code is None else "http_error"),
                "remediation": remedy,
            }
        c.append((label, "ok" if ready else "warn", detail))
    try:
        counts = feedback.load()
        c.append(("Local feedback", "ok", f"{len(counts)} rated platforms"))
    except (OSError, ValueError) as exc:
        c.append(("Local feedback", "warn", str(exc)))
    has("freebuff", "Freebuff CLI", "warn", "npm install -g freebuff")
    c.append(("CODEBUFF_API_KEY", "ok" if os.environ.get("CODEBUFF_API_KEY") else "warn",
              "set" if os.environ.get("CODEBUFF_API_KEY") else "not set (only needed for automated Freebuff)"))
    sdk = RUNNER.parent / "node_modules" / "@codebuff" / "sdk" / "package.json"
    c.append(("Freebuff SDK runner deps", "ok" if sdk.is_file() else "warn",
              "installed" if sdk.is_file() else f"run `npm ci --ignore-scripts` in {RUNNER.parent}"))
    from jarvis_hub import classifier
    try:
        cfg = classifier.config_from_env()
        c.append(("LLM task classifier", "ok" if cfg else "warn",
                  "on (configured endpoint)" if cfg else "off: keyword rules only (set JARVIS_HUB_LLM_URL to enable)"))
    except classifier.ClassifierError as exc:
        c.append(("LLM task classifier", "fail", str(exc)))
    c.append(("Run enabled (JARVIS_HUB_ALLOW_RUN)", "ok" if os.environ.get("JARVIS_HUB_ALLOW_RUN") == "1" else "warn",
              "enabled" if os.environ.get("JARVIS_HUB_ALLOW_RUN") == "1" else "off: MCP `platform_run` will refuse (safe default)"))
    return c


def render(checks: List[Check]) -> str:
    icon = {"ok": "[ ok ]", "warn": "[warn]", "fail": "[FAIL]"}
    return "\n".join(f"{icon[s]} {label}: {detail}" for label, s, detail in checks)
