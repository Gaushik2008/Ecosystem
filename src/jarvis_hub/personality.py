"""Persistent local assistant personality profile (stored in the encrypted-capable hub DB)."""
from __future__ import annotations

import re
from typing import Any

from jarvis_hub import db, hq_store

DEFAULTS = {
    "name": "JARVIS",
    "tone": "warm",
    "verbosity": "balanced",
    "humor": True,
    "empathy": True,
    "traits": [],
    "proactivity": "quiet",
}
TONES = {"warm", "formal", "playful", "concise", "direct", "neutral"}
VERBOSITIES = {"brief", "balanced", "detailed"}
PROACTIVITY = {"quiet", "balanced", "active"}
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9 _-]{0,23}")
_TRAIT = re.compile(r"[A-Za-z][A-Za-z0-9 _-]{0,23}")


def _validate(raw: Any) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("Personality must be a JSON object.")
    unknown = set(raw) - set(DEFAULTS)
    if unknown:
        raise ValueError("Unknown personality setting.")
    out = dict(raw)
    if "name" in out and (not isinstance(out["name"], str) or not _NAME.fullmatch(out["name"].strip())):
        raise ValueError("Name must be 1-24 letters, digits, spaces, hyphens or underscores.")
    if "name" in out:
        out["name"] = out["name"].strip()
    if "tone" in out and out["tone"] not in TONES:
        raise ValueError("Tone must be warm, formal, playful, concise, direct or neutral.")
    if "verbosity" in out and out["verbosity"] not in VERBOSITIES:
        raise ValueError("Verbosity must be brief, balanced or detailed.")
    if "proactivity" in out and out["proactivity"] not in PROACTIVITY:
        raise ValueError("Proactivity must be quiet, balanced or active.")
    for key in ("humor", "empathy"):
        if key in out and type(out[key]) is not bool:
            raise ValueError("Humor and empathy must be true or false.")
    if "traits" in out:
        traits = out["traits"]
        if (not isinstance(traits, list) or len(traits) > 8
                or not all(isinstance(t, str) and _TRAIT.fullmatch(t.strip()) for t in traits)):
            raise ValueError("Traits must be up to 8 short words.")
        out["traits"] = [t.strip() for t in traits]
    return out


def get() -> dict:
    with db.connect() as conn:
        body, _ = hq_store._doc(conn, "personality")
    if not isinstance(body, dict):
        return {**DEFAULTS, "traits": [], "saved": False}
    profile = {**DEFAULTS, **{k: v for k, v in body.items() if k in DEFAULTS}}
    profile["traits"] = list(profile.get("traits") or [])
    profile["saved"] = True
    return profile


def update(raw: Any) -> dict:
    changes = _validate(raw)
    with db.connect() as conn, db.transaction(conn):
        body, version = hq_store._doc(conn, "personality")
        current = {**DEFAULTS, **(body if isinstance(body, dict) else {})}
        merged = {**current, **changes}
        _validate({k: v for k, v in merged.items() if k in DEFAULTS})
        hq_store._put_doc(conn, "personality", merged, version + 1)
        db.record_event(conn, "hq", "personality", "personality.updated", state="saved",
                        detail={"tone": merged["tone"], "verbosity": merged["verbosity"]})
    return {**merged, "traits": list(merged.get("traits") or []), "saved": True}


def prompt_context() -> str:
    """Compact style context for the local chat system prompt. No private data."""
    p = get()
    traits = ", ".join(p.get("traits") or []) or "none"
    lines = [
        "Assistant personality profile (local, user-configurable):",
        f"- name: {p['name']}",
        f"- tone: {p['tone']}",
        f"- verbosity: {p['verbosity']}",
        f"- humor: {'on' if p['humor'] else 'off'}; empathy: {'on' if p['empathy'] else 'off'}",
        f"- proactivity: {p['proactivity']}",
        f"- traits: {traits}",
    ]
    context = "\n".join(lines)
    return context[:850]


__all__ = ["DEFAULTS", "get", "update", "prompt_context"]
