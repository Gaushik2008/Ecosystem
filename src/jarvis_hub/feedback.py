"""Explicit routing preferences stored as aggregate local counts only."""

from __future__ import annotations

import json

from jarvis_hub.profiles import DEFAULT_PROFILES, DIMENSIONS
from jarvis_hub.storage import default_state_dir, save_json, writer_lock

OUTCOMES = ("helpful", "unhelpful")
CAPABILITIES = set(DIMENSIONS) - {"private", "free"}
Counts = dict[str, dict[str, dict[str, int]]]


def _valid(data: Counts) -> bool:
    return isinstance(data, dict) and all(
        pid in DEFAULT_PROFILES and isinstance(caps, dict) and all(
            cap in CAPABILITIES and isinstance(counts, dict) and all(
                key in OUTCOMES and type(n) is int and 0 <= n <= 2**53
                for key, n in counts.items()
            ) for cap, counts in caps.items()
        ) for pid, caps in data.items()
    )


def load() -> Counts:
    path = default_state_dir() / "feedback.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if _valid(data):
            return data
    except FileNotFoundError:
        return {}
    except (ValueError, RecursionError):
        pass
    raise ValueError(f"Invalid feedback file at {path}. Repair it or use feedback clear --yes.")


def record(platform: str, outcome: str, needs: dict[str, float]) -> None:
    if platform not in DEFAULT_PROFILES or outcome not in OUTCOMES:
        raise ValueError("Unknown platform or outcome.")
    caps = sorted(CAPABILITIES.intersection(needs))
    if "private" in needs or not caps:
        raise ValueError("Feedback needs a non-sensitive task with a recognized capability.")
    folder = default_state_dir()
    with writer_lock(folder / "feedback.lock"):
        data = load()
        for cap in caps:
            counts = data.setdefault(platform, {}).setdefault(cap, {})
            counts[outcome] = min(2**53, counts.get(outcome, 0) + 1)
        save_json(folder / "feedback.json", data)


def clear() -> None:
    folder = default_state_dir()
    with writer_lock(folder / "feedback.lock"):
        (folder / "feedback.json").unlink(missing_ok=True)


def adjustment(data: Counts, platform: str, needs: dict[str, float]) -> float:
    """Smooth each capability with two neutral votes and cap the total effect at ten points."""
    total = 0.0
    for cap, weight in needs.items():
        counts = data.get(platform, {}).get(cap, {})
        good, bad = (counts.get(key, 0) for key in OUTCOMES)
        total += weight * (good - bad) / (good + bad + 2)
    return 10 * total / (sum(needs.values()) or 1)
