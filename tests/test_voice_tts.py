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
    monkeypatch.setattr(voice_tts, "_state", {"owner": None, "error": None, "verified": {}, "seen": {}, "said": {}, "plan": None})


def no_local(monkeypatch):
    monkeypatch.setattr(voice_tts, "_roots", lambda: [])


def events():
    with db.connect() as conn:
        return [(r["entity_id"], r["category"], r["detail_json"]) for r in
                conn.execute("SELECT * FROM runtime_events WHERE category LIKE 'voice.%' ORDER BY id")]


def test_defaults_are_private_and_settings_persist():
    cfg = voice_tts.settings()
    # A fresh installation speaks, but never through the cloud and never without being asked.
    assert cfg["enabled"] is True and cfg["cloud"] is False and cfg["fallback"] == "local"
    assert (cfg["voice"], cfg["kokoro_voice"], cfg["rate"]) == ("kokoro", "af_heart", 1.0)  # local, free, unlimited
    assert voice_tts.status()["saved"] is False
    voice_tts.update_settings({"enabled": False, "rate": 1.25, "volume": 0.4, "fallback": "browser"})
    assert voice_tts.settings() == {**cfg, "enabled": False, "rate": 1.25, "volume": 0.4, "fallback": "browser"}
    assert voice_tts.status()["saved"] is True
    for bad in ({}, {"rate": 9}, {"volume": -1}, {"voice": "clone"}, {"enabled": "yes"}, {"key": "x"}, [],
                {"cloud_limit": -1}, {"cloud_limit": 1.5}, {"cache": 1}, {"kokoro_voice": "../../etc/passwd"},
                {"kokoro_voice": "zf_xiaoyi"}, {"kokoro_voice": 7}):
        with pytest.raises(ValueError):
            voice_tts.update_settings(bad)


def test_amelia_is_never_used_without_consent_and_credentials(monkeypatch):
    no_local(monkeypatch)
    monkeypatch.setattr(voice_tts, "_request", lambda *a, **k: pytest.fail("no cloud request may be sent"))
    assert voice_tts.status()["active"] == "browser"  # nothing installed or allowed: the browser voice
    voice_tts.update_settings({"enabled": True})
    st = voice_tts.status()
    assert (st["active"], st["label"], st["amelia"]["configured"]) == ("browser", "Browser voice (final fallback)", False)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "k")
    monkeypatch.setenv("JARVIS_HUB_ELEVENLABS_VOICE_ID", "abc123")
    assert voice_tts.status()["active"] == "browser"  # key present, but cloud speech not allowed
    with pytest.raises(voice_tts.SpeechError) as exc:
        voice_tts.speak("hello", "tab1")
    assert exc.value.status == 503
    voice_tts.update_settings({"fallback": "none", "voice": "local"})
    assert voice_tts.status()["label"] == "Unavailable"


def test_a_mute_saved_before_the_default_changed_is_kept():
    from jarvis_hub import hq_store
    with db.connect() as conn, db.transaction(conn):  # what an earlier version stored for a muted user
        hq_store._put_doc(conn, "voice", {"enabled": False, "auto": True, "voice": "amelia", "fallback": "local",
                                          "cloud": False, "volume": 1.0, "rate": 1.0, "ptt": True}, 1)
    assert voice_tts.settings()["enabled"] is False and voice_tts.settings()["cloud_limit"] == 3000
    with pytest.raises(voice_tts.SpeechError) as exc:
        voice_tts.speak("hello", "tab1")
    assert exc.value.status == 409


def test_mute_and_input_limits(monkeypatch):
    voice_tts.update_settings({"enabled": False})
    with pytest.raises(voice_tts.SpeechError) as exc:
        voice_tts.speak("hello", "tab1")
    assert exc.value.status == 409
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
        body = {"/v1/user/subscription": {"tier": "creator", "character_count": 1200, "character_limit": 100000},
                "/v1/voices": {"voices": [{"voice_id": "abc123", "name": "Amelia - Enthusiastic and Expressive"},
                                          {"voice_id": "zzz999", "name": "George"}]}}.get(
            self.path, {"name": "Amelia - Enthusiastic and Expressive" if self.path.endswith("abc123") else "George"})
        self._reply(200, json.dumps(body).encode(), "application/json")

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
    voice_tts.update_settings({"enabled": True, "voice": "amelia", "cloud": True, "fallback": "browser", "rate": 1.5})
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
    voice_tts.update_settings({"enabled": True, "voice": "amelia", "cloud": True, "fallback": "browser"})
    with pytest.raises(voice_tts.SpeechError) as exc:
        voice_tts.speak("hello", "tab1")
    assert exc.value.status == 503 and "usage limit" in str(exc.value)
    assert "usage limit" in voice_tts.status()["error"]


@REAL
def test_real_local_speech_and_cloud_failure_falls_back(eleven):
    import wave, io
    eleven.fail = True
    voice_tts.update_settings({"enabled": True, "voice": "amelia", "cloud": True, "fallback": "local"})
    audio, mime, used = voice_tts.speak("Good evening. Two deadlines are due this week.", "tab1")
    assert (mime, used) == ("audio/wav", "local") and "usage limit" in voice_tts.status()["error"]
    with wave.open(io.BytesIO(audio)) as clip:
        slow = clip.getnframes() / clip.getframerate()
        assert 2 < slow < 8 and clip.getsampwidth() == 2
    voice_tts.update_settings({"voice": "local", "rate": 2.0})
    with wave.open(io.BytesIO(voice_tts.speak("Good evening. Two deadlines are due this week.", "tab1")[0])) as clip:
        assert clip.getnframes() / clip.getframerate() < slow * 0.75  # the rate setting changes real audio
    assert voice_tts.status()["label"] == "Piper Cori (lightweight offline fallback)"


def test_key_is_stored_privately_and_never_returned(monkeypatch, tmp_path):
    no_local(monkeypatch)
    st = voice_tts.save_provider({"api_key": "sk_very_secret_value", "voice_id": "abc123"})
    path = tmp_path / "voice_provider.json"
    assert path.stat().st_mode & 0o777 == 0o600
    assert st["amelia"]["configured"] and st["amelia"]["has_key"] and st["amelia"]["voice_id"] == "abc123"
    assert "sk_very_secret_value" not in json.dumps(voice_tts.status())
    assert "sk_very_secret_value" not in json.dumps(events())
    for bad in ({}, {"voice_id": "../x"}, {"api_key": "has space"}, {"api_key": 5}, {"other": "x"}):
        with pytest.raises(ValueError):
            voice_tts.save_provider(bad)
    assert voice_tts.save_provider({"api_key": ""})["amelia"]["has_key"] is False  # removed again


def test_connection_test_validates_the_voice_without_generating_speech(eleven, monkeypatch):
    monkeypatch.delenv("JARVIS_HUB_ELEVENLABS_VOICE_ID")
    out = voice_tts.test_provider()  # key only: lists the Amelia voices in the account
    assert out["candidates"] == [{"voice_id": "abc123", "name": "Amelia - Enthusiastic and Expressive"}]
    assert out["plan"] == {"tier": "creator", "used": 1200, "limit": 100000} and out["voice_name"] is None
    voice_tts.save_provider({"voice_id": "zzz999"})
    assert voice_tts.test_provider()["is_amelia"] is False  # a wrong ID is reported, not assumed
    voice_tts.save_provider({"voice_id": "abc123"})
    assert voice_tts.test_provider()["is_amelia"] is True
    assert all(method == "GET" for method, *_ in eleven.seen)  # nothing was synthesised, no credits used
    monkeypatch.delenv("ELEVENLABS_API_KEY")
    with pytest.raises(voice_tts.SpeechError):
        voice_tts.test_provider()


def test_daily_cloud_limit_stops_spending(eleven, monkeypatch):
    no_local(monkeypatch)
    voice_tts.update_settings({"voice": "amelia", "cloud": True, "fallback": "browser", "cloud_limit": 20, "cache": False})
    voice_tts.speak("Twelve chars", "tab1")
    assert voice_tts.status()["amelia"]["used_today"] == 12
    with pytest.raises(voice_tts.SpeechError) as exc:
        voice_tts.speak("Another dozen", "tab1")
    assert "limit" in str(exc.value) and voice_tts.status()["amelia"]["used_today"] == 12
    assert len([e for e in eleven.seen if e[0] == "POST"]) == 1


def test_cache_keeps_only_short_repeated_phrases_and_is_bounded(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(voice_tts, "local_engine", lambda: (voice_tts.Path("/py"), voice_tts.Path("/voice.onnx")))
    monkeypatch.setattr(voice_tts, "_piper", lambda text, rate: calls.append(text) or b"RIFF" + text.encode())
    voice_tts.update_settings({"voice": "local"})
    long_reply = "This is a private answer about your week that is far longer than a fixed interface phrase."
    for _ in range(4):
        voice_tts.speak("Noted.", "tab1")
        voice_tts.speak(long_reply, "tab1")
    assert calls.count("Noted.") == 3 and calls.count(long_reply) == 4  # third time stored, fourth from the cache
    files = list((tmp_path / "voice_cache").iterdir())
    assert len(files) == 1 and files[0].stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "voice_cache").stat().st_mode & 0o777 == 0o700 and b"private" not in files[0].read_bytes()
    monkeypatch.setattr(voice_tts, "CACHE_FILES", 2)
    for n in range(5):
        for _ in range(3):
            voice_tts.speak(f"Phrase {'abcde'[n]}.", "tab1")
    assert voice_tts.status()["cache"]["phrases"] == 2  # oldest evicted
    assert voice_tts.clear_cache() == {"cleared": 2} and voice_tts.status()["cache"]["phrases"] == 0
    voice_tts.speak("Welcome back.", "tab1")  # a fixed interface phrase is kept from its first use
    assert voice_tts.status()["cache"]["phrases"] == 1
    for private in ("Call me on 5550100.", "Mail a@b.co now.", "Open /home/me/notes."):  # never kept, however often
        for _ in range(4):
            voice_tts.speak(private, "tab1")
    assert voice_tts.status()["cache"]["phrases"] == 1
    voice_tts.clear_cache()
    voice_tts.update_settings({"cache": False})
    for _ in range(4):
        voice_tts.speak("Noted.", "tab1")
    assert voice_tts.status()["cache"]["phrases"] == 0


def test_speech_nobody_waits_for_is_not_generated(monkeypatch):
    monkeypatch.setattr(voice_tts, "local_engine", lambda: (voice_tts.Path("/py"), voice_tts.Path("/voice.onnx")))
    monkeypatch.setattr(voice_tts, "_piper", lambda *a: pytest.fail("an interrupted request must not be synthesised"))
    voice_tts.update_settings({"voice": "local"})
    with pytest.raises(voice_tts.SpeechError) as exc:
        voice_tts.speak("Old sentence.", "tab1", cancelled=lambda: True)
    assert exc.value.status == 499


def test_an_announcement_is_claimed_once():
    assert voice_tts.claim("tab1", "reminder:41") == {"ok": True}
    assert voice_tts.claim("tab2", "reminder:41") == {"ok": False}
    assert voice_tts.claim("tab2", "reminder:42") == {"ok": True}
    with pytest.raises(voice_tts.SpeechError):
        voice_tts.claim("tab1", "")


def test_http(hub):
    say = {"text": "hi", "owner": "tab1"}
    assert request(hub, "/v1/voice/speak", "POST", say, auth=False)[0] == 401
    assert request(hub, "/v1/voice/status")[1]["speech"]["settings"]["enabled"] is True
    assert request(hub, "/v1/voice/settings", "POST", {"enabled": False})[0] == 200
    assert request(hub, "/v1/voice/speak", "POST", say)[0] == 409
    assert request(hub, "/v1/voice/speak", "POST", {"text": "hi"})[0] == 400
    assert request(hub, "/v1/voice/settings", "POST", {"volume": 4})[0] == 400
    code, body, _ = request(hub, "/v1/voice/settings", "POST", {"enabled": True, "volume": 0.5})
    assert code == 200 and body["settings"]["volume"] == 0.5
    assert request(hub, "/v1/voice/stop", "POST", {})[1] == {"stopped": True}
    assert request(hub, "/v1/voice/stop", "POST", {"owner": "tab1"})[1] == {"stopped": True}
    assert request(hub, "/v1/voice/stop", "POST", {"owner": "../x"})[0] == 400
    assert [e[0] for e in events() if e[1] == "voice.stopped"] == ["all", "tab1"]  # the asker is named
    assert request(hub, "/v1/voice/claim", "POST", {"owner": "tab1", "key": "k1"})[1] == {"ok": True}
    assert request(hub, "/v1/voice/claim", "POST", {"owner": "tab2", "key": "k1"})[1] == {"ok": False}
    code, body, _ = request(hub, "/v1/voice/provider", "POST", {"api_key": "sk_http_secret", "voice_id": "abc123"})
    assert code == 200 and body["amelia"]["has_key"] and "sk_http_secret" not in json.dumps(body)
    assert request(hub, "/v1/voice/provider", "POST", {"voice_id": "bad id"})[0] == 400
    assert request(hub, "/v1/voice/cache/clear", "POST", {})[1] == {"cleared": 0}
    assert request(hub, "/v1/voice/provider/test", "POST", {})[0] == 503  # no network in tests: reported, not hidden
    code, body, _ = request(hub, "/v1/inference/lease", "POST", {"label": "DO.IT chat", "wait": 1})
    assert code == 201 and request(hub, "/v1/inference")[1]["active"]["label"] == "DO.IT chat"
    assert request(hub, "/v1/inference/lease", "POST", {"wait": 0})[0] == 409
    assert request(hub, "/v1/inference/lease", "POST", {"wait": 999})[0] == 400
    assert request(hub, "/v1/inference/lease/" + body["id"], "DELETE")[1] == {"released": True}
    assert request(hub, "/v1/inference/lease/" + body["id"], "DELETE")[1] == {"released": False}
