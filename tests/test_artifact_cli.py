import hashlib
import json
import os

import pytest

from jarvis_hub import cli, db, metrics, router

pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX artifact checks")


@pytest.fixture
def provider(tmp_path, monkeypatch):
    binary = tmp_path / "jarvis"
    binary.write_text("#!/bin/sh\nprintf deliverable > result.txt\n")
    binary.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    monkeypatch.setattr(router, "default_probes", lambda: {"openjarvis": lambda: True})
    monkeypatch.setattr("jarvis_hub.delegate.sdk_ready", lambda: False)
    return ["--platform", "openjarvis", "--cwd", str(tmp_path), "--expect-artifact", "result.txt", "implement tests"]


def test_cli_verification_and_private_history(provider, capsys):
    assert cli.main(["plan", "--json", *provider]) == 0
    assert json.loads(capsys.readouterr().out)["expected_artifact"] == "result.txt"
    assert cli.main(["run", "--yes", *provider]) == 0
    assert cli.main(["run", "--yes", *provider]) == 1
    capsys.readouterr()
    assert cli.main(["tasks", "list", "--json"]) == 0
    raw = capsys.readouterr().out
    assert "approval_digest" not in raw and "result.txt" not in raw
    assert [row["state"] for row in json.loads(raw)] == ["failed", "succeeded"]
    with db.connect(read_only=True) as conn:
        rows = conn.execute("SELECT detail_json FROM runtime_events WHERE category='verification' ORDER BY id")
        first, second = [json.loads(row[0]) for row in rows]
        assert first["sha256"] == hashlib.sha256(b"deliverable").hexdigest()
        assert second == {"status": "failed", "reason": "unchanged"}
    assert metrics.snapshot()["verification"] == {"passed": 1, "failed": 1}


def test_workflow_binds_artifact_checks_and_blocks_dependents(provider, tmp_path, capsys):
    path = tmp_path / "policy.json"
    cwd = str(tmp_path.resolve())
    config = dict(version=2, max_workers=2, provider_limit=2, max_steps=2, max_seconds=240,
                  max_retries=0, providers=["openjarvis"], categories=["coding"],
                  directories=[cwd], network="allow", sensitivity="public", fallback=False,
                  workspaces=[cwd, cwd], priorities=[0, 0], artifacts=["absent", None])
    path.write_text(json.dumps(config))
    args = ["workflow", "--json", "--policy", str(path), "implement tests", "implement code"]
    assert cli.main(args) == 0
    approval = json.loads(capsys.readouterr().out)["approval_scope"]
    path.write_text(json.dumps(dict(config, artifacts=[None, None])))
    assert cli.main(args + ["--execute", "--approve-scope", approval]) == 2
    assert not (tmp_path / "result.txt").exists()
    path.write_text(json.dumps(config))
    assert cli.main(args + ["--execute", "--approve-scope", approval]) == 1
    report = json.loads(capsys.readouterr().out)
    assert [step["status"] for step in report["steps"]] == ["failed", "blocked"]


def test_invalid_artifact_never_starts_provider(provider, tmp_path):
    provider[-2] = "../outside"
    assert cli.main(["run", "--yes", *provider]) == 2
    assert not (tmp_path / "result.txt").exists()
