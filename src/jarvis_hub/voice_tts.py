"""Spoken replies for JARVIS, DO.IT and EMO: one interface, one speaker at a time.

Three voices, tried in the order the user chose:
  amelia   ElevenLabs "Amelia - Enthusiastic and Expressive". Cloud and paid: used only when the
           user turned cloud speech on AND the server has ELEVENLABS_API_KEY and
           JARVIS_HUB_ELEVENLABS_VOICE_ID. Only the reply text is sent.
  local    Piper with a British English voice, on this computer (CPU, loaded per utterance).
  browser  The client's own speech synthesis. The server sends no audio for it.

Settings live in the execution database so every client shares them (mute is global). Each
utterance names its owner; a `voice.*` runtime event tells every other client to stop talking."""
from __future__ import annotations

import json
import os
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from jarvis_hub import db, hq_store

MAX_CHARS = 700
TIMEOUT = 30
ELEVEN_URL = "https://api.elevenlabs.io/v1"
DEFAULTS = {"enabled": False, "auto": True, "voice": "amelia", "fallback": "local", "cloud": False,
            "volume": 1.0, "rate": 1.0, "ptt": True}
VOICES = ("amelia", "local", "browser")
LABELS = {"amelia": "Exact Amelia", "local": "Local alternative", "browser": "Offline fallback", None: "Unavailable"}
_LOCK = threading.Lock()  # one synthesis at a time, whoever asks
_state: dict[str, Any] = {"owner": None, "error": None, "verified": {}}


class SpeechError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _roots() -> list[Path]:
    roots = [Path(os.environ["JARVIS_HUB_TTS_DIR"])] if os.environ.get("JARVIS_HUB_TTS_DIR") else []
    return roots + [Path.home() / ".cache" / "doit-tts"]


def local_engine() -> tuple[Path, Path] | None:
    for root in _roots():
        python = root / "venv" / "bin" / "python"
        models = sorted(root.glob("*.onnx"))
        if python.is_file() and os.access(python, os.X_OK) and models and Path(str(models[0]) + ".json").is_file():
            return python, models[0]
    return None


def _cloud() -> tuple[str, str] | None:
    key, voice = os.environ.get("ELEVENLABS_API_KEY", ""), os.environ.get("JARVIS_HUB_ELEVENLABS_VOICE_ID", "")
    return (key, voice) if key and voice.isascii() and voice.isalnum() and len(voice) <= 64 else None


def settings() -> dict:
    with db.connect() as conn:
        body, _ = hq_store._doc(conn, "voice")
    return {**DEFAULTS, **(body or {})}


def update_settings(raw: Any) -> dict:
    if not isinstance(raw, dict) or not raw or set(raw) - set(DEFAULTS):
        raise ValueError("Unknown voice setting.")
    merged = {**settings(), **raw}
    if (not all(type(merged[k]) is bool for k in ("enabled", "auto", "cloud", "ptt"))
            or merged["voice"] not in VOICES or merged["fallback"] not in ("local", "browser", "none")
            or not all(type(merged[k]) in (int, float) for k in ("volume", "rate"))
            or not 0 <= merged["volume"] <= 1 or not 0.5 <= merged["rate"] <= 2):
        raise ValueError("Voice settings need booleans, a known voice and fallback, volume 0-1 and rate 0.5-2.")
    with db.connect() as conn, db.transaction(conn):
        _, version = hq_store._doc(conn, "voice")
        hq_store._put_doc(conn, "voice", merged, version + 1)
        db.record_event(conn, "hq", "settings", "voice.settings", state="on" if merged["enabled"] else "muted")
    return merged


def _usable(name: str, cfg: dict) -> bool:
    if name == "amelia":
        return cfg["cloud"] and _cloud() is not None
    return name == "browser" or (name == "local" and local_engine() is not None)


def _order(cfg: dict) -> list[str]:
    """Preferred voice, then the fallback, then the browser voice; "none" means stay silent instead."""
    wanted = (cfg["voice"],) if cfg["fallback"] == "none" else (cfg["voice"], cfg["fallback"], "browser")
    return list(dict.fromkeys(v for v in wanted if _usable(v, cfg)))


def status() -> dict:
    cfg, engine, cloud = settings(), local_engine(), _cloud()
    order = _order(cfg)
    active = order[0] if order else None
    verified = _state["verified"].get(cloud[1]) if cloud else None
    label = LABELS[active]
    if active == "amelia" and not (verified or "").lower().startswith("amelia"):
        label = "Cloud voice (not yet confirmed as Amelia)"
    return {"settings": cfg, "active": active, "label": label, "error": _state["error"],
            "amelia": {"configured": cloud is not None, "allowed": cfg["cloud"], "voice_name": verified,
                       "setup": None if cloud else "Set ELEVENLABS_API_KEY and JARVIS_HUB_ELEVENLABS_VOICE_ID "
                                                   "for the server, then allow cloud speech."},
            "local": {"available": engine is not None, "engine": "piper" if engine else None,
                      "voice": engine[1].stem if engine else None,
                      "setup": None if engine else "Run scripts/setup_local_tts.sh or set JARVIS_HUB_TTS_DIR."}}


def _event(owner: str, action: str) -> None:
    with db.connect() as conn, db.transaction(conn):
        db.record_event(conn, "hq", owner, "voice." + action, state=action)  # never the spoken text


def _check_owner(owner: Any) -> None:
    if not isinstance(owner, str) or not (owner.isascii() and owner.isalnum()) or len(owner) > 40:
        raise SpeechError("Provide a short alphanumeric owner.")


def stop(owner: Any = "all") -> dict:
    """Tell every client to stop talking now. The client that asked names itself, so the
    signal coming back does not cut off its own next reply."""
    _check_owner(owner)
    _state["owner"] = None
    _event(owner, "stopped")
    return {"stopped": True}


def _piper(text: str, rate: float) -> bytes:
    found = local_engine()
    if found is None:
        raise SpeechError("The local voice is not installed.", 503)
    python, model = found
    try:
        done = subprocess.run([str(python), "-m", "piper", "-m", str(model), "-f", "-",
                               "--length-scale", f"{1 / rate:.3f}"], input=text.encode(), capture_output=True,
                              timeout=TIMEOUT, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise SpeechError("The local voice did not answer.", 503) from None
    if done.returncode != 0 or done.stdout[:4] != b"RIFF":
        raise SpeechError("The local voice failed.", 503)
    return done.stdout


def _request(path: str, key: str, body: dict | None = None) -> bytes:
    req = urllib.request.Request(ELEVEN_URL + path, data=json.dumps(body).encode() if body else None,
                                 headers={"xi-api-key": key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as res:  # noqa: S310 - fixed https host
            return res.read(8 * 1024 * 1024)
    except urllib.error.HTTPError as exc:
        reason = {401: "the API key was refused", 402: "the plan does not cover this voice",
                  429: "the usage limit was reached"}.get(exc.code, f"HTTP {exc.code}")
        raise SpeechError("ElevenLabs: " + reason + ".", 503) from None
    except (OSError, ValueError):
        raise SpeechError("ElevenLabs could not be reached.", 503) from None


def _amelia(text: str, rate: float) -> bytes:
    key, voice = _cloud() or ("", "")
    if voice not in _state["verified"]:  # reading a voice's name costs no credits
        try:
            _state["verified"][voice] = str(json.loads(_request("/voices/" + voice, key)).get("name", ""))[:80]
        except ValueError:
            raise SpeechError("ElevenLabs returned an invalid voice description.", 503) from None
    return _request("/text-to-speech/" + voice + "?output_format=mp3_44100_128", key, {
        "text": text, "model_id": os.environ.get("JARVIS_HUB_ELEVENLABS_MODEL", "eleven_multilingual_v2"),
        "voice_settings": {"speed": max(0.7, min(1.2, rate))}})


def speak(text: Any, owner: Any, *, preview: bool = False) -> tuple[bytes, str, str]:
    """Synthesise one short utterance. Returns (audio, mime type, voice used)."""
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_CHARS:
        raise SpeechError(f"Provide 1 to {MAX_CHARS} characters of text.")
    _check_owner(owner)
    cfg = settings()
    if not cfg["enabled"] and not preview:
        raise SpeechError("Speech is muted.", 409)
    order = [v for v in _order(cfg) if v != "browser"]
    if not order:
        raise SpeechError("No server voice is available; use the browser voice.", 503)
    if _state["owner"] != owner:  # a new speaker: everyone else goes quiet
        _state["owner"] = owner
        _event(owner, "speaking")
    error = None
    with _LOCK:
        for name in order:
            try:
                audio = (_amelia if name == "amelia" else _piper)(text.strip(), cfg["rate"])
                _state["error"] = error
                return audio, "audio/mpeg" if name == "amelia" else "audio/wav", name
            except SpeechError as exc:
                error = error or str(exc)
    _state["error"] = error
    raise SpeechError(error or "Speech failed.", 503)
