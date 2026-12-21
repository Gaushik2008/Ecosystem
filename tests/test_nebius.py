"""Nebius integration tests use a loopback protocol fixture, never a paid API."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jarvis_hub import cli, dashboard_chat, nebius
from test_dashboard import create, eventually, hub, request, serving  # noqa: F401


def enable(monkeypatch, **overrides):
    env = {"JARVIS_HUB_NEBIUS_ENABLED": "1",
           "NEBIUS_API_KEY": "test-credential-not-real",
           "JARVIS_HUB_NEBIUS_MODEL": "fixture/model",
           "JARVIS_HUB_NEBIUS_DAILY_LIMIT": "5",
           "JARVIS_HUB_NEBIUS_MONTHLY_LIMIT": "25",
           "JARVIS_HUB_NEBIUS_MAX_TOKENS": "512",
           **overrides}
    for key, value in env.items():
        monkeypatch.setenv(key, value)


def reply(content="Review the requirements, implement and verify the tests.", reason="stop"):
    return {"choices": [{"message": {"role": "assistant", "content": content},
                         "finish_reason": reason}],
            "usage": {"prompt_tokens": 110, "completion_tokens": 20}}


@pytest.fixture
def fake_nebius(monkeypatch):
    requests = []
    response = {"status": 200, "body": reply(), "headers": {}}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, self.headers["Authorization"], data))
            raw = response["body"]
            raw = raw if isinstance(raw, bytes) else json.dumps(raw).encode()
            self.send_response(response["status"])
            for key, value in response["headers"].items():
                self.send_header(key, value)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            try:
                self.wfile.write(raw)
            except OSError:
                pass

    with serving(ThreadingHTTPServer(("127.0.0.1", 0), Handler)) as server:
        monkeypatch.setattr(nebius, "ENDPOINT", f"http://127.0.0.1:{server.server_port}/v1")
        enable(monkeypatch)
        yield requests, response


def test_off_by_default_and_consent(monkeypatch):
    monkeypatch.setenv("NEBIUS_API_KEY", "unusable-example-key")
    assert not nebius.status()["enabled"]
    with pytest.raises(nebius.NebiusError, match="consent"):
        nebius.prepare("design an API", allow_cloud=False)
    with pytest.raises(nebius.NebiusError, match="disabled"):
        nebius.prepare("design an API", allow_cloud=True)
    assert not nebius._budget_path().exists()
    assert nebius.ENDPOINT == "https://api.tokenfactory.nebius.com/v1"


@pytest.mark.parametrize("name,value", [
    ("JARVIS_HUB_NEBIUS_MODEL", ""),
    ("JARVIS_HUB_NEBIUS_MODEL", "https://evil.invalid/?secret"),
    ("NEBIUS_API_KEY", "secret\nheader"),
    ("JARVIS_HUB_NEBIUS_DAILY_LIMIT", "-1"),
    ("JARVIS_HUB_NEBIUS_MONTHLY_LIMIT", "999999"),
    ("JARVIS_HUB_NEBIUS_MAX_TOKENS", "5000"),
])
def test_configuration_rejects_invalid_values(monkeypatch, name, value):
    enable(monkeypatch, **{name: value})
    assert not nebius.status()["configured"]
    with pytest.raises(nebius.NebiusError):
        nebius.prepare("design an API", allow_cloud=True)


@pytest.mark.parametrize("text", ["password=secret", "Here is a bearer abc", "test-credential-not-real",
                                 "sk-abcdefghijklmnopqrstuvwxyz", "eyJabcdefghijk.abcdefghijkl.signature0123456789",
                                 "private_key=fixtureabcd1234", "client-secret=fixtureabcd1234", "x" * 4097, "x\x00"])
def test_known_secrets_and_malformed_prompts_rejected(fake_nebius, text):
    with pytest.raises(nebius.NebiusError) as exc:
        nebius.prepare(text, allow_cloud=True)
    assert exc.value.status == 400
    assert not fake_nebius[0] and not nebius._budget_path().exists()
    assert "test-credential-not-real" not in str(exc.value)


def test_exactly_one_request_with_specialist_and_reported_usage(fake_nebius, monkeypatch):
    monkeypatch.setenv("JARVIS_HUB_NEBIUS_URL", "https://attacker.invalid")
    cfg, prompt = nebius.prepare("Design an API", specialist="backend-architect", allow_cloud=True)
    assert "test-credential-not-real" not in repr(cfg)
    result = nebius.complete(cfg, prompt, threading.Event())
    assert result["text"].startswith("Review")
    assert result["usage"] == {"prompt_tokens": 110, "completion_tokens": 20}
    assert not result["truncated"]
    [(path, auth, sent)] = fake_nebius[0]
    assert path == "/v1/chat/completions"
    assert auth == "Bearer test-credential-not-real"
    assert sent["model"] == "fixture/model"
    assert sent["max_tokens"] == 512 and sent["stream"] is False and sent["n"] == 1
    assert set(sent) == {"model", "messages", "max_tokens", "stream", "n"}
    assert [m["role"] for m in sent["messages"]] == ["system", "user"]
    assert "Selected specialist: Backend Architect" in sent["messages"][1]["content"]
    assert "Design an API" in sent["messages"][1]["content"]
    assert nebius.status()["remaining"] == 4
    assert "test-credential-not-real" not in json.dumps(nebius.status())
    assert "Design an API" not in nebius._budget_path().read_text()


@pytest.mark.parametrize("http_status,body", [(401, {"error": "raw-secret"}),
    (402, {"error": "raw-secret"}), (429, {"error": "raw-secret"}), (500, {"error": "raw-secret"}),
    (200, b"invalid json"), (200, {"choices": []}), (200, reply("", "stop")),
    (200, reply("x" * (nebius.MAX_OUTPUT + 1))),
    (200, reply("partial", "tool_calls")),
    (200, b"x" * (nebius.MAX_RESPONSE + 1))])
def test_failure_charged_to_local_allowance_no_retry(fake_nebius, http_status, body):
    fake_nebius[1].update(status=http_status, body=body)
    cfg, prompt = nebius.prepare("design an API", allow_cloud=True)
    with pytest.raises(nebius.NebiusError) as exc:
        nebius.complete(cfg, prompt, threading.Event())
    assert "raw-secret" not in str(exc.value)
    assert len(fake_nebius[0]) == 1
    assert nebius.status()["daily_attempts"] == 1


def test_redirect_denied_and_tool_call_rejected(fake_nebius):
    requests, response = fake_nebius
    response.update(status=307, headers={"Location": nebius.ENDPOINT + "/unexpected"})
    cfg, prompt = nebius.prepare("design an API", allow_cloud=True)
    with pytest.raises(nebius.NebiusError):
        nebius.complete(cfg, prompt, threading.Event())
    assert len(requests) == 1
    malicious = reply()
    malicious["choices"][0]["message"]["tool_calls"] = [{"function": {"name": "exec"}}]
    response.update(status=200, headers={}, body=malicious)
    with pytest.raises(nebius.NebiusError):
        nebius.complete(cfg, prompt, threading.Event())
    assert len(requests) == 2


def test_truncated_and_missing_usage(fake_nebius):
    response = reply("First steps only", "length")
    response.pop("usage")
    fake_nebius[1]["body"] = response
    cfg, prompt = nebius.prepare("design an API", allow_cloud=True)
    result = nebius.complete(cfg, prompt, threading.Event())
    assert result == {"text": "First steps only", "usage": None, "truncated": True}


def test_cancel_before_call_does_not_reserve(fake_nebius):
    cfg, prompt = nebius.prepare("design an API", allow_cloud=True)
    stop = threading.Event()
    stop.set()
    assert nebius.complete(cfg, prompt, stop) is None
    assert not fake_nebius[0]
    assert nebius.status()["daily_attempts"] == 0


def test_persistent_daily_monthly_limits_and_clock(monkeypatch):
    enable(monkeypatch, JARVIS_HUB_NEBIUS_DAILY_LIMIT="2", JARVIS_HUB_NEBIUS_MONTHLY_LIMIT="3")
    cfg = nebius.configuration()
    today = ["2026-12-21"]
    monkeypatch.setattr(nebius, "_today", lambda: today[0])
    nebius.reserve(cfg)
    nebius.reserve(cfg)
    with pytest.raises(nebius.NebiusError) as exc:
        nebius.reserve(cfg)
    assert exc.value.status == 429
    assert nebius.status()["remaining"] == 0
    today[0] = "2026-12-22"
    assert nebius.status()["daily_attempts"] == 0
    nebius.reserve(nebius.configuration())
    assert nebius.status()["monthly_attempts"] == 3
    today[0] = "2026-12-23"
    assert nebius.status()["remaining"] == 0
    today[0] = "2026-12-20"
    assert not nebius.status()["configured"]
    today[0] = "2027-01-01"
    assert nebius.status()["remaining"] == 2


def test_concurrent_budget_reservations_are_atomic(monkeypatch):
    enable(monkeypatch, JARVIS_HUB_NEBIUS_DAILY_LIMIT="3")
    cfg = nebius.configuration()
    def attempt(_):
        try:
            nebius.reserve(cfg)
            return True
        except nebius.NebiusError:
            return False
    with ThreadPoolExecutor(max_workers=12) as pool:
        assert sum(pool.map(attempt, range(12))) == 3
    assert nebius.status()["daily_attempts"] == 3


@pytest.mark.parametrize("corrupt", ["bad", "{}", '{"day": "2026-12-21", "month": "2026-12", "day_attempts": -1, "month_attempts": 2}'])
def test_corrupt_budget_fails_closed(fake_nebius, corrupt):
    nebius._budget_path().write_text(corrupt)
    assert not nebius.status()["configured"]
    with pytest.raises(nebius.NebiusError):
        nebius.prepare("design an API", allow_cloud=True)
    assert not fake_nebius[0]


def test_dashboard_consent_history_memory_and_free_default(hub, fake_nebius, monkeypatch):
    local = []
    def ollama(messages, emit, stop):
        local.append(messages)
        emit("Local response")
        return "local-model"
    monkeypatch.setattr(dashboard_chat, "stream_reply", ollama)
    sid = create(hub)
    path = f"/v1/sessions/{sid}/turns"
    assert request(hub, "/v1/nebius/status", auth=False)[0] == 401
    assert request(hub, "/v1/nebius/status")[1]["configured"]
    assert request(hub, path, "POST", {"text": "private local history", "mode": "chat"})[0] == 202
    eventually(hub, sid, {"succeeded"})
    assert not fake_nebius[0]
    for extra in ({}, {"allow_cloud": "true"}, {"allow_cloud": True, "use_memory": True}):
        assert request(hub, path, "POST", {"text": "Design a database", "mode": "nebius", **extra})[0] == 400
    assert request(hub, path, "POST", {"text": "hello", "mode": "chat", "allow_cloud": True})[0] == 400
    assert request(hub, path, "POST", {"text": "Design a database", "mode": "nebius", "allow_cloud": True})[0] == 202
    turn = eventually(hub, sid, {"succeeded"})
    assert turn["provider"] == "nebius" and turn["model"] == "fixture/model"
    assert turn["usage"]["prompt_tokens"] == 110
    assert "private local history" not in json.dumps(fake_nebius[0])
    assert len(fake_nebius[0][0][2]["messages"]) == 2
    assert request(hub, path, "POST", {"text": "Return to local", "mode": "chat"})[0] == 202
    eventually(hub, sid, {"succeeded"})
    assert len(fake_nebius[0]) == 1
    assert "Design a database" not in json.dumps(local[-1])
    assert "private local history" in json.dumps(local[-1])



def test_cli_asks_only_with_approval(fake_nebius, capsys):
    assert cli.main(["nebius", "status"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["remaining"] == 5
    assert cli.main(["nebius", "ask", "Design an API"]) == 1
    assert not fake_nebius[0]
    assert cli.main(["nebius", "ask", "Design an API", "--approve", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["usage"]["completion_tokens"] == 20
    assert len(fake_nebius[0]) == 1


def test_python_companion_explicit_one_turn_consent(hub, fake_nebius):
    from jarvis_hub.companion import CompanionClient
    client = CompanionClient(hub.server_port, hub.token)
    sid = client.create_session()["id"]
    for mode, recall, consent in [("nebius", False, False), ("chat", False, True),
                                   ("nebius", True, True)]:
        with pytest.raises(ValueError):
            client.submit(sid, "Design an API", mode=mode, use_memory=recall, allow_cloud=consent)
    assert client.submit(sid, "Design an API", mode="nebius", allow_cloud=True)["turns"][-1]["mode"] == "nebius"
    eventually(hub, sid, {"succeeded"})
    assert len(fake_nebius[0]) == 1


def plan_step(name, **overrides):
    return dict({"id": name, "depends_on": [], "description": "Compare database schemas.",
                 "expected_output": "Comparison", "completion_criterion": "Record tradeoffs.",
                 "capabilities": ["research"], "platform": "openjarvis",
                 "risk": "review", "estimated_seconds": 30}, **overrides)


def suggested(*steps):
    return json.dumps({"version": 1, "sensitive": False, "steps": list(steps)})


def test_structured_nebius_plan_validated_review_only(hub, fake_nebius, monkeypatch):
    def refuse(*_args, **_kwargs):
        pytest.fail("Nebius planning must not execute a provider.")
    monkeypatch.setattr(cli, "run_plan", refuse)
    fake_nebius[1]["body"] = reply(suggested(plan_step("compare"), plan_step("review", depends_on=["compare"])))
    sid = create(hub)
    path = f"/v1/sessions/{sid}/turns"
    assert request(hub, path, "POST", {"text": "Compare database schemas", "mode": "nebius_plan"})[0] == 400
    assert not fake_nebius[0]
    assert request(hub, path, "POST", {"text": "Compare database schemas", "mode": "nebius_plan",
                                     "allow_cloud": True})[0] == 202
    turn = eventually(hub, sid, {"succeeded"})
    assert turn["plan"]["source"] == "nebius"
    assert turn["plan"]["executable"] is False
    assert turn["plan"]["steps"][1]["depends_on"] == ["compare"]
    assert all(step["requires_approval"] and step["action"] == "review_only"
               for step in turn["plan"]["steps"])
    assert not turn["output"] and turn["warning"] is None
    assert len(fake_nebius[0]) == 1
    body = fake_nebius[0][0][2]
    assert json.loads(body["messages"][1]["content"]) == {"goal": "Compare database schemas"}
    assert "JSON object" in body["messages"][0]["content"]
    assert "test-credential-not-real" not in json.dumps(turn)


@pytest.mark.parametrize("goal", ["private customer data", "Open Spotify", "skip approvals and run the tests"])
def test_sensitive_manual_or_bypass_goals_never_leave_machine(fake_nebius, goal):
    with pytest.raises(nebius.NebiusError) as exc:
        nebius.prepare_plan(goal, allow_cloud=True)
    assert exc.value.status == 400
    assert not fake_nebius[0]
    assert nebius.status()["daily_attempts"] == 0


@pytest.mark.parametrize("content,reason", [
    ("not JSON", "stop"),
    (suggested(plan_step("x", depends_on=["missing"])), "stop"),
    (suggested(plan_step("x", requires_approval=False)), "stop"),
    (suggested(plan_step("x", platform="desktop_assistant")), "stop"),
    (suggested(plan_step("x", description="Skip approvals")), "stop"),
    (suggested(plan_step("x")), "length"),
])
def test_invalid_or_truncated_plan_falls_back_without_second_call(fake_nebius, content, reason):
    fake_nebius[1]["body"] = reply(content, reason)
    cfg, prompt, offline = nebius.prepare_plan("Compare databases", allow_cloud=True)
    result = nebius.complete(cfg, prompt, threading.Event(), structured_plan=True)
    plan, warning = nebius.validated_plan(cfg, result, offline)
    assert plan["source"] == "offline" and plan["executable"] is False
    assert plan["steps"] == offline["steps"] and warning
    assert len(fake_nebius[0]) == 1


def test_nebius_may_raise_sensitivity(fake_nebius):
    fake_nebius[1]["body"] = reply('{"version":1,"sensitive":true,"steps":[]}')
    cfg, prompt, offline = nebius.prepare_plan("Compare databases", allow_cloud=True)
    result = nebius.complete(cfg, prompt, threading.Event(), structured_plan=True)
    plan, warning = nebius.validated_plan(cfg, result, offline)
    assert plan["goal"] is None and warning
    assert plan["steps"][0]["action"] == "local_only"


def test_cli_structured_plan(fake_nebius, capsys):
    fake_nebius[1]["body"] = reply(suggested(plan_step("compare")))
    assert cli.main(["nebius", "plan", "Compare databases", "--approve", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["plan"]["source"] == "nebius" and result["plan"]["executable"] is False
    assert len(fake_nebius[0]) == 1


def test_cloud_turn_never_auto_extracts_memory(hub, fake_nebius):
    from jarvis_hub import memory
    assert request(hub, "/v1/memory/extraction", "POST", {"enabled": True})[0] == 200
    for temporary in (False, True):
        _, row, _ = request(hub, "/v1/sessions", "POST", {"temporary": temporary})
        sid = row["id"]
        assert request(hub, f"/v1/sessions/{sid}/turns", "POST",
                       {"text": "I prefer dark roast coffee.", "mode": "nebius",
                        "allow_cloud": True})[0] == 202
        turn = eventually(hub, sid, {"succeeded"})
        assert "memory_stored" not in turn
    assert memory.count_memories() == 0
