"""Model suggestions are untrusted data, usable only for an optional preview."""
import json

import pytest

from jarvis_hub import classifier, cli, mcp_server, planner, router


GOAL = "Compare parser libraries"


def step(name, **overrides):
    return dict({
        "id": name, "depends_on": [], "description": "Compare parser libraries.",
        "expected_output": "Comparison table", "completion_criterion": "All parsers have a row.",
        "capabilities": ["research"], "platform": "openjarvis", "risk": "review",
        "estimated_seconds": 30,
    }, **overrides)


def suggestion(*steps):
    return {"version": 1, "sensitive": False, "steps": list(steps)}


def reply(text):
    return {"choices": [{"message": {"content": text}}]}


@pytest.fixture
def model(monkeypatch):
    requests = []
    response = reply(json.dumps(suggestion(step("compare"), step("report", depends_on=["compare"]))))

    def request(cfg, path, body):
        requests.append((path, body))
        return response

    def unexpected(*args, **kwargs):
        pytest.fail("unexpected probe, launch or classification")

    monkeypatch.setenv("JARVIS_HUB_LLM_URL", "http://127.0.0.1:8100/v1")
    monkeypatch.setenv("JARVIS_HUB_LLM_MODEL", "fixture")
    monkeypatch.setenv("JARVIS_HUB_LLM_KEY", "fixture-key")
    monkeypatch.setattr(classifier, "_request", request)
    monkeypatch.setattr(classifier, "classify", unexpected)
    monkeypatch.setattr(router, "default_probes", unexpected)
    monkeypatch.setattr(cli, "run_plan", unexpected)
    return requests, response


def test_cli_preview_only(model, tmp_path, capsys):
    requests, _ = model
    assert cli.main(["goal", "plan", "--assisted", "--json", GOAL]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["preview"] and result["source"] == "assisted" and not result["executable"]
    assert result["goal"] == GOAL and result["steps"][1]["depends_on"] == ["compare"]
    assert all(s["action"] == "review_only" and s["requires_approval"] for s in result["steps"])
    assert "review only" in planner.render(result) and "30s" in planner.render(result)
    (path, body), = requests
    assert path == "/chat/completions" and body["model"] == "fixture" and not body["stream"]
    assert json.loads(body["messages"][1]["content"]) == {"goal": GOAL}
    assert "fixture-key" not in json.dumps([result, body])
    assert not list(tmp_path.iterdir())


def test_offline_boundaries_and_no_execution_flag(model, capsys):
    requests, _ = model
    assert cli.main(["goal", "plan", GOAL]) == 0
    assert not mcp_server.call_tool("workflow_plan", {"goal": GOAL})["isError"]
    assert mcp_server.call_tool("workflow_plan", {"goal": GOAL, "assisted": True})["isError"]
    with pytest.raises(SystemExit) as exc:
        cli.main(["goal", "execute", "--assisted", GOAL])
    assert exc.value.code == 2
    assert cli.main(["goal", "execute", GOAL]) == 2
    assert "ALLOW_RUN" in capsys.readouterr().err
    assert not requests


@pytest.mark.parametrize("goal", ["confidential code case42", "open Spotify", "speak aloud"])
def test_private_and_manual_goals_stay_offline(model, monkeypatch, goal):
    monkeypatch.setenv("JARVIS_HUB_LLM_ALLOW_SENSITIVE", "1")
    result = planner.assisted_preview(goal)
    assert result["source"] == "offline" and not model[0]
    assert "case42" not in json.dumps(result)


@pytest.mark.parametrize("url", ["", "http://127.0.0.1:1234/?key=unsafe", "https://example.com/v1"])
def test_refuse_unconfigured_invalid_or_remote_endpoints(model, monkeypatch, url):
    monkeypatch.setenv("JARVIS_HUB_LLM_URL", url)
    monkeypatch.setenv("JARVIS_HUB_LLM_ALLOW_REMOTE", "1")
    assert planner.assisted_preview(GOAL)["source"] == "offline" and not model[0]


def test_model_can_raise_sensitivity(model):
    _, response = model
    response.update(reply('{"version":1,"sensitive":true,"steps":[]}'))
    result = planner.assisted_preview(GOAL)
    assert result["goal"] is None and result["steps"][0]["action"] == "local_only"
    assert GOAL not in json.dumps(result)


@pytest.mark.parametrize("invalid", [
    None, [], {}, suggestion(), {**suggestion(step("a")), "version": True},
    {**suggestion(step("a")), "sensitive": 0}, {**suggestion(step("a")), "goal": "replace"},
    suggestion(*[step(f"s{i}") for i in range(6)]), suggestion(step("a"), step("a")),
    suggestion(step("a", depends_on=["b"]), step("b", depends_on=["a"])),
    suggestion(step("a", depends_on=["a"])), suggestion(step("a", depends_on=["missing"])),
    suggestion(step("a"), step("b", depends_on=["a", "a"])), suggestion(step("../bad")),
    suggestion(step("a", estimated_seconds=True)), suggestion(step("a", estimated_seconds=121)),
    suggestion(step("a", estimated_seconds=0)), suggestion(step("a", platform="fake")),
    suggestion(step("a", platform="desktop_assistant")), suggestion(step("a", capabilities=["voice"])),
    suggestion(step("a", capabilities=[{}])), suggestion(step("a", capabilities=[])),
    suggestion(step("a", capabilities=["research", "research"])), suggestion(step("a", risk="safe")),
    suggestion(step("a", action="launch")), suggestion(step("a", requires_approval=False)),
    suggestion(step("a", argv=["command"])), suggestion(step("a", description="Without approval")),
    suggestion(step("a", expected_output="x" * 513)), suggestion(step("a", completion_criterion=" ")),
    suggestion(step("a", description="secret credentials")), suggestion(step("a", expected_output="fixture-key")),
    suggestion(step("a", expected_output="line\nbreak")), suggestion(step("a", description="open Spotify")),
    suggestion(step("a", description="\x1b[31m")), suggestion(step("a", description=7)),
])
def test_untrusted_fields_fall_back_to_deterministic_graph(model, invalid):
    _, response = model
    response.update(reply(json.dumps(invalid)))
    result = planner.assisted_preview(GOAL)
    assert result["source"] == "offline" and result["steps"] == planner.plan(GOAL)["steps"]


@pytest.mark.parametrize("invalid", [
    {}, {"choices": []}, {"choices": [{"message": None}]},
    reply("not JSON"), reply("[" * 2000), reply("x" * 16_385),
    reply(json.dumps(suggestion(step("a"))).replace('"version": 1', '"version": 2, "version": 1')),
    reply("prefix " + json.dumps(suggestion(step("a")))),
])
def test_malformed_envelopes_and_duplicate_fields(model, invalid):
    _, response = model
    response.clear()
    response.update(invalid)
    assert planner.assisted_preview(GOAL)["source"] == "offline"


def test_failed_endpoint_does_not_expose_diagnostics(model, monkeypatch, capsys):
    def unavailable(*args):
        raise classifier.ClassifierError("sensitive diagnostic")

    monkeypatch.setattr(classifier, "_request", unavailable)
    assert cli.main(["goal", "plan", "--assisted", GOAL]) == 0
    captured = capsys.readouterr()
    assert "offline template" in captured.out
    assert "sensitive diagnostic" not in captured.out + captured.err


def test_response_with_tool_request_is_rejected(model):
    _, response = model
    response["choices"][0]["message"]["tool_calls"] = [{"type": "function"}]
    assert planner.assisted_preview(GOAL)["source"] == "offline"
