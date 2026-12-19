"""Trusted provider adapters. Routing weights never grant execution capabilities."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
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
PROVIDERS = MappingProxyType({p.id: p for p in (
    Provider("openjarvis", "headless", _openjarvis_plan, lambda which: which("jarvis"),
             background=os.name == "posix" and hasattr(os, "waitid") and hasattr(os, "WNOWAIT")),
    Provider("claude_code_fcc", "headless", _fcc_plan, _fcc_ready),
    Provider("freebuff", "sdk", _freebuff_plan, sdk_ready, interactive_cli="freebuff"),
    Provider("desktop_assistant", "handoff", _doit_plan, lambda which: None),
    Provider("review", "headless", _review_plan, _review_ready, review=True),
)})


def build_plan(platform_id: str, task: str, cwd: Optional[str] = None) -> LaunchPlan:
    provider = PROVIDERS.get(platform_id)
    if provider is None:
        return LaunchPlan(platform_id, "handoff", instructions="Unknown platform; run it manually.")
    return provider.plan(task, os.path.abspath(cwd or os.getcwd()))
