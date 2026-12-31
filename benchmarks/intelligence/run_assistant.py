"""Reproducible layered assistant benchmark.

Deterministic layer (default): runs every behaviour case from assistant_v1.json against the real
local modules in an isolated temporary JARVIS_HUB_HOME. No network, no model, no personal state.
Model layer (opt-in with --model): runs the 100 public subject questions from screening_v1.json
against a local Ollama model (or --provider cloud --allow-cloud), recording real accuracy and
latency. Hardware layer is never simulated here and is reported as not-run.

Examples:
  PYTHONPATH=src python3 benchmarks/intelligence/run_assistant.py
  PYTHONPATH=src python3 benchmarks/intelligence/run_assistant.py --model qwen3.5:4b --limit 20
"""
import argparse, contextlib, importlib.util, json, os, sys, tempfile, time
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "src"))
DATA = HERE / "assistant_v1.json"
SCREENING = HERE / "screening_v1.json"


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE / "results" / "assistant_v1.json"))
    ap.add_argument("--model", default="", help="optional local Ollama model for the 100 subject questions")
    ap.add_argument("--provider", default="ollama", choices=["ollama", "nvidia", "groq"])
    ap.add_argument("--allow-cloud", action="store_true")
    ap.add_argument("--limit", type=int, default=0, help="limit model-layer questions (0 = all 100)")
    ap.add_argument("--timeout", type=int, default=120)
    args = ap.parse_args()

    data = json.loads(DATA.read_text())
    screening = json.loads(SCREENING.read_text())["questions"]
    deterministic = [c for c in data["cases"]]
    results = []
    isolated = tempfile.TemporaryDirectory(prefix="jarvis-bench-")
    saved_env = {k: os.environ.get(k) for k in ("JARVIS_HUB_HOME", "JARVIS_HUB_SEMANTIC")}
    os.environ["JARVIS_HUB_HOME"] = isolated.name
    os.environ["JARVIS_HUB_SEMANTIC"] = "0"
    try:
        from jarvis_hub import intelligence, memory, model_router, projects_intel, screen, hq_store, hq_reminders as rem
        for case in deterministic:
            kind, ok, detail = case["kind"], False, ""
            try:
                if kind == "normalize":
                    ok = intelligence.normalize(case["input"]) == case["expected"]
                    detail = intelligence.normalize(case["input"])
                elif kind == "resolve":
                    prev = None
                    if case.get("previous_input"):
                        prev = [{"id": "t1", "state": "succeeded", "input": case["previous_input"],
                                 "output": case.get("previous_output", "")}]
                    out = intelligence.resolve_references(case["input"], intelligence.normalize(case["input"]), prev)
                    ok = out["kind"] == case["expected_kind"]
                    detail = out["kind"]
                elif kind == "classify":
                    out = intelligence.classify_intent(intelligence.normalize(case["input"]))
                    ok = out["primary"] == case["expected"]
                    detail = out["primary"]
                elif kind == "classify_privacy":
                    out = model_router.classify(case["input"])
                    ok = out["label"] == case["expected"]
                    detail = out["label"]
                elif kind == "layer":
                    out = memory.infer_layer(case["scope"], case["mem_category"], case["content"])
                    ok = out == case["expected"]
                    detail = out
                elif kind == "arithmetic":
                    text = f"{case['a']} {case['op']} {case['b']}"
                    out = intelligence._simple_math(text)
                    healthy = intelligence.verify_answer(text, f"The answer is {case['expected']}.")
                    ok = bool(out and out["expected"] == case["expected"] and healthy["ok"])
                    detail = out["expected"] if out else None
                elif kind == "visual_reason":
                    out = screen.visual_reason(case["question"], case["text"])
                    ok = (out is not None) == case["expected"]
                    detail = out
                elif kind == "readable":
                    out = screen.readable(case["text"], case["confidence"])
                    ok = out == case["expected"]
                    detail = out
                elif kind == "action_like":
                    out = intelligence.classify_intent(intelligence.normalize(case["input"]))
                    ok = out["action_like"] == case["expected"]
                    detail = out["action_like"]
                elif kind == "conflicts":
                    items = case["items"]
                    c = rem.conflicts(items, date.fromisoformat(case["today"]))
                    f = rem.followups(items, date.fromisoformat(case["today"]))
                    ok = len(c) == case["expected_conflicts"] and len(f) == case["expected_followups"]
                    detail = {"conflicts": len(c), "followups": len(f)}
                elif kind == "weekly":
                    state = hq_store.get_state()
                    hq_store.save_state(case["items"], None, state["version"])
                    out = rem.weekly_summary(datetime.fromisoformat(case["now"]).timestamp())
                    # focus minutes in the isolated DB are zero for these fixtures
                    ok = (out["open"] == case["expected_open"] and out["completed"] == case["expected_completed"]
                          and out["upcoming"] == case["expected_upcoming"] and out["overdue"] == case["expected_overdue"])
                    detail = {k: out[k] for k in ("open", "completed", "upcoming", "overdue")}
                elif kind == "behavior":
                    ok, detail = run_behavior(case, memory)
                else:
                    detail = "unknown kind"
            except Exception as exc:
                detail = f"{type(exc).__name__}: {str(exc)[:120]}"
                ok = False
            results.append({"id": case["id"], "category": case["category"], "kind": kind,
                            "layer": "deterministic", "ok": bool(ok), "detail": detail})
        # Project/deadline graph is stateful around registered paths: use fresh temp dirs only.
        project_results = run_projects(projects_intel, tempfile.TemporaryDirectory(prefix="jarvis-bench-proj-"))
        results.extend(project_results)
    finally:
        for k, v in saved_env.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v
        isolated.cleanup()

    by_category = {}
    for r in results:
        c = by_category.setdefault(r["category"], {"total": 0, "ok": 0})
        c["total"] += 1; c["ok"] += int(r["ok"])
    deterministic_summary = {"ran": len(results), "passed": sum(r["ok"] for r in results),
                             "failed": sum(not r["ok"] for r in results),
                             "by_category": {k: {**v, "rate": round(v["ok"]/v["total"], 4) if v["total"] else 0.0}
                                             for k, v in sorted(by_category.items())}}
    model_layer = {"status": "not_run", "available_cases": len(screening),
                   "note": "Subject-knowledge accuracy is only reported when a real model is run."}
    if args.model:
        run = load("run")
        if args.provider != "ollama":
            if not args.allow_cloud:
                sys.exit("Refusing cloud model without --allow-cloud.")
            if not os.environ.get(run.CLOUD[args.provider][1]):
                sys.exit(f"{run.CLOUD[args.provider][1]} is not set.")
        todo = screening[:args.limit] if args.limit else screening
        rows = []
        for q in todo:
            row = {"id": q["id"], "subject": q["subject"], "difficulty": q["difficulty"]}
            start = time.monotonic()
            try:
                text, first, total, usage = run.ask_ollama(args.model, run.prompt(q, "fast"), 8, args.timeout)
                picked = run.pick(text, "fast")
                row.update(picked=picked, correct=picked == q["answer"], total_s=round(total, 2),
                           first_s=first and round(first, 2))
            except Exception as exc:
                row.update(correct=False, error=type(exc).__name__, total_s=round(time.monotonic()-start, 2))
            rows.append(row)
        correct = sum(r["correct"] for r in rows)
        times = sorted(r["total_s"] for r in rows if r.get("total_s") is not None)
        model_layer = {"status": "ran", "provider": "ollama", "model": args.model, "asked": len(rows),
                       "correct": correct, "accuracy": round(correct / len(rows), 4) if rows else None,
                       "p50_s": times[len(times)//2] if times else None,
                       "errors": sum(1 for r in rows if r.get("error")), "cases": rows}
    report = {"benchmark": "assistant_v1", "generated_at": datetime.now().isoformat(timespec="seconds"),
              "total_defined_cases": len(deterministic) + len(project_results) + len(screening),
              "layers": {
                  "deterministic": deterministic_summary,
                  "mocked": {"ran": 0, "note": "Existing pytest fixtures cover mocked transports; this runner does not count mocks as model accuracy."},
                  "real_model": model_layer,
                  "hardware": {"ran": 0, "note": "Microphone, loudspeaker, AEC and physical screen capture are hardware acceptance items and are not simulated."},
              },
              "failures": [r for r in results if not r["ok"]][:60],
              "cases": results}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1))
    d = deterministic_summary
    print(f"deterministic: {d['passed']}/{d['ran']} passed ({d['failed']} failed)")
    for cat, v in d["by_category"].items():
        print(f"  {cat}: {v['ok']}/{v['total']} ({v['rate']:.1%})")
    if model_layer["status"] == "ran":
        print(f"real model {model_layer['model']}: {model_layer['correct']}/{model_layer['asked']} "
              f"({model_layer['accuracy']:.1%}), p50 {model_layer['p50_s']} s")
    else:
        print("real model layer: not run (pass --model NAME to run the 100 subject questions)")
    print(f"total defined cases: {report['total_defined_cases']} -> {out}")
    return 0 if d["failed"] == 0 else 1


def _find_by_content(memory, content):
    rows = memory.retrieve_memories(limit=10**6, include_expired=True)
    return [r for r in rows if r.content == content]


def run_behavior(case, memory):
    # Tokens for retrieval checks; exact content is unique per behaviour case.
    op = case["op"]
    if op in ("save_global_fact", "save_global_pref"):
        cat = "fact" if op == "save_global_fact" else "preference"
        entry = memory.save_memory(case["content"], category=cat, scope="global", source="user")
        ref, ids = memory.recall_for_chat(case["content"], None)
        return (entry.memory_id in ids) == case["expect_retrievable"] and bool(ref) == case["expect_retrievable"], {"ids": len(ids)}
    if op == "save_project":
        entry = memory.save_memory(case["content"], category="knowledge", scope="project", project="Atlas", source="user")
        ref, ids = memory.recall_for_chat(case["content"], "Atlas")
        return entry.memory_id in ids and bool(ref), {"ids": len(ids)}
    if op == "reject_secret":
        try:
            memory.save_memory(case["content"], category="fact", scope="global", source="user")
            return False, "secret was accepted"
        except ValueError:
            rows = _find_by_content(memory, case["content"])
            return len(rows) == 0, {"stored": len(rows)}
    if op == "correct":
        rows = _find_by_content(memory, case["old"])
        if not rows:
            return False, "old content not found"
        memory.correct_memory(rows[0].memory_id, case["new"])
        return len(_find_by_content(memory, case["old"])) == 0 and len(_find_by_content(memory, case["new"])) == 1, {}
    if op == "forget":
        rows = _find_by_content(memory, case["content"])
        if not rows:
            return False, "content not found"
        deleted = memory.delete_memory(rows[0].memory_id)
        return deleted and len(_find_by_content(memory, case["content"])) == 0, {}
    if op == "dedupe":
        before = len(_find_by_content(memory, case["content"]))
        again = memory.save_memory(case["content"], category="preference", scope="global", source="user")
        after = _find_by_content(memory, case["content"])
        return before == 1 and len(after) == 1 and after[0].memory_id == again.memory_id, {"before": before, "after": len(after)}
    if op == "sensitive_recall_never":
        try:
            memory.save_memory(case["content"], category="fact", scope="global", source="user")
            return False, "secret was accepted"
        except ValueError:
            ref, ids = memory.recall_for_chat(case["content"], None)
            return not ids and "super-secret-value" not in ref, {}
    if op == "working_store":
        key = "bench-" + case["id"]
        memory.remember_working(key, case["content"])
        items = memory.working_context(key)
        memory.clear_working(key)
        return case["content"] in items, {"count": len(items)}
    if op == "working_expire":
        key = "bench-" + case["id"]
        memory.remember_working(key, case["content"], ttl=0.01)
        time.sleep(0.05)
        items = memory.working_context(key)
        memory.clear_working(key)
        return items == [], {"count": len(items)}
    if op == "project_isolation":
        entry = memory.save_memory(case["content"], category="knowledge", scope="project", project=case["project"], source="user")
        bad_ref, bad_ids = memory.recall_for_chat(case["content"], "OtherProject")
        good_ref, good_ids = memory.recall_for_chat(case["content"], case["project"])
        return entry.memory_id not in bad_ids and entry.memory_id in good_ids, {"leaked": len(bad_ids)}
    if op == "expire_cleanup":
        entry = memory.save_memory(case["content"], category="fact", scope="global", source="user",
                                   expires_at=time.time() - 5)
        removed = memory.delete_expired()
        rows = _find_by_content(memory, case["content"])
        return removed >= 1 and len(rows) == 0, {"removed": removed, "left": len(rows)}
    return False, "unknown operation"


def run_projects(projects_intel, tmp):
    """Four deterministic project-graph checks on synthetic folders; no real user paths."""
    cases, root = [], Path(tmp.name)
    ok_path = root / "sample"
    ok_path.mkdir()
    (ok_path / "README.md").write_text("# Sample\n\nA tiny demo project.\n")
    (ok_path / "package.json").write_text(json.dumps({"name": "sample", "version": "1.0.0",
                                                      "scripts": {"test": "node test.js"}}))
    (ok_path / "tests").mkdir()
    (ok_path / "tests" / "sample.test.js").write_text("// test\n")
    (ok_path / ".env").write_text("API_KEY=do-not-read-this-value\n")
    missing = root / "missing"
    secret_only = root / "secret-only"
    secret_only.mkdir()
    (secret_only / ".env").write_text("SECRET=should-never-appear\n")
    (secret_only / "README.md").write_text("# Secret Only\napi_key: sk-abcdefghijklmnopqrstuvwx\n")
    cases.append(("project-inspect", "sample exists, README/manifest/tests found, .env ignored",
                  lambda: (lambda r: r["readme"]["present"] and r["manifest"]["present"] and "test" in (r["manifest"].get("scripts") or [])
                           and r["tests"]["files"] == 1 and ".env" not in r["top_level"]
                           and "do-not-read-this-value" not in json.dumps(r))(projects_intel.inspect_project("sample", str(ok_path)))))
    cases.append(("project-missing", "missing directory reported without invented facts",
                  lambda: (lambda r: r["exists"] is False and r["deadlines"] == [] and r["health"]["state"] == "missing")(
                      projects_intel.inspect_project("missing", str(missing)))))
    cases.append(("project-no-invention", "project without dates has empty deadlines and no guessed status",
                  lambda: (lambda r: r["exists"] and r["deadlines"] == [] and r["items"] == [] and r["health"]["state"] == "ok")(projects_intel.inspect_project("sample", str(ok_path)))))
    cases.append(("project-secret-filter", "README secret line is filtered from inspection output",
                  lambda: (lambda r: "sk-abcdefghijklmnopqrstuvwx" not in json.dumps(r) and r["readme"]["present"])(projects_intel.inspect_project("secret-only", str(secret_only)))))
    out = []
    for i, (cid, label, fn) in enumerate(cases, 1):
        try:
            ok, detail = bool(fn()), label
        except Exception as exc:
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        out.append({"id": f"projects-{i:04d}", "category": "projects", "kind": "project_graph",
                    "layer": "deterministic", "ok": ok, "detail": detail})
    tmp.cleanup()
    return out


if __name__ == "__main__":
    raise SystemExit(main())
