"""Extended Nebius protocol tests: streaming, tools, JSON mode, models, costs.

All tests use a loopback fixture server. No paid request is sent.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jarvis_hub import cli, nebius, usage
from test_dashboard import create, eventually, hub, request, serving  # noqa: F401
from test_nebius import enable


def sse(*events):
    return b"".join(b"data: " + (event if isinstance(event, bytes) else json.dumps(event).encode())
                    + b"\n\n" for event in events)


@pytest.fixture
def fixture(monkeypatch):
    state = {"posts": [], "gets": [], "stream": None, "body": None, "status": 200,
             "models": {"data": [{"id": "fixture/model", "owned_by": "fixture"},
                                 {"id": "deepseek-ai/DeepSeek-V4-Flash-0731"}]}}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            self._reply()

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["posts"].append((self.path, self.headers.get("Authorization"), data))
            self._reply()

        def _reply(self):
            if self.command == "GET":
                state["gets"].append((self.path, self.headers.get("Authorization")))
                raw = json.dumps(state["models"]).encode()
                kind = "application/json"
            elif state["stream"] is not None:
                raw, kind = state["stream"], "text/event-stream"
            else:
                raw = json.dumps(state["body"] or {
                    "choices": [{"message": {"role": "assistant", "content": "Fixture answer"},
                                 "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 1000000, "completion_tokens": 500000}}).encode()
                kind = "application/json"
            self.send_response(state["status"])
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            try:
                self.wfile.write(raw)
            except OSError:
                pass

    with serving(ThreadingHTTPServer(("127.0.0.1", 0), Handler)) as server:
        monkeypatch.setattr(nebius, "ENDPOINT", f"http://127.0.0.1:{server.server_port}/v1")
        enable(monkeypatch, JARVIS_HUB_NEBIUS_INPUT_PRICE_PER_MILLION="0.14",
               JARVIS_HUB_NEBIUS_OUTPUT_PRICE_PER_MILLION="0.28",
               JARVIS_HUB_NEBIUS_FAST_MODEL="deepseek-ai/DeepSeek-V4-Flash-0731",
               JARVIS_HUB_NEBIUS_REASONING_MODEL="fixture/reasoning",
               JARVIS_HUB_NEBIUS_MAX_TOKENS="2048")
        yield state


def test_stream_complete_emits_pieces_and_records_usage(fixture):
    fixture["stream"] = sse(
        {"choices": [{"delta": {"role": "assistant", "content": "Hello "}, "finish_reason": None}]},
        {"choices": [{"delta": {"content": "world"}, "finish_reason": None}]},
        {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        {"choices": [], "usage": {"prompt_tokens": 1000000, "completion_tokens": 500000}},
        b"[DONE]")
    cfg, prompt = nebius.prepare("Design an API", allow_cloud=True)
    pieces = []
    result = nebius.stream_complete(cfg, prompt, threading.Event(), pieces.append)
    assert pieces == ["Hello ", "world"]
    assert result["text"] == "Hello world" and result["streamed"] is True
    assert result["usage"] == {"prompt_tokens": 1000000, "completion_tokens": 500000}
    assert not result["truncated"]
    [(path, auth, sent)] = fixture["posts"]
    assert path == "/v1/chat/completions" and auth == "Bearer test-credential-not-real"
    assert sent["stream"] is True and sent["stream_options"] == {"include_usage": True}
    assert sent["model"] == "fixture/model"
    today = usage.summary()["today"]
    assert today["cloud_requests"] >= 1
    assert today["cloud_estimated_cost"] == pytest.approx(0.14 + 0.14, abs=1e-6)


def test_stream_rejects_tool_calls_and_oversized_output(fixture):
    cfg, prompt = nebius.prepare("Design an API", allow_cloud=True)
    fixture["stream"] = sse({"choices": [{"delta": {"tool_calls": [{"index": 0}]},
                                          "finish_reason": None}]})
    with pytest.raises(nebius.NebiusError, match="tool call"):
        nebius.stream_complete(cfg, prompt, threading.Event(), lambda _p: None)
    fixture["stream"] = sse({"choices": [{"delta": {"content": "x" * (nebius.MAX_OUTPUT + 1)},
                                          "finish_reason": None}]})
    with pytest.raises(nebius.NebiusError):
        nebius.stream_complete(cfg, prompt, threading.Event(), lambda _p: None)
    assert len(fixture["posts"]) == 2


def test_stream_cancel_after_first_piece_stops_emitting(fixture):
    stop = threading.Event()
    cfg, prompt = nebius.prepare("Design an API", allow_cloud=True)
    fixture["stream"] = sse(
        {"choices": [{"delta": {"content": "one"}, "finish_reason": None}]},
        {"choices": [{"delta": {"content": "two"}, "finish_reason": None}]})
    pieces = []

    def emit(piece):
        pieces.append(piece)
        stop.set()

    nebius.stream_complete(cfg, prompt, stop, emit)
    assert pieces == ["one"]


def test_response_format_and_tools_are_opt_in_and_validated(fixture):
    fixture["body"] = {
        "choices": [{"message": {"role": "assistant", "content": None,
                                 "tool_calls": [{"id": "call_1", "type": "function",
                                                 "function": {"name": "lookup",
                                                              "arguments": '{"q":"x"}'}}]},
                     "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 3}}
    cfg, prompt = nebius.prepare("Design an API", allow_cloud=True)
    tools = [{"type": "function", "function": {
        "name": "lookup", "description": "Look up data", "parameters": {"type": "object"}}}]
    result = nebius.complete(cfg, prompt, threading.Event(), tools=tools,
                             tool_choice={"type": "function", "function": {"name": "lookup"}},
                             response_format={"type": "json_object"})
    assert result["tool_calls"] == [{"name": "lookup", "arguments": '{"q":"x"}'}]
    assert result["text"] == ""
    sent = fixture["posts"][0][2]
    assert sent["tools"] == tools
    assert sent["tool_choice"] == {"type": "function", "function": {"name": "lookup"}}
    assert sent["response_format"] == {"type": "json_object"}
    for extra in ({"response_format": {"type": "yaml"}},
                  {"response_format": {"type": "json_schema", "json_schema": {}}},
                  {"tools": []}, {"tools": [{"type": "function", "function": {"name": "bad name"}}]},
                  {"tools": tools, "tool_choice": "sometimes"},
                  {"tools": tools, "tool_choice": {"type": "function",
                                                   "function": {"name": "other"}}}):
        with pytest.raises(nebius.NebiusError) as exc:
            nebius.complete(cfg, prompt, threading.Event(), **extra)
        assert exc.value.status == 400
    assert len(fixture["posts"]) == 1


def test_unknown_tool_name_in_response_rejected(fixture):
    fixture["body"] = {
        "choices": [{"message": {"role": "assistant", "content": "",
                                 "tool_calls": [{"id": "call_1", "type": "function",
                                                 "function": {"name": "other", "arguments": "{}"}}]},
                     "finish_reason": "tool_calls"}]}
    cfg, prompt = nebius.prepare("Design an API", allow_cloud=True)
    tools = [{"type": "function", "function": {"name": "lookup"}}]
    with pytest.raises(nebius.NebiusError, match="incomplete or unexpected"):
        nebius.complete(cfg, prompt, threading.Event(), tools=tools)


def test_discover_models_and_cli_requires_approval(fixture, capsys):
    assert cli.main(["nebius", "models"]) == 1
    assert not fixture["gets"]
    assert cli.main(["nebius", "models", "--approve"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert [m["id"] for m in report["models"]] == ["fixture/model",
                                                   "deepseek-ai/DeepSeek-V4-Flash-0731"]
    assert fixture["gets"] == [("/v1/models", "Bearer test-credential-not-real")]
    assert cli.main(["nebius", "connect", "--approve", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["connected"] is True and out["model_listed"] is True
    assert out["inference_verified"] is False
    assert nebius.status()["daily_attempts"] == 0


def test_status_exposes_roles_prices_and_usage(fixture):
    report = nebius.status()
    assert report["fast_model"] == "deepseek-ai/DeepSeek-V4-Flash-0731"
    assert report["reasoning_model"] == "fixture/reasoning"
    assert report["price_configured"] is True
    assert report["base_url"] == nebius.ENDPOINT
    assert report["usage"]["version"] == 1
    assert "test-credential-not-real" not in json.dumps(report)


def test_invalid_role_model_and_price_rejected(monkeypatch):
    enable(monkeypatch, JARVIS_HUB_NEBIUS_FAST_MODEL="bad model")
    with pytest.raises(nebius.NebiusError):
        nebius.configuration()
    enable(monkeypatch, JARVIS_HUB_NEBIUS_INPUT_PRICE_PER_MILLION="-1")
    with pytest.raises(nebius.NebiusError):
        nebius.configuration()
    enable(monkeypatch, JARVIS_HUB_NEBIUS_TIMEOUT="9999")
    with pytest.raises(nebius.NebiusError):
        nebius.configuration()


def test_cli_ask_streams_with_approval(fixture, capsys):
    fixture["stream"] = sse(
        {"choices": [{"delta": {"content": "Streamed "}, "finish_reason": None}]},
        {"choices": [{"delta": {"content": "answer"}, "finish_reason": "stop"}]},
        b"[DONE]")
    assert cli.main(["nebius", "ask", "Design an API", "--approve", "--stream"]) == 0
    out = capsys.readouterr().out
    assert "Streamed answer" in out


def test_cli_ask_role_uses_fast_model(fixture, capsys):
    assert cli.main(["nebius", "ask", "Design an API", "--approve", "--role", "fast", "--json"]) == 0
    assert fixture["posts"][-1][2]["model"] == "deepseek-ai/DeepSeek-V4-Flash-0731"
    capsys.readouterr()


def test_costs_cli_and_endpoint(hub, fixture, capsys):
    cfg, prompt = nebius.prepare("Design an API", allow_cloud=True)
    nebius.complete(cfg, prompt, threading.Event())
    assert cli.main(["costs", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["today"]["cloud_requests"] == 1
    assert report["nebius"]["configured"] is True
    code, body, _ = request(hub, "/v1/costs")
    assert code == 200 and body["version"] == 1 and "today" in body
    code, profile, _ = request(hub, "/v1/profile")
    assert code == 200 and profile["profile"] in ("local", "hybrid", "hackathon")


def test_dashboard_stream_mode_requires_consent_and_streams(hub, fixture):
    fixture["stream"] = sse(
        {"choices": [{"delta": {"content": "Cloud "}, "finish_reason": None}]},
        {"choices": [{"delta": {"content": "stream"}, "finish_reason": "stop"}]},
        b"[DONE]")
    sid = create(hub)
    path = f"/v1/sessions/{sid}/turns"
    assert request(hub, path, "POST", {"text": "Design a database",
                                       "mode": "nebius_stream"})[0] == 400
    assert request(hub, path, "POST", {"text": "Design a database", "mode": "nebius_stream",
                                       "allow_cloud": True})[0] == 202
    turn = eventually(hub, sid, {"succeeded"})
    assert turn["output"] == "Cloud stream" and turn["mode"] == "nebius_stream"
    sent = fixture["posts"][-1][2]
    assert sent["stream"] is True
