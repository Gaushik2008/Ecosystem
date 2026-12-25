"""Spoken replies for JARVIS, DO.IT and EMO: one interface, one speaker at a time.

Three voices, tried in the order the user chose:
  amelia   ElevenLabs "Amelia - Enthusiastic and Expressive". Cloud and paid: used only when the
           user turned cloud speech on AND the server has an API key and a voice ID (environment
           variables, or saved from the System tab into a private file). Only the reply text is
           sent, and never more characters a day than the user's limit.
  local    Piper with a British English voice, on this computer (CPU, loaded per utterance).
  browser  The client's own speech synthesis. The server sends no audio for it.

Settings live in the execution database so every client shares them (mute is global). Each
utterance names its owner; a `voice.*` runtime event tells every other client to stop talking.
Short phrases that keep coming back are kept in a small private cache; conversations are not."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from jarvis_hub import db, hq_store, storage

MAX_CHARS = 700
TIMEOUT = 30
ELEVEN_URL = "https://api.elevenlabs.io/v1"
DEFAULTS = {"enabled": True, "auto": True, "voice": "amelia", "fallback": "local", "cloud": False,
            "volume": 1.0, "rate": 1.0, "ptt": True, "cache": True, "cloud_limit": 3000}
CACHE_MAX_CHARS, CACHE_AFTER, CACHE_FILES, CACHE_BYTES = 80, 3, 40, 4 * 1024 * 1024
VOICES = ("amelia", "local", "browser")
LABELS = {"amelia": "Exact Amelia", "local": "Local alternative", "browser": "Offline fallback", None: "Unavailable"}
_LOCK = threading.Lock()  # one synthesis at a time, whoever asks
_state: dict[str, Any] = {"owner": None, "error": None, "verified": {}, "seen": {}, "said": {}, "plan": None}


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


def _provider_path() -> Path:
    return storage.default_state_dir() / "voice_provider.json"


def _saved_provider() -> dict:
    try:
        data = json.loads(_provider_path().read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _valid_voice(voice: Any) -> bool:
    return isinstance(voice, str) and voice.isascii() and voice.isalnum() and len(voice) <= 64


def _key() -> str:
    return os.environ.get("ELEVENLABS_API_KEY") or str(_saved_provider().get("api_key", ""))


def _cloud() -> tuple[str, str] | None:
    key = _key()
    voice = os.environ.get("JARVIS_HUB_ELEVENLABS_VOICE_ID") or _saved_provider().get("voice_id", "")
    return (key, voice) if key and _valid_voice(voice) else None


def save_provider(raw: Any) -> dict:
    """Store the ElevenLabs key and voice ID in a private file (mode 0600). The key is never returned."""
    if not isinstance(raw, dict) or not raw or set(raw) - {"api_key", "voice_id"}:
        raise ValueError("Provide api_key and/or voice_id.")
    data = _saved_provider()
    for name, value in raw.items():
        if value == "":
            data.pop(name, None)
        elif name == "voice_id" and not _valid_voice(value):
            raise ValueError("A voice ID is letters and digits only.")
        elif not isinstance(value, str) or not value.isascii() or not value.isprintable() or " " in value or len(value) > 200:
            raise ValueError("That does not look like an API key.")
        else:
            data[name] = value
    storage.save_json(_provider_path(), data)
    os.chmod(_provider_path(), 0o600)
    _state["verified"].clear()
    return status()


def test_provider() -> dict:
    """Check the key and the voice with ElevenLabs. Reads only: no speech is generated, no credits are used."""
    key = _key()
    if not key:
        raise SpeechError("Save an ElevenLabs API key first.", 400)
    out: dict[str, Any] = {"ok": True, "voice_name": None, "is_amelia": False, "candidates": [], "plan": None}
    try:
        sub = json.loads(_request("/user/subscription", key))
        out["plan"] = _state["plan"] = {"tier": str(sub.get("tier", ""))[:40], "used": int(sub.get("character_count", 0)),
                                        "limit": int(sub.get("character_limit", 0))}
        voices = json.loads(_request("/voices", key)).get("voices", [])
        out["candidates"] = [{"voice_id": v["voice_id"], "name": str(v.get("name", ""))[:80]} for v in voices
                             if _valid_voice(v.get("voice_id")) and str(v.get("name", "")).lower().startswith("amelia")][:10]
        cloud = _cloud()
        if cloud:
            name = str(json.loads(_request("/voices/" + cloud[1], key)).get("name", ""))[:80]
            _state["verified"][cloud[1]] = name
            out.update(voice_name=name, is_amelia=name.lower().startswith("amelia"))
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        if isinstance(exc, SpeechError):
            raise
        raise SpeechError("ElevenLabs returned an unexpected answer.", 503) from None
    return out


def _usage(conn) -> tuple[dict, int]:
    body, version = hq_store._doc(conn, "voice_usage")
    today = time.strftime("%Y-%m-%d")
    return ({"day": today, "chars": 0} if not body or body.get("day") != today else body), version


def _spend(chars: int, limit: int) -> None:
    """Count cloud characters against today's limit before sending them; refuse when it would be passed."""
    with db.connect() as conn, db.transaction(conn):
        usage, version = _usage(conn)
        if usage["chars"] + chars > limit:
            raise SpeechError("Today's cloud speech limit is reached.", 503)
        hq_store._put_doc(conn, "voice_usage", {"day": usage["day"], "chars": usage["chars"] + chars}, version + 1)


def settings() -> dict:
    with db.connect() as conn:
        body, _ = hq_store._doc(conn, "voice")
    return {**DEFAULTS, **(body or {})}  # a saved choice (mute included) always wins over a new default


def update_settings(raw: Any) -> dict:
    if not isinstance(raw, dict) or not raw or set(raw) - set(DEFAULTS):
        raise ValueError("Unknown voice setting.")
    merged = {**settings(), **raw}
    if (not all(type(merged[k]) is bool for k in ("enabled", "auto", "cloud", "ptt", "cache"))
            or type(merged["cloud_limit"]) is not int or not 0 <= merged["cloud_limit"] <= 200000
            or merged["voice"] not in VOICES or merged["fallback"] not in ("local", "browser", "none")
            or not all(type(merged[k]) in (int, float) for k in ("volume", "rate"))
            or not 0 <= merged["volume"] <= 1 or not 0.5 <= merged["rate"] <= 2):
        raise ValueError("Voice settings need booleans, a known voice and fallback, volume 0-1, rate 0.5-2 "
                         "and a daily cloud limit of 0-200000 characters.")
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
    engine, cloud = local_engine(), _cloud()
    with db.connect() as conn:
        body, _ = hq_store._doc(conn, "voice")
        usage, _ = _usage(conn)
    cfg = {**DEFAULTS, **(body or {})}
    order = _order(cfg)
    active = order[0] if order else None
    verified = _state["verified"].get(cloud[1]) if cloud else None
    label = LABELS[active]
    if active == "amelia" and not (verified or "").lower().startswith("amelia"):
        label = "Cloud voice (not yet confirmed as Amelia)"
    files = _cache_files()
    return {"settings": cfg, "saved": body is not None, "active": active, "label": label, "error": _state["error"],
            "cache": {"phrases": len(files), "bytes": sum(f.stat().st_size for f in files)},
            "amelia": {"configured": cloud is not None, "has_key": bool(_key()), "allowed": cfg["cloud"],
                       "voice_id": cloud[1] if cloud else _saved_provider().get("voice_id") or None,
                       "voice_name": verified, "used_today": usage["chars"], "plan": _state["plan"],
                       "setup": None if cloud else "Add an ElevenLabs API key and the Amelia voice ID below, "
                                                   "test the connection, then allow cloud speech."},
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


def claim(owner: Any, key: Any) -> dict:
    """First client to claim an announcement speaks it; the others stay quiet (no duplicate announcements)."""
    _check_owner(owner)
    if not isinstance(key, str) or not 1 <= len(key) <= 80:
        raise SpeechError("Provide a short announcement key.")
    now, said = time.monotonic(), _state["said"]
    for old in [k for k, t in said.items() if now - t > 300]:
        del said[old]
    if key in said:
        return {"ok": False}
    said[key] = now
    return {"ok": True}


def _cache_dir() -> Path:
    return storage.default_state_dir() / "voice_cache"


def _cache_files() -> list[Path]:
    try:
        return sorted(_cache_dir().glob("*.audio"), key=lambda f: f.stat().st_mtime)
    except OSError:
        return []


def clear_cache() -> dict:
    files = _cache_files()
    for f in files:
        f.unlink(missing_ok=True)
    _state["seen"].clear()
    return {"cleared": len(files)}


def _remember(key: str, text: str, audio: bytes) -> None:
    """Keep audio only for a short phrase asked for several times: fixed phrases, not conversation."""
    seen = _state["seen"]
    if len(seen) > 500:
        seen.clear()
    seen[key] = seen.get(key, 0) + 1
    if len(text) > CACHE_MAX_CHARS or seen[key] < CACHE_AFTER or len(audio) > CACHE_BYTES // 4:
        return
    try:
        storage.ensure_private_dir(_cache_dir())
        path = _cache_dir() / (key + ".audio")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as out:
            out.write(audio)
        files = _cache_files()
        while files and (len(files) > CACHE_FILES or sum(f.stat().st_size for f in files) > CACHE_BYTES):
            files.pop(0).unlink(missing_ok=True)  # oldest first: the cache cannot grow without limit
    except OSError:
        pass  # speech still works without a cache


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


def _amelia(text: str, rate: float, limit: int) -> bytes:
    key, voice = _cloud() or ("", "")
    _spend(len(text), limit)
    if voice not in _state["verified"]:  # reading a voice's name costs no credits
        try:
            _state["verified"][voice] = str(json.loads(_request("/voices/" + voice, key)).get("name", ""))[:80]
        except ValueError:
            raise SpeechError("ElevenLabs returned an invalid voice description.", 503) from None
    return _request("/text-to-speech/" + voice + "?output_format=mp3_44100_128", key, {
        "text": text, "model_id": os.environ.get("JARVIS_HUB_ELEVENLABS_MODEL", "eleven_multilingual_v2"),
        "voice_settings": {"speed": max(0.7, min(1.2, rate))}})


def speak(text: Any, owner: Any, *, preview: bool = False, cancelled=None) -> tuple[bytes, str, str]:
    """Synthesise one short utterance. Returns (audio, mime type, voice used).

    ``cancelled()`` is asked once the request reaches the front of the queue: speech nobody is
    waiting for any more (interrupted, superseded) is not generated."""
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
    error, text = None, text.strip()
    with _LOCK:
        if cancelled and cancelled():
            raise SpeechError("Cancelled.", 499)
        for name in order:
            mime = "audio/mpeg" if name == "amelia" else "audio/wav"
            model = (_cloud() or ("", ""))[1] if name == "amelia" else (local_engine() or ("", Path("")))[1].name
            key = hashlib.sha256(f"{name}|{model}|{cfg['rate']:.2f}|{text}".encode()).hexdigest()
            try:
                if cfg["cache"]:
                    cached = _cache_dir() / (key + ".audio")
                    if cached.is_file():
                        os.utime(cached)
                        _state["error"] = error
                        return cached.read_bytes(), mime, name
                audio = _amelia(text, cfg["rate"], cfg["cloud_limit"]) if name == "amelia" else _piper(text, cfg["rate"])
                if cfg["cache"]:
                    _remember(key, text, audio)
                _state["error"] = error
                return audio, mime, name
            except SpeechError as exc:
                error = error or str(exc)
    _state["error"] = error
    raise SpeechError(error or "Speech failed.", 503)
