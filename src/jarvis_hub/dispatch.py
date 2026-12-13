"""Turn a recommendation into a concrete launch plan, and optionally run it.

Nothing runs unless the caller asks. Commands are argv lists (never a shell
string), the task is a single argument, and the child gets a minimal environment.
"""

from __future__ import annotations

import json
import math
import os
import shlex
import signal
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

MAX_OUTPUT = 100_000
_ENV_KEYS = ("PATH", "HOME", "USER", "LANG", "TERM", "SystemRoot", "USERPROFILE",
             "APPDATA", "LOCALAPPDATA", "TEMP", "TMP")
RUNNER = Path(__file__).resolve().parent / "runners" / "freebuff" / "index.mjs"


def sdk_ready() -> bool:
    return bool(shutil.which("node") and os.environ.get("CODEBUFF_API_KEY")
                and (RUNNER.parent / "node_modules/@codebuff/sdk/package.json").is_file())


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

    def to_dict(self) -> dict:
        """Public fields only. Keep SDK input and environment out of plans."""
        return {"platform": self.platform_id, "mode": self.mode, "argv": self.argv,
                "cwd": self.cwd or os.getcwd(), "instructions": self.instructions, "verified": self.verified}

    def describe(self) -> str:
        tag = "" if self.verified else " (flags NOT verified on a real install)"
        cmd = "(no command)"
        if self.argv:
            cmd = subprocess.list2cmdline(self.argv) if os.name == "nt" else shlex.join(self.argv)
        return f"[{self.platform_id}] mode={self.mode}{tag}\ndirectory: {self.cwd or os.getcwd()}\ncommand: {cmd}\n{self.instructions}"


@dataclass
class RunResult:
    ok: bool
    output: str
    note: str = ""
    cancelled: bool = False


def build_plan(platform_id: str, task: str, cwd: Optional[str] = None) -> LaunchPlan:
    cwd = os.path.abspath(cwd or os.getcwd())
    prompt = ["--", task] if task.startswith("-") else [task]
    if platform_id == "openjarvis":
        return LaunchPlan(
            platform_id, "headless", argv=["jarvis", "ask", *prompt], cwd=cwd,
            instructions="Runs the task through OpenJarvis's own agent (documented `jarvis ask`).",
        )
    if platform_id == "claude_code_fcc":
        from jarvis_hub.stack import fcc_connection
        return LaunchPlan(
            platform_id, "headless", argv=["fcc-claude", "-p", *prompt], cwd=cwd, verified=False,
            env_extra=fcc_connection(),
            instructions=("Runs Claude Code headless through FCC. Assumes `fcc-claude` forwards `-p`; "
                          "if it does not, run `fcc-claude` interactively and paste the task."),
        )
    if platform_id == "freebuff":
        env = {k: os.environ[k] for k in ("CODEBUFF_API_KEY",) if k in os.environ}
        return LaunchPlan(
            platform_id, "sdk", argv=["node", str(RUNNER)], env_extra=env, verified=False, cwd=cwd,
            stdin=json.dumps({"prompt": task, "cwd": cwd}),
            instructions=("The Freebuff CLI has no headless mode, so this uses @codebuff/sdk: run `npm ci --ignore-scripts` "
                          "in the runner folder and set CODEBUFF_API_KEY. Otherwise open `freebuff` and paste the task."),
        )
    if platform_id == "desktop_assistant":
        return LaunchPlan(
            platform_id, "handoff", cwd=cwd,
            instructions=("DO.IT has no inbound API, so this cannot be run for you. Say or type to DO.IT: "
                          f"\"{task}\" (typed box: Ctrl+Alt+T)."),
        )
    return LaunchPlan(platform_id, "handoff", instructions="Unknown platform; run it manually.")


def _clean_env(extra: Dict[str, str]) -> Dict[str, str]:
    env = {k: os.environ[k] for k in _ENV_KEYS if k in os.environ}
    env.update(extra)
    return env


def _drain(stream, limit: int, output: list[str]) -> None:
    """Consume the whole pipe so the child cannot block, retaining only a bounded prefix."""
    remaining = limit
    with stream:
        while chunk := stream.read(8192):
            if remaining > 0:
                output.append(chunk[:remaining])
            if len(chunk) > remaining >= 0:
                marker = "\n[truncated]"
                output[:] = ["".join(output)[:limit - len(marker)] + marker]
            remaining -= len(chunk)


def _write_input(stream, data: str) -> None:
    try:
        with stream:
            stream.write(data)
    except BrokenPipeError:
        pass  # The child can fail before reading the prompt.


class _Cancelled(Exception):
    pass


def _communicate(proc: subprocess.Popen, prompt: Optional[str], timeout: float, cancelled=None) -> tuple[str, str]:
    out, err = [], []
    workers = [threading.Thread(target=_drain, args=(proc.stdout, MAX_OUTPUT, out), daemon=True),
               threading.Thread(target=_drain, args=(proc.stderr, 2000, err), daemon=True)]
    if prompt is not None:
        workers.append(threading.Thread(target=_write_input, args=(proc.stdin, prompt), daemon=True))
    deadline = time.monotonic() + timeout
    try:
        for worker in workers:
            worker.start()
        # Keep the group leader unreaped until inherited pipes close.
        for worker in workers:
            while worker.is_alive():
                if cancelled and cancelled():
                    raise _Cancelled
                left = deadline - time.monotonic()
                if left <= 0:
                    raise subprocess.TimeoutExpired(proc.args, timeout)
                worker.join(min(left, 0.1))
        while proc.returncode is None:
            if cancelled and cancelled():
                raise _Cancelled
            try:
                proc.wait(timeout=max(0, min(0.1, deadline - time.monotonic())))
            except subprocess.TimeoutExpired:
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(proc.args, timeout)
    except BaseException:
        # The agent may have launched tools which still hold the pipes open.
        try:
            if proc.returncode is None:
                if os.name == "posix":
                    os.killpg(proc.pid, signal.SIGTERM)
                    time.sleep(0.25)
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
        except ProcessLookupError:
            pass
        proc.wait()
        for worker in workers:
            if worker.is_alive():
                worker.join(0.5)
        raise
    return "".join(out), "".join(err)


def run_plan(plan: LaunchPlan, cwd: Optional[str] = None, timeout: float = 600) -> RunResult:
    if not plan.argv:
        return RunResult(False, "", plan.instructions)
    if not math.isfinite(timeout) or timeout <= 0:
        return RunResult(False, "", "Timeout must be positive and finite.")
    exe = shutil.which(plan.argv[0])
    if exe is None:
        return RunResult(False, "", f"`{plan.argv[0]}` not found on PATH. {plan.instructions}")
    workdir = os.path.abspath(cwd or plan.cwd or os.getcwd())
    if not os.path.isdir(workdir):
        return RunResult(False, "", f"Working directory does not exist: {workdir}")
    try:
        if plan.cancelled and plan.cancelled():
            raise _Cancelled
        proc = subprocess.Popen(
            [os.path.abspath(exe), *plan.argv[1:]],
            stdin=subprocess.PIPE if plan.stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
            cwd=workdir, env=_clean_env(plan.env_extra), start_new_session=os.name == "posix",
        )
        out, err = _communicate(proc, plan.stdin, timeout, plan.cancelled)
    except _Cancelled:
        return RunResult(False, "", "Cancelled by request.", cancelled=True)
    except subprocess.TimeoutExpired:
        return RunResult(False, "", f"Timed out after {timeout}s.")
    except (OSError, ValueError) as exc:
        return RunResult(False, "", f"Could not start: {exc}")
    if proc.returncode != 0:
        return RunResult(False, out, err or f"Exit code {proc.returncode}")
    return RunResult(True, out)
