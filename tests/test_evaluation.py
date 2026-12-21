"""Evaluation harness coverage."""
import json

from jarvis_hub import evaluation


def test_scenario_count_and_distribution():
    scenarios = evaluation.build_scenarios()
    assert len(scenarios) >= 1000
    from collections import Counter
    counts = Counter(s.category for s in scenarios)
    assert counts["memory"] >= 200
    assert counts["conversation"] >= 150
    assert counts["coding"] >= 150


def test_evaluation_runs_and_reports(monkeypatch):
    from jarvis_hub import memory, nebius
    def forbidden(*args, **kwargs):
        raise AssertionError("Evaluation must not access memory DB or paid inference.")
    monkeypatch.setattr(memory, "_connect", forbidden)
    monkeypatch.setattr(nebius, "complete", forbidden)
    result = evaluation.run_evaluation()
    assert result["total"] >= 1000
    assert result["passed"] + result["failed"] == result["total"]
    assert "by_category" in result
    assert result["success_rate"] == 1.0
    assert result["passed"] == result["total"] == 1000
    assert result["failed"] == 0
    # Each result has required fields
    sample = result["results"][0]
    for key in ("scenario_id", "category", "input", "preconditions",
                "expected", "passed", "duration_ms", "failure_category", "evidence"):
        assert key in sample


def test_evaluation_deterministic_ids():
    scenarios = evaluation.build_scenarios()
    ids = [s.scenario_id for s in scenarios]
    assert len(set(ids)) == len(ids)

def test_evaluation_reports_failure_and_cli(capsys, monkeypatch):
    from jarvis_hub.cli import main
    scenario = evaluation.Scenario("bad", "fixture", "bad input", "fixture",
                                   "must pass", lambda: False)
    report = evaluation.run_evaluation([scenario])
    assert report["failed"] == 1 and report["passed"] == 0
    assert report["results"][0]["failure_category"] == "assertion_failed"
    monkeypatch.setattr(evaluation, "run_evaluation", lambda: report)
    assert main(["evaluate", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["failed"] == 1
