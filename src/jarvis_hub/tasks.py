"""A bounded, local execution ledger. Task text, paths and command output are never stored."""
from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import stat
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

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
    return default_state_dir() / "tasks.json"


@contextmanager
def execution_lock(task_id):
    # The OS releases this lock if the foreground runner exits unexpectedly.
    path = _path()
    if str(uuid.UUID(task_id)) != task_id:
        raise ValueError("Invalid task ID.")
    with writer_lock(path.parent / "task-locks" / f"{task_id}.lock"):
        yield


def _load():
    try:
        with _path().open("rb") as stream:
            raw = stream.read(256 * 1024 + 1)
        if len(raw) > 256 * 1024:
            raise ValueError("Oversized ledger")
        data = json.loads(raw.decode("utf-8"))
    except FileNotFoundError:
        return {"version": VERSION, "tasks": []}
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError("Task ledger is unreadable. Preserve and inspect tasks.json before repair.") from exc
    if (not isinstance(data, dict) or set(data) != {"version", "tasks"}
            or type(data["version"]) is not int or data["version"] != VERSION
            or not isinstance(data["tasks"], list) or len(data["tasks"]) > MAX_TASKS
            or not all(_valid(t) for t in data["tasks"])
            or len({t["id"] for t in data["tasks"]}) != len(data["tasks"])):
        raise ValueError("Task ledger has an unsupported or invalid format. Preserve it before repair.")
    return data


def _valid(t):
    fields = {"id", "state", "platform", "created_at", "updated_at", "approval_digest", "exit_code"}
    if not isinstance(t, dict) or set(t) != fields:
        return False
    if not all(isinstance(t[k], str) for k in fields - {"exit_code"}):
        return False
    try:
        if str(uuid.UUID(t["id"])) != t["id"]:
            return False
        for key in ("created_at", "updated_at"):
            stamp = datetime.fromisoformat(t[key])
            if stamp.tzinfo != timezone.utc or stamp.isoformat(timespec="seconds") != t[key]:
                return False
    except ValueError:
        return False
    return (t["state"] in (set(TRANSITIONS) | TERMINAL) and t["platform"] in DEFAULT_PROFILES
            and re.fullmatch("[0-9a-f]{64}", t["approval_digest"]) is not None
            and (t["exit_code"] is None or type(t["exit_code"]) is int and t["exit_code"] in (0, 1)))


def _mutate(fn):
    path = _path()
    with writer_lock(path.with_suffix(".lock"), wait=1):
        data = _load()
        value = fn(data["tasks"])
        # Prune oldest terminal records only. Never evict active tasks.
        pruned = []
        while len(data["tasks"]) > MAX_TASKS:
            index = next((i for i, t in enumerate(data["tasks"]) if t["state"] in TERMINAL), None)
            if index is None:
                raise ValueError("Task ledger is full of active tasks. Finish or cancel one first.")
            pruned.append(data["tasks"].pop(index)["id"])
        save_json(path, data)
        for task_id in pruned:
            try:
                cancellation_path(task_id).unlink(missing_ok=True)
                (path.parent / "task-locks" / f"{task_id}.lock").unlink(missing_ok=True)
            except OSError:
                pass  # Windows may still have a completed record's lock open in another reader.
        return value


def binding(task_id, platform, argv, cwd, task, parameters=None):
    payload = json.dumps([task_id, platform, argv, cwd, task, parameters], sort_keys=True)
    return hmac.digest(_APPROVAL_KEY, payload.encode(), "sha256").hex()


@contextmanager
def foreground(*parameters):
    task_id = str(uuid.uuid4())
    recorded = False
    try:
        with execution_lock(task_id):
            record = create(*parameters, task_id=task_id)
            recorded = True
            yield record
    finally:
        if not recorded:
            (_path().parent / "task-locks" / f"{task_id}.lock").unlink(missing_ok=True)


def create(platform, argv, cwd, task, parameters=None, *, task_id=None):
    if platform not in DEFAULT_PROFILES:
        raise ValueError("Unknown task platform.")
    task_id = task_id or str(uuid.uuid4())
    digest = binding(task_id, platform, argv, cwd, task, parameters)
    now = _now()
    item = {"id": task_id, "state": "created", "platform": platform,
            "created_at": now, "updated_at": now, "approval_digest": digest, "exit_code": None}
    def add(rows):
        if not _valid(item) or any(row["id"] == task_id for row in rows):
            raise ValueError("Invalid or duplicate task ID.")
        rows.append(item)

    _mutate(add)
    return task_id, digest


def transition(task_id, state, *, digest=None, exit_code=None):
    def apply(rows):
        item = next((t for t in rows if t["id"] == task_id), None)
        if item is None:
            raise ValueError("Task not found.")
        if state not in TRANSITIONS.get(item["state"], set()):
            raise ValueError(f"Invalid task transition from {item['state']} to {state}.")
        if digest is not None or state in {"approved", "running"}:
            if not hmac.compare_digest(item["approval_digest"], digest or ""):
                raise ValueError("Task parameters changed after approval.")
        item.update(state=state, updated_at=_now(), exit_code=exit_code)
        if not _valid(item):
            raise ValueError("Invalid task record.")
        return dict(item)
    return _mutate(apply)


def _history():
    """Probe ownership while holding the ledger lock. Never wait for a runner."""
    path = _path()
    changed = False
    with writer_lock(path.with_suffix(".lock"), wait=1):
        data = _load()
        for item in data["tasks"]:
            if item["state"] in TERMINAL:
                continue
            try:
                with execution_lock(item["id"]):
                    item.update(state="interrupted", updated_at=_now())
                    changed = True
            except LockBusy:
                continue
        if changed:
            save_json(path, data)
    return data["tasks"]


def cancellation_path(task_id):
    if str(uuid.UUID(task_id)) != task_id:
        raise ValueError("Invalid task ID.")
    return default_state_dir() / "task-locks" / f"{task_id}.cancel"


def request_cancel(task_id):
    """A marker conveys intent. Only the owning process may stop its live child."""
    if not get(task_id):
        return None
    with writer_lock(_path().with_suffix(".lock"), wait=1):
        item = next((r for r in _load()["tasks"] if r["id"] == task_id), None)
        if item and item["state"] not in TERMINAL:
            save_json(cancellation_path(task_id), {"cancel": True})
            item["cancellation_requested"] = True
        return item


def list_tasks():
    return list(reversed(_history()))


def snapshot_tasks():
    """Read task history without persisting recovery transitions."""
    records = json.loads(json.dumps(_load()["tasks"]))
    lock_dir = _path().parent / "task-locks"
    try:
        dir_info = lock_dir.lstat()
        dir_safe = (stat.S_ISDIR(dir_info.st_mode)
                    and (os.name != "posix" or (dir_info.st_uid == os.getuid() and not dir_info.st_mode & 0o077)))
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
            if (not stat.S_ISREG(info.st_mode)
                    or (os.name == "posix" and info.st_uid != os.getuid())):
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
    return list(reversed(records))


def get(task_id):
    return next((t for t in _history() if t["id"] == task_id), None)
