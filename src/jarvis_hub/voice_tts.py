"""Spoken replies for JARVIS, DO.IT and EMO: one interface, one speaker at a time.

Four voices, tried in the order the user chose (never a paid one unless it was chosen):
  kokoro   Kokoro 82M with the af_heart voice, on this computer. The default. One worker process
           holds the model for every client; it starts when first needed and is stopped after a
           while without speech. No key, no quota, no network.
  amelia   ElevenLabs "Amelia - Enthusiastic and Expressive". Cloud and paid: used only when the
           user turned cloud speech on AND the server has an API key and a voice ID (environment
           variables, or saved from the System tab into a private file). Only the reply text is
           sent, and never more characters a day than the user's limit.
  local    Piper with a British English voice, on this computer (CPU, loaded per utterance). The
           lightweight fallback when Kokoro is not installed or fails.
  browser  The client's own speech synthesis. The server sends no audio for it.

Settings live in the execution database so every client shares them (mute is global). Each
utterance names its owner; a `voice.*` runtime event tells every other client to stop talking.
Short phrases that keep coming back are kept in a small private cache; conversations are not."""
from __future__ import annotations

import hashlib
import json
import atexit
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from jarvis_hub import db, hq_store, storage

MAX_CHARS = 700
TIMEOUT = 30
ELEVEN_URL = "https://api.elevenlabs.io/v1"
DEFAULTS = {"enabled": True, "auto": True, "voice": "kokoro", "kokoro_voice": "af_heart", "fallback": "local",
            "cloud": False, "volume": 1.0, "rate": 1.0, "ptt": True, "cache": True, "cloud_limit": 3000}
KOKORO_MODEL = "Kokoro-82M v1.0"
KOKORO_FILES = ("kokoro-v1.0.onnx", "voices-v1.0.bin")
KOKORO_WORKER = Path(__file__).with_name("kokoro_worker.py")
KOKORO_START, KOKORO_IDLE = 90, 600  # seconds allowed to load the model; seconds without speech before it is unloaded
CACHE_MAX_CHARS, CACHE_AFTER, CACHE_FILES, CACHE_BYTES = 80, 3, 40, 4 * 1024 * 1024
VOICES = ("kokoro", "amelia", "local", "browser")
LABELS = {"kokoro": "Kokoro", "amelia": "Exact Amelia", "local": "Piper Cori (lightweight offline fallback)",
          "browser": "Browser voice (final fallback)", None: "Unavailable"}
# Short fixed phrases that are safe to keep as audio from their first use.
COMMON = frozenset(("good morning", "good evening", "i'm ready", "task completed", "understood", "system online",
                    "how can i help", "working on it", "welcome back", "done"))
_LOCK = threading.Lock()  # one synthesis at a time, whoever asks
_state: dict[str, Any] = {"owner": None, "error": None, "verified": {}, "seen": {}, "said": {}, "plan": None}
_kokoro: dict[str, Any] = {"proc": None, "g2p": None, "timer": None, "loading": False, "error": None}
_KOKORO_LOCK = threading.RLock()  # guards the worker process and its pipe


class SpeechError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _blank_metrics() -> dict[str, Any]:
    """Aggregate latency only. Spoken text, owners and prompts are deliberately never recorded."""
    return {"requests": 0, "completed": 0, "failed": 0, "cancelled": 0, "cache_hits": 0,
            "providers": {}, "lat_samples": []}


def _store() -> dict[str, Any]:
    return _state.setdefault("metrics", _blank_metrics())


def _latency_ms() -> dict[str, Any]:
    samples = sorted(_store().get("lat_samples", []))
    if not samples:
        return {"count": 0, "last": None, "avg": None, "p95": None, "max": None}
    idx = min(len(samples) - 1, max(0, int(0.95 * (len(samples) - 1) + 0.999)))
    return {"count": len(samples), "last": round(samples[-1], 1),
            "avg": round(sum(samples) / len(samples), 1), "p95": round(samples[idx], 1),
            "max": round(samples[-1], 1)}


def metrics() -> dict[str, Any]:
    """Snapshot of synthesis latency/outcome counters, safe for unauthenticated-free local clients."""
    m = _store()
    return {"requests": m.get("requests", 0), "completed": m.get("completed", 0),
            "failed": m.get("failed", 0), "cancelled": m.get("cancelled", 0),
            "cache_hits": m.get("cache_hits", 0), "providers": dict(m.get("providers", {})),
            "latency_ms": _latency_ms()}


def reset_metrics() -> dict[str, Any]:
    _state["metrics"] = _blank_metrics()
    return metrics()


def _metric_done(kind: str, provider: str | None, started: float) -> None:
    m = _store()
    if kind == "completed":
        m["completed"] = m.get("completed", 0) + 1
        elapsed = round((time.perf_counter() - started) * 1000, 1)
        samples = m.setdefault("lat_samples", [])
        samples.append(elapsed)
        if len(samples) > 200:  # bounded in memory; only aggregates are exposed
            del samples[: len(samples) - 200]
        if provider:
            providers = m.setdefault("providers", {})
            providers[provider] = providers.get(provider, 0) + 1
    elif kind == "cancelled":
        m["cancelled"] = m.get("cancelled", 0) + 1
    else:
        m["failed"] = m.get("failed", 0) + 1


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


def kokoro_engine() -> tuple[Path, Path, Path] | None:
    """(python, model, voices) of a Kokoro install made by scripts/setup_kokoro.sh, or None."""
    roots = [Path(os.environ["JARVIS_HUB_KOKORO_DIR"])] if os.environ.get("JARVIS_HUB_KOKORO_DIR") else []
    for root in roots + [Path.home() / ".cache" / "jarvis-kokoro"]:
        python, model, voices = root / "venv" / "bin" / "python", root / KOKORO_FILES[0], root / KOKORO_FILES[1]
        if python.is_file() and os.access(python, os.X_OK) and model.is_file() and voices.is_file():
            return python, model, voices
    return None


_voice_names: dict[tuple, tuple[str, ...]] = {}


def kokoro_voices() -> tuple[str, ...]:
    """English voices in the installed voice pack (American a*, British b*), read from the file itself."""
    found = kokoro_engine()
    if found is None:
        return ()
    try:
        key = (str(found[2]), found[2].stat().st_mtime_ns)
        if key not in _voice_names:
            with zipfile.ZipFile(found[2]) as pack:
                names = sorted(n[:-4] for n in pack.namelist() if re.fullmatch(r"[ab][fm]_[a-z0-9]{1,24}\.npy", n))
            _voice_names.clear()
            _voice_names[key] = tuple(names)
        return _voice_names[key]
    except (OSError, zipfile.BadZipFile):
        return ()


def _kokoro_stop() -> None:
    loading = _kokoro["proc"]
    if loading is not None:
        loading.kill()  # before taking the lock: a worker still loading its model holds it, and must not delay a stop
    with _KOKORO_LOCK:
        proc, timer = _kokoro["proc"], _kokoro["timer"]
        _kokoro.update(proc=None, timer=None, loading=False)
        if timer is not None:
            timer.cancel()
        if proc is not None:
            proc.kill()  # first: a reader blocked on its pipe wakes up, so closing the pipes cannot hang
            proc.wait()
            for pipe in (proc.stdin, proc.stdout):
                try:
                    pipe.close()
                except OSError:
                    pass


def shutdown() -> None:
    """Stop the Kokoro worker (dashboard shutdown). The worker also ends by itself when its pipe closes."""
    _kokoro_stop()


atexit.register(shutdown)


def _bounded(work, seconds: float):
    """Run blocking pipe work with a time limit; on timeout or failure the worker is stopped (it restarts on the next request)."""
    box: dict[str, Any] = {}

    def run():
        try:
            box["value"] = work()
        except Exception:  # noqa: BLE001 - reported below as one speech error
            pass

    thread = threading.Thread(target=run, daemon=True, name="kokoro-io")
    thread.start()
    thread.join(seconds)
    if "value" not in box:
        _kokoro_stop()
        raise SpeechError("The Kokoro voice did not answer.", 503)
    return box["value"]


def _kokoro_worker() -> subprocess.Popen:
    """The running worker, started (and the model loaded) if needed. Call with _KOKORO_LOCK held."""
    proc = _kokoro["proc"]
    if proc is not None and proc.poll() is None:
        return proc
    found = kokoro_engine()
    if found is None:
        raise SpeechError("Kokoro is not installed.", 503)
    python, model, voices = found
    threads = os.environ.get("JARVIS_HUB_KOKORO_THREADS", "")
    threads = threads if threads.isdigit() and 1 <= int(threads) <= 16 else "4"
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR")}
    env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTHONDONTWRITEBYTECODE="1")  # never reaches for the network
    _kokoro.update(loading=True, error=None)
    try:
        proc = subprocess.Popen([str(python), str(KOKORO_WORKER), str(model), str(voices),
                                 threads], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
        _kokoro["proc"] = proc
        ready = json.loads(_bounded(proc.stdout.readline, KOKORO_START))
        if ready.get("ready") is not True:
            raise ValueError
        _kokoro["g2p"] = str(ready.get("g2p", ""))[:20]
    except (OSError, ValueError, SpeechError):
        _kokoro_stop()
        _kokoro["error"] = "The Kokoro voice could not start."
        raise SpeechError(_kokoro["error"], 503) from None
    finally:
        _kokoro["loading"] = False
    return proc


def warm() -> None:
    """Load Kokoro in the background when it is the voice in use, so the first reply does not wait for it."""
    def run():
        try:
            cfg = settings()
            if cfg["enabled"] and (_order(cfg) or [None])[0] == "kokoro":
                with _KOKORO_LOCK:
                    _kokoro_worker()
                    _kokoro_idle()
        except Exception:  # noqa: BLE001 - warming is best effort; speaking reports real errors
            pass
    threading.Thread(target=run, daemon=True, name="kokoro-warm").start()


def _kokoro_idle() -> None:
    if _kokoro["timer"] is not None:
        _kokoro["timer"].cancel()
    idle = os.environ.get("JARVIS_HUB_KOKORO_IDLE", "")
    seconds = int(idle) if idle.isdigit() else KOKORO_IDLE
    if seconds:  # 0 keeps the model loaded
        _kokoro["timer"] = threading.Timer(seconds, _kokoro_stop)
        _kokoro["timer"].daemon = True
        _kokoro["timer"].start()


def _kokoro_say(text: str, voice: str, rate: float) -> bytes:
    if voice not in kokoro_voices():
        raise SpeechError("That Kokoro voice is not installed.", 503)
    with _KOKORO_LOCK:
        proc = _kokoro_worker()

        def exchange() -> bytes:
            proc.stdin.write(json.dumps({"text": text, "voice": voice, "speed": rate}).encode() + b"\n")
            proc.stdin.flush()
            head = json.loads(proc.stdout.readline())
            if head.get("ok") is not True or not 44 < int(head["bytes"]) <= 64 * 1024 * 1024:
                raise ValueError
            return proc.stdout.read(int(head["bytes"]))

        audio = _bounded(exchange, TIMEOUT)
        _kokoro_idle()
    if audio[:4] != b"RIFF":
        raise SpeechError("The Kokoro voice failed.", 503)
    return audio


_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December")
_SAY = [(re.compile(p), r) for p, r in (
    (r"\bJARVIS\b", "Jarvis"), (r"\bDO\.IT\b", "Do It"), (r"\bJSON\b", "Jason"), (r"\bSQL\b", "sequel"),
    (r"\be\.g\.,?", "for example,"), (r"\bi\.e\.,?", "that is,"), (r"\betc\.", "et cetera"),
    (r"\bv(\d+)\.(\d+)(?:\.(\d+))?\b", lambda m: "version " + " point ".join(g for g in m.groups() if g)),
    (r"(?<=\d)\s?GB\b", " gigabytes"), (r"(?<=\d)\s?MB\b", " megabytes"), (r"(?<=\d)\s?KB\b", " kilobytes"),
    (r"(?<=\d)\s?ms\b", " milliseconds"), (r"(?<=\d)\s?mins?\b", " minutes"), (r"(?<=\d)\s?hrs?\b", " hours"),
    (r"(?<=\d)\s?%", " percent"),
)]


def spoken(text: str) -> str:
    """Rewrite what a local voice would misread (ISO dates, 24-hour times, units, a few names). Wording only: no fact changes."""
    def date(m):
        year, month, day = int(m[1]), int(m[2]), int(m[3])
        return f"{_MONTHS[month - 1]} {day}, {year}" if 1 <= month <= 12 and 1 <= day <= 31 else m[0]

    def clock(m):
        hour, minute = int(m[1]), m[2]
        return f"{hour - 12}{'' if minute == '00' else ':' + minute} PM"

    text = re.sub(r"\b(\d{4})-(\d{2})-(\d{2})\b", date, text)
    text = re.sub(r"\b(1[3-9]|2[0-3]):([0-5]\d)\b(?!:)", clock, text)  # only hours that can be nothing but 24-hour time
    for pattern, said in _SAY:
        text = pattern.sub(said, text)
    return text


def _provider_path() -> Path:
    return storage.default_state_dir() / "voice_provider.json"


def _saved_provider() -> dict:
    path = _provider_path()
    storage.assert_storage_safe(path.parent)
    try:
        data = json.loads(path.read_text())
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
    return _merged(body)


def _merged(body: dict | None) -> dict:
    """Saved choices (mute included) win over new defaults. "amelia" saved while cloud speech was never
    allowed is the old default, not a choice of a paid voice: it becomes the new default voice."""
    cfg = {**DEFAULTS, **(body or {})}
    if cfg["voice"] == "amelia" and not cfg["cloud"]:
        cfg["voice"] = DEFAULTS["voice"]
    return cfg


def update_settings(raw: Any) -> dict:
    if not isinstance(raw, dict) or not raw or set(raw) - set(DEFAULTS):
        raise ValueError("Unknown voice setting.")
    merged = {**settings(), **raw}
    if "voice" in raw:
        merged["voice"] = raw["voice"]  # an explicit choice is kept as chosen
    if not isinstance(merged["kokoro_voice"], str) or not re.fullmatch(r"[ab][fm]_[a-z0-9]{1,24}", merged["kokoro_voice"]) \
            or (kokoro_voices() and merged["kokoro_voice"] not in kokoro_voices()):
        raise ValueError("Unknown Kokoro voice.")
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
    if name == "kokoro":
        return kokoro_engine() is not None
    return name == "browser" or (name == "local" and local_engine() is not None)


def _order(cfg: dict) -> list[str]:
    """Preferred voice, then Kokoro, the chosen fallback and the browser voice; "none" means stay silent
    instead. The paid cloud voice is used only when it is the preferred voice."""
    wanted = (cfg["voice"],) if cfg["fallback"] == "none" else (cfg["voice"], "kokoro", cfg["fallback"], "browser")
    return list(dict.fromkeys(v for v in wanted if _usable(v, cfg)))


def status() -> dict:
    engine, cloud, kok = local_engine(), _cloud(), kokoro_engine()
    with db.connect() as conn:
        body, _ = hq_store._doc(conn, "voice")
        usage, _ = _usage(conn)
    cfg = _merged(body)
    order = _order(cfg)
    active = order[0] if order else None
    verified = _state["verified"].get(cloud[1]) if cloud else None
    label = LABELS[active]
    if active == "kokoro":
        label = _kokoro_label(cfg["kokoro_voice"])
    if active == "amelia" and not (verified or "").lower().startswith("amelia"):
        label = "Cloud voice (not yet confirmed as Amelia)"
    files = _cache_files()
    return {"settings": cfg, "saved": body is not None, "active": active, "label": label, "error": _state["error"],
            "cache": {"phrases": len(files), "bytes": sum(f.stat().st_size for f in files)},
            "metrics": metrics(),
            "amelia": {"configured": cloud is not None, "has_key": bool(_key()), "allowed": cfg["cloud"],
                       "voice_id": cloud[1] if cloud else _saved_provider().get("voice_id") or None,
                       "voice_name": verified, "used_today": usage["chars"], "plan": _state["plan"],
                       "setup": None if cloud else "Add an ElevenLabs API key and the Amelia voice ID below, "
                                                   "test the connection, then allow cloud speech."},
            "kokoro": {"available": kok is not None, "model": KOKORO_MODEL + " (ONNX, full precision)" if kok else None,
                       "voice": cfg["kokoro_voice"], "voice_label": _kokoro_label(cfg["kokoro_voice"]),
                       "voices": list(kokoro_voices()), "loaded": _kokoro_loaded(), "loading": _kokoro["loading"],
                       "memory_mb": _kokoro_memory(), "g2p": _kokoro["g2p"] if _kokoro_loaded() else None,
                       "error": _kokoro["error"], "local": True, "needs_key": False, "quota": None,
                       "setup": None if kok else "Run scripts/setup_kokoro.sh once (about 0.8 GB, needs internet that one time)."},
            "local": {"available": engine is not None, "engine": "piper" if engine else None,
                      "voice": engine[1].stem if engine else None,
                      "setup": None if engine else "Run scripts/setup_local_tts.sh or set JARVIS_HUB_TTS_DIR."}}


def _kokoro_label(voice: str) -> str:
    name = voice.split("_", 1)[-1].capitalize()
    return f"Kokoro — {name} ({voice})"


def _kokoro_loaded() -> bool:
    proc = _kokoro["proc"]
    return proc is not None and proc.poll() is None and not _kokoro["loading"]


def _kokoro_memory() -> int | None:
    """Resident memory of the worker in MB (Linux), for the System tab."""
    proc = _kokoro["proc"]
    try:
        for line in Path(f"/proc/{proc.pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) // 1024
    except (AttributeError, OSError, ValueError, IndexError):
        pass
    return None


def _event(owner: str, action: str) -> None:
    with db.connect() as conn, db.transaction(conn):
        db.record_event(conn, "hq", owner, "voice." + action, state=action)  # never the spoken text


def _check_owner(owner: Any) -> None:
    if not isinstance(owner, str) or not (owner.isascii() and owner.isalnum()) or len(owner) > 40:
        raise SpeechError("Provide a short alphanumeric owner.")


def stop(owner: Any = "all") -> dict:
    """Tell every client to stop talking now and cancel any queued synthesis.

    The client that asked names itself, so the signal coming back does not cut off its own next
    reply. In-flight synthesis checks the generation before returning audio, so a barge-in never
    ships a late clip."""
    _check_owner(owner)
    _state["owner"] = None
    _state["generation"] = _state.get("generation", 0) + 1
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
    common = text.lower().strip(" .!?,") in COMMON
    if any(c.isdigit() for c in text) or "@" in text or "/" in text:  # numbers, addresses, paths: never kept
        return
    if len(text) > CACHE_MAX_CHARS or (seen[key] < CACHE_AFTER and not common) or len(audio) > CACHE_BYTES // 4:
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

    ``cancelled()`` is asked once the request reaches the front of the queue and again before the
    finished clip is returned: speech nobody is waiting for any more (interrupted, superseded, or
    stopped through /v1/voice/stop) is not generated or shipped late."""
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_CHARS:
        raise SpeechError(f"Provide 1 to {MAX_CHARS} characters of text.")
    _check_owner(owner)
    cfg = settings()
    if not cfg["enabled"] and not preview:
        raise SpeechError("Speech is muted.", 409)
    order = [v for v in _order(cfg) if v != "browser"]
    if not order:
        raise SpeechError("No server voice is available; use the browser voice.", 503)
    gen = _state.get("generation", 0)
    started = time.perf_counter()
    m = _store()
    m["requests"] = m.get("requests", 0) + 1

    def stale() -> bool:
        return _state.get("generation", 0) != gen or bool(cancelled and cancelled())

    if stale():
        _metric_done("cancelled", None, started)
        _event(owner, "cancelled")
        raise SpeechError("Cancelled.", 499)
    if _state["owner"] != owner:  # a new speaker: everyone else goes quiet
        _state["owner"] = owner
        _event(owner, "speaking")
    error, text = None, text.strip()
    with _LOCK:
        if stale():
            _metric_done("cancelled", None, started)
            _event(owner, "cancelled")
            raise SpeechError("Cancelled.", 499)
        for name in order:
            mime = "audio/mpeg" if name == "amelia" else "audio/wav"
            model = ((_cloud() or ("", ""))[1] if name == "amelia" else KOKORO_MODEL + ":" + cfg["kokoro_voice"]
                     if name == "kokoro" else (local_engine() or ("", Path("")))[1].name)
            said = text if name == "amelia" else spoken(text)
            key = hashlib.sha256(f"{name}|{model}|{cfg['rate']:.2f}|{said}".encode()).hexdigest()
            try:
                if cfg["cache"]:
                    cached = _cache_dir() / (key + ".audio")
                    if cached.is_file():
                        if stale():
                            _metric_done("cancelled", None, started)
                            _event(owner, "cancelled")
                            raise SpeechError("Cancelled.", 499)
                        os.utime(cached)
                        _state["error"] = error
                        m = _store()
                        m["cache_hits"] = m.get("cache_hits", 0) + 1
                        _metric_done("completed", name, started)
                        return cached.read_bytes(), mime, name
                audio = (_amelia(text, cfg["rate"], cfg["cloud_limit"]) if name == "amelia"
                         else _kokoro_say(said, cfg["kokoro_voice"], cfg["rate"]) if name == "kokoro"
                         else _piper(said, cfg["rate"]))
                if stale():  # a barge-in while synthesising: never cache or return the stale clip
                    _metric_done("cancelled", None, started)
                    _event(owner, "cancelled")
                    raise SpeechError("Cancelled.", 499)
                if cfg["cache"]:
                    _remember(key, text, audio)
                _state["error"] = error
                _metric_done("completed", name, started)
                return audio, mime, name
            except SpeechError as exc:
                if exc.status == 499:
                    raise
                error = error or str(exc)
    _state["error"] = error
    _metric_done("failed", None, started)
    raise SpeechError(error or "Speech failed.", 503)
