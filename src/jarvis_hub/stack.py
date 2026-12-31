"""Start, check and stop the local stack: FCC -> OpenJarvis -> DO.IT.

Safety rules:
* A service that is already healthy is left alone and is NOT recorded, so `down`
  never stops something this tool did not start.
* Commands are argv lists (no shell). Children inherit your environment because
  these are your own tools and need your keys and home directory.
* Only PIDs recorded in the state file are ever signalled.
"""

from __future__ import annotations

import http.client
import json
import math
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlsplit

from jarvis_hub.http_client import LOOPBACK, build_opener, endpoint_host
from jarvis_hub.storage import default_state_dir, save_json, writer_lock

IS_WINDOWS = os.name == "nt"
FCC_HEALTH = "http://127.0.0.1:8082/health"


@dataclass
class Service:
    name: str
    argv: List[str]
    health_url: Optional[str] = None     # None = GUI app, no HTTP health check
    cwd: Optional[str] = None
    hint: str = ""                       # shown when it cannot be started
    env_extra: Dict[str, str] = field(default_factory=dict)


@dataclass
class Outcome:
    name: str
    status: str          # healthy | started | already-up | skipped | failed
    detail: str = ""
    http_status: Optional[int] = None

    @property
    def ready(self) -> bool:
        return self.ok and (self.http_status is None or 200 <= self.http_status < 300)

    @property
    def ok(self) -> bool:
        return self.status in ("healthy", "started", "already-up")


def _valid_text(value) -> bool:
    return isinstance(value, str) and bool(value.strip()) and "\0" not in value


def _overrides(path: Path, issues: List[Outcome]) -> dict:
    """Keep valid fields for diagnostics. Never include config values in errors."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        issues.append(Outcome("stack", "failed", "Cannot read stack.json as UTF-8 JSON."))
        return {}
    if not isinstance(data, dict):
        issues.append(Outcome("stack", "failed", "stack.json must contain a JSON object."))
        return {}
    result = {}
    for name, patch in data.items():
        if name not in ("fcc", "jarvis", "doit"):
            issues.append(Outcome("stack", "failed", "Unknown service in stack.json. Use fcc, jarvis or doit."))
            continue
        if not isinstance(patch, dict):
            issues.append(Outcome(name, "failed", f"stack.json entry for {name} must be an object."))
            continue
        fields = {}
        for key, value in patch.items():
            if key == "argv":
                valid = (isinstance(value, list) and value and _valid_text(value[0])
                         and all(isinstance(a, str) and "\0" not in a for a in value))
                hint = "expected a program and optional arguments in a JSON array"
            elif key == "health_url":
                valid = value is None or endpoint_host(value) in LOOPBACK
                hint = "expected a loopback HTTP(S) URL or null"
            elif key == "cwd":
                valid = _valid_text(value)
                hint = "expected a directory path"
            else:
                issues.append(Outcome(name, "failed", f"Unknown stack.json field for {name}. Use argv, cwd or health_url."))
                continue
            if valid:
                fields[key] = value
            else:
                issues.append(Outcome(name, "failed", f"Invalid stack.json field {name}.{key}, {hint}."))
        result[name] = fields
    return result


def _address(url: Optional[str], default_port: int) -> tuple[str, str]:
    target = urlsplit(url or "")
    host = "::1" if target.hostname == "::1" else "127.0.0.1"
    return host, str(target.port or default_port)


def fcc_connection() -> Dict[str, str]:
    """Use the same local endpoint for the launcher and the controller."""
    fcc = next(s for s in default_services() if s.name == "fcc")
    return dict(fcc.env_extra)


def default_services(doit_dir: Optional[str] = None, allow_run: bool = False,
                     overrides: Optional[Path] = None, *, issues: Optional[List[Outcome]] = None) -> List[Service]:
    data = _overrides(overrides or default_state_dir() / "stack.json", issues if issues is not None else [])
    jarvis_env = {"JARVIS_HUB_ALLOW_RUN": "1"} if allow_run else {}
    svcs = [
        Service("fcc", ["fcc-server"], FCC_HEALTH,
                hint="On Windows/macOS FCC is a tray app: open it manually, or use --only jarvis,doit."),
        Service("jarvis", ["jarvis", "serve"], "http://127.0.0.1:8000/health",
                hint="Install OpenJarvis and make sure `jarvis` is on PATH.", env_extra=jarvis_env),
    ]
    doit_dir = doit_dir or os.environ.get("JARVIS_HUB_DOIT_DIR") or data.get("doit", {}).get("cwd")
    if _valid_text(doit_dir):
        svcs.append(Service("doit", ["npm", "start"], None, cwd=os.path.expanduser(doit_dir),
                            hint="Run npm install in the DesktopAssistant folder first."))
    for svc in svcs:
        patch = data.get(svc.name, {})
        svc.argv = patch.get("argv", svc.argv)
        svc.health_url = patch.get("health_url", svc.health_url)
        if svc.name == "fcc" and Path(svc.argv[0]).name in ("fcc-server", "fcc-server.exe"):
            host, port = _address(svc.health_url, 8082)
            svc.env_extra.update(HOST=host, PORT=port)
        if svc.name == "jarvis" and "argv" not in patch:
            host, port = _address(svc.health_url, 8000)
            svc.argv.extend(["--host", host, "--port", port])
        if svc.name != "doit" and "cwd" in patch:
            svc.cwd = os.path.expanduser(patch["cwd"])
    return svcs


def daily_services(doit_dir: Optional[str] = None) -> List[Service]:
    """What `jarvis-hub start` runs: JARVIS (API and Command Centre in one process), then the EMO desktop app."""
    dashboard = Service("dashboard", [sys.executable, "-m", "jarvis_hub", "dashboard"],
                        "http://127.0.0.1:8765/hq", hint="Reinstall jarvis-hub.")
    return [dashboard, *(s for s in default_services(doit_dir) if s.name == "doit")]


def _executable(svc: Service) -> Optional[str]:
    program = svc.argv[0]
    if os.path.dirname(program) and not os.path.isabs(program):
        program = os.path.abspath(os.path.join(svc.cwd or os.getcwd(), program))
    resolved = shutil.which(program)
    return os.path.abspath(resolved) if resolved else None


def preview(svc: Service) -> dict:
    """Resolve the same paths used by up without network requests, locks or writes."""
    cwd = os.path.abspath(svc.cwd or os.getcwd())
    exe = _executable(svc)
    issues = []
    if not os.path.isdir(cwd):
        issues.append("working directory not found")
    if not exe:
        issues.append("executable not found")
    enabled = svc.env_extra.get("JARVIS_HUB_ALLOW_RUN", os.environ.get("JARVIS_HUB_ALLOW_RUN"))
    return {"name": svc.name, "argv": svc.argv, "cwd": cwd, "executable": exe, "health_url": svc.health_url,
            "allow_run": enabled == "1", "bind_host": svc.env_extra.get("HOST"),
            "bind_port": svc.env_extra.get("PORT"), "issues": issues}


def render_preview(rows: List[dict]) -> str:
    lines = []
    for row in rows:
        argv = row["argv"]
        command = subprocess.list2cmdline(argv) if IS_WINDOWS else shlex.join(argv)
        lines.append(f"[plan] {row['name']}  {command}")
        if row["bind_host"]:
            lines.append(f"  Bind       {row['bind_host']} port {row['bind_port']}")
        lines.append(f"  Directory  {row['cwd']}")
        lines.append(f"  Health     {row['health_url'] or 'process only'}")
        lines.append(f"  MCP runs   {'enabled' if row['allow_run'] else 'disabled'}")
        lines.extend(f"  [warn] {issue}" for issue in row["issues"])
    return "\n".join(lines)


def _http_status(url: str, timeout: float) -> Optional[int]:
    opener = build_opener(url)
    try:
        with opener.open(url, timeout=timeout) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        exc.close()
        return exc.code
    except (OSError, ValueError, http.client.HTTPException):
        return None


def probe(url: Optional[str], timeout: float = 1.5) -> Optional[int]:
    """Read status without forwarding local probes through proxies or redirects."""
    if not url or endpoint_host(url) not in LOOPBACK:
        return None
    started = time.monotonic()
    code = _http_status(url, timeout)
    if url == FCC_HEALTH and code == 404:
        remaining = timeout - (time.monotonic() - started)
        if remaining > 0:
            return _http_status("http://127.0.0.1:8082/v1/models", remaining) or code
    return code


def healthy(url: Optional[str], timeout: float = 1.5) -> bool:
    code = probe(url, timeout)
    return code is not None and 200 <= code < 300


def answering(url: Optional[str], timeout: float = 1.5) -> bool:
    """True when anything is listening and replying, even with a 5xx."""
    return probe(url, timeout) is not None


def _degraded(code: Optional[int]) -> str:
    if code is not None and code >= 500:
        return (f" [HTTP {code}: server is up but reports a problem, e.g. OpenJarvis returns 503 "
                "when its model engine is not reachable. Check FCC / your engine config]")
    if code is not None and not 200 <= code < 300:
        return f" [HTTP {code}: server is reachable but not ready]"
    return ""


def _alive(pid: int) -> bool:
    if IS_WINDOWS:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True)
        return str(pid) in out.stdout
    try:                                   # reap it if it is our own finished child
        done, _ = os.waitpid(pid, os.WNOHANG)
        if done == pid:
            return False
    except ChildProcessError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:                                   # a zombie is finished, just not collected yet
        with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
            return fh.read().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return True


def _identity(pid: int) -> Optional[str]:
    """Distinguish reused PIDs by boot ID and process start ticks on Linux."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        stat = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b")", 1)[1].split()
        return f"{boot}/{int(stat[19])}"  # field 22, counting from field 3
    except (OSError, ValueError, IndexError):
        return None


def _matches(rec: dict) -> bool:
    pid = rec["pid"]
    if not IS_WINDOWS:
        try:
            if os.getpgid(pid) != pid:
                return False
        except OSError:
            return False
    if sys.platform.startswith("linux") or rec.get("identity"):
        return bool(rec.get("identity")) and _identity(pid) == rec["identity"]
    return True


def _load_state(state_dir: Path) -> Dict[str, dict]:
    path = state_dir / "state.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(state, dict) and all(
            isinstance(rec, dict) and type(rec.get("pid")) is int and 1 < rec["pid"] <= 2**31 - 1
            for rec in state.values()
        ):
            return state
    except FileNotFoundError:
        return {}
    except (ValueError, RecursionError):
        pass
    raise OSError(f"Invalid state in {path}. Check running services before repairing this file.")


def _save_state(state_dir: Path, state: Dict[str, dict]) -> None:
    save_json(state_dir / "state.json", state)


def _tail(path: Path, n: int = 8) -> str:
    try:
        with path.open("rb") as log:
            log.seek(max(0, log.seek(0, os.SEEK_END) - 8192))
            return "\n".join(log.read().decode("utf-8", "replace").splitlines()[-n:])
    except OSError:
        return ""


def _spawn(svc: Service, log: Path) -> subprocess.Popen:
    exe = _executable(svc)
    if exe is None:
        raise FileNotFoundError(svc.argv[0])
    log.parent.mkdir(parents=True, exist_ok=True)
    fh = open(log, "ab")  # noqa: SIM115 - handed to the child
    kwargs: dict = {}
    if IS_WINDOWS:
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
            subprocess, "DETACHED_PROCESS", 0)
    else:
        kwargs["start_new_session"] = True
    env = dict(os.environ, **svc.env_extra)
    try:
        return subprocess.Popen([exe, *svc.argv[1:]], cwd=svc.cwd, stdin=subprocess.DEVNULL,  # noqa: S603
                                stdout=fh, stderr=subprocess.STDOUT, env=env, **kwargs)
    finally:
        fh.close()


def up(services: List[Service], state_dir: Optional[Path] = None, wait: float = 60.0,
       gui_grace: float = 3.0) -> List[Outcome]:
    state_dir = state_dir or default_state_dir()
    if not math.isfinite(wait) or wait <= 0:
        return [Outcome("stack", "failed", "wait must be positive and finite")]
    try:
        with writer_lock(state_dir / "stack.lock"):
            return _start(services, state_dir, wait, gui_grace)
    except OSError as exc:
        return [Outcome("stack", "failed", str(exc))]


def _start(services: List[Service], state_dir: Path, wait: float, gui_grace: float) -> List[Outcome]:
    state = _load_state(state_dir)
    out: List[Outcome] = []
    for svc in services:
        code = probe(svc.health_url) if svc.health_url else None
        if code is not None:
            out.append(Outcome(svc.name, "already-up", f"{svc.health_url} answers, left alone{_degraded(code)}", code))
            continue
        rec = state.get(svc.name)
        if rec and _alive(rec["pid"]):
            if not _matches(rec):
                out.append(Outcome(svc.name, "failed", f"Cannot verify ownership of pid {rec['pid']}"))
            elif svc.health_url:
                out.append(Outcome(svc.name, "failed", f"pid {rec['pid']} already running but not responding"))
            else:
                out.append(Outcome(svc.name, "already-up", f"pid {rec['pid']} still running"))
            continue
        if svc.cwd and not os.path.isdir(svc.cwd):
            out.append(Outcome(svc.name, "failed", f"folder not found: {svc.cwd}"))
            continue
        log = state_dir / "logs" / f"{svc.name}.log"
        try:
            proc = _spawn(svc, log)
        except FileNotFoundError:
            out.append(Outcome(svc.name, "failed", f"`{svc.argv[0]}` not found on PATH. {svc.hint}".strip()))
            continue
        except OSError as exc:
            out.append(Outcome(svc.name, "failed", f"could not start: {exc}"))
            continue
        state.pop(svc.name, None)
        identity = _identity(proc.pid)
        if sys.platform.startswith("linux") and not identity and proc.poll() is None:
            _stop(proc.pid)
            out.append(Outcome(svc.name, "failed", "Cannot track process identity via /proc"))
            continue
        state[svc.name] = {"pid": proc.pid, "identity": identity, "started": time.time(), "log": str(log)}
        try:
            _save_state(state_dir, state)
        except OSError:
            if proc.poll() is None:
                _stop(proc.pid)
            raise
        deadline = time.monotonic() + (wait if svc.health_url else gui_grace)
        result: Optional[Outcome] = None
        while True:
            if proc.poll() is not None:
                if proc.returncode == 0 and not svc.health_url:
                    # A desktop app that allows one copy hands over to the running one and exits cleanly.
                    result = Outcome(svc.name, "already-up", "another copy is already running, left alone")
                else:
                    result = Outcome(svc.name, "failed", f"exited with code {proc.returncode}. Log {log}:\n{_tail(log)}")
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            code = probe(svc.health_url, min(1.5, remaining)) if svc.health_url else None
            if code is not None:
                result = Outcome(svc.name, "started",
                                 f"answering at {svc.health_url} (pid {proc.pid}, log {log}){_degraded(code)}", code)
                break
            time.sleep(max(0, min(0.4, deadline - time.monotonic())))
        if result is None:
            if svc.health_url:
                result = Outcome(svc.name, "failed", f"no health response within {wait:g}s. Log {log}:\n{_tail(log)}")
            else:
                result = Outcome(svc.name, "started", f"running (pid {proc.pid}, log {log})")
        if not result.ok or result.status == "already-up":  # nothing of ours is running: record nothing
            if proc.poll() is None:
                _stop(proc.pid)
            if _alive(proc.pid):
                result.detail += f"\nPid {proc.pid} still running, retained for down."
            else:
                state.pop(svc.name, None)
                _save_state(state_dir, state)
        out.append(result)
    return out


def status_services(services: List[Service]) -> List[Service]:
    """Include a previously launched GUI even when --doit-dir was passed only to up."""
    if not any(s.name == "doit" for s in services):
        try:
            if "doit" in _load_state(default_state_dir()):
                return [*services, Service("doit", ["npm", "start"])]
        except OSError:
            pass  # status() will report invalid state.
    return services


def recover_stale(services: List[Service], state_dir: Optional[Path] = None) -> List[Outcome]:
    """Stop owned services that are alive but no longer answer their health check.

    Only processes whose recorded identity still matches are touched; unknown
    processes are always left alone. Returns what was recovered.
    """
    state_dir = state_dir or default_state_dir()
    try:
        with writer_lock(state_dir / "stack.lock"):
            state = _load_state(state_dir)
            out = []
            for svc in services:
                rec = state.get(svc.name)
                if not rec or not svc.health_url or probe(svc.health_url) is not None:
                    continue
                if not _alive(rec["pid"]) or not _matches(rec):
                    continue
                _stop(rec["pid"])
                if _alive(rec["pid"]):
                    out.append(Outcome(svc.name, "failed", f"stale pid {rec['pid']} would not stop"))
                    continue
                state.pop(svc.name, None)
                out.append(Outcome(svc.name, "stopped", f"recovered stale pid {rec['pid']}"))
            if out:
                _save_state(state_dir, state)
            return out
    except OSError:
        return []


def status(services: List[Service], state_dir: Optional[Path] = None) -> List[Outcome]:
    try:
        state = _load_state(state_dir or default_state_dir())
    except OSError as exc:
        return [Outcome("stack", "failed", str(exc))]
    out = []
    for svc in services:
        rec = state.get(svc.name)
        mine = f", started by jarvis-hub (pid {rec['pid']})" if rec and _alive(rec["pid"]) and _matches(rec) else ""
        if svc.health_url:
            code = probe(svc.health_url)
            up_ = code is not None
            out.append(Outcome(svc.name, "healthy" if up_ else "failed",
                               f"{svc.health_url}{mine}{_degraded(code)}" if up_
                               else f"{svc.health_url} not answering{mine}", code))
        else:
            out.append(Outcome(svc.name, "healthy" if mine else "skipped",
                               mine.lstrip(", ") if mine else "no health check; not started by jarvis-hub"))
    return out


def _stop(pid: int, grace: float = 5.0) -> None:
    if IS_WINDOWS:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True)
        return
    try:
        os.killpg(pid, signal.SIGTERM)       # child is its own session leader
    except (ProcessLookupError, PermissionError):
        return
    end = time.monotonic() + grace
    while time.monotonic() < end and _alive(pid):
        time.sleep(0.2)
    if _alive(pid):
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def down(state_dir: Optional[Path] = None, only: Optional[List[str]] = None) -> List[Outcome]:
    state_dir = state_dir or default_state_dir()
    try:
        with writer_lock(state_dir / "stack.lock"):
            return _shutdown(state_dir, only)
    except OSError as exc:
        return [Outcome("stack", "failed", str(exc))]


def _shutdown(state_dir: Path, only: Optional[List[str]]) -> List[Outcome]:
    state = _load_state(state_dir)
    out = []
    for name in list(reversed(list(state))):          # stop in reverse start order
        if only and name not in only:
            continue
        pid = int(state[name]["pid"])
        if _alive(pid):
            if not _matches(state[name]):
                out.append(Outcome(name, "failed", f"Cannot verify ownership of pid {pid}, left alone"))
                continue
            _stop(pid)
            out.append(Outcome(name, "stopped" if not _alive(pid) else "failed",
                               f"pid {pid}" if not _alive(pid) else f"pid {pid} would not stop"))
        else:
            out.append(Outcome(name, "stopped", f"pid {pid} was already gone"))
        if not _alive(pid):
            state.pop(name, None)
    _save_state(state_dir, state)
    return out


def render(outcomes: List[Outcome]) -> str:
    tag = {"healthy": "[ ok ]", "started": "[ ok ]", "already-up": "[ ok ]", "stopped": "[ ok ]",
           "skipped": "[skip]", "failed": "[FAIL]"}
    return "\n".join(f"{tag.get(o.status, '[ ?? ]')} {o.name}: {o.status}. {o.detail}" for o in outcomes)
