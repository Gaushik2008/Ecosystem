import io
import json

import pytest

from jarvis_hub import router
from jarvis_hub.cli import main
from jarvis_hub.mcp_server import call_tool, serve


def delegate(client, task):
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"clientInfo": {"name": client, "version": "1.0"}}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": "platform_delegate", "arguments": {"task": task}}},
    ]
    stdout = io.StringIO()
    serve(io.StringIO("\n".join(map(json.dumps, messages))), stdout)
    return json.loads(stdout.getvalue().splitlines()[-1])["result"]


def test_host_can_take_its_own_work_without_a_second_launch(monkeypatch):
    monkeypatch.setattr(router, "default_probes", lambda: {})
    jarvis = delegate("OpenJarvis", "compare several laptops")
    assert jarvis["structuredContent"]["action"] == "in_process"
    freebuff = delegate("freebuff", "write a function")
    assert freebuff["structuredContent"]["action"] == "in_process"
    assert freebuff["structuredContent"]["platform"] == "freebuff"
    unknown = delegate("other", "compare several laptops")
    assert unknown["structuredContent"]["action"] == "unavailable"
    assert "Handle this in OpenJarvis" not in unknown["content"][0]["text"]


def test_explicit_proposal_does_not_fall_back_to_an_unrelated_desktop_action(monkeypatch, capsys):
    monkeypatch.setattr(router, "default_probes", lambda: {"openjarvis": lambda: True})
    assert main(["delegate", "--json", "implement a parser"]) == 0
    decision = json.loads(capsys.readouterr().out)
    assert decision["platform"] == "openjarvis" and decision["action"] == "launch"
    assert decision["plan"]["argv"] == ["jarvis", "--quiet", "ask", "--no-context", "--persona", "none", "--tools", "file_read,file_write,apply_patch", "implement a parser"]
    assert decision["requires_confirmation"] is True


def test_plans_include_directory_without_environment_or_private_stdin(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("CODEBUFF_API_KEY", "synthetic-private")
    assert main(["plan", "--json", "--cwd", str(tmp_path), "--platform", "freebuff", "fix a bug"]) == 0
    raw = capsys.readouterr().out
    assert "synthetic-private" not in raw and "stdin" not in raw
    assert json.loads(raw)["cwd"] == str(tmp_path)


def test_manual_and_sensitive_actions_do_not_offer_a_launch(capsys):
    for task, action in [("open spotify", "handoff"), ("review confidential file example42", "local_only")]:
        assert main(["delegate", "--json", task]) == 0
        data = json.loads(capsys.readouterr().out)
        assert data["action"] == action
        assert not data["requires_confirmation"]
        assert "example42" not in json.dumps(data)


def test_disabled_classifier_is_respected_for_all_proposals(monkeypatch, capsys):
    monkeypatch.setenv("JARVIS_HUB_LLM_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setattr("jarvis_hub.classifier.classify", lambda *a: pytest.fail("unexpected LLM"))
    assert main(["delegate", "--no-llm", "open Spotify"]) == 0
    assert "keywords" in capsys.readouterr().out
    for tool in ("platform_recommend", "platform_delegate"):
        result = call_tool(tool, {"task": "open Spotify", "no_llm": True})
        assert not result["isError"] and "keywords" in result["content"][0]["text"]
        assert call_tool(tool, {"task": "open Spotify", "no_llm": 1})["isError"]


def test_incorrect_directory_cannot_be_proposed_for_launch(monkeypatch, tmp_path):
    monkeypatch.setattr(router, "default_probes", lambda: {"claude_code_fcc": lambda: True})
    result = call_tool("platform_delegate", {"task": "refactor the repo", "cwd": str(tmp_path / "missing")})
    assert result["structuredContent"]["action"] == "unavailable"
    assert "platform_run" not in result["content"][0]["text"]
