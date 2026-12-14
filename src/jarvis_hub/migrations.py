"""Safe, idempotent validation and migration of legacy JSON state into SQLite."""
from __future__ import annotations

import hmac
import json
import math
import os
import re
import sqlite3
import stat
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from jarvis_hub import db
from jarvis_hub.profiles import DEFAULT_PROFILES
from jarvis_hub.storage import LockBusy, default_state_dir, writer_lock

LEGACY_TASK_STATES = {"created", "awaiting_approval", "approved", "running", "succeeded", "failed", "cancelled", "interrupted"}
LEGACY_SUP_ACTIVE = {"queued", "running", "cancellation_requested"}
LEGACY_SUP_EDGES = {
    "queued": {"running", "cancelled", "blocked"},
    "running": {"succeeded", "failed", "timed_out", "interrupted", "blocked", "cancellation_requested"},
    "cancellation_requested": {"cancelled", "interrupted", "failed", "succeeded", "timed_out", "blocked"},
}
LEGACY_SUP_STATES = set.union(*LEGACY_SUP_EDGES.values(), LEGACY_SUP_ACTIVE)
LEGACY_WF_ACTIVE = {"running", "cancelling"}
LEGACY_WF_STATES = LEGACY_WF_ACTIVE | {
    "failed", "unknown", "interrupted", "cancelled", "succeeded",
    "unavailable", "handoff", "local_only", "in_process",
}
LEGACY_STEP_STATES = {
    "planned", "awaiting_approval", "running", "succeeded", "failed", "unknown",
    "interrupted", "cancelled", "unavailable", "handoff", "local_only", "in_process",
}


def _is_uuid(value: Any) -> bool:
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value
    except (ValueError, AttributeError):
        return False


def _valid_legacy_task(t: Any) -> bool:
    fields = {"id", "state", "platform", "created_at", "updated_at", "approval_digest", "exit_code"}
    if not isinstance(t, dict) or set(t) != fields:
        return False
    if not all(isinstance(t[k], str) for k in fields - {"exit_code"}):
        return False
    try:
        if not _is_uuid(t["id"]):
            return False
        for key in ("created_at", "updated_at"):
            stamp = datetime.fromisoformat(t[key])
            if stamp.tzinfo != timezone.utc or stamp.isoformat(timespec="seconds") != t[key]:
                return False
    except ValueError:
        return False
    return (
        t["state"] in LEGACY_TASK_STATES
        and t["platform"] in DEFAULT_PROFILES
        and re.fullmatch("[0-9a-f]{64}", t["approval_digest"]) is not None
        and (t["exit_code"] is None or (type(t["exit_code"]) is int and t["exit_code"] in (0, 1)))
    )


def load_legacy_tasks(path: Path) -> list[dict[str, Any]]:
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("Invalid task ledger file")
        with path.open("rb") as stream:
            raw = stream.read(256 * 1024 + 1)
        if len(raw) > 256 * 1024:
            raise ValueError("Oversized ledger")
        data = json.loads(raw.decode("utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError("Task ledger is unreadable. Preserve and inspect tasks.json before repair.") from exc
    if (
        not isinstance(data, dict)
        or set(data) != {"version", "tasks"}
        or type(data["version"]) is not int
        or data["version"] != 1
        or not isinstance(data["tasks"], list)
        or len(data["tasks"]) > db.MAX_FOREGROUND_TASKS
        or not all(_valid_legacy_task(t) for t in data["tasks"])
        or len({t["id"] for t in data["tasks"]}) != len(data["tasks"])
    ):
        raise ValueError("Task ledger has an unsupported or invalid format. Preserve it before repair.")
    return data["tasks"]


def migrate_legacy_tasks(conn: sqlite3.Connection, state_dir: Path | None = None) -> int:
    base = (state_dir or default_state_dir()).expanduser().absolute()
    path = base / "tasks.json"
    if not os.path.lexists(path):
        return 0
    rows = load_legacy_tasks(path)
    fp = db.file_fingerprint(path)
    if db.get_legacy_import(conn, "tasks.json") == fp:
        return 0
    imported = 0
    with db.transaction(conn):
        for item in rows:
            if db.get_task(conn, item["id"]) is not None:
                continue
            state = item["state"]
            if state not in db.TASK_TERMINAL:
                # Never auto-replay unowned legacy active tasks.
                lock_path = base / "task-locks" / f"{item['id']}.lock"
                active = False
                if lock_path.exists():
                    try:
                        with writer_lock(lock_path):
                            active = False
                    except LockBusy:
                        active = True
                if not active:
                    state = "interrupted"
            c_ts = datetime.fromisoformat(item["created_at"]).timestamp()
            u_ts = datetime.fromisoformat(item["updated_at"]).timestamp()
            conn.execute(
                """INSERT INTO tasks
                   (id, kind, platform, state, priority, timeout, exit_code, worker_id,
                    workflow_id, step_number, created_at, updated_at, created_ts, updated_ts)
                   VALUES (?, 'foreground', ?, ?, 0, 600, ?, NULL, NULL, NULL, ?, ?, ?, ?)""",
                (item["id"], item["platform"], state, item["exit_code"],
                 item["created_at"], item["updated_at"], c_ts, u_ts),
            )
            conn.execute(
                """INSERT OR IGNORE INTO approval_bindings
                   (target_type, target_id, digest, scope_json, created_at)
                   VALUES ('task', ?, ?, NULL, ?)""",
                (item["id"], item["approval_digest"], item["created_at"]),
            )
            db.record_event(conn, "migration", item["id"], "legacy_import", state=state, now_ts=u_ts)
            imported += 1
        db.mark_legacy_import(conn, "tasks.json", fp)
    return imported


def _check_private_regular(folder: Path, path: Path, err_msg: str) -> bytes:
    try:
        folder_info = folder.lstat()
        if (
            not stat.S_ISDIR(folder_info.st_mode)
            or (os.name == "posix" and (folder_info.st_uid != os.getuid() or folder_info.st_mode & 0o077))
        ):
            raise ValueError
        info = path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or (os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077))
        ):
            raise ValueError
        with path.open("rb") as f:
            return f.read(512 * 1024 + 1)
    except FileNotFoundError:
        raise
    except (OSError, ValueError) as exc:
        raise ValueError(err_msg) from exc


def load_legacy_supervisor_history(folder: Path) -> list[dict[str, Any]]:
    path = folder / "history.json"
    err = "Invalid supervisor history. Preserve history.json for review."
    try:
        raw = _check_private_regular(folder, path, err)
    except FileNotFoundError:
        return []
    try:
        if len(raw) > 512 * 1024:
            raise ValueError
        data = json.loads(raw)
        rows = data["tasks"]
        version = data["version"]
        if (
            set(data) != {"version", "tasks"}
            or type(data["version"]) is not int
            or version not in {1, 2}
            or not isinstance(rows, list)
            or len(rows) > 200
        ):
            raise ValueError
        for r in rows:
            fields = {"id", "platform", "state", "created_at", "updated_at", "events", "timeout"}
            if version == 2:
                fields.add("priority")
            if set(r) != fields:
                raise ValueError
            if version == 1:
                r["priority"] = 0
            if (
                not _is_uuid(r["id"])
                or r["platform"] not in DEFAULT_PROFILES
                or r["state"] not in LEGACY_SUP_STATES
                or type(r["timeout"]) is not int
                or type(r["priority"]) is not int
                or not 0 <= r["priority"] <= 9
                or not 1 <= r["timeout"] <= 3600
                or not isinstance(r["events"], list)
                or not 3 <= len(r["events"]) <= 6
                or any(type(r[key]) is not float or not math.isfinite(r[key]) for key in ("created_at", "updated_at"))
            ):
                raise ValueError
            for event in r["events"]:
                if (
                    set(event) != {"state", "at"}
                    or type(event["at"]) is not float
                    or not math.isfinite(event["at"])
                    or event["state"] not in LEGACY_SUP_STATES | {"submitted", "approved"}
                ):
                    raise ValueError
            states = [e["state"] for e in r["events"]]
            if (
                states[:3] != ["submitted", "approved", "queued"]
                or states[-1] != r["state"]
                or any(b not in LEGACY_SUP_EDGES.get(a, ()) for a, b in zip(states[2:], states[3:]))
            ):
                raise ValueError
        if len({r["id"] for r in rows}) != len(rows):
            raise ValueError
        return rows
    except (TypeError, AttributeError, KeyError, ValueError, RecursionError) as exc:
        raise ValueError(err) from exc


def load_legacy_supervisor_payloads(folder: Path) -> dict[str, dict[str, Any]]:
    path = folder / "payloads.json"
    err = "Invalid durable queue payloads. Preserve payloads.json for review."
    try:
        raw = _check_private_regular(folder, path, err)
    except FileNotFoundError:
        return {}
    try:
        if len(raw) > 256 * 1024:
            raise ValueError
        data = json.loads(raw)
        values = data["payloads"]
        version = data["version"]
        if (
            set(data) != {"version", "payloads"}
            or type(version) is not int
            or version not in {1, 2}
            or not isinstance(values, dict)
            or len(values) > 32
        ):
            raise ValueError
        for task_id, req in values.items():
            old_fields = {"op", "platform", "approve", "task", "cwd", "timeout", "binding", "durable"}
            fields = old_fields | {"priority"}
            if version == 1:
                if not isinstance(req, dict) or set(req) != old_fields:
                    raise ValueError
                req["priority"] = 0
            if (
                not _is_uuid(task_id)
                or not isinstance(req, dict)
                or set(req) != fields
                or req["op"] != "submit"
                or req["platform"] not in DEFAULT_PROFILES
                or req["approve"] is not True
                or req["durable"] is not True
                or type(req["priority"]) is not int
                or not 0 <= req["priority"] <= 9
                or not isinstance(req["task"], str)
                or not 1 <= len(req["task"]) <= 4096
                or not req["task"].strip()
                or not req["task"].isprintable()
                or not isinstance(req["cwd"], str)
                or not os.path.isabs(req["cwd"])
                or type(req["timeout"]) is not int
                or not 1 <= req["timeout"] <= 3600
                or not isinstance(req["binding"], str)
                or len(req["binding"]) != 64
            ):
                raise ValueError
        return values
    except (TypeError, AttributeError, KeyError, ValueError, RecursionError) as exc:
        raise ValueError(err) from exc


def migrate_legacy_supervisor(conn: sqlite3.Connection, folder: Path) -> int:
    history_path = folder / "history.json"
    payload_path = folder / "payloads.json"
    has_h = os.path.lexists(history_path)
    has_p = os.path.lexists(payload_path)
    if not has_h and not has_p:
        return 0
    rows = load_legacy_supervisor_history(folder) if has_h else []
    payloads = load_legacy_supervisor_payloads(folder) if has_p else {}
    h_fp = db.file_fingerprint(history_path) if has_h else "none"
    p_fp = db.file_fingerprint(payload_path) if has_p else "none"
    combined = f"{h_fp}:{p_fp}"
    if db.get_legacy_import(conn, "supervisor") == combined:
        return 0
    imported = 0
    with db.transaction(conn):
        for r in rows:
            tid = r["id"]
            if db.get_task(conn, tid) is not None:
                continue
            state = r["state"]
            payload = payloads.get(tid)
            if state == "queued" and payload is None:
                state = "blocked"
            elif state in {"running", "cancellation_requested"}:
                state = "interrupted"
            c_iso = datetime.fromtimestamp(r["created_at"], tz=timezone.utc).isoformat(timespec="seconds")
            u_iso = datetime.fromtimestamp(r["updated_at"], tz=timezone.utc).isoformat(timespec="seconds")
            conn.execute(
                """INSERT INTO tasks
                   (id, kind, platform, state, priority, timeout, exit_code, worker_id,
                    workflow_id, step_number, created_at, updated_at, created_ts, updated_ts)
                   VALUES (?, 'background', ?, ?, ?, ?, NULL, NULL, NULL, NULL, ?, ?, ?, ?)""",
                (tid, r["platform"], state, r["priority"], r["timeout"],
                 c_iso, u_iso, r["created_at"], r["updated_at"]),
            )
            binding_digest = payload["binding"] if payload else ("0" * 64)
            conn.execute(
                """INSERT OR IGNORE INTO approval_bindings
                   (target_type, target_id, digest, scope_json, created_at)
                   VALUES ('task', ?, ?, NULL, ?)""",
                (tid, binding_digest, c_iso),
            )
            if state == "queued" and payload is not None:
                conn.execute(
                    """INSERT OR IGNORE INTO task_payloads (task_id, durable, payload_json, created_at)
                       VALUES (?, 1, ?, ?)""",
                    (tid, json.dumps(payload, sort_keys=True), c_iso),
                )
            for ev in r["events"]:
                db.record_event(conn, "task", tid, "state", state=ev["state"], now_ts=ev["at"])
            if state != r["state"]:
                db.record_event(conn, "task", tid, "recovery", state=state, now_ts=r["updated_at"])
            imported += 1
        db.mark_legacy_import(conn, "supervisor", combined)
    return imported


def _valid_timestamp(value: Any, *, optional: bool = False) -> bool:
    if optional and value is None:
        return True
    if not isinstance(value, str):
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def validate_legacy_workflow_rows(rows: Any) -> None:
    if not isinstance(rows, list) or len(rows) > db.MAX_WORKFLOWS:
        raise ValueError("Invalid workflow history.")
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {
            "id", "version", "binding", "created_at", "updated_at", "timeout_per_step", "state", "steps"
        }:
            raise ValueError("Invalid workflow history.")
        wid = row["id"]
        binding = row["binding"]
        if (
            not _is_uuid(wid)
            or wid in seen
            or type(row["version"]) is not int
            or row["version"] != 1
            or not isinstance(binding, str)
            or len(binding) != 64
            or any(ch not in "0123456789abcdef" for ch in binding)
            or not _valid_timestamp(row["created_at"])
            or not _valid_timestamp(row["updated_at"])
            or type(row["timeout_per_step"]) is not int
            or row["timeout_per_step"] <= 0
            or row["state"] not in LEGACY_WF_STATES
            or not isinstance(row["steps"], list)
            or not 1 <= len(row["steps"]) <= 5
        ):
            raise ValueError("Invalid workflow history.")
        seen.add(wid)
        count = len(row["steps"])
        for number, step in enumerate(row["steps"], 1):
            if not isinstance(step, dict) or set(step) != {
                "step", "depends_on", "status", "platform", "task_id", "started_at", "finished_at"
            }:
                raise ValueError("Invalid workflow history.")
            deps = step["depends_on"]
            task_id = step["task_id"]
            platform = step["platform"]
            if (
                type(step["step"]) is not int
                or step["step"] != number
                or not isinstance(deps, list)
                or any(type(dep) is not int or not 1 <= dep <= count or dep == number for dep in deps)
                or len(set(deps)) != len(deps)
                or step["status"] not in LEGACY_STEP_STATES
                or (platform is not None and (not isinstance(platform, str) or len(platform) > 64))
                or (task_id is not None and not _is_uuid(task_id))
                or not _valid_timestamp(step["started_at"], optional=True)
                or not _valid_timestamp(step["finished_at"], optional=True)
            ):
                raise ValueError("Invalid workflow history.")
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


def _read_bounded_json(path: Path, limit: int) -> Any:
    if path.is_symlink():
        raise ValueError("Invalid workflow storage.")
    with path.open("rb") as f:
        raw = f.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Oversized workflow storage.")
    return json.loads(raw)


def load_legacy_workflows(state_dir: Path) -> list[dict[str, Any]]:
    path = state_dir / "workflows.json"
    keyfile = state_dir / "workflows.key"
    if not os.path.lexists(path):
        return []
    try:
        if path.is_symlink() or keyfile.is_symlink() or not keyfile.exists():
            raise ValueError
        if os.name == "posix" and keyfile.stat().st_mode & 0o077:
            raise ValueError
        key = bytes.fromhex(_read_bounded_json(keyfile, 128))
        if len(key) != 32:
            raise ValueError
        obj = _read_bounded_json(path, 512 * 1024)
        rows = obj["workflows"]
        expected = hmac.digest(key, json.dumps([1, rows], sort_keys=True).encode(), "sha256").hex()
        if (
            obj["version"] != 1
            or len(rows) > db.MAX_WORKFLOWS
            or not hmac.compare_digest(obj["mac"], expected)
        ):
            raise ValueError
        validate_legacy_workflow_rows(rows)
        return rows
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        raise ValueError("Cannot verify workflow history. Preserve workflows.json and workflows.key.") from exc


def migrate_legacy_workflows(conn: sqlite3.Connection, state_dir: Path | None = None) -> int:
    base = (state_dir or default_state_dir()).expanduser().absolute()
    path = base / "workflows.json"
    if not os.path.lexists(path):
        return 0
    rows = load_legacy_workflows(base)
    fp = db.file_fingerprint(path)
    with db.transaction(conn):
        if db.get_legacy_import(conn, "workflows.json") == fp:
            return 0
        imported = 0
        for row in rows:
            if db.get_workflow(conn, row["id"]) is not None:
                continue
            db.create_workflow(
                conn,
                wid=row["id"],
                binding=row["binding"],
                timeout_per_step=row["timeout_per_step"],
                steps=row["steps"],
                state=row["state"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )
            imported += 1
        db.mark_legacy_import(conn, "workflows.json", fp)
    return imported
