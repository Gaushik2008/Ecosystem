"""On-device speech recognition with whisper.cpp, shared with DO.IT.

The engine and model are looked up in JARVIS_HUB_ASR_DIR, then ~/.cache/doit-asr (the
location DO.IT also searches), so one build serves both apps. Audio arrives as a short
16-bit PCM WAV clip, is written to a private temporary file, transcribed by one
`whisper-cli` process at a time and deleted. Nothing is sent over the network."""
from __future__ import annotations

import array
import math
import os
import struct
import subprocess
import tempfile
import threading
from pathlib import Path

MAX_WAV_BYTES = 2 * 1024 * 1024  # about 60 s of 16 kHz mono 16-bit audio
TIMEOUT = 60
_LOCK = threading.Lock()  # one recogniser process at a time: no duplicate or racing transcriptions
_NOISE = {"[BLANK_AUDIO]", "(silence)", "[silence]", "[ Silence ]", "[MUSIC]", "(music)"}


class VoiceError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _roots() -> list[Path]:
    roots = [Path(os.environ["JARVIS_HUB_ASR_DIR"])] if os.environ.get("JARVIS_HUB_ASR_DIR") else []
    return roots + [Path.home() / ".cache" / "doit-asr"]


def engine() -> tuple[Path, Path] | None:
    for root in _roots():
        cli = root / "whisper.cpp" / "build" / "bin" / "whisper-cli"
        models = sorted(root.glob("ggml-*.bin"))
        if cli.is_file() and os.access(cli, os.X_OK) and models:
            return cli, models[0]
    return None


ENDPOINT = {"silence_ms": 900, "min_silence_ms": 450, "max_silence_ms": 1600,
            "no_speech_ms": 7000, "max_ms": 15000, "min_threshold": 0.006,
            "on_factor": 3.0, "off_factor": 1.8, "short_utterance_ms": 1200, "short_extra_ms": 350,
            "noise_ceiling": 0.02}


def status() -> dict:
    found = engine()
    return {"available": found is not None, "engine": "whisper.cpp" if found else None,
            "model": found[1].name if found else None, "network": False,
            "endpoint": dict(ENDPOINT),
            "setup": None if found else "Build whisper.cpp into ~/.cache/doit-asr (DesktopAssistant "
                                        "scripts/setup-local-asr.sh) or set JARVIS_HUB_ASR_DIR."}


def validate_wav(data: bytes) -> dict:
    """Accept only small PCM WAV clips; return the format."""
    if not isinstance(data, (bytes, bytearray)) or len(data) > MAX_WAV_BYTES:
        raise VoiceError("Audio must be a WAV clip of at most 2 MB.", 413)
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise VoiceError("Audio must be a RIFF/WAVE file.")
    pos, fmt = 12, None
    while pos + 8 <= len(data):
        cid, size = data[pos:pos + 4], struct.unpack("<I", data[pos + 4:pos + 8])[0]
        if cid == b"fmt " and size >= 16:
            tag, channels, rate, _, _, bits = struct.unpack("<HHIIHH", data[pos + 8:pos + 24])
            fmt = {"format": tag, "channels": channels, "rate": rate, "bits": bits}
        if cid == b"data":
            if fmt is None or fmt["format"] != 1 or fmt["bits"] != 16 or fmt["channels"] not in (1, 2) \
                    or not 8000 <= fmt["rate"] <= 48000:
                raise VoiceError("Audio must be 16-bit PCM, mono or stereo, 8–48 kHz.")
            fmt["data_offset"], fmt["data_size"] = pos + 8, min(size, len(data) - pos - 8)
            fmt["seconds"] = round(min(size, len(data) - pos - 8) / (fmt["rate"] * fmt["channels"] * 2), 2)
            return fmt
        pos += 8 + size + (size & 1)
    raise VoiceError("WAV file has no audio data.")


SPEECH_RMS = 300  # int16 RMS of the loudest 30 ms frame; quieter clips are treated as silence


def has_speech(data: bytes, fmt: dict) -> bool:
    """Energy-based voice activity check; whisper invents words (often "you") for silence."""
    samples = array.array("h")
    samples.frombytes(bytes(data[fmt["data_offset"]:fmt["data_offset"] + fmt["data_size"] // 2 * 2]))
    frame = max(1, int(fmt["rate"] * fmt["channels"] * 0.03))
    loudest = 0.0
    for start in range(0, len(samples), frame):
        chunk = samples[start:start + frame]
        if chunk:
            loudest = max(loudest, math.sqrt(sum(x * x for x in chunk) / len(chunk)))
    return loudest >= SPEECH_RMS


class EndpointDetector:
    """Adaptive energy-based turn detector for normalized mono RMS frames (0..1).

    The noise floor follows minimum statistics: it drops immediately to quieter frames and creeps
    up slowly, so a voice is never learned as background. The silence wait adapts between
    ``min_silence_ms`` and ``max_silence_ms`` based on measured room noise, keeping quiet rooms
    responsive while tolerating noisy rooms without waiting forever. A soft residual above the
    release threshold extends the "still hearing something" window, but only a strong speech-level
    frame can move the endpoint deadline, so steady room noise cannot hold the microphone open.
    Pure and deterministic: callers pass timestamps in milliseconds. Returns
    'continue' | 'end' | 'no-speech' | 'max'.
    """

    def __init__(self, **options):
        cfg = {**ENDPOINT, **options}
        if not (0 < cfg["min_silence_ms"] <= cfg["silence_ms"] <= cfg["max_silence_ms"]):
            raise ValueError("Endpoint silence bounds must satisfy 0 < min <= silence <= max.")
        self.cfg = cfg
        self.floor = None
        self.ema = 0.0
        self.peak = 0.0
        self.t0 = None
        self.heard = False
        self.speech_start = 0.0
        self.last_voice = 0.0
        self.last_strong = 0.0
        self._last_verdict = "continue"

    @property
    def noise_floor(self) -> float:
        return float(self.floor or 0.0)

    def adaptive_silence_ms(self, effective_silence):
        """Quiet rooms use near the base wait; measured room noise stretches it to the cap."""
        floor = float(self.floor or 0.0)
        room = min(1.0, max(0.0, floor / max(0.001, self.cfg["noise_ceiling"])))
        span = max(0.0, self.cfg["max_silence_ms"] - self.cfg["silence_ms"])
        return min(self.cfg["max_silence_ms"], effective_silence + span * room)

    def push(self, rms, now):
        cfg = self.cfg
        rms = max(0.0, float(rms))
        now = float(now)
        if self.t0 is None:
            self.t0 = now
            self.last_voice = now
            self.speech_start = now
            self.last_strong = now
        increased = rms > self.ema if self.ema else True
        self.ema = (self.ema * 0.2 + rms * 0.8) if self.ema and increased else (
            self.ema * 0.6 + rms * 0.4 if self.ema else rms)
        # Minimum statistics: start from the first measured frame (so steady fan noise is not
        # mistaken for speech), drop instantly to quieter frames, creep up slowly so a voice is
        # never learned as background.
        self.floor = rms if self.floor is None else min(rms, min(self.floor * 1.015 + 1e-5, 0.03))
        on = max(cfg["min_threshold"] * 1.5, self.floor * cfg["on_factor"])
        off = max(cfg["min_threshold"], self.floor * cfg["off_factor"])
        if self.ema > on:
            if not self.heard:
                self.speech_start = now
            self.heard = True
            self.peak = max(self.ema, self.peak * 0.995)
            self.last_voice = now
            self.last_strong = now
        elif self.heard and self.ema > off:
            # Soft residual (room noise, a fan, a fading tail) extends presence only; the
            # endpoint deadline and backstop below still follow the last clear speech frame.
            self.last_voice = now
        if self.heard and now - self.speech_start > cfg["max_ms"]:
            self._last_verdict = "max"
            return "max"
        if self.heard:
            utterance_ms = self.last_voice - self.speech_start
            base = cfg["silence_ms"] + (cfg["short_extra_ms"] if utterance_ms < cfg["short_utterance_ms"] else 0)
            limit = min(cfg["max_silence_ms"], self.adaptive_silence_ms(base))
            if now - self.last_voice > limit:
                self._last_verdict = "end"
                return "end"
            if now - self.last_strong > max(limit * 2, 2200):
                self._last_verdict = "end"
                return "end"
        if not self.heard and now - self.t0 > cfg["no_speech_ms"]:
            self._last_verdict = "no-speech"
            return "no-speech"
        return "continue"

def transcribe(data: bytes, *, language: str = "en") -> dict:
    fmt = validate_wav(data)
    if not has_speech(data, fmt):
        return {"text": "", "seconds": fmt["seconds"], "engine": None, "model": None, "speech": False}
    found = engine()
    if found is None:
        raise VoiceError("Local speech recognition is not installed. " + status()["setup"], 503)
    if not _LOCK.acquire(blocking=False):
        raise VoiceError("Already transcribing another clip.", 409)
    try:
        cli, model = found
        with tempfile.TemporaryDirectory(prefix="jarvis-voice-") as tmp:
            os.chmod(tmp, 0o700)
            clip = Path(tmp) / "clip.wav"
            clip.write_bytes(bytes(data))
            try:
                out = subprocess.run([str(cli), "-m", str(model), "-f", str(clip), "-nt", "-np", "-l", language,
                                      "-t", str(min(4, os.cpu_count() or 1))],
                                     capture_output=True, text=True, timeout=TIMEOUT, stdin=subprocess.DEVNULL)
            except subprocess.TimeoutExpired:
                raise VoiceError("Speech recognition timed out.", 504) from None
        if out.returncode:
            raise VoiceError("Speech recognition failed.", 502)
        lines = [l.strip() for l in out.stdout.splitlines() if l.strip() and l.strip() not in _NOISE]
        return {"text": " ".join(lines).strip(), "seconds": fmt["seconds"], "engine": "whisper.cpp",
                "model": model.name, "speech": True}
    finally:
        _LOCK.release()
