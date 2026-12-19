"""A bounded, local transactional execution ledger. Task text, paths and output are never stored."""
from __future__ import annotations

import hmac
import json
import os
import secrets
import stat
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from jarvis_hub import db, migrations
from jarvis_hub.profiles import DEFAULT_PROFILES
from jarvis_hub.storage import LockBusy, default_state_dir, save_json, writer_lock

VERSION = 1
MAX_TASKS = 200
_APPROVAL_KEY = secrets.token_bytes(32)
TERMINAL = {"succeeded", "failed", "cancelled", "interrupted"}
TRANSITIONS = {
    "created": {"awaiting_approval", "cancelled", "interrupted"},
    "awaiting_approval": {"approved", "cancelled", "interrupted"},
    "approved": {"running", "cancelled", "interrupted"},
    "running": {"succeeded", "failed", "interrupted", "cancelled"},
}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _path():
    return db.db_path()


def _legacy_path():
    return default_state_dir() / "tasks.json"


def _format_row(conn, row: dict) -> dict:
    return {
        "id": row["id"],
        "state": row["state"],
        "platform": row["platform"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "exit_code": row["exit_code"],
    }


@contextmanager
def execution_lock(task_id):
    # The OS releases this lock if the foreground runner exits unexpectedly.
    base = default_state_dir()
    if str(uuid.UUID(task_id)) != task_id:
        raise ValueError("Invalid task ID.")
    with writer_lock(base / "task-locks" / f"{task_id}.lock"):
        yield


def binding(task_id, platform, argv, cwd, task, parameters=None):
    payload = json.dumps([task_id, platform, argv, cwd, task, parameters], sort_keys=True)
    return hmac.digest(_APPROVAL_KEY, payload.encode(), "sha256").hex()


@contextmanager
def foreground(*parameters, task_id=None):
    task_id = task_id or str(uuid.uuid4())
    recorded = False
    try:
        with execution_lock(task_id):
            record = create(*parameters, task_id=task_id)
            recorded = True
            yield record
    finally:
        if not recorded:
            (default_state_dir() / "task-locks" / f"{task_id}.lock").unlink(missing_ok=True)


def create(platform, argv, cwd, task, parameters=None, *, task_id=None):
    if platform not in DEFAULT_PROFILES:
        raise ValueError("Unknown task platform.")
    task_id = task_id or str(uuid.uuid4())
    if str(uuid.UUID(task_id)) != task_id:
        raise ValueError("Invalid or duplicate task ID.")
    digest = binding(task_id, platform, argv, cwd, task, parameters)
    with db.connect() as conn:
        migrations.migrate_legacy_tasks(conn)
        if db.get_task(conn, task_id) is not None:
            raise ValueError("Invalid or duplicate task ID.")
        _, pruned = db.create_task(
            conn,
            task_id=task_id,
            kind="foreground",
            platform=platform,
            state="created",
            digest=digest,
            timeout=600,
            max_tasks=MAX_TASKS,
        )
    lock_dir = default_state_dir() / "task-locks"
    for old_id in pruned:
        try:
            cancellation_path(old_id).unlink(missing_ok=True)
            (lock_dir / f"{old_id}.lock").unlink(missing_ok=True)
        except OSError:
            pass  # Windows may still have a completed record's lock open in another reader.
    return task_id, digest


def record_retry(task_id, attempt, delay):
    with db.connect() as conn, db.transaction(conn):
        db.record_event(conn, "task", task_id, "retry", state="workspace_busy",
                        detail={"retry": attempt, "delay_ms": round(delay * 1000)})


def record_provider_failover(task_id, source, target, state):
    with db.connect() as conn, db.transaction(conn):
        db.record_event(conn, "task", task_id, "provider_failover", state=state,
                        detail={"from": source, "to": target, "reason": "provider_unavailable"})


def transition(task_id, state, *, digest=None, exit_code=None, failure_class=None, verification=None,
               platform=None):
    if exit_code is not None and (type(exit_code) is not int or exit_code not in (0, 1)):
        raise ValueError("Invalid task exit code.")
    with db.connect() as conn:
        migrations.migrate_legacy_tasks(conn)
        current = db.get_task(conn, task_id)
        if current is None or current["kind"] != "foreground":
            raise ValueError("Task not found.")
        if state not in TRANSITIONS.get(current["state"], set()):
            raise ValueError(f"Invalid task transition from {current['state']} to {state}.")
        updated = db.transition_task(
            conn,
            task_id,
            state,
            expected_digest=digest,
            require_digest=(digest is not None or state in {"approved", "running"}),
            exit_code=exit_code,
            failure_class=failure_class,
            platform=platform,
            verification=verification,
        )
        return _format_row(conn, updated)


def _history():
    """Probe ownership while syncing any abandoned foreground runs."""
    if not _path().exists() and not os.path.lexists(_legacy_path()):
        return []
    with db.connect() as conn:
        migrations.migrate_legacy_tasks(conn)
        rows = db.list_tasks(conn, kind="foreground")
        result = []
        for row in rows:
            if row["state"] not in TERMINAL:
                try:
                    with execution_lock(row["id"]):
                        # The owner may have finished and released the lock since the scan.
                        row = db.get_task(conn, row["id"])
                        if row is None or row["kind"] != "foreground":
                            continue
                        if row["state"] not in TERMINAL:
                            row = db.transition_task(conn, row["id"], "interrupted", exit_code=row["exit_code"])
                except LockBusy:
                    pass
            result.append(_format_row(conn, row))
        return result


def cancellation_path(task_id):
    if str(uuid.UUID(task_id)) != task_id:
        raise ValueError("Invalid task ID.")
    return default_state_dir() / "task-locks" / f"{task_id}.cancel"


def request_cancel(task_id):
    """A marker conveys intent. Only the owning process may stop its live child."""
    item = get(task_id)
    if not item:
        return None
    if item["state"] not in TERMINAL:
        save_json(cancellation_path(task_id), {"cancel": True})
        with db.connect() as conn, db.transaction(conn):
            db.record_event(conn, "task", task_id, "cancellation_requested", state=item["state"])
        item = dict(item)
        item["cancellation_requested"] = True
    return item


def list_tasks():
    return list(reversed(_history()))


def snapshot_tasks():
    """Read task history without persisting recovery transitions."""
    legacy = migrations.load_legacy_tasks(_legacy_path()) if os.path.lexists(_legacy_path()) else []
    if not _path().exists():
        for item in legacy:
            item.pop("approval_digest", None)
        _observe_owners(legacy)
        return list(reversed(legacy))

    with db.connect(read_only=True) as conn:
        records = [_format_row(conn, row) for row in db.list_tasks(conn, kind="foreground")]
        _observe_owners(records)
        result = []
        for item in reversed(records):
            if item.get("recovery_pending"):
                # A free or missing lock can also mean completion followed by pruning.
                current = db.get_task(conn, item["id"])
                if current is None or current["kind"] != "foreground":
                    continue
                if current["state"] in TERMINAL:
                    item = _format_row(conn, current)
            result.append(item)
        return result


def _observe_owners(records):
    lock_dir = default_state_dir() / "task-locks"
    try:
        dir_info = lock_dir.lstat()
        dir_safe = (
            stat.S_ISDIR(dir_info.st_mode)
            and (os.name != "posix" or (dir_info.st_uid == os.getuid() and not dir_info.st_mode & 0o077))
        )
    except OSError:
        dir_safe = False
    for item in records:
        if item["state"] in TERMINAL:
            continue
        lock_path = lock_dir / f"{item['id']}.lock"
        try:
            if not dir_safe:
                item["ownership_unverified"] = True
                continue
            info = lock_path.lstat()
            if not stat.S_ISREG(info.st_mode) or (os.name == "posix" and info.st_uid != os.getuid()):
                item["ownership_unverified"] = True
                continue
            with writer_lock(lock_path):
                item.update(state="interrupted", updated_at=_now(), recovery_pending=True)
        except LockBusy:
            continue
        except FileNotFoundError:
            item.update(state="interrupted", updated_at=_now(), recovery_pending=True)
        except OSError:
            item["ownership_unverified"] = True


def get(task_id):
    return next((t for t in _history() if t["id"] == task_id), None)
