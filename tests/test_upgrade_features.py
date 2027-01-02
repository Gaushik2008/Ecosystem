"""Tests for the shared intelligence, project graph, proactive extras, OCR cache and benchmark."""
import json
import os
import subprocess
import sys
import time
from datetime import date, datetime
from pathlib import Path

import pytest

from jarvis_hub import hq_reminders, hq_store, intelligence, model_router, projects_intel, screen
from test_dashboard import fake_ollama, hub, request  # noqa: F401


def test_intelligence_normalises_and_classifies_casual_language():
    assert intelligence.normalize("u r how r you") == "you are how are you"
    assert intelligence.normalize("pls fix teh pyhton bug") == "please fix the python bug"
    assert intelligence.normalize("what’s  2 + 2") == "what's 2 + 2"
    assert intelligence.classify_intent(intelligence.normalize("what is my deadline tomorrow"))["primary"] == "deadline"
    assert intelligence.classify_intent(intelligence.normalize("/status"))["primary"] == "command"
    assert intelligence.classify_intent("hello!")["primary"] in ("greeting", "question", "short", "chat")


def test_reference_resolution_handles_pronouns_corrections_and_followups():
    previous = [{"id": "t1", "state": "succeeded", "input": "Use PostgreSQL for the project", "output": "noted"}]
    correction = intelligence.resolve_references("Actually use SQLite instead", "Actually use SQLite instead", previous)
    assert correction["kind"] == "correction" and "PostgreSQL" in correction["query"]
    follow = intelligence.resolve_references("why?", "why?", previous)
    assert follow["kind"] == "followup" and "PostgreSQL" in follow["query"]
    pronoun = intelligence.resolve_references("why does it fail?", "why does it fail?", previous)
    assert pronoun["kind"] == "anaphora" and pronoun["references_turn"] == "t1"
    # Failed turns and local controls are never used as conversation context.
    assert intelligence.resolve_references("why?", "why?", [{"id": "t2", "state": "failed", "input": "x"}])["kind"] == "none"
    assert intelligence.resolve_references("why?", "why?", [{"id": "t3", "state": "succeeded", "input": "x", "local_control": True}])["kind"] == "none"


def test_process_is_local_by_default_and_temporary_blocks_memory():
    out = intelligence.process("Remember that my secret project is private", use_memory=True, temporary=True)
    assert out["local_only"] is True and out["route"]["provider"] == "ollama"
    assert out["memory"]["reference"] == "" and out["memory"]["ids"] == []
    assert out["privacy"]["label"] in ("PRIVATE", "UNKNOWN", "MIXED")
    assert out["references"]["kind"] == "none"


def test_simple_math_and_answer_verification():
    assert intelligence._simple_math("what is 12 * 17?") == {"expression": "12 * 17", "expected": 204}
    ok = intelligence.verify_answer("12 * 17", "That is 204.")
    assert ok["ok"] is True and ok["state"] == intelligence.VERIFIED
    assert ok["mathematical_correctness"] is True
    assert ok["checked"] == ["non_empty", "math"]
    bad = intelligence.verify_answer("12 * 17", "I think 205.")
    assert not bad["ok"] and bad["state"] == intelligence.CONTRADICTED
    assert "math_mismatch" in bad["issues"]
    assert bad["mathematical_correctness"] is False
    assert "empty_output" in intelligence.verify_answer("hi", "  ")["issues"]
    assert intelligence.verify_answer("hi", "  ")["state"] == intelligence.FAILED
    assert intelligence._simple_math("10 / 0") is None


def test_memory_layers_and_working_ttl(tmp_path, monkeypatch):
    from jarvis_hub import memory
    assert memory.infer_layer("global", "preference", "prefers tea") == "semantic"
    assert memory.infer_layer("global", "conversation", "worked on project yesterday") == "episodic"
    assert memory.infer_layer("project", "knowledge", "Atlas uses SQLite") == "project"
    assert memory.infer_layer("global", "knowledge", "when deploying run tests") == "procedural"
    entry = memory.save_memory("Atlas uses SQLite", category="knowledge", scope="project", project="Atlas")
    assert entry.layer == "project"
    assert any(r.memory_id == entry.memory_id for r in memory.retrieve_memories(include_expired=False))
    assert memory.remember_working("turn-1", "short scratch", ttl=0.05)
    assert memory.working_context("turn-1") == ["short scratch"]
    time.sleep(0.1)
    assert memory.working_context("turn-1") == []
    assert memory.layer_counts().get("project", 0) >= 1


def test_project_inspection_is_read_only_bounded_and_never_leaks_secrets(tmp_path):
    root = tmp_path / "AtlasApp"
    root.mkdir()
    (root / "README.md").write_text("# Atlas App\nLocal project notes\nAPI_KEY=supersecretvalue\n")
    (root / "package.json").write_text(json.dumps({"name": "atlas-app", "version": "1.2.0",
                                                   "scripts": {"test": "node --test"}, "dependencies": {"x": "1"}}))
    (root / ".env").write_text("DB_PASSWORD=verysecret\n")
    (root / "tests").mkdir()
    (root / "tests" / "test_a.py").write_text("def test_a(): pass\n")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "secret.txt").write_text("api_key=leaked\n")
    row = projects_intel.inspect_project("Atlas", str(root), today=date(2027, 1, 10))
    assert row["exists"] and row["readme"]["title"] == "Atlas App"
    assert "supersecretvalue" not in json.dumps(row) and ".env" not in row["top_level"]
    assert "node_modules" not in row["top_level"]
    assert row["manifest"]["name"] == "atlas-app" and row["manifest"]["has_tests"] is True
    assert row["tests"] == {"directory": True, "files": 1}
    # Missing directories and deadlines are reported honestly as unknown/missing.
    missing = projects_intel.inspect_project("Ghost", str(tmp_path / "missing"))
    assert missing["exists"] is False and missing["health"]["state"] == "missing" and missing["deadlines"] == []
    # Project names only appear in query results when actually mentioned, and
    # unrelated chat never scans project directories or runs git.
    original_inspect = projects_intel.inspect_project
    def boom(*args, **kwargs):
        raise AssertionError("unrelated chat must not inspect projects")
    projects_intel.inspect_project = boom
    try:
        assert projects_intel.query("what is the capital of France")["matched"] == []
    finally:
        projects_intel.inspect_project = original_inspect


def test_project_graph_links_only_explicit_project_items(tmp_path):
    root = tmp_path / "Atlas"
    root.mkdir()
    (root / "README.md").write_text("# Atlas\n")
    import jarvis_hub.preferences as preferences
    added = preferences.add_project(str(root), "Atlas")
    assert added == {"name": "Atlas", "path": str(root)}
    preferences.use_project("Atlas")
    projects_intel._CACHE.update(key=None, at=0.0, graph=None)
    today = date(2027, 1, 10)
    graph = projects_intel.graph(refresh=True, today=today)
    row = next(r for r in graph["projects"] if r["name"] == "Atlas")
    assert row["exists"] is True
    # No deadlines are invented when no planner item exists.
    assert row["deadlines"] == [] and graph["edges"] == []
    q = projects_intel.query("status of Atlas")
    assert q["matched"] and q["matched"][0]["name"] == "Atlas"
    assert "Atlas:" in q["summary"] and "branch=" in q["summary"]


def test_conflicts_followups_snooze_and_weekly_summary(monkeypatch):
    today = date(2027, 1, 10)
    items = [
        {"id": "a", "k": "planner", "t": "Task A", "d": "2027-01-12", "st": 0, "x": {}},
        {"id": "b", "k": "planner", "t": "Task B", "d": "2027-01-12", "st": 0, "x": {}},
        # One item with two fields on the same day is NOT a clash.
        {"id": "c", "k": "hack", "t": "Hack", "d": "2027-01-13", "st": 0,
         "x": {"submission": "2027-01-13"}},
        {"id": "d", "k": "planner", "t": "Overdue task", "d": "2027-01-05", "st": 0, "x": {}},
        {"id": "e", "k": "intern", "t": "Acme Intern", "d": "", "st": 0,
         "x": {"followup": "2027-01-08"}},
        {"id": "f", "k": "planner", "t": "Done task", "d": "2027-01-12", "st": 1, "x": {}},
    ]
    clashes = hq_reminders.conflicts(items, today)
    assert len(clashes) == 1 and clashes[0]["date"] == "2027-01-12" and clashes[0]["count"] == 2
    assert "Task A" in clashes[0]["items"][0]["text"]
    fups = {row["key"] for row in hq_reminders.followups(items, today)}
    assert "followup:d:due" in fups and "followup:e:followup" in fups
    assert not any(":f:" in key for key in fups)
    state = hq_store.get_state()
    hq_store.save_state(items, None, state["version"])
    summary = hq_reminders.weekly_summary(datetime(2027, 1, 10, 12).timestamp())
    assert summary["open"] == 5 and summary["completed"] == 1 and summary["overdue"] == 2
    assert summary["upcoming"] == 4 and isinstance(summary["text"], str)
    assert summary["conflicts"][0]["date"] == "2027-01-12"
    # Snooze validation and proactive suppression.
    with pytest.raises(ValueError):
        hq_reminders.snooze("", 5)
    with pytest.raises(ValueError):
        hq_reminders.snooze("key", 0)
    assert hq_reminders.snooze("task:a", 30)["key"] == "task:a"


def test_repo_failures_reports_missing_registered_directory(tmp_path, monkeypatch):
    from jarvis_hub import preferences
    gone = str(tmp_path / "gone")
    preferences.update(lambda data: data["projects"].__setitem__("Gone", gone))
    projects_intel._CACHE.update(key=None, at=0.0, graph=None)
    failures = hq_reminders._repo_failures()
    assert any("Gone" in text for _, text in failures)


def test_ocr_cache_reuses_identical_frame_and_forget_clears(monkeypatch):
    screen.OCR_ENGINE = "tesseract"
    screen._ocr_cache.clear()
    calls = []

    def fake_pass(png):
        calls.append(png)
        return "Error 403 Forbidden", 96.0

    monkeypatch.setattr(screen, "_tesseract_read", fake_pass)
    png = b"\x89PNG fake-image"
    first = screen.read_text(png)
    second = screen.read_text(png)
    assert first == second == ("Error 403 Forbidden", 96.0) and len(calls) == 1
    assert screen.ocr_diagnostics()["ocr_cache"] == 1
    screen.forget()
    assert screen.ocr_diagnostics()["ocr_cache"] == 0
    screen.read_text(png)
    assert len(calls) == 2  # a new capture after forget runs OCR again


def test_paddle_worker_adapter_and_result_shapes(monkeypatch):
    from jarvis_hub import paddle_worker
    lines, score = paddle_worker._collect([{"rec_texts": ["Hello", "World"], "rec_scores": [0.9, 1.0]}])
    assert lines == ["Hello", "World"] and 94.9 < score <= 95.0
    lines2, score2 = paddle_worker._collect([[[None, ("Old", 0.8)]]])
    assert lines2 == ["Old"] and 79.9 < score2 <= 80.0
    # Configured subprocess transport is used and its JSON is parsed without leaking logs.
    class Done:
        returncode = 0
        stdout = b'noise\n{"lines": ["Detected text"], "score": 88.5}\n'
    seen = {}
    def fake_run(argv, **kwargs):
        seen["argv"], seen["input"], seen["env"] = argv, kwargs.get("input"), kwargs.get("env")
        return Done()
    monkeypatch.setenv("JARVIS_HUB_PADDLEOCR_PYTHON", "/bin/sh")
    monkeypatch.setattr(screen.subprocess, "run", fake_run)
    monkeypatch.setattr(os.path, "isfile", lambda p: p == "/bin/sh")
    monkeypatch.setattr(os, "access", lambda p, m: p == "/bin/sh")
    text, conf = screen._paddle_read(b"png-bytes")
    assert text == "Detected text" and conf == 88.5 and seen["input"] == b"png-bytes"
    assert screen.ocr_engines()["paddleocr"] is True and screen.ocr_engines()["paddleocr_transport"] == "subprocess"


def test_assistant_benchmark_is_layered_reproducible_and_synthetic(tmp_path):
    root = Path(__file__).resolve().parents[1]
    out = tmp_path / "bench.json"
    env = {**os.environ, "PYTHONPATH": str(root / "src")}
    proc = subprocess.run([sys.executable, str(root / "benchmarks/intelligence/run_assistant.py"),
                           "--out", str(out)], cwd=root, env=env, capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(out.read_text())
    assert report["total_defined_cases"] == 970
    det = report["layers"]["deterministic"]
    assert det["ran"] == 870 and det["passed"] == 870 and det["failed"] == 0
    assert report["layers"]["real_model"]["status"] == "not_run"
    assert report["layers"]["hardware"]["ran"] == 0
    # Evaluation data must stay independent from personal memories/state.
    assert "/home/" not in out.read_text() or "JARVIS_HUB_HOME" not in out.read_text()
    assert "judge" not in json.dumps(report["layers"]["deterministic"]).lower()


def test_ocr_cache_never_reuses_results_from_a_replaced_pass(monkeypatch):
    from jarvis_hub import screen
    screen.forget()
    monkeypatch.setattr(screen.shutil, "which", lambda _: "/usr/bin/tesseract")
    monkeypatch.setattr(screen, "_tesseract_read", lambda png: ("first pass result", 96))
    assert screen.read_text(b"same-png-bytes") == ("first pass result", 96)
    monkeypatch.setattr(screen, "_tesseract_read", lambda png: ("second pass result", 96))
    assert screen.read_text(b"same-png-bytes") == ("second pass result", 96)
    screen.forget()


def test_screen_turns_use_lean_system_prompt_to_meet_first_word_budget():
    from jarvis_hub import dashboard_chat
    frame = {"role": "user", "content": screen.FRAME.format(how="below as OCR text") + "\n\nScreen content:\nText"}
    lean = dashboard_chat.build_system_prompt([frame, {"role": "user", "content": "What is the deadline?"}])
    assert lean == dashboard_chat.SCREEN_SYSTEM_PROMPT and len(lean) < 250
    normal = dashboard_chat.build_system_prompt([{"role": "user", "content": "hello"}])
    assert normal.startswith(dashboard_chat.BASE_SYSTEM_PROMPT) and len(normal) > len(lean)


def test_status_reports_honest_microphone_observation_and_runtime_version(hub, fake_ollama):  # noqa: F811
    code, body, _ = request(hub, "/v1/hq/status")
    assert code == 200
    assert body["runtime_version"]
    mic = body["microphone"]
    assert mic["owner"] == "emo-desktop" and mic["reported"] is False
    assert "wake_word" not in mic and isinstance(mic["local_asr"], bool)
    # Private project paths/git facts require dashboard authentication.
    assert request(hub, "/v1/projects/graph", auth=False)[0] == 401
