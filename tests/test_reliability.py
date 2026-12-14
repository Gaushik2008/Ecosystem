import json

import pytest

from jarvis_hub import cli, db, metrics, router


def outcomes(failures, count):
    with db.connect() as conn:
        for _ in range(count):
            tid, _ = db.create_task(conn, kind="foreground", platform="openjarvis",
                                    state="approved", digest="private")
            db.transition_task(conn, tid, "running")
            db.transition_task(conn, tid, "failed" if failures else "succeeded", failure_class=failures)


def score(use_history, available=True):
    rec = router.recommend("implement code", probes={"openjarvis": lambda: available},
                           use_history=use_history, use_llm=False)
    return next(s for s in rec.ranked if s.profile.id == "openjarvis")


@pytest.mark.parametrize("failure,direction", [(None, 1), ("task_failure", -1), ("execution_timeout", -1)])
def test_opt_in_and_minimum_sample(failure, direction):
    baseline = score(False).score
    outcomes(failure, 2)
    assert score(True).score == baseline
    outcomes(failure, 1)
    assert score(False).score == baseline
    assert 0 < (score(True).score - baseline) * direction <= 5
    assert score(True, False).score == score(False, False).score
    assert score(True, None).score == score(False, None).score


def test_sensitive_analysis_or_default_skips_read(monkeypatch):
    monkeypatch.setattr(metrics, "snapshot", lambda: pytest.fail("history read"))
    router.recommend("private code", probes={}, use_history=True)
    score(False)


def test_no_penalty_for_contention():
    outcomes("workspace_busy", 4)
    assert score(True).score == score(False).score
    assert metrics.snapshot()["reliability"]["openjarvis"]["failures"] == 0


def test_cli_and_corrupt_history(monkeypatch, capsys):
    outcomes(None, 3)
    monkeypatch.setattr(router, "default_probes", lambda: {"openjarvis": lambda: True})
    assert cli.main(["recommend", "--use-history", "--json", "implement code"]) == 0
    assert "retained outcomes" in json.dumps(json.loads(capsys.readouterr().out))
    with db.connect() as conn:
        conn.execute("UPDATE schema_migrations SET version=? WHERE version=?",
                     (db.SCHEMA_VERSION + 1, db.SCHEMA_VERSION))
    assert score(True).score == score(False).score
