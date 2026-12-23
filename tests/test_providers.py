"""Offline contracts for the built-in adapters and their shared runner."""
import json
import os
import sys
from types import SimpleNamespace

import pytest

from jarvis_hub import dispatch, providers, stack
from jarvis_hub.dispatch import build_plan, run_plan
from jarvis_hub.profiles import DEFAULT_PROFILES
from jarvis_hub.providers import PROVIDERS


def test_registry_is_immutable_and_covers_every_profile():
    assert PROVIDERS.keys() == DEFAULT_PROFILES.keys()
    with pytest.raises(TypeError):
        PROVIDERS["extra"] = PROVIDERS["openjarvis"]


@pytest.mark.parametrize("pid", DEFAULT_PROFILES)
def test_registry_plans_match_capabilities(pid, tmp_path, monkeypatch):
    monkeypatch.setattr(stack, "probe", lambda *args: pytest.fail("planning contacted a service"))
    provider = PROVIDERS[pid]
    plan = build_plan(pid, "--option-like", str(tmp_path))
    assert provider.id == pid == plan.platform_id
    assert provider.mode == DEFAULT_PROFILES[pid].dispatch_mode == plan.mode
    assert plan.cwd == str(tmp_path)
    if provider.mode == "handoff" and pid != "desktop_assistant":
        assert provider.capabilities == {"handoff"} and plan.argv is None
        assert provider.available() is None or isinstance(provider.available(), bool)
    elif pid == "omega":
        assert plan.argv is None  # option-like input must not launch
        assert "foreground" in provider.capabilities
        assert "background" not in provider.capabilities
    elif pid == "desktop_assistant":
        assert provider.capabilities == {"handoff"} and plan.argv is None
        assert provider.available() is None
    elif pid == "review":
        # Review provider requires JARVIS_HUB_REVIEW_BINARY to be configured.
        # Without it, argv is None but capabilities include review.
        assert provider.capabilities == {"review"}
        assert plan.argv is None
        assert isinstance(provider.available(), bool)
    else:
        assert {"foreground", "timeout", "cancellation"} <= provider.capabilities
        assert plan.argv
        assert ("background" in provider.capabilities) == (
            pid == "openjarvis" and os.name == "posix" and hasattr(os, "waitid") and hasattr(os, "WNOWAIT")
        )


def test_sdk_and_interactive_readiness_are_distinct(tmp_path, monkeypatch):
    provider = PROVIDERS["freebuff"]
    monkeypatch.setattr(providers, "RUNNER", tmp_path / "index.mjs")
    monkeypatch.setattr(providers, "node_runtime", lambda: {"supported": True})
    assert provider.available(lambda name: name == "freebuff", interactive=True)
    assert not provider.available(lambda name: True)
    monkeypatch.setenv("CODEBUFF_API_KEY", "synthetic")
    assert not provider.available(lambda name: True)
    package = tmp_path / "node_modules/@codebuff/sdk/package.json"
    package.parent.mkdir(parents=True)
    package.write_text("{}")
    assert provider.available(lambda name: name == "node")
    assert not provider.available(lambda name: False)
    monkeypatch.setattr(providers, "node_runtime", lambda: {"supported": False, "major": 12})
    assert not provider.available(lambda name: name == "node")


def test_fcc_requires_both_binaries_and_a_healthy_proxy(monkeypatch):
    provider = PROVIDERS["claude_code_fcc"]
    calls = []
    monkeypatch.setattr(stack, "healthy", lambda url, timeout: calls.append(timeout) or False)
    assert not provider.available(lambda name: name == "fcc-claude")
    assert calls == []
    assert not provider.available(lambda name: True)
    assert calls == [1.0]


def test_node_runtime_reports_unsupported_old_versions(monkeypatch):
    assert providers.parse_node_major("v22.16.0") == 22
    assert providers.parse_node_major("v12.22.9") == 12
    assert providers.parse_node_major("not-a-version") is None
    monkeypatch.setattr(providers.shutil, "which", lambda name: "/usr/bin/node")
    monkeypatch.setattr(providers.subprocess, "run",
                        lambda *a, **kw: SimpleNamespace(returncode=0, stdout="v12.22.9\n", stderr=""))
    old = providers.node_runtime()
    assert old["installed"] and not old["supported"] and old["major"] == 12
    assert "Node >= 18" in old["detail"]
    monkeypatch.setattr(providers.subprocess, "run",
                        lambda *a, **kw: SimpleNamespace(returncode=0, stdout="v22.16.0\n", stderr=""))
    current = providers.node_runtime()
    assert current["supported"] and current["major"] == 22 and "Node >=" not in current["detail"]
    monkeypatch.setattr(providers.shutil, "which", lambda name: None)
    missing = providers.node_runtime()
    assert not missing["installed"] and not missing["supported"]


@pytest.mark.parametrize("pid", ["unknown", "desktop_assistant", "review"])
def test_manual_handoff_never_starts_a_process(pid, monkeypatch):
    monkeypatch.setattr(dispatch.subprocess, "Popen", lambda *a, **kw: pytest.fail("unexpected launch"))
    plan = build_plan(pid, "launch desktop")
    assert run_plan(plan).error_code == "unsupported_capability"
    plan.argv = [sys.executable, "-V"]
    assert run_plan(plan).error_code == "unsupported_capability"
    if pid == "desktop_assistant":
        plan.mode = "headless"
        assert run_plan(plan).error_code == "unsupported_capability"


@pytest.mark.parametrize("pid", ["openjarvis", "claude_code_fcc", "freebuff"])
def test_provider_round_trip_with_offline_process(pid, tmp_path, monkeypatch):
    monkeypatch.setenv("CODEBUFF_API_KEY", "synthetic")
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    monkeypatch.setattr(dispatch, "node_runtime", lambda: {"supported": True})
    task = "--untrusted $(text)"
    plan = build_plan(pid, task, str(tmp_path))
    # Replace only the executable with a local process that observes the contract.
    fixture = """
import sys, json, os
print(json.dumps([sys.argv[1:], sys.stdin.read(), os.getcwd(),
                  'CODEBUFF_API_KEY' in os.environ, 'JARVIS_HUB_ALLOW_RUN' in os.environ]))
"""
    plan.argv[:1] = [sys.executable, "-c", fixture]
    result = run_plan(plan, timeout=5)
    assert result.ok and result.error_code is None
    assert result.duration_ms >= 0 and result.exit_code == 0
    argv, stdin, cwd, has_key, has_gate = json.loads(result.output)
    assert os.path.samefile(cwd, tmp_path) and not has_gate
    assert has_key == (pid == "freebuff")
    if pid == "freebuff":
        assert argv == [str(providers.RUNNER)]
        assert json.loads(stdin) == {"prompt": task, "cwd": str(tmp_path)}
    else:
        assert argv == (["--quiet", "ask", "--no-context", "--persona", "none", "--tools", "file_read,file_write,apply_patch", "--", task] if pid == "openjarvis" else ["-p", "--", task])
        assert stdin == ""


@pytest.mark.parametrize("value", [None, True, 0, -1, float("nan"), float("inf"), 10**500])
def test_invalid_timeout_refused_before_launch(value, monkeypatch):
    monkeypatch.setattr(dispatch.subprocess, "Popen", lambda *a, **kw: pytest.fail("unexpected launch"))
    result = run_plan(build_plan("openjarvis", "test"), timeout=value)
    assert result.error_code == "invalid_configuration"
    assert result.exit_code is None


def test_provider_text_cannot_change_failure_class():
    plan = build_plan("openjarvis", "test")
    plan.argv = [sys.executable, "-c", "import sys; sys.stderr.write('rate_limited'); sys.exit(7)"]
    result = run_plan(plan, timeout=5)
    assert not result.ok and result.error_code == "task_failure"
    assert result.exit_code == 7 and result.note == "rate_limited"


def test_unavailable_cancelled_and_timed_out_are_distinct(monkeypatch):
    plan = build_plan("openjarvis", "test")
    monkeypatch.setenv("PATH", "")
    plan.argv[0] = "not-an-installed-executable-235198"
    assert run_plan(plan).error_code == "provider_unavailable"
    plan.argv = [sys.executable, "-c", "import time; time.sleep(10)"]
    plan.cancelled = lambda: True
    result = run_plan(plan)
    assert result.cancelled and result.error_code == "cancelled"
    plan.cancelled = None
    assert run_plan(plan, timeout=0.05).error_code == "execution_timeout"


def test_manual_website_and_remote_ollama_do_not_probe(monkeypatch):
    from jarvis_hub import ecosystem
    monkeypatch.setattr(providers.subprocess, "run", lambda *a, **kw: pytest.fail("manual site probed"))
    assert PROVIDERS["claude_website"].available() is None
    monkeypatch.setattr(ecosystem, "_openjarvis_config", lambda: {
        "engine": "ollama", "host": "https://example.com", "default_model": "fixture"})
    monkeypatch.setattr(stack, "healthy", lambda *a, **kw: pytest.fail("remote model probed"))
    assert PROVIDERS["ollama"].available() is False


def test_codex_detects_cli_not_python_sdk_and_does_not_claim_model(monkeypatch):
    assert PROVIDERS["codex"].available(lambda name: name == "codex")
    assert not PROVIDERS["codex"].available(lambda _: False)
    monkeypatch.setattr(providers, "_selected_model", lambda: "qwen-local")
    plan = build_plan("codex", "Review tests")
    assert plan.argv == ["codex", "exec", "--ignore-user-config",
                         "--config", 'approval_policy="never"',
                         "--sandbox", "workspace-write", "--skip-git-repo-check", "Review tests"]
    assert "qwen-local" not in plan.instructions and not plan.verified


def test_freebuff_refuses_old_node_before_launch(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEBUFF_API_KEY", "synthetic")
    monkeypatch.setattr(dispatch, "node_runtime", lambda: {"supported": False, "major": 12})
    monkeypatch.setattr(dispatch.subprocess, "Popen", lambda *a, **kw: pytest.fail("unexpected launch"))
    plan = build_plan("freebuff", "test", str(tmp_path))
    result = run_plan(plan)
    assert not result.ok and result.error_code == "provider_unavailable"


def test_openjarvis_config_is_escaped_private_and_launch_scoped(tmp_path, monkeypatch):
    try:
        import tomllib
    except ModuleNotFoundError:  # Python 3.10
        import tomli as tomllib
    from pathlib import Path
    from jarvis_hub import dashboard_chat
    workspace = tmp_path / 'a "quoted" workspace'
    workspace.mkdir()
    monkeypatch.setattr(dashboard_chat, "local_ollama", lambda: ("http://127.0.0.1:11434", "fixture"))
    monkeypatch.setattr(providers, "_selected_model", lambda: None)
    plan = providers._openjarvis_plan("check", str(workspace))
    payload = plan.env_extra[providers.OPENJARVIS_CONFIG_PAYLOAD]
    assert tomllib.loads(payload)["security"]["allowed_dirs"] == [str(workspace)]
    with dispatch.launch_environment(plan.env_extra) as env:
        path = Path(env["OPENJARVIS_CONFIG"])
        assert providers.OPENJARVIS_CONFIG_PAYLOAD not in env
        assert path.read_text() == payload
        if os.name == "posix":
            assert path.stat().st_mode & 0o777 == 0o600
            assert path.parent.stat().st_mode & 0o777 == 0o700
        with dispatch.launch_environment(plan.env_extra) as other:
            assert other["OPENJARVIS_CONFIG"] != str(path)
    assert not path.exists()
    with pytest.raises(ValueError):
        providers._isolated_openjarvis_config(str(workspace), "fixture:cloud")
