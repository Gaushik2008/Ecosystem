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
    assert counts["conversation"] >= 150
    assert counts["coding"] >= 150


def test_evaluation_runs_and_reports():
    result = evaluation.run_evaluation()
    assert result["total"] >= 1000
    assert result["passed"] + result["failed"] == result["total"]
    assert "by_category" in result
    assert result["success_rate"] >= 0.0
    # Each result has required fields
    sample = result["results"][0]
    for key in ("scenario_id", "category", "input", "preconditions",
                "expected", "passed", "duration_ms", "failure_category", "evidence"):
        assert key in sample


def test_evaluation_deterministic_ids():
    scenarios = evaluation.build_scenarios()
    ids = [s.scenario_id for s in scenarios]
    assert len(set(ids)) == len(ids)
