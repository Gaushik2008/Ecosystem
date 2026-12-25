"""Explicit operating profiles for hosted and local inference.

Profiles keep the hackathon boundary honest:
- hackathon: local orchestration plus direct Nebius Token Factory for hosted model inference.
- local: local inference only. Cloud inference is refused before any network request.
- hybrid: local inference first; optional Nebius inference after explicit per-request consent.
"""
from __future__ import annotations

import json
import os
from urllib.parse import urlsplit

PROFILES = ("hackathon", "local", "hybrid")
DEFAULT_PROFILE = "hybrid"
HOSTED_PROVIDER = "nebius"
LOCAL_PROVIDER = "ollama"

_RULES = {
    "hackathon": {
        "hosted_inference": HOSTED_PROVIDER,
        "local_inference": LOCAL_PROVIDER,
        "cloud_consent": "Required for every Nebius request; request allowance enforced locally.",
        "other_hosted_providers": "Blocked for hosted model inference.",
    },
    "local": {
        "hosted_inference": None,
        "local_inference": LOCAL_PROVIDER,
        "cloud_consent": "Not applicable: cloud inference is disabled.",
        "other_hosted_providers": "Blocked.",
    },
    "hybrid": {
        "hosted_inference": HOSTED_PROVIDER,
        "local_inference": LOCAL_PROVIDER,
        "cloud_consent": "Required for every Nebius request; local chat is the default.",
        "other_hosted_providers": "Not used by this adapter.",
    },
}


def operating_profile(env=None) -> str:
    source = os.environ if env is None else env
    value = (source.get("JARVIS_HUB_OPERATING_PROFILE") or DEFAULT_PROFILE).strip().lower()
    if value not in PROFILES:
        raise ValueError("Unknown operating profile. Use hackathon, local or hybrid.")
    return value


def info(env=None) -> dict:
    profile = operating_profile(env)
    return {"version": 1, "profile": profile, "local_provider": LOCAL_PROVIDER,
            "hosted_provider": _RULES[profile]["hosted_inference"],
            "nebius_allowed": profile in ("hackathon", "hybrid"),
            "rules": dict(_RULES[profile])}


def assert_hosted_inference(provider: str, env=None) -> None:
    """Only the configured qualifying provider may receive hosted inference."""
    profile = operating_profile(env)
    if profile == "local":
        raise ValueError("Local profile disables hosted inference. Use the local Ollama model.")
    if provider != HOSTED_PROVIDER:
        raise ValueError(
            f"Operating profile '{profile}' allows only direct Nebius Token Factory "
            "hosted inference.")


def assert_hosted_url(url: str, env=None) -> None:
    """Reject unrelated hosted model endpoints in hackathon mode."""
    profile = operating_profile(env)
    if profile != "hackathon":
        return
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower()
    except ValueError:
        parsed, host = None, ""
    if not (host == "api.tokenfactory.nebius.com"
            or (host.endswith(".tokenfactory.nebius.com"))):
        # Loopback protocol fixtures are not hosted inference.
        if host in ("127.0.0.1", "localhost", "::1") and parsed and parsed.scheme == "http":
            return
        raise ValueError(
            "Hackathon profile allows only direct Nebius Token Factory hosted inference.")


def register(sub):
    parser = sub.add_parser("profile", help="show the active inference operating profile")
    parser.add_argument("--json", action="store_true")
    parser.set_defaults(handler=_command)


def _command(args):
    return command(args)


def command(args) -> int:
    try:
        data = info()
    except ValueError as exc:
        print(str(exc))
        return 2
    if getattr(args, "json", False):
        print(json.dumps(data, indent=2))
    else:
        print(f"Operating profile: {data['profile']}")
        print(f"Local inference:   {data['local_inference']}")
        print(f"Hosted inference:  {data['hosted_provider'] or 'disabled'}")
        print(data["rules"]["cloud_consent"])
    return 0
