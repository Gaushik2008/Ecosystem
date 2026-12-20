"""Terminal tools: approved argv commands, timeouts, cancellation, managed processes."""
from __future__ import annotations

import os
import shlex
import signal
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from jarvis_hub.computer_use.contracts import (
    PreparedOperation, ToolContext, ToolDefinition, ToolError, build_prepared,
)
from jarvis_hub.computer_use.paths import resolve_path, ensure_directory

MAX_OUTPUT = 100_000
MAX_ARGV = 64
MAX_PROCESSES = 16
BANNED_EXECUTABLES = {
    "sudo", "su", "doas", "pkexec", "chroot", "nsenter", "unshare", "mount", "umount",
    "passwd", "chpasswd", "visudo", "setpriv", "capsh", "newuidmap", "newgidmap",
}
_ENV_KEYS = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "TMPDIR", "SHELL")


def _clean_env() -> Dict[str, str]:
    env = {k: os.environ[k] for k in _ENV_KEYS if k in os.environ}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    env["JARVIS_HUB_COMPUTER_USE"] = "1"
    # Never inherit gateway/API secrets into computer-use child processes.
    return env


def _resolve_cwd(raw: Any) -> Path:
    if raw is None:
        return resolve_path(os.getcwd(), field="cwd")
    if not isinstance(raw, str):
        raise ToolError("invalid_arguments", "cwd must be a string path.")
    path = resolve_path(raw, field="cwd")
    ensure_directory(path, field="cwd", must_exist=True)
    return path


def _normalize_argv(args: Dict[str, Any]) -> List[str]:
    if "argv" in args and "command" in args:
        raise ToolError("invalid_arguments", "Give either argv or command, not both.")
    if "argv" in args:
        argv = args["argv"]
        if not isinstance(argv, list) or not argv or len(argv) > MAX_ARGV:
            raise ToolError("invalid_arguments", "argv must be a non-empty list of 1-64 strings.")
        if any(not isinstance(part, str) or not part or len(part) > 2048 for part in argv):
            raise ToolError("invalid_arguments", "Each argv item must be a non-empty string (max 2048).")
        if any("\x00" in part for part in argv):
            raise ToolError("invalid_arguments", "argv cannot contain NUL bytes.")
    elif "command" in args:
        raw = args["command"]
        if not isinstance(raw, str) or not raw.strip() or len(raw) > 4096 or "\x00" in raw:
            raise ToolError("invalid_arguments", "command must be a non-empty string (max 4096).")
        try:
            argv = shlex.split(raw)
        except ValueError:
            raise ToolError("invalid_arguments", "command has unbalanced quotes.") from None
        if not argv or len(argv) > MAX_ARGV or any(len(part) > 2048 for part in argv):
            raise ToolError("invalid_arguments", "command is empty or has too many arguments.")
    else:
        raise ToolError("invalid_arguments", "argv or command is required.")
    executable = os.path.basename(argv[0]).lower()
    if executable in BANNED_EXECUTABLES:
        raise ToolError("permission_denied",
                        "Privilege-escalation and system-mount commands are not allowed.", status=403)
    if argv[0].startswith("/") and executable in BANNED_EXECUTABLES:
        raise ToolError("permission_denied", "Privilege-escalation commands are not allowed.", status=403)
    return argv


def _prepare_common(tool: str, args: Dict[str, Any], *, allow_timeout: bool, default_timeout: Optional[int]) -> PreparedOperation:
    argv = _normalize_argv(args)
    cwd = _resolve_cwd(args.get("cwd"))
    timeout = args.get("timeout", default_timeout)
    if allow_timeout and timeout is not None:
        if type(timeout) is not int or not 1 <= timeout <= 3600:
            raise ToolError("invalid_arguments", "timeout must be an integer from 1 through 3600 seconds.")
    arguments: Dict[str, Any] = {"argv": argv, "cwd": str(cwd)}
    if timeout is not None:
        arguments["timeout"] = timeout
    scope = {
        "argv": argv,
        "argv0": os.path.basename(argv[0]),
        "cwd": str(cwd),
        "timeout": timeout,
        "shell": False,
        "direct_privilege_commands_blocked": True,
        "os_sandbox": False,
    }
    summary = f"Run `{argv[0]}`" + (f" with {len(argv) - 1} argument(s)" if len(argv) > 1 else "")
    summary += f" in {cwd}" + (f" (timeout {timeout}s)" if timeout else "")
    return build_prepared(tool, arguments, scope, summary, f"terminal.{'exec' if tool == 'terminal.exec' else 'manage'}",
                          "medium", True)


def _kill_group(proc: subprocess.Popen, *, grace: float = 0.4) -> None:
    """Terminate only the process group we created; never unrelated processes."""
    if proc.poll() is not None:
        return
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.wait(timeout=grace)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        pass


class _Capture:
    def __init__(self, stream, limit: int = MAX_OUTPUT):
        self.stream = stream
        self.limit = limit
        self.data = bytearray()
        self.truncated = False
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self) -> None:
        try:
            while True:
                chunk = self.stream.read(8192)
                if not chunk:
                    break
                room = self.limit - len(self.data)
                if room > 0:
                    self.data.extend(chunk[:room])
                if len(chunk) > room:
                    self.truncated = True
        except (OSError, ValueError):
            pass
        finally:
            try:
                self.stream.close()
            except OSError:
                pass

    def text(self) -> str:
        return bytes(self.data).decode("utf-8", errors="replace")

    def join(self, timeout: float = 1.0) -> None:
        self.thread.join(timeout=timeout)


def _decode_exit(proc: subprocess.Popen) -> Optional[int]:
    return proc.poll()


def _run_exec(operation: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
    args = operation.arguments
    argv = args["argv"]
    cwd = args["cwd"]
    timeout = args.get("timeout")
    started = time.monotonic()
    if ctx.cancelled():
        raise ToolError("cancelled", "Command cancelled.", status=409)
    try:
        proc = subprocess.Popen(
            argv, cwd=cwd, env=_clean_env(), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=(os.name == "posix"), close_fds=True,
        )
    except FileNotFoundError:
        raise ToolError("not_found", "Command executable was not found.", status=404) from None
    except PermissionError:
        raise ToolError("permission_denied", "Command is not executable.", status=403) from None
    except OSError as exc:
        raise ToolError("execution_failed", f"Cannot start command: {exc.strerror}", status=500) from None

    out = _Capture(proc.stdout)
    err = _Capture(proc.stderr)
    ctx.register_cancel(lambda: _kill_group(proc))
    timed_out = False
    cancelled = False
    deadline = (started + timeout) if timeout else None
    try:
        while proc.poll() is None:
            if ctx.cancelled():
                cancelled = True
                _kill_group(proc)
                break
            if deadline is not None and time.monotonic() >= deadline:
                timed_out = True
                _kill_group(proc)
                break
            time.sleep(0.02)
        # Capture remaining pipe data without waiting forever for grandchildren.
        proc.wait(timeout=0.5)
        out.join(timeout=1.0)
        err.join(timeout=1.0)
    finally:
        if proc.poll() is None:
            _kill_group(proc)
    cancelled = cancelled or ctx.cancelled()
    result = {
        "argv": argv,
        "cwd": cwd,
        "exit_code": proc.returncode,
        "stdout": out.text(),
        "stderr": err.text(),
        "stdout_truncated": out.truncated,
        "stderr_truncated": err.truncated,
        "timed_out": timed_out,
        "cancelled": cancelled,
        "duration_ms": int((time.monotonic() - started) * 1000),
        "untrusted_output": True,
    }
    if cancelled:
        raise ToolError("cancelled", "Command cancelled.", status=409, result=result)
    if timed_out:
        raise ToolError("timed_out", f"Command exceeded the {timeout}s timeout.", status=408, result=result)
    if proc.returncode != 0:
        raise ToolError("nonzero_exit", f"Command exited with code {proc.returncode}.", status=409, result=result)
    return result


class ManagedProcess:
    def __init__(self, operation: PreparedOperation):
        self.id = str(uuid.uuid4())
        self.operation = operation
        self.argv = operation.arguments["argv"]
        self.cwd = operation.arguments["cwd"]
        self.timeout = operation.arguments.get("timeout")
        self.started_ts = time.time()
        self.started_mono = time.monotonic()
        self.proc: Optional[subprocess.Popen] = None
        self.out: Optional[_Capture] = None
        self.err: Optional[_Capture] = None
        self.state = "starting"
        self.stopped_reason: Optional[str] = None
        self._lock = threading.RLock()
        self._timer: Optional[threading.Timer] = None

    def start(self) -> None:
        try:
            self.proc = subprocess.Popen(
                self.argv, cwd=self.cwd, env=_clean_env(), stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                start_new_session=(os.name == "posix"), close_fds=True,
            )
        except FileNotFoundError:
            self.state = "failed"
            raise ToolError("not_found", "Command executable was not found.", status=404) from None
        except OSError as exc:
            self.state = "failed"
            raise ToolError("execution_failed", f"Cannot start command: {exc.strerror}", status=500) from None
        self.out = _Capture(self.proc.stdout)
        self.err = _Capture(self.proc.stderr)
        self.state = "running"
        if self.timeout:
            self._timer = threading.Timer(self.timeout, self._on_timeout)
            self._timer.daemon = True
            self._timer.start()

    def _on_timeout(self) -> None:
        with self._lock:
            if self.proc is not None and self.proc.poll() is None:
                self.stopped_reason = "timed_out"
                _kill_group(self.proc)

    def refresh(self) -> Dict[str, Any]:
        with self._lock:
            if self.proc is None:
                return self.public()
            code = self.proc.poll()
            if code is not None and self.state in ("running", "stopping"):
                self.out.join(timeout=0.5)
                self.err.join(timeout=0.5)
                if self.stopped_reason == "cancelled":
                    self.state = "cancelled"
                elif self.stopped_reason == "timed_out":
                    self.state = "timed_out"
                else:
                    self.state = "exited"
            return self.public()

    def stop(self, *, reason: str = "cancelled") -> Dict[str, Any]:
        with self._lock:
            if self._timer:
                self._timer.cancel()
            if self.proc is None:
                return self.public()
            if self.proc.poll() is None:
                self.stopped_reason = reason
                self.state = "stopping"
                _kill_group(self.proc)
            return self.refresh()

    def public(self) -> Dict[str, Any]:
        with self._lock:
            code = self.proc.poll() if self.proc is not None else None
            result: Dict[str, Any] = {
                "process_id": self.id,
                "pid": self.proc.pid if self.proc is not None else None,
                "argv": self.argv,
                "cwd": self.cwd,
                "state": self.state,
                "running": self.proc is not None and code is None,
                "exit_code": code,
                "stdout": self.out.text() if self.out else "",
                "stderr": self.err.text() if self.err else "",
                "stdout_truncated": self.out.truncated if self.out else False,
                "stderr_truncated": self.err.truncated if self.err else False,
                "started_at": self.started_ts,
                "duration_ms": int((time.monotonic() - self.started_mono) * 1000),
                "untrusted_output": True,
            }
            return result


class TerminalManager:
    def __init__(self):
        self._lock = threading.RLock()
        self._processes: Dict[str, ManagedProcess] = {}

    def _evict_locked(self) -> None:
        if len(self._processes) < 32:
            return
        finished = [p for p in self._processes.values() if not p.refresh()["running"]]
        for item in finished:
            if len(self._processes) < 32:
                break
            self._processes.pop(item.id, None)

    def start(self, operation: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
        with self._lock:
            if ctx.cancelled():
                raise ToolError("cancelled", "Command cancelled.", status=409)
            active = sum(1 for p in self._processes.values() if p.refresh()["running"])
            if active >= MAX_PROCESSES:
                raise ToolError("too_many_processes", "Too many managed processes are running.", status=429)
            managed = ManagedProcess(operation)
            managed.start()
            self._processes[managed.id] = managed
            self._evict_locked()
        ctx.register_cancel(lambda: managed.stop(reason="cancelled"))
        return managed.public()

    def get(self, process_id: str) -> ManagedProcess:
        with self._lock:
            managed = self._processes.get(process_id)
            if managed is None:
                raise ToolError("not_found", "Managed process not found.", status=404)
            return managed

    def status(self, args: Dict[str, Any]) -> Dict[str, Any]:
        return self.get(args["process_id"]).refresh()

    def stop(self, args: Dict[str, Any]) -> Dict[str, Any]:
        managed = self.get(args["process_id"])
        return managed.stop(reason="stopped")

    def list(self) -> Dict[str, Any]:
        with self._lock:
            rows = [p.refresh() for p in self._processes.values()]
        rows.sort(key=lambda r: r["started_at"], reverse=True)
        return {"processes": rows[:32]}

    def stop_all(self) -> None:
        with self._lock:
            items = list(self._processes.values())
        for managed in items:
            try:
                managed.stop(reason="emergency_stop")
            except Exception:
                pass


def _prep_exec(args: Dict[str, Any]) -> PreparedOperation:
    return _prepare_common("terminal.exec", args, allow_timeout=True, default_timeout=30)


def _prep_start(args: Dict[str, Any]) -> PreparedOperation:
    return _prepare_common("terminal.start", args, allow_timeout=True, default_timeout=None)


def _prep_id(tool: str):
    def prep(args: Dict[str, Any]) -> PreparedOperation:
        pid = args.get("process_id")
        if not isinstance(pid, str) or not pid or len(pid) > 64:
            raise ToolError("invalid_arguments", "process_id is required.")
        scope = {"process_id": pid}
        return build_prepared(tool, {"process_id": pid}, scope,
                              f"{'Stop' if tool == 'terminal.stop' else 'Inspect'} managed process {pid}",
                              "terminal.manage", "low", tool == "terminal.stop")
    return prep


def _prep_list(args: Dict[str, Any]) -> PreparedOperation:
    return build_prepared("terminal.list", {}, {}, "List managed terminal processes",
                          "terminal.manage", "low", False)


_EXEC_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "argv": {"type": "array", "minItems": 1, "maxItems": MAX_ARGV,
                 "items": {"type": "string", "minLength": 1, "maxLength": 2048}},
        "command": {"type": "string", "minLength": 1, "maxLength": 4096},
        "cwd": {"type": "string", "minLength": 1, "maxLength": 4096},
        "timeout": {"type": "integer", "minimum": 1, "maximum": 3600},
    },
}
_START_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "argv": {"type": "array", "minItems": 1, "maxItems": MAX_ARGV,
                 "items": {"type": "string", "minLength": 1, "maxLength": 2048}},
        "command": {"type": "string", "minLength": 1, "maxLength": 4096},
        "cwd": {"type": "string", "minLength": 1, "maxLength": 4096},
        "timeout": {"type": "integer", "minimum": 1, "maximum": 3600},
    },
}
_ID_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["process_id"],
    "properties": {"process_id": {"type": "string", "minLength": 1, "maxLength": 64,
                                  "pattern": r"[A-Za-z0-9_-]+"}},
}
_EMPTY_SCHEMA = {"type": "object", "additionalProperties": False, "properties": {}}


def build_tools(manager: TerminalManager) -> List[ToolDefinition]:
    def prep_exec_handler(args: Dict[str, Any]) -> PreparedOperation:
        return _prep_exec(args)

    def prep_start_handler(args: Dict[str, Any]) -> PreparedOperation:
        return _prep_start(args)

    def prep_status(args: Dict[str, Any]) -> PreparedOperation:
        return _prep_id("terminal.status")(args)

    def prep_stop(args: Dict[str, Any]) -> PreparedOperation:
        return _prep_id("terminal.stop")(args)

    return [
        ToolDefinition("terminal.exec", "terminal",
                       "Run an approved command as the current user (no shell) with explicit cwd, bounded output and timeout.",
                       _EXEC_SCHEMA, "terminal.exec", "medium", True,
                       prep_exec_handler, _run_exec),
        ToolDefinition("terminal.start", "terminal",
                       "Start an approved long-running command in its own process group and return a managed process id.",
                       _START_SCHEMA, "terminal.manage", "medium", True,
                       prep_start_handler, manager.start),
        ToolDefinition("terminal.status", "terminal",
                       "Inspect a managed process: state, exit code and captured stdout/stderr.",
                       _ID_SCHEMA, "terminal.manage", "low", False,
                       prep_status, lambda op, ctx: manager.status(op.arguments)),
        ToolDefinition("terminal.stop", "terminal",
                       "Stop only the specified managed process group (never unrelated processes).",
                       _ID_SCHEMA, "terminal.manage", "medium", True,
                       prep_stop, lambda op, ctx: manager.stop(op.arguments)),
        ToolDefinition("terminal.list", "terminal",
                       "List managed terminal processes.",
                       _EMPTY_SCHEMA, "terminal.manage", "low", False,
                       _prep_list, lambda op, ctx: manager.list()),
    ]
