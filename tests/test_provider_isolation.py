"""Exercise real child processes without installing or contacting providers."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from jarvis_hub import providers, worker
from jarvis_hub.dispatch import run_plan


tomllib = pytest.importorskip("tomllib")  # runtime supports 3.10; parser only used in tests


def test_planning_is_read_only_and_escaped(tmp_path, monkeypatch):
    workspace = tmp_path / "project's \\ unicode 😃"
    workspace.mkdir()
    def fail(*args, **kwargs):
        pytest.fail("Planning created a temporary file")
    monkeypatch.setattr(providers.tempfile, "TemporaryDirectory", fail)
    plan = providers.build_plan("openjarvis", "test", str(workspace))
    cfg = tomllib.loads(plan.isolated_config)
    assert cfg["security"]["allowed_dirs"] == [str(workspace)]
    assert cfg["tools"]["enabled"] == ["file_read", "file_write", "apply_patch"]
    assert cfg["tools"]["mcp"]["enabled"] is False
    assert cfg["skills"]["enabled"] is False
    assert "isolated_config" not in plan.to_dict()
    assert plan.private_binding() == providers.build_plan("openjarvis", "test", str(workspace)).private_binding()


def test_launch_config_private_unique_and_cleaned(tmp_path):
    plan = providers.build_plan("openjarvis", "test", str(tmp_path))
    with providers.launch_environment(plan, str(tmp_path)) as a:
        first = Path(a["OPENJARVIS_CONFIG"])
        with providers.launch_environment(plan, str(tmp_path)) as b:
            second = Path(b["OPENJARVIS_CONFIG"])
            assert first != second
            assert first.read_text() == second.read_text()
            if os.name == "posix":
                assert first.stat().st_mode & 0o777 == 0o600
                assert first.parent.stat().st_mode & 0o777 == 0o700
        assert not second.exists()
    assert not first.exists()


def test_foreground_config_removed_after_process_exit(tmp_path):
    plan = providers.build_plan("openjarvis", "test", str(tmp_path))
    plan.argv = [sys.executable, "-c", "import os,pathlib; p=pathlib.Path(os.environ['OPENJARVIS_CONFIG']); print(p); print(p.read_text())"]
    result = run_plan(plan, timeout=5)
    assert result.ok, result.note
    path, content = result.output.split("\n", 1)
    assert tomllib.loads(content)["security"]["allowed_dirs"] == [str(tmp_path)]
    assert not Path(path).exists()
    other = tmp_path / "other"
    other.mkdir()
    assert run_plan(plan, str(other), timeout=5).error_code == "invalid_configuration"


@pytest.mark.skipif(os.name != "posix", reason="POSIX background worker")
def test_background_worker_uses_private_config(tmp_path, monkeypatch):
    binary = tmp_path / "jarvis"
    binary.write_text(f"""#!{sys.executable}
import pathlib, os, json
p=pathlib.Path(os.environ['OPENJARVIS_CONFIG'])
pathlib.Path('observed.json').write_text(json.dumps([str(p), p.read_text()]))
""")
    binary.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    request = dict(approve=True, platform="openjarvis", cwd=str(tmp_path), task="test", timeout=5)
    request["binding"] = worker.validate(request)[1]
    with subprocess.Popen([sys.executable, "-m", "jarvis_hub.worker"], stdin=subprocess.PIPE) as proc:
        proc.stdin.write(json.dumps(request).encode() + b"\n")
        proc.stdin.flush()
        assert proc.wait(timeout=10) == 0
    path, content = json.loads((tmp_path / "observed.json").read_text())
    assert tomllib.loads(content)["security"]["allowed_dirs"] == [str(tmp_path)]
    assert not Path(path).exists()
    # A config edit must invalidate a queued approval.
    Path(os.environ["OPENJARVIS_CONFIG"]).write_text('[intelligence]\ndefault_model = "different"\n')
    assert worker.validate(request)[1] != request["binding"]


def test_omega_config_is_bound_and_rechecked(tmp_path, monkeypatch):
    binary = tmp_path / "omega"
    binary.write_text(f"#!{sys.executable}\nprint('fixture')\n")
    binary.chmod(0o700)
    spec = tmp_path / "agent.json"
    spec.write_text("{}")
    spec.chmod(0o600)  # group-writable specs are refused; do not depend on the runner umask
    monkeypatch.setenv("JARVIS_HUB_OMEGA_BINARY", str(binary))
    monkeypatch.setenv("JARVIS_HUB_OMEGA_SPEC", str(spec))
    plan = providers.build_plan("omega", "summarize project", str(tmp_path))
    assert providers.omega_plan_current(plan)
    spec.write_text('{"changed": true}')
    assert not providers.omega_plan_current(plan)
    assert run_plan(plan, timeout=5).error_code == "invalid_configuration"


def test_local_api_approval_scope_binds_private_configuration(tmp_path):
    from jarvis_hub.dashboard_sessions import Sessions
    from jarvis_hub.local_api import LocalApi
    api = LocalApi(Sessions())
    payload = {"platform": "openjarvis", "task": "test", "cwd": str(tmp_path)}
    try:
        first = api.create_task_approval(payload)
        Path(os.environ["OPENJARVIS_CONFIG"]).write_text('[intelligence]\ndefault_model = "second-model"\n')
        second = api.create_task_approval(payload)
        assert first["scope"] == second["scope"]
        assert first["scope_digest"] != second["scope_digest"]
        assert "second-model" not in json.dumps(second)
    finally:
        api.close()
