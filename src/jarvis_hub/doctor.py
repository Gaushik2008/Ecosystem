"""Environment checks. Never prints secret values."""

from __future__ import annotations

import os
import shutil
import urllib.request
from typing import List, Tuple

from jarvis_hub.dispatch import RUNNER

Check = Tuple[str, str, str]  # (label, status ok|warn|fail, detail)


def _http(url: str, timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 - loopback only
            return 200 <= r.status < 500
    except Exception:
        return False


def run_checks() -> List[Check]:
    c: List[Check] = []

    def has(name: str, label: str, level: str = "fail", hint: str = "") -> None:
        p = shutil.which(name)
        c.append((label, "ok" if p else level, p or f"not on PATH. {hint}".strip()))

    has("node", "Node.js", "warn", "Needed for DO.IT, Freebuff and its SDK runner.")
    has("claude", "Claude Code CLI", "warn", "Install Claude Code first.")
    has("fcc-claude", "fcc-claude (FCC launcher)", "warn", "Install Free Claude Code.")
    c.append(("FCC proxy 127.0.0.1:8082", "ok" if _http("http://127.0.0.1:8082/v1/models") else "warn",
              "reachable" if _http("http://127.0.0.1:8082/v1/models") else "not reachable (start FCC)"))
    has("jarvis", "OpenJarvis CLI (jarvis)", "warn", "Install OpenJarvis (uv sync).")
    ok = _http("http://127.0.0.1:8000/health")
    c.append(("OpenJarvis server 127.0.0.1:8000", "ok" if ok else "warn",
              "reachable" if ok else "not reachable (run `jarvis serve`)"))
    has("freebuff", "Freebuff CLI", "warn", "npm install -g freebuff")
    c.append(("CODEBUFF_API_KEY", "ok" if os.environ.get("CODEBUFF_API_KEY") else "warn",
              "set" if os.environ.get("CODEBUFF_API_KEY") else "not set (only needed for automated Freebuff)"))
    sdk = RUNNER.parent / "node_modules" / "@codebuff" / "sdk"
    c.append(("Freebuff SDK runner deps", "ok" if sdk.is_dir() else "warn",
              "installed" if sdk.is_dir() else f"run `npm install` in {RUNNER.parent}"))
    from jarvis_hub import classifier
    try:
        cfg = classifier.config_from_env()
        c.append(("LLM task classifier", "ok" if cfg else "warn",
                  f"on ({cfg.base_url})" if cfg else "off: keyword rules only (set JARVIS_HUB_LLM_URL to enable)"))
    except classifier.ClassifierError as exc:
        c.append(("LLM task classifier", "fail", str(exc)))
    c.append(("Run enabled (JARVIS_HUB_ALLOW_RUN)", "ok" if os.environ.get("JARVIS_HUB_ALLOW_RUN") == "1" else "warn",
              "enabled" if os.environ.get("JARVIS_HUB_ALLOW_RUN") == "1" else "off: MCP `platform_run` will refuse (safe default)"))
    return c


def render(checks: List[Check]) -> str:
    icon = {"ok": "[ ok ]", "warn": "[warn]", "fail": "[FAIL]"}
    return "\n".join(f"{icon[s]} {label}: {detail}" for label, s, detail in checks)
