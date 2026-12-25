"""Local AI operations for the offline Ollama path.

Reads hardware limits, checks the local Ollama daemon, recommends a model from
the installed list, warms a model into memory and unloads it when idle. All
network access stays on the loopback Ollama endpoint.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

from jarvis_hub import dashboard_chat
from jarvis_hub.http_client import build_opener

MAX_CONTEXT = 65536
MIN_CONTEXT = 512
DEFAULT_CONTEXT = 8192
KEEP_ALIVE_WARM = "10m"
KEEP_ALIVE_UNLOAD = "0"
READ_TIMEOUT = 15
PREFERRED_MODELS = ("qwen3.5:4b", "qwen3:4b", "llama3.1:8b", "llama3:8b", "phi3:mini",
                    "deepseek-r1:7b", "mistral:7b")


class LocalAIError(ValueError):
    """Actionable local model error. Never contains secrets or remote URLs."""


def _read_text(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def hardware() -> dict:
    """Best-effort hardware summary using Linux procfs and optional nvidia-smi."""
    cpus = 0
    model_name = ""
    info = _read_text("/proc/cpuinfo")
    for line in info.splitlines():
        key, _, value = line.partition(":")
        if key.strip() == "processor":
            cpus += 1
        elif key.strip() == "model name" and not model_name:
            model_name = value.strip()
    mem_kb = 0
    meminfo = _read_text("/proc/meminfo")
    for line in meminfo.splitlines():
        if line.startswith("MemTotal:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                mem_kb = int(parts[1])
            break
    gpu = None
    try:
        smi = shutil.which("nvidia-smi")
        if smi:
            completed = subprocess.run(
                [smi, "--query-gpu=name,memory.total", "--format=csv,noheader"],
                capture_output=True, text=True, timeout=3, check=False)
            rows = [row.strip() for row in completed.stdout.splitlines() if row.strip()]
            if completed.returncode == 0 and rows:
                gpu = rows[0]
    except (OSError, subprocess.SubprocessError):
        gpu = None
    disk_free_mb = 0
    try:
        disk_free_mb = int(shutil.disk_usage(str(Path.home())).free / (1024 * 1024))
    except OSError:
        disk_free_mb = 0
    return {"cpu_cores": cpus, "cpu_model": model_name or "unknown",
            "memory_mb": int(mem_kb / 1024), "gpu": gpu, "disk_free_mb": disk_free_mb}


def context_size(env=None) -> int:
    source = os.environ if env is None else env
    raw = source.get("JARVIS_HUB_LOCAL_CONTEXT", "").strip()
    if not raw:
        return DEFAULT_CONTEXT
    if not raw.isdigit() or not MIN_CONTEXT <= int(raw) <= MAX_CONTEXT:
        raise LocalAIError(
            f"JARVIS_HUB_LOCAL_CONTEXT must be an integer from {MIN_CONTEXT} to {MAX_CONTEXT}.")
    return int(raw)


def _endpoint() -> str:
    try:
        endpoint, _ = dashboard_chat.local_ollama()
    except ValueError:
        raise LocalAIError(
            "Local AI needs the configured loopback Ollama endpoint. "
            "Set [engine.ollama] host to http://127.0.0.1:11434.") from None
    return endpoint


def _get(endpoint: str, path: str):
    req = urllib.request.Request(endpoint + path, method="GET",
                                 headers={"Accept": "application/json"})
    with build_opener(endpoint).open(req, timeout=READ_TIMEOUT) as response:
        raw = response.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise LocalAIError("Local Ollama response exceeded the size limit.")
    return json.loads(raw)


def _post(endpoint: str, path: str, payload: dict):
    req = urllib.request.Request(endpoint + path, method="POST",
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Accept": "application/json"})
    with build_opener(endpoint).open(req, timeout=READ_TIMEOUT) as response:
        raw = response.read(64 * 1024 + 1)
    if len(raw) > 64 * 1024:
        raise LocalAIError("Local Ollama response exceeded the size limit.")
    return json.loads(raw)


def _models(endpoint: str) -> list[str]:
    try:
        data = _get(endpoint, "/api/tags")
    except (OSError, ValueError):
        raise LocalAIError("Ollama is not reachable. Start it with: ollama serve") from None
    items = data.get("models") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise LocalAIError("Ollama returned an unexpected model list.")
    names = []
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            names.append(item["name"])
    return names


def _loaded(endpoint: str) -> list[str]:
    try:
        data = _get(endpoint, "/api/ps")
    except (OSError, ValueError):
        return []
    items = data.get("models") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    return [item["name"] for item in items
            if isinstance(item, dict) and isinstance(item.get("name"), str)]


def _recommend(installed: list[str], hw: dict) -> dict:
    """Pick a local chat model. Prefer installed models over downloads."""
    memory = hw.get("memory_mb", 0)
    if memory and memory < 6000:
        target = "phi3:mini"
    elif hw.get("gpu") or memory >= 14000:
        target = "qwen3.5:4b"
    else:
        target = "qwen3.5:4b"
    usable = [name for name in installed if not dashboard_chat._cloud_model(name)]
    if usable:
        chosen = next((name for name in PREFERRED_MODELS if name in usable), usable[0])
        return {"model": chosen, "installed": True, "target": target,
                "reason": "Installed local model selected."}
    return {"model": target, "installed": False, "target": target,
            "reason": f"No local model installed. Install with: ollama pull {target}"}


def status() -> dict:
    """Local-only snapshot: hardware, daemon state, models and recommendations."""
    hw = hardware()
    try:
        context = context_size()
    except LocalAIError:
        context = DEFAULT_CONTEXT
    report = {"version": 1, "provider": "ollama", "endpoint": None, "available": False,
              "offline_ready": False, "hardware": hw, "context": context,
              "installed": [], "loaded": [], "recommendation": None,
              "message": ""}
    try:
        endpoint = _endpoint()
    except LocalAIError as exc:
        report["message"] = str(exc)
        return report
    report["endpoint"] = endpoint
    try:
        installed = _models(endpoint)
    except LocalAIError as exc:
        report["message"] = str(exc)
        return report
    loaded = _loaded(endpoint)
    usable = [name for name in installed if not dashboard_chat._cloud_model(name)]
    rec = _recommend(installed, hw)
    report.update(available=True, installed=usable,
                  cloud_only= [n for n in installed if dashboard_chat._cloud_model(n)],
                  loaded=loaded, recommendation=rec,
                  offline_ready=bool(usable and rec["model"] in usable))
    report["message"] = ("Local AI is ready." if report["offline_ready"]
                         else rec["reason"])
    return report


def warmup(model: str | None = None) -> dict:
    """Load a model into memory so the first chat answer is quicker."""
    endpoint = _endpoint()
    installed = _models(endpoint)
    chosen = model or _recommend(installed, hardware())["model"]
    if not isinstance(chosen, str) or dashboard_chat._cloud_model(chosen):
        raise LocalAIError("Warm-up accepts installed local model names only.")
    if chosen not in installed:
        raise LocalAIError(f"Model is not installed: {chosen}. Run: ollama pull {chosen}")
    try:
        out = _post(endpoint, "/api/generate",
                    {"model": chosen, "prompt": "", "keep_alive": KEEP_ALIVE_WARM,
                     "options": {"num_ctx": context_size(), "num_predict": 1}})
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        raise LocalAIError(f"Ollama warm-up failed with HTTP {code}. Check: ollama serve") from None
    except (OSError, ValueError):
        raise LocalAIError("Ollama warm-up failed. Check: ollama serve") from None
    return {"version": 1, "model": chosen, "warm": isinstance(out, dict) and out.get("done") is True,
            "keep_alive": KEEP_ALIVE_WARM, "context": context_size()}


def unload(model: str | None = None) -> dict:
    """Ask Ollama to release one model from memory now."""
    endpoint = _endpoint()
    installed = _models(endpoint)
    loaded = _loaded(endpoint)
    chosen = model or (loaded[0] if loaded else None)
    if not chosen:
        return {"version": 1, "model": None, "unloaded": False,
                "message": "No local model is loaded."}
    if not isinstance(chosen, str) or chosen not in installed:
        raise LocalAIError("Unload accepts installed local model names only.")
    try:
        _post(endpoint, "/api/generate",
              {"model": chosen, "prompt": "", "keep_alive": KEEP_ALIVE_UNLOAD})
    except (OSError, ValueError, urllib.error.HTTPError):
        raise LocalAIError("Ollama unload failed. Check: ollama serve") from None
    return {"version": 1, "model": chosen, "unloaded": True,
            "message": "Model unloaded from memory."}


def register(sub):
    parser = sub.add_parser("local", help="manage the offline Ollama AI path")
    actions = parser.add_subparsers(dest="local_action", required=True)
    actions.add_parser("status", help="show hardware, Ollama state and model recommendation")
    warm = actions.add_parser("warmup", help="load an installed local model into memory")
    warm.add_argument("--model")
    drop = actions.add_parser("unload", help="release a local model from memory")
    drop.add_argument("--model")
    for action in ("status", "warmup", "unload"):
        actions.choices[action].add_argument("--json", action="store_true")


def command(args) -> int:
    try:
        action = args.local_action
        if action == "status":
            report = status()
        elif action == "warmup":
            report = warmup(args.model)
        else:
            report = unload(args.model)
    except LocalAIError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report, indent=2))
    elif args.local_action == "status":
        print(f"Ollama: {'ready' if report['available'] else 'unavailable'}"
              f" ({report['endpoint'] or 'not configured'})")
        hw = report["hardware"]
        print(f"Hardware: {hw['cpu_cores']} cores, {hw['memory_mb']} MB RAM, GPU: {hw['gpu'] or 'none'}")
        print(f"Context: {report['context']} tokens")
        print(f"Installed: {', '.join(report['installed']) or 'none'}")
        if report["recommendation"]:
            print(f"Recommended: {report['recommendation']['model']}")
        print(report["message"])
    else:
        print(report["message"] if "message" in report else f"Model {report['model']} ready.")
    return 0 if args.local_action != "status" or report["available"] else 1
