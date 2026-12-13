import json
import os
import sys
import time

import pytest

from jarvis_hub.cli import main
from jarvis_hub.dispatch import MAX_OUTPUT, LaunchPlan, build_plan, run_plan


def script(code, **kwargs):
    return LaunchPlan("test", "headless", argv=[sys.executable, "-c", code], **kwargs)


def test_drains_both_streams_and_marks_truncation():
    plan = script("import sys; sys.stderr.write('x'*1000000); print('a'*2000000); sys.exit(5)")
    res = run_plan(plan, timeout=5)
    assert not res.ok and len(res.output) <= MAX_OUTPUT and len(res.note) <= 2000
    assert res.note.endswith("[truncated]") and res.output.endswith("[truncated]")


def test_utf8_and_invalid_output_bytes():
    result = run_plan(script("import sys; sys.stdout.buffer.write('café'.encode() + b'\\xff')"))
    assert result.ok and result.output == "café�"


def test_child_receives_only_the_supplied_input(monkeypatch):
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    plan = script("import sys, os; print(sys.stdin.read(), os.getenv('JARVIS_HUB_ALLOW_RUN'))", stdin="test")
    assert run_plan(plan).output.strip() == "test None"


def test_freebuff_uses_absolute_directory_and_does_not_display_key(monkeypatch):
    monkeypatch.setenv("CODEBUFF_API_KEY", "synthetic-value")
    plan = build_plan("freebuff", "write code", ".")
    assert json.loads(plan.stdin)["cwd"] == os.getcwd()
    assert "synthetic-value" not in plan.describe() + repr(plan)


def test_option_like_task_stays_a_positional_argument():
    for pid in ("openjarvis", "claude_code_fcc"):
        assert build_plan(pid, "--help").argv[-2:] == ["--", "--help"]


def test_cancel_on_end_of_input(monkeypatch):
    def closed(prompt):
        raise EOFError
    monkeypatch.setattr("builtins.input", closed)
    assert main(["run", "--platform", "openjarvis", "hello"]) == 1


@pytest.mark.skipif(os.name == "nt", reason="POSIX process groups")
def test_timeout_also_stops_child_process(tmp_path):
    marker = tmp_path / "late"
    child = "import time; time.sleep(0.8); open('late', 'w').close()"
    plan = script(f"import subprocess,sys,time; subprocess.Popen([sys.executable,'-c',{child!r}]); time.sleep(8)")
    result = run_plan(plan, cwd=str(tmp_path), timeout=0.3)
    assert not result.ok and "Timed out" in result.note
    time.sleep(1)
    assert not marker.exists()


def test_missing_timeout_is_not_a_launch():
    assert "positive" in run_plan(script("pass"), timeout=0).note


def test_child_without_prompt_cannot_read_parent_input():
    import subprocess
    code = """
import sys
from jarvis_hub.dispatch import LaunchPlan, run_plan
plan = LaunchPlan("test", "headless", [sys.executable, "-c", "import sys;print(repr(sys.stdin.read()))"])
print(run_plan(plan).output.strip())
print(sys.stdin.read())
"""
    parent = subprocess.run([sys.executable, "-c", code], input="next MCP request", text=True,
                            capture_output=True, timeout=5, check=True, env=dict(os.environ, PYTHONPATH="src"))
    assert parent.stdout.splitlines() == ["''", "next MCP request"]


def test_stalled_large_input_respects_timeout():
    plan = script("import time; time.sleep(5)", stdin="x" * 2_000_000)
    assert "Timed out" in run_plan(plan, timeout=0.2).note


@pytest.mark.skipif(os.name != "posix", reason="inherited POSIX process group")
def test_timeout_after_leader_exits_with_open_descendant_pipes(tmp_path):
    child = "import time; time.sleep(0.9); open('unexpected', 'w').close()"
    parent = f"import subprocess,sys; subprocess.Popen([sys.executable,'-c',{child!r}])"
    result = run_plan(script(parent), cwd=str(tmp_path), timeout=0.3)
    assert not result.ok and "Timed out" in result.note
    time.sleep(0.6)
    assert not (tmp_path / "unexpected").exists()
