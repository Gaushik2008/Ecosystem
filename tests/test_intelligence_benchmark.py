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


def test_incorrect_factual_answer_receives_no_correctness_credit():
    """A non-empty but factually wrong answer must never be scored correct.

    Regression test for the audit finding: "What is the capital of France?"
    answered "Rome" was previously marked correct because only non_empty was
    checked.
    """
    intel = load_import_intelligence()
    # Wrong factual answer against an independent expected answer.
    v = intel.verify_answer("What is the capital of France?", "Rome", expected="Paris")
    assert v["state"] == intel.CONTRADICTED
    assert v["ok"] is False
    assert v["answer_correctness"] is False
    assert v["factual_support"] is False
    assert "factual_mismatch" in v["issues"]
    # Correct factual answer does receive credit.
    v2 = intel.verify_answer("What is the capital of France?", "Paris", expected="Paris")
    assert v2["state"] == intel.VERIFIED
    assert v2["ok"] is True
    assert v2["answer_correctness"] is True
    # Non-empty with no independent expected answer is not correctness credit.
    v3 = intel.verify_answer("What is the capital of France?", "Rome")
    assert v3["state"] == intel.UNVERIFIED
    # Empty output is never correct.
    v4 = intel.verify_answer("What is the capital of France?", "", expected="Paris")
    assert v4["state"] == intel.FAILED
    assert v4["ok"] is False


def test_math_contradiction_receives_no_correctness_credit():
    intel = load_import_intelligence()
    v = intel.verify_answer("what is 2 + 2", "The answer is 5")
    assert v["state"] == intel.CONTRADICTED
    assert v["ok"] is False
    assert v["mathematical_correctness"] is False
    v2 = intel.verify_answer("what is 2 + 2", "The answer is 4")
    assert v2["state"] == intel.VERIFIED
    assert v2["ok"] is True


def test_verification_exception_never_becomes_verified():
    intel = load_import_intelligence()

    def boom(*a, **k):
        raise RuntimeError("verification broke")

    intel._extract_letter = boom
    # A single-letter expected answer exercises _extract_letter; when it raises,
    # the exception must downgrade to FAILED, never VERIFIED, with zero
    # correctness credit.
    v = intel.verify_answer_safe("capital of France?", "Rome", expected="A")
    assert v["state"] == intel.FAILED
    assert v["ok"] is False
    assert v["verification_coverage"] is False
    assert v["answer_correctness"] is False


def load_import_intelligence():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "jarvis_hub_intelligence_test",
        Path(__file__).resolve().parents[1] / "src" / "jarvis_hub" / "intelligence.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_checkpoint_rows_carry_required_metadata(tmp_path, monkeypatch):
    """Every benchmark checkpoint row must carry the full run metadata so
    incompatible checkpoints can be rejected and resumed results combined."""
    run = load("run_assistant")
    row = run._base_row(
        {"id": "S001", "subject": "java", "difficulty": "easy", "type": "concept",
         "answer": "A", "options": {"A": "x", "B": "y", "C": "z", "D": "w"}},
        type("A", (), {"provider": "ollama", "model": "qwen3.5:4b", "timeout": 120})(),
        "fast",
    )
    for key in run.CHECKPOINT_META_KEYS:
        assert key in row, f"missing checkpoint field {key}"
    assert row["benchmark_version"] == run.BENCHMARK_VERSION
    assert row["dataset_fingerprint"]
    assert row["requested_model"] == "qwen3.5:4b"
    assert row["mode"] == "fast"


def test_record_metrics_uses_independent_expected_not_non_empty():
    intel = load_import_intelligence()
    run = load("run_assistant")
    row = run._base_row(
        {"id": "S001", "subject": "java", "difficulty": "easy", "type": "concept",
         "answer": "A", "options": {"A": "x", "B": "y", "C": "z", "D": "w"}},
        type("A", (), {"provider": "ollama", "model": "qwen3.5:4b", "timeout": 120})(),
        "full-assistant",
    )
    # Simulate a non-empty but wrong committed answer.
    verdict = intel.verify_answer_safe("q", "Rome", expected="Paris")
    run._record_metrics(row, verdict)
    assert row["correct"] is False
    assert row["answer_correctness"] is False
    assert row["factual_support"] is False
    assert row["verification_coverage"] is True
    assert "factual_mismatch" in row["verification_issues"]
    # The same non-empty text with the right expected answer IS correct.
    row2 = run._base_row(
        {"id": "S002", "subject": "java", "difficulty": "easy", "type": "concept",
         "answer": "A", "options": {"A": "x", "B": "y", "C": "z", "D": "w"}},
        type("A", (), {"provider": "ollama", "model": "qwen3.5:4b", "timeout": 120})(),
        "full-assistant",
    )
    verdict2 = intel.verify_answer_safe("q", "Paris", expected="Paris")
    run._record_metrics(row2, verdict2)
    assert row2["correct"] is True
    assert row2["answer_correctness"] is True


def test_checkpoint_load_skips_incomplete_json_lines(tmp_path):
    """An interrupted run must recover safely: incomplete/corrupt JSON lines
    are skipped instead of crashing the resume."""
    run = load("run_assistant")
    ck = tmp_path / "ck.jsonl"
    ck.write_text(
        '{"id": "S001", "correct": true}\n'
        '{"id": "S002", "correct": false}\n'
        '{"id": "S003", "correct": true\n'  # truncated/incomplete line
        '\n'
        'not json at all\n'
        '{"id": "S004", "correct": true}\n'
    )
    rows = run._load_checkpoint_rows(ck)
    ids = [r["id"] for r in rows]
    assert ids == ["S001", "S002", "S004"], ids


def test_checkpoint_rejects_changed_model(tmp_path, monkeypatch):
    """A checkpoint produced by a different model must be rejected on resume."""
    run = load("run_assistant")
    rows = [run._base_row(
        {"id": "S001", "subject": "java", "difficulty": "easy", "type": "concept",
         "answer": "A", "options": {"A": "x", "B": "y", "C": "z", "D": "w"}},
        type("A", (), {"provider": "ollama", "model": "qwen3.5:4b", "timeout": 120})(),
        "fast",
    )]
    args = type("A", (), {
        "provider": "ollama", "model": "different-model:7b", "timeout": 120,
    })()
    # monkeypatch sys.exit to capture the rejection instead of exiting
    exited = []
    monkeypatch.setattr("sys.exit", lambda msg: exited.append(str(msg)) or None)
    run._validate_checkpoint_compatible(rows, args, "fast", run._dataset_fingerprint(run.SCREENING))
    assert exited, "incompatible model checkpoint was not rejected"
    assert "different-model" in exited[0] or "mismatch" in exited[0]


def test_checkpoint_rejects_changed_mode(tmp_path, monkeypatch):
    run = load("run_assistant")
    rows = [run._base_row(
        {"id": "S001", "subject": "java", "difficulty": "easy", "type": "concept",
         "answer": "A", "options": {"A": "x", "B": "y", "C": "z", "D": "w"}},
        type("A", (), {"provider": "ollama", "model": "qwen3.5:4b", "timeout": 120})(),
        "fast",
    )]
    args = type("A", (), {"provider": "ollama", "model": "qwen3.5:4b", "timeout": 120})()
    exited = []
    monkeypatch.setattr("sys.exit", lambda msg: exited.append(str(msg)) or None)
    run._validate_checkpoint_compatible(rows, args, "deep", run._dataset_fingerprint(run.SCREENING))
    assert exited, "incompatible mode checkpoint was not rejected"


def test_checkpoint_rejects_missing_required_field(monkeypatch):
    run = load("run_assistant")
    row = run._base_row(
        {"id": "S001", "subject": "java", "difficulty": "easy", "type": "concept",
         "answer": "A", "options": {"A": "x", "B": "y", "C": "z", "D": "w"}},
        type("A", (), {"provider": "ollama", "model": "qwen3.5:4b", "timeout": 120})(),
        "fast",
    )
    del row["dataset_fingerprint"]  # required metadata missing
    args = type("A", (), {"provider": "ollama", "model": "qwen3.5:4b", "timeout": 120})()
    exited = []
    monkeypatch.setattr("sys.exit", lambda msg: exited.append(str(msg)) or None)
    run._validate_checkpoint_compatible([row], args, "fast", run._dataset_fingerprint(run.SCREENING))
    assert exited, "checkpoint missing required field was not rejected"
    assert "dataset_fingerprint" in exited[0]


def test_resume_skips_completed_and_combines_without_duplicates(tmp_path):
    """Resuming combines previous and newly executed results; completed ids are
    skipped so there is no duplicate counting."""
    run = load("run_assistant")
    ck = tmp_path / "ck.jsonl"
    # Pretend S001-S070 are already completed.
    for i in range(1, 71):
        row = run._base_row(
            {"id": f"S{i:03d}", "subject": "java", "difficulty": "easy", "type": "concept",
             "answer": "A", "options": {"A": "x", "B": "y", "C": "z", "D": "w"}},
            type("A", (), {"provider": "ollama", "model": "qwen3.5:4b", "timeout": 120})(),
            "fast",
        )
        row["correct"] = (i % 2 == 1)
        row["result"] = "correct" if row["correct"] else "incorrect"
        with ck.open("a") as h:
            h.write(json.dumps(row) + "\n")
    previous = run._load_checkpoint_rows(ck)
    done = {r["id"] for r in previous}
    screening = json.loads(run.SCREENING.read_text())["questions"]
    todo = [q for q in screening if q["id"] not in done]
    # All 100 already done → empty remaining workload.
    assert len(previous) == 70
    assert len(todo) == 30
    combined = list(previous)
    for q in todo:
        row = run._base_row(q, type("A", (), {"provider": "ollama",
                                               "model": "qwen3.5:4b", "timeout": 120})(), "fast")
        combined.append(row)
    ids = [r["id"] for r in combined]
    assert len(ids) == len(set(ids)) == 100, "duplicate counting on resume"
    correct = sum(1 for r in combined if r.get("correct") is True)
    assert correct == 35  # odds among S001-S070
