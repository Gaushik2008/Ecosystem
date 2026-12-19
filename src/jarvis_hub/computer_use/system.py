"""System inspection tools: resources, processes, local models and app health."""
from __future__ import annotations

import http.client
import os
import platform
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import urlsplit

from jarvis_hub.computer_use.contracts import (
    PreparedOperation, ToolContext, ToolDefinition, ToolError, build_prepared,
)
from jarvis_hub.http_client import LOOPBACK, build_opener, endpoint_host


def _read_text(path: str, limit: int = 200_000) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read(limit)
    except OSError:
        return ""


def _memory() -> Dict[str, Any]:
    info: Dict[str, int] = {}
    for line in _read_text("/proc/meminfo").splitlines():
        if ":" in line:
            key, rest = line.split(":", 1)
            parts = rest.strip().split()
            if parts and parts[0].isdigit():
                info[key] = int(parts[0]) * 1024
    total = info.get("MemTotal", 0)
    available = info.get("MemAvailable", info.get("MemFree", 0))
    return {
        "total_bytes": total,
        "available_bytes": available,
        "used_bytes": max(0, total - available),
        "swap_total_bytes": info.get("SwapTotal", 0),
        "swap_free_bytes": info.get("SwapFree", 0),
        "source": "/proc/meminfo" if info else "unavailable",
    }


def _cpu() -> Dict[str, Any]:
    try:
        load1, load5, load15 = os.getloadavg()
    except OSError:
        load1 = load5 = load15 = None
    model = platform.processor() or ""
    for line in _read_text("/proc/cpuinfo").splitlines():
        if line.lower().startswith("model name") and ":" in line:
            model = line.split(":", 1)[1].strip()
            break
    return {
        "count": os.cpu_count(),
        "load_average": {"1m": load1, "5m": load5, "15m": load15},
        "model": model[:200],
        "architecture": platform.machine(),
    }


def _battery() -> Dict[str, Any]:
    base = Path("/sys/class/power_supply")
    if not base.is_dir():
        return {"present": False, "detail": "No power-supply sysfs entries."}
    batteries = []
    try:
        entries = sorted(base.iterdir())
    except OSError:
        entries = []
    for entry in entries:
        if not (entry / "type").exists():
            continue
        if _read_text(str(entry / "type"), 64).strip() != "Battery":
            continue
        batteries.append({
            "name": entry.name,
            "status": _read_text(str(entry / "status"), 64).strip() or None,
            "capacity_percent": int(_read_text(str(entry / "capacity"), 16).strip() or "0") or None,
        })
    return {"present": bool(batteries), "batteries": batteries,
            "detail": None if batteries else "No battery devices reported."}


def _gpu() -> Dict[str, Any]:
    devices = []
    base = Path("/sys/bus/pci/devices")
    try:
        entries = sorted(base.iterdir())
    except OSError:
        entries = []
    for entry in entries:
        try:
            cls = (entry / "class").read_text().strip()
        except OSError:
            continue
        if cls.startswith("0x03"):
            vendor = _read_text(str(entry / "vendor"), 32).strip()
            device = _read_text(str(entry / "device"), 32).strip()
            driver = ""
            try:
                driver = os.path.basename(os.path.realpath(entry / "driver"))
            except OSError:
                pass
            devices.append({"pci_address": entry.name, "vendor_id": vendor,
                            "device_id": device, "driver": driver or None})
    nvidia = None
    if shutil.which("nvidia-smi"):
        try:
            proc = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,temperature.gpu",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=2, env={"PATH": os.environ.get("PATH", ""),
                                                                "LC_ALL": "C"},
            )
            if proc.returncode == 0 and proc.stdout.strip():
                nvidia = [line.strip()[:200] for line in proc.stdout.splitlines()[:8]]
        except (OSError, subprocess.TimeoutExpired):
            pass
    return {
        "detected": bool(devices or nvidia),
        "pci_devices": devices[:8],
        "nvidia_smi": nvidia,
        "detail": None if (devices or nvidia) else "No GPU query interface found.",
    }


def _disk(paths: List[str] | None) -> List[Dict[str, Any]]:
    targets = paths or ["/"]
    out = []
    for raw in targets[:16]:
        try:
            usage = shutil.disk_usage(raw)
        except OSError:
            out.append({"path": raw, "error": "unavailable"})
            continue
        out.append({"path": raw, "total_bytes": usage.total, "used_bytes": usage.used,
                    "free_bytes": usage.free,
                    "used_percent": round((usage.used / usage.total * 100), 1) if usage.total else None})
    return out


def _process_rows(limit: int = 20, names: List[str] | None = None) -> List[Dict[str, Any]]:
    wanted = {n.lower() for n in names} if names else None
    rows: List[Dict[str, Any]] = []
    proc_root = Path("/proc")
    if proc_root.is_dir():
        for entry in proc_root.iterdir():
            if not entry.name.isdigit():
                continue
            comm = _read_text(str(entry / "comm"), 128).strip()
            if not comm:
                continue
            if wanted is not None and comm.lower() not in wanted:
                continue
            status = {}
            for line in _read_text(str(entry / "status"), 8192).splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    status[k] = v.strip()
            rss = status.get("VmRSS", "0 kB").split()
            rss_kb = int(rss[0]) if rss and rss[0].isdigit() else 0
            rows.append({
                "pid": int(entry.name), "name": comm,
                "state": status.get("State", "")[:32], "ppid": int(status.get("PPid", "0") or 0),
                "rss_kb": rss_kb, "uid": status.get("Uid", "").split()[0] if status.get("Uid") else None,
                "cmdline": comm,
            })
        rows.sort(key=lambda r: r["rss_kb"], reverse=True)
        return rows[:limit]
    # Non-/proc fallback.
    try:
        import psutil  # type: ignore
        for proc in psutil.process_iter(["pid", "name", "status", "ppid", "memory_info"]):
            info = proc.info
            name = info.get("name") or ""
            if wanted is not None and name.lower() not in wanted:
                continue
            mem = info.get("memory_info")
            rows.append({"pid": info["pid"], "name": name[:64], "state": str(info.get("status") or ""),
                         "ppid": info.get("ppid"), "rss_kb": int(mem.rss / 1024) if mem else 0,
                         "uid": None, "cmdline": name[:64]})
        rows.sort(key=lambda r: r["rss_kb"], reverse=True)
        return rows[:limit]
    except Exception:
        return []


def _prepare_info(args: Dict[str, Any]) -> PreparedOperation:
    paths = args.get("paths")
    if paths is not None:
        if not isinstance(paths, list) or len(paths) > 16 or any(
                not isinstance(p, str) or not p.startswith("/") or len(p) > 4096 for p in paths):
            raise ToolError("invalid_arguments", "paths must be a list of up to 16 absolute paths.")
    normalized = {"paths": paths or ["/"]}
    scope = {"paths": normalized["paths"]}
    return build_prepared("system.info", normalized, scope,
                          f"Inspect CPU, GPU, memory, disk ({', '.join(normalized['paths'])}) and battery",
                          "system.read", "low", False)


def _exec_info(op: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
    return {"cpu": _cpu(), "memory": _memory(), "disk": _disk(op.arguments["paths"]),
            "battery": _battery(), "gpu": _gpu(), "platform": platform.system(),
            "collected_at": round(time.time(), 3)}


def _prepare_processes(args: Dict[str, Any]) -> PreparedOperation:
    limit = args.get("limit", 20)
    name = args.get("name")
    if name is not None and (not isinstance(name, str) or not name.strip() or len(name) > 128):
        raise ToolError("invalid_arguments", "name must be a non-empty process name.")
    normalized = {"limit": limit, "name": name}
    scope = {"limit": limit, "filter": name}
    return build_prepared("system.processes", normalized, scope,
                          f"List up to {limit} running processes" + (f" named {name}" if name else ""),
                          "system.read", "low", False)


def _exec_processes(op: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
    rows = _process_rows(op.arguments["limit"], [op.arguments["name"]] if op.arguments["name"] else None)
    return {"processes": rows, "count": len(rows), "command_lines_exposed": False,
            "note": "Only process names are returned; full command lines may contain secrets."}


def _prepare_models(args: Dict[str, Any]) -> PreparedOperation:
    return build_prepared("system.models", {}, {}, "Check local model and provider availability",
                          "system.read", "low", False)


def _exec_models(op: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
    from jarvis_hub import dashboard_chat, ecosystem
    ollama: Dict[str, Any] = {"available": False, "models": [], "selected": None,
                               "inference_verified": False}
    try:
        info = dashboard_chat.model_info()
        ollama = {"available": True, "engine": info.get("engine"), "models": info.get("models", []),
                  "selected": info.get("selected"), "default_model": info.get("default_model"),
                  "inference_verified": False}
    except Exception as exc:
        ollama["detail"] = str(exc)[:200] or "Local Ollama discovery unavailable."
    providers = []
    try:
        for row in ecosystem.agent_status():
            providers.append({"id": row.get("id"), "status": row.get("status"),
                              "selected": bool(row.get("selected")),
                              "capabilities": row.get("capabilities", [])})
    except Exception:
        pass
    return {"local_models": ollama, "providers": providers,
            "note": "Model availability is discovery only; inference is not verified."}


def _prepare_health(args: Dict[str, Any]) -> PreparedOperation:
    processes = args.get("processes", [])
    urls = args.get("urls", [])
    if not isinstance(processes, list) or len(processes) > 20 or any(
            not isinstance(n, str) or not n.strip() or len(n) > 128 for n in processes):
        raise ToolError("invalid_arguments", "processes must be a list of up to 20 names.")
    norm_urls = []
    if not isinstance(urls, list) or len(urls) > 8:
        raise ToolError("invalid_arguments", "urls must be a list of up to 8 loopback health URLs.")
    for raw in urls:
        if not isinstance(raw, str) or len(raw) > 2048:
            raise ToolError("invalid_arguments", "Each URL must be a string.")
        parsed = urlsplit(raw)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
            raise ToolError("invalid_arguments", "Health URLs must be plain http(s) URLs without credentials.")
        if endpoint_host(raw) not in LOOPBACK:
            raise ToolError("permission_denied", "Application health checks are limited to loopback URLs.",
                            status=403)
        norm_urls.append(raw)
    normalized = {"processes": [n.strip() for n in processes], "urls": norm_urls}
    scope = {"processes": normalized["processes"], "urls": norm_urls}
    summary = "Check application health"
    if normalized["processes"]:
        summary += " for processes: " + ", ".join(normalized["processes"][:8])
    if norm_urls:
        summary += " and " + str(len(norm_urls)) + " local health endpoint(s)"
    return build_prepared("system.app_health", normalized, scope, summary, "system.read", "low", False)


def _exec_health(op: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
    result: Dict[str, Any] = {"processes": [], "endpoints": []}
    for name in op.arguments["processes"]:
        rows = _process_rows(1000, [name])
        result["processes"].append({"name": name, "running": bool(rows), "instances": len(rows),
                                    "pids": [r["pid"] for r in rows[:8]]})
    for url in op.arguments["urls"]:
        parsed = urlsplit(url)
        target = parsed.path or "/"
        if parsed.query:
            target += "?" + parsed.query
        started = time.monotonic()
        try:
            conn_cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
            conn = conn_cls(parsed.hostname, parsed.port, timeout=2.0)
            try:
                conn.request("GET", target, headers={"Accept": "application/json, text/plain"})
                resp = conn.getresponse()
                resp.read(65536)
                status = resp.status
            finally:
                conn.close()
            result["endpoints"].append({"url": url, "reachable": True, "http_status": status,
                                        "healthy": 200 <= status < 300,
                                        "latency_ms": int((time.monotonic() - started) * 1000)})
        except (OSError, http.client.HTTPException, socket.timeout) as exc:
            result["endpoints"].append({"url": url, "reachable": False, "http_status": None,
                                        "healthy": False, "detail": type(exc).__name__,
                                        "latency_ms": int((time.monotonic() - started) * 1000)})
    return result


_INFO_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {"paths": {"type": "array", "maxItems": 16,
                             "items": {"type": "string", "minLength": 1, "maxLength": 4096}}},
}
_PROC_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 100},
                   "name": {"type": "string", "minLength": 1, "maxLength": 128}},
}
_EMPTY = {"type": "object", "additionalProperties": False, "properties": {}}
_HEALTH_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "processes": {"type": "array", "maxItems": 20,
                      "items": {"type": "string", "minLength": 1, "maxLength": 128}},
        "urls": {"type": "array", "maxItems": 8,
                 "items": {"type": "string", "minLength": 1, "maxLength": 2048}},
    },
}


def build_tools() -> List[ToolDefinition]:
    return [
        ToolDefinition("system.info", "system",
                       "Inspect CPU, GPU, memory, disk, battery and platform information.",
                       _INFO_SCHEMA, "system.read", "low", False, _prepare_info, _exec_info),
        ToolDefinition("system.processes", "system",
                       "List running processes with bounded, non-sensitive metadata.",
                       _PROC_SCHEMA, "system.read", "low", False, _prepare_processes, _exec_processes),
        ToolDefinition("system.models", "system",
                       "Report local Ollama model and assistant provider availability (discovery only).",
                       _EMPTY, "system.read", "low", False, _prepare_models, _exec_models),
        ToolDefinition("system.app_health", "system",
                       "Monitor processes and loopback HTTP health endpoints.",
                       _HEALTH_SCHEMA, "system.read", "low", False, _prepare_health, _exec_health),
    ]
