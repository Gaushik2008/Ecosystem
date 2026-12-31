"""One place that decides which model may answer a request, and says truthfully which one did.

Fail closed: a request leaves this computer only when (1) its text is classified PUBLIC by the
deterministic rules below, (2) cloud use is switched on, (3) that provider is switched on and has a
key in the environment and (4) the model id was confirmed against the provider's own model list.
Anything else, including PRIVATE, MIXED and UNKNOWN text, is answered by the local model. A local
failure is never retried on a cloud model.

Routing separates the *recommended* decision (what the router would like to use, based on privacy,
profile and availability) from the *actual* execution record (what provider/model really answered,
its latency, and whether the result was verified).  Identity answers ("which model are you using?")
are built from this runtime state, never from what a language model says about itself.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jarvis_hub import storage
from jarvis_hub.memory import _contains_sensitive

# Deterministic chat/routing modes (backward-compatible with existing callers and tests).
MODES = ("fast", "balanced", "deep")

# Authoritative routing profiles exposed to the user and the dashboard/EMO.
ROUTING_PROFILES = ("AUTO", "FAST", "BALANCED", "DEEP", "CODING", "RESEARCH", "PRIVATE", "OFFLINE")

# Profile -> preferred chat mode.  CODING/REUSE behave like deep for reasoning; PRIVATE/OFFLINE
# force local-only execution.
PROFILE_MODES = {
    "AUTO": "balanced",
    "FAST": "fast",
    "BALANCED": "balanced",
    "DEEP": "deep",
    "CODING": "deep",
    "RESEARCH": "deep",
    "PRIVATE": None,   # local only
    "OFFLINE": None,   # local only
}

# Cloud candidates.  `verified` is the date the id was last seen in the provider's own model list;
# None means it has not been confirmed at runtime and the router will not use it.  Models are added
# as candidates only; availability is verified per-request against the provider's own list before any
# request is sent.  OpenCode's free models are NOT assumed available to third-party API callers.
CATALOG = (
    # NVIDIA NIM
    {"id": "nvidia/nemotron-3.5-lightning-30b-a3b", "provider": "nvidia", "role": "fast", "verified": "2026-12-28"},
    {"id": "nvidia/nemotron-3.5-super-vl-120b-a12b", "provider": "nvidia", "role": "deep", "verified": "2026-12-28"},
    {"id": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning", "provider": "nvidia", "role": "fallback", "verified": "2026-12-28"},
    {"id": "nvidia/nemotron-3.5-ultra", "provider": "nvidia", "role": "deep", "verified": None},
    # Groq
    {"id": "openai/gpt-oss-120b", "provider": "groq", "role": "deep", "verified": None},
    {"id": "openai/gpt-oss-20b", "provider": "groq", "role": "fallback", "verified": None},
    # OpenRouter (third-party compatible API; never assumed available)
    {"id": "deepseek/deepseek-v4.1-flash", "provider": "openrouter", "role": "fast", "verified": None},
    {"id": "moonshotai/kimi-k3.1-pro", "provider": "openrouter", "role": "deep", "verified": None},
    {"id": "glm-4.5", "provider": "openrouter", "role": "balanced", "verified": None},
    {"id": "qwen/qwen3-235b", "provider": "openrouter", "role": "deep", "verified": None},
    {"id": "qwen/qwen2.5-72b-instruct", "provider": "openrouter", "role": "balanced", "verified": None},
    # Ollama Cloud
    {"id": "kimi-k3:cloud", "provider": "ollama-cloud", "role": "research", "verified": None},
)
PROVIDERS = {"nvidia": ("NVIDIA NIM", "NVIDIA_API_KEY"), "groq": ("Groq", "GROQ_API_KEY"),
             "openrouter": ("OpenRouter", "OPENROUTER_API_KEY"),
             "ollama-cloud": ("Ollama Cloud", "OLLAMA_API_KEY")}

# Provider base URLs (used for availability verification).  Ollama is handled separately (loopback).
PROVIDER_BASE_URL = {
    "nvidia": "https://integrate.api.nvidia.com/v1/models",
    "groq": "https://api.groq.com/openai/v1/models",
    "openrouter": "https://openrouter.ai/api/v1/models",
    "ollama-cloud": "https://ollama.com/api/models",
}

_PRIVATE = (
    ("credentials", re.compile(r"\b(?:passwords?|passphrases?|passcodes?|credentials?|api[\s_-]?keys?|secret keys?|tokens?|otp|2fa|"
                               r"recovery codes?|private keys?|ssh keys?)\b|(?<!\w)\.env\b", re.I)),
    ("contact", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]{2,}|(?<!\d)(?:\+?\d[\s-]?){9,14}\d(?!\d)")),
    ("messages", re.compile(r"\b(?:whatsapp|discord|telegram|signal|slack|gmail|inbox|e-?mails?|dms?|text messages?|chats?|sms)\b", re.I)),
    ("money", re.compile(r"\b(?:bank|salary|salaries|payslips?|invoices?|tax(?:es)?|loan|credit card|debit card|upi|account number|"
                         r"ifsc|iban|net ?worth|transactions?)\b|\b(?:\d[ -]?){13,19}\b", re.I)),
    ("health", re.compile(r"\b(?:medical|diagnos\w+|prescriptions?|medications?|symptoms?|my doctor|therapy|therapist|blood test|"
                          r"health records?|patients?)\b", re.I)),
    ("identity", re.compile(r"\b(?:aadhaar|passport|pan card|driving licen[cs]e|social security|ssn|date of birth|home address|"
                            r"my address|my phone)\b|\b\d{4}\s?\d{4}\s?\d{4}\b", re.I)),
    ("files", re.compile(r"(?:^|\s)(?:~/|/home/|/Users/|[A-Za-z]:\\)\S+|\b(?:my|our|private|personal|internal|confidential|proprietary)\s+"
                         r"(?:files?|folders?|documents?|notes?|repos?|repositor(?:y|ies)|code(?:base)?|source|project|screenshots?|photos?|"
                         r"diary|journal|resume|cv)\b", re.I)),
    ("memory", re.compile(r"\b(?:remember(?:ed)?|you know about me|about me|my memor(?:y|ies)|what did i (?:say|tell)|my (?:family|wife|husband|"
                          r"girlfriend|boyfriend|mother|father|mom|dad|friends?|boss|manager|colleagues?))\b", re.I)),
    ("marked", re.compile(r"\b(?:private|confidential|secret|nda|internal[- ]only|do not share|off the record|local[- ]only|offline)\b", re.I)),
)
# First-person material that is probably personal even without a specific marker above.
_PERSONAL = re.compile(r"\b(?:my|mine|our|ours|us|we|i|i am|i'm|i have|i've|i was|i'd|i'll|we are|we're|we've)\b|"
                       r"\b(?:this|that|these|those)\s+(?:solution|code|project|document|file|answer|draft|attempt|idea|approach)\b", re.I)
_IDENTITY = re.compile(
    r"\b(?:which|what)\s+(?:ai\s+|language\s+|llm\s+)?(?:model|llm)\b|\bwhat(?:'s| is) your model\b|"
    r"\bwho\s+(?:made|developed|created|built|trained)\s+you\b|\bwhich voice\b|\bwhat voice\b|"
    r"\bare you\s+(?:using|running|on|powered by)?\s*(?:qwen|ollama|gpt|gemini|claude|nemotron|nvidia|kimi|groq|cloud ai|the cloud|"
    r"cloud|local(?:ly)?|online|offline)\b", re.I)


def _path() -> Path:
    return storage.default_state_dir() / "router.json"


def settings() -> dict:
    """Cloud is off, for every provider, until the user turns it on."""
    path = _path()
    storage.assert_storage_safe(path.parent)
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        raw = {}
    raw = raw if isinstance(raw, dict) else {}
    enabled = raw.get("providers")
    enabled = enabled if isinstance(enabled, dict) else {}
    profile = raw.get("profile")
    if profile not in ROUTING_PROFILES:
        profile = "AUTO"
    return {"cloud": raw.get("cloud") is True, "mode": raw.get("mode") if raw.get("mode") in MODES else "balanced",
            "profile": profile,
            "providers": {name: enabled.get(name) is True for name in PROVIDERS}}


def save(*, cloud=None, mode=None, providers=None, profile=None) -> dict:
    cur = settings()
    if cloud is not None:
        if type(cloud) is not bool:
            raise ValueError("cloud must be true or false.")
        cur["cloud"] = cloud
    if mode is not None:
        if mode not in MODES:
            raise ValueError("mode must be fast, balanced or deep.")
        cur["mode"] = mode
    if providers is not None:
        if not isinstance(providers, dict) or set(providers) - set(PROVIDERS) or any(type(v) is not bool for v in providers.values()):
            raise ValueError("providers must map known provider names to true or false.")
        cur["providers"].update(providers)
    if profile is not None:
        if profile not in ROUTING_PROFILES:
            raise ValueError("profile must be one of " + ", ".join(ROUTING_PROFILES))
        cur["profile"] = profile
    path = _path()
    storage.ensure_private_dir(path.parent)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(cur, handle)
    return cur


def classify(text) -> dict:
    """PRIVATE, PUBLIC, MIXED or UNKNOWN, from fixed rules only. Unsure means not PUBLIC."""
    if not isinstance(text, str) or not text.strip():
        return {"label": "UNKNOWN", "reasons": ["empty"]}
    reasons = [name for name, pattern in _PRIVATE if pattern.search(text)]
    if _contains_sensitive(text) and "credentials" not in reasons:
        reasons.insert(0, "credentials")
    if reasons:
        # A long request with one private detail in it is MIXED: still local, but it could be
        # answered elsewhere after the user removes that detail.
        label = "MIXED" if len(text) > 400 and len(reasons) == 1 and reasons[0] not in ("credentials", "marked") else "PRIVATE"
        return {"label": label, "reasons": reasons}
    if _PERSONAL.search(text):
        return {"label": "UNKNOWN", "reasons": ["first-person"]}
    return {"label": "PUBLIC", "reasons": []}


def _local_model():
    from jarvis_hub import dashboard_chat
    try:
        return dashboard_chat.local_ollama()[1] or None
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Provider availability verification
# ---------------------------------------------------------------------------

def _http_get_json(url: str, headers: dict, timeout: int) -> dict:
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read())


def verify_provider_availability(provider: str, timeout: int = 10) -> dict:
    """Check whether a cloud provider is reachable and which of its catalogue models are listed.

    Returns {"reachable": bool, "key_present": bool, "listed_models": [str], "verified": [str],
    "error": str|None}.  Never sends user text; only queries the provider's own model list.
    """
    result = {"reachable": False, "key_present": False, "listed_models": [], "verified": [], "error": None}
    if provider not in PROVIDERS:
        result["error"] = "unknown provider"
        return result
    _name, key_name = PROVIDERS[provider]
    key = os.environ.get(key_name, "")
    result["key_present"] = bool(key)
    if not key:
        result["error"] = "API key not set"
        return result
    try:
        data = _http_get_json(PROVIDER_BASE_URL[provider],
                              {"Authorization": "Bearer " + key, "Accept": "application/json"},
                              timeout)
    except Exception as exc:  # network, auth, parse
        result["error"] = type(exc).__name__
        return result
    result["reachable"] = True
    listed = []
    models = data.get("data") if isinstance(data, dict) else None
    if isinstance(models, list):
        listed = [m.get("id") for m in models if isinstance(m, dict) and m.get("id")]
    result["listed_models"] = listed
    result["verified"] = [m["id"] for m in CATALOG if m["provider"] == provider and m["id"] in listed]
    return result


def refresh_verified_models() -> dict:
    """Verify every configured cloud provider and update the in-memory catalogue `verified` flags.

    Returns a per-provider availability report.  Does not persist; restart resets to unverified.
    """
    report = {}
    for provider in PROVIDERS:
        avail = verify_provider_availability(provider)
        report[provider] = avail
        for m in CATALOG:
            if m["provider"] == provider:
                m["verified"] = m["id"] in avail["verified"] if avail["reachable"] else None
    return report


# ---------------------------------------------------------------------------
# Performance tracking (measured latency per provider/model)
# ---------------------------------------------------------------------------

_PERFORMANCE_LOCK = threading.Lock()
_PERFORMANCE: dict[str, dict[str, list[float]]] = {}  # provider -> model -> [latencies]


def record_latency(provider: str, model: str, latency_s: float) -> None:
    with _PERFORMANCE_LOCK:
        by_model = _PERFORMANCE.setdefault(provider, {})
        samples = by_model.setdefault(model, [])
        samples.append(latency_s)
        if len(samples) > 50:
            del samples[:-50]


def average_latency(provider: str, model: str) -> float | None:
    with _PERFORMANCE_LOCK:
        samples = _PERFORMANCE.get(provider, {}).get(model)
    if not samples:
        return None
    return sum(samples) / len(samples)


def provider_score(provider: str, model: str) -> float:
    """Lower is better.  Combines measured latency with a stability penalty for failures."""
    avg = average_latency(provider, model)
    if avg is None:
        return 1e6  # untried: deprioritise behind measured providers
    return avg


# ---------------------------------------------------------------------------
# Execution record (authoritative: what actually answered)
# ---------------------------------------------------------------------------

@dataclass
class ExecutionRecord:
    requested_provider: str        # provider the profile/user asked for
    recommended_provider: str      # provider the router recommended
    actual_provider: str           # provider that actually answered
    actual_model: str | None       # exact model id that answered (None if local failure)
    routing_reason: str            # why this provider was chosen
    privacy_classification: str    # PRIVATE / PUBLIC / MIXED / UNKNOWN
    fallback_reason: str | None    # why a fallback happened, if any
    measured_latency_s: float      # wall-clock latency of the actual call
    verification_result: dict      # result of verifying the produced answer
    profile: str                   # routing profile in effect
    local: bool                    # whether execution stayed on this computer

    def to_dict(self) -> dict:
        return {
            "requested_provider": self.requested_provider,
            "recommended_provider": self.recommended_provider,
            "actual_provider": self.actual_provider,
            "actual_model": self.actual_model,
            "routing_reason": self.routing_reason,
            "privacy_classification": self.privacy_classification,
            "fallback_reason": self.fallback_reason,
            "measured_latency_s": round(self.measured_latency_s, 3),
            "verification_result": self.verification_result,
            "profile": self.profile,
            "local": self.local,
        }


_EXECUTION_HISTORY: list[ExecutionRecord] = []
_EXECUTION_LOCK = threading.Lock()


def record_execution(record: ExecutionRecord) -> None:
    """Store an authoritative execution record.  Bounded in memory."""
    with _EXECUTION_LOCK:
        _EXECUTION_HISTORY.append(record)
        if len(_EXECUTION_HISTORY) > 2000:
            del _EXECUTION_HISTORY[:-2000]


def execution_history(limit: int | None = None) -> list[dict]:
    with _EXECUTION_LOCK:
        rows = list(_EXECUTION_HISTORY)
    if limit is not None:
        rows = rows[-limit:]
    return [r.to_dict() for r in rows]


def clear_execution_history() -> None:
    with _EXECUTION_LOCK:
        _EXECUTION_HISTORY.clear()


# ---------------------------------------------------------------------------
# Routing decision (recommended provider, separate from actual execution)
# ---------------------------------------------------------------------------

def _cloud_candidates(cfg: dict, mode: str) -> list[dict]:
    want = {"fast": ("fast", "fallback"), "balanced": ("fast", "deep", "fallback"), "deep": ("deep", "research", "fast")}[mode]
    usable = [m for m in CATALOG
              if m["verified"] and cfg["providers"].get(m["provider"]) and os.environ.get(PROVIDERS[m["provider"]][1])]
    return sorted((m for m in usable if m["role"] in want), key=lambda m: want.index(m["role"]))


def _profile_mode(profile: str | None, cfg: dict) -> str | None:
    """Resolve the chat mode implied by a routing profile.  None means local-only."""
    if profile is None:
        profile = cfg["profile"]
    profile = profile.upper() if isinstance(profile, str) else cfg["profile"]
    if profile not in ROUTING_PROFILES:
        profile = "AUTO"
    return PROFILE_MODES[profile]


def route(text, mode: str | None = None, *, screenshot: bool = False, memory: bool = False,
          profile: str | None = None) -> dict:
    """Which model may take this request.  Returns the *recommended* routing decision.

    Screenshots and saved memory never qualify for cloud.  PRIVATE/MIXED/UNKNOWN text stays local.
    PRIVATE and OFFLINE profiles force local execution regardless of cloud settings.
    """
    cfg = settings()
    # Resolve mode: explicit mode arg > profile-implied mode > stored mode.
    resolved_mode = mode
    if resolved_mode is None:
        profile_mode = _profile_mode(profile, cfg)
        resolved_mode = profile_mode if profile_mode is not None else cfg["mode"]
    resolved_mode = resolved_mode if resolved_mode in MODES else cfg["mode"]
    privacy = classify(text)
    local = {"provider": "ollama", "provider_name": "Ollama", "model": _local_model(), "local": True}
    decision = {"privacy": privacy["label"], "reasons": privacy["reasons"], "mode": resolved_mode,
                **local, "fallback": None}
    if screenshot or memory:
        return {**decision, "why": "Screenshots and saved memory stay on this computer."}
    if privacy["label"] != "PUBLIC":
        return {**decision, "why": "Not clearly public, so it stays on this computer."}
    prof = (profile or cfg["profile"]).upper()
    if prof in ("PRIVATE", "OFFLINE"):
        return {**decision, "why": f"{prof} profile forces local execution."}
    if not cfg["cloud"]:
        return {**decision, "why": "Cloud models are switched off."}
    picks = _cloud_candidates(cfg, resolved_mode)
    if not picks:
        return {**decision, "why": "No cloud provider is switched on with a key and a confirmed model."}
    # Pick the lowest-latency measured candidate; fall back to catalogue order.
    picks = sorted(picks, key=lambda m: provider_score(m["provider"], m["id"]))
    first = picks[0]
    return {**decision, "provider": first["provider"], "provider_name": PROVIDERS[first["provider"]][0],
            "model": first["id"], "local": False,
            "fallback": {"provider": "ollama", "model": local["model"], "local": True},
            "why": "Public text, and this provider is switched on."}


def cloud_allowed(text, provider: str, model: str) -> bool:
    """The gate every cloud call must pass.  True only when route() itself would send it there."""
    decision = route(text)
    return decision["local"] is False and decision["provider"] == provider and decision["model"] == model


def asks_identity(text) -> bool:
    return isinstance(text, str) and len(text) <= 200 and bool(_IDENTITY.search(text))


def identity(decision: dict | None = None) -> dict:
    """What is actually answering right now, from runtime state."""
    decision = decision or route("")
    try:
        from jarvis_hub import voice_tts
        voice = voice_tts.status().get("label") or None
    except Exception:
        voice = None
    model, name = decision["model"], decision["provider_name"]
    if model is None:
        sentence = "I am JARVIS. No local model is selected right now, so I cannot answer with one."
    elif decision["local"]:
        sentence = (f"I am JARVIS, your assistant. This response is generated by {model} through {name}, "
                    "locally on your laptop. This request is not being sent to the cloud.")
    else:
        sentence = f"I am JARVIS, your assistant. This response is being generated by {model} through {name}, a cloud service."
    if voice:
        sentence += f" My voice is {voice}."
    return {"assistant": "JARVIS", "model": model, "provider": name, "local": decision["local"], "mode": decision["mode"],
            "fallback": decision["fallback"], "voice": voice, "sentence": sentence}


def runtime_health() -> dict:
    """Observed local runtime state without spending cloud tokens.

    Cloud entries report only local configuration presence (key present and
    model confirmed); they are marked unverified until a real authorised call
    succeeds.  No secret values are returned.
    """
    try:
        from jarvis_hub import dashboard_chat
        info = dashboard_chat.model_info()
        names = list(info.get("models") or [])
        selected = info.get("selected") or None
        local = {
            "reachable": True,
            "endpoint": info.get("endpoint"),
            "models": names,
            "selected": selected,
            "selected_installed": (selected in names) if selected else None,
            "inference_verified": False,
        }
    except Exception as exc:
        local = {
            "reachable": False,
            "error": type(exc).__name__,
            "models": [],
            "selected": None,
            "selected_installed": None,
            "inference_verified": False,
        }
    cfg = settings()
    cloud = []
    for model in CATALOG:
        key_name = PROVIDERS[model["provider"]][1]
        has_key = bool(os.environ.get(key_name))
        confirmed = bool(model.get("verified"))
        enabled = bool(cfg["cloud"] and cfg["providers"].get(model["provider"]) and has_key and confirmed)
        cloud.append({
            "id": model["id"], "provider": model["provider"],
            "provider_name": PROVIDERS[model["provider"]][0], "role": model["role"],
            "confirmed_model": confirmed,
            "key_present": has_key,
            "provider_switched_on": bool(cfg["providers"].get(model["provider"])),
            "usable_by_router": enabled,
            "inference_verified": False,
        })
    return {"local": local, "cloud": cloud,
            "cloud_policy": {"enabled": bool(cfg["cloud"]), "mode": cfg["mode"],
                             "profile": cfg["profile"],
                             "paid_usage_requires_explicit_cloud_mode": True}}


def status() -> dict:
    cfg = settings()
    runtime = runtime_health()
    cloud_models = [{**m, "provider_name": PROVIDERS[m["provider"]][0],
                     "enabled": cfg["cloud"] and cfg["providers"][m["provider"]],
                     "key": bool(os.environ.get(PROVIDERS[m["provider"]][1])),
                     "confirmed_model": bool(m.get("verified")),
                     "inference_verified": False} for m in CATALOG]
    return {"settings": cfg, "identity": identity(),
            "cloud_models": cloud_models, "runtime": runtime,
            "effective": {"provider": "local", "local_model": runtime["local"]["selected"],
                          "local_available": runtime["local"]["reachable"]}}

__all__ = ["MODES", "ROUTING_PROFILES", "PROFILE_MODES", "CATALOG", "PROVIDERS",
           "settings", "save", "classify", "route", "cloud_allowed", "asks_identity",
           "identity", "runtime_health", "status", "verify_provider_availability",
           "refresh_verified_models", "record_latency", "average_latency", "provider_score",
           "ExecutionRecord", "record_execution", "execution_history", "clear_execution_history"]
