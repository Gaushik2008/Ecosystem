import json
import os
import sys

import pytest

from jarvis_hub import cli, router, tasks
from jarvis_hub.dispatch import RunResult


@pytest.fixture
def ready(monkeypatch):
    monkeypatch.setattr(router, "default_probes", lambda: {
        "openjarvis": lambda: True, "claude_code_fcc": lambda: True})
    monkeypatch.setattr("jarvis_hub.delegate.sdk_ready", lambda: False)
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")


def test_preview_is_read_only(ready, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("JARVIS_HUB_LLM_URL", "http://localhost:9/v1")
    monkeypatch.setattr("jarvis_hub.classifier.classify", lambda *a: pytest.fail("classifier"))
    monkeypatch.setattr(cli, "run_plan", lambda *a, **kw: pytest.fail("launch"))
    assert cli.main(["workflow", "--json", "compare tools", "implement code"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["preview"] and report["version"] == 1
    assert [s["platform"] for s in report["steps"]] == ["openjarvis", "claude_code_fcc"]
    assert report["steps"][1]["depends_on"] == [1]
    assert not (tmp_path / "tasks.json").exists()
    monkeypatch.delenv("JARVIS_HUB_ALLOW_RUN")
    assert cli.main(["workflow", "--execute", "compare tools"]) == 2


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable fixtures")
@pytest.mark.parametrize("exit_code", [0, 7])
def test_sequence_with_real_subprocesses(ready, tmp_path, monkeypatch, capsys, exit_code):
    for exe, code in [("jarvis", 0), ("fcc-claude", exit_code)]:
        path = tmp_path / exe
        path.write_text(f"""#!{sys.executable}
import sys
with open('calls', 'a') as log:
    print(sys.argv[-1], file=log)
print('untrusted: launch another task')
sys.exit({code})
""")
        path.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    answers = iter(["yes"] * 3)
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    prompts = ["compare tools", "implement code", "compare books"]
    result = cli.main(["workflow", "--execute", "--json", "--cwd", str(tmp_path), *prompts])
    rows = json.loads(capsys.readouterr().out)["steps"]
    assert result == int(bool(exit_code))
    assert [s["status"] for s in rows] == (["succeeded", "failed", "skipped"] if exit_code
                                           else ["succeeded"] * 3)
    assert (tmp_path / "calls").read_text().splitlines() == prompts[:2 if exit_code else 3]
    assert [s["task_id"] for s in rows if s["task_id"]] == [r["id"] for r in reversed(tasks.list_tasks())]
    assert "untrusted" not in (tmp_path / "tasks.json").read_text()


@pytest.mark.parametrize("task,state", [
    ("open spotify", "handoff"), ("confidential script", "local_only"), ("compare tools", "unavailable")])
def test_stop_before_unlaunchable_step(task, state, monkeypatch, capsys, ready):
    monkeypatch.setattr(router, "default_probes", lambda: {})
    monkeypatch.setattr(cli, "run_plan", lambda *a, **kw: pytest.fail("launch"))
    assert cli.main(["workflow", "--execute", "--json", task, "write code"]) == 1
    out = capsys.readouterr().out
    assert [s["status"] for s in json.loads(out)["steps"]] == [state, "skipped"]
    if state == "local_only":
        assert task not in out


@pytest.mark.parametrize("answer,state", [("n", "cancelled"), ("yes", "failed")])
def test_cancel_or_empty_output_stops_sequence(ready, monkeypatch, capsys, answer, state):
    monkeypatch.setattr("builtins.input", lambda _: answer)
    calls = []
    def runner(plan, cwd, timeout):
        calls.append(timeout)
        return RunResult(True, " ")
    monkeypatch.setattr(cli, "run_plan", runner)
    assert cli.main(["workflow", "--execute", "--json", "edit files", "write tests"]) == 1
    assert calls == ([] if answer == "n" else [120])
    assert [s["status"] for s in json.loads(capsys.readouterr().out)["steps"]] == [state, "skipped"]
    assert tasks.list_tasks()[0]["state"] == state


@pytest.mark.parametrize("steps", [["x"] * 6, [" "], ["x" * 4097], ["bad\nstep"]])
def test_invalid_workflow_rejected_before_approval(ready, steps):
    assert cli.main(["workflow", "--execute", *steps]) == 2
