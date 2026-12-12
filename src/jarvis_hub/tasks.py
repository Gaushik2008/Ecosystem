"""A bounded, local execution ledger. Task text, paths and command output are never stored."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import json
import uuid
from datetime import datetime, timezone

from jarvis_hub.storage import default_state_dir, save_json, writer_lock

VERSION = 1
MAX_TASKS = 200
_APPROVAL_KEY = secrets.token_bytes(32)
TERMINAL = {"succeeded", "failed", "cancelled", "interrupted"}
TRANSITIONS = {
    "created": {"awaiting_approval", "cancelled"},
    "awaiting_approval": {"approved", "cancelled"},
    "approved": {"running", "cancelled"},
    "running": {"succeeded", "failed", "interrupted"},
}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _path():
    return default_state_dir() / "tasks.json"


def _load():
    try:
        data=json.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"version": VERSION, "tasks": []}
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError("Task ledger is unreadable. Preserve and inspect tasks.json before repair.") from exc
    if (not isinstance(data, dict) or data.get("version") != VERSION or not isinstance(data.get("tasks"), list)
            or len(data["tasks"]) > MAX_TASKS or any(not _valid(t) for t in data["tasks"])):
        raise ValueError("Task ledger has an unsupported or invalid format. Preserve it before repair.")
    return data


def _valid(t):
    return (isinstance(t, dict) and set(t) == {"id", "state", "platform", "created_at", "updated_at", "approval_digest", "exit_code"}
            and isinstance(t.get("id"), str) and len(t["id"]) == 36
            and t.get("state") in (set(TRANSITIONS) | TERMINAL) and isinstance(t.get("platform"), str)
            and isinstance(t.get("created_at"), str) and isinstance(t.get("updated_at"), str)
            and isinstance(t.get("approval_digest"), str) and len(t["approval_digest"]) == 64
            and (t.get("exit_code") is None or type(t["exit_code"]) is int))


def _mutate(fn):
    path=_path()
    with writer_lock(path.with_suffix(".lock")):
        data=_load()
        value=fn(data["tasks"])
        # Prune oldest terminal records only. Never evict active tasks.
        while len(data["tasks"]) > MAX_TASKS:
            index=next((i for i,t in enumerate(data["tasks"]) if t["state"] in TERMINAL), None)
            if index is None:
                raise ValueError("Task ledger is full of active tasks. Finish or cancel one first.")
            data["tasks"].pop(index)
        save_json(path, data)
        return value


def create(platform, argv, cwd, task):
    digest=hmac.new(_APPROVAL_KEY, json.dumps([secrets.token_hex(16), platform, argv, cwd, task], ensure_ascii=False,
                                     separators=(",", ":")).encode(), hashlib.sha256).hexdigest()
    now=_now()
    item={"id": str(uuid.uuid4()), "state":"created", "platform":platform,
          "created_at":now,"updated_at":now,"approval_digest":digest,"exit_code":None}
    def add(rows):
        if len(rows)>=MAX_TASKS:
            index=next((i for i,t in enumerate(rows) if t["state"] in TERMINAL),None)
            if index is None: raise ValueError("Task ledger is full of active tasks.")
            rows.pop(index)
        rows.append(item)
    _mutate(add)
    return item["id"], digest


def transition(task_id, state, *, digest=None, exit_code=None):
    def apply(rows):
        item=next((t for t in rows if t["id"]==task_id),None)
        if item is None: raise ValueError("Task not found.")
        if digest is not None and item["approval_digest"] != digest:
            raise ValueError("Task parameters changed after approval.")
        if state not in TRANSITIONS.get(item["state"], set()):
            raise ValueError(f"Invalid task transition from {item['state']} to {state}.")
        item["state"]=state; item["updated_at"]=_now()
        if exit_code is not None: item["exit_code"]=int(exit_code)
        return dict(item)
    return _mutate(apply)


def recover():
    """A process restart cannot resume side effects. Mark them interrupted for review."""
    def apply(rows):
        changed=[]
        for item in rows:
            if item["state"] in {"approved", "running"}:
                item["state"]="interrupted"; item["updated_at"]=_now()
                changed.append(item["id"])
        return changed
    return _mutate(apply)


def list_tasks():
    recover()
    return list(reversed(_load()["tasks"]))


def get(task_id):
    recover()
    return next((t for t in _load()["tasks"] if t["id"]==task_id),None)
