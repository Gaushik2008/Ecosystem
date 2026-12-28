import importlib.util
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "benchmarks" / "intelligence"


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_screening_set_is_frozen_balanced_and_well_formed():
    data = json.loads((ROOT / "screening_v1.json").read_text())
    rows = data["questions"]
    assert len(rows) == 100 and len({r["id"] for r in rows}) == 100
    assert set(Counter(r["subject"] for r in rows).values()) == {5} and len({r["subject"] for r in rows}) == 20
    assert Counter(r["difficulty"] for r in rows) == {"easy": 30, "medium": 40, "hard": 20, "expert": 10}
    assert all(set(r["options"]) == set("ABCD") and r["answer"] in "ABCD" for r in rows)
    assert max(Counter(r["answer"] for r in rows).values()) <= 35  # no letter is a safe guess


def test_grading_reads_only_a_clear_letter_and_cloud_needs_an_explicit_flag(monkeypatch, capsys):
    run = load("run")
    assert run.pick("B", "fast") == "B" and run.pick(" (C) because", "fast") == "C" and run.pick("Both", "fast") is None
    assert run.pick("It is a queue.\nAnswer: B", "reason") == "B" and run.pick("Answer: A\nWait.\n**Answer: D**", "reason") == "D"
    assert run.pick("I think it is B", "reason") is None
    monkeypatch.setattr("sys.argv", ["run.py", "--provider", "nvidia", "--model", "x"])
    try:
        run.main()
    except SystemExit as exc:
        assert "without --allow-cloud" in str(exc)
    else:
        raise AssertionError("a cloud run started without --allow-cloud")
    low, high = load("report").wilson(90, 100)
    assert 0.82 < low < 0.84 and 0.94 < high < 0.95
