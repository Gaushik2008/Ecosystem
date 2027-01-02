"""Reproducible layered assistant benchmark.

Deterministic layer (default): runs every behaviour case from assistant_v1.json
against the real local modules in an isolated temporary JARVIS_HUB_HOME. No
network, no model, no personal state.

Model layer (opt-in with --model): runs the 100 public subject questions from
screening_v1.json against a real provider/model through a genuine,
provider-specific adapter, recording real accuracy, latency, cost, errors and
memory consumption. Nothing is mocked and a provider that cannot be used fails
clearly instead of being silently substituted.

Benchmark modes:
  fast             Direct single-letter answer (direct-answer evaluation).
  balanced         Brief reasoning, then an explicit answer line.
  deep             Extended reasoning before the answer.
  tool-assisted    The model is asked to name and use an available tool.
  full-assistant   The request runs through the local JARVIS pipeline and the
                   answer is verified deterministically.

Examples:
  PYTHONPATH=src python3 benchmarks/intelligence/run_assistant.py
  PYTHONPATH=src python3 benchmarks/intelligence/run_assistant.py --model qwen3.5:4b --limit 20
  PYTHONPATH=src python3 benchmarks/intelligence/run_assistant.py --model qwen3.5:4b \
      --provider ollama --mode deep --limit 20
  PYTHONPATH=src python3 benchmarks/intelligence/run_assistant.py \
      --provider nvidia --model nvidia/nemotron-3.5-lightning-30b-a3b \
      --mode balanced --allow-cloud
"""
import argparse, contextlib, importlib.util, json, os, re, sys, tempfile, time
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(HERE))
DATA = HERE / "assistant_v1.json"
SCREENING = HERE / "screening_v1.json"

from adapters import adapter_for, available_providers, BenchmarkResult  # noqa: E402


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Benchmark modes: how the model is asked and how its answer is graded.
MODES = {
    "fast": {
        "instruction": "Answer with the single letter of the correct option and nothing else.",
        "max_tokens": 16,
        "grade": "letter",
    },
    "balanced": {
        "instruction": ("Think briefly, in at most three short sentences, then end with a line "
                        "of the form 'Answer: X' where X is the letter."),
        "max_tokens": 260,
        "grade": "answer_line",
    },
    "deep": {
        "instruction": ("Reason through the question step by step, checking edge cases, then "
                        "end with a line of the form 'Answer: X' where X is the letter."),
        "max_tokens": 700,
        "grade": "answer_line",
    },
    "tool-assisted": {
        "instruction": ("Name one relevant tool you would use for this question and why, then "
                        "answer. End with a line of the form 'Answer: X' where X is the letter."),
        "max_tokens": 400,
        "grade": "answer_line",
    },
    "full-assistant": {
        "instruction": None,  # handled by the local JARVIS pipeline
        "max_tokens": 0,
        "grade": "verified",
    },
}

# Benchmark metadata recorded in every checkpoint row so resumed runs can be
# validated against the exact dataset, provider, model and mode they were
# produced with.
BENCHMARK_VERSION = "2"
PROMPT_VERSION = "1"


def _dataset_fingerprint(path: Path) -> str:
    """Stable fingerprint of the dataset file used for a checkpoint run."""
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


# Metadata keys that every completed checkpoint row must carry.  A checkpoint
# missing any of these (or produced by a different run configuration) is
# rejected rather than silently mixed with new results.
CHECKPOINT_META_KEYS = (
    "benchmark_version", "dataset_fingerprint", "provider", "requested_model",
    "actual_model", "mode", "prompt_version", "id", "result",
    "error", "error_reason", "prompt_tokens", "completion_tokens", "total_s",
)


def prompt(q, mode):
    cfg = MODES[mode]
    base = f"{q['question']}\n\n" + "\n".join(f"{k}. {v}" for k, v in q["options"].items())
    if cfg["instruction"]:
        return base + "\n\n" + cfg["instruction"]
    return base


def pick(text, mode):
    """Grade a model answer for the multiple-choice screening questions."""
    if mode == "fast":
        import re
        m = re.match(r"\W*([ABCD])\b", text.strip())
        return m.group(1) if m else None
    if mode in ("balanced", "deep", "tool-assisted"):
        import re
        found = re.findall(r"Answer\s*[:\-]?\s*\**\(?([ABCD])\b", text, re.I)
        return found[-1].upper() if found else None
    return None


def _numbers_equal(actual, expected) -> bool:
    """Compare two benchmark numbers for exact equivalence (ints exact,
    decimals compared as strings after normalizing trailing zeros)."""
    if actual is None or expected is None:
        return actual is None and expected is None
    if type(actual) is int and type(expected) is int:
        return actual == expected
    try:
        from decimal import Decimal
        return Decimal(repr(actual)) == Decimal(repr(expected))
    except Exception:
        return actual == expected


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


def _find_by_content(memory, content):
    rows = memory.retrieve_memories(limit=10**6, include_expired=True)
    return [r for r in rows if r.content == content]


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


def _memory_usage_mb():
    try:
        import resource
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    except Exception:
        return None


def _base_row(q, args, mode):
    return {
        "id": q["id"], "subject": q["subject"], "difficulty": q["difficulty"],
        "type": q["type"], "expected": q["answer"],
        "provider": args.provider, "requested_model": args.model,
        "actual_model": None, "mode": mode, "prompt_version": PROMPT_VERSION,
        "benchmark_version": BENCHMARK_VERSION,
        "dataset_fingerprint": _dataset_fingerprint(SCREENING),
        "config": {"max_tokens": MODES[mode]["max_tokens"], "timeout": args.timeout},
        "layer": "real_model", "result": None,
        "error": None, "error_reason": None,
        "prompt_tokens": 0, "completion_tokens": 0,
        "total_s": None, "first_token_s": None,
        "response_received": False, "valid_format": False,
        "answer_correctness": None, "factual_support": None,
        "mathematical_correctness": None, "tool_execution_success": None,
        "verification_coverage": False, "unsupported_claim": False,
        "abstention": False, "text": "", "picked": None,
        "verified": False, "verification_issues": [], "correct": False,
    }


def _record_metrics(row, verdict, tool_success=None):
    """Fold a verification verdict and optional tool result into a row's
    separated metrics.  Correctness credit comes only from an independent
    expected-answer or deterministic-math check - never from non-empty output."""
    row["response_received"] = bool(verdict.get("response_received"))
    row["valid_format"] = bool(verdict.get("valid_format"))
    row["answer_correctness"] = verdict.get("answer_correctness")
    row["factual_support"] = verdict.get("factual_support")
    row["mathematical_correctness"] = verdict.get("mathematical_correctness")
    row["tool_execution_success"] = tool_success
    row["verification_coverage"] = bool(verdict.get("verification_coverage"))
    row["verified"] = bool(verdict.get("ok"))
    row["verification_issues"] = list(verdict.get("issues") or [])
    row["abstention"] = "abstained" in list(verdict.get("issues") or [])
    row["unsupported_claim"] = (
        row["response_received"] and row["valid_format"] and not row["abstention"]
        and row["answer_correctness"] is not True
        and row["mathematical_correctness"] is not True)
    row["correct"] = bool(
        row["answer_correctness"] is True or row["mathematical_correctness"] is True)
    row["result"] = ("correct" if row["correct"]
                     else ("error" if row.get("error") else "incorrect"))


def _execute_real_tool(q):
    """Execute a real authorised tool when one applies to the question.

    Numerical / computed questions are evaluated with the deterministic
    expression tool.  Returns (success, result).  When no authorised tool
    applies, returns (None, None) so the mode does not fake tool use.
    """
    if q.get("type") != "numerical" and not q.get("computed"):
        return None, None
    from jarvis_hub import intelligence
    expression = _extract_benchmark_expression(q["question"])
    if not expression:
        return None, None
    try:
        result = intelligence.evaluate_expression(expression)
        return result is not None, result
    except Exception:
        return False, None


_NUMBER_CHUNK = re.compile(r"[A-Za-z0-9 .,+\-*/^()%]+$")


def _extract_benchmark_expression(question: str):
    """Best-effort extraction of a standalone arithmetic expression from a
    numerical benchmark question.  Returns None when none is clearly present."""
    if not isinstance(question, str):
        return None
    # Look for an explicit "X op Y" or trailing "= ?" expression.
    m = re.search(r"(-?\d+(?:\.\d+)?)\s*([+\-*/x×])\s*(-?\d+(?:\.\d+)?)", question)
    if m:
        op = "*" if m.group(2) in ("x", "×") else m.group(2)
        return f"{m.group(1)} {op} {m.group(3)}"
    return None


def _load_checkpoint_rows(checkpoint):
    """Read a checkpoint JSONL file, skipping blank and incomplete/corrupt
    lines so an interrupted run can be recovered safely."""
    rows = []
    if not checkpoint.exists():
        return rows
    for line in checkpoint.read_text().splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            # Incomplete JSON line from an interrupted write: skip safely.
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _validate_checkpoint_compatible(rows, args, mode, fingerprint):
    """Reject a checkpoint that was not produced by this exact run
    configuration (version, dataset, provider, model, mode)."""
    if not rows:
        return
    for row in rows:
        for key in CHECKPOINT_META_KEYS:
            if key not in row:
                sys.exit(f"Checkpoint row {row.get('id')} is missing required field '{key}'; "
                         "refusing to resume an incompatible checkpoint.")
        if (row.get("benchmark_version") != BENCHMARK_VERSION
                or row.get("dataset_fingerprint") != fingerprint
                or row.get("provider") != args.provider
                or row.get("requested_model") != args.model
                or row.get("mode") != mode):
            sys.exit("Checkpoint was produced by a different benchmark run "
                     "(version/dataset/provider/model/mode mismatch); refusing to resume.")


def _run_full_assistant(adapter, q, args, mode):
    """Execute the actual JARVIS request pipeline for one question in isolated
    application state: normalise, resolve intent, retrieve memory, classify
    privacy, route the model, execute a real tool when applicable, generate an
    answer with the real model, then verify against the independent expected
    answer."""
    from jarvis_hub import intelligence, model_router
    t0 = time.monotonic()
    row = _base_row(q, args, mode)
    try:
        # 1. Input normalisation.
        normalized = intelligence.normalize(q["question"])
        # 2. Intent resolution.
        intent = intelligence.classify_intent(normalized)
        row["intent"] = intent.get("primary")
        # 3. Memory retrieval (isolated, empty in benchmark home).
        memory_ref, memory_ids = intelligence.retrieve_memory(normalized, None)
        row["memory_ids"] = memory_ids
        # 4. Privacy classification.
        privacy = model_router.classify(q["question"])
        row["privacy_classification"] = privacy.get("label")
        # 5. Model routing.
        route = model_router.route(q["question"], memory=False)
        row["route"] = {k: route.get(k) for k in ("provider", "model", "local", "why")}
        # 6. Tool execution when applicable (real tool, not a description).
        tool_success, tool_result = _execute_real_tool(q)
        row["tool_result"] = tool_result
        # 7. Answer generation with the real model through the adapter.
        prompt_text = prompt(q, mode)
        max_tokens = 256  # full-assistant generates a short committed answer
        res: BenchmarkResult = adapter.run(args.model, prompt_text, max_tokens, stream=False)
        row.update(res.to_dict())
        row["total_s"] = round(time.monotonic() - t0, 3)
        row["actual_model"] = res.model_used or args.model
        # 8. Verification against the independent expected answer.
        verdict = intelligence.verify_answer_safe(
            q["question"], res.text, expected=q["answer"],
            pipeline={"verification": {"math": intelligence._simple_math(normalized)}})
        row["intent_detail"] = intent
        _record_metrics(row, verdict, tool_success)
    except AdapterError as exc:
        row.update(error=exc.reason, error_reason="provider_unusable",
                   provider=exc.provider, model=exc.model,
                   total_s=round(time.monotonic() - t0, 3))
        _record_metrics(row, intelligence._verification_failed_record())
    except Exception as exc:  # timeout, connection reset, bad JSON
        row.update(error=type(exc).__name__, error_reason="unexpected",
                   total_s=round(time.monotonic() - t0, 3))
        _record_metrics(row, intelligence._verification_failed_record())
    return row


def run_model_layer(args, screening, checkpoint):
    """Run the 100 public subject questions against a real provider/model.

    Every checkpoint row records the full run metadata (benchmark version,
    dataset fingerprint, provider, requested/actual model, mode, prompt
    version, config, case ID, result, error information, token consumption
    and latency).  Resuming combines previously completed rows with newly
    executed ones and never double counts.  Incompatible checkpoints are
    rejected.  Incomplete/corrupt JSON lines are skipped safely.
    """
    provider_name = args.provider
    if provider_name != "ollama" and not args.allow_cloud:
        sys.exit("Refusing to use a cloud provider without --allow-cloud.")
    try:
        adapter_cls = adapter_for(provider_name)
    except AdapterError as exc:
        sys.exit(str(exc))
    adapter = adapter_cls(timeout=args.timeout)
    # Validate provider + model up front; fail clearly if it cannot be used.
    try:
        adapter.validate(args.model)
    except AdapterError as exc:
        sys.exit(f"Provider {exc.provider} cannot be used: {exc.reason}")

    mode = args.mode
    if mode not in MODES:
        sys.exit(f"Unknown benchmark mode '{mode}'. Choices: {', '.join(sorted(MODES))}")

    fingerprint = _dataset_fingerprint(SCREENING)
    checkpoint.parent.mkdir(parents=True, exist_ok=True)

    # Recover previously completed rows, skipping incomplete JSON lines.
    previous_rows = _load_checkpoint_rows(checkpoint)
    _validate_checkpoint_compatible(previous_rows, args, mode, fingerprint)
    done = {row["id"] for row in previous_rows if row.get("id")}
    todo = [q for q in screening if q["id"] not in done]
    if args.limit:
        todo = todo[:args.limit]

    # Isolated application state: full-assistant runs must not touch personal
    # JARVIS state or shared memory.
    saved_env = {k: os.environ.get(k) for k in ("JARVIS_HUB_HOME", "JARVIS_HUB_SEMANTIC")}
    isolated = tempfile.TemporaryDirectory(prefix="jarvis-bench-model-")
    os.environ["JARVIS_HUB_HOME"] = isolated.name
    os.environ["JARVIS_HUB_SEMANTIC"] = "0"

    results = list(previous_rows)
    began = time.monotonic()
    try:
        with checkpoint.open("a") as handle:
            for q in todo:
                if mode == "full-assistant":
                    row = _run_full_assistant(adapter, q, args, mode)
                else:
                    row = _base_row(q, args, mode)
                    t0 = time.monotonic()
                    try:
                        prompt_text = prompt(q, mode)
                        max_tokens = MODES[mode]["max_tokens"]
                        stream = mode != "full-assistant"
                        res: BenchmarkResult = adapter.run(args.model, prompt_text, max_tokens, stream)
                        row.update(res.to_dict())
                        row["actual_model"] = res.model_used or args.model
                        row["total_s"] = round(time.monotonic() - t0, 3)
                        if mode == "tool-assisted":
                            # Execute a real authorised tool rather than merely
                            # asking the model to describe tool use.
                            tool_success, tool_result = _execute_real_tool(q)
                            row["tool_result"] = tool_result
                            verdict = intelligence.verify_answer_safe(
                                q["question"], res.text, expected=q["answer"],
                                pipeline={"verification": {"math": intelligence._simple_math(
                                    intelligence.normalize(q["question"]))}})
                            _record_metrics(row, verdict, tool_success)
                        else:
                            picked = pick(res.text, mode)
                            row["picked"] = picked
                            row["correct"] = bool(picked == q["answer"])
                            row["result"] = ("correct" if row["correct"]
                                             else ("error" if row.get("error") else "incorrect"))
                            row["verification_coverage"] = False
                    except AdapterError as exc:
                        row.update(error=exc.reason, error_reason="provider_unusable", correct=False,
                                   provider=exc.provider, model=exc.model,
                                   total_s=round(time.monotonic() - t0, 3))
                    except Exception as exc:  # timeout, connection reset, bad JSON
                        row.update(error=type(exc).__name__, error_reason="unexpected",
                                   correct=False, total_s=round(time.monotonic() - t0, 3))
                results.append(row)
                handle.write(json.dumps(row) + "\n")
                handle.flush()
                print(row["id"], "ok" if row.get("correct") else "--",
                      row.get("model_used", row.get("model")), row.get("total_s"),
                      row.get("error", ""), flush=True)
    finally:
        for k, v in saved_env.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v
        isolated.cleanup()

    # Metrics combine previous and newly executed results; duplicates impossible
    # because completed ids are skipped on resume.
    correct = sum(1 for r in results if r.get("correct") is True)
    asked = len(results)
    times = sorted(r["total_s"] for r in results if r.get("total_s") is not None)
    errors = sum(1 for r in rows_errors(results))
    memory = _memory_usage_mb()
    total_tokens = sum((r.get("usage") or {}).get("prompt_tokens", 0) or 0 for r in results)
    completion_tokens = sum((r.get("usage") or {}).get("completion_tokens", 0) or 0 for r in results)
    cost = sum(r.get("cost_usd") or 0 for r in results if r.get("cost_usd") is not None) or None
    # Separated metric rates.
    def rate(field):
        vals = [r[field] for r in results if r.get(field) is not None]
        return round(sum(1 for v in vals if v is True) / len(vals), 4) if vals else None
    return {
        "status": "ran", "provider": provider_name, "model": args.model, "mode": mode,
        "benchmark_version": BENCHMARK_VERSION, "dataset_fingerprint": fingerprint,
        "prompt_version": PROMPT_VERSION,
        "asked": asked, "correct": correct,
        "accuracy": round(correct / asked, 4) if asked else None,
        "response_received_rate": rate("response_received"),
        "valid_format_rate": rate("valid_format"),
        "answer_correctness_rate": rate("answer_correctness"),
        "factual_support_rate": rate("factual_support"),
        "mathematical_correctness_rate": rate("mathematical_correctness"),
        "tool_execution_success_rate": rate("tool_execution_success"),
        "verification_coverage_rate": rate("verification_coverage"),
        "unsupported_claim_rate": rate("unsupported_claim"),
        "abstention_rate": rate("abstention"),
        "p50_s": times[len(times)//2] if times else None,
        "p95_s": times[int(len(times)*0.95)-1] if times else None,
        "max_s": round(max(times), 3) if times else None,
        "errors": errors, "elapsed_s": round(time.monotonic()-began, 2),
        "prompt_tokens": total_tokens, "completion_tokens": completion_tokens,
        "cost_usd": round(cost, 6) if cost is not None else None,
        "peak_memory_mb": memory, "cases": results,
    }


def rows_errors(results):
    return [r for r in results if r.get("error")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE / "results" / "assistant_v1.json"))
    ap.add_argument("--model", default="", help="optional model for the 100 subject questions")
    ap.add_argument("--provider", default="ollama", choices=["ollama", "nvidia", "groq"])
    ap.add_argument("--mode", default="fast", choices=sorted(MODES),
                    help="benchmark mode: fast, balanced, deep, tool-assisted, full-assistant")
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
                    expression = case.get("expression") or f"{case['a']} {case['op']} {case['b']}"
                    out = intelligence.evaluate_expression(expression)
                    healthy = intelligence.verify_answer(expression, f"The answer is {case['expected']}.")
                    ok = bool(out is not None and _numbers_equal(out, case["expected"]) and healthy["ok"])
                    detail = out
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
                             "ok": sum(r["ok"] for r in results),
                             "failed": sum(not r["ok"] for r in results),
                             "by_category": {k: {**v, "rate": round(v["ok"]/v["total"], 4) if v["total"] else 0.0}
                                             for k, v in sorted(by_category.items())}}
    out = Path(args.out)
    model_layer = {"status": "not_run",
                   "available_providers": available_providers(),
                   "note": "Subject-knowledge accuracy is only reported when a real model is run."}
    if args.model:
        checkpoint = out.with_name(out.stem + "_model_checkpoint.jsonl")
        model_layer = run_model_layer(args, screening, checkpoint)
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
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1))
    d = deterministic_summary
    print(f"deterministic: {d['ok']}/{d['ran']} passed ({d['failed']} failed)")
    for cat, v in d["by_category"].items():
        print(f"  {cat}: {v['ok']}/{v['total']} ({v['rate']:.1%})")
    if model_layer["status"] == "ran":
        print(f"real model {model_layer['provider']}/{model_layer['model']} [{model_layer['mode']}]: "
              f"{model_layer['correct']}/{model_layer['asked']} "
              f"({model_layer['accuracy']:.1%}), p50 {model_layer['p50_s']} s, "
              f"errors {model_layer['errors']}, peak memory {model_layer['peak_memory_mb']} MB")
    else:
        print("real model layer: not run (pass --model NAME to run the 100 subject questions)")
        prov = available_providers()
        print("  configured providers:", {k: v["configured"] for k, v in prov.items()})
    print(f"total defined cases: {report['total_defined_cases']} -> {out}")
    return 0 if d["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
