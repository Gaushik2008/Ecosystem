import json

import pytest

from jarvis_hub import checkpoints, cli, router
from jarvis_hub.dispatch import RunResult

STEPS = ["compare parser tools", "implement code"]


@pytest.fixture
def calls(monkeypatch):
    monkeypatch.setattr(router, "default_probes", lambda: {"openjarvis": lambda: True})
    monkeypatch.setattr("jarvis_hub.delegate.sdk_ready", lambda: False)
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    seen = []

    def runner(plan, **kwargs):
        seen.append(plan.argv[-1])
        return RunResult(True, "provider response")

    monkeypatch.setattr(cli, "run_plan", runner)
    return seen


def run(capsys, code):
    assert cli.main(["workflow", "--execute", "--json", *STEPS]) == code
    return json.loads(capsys.readouterr().out)["workflow_id"]


def test_resume_requires_original_inputs_and_fresh_consent(calls, capsys, monkeypatch, tmp_path):
    answers = iter(["yes", "no", "yes"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    wid = run(capsys, 1)
    assert calls == STEPS[:1]
    assert cli.main(["workflows", "list", "--json"]) == 0
    raw = capsys.readouterr().out
    row, = json.loads(raw)
    assert row["id"] == wid and row["state"] == "cancelled"
    assert row["steps"][1]["depends_on"] == [1]
    assert "binding" not in raw
    for p in tmp_path.glob("ecosystem.db*"):
        data = p.read_bytes()
        assert all(x.encode() not in data for x in [*STEPS, "provider response", "argv", "cwd"])
    resume = ["workflows", "resume", wid]
    assert cli.main([*resume, *STEPS, "--cwd", str(tmp_path)]) == 1
    assert cli.main([*resume, *reversed(STEPS)]) == 1
    monkeypatch.delenv("JARVIS_HUB_ALLOW_RUN")
    assert cli.main([*resume, *STEPS]) == 2
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    assert cli.main([*resume, *STEPS]) == 0
    assert cli.main([*resume, *STEPS]) == 1
    assert calls == STEPS
    capsys.readouterr()
    assert cli.main(["workflows", "show", wid, "--json"]) == 0
    complete = json.loads(capsys.readouterr().out)
    assert complete["state"] == "succeeded"
    assert complete["steps"][0] == row["steps"][0]
    assert all(s["task_id"] and s["finished_at"] and s["started_at"] for s in complete["steps"])


def test_resume_rejects_changed_dependency_graph(calls, monkeypatch, capsys, tmp_path):
    answers = iter(["yes", "no"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert cli.main(["workflow", "--execute", "--json", "--cwd", str(tmp_path),
                     "--depends-on", "1=2", *STEPS]) == 1
    report = json.loads(capsys.readouterr().out)
    wid = report["workflow_id"]
    assert [step["status"] for step in report["steps"]] == ["cancelled", "succeeded"]
    assert report["steps"][0]["depends_on"] == [2]
    assert cli.main(["workflows", "resume", wid, *STEPS, "--cwd", str(tmp_path)]) == 1
    assert calls == ["implement code"]


def test_cancel_during_approval_prevents_launch(calls, monkeypatch):
    def approval(_):
        with checkpoints._store() as (rows, _):
            wid = rows[0]["id"]
        assert cli.main(["workflows", "resume", wid, *STEPS]) == 1
        for _ in range(2):
            assert cli.main(["workflows", "cancel", wid]) == 0
        return "yes"

    monkeypatch.setattr("builtins.input", approval)
    assert cli.main(["workflow", "--execute", *STEPS]) == 1
    assert calls == []
    with checkpoints._store() as (rows, _):
        assert rows[0]["state"] == "cancelled"


def test_cancel_running_workflow_requests_active_task_cancellation(calls, monkeypatch, capsys):
    from jarvis_hub import tasks
    previous = tasks.request_cancel
    requested = []

    def run_and_cancel(plan, **kwargs):
        with checkpoints._store() as (rows, _):
            wid = rows[0]["id"]
        task_id = tasks.list_tasks()[0]["id"]
        assert cli.main(["workflows", "cancel", wid]) == 0
        assert tasks.cancellation_path(task_id).exists()
        requested.append(task_id)
        return RunResult(False, "", cancelled=True)

    monkeypatch.setattr(cli, "run_plan", run_and_cancel)
    monkeypatch.setattr(tasks, "request_cancel", lambda task_id: previous(task_id))
    assert cli.main(["workflow", "--execute", *STEPS]) == 1
    assert requested == [tasks.list_tasks()[0]["id"]]
    capsys.readouterr()
    with checkpoints._store() as (rows, _):
        assert rows[0]["state"] == "cancelled"
        assert rows[0]["steps"][0]["status"] == "cancelled"


def test_workflow_watch_streams_safe_changes_until_terminal(monkeypatch, capsys):
    snapshots = iter([
        {"id": "workflow-1", "state": "running", "updated_at": "one",
         "steps": [{"status": "running"}]},
        {"id": "workflow-1", "state": "succeeded", "updated_at": "two",
         "steps": [{"status": "succeeded"}]},
    ])
    monkeypatch.setattr(checkpoints, "public_rows", lambda workflow_id: [next(snapshots)])
    monkeypatch.setattr(checkpoints.time, "sleep", lambda _: None)
    assert cli.main(["workflows", "watch", "workflow-1"]) == 0
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [row["state"] for row in rows] == ["running", "succeeded"]
    assert all("binding" not in row for row in rows)


def test_abandoned_attempt_requires_review(calls, monkeypatch, capsys):
    previous = cli.run_plan

    def crash(*args, **kwargs):
        raise SystemExit(17)

    monkeypatch.setattr(cli, "run_plan", crash)
    with pytest.raises(SystemExit):
        cli.main(["workflow", "--execute", *STEPS])
    capsys.readouterr()
    assert cli.main(["workflows", "list", "--json"]) == 0
    row, = json.loads(capsys.readouterr().out)
    assert row["state"] == row["steps"][0]["status"] == "interrupted"
    assert row["steps"][0]["task_id"]
    monkeypatch.setattr(cli, "run_plan", previous)
    resume = ["workflows", "resume", row["id"], *STEPS]
    assert cli.main(resume) == 1
    assert calls == []
    assert cli.main([*resume, "--retry-reviewed"]) == 0
    assert calls == STEPS


def test_changed_history_fails_closed(calls, tmp_path, capsys):
    wid = run(capsys, 0)
    db_file = tmp_path / "ecosystem.db"
    before = db_file.read_bytes()
    tampered = before.replace(b"succeeded", b"cancelled")
    db_file.write_bytes(tampered)
    assert cli.main(["workflows", "resume", wid, *STEPS]) == 1
    assert db_file.read_bytes() == tampered
    assert calls == STEPS


@pytest.mark.parametrize("corrupt", ["missing_step", "invalid_state", "cycle"])
def test_authenticated_malformed_checkpoint_fails_closed(calls, capsys, tmp_path, corrupt):
    wid = run(capsys, 0)
    history_path = tmp_path / "workflows.json"
    key = bytes.fromhex(json.loads((tmp_path / "workflows.key").read_text()))
    row = checkpoints.public_rows(wid)[0]
    row["binding"] = "a" * 64
    data = {"version": 1, "workflows": [row]}
    if corrupt == "missing_step":
        del row["steps"][0]["status"]
    elif corrupt == "invalid_state":
        row["state"] = {"unexpected": "object"}
    else:
        row["steps"][0]["depends_on"] = [2]
        row["steps"][1]["depends_on"] = [1]
    data["mac"] = checkpoints._digest(key, [1, data["workflows"]])
    history_path.write_text(json.dumps(data))

    with pytest.raises(ValueError, match="Cannot verify workflow history"):
        checkpoints.public_rows(wid)
    assert history_path.read_text() == json.dumps(data)


def test_no_storage_on_preview_and_bounded_history(calls, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(checkpoints, "MAX_WORKFLOWS", 1)
    assert cli.main(["workflow", *STEPS]) == 0
    capsys.readouterr()
    assert not list(tmp_path.glob("workflow*"))
    first = run(capsys, 0)
    second = run(capsys, 0)
    assert cli.main(["workflows", "show", first]) == 1
    assert cli.main(["workflows", "show", second]) == 0
    assert len(list((tmp_path / "workflow-locks").iterdir())) == 1


def test_failed_registration_does_not_accumulate_lock_files(calls, tmp_path):
    (tmp_path / "workflows.json").write_text("{")
    assert cli.main(["workflow", "--execute", *STEPS]) == 1
    assert not list((tmp_path / "workflow-locks").iterdir())
    assert not calls


def test_resume_keeps_original_successful_platform_when_routing_changes(calls, monkeypatch, capsys):
    answers = iter(["yes", "no"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    wid = run(capsys, 1)
    monkeypatch.setattr(router, "default_probes", lambda: {})
    assert cli.main(["workflows", "resume", wid, *STEPS, "--json"]) == 1
    first, second = json.loads(capsys.readouterr().out)["steps"]
    assert first["status"] == "succeeded" and first["platform"] == "openjarvis"
    assert first["plan"] is None and second["status"] == "unavailable"
    assert calls == STEPS[:1]


def test_cancelled_running_step_requires_review(calls, monkeypatch, capsys):
    monkeypatch.setattr(cli, "run_plan", lambda *a, **kw: RunResult(False, "", cancelled=True))
    wid = run(capsys, 1)
    assert cli.main(["workflows", "resume", wid, *STEPS]) == 1
    assert "retry-reviewed" in capsys.readouterr().err
