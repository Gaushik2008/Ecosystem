"""Local speech recognition. Format checks always run; transcription uses the real
whisper.cpp engine on a real recording and is opt-in (ECOSYSTEM_ASR_TEST=1)."""
import io
import os
import struct
import wave
from pathlib import Path

import pytest

from jarvis_hub import voice_local
from test_dashboard import hub, request  # noqa: F401

JFK = Path(__file__).parent / "data" / "audio" / "jfk.wav"  # sample recording shipped with whisper.cpp (MIT)
real = pytest.mark.skipif(os.environ.get("ECOSYSTEM_ASR_TEST") != "1" or voice_local.engine() is None,
                          reason="Real whisper.cpp test: build it into ~/.cache/doit-asr and set ECOSYSTEM_ASR_TEST=1")


def wav(seconds=0.5, rate=16000, width=2, channels=1):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(b"\0" * int(seconds * rate) * width * channels)
    return buf.getvalue()


def test_validation():
    assert voice_local.validate_wav(wav())["seconds"] == 0.5
    assert voice_local.has_speech(JFK.read_bytes(), voice_local.validate_wav(JFK.read_bytes()))
    assert not voice_local.has_speech(wav(), voice_local.validate_wav(wav()))
    for bad in (b"", b"not audio" * 10, wav(width=1), wav(rate=4000), b"RIFF" + b"\0" * 4 + b"WAVE" + b"\0" * 40):
        with pytest.raises(voice_local.VoiceError):
            voice_local.validate_wav(bad)
    with pytest.raises(voice_local.VoiceError) as big:
        voice_local.validate_wav(b"RIFF" + b"\0" * voice_local.MAX_WAV_BYTES)
    assert big.value.status == 413


def test_missing_engine_is_reported(monkeypatch, tmp_path):
    monkeypatch.setattr(voice_local.Path, "home", lambda: tmp_path)
    monkeypatch.delenv("JARVIS_HUB_ASR_DIR", raising=False)
    assert voice_local.status()["available"] is False
    with pytest.raises(voice_local.VoiceError) as err:
        voice_local.transcribe(JFK.read_bytes())
    assert err.value.status == 503


def test_http_requires_auth_and_wav(hub):
    assert request(hub, "/v1/voice/status", auth=False)[0] == 401
    assert request(hub, "/v1/voice/transcribe", "POST", raw=wav(), auth=False,
                   headers={"Content-Type": "audio/wav"})[0] == 401
    assert request(hub, "/v1/voice/transcribe", "POST", {"text": "x"})[0] == 415  # JSON is not audio


@real
def test_real_transcription_of_a_recording():
    out = voice_local.transcribe(JFK.read_bytes())
    assert "ask not what your country can do for you" in out["text"].lower()
    assert out["engine"] == "whisper.cpp" and out["seconds"] == pytest.approx(11.0, abs=0.2)


@real
def test_real_transcription_over_http(hub):
    import http.client, json
    conn = http.client.HTTPConnection("127.0.0.1", hub.server_port, timeout=60)  # real transcription takes seconds
    conn.request("POST", "/v1/voice/transcribe", body=JFK.read_bytes(),
                 headers={"Authorization": "Bearer " + hub.token, "Content-Type": "audio/wav"})
    response = conn.getresponse()
    body = json.loads(response.read())
    assert response.status == 200 and "your country" in body["text"].lower()


@real
def test_silence_yields_no_text():
    assert voice_local.transcribe(wav(seconds=2))["text"] == ""
