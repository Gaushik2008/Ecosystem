"""Environment checks. Never prints secret values."""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import List, Tuple

from jarvis_hub import feedback, providers, stack
from jarvis_hub.dispatch import RUNNER

Check = Tuple[str, str, str]  # (label, status ok|warn|fail, detail)


def run_checks(*, service_details: dict | None = None) -> List[Check]:
    c: List[Check] = []

    def has(name: str, label: str, level: str = "fail", hint: str = "") -> None:
        p = shutil.which(name)
        c.append((label, "ok" if p else level, p or f"not on PATH. {hint}".strip()))

    node = providers.node_runtime()
    c.append(("Node.js", "ok" if node["installed"] and node["supported"] else "warn", str(node["detail"])))
    has("claude", "Claude Code CLI", "warn", "Install Claude Code first.")
    has("fcc-claude", "fcc-claude (FCC launcher)", "warn", "Install Free Claude Code.")
    has("jarvis", "Ecosystem launcher (jarvis)", "warn",
        "Install jarvis-hub so `jarvis` is the current launcher.")
    has("jarvis-hub", "Ecosystem CLI (jarvis-hub)", "warn",
        "Install jarvis-hub so `jarvis-hub` is on PATH.")
    issues = []
    services = stack.default_services(issues=issues)
    c.extend(("Stack configuration", "fail", issue.detail) for issue in issues)
    fcc_ready = None
    for svc in services:
        if not svc.health_url:
            continue
        started = time.monotonic()
        code = stack.probe(svc.health_url)
        elapsed = round((time.monotonic() - started) * 1000, 2)
        ready = code is not None and 200 <= code < 300
        if svc.name == "fcc":
            fcc_ready = ready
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
    if fcc_ready is not None:
        if fcc_ready:
            c.append(("FCC inference", "warn",
                      "proxy reachable only; real inference is not verified. Run one small `fcc-claude -p` task "
                      "to check the model id and Node compatibility."))
        else:
            c.append(("FCC inference", "warn", "unavailable until the FCC proxy is reachable."))
    try:
        counts = feedback.load()
        c.append(("Local feedback", "ok", f"{len(counts)} rated platforms"))
    except (OSError, ValueError) as exc:
        c.append(("Local feedback", "warn", str(exc)))
    c.append(("Omega (optional)", "ok" if providers.PROVIDERS["omega"].available() else "warn",
              providers.OMEGA_SETUP))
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
    # Local runtime identity and installation hygiene. These checks never print
    # secrets and never modify shell configuration or installed files.
    try:
        import urllib.request
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=0.4) as resp:
            payload = json.loads(resp.read(65536).decode("utf-8", "replace"))
        names = [m.get("name") for m in payload.get("models", []) if isinstance(m, dict) and isinstance(m.get("name"), str)]
        local_chat = [n for n in names if not n.endswith(":cloud") and "cloud" not in n]
        c.append(("Local model service (Ollama)", "ok" if local_chat else "warn",
                  f"reachable; {len(local_chat)} local model(s): " + ", ".join(local_chat[:4]) if local_chat
                  else "reachable but no local chat model is installed"))
    except Exception:
        c.append(("Local model service (Ollama)", "warn", "not reachable at 127.0.0.1:11434; local chat needs Ollama running"))
    try:
        from jarvis_hub import daily
        pet = daily.find_desktop_assistant()
        c.append(("Desktop app (DesktopAssistant)", "ok" if pet else "warn",
                  str(pet) if pet else "not found; set JARVIS_HUB_DOIT_DIR or stack.json doit.cwd"))
    except Exception:
        c.append(("Desktop app (DesktopAssistant)", "warn", "could not locate DesktopAssistant"))
    try:
        import jarvis_hub
        here = Path(jarvis_hub.__file__).resolve()
        in_site = "site-packages" in here.parts or "dist-packages" in here.parts
        c.append(("jarvis_hub code loaded from", "warn" if in_site else "ok",
                  f"{here.parent} (installed copy; refresh after source changes)" if in_site
                  else str(here.parent)))
        stale = []
        for site in (Path.home() / ".local/lib", Path("/usr/local/lib")):
            if site.is_dir():
                for pkg in site.glob("python*/site-packages/jarvis_hub"):
                    if pkg.resolve() != here.parent:
                        stale.append(str(pkg))
        if stale:
            c.append(("Duplicate jarvis_hub installations", "warn",
                      "; ".join(stale[:3]) + f" (running from {here.parent})"))
    except Exception:
        pass
    alias_hits = []
    for rc in (Path.home() / ".bashrc", Path.home() / ".zshrc", Path.home() / ".profile", Path.home() / ".bash_aliases"):
        try:
            if not rc.is_file() or rc.stat().st_size > 200_000:
                continue
            for line in rc.read_text(encoding="utf-8", errors="replace").splitlines():
                stripped = line.strip()
                if stripped.startswith("#"):
                    continue
                if stripped.startswith(("alias jarvis=", "alias jarvis-hub=")) or stripped.startswith(("jarvis()", "jarvis-hub()", "function jarvis")):
                    alias_hits.append(str(rc))
                    break
        except OSError:
            continue
    if alias_hits:
        c.append(("Shell aliases", "warn", "jarvis alias/function found in " + ", ".join(sorted(set(alias_hits)))
                  + " (not modified; make sure it points to the current launcher)"))
    return c


def render(checks: List[Check]) -> str:
    icon = {"ok": "[ ok ]", "warn": "[warn]", "fail": "[FAIL]"}
    return "\n".join(f"{icon[s]} {label}: {detail}" for label, s, detail in checks)
