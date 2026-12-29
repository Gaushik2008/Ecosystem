"""Deterministic, local text-emotion cues. Never a diagnosis and never persisted with raw text.

Only the user's words are examined by the caller. Results carry labels and scores, never the input,
so a prompt or event can be built without copying private conversation text into metadata.
"""
from __future__ import annotations

import re

_WORD = re.compile(r"[a-z']+")
_LEXICON = {
    "stressed": ("stressed", "stress", "overwhelmed", "overwhelm", "anxious", "anxiety", "panic",
                 "panicking", "pressure", "deadline", "deadlines", "too much", "can't cope", "cant cope"),
    "excited": ("excited", "exciting", "happy", "thrilled", "amazing", "wonderful", "awesome",
                "delighted", "can't wait", "cant wait"),
    "grateful": ("thanks", "thank", "grateful", "appreciate", "appreciated", "thankful"),
    "sad": ("sad", "lonely", "alone", "down", "upset", "heartbroken", "miserable", "grieving"),
    "angry": ("angry", "mad", "furious", "frustrated", "annoyed", "irritated", "livid"),
    "tired": ("tired", "exhausted", "drained", "sleepy", "worn out", "burnt out", "burned out"),
    "calm": ("calm", "relaxed", "peaceful", "content", "okay", "fine", "good"),
}
_META = {
    "stressed": {"arousal": 0.8, "valence": -0.5},
    "excited": {"arousal": 0.8, "valence": 0.8},
    "grateful": {"arousal": 0.45, "valence": 0.8},
    "sad": {"arousal": 0.25, "valence": -0.7},
    "angry": {"arousal": 0.85, "valence": -0.7},
    "tired": {"arousal": 0.2, "valence": -0.25},
    "calm": {"arousal": 0.25, "valence": 0.5},
}
# Priority when the same sentence contains several cues (e.g. "lonely and sad" -> sad).
_PRIORITY = ("stressed", "angry", "sad", "grateful", "excited", "tired", "calm")
_GUIDANCE = {
    "stressed": "The user sounds stressed. Acknowledge the pressure briefly, then offer one calm, "
                "concrete next step. Be supportive; this is a language cue, not a medical diagnosis.",
    "excited": "The user sounds excited. Match some of their energy while staying clear and useful. "
               "This is a language cue, not a diagnosis.",
    "grateful": "The user sounds grateful. Respond warmly and briefly; do not overdo it. "
                "This is a language cue, not a diagnosis.",
    "sad": "The user sounds sad or low. Respond gently and without judgement, offering company or "
           "one small practical step; do not diagnose or claim to be a therapist.",
    "angry": "The user sounds frustrated or angry. Stay calm, acknowledge the issue, and avoid "
             "arguing or blaming. This is a language cue, not a diagnosis.",
    "tired": "The user sounds tired. Keep the answer short and low-effort, and avoid piling on "
             "tasks. This is a language cue, not a diagnosis.",
    "calm": "The user sounds calm. Keep the reply natural and helpful. This is a language cue, "
            "not a diagnosis.",
}


def analyze(text: str) -> dict:
    """Classify a user utterance using a small fixed English lexicon.

    Returns ``label``, ``intensity`` (0..1), ``arousal`` and ``valence`` (-1..1). The input text
    is never included in the result. Raises ValueError for non-text input or oversized input.
    """
    if not isinstance(text, str):
        raise ValueError("Emotion analysis needs text.")
    if len(text) > 20000:
        raise ValueError("Text is too long for emotion analysis.")
    lowered = text.casefold()
    words = set(_WORD.findall(lowered))
    counts = {}
    for label, cues in _LEXICON.items():
        count = 0
        for cue in cues:
            if " " in cue or "'" in cue:
                count += lowered.count(cue)
            elif cue in words:
                count += 1
        if count:
            counts[label] = count
    if not counts:
        return {"label": "neutral", "intensity": 0.0, "arousal": 0.0, "valence": 0.0}
    label = next((name for name in _PRIORITY if name in counts), max(counts, key=counts.get))
    intensity = round(min(1.0, 0.35 + 0.2 * (counts[label] - 1) + 0.1 * (len(counts) - 1)), 2)
    return {"label": label, "intensity": intensity, **_META[label]}


def guidance(result: dict | None) -> str:
    """A safe response-style instruction for a result from analyze(). Empty when neutral."""
    if not isinstance(result, dict):
        return ""
    label = result.get("label")
    if label not in _GUIDANCE:
        return ""
    return _GUIDANCE[label]


__all__ = ["analyze", "guidance"]
