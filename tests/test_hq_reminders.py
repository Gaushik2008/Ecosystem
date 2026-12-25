"""Recurring tasks, opt-in reminders, quiet hours, duplicate suppression and briefing."""
from datetime import date, datetime

import pytest

from jarvis_hub import hq_reminders as rem, hq_store
from test_dashboard import hub, request  # noqa: F401


def ts(y, m, d, h=12):
    return datetime(y, m, d, h).timestamp()


@pytest.mark.parametrize("due,repeat,today,expected", [
    ("2027-01-04", "daily", "2027-01-04", "2027-01-05"),
    ("2027-01-01", "daily", "2027-01-10", "2027-01-11"),      # overdue rolls past today
    ("2027-01-08", "weekdays", "2027-01-08", "2027-01-11"),   # Friday -> Monday
    ("2027-01-04", "weekly", "2027-01-04", "2027-01-11"),
    ("2027-01-31", "monthly", "2027-01-31", "2027-02-28"),    # clamps to month end
])
def test_next_due(due, repeat, today, expected):
    assert rem.next_due(due, repeat, date.fromisoformat(today)) == expected


def test_completing_a_recurring_task_creates_the_next_once_and_survives_restart():
    task = {"id": "gym", "k": "planner", "t": "Gym", "d": date.today().isoformat(), "st": 0, "x": {"repeat": "daily"}}
    hq_store.save_state([task], None, 0)
    hq_store.save_state([{**task, "st": 1}], None, 1)
    items = hq_store.get_state()["items"]  # a fresh read, as after a restart
    assert [(i["id"].split("_r")[0], i["st"]) for i in items] == [("gym", 1), ("gym", 0)]
    nxt = items[1]
    assert nxt["d"] > task["d"] and nxt["x"] == {"repeat": "daily"}
    # Saving the same state again must not create a duplicate.
    hq_store.save_state(items, None, hq_store.get_state()["version"])
    assert len(hq_store.get_state()["items"]) == 2
    with pytest.raises(ValueError):
        hq_store.save_state([{**task, "x": {"repeat": "hourly"}}], None, hq_store.get_state()["version"])


def test_reminders_are_opt_in_quiet_and_sent_once():
    hq_store.save_state([
        {"id": "t1", "k": "planner", "t": "Revise DSA", "d": "2027-03-01", "st": 0},
        {"id": "h1", "k": "hack", "t": "Hack X", "d": "", "st": 1, "x": {"submission": "2027-03-02"}},
        {"id": "i1", "k": "intern", "t": "Acme", "d": "", "st": 1, "x": {"followup": "2027-02-20"}},
        {"id": "done", "k": "planner", "t": "Old", "d": "2027-03-01", "st": 1},
    ], None, 0)
    noon = ts(2027, 3, 1)
    assert rem.tick(noon) == []                                  # disabled by default
    rem.update_settings({"enabled": True, "health": False, "quiet_start": 22, "quiet_end": 7})
    assert rem.tick(ts(2027, 3, 1, 23)) == []                   # quiet hours
    sent = rem.tick(noon)
    assert sorted(sent) == sorted(["Task “Revise DSA” is due today", "Submission for “Hack X” is due on 2027-03-02",
                                   "Follow-up for “Acme” is overdue"])
    assert rem.tick(noon + 600) == []                           # duplicate suppression
    assert len(rem.tick(ts(2027, 3, 2))) == 3                   # a new day reminds again
    events = [e for e in hq_store.activity()["events"] if e["category"] == "reminder"]
    assert len(events) == 6


def test_settings_validation():
    with pytest.raises(ValueError):
        rem.update_settings({"enabled": "yes"})
    with pytest.raises(ValueError):
        rem.update_settings({"quiet_start": 30})
    with pytest.raises(ValueError):
        rem.update_settings({"shell": "rm"})


def test_briefing_uses_persisted_data():
    hq_store.save_state([{"id": "t1", "k": "planner", "t": "Ship demo", "d": date.today().isoformat(), "st": 0}], None, 0)
    text = rem.briefing()["text"]
    assert "Ship demo" in text and "due within a week" in text and "Focused 0 minutes" in text


def test_http(hub):
    assert request(hub, "/v1/hq/reminders", auth=False)[0] == 401
    assert request(hub, "/v1/hq/reminders")[1]["enabled"] is False
    assert request(hub, "/v1/hq/reminders", "POST", {"enabled": True})[1]["enabled"] is True
    assert request(hub, "/v1/hq/reminders", "POST", {"enabled": 1})[0] == 400
    assert "text" in request(hub, "/v1/hq/briefing")[1]
