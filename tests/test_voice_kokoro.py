"""Kokoro as the default voice. Most tests drive voice_tts against a stand-in worker that speaks the
real worker's pipe protocol (a test double: it produces no Kokoro audio). The REAL tests run the
installed Kokoro 82M model and are opt-in: ECOSYSTEM_KOKORO_TEST=1 after scripts/setup_kokoro.sh."""
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import wave
import zipfile
from pathlib import Path

import pytest

from jarvis_hub import hq_store, db, voice_tts
from test_dashboard import hub, request  # noqa: F401

REAL_ENGINE = voice_tts.kokoro_engine  # conftest hides the installed Kokoro from every test; REAL tests restore it
REAL = pytest.mark.skipif(os.environ.get("ECOSYSTEM_KOKORO_TEST") != "1" or voice_tts.kokoro_engine() is None,
                          reason="Enable with ECOSYSTEM_KOKORO_TEST=1 after scripts/setup_kokoro.sh")

FAKE_WORKER = r'''
import json, os, sys, time
out = sys.stdout.buffer
if os.path.exists(os.path.join(os.path.dirname(__file__), "slow_start")): time.sleep(60)
out.write(json.dumps({"ready": True, "g2p": "fake"}).encode() + b"\n"); out.flush()
for line in sys.stdin.buffer:
    req = json.loads(line)
    if req["text"] == "crash now": os._exit(1)
    if req["text"] == "hang now": time.sleep(60)
    time.sleep(0.05)
    audio = b"RIFF" + json.dumps({"pid": os.getpid(), **req}).encode().ljust(60, b" ")
    out.write(json.dumps({"ok": True, "bytes": len(audio)}).encode() + b"\n" + audio); out.flush()
'''


@pytest.fixture
def kokoro(monkeypatch, tmp_path):
    """An installed-looking Kokoro directory whose worker is the stand-in above."""
    root = tmp_path / "kokoro"
    (root / "venv" / "bin").mkdir(parents=True)
    (root / "venv" / "bin" / "python").symlink_to(sys.executable)
    (root / "kokoro-v1.0.onnx").write_bytes(b"model")
    with zipfile.ZipFile(root / "voices-v1.0.bin", "w") as pack:
        for name in ("af_heart", "af_bella", "bm_george", "zf_xiaoyi", "../evil"):
            pack.writestr(name + ".npy", b"")
    worker = tmp_path / "fake_worker.py"
    worker.write_text(FAKE_WORKER)
    monkeypatch.setattr(voice_tts, "kokoro_engine", REAL_ENGINE)  # the real lookup, pointed at the stand-in
    monkeypatch.setenv("JARVIS_HUB_KOKORO_DIR", str(root))
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    monkeypatch.setattr(voice_tts, "_roots", lambda: [])
    monkeypatch.setattr(voice_tts, "KOKORO_WORKER", worker)
    yield root
    voice_tts.shutdown()


def said(audio):
    return json.loads(audio[4:])


def test_kokoro_heart_is_the_default_voice_and_needs_no_key(kokoro):
    st = voice_tts.status()
    assert (st["active"], st["label"]) == ("kokoro", "Kokoro — Heart (af_heart)")
    k = st["kokoro"]
    assert k["available"] and k["voice"] == "af_heart" and k["model"].startswith("Kokoro-82M v1.0")
    assert (k["local"], k["needs_key"], k["quota"]) == (True, False, None)
    assert k["voices"] == ["af_bella", "af_heart", "bm_george"]  # English voices only; odd names in the pack ignored
    assert k["loaded"] is False and voice_tts._kokoro["proc"] is None  # looking at the status loads nothing
    audio, mime, used = voice_tts.speak("Good morning.", "tab1")
    assert (mime, used) == ("audio/wav", "kokoro") and said(audio)["voice"] == "af_heart" and said(audio)["speed"] == 1.0
    assert voice_tts.status()["kokoro"]["loaded"] is True


def test_one_worker_serves_every_client_and_text_is_made_speakable(kokoro):
    voice_tts.update_settings({"rate": 1.25, "cache": False})
    first = said(voice_tts.speak("JARVIS meets at 17:30 on 2026-12-26, e.g. with 1.5 GB free.", "web1")[0])
    assert first["text"] == "Jarvis meets at 5:30 PM on December 26, 2026, for example, with 1.5 gigabytes free."
    assert first["speed"] == 1.25
    results = []
    threads = [threading.Thread(target=lambda n=n: results.append(said(voice_tts.speak(f"Reply {n}.", owner)[0])))
               for n, owner in enumerate(("doit", "emo", "web1", "web2"))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert sorted(r["text"] for r in results) == [f"Reply {n}." for n in range(4)]
    assert {r["pid"] for r in results} == {first["pid"]}  # JARVIS, DO.IT and EMO share one loaded model
    assert len(subprocess.run(["pgrep", "-f", str(voice_tts.KOKORO_WORKER)], capture_output=True).stdout.split()) == 1


def test_voice_choice_is_validated_and_never_plays_stale_audio(kokoro):
    for bad in ("zf_xiaoyi", "af_missing", "../evil", "af_heart; rm -rf ~", ""):
        with pytest.raises(ValueError):
            voice_tts.update_settings({"kokoro_voice": bad})
    assert said(voice_tts.speak("Welcome back.", "tab1")[0])["voice"] == "af_heart"
    assert voice_tts.status()["cache"]["phrases"] == 1  # a fixed phrase: kept from the first use
    voice_tts.update_settings({"kokoro_voice": "af_bella"})
    assert voice_tts.status()["label"] == "Kokoro — Bella (af_bella)"
    assert said(voice_tts.speak("Welcome back.", "tab1")[0])["voice"] == "af_bella"  # not the cached Heart audio
    voice_tts.update_settings({"rate": 1.5})
    assert said(voice_tts.speak("Welcome back.", "tab1")[0])["speed"] == 1.5  # nor audio at the old speed
    assert voice_tts.status()["cache"]["phrases"] == 3


def test_a_failed_worker_falls_back_to_piper_and_recovers(kokoro, monkeypatch):
    monkeypatch.setattr(voice_tts, "local_engine", lambda: (Path("/py"), Path("/cori.onnx")))
    monkeypatch.setattr(voice_tts, "_piper", lambda text, rate: b"RIFFpiper")
    pid = said(voice_tts.speak("Hello there.", "tab1")[0])["pid"]
    audio, _, used = voice_tts.speak("crash now", "tab1")
    assert (audio, used) == (b"RIFFpiper", "local") and "Kokoro" in voice_tts.status()["error"]
    again = said(voice_tts.speak("Hello again.", "tab1")[0])  # a new worker starts by itself
    assert again["pid"] != pid and voice_tts.status()["error"] is None
    monkeypatch.setattr(voice_tts, "TIMEOUT", 0.5)
    started = time.monotonic()
    assert voice_tts.speak("hang now", "tab1")[2] == "local"  # a stuck worker is stopped, not waited for
    assert time.monotonic() - started < 5 and voice_tts._kokoro["proc"] is None
    monkeypatch.setattr(voice_tts, "KOKORO_WORKER", kokoro / "no_such_worker.py")
    assert voice_tts.speak("Still here.", "tab1")[2] == "local"  # a worker that cannot start at all
    assert "could not start" in voice_tts.status()["kokoro"]["error"]


def test_without_any_local_voice_the_paid_cloud_voice_is_still_not_used(kokoro, monkeypatch):
    monkeypatch.setenv("JARVIS_HUB_KOKORO_DIR", str(kokoro / "missing"))
    monkeypatch.setattr(voice_tts, "kokoro_engine", lambda: None)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "k")
    monkeypatch.setenv("JARVIS_HUB_ELEVENLABS_VOICE_ID", "abc123")
    monkeypatch.setattr(voice_tts, "_request", lambda *a, **k: pytest.fail("no cloud request may be sent"))
    voice_tts.update_settings({"cloud": True})  # allowed, but Kokoro is still the chosen voice
    st = voice_tts.status()
    assert st["active"] == "browser" and st["kokoro"]["setup"].startswith("Run scripts/setup_kokoro.sh")
    with pytest.raises(voice_tts.SpeechError):
        voice_tts.speak("hello", "tab1")


def test_the_old_cloud_default_becomes_kokoro_but_saved_choices_are_kept(kokoro):
    with db.connect() as conn, db.transaction(conn):  # stored by the previous version for a muted user
        hq_store._put_doc(conn, "voice", {"enabled": False, "auto": True, "voice": "amelia", "fallback": "local",
                                          "cloud": False, "volume": 0.3, "rate": 1.1, "ptt": True}, 1)
    cfg = voice_tts.settings()
    assert (cfg["voice"], cfg["enabled"], cfg["volume"], cfg["rate"]) == ("kokoro", False, 0.3, 1.1)
    with pytest.raises(voice_tts.SpeechError) as exc:
        voice_tts.speak("hello", "tab1")
    assert exc.value.status == 409 and voice_tts._kokoro["proc"] is None  # muted: nothing is even loaded
    voice_tts.update_settings({"voice": "local"})
    assert voice_tts.settings()["voice"] == "local"  # an explicit choice of Piper stays


def test_interrupted_speech_is_skipped_and_shutdown_and_idle_unload_leave_no_process(kokoro, monkeypatch):
    with pytest.raises(voice_tts.SpeechError) as exc:
        voice_tts.speak("Nobody is listening any more.", "tab1", cancelled=lambda: True)
    assert exc.value.status == 499 and voice_tts._kokoro["proc"] is None
    voice_tts.speak("Hello.", "tab1")
    proc = voice_tts._kokoro["proc"]
    voice_tts.shutdown()
    assert proc.poll() is not None and voice_tts.status()["kokoro"]["loaded"] is False
    monkeypatch.setenv("JARVIS_HUB_KOKORO_IDLE", "1")
    voice_tts.speak("Hello.", "tab1")
    proc = voice_tts._kokoro["proc"]
    assert proc.poll() is None
    deadline = time.monotonic() + 6
    while proc.poll() is None and time.monotonic() < deadline:
        time.sleep(0.1)
    assert proc.poll() is not None and voice_tts._kokoro["proc"] is None  # unloaded after a quiet spell
    assert said(voice_tts.speak("Back again.", "tab1")[0])["text"] == "Back again."  # and reloaded on demand


def test_shutdown_does_not_wait_for_a_model_that_is_still_loading(kokoro):
    (kokoro.parent / "slow_start").write_text("")  # the stand-in worker now takes a minute to become ready
    voice_tts.warm()
    deadline = time.monotonic() + 5
    while voice_tts._kokoro["proc"] is None and time.monotonic() < deadline:
        time.sleep(0.05)
    proc, started = voice_tts._kokoro["proc"], time.monotonic()
    assert proc is not None and voice_tts.status()["kokoro"]["loading"] is True
    voice_tts.shutdown()
    assert time.monotonic() - started < 3 and proc.poll() is not None and voice_tts._kokoro["proc"] is None


def test_warm_loads_only_when_kokoro_will_speak(kokoro):
    voice_tts.update_settings({"enabled": False})
    voice_tts.warm()
    time.sleep(0.6)
    assert voice_tts._kokoro["proc"] is None  # muted: no model in memory
    voice_tts.update_settings({"enabled": True})
    voice_tts.warm()
    deadline = time.monotonic() + 10
    while not voice_tts.status()["kokoro"]["loaded"] and time.monotonic() < deadline:
        time.sleep(0.1)
    assert voice_tts.status()["kokoro"]["loaded"] is True


def test_spoken_text_rules():
    say = voice_tts.spoken
    assert say("Uses 3.5% CPU, 250 ms, 512MB, v1.0.2 of DO.IT.") == \
        "Uses 3.5 percent CPU, 250 milliseconds, 512 megabytes, version 1 point 0 point 2 of Do It."
    assert say("Timer 25:00, 9:05, at 5 PM, ratio 2:1") == "Timer 25:00, 9:05, at 5 PM, ratio 2:1"  # ambiguous: untouched
    assert say("Due 2026-13-40") == "Due 2026-13-40" and say("23:05") == "11:05 PM" and say("13:00") == "1 PM"


def test_http_status_settings_and_lease_renewal(hub, kokoro):  # noqa: F811
    code, body, _ = request(hub, "/v1/voice/status")
    assert code == 200 and body["speech"]["kokoro"]["voice_label"] == "Kokoro — Heart (af_heart)"
    assert request(hub, "/v1/voice/settings", "POST", {"kokoro_voice": "../x"})[0] == 400
    code, body, _ = request(hub, "/v1/voice/settings", "POST", {"kokoro_voice": "bm_george"})
    assert code == 200 and body["label"] == "Kokoro — George (bm_george)"
    assert request(hub, "/v1/voice/speak", "POST", {"text": "hi", "owner": "tab1"}, auth=False)[0] == 401
    code, body, _ = request(hub, "/v1/inference/lease", "POST", {"label": "DO.IT", "wait": 1})
    lease = body["id"]
    assert code == 201 and request(hub, f"/v1/inference/lease/{lease}/renew", "POST", {})[0] == 200
    assert request(hub, f"/v1/inference/lease/{lease}", "DELETE")[0] == 200
    assert request(hub, f"/v1/inference/lease/{lease}/renew", "POST", {})[0] == 404


@REAL
def test_real_kokoro_af_heart_speaks_offline_and_stops_cleanly(monkeypatch):
    monkeypatch.setattr(voice_tts, "kokoro_engine", REAL_ENGINE)
    voice_tts.update_settings({"cache": False})
    started = time.monotonic()
    audio, mime, used = voice_tts.speak("Good morning. How can I help?", "tab1")
    cold = time.monotonic() - started
    assert (mime, used) == ("audio/wav", "kokoro")
    with wave.open(io.BytesIO(audio)) as wav:
        seconds = wav.getnframes() / wav.getframerate()
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (24000, 1, 2)
        frames = wav.readframes(wav.getnframes())
    assert 1.0 < seconds < 4.0 and max(frames) > 0  # about two seconds of non-silent speech
    st = voice_tts.status()["kokoro"]
    assert st["loaded"] and st["g2p"] == "misaki" and 100 < st["memory_mb"] < 2500
    started = time.monotonic()
    slow, _, _ = voice_tts.speak("Good morning. How can I help?", "tab1")
    warm = time.monotonic() - started
    voice_tts.update_settings({"rate": 1.5})
    fast, _, _ = voice_tts.speak("Good morning. How can I help?", "tab1")
    assert len(fast) < len(slow) * 0.85  # speed shortens the speech itself
    voice_tts.update_settings({"kokoro_voice": "am_michael", "rate": 1.0})
    assert voice_tts.speak("Good morning. How can I help?", "tab1")[0] != slow  # another voice is another sound
    pid = voice_tts._kokoro["proc"].pid
    voice_tts.shutdown()
    assert not Path(f"/proc/{pid}").exists() or Path(f"/proc/{pid}/status").read_text().count("Z (zombie)")
    print(f"\nreal Kokoro: cold {cold:.1f} s, warm {warm:.2f} s for {seconds:.1f} s of speech, {st['memory_mb']} MB")


@REAL
@pytest.mark.skipif(not shutil.which("unshare") or subprocess.run(["unshare", "-rn", "true"], capture_output=True).returncode != 0,
                    reason="Needs unprivileged network namespaces (unshare -rn) to prove no network is used")
def test_real_kokoro_synthesises_with_no_network_at_all():
    python, model, voices = REAL_ENGINE()
    done = subprocess.run(["unshare", "-rn", str(python), str(voice_tts.KOKORO_WORKER), str(model), str(voices), "4"],
                          input=json.dumps({"text": "Speaking with the network unplugged.", "voice": "af_heart", "speed": 1.0}).encode() + b"\n",
                          capture_output=True, timeout=180)
    ready, head, audio = done.stdout.split(b"\n", 2)
    assert json.loads(ready)["ready"] and json.loads(head)["ok"] and audio[:4] == b"RIFF" and len(audio) > 40000
