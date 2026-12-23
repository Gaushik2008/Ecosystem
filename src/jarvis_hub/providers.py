"""Trusted provider adapters. Routing weights never grant execution capabilities."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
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
    if not (which("node") and os.environ.get("CODEBUFF_API_KEY")
            and (RUNNER.parent / "node_modules/@codebuff/sdk/package.json").is_file()):
        return False
    # The pinned SDK needs Node >= 18; do not report readiness on an older node.
    return bool(node_runtime().get("supported"))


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
    isolated_config: str | None = field(default=None, repr=False)
    isolated_workspace: str | None = field(default=None, repr=False)

    def private_binding(self) -> str:
        """Bind configuration content, never a randomly generated temporary path."""
        import hashlib
        return hashlib.sha256(json.dumps([self.env_extra, self.isolated_config,
                                         self.isolated_workspace, self.config_fingerprint],
                                        sort_keys=True).encode()).hexdigest()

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


def _toml_string(value: str) -> str:
    # TOML basic strings support the JSON escapes used here. Escape DEL as
    # well, and keep non-BMP Unicode intact instead of emitting surrogates.
    return json.dumps(value, ensure_ascii=False).replace(chr(127), r"\u007f")


def _isolated_openjarvis_config(cwd: str, model: str | None) -> str:
    from jarvis_hub import dashboard_chat, ecosystem
    cfg = ecosystem._openjarvis_config()
    engine = cfg.get("engine") or "ollama"
    host = cfg.get("host") or "http://localhost:11434"
    default_model = model or cfg.get("default_model") or ""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", engine):
        raise ValueError("Invalid OpenJarvis engine name.")
    if default_model and (not ecosystem._MODEL_RE.fullmatch(default_model)
                          or dashboard_chat._cloud_model(default_model)):
        raise ValueError("Select a valid locally installed Ollama model.")
    return (
        "# Isolated OpenJarvis config generated by Ecosystem.\n"
        "[engine]\n"
        f"default = {_toml_string(engine)}\n"
        f"\n[engine.{engine}]\n"
        f"host = {_toml_string(host)}\n"
        "\n[intelligence]\n"
        f"default_model = {_toml_string(default_model)}\n"
        '\n[agent]\ndefault_agent = "native_react"\n'
        '\n[tools]\nenabled = ["file_read", "file_write", "apply_patch"]\n'
        "\n[tools.mcp]\nenabled = false\n"
        "\n[skills]\nenabled = false\n"
        f"\n[security]\nallowed_dirs = [{_toml_string(cwd)}]\n"
    )


@contextmanager
def launch_environment(plan: LaunchPlan, target: str):
    """Materialize configuration only for the lifetime of an actual run."""
    if plan.platform_id != "openjarvis":
        yield dict(plan.env_extra)
        return
    if (not plan.isolated_config or not plan.isolated_workspace
            or plan.isolated_workspace != str(Path(target).resolve(strict=True))):
        raise ValueError("OpenJarvis configuration is missing or bound to another workspace.")
    with tempfile.TemporaryDirectory(prefix="jarvis-hub-run-") as directory:
        path = Path(directory) / "config.toml"
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                       "w", encoding="utf-8") as stream:
            stream.write(plan.isolated_config)
        yield {**plan.env_extra, "OPENJARVIS_CONFIG": str(path)}


def _openjarvis_plan(task: str, cwd: str) -> LaunchPlan:
    model = _selected_model()
    model_args = ["-m", model] if model else []
    note = f" with model {model}" if model else ""
    resolved = str(Path(cwd).resolve())
    content = _isolated_openjarvis_config(resolved, model)
    argv = ["jarvis", "--quiet", "ask", "--no-context", "--persona", "none",
            "--tools", "file_read,file_write,apply_patch", *model_args, *_prompt(task)]
    return LaunchPlan(
        "openjarvis", "headless", argv=argv, cwd=cwd,
        isolated_config=content, isolated_workspace=resolved,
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
    """Probe only the configured local daemon, without redirects or proxy use."""
    try:
        from jarvis_hub.dashboard_chat import local_ollama
        from jarvis_hub import stack
        endpoint, _ = local_ollama()
        return stack.healthy(endpoint + "/api/tags", 2.0)
    except (OSError, ValueError, RuntimeError):
        return False


def _ollama_plan(task: str, cwd: str) -> LaunchPlan:
    model = _selected_model() or "qwen3.5:4b"
    return LaunchPlan(
        "ollama", "headless", argv=["jarvis", "ask", "-m", model, *_prompt(task)], cwd=cwd,
        instructions=f"Runs the task through Ollama model {model} on the local engine. "
                      "Ensure the Ollama service is running (jarvis-hub up --only ollama).",
    )


def _codex_ready(which: Lookup) -> Optional[bool]:
    """Detect the actual CLI used by the runner; auth and inference stay unverified."""
    return which("codex")


def _codex_plan(task: str, cwd: str) -> LaunchPlan:
    return LaunchPlan(
        "codex", "headless", argv=["codex", "exec", "--ignore-user-config",
                                    "--config", 'approval_policy="never"',
                                    "--sandbox", "workspace-write", "--skip-git-repo-check",
                                    *_prompt(task)], cwd=cwd, verified=False,
        env_extra={k: os.environ[k] for k in ("OPENAI_API_KEY",) if k in os.environ},
        instructions=("Runs the installed Codex CLI using its own sign-in and default model configuration, "
                      "ignoring user hooks/plugins for bounded non-interactive runs, with writes limited "
                      "to the approved workspace. CLI detection does not establish sign-in or successful inference."),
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
    """Manual browser handoff; status checks must not contact a third party."""
    return None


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
