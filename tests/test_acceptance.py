"""Owner-machine acceptance command: never silently consumes real provider quota."""
import json
import re
import sys
from pathlib import Path

from jarvis_hub import acceptance, cli
from jarvis_hub.dispatch import RunResult


def test_requires_explicit_opt_in_and_run_gate(monkeypatch, capsys):
    def forbidden(*args, **kwargs):
        raise AssertionError("A live check ran without approval")
    monkeypatch.setattr(acceptance, "check_local", forbidden)
    monkeypatch.setattr(acceptance, "check_provider", forbidden)
    monkeypatch.delenv("JARVIS_HUB_ALLOW_RUN", raising=False)
    assert cli.main(["acceptance", "--local-chat"]) == 2
    assert cli.main(["acceptance", "--local-chat", "--provider", "codex", "--approve"]) == 2
    assert cli.main(["acceptance", "--approve"]) == 2
    assert "No checks were run" in capsys.readouterr().out


def test_local_challenge_and_wrong_response(monkeypatch, capsys):
    def respond(messages, emit, stop):
        token = re.search(r"ECOSYSTEM-[0-9A-F]{16}", messages[0]["content"])[0]
        emit(token[:10])
        emit(token[10:])
        return "fixture-model"
    monkeypatch.setattr(acceptance.dashboard_chat, "stream_reply", respond)
    assert cli.main(["acceptance", "--local-chat", "--approve", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["passed"] and report["checks"][0]["model"] == "fixture-model"
    assert "ECOSYSTEM-" not in json.dumps(report)
    def wrong(messages, emit, stop):
        emit("wrong")
        return "fixture-model"
    monkeypatch.setattr(acceptance.dashboard_chat, "stream_reply", wrong)
    assert cli.main(["acceptance", "--local-chat", "--approve", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["checks"][0]["reason"] == "unexpected_response"


def test_real_dispatch_with_fixture_provider(tmp_path, monkeypatch, capsys):
    # This verifies the actual dispatch path, not an external model account.
    import os
    binary = tmp_path / "jarvis"
    binary.write_text(f"#!{sys.executable}\nimport re,sys\nprint(re.search(r'ECOSYSTEM-[0-9A-F]{{16}}',sys.argv[-1])[0])\n")
    binary.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    assert cli.main(["acceptance", "--provider", "openjarvis", "--provider", "openjarvis",
                     "--approve", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert len(report["checks"]) == 1
    assert report["checks"][0]["reason"] == "challenge_matched"
    assert "task_id" in report["checks"][0]


def test_provider_starts_only_in_fresh_directory_and_rejects_echo(monkeypatch):
    from jarvis_hub.providers import Provider
    monkeypatch.setattr(Provider, "available", lambda *args, **kwargs: True)
    visited = []
    def launch(plan, prompt, timeout, **kwargs):
        folder = Path(plan.cwd)
        assert folder.is_dir() and not list(folder.iterdir())
        assert timeout == 15 and kwargs == {"yes": True, "require_output": True}
        visited.append(folder)
        return "fixture-id", "succeeded", RunResult(True, prompt)
    row = acceptance.check_provider("openjarvis", 15, launch)
    assert row["status"] == "failed" and row["reason"] == "unexpected_response"
    assert not visited[0].exists()
