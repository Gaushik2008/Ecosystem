"""Measure the local voices on this computer, through the same code JARVIS speaks with.

    python3 scripts/bench_voice.py            # Kokoro and Piper, 5 runs each

Uses a temporary data folder (your settings and cache are untouched). Prints one JSON object. Run it on an
otherwise idle computer for comparable numbers; the load average at the start is recorded with the results."""
import json
import os
import statistics
import sys
import tempfile
import threading
import time
import urllib.request
import wave
import io
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
TEXTS = {"short": "Good morning. How can I help?",
         "medium": "You have three deadlines this week, and the first one is the hackathon submission on Friday at 5 PM.",
         "long": "Here is where things stand. The dashboard is running and all the tests pass. Two projects moved to building "
                 "today, and one internship application is still waiting for a reply. I'd suggest finishing the revision first."}
RUNS = 5


def seconds(audio: bytes) -> float:
    with wave.open(io.BytesIO(audio)) as wav:
        return wav.getnframes() / wav.getframerate()


def cpu_of(pid: int) -> float:
    try:
        parts = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return (int(parts[11]) + int(parts[12])) / os.sysconf("SC_CLK_TCK")
    except (OSError, IndexError, ValueError):
        return 0.0


def main() -> int:
    with tempfile.TemporaryDirectory() as home:
        os.chmod(home, 0o700)
        os.environ["JARVIS_HUB_HOME"] = home
        from jarvis_hub import dashboard, voice_tts
        out = {"load_average_at_start": os.getloadavg()[0], "runs": RUNS, "kokoro_threads": os.environ.get("JARVIS_HUB_KOKORO_THREADS", "4")}
        for voice in ("kokoro", "local"):
            if not voice_tts._usable(voice, voice_tts.settings()):
                out[voice] = "not installed"
                continue
            voice_tts.update_settings({"voice": voice, "fallback": "none", "cache": False})
            res = {}
            started = time.perf_counter()
            voice_tts.speak("Ready.", "bench")
            res["first_request_including_model_load_s"] = round(time.perf_counter() - started, 2)
            pid = voice_tts._kokoro["proc"].pid if voice == "kokoro" else None
            for name, text in TEXTS.items():
                times, cpu0, audio = [], cpu_of(pid) if pid else 0, b""
                for _ in range(RUNS):
                    started = time.perf_counter()
                    audio = voice_tts.speak(text, "bench")[0]
                    times.append(time.perf_counter() - started)
                length = seconds(audio)
                res[name] = {"chars": len(text), "audio_s": round(length, 2), "median_s": round(statistics.median(times), 2),
                             "worst_s": round(max(times), 2), "real_time_factor": round(statistics.median(times) / length, 2)}
                if pid:
                    res[name]["cpu_seconds_per_audio_second"] = round((cpu_of(pid) - cpu0) / (RUNS * length), 2)
            if voice == "kokoro":
                res["memory_loaded_mb"] = voice_tts.status()["kokoro"]["memory_mb"]
                # cached phrase, and the dashboard's own answers while speech is being generated
                voice_tts.update_settings({"cache": True})
                voice_tts.speak("Welcome back.", "bench")
                times = []
                for _ in range(20):
                    started = time.perf_counter()
                    voice_tts.speak("Welcome back.", "bench")
                    times.append((time.perf_counter() - started) * 1000)
                res["cached_phrase_ms"] = {"median": round(statistics.median(times), 1), "worst": round(max(times), 1)}
                voice_tts.update_settings({"cache": False})
                with dashboard.DashboardServer(0) as server:
                    threading.Thread(target=server.serve_forever, daemon=True).start()

                    def ask():
                        req = urllib.request.Request(server.origin + "/v1/hq", headers={"Authorization": "Bearer " + server.token})
                        started = time.perf_counter()
                        urllib.request.urlopen(req, timeout=10).read()  # noqa: S310 - loopback
                        return (time.perf_counter() - started) * 1000
                    quiet = [ask() for _ in range(20)]
                    busy, talking = [], threading.Thread(target=lambda: [voice_tts.speak(TEXTS["long"], "bench") for _ in range(2)])
                    talking.start()
                    while talking.is_alive():
                        busy.append(ask())
                        time.sleep(0.05)
                    server.shutdown()
                res["dashboard_request_ms"] = {"idle_median": round(statistics.median(quiet), 1), "while_speaking_median": round(statistics.median(busy), 1),
                                               "while_speaking_worst": round(max(busy), 1)}
                voice_tts.speak("Ready.", "bench")  # the dashboard stopped the worker when it closed: start it again
                started = time.perf_counter()
                voice_tts.shutdown()
                res["stop_worker_ms"] = round((time.perf_counter() - started) * 1000)
            out[voice] = res
        print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
