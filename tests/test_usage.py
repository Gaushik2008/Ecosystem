"""Usage ledger tests: counters only, corrupt state fails closed."""
import json

import pytest

from jarvis_hub import usage


def test_record_and_summary_totals():
    usage.record("local", prompt_tokens=100, completion_tokens=20)
    usage.record("local", prompt_tokens=10, completion_tokens=5, estimated_cost=99.0)
    usage.record("cloud", prompt_tokens=1000, completion_tokens=500, estimated_cost=0.0004)
    report = usage.summary()
    today = report["today"]
    assert today["local_requests"] == 2
    assert today["local_prompt_tokens"] == 110 and today["local_completion_tokens"] == 25
    assert today["cloud_requests"] == 1
    assert today["cloud_prompt_tokens"] == 1000 and today["cloud_completion_tokens"] == 500
    assert today["cloud_estimated_cost"] == pytest.approx(0.0004)
    assert today["cloud_cost_estimated"] is True
    assert report["month"]["cloud_requests"] == 1
    assert "never billed" in report["cost_note"]


def test_record_ignores_invalid_values_and_kinds():
    usage.record("other", prompt_tokens=5)
    usage.record("local", prompt_tokens="many", completion_tokens=-1)
    usage.record("cloud", estimated_cost=float("nan"))
    today = usage.summary()["today"]
    assert today["local_requests"] == 1 and today["local_prompt_tokens"] == 0
    assert today["cloud_requests"] == 1 and today["cloud_estimated_cost"] == 0.0
    assert today["cloud_cost_estimated"] is False


def test_ledger_stores_no_prompt_or_secret_text():
    usage.record("cloud", prompt_tokens=7, completion_tokens=3, estimated_cost=0.01)
    raw = usage._path().read_text()
    assert set(json.loads(raw)) == {
        "version", "day", "month", "local_requests", "local_prompt_tokens",
        "local_completion_tokens", "cloud_requests", "cloud_prompt_tokens",
        "cloud_completion_tokens", "cloud_estimated_cost", "cloud_cost_estimated"}
    assert "prompt=" not in raw


@pytest.mark.parametrize("corrupt", ["bad", "{}", "[]", "1",
    '{"version": 1, "day": "2026-01-01", "month": "2026-01"}'])
def test_corrupt_ledger_fails_closed_but_does_not_break_inference(corrupt):
    path = usage._path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(corrupt)
    with pytest.raises(usage.UsageError):
        usage.summary()
    usage.record("local", prompt_tokens=3)
    assert usage.summary()["today"]["local_requests"] == 1
