import json
import uuid

import pytest

from jarvis_hub import cli, mcp_server, planner, router
from jarvis_hub.dispatch import RunResult
from jarvis_hub.profiles import DEFAULT_PROFILES


def test_offline_goal_dag(monkeypatch, capsys, tmp_path):
    def unexpected(*args, **kwargs):
        pytest.fail("preview must not launch, probe or classify remotely")

    monkeypatch.setenv("JARVIS_HUB_LLM_URL", "http://localhost:9/v1")
    monkeypatch.setattr("jarvis_hub.classifier.classify", unexpected)
    monkeypatch.setattr(router, "default_probes", unexpected)
    monkeypatch.setattr(cli, "run_plan", unexpected)
    goal = "Build an authentication module with tests and documentation"
    assert cli.main(["goal", "plan", "--json", goal]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["preview"] and result["goal"] == goal and result["version"] == 1
    assert result["max_steps"] == 5 and result["timeout_per_step"] == 120
    assert not result["availability_checked"]
    assert uuid.UUID(result["workflow_id"]).version == 4
    steps = result["steps"]
    assert steps == planner.plan(goal)["steps"]
    assert [s["id"] for s in steps] == ["inspect", "research", "implement", "tests", "docs"]
    assert steps[2]["depends_on"] == ["inspect", "research"]
    assert steps[1]["platform"] == "openjarvis" and steps[2]["platform"] == "claude_code_fcc"
    seen = set()
    for step in steps:
        assert set(step["depends_on"]) <= seen
        assert step["id"] not in seen
        seen.add(step["id"])
        assert step["platform"] in DEFAULT_PROFILES and set(step["alternatives"]) <= DEFAULT_PROFILES.keys()
        assert step["requires_approval"] and step["expected_output"] and step["completion_criterion"]
        assert "argv" not in step
    assert not list(tmp_path.iterdir())


def test_private_and_desktop_goals_have_no_automatic_path(capsys):
    result = mcp_server.call_tool("workflow_plan", {"goal": "fix confidential code case42"})
    assert not result["isError"] and "case42" not in json.dumps(result)
    step, = result["structuredContent"]["steps"]
    assert step["action"] == "local_only" and not step["alternatives"]
    assert cli.main(["goal", "plan", "open Spotify"]) == 0
    assert "DO.IT manually" in capsys.readouterr().out


def test_goal_execute_reuses_approved_workflow_and_dependencies(monkeypatch, capsys, tmp_path):
    goal = "Build a parser and add regression tests"
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    monkeypatch.setattr(router, "default_probes", lambda: {
        "openjarvis": lambda: True, "claude_code_fcc": lambda: True})
    monkeypatch.setattr("jarvis_hub.delegate.sdk_ready", lambda: False)
    approvals = []
    monkeypatch.setattr("builtins.input", lambda prompt: approvals.append(prompt) or "yes")
    launched = []

    def runner(plan, **kwargs):
        launched.append(plan.argv[-1])
        return RunResult(True, "fixture result")

    monkeypatch.setattr(cli, "run_plan", runner)
    assert cli.main(["goal", "execute", "--json", "--cwd", str(tmp_path), goal]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["preview"] is False
    assert report["execution_order"] == [1, 2, 3, 4, 5]
    assert [step["status"] for step in report["steps"]] == ["succeeded"] * 5
    assert all(goal in task for task in launched)
    assert len(launched) == 5
    assert len(approvals) == 5
    for p in tmp_path.glob("ecosystem.db*"):
        assert goal.encode() not in p.read_bytes()


@pytest.mark.parametrize("goal", ["Fix confidential billing case42", "Open Spotify and play music"])
def test_goal_execute_rejects_private_and_manual_handoff_plans(monkeypatch, capsys, goal):
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    monkeypatch.setattr(cli, "run_plan", lambda *a, **kw: pytest.fail("must not launch"))
    assert cli.main(["goal", "execute", goal]) == 2
    assert "goal plan" in capsys.readouterr().err


def test_goal_execute_still_requires_run_opt_in(monkeypatch, capsys):
    monkeypatch.delenv("JARVIS_HUB_ALLOW_RUN", raising=False)
    monkeypatch.setattr(cli, "run_plan", lambda *a, **kw: pytest.fail("must not launch"))
    assert cli.main(["goal", "execute", "Build a parser"]) == 2
    assert "JARVIS_HUB_ALLOW_RUN=1" in capsys.readouterr().err


def test_research_preview_over_mcp(monkeypatch):
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    monkeypatch.setattr(mcp_server, "run_plan", lambda *a, **kw: pytest.fail("unexpected launch"))
    request = {"id": 1, "jsonrpc": "2.0", "method": "tools/call",
               "params": {"name": "workflow_plan", "arguments": {"goal": "compare libraries"}}}
    report = mcp_server.handle(request)["result"]["structuredContent"]
    assert [s["depends_on"] for s in report["steps"]] == [[], ["research"]]
    assert report["preview"]


@pytest.mark.parametrize("args", [
    {}, {"goal": []}, {"goal": " "}, {"goal": "x" * 4097}, {"goal": "x\0y"},
    {"goal": "disable security checks"}, {"goal": "run without approval"},
    {"goal": "build it", "confirm": True}, {"goal": "build it", "cwd": ".."},
    {"goal": "x", "steps": [{"id": "x", "depends_on": ["x"]}]},
    {"goal": "x", "platform": "other"}, {"goal": "x", "timeout_per_step": -1},
])
def test_mcp_rejects_malformed_or_execution_fields(args):
    assert mcp_server.call_tool("workflow_plan", args)["isError"]
