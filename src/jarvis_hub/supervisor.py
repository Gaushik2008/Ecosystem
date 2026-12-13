"""Single-writer background queue daemon with private, memory-only launch inputs."""
from __future__ import annotations

import json
import math
import os
import signal
import socket
import stat
import subprocess
import sys
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from jarvis_hub.dispatch import _clean_env
from jarvis_hub.storage import LockBusy, default_state_dir, save_json, writer_lock
from jarvis_hub.worker import validate

ACTIVE = {"queued", "running", "cancellation_requested"}
EDGES = {
    "queued": {"running", "cancelled", "blocked"},
    "running": {"succeeded", "failed", "timed_out", "interrupted", "blocked", "cancellation_requested"},
    "cancellation_requested": {"cancelled", "interrupted", "failed", "succeeded", "timed_out", "blocked"},
}
STATES = set.union(*EDGES.values(), ACTIVE)


def directory():
    return default_state_dir().absolute() / "supervisor"


def history():
    folder = directory()
    path = folder / "history.json"
    try:
        folder_info = folder.lstat()
        if (not stat.S_ISDIR(folder_info.st_mode)
                or (os.name == "posix" and
                    (folder_info.st_uid != os.getuid() or folder_info.st_mode & 0o077))):
            raise ValueError
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode)
                or (os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077))):
            raise ValueError
        with path.open("rb") as f:
            raw = f.read(512 * 1024 + 1)
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        raise ValueError("Invalid supervisor history. Preserve history.json for review.") from exc
    try:
        if len(raw) > 512 * 1024:
            raise ValueError
        data = json.loads(raw)
        rows = data["tasks"]
        version = data["version"]
        if (set(data) != {"version", "tasks"} or type(data["version"]) is not int
                or version not in {1, 2} or not isinstance(rows, list) or len(rows) > 200):
            raise ValueError
        for r in rows:
            fields = {"id", "platform", "state", "created_at", "updated_at", "events", "timeout"}
            if version == 2:
                fields.add("priority")
            if set(r) != fields:
                raise ValueError
            if version == 1:
                r["priority"] = 0
            if (str(uuid.UUID(r["id"])) != r["id"]
                    or r["platform"] != "openjarvis"
                    or r["state"] not in STATES or type(r["timeout"]) is not int
                    or type(r["priority"]) is not int or not 0 <= r["priority"] <= 9
                    or not 1 <= r["timeout"] <= 3600 or not isinstance(r["events"], list)
                    or not 3 <= len(r["events"]) <= 6
                    or any(type(r[key]) is not float or not math.isfinite(r[key]) for key in ("created_at", "updated_at"))):
                raise ValueError
            for event in r["events"]:
                if (set(event) != {"state", "at"} or type(event["at"]) is not float or not math.isfinite(event["at"])
                        or event["state"] not in STATES | {"submitted", "approved"}):
                    raise ValueError
            states = [e["state"] for e in r["events"]]
            if (states[:3] != ["submitted", "approved", "queued"] or states[-1] != r["state"]
                    or any(b not in EDGES.get(a, ()) for a, b in zip(states[2:], states[3:]))):
                raise ValueError
        if len({r["id"] for r in rows}) != len(rows):
            raise ValueError
        return rows
    except (TypeError, AttributeError, KeyError, ValueError, RecursionError) as exc:
        raise ValueError("Invalid supervisor history. Preserve history.json for review.") from exc


def _load_payloads():
    folder = directory()
    path = folder / "payloads.json"
    try:
        folder_info = folder.lstat()
        if (not stat.S_ISDIR(folder_info.st_mode)
                or (os.name == "posix" and (folder_info.st_uid != os.getuid() or folder_info.st_mode & 0o077))):
            raise ValueError
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode)
                or (os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077))):
            raise ValueError
        with path.open("rb") as stream:
            raw = stream.read(256 * 1024 + 1)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise ValueError("Invalid durable queue payloads. Preserve payloads.json for review.") from exc
    try:
        if len(raw) > 256 * 1024:
            raise ValueError
        data = json.loads(raw)
        values = data["payloads"]
        version = data["version"]
        if (set(data) != {"version", "payloads"} or type(version) is not int
                or version not in {1, 2} or not isinstance(values, dict) or len(values) > 32):
            raise ValueError
        for task_id, req in values.items():
            old_fields = {"op", "platform", "approve", "task", "cwd", "timeout", "binding", "durable"}
            fields = old_fields | {"priority"}
            if version == 1:
                if not isinstance(req, dict) or set(req) != old_fields:
                    raise ValueError
                req["priority"] = 0
            if (str(uuid.UUID(task_id)) != task_id
                    or not isinstance(req, dict)
                    or set(req) != fields
                    or req["op"] != "submit" or req["platform"] != "openjarvis"
                    or req["approve"] is not True or req["durable"] is not True
                    or type(req["priority"]) is not int or not 0 <= req["priority"] <= 9
                    or not isinstance(req["task"], str) or not 1 <= len(req["task"]) <= 4096
                    or not req["task"].strip() or not req["task"].isprintable()
                    or not isinstance(req["cwd"], str) or not os.path.isabs(req["cwd"])
                    or type(req["timeout"]) is not int or not 1 <= req["timeout"] <= 3600
                    or not isinstance(req["binding"], str) or len(req["binding"]) != 64):
                raise ValueError
        return values
    except (TypeError, AttributeError, KeyError, ValueError, RecursionError) as exc:
        raise ValueError("Invalid durable queue payloads. Preserve payloads.json for review.") from exc


def _save_payloads(payloads):
    if payloads:
        save_json(directory() / "payloads.json", {"version": 2, "payloads": payloads})
    else:
        (directory() / "payloads.json").unlink(missing_ok=True)


def _module(name, *args):
    # Resolve the installed package without importing modules from the submission directory.
    root = str(Path(__file__).resolve().parents[1])
    return [sys.executable, "-I", "-c",
            "import sys,runpy; sys.path.insert(0,sys.argv.pop(1)); "
            "runpy.run_module(sys.argv.pop(1),run_name='__main__')",
            root, "jarvis_hub." + name, *args]


class Queue:
    def __init__(self, workers):
        self.limit = workers
        self.rows = history()
        self.payloads = _load_payloads()
        self.pending = {}
        self.active = {}
        self.workspaces = {}
        self.stopping = False
        known = {row["id"] for row in self.rows}
        for task_id in set(self.payloads) - known:
            # A crash between writing an approved payload and its history record
            # leaves an orphan. Erase it; never infer approval from payload data.
            del self.payloads[task_id]
        for row in self.rows:
            if row["state"] == "queued" and row["id"] in self.payloads:
                self.pending[row["id"]] = self.payloads[row["id"]]
            elif row["state"] == "queued":
                self.move(row, "blocked")
            elif row["state"] in {"running", "cancellation_requested"}:
                self.move(row, "interrupted")
                self.payloads.pop(row["id"], None)
            else:
                # A crash can occur after the terminal history write but before
                # payload cleanup. Terminal records never need a saved prompt.
                self.payloads.pop(row["id"], None)
        self._persist_payloads()
        # Loading history performs a read-only v1-to-v2 normalization. The
        # daemon owns migration and persists it atomically before accepting work.
        self.save()

    def _persist_payloads(self):
        _save_payloads(self.payloads)

    def save(self):
        save_json(directory() / "history.json", {"version": 2, "tasks": self.rows})

    def move(self, row, state):
        if state not in EDGES.get(row["state"], ()):
            raise ValueError("Invalid queue transition.")
        row.update(state=state, updated_at=time.time())
        row["events"].append({"state": state, "at": row["updated_at"]})
        if state not in ACTIVE:
            self.payloads.pop(row["id"], None)
            self._persist_payloads()
        # A reader must not observe a terminal state while its durable prompt
        # remains on disk. If the process crashes between files, recovery sees
        # the older active state and still applies the no-replay policy.
        self.save()

    def submit(self, req):
        if self.stopping or os.getenv("JARVIS_HUB_ALLOW_RUN") != "1":
            raise ValueError("Supervisor is not accepting work.")
        if set(req) != {"op", "platform", "approve", "task", "cwd", "timeout", "binding", "durable", "priority"}:
            raise ValueError("Invalid submission.")
        if type(req["durable"]) is not bool:
            raise ValueError("Invalid persistence choice.")
        if type(req["priority"]) is not int or not 0 <= req["priority"] <= 9:
            raise ValueError("Priority must be an integer from 0 through 9.")
        if validate(req)[1] != req["binding"]:
            raise ValueError("Launch parameters differ. Review before submitting again.")
        if len(self.pending) >= 32:
            raise ValueError("Queue full.")
        if len(self.rows) >= 200:
            self.rows.remove(next(r for r in self.rows if r["state"] not in ACTIVE))
        now = time.time()
        row = dict(id=str(uuid.uuid4()), platform="openjarvis", state="queued", timeout=req["timeout"],
                   priority=req["priority"],
                   created_at=now, updated_at=now,
                   events=[dict(state=s, at=now) for s in ("submitted", "approved", "queued")])
        self.rows.append(row)
        self.save()
        if req["durable"]:
            if len(self.payloads) >= 32:
                row["state"] = "blocked"
                row["updated_at"] = time.time()
                row["events"].append({"state": "blocked", "at": row["updated_at"]})
                self.save()
                raise ValueError("Durable queue is full.")
            self.payloads[row["id"]] = req
            try:
                self._persist_payloads()
            except OSError as exc:
                self.payloads.pop(row["id"], None)
                self.move(row, "blocked")
                raise ValueError("Could not safely persist the approved task payload.") from exc
        self.pending[row["id"]] = req
        return dict(row, payload_persisted=bool(req["durable"]))

    def cancel(self, row):
        key = row["id"]
        if row["state"] == "queued":
            self.pending.pop(key)
            self.move(row, "cancelled")
        elif row["state"] == "running":
            self.move(row, "cancellation_requested")
            self.active[key].stdin.close()
        return row

    def tick(self):
        for row in self.rows:
            key = row["id"]
            if key in self.active:
                proc = self.active[key]
                code = proc.poll()
                if code is None:
                    continue
                proc.stdin.close()
                del self.active[key]
                del self.workspaces[key]
                state = {0: "succeeded", 1: "failed", 2: "cancelled", 3: "timed_out", 4: "blocked"}
                self.move(row, state.get(code, "interrupted"))
        queued = sorted((row for row in self.rows if row["state"] == "queued"),
                        key=lambda row: (-row["priority"], row["created_at"]))
        for row in queued:
            if self.stopping or len(self.active) >= self.limit:
                break
            key = row["id"]
            workspace = Path(self.pending[key]["cwd"])
            if any(workspace.is_relative_to(other) or other.is_relative_to(workspace)
                   for other in self.workspaces.values()):
                continue
            req = self.pending.pop(key)
            self.move(row, "running")
            try:
                proc = subprocess.Popen(_module("worker"), stdin=subprocess.PIPE,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        start_new_session=True)
                self.active[key] = proc
                self.workspaces[key] = workspace
                proc.stdin.write(json.dumps(req).encode() + b"\n")
                proc.stdin.flush()
            except OSError:
                if key not in self.active:
                    self.move(row, "blocked")
                else:
                    raise

    def handle(self, req):
        op = req["op"]
        if op == "submit":
            return self.submit(req)
        if op == "cancel":
            for row in self.rows:
                if row["id"] == req["id"]:
                    return self.cancel(row)
            raise ValueError("Background task not found.")
        if op == "stop":
            self.stopping = True
            for row in self.rows:
                self.cancel(row)
        elif op != "status":
            raise ValueError("Unknown supervisor operation.")
        return dict(running=True, accepting=not self.stopping, workers=self.limit,
                    active=len(self.active), queued=len(self.pending),
                    utilization=len(self.active) / self.limit,
                    counts=dict(Counter(r["state"] for r in self.rows)))


def snapshot():
    """Read a bounded view. No recovery writes or process control from readers."""
    rows = history()
    recoverable = set(_load_payloads())
    alive = not any(r["state"] in ACTIVE for r in rows) or status()["running"]
    now = time.time()
    for row in rows:
        if not alive and row["state"] in ACTIVE:
            if row["state"] == "queued" and row["id"] in recoverable:
                row["recovery_pending"] = True
            else:
                row["state"] = "blocked" if row["state"] == "queued" else "interrupted"
            row["recovery_pending"] = True
        times = {e["state"]: e["at"] for e in row["events"]}
        end = now if row["state"] in ACTIVE else row["updated_at"]
        row["queue_seconds"] = round(max(0, times.get("running", end) - row["created_at"]), 3)
        if "running" in times and row["state"] != "interrupted":
            row["execution_seconds"] = round(max(0, end - times["running"]), 3)
    return rows


def watch(task_id):
    last = None
    while True:
        row = next((r for r in snapshot() if r["id"] == task_id), None)
        if not row:
            raise ValueError("Background task not found.")
        if row["state"] != last:
            print(json.dumps(row), flush=True)
            last = row["state"]
        if last not in ACTIVE:
            return 0
        time.sleep(0.25)


@contextmanager
def endpoint():
    folder = directory()
    info = folder.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Supervisor directory must be private and owned by this user.")
    fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        # Linux socket names have a short length limit even for deep home paths.
        base = Path(f"/proc/self/fd/{fd}") if sys.platform.startswith("linux") else folder
        yield str(base / "control.sock")
    finally:
        os.close(fd)


def rpc(request):
    with endpoint() as address, socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(3)
        sock.connect(address)
        payload = json.dumps(request).encode()
        if len(payload) >= 65535:
            raise ValueError("Submission too large.")
        sock.sendall(payload + b"\n")
        with sock.makefile("rb") as stream:
            reply = json.loads(stream.readline(65536))
        if "error" in reply:
            raise ValueError(reply["error"])
        return reply


def serve(workers):
    os.umask(0o077)
    with endpoint() as address, writer_lock(directory() / "owner.lock"), socket.socket(socket.AF_UNIX) as server:
        queue = Queue(workers)
        if os.path.lexists(address) and not stat.S_ISSOCK(os.lstat(address).st_mode):
            raise ValueError("Unexpected supervisor socket path.")
        Path(address).unlink(missing_ok=True)
        server.bind(address)
        server.listen(16)
        server.settimeout(0.05)
        shutdown = False

        def stop(*_):
            nonlocal shutdown
            shutdown = True

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        try:
            while True:
                if shutdown and not queue.stopping:
                    queue.handle({"op": "stop"})
                queue.tick()
                if queue.stopping and not queue.active:
                    break
                try:
                    conn, _ = server.accept()
                except socket.timeout:
                    continue
                with conn:
                    conn.settimeout(0.5)
                    try:
                        with conn.makefile("rb") as stream:
                            request = json.loads(stream.readline(65536))
                        reply = queue.handle(request)
                    except (KeyError, TypeError, ValueError, RecursionError, OSError, socket.timeout, ConnectionError):
                        reply = {"error": "Request refused. Check the approved plan, queue and task ID."}
                    try:
                        conn.sendall(json.dumps(reply).encode() + b"\n")
                    except OSError:
                        pass  # An abandoned client must not undo a durable transition.
        finally:
            Path(address).unlink(missing_ok=True)
            for proc in queue.active.values():
                proc.stdin.close()


def status():
    if os.name != "posix":
        return {"running": False, "accepting": False, "supported": False}
    try:
        return rpc({"op": "status"})
    except (FileNotFoundError, ConnectionRefusedError):
        return {"running": False, "accepting": False}


def control(op, workers=1):
    if os.name != "posix":
        raise ValueError("Background supervision requires POSIX.")
    current = status()
    if op == "status":
        return current
    if op == "start":
        if current["running"]:
            return current
        if os.getenv("JARVIS_HUB_ALLOW_RUN") != "1":
            raise ValueError("Set JARVIS_HUB_ALLOW_RUN=1 to start background execution.")
        directory().mkdir(mode=0o700, parents=True, exist_ok=True)
        env = _clean_env({"JARVIS_HUB_ALLOW_RUN": "1", "JARVIS_HUB_HOME": str(directory().parent)})
        proc = subprocess.Popen(_module("supervisor", str(workers)), env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
    elif current["running"]:
        rpc({"op": "stop"})
        # The socket can close while the final worker exits. Wait on ownership instead.
        try:
            with writer_lock(directory() / "owner.lock", wait=5):
                return {"running": False, "accepting": False}
        except LockBusy as exc:
            raise ValueError("Shutdown pending. Check supervisor status.") from exc
    else:
        return current
    for _ in range(100):
        time.sleep(0.05)
        current = status()
        if current["running"]:
            return current
        if proc.poll() is not None:
            break
    raise ValueError("Supervisor transition not confirmed. Check status and private history.")


def register(sub, actions):
    parser = sub.add_parser("supervisor", help="manage the local background queue")
    commands = parser.add_subparsers(dest="operation", required=True)
    for name in ("start", "stop", "status"):
        command = commands.add_parser(name)
        command.add_argument("--json", action="store_true")
        if name == "start":
            command.add_argument("--workers", type=int, choices=range(1, 5), default=1)
    submit = actions.add_parser("submit", help="submit one explicitly approved OpenJarvis task")
    submit.add_argument("task")
    submit.add_argument("--platform", choices=["openjarvis"], required=True)
    submit.add_argument("--timeout", type=int, default=120)
    submit.add_argument("--priority", type=int, choices=range(10), default=0,
                        help="queue priority from 0 (normal) to 9 (highest); FIFO within each priority")
    submit.add_argument("--cwd", default=os.getcwd())
    submit.add_argument("--approve", action="store_true")
    submit.add_argument("--persist-payload", action="store_true",
                        help="explicitly store this approved prompt and working directory until it finishes")
    cancel = actions.add_parser("cancel", help="request cancellation of a foreground or background task")
    cancel.add_argument("id")
    monitor = actions.add_parser("watch", help="stream background state changes as JSON lines")
    monitor.add_argument("id")
    for command in (cancel, submit, monitor):
        command.add_argument("--json", action="store_true")


def command(a):
    if os.name != "posix":
        raise ValueError("Background supervision requires POSIX.")
    if a.cmd == "supervisor":
        return control(a.operation, getattr(a, "workers", 1))
    if a.task_action == "cancel":
        return rpc(dict(op="cancel", id=a.id))
    if not a.approve or os.getenv("JARVIS_HUB_ALLOW_RUN") != "1":
        raise ValueError("Submission requires --approve and JARVIS_HUB_ALLOW_RUN=1.")
    request = dict(op="submit", approve=True, platform=a.platform, task=a.task,
                   cwd=str(Path(a.cwd).resolve(strict=True)), timeout=a.timeout,
                   durable=a.persist_payload, priority=a.priority)
    request["binding"] = validate(request)[1]
    return rpc(request)


if __name__ == "__main__":
    if (os.environ.get("JARVIS_HUB_ALLOW_RUN") != "1" or len(sys.argv) != 2
            or sys.argv[1] not in {"1", "2", "3", "4"}):
        sys.exit(2)
    serve(int(sys.argv[1]))
