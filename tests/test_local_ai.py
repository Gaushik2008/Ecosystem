"""Local AI tests use a loopback fake Ollama server, never a real model."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jarvis_hub import cli, dashboard_chat, local_ai
from test_dashboard import serving


@pytest.fixture
def ollama(monkeypatch):
    models = {"value": ("qwen3.5:4b", "kimi-k3:cloud")}
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def _send(self, payload):
            raw = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            calls.append(("GET", self.path, None))
            if self.path == "/api/tags":
                self._send({"models": [{"name": name} for name in models["value"]]})
            elif self.path == "/api/ps":
                self._send({"models": [{"name": models["value"][0]}]})
            else:
                self.send_error(404)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(("POST", self.path, body))
            self._send({"done": True, "done_reason": "load"})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    with serving(server):
        endpoint = f"http://127.0.0.1:{server.server_port}"
        monkeypatch.setattr(dashboard_chat, "local_ollama", lambda: (endpoint, "qwen3.5:4b"))
        monkeypatch.setattr(local_ai, "hardware", lambda: {
            "cpu_cores": 8, "cpu_model": "fixture", "memory_mb": 15000, "gpu": None,
            "disk_free_mb": 100000})
        yield calls, endpoint, models


def test_hardware_detection_returns_safe_fields():
    hw = local_ai.hardware()
    assert set(hw) == {"cpu_cores", "cpu_model", "memory_mb", "gpu", "disk_free_mb"}
    assert hw["cpu_cores"] >= 1 and hw["memory_mb"] >= 0


def test_context_size_validation():
    assert local_ai.context_size({}) == 8192
    assert local_ai.context_size({"JARVIS_HUB_LOCAL_CONTEXT": "4096"}) == 4096
    for bad in ("abc", "0", "100000", "4.5"):
        with pytest.raises(local_ai.LocalAIError):
            local_ai.context_size({"JARVIS_HUB_LOCAL_CONTEXT": bad})


def test_status_recommends_installed_local_model_and_excludes_cloud(ollama):
    calls, endpoint, _ = ollama
    report = local_ai.status()
    assert report["available"] is True and report["offline_ready"] is True
    assert report["endpoint"] == endpoint
    assert report["installed"] == ["qwen3.5:4b"]
    assert report["cloud_only"] == ["kimi-k3:cloud"]
    assert report["recommendation"]["model"] == "qwen3.5:4b"
    assert report["recommendation"]["installed"] is True
    assert report["loaded"] == ["qwen3.5:4b"]
    assert report["hardware"]["cpu_cores"] == 8


def test_status_without_local_models_reports_pull_command(ollama):
    _, _, models = ollama
    models["value"] = ("kimi-k3:cloud",)
    report = local_ai.status()
    assert report["available"] is True and report["offline_ready"] is False
    assert "ollama pull" in report["recommendation"]["reason"]


def test_unreachable_ollama_gives_actionable_message(monkeypatch):
    def refuse():
        raise ValueError("remote host")
    monkeypatch.setattr(dashboard_chat, "local_ollama", refuse)
    report = local_ai.status()
    assert report["available"] is False
    assert "loopback Ollama" in report["message"]
    with pytest.raises(local_ai.LocalAIError, match="loopback Ollama"):
        local_ai.warmup()


def test_warmup_and_unload_calls(ollama):
    calls, _, _ = ollama
    warm = local_ai.warmup()
    assert warm["warm"] is True and warm["model"] == "qwen3.5:4b"
    post = [c for c in calls if c[0] == "POST"][-1]
    assert post[1] == "/api/generate"
    assert post[2]["keep_alive"] == "10m"
    assert post[2]["options"]["num_ctx"] == 8192
    drop = local_ai.unload()
    assert drop["unloaded"] is True
    assert [c for c in calls if c[0] == "POST"][-1][2]["keep_alive"] == "0"
    with pytest.raises(local_ai.LocalAIError):
        local_ai.warmup("missing:model")


def test_cli_local_status_json(ollama, capsys):
    assert cli.main(["local", "status", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["provider"] == "ollama" and data["recommendation"]["model"] == "qwen3.5:4b"


def test_local_usage_recorded_on_chat_done(monkeypatch):
    from jarvis_hub import usage
    chunks = [
        {"message": {"content": "Hello"}, "done": False},
        {"message": {"content": ""}, "done": True, "prompt_eval_count": 11, "eval_count": 4},
    ]

    class Response:
        def __init__(self):
            self.lines = [json.dumps(c).encode() + b"\n" for c in chunks]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def readline(self, _limit):
            return self.lines.pop(0) if self.lines else b""

    monkeypatch.setattr(dashboard_chat, "local_ollama", lambda: ("http://127.0.0.1:11434", "m"))
    monkeypatch.setattr(dashboard_chat.ecosystem, "_fetch_ollama_models", lambda _e: ["m"])

    class Opener:
        def open(self, *_a, **_k):
            return Response()

    monkeypatch.setattr(dashboard_chat, "build_opener", lambda _e: Opener())
    pieces = []
    dashboard_chat.stream_reply([{"role": "user", "content": "hi"}], pieces.append,
                                threading.Event())
    assert pieces == ["Hello"]
    today = usage.summary()["today"]
    assert today["local_requests"] == 1
    assert today["local_prompt_tokens"] == 11 and today["local_completion_tokens"] == 4
