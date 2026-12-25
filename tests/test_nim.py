import io
import json
from email.message import Message
from urllib.error import HTTPError, URLError

import pytest

from jarvis_hub import cli, nim


class Response(io.BytesIO):
    status = 200

    def __init__(self, body, content_type="application/json"):
        super().__init__(body if isinstance(body, bytes) else json.dumps(body).encode())
        self.headers = Message()
        self.headers["Content-Type"] = content_type


class Upstream:
    def __init__(self, response):
        self.response = response
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "synthetic-token")
    monkeypatch.setenv("JARVIS_HUB_NIM_MODEL", "example/model")
    monkeypatch.setattr(nim, "_opener", lambda: pytest.fail("Unexpected network call"))


def success(text="hello"):
    return {"choices": [{"message": {"content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5}}


def upstream(monkeypatch, response):
    fixture = Upstream(response)
    monkeypatch.setattr(nim, "_opener", lambda: fixture)
    return fixture


def test_status_and_no_approval_do_not_contact_cloud(configured, capsys):
    assert cli.main(["nim", "status"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["configured"] and not data["live_verified"]
    assert "synthetic-token" not in json.dumps(data)
    assert cli.main(["nim", "chat", "hello", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["error_code"] == "approval_required"


def test_chat_sends_only_approved_text(configured, monkeypatch):
    fixture = upstream(monkeypatch, Response(success()))
    result = nim.chat("hello", approve=True, model="example/model-2", timeout=10, max_tokens=64)
    assert result.ok and result.text == "hello" and result.usage["total_tokens"] == 5
    request, timeout = fixture.requests[0]
    assert request.full_url == nim.ENDPOINT and request.get_method() == "POST" and timeout == 10
    assert request.get_header("Authorization") == "Bearer synthetic-token"
    assert json.loads(request.data) == {"model": "example/model-2", "messages": [{"role": "user", "content": "hello"}], "max_tokens": 64, "stream": False}
    assert len(fixture.requests) == 1


@pytest.mark.parametrize("code,expected", [(301,"redirect_refused"),(401,"authentication_failed"),(403,"authentication_failed"),(400,"request_rejected"),(404,"model_or_endpoint_unavailable"),(429,"rate_limited"),(529,"upstream_unavailable"),(503,"upstream_unavailable")])
def test_http_failure_is_not_success_or_retried(configured, monkeypatch, code, expected):
    fixture = upstream(monkeypatch, HTTPError(nim.ENDPOINT, code, "secret details", {}, io.BytesIO(b"secret response")))
    result = nim.chat("hello", approve=True)
    assert not result.ok and result.error_code == expected
    assert result.text == "" and len(fixture.requests) == 1


@pytest.mark.parametrize("response,expected", [
    (Response(b"<html>oops</html>", "text/html"), "invalid_response"),
    (Response(b"{bad"), "invalid_response"),
    (Response({"choices": []}), "invalid_response"),
    (Response(success("")), "invalid_response"),
    (Response({"choices":[{"finish_reason":"length","message":{"content":"partial"}}]}), "incomplete_response"),
    (Response({"choices":[{"finish_reason":"stop","message":{"content":"yes","tool_calls":[{}]}}]}), "invalid_response"),
    (Response(b"x" * (nim.MAX_RESPONSE + 1)), "response_too_large"),
    (URLError(TimeoutError()), "timeout"),
    (URLError("network down"), "connection_failed"),
])
def test_bad_or_incomplete_response_fails_closed(configured, monkeypatch, response, expected):
    upstream(monkeypatch, response)
    result = nim.chat("hello", approve=True)
    assert not result.ok and result.error_code == expected


def test_invalid_and_sensitive_requests_never_sent(configured):
    assert nim.chat("hello", approve=True, model="../invalid").error_code == "not_configured"
    assert nim.chat("hello", approve=True, timeout=0).error_code == "invalid_request"
    assert nim.chat("hello", approve=True, max_tokens=5000).error_code == "invalid_request"
    assert nim.chat("a" * (nim.MAX_PROMPT + 1), approve=True).error_code == "invalid_request"
    assert nim.chat("my password is secret", approve=True).error_code == "sensitive_input_refused"


def test_acceptance_requires_correct_provider_answer(configured, monkeypatch, capsys):
    upstream(monkeypatch, Response(success("wrong")))
    assert cli.main(["nim", "acceptance", "--approve", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["error_code"] == "acceptance_mismatch"
    upstream(monkeypatch, Response(success(nim.ACCEPTANCE_TEXT)))
    assert cli.main(["nim", "acceptance", "--approve", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"]


def test_real_http_transport_and_redirect_refusal(configured, monkeypatch):
    """Use a real loopback HTTP fixture; never connect to NVIDIA in a test."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    calls = []
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            calls.append((self.path, self.headers.get("Authorization"),
                          json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            if self.path == "/redirect":
                self.send_response(307)
                self.send_header("Location", "/unexpected")
                self.end_headers()
                return
            body = json.dumps(success()).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    # Restore the actual transport after the fail-on-network fixture.
    import urllib.request
    from jarvis_hub.http_client import _NoRedirect
    monkeypatch.setattr(nim, "_opener", lambda: urllib.request.build_opener(
        _NoRedirect(), urllib.request.ProxyHandler({})))
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            address = f"http://127.0.0.1:{server.server_port}"
            monkeypatch.setattr(nim, "ENDPOINT", address + "/completion")
            assert nim.chat("hello", approve=True).ok
            monkeypatch.setattr(nim, "ENDPOINT", address + "/redirect")
            assert nim.chat("hello", approve=True).error_code == "redirect_refused"
            assert [call[0] for call in calls] == ["/completion", "/redirect"]
            assert calls[0][1] == "Bearer synthetic-token"
        finally:
            server.shutdown()
            thread.join(timeout=5)
