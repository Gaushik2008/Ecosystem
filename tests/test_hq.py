"""JARVIS Command Centre persistence, migration, timer and API contracts."""
import time

import pytest

from jarvis_hub import db, hq_store
from test_dashboard import hub, request  # noqa: F401  (fixture)


def item(i, k="planner", t=None, d="", st=0, **extra):
    return {"id": f"id{i}", "k": k, "t": t or f"Task {i}", "d": d, "st": st, **extra}


def dash(**over):
    base = {k: {} for k in hq_store._DASH_OBJECTS}
    base.update(book="", goal="", wheel=[5] * 6, habits=[])
    return {**base, **over}


def test_state_round_trip_and_version_conflict():
    assert hq_store.get_state() == {"version": 0, "items": [], "dash": None}
    saved = hq_store.save_state([item(1, d="2027-01-05"), item(2, "hack", "Hack X", st=1,
                                                              x={"team": "Solo", "link": "https://x"})], dash(), 0)
    assert saved == {"version": 1, "changed": 3, "spawned": 0}
    state = hq_store.get_state()
    assert [i["id"] for i in state["items"]] == ["id1", "id2"] and state["items"][1]["x"]["team"] == "Solo"
    with pytest.raises(hq_store.Conflict) as stale:
        hq_store.save_state([], None, 0)
    assert stale.value.state["version"] == 1 and len(stale.value.state["items"]) == 2
    assert hq_store.save_state(state["items"], state["dash"], 1) == {"version": 1, "changed": 0, "spawned": 0}


@pytest.mark.parametrize("bad", [
    item(1, k="unknown"), item(1, st=2), item(1, d="2027-02-30"), {**item(1), "t": "  "}, item(1, t="a\x00b"),
    {**item(1), "evil": 1}, item(1, x={"company": "not for planner"}), {**item(1), "id": "../x"},
])
def test_invalid_items_are_rejected(bad):
    with pytest.raises(ValueError):
        hq_store.save_state([bad], None, 0)
    assert hq_store.get_state()["items"] == []


def test_duplicate_ids_and_bad_dash_rejected():
    with pytest.raises(ValueError):
        hq_store.save_state([item(1), item(1)], None, 0)
    with pytest.raises(ValueError):
        hq_store.save_state([], dash(wheel=[11] * 6), 0)


def test_events_describe_each_change():
    hq_store.save_state([item(1), item(2)], None, 0)
    hq_store.save_state([item(1, st=1), item(3)], None, 1)
    events = [(e["category"], e["entity_id"]) for e in hq_store.activity()["events"] if e["entity_type"] == "hq"]
    assert events[-3:] == [("item.status", "id1"), ("item.created", "id3"), ("item.deleted", "id2")]


def test_browser_import_is_idempotent_and_never_overwrites():
    hq_store.save_state([item(1, t="Server copy")], dash(goal="server"), 0)
    browser = [item(1, t="Browser copy"), item(2, t="Task 2"), item(9, t="task 2"), item(3)]
    first = hq_store.import_browser(browser, dash(goal="browser"))
    assert (first["imported"], first["skipped"], first["dash_imported"]) == (2, 2, False)
    again = hq_store.import_browser(browser, dash(goal="browser"))
    assert again["imported"] == 0 and again["version"] == first["version"]
    state = hq_store.get_state()
    assert [i["t"] for i in state["items"]] == ["Server copy", "Task 2", "Task 3"]
    assert state["dash"]["goal"] == "server"


def test_focus_timer_survives_and_records_history(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(hq_store.time, "time", lambda: now[0])
    assert hq_store.timer_state()["active"] is False
    hq_store.timer_action("start", 25)
    now[0] += 60
    paused = hq_store.timer_action("pause")
    assert paused["paused"] and paused["remaining_seconds"] == 24 * 60
    now[0] += 3600  # paused time does not count
    assert hq_store.timer_state()["remaining_seconds"] == 24 * 60
    hq_store.timer_action("resume")
    now[0] += 24 * 60 + 1
    done = hq_store.timer_state()  # a fresh read settles completion, e.g. after a dashboard refresh
    assert done["active"] is False and done["history"][0]["completed"] == 1
    assert done["history"][0]["focused_seconds"] == 25 * 60
    with pytest.raises(ValueError):
        hq_store.timer_action("pause")
    with pytest.raises(ValueError):
        hq_store.timer_action("start", 0)


def test_stopping_records_partial_session(monkeypatch):
    now = [5000.0]
    monkeypatch.setattr(hq_store.time, "time", lambda: now[0])
    hq_store.timer_action("start", 10)
    now[0] += 120
    stopped = hq_store.timer_action("stop")
    assert stopped["active"] is False and stopped["history"][0] == {
        "started_ts": 5000.0, "ended_ts": 5120.0, "planned_seconds": 600, "focused_seconds": 120, "completed": 0}


def test_vitals_are_measured_not_invented():
    vitals = hq_store.vitals()
    assert vitals["health"]["cpu_count"] and vitals["running"] == 0 and vitals["tasks_error"] is None


def test_existing_v3_database_migrates_without_losing_rows():
    with db.connect() as conn:
        db.record_event(conn, "task", "x", "state", state="running")
        conn.execute("DROP TABLE hq_items")
        conn.execute("DELETE FROM schema_migrations WHERE version = 4")
        # Recreate the schema-3 event table with its narrower CHECK, keeping the rows.
        conn.execute("ALTER TABLE runtime_events RENAME TO old_events")
        conn.execute(db._SCHEMA_SQL[db._SCHEMA_SQL.index("CREATE TABLE IF NOT EXISTS runtime_events"):].split(");")[0]
                     .replace(", 'hq'", "") + ")")
        conn.execute("INSERT INTO runtime_events SELECT * FROM old_events")
        conn.execute("DROP TABLE old_events")
    with db.connect() as conn:  # reconnect: the migration runs and must keep the event
        assert "'hq'" in conn.execute("SELECT sql FROM sqlite_master WHERE name='runtime_events'").fetchone()[0]
    hq_store.save_state([item(1)], None, 0)
    with db.connect() as conn:
        assert conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 4
    assert any(e["entity_type"] == "task" for e in hq_store.activity()["events"])


def test_http_api(hub):
    assert request(hub, "/v1/hq", auth=False)[0] == 401
    assert request(hub, "/v1/hq/state", "POST", {"items": [], "dash": None, "base_version": 0}, auth=False)[0] == 401
    code, body, _ = request(hub, "/v1/hq/state", "POST", {"items": [item(1)], "dash": None, "base_version": 0})
    assert (code, body["version"]) == (200, 1)
    code, body, _ = request(hub, "/v1/hq/state", "POST", {"items": [], "dash": None, "base_version": 0})
    assert code == 409 and body["state"]["items"][0]["id"] == "id1"
    assert request(hub, "/v1/hq/state", "POST", {"items": [item(1, k="x")], "dash": None, "base_version": 1})[0] == 400
    assert request(hub, "/v1/hq/state", "POST", {"items": []})[0] == 400
    assert request(hub, "/v1/hq/import", "POST", {"items": [item(2)], "dash": None})[1]["imported"] == 1
    assert request(hub, "/v1/hq")[1]["version"] == 2
    assert request(hub, "/v1/hq/timer", "POST", {"action": "start", "minutes": 5})[1]["active"] is True
    assert request(hub, "/v1/hq/timer", "POST", {"action": "explode"})[0] == 400
    assert request(hub, "/v1/hq/timer")[1]["planned_seconds"] == 300
    assert request(hub, "/v1/hq/activity")[1]["events"]
    assert request(hub, "/v1/hq/vitals")[0] == 200


@pytest.mark.parametrize("text,ok", [
    ("/help", True), ("/tasks", True), ("/tasks list", True), ("/agents", True),
    ("/agents use codex", False), ("/settings set x y", False), ("/memory delete abc", False),
    ("/services up", False), ("/projects add .", False), ("tasks", False), ("/unknown", False), ('/tasks "', False),
])
def test_command_bar_runs_only_read_only_commands(hub, text, ok):
    code, body, _ = request(hub, "/v1/hq/command", "POST", {"text": text})
    assert (code == 200) is ok
    if ok:
        assert "text" in body
