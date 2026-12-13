"""Metadata-only transactional checkpoints for explicitly approved CLI workflows."""
from __future__ import annotations

import copy
import hmac
import json
import os
import secrets
import stat
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from jarvis_hub import db, migrations
from jarvis_hub.storage import LockBusy, default_state_dir, save_json, writer_lock

MAX_WORKFLOWS = 100
ACTIVE = {"running", "cancelling"}
UNCERTAIN = {"failed", "unknown", "interrupted", "completion_uncertain"}
WORKFLOW_STATES = ACTIVE | UNCERTAIN | {
    "cancelled", "succeeded", "unavailable", "handoff", "local_only", "in_process",
}
STEP_STATES = {
    "planned", "awaiting_approval", "running", "succeeded", "failed", "unknown",
    "interrupted", "cancelled", "unavailable", "handoff", "local_only", "in_process",
    "blocked", "skipped", "completion_uncertain",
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


def _load_key(folder, *, create: bool) -> bytes | None:
    keyfile = folder / "workflows.key"
    try:
        if keyfile.is_symlink():
            raise ValueError
        if not keyfile.exists():
            if not create:
                return None
            save_json(keyfile, secrets.token_hex(32))
            if os.name == "posix":
                os.chmod(keyfile, 0o600)
        if os.name == "posix" and keyfile.stat().st_mode & 0o077:
            raise ValueError
        key = bytes.fromhex(_read(keyfile, 128))
        if len(key) != 32:
            raise ValueError
        return key
    except (OSError, ValueError, TypeError) as exc:
        raise ValueError("Cannot verify workflow history. Preserve workflows.json and workflows.key.") from exc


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
    legacy_path = folder / "workflows.json"
    with writer_lock(folder / "workflows.lock", wait=5):
        has_db = db.db_path().exists()
        has_legacy = os.path.lexists(legacy_path)
        if not has_db and not has_legacy and not create:
            yield [], None
            return
        if has_legacy:
            migrations.load_legacy_workflows(folder)
        key = _load_key(folder, create=create or has_db or has_legacy)
        if not has_db and not create:
            rows = migrations.load_legacy_workflows(folder)
            if recover:
                for row in rows:
                    _recover(row)
            yield rows, key
            return
        with db.connect(check_integrity=True) as conn:
            migrations.migrate_legacy_workflows(conn, folder)
            rows = db.list_workflows(conn)
            before = copy.deepcopy(rows)
            if recover:
                for row in rows:
                    _recover(row)
            yield rows, key
            for row in rows:
                prev = next((p for p in before if p["id"] == row["id"]), None)
                if prev is None:
                    db.create_workflow(
                        conn,
                        wid=row["id"],
                        binding=row["binding"],
                        timeout_per_step=row["timeout_per_step"],
                        steps=row["steps"],
                        state=row["state"],
                        max_workflows=MAX_WORKFLOWS,
                        created_at=row["created_at"],
                        updated_at=row["updated_at"],
                    )
                elif prev != row:
                    db.update_workflow_record(conn, row)


def _observe_owner(row):
    """Mark an abandoned active workflow in a response without writing it back."""
    if row["state"] not in ACTIVE:
        return
    path = _lock_path(row["id"])
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or (os.name == "posix" and info.st_uid != os.getuid()):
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
    folder = default_state_dir()
    legacy_path = folder / "workflows.json"
    if os.path.lexists(legacy_path):
        legacy_rows = migrations.load_legacy_workflows(folder)
    else:
        legacy_rows = []

    if db.db_path().exists():
        with db.connect(read_only=True) as conn:
            rows = db.list_workflows(conn)
    elif legacy_rows:
        rows = legacy_rows
    elif workflow_id is None:
        return []
    else:
        raise ValueError("Workflow not found.")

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
    return {
        "step": step.number,
        "depends_on": list(step.depends_on),
        "status": "planned",
        "platform": step.proposal.platform,
        "task_id": None,
        "started_at": None,
        "finished_at": None,
    }


@contextmanager
def execution(
    inputs,
    cwd,
    steps,
    timeout,
    resume,
    reviewed,
    *,
    max_concurrency=1,
    failure_policy="stop_all",
    isolation_mode="exclusive_lock",
    scope_digest=None,
    plan_id=None,
):
    wid = resume or str(uuid.uuid4())
    if resume is not None:
        with _store() as (rows, _):
            _find(rows, resume)
    registered = False
    try:
        with writer_lock(_lock_path(wid)):
            with _store(create=resume is None) as (rows, key):
                binding = _digest(key, [wid, inputs, os.path.realpath(cwd), timeout, scope_digest])
                if resume is None:
                    if len(rows) == MAX_WORKFLOWS:
                        old = next((r for r in rows if r["state"] not in ACTIVE), None)
                        if old is None:
                            raise ValueError("Workflow history is full of active workflows.")
                        _lock_path(old["id"]).unlink(missing_ok=True)
                    row = {
                        "id": wid,
                        "version": 1,
                        "binding": binding,
                        "created_at": _now(),
                        "updated_at": _now(),
                        "timeout_per_step": timeout,
                        "state": "running",
                        "steps": [_new_step(s) for s in steps],
                    }
                    rows.append(row)
                else:
                    row = _find(rows, wid)
                    if row["state"] in ACTIVE or row["state"] == "succeeded":
                        raise ValueError("Workflow is active or already completed.")
                    legacy_binding = _digest(key, [wid, inputs, os.path.realpath(cwd), timeout])
                    if not (hmac.compare_digest(binding, row["binding"])
                            or (scope_digest is None and hmac.compare_digest(legacy_binding, row["binding"]))):
                        raise ValueError("Use the original steps, directory and execution limits.")
                    if (
                        len(row["steps"]) != len(steps)
                        or any(saved["depends_on"] != list(step.depends_on) for saved, step in zip(row["steps"], steps))
                    ):
                        raise ValueError("Use the original workflow dependency graph.")
                    for saved, step in zip(row["steps"], steps):
                        if saved["status"] == "succeeded":
                            step.status, step.task_id = "succeeded", saved["task_id"]
                            step.completed_platform = saved["platform"]
                        elif (
                            saved["status"] in UNCERTAIN
                            or (saved["status"] == "cancelled" and saved["started_at"])
                        ) and not reviewed:
                            raise ValueError("Inspect prior side effects before using --retry-reviewed.")
                    row.update(state="running", updated_at=_now())
            with db.connect() as conn, db.transaction(conn):
                conn.execute(
                    """UPDATE workflows
                       SET max_concurrency = ?, failure_policy = ?, isolation_mode = ?, plan_id = ?
                       WHERE id = ?""",
                    (max_concurrency, failure_policy, isolation_mode, plan_id, wid),
                )
            registered = True
            yield wid
    finally:
        if resume is None and not registered:
            _lock_path(wid).unlink(missing_ok=True)


def is_cancelling(wid) -> bool:
    with db.connect(read_only=True) as conn:
        row = db.get_workflow(conn, wid)
        return row is not None and row["state"] == "cancelling"


def checkpoint(wid, step, status, task_id=None, *, failure_policy="stop_all"):
    with _store() as (rows, _):
        row = _find(rows, wid)
        saved = row["steps"][step.number - 1]
        if status in {"awaiting_approval", "running"} and row["state"] == "cancelling":
            if status == "awaiting_approval" and not any(
                s["status"] in {"running", "awaiting_approval"} and s["step"] != step.number
                for s in row["steps"]
            ):
                row.update(state="cancelled", updated_at=_now())
            return False
        if status in {"awaiting_approval", "running", "succeeded"}:
            if any(row["steps"][dependency - 1]["status"] != "succeeded" for dependency in saved["depends_on"]):
                raise ValueError("A prerequisite step has not succeeded.")
        now = row["updated_at"] = _now()
        if status == "awaiting_approval":
            saved.update(_new_step(step))
        if status == "running":
            saved["started_at"] = now
            saved["finished_at"] = None
        elif status != "awaiting_approval":
            saved["finished_at"] = now
        saved.update(
            status=status,
            task_id=task_id or step.task_id or saved["task_id"],
            platform=step.proposal.platform,
        )
        other_active = any(
            s["status"] in {"running", "awaiting_approval"} and s["step"] != step.number
            for s in row["steps"]
        )
        if status == "succeeded" and all(item["status"] == "succeeded" for item in row["steps"]):
            row["state"] = "succeeded"
        elif row["state"] == "cancelling":
            if not other_active:
                row["state"] = "cancelled"
        elif status not in {"awaiting_approval", "running", "succeeded"}:
            if failure_policy == "stop_all" or not other_active:
                row["state"] = status
        return row["state"] not in {"cancelled", "cancelling"}


def finalize(wid, state=None):
    with _store() as (rows, _):
        row = _find(rows, wid)
        if row["state"] not in ACTIVE:
            return row["state"]
        statuses = [s["status"] for s in row["steps"]]
        if state is not None:
            row["state"] = state
        elif all(st == "succeeded" for st in statuses):
            row["state"] = "succeeded"
        elif row["state"] == "cancelling" or "cancelled" in statuses:
            row["state"] = "cancelled"
        elif "completion_uncertain" in statuses:
            row["state"] = "completion_uncertain"
        elif "interrupted" in statuses:
            row["state"] = "interrupted"
        else:
            row["state"] = "failed"
        row["updated_at"] = _now()
        return row["state"]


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
            action.add_argument(
                "--retry-reviewed", action="store_true",
                help="allow another attempt after reviewing possible side effects",
            )
            action.add_argument(
                "--depends-on", action="append", metavar="STEP=PREREQUISITES",
                help="repeat the original 1-based dependency declarations",
            )
            action.add_argument("--workers", type=int, choices=range(1, 5), default=1)
            action.add_argument("--failure-policy", choices=["stop_all", "block_dependents", "continue_independent"],
                                default="stop_all")
            action.add_argument("--isolation", choices=["exclusive_lock", "worktree"], default="exclusive_lock")
            action.add_argument("--step-cwd", action="append", metavar="STEP=PATH")
            action.add_argument("--approve-scope", action="store_true")
            action.add_argument("--yes", action="store_true")
            action.add_argument("steps", nargs="+", help="all original steps, in order")


def command(a, launch):
    from jarvis_hub.workflow import workflow
    if a.operation == "resume":
        return workflow(
            a.steps, a.cwd, execute=True, as_json=a.json, launch=launch,
            resume=a.workflow_id, reviewed=a.retry_reviewed, dependencies=a.depends_on,
            workers=a.workers, failure_policy=a.failure_policy, isolation_mode=a.isolation,
            step_cwds=a.step_cwd, approve_scope=a.approve_scope, yes=a.yes,
        )
    try:
        if a.operation == "watch":
            return watch(a.workflow_id)
        cancel_task_ids = []
        with _store() as (rows, _):
            result = list(reversed(rows)) if a.operation == "list" else [_find(rows, a.workflow_id)]
            if a.operation == "cancel" and result[0]["state"] == "running":
                result[0].update(state="cancelling", updated_at=_now())
                cancel_task_ids = [
                    step["task_id"] for step in result[0]["steps"]
                    if step["status"] == "running" and step["task_id"]
                ]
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
