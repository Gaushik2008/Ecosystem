"""Single-writer background queue daemon backed by transactional SQLite storage."""
from __future__ import annotations

import json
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

from jarvis_hub import db, migrations
from jarvis_hub.dispatch import _clean_env
from jarvis_hub.storage import LockBusy, default_state_dir, writer_lock
from jarvis_hub.worker import validate
from jarvis_hub.workspace import workspace_lock

ACTIVE = {"queued", "claimed", "running", "cancellation_requested"}
EDGES = {
    "queued": {"claimed", "running", "cancelled", "blocked"},
    "claimed": {"running", "cancelled", "blocked", "interrupted"},
    "running": {"succeeded", "failed", "timed_out", "interrupted", "blocked", "cancellation_requested"},
    "cancellation_requested": {"cancelled", "interrupted", "failed", "succeeded", "timed_out", "blocked"},
}
STATES = set.union(*EDGES.values(), ACTIVE)


def directory():
    return default_state_dir().absolute() / "supervisor"


def history():
    return migrations.load_legacy_supervisor_history(directory())


def _load_payloads():
    return migrations.load_legacy_supervisor_payloads(directory())


def _module(name, *args):
    # Resolve the installed package without importing modules from the submission directory.
    root = str(Path(__file__).resolve().parents[1])
    return [
        sys.executable, "-I", "-c",
        "import sys,runpy; sys.path.insert(0,sys.argv.pop(1)); "
        "runpy.run_module(sys.argv.pop(1),run_name='__main__')",
        root, "jarvis_hub." + name, *args,
    ]


def _format_bg_row(conn, task: dict) -> dict:
    return {
        "id": task["id"],
        "platform": task["platform"],
        "state": task["state"],
        "created_at": task["created_ts"],
        "updated_at": task["updated_ts"],
        "events": db.get_task_events(conn, task["id"]),
        "timeout": task["timeout"],
        "priority": task["priority"],
    }


class Queue:
    def __init__(self, workers):
        self.limit = workers
        self._ctx = db.connect(check_integrity=True)
        self.conn = self._ctx.__enter__()
        try:
            folder = directory()
            migrations.migrate_legacy_supervisor(self.conn, folder)
            recoverable, _ = db.recover_background_tasks(self.conn)
            self.pending = recoverable
            self.active = {}
            self.workspaces = {}
            self.stopping = False
            self.rows = [_format_bg_row(self.conn, r) for r in db.list_tasks(self.conn, kind="background")]
            self.payloads = db.list_durable_payloads(self.conn)
        except BaseException:
            self._ctx.__exit__(*sys.exc_info())
            raise

    def close(self):
        if self._ctx is not None:
            self._ctx.__exit__(None, None, None)
            self._ctx = None

    def _refresh(self):
        self.rows = [_format_bg_row(self.conn, r) for r in db.list_tasks(self.conn, kind="background")]
        self.payloads = db.list_durable_payloads(self.conn)

    def move(self, row, state):
        if state not in EDGES.get(row["state"], ()):
            raise ValueError("Invalid queue transition.")
        updated = db.transition_task(self.conn, row["id"], state)
        row.update(
            state=updated["state"],
            updated_at=updated["updated_ts"],
            events=db.get_task_events(self.conn, row["id"]),
        )
        self.payloads = db.list_durable_payloads(self.conn)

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
        tid, _ = db.create_task(
            self.conn,
            kind="background",
            platform=req["platform"],
            state="queued",
            digest=req["binding"],
            priority=req["priority"],
            timeout=req["timeout"],
            durable_payload=req if req["durable"] else None,
            max_tasks=db.MAX_BACKGROUND_TASKS,
            max_payloads=db.MAX_DURABLE_PAYLOADS,
            initial_events=("submitted", "approved", "queued"),
        )
        self.pending[tid] = req
        self._refresh()
        row = next(r for r in self.rows if r["id"] == tid)
        return dict(row, payload_persisted=bool(req["durable"]))

    def cancel(self, row):
        key = row["id"]
        if row["state"] == "queued":
            self.pending.pop(key, None)
            self.move(row, "cancelled")
        elif row["state"] in {"claimed", "running"}:
            self.move(row, "cancellation_requested")
            proc = self.active.get(key)
            if proc is not None:
                proc.stdin.close()
        return row

    def tick(self):
        for row in list(self.rows):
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
                terminal = state.get(code, "interrupted")
                db.transition_task(self.conn, key, terminal, exit_code=code)
        self._refresh()
        # A previous supervisor's worker may still be draining its process
        # group. Keep unstarted work queued until ownership is available.
        # The worker acquires the actual lock again before launching.
        busy = []
        if not self.stopping and len(self.active) < self.limit:
            for cwd in {req["cwd"] for req in self.pending.values()}:
                try:
                    with workspace_lock(cwd):
                        pass
                except LockBusy:
                    busy.append(Path(os.path.realpath(cwd)))
                except (OSError, ValueError, RuntimeError):
                    # Invalid or lost directories must reach worker validation
                    # and become blocked, not stay queued indefinitely.
                    continue
        worker_id = f"supervisor-{os.getpid()}"
        while not self.stopping and len(self.active) < self.limit:
            claimed = db.claim_next_queued_task(
                self.conn,
                worker_id,
                busy_workspaces=(*self.workspaces.values(), *busy),
                in_memory_payloads=self.pending,
            )
            if claimed is None:
                break
            task_row, req = claimed
            key = task_row["id"]
            self.pending.pop(key, None)
            workspace = Path(os.path.realpath(req["cwd"]))
            db.transition_task(self.conn, key, "running", worker_id=worker_id)
            try:
                proc = subprocess.Popen(
                    _module("worker"),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                self.active[key] = proc
                self.workspaces[key] = workspace
                proc.stdin.write(json.dumps(req).encode() + b"\n")
                proc.stdin.flush()
            except OSError:
                if key not in self.active:
                    db.transition_task(self.conn, key, "blocked", worker_id=worker_id)
                else:
                    raise
        self._refresh()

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
        return dict(
            running=True,
            accepting=not self.stopping,
            workers=self.limit,
            active=len(self.active),
            queued=len(self.pending),
            utilization=len(self.active) / self.limit,
            counts=dict(Counter(r["state"] for r in self.rows)),
        )


def snapshot():
    """Read a bounded view. No recovery writes or process control from readers."""
    folder = directory()
    if os.path.lexists(folder / "history.json"):
        legacy_rows = migrations.load_legacy_supervisor_history(folder)
    else:
        legacy_rows = []
    if os.path.lexists(folder / "payloads.json"):
        legacy_payloads = set(migrations.load_legacy_supervisor_payloads(folder))
    else:
        legacy_payloads = set()

    if db.db_path().exists():
        with db.connect(read_only=True) as conn:
            rows = [_format_bg_row(conn, t) for t in db.list_tasks(conn, kind="background")]
            recoverable = set(db.list_durable_payloads(conn))
    elif legacy_rows:
        rows = legacy_rows
        recoverable = legacy_payloads
    else:
        return []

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


def _ensure_private_dirs():
    state_dir = directory().parent
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "posix" and state_dir.stat().st_mode & 0o077:
        os.chmod(state_dir, 0o700)
    directory().mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "posix" and directory().stat().st_mode & 0o077:
        os.chmod(directory(), 0o700)


def serve(workers):
    os.umask(0o077)
    _ensure_private_dirs()
    with endpoint() as address, writer_lock(directory() / "owner.lock"), socket.socket(socket.AF_UNIX) as server:
        queue = Queue(workers)
        if os.path.lexists(address) and not stat.S_ISSOCK(os.lstat(address).st_mode):
            queue.close()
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
            queue.close()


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
        _ensure_private_dirs()
        extra = {"JARVIS_HUB_ALLOW_RUN": "1", "JARVIS_HUB_HOME": str(directory().parent)}
        # The supervisor re-validates the approved OpenJarvis plan binding, which
        # commits to the isolated config content read from this path. Forward it
        # so the background process computes the same binding as the API process.
        if os.environ.get("OPENJARVIS_CONFIG"):
            extra["OPENJARVIS_CONFIG"] = os.environ["OPENJARVIS_CONFIG"]
        env = _clean_env(extra)
        proc = subprocess.Popen(
            _module("supervisor", str(workers)),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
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
    submit.add_argument(
        "--priority", type=int, choices=range(10), default=0,
        help="queue priority from 0 (normal) to 9 (highest); FIFO within each priority",
    )
    submit.add_argument("--cwd", default=os.getcwd())
    submit.add_argument("--approve", action="store_true")
    submit.add_argument(
        "--persist-payload", action="store_true",
        help="explicitly store this approved prompt and working directory until it finishes",
    )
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
    request = dict(
        op="submit",
        approve=True,
        platform=a.platform,
        task=a.task,
        cwd=str(Path(a.cwd).resolve(strict=True)),
        timeout=a.timeout,
        durable=a.persist_payload,
        priority=a.priority,
    )
    request["binding"] = validate(request)[1]
    return rpc(request)


if __name__ == "__main__":
    if (
        os.environ.get("JARVIS_HUB_ALLOW_RUN") != "1"
        or len(sys.argv) != 2
        or sys.argv[1] not in {"1", "2", "3", "4"}
    ):
        sys.exit(2)
    serve(int(sys.argv[1]))
