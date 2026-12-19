"""Trusted provider adapters. Routing weights never grant execution capabilities."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import stat
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Callable, Dict, List, Optional

from jarvis_hub import stack

RUNNER = Path(__file__).resolve().parent / "runners" / "freebuff" / "index.mjs"


Lookup = Callable[[str], bool]


def _installed(name: str) -> bool:
    return shutil.which(name) is not None


def sdk_ready(which: Lookup = _installed) -> bool:
    return bool(which("node") and os.environ.get("CODEBUFF_API_KEY")
                and (RUNNER.parent / "node_modules/@codebuff/sdk/package.json").is_file())


MIN_NODE_MAJOR = 18


def parse_node_major(text: str) -> Optional[int]:
    match = re.match(r"^v?(\d+)\.", (text or "").strip())
    return int(match.group(1)) if match else None


def node_runtime() -> Dict[str, object]:
    """Bounded Node.js runtime probe for compatibility diagnostics."""
    path = shutil.which("node")
    if not path:
        return {"installed": False, "path": None, "version": None, "major": None,
                "supported": False,
                "detail": "not on PATH. Needed for the Freebuff SDK runner."}
    try:
        result = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=1.5)
        version = (result.stdout or result.stderr or "").strip()
        returncode = result.returncode
    except (OSError, subprocess.SubprocessError):
        return {"installed": True, "path": path, "version": None, "major": None,
                "supported": False, "detail": "version probe failed or timed out."}
    major = parse_node_major(version)
    supported = returncode == 0 and major is not None and major >= MIN_NODE_MAJOR
    detail = version or "unknown version"
    if not supported:
        detail += f" (need Node >= {MIN_NODE_MAJOR}; use a current LTS release)"
    return {"installed": True, "path": path, "version": version or None, "major": major,
            "supported": supported, "detail": detail}


@dataclass
class LaunchPlan:
    platform_id: str
    mode: str                        # headless | sdk | handoff
    argv: Optional[List[str]] = None
    env_extra: Dict[str, str] = field(default_factory=dict, repr=False)
    stdin: Optional[str] = field(default=None, repr=False)
    instructions: str = ""
    verified: bool = True            # False = flags assumed, not confirmed on the real tool

    cwd: Optional[str] = None
    cancelled: Optional[Callable[[], bool]] = field(default=None, repr=False)
    expected_artifact: str | None = None
    config_fingerprint: str | None = field(default=None, repr=False)

    def to_dict(self) -> dict:
        """Public fields only. Keep SDK input and environment out of plans."""
        return {**({"expected_artifact": self.expected_artifact} if self.expected_artifact is not None else {}),
                "platform": self.platform_id, "mode": self.mode, "argv": self.argv,
                "cwd": self.cwd or os.getcwd(), "instructions": self.instructions, "verified": self.verified}

    def describe(self) -> str:
        tag = "" if self.verified else " (flags NOT verified on a real install)"
        cmd = "(no command)"
        if self.argv:
            cmd = subprocess.list2cmdline(self.argv) if os.name == "nt" else shlex.join(self.argv)
        artifact = f"\nExpected artifact: {self.expected_artifact!r}" if self.expected_artifact is not None else ""
        return f"[{self.platform_id}] mode={self.mode}{tag}\ndirectory: {self.cwd or os.getcwd()}\ncommand: {cmd}\n{self.instructions}{artifact}"


@dataclass(frozen=True)
class Provider:
    """Provider-specific planning and readiness for the common process runner."""

    id: str
    mode: str
    plan: Callable[[str, str], LaunchPlan]
    probe: Callable[[Lookup], bool | None]
    background: bool = False
    interactive_cli: str | None = None
    review: bool = False

    @property
    def capabilities(self) -> frozenset[str]:
        if self.mode == "handoff":
            return frozenset({"handoff"})
        if self.review:
            return frozenset({"review"})
        capabilities = {"foreground", "timeout", "cancellation"}
        if self.background:
            capabilities.add("background")
        return frozenset(capabilities)

    def available(self, which: Lookup = _installed, *, interactive: bool = False) -> bool | None:
        """Interactive recommendations may include a CLI without automation support."""
        if interactive and self.interactive_cli and which(self.interactive_cli):
            return True
        return self.probe(which)


def _prompt(task: str) -> list[str]:
    return ["--", task] if task.startswith("-") else [task]


def _selected_model() -> str | None:
    """Return the user's selected model, or None. Selection is validated on save."""
    try:
        from jarvis_hub import preferences
        model = preferences.selected_model()
    except (OSError, ValueError):
        return None
    if not isinstance(model, str) or not model or any(ord(c) < 33 or ord(c) > 126 for c in model):
        return None
    return model


def _openjarvis_plan(task: str, cwd: str) -> LaunchPlan:
    model = _selected_model()
    model_args = ["-m", model] if model else []
    note = f" with model {model}" if model else ""
    return LaunchPlan(
        "openjarvis", "headless", argv=["jarvis", "ask", *model_args, *_prompt(task)], cwd=cwd,
        instructions=f"Runs the task through OpenJarvis's own agent (documented `jarvis ask`){note}.",
    )


def _fcc_plan(task: str, cwd: str) -> LaunchPlan:
    return LaunchPlan(
        "claude_code_fcc", "headless", argv=["fcc-claude", "-p", *_prompt(task)], cwd=cwd, verified=False,
        env_extra=stack.fcc_connection(),
        instructions=("Runs Claude Code headless through FCC. Assumes `fcc-claude` forwards `-p`; "
                      "if it does not, run `fcc-claude` interactively and paste the task."),
    )


def _freebuff_plan(task: str, cwd: str) -> LaunchPlan:
    env = {k: os.environ[k] for k in ("CODEBUFF_API_KEY",) if k in os.environ}
    return LaunchPlan(
        "freebuff", "sdk", argv=["node", str(RUNNER)], env_extra=env, verified=False, cwd=cwd,
        stdin=json.dumps({"prompt": task, "cwd": cwd}),
        instructions=("The Freebuff CLI has no headless mode, so this uses @codebuff/sdk: run `npm ci --ignore-scripts` "
                      "in the runner folder and set CODEBUFF_API_KEY. Otherwise open `freebuff` and paste the task."),
    )


OMEGA_SETUP = ("Optional, explicit-only Omega provider. Set JARVIS_HUB_OMEGA_BINARY and "
               "JARVIS_HUB_OMEGA_SPEC to trusted absolute file paths after configuring Omega. "
               "Model connectivity and CLI compatibility are not verified by this check.")


def _omega_config() -> tuple[str, str, str] | None:
    """Do not discover/specify agents from a task or the current workspace."""
    raw = [os.environ.get(name, "") for name in
           ("JARVIS_HUB_OMEGA_BINARY", "JARVIS_HUB_OMEGA_SPEC")]
    if not all(os.path.isabs(path) for path in raw):
        return None
    try:
        binary, spec = [Path(path).resolve(strict=True) for path in raw]
        identities = []
        for path in (binary, spec):
            info = path.stat()
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022:
                return None
            identities.append((str(path), info.st_dev, info.st_ino, info.st_size,
                               info.st_mtime_ns, info.st_ctime_ns))
        if not os.access(binary, os.X_OK) or spec.suffix != ".json":
            return None
        with spec.open("rb") as stream:
            content = stream.read(1024 * 1024 + 1)
        if len(content) > 1024 * 1024 or not isinstance(json.loads(content), dict):
            return None
        fingerprint = hashlib.sha256(json.dumps([identities, hashlib.sha256(content).hexdigest()]).encode()).hexdigest()
        return str(binary), str(spec), fingerprint
    except (OSError, ValueError, RecursionError, RuntimeError):
        return None


def _omega_ready(which: Lookup) -> bool:
    config = _omega_config()
    return bool(config and which(config[0]))


def _omega_plan(task: str, cwd: str) -> LaunchPlan:
    config = _omega_config()
    note = OMEGA_SETUP
    from jarvis_hub.router import analyze_task
    if not config or not task.strip() or task.startswith("-") or "\x00" in task or analyze_task(task).sensitive:
        return LaunchPlan("omega", "headless", cwd=cwd, verified=False,
                          instructions=note + " Requires non-sensitive, non-option-like input.")
    binary, spec, fingerprint = config
    return LaunchPlan("omega", "headless",
                      argv=[binary, "run", "--spec", spec, "--input", task, "--no-route-policy"],
                      cwd=cwd, verified=False, config_fingerprint=fingerprint,
                      instructions="Runs a trusted Omega agent spec in the selected workspace. "
                                   "Foreground only; no queue, MCP config, or automatic retry. "
                                   "The external agent is not sandboxed.")


def omega_plan_current(plan: LaunchPlan) -> bool:
    """Recheck local operator configuration after approval, just before launch."""
    argv = plan.argv
    if not argv or len(argv) != 7:
        return False
    current = _omega_plan(argv[5], plan.cwd or os.getcwd())
    return (current.argv == argv and current.config_fingerprint is not None
            and current.config_fingerprint == plan.config_fingerprint
            and not plan.env_extra and plan.stdin is None)


def _doit_plan(task: str, cwd: str) -> LaunchPlan:
    return LaunchPlan(
        "desktop_assistant", "handoff", cwd=cwd,
        instructions=("DO.IT has no inbound API, so this cannot be run for you. Say or type to DO.IT: "
                      f"\"{task}\" (typed box: Ctrl+Alt+T)."),
    )


def _review_ready(which: Lookup) -> bool:
    """Review provider is available only on Linux with sandbox support."""
    if os.name != "posix" or not hasattr(os, "memfd_create"):
        return False
    return which("bwrap") is not None and which("prlimit") is not None


def _review_plan(task: str, cwd: str) -> LaunchPlan:
    """Review provider runs a local model in the sandbox.

    The actual model binary must be configured via JARVIS_HUB_REVIEW_BINARY
    environment variable pointing to a trusted system binary (e.g., a local
    model runner like llama.cpp, ollama, or a custom inference binary).
    """
    binary = os.environ.get("JARVIS_HUB_REVIEW_BINARY")
    if not binary:
        return LaunchPlan(
            "review", "headless", cwd=cwd,
            instructions=("Review provider requires JARVIS_HUB_REVIEW_BINARY environment variable "
                          "set to a trusted local model binary. Example: /usr/local/bin/llama-cli"),
            verified=False,
        )
    return LaunchPlan(
        "review", "headless", argv=[binary, "review"], cwd=cwd, verified=False,
        instructions=("Runs local model inference in sandboxed environment for independent review. "
                      "Requires JARVIS_HUB_REVIEW_BINARY set to a trusted binary."),
    )


def _fcc_ready(which: Lookup) -> bool:
    if not (which("fcc-claude") and which("claude")):
        return False
    url = next(s.health_url for s in stack.default_services() if s.name == "fcc")
    return stack.healthy(url, 1.0)


# Only reviewed, in-package code supplies a planner. Never load commands from
# routing overrides, provider responses or model-generated task descriptions.


def _ollama_ready(which: Lookup) -> Optional[bool]:
    """Ollama is ready when the local engine is reachable and configured."""
    try:
        import urllib.request
        from jarvis_hub import ecosystem
        cfg = ecosystem._openjarvis_config()
        if cfg.get("engine") != "ollama":
            return False
        host = cfg.get("host", "http://localhost:11434")
        url = host.rstrip("/") + "/api/tags"
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=2) as resp:
            return resp.status == 200
    except Exception:
        return False


def _ollama_plan(task: str, cwd: str) -> LaunchPlan:
    model = _selected_model() or "qwen3.5:4b"
    return LaunchPlan(
        "ollama", "headless", argv=["jarvis", "ask", "-m", model, *_prompt(task)], cwd=cwd,
        instructions=f"Runs the task through Ollama model {model} on the local engine. "
                      "Ensure the Ollama service is running (jarvis-hub up --only ollama).",
    )


def _codex_ready(which: Lookup) -> Optional[bool]:
    """OpenAI Codex is ready when the openai package is installed and key is set."""
    import os
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        return False
    try:
        import openai  # noqa: F401
        return True
    except Exception:
        return False


def _codex_plan(task: str, cwd: str) -> LaunchPlan:
    model = _selected_model() or "codex-mini-latest"
    return LaunchPlan(
        "codex", "headless", argv=["codex", "exec", *_prompt(task)], cwd=cwd, verified=False,
        env_extra={k: os.environ[k] for k in ("OPENAI_API_KEY",) if k in os.environ},
        instructions=(f"Runs OpenAI Codex via the `codex` CLI with model {model}. "
                      "Requires OPENAI_API_KEY set in the environment."),
    )


def _antigravity_ready(which: Lookup) -> Optional[bool]:
    """Antigravity is available when the DAG scheduler binary is installed."""
    return which("antigravity")


def _antigravity_plan(task: str, cwd: str) -> LaunchPlan:
    return LaunchPlan(
        "antigravity", "handoff", cwd=cwd,
        instructions=("Antigravity DAG scheduler: a separate experiment branch. "
                      "Run `jarvis-hub antigravity` for the experiment workflow, "
                      "or use the manual handoff."),
    )


def _claude_website_ready(which: Lookup) -> Optional[bool]:
    """Claude website is reachable when the network path is available."""
    import subprocess
    try:
        result = subprocess.run(
            ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "https://claude.ai/"],
            capture_output=True, timeout=3,
        )
        return result.returncode == 0 and (result.stdout or b"").startswith(b"2")
    except Exception:
        return False


def _claude_website_plan(task: str, cwd: str) -> LaunchPlan:
    return LaunchPlan(
        "claude_website", "handoff", cwd=cwd,
        instructions=("Claude website (anthropic.com). No inbound API from Jarvis. "
                      "Open https://claude.ai/chat manually and paste the task."),
    )


def _web_ai_ready(which: Lookup) -> Optional[bool]:
    """Generic web AI is configured when a proxy or API key is set."""
    import os
    return bool(os.environ.get("WEB_AI_PROXY") or os.environ.get("ANTHROPIC_API_KEY"))


def _web_ai_plan(task: str, cwd: str) -> LaunchPlan:
    return LaunchPlan(
        "web_ai", "handoff", cwd=cwd,
        instructions=("Web AI assistant: configured via WEB_AI_PROXY or ANTHROPIC_API_KEY env var. "
                      "No automatic launch; use manual handoff."),
    )


import hashlib
import stat
from pathlib import Path


def _omega_config() -> tuple[str, str, str] | None:
    """Do not discover/specify agents from a task or the current workspace."""
    raw = [os.environ.get(name, "") for name in
           ("JARVIS_HUB_OMEGA_BINARY", "JARVIS_HUB_OMEGA_SPEC")]
    if not all(os.path.isabs(path) for path in raw):
        return None
    try:
        binary, spec = [Path(path).resolve(strict=True) for path in raw]
        identities = []
        for path in (binary, spec):
            info = path.stat()
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022:
                return None
            identities.append((str(path), info.st_dev, info.st_ino, info.st_size,
                               info.st_mtime_ns, info.st_ctime_ns))
        if not os.access(binary, os.X_OK) or spec.suffix != ".json":
            return None
        with spec.open("rb") as stream:
            content = stream.read(1024 * 1024 + 1)
        if len(content) > 1024 * 1024 or not isinstance(json.loads(content), dict):
            return None
        fingerprint = hashlib.sha256(json.dumps([identities, hashlib.sha256(content).hexdigest()]).encode()).hexdigest()
        return str(binary), str(spec), fingerprint
    except (OSError, ValueError, RecursionError, RuntimeError):
        return None


def _omega_ready(which: Lookup) -> bool:
    config = _omega_config()
    return bool(config and which(config[0]))


OMEGA_SETUP = ("Optional, explicit-only Omega provider. Set JARVIS_HUB_OMEGA_BINARY and "
               "JARVIS_HUB_OMEGA_SPEC to trusted absolute file paths after configuring Omega. "
               "Model connectivity and CLI compatibility are not verified by this check.")


def _omega_plan(task: str, cwd: str) -> LaunchPlan:
    config = _omega_config()
    note = OMEGA_SETUP
    from jarvis_hub.router import analyze_task
    if not config or not task.strip() or task.startswith("-") or "\x00" in task or analyze_task(task).sensitive:
        return LaunchPlan("omega", "headless", cwd=cwd, verified=False,
                          instructions=note + " Requires non-sensitive, non-option-like input.")
    binary, spec, fingerprint = config
    return LaunchPlan("omega", "headless",
                      argv=[binary, "run", "--spec", spec, "--input", task, "--no-route-policy"],
                      cwd=cwd, verified=False, config_fingerprint=fingerprint,
                      instructions="Runs a trusted Omega agent spec in the selected workspace. "
                                   "Foreground only; no queue, MCP config, or automatic retry. "
                                   "The external agent is not sandboxed.")


def omega_plan_current(plan: LaunchPlan) -> bool:
    """Recheck local operator configuration after approval, just before launch."""
    argv = plan.argv
    if not argv or len(argv) != 7:
        return False
    current = _omega_plan(argv[5], plan.cwd or os.getcwd())
    return (current.argv == argv and current.config_fingerprint is not None
            and current.config_fingerprint == plan.config_fingerprint
            and not plan.env_extra and plan.stdin is None)


def _agi_omega_ready(which: Lookup) -> Optional[bool]:
    """AGI Omega is available when the experimental binary is installed."""
    return which("agi_omega")


def _agi_omega_plan(task: str, cwd: str) -> LaunchPlan:
    return LaunchPlan(
        "agi_omega", "handoff", cwd=cwd,
        instructions=("AGI Omega: experimental AGI orchestration layer. "
                      "Manual handoff only; no automated launch from Jarvis."),
    )


PROVIDERS = MappingProxyType({p.id: p for p in (
    Provider("openjarvis", "headless", _openjarvis_plan, lambda which: which("jarvis"),
             background=os.name == "posix" and hasattr(os, "waitid") and hasattr(os, "WNOWAIT")),
    Provider("claude_code_fcc", "headless", _fcc_plan, _fcc_ready),
    Provider("freebuff", "sdk", _freebuff_plan, sdk_ready, interactive_cli="freebuff"),
    Provider("desktop_assistant", "handoff", _doit_plan, lambda which: None),
    Provider("omega", "headless", _omega_plan, _omega_ready),
    Provider("review", "headless", _review_plan, _review_ready, review=True),
    Provider("ollama", "headless", _ollama_plan, _ollama_ready),
    Provider("codex", "headless", _codex_plan, _codex_ready),
    Provider("antigravity", "handoff", _antigravity_plan, _antigravity_ready),
    Provider("claude_website", "handoff", _claude_website_plan, _claude_website_ready),
    Provider("web_ai", "handoff", _web_ai_plan, _web_ai_ready),
    Provider("omega", "headless", _omega_plan, _omega_ready),
    Provider("agi_omega", "handoff", _agi_omega_plan, _agi_omega_ready),
)})


def build_plan(platform_id: str, task: str, cwd: Optional[str] = None) -> LaunchPlan:
    provider = PROVIDERS.get(platform_id)
    if provider is None:
        return LaunchPlan(platform_id, "handoff", instructions="Unknown platform; run it manually.")
    return provider.plan(task, os.path.abspath(cwd or os.getcwd()))
