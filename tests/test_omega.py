"""Offline contracts for the explicitly configured Omega adapter."""
import json
import os
import sys

import pytest

from jarvis_hub import delegate, dispatch, ecosystem, planner, policy, preferences, router, workflow
from jarvis_hub.providers import PROVIDERS, build_plan


@pytest.fixture
def configured_omega(tmp_path, monkeypatch):
    if os.name != "posix":
        pytest.skip("Executable fixture uses POSIX shebang")
    binary = tmp_path / "omega"
    binary.write_text(f"#!{sys.executable}\nimport json, sys, os\n"
                      "print(json.dumps({'argv': sys.argv[1:], 'cwd': os.getcwd(), "
                      "'secret': os.getenv('OPENAI_API_KEY')}))\n")
    binary.chmod(0o700)
    spec = tmp_path / "agent.json"
    spec.write_text('{"id":"test"}')
    spec.chmod(0o600)  # group-writable specs are refused; do not depend on the runner umask
    monkeypatch.setenv("JARVIS_HUB_OMEGA_BINARY", str(binary))
    monkeypatch.setenv("JARVIS_HUB_OMEGA_SPEC", str(spec))
    return binary, spec


def test_disabled_without_config(tmp_path):
    assert not PROVIDERS["omega"].available()
    plan = build_plan("omega", "summarize the document", str(tmp_path))
    assert not plan.argv and not dispatch.run_plan(plan).ok


def test_explicit_argv_and_clean_environment(configured_omega, tmp_path, monkeypatch):
    binary, spec = configured_omega
    monkeypatch.setenv("OPENAI_API_KEY", "dummy-not-forwarded")
    task = 'summarize; echo "$(touch surprise)"'
    plan = build_plan("omega", task, str(tmp_path))
    assert plan.argv == [str(binary), "run", "--spec", str(spec), "--input", task, "--no-route-policy"]
    assert plan.verified is False
    result = dispatch.run_plan(plan)
    assert result.ok, result.note
    data = json.loads(result.output)
    assert data == {"argv": plan.argv[1:], "cwd": str(tmp_path.resolve()), "secret": None}
    assert not (tmp_path / "surprise").exists()


@pytest.mark.parametrize("task", ["--queued", "", "read the private API key", "a\0b"])
def test_refuse_unsuitable_input(configured_omega, tmp_path, task):
    assert build_plan("omega", task, str(tmp_path)).argv is None


def test_spec_change_invalidates_plan(configured_omega, tmp_path):
    _, spec = configured_omega
    plan = build_plan("omega", "summarize public information", str(tmp_path))
    spec.write_text('{"id":"different"}')
    result = dispatch.run_plan(plan)
    assert not result.ok and result.error_code == "invalid_configuration"


def test_config_must_be_absolute_and_non_writable(configured_omega, monkeypatch):
    _, spec = configured_omega
    monkeypatch.setenv("JARVIS_HUB_OMEGA_SPEC", "agent.json")
    assert not PROVIDERS["omega"].available()
    monkeypatch.setenv("JARVIS_HUB_OMEGA_SPEC", str(spec))
    spec.chmod(0o666)
    assert not PROVIDERS["omega"].available()


def test_manual_only(configured_omega, tmp_path, monkeypatch):
    monkeypatch.setattr(router, "default_probes", lambda: {"omega": lambda: True, "openjarvis": lambda: True})
    assert "omega" not in {s.profile.id for s in router.recommend("research", use_llm=False).ranked}
    proposal = delegate.propose("research", str(tmp_path), preferred_provider="omega", no_llm=True)
    assert proposal.action == "launch" and proposal.platform == "omega" and proposal.plan.argv
    assert "omega" not in planner._PLATFORMS
    assert "background" not in PROVIDERS["omega"].capabilities
    with pytest.raises(ValueError, match="foreground only"):
        policy.scope({"providers": ["omega"]}, [], 10)
    preferences.set_provider("omega")
    assert workflow.workflow(["research"], str(tmp_path), execute=False, as_json=False,
                             launch=lambda *a, **kw: pytest.fail("workflow ran Omega")) == 2


def test_status_changes_without_restart(configured_omega, monkeypatch):
    assert ecosystem._provider_ready("omega") == (True, True)
    monkeypatch.delenv("JARVIS_HUB_OMEGA_SPEC")
    assert ecosystem._provider_ready("omega") == (False, False)


def test_nonzero_and_empty_output(configured_omega, tmp_path):
    binary, _ = configured_omega
    for contents, expected in [("raise SystemExit(1)", "task_failure"), ("pass", "invalid_output")]:
        binary.write_text(f"#!{sys.executable}\n{contents}\n")
        plan = build_plan("omega", "research", str(tmp_path))
        result = dispatch.run_plan(plan)
        assert not result.ok and result.error_code == expected


def test_mcp_approval_gate(configured_omega, tmp_path, monkeypatch):
    from jarvis_hub.mcp_server import call_tool
    args = {"platform": "omega", "task": "research", "cwd": str(tmp_path)}
    assert call_tool("platform_run", args)["isError"]
    assert call_tool("platform_run", dict(args, confirm=True))["isError"]
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    assert call_tool("platform_run", dict(args, confirm=False))["isError"]
    result = call_tool("platform_run", dict(args, confirm=True))
    assert not result["isError"] and result["structuredContent"]["state"] == "succeeded"


def test_timeout_cancellation_and_tampered_command(configured_omega, tmp_path):
    binary, _ = configured_omega
    binary.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(10)\n")
    plan = build_plan("omega", "research", str(tmp_path))
    assert dispatch.run_plan(plan, timeout=0.1).error_code == "execution_timeout"
    plan.cancelled = lambda: True
    assert dispatch.run_plan(plan).cancelled
    plan.cancelled = None
    plan.argv[-1] = "--queued"
    assert dispatch.run_plan(plan).error_code == "invalid_configuration"
