"""Measure the advanced voice path: streaming first audio, local ASR, adaptive endpointing.

Uses a throwaway state directory, so your settings, cache and memories are untouched.
Run on an otherwise idle computer. Prints one JSON object; no spoken text is stored in it.
"""
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

REPLY = ("Here is where things stand. The dashboard is running and all the tests pass. "
         "Two projects moved to building today, and one internship application is still waiting for a reply.")
FIRST = "Here is where things stand."
REST = ("The dashboard is running and all the tests pass. Two projects moved to building today, "
        "and one internship application is still waiting for a reply.")
RUNS = 5


def run_endpoint(noisy: bool, silence_ms=700, max_silence_ms=1500):
    from jarvis_hub.voice_local import EndpointDetector
    det = EndpointDetector(silence_ms=silence_ms, max_silence_ms=max_silence_ms,
                           min_silence_ms=min(450, silence_ms), short_utterance_ms=0, short_extra_ms=0)
    floor = 0.02 if noisy else 0.003
    chunks = [(floor, 2400), (0.12, 500), (floor, int(max_silence_ms * 2) + 1500)]
    now, speech_end = 0, 0
    for rms, ms in chunks:
        for _ in range(max(1, round(ms / 40))):
            verdict = det.push(rms, now)
            now += 40
            if rms > 0.08:
                speech_end = now
            if verdict != "continue":
                return {"verdict": verdict, "wait_after_speech_ms": now - speech_end,
                        "noise_floor_measured": round(det.noise_floor, 4)}
    return {"verdict": "continue", "wait_after_speech_ms": now - speech_end,
            "noise_floor_measured": round(det.noise_floor, 4)}


def main() -> int:
    with tempfile.TemporaryDirectory() as home:
        os.chmod(home, 0o700)
        os.environ["JARVIS_HUB_HOME"] = home
        from jarvis_hub import voice_local, voice_tts
        out = {"load_average_at_start": round(os.getloadavg()[0], 2), "runs": RUNS}
        out["endpointing"] = {
            "quiet_room": run_endpoint(False),
            "noisy_room": run_endpoint(True),
            "configured_base_silence_ms": 700,
            "configured_max_silence_ms": 1500,
        }
        installed = voice_tts.kokoro_engine() is not None
        if installed:
            voice_tts.update_settings({"voice": "kokoro", "fallback": "none", "cache": False})
            voice_tts.speak("Ready.", "bench")  # load the model once
            full_times, first_times, rest_times = [], [], []
            first_audio = b""
            for _ in range(RUNS):
                started = time.perf_counter()
                audio = voice_tts.speak(REPLY, "bench")[0]
                full_times.append((time.perf_counter() - started) * 1000)
                started = time.perf_counter()
                first_audio = voice_tts.speak(FIRST, "bench")[0]
                first_times.append((time.perf_counter() - started) * 1000)
                started = time.perf_counter()
                voice_tts.speak(REST, "bench")
                rest_times.append((time.perf_counter() - started) * 1000)
            full_med = statistics.median(full_times)
            first_med = statistics.median(first_times)
            out["streaming_tts"] = {
                "reply_chars": len(REPLY), "runs": RUNS, "voice": "kokoro:af_heart",
                "full_utterance_median_ms": round(full_med, 1),
                "first_sentence_median_ms": round(first_med, 1),
                "remaining_sentences_median_ms": round(statistics.median(rest_times), 1),
                "first_audio_speedup_x": round(full_med / first_med, 2) if first_med else None,
                "first_audio_saved_ms": round(full_med - first_med, 1),
            }
            out["memory_mb"] = voice_tts.status().get("kokoro", {}).get("memory_mb")
            if voice_local.engine() is not None:
                asr_times, clip_seconds = [], None
                for _ in range(3):
                    started = time.perf_counter()
                    result = voice_local.transcribe(first_audio)
                    asr_times.append((time.perf_counter() - started) * 1000)
                    clip_seconds = result["seconds"]
                out["local_asr"] = {
                    "engine": "whisper.cpp", "model": "ggml-base.en.bin", "runs": 3,
                    "clip_seconds": clip_seconds, "median_ms": round(statistics.median(asr_times), 1),
                    "real_time_factor": round(statistics.median(asr_times) / 1000 / clip_seconds, 2) if clip_seconds else None,
                    "recognised_nonempty": bool(result.get("text")),
                }
            voice_tts.shutdown()
        else:
            out["streaming_tts"] = "Kokoro not installed"
        print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
