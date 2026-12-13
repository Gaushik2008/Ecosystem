"""Metadata-only checkpoints for explicitly approved CLI workflows."""
from __future__ import annotations

import hmac
import json
import os
import secrets
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from jarvis_hub.storage import LockBusy, default_state_dir, save_json, writer_lock

MAX_WORKFLOWS = 100
ACTIVE = {"running", "cancelling"}
UNCERTAIN = {"failed", "unknown", "interrupted"}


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
def _store(*, create=False):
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
        except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
            raise ValueError("Cannot verify workflow history. Preserve workflows.json and workflows.key.") from exc
        original = _digest(key, [1, rows])
        for row in rows:
            _recover(row)
        yield rows, key
        mac = _digest(key, [1, rows])
        if mac != original:
            save_json(path, {"version": 1, "workflows": rows, "mac": mac})


def _find(rows, wid):
    for row in rows:
        if row["id"] == wid:
            return row
    raise ValueError("Workflow not found.")


def _new_step(step):
    return {"step": step.number, "depends_on": [step.number - 1] if step.number > 1 else [],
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
        if any(s["status"] != "succeeded" for s in row["steps"][:step.number - 1]):
            raise ValueError("An earlier step has not succeeded.")
        now = row["updated_at"] = _now()
        if status == "awaiting_approval":
            saved.update(_new_step(step))
        if status == "running":
            saved["started_at"] = now
        elif status != "awaiting_approval":
            saved["finished_at"] = now
        saved.update(status=status, task_id=task_id or step.task_id or saved["task_id"],
                     platform=step.proposal.platform)
        if status == "succeeded" and step.number == len(row["steps"]):
            row["state"] = "succeeded"
        elif row["state"] == "cancelling":
            row["state"] = "cancelled"
        elif status not in {"awaiting_approval", "running", "succeeded"}:
            row["state"] = status
        return row["state"] != "cancelled"


def register(sub):
    parser = sub.add_parser("workflows", help="inspect or resume local workflow checkpoints")
    commands = parser.add_subparsers(dest="operation", required=True)
    for op in ("list", "show", "cancel", "resume"):
        action = commands.add_parser(op)
        action.add_argument("--json", action="store_true")
        if op != "list":
            action.add_argument("workflow_id")
        if op == "resume":
            action.add_argument("--cwd", default=os.getcwd())
            action.add_argument("--retry-reviewed", action="store_true",
                                help="allow another attempt after reviewing possible side effects")
            action.add_argument("steps", nargs="+", help="all original steps, in order")


def command(a, launch):
    from jarvis_hub.workflow import workflow
    if a.operation == "resume":
        return workflow(a.steps, a.cwd, execute=True, as_json=a.json, launch=launch,
                        resume=a.workflow_id, reviewed=a.retry_reviewed)
    try:
        with _store() as (rows, _):
            result = list(reversed(rows)) if a.operation == "list" else [_find(rows, a.workflow_id)]
            if a.operation == "cancel" and result[0]["state"] == "running":
                result[0].update(state="cancelling", updated_at=_now())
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
