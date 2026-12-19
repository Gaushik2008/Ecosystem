"""Platform profiles: what each connected agent platform is good and bad at.

The capability weights (0.0-1.0) are editorial judgments, not measurements.
Override any of them with a JSON file (see ``load_profiles``) to match your own
experience; the router reads whatever is in the profile.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Dict, List, Optional

# Capability dimensions every profile scores on.
DIMENSIONS = (
    "coding",          # writing / fixing code in a project
    "refactor",        # multi-file or repo-wide changes
    "desktop",         # driving apps, browser, OS on the user's machine
    "voice",           # spoken input / spoken reply
    "research",        # web research, reading docs, summarising
    "private",         # keeps data on the user's machine
    "free",            # no or very low monetary cost
    "long_running",    # background / scheduled / multi-hour work
    "quick_chat",      # fast, low-ceremony questions
    "tool_use",        # calling tools, memory, knowledge bases
)


@dataclass(frozen=True)
class PlatformProfile:
    id: str
    name: str
    summary: str
    caps: Dict[str, float]
    pros: List[str] = field(default_factory=list)
    cons: List[str] = field(default_factory=list)
    best_for: List[str] = field(default_factory=list)
    setup_hint: str = ""
    # How Jarvis can start work on it: "in_process", "headless", "sdk", "handoff".
    dispatch_mode: str = "handoff"


DEFAULT_PROFILES: Dict[str, PlatformProfile] = {
    "openjarvis": PlatformProfile(
        id="openjarvis",
        name="OpenJarvis (native agents)",
        summary="Local-first agents with memory, tools, knowledge search and a scheduler.",
        caps=dict(coding=0.5, refactor=0.3, desktop=0.3, voice=0.3, research=0.8,
                  private=1.0, free=1.0, long_running=0.7, quick_chat=0.9, tool_use=0.9),
        pros=[
            "Runs on your machine: data stays local by default",
            "No per-token cost with a local model",
            "Memory, knowledge search, scheduler and 40+ tools built in",
            "Best for quick questions and recurring or background jobs",
        ],
        cons=[
            "Coding quality is capped by the local model you can run",
            "Weak on large multi-file refactors compared with dedicated coding agents",
            "Needs decent hardware for bigger models",
        ],
        best_for=["quick questions", "research", "scheduled jobs", "private data"],
        setup_hint="Install OpenJarvis and run `jarvis serve` (default http://127.0.0.1:8000).",
        dispatch_mode="headless",
    ),
    "claude_code_fcc": PlatformProfile(
        id="claude_code_fcc",
        name="Claude Code via Free Claude Code (FCC)",
        summary="The Claude Code agent loop pointed at free or cheap providers through the FCC proxy.",
        caps=dict(coding=1.0, refactor=1.0, desktop=0.1, voice=0.0, research=0.5,
                  private=0.4, free=0.8, long_running=0.7, quick_chat=0.3, tool_use=0.9),
        pros=[
            "Strongest agent loop here for reading, editing and testing real codebases",
            "Handles repo-wide refactors, tests and git workflows well",
            "Provider is swappable in FCC, with automatic fallback on outages",
            "Free tiers available (limits set by each provider)",
        ],
        cons=[
            "Code and prompts go to whichever provider FCC routes to",
            "Free-tier rate limits and model quality vary by provider",
            "Overkill and slow to start for a one-line question",
            "FCC is an independent project, not endorsed by Anthropic",
        ],
        best_for=["bug fixes", "refactors", "writing tests", "git/PR work"],
        setup_hint="Start `fcc-server`, then run `fcc-claude` (FCC listens on 127.0.0.1:8082).",
        dispatch_mode="headless",
    ),
    "freebuff": PlatformProfile(
        id="freebuff",
        name="Freebuff",
        summary="Free ad-funded coding agent with 9 specialised subagents and hosted models.",
        caps=dict(coding=0.85, refactor=0.85, desktop=0.0, voice=0.0, research=0.7,
                  private=0.2, free=1.0, long_running=0.6, quick_chat=0.5, tool_use=0.8),
        pros=[
            "Free with no API key for the interactive apps",
            "Specialised subagents: context finding, planning, review, browser testing",
            "Desktop app isolates parallel agents in separate git worktrees",
            "Good second opinion when Claude Code via FCC is rate-limited",
        ],
        cons=[
            "Hosted: your code context goes to Freebuff's servers",
            "The CLI has no headless prompt mode; automation needs the SDK and an API key",
            "Free access can be limited by region",
            "Ad-funded, so availability and terms can change",
        ],
        best_for=["free coding help", "parallel agents", "browser-tested app builds"],
        setup_hint="Interactive: `freebuff` or the desktop app. Automated: `npm ci --ignore-scripts` in the runner folder + CODEBUFF_API_KEY.",
        dispatch_mode="sdk",
    ),
    "desktop_assistant": PlatformProfile(
        id="desktop_assistant",
        name="DO.IT Desktop Assistant",
        summary="Voice-controlled desktop companion that opens apps and sites and does simple actions.",
        caps=dict(coding=0.0, refactor=0.0, desktop=1.0, voice=1.0, research=0.2,
                  private=0.6, free=1.0, long_running=0.0, quick_chat=0.6, tool_use=0.5),
        pros=[
            "Hands-free: wake word and spoken replies",
            "Commands (open app, search, timers, music) run locally and instantly",
            "Controls real Chrome and native apps on the desktop",
        ],
        cons=[
            "Not a coding tool",
            "Voice recognition by default goes through Gemini (needs a key)",
            "No inbound API yet: Jarvis can only hand it a command, not run it",
            "Short, simple actions only",
        ],
        best_for=["open/launch things", "voice commands", "music and timers", "browser actions"],
        setup_hint="Run the DO.IT app; set its AI backend to OpenJarvis at http://127.0.0.1:8000/v1.",
        dispatch_mode="handoff",
    ),
    "omega": PlatformProfile(
        id="omega",
        name="Omega (Future AGI)",
        summary="Optional foreground execution of an explicitly configured Omega agent spec.",
        caps=dict(coding=0.5, refactor=0.4, desktop=0.0, voice=0.0, research=0.8,
                  private=0.0, free=0.0, long_running=0.5, quick_chat=0.5, tool_use=0.7),
        pros=["Runs a user-configured agent spec", "Uses Ecosystem's common foreground runner"],
        cons=["External tools and model access depend on the spec; not sandboxed",
              "No automatic routing, durable queue, or background execution in this integration"],
        best_for=["Explicitly approved agent tasks"],
        setup_hint="Configure Omega, then set JARVIS_HUB_OMEGA_BINARY and JARVIS_HUB_OMEGA_SPEC.",
        dispatch_mode="headless",
    ),
    "review": PlatformProfile(
        id="review",
        name="Internal Review Provider",
        summary="Sandboxed local model for independent artifact review. Not user-selectable.",
        caps=dict(coding=0.0, refactor=0.0, desktop=0.0, voice=0.0, research=0.0,
                  private=1.0, free=1.0, long_running=0.0, quick_chat=0.0, tool_use=0.0),
        pros=["Runs in isolated sandbox", "No network access", "Deterministic verification"],
        cons=["Requires JARVIS_HUB_REVIEW_BINARY", "Linux-only", "Not a general-purpose model"],
        best_for=["artifact review", "verification"],
        setup_hint="Set JARVIS_HUB_REVIEW_BINARY to a trusted local model binary (e.g., llama.cpp).",
        dispatch_mode="headless",
    ),

    "ollama": PlatformProfile(
        id="ollama",
        name="Ollama",
        summary="Local Llama/Codellama/whisper models via Ollama engine",
        caps=dict(coding=0.7, refactor=0.6, desktop=0.2, voice=0.1, research=0.8,
                  private=1.0, free=1.0, long_running=0.8, quick_chat=0.9, tool_use=0.8),
        pros=[
            "Runs entirely on the user's machine",
            "Large model catalog, swap models at will",
            "Good for coding assistance and research questions",
            "Free: no per-token cost",
        ],
        cons=[
            "Hardware-dependent: GPU VRAM limits model size",
            "Longer startup to pull/download models",
            "Model quality varies by size and training",
        ],
        best_for=["coding", "research", "local models", "long-running jobs"],
        setup_hint="Run `jarvis-hub up --only ollama`, ensure host http://localhost:11434 is reachable.",
        dispatch_mode="headless",
    ),

    "codex": PlatformProfile(
        id="codex",
        name="OpenAI Codex",
        summary="OpenAI code generation via API",
        caps=dict(coding=1.0, refactor=1.0, desktop=0.1, voice=0.0, research=0.3,
                  private=0.0, free=0.0, long_running=0.2, quick_chat=0.5, tool_use=0.9),
        pros=[
            "Strong code generation and refactoring",
            "Handles many languages and frameworks",
            "Fast feedback loop",
        ],
        cons=[
            "Per-token monetary cost",
            "Data goes to OpenAI servers unless proxy",
            "Limited control over model behavior",
        ],
        best_for=["bug fixes", "refactors", "boilerplate", "test generation"],
        setup_hint="Set OPENAI_API_KEY in environment or Jarvis config.",
        dispatch_mode="headless",
    ),

    "antigravity": PlatformProfile(
        id="antigravity",
        name="Antigravity",
        summary="DAG scheduling experiment (separate branch)",
        caps=dict(coding=0.3, refactor=0.2, desktop=0.0, voice=0.0, research=0.5,
                  private=0.8, free=1.0, long_running=0.9, quick_chat=0.1, tool_use=0.2),
        pros=[
            "Multi-step planning across files",
            "Can orchestrate complex repo-wide workflows",
            "Private: stays on user's machine",
        ],
        cons=[
            "Experimental: not a production-grade scheduler",
            "Limited community and documentation",
            "DAG logic may not match every task",
        ],
        best_for=["DAG workflows", "repo-wide orchestration", "scheduled jobs"],
        setup_hint="Run `jarvis-hub antigravity` on the experiment branch.",
        dispatch_mode="handoff",
    ),

    "claude_website": PlatformProfile(
        id="claude_website",
        name="Claude Website",
        summary="Anthropic Claude via web interface (manual handoff)",
        caps=dict(coding=0.6, refactor=0.5, desktop=0.1, voice=0.0, research=0.7,
                  private=0.2, free=0.8, long_running=0.1, quick_chat=0.4, tool_use=0.5),
        pros=[
            "Strong reasoning and code assistance",
            "Can research and summarize web content",
            "Free-tier available for casual use",
        ],
        cons=[
            "Manual: open Claude.ai and paste task",
            "Network-dependent, rate-limited",
            "Data goes to Anthropic servers",
        ],
        best_for=["research", "complex reasoning", "ideation"],
        setup_hint="Open https://claude.ai/chat manually.",
        dispatch_mode="handoff",
    ),

    "web_ai": PlatformProfile(
        id="web_ai",
        name="Web AI",
        summary="Generic web AI with API proxy or key",
        caps=dict(coding=0.5, refactor=0.4, desktop=0.1, voice=0.0, research=0.6,
                  private=0.1, free=0.7, long_running=0.2, quick_chat=0.5, tool_use=0.4),
        pros=[
            "Flexible: use any proxy or API key",
            "Can integrate multiple services",
            "Good for research and coding",
        ],
        cons=[
            "No default: configure WEB_AI_PROXY or ANTHROPIC_API_KEY",
            "Network-dependent; data leaves machine",
            "Variable quality across providers",
        ],
        best_for=["research", "coding", "ideation"],
        setup_hint="Set WEB_AI_PROXY or ANTHROPIC_API_KEY environment variable.",
        dispatch_mode="handoff",
    ),

    "omega": PlatformProfile(
        id="omega",
        name="Omega",
        summary="External optional executor using omega run",
        caps=dict(coding=0.5, refactor=0.4, desktop=0.1, voice=0.0, research=0.5,
                  private=0.8, free=1.0, long_running=0.9, quick_chat=0.2, tool_use=0.4),
        pros=[
            "External executor with trusted spec",
            "Foreground only, no queue",
            "Long-running capability",
        ],
        cons=[
            "Requires Omega installation and trusted spec",
            "Model connectivity not verified",
            "External agent is not sandboxed",
        ],
        best_for=["long-running", "private", "research"],
        setup_hint="Set JARVIS_HUB_OMEGA_BINARY and JARVIS_HUB_OMEGA_SPEC.",
        dispatch_mode="headless",
    ),
    "agi_omega": PlatformProfile(
        id="agi_omega",
        name="AGI Omega",
        summary="Experimental AGI orchestration layer",
        caps=dict(coding=0.4, refactor=0.3, desktop=0.1, voice=0.0, research=0.5,
                  private=0.9, free=1.0, long_running=0.8, quick_chat=0.1, tool_use=0.3),
        pros=[
            "Experimental AGI orchestration",
            "Highly private: minimal data leaves machine",
            "Long-running capability",
        ],
        cons=[
            "Experimental: no stable release",
            "Limited documentation",
            "Manual handoff only",
        ],
        best_for=["experimental", "long-running", "private"],
        setup_hint="Manual: requires AGI Omega binary installation.",
        dispatch_mode="handoff",
    ),

}


def load_profiles(overrides_path: Optional[str | Path] = None) -> Dict[str, PlatformProfile]:
    """Return default profiles, with optional per-capability overrides from JSON.

    File shape: ``{"freebuff": {"caps": {"private": 0.5}, "cons": ["..."]}}``.
    Unknown platform ids and unknown capability names are ignored.
    """
    profiles = dict(DEFAULT_PROFILES)
    if not overrides_path:
        return profiles
    try:
        path = Path(overrides_path).expanduser()
        if not path.is_file():
            return profiles
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError, RuntimeError):
        return profiles
    if not isinstance(data, dict):
        return profiles
    for pid, patch in data.items():
        base = profiles.get(pid)
        if base is None or not isinstance(patch, dict):
            continue
        caps = dict(base.caps)
        if isinstance(patch.get("caps"), dict):
            for key, val in patch["caps"].items():
                if key in DIMENSIONS and (type(val) is int or (type(val) is float and math.isfinite(val))):
                    caps[key] = float(max(0, min(1, val)))
        notes = {key: value for key in ("pros", "cons")
                 if isinstance(value := patch.get(key), list) and all(isinstance(x, str) for x in value)}
        profiles[pid] = replace(base, caps=caps, **notes)
    return profiles
