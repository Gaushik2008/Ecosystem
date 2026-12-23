"""Evaluation harness coverage."""
import json
import os
import time
from pathlib import Path

from jarvis_hub import evaluation


def test_scenario_count_and_distribution():
    scenarios = evaluation.build_scenarios()
    assert len(scenarios) >= 1000
    from collections import Counter
    counts = Counter(s.category for s in scenarios)
    assert counts["memory"] >= 200
    assert counts["memory_operations"] >= 1080
    assert counts["memory"] + counts["memory_operations"] >= 1280
    assert counts["conversation"] >= 150
    assert counts["coding"] >= 150


def test_evaluation_runs_and_reports():
    result = evaluation.run_evaluation()
    assert result["total"] >= 1000
    assert result["passed"] + result["failed"] == result["total"]
    assert "by_category" in result
    assert result["passed"] == result["total"], [r for r in result["results"] if not r["passed"]][:5]
    assert result["success_rate"] == 1.0
    assert "no live inference" in result["scope"]
    # Each result has required fields
    sample = result["results"][0]
    for key in ("scenario_id", "category", "input", "preconditions",
                "expected", "passed", "duration_ms", "failure_category", "evidence"):
        assert key in sample


def test_evaluation_deterministic_ids():
    scenarios = evaluation.build_scenarios()
    ids = [s.scenario_id for s in scenarios]
    assert len(set(ids)) == len(ids)


def test_evaluation_does_not_write_to_user_memory(tmp_path, monkeypatch):
    from jarvis_hub import memory
    monkeypatch.setattr(memory, "save_memory", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("unexpected write")))
    before = set(tmp_path.iterdir())
    result = evaluation.run_evaluation()
    assert result["passed"] == result["total"]
    assert set(tmp_path.iterdir()) == before


def test_evaluation_detects_broken_disclosure_policy(monkeypatch):
    from jarvis_hub import memory
    monkeypatch.setattr(memory, "filter_for_disclosure", lambda entries, **kwargs: entries)
    scenarios = [s for s in evaluation.build_scenarios() if s.category == "memory"]
    result = evaluation.run_evaluation(scenarios)
    assert result["failed"] > 0


def test_cli_evaluation_report(capsys):
    from jarvis_hub.cli import main
    assert main(["evaluate", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["total"] == result["passed"] == 2080
    assert result["by_category"]["memory_operations"] == {"passed": 1080, "failed": 0}
