"""Regression: a version-3 database missing an older table must self-heal."""

import sqlite3

from jarvis_hub import db


def test_missing_workflow_artifacts_table_is_recreated(tmp_path):
    with db.connect() as conn:
        conn.execute("INSERT INTO tasks (id, kind, platform, state, priority, timeout, created_at, updated_at, created_ts, updated_ts)"
                     " VALUES (?, 'foreground', 'openjarvis', 'succeeded', 0, 600, '2026-01-01T00:00:00+00:00',"
                     " '2026-01-01T00:00:00+00:00', 1, 1)",
                     ("00000000-0000-4000-8000-000000000001",))
    path = db.db_path()
    raw = sqlite3.connect(path)
    raw.execute("DROP TABLE workflow_artifacts")
    raw.execute("DELETE FROM schema_migrations WHERE version = 2")
    raw.commit()
    raw.close()
    with db.connect() as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        versions = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
        assert "workflow_artifacts" in tables
        assert versions == set(range(1, db.SCHEMA_VERSION + 1))
        kept = conn.execute("SELECT id FROM tasks").fetchall()
        assert [row[0] for row in kept] == ["00000000-0000-4000-8000-000000000001"]
