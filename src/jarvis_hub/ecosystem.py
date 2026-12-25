"""Ecosystem command backend shared by the native OpenJarvis interface and MCP.

Every answer comes from a live backend: provider probes, the local Ollama
engine, SQLite task/workflow records, service health probes or filesystem
checks. Nothing here fabricates task state, output or health.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from jarvis_hub import checkpoints, db, doctor, preferences, stack, supervisor, tasks
from jarvis_hub.http_client import build_opener, endpoint_host
from jarvis_hub.profiles import DEFAULT_PROFILES
from jarvis_hub.providers import PROVIDERS, node_runtime

SELECTABLE_PROVIDERS = tuple(pid for pid in DEFAULT_PROFILES if pid != "review")
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")
MAX_RESPONSE = 1024 * 1024

COMMANDS = (
    "agents", "models", "tasks", "workflows", "projects", "history", "review",
    "status", "doctor", "settings", "services", "logs", "research", "memory", "agency", "help",
)

# Lean toolset for the native OpenJarvis chat. All other Ecosystem tools remain
# available through MCP and `jarvis-hub`; fewer schemas cut local prompt latency.
CHAT_TOOLS = (
    "ecosystem_command", "platform_delegate", "platform_run",
)


def _result(text: str, *, ok: bool = True, structured: Optional[dict] = None) -> Dict[str, Any]:
    return {"ok": ok, "text": text, "structured": structured}


_PROBE_CACHE: Dict[Tuple[Any, ...], Tuple[float, Tuple[Optional[bool], Optional[bool]]]] = {}


def _clear_probe_cache() -> None:
    _PROBE_CACHE.clear()


def _probe_cache_seconds() -> float:
    raw = os.environ.get("JARVIS_HUB_PROBE_CACHE_SECONDS", "5")
    try:
        return max(0.0, min(60.0, float(raw)))
    except ValueError:
        return 5.0


def provider_state(pid: str) -> Dict[str, Any]:
    """Return the six-state breakdown for a provider.

    States: installed, configured, reachable, authenticated, execution_tested, unavailable.
    Each is a boolean or None (unknown/not applicable).
    """
    provider = PROVIDERS.get(pid)
    profile = DEFAULT_PROFILES.get(pid)
    if provider is None or profile is None:
        return {"installed": None, "configured": None, "reachable": None,
                "authenticated": None, "execution_tested": None, "unavailable": True}
    automation, interactive = _provider_ready(pid)
    # A missing key is not evidence of missing account-based CLI auth, and
    # CLI discovery is not an end-to-end authentication or inference test.
    import shutil
    binaries = {"openjarvis": ("jarvis",), "claude_code_fcc": ("fcc-claude", "claude"),
                "codex": ("codex",), "antigravity": ("antigravity",)}
    installed = (all(shutil.which(binary) for binary in binaries[pid])
                 if pid in binaries else True if automation is True or interactive is True else None)
    configured = None
    if pid == "freebuff":
        configured = bool(os.environ.get("CODEBUFF_API_KEY"))
    elif pid == "codex":
        configured = True if os.environ.get("OPENAI_API_KEY") else None
    elif pid in ("web_ai", "omega", "agi_omega"):
        configured = automation
    # Only these probes contact a configured service; executable discovery
    # alone says nothing about service reachability.
    reachable = automation if pid in ("ollama", "claude_code_fcc") else None
    authenticated = None
    # execution_tested: has a real task succeeded (tracked via metrics)
    execution_tested = False
    try:
        from jarvis_hub import metrics
        snap = metrics.snapshot()
        rel = snap.get("reliability", {}).get(pid, {})
        execution_tested = rel.get("successes", 0) > 0
    except Exception:
        execution_tested = False
    # unavailable: not reachable and not interactive
    unavailable = automation is False and interactive is False
    return {
        "installed": installed,
        "configured": configured,
        "reachable": reachable,
        "authenticated": authenticated,
        "execution_tested": execution_tested,
        "unavailable": unavailable,
    }


def _provider_ready(pid: str) -> Tuple[Optional[bool], Optional[bool]]:
    provider = PROVIDERS.get(pid)
    if provider is None:
        return None, None
    key = (pid, os.environ.get("JARVIS_HUB_HOME", ""), os.environ.get("PATH", ""),
           bool(os.environ.get("CODEBUFF_API_KEY")))
    ttl = 0 if pid == "omega" else _probe_cache_seconds()
    now = time.monotonic()
    if ttl:
        cached = _PROBE_CACHE.get(key)
        if cached and cached[0] > now:
            return cached[1]
    automation = interactive = None
    try:
        automation = provider.available(interactive=False)
    except Exception:
        automation = None
    try:
        interactive = provider.available(interactive=True)
    except Exception:
        interactive = None
    result = (automation, interactive)
    if ttl:
        _PROBE_CACHE[key] = (now + ttl, result)
    return result


def _ready_label(automation: Optional[bool], interactive: Optional[bool], mode: str,
                 pid: Optional[str] = None) -> str:
    if mode == "handoff" or automation is None:
        return "manual handoff" if mode == "handoff" else "not detected"
    if automation is True:
        if pid == "omega":
            return "configured (unverified)"
        if pid in ("claude_code_fcc", "codex"):
            # Proxy/package health does not prove model or inference compatibility.
            return "reachable (unverified)"
        return "ready"
    if interactive is True:
        return "CLI only"
    return "not detected"


def _provider_status_detail(pid: str, status: str) -> str:
    if pid == "omega":
        from jarvis_hub.providers import OMEGA_SETUP
        return OMEGA_SETUP
    if pid == "claude_code_fcc":
        if status == "reachable (unverified)":
            return ("FCC proxy health only; real inference is not verified. Run one small "
                    "`fcc-claude -p` task to check the model id and Node compatibility.")
        if status == "not detected":
            return "Install fcc-claude and claude, then start the FCC proxy (jarvis-hub up --only fcc)."
    if pid == "freebuff":
        if status == "degraded":
            detail = node_runtime().get("detail") or "unsupported Node.js runtime"
            return f"Automated Freebuff cannot run safely: {detail}. Update Node, install @codebuff/sdk and set CODEBUFF_API_KEY."
        if status == "CLI only":
            return "Interactive Freebuff CLI found; automated launch needs Node >= 18, @codebuff/sdk and CODEBUFF_API_KEY."
    if pid == "ollama":
        if status == "not detected":
            return "Ollama: engine not running or not configured. Start with `jarvis-hub up --only ollama`."
        if status == "reachable": return "Ollama engine is reachable."
    if pid == "codex":
        if status == "reachable (unverified)":
            return "OpenAI Codex CLI detected; authentication and real inference are unverified. Run one small approved task to confirm."
        if status == "not detected":
            return "OpenAI Codex CLI not detected. Install and authenticate the Codex CLI."
    if pid == "antigravity":
        if status == "not detected":
            return "Antigravity: DAG scheduler binary not installed. Run `jarvis-hub antigravity` on experiment branch."
    if pid == "claude_website":
        return "Claude Website: manual handoff; network availability is not probed. Open https://claude.ai/chat manually."
    if pid == "web_ai":
        if status == "not detected":
            return "Web AI: no proxy/API key configured. Set WEB_AI_PROXY or ANTHROPIC_API_KEY."
    if pid == "agi_omega":
        if status == "not detected":
            return "AGI Omega: binary not installed. Manual handoff only."
    return ""


def agent_status() -> List[Dict[str, Any]]:
    selected = preferences.selected_provider()
    rows = []
    for pid in SELECTABLE_PROVIDERS:
        profile = DEFAULT_PROFILES[pid]
        automation, interactive = _provider_ready(pid)
        status = _ready_label(automation, interactive, profile.dispatch_mode, pid)
        if pid == "freebuff" and automation is True and not node_runtime()["supported"]:
            status = "degraded"
        rows.append({
            "id": pid, "name": profile.name, "mode": profile.dispatch_mode,
            "automation_ready": automation, "interactive_ready": interactive,
            "status": status, "status_detail": _provider_status_detail(pid, status),
            "selected": selected == pid, "auto": selected is None,
            "summary": profile.summary, "setup_hint": profile.setup_hint,
        })
    return rows


def agents_text(rows: List[Dict[str, Any]]) -> str:
    selected = next((r["id"] for r in rows if r["selected"]), None)
    lines = ["Ecosystem agent platforms (selection: " + (selected or "automatic") + ")"]
    for row in rows:
        mark = "*" if row["selected"] else " "
        lines.append(f" {mark} {row['id']:18} {row['status']:22} {row['name']}")
        if row.get("status_detail") and not (row["status"] == "ready"):
            lines.append("      " + row["status_detail"])
    lines.append("Use /agents use <id> for a manual provider, or /agents auto for automatic selection.")
    return "\n".join(lines)


def _openjarvis_config() -> Dict[str, str]:
    path = Path(os.environ.get("OPENJARVIS_CONFIG") or Path.home() / ".openjarvis" / "config.toml")
    values = {"engine": "ollama", "host": "http://localhost:11434", "default_model": ""}
    if not path.is_file():
        return values
    section = ""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return values
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            continue
        if "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if "#" in value and value[:1] not in ("'", '"'):
            value = value.split("#", 1)[0].strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if section == "engine" and key == "default":
            values["engine"] = value
        elif section == "engine.ollama" and key == "host":
            values["host"] = value
        elif section == "intelligence" and key == "default_model":
            values["default_model"] = value
    return values


def _fetch_ollama_models(host: str) -> List[str]:
    url = host.rstrip("/") + "/api/tags"
    if endpoint_host(url) is None:
        raise ValueError("Configured Ollama host is not a valid http(s) URL.")
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with build_opener(url).open(request, timeout=2.0) as response:
            raw = response.read(MAX_RESPONSE + 1)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise ValueError(f"Ollama engine is not reachable at {host}.") from exc
    if len(raw) > MAX_RESPONSE:
        raise ValueError("Ollama model list is too large.")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError) as exc:
        raise ValueError("Ollama returned an invalid model list.") from exc
    entries = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        raise ValueError("Ollama returned an invalid model list.")
    names = set()
    for entry in entries:
        name = entry.get("name") if isinstance(entry, dict) else None
        if isinstance(name, str) and _MODEL_RE.fullmatch(name):
            names.add(name)
    return sorted(names)


def models_info() -> Dict[str, Any]:
    cfg = _openjarvis_config()
    if cfg["engine"] not in ("ollama", ""):
        raise ValueError(
            f"Model switching uses the local Ollama engine. OpenJarvis is configured for '{cfg['engine']}'."
        )
    return {
        "engine": cfg["engine"] or "ollama",
        "host": cfg["host"],
        "default_model": cfg["default_model"],
        "selected": preferences.selected_model(),
        "models": _fetch_ollama_models(cfg["host"]),
    }


def models_text(info: Dict[str, Any]) -> str:
    selected = info["selected"] or info["default_model"] or "config default"
    lines = [
        f"Models for OpenJarvis engine '{info['engine']}' at {info['host']}",
        f"Current selection: {selected}",
    ]
    if not info["models"]:
        lines.append("No models reported by the engine.")
    for name in info["models"]:
        mark = "*" if name == info["selected"] else " "
        default = " (OpenJarvis default)" if name == info["default_model"] else ""
        lines.append(f" {mark} {name}{default}")
    lines.append("Use /models use <id> to select a model for OpenJarvis launches, or /models use auto to clear.")
    return "\n".join(lines)


def _task_lists() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    foreground = tasks.snapshot_tasks()
    for row in foreground:
        row.pop("approval_digest", None)
    background = supervisor.snapshot()
    return foreground, background


def _task_events(task_id: str) -> List[Dict[str, Any]]:
    if not db.db_path().exists():
        return []
    with db.connect(read_only=True) as conn:
        return db.get_task_events(conn, task_id)


def _tasks_text(foreground: List[Dict[str, Any]], background: List[Dict[str, Any]]) -> str:
    lines = []
    if foreground:
        lines.append("Foreground tasks:")
        for row in foreground[:20]:
            lines.append(f"  {row['id']}  {row['state']:18} {row['platform']:18} {row['updated_at']}")
    if background:
        lines.append("Background tasks:")
        for row in background[:20]:
            lines.append(f"  {row['id']}  {row['state']:18} {row['platform']:18} queued/updated {row['updated_at']}")
    if not lines:
        return "No tasks recorded."
    lines.append("Use /tasks show <id> for execution events, or /logs <id>.")
    return "\n".join(lines)


def _find_task(task_id: str, foreground: List[Dict[str, Any]], background: List[Dict[str, Any]]):
    for row in (*foreground, *background):
        if row["id"] == task_id:
            return row
    return None


def _task_detail(row: Dict[str, Any]) -> Dict[str, Any]:
    detail = dict(row)
    detail["events"] = _task_events(row["id"])
    return detail


def _task_detail_text(detail: Dict[str, Any]) -> str:
    lines = [
        f"Task {detail['id']}",
        f"State: {detail['state']}",
        f"Platform: {detail['platform']}",
        f"Created: {detail['created_at']}",
        f"Updated: {detail['updated_at']}",
        f"Exit code: {detail.get('exit_code', 'unavailable')}",
        "Task text, working directory and output are not stored.",
    ]
    events = detail.get("events") or []
    lines.append("Execution events:")
    if events:
        for event in events:
            lines.append(f"  - {event['state']} at {event['at']}")
    else:
        lines.append("  (no recorded state events)")
    return "\n".join(lines)


def _services_status() -> Dict[str, Any]:
    issues: List[Any] = []
    services = stack.default_services(issues=issues)
    rows = []
    for issue in issues:
        rows.append({"name": "stack", "status": "failed", "detail": issue.detail, "ready": False})
    services = stack.status_services(services)
    try:
        outcomes = stack.status(services)
    except (OSError, ValueError) as exc:
        rows.append({"name": "stack", "status": "failed", "detail": str(exc), "ready": False})
        outcomes = []
    for outcome in outcomes:
        rows.append({"name": outcome.name, "status": outcome.status,
                     "detail": outcome.detail, "ready": outcome.ready})
    return {"services": rows, "render": stack.render(outcomes) if outcomes else ""}


def _status_text(services: Dict[str, Any], agents: List[Dict[str, Any]], gate: bool) -> str:
    lines = ["Service health:"]
    if services["render"]:
        lines.extend("  " + line for line in services["render"].splitlines())
    else:
        lines.append("  no service outcomes")
    for row in services["services"]:
        if row["name"] == "stack" and row["status"] == "failed":
            lines.append(f"  [failed] stack: {row['detail']}")
    lines.append("Provider health:")
    for row in agents:
        mark = "*" if row["selected"] else " "
        lines.append(f" {mark} {row['id']:18} {row['status']}")
    try:
        sup = supervisor.status()
        lines.append("Supervisor: " + (json.dumps(sup, sort_keys=True) if isinstance(sup, dict) else str(sup)))
    except (OSError, ValueError) as exc:
        lines.append(f"Supervisor: unavailable ({exc})")
    lines.append("Run enabled (JARVIS_HUB_ALLOW_RUN): " + ("enabled" if gate else "off (platform_run/service_up refuse safely)"))
    return "\n".join(lines)


def _review_rows(workflow_id: Optional[str]) -> List[Dict[str, Any]]:
    if not workflow_id:
        pass
    elif not isinstance(workflow_id, str):
        raise ValueError("Invalid workflow id.")
    else:
        try:
            uuid.UUID(workflow_id)
        except ValueError:
            raise ValueError("Invalid workflow id.") from None
    if not db.db_path().exists():
        return []
    with db.connect(read_only=True) as conn:
        if workflow_id:
            rows = conn.execute(
                """SELECT id, workflow_id, producer_step, consumer_step, reviewer_provider,
                          verdict, method, reviewed_at FROM review_evidence
                   WHERE workflow_id = ? ORDER BY created_ts DESC LIMIT 20""",
                (workflow_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT id, workflow_id, producer_step, consumer_step, reviewer_provider,
                          verdict, method, reviewed_at FROM review_evidence
                   ORDER BY created_ts DESC LIMIT 20"""
            ).fetchall()
    return [dict(row) for row in rows]


def _count_review_rows() -> int:
    """Return the exact number of recorded review-evidence rows."""
    if not db.db_path().exists():
        return 0
    with db.connect(read_only=True) as conn:
        return int(conn.execute("SELECT COUNT(*) FROM review_evidence").fetchone()[0])


def _review_text(workflow_id: Optional[str]) -> str:
    gate = os.environ.get("JARVIS_HUB_ALLOW_RUN") == "1"
    lines = [
        "Approval gate: " + ("JARVIS_HUB_ALLOW_RUN=1 is set" if gate else "JARVIS_HUB_ALLOW_RUN is not set"),
        "platform_run and service_up require confirm=true and JARVIS_HUB_ALLOW_RUN=1.",
    ]
    foreground, background = _task_lists()
    pending = [r for r in foreground if r["state"] == "awaiting_approval"]
    if pending:
        lines.append("Pending task approvals:")
        for row in pending:
            lines.append(f"  {row['id']}  {row['platform']}  {row['updated_at']}")
    else:
        lines.append("Pending task approvals: none")
    try:
        workflows = checkpoints.public_rows()
    except (OSError, ValueError):
        workflows = []
    waiting = []
    for wf in workflows:
        for step in wf.get("steps", []):
            if step.get("status") == "awaiting_approval":
                waiting.append((wf["id"], step.get("step"), step.get("platform")))
    if waiting:
        lines.append("Pending workflow approvals:")
        for wid, step, platform in waiting:
            lines.append(f"  workflow {wid} step {step} ({platform})")
    else:
        lines.append("Pending workflow approvals: none")
    evidence = _review_rows(workflow_id)
    lines.append("Review evidence" + (f" for workflow {workflow_id}" if workflow_id else " (latest 20)") + ":")
    if evidence:
        for row in evidence:
            lines.append(
                f"  workflow {row['workflow_id']} step {row['producer_step']}->{row['consumer_step']}: "
                f"{row['verdict']} ({row['method']}, {row['reviewed_at']})"
            )
    else:
        lines.append("  no review evidence recorded")
    return "\n".join(lines)


def _settings_text(data: Dict[str, Any]) -> str:
    project = data["project"]
    workspace = data["projects"].get(project) if project else "(current directory)"
    lines = [
        "Ecosystem settings (" + str(preferences.settings_path()) + ")",
        "Provider: " + (data["provider"] or "automatic"),
        "Model: " + (data["model"] or "OpenJarvis config default"),
        "Active project: " + (project or "none"),
        "Workspace: " + (workspace or "(current directory)"),
        "Registered projects: " + str(len(data["projects"])),
        "Run enabled (JARVIS_HUB_ALLOW_RUN): " + ("enabled" if os.environ.get("JARVIS_HUB_ALLOW_RUN") == "1" else "off"),
        "Use /settings set provider|model|workspace <value>, or /settings reset.",
    ]
    return "\n".join(lines)


def _cmd_agents(args: List[str]) -> Dict[str, Any]:
    if not args or args[0] in ("list", "show"):
        rows = agent_status()
        return _result(agents_text(rows), structured={"providers": rows})
    action = args[0]
    if action in ("use", "select", "switch"):
        if len(args) != 2:
            return _result("Usage: /agents use <id>", ok=False)
        preferences.set_provider(args[1])
        rows = agent_status()
        return _result(agents_text(rows), structured={"providers": rows})
    if action == "auto":
        preferences.set_provider(None)
        rows = agent_status()
        return _result(agents_text(rows), structured={"providers": rows})
    if action == "info" and len(args) == 2:
        pid = args[1]
        row = next((r for r in agent_status() if r["id"] == pid), None)
        if row is None:
            return _result(f"Unknown agent platform: {pid}", ok=False)
        profile = DEFAULT_PROFILES[pid]
        lines = [f"{row['name']} ({pid})", profile.summary, f"Status: {row['status']}"]
        if row.get("status_detail"):
            lines.append(f"Detail: {row['status_detail']}")
        lines.extend(["Pros:", *[f"- {x}" for x in profile.pros], "Cons:",
                      *[f"- {x}" for x in profile.cons], f"Setup: {profile.setup_hint}"])
        return _result("\n".join(lines), structured=row)
    return _result("Usage: /agents [use <id>|auto|info <id>]", ok=False)


def _cmd_models(args: List[str]) -> Dict[str, Any]:
    if not args or args[0] == "list":
        info = models_info()
        return _result(models_text(info), structured=info)
    if args[0] in ("use", "select", "switch"):
        if len(args) != 2:
            return _result("Usage: /models use <id>", ok=False)
        choice = args[1]
        if choice.strip().lower() in ("auto", "clear", "default"):
            preferences.set_model(None)
            info = models_info()
            return _result("Model selection cleared.\n" + models_text(info), structured=info)
        if not _MODEL_RE.fullmatch(choice):
            return _result(
                f"Invalid model id '{choice}'. Use letters, digits, '.', '_', ':', '/' or '-' (max 256 chars).",
                ok=False,
            )
        info = models_info()
        if choice not in info["models"]:
            return _result(f"Model '{choice}' is not reported by Ollama at {info['host']}.", ok=False,
                           structured=info)
        preferences.set_model(choice)
        info = models_info()
        return _result(models_text(info), structured=info)
    return _result("Usage: /models [use <id>|auto]", ok=False)


def _cmd_research(args: List[str]) -> Dict[str, Any]:
    """Run source-grounded research on a query."""
    from jarvis_hub import preferences

    # Parse query from args or ask for one
    if not args:
        # Ask the user for a query
        return _result("Usage: /research <question>\n\n"
                       "Example: /research What is quantum computing?",
                       ok=False)
    query = " ".join(args)

    # Make sure it ends with a question mark or is a statement
    if not query.endswith("?"):
        query += "?"

    # Research is always needed for structured questions
    from jarvis_hub.research import research, needs_research
    if not needs_research(query):
        return _result(f"This doesn't require source research: {query}", ok=False)

    # Run research
    result = research(query)

    # Format the answer
    answer = result.answer

    # Also show brief summary in structured form
    structured = {
        "query": result.query,
        "needs_research": result.needs_research,
        "total_sources": result.total_sources,
        "verified_sources": result.verified_sources,
        "answer_length": len(answer),
        "citations_count": len(result.citations),
        "evidence_count": len(result.evidence),
        "contradictions": len(result.contradictions),
        "unresolved": len(result.unresolved_uncertainties),
        "answer_preview": answer[:500] if answer else "",
    }

    return _result(answer, structured=structured)


def _cmd_memory(args: List[str]) -> Dict[str, Any]:
    """Manage persistent memory."""
    from jarvis_hub import memory

    if not args:
        return _result(
            "Usage: /memory [list|save <text>|delete <id>|export|context <task>]\n"
            "  /memory list [global|project <name>]\n"
            "  /memory save <text> [global|project <name>] [category <cat>]\n"
            "  /memory delete <id>\n"
            "  /memory export\n"
            "  /memory context <task> [project <name>]",
            ok=False,
        )

    action = args[0].lower()

    if action == "list":
        scope = None
        project = None
        if len(args) >= 2:
            if args[1] == "global":
                scope = "global"
            elif args[1] == "project" and len(args) >= 3:
                scope = "project"
                project = args[2]
        entries = memory.retrieve_memories(scope=scope, project=project, limit=50)
        if not entries:
            return _result("No memories found.")
        lines = [f"Memories ({len(entries)}):"]
        for e in entries:
            scope_str = f"[{e.scope}]"
            proj_str = f" ({e.project})" if e.project else ""
            lines.append(f"  {e.memory_id}  {scope_str}{proj_str}  {e.category}: {e.content[:80]}")
        return _result("\n".join(lines), structured={"count": len(entries)})

    if action == "save":
        if len(args) < 2:
            return _result("Usage: /memory save <text> [global|project <name>] [category <cat>]", ok=False)
        # Parse text and options
        text_parts = []
        scope = "global"
        project = None
        category = "fact"
        i = 1
        while i < len(args):
            if args[i] == "global":
                scope = "global"
                i += 1
            elif args[i] == "project" and i + 1 < len(args):
                scope = "project"
                project = args[i + 1]
                i += 2
            elif args[i] == "category" and i + 1 < len(args):
                category = args[i + 1]
                i += 2
            else:
                text_parts.append(args[i])
                i += 1
        text = " ".join(text_parts)
        if not text:
            return _result("Provide text to save.", ok=False)
        try:
            entry = memory.save_memory(
                text, scope=scope, project=project, category=category, source="user",
            )
            return _result(f"Saved memory {entry.memory_id}: {entry.content}")
        except (ValueError, OSError) as exc:
            return _result(str(exc), ok=False)

    if action == "delete":
        if len(args) < 2:
            return _result("Usage: /memory delete <id>", ok=False)
        if memory.delete_memory(args[1]):
            return _result(f"Deleted memory {args[1]}.")
        return _result(f"Memory not found: {args[1]}", ok=False)

    if action == "export":
        data = memory.export_memories()
        return _result(json.dumps(data, indent=2), structured={"count": len(data)})

    if action == "context":
        if len(args) < 2:
            return _result("Usage: /memory context <task> [project <name>]", ok=False)
        task_parts = []
        project = None
        i = 1
        while i < len(args):
            if args[i] == "project" and i + 1 < len(args):
                project = args[i + 1]
                i += 2
            else:
                task_parts.append(args[i])
                i += 1
        task = " ".join(task_parts)
        ctx = memory.get_context_for_task(task, project=project, authorized_for_disclosure=True)
        return _result(ctx if ctx else "No relevant memories found.")

    return _result(f"Unknown memory action: {action}. Use /memory for help.", ok=False)


def _cmd_tasks(args: List[str]) -> Dict[str, Any]:
    foreground, background = _task_lists()
    if not args or args[0] == "list":
        return _result(_tasks_text(foreground, background),
                       structured={"version": 1, "foreground": foreground, "background": background})
    if args[0] in ("show", "status") and len(args) == 2:
        row = _find_task(args[1], foreground, background)
        if row is None:
            return _result("Task not found.", ok=False)
        detail = _task_detail(row)
        return _result(_task_detail_text(detail), structured=detail)
    return _result("Usage: /tasks [list|show <id>]", ok=False)


def _cmd_workflows(args: List[str]) -> Dict[str, Any]:
    if not args or args[0] == "list":
        rows = checkpoints.public_rows()
        if not rows:
            return _result("No workflows recorded.", structured=[])
        lines = []
        for row in rows[:20]:
            steps = row.get("steps", [])
            done = sum(1 for step in steps if step.get("status") == "succeeded")
            lines.append(f"{row['id']}  {row['state']:20} steps {done}/{len(steps)}  {row['updated_at']}")
        lines.append("Use /workflows show <id> for details.")
        return _result("\n".join(lines), structured=rows)
    if args[0] == "show" and len(args) == 2:
        row, = checkpoints.public_rows(args[1])
        lines = [f"Workflow {row['id']}", f"State: {row['state']}", f"Updated: {row['updated_at']}",
                 "Steps:"]
        for step in row.get("steps", []):
            lines.append(
                f"  {step.get('step')}. {step.get('status')}  {step.get('platform')}  "
                f"depends_on={step.get('depends_on')}  task={step.get('task_id')}"
            )
        return _result("\n".join(lines), structured=row)
    return _result("Usage: /workflows [list|show <id>]", ok=False)


def _cmd_projects(args: List[str]) -> Dict[str, Any]:
    if not args or args[0] in ("list", "show"):
        rows = preferences.projects_snapshot()
        if not rows:
            return _result("No projects registered. Use /projects add <path> [name].", structured=[])
        lines = ["Projects:"]
        for row in rows:
            mark = "*" if row["current"] else " "
            state = "" if row["exists"] else " (missing)"
            lines.append(f" {mark} {row['name']:20} {row['path']}{state}")
        lines.append("Use /projects use <name> to make it the workspace for delegation.")
        return _result("\n".join(lines), structured=rows)
    action = args[0]
    if action in ("add", "register") and 2 <= len(args) <= 3:
        project = preferences.add_project(args[1], args[2] if len(args) == 3 else None)
        return _result(f"Project '{project['name']}' registered at {project['path']}.", structured=project)
    if action in ("use", "select") and len(args) == 2:
        project = preferences.use_project(args[1])
        return _result(f"Active workspace: {project['name']} ({project['path']}).", structured=project)
    if action in ("remove", "delete") and len(args) == 2:
        project = preferences.remove_project(args[1])
        return _result(f"Project '{project['name']}' removed.", structured=project)
    if action in ("current", "workspace"):
        rows = [r for r in preferences.projects_snapshot() if r["current"]]
        if not rows:
            return _result("No active project. Workspace defaults to the current directory.")
        return _result(f"Active workspace: {rows[0]['name']} ({rows[0]['path']}).", structured=rows[0])
    return _result("Usage: /projects [add <path> [name]|use <name>|remove <name>|current]", ok=False)


def _cmd_history() -> Dict[str, Any]:
    foreground, background = _task_lists()
    text = ("OpenJarvis /history shows the chat conversation. Execution history:\n"
            + _tasks_text(foreground, background))
    return _result(text, structured={"note": "OpenJarvis native /history is preserved for chat history.",
                                     "foreground": foreground, "background": background})


def _cmd_review(args: List[str]) -> Dict[str, Any]:
    if len(args) > 1 or (args and args[0] in ("approve", "deny", "cancel")):
        return _result(
            "Approvals are per-launch: ask the user, then call platform_run or service_up with confirm=true. "
            "Use /review [workflow-id] to inspect review evidence and pending approvals.",
            ok=False,
        )
    workflow_id = args[0] if args else None
    text = _review_text(workflow_id)
    return _result(text, structured={"workflow_id": workflow_id, "evidence": _review_rows(workflow_id)})


def _cmd_status() -> Dict[str, Any]:
    agents = agent_status()
    services = _services_status()
    gate = os.environ.get("JARVIS_HUB_ALLOW_RUN") == "1"
    text = _status_text(services, agents, gate)
    return _result(text, structured={"providers": agents, "services": services["services"], "run_enabled": gate})


def _cmd_doctor() -> Dict[str, Any]:
    checks = doctor.run_checks()
    report = doctor.render(checks)
    structured = [{"name": name, "status": state, "detail": detail} for name, state, detail in checks]
    return _result(report, ok=True, structured={"checks": structured})


def _cmd_settings(args: List[str]) -> Dict[str, Any]:
    if not args or args[0] in ("show", "list"):
        data = preferences.load()
        return _result(_settings_text(data), structured=data)
    if args[0] == "set":
        if len(args) < 3:
            return _result("Usage: /settings set provider|model|workspace <value>", ok=False)
        key = args[1].lower()
        value = " ".join(args[2:])
        if key in ("provider", "agent"):
            preferences.set_provider(value)
        elif key == "model":
            if value.strip().lower() in ("auto", "clear", "default"):
                preferences.set_model(None)
            else:
                if not _MODEL_RE.fullmatch(value):
                    return _result(
                        f"Invalid model id '{value}'. Use letters, digits, '.', '_', ':', '/' or '-' (max 256 chars).",
                        ok=False,
                    )
                info = models_info()
                if value not in info["models"]:
                    return _result(f"Model '{value}' is not reported by Ollama at {info['host']}.", ok=False)
                preferences.set_model(value)
        elif key in ("workspace", "project"):
            if value in preferences.load()["projects"]:
                preferences.use_project(value)
            elif os.path.isdir(os.path.expanduser(value)):
                project = preferences.add_project(value)
                preferences.use_project(project["name"])
            else:
                return _result(f"Unknown project or directory: {value}", ok=False)
        else:
            return _result("Unknown setting. Use provider, model or workspace.", ok=False)
        data = preferences.load()
        return _result(_settings_text(data), structured=data)
    if args[0] == "reset":
        preferences.reset()
        data = preferences.load()
        return _result("Provider, model and active project reset; registered projects kept.\n" + _settings_text(data),
                       structured=data)
    return _result("Usage: /settings [show|set <key> <value>|reset]", ok=False)


def _cmd_services(args: List[str]) -> Dict[str, Any]:
    if not args or args[0] == "status":
        services = _services_status()
        text = services["render"] or "No service outcomes."
        return _result("Service health:\n" + text + "\nUse /services status. Starting or stopping services needs approval via service_up/service_down.",
                       structured={"services": services["services"]})
    action = args[0].lower()
    if action in ("up", "start", "down", "stop"):
        tool = "service_up" if action in ("up", "start") else "service_down"
        return _result(
            f"Approval required. Ask the user before starting or stopping services. "
            f"Only after approval call {tool} with confirm=true and the chosen service names.",
            structured={"requires_approval": True, "action": action, "tool": tool, "services": args[1:]},
        )
    return _result("Usage: /services [status|up <names>|down <names>]", ok=False)


def _cmd_logs(args: List[str]) -> Dict[str, Any]:
    foreground, background = _task_lists()
    combined = [*foreground, *background]
    if args:
        row = _find_task(args[0], foreground, background)
        if row is None:
            return _result("Task not found.", ok=False)
    elif combined:
        row = combined[0]
    else:
        return _result("No tasks recorded.", structured={"events": []})
    detail = _task_detail(row)
    return _result(_task_detail_text(detail), structured=detail)


def commands_help() -> str:
    return ("Ecosystem commands (OpenJarvis native /quit /exit /clear /model /runtime /help /history are unchanged):\n"
            "  /agents [use <id>|auto|info <id>]       list or switch agent provider\n"
            "  /agency [list|search <query>|show <id>|prompt <id> <task>]  specialist roles (read-only)\n"
            "  /models [use <id>|auto]                 list live Ollama models or switch model\n"
            "  /tasks [list|show <id>]                 task history and execution events\n"
            "  /workflows [list|show <id>]             workflow checkpoints\n"
            "  /projects [add <path> [name]|use <name>|remove <name>|current]\n"
            "  /history                                task execution history (chat /history stays native)\n"
            "  /review [<workflow-id>]                 pending approvals and review evidence\n"
            "  /status                                 service and provider health\n"
            "  /doctor                                 diagnostics\n"
            "  /settings [show|set provider|model|workspace <value>|reset]\n"
            "  /services [status|up <names>|down <names>]\n"
            "  /logs [<task-id>]                       execution events for a task\n"
            "  /research <question>              source-grounded research with citations\n"
            "  /memory [list|save|delete|export|context]  persistent memory management")


def run_command(text: str, *, client: str = "") -> Dict[str, Any]:
    if not isinstance(text, str) or not text.strip():
        return _result("No command given.", ok=False)
    if len(text) > 4096 or not text.isprintable():
        return _result("Command is too long or contains control characters.", ok=False)
    try:
        parts = shlex.split(text.strip())
    except ValueError:
        return _result("Unbalanced quotes in command.", ok=False)
    if not parts:
        return _result("No command given.", ok=False)
    raw = parts[0]
    name = raw.lstrip("/").lower()
    args = parts[1:]
    try:
        if name == "help":
            return _result(commands_help(), structured={"commands": list(COMMANDS)})
        if name == "agency":
            from jarvis_hub import agency
            return agency.slash(args)
        if name == "agents":
            return _cmd_agents(args)
        if name == "models":
            return _cmd_models(args)
        if name == "tasks":
            return _cmd_tasks(args)
        if name in ("workflows", "workflow"):
            return _cmd_workflows(args)
        if name in ("projects", "project"):
            return _cmd_projects(args)
        if name == "history":
            return _cmd_history()
        if name == "review":
            return _cmd_review(args)
        if name == "status":
            return _cmd_status()
        if name == "doctor":
            return _cmd_doctor()
        if name == "settings":
            return _cmd_settings(args)
        if name in ("services", "service"):
            return _cmd_services(args)
        if name == "logs":
            return _cmd_logs(args)
        if name == "research":
            return _cmd_research(args)
        if name == "memory":
            return _cmd_memory(args)
    except (ValueError, OSError) as exc:
        return _result(str(exc), ok=False)
    return _result(f"Unknown command: {raw}. Use /help for the command list.", ok=False)


def _read_small(path: Path, limit: int = 4096) -> str:
    try:
        if not path.is_file():
            return ""
        with path.open("rb") as handle:
            raw = handle.read(limit + 1)
        if len(raw) > limit:
            return ""
        return raw.decode("utf-8", "replace").strip()
    except OSError:
        return ""


def _git_branch(workspace: str) -> str:
    """Read the current Git branch without running a process or touching secrets."""
    root = Path(workspace)
    marker = root / ".git"
    gitdir: Optional[Path] = None
    if marker.is_dir():
        gitdir = marker
    elif marker.is_file():
        pointer = _read_small(marker)
        if pointer.startswith("gitdir:"):
            target = pointer.split(":", 1)[1].strip()
            if target and "\0" not in target:
                gitdir = Path(target) if os.path.isabs(target) else (root / target).resolve()
    if gitdir is None:
        return "unknown"
    head = _read_small(gitdir / "HEAD")
    if head.startswith("ref: refs/heads/"):
        branch = head[len("ref: refs/heads/"):]
        if branch and re.fullmatch(r"[A-Za-z0-9._/-]{1,200}", branch):
            return branch
        return "unknown"
    if re.fullmatch(r"[0-9a-f]{40}", head):
        return head[:7] + " (detached)"
    return "unknown"


_TASK_BUCKETS = {
    "created": "queued", "queued": "queued", "pending": "queued", "planned": "queued",
    "awaiting_approval": "approvals",
    "approved": "running", "running": "running", "claimed": "running",
    "succeeded": "completed",
    "failed": "failed", "timed_out": "failed",
    "cancelled": "stopped", "interrupted": "stopped",
}
_WORKFLOW_BUCKETS = {
    "planned": "queued", "pending": "queued", "awaiting_approval": "queued",
    "running": "running", "cancelling": "running",
    "succeeded": "completed",
    "failed": "failed", "unknown": "failed", "interrupted": "failed",
    "completion_uncertain": "failed",
    "cancelled": "stopped", "unavailable": "stopped", "handoff": "stopped",
    "local_only": "stopped", "in_process": "stopped",
}


def _bucket_counts(rows: List[Dict[str, Any]], mapping: Dict[str, str]) -> Dict[str, int]:
    counts = {name: 0 for name in ("running", "queued", "completed", "failed", "approvals", "stopped", "other")}
    for row in rows:
        state = str(row.get("state") or "unknown")
        counts[mapping.get(state, "other")] += 1
    return counts


def _verification_counts() -> Dict[str, int]:
    if not db.db_path().exists():
        return {"passed": 0, "failed": 0}
    try:
        with db.connect(read_only=True) as conn:
            rows = conn.execute(
                """SELECT state, COUNT(*) AS n FROM runtime_events
                   WHERE entity_type = 'task' AND category = 'verification' GROUP BY state"""
            ).fetchall()
    except Exception:
        return {"passed": 0, "failed": 0}
    counts = {"passed": 0, "failed": 0}
    for row in rows:
        state = str(row["state"])
        counts[state] = counts.get(state, 0) + int(row["n"])
    return counts


def _state_counts(rows: List[Dict[str, Any]]) -> str:
    counts: Dict[str, int] = {}
    for row in rows:
        state = str(row.get("state") or "unknown")
        counts[state] = counts.get(state, 0) + 1
    summary = f"{len(rows)} total"
    if counts:
        summary += " (" + ", ".join(f"{name} {count}" for name, count in sorted(counts.items())) + ")"
    return summary


def overview() -> str:
    """Compact live startup summary for the native OpenJarvis terminal."""
    data = preferences.load()
    projects = preferences.projects_snapshot()
    current = next((row for row in projects if row.get("current")), None)
    workspace_path = current["path"] if current else os.getcwd()
    workspace = f"{current['name']} ({current['path']})" if current else workspace_path
    branch = _git_branch(workspace_path)
    cfg = _openjarvis_config()
    selected = preferences.selected_model()
    model = selected or cfg.get("default_model") or "(config default)"
    engine = cfg.get("engine") or "ollama"
    rows = agent_status()
    selected_provider = next((row["id"] for row in rows if row["selected"]), None)
    provider_bits = ", ".join(f"{row['id']}={row['status']}" for row in rows)
    try:
        foreground = tasks.snapshot_tasks()
    except (OSError, ValueError):
        foreground = []
    try:
        background = supervisor.snapshot()
    except (OSError, ValueError):
        background = []
    try:
        workflows = checkpoints.public_rows()
    except (OSError, ValueError):
        workflows = []
    task_rows = [*foreground, *background]
    task_counts = _bucket_counts(task_rows, _TASK_BUCKETS)
    workflow_counts = _bucket_counts(workflows, _WORKFLOW_BUCKETS)
    pending_workflow_approvals = sum(
        1 for wf in workflows for step in wf.get("steps", [])
        if isinstance(step, dict) and step.get("status") == "awaiting_approval"
    )
    approvals = task_counts["approvals"] + pending_workflow_approvals
    verification = _verification_counts()
    try:
        review_count = _count_review_rows()
    except Exception:
        review_count = 0
    recent = []
    for row in task_rows:
        recent.append((str(row.get("updated_at") or ""),
                       f"task {str(row.get('id', ''))[:8]} {row.get('state')}"))
    for row in workflows:
        recent.append((str(row.get("updated_at") or ""),
                       f"workflow {str(row.get('id', ''))[:8]} {row.get('state')}"))
    latest = max(recent, key=lambda item: item[0], default=None)
    recent_text = f"{latest[1]} at {latest[0]}" if latest else "none"
    stopped_tasks = f", stopped {task_counts['stopped']}" if task_counts["stopped"] else ""
    stopped_workflows = f", stopped {workflow_counts['stopped']}" if workflow_counts["stopped"] else ""
    lines = [
        "Ecosystem overview",
        f"  Workspace: {workspace} | Git: {branch}",
        f"  Provider: {selected_provider or 'automatic'} | {provider_bits}",
        f"  Model: {model} (engine: {engine})",
        (f"  Tasks: running {task_counts['running']}, queued {task_counts['queued']}, "
         f"completed {task_counts['completed']}, failed {task_counts['failed']}{stopped_tasks}, "
         f"approvals {approvals} ({len(task_rows)} total)"),
        (f"  Workflows: running {workflow_counts['running']}, queued {workflow_counts['queued']}, "
         f"completed {workflow_counts['completed']}, failed {workflow_counts['failed']}{stopped_workflows} "
         f"({len(workflows)} total) | Verification: passed {verification.get('passed', 0)}, "
         f"failed {verification.get('failed', 0)} | Review evidence: {review_count}"),
        f"  Recent: {recent_text}",
        "  Commands: /agents /agency /models /tasks /workflows /projects /review /status /doctor /settings /services /logs /help",
        "  Native OpenJarvis: /quit /exit /clear /model /runtime /help /history",
    ]
    return "\n".join(lines)


__all__ = ["CHAT_TOOLS", "COMMANDS", "agent_status", "commands_help", "models_info", "overview", "run_command", "provider_state"]
