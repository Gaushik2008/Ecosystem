"""Phase 1 acceptance tests for transactional SQLite execution storage and migration."""
from __future__ import annotations

import json
import os
import sqlite3
import stat
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from jarvis_hub import db, migrations, tasks


def test_two_workers_cannot_claim_same_task(tmp_path):
    with db.connect() as conn:
        tid, _ = db.create_task(
            conn,
            kind="background",
            platform="openjarvis",
            state="queued",
            digest="a" * 64,
            priority=5,
            timeout=60,
            durable_payload={"task": "compare tools", "cwd": str(tmp_path)},
        )

    def try_claim(worker_id: str):
        with db.connect() as conn:
            return db.claim_next_queued_task(conn, worker_id)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(try_claim, [f"w-{i}" for i in range(4)]))
    claimed = [r for r in results if r is not None]
    assert len(claimed) == 1
    assert claimed[0][0]["id"] == tid
    assert claimed[0][0]["state"] == "claimed"


def test_failed_transaction_leaves_no_partial_task(tmp_path):
    with db.connect() as conn:
        with pytest.raises(RuntimeError):
            with db.transaction(conn):
                tid = str(uuid.uuid4())
                conn.execute(
                    """INSERT INTO tasks
                       (id, kind, platform, state, priority, timeout, exit_code,
                        created_at, updated_at, created_ts, updated_ts)
                       VALUES (?, 'background', 'openjarvis', 'queued', 0, 60, NULL,
                               '2026-12-13T00:00:00+00:00', '2026-12-13T00:00:00+00:00', 1.0, 1.0)""",
                    (tid,),
                )
                conn.execute(
                    "INSERT INTO task_payloads (task_id, durable, payload_json, created_at) VALUES (?, 1, '{}', '2026-12-13T00:00:00+00:00')",
                    (tid,),
                )
                raise RuntimeError("simulated crash during submission")
        assert db.list_tasks(conn) == []
        assert db.list_durable_payloads(conn) == {}

        # Payload cap enforcement also leaves zero partial tasks.
        db.create_task(
            conn,
            kind="background",
            platform="openjarvis",
            state="queued",
            digest="b" * 64,
            timeout=60,
            durable_payload={"task": "one", "cwd": str(tmp_path)},
            max_payloads=1,
        )
        with pytest.raises(ValueError, match="Durable queue is full"):
            db.create_task(
                conn,
                kind="background",
                platform="openjarvis",
                state="queued",
                digest="c" * 64,
                timeout=60,
                durable_payload={"task": "two", "cwd": str(tmp_path)},
                max_payloads=1,
            )
        assert len(db.list_tasks(conn)) == 1
        assert len(db.list_durable_payloads(conn)) == 1


def test_crash_during_completion_never_leaves_split_state(tmp_path):
    with db.connect() as conn:
        tid, _ = db.create_task(
            conn,
            kind="background",
            platform="openjarvis",
            state="queued",
            digest="a" * 64,
            timeout=60,
            durable_payload={"task": "sensitive-durable-text", "cwd": str(tmp_path)},
        )
        db.transition_task(conn, tid, "running")
        with pytest.raises(RuntimeError):
            with db.transaction(conn):
                conn.execute("UPDATE tasks SET state = 'succeeded' WHERE id = ?", (tid,))
                raise RuntimeError("simulated crash before payload delete")
        # Rolled back atomically: still running and payload intact.
        assert db.get_task(conn, tid)["state"] == "running"
        assert tid in db.list_durable_payloads(conn)

        # Normal completion deletes payload atomically with terminal state.
        done = db.transition_task(conn, tid, "succeeded", exit_code=0)
        assert done["state"] == "succeeded"
        assert db.list_durable_payloads(conn) == {}


def test_ephemeral_prompts_never_written_to_sqlite(tmp_path):
    secret = "ephemeral-secret-prompt-991"
    with db.connect() as conn:
        tid, _ = db.create_task(
            conn,
            kind="foreground",
            platform="openjarvis",
            state="created",
            digest="d" * 64,
            durable_payload=None,
        )
        assert db.list_durable_payloads(conn) == {}
    tid2, _ = tasks.create("openjarvis", ["jarvis", "ask", secret], str(tmp_path), secret)
    assert tid != tid2
    for p in tmp_path.glob("ecosystem.db*"):
        assert secret.encode() not in p.read_bytes()
    assert stat.S_IMODE(db.db_path().stat().st_mode) == 0o600


def test_concurrent_readers_receive_consistent_state(tmp_path):
    with db.connect() as conn:
        tids = [
            db.create_task(
                conn,
                kind="background",
                platform="openjarvis",
                state="queued",
                digest="e" * 64,
                timeout=60,
                durable_payload={"task": f"job-{i}", "cwd": str(tmp_path)},
            )[0]
            for i in range(6)
        ]

    errors = []

    def writer():
        try:
            with db.connect() as conn:
                for tid in tids:
                    db.transition_task(conn, tid, "running")
                    db.transition_task(conn, tid, "succeeded", exit_code=0)
        except Exception as exc:
            errors.append(exc)

    def reader():
        try:
            for _ in range(15):
                with db.connect(read_only=True) as conn:
                    rows = db.list_tasks(conn, kind="background")
                    payloads = db.list_durable_payloads(conn)
                    # A terminal task can never still have a durable payload.
                    for r in rows:
                        if r["state"] in db.TASK_TERMINAL:
                            assert r["id"] not in payloads
        except Exception as exc:
            errors.append(exc)

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(writer)] + [pool.submit(reader) for _ in range(3)]
        for f in futs:
            f.result()
    assert not errors


@pytest.mark.parametrize("bad_from,bad_to", [
    ("created", "succeeded"),
    ("succeeded", "running"),
    ("cancelled", "queued"),
    ("completion_uncertain", "running"),
    ("blocked", "queued"),
    ("timed_out", "succeeded"),
])
def test_invalid_transitions_rejected(bad_from, bad_to):
    with db.connect() as conn:
        tid, _ = db.create_task(
            conn, kind="background", platform="openjarvis", state="queued", digest="f" * 64, timeout=60
        )
        if bad_from == "created":
            tid2, _ = db.create_task(
                conn, kind="foreground", platform="openjarvis", state="created", digest="f" * 64, timeout=60
            )
            with pytest.raises(ValueError, match="Invalid task transition"):
                db.transition_task(conn, tid2, bad_to)
            return
        if bad_from in {"succeeded", "completion_uncertain", "timed_out"}:
            db.transition_task(conn, tid, "running")
        db.transition_task(conn, tid, bad_from)
        with pytest.raises(ValueError, match="Invalid task transition"):
            db.transition_task(conn, tid, bad_to)


def test_uncertain_and_started_tasks_never_replayed(tmp_path):
    with db.connect() as conn:
        claimed_id, _ = db.create_task(
            conn, kind="background", platform="openjarvis", state="queued", digest="a" * 64, timeout=60,
            durable_payload={"task": "claimed", "cwd": str(tmp_path)},
        )
        db.transition_task(conn, claimed_id, "claimed")
        running_id, _ = db.create_task(
            conn, kind="background", platform="openjarvis", state="queued", digest="b" * 64, timeout=60,
            durable_payload={"task": "running", "cwd": str(tmp_path)},
        )
        db.transition_task(conn, running_id, "running")
        uncertain_id, _ = db.create_task(
            conn, kind="background", platform="openjarvis", state="queued", digest="c" * 64, timeout=60,
            durable_payload={"task": "uncertain", "cwd": str(tmp_path)},
        )
        db.transition_task(conn, uncertain_id, "running")
        db.transition_task(conn, uncertain_id, "completion_uncertain")
        queued_id, _ = db.create_task(
            conn, kind="background", platform="openjarvis", state="queued", digest="d" * 64, timeout=60,
            durable_payload={"task": "queued", "cwd": str(tmp_path)},
        )

        recoverable, count = db.recover_background_tasks(conn)
        assert count == 2
        assert list(recoverable) == [queued_id]
        assert db.get_task(conn, claimed_id)["state"] == "interrupted"
        assert db.get_task(conn, running_id)["state"] == "interrupted"
        assert db.get_task(conn, uncertain_id)["state"] == "completion_uncertain"
        assert set(db.list_durable_payloads(conn)) == {queued_id}


def test_schema_version_and_corruption_fail_closed(tmp_path):
    with db.connect(check_integrity=True) as conn:
        with db.transaction(conn):
            conn.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (999, 'future', '2026-12-13T00:00:00+00:00')"
            )
    with pytest.raises(ValueError, match="Unsupported database schema version"):
        with db.connect():
            pass

    path = db.db_path()
    path.write_bytes(b"not a sqlite database")
    with pytest.raises(ValueError, match="Execution database error"):
        with db.connect():
            pass
    assert path.read_bytes() == b"not a sqlite database"


def test_legacy_tasks_migration_is_idempotent_and_preserves_originals(tmp_path):
    tid = str(uuid.uuid4())
    active_id = str(uuid.uuid4())
    stamp = "2026-12-13T10:00:00+00:00"
    legacy = {
        "version": 1,
        "tasks": [
            {"id": tid, "state": "succeeded", "platform": "openjarvis",
             "created_at": stamp, "updated_at": stamp, "approval_digest": "a" * 64, "exit_code": 0},
            {"id": active_id, "state": "running", "platform": "openjarvis",
             "created_at": stamp, "updated_at": stamp, "approval_digest": "b" * 64, "exit_code": None},
        ],
    }
    legacy_file = tmp_path / "tasks.json"
    legacy_file.write_text(json.dumps(legacy))
    rows = tasks.list_tasks()
    by_id = {r["id"]: r for r in rows}
    assert by_id[tid]["state"] == "succeeded"
    assert by_id[active_id]["state"] == "interrupted"
    # Second call is idempotent and leaves tasks.json untouched.
    assert len(tasks.list_tasks()) == 2
    assert json.loads(legacy_file.read_text()) == legacy


@pytest.mark.skipif(os.name != "posix", reason="sidecar permission checks are POSIX-only")
def test_secure_sidecars_tolerates_sidecar_vanishing_mid_check(tmp_path, monkeypatch):
    """Regression: CI run 49119860711 (py3.12) hit FileNotFoundError when a
    concurrent writer removed ecosystem.db-journal between lexists() and lstat()."""
    path = tmp_path / "ecosystem.db"
    path.write_bytes(b"")
    path.chmod(0o600)
    journal = Path(f"{path}-journal")
    journal.write_bytes(b"")
    journal.chmod(0o600)

    real_lstat = Path.lstat

    def racing_lstat(self, *a, **kw):
        if self == journal:
            journal.unlink()  # simulate the other connection finishing its commit
        return real_lstat(self, *a, **kw)

    monkeypatch.setattr(Path, "lstat", racing_lstat)
    db._secure_sidecars(path)  # must not raise


@pytest.mark.skipif(os.name != "posix", reason="sidecar permission checks are POSIX-only")
def test_secure_sidecars_still_rejects_unexpected_sidecar_type(tmp_path):
    path = tmp_path / "ecosystem.db"
    path.write_bytes(b"")
    Path(f"{path}-wal").mkdir()
    with pytest.raises(ValueError):
        db._secure_sidecars(path)


def test_connection_does_not_change_process_umask(monkeypatch):
    monkeypatch.setattr(os, "umask", lambda _: pytest.fail("process-wide umask changed"))
    with db.connect() as conn:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        if os.name == "posix":
            assert stat.S_IMODE(db.db_path().stat().st_mode) == 0o600


def test_recovered_state_in_public_history():
    with db.connect() as conn:
        tid, _ = db.create_task(conn, kind="background", state="queued",
                                platform="openjarvis", digest="a" * 64)
        db.recover_background_tasks(conn)
        assert db.get_task_events(conn, tid)[-1]["state"] == "blocked"


@pytest.mark.skipif(os.name != "posix", reason="POSIX symlink fixture")
def test_legacy_task_symlink_rejected(tmp_path):
    target = tmp_path / "other"
    target.write_text('{"version":1,"tasks":[]}')
    path = tmp_path / "tasks.json"
    path.symlink_to(target)
    with pytest.raises(ValueError, match="ledger"):
        migrations.load_legacy_tasks(path)


@pytest.fixture
def legacy_workflows(tmp_path):
    from jarvis_hub import checkpoints
    key = checkpoints._load_key(tmp_path, create=True)
    stamp = db.now_iso()
    rows = [dict(id=str(uuid.uuid4()), version=1, binding="a" * 64, created_at=stamp,
                 updated_at=stamp, timeout_per_step=60, state="failed",
                 steps=[dict(step=1, depends_on=[], status="failed", platform="openjarvis",
                             task_id=None, started_at=None, finished_at=None)]) for _ in range(2)]
    data = dict(version=1, workflows=rows, mac=checkpoints._digest(key, [1, rows]))
    (tmp_path / "workflows.json").write_text(json.dumps(data))
    return rows


def test_workflow_import_rollback_and_retry(legacy_workflows):
    with db.connect() as conn:
        conn.execute("""CREATE TEMP TRIGGER fail_second BEFORE INSERT ON workflows
                        WHEN (SELECT COUNT(*) FROM workflows) = 1
                        BEGIN SELECT RAISE(ABORT, 'second row'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="second row"):
            migrations.migrate_legacy_workflows(conn)
        assert db.list_workflows(conn) == []
        assert db.get_legacy_import(conn, "workflows.json") is None
        assert not conn.execute("SELECT * FROM approval_bindings").fetchall()
        conn.execute("DROP TRIGGER fail_second")
        assert migrations.migrate_legacy_workflows(conn) == 2
        assert migrations.migrate_legacy_workflows(conn) == 0
        assert db.list_workflows(conn) == legacy_workflows


@pytest.mark.parametrize("existing", [True, False])
def test_legacy_inspection_and_first_mutation(existing, legacy_workflows):
    from jarvis_hub import checkpoints
    if existing:
        with db.connect():
            pass
    assert len(checkpoints.public_rows()) == 2
    assert db.db_path().exists() == existing
    with checkpoints._store() as (rows, _):
        rows[0]["state"] = "cancelled"
    with db.connect(read_only=True) as conn:
        assert db.get_workflow(conn, legacy_workflows[0]["id"])["state"] == "cancelled"


def test_workflow_hydration_uses_one_snapshot(monkeypatch, legacy_workflows):
    with db.connect() as writer, db.connect(read_only=True) as reader:
        migrations.migrate_legacy_workflows(writer)
        original = db._hydrate_workflow

        def concurrent_change(conn, row):
            with db.transaction(writer):
                writer.execute("UPDATE workflows SET state='cancelled'")
                writer.execute("UPDATE workflow_steps SET status='cancelled'")
            return original(conn, row)

        monkeypatch.setattr(db, "_hydrate_workflow", concurrent_change)
        assert db.list_workflows(reader) == legacy_workflows
        assert not reader.in_transaction


def test_wal_setup_retries_only_transient_contention(monkeypatch):
    from unittest.mock import Mock
    conn = Mock()
    busy = sqlite3.OperationalError("database is locked")
    cursor = Mock()
    cursor.fetchone.return_value = ("wal",)
    conn.execute.side_effect = [busy, busy, cursor]
    delays = []
    monkeypatch.setattr(db.time, "sleep", delays.append)
    db._enable_wal(conn)
    assert delays == [0.005, 0.01]
    assert all(args.args == ("PRAGMA journal_mode = WAL",) for args in conn.execute.call_args_list)
    conn.execute.side_effect = sqlite3.OperationalError("disk I/O error")
    with pytest.raises(sqlite3.OperationalError, match="disk I/O"):
        db._enable_wal(conn)
    assert len(delays) == 2


def test_wal_setup_stops_at_deadline(monkeypatch):
    from unittest.mock import Mock
    conn = Mock()
    conn.execute.side_effect = sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(db.time, "monotonic", iter([0, 5]).__next__)
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        db._enable_wal(conn)
    assert conn.execute.call_count == 1


def test_store_and_get_review_evidence(tmp_path):
    with db.connect() as conn:
        wid = str(uuid.uuid4())
        db.create_workflow(conn, wid=wid, binding="x", timeout_per_step=30, steps=[
            {"step": 1, "status": "succeeded", "depends_on": []},
            {"step": 2, "status": "planned", "depends_on": [1]},
        ])
        conn.execute("UPDATE workflow_steps SET task_id=?, platform='openjarvis' WHERE workflow_id=? AND step_number=1",
                     (str(uuid.uuid4()), wid))

        evidence_id = str(uuid.uuid4())
        task_id = str(uuid.uuid4())
        db.store_review_evidence(
            conn,
            evidence_id=evidence_id,
            workflow_id=wid,
            task_id=task_id,
            producer_step=1,
            consumer_step=2,
            reviewer_provider="review",
            review_policy_version=1,
            artifact_digests=["a" * 64, "b" * 64],
            verdict="passed",
            findings=[{"severity": "info", "summary": "All checks passed"}],
            evidence=[{"artifact": "artifact-001.txt", "quote": "verified"}],
            uncertainty="No unresolved uncertainty.",
            method="different_provider_independent_execution",
            reviewed_at="2026-12-16T00:00:00+00:00",
        )

        results = db.get_review_evidence(conn, wid)
        assert len(results) == 1
        assert results[0]["evidence_id"] == evidence_id
        assert results[0]["workflow_id"] == wid
        assert results[0]["task_id"] == task_id
        assert results[0]["producer_step"] == 1
        assert results[0]["consumer_step"] == 2
        assert results[0]["reviewer_provider"] == "review"
        assert results[0]["review_policy_version"] == 1
        assert results[0]["artifact_digests"] == ["a" * 64, "b" * 64]
        assert results[0]["verdict"] == "passed"
        assert results[0]["findings"] == [{"severity": "info", "summary": "All checks passed"}]
        assert results[0]["evidence"] == [{"artifact": "artifact-001.txt", "quote": "verified"}]
        assert results[0]["uncertainty"] == "No unresolved uncertainty."
        assert results[0]["method"] == "different_provider_independent_execution"
        assert results[0]["reviewed_at"] == "2026-12-16T00:00:00+00:00"

        # Test filtering by producer_step
        results = db.get_review_evidence(conn, wid, producer_step=1)
        assert len(results) == 1

        results = db.get_review_evidence(conn, wid, producer_step=2)
        assert len(results) == 0


def test_claim_next_queued_task_skips_invalid_workspace(tmp_path):
    """Regression: claim_next_queued_task must skip tasks with invalid, deleted,
    or inaccessible workspace directories without crashing the supervisor."""
    with db.connect() as conn:
        # Valid task with existing workspace (priority 5)
        valid_tid, _ = db.create_task(
            conn,
            kind="background",
            platform="openjarvis",
            state="queued",
            digest="a" * 64,
            priority=5,
            timeout=60,
            durable_payload={"task": "valid task", "cwd": str(tmp_path)},
        )
        # Task with nonexistent workspace (priority 9 - highest)
        db.create_task(
            conn,
            kind="background",
            platform="openjarvis",
            state="queued",
            digest="b" * 64,
            priority=9,
            timeout=60,
            durable_payload={"task": "nonexistent workspace", "cwd": str(tmp_path / "nonexistent")},
        )
        # Task with deleted workspace (create then delete) (priority 8)
        deleted_dir = tmp_path / "deleted"
        deleted_dir.mkdir()
        db.create_task(
            conn,
            kind="background",
            platform="openjarvis",
            state="queued",
            digest="c" * 64,
            priority=8,
            timeout=60,
            durable_payload={"task": "deleted workspace", "cwd": str(deleted_dir)},
        )
        deleted_dir.rmdir()  # Delete the directory

    # Claim should succeed for valid task, skip invalid ones
    with db.connect() as conn:
        claimed = db.claim_next_queued_task(conn, "worker-1")

    assert claimed is not None
    claimed_task, payload = claimed
    assert claimed_task["id"] == valid_tid
    assert claimed_task["state"] == "claimed"
    assert payload["task"] == "valid task"

    # Invalid workspace tasks become visibly blocked and lose their stored payload
    with db.connect() as conn:
        queued = conn.execute("SELECT id FROM tasks WHERE state='queued'").fetchall()
        assert queued == []
        blocked = conn.execute(
            "SELECT id, failure_class FROM tasks WHERE state='blocked' ORDER BY priority DESC"
        ).fetchall()
        assert [row["failure_class"] for row in blocked] == ["workspace_missing", "workspace_missing"]
        payload_ids = {row["task_id"] for row in conn.execute("SELECT task_id FROM task_payloads").fetchall()}
        assert valid_tid in payload_ids and len(payload_ids) == 1
