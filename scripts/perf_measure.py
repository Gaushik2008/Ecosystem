"""Measure daily-use resource figures on this machine (Linux /proc). Prints JSON.

python scripts/perf_measure.py [--idle-seconds 30]
Uses a throwaway JARVIS_HUB_HOME. Memory and speech figures need the local
embedding model and whisper.cpp build; they are reported as null when absent."""
import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TICK = os.sysconf("SC_CLK_TCK")


def cpu_seconds(pid):
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / TICK


def rss_mb(pid):
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith("VmRSS:"):
            return round(int(line.split()[1]) / 1024, 1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--idle-seconds", type=float, default=30)
    args = parser.parse_args()
    home = tempfile.mkdtemp(prefix="eco-perf-")
    os.chmod(home, 0o700)
    env = {**os.environ, "JARVIS_HUB_HOME": home, "PYTHONPATH": str(ROOT / "src")}
    report = {"machine": {"cpus": os.cpu_count(), "python": sys.version.split()[0]}}

    runs = []
    for _ in range(5):
        start = time.perf_counter()
        subprocess.run([sys.executable, "-m", "jarvis_hub", "--version"], env=env, capture_output=True, check=True)
        runs.append(time.perf_counter() - start)
    report["cli_startup_ms"] = round(statistics.median(runs) * 1000)

    start = time.perf_counter()
    proc = subprocess.Popen([sys.executable, "-m", "jarvis_hub", "dashboard", "--port", "0"], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    discovery = Path(home) / "dashboard.json"
    while not discovery.exists():
        time.sleep(0.01)
    info = json.loads(discovery.read_text())
    base, token = f"http://127.0.0.1:{info['port']}", info["token"]

    def get(path):
        req = urllib.request.Request(base + path, headers={"Authorization": "Bearer " + token})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    get("/v1/hq")
    report["dashboard_ready_ms"] = round((time.perf_counter() - start) * 1000)
    time.sleep(2)
    c0, t0 = cpu_seconds(proc.pid), time.perf_counter()
    time.sleep(args.idle_seconds)
    report["dashboard_idle_cpu_percent"] = round(100 * (cpu_seconds(proc.pid) - c0) / (time.perf_counter() - t0), 2)
    report["dashboard_idle_rss_mb"] = rss_mb(proc.pid)
    lat = []
    for _ in range(20):
        s = time.perf_counter()
        get("/v1/hq")
        lat.append(time.perf_counter() - s)
    report["api_hq_read_ms_median"] = round(statistics.median(lat) * 1000, 1)
    proc.terminate()
    proc.wait(10)

    os.environ["JARVIS_HUB_HOME"] = home
    sys.path.insert(0, str(ROOT / "src"))
    from jarvis_hub import memory, memory_semantic, voice_local
    for i in range(50):
        memory.save_memory(f"Benchmark fact number {i} about project item {i * 7}.", dedup=False)
    try:
        s = time.perf_counter()
        memory_semantic.search("warm up the cache", min_score=0)  # embeds all memories once
        report["memory_hybrid_first_search_ms_50_memories"] = round((time.perf_counter() - s) * 1000)
        times = []
        for q in ("which project item is seven", "fact twelve", "what about item 49"):
            s = time.perf_counter()
            found = memory_semantic.search(q, min_score=0)
            times.append(time.perf_counter() - s)
        report["memory_hybrid_search_ms_median_50_memories"] = round(statistics.median(times) * 1000) if found["semantic"] else None
    except Exception:  # noqa: BLE001
        report["memory_hybrid_search_ms_median_50_memories"] = None
    s = time.perf_counter()
    memory.retrieve_memories("project item", limit=10)
    report["memory_keyword_search_ms"] = round((time.perf_counter() - s) * 1000, 1)
    jfk = ROOT / "tests" / "data" / "audio" / "jfk.wav"
    if voice_local.engine():
        s = time.perf_counter()
        voice_local.transcribe(jfk.read_bytes())
        report["speech_recognition_ms_for_11s_clip"] = round((time.perf_counter() - s) * 1000)
    else:
        report["speech_recognition_ms_for_11s_clip"] = None
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
