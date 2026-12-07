"""Turn a recommendation into a concrete launch plan, and optionally run it.

Nothing runs unless the caller asks. Commands are argv lists (never a shell
string), the task is a single argument, and the child gets a minimal environment.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

MAX_OUTPUT = 100_000
_ENV_KEYS = ("PATH", "HOME", "USER", "LANG", "TERM", "SystemRoot", "USERPROFILE",
             "APPDATA", "LOCALAPPDATA", "TEMP", "TMP")
RUNNER = Path(__file__).resolve().parent / "runners" / "freebuff" / "index.mjs"


@dataclass
class LaunchPlan:
    platform_id: str
    mode: str                        # headless | sdk | handoff
    argv: Optional[List[str]] = None
    env_extra: Dict[str, str] = field(default_factory=dict)
    stdin: Optional[str] = None
    instructions: str = ""
    verified: bool = True            # False = flags assumed, not confirmed on the real tool

    def describe(self) -> str:
        tag = "" if self.verified else " (flags NOT verified on a real install)"
        cmd = " ".join(self.argv) if self.argv else "(no command)"
        return f"[{self.platform_id}] mode={self.mode}{tag}\ncommand: {cmd}\n{self.instructions}"


@dataclass
class RunResult:
    ok: bool
    output: str
    note: str = ""


def build_plan(platform_id: str, task: str, cwd: Optional[str] = None) -> LaunchPlan:
    cwd = cwd or os.getcwd()
    if platform_id == "openjarvis":
        return LaunchPlan(
            platform_id, "headless", argv=["jarvis", "ask", task],
            instructions="Runs the task through OpenJarvis's own agent (documented `jarvis ask`).",
        )
    if platform_id == "claude_code_fcc":
        return LaunchPlan(
            platform_id, "headless", argv=["fcc-claude", "-p", task], verified=False,
            instructions=("Runs Claude Code headless through FCC. Assumes `fcc-claude` forwards `-p`; "
                          "if it does not, run `fcc-claude` interactively and paste the task."),
        )
    if platform_id == "freebuff":
        env = {k: os.environ[k] for k in ("CODEBUFF_API_KEY",) if k in os.environ}
        return LaunchPlan(
            platform_id, "sdk", argv=["node", str(RUNNER)], env_extra=env, verified=False,
            stdin=json.dumps({"prompt": task, "cwd": cwd}),
            instructions=("The Freebuff CLI has no headless mode, so this uses @codebuff/sdk: run `npm install` "
                          "in the runner folder and set CODEBUFF_API_KEY. Otherwise open `freebuff` and paste the task."),
        )
    if platform_id == "desktop_assistant":
        return LaunchPlan(
            platform_id, "handoff",
            instructions=("DO.IT has no inbound API, so this cannot be run for you. Say or type to DO.IT: "
                          f"\"{task}\" (typed box: Ctrl+Alt+T)."),
        )
    return LaunchPlan(platform_id, "handoff", instructions="Unknown platform; run it manually.")


def _clean_env(extra: Dict[str, str]) -> Dict[str, str]:
    env = {k: os.environ[k] for k in _ENV_KEYS if k in os.environ}
    env.update(extra)
    return env


def run_plan(plan: LaunchPlan, cwd: Optional[str] = None, timeout: int = 600) -> RunResult:
    if plan.argv is None:
        return RunResult(False, "", plan.instructions)
    exe = shutil.which(plan.argv[0])
    if exe is None:
        return RunResult(False, "", f"`{plan.argv[0]}` not found on PATH. {plan.instructions}")
    workdir = cwd or os.getcwd()
    if not os.path.isdir(workdir):
        return RunResult(False, "", f"Working directory does not exist: {workdir}")
    try:
        proc = subprocess.run(  # noqa: S603 - argv list, no shell
            [exe, *plan.argv[1:]], input=plan.stdin, capture_output=True, text=True,
            cwd=workdir, env=_clean_env(plan.env_extra), timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return RunResult(False, "", f"Timed out after {timeout}s.")
    except OSError as exc:
        return RunResult(False, "", f"Could not start: {exc}")
    out = (proc.stdout or "")[:MAX_OUTPUT]
    if proc.returncode != 0:
        return RunResult(False, out, (proc.stderr or "")[:2000] or f"Exit code {proc.returncode}")
    return RunResult(True, out)
