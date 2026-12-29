"""Read-only planner answers shared by local chat clients."""
import re
from datetime import date, timedelta

_CLOSED = {"planner": 1, "project": 3, "agent": 3, "hack": 3, "intern": 4}
_KINDS = {"task": "planner", "project": "project", "hackathon": "hack",
          "internship": "intern", "agent": "agent"}


def intent(text, previous=None):
    q = " ".join(text.casefold().replace("’", "'").split()).strip(" .!?")
    q = re.sub(r"^(?:hey |hi )?(?:jarvis[, ]+)?(?:please )?", "", q)
    q = re.sub(r"\b(?:tmrw|tmr|tomorow|tomorrrow)\b", "tomorrow", q)
    q = re.sub(r"\b(?:abt|abou?t)\b", "about", q)
    q = re.sub(r"^(?:can|could|would) you ", "", q)
    if re.fullmatch(r"(?:what|how|why) (?:is|are|does|do) (?:a |an )?(?:deadlines?|pending|overdue|projects?|tasks?|internships?|hackathons?)(?: mean| work| in .+)?", q):
        return None
    if previous and re.fullmatch(r"(?:(?:what|how) about |and |only )?(?:today|tomorrow|this week|overdue)", q):
        return {**previous, "period": q.split()[-1]}
    if re.fullmatch(r"(?:plan (?:my day|today)|what (?:should|do|can) i (?:do|work on|focus on)(?: now| next| first| today)?|what(?:'s| is) next)", q):
        return {"view": "priority", "period": "all"}
    if re.fullmatch(r"(?:which project has (?:the )?(?:nearest|next|closest) deadline|what(?:'s| is) (?:my |the )?(?:next|nearest|closest) deadline)", q):
        return {"view": "nearest", "period": "all", "kind": "project" if q.startswith("which") else None}
    match = re.fullmatch(
        r"(?:(?:show|list|tell|get)(?: me)? |what(?:'s|s| is| are)? |do i have |is there |are there )?"
        r"(?:(?:all|my|the|any|anything|everything|still) )*"
        r"(?:(pending|open|unfinished|overdue|upcoming|due)(?: |$))?"
        r"(?:(task|project|hackathon|internship|agent)s?(?: |$))?"
        r"(?:(pending|left|due|deadlines?|overdue)(?: |$))?"
        r"(?:(today|tomorrow|this week)(?: |$))?"
        r"(?:(?:for|in|on) (.{1,80}))?", q)
    if not match or not any(match.groups()[:3]):
        return None
    status, kind, ending, period, topic = match.groups()
    if not status and not ending and not period and not topic:
        return None
    return {"view": "dated" if ending in ("deadline", "deadlines", "due") or status in ("due", "upcoming") else "open",
            "period": "overdue" if "overdue" in (status, ending) else period or "all",
            "kind": _KINDS.get(kind), "topic": topic}


def answer(spec, items, today=None):
    today = today or date.today()
    period, view = spec["period"], spec["view"]
    topic = spec.get("topic")
    rows = []
    for item in items:
        kind = item["k"]
        if kind not in _CLOSED or item["st"] >= _CLOSED[kind]:
            continue
        if spec.get("kind") and kind != spec["kind"]:
            continue
        if topic and not re.search(r"(?<!\w)" + re.escape(topic) + r"(?!\w)", item["t"].casefold()):
            continue
        due = date.fromisoformat(item["d"]) if item.get("d") else None
        if not due and (period != "all" or view in ("dated", "nearest")):
            continue
        if period == "today" and due != today:
            continue
        if period == "tomorrow" and due != today + timedelta(days=1):
            continue
        if period in ("week", "this week") and not today <= due <= today + timedelta(days=6-today.weekday()):
            continue
        if period == "overdue" and due >= today:
            continue
        if view == "nearest" and due < today:
            continue
        extra = item.get("x") or {}
        tm = extra.get("tm", "")
        title = " ".join(item["t"].split())[:160]
        label = due.isoformat() if due else "no deadline"
        if due and due < today:
            label += " (overdue)"
        rows.append(((due or date.max, tm or "24:00", -int(extra.get("p", 0)), title),
                     f"{title} — {label}" + (f" {tm}" if tm else "")))
    if not rows:
        return "I found no matching open entries in your planner."
    rows.sort()
    limit = {"priority": 3, "nearest": 1}.get(view, 10)
    heading = {"priority": "Start here, in deadline order", "nearest": "Next deadline"}.get(view, "Open entries")
    lines = [heading] + [f"{i}. {v}" for i, (_, v) in enumerate(rows[:limit], 1)]
    if len(rows) > limit and view != "nearest":
        lines.append(f"{len(rows)-limit} more matching entries.")
    return "\n".join(lines)
