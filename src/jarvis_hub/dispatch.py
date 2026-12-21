"""Turn a recommendation into a concrete launch plan, and optionally run it.

Nothing runs unless the caller asks. Commands are argv lists (never a shell
string), the task is a single argument, and the child gets a minimal environment.
"""

from __future__ import annotations

import os
import signal
import shutil
import subprocess
import threading
import tempfile
from contextlib import contextmanager
from pathlib import Path
import time
from dataclasses import dataclass
from typing import Dict, Optional

from jarvis_hub.providers import PROVIDERS, RUNNER, LaunchPlan, build_plan, node_runtime, sdk_ready, OPENJARVIS_CONFIG_PAYLOAD
from jarvis_hub.storage import LockBusy
from jarvis_hub.verification import ArtifactCheck, VerificationError
from jarvis_hub.workspace import workspace_lock

MAX_OUTPUT = 100_000
_ENV_KEYS = ("PATH", "HOME", "USER", "LANG", "TERM", "SystemRoot", "USERPROFILE",
             "APPDATA", "LOCALAPPDATA", "TEMP", "TMP")


@dataclass
class RunResult:
    ok: bool
    output: str
    note: str = ""
    cancelled: bool = False
    error_code: str | None = None
    duration_ms: int | None = None
    exit_code: int | None = None
    verification: dict | None = None


def _clean_env(extra: Dict[str, str]) -> Dict[str, str]:
    env = {k: os.environ[k] for k in _ENV_KEYS if k in os.environ}
    env.update(extra)
    return env


@contextmanager
def launch_environment(extra: Dict[str, str]):
    """Materialize a fingerprinted config only at launch, in a fresh private directory."""
    values = dict(extra)
    payload = values.pop(OPENJARVIS_CONFIG_PAYLOAD, None)
    if payload is None:
        yield _clean_env(values)
        return
    if not isinstance(payload, str) or not payload or len(payload.encode("utf-8")) > 16384:
        raise ValueError("Invalid isolated OpenJarvis config.")
    if "OPENJARVIS_CONFIG" in values:
        raise ValueError("Conflicting isolated OpenJarvis config.")
    with tempfile.TemporaryDirectory(prefix="ecosystem-openjarvis-") as folder:
        path = Path(folder) / "config.toml"
        # Exclusive creation inside a private directory prevents pre-planted
        # symlinks. The bytes originate in the approved in-memory plan.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(payload)
        values["OPENJARVIS_CONFIG"] = str(path)
        yield _clean_env(values)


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
    """Execute a trusted plan. Never infer failure classes from provider text."""
    started = time.monotonic()
    result = _execute(plan, cwd, timeout)
    result.duration_ms = int((time.monotonic() - started) * 1000)
    return result


def _execute(plan: LaunchPlan, cwd: Optional[str], timeout: float) -> RunResult:
    provider = PROVIDERS.get(plan.platform_id)
    if (not plan.argv or plan.mode == "handoff" or
            (provider and (plan.mode != provider.mode or "foreground" not in provider.capabilities))):
        return RunResult(False, "", plan.instructions, error_code="unsupported_capability")
    if plan.platform_id == "freebuff" and not node_runtime().get("supported"):
        return RunResult(False, "", "Node.js 18 or newer is required for the Freebuff SDK runner.",
                         error_code="provider_unavailable")
    if type(timeout) not in (int, float) or not 0 < timeout <= threading.TIMEOUT_MAX:
        return RunResult(False, "", "Timeout must be positive, finite and within the platform limit.", error_code="invalid_configuration")
    exe = shutil.which(plan.argv[0])
    if exe is None:
        return RunResult(False, "", f"`{plan.argv[0]}` not found on PATH. {plan.instructions}",
                         error_code="provider_unavailable")
    workdir = os.path.abspath(cwd or plan.cwd or os.getcwd())
    if not os.path.isdir(workdir):
        return RunResult(False, "", f"Working directory does not exist: {workdir}", error_code="invalid_configuration")
    proc = None
    try:
        if plan.cancelled and plan.cancelled():
            raise _Cancelled
        lock_fds = []
        with workspace_lock(workdir, inherited_fds=lock_fds if os.name == "posix" else None) as target:
            check = ArtifactCheck(target, plan.expected_artifact) if plan.expected_artifact is not None else None
            if plan.cancelled and plan.cancelled():
                raise _Cancelled
            process_options = {"pass_fds": tuple(lock_fds)} if os.name == "posix" else {}
            with launch_environment(plan.env_extra) as child_env:
                proc = subprocess.Popen(
                    [os.path.abspath(exe), *plan.argv[1:]],
                    stdin=subprocess.PIPE if plan.stdin is not None else subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
                    cwd=target, env=child_env, start_new_session=os.name == "posix",
                    **process_options,
                )
                out, err = _communicate(proc, plan.stdin, timeout, plan.cancelled)
            evidence = check.verify() if check and proc.returncode == 0 else None
    except VerificationError as exc:
        return RunResult(False, "", "Expected artifact verification failed.", error_code="verification_failed",
                         exit_code=proc.returncode if proc is not None else None,
                         verification={"status": "failed", "reason": str(exc)})
    except LockBusy:
        return RunResult(False, "", "An overlapping workspace is already in use.", error_code="workspace_busy")
    except _Cancelled:
        return RunResult(False, "", "Cancelled by request.", cancelled=True, error_code="cancelled")
    except subprocess.TimeoutExpired:
        return RunResult(False, "", f"Timed out after {timeout}s.", error_code="execution_timeout")
    except (OSError, ValueError) as exc:
        if proc is not None:
            return RunResult(False, "", "Runner communication failed.", error_code="unknown_failure")
        code = "provider_unavailable" if isinstance(exc, FileNotFoundError) else "invalid_configuration"
        return RunResult(False, "", f"Could not start: {type(exc).__name__}", error_code=code)
    if proc.returncode != 0:
        return RunResult(False, out, err or f"Exit code {proc.returncode}",
                         error_code="task_failure", exit_code=proc.returncode)
    return RunResult(True, out, exit_code=proc.returncode, verification=evidence)
