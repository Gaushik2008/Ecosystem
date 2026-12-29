"""Opt-in proactive assistance for the Command Centre: recurring tasks, reminders,
health alerts and a deterministic daily briefing. Reminders are runtime events,
sent at most once per item and day, never during quiet hours, and never act on
anything: they only inform."""
from __future__ import annotations

import calendar
import re
import time
from datetime import date, datetime, timedelta
from typing import Any

from jarvis_hub import db, hq_store

REPEATS = ("daily", "weekdays", "weekly", "monthly")
DEFAULT_SETTINGS = {"enabled": False, "quiet_start": 22, "quiet_end": 7, "lead_days": 1, "health": True,
                    "proactive": False, "proactive_max_per_hour": 2}
PROACTIVE_HISTORY = 50
_CLOSED = {"planner": 1, "agent": 3, "project": 3, "hack": 3, "intern": 4}


def closed(item: dict) -> bool:
    return item["st"] >= _CLOSED[item["k"]] if item["k"] in ("hack", "intern") else item["st"] == _CLOSED[item["k"]]


def next_due(due: str, repeat: str, today: date) -> str:
    """The first occurrence after `due` that is later than today."""
    d = date.fromisoformat(due)
    while True:
        if repeat == "daily":
            d += timedelta(days=1)
        elif repeat == "weekdays":
            d += timedelta(days=3 if d.weekday() == 4 else 2 if d.weekday() == 5 else 1)
        elif repeat == "weekly":
            d += timedelta(days=7)
        else:
            month = d.month % 12 + 1
            year = d.year + (d.month == 12)
            d = d.replace(year=year, month=month, day=min(d.day, calendar.monthrange(year, month)[1]))
        if d > today:
            return d.isoformat()


def recurrences(items: list[dict], today: date) -> list[dict]:
    """Next occurrences for completed recurring planner tasks that do not exist yet."""
    ids = {i["id"] for i in items}
    out = []
    for item in items:
        repeat = (item.get("x") or {}).get("repeat")
        if item["k"] != "planner" or repeat not in REPEATS or not closed(item) or not item["d"]:
            continue
        due = next_due(item["d"], repeat, today)
        root = re.sub(r"_r\d{8}$", "", item["id"])[:30]
        new_id = f"{root}_r{due.replace('-', '')}"
        if new_id in ids:
            continue
        ids.add(new_id)
        out.append({"id": new_id, "k": "planner", "t": item["t"], "d": due, "st": 0, "dn": "",
                    "x": {k: v for k, v in item["x"].items() if k in ("repeat", "note", "tm", "p", "url")}})
    return out


def settings() -> dict:
    with db.connect() as conn:
        body, _ = hq_store._doc(conn, "notify")
    return {**DEFAULT_SETTINGS, **(body or {})}


def update_settings(raw: Any) -> dict:
    if not isinstance(raw, dict) or set(raw) - set(DEFAULT_SETTINGS):
        raise ValueError("Unknown reminder setting.")
    merged = {**settings(), **raw}
    if (type(merged["enabled"]) is not bool or type(merged["health"]) is not bool
            or type(merged["proactive"]) is not bool
            or not all(type(merged[k]) is int and 0 <= merged[k] <= 23 for k in ("quiet_start", "quiet_end"))
            or type(merged["lead_days"]) is not int or not 0 <= merged["lead_days"] <= 14
            or type(merged["proactive_max_per_hour"]) is not int or not 1 <= merged["proactive_max_per_hour"] <= 5):
        raise ValueError("Reminders need enabled/health booleans, proactive cap 1-5, quiet hours 0-23 and lead_days 0-14.")
    with db.connect() as conn, db.transaction(conn):
        _, version = hq_store._doc(conn, "notify")
        hq_store._put_doc(conn, "notify", merged, version + 1)
        db.record_event(conn, "hq", "notify", "notify.updated", state="enabled" if merged["enabled"] else "disabled")
    return merged


def quiet(hour: int, start: int, end: int) -> bool:
    return start != end and (start <= hour < end if start < end else hour >= start or hour < end)


def _candidates(items: list[dict], today: date, lead: int) -> list[tuple[str, str]]:
    horizon = today + timedelta(days=lead)
    out = []

    def due(key: str, value: str, text: str):
        try:
            d = date.fromisoformat(value)
        except (TypeError, ValueError):
            return
        if d <= horizon:
            when = "overdue" if d < today else "today" if d == today else f"on {d.isoformat()}"
            out.append((f"{key}:{value}", f"{text} {'is ' if when == 'overdue' else 'is due '}{when}"))

    for i in items:
        if closed(i):
            continue
        x = i.get("x") or {}
        label = {"planner": "Task", "agent": "Agent", "project": "Project", "hack": "Hackathon",
                 "intern": "Internship"}[i["k"]]
        if i["d"]:
            due(i["id"], i["d"], f"{label} “{i['t']}”")
        if i["k"] == "hack" and x.get("submission"):
            due(i["id"] + ":submission", x["submission"], f"Submission for “{i['t']}”")
        if i["k"] == "intern":
            for field, name in (("interview", "Interview"), ("followup", "Follow-up")):
                if x.get(field):
                    due(f"{i['id']}:{field}", x[field], f"{name} for “{i['t']}”")
    return out


def tick(now: float | None = None) -> list[str]:
    """Send pending reminders once. Returns the texts that were sent."""
    now = time.time() if now is None else now
    cfg = settings()
    local = datetime.fromtimestamp(now)
    if not cfg["enabled"] or quiet(local.hour, cfg["quiet_start"], cfg["quiet_end"]):
        return []
    today = local.date()
    texts = _candidates(hq_store.get_state()["items"], today, cfg["lead_days"])
    if cfg["health"]:
        from jarvis_hub import jarvis_health
        bucket = f"{today.isoformat()}T{local.hour // 6}"
        for alert in jarvis_health.alerts(jarvis_health.snapshot()):
            texts.append((f"health:{alert['metric']}:{bucket}",
                          f"{alert['metric'].title()} usage is {alert['used_percent']} percent"))
    sent = []
    with db.connect() as conn, db.transaction(conn):
        log, version = hq_store._doc(conn, "reminded")
        log = {k: v for k, v in (log or {}).items() if v >= (today - timedelta(days=14)).isoformat()}
        for key, text in texts:
            daily = f"{key}@{today.isoformat()}"
            if daily in log:
                continue
            log[daily] = today.isoformat()
            db.record_event(conn, "hq", key[:120], "reminder", state="reminder", detail={"text": text[:300]})
            sent.append(text)
        if sent:
            hq_store._put_doc(conn, "reminded", log, version + 1)
    return sent


def _proactive_candidates(now: float) -> list[tuple[str, str]]:
    cfg = settings()
    local = datetime.fromtimestamp(now)
    today = local.date()
    items = hq_store.get_state()["items"]
    out = []
    for key, text in _candidates(items, today, cfg["lead_days"]):
        # One quiet, opt-in nudge per due item, never a command or automatic action.
        if text.startswith("Task"):
            prompt = text + ". Would a short focus block help?"
        else:
            prompt = text + ". Would you like to review it?"
        out.append((key, prompt))
    # Deterministic order (nearest due first) and bounded volume.
    out.sort(key=lambda pair: pair[0])
    return out


def proactive_history() -> dict:
    with db.connect() as conn:
        body, _ = hq_store._doc(conn, "proactive")
    body = body if isinstance(body, dict) else {}
    return {"sent": list(body.get("sent") or [])[-PROACTIVE_HISTORY:],
            "count": len(body.get("sent") or [])}


def proactive_tick(now: float | None = None) -> list[dict]:
    """Opt-in, quiet-hours-aware, deduplicated, hourly-rate-limited local suggestions.

    Returns the suggestions created by this call. Suggestions are stored as runtime history and
    events only; nothing is sent over the network and nothing is changed or executed.
    """
    now = time.time() if now is None else float(now)
    cfg = settings()
    if not cfg["enabled"] or not cfg["proactive"]:
        return []
    local = datetime.fromtimestamp(now)
    if quiet(local.hour, cfg["quiet_start"], cfg["quiet_end"]):
        return []
    today = local.date().isoformat()
    candidates = _proactive_candidates(now)
    sent_now = []
    with db.connect() as conn, db.transaction(conn):
        body, version = hq_store._doc(conn, "proactive")
        body = body if isinstance(body, dict) else {}
        log = {k: v for k, v in (body.get("log") or {}).items() if str(v).startswith(today)}
        history = list(body.get("sent") or [])
        hour_ago = now - 3600
        sent_timestamps = [float(e.get("ts", 0)) for e in history if float(e.get("ts", 0)) >= hour_ago]
        budget = max(0, cfg["proactive_max_per_hour"] - len(sent_timestamps))
        for key, text in candidates:
            daily = f"{key}@{today}"
            if daily in log or budget <= 0:
                continue
            entry = {"key": key, "text": text, "at": local.isoformat(timespec="seconds"), "ts": now}
            log[daily] = today
            history.append(entry)
            sent_now.append({"key": key, "text": text, "at": entry["at"]})
            budget -= 1
            db.record_event(conn, "hq", "proactive", "proactive.suggestion", state="suggestion",
                            detail={"text": text[:300]})
        if sent_now:
            hq_store._put_doc(conn, "proactive",
                              {"log": log, "sent": history[-PROACTIVE_HISTORY:]}, version + 1)
    return sent_now


def briefing(now: float | None = None) -> dict:
    """Deterministic daily briefing from persisted data and measured health."""
    from jarvis_hub import jarvis_briefing
    local = datetime.fromtimestamp(time.time() if now is None else now)
    today = local.date()
    state = hq_store.get_state()
    open_items = [i for i in state["items"] if not closed(i)]
    due = sorted((c for c in _candidates(open_items, today, 7)), key=lambda c: c[0].split(":")[-1])
    timer = hq_store.timer_state()
    lines = [jarvis_briefing.briefing(local.astimezone())["text"]]
    overdue = [t for _, t in due if "overdue" in t]
    lines.append(f"{len(overdue)} overdue, {len(due) - len(overdue)} due within a week." if due else "Nothing due within a week.")
    lines += [t + "." for _, t in due[:6]]
    focus = timer["today_focused_seconds"] // 60
    lines.append(f"Focused {focus} minutes today in {timer['today_sessions']} sessions."
                 + (" A 25-minute focus session would be a good start." if focus < 25 and not timer["active"] else ""))
    return {"text": " ".join(lines), "lines": lines, "due": [t for _, t in due]}


def loop(stopped, interval: float = 60.0) -> None:
    """Background reminder pass for the dashboard server; errors never stop it."""
    while not stopped.wait(interval):
        try:
            tick()
            proactive_tick()
        except Exception:  # noqa: BLE001 - a failed pass is retried next interval
            pass


__all__ = ["tick", "proactive_tick", "proactive_history", "briefing", "settings", "update_settings",
           "recurrences", "next_due", "loop"]
