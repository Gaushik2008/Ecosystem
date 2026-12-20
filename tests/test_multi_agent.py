"""Bounded multi-agent collaboration contracts."""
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
