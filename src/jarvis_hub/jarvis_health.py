"""Read-only local diagnostics; no network, shell, or external dependencies."""
import argparse
import json
import os
import shutil
import time
from pathlib import Path

def _memory():
    try:
        values = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, value = line.split(":", 1)
            if key in ("MemTotal", "MemAvailable"):
                values[key] = int(value.split()[0]) * 1024
        total, available = values["MemTotal"], values["MemAvailable"]
        if not 0 <= available <= total or total <= 0:
            return None
        return {"total_bytes": total, "available_bytes": available,
                "used_percent": round(100 * (total - available) / total, 1)}
    except (OSError, ValueError, KeyError, IndexError):
        return None

def snapshot(path=None):
    """Return actual observations; unavailable metrics are null."""
    disk = shutil.disk_usage(path or Path.home())
    try:
        load = list(os.getloadavg())
    except (AttributeError, OSError):
        load = None
    return {"timestamp": time.time(), "cpu_count": os.cpu_count(),
            "load_average": load, "memory": _memory(),
            "disk": {"total_bytes": disk.total, "free_bytes": disk.free,
                     "used_percent": round(100 * disk.used / disk.total, 1) if disk.total else None}}

def pressure(report=None, min_free_mb=1024, max_load_per_cpu=2.0):
    """Why new agent work should wait, or None. Unavailable metrics never block."""
    report = report or snapshot()
    memory, load, cpus = report.get("memory"), report.get("load_average"), report.get("cpu_count")
    if memory and memory["available_bytes"] < min_free_mb * 2**20:
        return f"Waiting for memory: less than {min_free_mb} MB is free."
    if load and cpus and load[0] > max_load_per_cpu * cpus:
        return "Waiting for the processor: the system is overloaded."
    return None

def alerts(report, threshold=90):
    if not 0 < threshold <= 100:
        raise ValueError("threshold must be in (0, 100]")
    result = []
    for key in ("memory", "disk"):
        metric = report.get(key)
        if metric and metric.get("used_percent") is not None and metric["used_percent"] >= threshold:
            result.append({"metric": key, "used_percent": metric["used_percent"], "threshold": threshold})
    return result

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--threshold", type=float, default=90)
    args = parser.parse_args()
    if not 0 < args.threshold <= 100:
        parser.error("threshold must be in (0, 100]")
    report = snapshot()
    report["alerts"] = alerts(report, args.threshold)
    print(json.dumps(report, indent=2))

if __name__ == "__main__":
    main()
