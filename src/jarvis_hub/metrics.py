"""Read-only aggregate metrics for retained execution records."""
from __future__ import annotations

import os
import sqlite3

from jarvis_hub import checkpoints, db
from jarvis_hub.profiles import DEFAULT_PROFILES


def _counts(states):
    return {key: 0 for key in sorted(states)} | {"other": 0}


def _label(value, allowed):
    return value if value in allowed else "other"


def _timing(samples):
    return {"samples": len(samples), "mean_seconds": round(sum(samples) / len(samples), 3) if samples else None}


def _sample(samples, start, end):
    # Limit timestamps to non-negative Unix times representable by datetime.
    if (isinstance(start, (float, int)) and isinstance(end, (float, int))
            and 0 <= start <= end < 253402300800):
        samples.append(end - start)


def _collect(conn):
    tasks = {kind: _counts(db.TASK_STATES) for kind in ("foreground", "background")}
    providers = {}
    reliability = {}
    workflows = _counts(checkpoints.WORKFLOW_STATES)
    steps = _counts(checkpoints.STEP_STATES)
    waits, durations = [], []
    recoveries = retries = 0
    verified = {"passed": 0, "failed": 0}
    if conn is not None:
        conn.execute("BEGIN")
        version = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
        if version != db.SCHEMA_VERSION:
            raise ValueError("Unsupported schema.")
        for row in conn.execute("SELECT state FROM workflows"):
            workflows[_label(row[0], workflows)] += 1
        for row in conn.execute("SELECT status FROM workflow_steps"):
            steps[_label(row[0], steps)] += 1

        for status, count in conn.execute("""
            SELECT e.state, COUNT(*) FROM runtime_events e
            JOIN tasks t ON t.id=e.entity_id
            WHERE e.entity_type='task' AND e.category='verification'
            GROUP BY e.state
        """):
            if status in verified:
                verified[status] = count

        # Join retained events to retained tasks. A pruned start never counts as zero time.
        rows = conn.execute("""
            SELECT t.kind, t.platform, t.state,
                MAX(CASE WHEN e.category='state' AND e.state='queued' THEN e.created_ts END),
                MAX(CASE WHEN e.category='claim' AND e.state='claimed' THEN e.created_ts END),
                MAX(CASE WHEN e.category='state' AND e.state='running' THEN e.created_ts END),
                MAX(CASE WHEN e.category='state' AND e.state=t.state THEN e.created_ts END),
                SUM(CASE WHEN e.category='recovery' THEN 1 ELSE 0 END),
                SUM(CASE WHEN e.category='retry' THEN 1 ELSE 0 END),
                t.failure_class,
                MAX(CASE WHEN e.category='verification' AND e.state='passed' THEN 1 ELSE 0 END),
                MAX(CASE WHEN e.category='verification' AND e.state='failed' THEN 1 ELSE 0 END)
            FROM tasks t LEFT JOIN runtime_events e
              ON e.entity_type='task' AND e.entity_id=t.id
            GROUP BY t.id
        """)
        for (kind, platform, state, queued, claimed, started, finished, recovered, retried,
             failure, passed, failed) in rows:
            if kind not in tasks:
                raise ValueError("Invalid task kind.")
            tasks[kind][_label(state, db.TASK_STATES)] += 1
            provider = _label(platform, DEFAULT_PROFILES)
            outcomes = providers.setdefault(provider, {"succeeded": 0, "failed": 0, "timed_out": 0})
            if state in outcomes:
                outcomes[state] += 1
                _sample(durations, started, finished)
            stats = reliability.setdefault(provider, {
                "successes": 0, "failures": 0, "retries": 0,
                "verification_passed": 0, "verification_failed": 0, "durations": []})
            stats["retries"] += retried
            stats["verification_passed"] += passed
            stats["verification_failed"] += failed
            # Require recorded start and finish. Exclude pre-launch failures
            # explicitly classified by the dispatcher. Older unclassified failures count.
            if started is not None and finished is not None:
                if state == "succeeded":
                    stats["successes"] += 1
                    _sample(stats["durations"], started, finished)
                elif state == "timed_out" or (state == "failed" and failure in {None,
                        "execution_timeout", "task_failure", "invalid_output", "verification_failed"}):
                    stats["failures"] += 1
                    _sample(stats["durations"], started, finished)
            if kind == "background":
                _sample(waits, queued, claimed)
            recoveries += recovered
            retries += retried

    for stats in reliability.values():
        stats["duration"] = _timing(stats.pop("durations"))
        checks = stats["verification_passed"] + stats["verification_failed"]
        stats["verification_rate"] = round(stats["verification_passed"] / checks, 4) if checks else None
    for outcomes in providers.values():
        total = sum(outcomes.values())
        outcomes["success_rate"] = round(outcomes["succeeded"] / total, 4) if total else None
    return {
        "version": 1, "database_present": conn is not None,
        "tasks": tasks, "workflows": workflows, "workflow_steps": steps,
        "verification": verified, "reliability": reliability,
        "providers": providers, "queue_wait": _timing(waits),
        "execution": _timing(durations), "task_recovery_events": recoveries, "retry_events": retries,
    }


def snapshot():
    """Never migrate, recover, or expose prompts, identifiers or free-form fields."""
    if not os.path.lexists(db.db_path()):
        return _collect(None)
    try:
        with db.connect(read_only=True) as conn:
            return _collect(conn)
    except sqlite3.DatabaseError as exc:
        raise ValueError("Execution metrics unavailable.") from exc


def render(report):
    if not report["database_present"]:
        return "No execution database found."
    lines = ["Retained execution records"]
    for label, counts in (*report["tasks"].items(), ("workflows", report["workflows"]),
                          ("workflow steps", report["workflow_steps"])):
        values = ", ".join(f"{state} {n}" for state, n in counts.items() if n)
        lines.append(f"{label.capitalize()}  {values or 'none'}")
    for provider, outcomes in sorted(report["providers"].items()):
        rate = outcomes["success_rate"]
        lines.append(f"{provider} success rate  " + (f"{rate:.1%}" if rate is not None else "unavailable"))
    for key in ("queue_wait", "execution"):
        timing = report[key]
        value = f"{timing['mean_seconds']} s" if timing["samples"] else "unavailable"
        lines.append(f"Mean {key.replace('_', ' ')}  {value} ({timing['samples']} samples)")
    lines.append(f"Task recovery events  {report['task_recovery_events']}")
    return "\n".join(lines)
