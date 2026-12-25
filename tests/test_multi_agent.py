"""Bounded multi-agent collaboration contracts."""
from pathlib import Path

from jarvis_hub import multi_agent
from jarvis_hub.dispatch import RunResult


def test_execution_requires_verified_launcher():
    plan = multi_agent.create_collaboration_plan("fix a python bug and update documentation")
    result = multi_agent.execute_collaboration(plan)
    assert result.status == "unsupported"
    assert all(task.status == "pending" for task in plan.subtasks)
    assert "Not executed" in result.synthesis
    assert result.agents_used == []


def test_execution_uses_launch_results_in_dependency_order():
    plan = multi_agent.create_collaboration_plan("fix a python bug")
    calls = []

    def launch(role_id, task_text, cwd):
        calls.append(role_id)
        return RunResult(True, f"{role_id} done", exit_code=0)

    result = multi_agent.execute_collaboration(plan, launch=launch, cwd=".")
    assert result.status == "succeeded"
    assert calls[0] == "planner"
    assert all(task.status == "succeeded" for task in plan.subtasks)
    assert result.handoffs


def test_launch_failure_blocks_dependents():
    plan = multi_agent.create_collaboration_plan("fix a python bug")

    def launch(role_id, task_text, cwd):
        if role_id == "planner":
            return RunResult(False, "", "denied", error_code="permission_denied")
        return RunResult(True, "ok", exit_code=0)

    result = multi_agent.execute_collaboration(plan, launch=launch)
    assert result.status == "failed"
    by_role = {task.role_id: task for task in plan.subtasks}
    assert by_role["planner"].status == "failed"
    assert by_role["planner"].error == "permission_denied"
    assert by_role["developer"].status == "skipped"
    assert by_role["tester"].status == "skipped"


def test_engine_requires_gate_and_fresh_artifact_dir(tmp_path, monkeypatch):
    import pytest
    plan = multi_agent.create_collaboration_plan("Implement a Python function with tests")
    monkeypatch.delenv("JARVIS_HUB_ALLOW_RUN", raising=False)
    with pytest.raises(ValueError, match="JARVIS_HUB_ALLOW_RUN"):
        multi_agent.execute_collaboration(
            plan, execute=True, platform="openjarvis", cwd=str(tmp_path), artifact_dir="evidence")
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    with pytest.raises(ValueError, match="artifact-dir"):
        multi_agent.execute_collaboration(plan, execute=True, platform="openjarvis", cwd=str(tmp_path))


def test_engine_detects_dependency_cycle():
    plan = multi_agent.create_collaboration_plan("Implement a Python function with tests")
    plan.subtasks[0].depends_on = [plan.subtasks[1].task_id]
    plan.subtasks[1].depends_on = [plan.subtasks[0].task_id]
    assert any("cycle" in issue.lower() for issue in multi_agent.validate_plan(plan))


def test_engine_workflow_real_cli_artifacts_and_handoff(tmp_path):
    import contextlib, io, os, sys
    from unittest.mock import patch
    from jarvis_hub import checkpoints, cli

    p = Path(tmp_path)
    bindir = p / "bin"
    bindir.mkdir()
    exe = bindir / "jarvis"
    exe.write_text(f"#!{sys.executable}\n" + r"""import pathlib, re, sys
task = sys.argv[-1]
assert "--quiet" in sys.argv
match = re.search(r"relative workspace path: (\S+)", task)
assert match, task[-300:]
dest = pathlib.Path(match[1])
if not dest.name.startswith("01-"):
    assert "<untrusted_dependency_artifact" in task, "missing verified dependency handoff"
    assert "verified stage " in task
dest.parent.mkdir(parents=True, exist_ok=True)
dest.write_text("# Evidence\nverified stage " + dest.name + "\n")
print("stage complete")
""")
    exe.chmod(0o700)
    workspace = p / "work"
    workspace.mkdir()
    args = ("multi-agent", "run", "Implement a Python function with tests",
            "--platform", "openjarvis", "--cwd", str(workspace),
            "--artifact-dir", "evidence", "--execute", "--json")
    env = {"PATH": str(bindir) + os.pathsep + os.environ["PATH"],
           "JARVIS_HUB_HOME": str(p / "state"), "JARVIS_HUB_ALLOW_RUN": "1"}
    with patch.dict(os.environ, env), patch("builtins.input", side_effect=["y"] * 4) as approval:
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(list(args))
        assert code == 0
        assert approval.call_count == 4
        report = __import__("json").loads(out.getvalue())
        assert [step["status"] for step in report["steps"]] == ["succeeded"] * 4
        evidence = sorted((workspace / "evidence").glob("*.md"))
        assert len(evidence) == 4
        assert checkpoints.public_rows(report["workflow_id"])[0]["state"] == "succeeded"
        again = cli.main(list(args))  # existing evidence is never overwritten
        assert again == 1


def test_engine_workflow_denial_stops_dependents(tmp_path):
    import contextlib, io, os, sys
    from unittest.mock import patch
    from jarvis_hub import cli

    p = Path(tmp_path)
    bindir = p / "bin"
    bindir.mkdir()
    exe = bindir / "jarvis"
    exe.write_text(f"#!{sys.executable}\n" + r"""import pathlib, re, sys
match = re.search(r"relative workspace path: (\S+)", sys.argv[-1])
dest = pathlib.Path(match[1])
dest.parent.mkdir(parents=True, exist_ok=True)
dest.write_text("stage")
print("stage complete")
""")
    exe.chmod(0o700)
    workspace = p / "work"
    workspace.mkdir()
    args = ("multi-agent", "run", "Implement a Python function with tests",
            "--platform", "openjarvis", "--cwd", str(workspace),
            "--artifact-dir", "evidence", "--execute", "--json")
    env = {"PATH": str(bindir) + os.pathsep + os.environ["PATH"],
           "JARVIS_HUB_HOME": str(p / "state"), "JARVIS_HUB_ALLOW_RUN": "1"}
    with patch.dict(os.environ, env), patch("builtins.input", side_effect=["y", "n"]) as approval:
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(list(args))
    assert code == 1
    assert approval.call_count == 2
    report = __import__("json").loads(out.getvalue())
    assert [step["status"] for step in report["steps"]] == ["succeeded", "cancelled", "skipped", "skipped"]
    assert len(list((workspace / "evidence").glob("*.md"))) == 1
