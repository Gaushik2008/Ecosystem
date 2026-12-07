"""Start, check and stop the local stack: FCC -> OpenJarvis -> DO.IT.

Safety rules:
* A service that is already healthy is left alone and is NOT recorded, so `down`
  never stops something this tool did not start.
* Commands are argv lists (no shell). Children inherit your environment because
  these are your own tools and need your keys and home directory.
* Only PIDs recorded in the state file are ever signalled.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

IS_WINDOWS = os.name == "nt"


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

    @property
    def ok(self) -> bool:
        return self.status in ("healthy", "started", "already-up")


def default_state_dir() -> Path:
    return Path(os.environ.get("JARVIS_HUB_HOME") or Path.home() / ".jarvis-hub")


def default_services(doit_dir: Optional[str] = None, allow_run: bool = False,
                     overrides: Optional[Path] = None) -> List[Service]:
    jarvis_env = {"JARVIS_HUB_ALLOW_RUN": "1"} if allow_run else {}
    svcs = [
        Service("fcc", ["fcc-server"], "http://127.0.0.1:8082/v1/models",
                hint="On Windows/macOS FCC is a tray app: open it manually, or use --only jarvis,doit."),
        Service("jarvis", ["jarvis", "serve", "--port", "8000"], "http://127.0.0.1:8000/health",
                hint="Install OpenJarvis and make sure `jarvis` is on PATH.", env_extra=jarvis_env),
    ]
    doit_dir = doit_dir or os.environ.get("JARVIS_HUB_DOIT_DIR")
    if doit_dir:
        svcs.append(Service("doit", ["npm", "start"], None, cwd=str(Path(doit_dir).expanduser()),
                            hint="Run `npm install` in the DesktopAssistant folder first."))
    path = overrides or default_state_dir() / "stack.json"
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        for s in svcs:
            patch = data.get(s.name) if isinstance(data, dict) else None
            if isinstance(patch, dict):
                if isinstance(patch.get("argv"), list) and all(isinstance(a, str) for a in patch["argv"]):
                    s.argv = patch["argv"]
                if "health_url" in patch and (patch["health_url"] is None or isinstance(patch["health_url"], str)):
                    s.health_url = patch["health_url"]
                if isinstance(patch.get("cwd"), str):
                    s.cwd = patch["cwd"]
    return svcs


def probe(url: Optional[str], timeout: float = 1.5) -> Optional[int]:
    """HTTP status code the URL answers with, or None if nothing answers."""
    if not url:
        return None
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 - loopback only
            return r.status
    except urllib.error.HTTPError as exc:
        return exc.code                      # the server is there, it just said no
    except Exception:
        return None


def healthy(url: Optional[str], timeout: float = 1.5) -> bool:
    code = probe(url, timeout)
    return code is not None and code < 500


def answering(url: Optional[str], timeout: float = 1.5) -> bool:
    """True when anything is listening and replying, even with a 5xx."""
    return probe(url, timeout) is not None


def _degraded(url: Optional[str]) -> str:
    code = probe(url)
    if code is not None and code >= 500:
        return (f" [HTTP {code}: server is up but reports a problem, e.g. OpenJarvis returns 503 "
                "when its model engine is not reachable. Check FCC / your engine config]")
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


def _load_state(state_dir: Path) -> Dict[str, dict]:
    try:
        return json.loads((state_dir / "state.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save_state(state_dir: Path, state: Dict[str, dict]) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "state.json").write_text(json.dumps(state, indent=2), encoding="utf-8")


def _tail(path: Path, n: int = 8) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:])
    except OSError:
        return ""


def _spawn(svc: Service, log: Path) -> subprocess.Popen:
    exe = shutil.which(svc.argv[0])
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
    state = _load_state(state_dir)
    out: List[Outcome] = []
    for svc in services:
        if svc.health_url and answering(svc.health_url):
            out.append(Outcome(svc.name, "already-up",
                               f"{svc.health_url} answers; left alone{_degraded(svc.health_url)}"))
            continue
        rec = state.get(svc.name)
        if rec and _alive(int(rec["pid"])) and not svc.health_url:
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
        state[svc.name] = {"pid": proc.pid, "started": time.time(), "log": str(log)}
        _save_state(state_dir, state)
        deadline = time.time() + (wait if svc.health_url else gui_grace)
        result: Optional[Outcome] = None
        while time.time() < deadline:
            if proc.poll() is not None:
                result = Outcome(svc.name, "failed", f"exited with code {proc.returncode}. Log {log}:\n{_tail(log)}")
                break
            if svc.health_url and answering(svc.health_url):
                result = Outcome(svc.name, "started",
                                 f"answering at {svc.health_url} (pid {proc.pid}, log {log}){_degraded(svc.health_url)}")
                break
            time.sleep(0.4)
        if result is None:
            if svc.health_url:
                result = Outcome(svc.name, "failed", f"no health response within {wait:.0f}s. Log {log}:\n{_tail(log)}")
            else:
                result = Outcome(svc.name, "started", f"running (pid {proc.pid}, log {log})")
        if not result.ok:
            state.pop(svc.name, None)
            _save_state(state_dir, state)
        out.append(result)
    return out


def status(services: List[Service], state_dir: Optional[Path] = None) -> List[Outcome]:
    state = _load_state(state_dir or default_state_dir())
    out = []
    for svc in services:
        rec = state.get(svc.name)
        mine = f", started by jarvis-hub (pid {rec['pid']})" if rec and _alive(int(rec["pid"])) else ""
        if svc.health_url:
            up_ = answering(svc.health_url)
            out.append(Outcome(svc.name, "healthy" if up_ else "failed",
                               f"{svc.health_url}{mine}{_degraded(svc.health_url)}" if up_
                               else f"{svc.health_url} not answering"))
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
    end = time.time() + grace
    while time.time() < end and _alive(pid):
        time.sleep(0.2)
    if _alive(pid):
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def down(state_dir: Optional[Path] = None, only: Optional[List[str]] = None) -> List[Outcome]:
    state_dir = state_dir or default_state_dir()
    state = _load_state(state_dir)
    out = []
    for name in list(reversed(list(state))):          # stop in reverse start order
        if only and name not in only:
            continue
        pid = int(state[name]["pid"])
        if _alive(pid):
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
