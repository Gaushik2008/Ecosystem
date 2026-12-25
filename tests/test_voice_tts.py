"""Speech output. The ElevenLabs tests use a local stand-in server (a test double: no real
Amelia audio is produced or claimed). The Piper tests are real synthesis and opt-in."""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from jarvis_hub import db, voice_tts
from test_dashboard import hub, request  # noqa: F401

REAL = pytest.mark.skipif(os.environ.get("ECOSYSTEM_TTS_TEST") != "1" or voice_tts.local_engine() is None,
                          reason="Enable with ECOSYSTEM_TTS_TEST=1 and an installed local voice")


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    monkeypatch.delenv("JARVIS_HUB_ELEVENLABS_VOICE_ID", raising=False)
    monkeypatch.setattr(voice_tts, "_state", {"owner": None, "error": None, "verified": {}})


def no_local(monkeypatch):
    monkeypatch.setattr(voice_tts, "_roots", lambda: [])


def events():
    with db.connect() as conn:
        return [(r["entity_id"], r["category"], r["detail_json"]) for r in
                conn.execute("SELECT * FROM runtime_events WHERE category LIKE 'voice.%' ORDER BY id")]


def test_defaults_are_private_and_settings_persist():
    cfg = voice_tts.settings()
    assert cfg["enabled"] is False and cfg["cloud"] is False and cfg["voice"] == "amelia"
    voice_tts.update_settings({"enabled": True, "rate": 1.25, "volume": 0.4, "fallback": "browser"})
    assert voice_tts.settings() == {**cfg, "enabled": True, "rate": 1.25, "volume": 0.4, "fallback": "browser"}
    for bad in ({}, {"rate": 9}, {"volume": -1}, {"voice": "clone"}, {"enabled": "yes"}, {"key": "x"}, []):
        with pytest.raises(ValueError):
            voice_tts.update_settings(bad)


def test_amelia_is_never_used_without_consent_and_credentials(monkeypatch):
    no_local(monkeypatch)
    monkeypatch.setattr(voice_tts, "_request", lambda *a, **k: pytest.fail("no cloud request may be sent"))
    assert voice_tts.status()["active"] == "browser"  # nothing installed or allowed: the browser voice
    voice_tts.update_settings({"enabled": True})
    st = voice_tts.status()
    assert (st["active"], st["label"], st["amelia"]["configured"]) == ("browser", "Offline fallback", False)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "k")
    monkeypatch.setenv("JARVIS_HUB_ELEVENLABS_VOICE_ID", "abc123")
    assert voice_tts.status()["active"] == "browser"  # key present, but cloud speech not allowed
    with pytest.raises(voice_tts.SpeechError) as exc:
        voice_tts.speak("hello", "tab1")
    assert exc.value.status == 503
    voice_tts.update_settings({"fallback": "none", "voice": "local"})
    assert voice_tts.status()["label"] == "Unavailable"


def test_mute_and_input_limits(monkeypatch):
    with pytest.raises(voice_tts.SpeechError) as exc:
        voice_tts.speak("hello", "tab1")
    assert exc.value.status == 409  # muted by default
    voice_tts.update_settings({"enabled": True})
    for text, owner in (("", "a"), ("x" * 701, "a"), (5, "a"), ("hi", "../x"), ("hi", "")):
        with pytest.raises(voice_tts.SpeechError):
            voice_tts.speak(text, owner)


class _Eleven(BaseHTTPRequestHandler):
    seen, fail = [], False

    def _reply(self, code, body, mime):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        type(self).seen.append(("GET", self.path, self.headers["xi-api-key"], None))
        self._reply(200, b'{"name":"Amelia - Enthusiastic and Expressive"}', "application/json")

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append(("POST", self.path, self.headers["xi-api-key"], body))
        self._reply(429, b"{}", "application/json") if type(self).fail else self._reply(200, b"ID3fake", "audio/mpeg")

    def log_message(self, *a):
        pass


@pytest.fixture
def eleven(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), _Eleven)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _Eleven.seen, _Eleven.fail = [], False
    monkeypatch.setattr(voice_tts, "ELEVEN_URL", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "secret-key")
    monkeypatch.setenv("JARVIS_HUB_ELEVENLABS_VOICE_ID", "abc123")
    yield _Eleven
    server.shutdown()


def test_cloud_contract_sends_only_text_and_one_owner_speaks(eleven, monkeypatch):
    no_local(monkeypatch)
    voice_tts.update_settings({"enabled": True, "cloud": True, "fallback": "browser", "rate": 1.5})
    assert voice_tts.status()["label"] == "Cloud voice (not yet confirmed as Amelia)"
    audio, mime, used = voice_tts.speak("Build passed.", "tab1")
    assert (audio, mime, used) == (b"ID3fake", "audio/mpeg", "amelia")
    assert voice_tts.status()["label"] == "Exact Amelia"  # the provider itself named the voice
    get, post = eleven.seen
    assert get[:3] == ("GET", "/v1/voices/abc123", "secret-key")
    assert post[1].startswith("/v1/text-to-speech/abc123") and post[3]["text"] == "Build passed."
    assert set(post[3]) == {"text", "model_id", "voice_settings"} and post[3]["voice_settings"] == {"speed": 1.2}
    voice_tts.speak("Again.", "tab1")
    voice_tts.speak("My turn.", "doit")
    voice_tts.stop()
    log = [e for e in events() if e[1] != "voice.settings"]
    assert [(e[0], e[1]) for e in log] == [("tab1", "voice.speaking"), ("doit", "voice.speaking"), ("all", "voice.stopped")]
    assert all(e[2] is None for e in log) and "secret-key" not in json.dumps(voice_tts.status())


def test_provider_failure_is_reported_not_hidden(eleven, monkeypatch):
    no_local(monkeypatch)
    eleven.fail = True
    voice_tts.update_settings({"enabled": True, "cloud": True, "fallback": "browser"})
    with pytest.raises(voice_tts.SpeechError) as exc:
        voice_tts.speak("hello", "tab1")
    assert exc.value.status == 503 and "usage limit" in str(exc.value)
    assert "usage limit" in voice_tts.status()["error"]


@REAL
def test_real_local_speech_and_cloud_failure_falls_back(eleven):
    import wave, io
    eleven.fail = True
    voice_tts.update_settings({"enabled": True, "cloud": True, "fallback": "local"})
    audio, mime, used = voice_tts.speak("Good evening. Two deadlines are due this week.", "tab1")
    assert (mime, used) == ("audio/wav", "local") and "usage limit" in voice_tts.status()["error"]
    with wave.open(io.BytesIO(audio)) as clip:
        slow = clip.getnframes() / clip.getframerate()
        assert 2 < slow < 8 and clip.getsampwidth() == 2
    voice_tts.update_settings({"voice": "local", "rate": 2.0})
    with wave.open(io.BytesIO(voice_tts.speak("Good evening. Two deadlines are due this week.", "tab1")[0])) as clip:
        assert clip.getnframes() / clip.getframerate() < slow * 0.75  # the rate setting changes real audio
    assert voice_tts.status()["label"] == "Local alternative"


def test_http(hub):
    say = {"text": "hi", "owner": "tab1"}
    assert request(hub, "/v1/voice/speak", "POST", say, auth=False)[0] == 401
    assert request(hub, "/v1/voice/status")[1]["speech"]["settings"]["enabled"] is False
    assert request(hub, "/v1/voice/speak", "POST", say)[0] == 409
    assert request(hub, "/v1/voice/speak", "POST", {"text": "hi"})[0] == 400
    assert request(hub, "/v1/voice/settings", "POST", {"volume": 4})[0] == 400
    code, body, _ = request(hub, "/v1/voice/settings", "POST", {"enabled": True, "volume": 0.5})
    assert code == 200 and body["settings"]["volume"] == 0.5
    assert request(hub, "/v1/voice/stop", "POST", {})[1] == {"stopped": True}
    assert request(hub, "/v1/voice/stop", "POST", {"owner": "tab1"})[1] == {"stopped": True}
    assert request(hub, "/v1/voice/stop", "POST", {"owner": "../x"})[0] == 400
    assert [e[0] for e in events() if e[1] == "voice.stopped"] == ["all", "tab1"]  # the asker is named
