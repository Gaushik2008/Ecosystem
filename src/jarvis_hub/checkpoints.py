"""Metadata-only checkpoints for explicitly approved CLI workflows."""
from __future__ import annotations

import hmac
import json
import os
import secrets
import stat
import sys
import uuid
import copy
import time
from contextlib import contextmanager
from datetime import datetime, timezone

from jarvis_hub.storage import LockBusy, default_state_dir, save_json, writer_lock

MAX_WORKFLOWS = 100
ACTIVE = {"running", "cancelling"}
UNCERTAIN = {"failed", "unknown", "interrupted"}
WORKFLOW_STATES = ACTIVE | UNCERTAIN | {
    "cancelled", "succeeded", "unavailable", "handoff", "local_only", "in_process",
}
STEP_STATES = {
    "planned", "awaiting_approval", "running", "succeeded", "failed", "unknown",
    "interrupted", "cancelled", "unavailable", "handoff", "local_only", "in_process",
}
ROW_FIELDS = {"id", "version", "binding", "created_at", "updated_at", "timeout_per_step", "state", "steps"}
STEP_FIELDS = {"step", "depends_on", "status", "platform", "task_id", "started_at", "finished_at"}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _digest(key, data):
    return hmac.digest(key, json.dumps(data, sort_keys=True).encode(), "sha256").hex()


def _read(path, limit):
    if path.is_symlink():
        raise ValueError("Invalid workflow storage.")
    with path.open("rb") as f:
        raw = f.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Oversized workflow storage.")
    return json.loads(raw)


def _valid_timestamp(value, *, optional=False):
    if optional and value is None:
        return True
    if not isinstance(value, str):
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _validate_rows(rows):
    """Validate authenticated checkpoint structure before recovery or lookup."""
    if not isinstance(rows, list) or len(rows) > MAX_WORKFLOWS:
        raise ValueError("Invalid workflow history.")
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != ROW_FIELDS:
            raise ValueError("Invalid workflow history.")
        wid = row["id"]
        try:
            valid_id = isinstance(wid, str) and str(uuid.UUID(wid)) == wid
        except (ValueError, AttributeError):
            valid_id = False
        binding = row["binding"]
        if (not valid_id or wid in seen or type(row["version"]) is not int or row["version"] != 1
                or not isinstance(binding, str) or len(binding) != 64
                or any(ch not in "0123456789abcdef" for ch in binding)
                or not _valid_timestamp(row["created_at"])
                or not _valid_timestamp(row["updated_at"])
                or type(row["timeout_per_step"]) is not int or row["timeout_per_step"] <= 0
                or row["state"] not in WORKFLOW_STATES
                or not isinstance(row["steps"], list) or not 1 <= len(row["steps"]) <= 5):
            raise ValueError("Invalid workflow history.")
        seen.add(wid)
        count = len(row["steps"])
        for number, step in enumerate(row["steps"], 1):
            if not isinstance(step, dict) or set(step) != STEP_FIELDS:
                raise ValueError("Invalid workflow history.")
            deps = step["depends_on"]
            task_id = step["task_id"]
            platform = step["platform"]
            if (type(step["step"]) is not int or step["step"] != number
                    or not isinstance(deps, list)
                    or any(type(dep) is not int or not 1 <= dep <= count or dep == number for dep in deps)
                    or len(set(deps)) != len(deps)
                    or step["status"] not in STEP_STATES
                    or (platform is not None and (not isinstance(platform, str) or len(platform) > 64))
                    or (task_id is not None and not _is_uuid(task_id))
                    or not _valid_timestamp(step["started_at"], optional=True)
                    or not _valid_timestamp(step["finished_at"], optional=True)):
                raise ValueError("Invalid workflow history.")
        # Reject cycles even if an authenticated record was created by a faulty writer.
        remaining = [set(step["depends_on"]) for step in row["steps"]]
        visited = set()
        while len(visited) < count:
            ready = [i + 1 for i, deps in enumerate(remaining) if i + 1 not in visited and not deps]
            if not ready:
                raise ValueError("Invalid workflow dependency graph.")
            for current in ready:
                visited.add(current)
                for deps in remaining:
                    deps.discard(current)


def _is_uuid(value):
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value
    except (ValueError, AttributeError):
        return False


def _lock_path(wid):
    if not isinstance(wid, str) or str(uuid.UUID(wid)) != wid:
        raise ValueError("Invalid workflow ID.")
    return default_state_dir() / "workflow-locks" / (wid + ".lock")


def _recover(row):
    if row["state"] not in ACTIVE:
        return
    try:
        with writer_lock(_lock_path(row["id"])):
            row["state"] = "interrupted"
            row["updated_at"] = _now()
            for step in row["steps"]:
                if step["status"] in {"running", "awaiting_approval"}:
                    step["status"] = "interrupted" if step["status"] == "running" else "cancelled"
                    step["finished_at"] = row["updated_at"]
    except LockBusy:
        pass


@contextmanager
def _store(*, create=False, recover=True):
    folder = default_state_dir()
    path, keyfile = folder / "workflows.json", folder / "workflows.key"
    with writer_lock(folder / "workflows.lock", wait=1):
        if not path.exists() and not create:
            yield [], None
            return
        try:
            if path.is_symlink() or keyfile.is_symlink():
                raise ValueError
            if not path.exists() and not keyfile.exists():
                save_json(keyfile, secrets.token_hex(32))
            if os.name == "posix" and keyfile.stat().st_mode & 0o077:
                raise ValueError
            key = bytes.fromhex(_read(keyfile, 128))
            if len(key) != 32:
                raise ValueError
            rows = []
            if path.exists():
                obj = _read(path, 512 * 1024)
                rows = obj["workflows"]
                if (obj["version"] != 1 or len(rows) > MAX_WORKFLOWS
                        or not hmac.compare_digest(obj["mac"], _digest(key, [1, rows]))):
                    raise ValueError
                _validate_rows(rows)
        except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
            raise ValueError("Cannot verify workflow history. Preserve workflows.json and workflows.key.") from exc
        original = _digest(key, [1, rows])
        if recover:
            for row in rows:
                _recover(row)
        yield rows, key
        mac = _digest(key, [1, rows])
        if mac != original:
            save_json(path, {"version": 1, "workflows": rows, "mac": mac})


def _observe_owner(row):
    """Mark an abandoned active workflow in a response without writing it back."""
    if row["state"] not in ACTIVE:
        return
    path = _lock_path(row["id"])
    try:
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode)
                or (os.name == "posix" and info.st_uid != os.getuid())):
            raise OSError("Unsafe workflow lock")
        with writer_lock(path):
            row["state"] = "interrupted"
            row["updated_at"] = _now()
            row["recovery_pending"] = True
            for step in row["steps"]:
                if step["status"] in {"running", "awaiting_approval"}:
                    step["status"] = "interrupted" if step["status"] == "running" else "cancelled"
                    step["finished_at"] = row["updated_at"]
    except LockBusy:
        pass
    except FileNotFoundError:
        row["state"] = "interrupted"
        row["updated_at"] = _now()
        row["recovery_pending"] = True
        for step in row["steps"]:
            if step["status"] in {"running", "awaiting_approval"}:
                step["status"] = "interrupted" if step["status"] == "running" else "cancelled"
                step["finished_at"] = row["updated_at"]
    except OSError:
        # Missing trustworthy ownership evidence is not evidence of a live run.
        row["state"] = "interrupted"
        row["updated_at"] = _now()
        row["recovery_pending"] = True


def public_rows(workflow_id=None):
    """Read authenticated workflow metadata without persisting recovery changes."""
    if workflow_id is None and not os.path.lexists(default_state_dir() / "workflows.json"):
        return []
    with _store(recover=False) as (rows, _):
        selected = list(reversed(rows)) if workflow_id is None else [_find(rows, workflow_id)]
        result = []
        for source in selected:
            row = copy.deepcopy(source)
            _observe_owner(row)
            row.pop("binding", None)
            result.append(row)
        return result


def _find(rows, wid):
    for row in rows:
        if row["id"] == wid:
            return row
    raise ValueError("Workflow not found.")


def watch(workflow_id):
    """Stream safe workflow snapshots when authenticated state changes."""
    previous = None
    while True:
        row, = public_rows(workflow_id)
        snapshot = json.dumps(row, sort_keys=True)
        if snapshot != previous:
            print(json.dumps(row), flush=True)
            previous = snapshot
        if row["state"] not in ACTIVE:
            return 0
        time.sleep(0.25)


def _new_step(step):
    return {"step": step.number, "depends_on": list(step.depends_on),
            "status": "planned", "platform": step.proposal.platform, "task_id": None,
            "started_at": None, "finished_at": None}


@contextmanager
def execution(inputs, cwd, steps, timeout, resume, reviewed):
    wid = resume or str(uuid.uuid4())
    if resume is not None:
        with _store() as (rows, _):
            _find(rows, resume)
    registered = False
    try:
        with writer_lock(_lock_path(wid)):
            with _store(create=resume is None) as (rows, key):
                binding = _digest(key, [wid, inputs, os.path.realpath(cwd), timeout])
                if resume is None:
                    if len(rows) == MAX_WORKFLOWS:
                        old = next((r for r in rows if r["state"] not in ACTIVE), None)
                        if old is None:
                            raise ValueError("Workflow history is full of active workflows.")
                        rows.remove(old)
                        _lock_path(old["id"]).unlink(missing_ok=True)
                    row = {"id": wid, "version": 1, "binding": binding, "created_at": _now(),
                           "timeout_per_step": timeout, "steps": [_new_step(s) for s in steps]}
                    rows.append(row)
                else:
                    row = _find(rows, wid)
                    if row["state"] in ACTIVE or row["state"] == "succeeded":
                        raise ValueError("Workflow is active or already completed.")
                    if not hmac.compare_digest(binding, row["binding"]):
                        raise ValueError("Use the original steps, directory and execution limits.")
                    if (len(row["steps"]) != len(steps)
                            or any(saved["depends_on"] != list(step.depends_on)
                                   for saved, step in zip(row["steps"], steps))):
                        raise ValueError("Use the original workflow dependency graph.")
                    for saved, step in zip(row["steps"], steps):
                        if saved["status"] == "succeeded":
                            step.status, step.task_id = "succeeded", saved["task_id"]
                            step.completed_platform = saved["platform"]
                        elif (saved["status"] in UNCERTAIN or
                          (saved["status"] == "cancelled" and saved["started_at"])) and not reviewed:
                            raise ValueError("Inspect prior side effects before using --retry-reviewed.")
                row.update(state="running", updated_at=_now())
            registered = True
            yield wid
    finally:
        if resume is None and not registered:
            _lock_path(wid).unlink(missing_ok=True)


def checkpoint(wid, step, status, task_id=None):
    with _store() as (rows, _):
        row = _find(rows, wid)
        saved = row["steps"][step.number - 1]
        if status in {"awaiting_approval", "running"} and row["state"] == "cancelling":
            if status == "awaiting_approval":
                row.update(state="cancelled", updated_at=_now())
            return False
        if any(row["steps"][dependency - 1]["status"] != "succeeded"
               for dependency in saved["depends_on"]):
            raise ValueError("A prerequisite step has not succeeded.")
        now = row["updated_at"] = _now()
        if status == "awaiting_approval":
            saved.update(_new_step(step))
        if status == "running":
            saved["started_at"] = now
        elif status != "awaiting_approval":
            saved["finished_at"] = now
        saved.update(status=status, task_id=task_id or step.task_id or saved["task_id"],
                     platform=step.proposal.platform)
        if status == "succeeded" and all(item["status"] == "succeeded" for item in row["steps"]):
            row["state"] = "succeeded"
        elif row["state"] == "cancelling":
            row["state"] = "cancelled"
        elif status not in {"awaiting_approval", "running", "succeeded"}:
            row["state"] = status
        return row["state"] != "cancelled"


def register(sub):
    parser = sub.add_parser("workflows", help="inspect or resume local workflow checkpoints")
    commands = parser.add_subparsers(dest="operation", required=True)
    for op in ("list", "show", "watch", "cancel", "resume"):
        action = commands.add_parser(op)
        action.add_argument("--json", action="store_true")
        if op != "list":
            action.add_argument("workflow_id")
        if op == "watch":
            action.description = "stream safe workflow metadata changes as JSON Lines"
        if op == "resume":
            action.add_argument("--cwd", default=os.getcwd())
            action.add_argument("--retry-reviewed", action="store_true",
                                help="allow another attempt after reviewing possible side effects")
            action.add_argument("--depends-on", action="append", metavar="STEP=PREREQUISITES",
                                help="repeat the original 1-based dependency declarations")
            action.add_argument("steps", nargs="+", help="all original steps, in order")


def command(a, launch):
    from jarvis_hub.workflow import workflow
    if a.operation == "resume":
        return workflow(a.steps, a.cwd, execute=True, as_json=a.json, launch=launch,
                        resume=a.workflow_id, reviewed=a.retry_reviewed,
                        dependencies=a.depends_on)
    try:
        if a.operation == "watch":
            return watch(a.workflow_id)
        cancel_task_ids = []
        with _store() as (rows, _):
            result = list(reversed(rows)) if a.operation == "list" else [_find(rows, a.workflow_id)]
            if a.operation == "cancel" and result[0]["state"] == "running":
                result[0].update(state="cancelling", updated_at=_now())
                cancel_task_ids = [step["task_id"] for step in result[0]["steps"]
                                   if step["status"] == "running" and step["task_id"]]
        if cancel_task_ids:
            # Do not hold the workflow lock while requesting task cancellation:
            # the executing workflow records task progress in the reverse order.
            from jarvis_hub import tasks
            for task_id in cancel_task_ids:
                if tasks.request_cancel(task_id) is None:
                    raise ValueError("Active workflow task record is missing; inspect task history.")
        public = [{k: v for k, v in r.items() if k != "binding"} for r in result]
        if a.json or a.operation != "list":
            print(json.dumps(public if a.operation == "list" else public[0], indent=2))
        else:
            for row in public:
                print(row["id"], row["state"], row["updated_at"])
        return 0
    except (OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
