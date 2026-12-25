"""Persistent JARVIS Command Centre data: tracker items, the personal dashboard
document and the focus timer. Every change is recorded as a runtime event, so
the existing /v1/events stream delivers it to all open dashboards."""
from __future__ import annotations

import json
import re
import time
from datetime import date
from typing import Any

from jarvis_hub import db

# Status labels live in hq.js; the server only needs how many each kind has.
STATUS_COUNT = {"planner": 2, "agent": 4, "project": 4, "hack": 5, "intern": 6}
EXTRA_KEYS = {
    "planner": {"note", "repeat", "url"},
    "agent": {"repo", "note"},
    "project": {"repo", "note", "progress"},
    "hack": {"link", "team", "round", "result", "submission", "note"},
    "intern": {"company", "role", "link", "applied", "interview", "followup", "note"},
}
MAX_ITEMS = 2000
MAX_TITLE = 300
MAX_EXTRA = 1000
PLANNER_KEYS = {"tm", "p", "sub"}  # every kind: time of day, priority, checklist steps (JSON)
MAX_STEPS_JSON = 4000
MAX_DASH_BYTES = 256 * 1024
MAX_FOCUS_MINUTES = 999
_ID = re.compile(r"[A-Za-z0-9_-]{1,40}")
_DASH_OBJECTS = ("top", "water", "sleep", "focus", "mood", "energy", "line", "pages")


class Conflict(Exception):
    """The client edited an older version; carries the authoritative state."""

    def __init__(self, state: dict):
        super().__init__("The command centre changed in another window.")
        self.state = state


def _date(value: Any, *, empty: bool = True) -> str:
    if value in ("", None) and empty:
        return ""
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Dates must be YYYY-MM-DD.")
    date.fromisoformat(value)
    return value


def validate_item(raw: Any) -> dict:
    if not isinstance(raw, dict) or not {"id", "k", "t", "st"} <= set(raw) or set(raw) - {"id", "k", "t", "d", "st", "dn", "x"}:
        raise ValueError("Each item needs id, k, t and st only.")
    kind, title, status = raw["k"], raw["t"], raw["st"]
    if not isinstance(raw["id"], str) or not _ID.fullmatch(raw["id"]):
        raise ValueError("Invalid item id.")
    if kind not in STATUS_COUNT:
        raise ValueError("Unknown item kind.")
    if not isinstance(title, str) or not title.strip() or len(title) > MAX_TITLE or not title.isprintable():
        raise ValueError("Item titles must be 1 to 300 printable characters.")
    if type(status) is not int or not 0 <= status < STATUS_COUNT[kind]:
        raise ValueError("Invalid item status.")
    extra = raw.get("x") or {}
    if not isinstance(extra, dict) or set(extra) - EXTRA_KEYS[kind] - PLANNER_KEYS or not all(
            isinstance(v, str) and len(v) <= (MAX_STEPS_JSON if k == "sub" else MAX_EXTRA) for k, v in extra.items()):
        raise ValueError("Invalid details for this item kind.")
    if extra.get("repeat") not in (None, "", "daily", "weekdays", "weekly", "monthly"):
        raise ValueError("Repeat must be daily, weekdays, weekly or monthly.")
    if not _planner_fields_ok(extra):
        raise ValueError("Invalid time, priority, link or steps.")
    return {"id": raw["id"], "k": kind, "t": title.strip(), "d": _date(raw.get("d", "")),
            "st": status, "dn": _date(raw.get("dn", "")), "x": {k: v for k, v in extra.items() if v}}


def _planner_fields_ok(extra: dict) -> bool:
    """Planner fields kept in the details: time HH:MM, priority 1-3, an http(s) link, up to 20 steps."""
    if "tm" in extra and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", extra["tm"]):
        return False
    if "p" in extra and extra["p"] not in ("1", "2", "3"):
        return False
    if extra.get("url") and not re.match(r"https?://", extra["url"], re.I):
        return False
    if extra.get("sub"):
        try:
            steps = json.loads(extra["sub"])
        except ValueError:
            return False
        if not isinstance(steps, list) or len(steps) > 20 or not all(
                isinstance(s, dict) and set(s) == {"t", "done"} and isinstance(s["t"], str)
                and len(s["t"]) <= 120 and type(s["done"]) is bool for s in steps):
            return False
    return True


def validate_items(raw: Any) -> list[dict]:
    if not isinstance(raw, list) or len(raw) > MAX_ITEMS:
        raise ValueError(f"Provide a list of at most {MAX_ITEMS} items.")
    items = [validate_item(item) for item in raw]
    if len({item["id"] for item in items}) != len(items):
        raise ValueError("Item ids must be unique.")
    return items


def validate_dash(raw: Any) -> dict | None:
    """Mirror of hq.js dvalid(), plus a size bound."""
    if raw is None:
        return None
    try:
        size = len(json.dumps(raw, allow_nan=False))
    except (TypeError, ValueError):
        raise ValueError("Dashboard data must be plain JSON.") from None
    if size > MAX_DASH_BYTES or not isinstance(raw, dict):
        raise ValueError("Dashboard data is too large or malformed.")
    if not all(isinstance(raw.get(k), dict) for k in _DASH_OBJECTS):
        raise ValueError("Dashboard data is missing a section.")
    if not all(isinstance(v, list) and all(isinstance(x, dict) and isinstance(x.get("t"), str) for x in v)
               for v in raw["top"].values()):
        raise ValueError("Invalid top priorities.")
    wheel = raw.get("wheel")
    if (not isinstance(raw.get("book"), str) or not isinstance(raw.get("goal"), str)
            or not isinstance(wheel, list) or len(wheel) != 6
            or not all(type(n) in (int, float) and 1 <= n <= 10 for n in wheel)):
        raise ValueError("Invalid book, goal or life-balance wheel.")
    sw = raw.get("sw")  # stopwatch: 25 minutes of work, 5 of break
    if sw is not None and not (isinstance(sw, dict) and set(sw) == {"on", "phase", "acc", "since", "total"}
                               and type(sw["on"]) is bool and sw["phase"] in ("work", "break")
                               and all(type(sw[k]) in (int, float) and 0 <= sw[k] < 1e14 for k in ("acc", "since", "total"))):
        raise ValueError("Invalid stopwatch state.")
    habits = raw.get("habits")
    if not isinstance(habits, list) or not all(isinstance(h, dict) and isinstance(h.get("n"), str)
                                               and isinstance(h.get("days"), dict) for h in habits):
        raise ValueError("Invalid habits.")
    return raw


def _row_item(row) -> dict:
    item = {"id": row["id"], "k": row["kind"], "t": row["title"], "d": row["due"], "st": row["status"]}
    if row["done_on"]:
        item["dn"] = row["done_on"]
    extra = json.loads(row["extra_json"]) if row["extra_json"] else {}
    if extra:
        item["x"] = extra
    return item


def _norm(item: dict) -> dict:
    return {k: v for k, v in item.items() if not (k in ("dn", "x") and not v)}


def _doc(conn, name: str):
    row = conn.execute("SELECT body_json, version FROM hq_documents WHERE name=?", (name,)).fetchone()
    return (json.loads(row["body_json"]), row["version"]) if row else (None, 0)


def _put_doc(conn, name: str, body, version: int) -> None:
    conn.execute("""INSERT INTO hq_documents (name, body_json, version, updated_ts) VALUES (?, ?, ?, ?)
                    ON CONFLICT(name) DO UPDATE SET body_json=excluded.body_json,
                    version=excluded.version, updated_ts=excluded.updated_ts""",
                 (name, json.dumps(body, separators=(",", ":")), version, time.time()))


def _read(conn) -> dict:
    items = [_row_item(r) for r in conn.execute("SELECT * FROM hq_items ORDER BY position")]
    dash, _ = _doc(conn, "dash")
    _, version = _doc(conn, "state")
    return {"version": version, "items": items, "dash": dash}


def get_state() -> dict:
    with db.connect() as conn:
        return _read(conn)


def _write_items(conn, items: list[dict], now: float) -> list[tuple[str, dict | None]]:
    old = {r["id"]: _row_item(r) for r in conn.execute("SELECT * FROM hq_items")}
    changes = []
    for pos, item in enumerate(items):
        before = old.pop(item["id"], None)
        row = (item["k"], item["t"], item["d"], item["st"], item.get("dn", ""),
               json.dumps(item["x"]) if item.get("x") else None, pos)
        if before is None:
            conn.execute("""INSERT INTO hq_items (kind, title, due, status, done_on, extra_json, position,
                            id, created_ts, updated_ts) VALUES (?,?,?,?,?,?,?,?,?,?)""", (*row, item["id"], now, now))
            changes.append(("item.created", item))
        elif _norm(before) != _norm(item):
            conn.execute("""UPDATE hq_items SET kind=?, title=?, due=?, status=?, done_on=?, extra_json=?,
                            position=?, updated_ts=? WHERE id=?""", (*row, now, item["id"]))
            changes.append(("item.status" if before["st"] != item["st"] else "item.updated", item))
        else:
            conn.execute("UPDATE hq_items SET position=? WHERE id=?", (pos, item["id"]))
    for gone in old.values():
        conn.execute("DELETE FROM hq_items WHERE id=?", (gone["id"],))
        changes.append(("item.deleted", gone))
    return changes


def save_state(items: Any, dash: Any, base_version: Any) -> dict:
    """Replace the tracker atomically; refuse writes based on a stale version."""
    items = validate_items(items)
    dash = validate_dash(dash)
    if type(base_version) is not int or base_version < 0:
        raise ValueError("base_version must be a non-negative integer.")
    now = time.time()
    with db.connect() as conn, db.transaction(conn):
        _, version = _doc(conn, "state")
        if base_version != version:
            raise Conflict(_read(conn))
        from jarvis_hub.hq_reminders import recurrences
        spawned = recurrences(items, date.today())  # next occurrence of completed recurring tasks
        items = items + spawned
        if len(items) > MAX_ITEMS:
            raise ValueError(f"At most {MAX_ITEMS} items.")
        changes = _write_items(conn, items, now)
        old_dash, _ = _doc(conn, "dash")
        if dash is not None and dash != old_dash:
            _put_doc(conn, "dash", dash, version + 1)
            changes.append(("dash.updated", None))
        if changes:
            version += 1
            _put_doc(conn, "state", {}, version)
            for category, item in changes[:50]:
                _event(conn, category, item, version)
        return {"version": version, "changed": len(changes), "spawned": len(spawned)}


def _event(conn, category: str, item: dict | None, version: int) -> None:
    detail = {"version": version}
    if item:
        detail.update(kind=item["k"], title=item["t"][:120], status=item["st"])
    db.record_event(conn, "hq", item["id"] if item else "dash", category, state=category.split(".")[-1], detail=detail)


def import_browser(items: Any, dash: Any) -> dict:
    """Idempotent one-way migration from browser localStorage.

    Items already on the server (same id, or same kind/title/date) are skipped,
    and the browser dashboard only fills an empty server dashboard."""
    items = validate_items(items)
    dash = validate_dash(dash)
    now = time.time()
    with db.connect() as conn, db.transaction(conn):
        state = _read(conn)
        ids = {i["id"] for i in state["items"]}
        keys = {(i["k"], i["t"].casefold(), i["d"]) for i in state["items"]}
        added = [i for i in items if i["id"] not in ids and (i["k"], i["t"].casefold(), i["d"]) not in keys
                 and not keys.add((i["k"], i["t"].casefold(), i["d"]))]
        if len(state["items"]) + len(added) > MAX_ITEMS:
            raise ValueError("Import would exceed the item limit.")
        dash_imported = dash is not None and state["dash"] is None
        if added or dash_imported:
            version = state["version"] + 1
            _write_items(conn, state["items"] + added, now)
            if dash_imported:
                _put_doc(conn, "dash", dash, version)
            _put_doc(conn, "state", {}, version)
            db.record_event(conn, "hq", "import", "import.browser", state="imported",
                            detail={"version": version, "items": len(added), "dash": dash_imported})
        return {"imported": len(added), "skipped": len(items) - len(added), "dash_imported": dash_imported,
                **_read(conn)}


# Focus timer -----------------------------------------------------------------

def _timer_settle(conn, timer: dict | None, now: float) -> dict | None:
    if timer and not timer["paused"] and now >= timer["ends_ts"]:
        focused = timer["accrued"] + (timer["ends_ts"] - timer["segment_ts"])
        _record_session(conn, timer, timer["ends_ts"], focused, True)
        return None
    return timer


def _record_session(conn, timer: dict, end: float, focused: float, completed: bool) -> None:
    conn.execute("""INSERT INTO hq_focus_sessions (started_ts, ended_ts, planned_seconds, focused_seconds, completed)
                    VALUES (?,?,?,?,?)""", (timer["started_ts"], end, timer["planned"], int(focused), int(completed)))
    db.record_event(conn, "hq", "timer", "timer.completed" if completed else "timer.stopped",
                    state="completed" if completed else "stopped",
                    detail={"focused_seconds": int(focused), "planned_seconds": timer["planned"]})


def _timer_view(conn, timer: dict | None, now: float) -> dict:
    start_of_day = time.mktime(date.today().timetuple())
    total, count = conn.execute("""SELECT COALESCE(SUM(focused_seconds),0), COUNT(*) FROM hq_focus_sessions
                                   WHERE ended_ts >= ? AND completed=1""", (start_of_day,)).fetchone()
    history = [dict(r) for r in conn.execute(
        """SELECT started_ts, ended_ts, planned_seconds, focused_seconds, completed
           FROM hq_focus_sessions ORDER BY id DESC LIMIT 10""")]
    view = {"active": timer is not None, "today_focused_seconds": total, "today_sessions": count,
            "history": history, "server_time": now}
    if timer:
        view.update(paused=timer["paused"], planned_seconds=timer["planned"], ends_ts=timer["ends_ts"],
                    remaining_seconds=timer["remaining"] if timer["paused"] else max(0, timer["ends_ts"] - now))
    return view


def timer_state() -> dict:
    now = time.time()
    with db.connect() as conn, db.transaction(conn):
        timer, version = _doc(conn, "timer")
        settled = _timer_settle(conn, timer, now)
        if settled is not timer:
            _put_doc(conn, "timer", None, version + 1)
        return _timer_view(conn, settled, now)


def timer_action(action: Any, minutes: Any = None) -> dict:
    if action not in ("start", "pause", "resume", "stop"):
        raise ValueError("Timer action must be start, pause, resume or stop.")
    now = time.time()
    with db.connect() as conn, db.transaction(conn):
        timer, version = _doc(conn, "timer")
        timer = _timer_settle(conn, timer, now)
        if action == "start":
            if type(minutes) is not int or not 1 <= minutes <= MAX_FOCUS_MINUTES:
                raise ValueError(f"Focus length must be 1 to {MAX_FOCUS_MINUTES} minutes.")
            if timer:
                _record_session(conn, timer, now, _focused(timer, now), False)
            timer = {"started_ts": now, "segment_ts": now, "ends_ts": now + minutes * 60,
                     "planned": minutes * 60, "accrued": 0.0, "paused": False, "remaining": None}
        elif timer is None:
            raise ValueError("No focus session is running.")
        elif action == "pause" and not timer["paused"]:
            timer.update(paused=True, remaining=timer["ends_ts"] - now,
                         accrued=timer["accrued"] + now - timer["segment_ts"])
        elif action == "resume" and timer["paused"]:
            timer.update(paused=False, segment_ts=now, ends_ts=now + timer["remaining"], remaining=None)
        elif action == "stop":
            _record_session(conn, timer, now, _focused(timer, now), False)
            timer = None
        _put_doc(conn, "timer", timer, version + 1)
        if action != "stop":
            db.record_event(conn, "hq", "timer", "timer." + action, state=action,
                            detail={"planned_seconds": timer["planned"]} if timer else None)
        return _timer_view(conn, timer, now)


def _focused(timer: dict, now: float) -> float:
    return timer["accrued"] + (0 if timer["paused"] else now - timer["segment_ts"])


# Read models ------------------------------------------------------------------

def activity(limit: int = 40) -> dict:
    """Most recent real runtime events, oldest first, with the SSE cursor."""
    with db.connect() as conn:
        latest = db.latest_event_id(conn)
        events = db.events_after(conn, max(0, latest - limit), limit=limit)
    return {"cursor": latest, "events": events}


def vitals() -> dict:
    """Measured host and agent state. Missing measurements stay null."""
    from jarvis_hub import jarvis_health
    health = jarvis_health.snapshot()
    counts: dict[str, int] = {}
    tasks_error = None
    try:
        with db.connect() as conn:
            for row in conn.execute("SELECT state, COUNT(*) AS n FROM tasks GROUP BY state"):
                counts[row["state"]] = row["n"]
    except (OSError, ValueError) as exc:
        tasks_error = str(exc)[:200]
    load = health["load_average"][0] if health["load_average"] else None
    cpu = round(min(100.0, 100 * load / health["cpu_count"]), 1) if load is not None and health["cpu_count"] else None
    return {"health": health, "cpu_load_percent": cpu, "alerts": jarvis_health.alerts(health),
            "tasks": counts, "tasks_error": tasks_error,
            "running": sum(n for s, n in counts.items() if s in ("running", "launching", "stopping")),
            "queued": sum(n for s, n in counts.items() if s in ("queued", "pending", "approved")),
            "failed": sum(n for s, n in counts.items() if s in ("failed", "timed_out", "interrupted")),
            "succeeded": counts.get("succeeded", 0)}
