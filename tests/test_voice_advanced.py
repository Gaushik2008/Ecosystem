"""Advanced voice lifecycle, adaptive endpointing, cancellation and latency metrics."""
import os
import time

import pytest

from jarvis_hub import db, jarvis_voice, voice_local, voice_tts
from jarvis_hub.jarvis_voice import State, VoiceSession


def test_extended_states_and_barge_in_transitions():
    voice = VoiceSession()
    token = voice.wake()
    assert voice.speech_started(token)
    assert voice.state == State.USER_SPEAKING
    assert voice.speech_ended(token)
    assert voice.state == State.LISTENING
    assert voice.speech_started(token)
    assert voice.transcript(token, "turn it down")  # canonical processing state stays THINKING
    assert voice.state == State.THINKING
    assert voice.processing(token)
    assert voice.state == State.PROCESSING
    assert voice.wait(token)
    assert voice.state == State.WAITING
    assert voice.resume(token)
    assert voice.state == State.PROCESSING
    assert voice.speak(token)
    assert voice.state == State.SPEAKING
    assert voice.interrupt(token)
    assert voice.state == State.INTERRUPTED
    assert not voice.speak(token) and not voice.transcript(token, "late")
    assert voice.finish(token)
    assert voice.state == State.IDLE


def test_do_not_disturb_blocks_wake_until_cleared():
    voice = VoiceSession()
    old = voice.wake()
    assert voice.set_do_not_disturb(True)
    assert voice.state == State.DO_NOT_DISTURB
    assert voice.wake() is None
    assert not voice.transcript(old, "late")
    assert voice.set_do_not_disturb(False)
    assert voice.state == State.IDLE
    token = voice.wake()
    assert token is not None and token != old


def test_error_recovery_can_only_resume_from_error_state():
    voice = VoiceSession()
    assert not voice.recover()
    token = voice.wake()
    voice.transcript(token, "hello")
    assert voice.error(token, "provider unavailable")
    assert voice.state == State.ERROR_RECOVERY
    assert voice.error_detail == "provider unavailable"
    assert voice.recover()
    assert voice.state == State.IDLE and voice.error_detail is None
    assert voice.wake() is not None


def _endpoint_run(floor_rms, pre_ms=2400, silence_ms=700, max_silence_ms=1200):
    ep = voice_local.EndpointDetector(silence_ms=silence_ms, min_silence_ms=450, max_silence_ms=max_silence_ms,
                                      short_utterance_ms=0, short_extra_ms=0)
    t, speech_end, verdict = 0.0, 0.0, "continue"
    for rms, ms in ((floor_rms, pre_ms), (0.12, 500), (floor_rms, 6000)):
        for _ in range(max(1, round(ms / 40))):
            verdict = ep.push(rms, t)
            t += 40
            if rms > 0.08:
                speech_end = t
            if verdict != "continue":
                return verdict, t - speech_end
    return verdict, t - speech_end


def test_adaptive_endpoint_extends_wait_on_noisy_input_and_clips_long_silence():
    verdict, quiet = _endpoint_run(0.003)
    assert verdict == "end" and 500 <= quiet <= 1400
    verdict, noisy = _endpoint_run(0.02)
    assert verdict == "end"
    assert quiet + 200 <= noisy <= 2400, f"quiet={quiet} noisy={noisy}"
    assert voice_local.EndpointDetector().push(0.02, 0) == "continue"  # steady noise is not speech
    verdict, _ = _endpoint_run(0.02, pre_ms=12000, silence_ms=900)
    assert verdict == "no-speech"
    assert voice_local.status()["endpoint"]["silence_ms"] >= 1


def test_endpoint_detects_speech_starting_on_the_first_frame():
    ep = voice_local.EndpointDetector(silence_ms=500, min_silence_ms=400, max_silence_ms=900,
                                      short_utterance_ms=0, short_extra_ms=0)
    t = 0.0
    for _ in range(8):
        assert ep.push(0.12, t) == "continue"
        t += 40
    assert ep.heard and ep.noise_floor <= 0.03
    for _ in range(40):
        verdict = ep.push(0.003, t)
        t += 40
        if verdict != "continue":
            assert verdict == "end"
            break
    else:
        pytest.fail("speech starting immediately never reached an endpoint")


def _reset_metrics(monkeypatch):
    monkeypatch.setattr(voice_tts, "_state", {"owner": None, "error": None, "verified": {}, "seen": {}, "said": {}, "plan": None})


def test_synthesis_metrics_measure_latency_without_text_or_owner(monkeypatch, tmp_path):
    _reset_metrics(monkeypatch)
    monkeypatch.setattr(voice_tts, "local_engine", lambda: (voice_tts.Path("/py"), voice_tts.Path("/voice.onnx")))
    monkeypatch.setattr(voice_tts, "kokoro_engine", lambda: None)
    monkeypatch.setattr(voice_tts, "_piper", lambda text, rate: time.sleep(0.02) or b"RIFF" + b"\0" * 64)
    voice_tts.update_settings({"voice": "local", "fallback": "none", "cache": False})
    voice_tts.speak("Private sentence with 555-0100.", "owner1")
    snap = voice_tts.metrics()
    assert snap["requests"] == 1 and snap["completed"] == 1 and snap["failed"] == 0
    assert snap["providers"] == {"local": 1}
    assert snap["latency_ms"]["count"] == 1 and snap["latency_ms"]["last"] >= 10
    assert "555-0100" not in str(snap) and "owner1" not in str(snap)
    assert voice_tts.status()["metrics"]["requests"] == 1
    voice_tts.reset_metrics()
    assert voice_tts.metrics()["requests"] == 0


def test_stop_cancels_in_flight_synthesis_for_barge_in(monkeypatch):
    _reset_metrics(monkeypatch)
    monkeypatch.setattr(voice_tts, "local_engine", lambda: (voice_tts.Path("/py"), voice_tts.Path("/voice.onnx")))
    monkeypatch.setattr(voice_tts, "kokoro_engine", lambda: None)
    voice_tts.update_settings({"voice": "local", "fallback": "none", "cache": False})

    def slow(text, rate):
        # Another client presses Stop while this utterance is being synthesised.
        voice_tts.stop("desktop")
        return b"RIFF" + b"\0" * 64

    monkeypatch.setattr(voice_tts, "_piper", slow)
    with pytest.raises(voice_tts.SpeechError) as exc:
        voice_tts.speak("Long answer that should never play.", "tab1")
    assert exc.value.status == 499
    snap = voice_tts.metrics()
    assert snap["cancelled"] == 1 and snap["completed"] == 0
    events = []
    with db.connect() as conn:
        events = [r["state"] for r in conn.execute("SELECT state FROM runtime_events WHERE category='voice.cancelled'")]
    assert events == ["cancelled"]
