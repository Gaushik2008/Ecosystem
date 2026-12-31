"""Transactional SQLite execution store for tasks, durable payloads, and workflows.

Persistence and deletion note:
- Raw task payloads are stored ONLY in ``task_payloads`` when the caller explicitly
  opts in (``durable=True``). Ephemeral tasks never write prompts to SQLite.
- Terminal completion atomically updates task state and deletes any ``task_payloads``
  row in the same ``BEGIN IMMEDIATE`` transaction.
- Deleting a SQLite row performs logical removal only. Freed pages can persist in the
  database freelist or WAL frames until checkpointed/vacuumed, and OS/SSD wear-leveling
  precludes guaranteeing physical erasure.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import stat
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from jarvis_hub.storage import assert_storage_safe, default_state_dir

SCHEMA_VERSION = 5
MAX_FOREGROUND_TASKS = 200
MAX_BACKGROUND_TASKS = 200
MAX_DURABLE_PAYLOADS = 32
MAX_WORKFLOWS = 100
MAX_EVENTS = 2000

TASK_TERMINAL = frozenset({
    "cancelled",
    "succeeded",
    "failed",
    "timed_out",
    "interrupted",
    "blocked",
    "completion_uncertain",
})

TASK_ACTIVE = frozenset({
    "created",
    "awaiting_approval",
    "approved",
    "queued",
    "claimed",
    "running",
    "cancellation_requested",
})

TASK_STATES = TASK_ACTIVE | TASK_TERMINAL

TASK_TRANSITIONS: dict[str, frozenset[str]] = {
    "created": frozenset({"awaiting_approval", "queued", "cancelled", "interrupted", "blocked"}),
    "awaiting_approval": frozenset({"approved", "cancelled", "interrupted", "blocked"}),
    "approved": frozenset({"queued", "claimed", "running", "cancelled", "interrupted", "blocked"}),
    "queued": frozenset({"claimed", "running", "cancelled", "blocked", "interrupted"}),
    "claimed": frozenset({"running", "cancelled", "blocked", "interrupted", "completion_uncertain"}),
    "running": frozenset({
        "succeeded", "failed", "timed_out", "interrupted", "blocked",
        "cancellation_requested", "cancelled", "completion_uncertain",
    }),
    "cancellation_requested": frozenset({
        "cancelled", "interrupted", "failed", "succeeded", "timed_out",
        "blocked", "completion_uncertain",
    }),
}

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('foreground', 'background')),
    platform TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN (
        'created', 'awaiting_approval', 'approved', 'queued', 'claimed',
        'running', 'cancellation_requested', 'cancelled', 'succeeded',
        'failed', 'timed_out', 'interrupted', 'blocked', 'completion_uncertain'
    )),
    priority INTEGER NOT NULL DEFAULT 0 CHECK (priority BETWEEN 0 AND 9),
    timeout INTEGER NOT NULL DEFAULT 600 CHECK (timeout BETWEEN 1 AND 3600),
    exit_code INTEGER,
    worker_id TEXT,
    workflow_id TEXT,
    step_number INTEGER,
    failure_class TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    created_ts REAL NOT NULL,
    updated_ts REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_kind_state_prio
    ON tasks (kind, state, priority DESC, created_ts ASC);

CREATE TABLE IF NOT EXISTS task_payloads (
    task_id TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
    durable INTEGER NOT NULL CHECK (durable = 1),
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS task_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    attempt_no INTEGER NOT NULL,
    worker_id TEXT,
    state TEXT NOT NULL,
    exit_code INTEGER,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    UNIQUE (task_id, attempt_no)
);

CREATE TABLE IF NOT EXISTS approval_bindings (
    target_type TEXT NOT NULL CHECK (target_type IN ('task', 'workflow', 'plan')),
    target_id TEXT NOT NULL,
    digest TEXT NOT NULL,
    scope_json TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (target_type, target_id)
);

CREATE TABLE IF NOT EXISTS execution_ownership (
    owner_type TEXT NOT NULL CHECK (owner_type IN ('task', 'workflow', 'supervisor')),
    owner_id TEXT NOT NULL,
    holder_token TEXT NOT NULL,
    pid INTEGER,
    acquired_at TEXT NOT NULL,
    heartbeat_at TEXT NOT NULL,
    PRIMARY KEY (owner_type, owner_id)
);

CREATE TABLE IF NOT EXISTS workflows (
    id TEXT PRIMARY KEY,
    version INTEGER NOT NULL DEFAULT 1,
    state TEXT NOT NULL,
    timeout_per_step INTEGER NOT NULL CHECK (timeout_per_step > 0),
    max_concurrency INTEGER NOT NULL DEFAULT 1 CHECK (max_concurrency BETWEEN 1 AND 8),
    failure_policy TEXT NOT NULL DEFAULT 'stop_all'
        CHECK (failure_policy IN ('stop_all', 'block_dependents', 'continue_independent')),
    isolation_mode TEXT NOT NULL DEFAULT 'exclusive_lock'
        CHECK (isolation_mode IN ('exclusive_lock', 'worktree')),
    plan_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workflow_steps (
    workflow_id TEXT NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
    step_number INTEGER NOT NULL CHECK (step_number >= 1),
    step_name TEXT,
    status TEXT NOT NULL,
    platform TEXT,
    task_id TEXT,
    workspace_path TEXT,
    started_at TEXT,
    finished_at TEXT,
    PRIMARY KEY (workflow_id, step_number)
);

CREATE TABLE IF NOT EXISTS workflow_dependencies (
    workflow_id TEXT NOT NULL,
    step_number INTEGER NOT NULL,
    depends_on_step INTEGER NOT NULL,
    PRIMARY KEY (workflow_id, step_number, depends_on_step),
    FOREIGN KEY (workflow_id, step_number)
        REFERENCES workflow_steps(workflow_id, step_number) ON DELETE CASCADE,
    FOREIGN KEY (workflow_id, depends_on_step)
        REFERENCES workflow_steps(workflow_id, step_number) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS workflow_artifacts (
    id TEXT PRIMARY KEY,
    workflow_id TEXT NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
    producer_step INTEGER NOT NULL,
    consumer_step INTEGER NOT NULL,
    provider_id TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    auth_mac TEXT NOT NULL,
    content BLOB NOT NULL,
    size_bytes INTEGER NOT NULL CHECK (size_bytes BETWEEN 1 AND 65536),
    created_ts REAL NOT NULL,
    expires_ts REAL NOT NULL,
    FOREIGN KEY (workflow_id, producer_step)
        REFERENCES workflow_steps(workflow_id, step_number) ON DELETE CASCADE,
    FOREIGN KEY (workflow_id, consumer_step)
        REFERENCES workflow_steps(workflow_id, step_number) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_workflow_artifacts_expiry ON workflow_artifacts (expires_ts);

CREATE TABLE IF NOT EXISTS review_evidence (
    id TEXT PRIMARY KEY,
    workflow_id TEXT NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
    task_id TEXT NOT NULL,
    producer_step INTEGER NOT NULL,
    consumer_step INTEGER NOT NULL,
    reviewer_provider TEXT NOT NULL,
    review_policy_version INTEGER NOT NULL,
    artifact_digests TEXT NOT NULL,
    verdict TEXT NOT NULL CHECK (verdict IN ('passed', 'failed', 'inconclusive', 'unavailable')),
    findings_json TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    uncertainty TEXT NOT NULL,
    method TEXT NOT NULL,
    reviewed_at TEXT NOT NULL,
    created_ts REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS runtime_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type TEXT NOT NULL CHECK (entity_type IN ('task', 'workflow', 'supervisor', 'migration', 'hq')),
    entity_id TEXT NOT NULL,
    category TEXT NOT NULL,
    state TEXT,
    detail_json TEXT,
    created_at TEXT NOT NULL,
    created_ts REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_entity
    ON runtime_events (entity_type, entity_id, id);

CREATE TABLE IF NOT EXISTS legacy_imports (
    source TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL,
    imported_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS hq_items (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    due TEXT NOT NULL DEFAULT '',
    status INTEGER NOT NULL,
    done_on TEXT NOT NULL DEFAULT '',
    extra_json TEXT,
    position INTEGER NOT NULL,
    created_ts REAL NOT NULL,
    updated_ts REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS hq_documents (
    name TEXT PRIMARY KEY,
    body_json TEXT NOT NULL,
    version INTEGER NOT NULL,
    updated_ts REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS hq_focus_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_ts REAL NOT NULL,
    ended_ts REAL NOT NULL,
    planned_seconds INTEGER NOT NULL,
    focused_seconds INTEGER NOT NULL,
    completed INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS voice_mic_ownership (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'IDLE',
    session TEXT,
    acquired_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    reason TEXT DEFAULT '',
    sequence INTEGER NOT NULL DEFAULT 0
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def db_path(state_dir: Path | None = None) -> Path:
    base = (state_dir or default_state_dir()).expanduser().absolute()
    return base / "ecosystem.db"


def _check_private_dir(folder: Path, *, create: bool) -> None:
    if folder.exists():
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("State path must be a directory.")
        if os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
            raise ValueError("State directory must be private and owned by this user.")
    elif create:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name == "posix":
            os.chmod(folder, 0o700)


def _check_private_file(path: Path) -> None:
    if not os.path.lexists(path):
        return
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"Database file {path.name} must be a regular file.")
    if os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError(f"Database file {path.name} must have private permissions.")


def _secure_sidecars(path: Path) -> None:
    if os.name != "posix":
        return
    for suffix in ("", "-wal", "-shm", "-journal"):
        candidate = Path(f"{path}{suffix}")
        # Sidecars such as -journal/-wal are transient: a concurrent connection
        # may delete one between any check and use, so tolerate disappearance.
        try:
            info = candidate.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                raise ValueError(f"Unexpected SQLite sidecar file: {candidate.name}")
            if info.st_mode & 0o077:
                os.chmod(candidate, 0o600)
        except FileNotFoundError:
            continue


def _ensure_schema(conn: sqlite3.Connection) -> None:
    # Acquire exclusive lock first to prevent concurrent migrations
    conn.execute("BEGIN IMMEDIATE")
    try:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "schema_migrations" in tables:
            versions = [
                row[0] for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()
            ]
            if any(type(v) is not int or v < 1 for v in versions):
                raise ValueError("Corrupt schema_migrations table.")
            max_ver = max(versions, default=0)
            if max_ver > SCHEMA_VERSION:
                raise ValueError(f"Unsupported database schema version {max_ver} (supported <= {SCHEMA_VERSION}).")
            required_tables = {"schema_migrations", "tasks", "task_payloads", "task_attempts",
                               "approval_bindings", "execution_ownership", "workflows",
                               "workflow_steps", "workflow_dependencies", "workflow_artifacts",
                               "review_evidence", "runtime_events", "legacy_imports",
                               "hq_items", "hq_documents", "hq_focus_sessions",
                               "voice_mic_ownership"}
            if max_ver == SCHEMA_VERSION and required_tables <= tables:
                conn.execute("COMMIT")
                return
        # Run migrations. Every statement is idempotent, so a database that
        # records the latest version but is missing an older table self-heals
        # without rewriting existing rows.
        for stmt in (s.strip() for s in _SCHEMA_SQL.split(";") if s.strip()):
            conn.execute(stmt)
        existing = conn.execute("SELECT 1 FROM schema_migrations WHERE version = 1").fetchone()
        if not existing:
            conn.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (1, "initial_phase4_execution_store", now_iso()),
            )
        existing = conn.execute("SELECT 1 FROM schema_migrations WHERE version = 2").fetchone()
        if not existing:
            conn.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (2, "workflow_artifacts", now_iso()),
            )
        existing = conn.execute("SELECT 1 FROM schema_migrations WHERE version = 3").fetchone()
        if not existing:
            conn.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (3, "review_evidence", now_iso()),
            )
        _allow_hq_events(conn)
        if not conn.execute("SELECT 1 FROM schema_migrations WHERE version = 4").fetchone():
            conn.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (4, "personal_command_centre", now_iso()),
            )
        if not conn.execute("SELECT 1 FROM schema_migrations WHERE version = 5").fetchone():
            conn.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (5, "voice_mic_ownership", now_iso()),
            )
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _allow_hq_events(conn: sqlite3.Connection) -> None:
    """Schema 4: SQLite cannot relax a CHECK in place, so copy event rows, ids included."""
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE name='runtime_events'").fetchone()[0]
    if "'hq'" in sql:
        return
    create = _SCHEMA_SQL[_SCHEMA_SQL.index("CREATE TABLE IF NOT EXISTS runtime_events"):]
    create = create[:create.index(");") + 2].replace("IF NOT EXISTS runtime_events", "runtime_events_v4")
    conn.execute(create)
    cols = "id, entity_type, entity_id, category, state, detail_json, created_at, created_ts"
    conn.execute(f"INSERT INTO runtime_events_v4 ({cols}) SELECT {cols} FROM runtime_events")  # by name, not position
    conn.execute("DROP TABLE runtime_events")
    conn.execute("ALTER TABLE runtime_events_v4 RENAME TO runtime_events")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_events_entity ON runtime_events (entity_type, entity_id, id)")


def verify_integrity(conn: sqlite3.Connection) -> None:
    row = conn.execute("PRAGMA quick_check").fetchone()
    if not row or row[0] != "ok":
        raise ValueError("Execution database failed integrity check. Preserve ecosystem.db for inspection.")


def _enable_wal(conn: sqlite3.Connection) -> None:
    # Simultaneous first opens can deadlock upgrading a shared lock to exclusive.
    # SQLite can return BUSY immediately despite busy_timeout. Retry only the
    # mode switch, before any user transaction or provider side effect.
    deadline = time.monotonic() + 5
    delay = 0.005
    while True:
        try:
            mode = conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]
        except sqlite3.OperationalError as exc:
            remaining = deadline - time.monotonic()
            if str(exc) != "database is locked" or remaining <= 0:
                raise
            time.sleep(min(delay, remaining))
            delay = min(delay * 2, 0.1)
        else:
            if mode.lower() != "wal":
                raise ValueError("Could not enable SQLite WAL mode.")
            return


@contextmanager
def connect(
    state_dir: Path | None = None,
    *,
    create: bool = True,
    read_only: bool = False,
    check_integrity: bool = False,
) -> Iterator[sqlite3.Connection]:
    path = db_path(state_dir)
    assert_storage_safe(path.parent)  # fail closed before any plaintext file/directory is created
    if not path.exists() and (not create or read_only):
        raise FileNotFoundError(path)
    _check_private_dir(path.parent, create=create and not read_only)
    _check_private_file(path)
    _secure_sidecars(path)
    if read_only:
        uri = f"{path.as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=5.0, isolation_level=None)
    else:
        # Avoid changing the process-wide umask while other threads create files.
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        except FileExistsError:
            _check_private_file(path)
        else:
            os.close(fd)
        conn = sqlite3.connect(f"{path.as_uri()}?mode=rw", uri=True, timeout=5.0, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        if not read_only:
            _enable_wal(conn)
            conn.execute("PRAGMA synchronous = FULL")
            _secure_sidecars(path)
            _ensure_schema(conn)
            _secure_sidecars(path)
        if check_integrity:
            verify_integrity(conn)
        yield conn
    except sqlite3.DatabaseError as exc:
        raise ValueError(f"Execution database error: {exc}") from exc
    finally:
        conn.close()


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    if conn.in_transaction:
        conn.execute("SAVEPOINT nested_write")
        try:
            yield conn
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK TO nested_write")
                conn.execute("RELEASE nested_write")
            raise
        else:
            conn.execute("RELEASE nested_write")
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _valid_uuid(value: str) -> str:
    if not isinstance(value, str) or str(uuid.UUID(value)) != value:
        raise ValueError("Invalid UUID identifier.")
    return value


def record_event(
    conn: sqlite3.Connection,
    entity_type: str,
    entity_id: str,
    category: str,
    *,
    state: str | None = None,
    detail: dict[str, Any] | None = None,
    now_ts: float | None = None,
) -> None:
    ts = time.time() if now_ts is None else float(now_ts)
    iso = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")
    detail_json = json.dumps(detail, sort_keys=True) if detail is not None else None
    conn.execute(
        """INSERT INTO runtime_events
           (entity_type, entity_id, category, state, detail_json, created_at, created_ts)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (entity_type, entity_id, category, state, detail_json, iso, ts),
    )
    conn.execute(
        """DELETE FROM runtime_events
           WHERE id NOT IN (SELECT id FROM runtime_events ORDER BY id DESC LIMIT ?)""",
        (MAX_EVENTS,),
    )


def _prune_tasks(conn: sqlite3.Connection, kind: str, limit: int) -> list[str]:
    total = conn.execute("SELECT COUNT(*) FROM tasks WHERE kind = ?", (kind,)).fetchone()[0]
    if total <= limit:
        return []
    excess = total - limit
    placeholders = ",".join("?" for _ in TASK_TERMINAL)
    victims = conn.execute(
        f"""SELECT id FROM tasks
            WHERE kind = ? AND state IN ({placeholders})
            ORDER BY created_ts ASC, rowid ASC
            LIMIT ?""",
        (kind, *sorted(TASK_TERMINAL), excess),
    ).fetchall()
    if len(victims) < excess:
        raise ValueError(f"{kind.capitalize()} task ledger is full of active tasks. Finish or cancel one first.")
    ids = [row[0] for row in victims]
    for tid in ids:
        conn.execute("DELETE FROM approval_bindings WHERE target_type='task' AND target_id=?", (tid,))
        conn.execute("DELETE FROM tasks WHERE id=?", (tid,))
    return ids


def create_task(
    conn: sqlite3.Connection,
    *,
    task_id: str | None = None,
    kind: str,
    platform: str,
    state: str = "created",
    digest: str,
    priority: int = 0,
    timeout: int = 600,
    workflow_id: str | None = None,
    step_number: int | None = None,
    durable_payload: dict[str, Any] | None = None,
    max_tasks: int | None = None,
    max_payloads: int = MAX_DURABLE_PAYLOADS,
    initial_events: tuple[str, ...] | None = None,
) -> tuple[str, list[str]]:
    if kind not in ("foreground", "background"):
        raise ValueError("Invalid task kind.")
    if state not in TASK_STATES:
        raise ValueError(f"Invalid initial task state: {state}")
    if type(priority) is not int or not 0 <= priority <= 9:
        raise ValueError("Priority must be an integer from 0 through 9.")
    if type(timeout) is not int or not 1 <= timeout <= 3600:
        raise ValueError("Timeout must be an integer from 1 through 3600.")
    tid = _valid_uuid(task_id or str(uuid.uuid4()))
    ts = time.time()
    iso = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")
    limit = max_tasks if max_tasks is not None else (
        MAX_FOREGROUND_TASKS if kind == "foreground" else MAX_BACKGROUND_TASKS
    )
    with transaction(conn):
        if durable_payload is not None:
            active_payloads = conn.execute("SELECT COUNT(*) FROM task_payloads").fetchone()[0]
            if active_payloads >= max_payloads:
                raise ValueError("Durable queue is full.")
        conn.execute(
            """INSERT INTO tasks
               (id, kind, platform, state, priority, timeout, exit_code, worker_id,
                workflow_id, step_number, created_at, updated_at, created_ts, updated_ts)
               VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?, ?)""",
            (tid, kind, platform, state, priority, timeout, workflow_id, step_number, iso, iso, ts, ts),
        )
        conn.execute(
            """INSERT INTO approval_bindings (target_type, target_id, digest, scope_json, created_at)
               VALUES ('task', ?, ?, NULL, ?)""",
            (tid, digest, iso),
        )
        if durable_payload is not None:
            conn.execute(
                """INSERT INTO task_payloads (task_id, durable, payload_json, created_at)
                   VALUES (?, 1, ?, ?)""",
                (tid, json.dumps(durable_payload, sort_keys=True), iso),
            )
        events = initial_events if initial_events is not None else (state,)
        for ev_state in events:
            record_event(conn, "task", tid, "state", state=ev_state, now_ts=ts)
        pruned = _prune_tasks(conn, kind, limit)
    return tid, pruned


def transition_task(
    conn: sqlite3.Connection,
    task_id: str,
    new_state: str,
    *,
    expected_digest: str | None = None,
    require_digest: bool = False,
    exit_code: int | None = None,
    worker_id: str | None = None,
    failure_class: str | None = None,
    platform: str | None = None,
    erase_payload: bool | None = None,
    verification: dict[str, Any] | None = None,
) -> dict[str, Any]:
    tid = _valid_uuid(task_id)
    if new_state not in TASK_STATES:
        raise ValueError(f"Invalid task state: {new_state}")
    with transaction(conn):
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
        if row is None:
            raise ValueError("Task not found.")
        current = row["state"]
        if new_state not in TASK_TRANSITIONS.get(current, frozenset()):
            raise ValueError(f"Invalid task transition from {current} to {new_state}.")
        if require_digest or expected_digest is not None:
            binding_row = conn.execute(
                "SELECT digest FROM approval_bindings WHERE target_type='task' AND target_id=?",
                (tid,),
            ).fetchone()
            stored_digest = binding_row["digest"] if binding_row else ""
            if not expected_digest or len(stored_digest) != len(expected_digest):
                raise ValueError("Task parameters changed after approval.")
            if not _const_eq(stored_digest, expected_digest):
                raise ValueError("Task parameters changed after approval.")
        ts = time.time()
        iso = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")
        new_worker = worker_id if worker_id is not None else row["worker_id"]
        new_failure = failure_class if failure_class is not None else row["failure_class"]
        new_platform = platform if platform is not None else row["platform"]
        cur = conn.execute(
            """UPDATE tasks
               SET state = ?, exit_code = ?, worker_id = ?, failure_class = ?, platform = ?,
                   updated_at = ?, updated_ts = ?
               WHERE id = ? AND state = ?""",
            (new_state, exit_code, new_worker, new_failure, new_platform, iso, ts, tid, current),
        )
        if cur.rowcount != 1:
            raise ValueError("Concurrent modification prevented task transition.")
        if new_state == "running":
            next_attempt = conn.execute(
                "SELECT COALESCE(MAX(attempt_no), 0) + 1 FROM task_attempts WHERE task_id = ?",
                (tid,),
            ).fetchone()[0]
            conn.execute(
                """INSERT INTO task_attempts
                   (task_id, attempt_no, worker_id, state, exit_code, started_at, finished_at)
                   VALUES (?, ?, ?, 'running', NULL, ?, NULL)""",
                (tid, next_attempt, new_worker, iso),
            )
        elif new_state in TASK_TERMINAL:
            conn.execute(
                """UPDATE task_attempts
                   SET state = ?, exit_code = ?, finished_at = ?
                   WHERE task_id = ? AND finished_at IS NULL""",
                (new_state, exit_code, iso, tid),
            )
        should_erase = (new_state in TASK_TERMINAL) if erase_payload is None else erase_payload
        if should_erase:
            conn.execute("DELETE FROM task_payloads WHERE task_id = ?", (tid,))
        if verification is not None:
            record_event(conn, "task", tid, "verification", state=verification["status"],
                         detail=verification, now_ts=ts)
        record_event(conn, "task", tid, "state", state=new_state, now_ts=ts)
        updated = conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
    return dict(updated)


def _const_eq(a: str, b: str) -> bool:
    import hmac
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def claim_next_queued_task(
    conn: sqlite3.Connection,
    worker_id: str,
    *,
    busy_workspaces: tuple[Path, ...] = (),
    in_memory_payloads: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Atomically claim the highest-priority queued task whose workspace is free."""
    with transaction(conn):
        candidates = conn.execute(
            """SELECT t.*, p.payload_json
               FROM tasks t
               LEFT JOIN task_payloads p ON p.task_id = t.id
               WHERE t.kind = 'background' AND t.state = 'queued'
               ORDER BY t.priority DESC, t.created_ts ASC, t.rowid ASC""",
        ).fetchall()
        for row in candidates:
            tid = row["id"]
            payload = None
            if row["payload_json"] is not None:
                payload = json.loads(row["payload_json"])
            elif in_memory_payloads and tid in in_memory_payloads:
                payload = in_memory_payloads[tid]
            if payload is None:
                continue
            ts = time.time()
            iso = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")
            reason = None
            cwd = None
            try:
                raw_cwd = payload.get("cwd") if isinstance(payload, dict) else None
                if not isinstance(raw_cwd, str) or not raw_cwd:
                    reason = "invalid_workspace"
                else:
                    cwd = Path(os.path.realpath(raw_cwd))
                    if not cwd.is_dir():
                        reason = "workspace_missing"
            except (OSError, ValueError):
                reason = "invalid_workspace"
            if reason is not None:
                # Make an unusable queued workspace visible instead of skipping
                # it forever, and erase its stored payload like other terminal states.
                cur = conn.execute(
                    """UPDATE tasks SET state = 'blocked', failure_class = ?,
                       updated_at = ?, updated_ts = ? WHERE id = ? AND state = 'queued'""",
                    (reason, iso, ts, tid),
                )
                if cur.rowcount == 1:
                    conn.execute("DELETE FROM task_payloads WHERE task_id = ?", (tid,))
                    record_event(conn, "task", tid, "claim", state="blocked",
                                 detail={"reason": reason}, now_ts=ts)
                continue
            if any(cwd.is_relative_to(other) or other.is_relative_to(cwd) for other in busy_workspaces):
                continue
            cur = conn.execute(
                """UPDATE tasks
                   SET state = 'claimed', worker_id = ?, updated_at = ?, updated_ts = ?
                   WHERE id = ? AND state = 'queued'""",
                (worker_id, iso, ts, tid),
            )
            if cur.rowcount != 1:
                continue
            record_event(conn, "task", tid, "claim", state="claimed",
                         detail={"worker_id": worker_id}, now_ts=ts)
            claimed = dict(conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone())
            return claimed, payload
    return None


def get_task(conn: sqlite3.Connection, task_id: str) -> dict[str, Any] | None:
    tid = _valid_uuid(task_id)
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
    return dict(row) if row else None


def get_task_events(conn: sqlite3.Connection, task_id: str) -> list[dict[str, Any]]:
    tid = _valid_uuid(task_id)
    rows = conn.execute(
        """SELECT state, created_ts AS at FROM runtime_events
           WHERE entity_type = 'task' AND entity_id = ? AND category IN ('state', 'recovery')
           ORDER BY id ASC""",
        (tid,),
    ).fetchall()
    return [{"state": r["state"], "at": r["at"]} for r in rows]


def get_entity_events(
    conn: sqlite3.Connection,
    entity_type: str,
    entity_id: str,
    *,
    after_id: int = 0,
    limit: int = 500,
) -> list[dict[str, Any]]:
    """Read bounded safe runtime events for one entity in ascending order."""
    if entity_type not in ("task", "workflow", "supervisor", "migration"):
        raise ValueError("Invalid event entity type.")
    _valid_uuid(entity_id)
    if type(after_id) is not int or after_id < 0:
        raise ValueError("Invalid event cursor.")
    if type(limit) is not int or not 1 <= limit <= 2000:
        raise ValueError("Invalid event limit.")
    rows = conn.execute(
        """SELECT id, entity_type, entity_id, category, state, detail_json, created_at, created_ts
           FROM runtime_events
           WHERE entity_type = ? AND entity_id = ? AND id > ?
           ORDER BY id ASC LIMIT ?""",
        (entity_type, entity_id, after_id, limit),
    ).fetchall()
    events: list[dict[str, Any]] = []
    for row in rows:
        detail = None
        if row["detail_json"] is not None:
            try:
                parsed = json.loads(row["detail_json"])
                detail = parsed if isinstance(parsed, (dict, list)) else None
            except (ValueError, TypeError):
                detail = None
        events.append({
            "seq": row["id"], "entity_type": row["entity_type"], "entity_id": row["entity_id"],
            "category": row["category"], "state": row["state"], "detail": detail,
            "at": row["created_at"], "at_ts": row["created_ts"],
        })
    return events


def latest_event_id(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COALESCE(MAX(id), 0) FROM runtime_events").fetchone()
    return int(row[0])


def events_after(conn: sqlite3.Connection, after_id: int, *, limit: int = 500) -> list[dict[str, Any]]:
    """Read all bounded runtime events after a cursor, for local SSE progress."""
    if type(after_id) is not int or after_id < 0:
        raise ValueError("Invalid event cursor.")
    if type(limit) is not int or not 1 <= limit <= 2000:
        raise ValueError("Invalid event limit.")
    rows = conn.execute(
        """SELECT id, entity_type, entity_id, category, state, detail_json, created_at, created_ts
           FROM runtime_events WHERE id > ? ORDER BY id ASC LIMIT ?""",
        (after_id, limit),
    ).fetchall()
    events: list[dict[str, Any]] = []
    for row in rows:
        detail = None
        if row["detail_json"] is not None:
            try:
                parsed = json.loads(row["detail_json"])
                detail = parsed if isinstance(parsed, (dict, list)) else None
            except (ValueError, TypeError):
                detail = None
        events.append({
            "seq": row["id"], "entity_type": row["entity_type"], "entity_id": row["entity_id"],
            "category": row["category"], "state": row["state"], "detail": detail,
            "at": row["created_at"], "at_ts": row["created_ts"],
        })
    return events


def list_workflow_artifacts(conn: sqlite3.Connection, workflow_id: str) -> list[dict[str, Any]]:
    """List unexpired artifact metadata; payload bytes stay out of the listing."""
    _valid_uuid(workflow_id)
    rows = conn.execute(
        """SELECT id, workflow_id, producer_step, consumer_step, provider_id, sha256,
                  size_bytes, created_ts, expires_ts
           FROM workflow_artifacts
           WHERE workflow_id = ? AND expires_ts > ?
           ORDER BY producer_step ASC, created_ts ASC""",
        (workflow_id, time.time()),
    ).fetchall()
    return [dict(row) for row in rows]


def get_workflow_artifact(conn: sqlite3.Connection, workflow_id: str, artifact_id: str) -> dict[str, Any] | None:
    _valid_uuid(workflow_id)
    _valid_uuid(artifact_id)
    row = conn.execute(
        "SELECT * FROM workflow_artifacts WHERE id = ? AND workflow_id = ? AND expires_ts > ?",
        (artifact_id, workflow_id, time.time()),
    ).fetchone()
    return dict(row) if row else None


def list_tasks(conn: sqlite3.Connection, *, kind: str | None = None) -> list[dict[str, Any]]:
    if kind:
        rows = conn.execute(
            "SELECT * FROM tasks WHERE kind = ? ORDER BY created_ts ASC, rowid ASC",
            (kind,),
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM tasks ORDER BY created_ts ASC, rowid ASC").fetchall()
    return [dict(r) for r in rows]


def list_durable_payloads(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    rows = conn.execute("SELECT task_id, payload_json FROM task_payloads").fetchall()
    return {row["task_id"]: json.loads(row["payload_json"]) for row in rows}


def recover_background_tasks(conn: sqlite3.Connection) -> tuple[dict[str, dict[str, Any]], int]:
    """Recover background queue on supervisor startup without replaying started work."""
    recoverable: dict[str, dict[str, Any]] = {}
    recovered_count = 0
    with transaction(conn):
        rows = conn.execute(
            "SELECT t.*, p.payload_json FROM tasks t "
            "LEFT JOIN task_payloads p ON p.task_id = t.id "
            "WHERE t.kind = 'background' ORDER BY t.created_ts ASC, t.rowid ASC"
        ).fetchall()
        ts = time.time()
        iso = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")
        for row in rows:
            tid = row["id"]
            state = row["state"]
            if state == "queued":
                if row["payload_json"] is not None:
                    recoverable[tid] = json.loads(row["payload_json"])
                else:
                    conn.execute(
                        "UPDATE tasks SET state = 'blocked', updated_at = ?, updated_ts = ? WHERE id = ?",
                        (iso, ts, tid),
                    )
                    record_event(conn, "task", tid, "recovery", state="blocked", now_ts=ts)
                    recovered_count += 1
            elif state in {"claimed", "running", "cancellation_requested"}:
                conn.execute(
                    "UPDATE tasks SET state = 'interrupted', updated_at = ?, updated_ts = ? WHERE id = ?",
                    (iso, ts, tid),
                )
                conn.execute(
                    "UPDATE task_attempts SET state = 'interrupted', finished_at = ? "
                    "WHERE task_id = ? AND finished_at IS NULL",
                    (iso, tid),
                )
                conn.execute("DELETE FROM task_payloads WHERE task_id = ?", (tid,))
                record_event(conn, "task", tid, "recovery", state="interrupted", now_ts=ts)
                recovered_count += 1
            elif state in TASK_TERMINAL:
                conn.execute("DELETE FROM task_payloads WHERE task_id = ?", (tid,))
    return recoverable, recovered_count


def file_fingerprint(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def get_legacy_import(conn: sqlite3.Connection, source: str) -> str | None:
    row = conn.execute("SELECT fingerprint FROM legacy_imports WHERE source = ?", (source,)).fetchone()
    return row["fingerprint"] if row else None


def mark_legacy_import(conn: sqlite3.Connection, source: str, fingerprint: str) -> None:
    conn.execute(
        """INSERT INTO legacy_imports (source, fingerprint, imported_at)
           VALUES (?, ?, ?)
           ON CONFLICT(source) DO UPDATE SET fingerprint=excluded.fingerprint, imported_at=excluded.imported_at""",
        (source, fingerprint, now_iso()),
    )


def get_approval_binding(conn: sqlite3.Connection, target_type: str, target_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT digest, scope_json, created_at FROM approval_bindings WHERE target_type = ? AND target_id = ?",
        (target_type, target_id),
    ).fetchone()
    return dict(row) if row else None


def create_workflow(
    conn: sqlite3.Connection,
    *,
    wid: str,
    binding: str,
    timeout_per_step: int,
    steps: list[dict[str, Any]],
    max_concurrency: int = 1,
    failure_policy: str = "stop_all",
    isolation_mode: str = "exclusive_lock",
    plan_id: str | None = None,
    scope_json: str | None = None,
    state: str = "running",
    max_workflows: int = MAX_WORKFLOWS,
    created_at: str | None = None,
    updated_at: str | None = None,
) -> list[str]:
    _valid_uuid(wid)
    now = now_iso()
    c_at = created_at or now
    u_at = updated_at or now
    with transaction(conn):
        conn.execute("DELETE FROM workflow_artifacts WHERE expires_ts <= ?", (time.time(),))
        total = conn.execute("SELECT COUNT(*) FROM workflows").fetchone()[0]
        pruned: list[str] = []
        if total >= max_workflows:
            excess = total - max_workflows + 1
            victims = conn.execute(
                """SELECT id FROM workflows
                   WHERE state NOT IN ('running', 'cancelling')
                   ORDER BY created_at ASC, rowid ASC
                   LIMIT ?""",
                (excess,),
            ).fetchall()
            if len(victims) < excess:
                raise ValueError("Workflow history is full of active workflows.")
            pruned = [v["id"] for v in victims]
            for old_id in pruned:
                conn.execute("DELETE FROM approval_bindings WHERE target_type='workflow' AND target_id=?", (old_id,))
                conn.execute("DELETE FROM workflows WHERE id=?", (old_id,))
        conn.execute(
            """INSERT INTO workflows
               (id, version, state, timeout_per_step, max_concurrency, failure_policy,
                isolation_mode, plan_id, created_at, updated_at)
               VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (wid, state, timeout_per_step, max_concurrency, failure_policy, isolation_mode, plan_id, c_at, u_at),
        )
        conn.execute(
            """INSERT INTO approval_bindings (target_type, target_id, digest, scope_json, created_at)
               VALUES ('workflow', ?, ?, ?, ?)""",
            (wid, binding, scope_json, c_at),
        )
        for step in steps:
            conn.execute(
                """INSERT INTO workflow_steps
                   (workflow_id, step_number, step_name, status, platform, task_id,
                    workspace_path, started_at, finished_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    wid,
                    step["step"],
                    step.get("step_name"),
                    step["status"],
                    step.get("platform"),
                    step.get("task_id"),
                    step.get("workspace_path"),
                    step.get("started_at"),
                    step.get("finished_at"),
                ),
            )
        for step in steps:
            for dep in step.get("depends_on", ()):
                conn.execute(
                    """INSERT INTO workflow_dependencies (workflow_id, step_number, depends_on_step)
                       VALUES (?, ?, ?)""",
                    (wid, step["step"], dep),
                )
        record_event(conn, "workflow", wid, "state", state=state)
    return pruned


def _hydrate_workflow(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    wid = row["id"]
    binding_row = get_approval_binding(conn, "workflow", wid)
    steps_rows = conn.execute(
        "SELECT * FROM workflow_steps WHERE workflow_id = ? ORDER BY step_number ASC",
        (wid,),
    ).fetchall()
    deps_rows = conn.execute(
        "SELECT step_number, depends_on_step FROM workflow_dependencies WHERE workflow_id = ? ORDER BY depends_on_step ASC",
        (wid,),
    ).fetchall()
    deps_map: dict[int, list[int]] = {}
    for d in deps_rows:
        deps_map.setdefault(d["step_number"], []).append(d["depends_on_step"])
    steps = [
        {
            "step": s["step_number"],
            "depends_on": deps_map.get(s["step_number"], []),
            "status": s["status"],
            "platform": s["platform"],
            "task_id": s["task_id"],
            "started_at": s["started_at"],
            "finished_at": s["finished_at"],
        }
        for s in steps_rows
    ]
    return {
        "id": wid,
        "version": row["version"],
        "binding": binding_row["digest"] if binding_row else "",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "timeout_per_step": row["timeout_per_step"],
        "state": row["state"],
        "steps": steps,
    }


@contextmanager
def read_snapshot(conn: sqlite3.Connection):
    """Keep related SELECTs on a single WAL snapshot, including read-only connections."""
    if conn.in_transaction:
        yield
        return
    conn.execute("BEGIN")
    try:
        yield
    finally:
        conn.rollback()


def get_workflow(conn: sqlite3.Connection, wid: str) -> dict[str, Any] | None:
    _valid_uuid(wid)
    with read_snapshot(conn):
        row = conn.execute("SELECT * FROM workflows WHERE id = ?", (wid,)).fetchone()
        return _hydrate_workflow(conn, row) if row else None


def list_workflows(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    with read_snapshot(conn):
        rows = conn.execute("SELECT * FROM workflows ORDER BY created_at ASC, rowid ASC").fetchall()
        return [_hydrate_workflow(conn, row) for row in rows]


def update_workflow_record(conn: sqlite3.Connection, row: dict[str, Any]) -> None:
    wid = _valid_uuid(row["id"])
    with transaction(conn):
        cur = conn.execute(
            "UPDATE workflows SET state = ?, updated_at = ? WHERE id = ?",
            (row["state"], row["updated_at"], wid),
        )
        if cur.rowcount != 1:
            raise ValueError("Workflow not found.")
        for step in row["steps"]:
            conn.execute(
                """UPDATE workflow_steps
                   SET status = ?, platform = ?, task_id = ?, started_at = ?, finished_at = ?
                   WHERE workflow_id = ? AND step_number = ?""",
                (
                    step["status"],
                    step.get("platform"),
                    step.get("task_id"),
                    step.get("started_at"),
                    step.get("finished_at"),
                    wid,
                    step["step"],
                ),
            )
        record_event(conn, "workflow", wid, "state", state=row["state"])


def set_execution_owner(
    conn: sqlite3.Connection,
    owner_type: str,
    owner_id: str,
    holder_token: str,
    *,
    pid: int | None = None,
) -> None:
    now = now_iso()
    with transaction(conn):
        conn.execute(
            """INSERT INTO execution_ownership
               (owner_type, owner_id, holder_token, pid, acquired_at, heartbeat_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(owner_type, owner_id) DO UPDATE SET
                 holder_token=excluded.holder_token,
                 pid=excluded.pid,
                 heartbeat_at=excluded.heartbeat_at""",
            (owner_type, owner_id, holder_token, pid, now, now),
        )


def clear_execution_owner(conn: sqlite3.Connection, owner_type: str, owner_id: str) -> None:
    with transaction(conn):
        conn.execute(
            "DELETE FROM execution_ownership WHERE owner_type = ? AND owner_id = ?",
            (owner_type, owner_id),
        )


def get_execution_owner(conn: sqlite3.Connection, owner_type: str, owner_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM execution_ownership WHERE owner_type = ? AND owner_id = ?",
        (owner_type, owner_id),
    ).fetchone()
    return dict(row) if row else None


def store_review_evidence(
    conn: sqlite3.Connection,
    *,
    evidence_id: str,
    workflow_id: str,
    task_id: str,
    producer_step: int,
    consumer_step: int,
    reviewer_provider: str,
    review_policy_version: int,
    artifact_digests: list[str],
    verdict: str,
    findings: list[dict[str, Any]],
    evidence: dict[str, Any],
    uncertainty: str,
    method: str,
    reviewed_at: str,
) -> None:
    """Store review evidence from a sandbox fixture review."""
    _valid_uuid(evidence_id)
    _valid_uuid(workflow_id)
    _valid_uuid(task_id)
    if verdict not in ("passed", "failed", "inconclusive", "unavailable"):
        raise ValueError("Invalid verdict")
    now = time.time()
    with transaction(conn):
        conn.execute(
            """INSERT INTO review_evidence
               (id, workflow_id, task_id, producer_step, consumer_step,
                reviewer_provider, review_policy_version, artifact_digests,
                verdict, findings_json, evidence_json, uncertainty, method, reviewed_at, created_ts)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                evidence_id,
                workflow_id,
                task_id,
                producer_step,
                consumer_step,
                reviewer_provider,
                review_policy_version,
                json.dumps(artifact_digests),
                verdict,
                json.dumps(findings),
                json.dumps(evidence),
                uncertainty,
                method,
                reviewed_at,
                now,
            ),
        )


def get_review_evidence(
    conn: sqlite3.Connection,
    workflow_id: str,
    *,
    producer_step: int | None = None,
    consumer_step: int | None = None,
) -> list[dict[str, Any]]:
    """Retrieve review evidence for a workflow, optionally filtered by step."""
    _valid_uuid(workflow_id)
    query = "SELECT * FROM review_evidence WHERE workflow_id = ?"
    params: list[Any] = [workflow_id]
    if producer_step is not None:
        query += " AND producer_step = ?"
        params.append(producer_step)
    if consumer_step is not None:
        query += " AND consumer_step = ?"
        params.append(consumer_step)
    query += " ORDER BY created_ts ASC"
    rows = conn.execute(query, params).fetchall()
    result = []
    for row in rows:
        d = dict(row)
        d["evidence_id"] = d["id"]
        d["artifact_digests"] = json.loads(d["artifact_digests"])
        d["findings"] = json.loads(d["findings_json"])
        d["evidence"] = json.loads(d["evidence_json"])
        result.append(d)
    return result

