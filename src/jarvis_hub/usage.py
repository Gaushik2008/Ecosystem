"""Local token and estimated-cost ledger shared by local and hosted inference.

This file records only counters and estimated cost. It never stores prompts,
outputs, API keys or request identifiers. Estimated costs are not billed costs.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

from jarvis_hub import storage

_MAX_COUNT = 10**12


class UsageError(ValueError):
    """Raised when the local usage ledger is corrupt. Fails closed."""


def _path() -> Path:
    return storage.default_state_dir() / "model-usage.json"


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _empty(day: str) -> dict:
    return {
        "version": 1, "day": day, "month": day[:7],
        "local_requests": 0, "local_prompt_tokens": 0, "local_completion_tokens": 0,
        "cloud_requests": 0, "cloud_prompt_tokens": 0, "cloud_completion_tokens": 0,
        "cloud_estimated_cost": 0.0, "cloud_cost_estimated": False,
    }


def _number(value) -> int:
    return type(value) is int and 0 <= value <= _MAX_COUNT


def _read(path: Path, day: str) -> dict:
    empty = _empty(day)
    storage.assert_storage_safe(path.parent)
    try:
        with path.open("rb") as handle:
            value = json.loads(handle.read(8193))
        if (not isinstance(value, dict) or set(value) != set(empty) or value["version"] != 1
                or not isinstance(value["day"], str) or not isinstance(value["month"], str)
                or datetime.strptime(value["day"], "%Y-%m-%d").date().isoformat() != value["day"]
                or value["month"] != value["day"][:7] or value["day"] > day
                or any(not _number(value[k]) for k in (
                    "local_requests", "local_prompt_tokens", "local_completion_tokens",
                    "cloud_requests", "cloud_prompt_tokens", "cloud_completion_tokens"))
                or type(value["cloud_estimated_cost"]) not in (int, float)
                or not math.isfinite(value["cloud_estimated_cost"])
                or not 0 <= value["cloud_estimated_cost"] <= 10**9
                or type(value["cloud_cost_estimated"]) is not bool):
            raise ValueError
        if value["month"] == empty["month"]:
            for key in ("cloud_requests", "cloud_prompt_tokens", "cloud_completion_tokens",
                        "cloud_estimated_cost"):
                empty[key] = value[key]
            empty["cloud_cost_estimated"] = value["cloud_cost_estimated"]
        if value["day"] == day:
            for key in ("local_requests", "local_prompt_tokens", "local_completion_tokens",
                        "cloud_requests", "cloud_prompt_tokens", "cloud_completion_tokens",
                        "cloud_estimated_cost"):
                empty[key] = value[key]
            empty["cloud_cost_estimated"] = value["cloud_cost_estimated"]
        return empty
    except FileNotFoundError:
        return empty
    except (OSError, ValueError, TypeError, RecursionError):
        raise UsageError("Local usage ledger is unreadable or invalid.") from None


def _token_count(value):
    return value if type(value) is int and 0 <= value <= _MAX_COUNT else 0


def record(kind: str, *, prompt_tokens=None, completion_tokens=None,
           estimated_cost=None) -> None:
    """Best-effort counter update. Never raises into the inference path."""
    if kind not in ("local", "cloud"):
        return
    path = _path()
    try:
        day = _today()
        with storage.writer_lock(path.with_suffix(".lock"), wait=2):
            try:
                data = _read(path, day)
            except UsageError:
                data = _empty(day)
            data[f"{kind}_requests"] += 1
            data[f"{kind}_prompt_tokens"] += _token_count(prompt_tokens)
            data[f"{kind}_completion_tokens"] += _token_count(completion_tokens)
            if kind == "cloud" and isinstance(estimated_cost, (int, float)):
                if math.isfinite(estimated_cost) and 0 <= estimated_cost <= 10**9:
                    data["cloud_estimated_cost"] = round(
                        float(data["cloud_estimated_cost"]) + float(estimated_cost), 6)
                    data["cloud_cost_estimated"] = True
            storage.save_json(path, data)
    except (OSError, ValueError):
        return


def summary() -> dict:
    """Return today's and this month's counters. Raises UsageError if corrupt."""
    day = _today()
    data = _read(_path(), day)
    return {
        "version": 1, "day": data["day"], "month": data["month"],
        "today": {
            "local_requests": data["local_requests"],
            "local_prompt_tokens": data["local_prompt_tokens"],
            "local_completion_tokens": data["local_completion_tokens"],
            "cloud_requests": data["cloud_requests"],
            "cloud_prompt_tokens": data["cloud_prompt_tokens"],
            "cloud_completion_tokens": data["cloud_completion_tokens"],
            "cloud_estimated_cost": data["cloud_estimated_cost"],
            "cloud_cost_estimated": data["cloud_cost_estimated"],
        },
        "month": {
            "cloud_requests": data["cloud_requests"],
            "cloud_prompt_tokens": data["cloud_prompt_tokens"],
            "cloud_completion_tokens": data["cloud_completion_tokens"],
            "cloud_estimated_cost": data["cloud_estimated_cost"],
            "cloud_cost_estimated": data["cloud_cost_estimated"],
        },
        "cost_note": "Costs are estimates from configured prices, never billed amounts.",
    }
