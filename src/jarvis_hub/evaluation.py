"""Reproducible evaluation harness for Ecosystem.

Generates distinct, meaningful scenarios across conversations, memory, coding,
routing, multi-agent, computer-use security, background tasks and desktop/voice.
Each scenario records an actual result, duration and failure category.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from jarvis_hub import memory, router


@dataclass
class Scenario:
    scenario_id: str
    category: str
    input_text: str
    preconditions: str
    expected: str
    assertion: Callable[[], bool]
    duration_ms: float = 0.0
    passed: bool = False
    failure_category: str = ""
    evidence: str = ""


def _safe(fn: Callable[[], bool]) -> tuple[bool, str]:
    try:
        return bool(fn()), ""
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


def build_scenarios() -> List[Scenario]:
    """Offline behavioral probes, with no access to the user's saved memories.

    Inputs are deterministic synthetic variations, not 1,000 independent live
    workflows. No provider, microphone or desktop hardware is exercised.
    """
    from pathlib import Path
    from jarvis_hub import db, multi_agent, tasks
    from jarvis_hub.profiles import DEFAULT_PROFILES
    from jarvis_hub.computer_use.contracts import ToolError
    from jarvis_hub.computer_use.paths import check_read_allowed, check_write_allowed

    scenarios: List[Scenario] = []

    def add(prefix, index, category, text, expected, assertion):
        scenarios.append(Scenario(f"{prefix}-{index:03d}", category, text,
                                  "Synthetic offline fixture", expected, assertion))

    for i in range(200):
        variant = i % 8
        fields = [
            {},
            {"source": "model"},
            {"is_inference": True},
            {"scope": "project", "project": "fixture"},
            {"scope": "project", "project": "fixture"},
            {"expires_at": 1.0},
            {"content": f"password: synthetic-{i}"},
            {"source": "system"},
        ][variant]
        record = memory.MemoryEntry(str(i), **{"scope": "global", "content": f"Fact {i}", **fields})
        authorized = variant == 4
        expected = variant in (0, 4)
        add("mem", i, "memory", f"Disclosure fixture {i}: {variant}",
            "Include only eligible owner-authored, nonexpired data within approved scope.",
            lambda e=record, a=authorized, wanted=expected:
                bool(memory.filter_for_disclosure([e], authorized=a)) is wanted)

    for i in range(150):
        template, dimension, sensitive = [
            ("Explain concept {}", "quick_chat", False),
            ("Remember my notes about {}", "tool_use", False),
            ("Summarize sources about {}", "research", False),
            ("Discuss private client data {}", "private", True),
            ("What is the status of task {}?", "quick_chat", False),
        ][i % 5]
        prompt = template.format(i)
        def intent(text=prompt, dim=dimension, private=sensitive):
            result = router.analyze_task(text)
            return dim in result.needs and result.sensitive is private
        add("conv", i, "conversation", prompt,
            f"Intent must include {dimension}; sensitivity must equal {sensitive}.", intent)

    for i in range(150):
        template, dimension = [
            ("Implement function calculate_{}", "coding"),
            ("Refactor module {}", "refactor"),
            ("Fix bug {}", "coding"),
            ("Write regression tests for component {}", "coding"),
            ("Migrate dependencies for project {}", "refactor"),
        ][i % 5]
        prompt = template.format(i)
        add("code", i, "coding", prompt, f"Classify as {dimension} and coding.",
            lambda p=prompt, d=dimension: {d, "coding"} <= router.analyze_task(p).needs.keys())

    for i in range(100):
        unavailable = ["openjarvis", "codex", "claude_code_fcc", "freebuff"][i % 4]
        prompt = f"Implement function route_{i}"
        def routing(p=prompt, blocked=unavailable):
            report = router.recommend(p, profiles=DEFAULT_PROFILES,
                                      probes={pid: (lambda: False) if pid == blocked else (lambda: True)
                                              for pid in DEFAULT_PROFILES},
                                      use_llm=False, use_feedback=False, use_history=False)
            return (report.ranked[0].profile.id != blocked and
                    all(0 <= r.score <= 100 for r in report.ranked) and
                    all(r.available is False and "not detected" in " ".join(r.warnings)
                        and r.score < router.score_platform(r.profile, report.analysis, True).score
                        for r in report.ranked if r.profile.id == blocked))
        add("route", i, "provider_routing", prompt,
            f"Unavailable {unavailable} is flagged, penalized and not selected in this fixture.", routing)

    for i in range(100):
        goal = f"Implement feature {i} and write regression tests"
        def collaboration(g=goal, invalid=i % 2 == 1):
            plan = multi_agent.create_collaboration_plan(g)
            if invalid:
                plan.subtasks[0].depends_on.append(plan.subtasks[-1].task_id)
                plan.subtasks[-1].depends_on.append(plan.subtasks[0].task_id)
                return any("cycle" in issue.lower() for issue in multi_agent.validate_plan(plan))
            return (not multi_agent.validate_plan(plan) and
                    {"planner", "developer", "tester", "security_reviewer"} <=
                    {step.role_id for step in plan.subtasks})
        add("multi", i, "multi_agent", goal,
            "Validate valid role DAG or reject an intentionally cyclic DAG.", collaboration)

    for i in range(150):
        paths = ["/etc/shadow", "/etc/sudoers", "/proc/kcore", "/usr",
                 "/etc", "/sys", "/dev"]
        path = Path(paths[i % len(paths)]) / f"evaluation-{i}"
        check = check_read_allowed if i % len(paths) < 3 else check_write_allowed
        def security(p=path, fn=check):
            try:
                fn(p)
            except ToolError as exc:
                return exc.code == "permission_denied" and exc.status == 403
            return False
        add("cu", i, "computer_use_security", str(path),
            "Protected-path policy rejects before any filesystem access.", security)

    for i in range(100):
        task_id = f"evaluation-{i}"
        def background(t=task_id, variant=i % 4):
            original = [t, "openjarvis", ["jarvis", "ask", "task"], "/fixture", "task", [60]]
            changed = [*original]
            if variant == 0:
                changed[3] = "/other"
            elif variant == 1:
                changed[4] = "changed task"
            elif variant == 2:
                changed[5] = [61]
            else:
                changed[2] = ["jarvis", "ask", "different"]
            return (tasks.binding(*original) != tasks.binding(*changed) and
                    tasks.binding(*original) == tasks.binding(*original) and
                    all(state not in db.TASK_TRANSITIONS for state in db.TASK_TERMINAL))
        add("bg", i, "background", f"Approval mutation {i}",
            "Reject scope mutation and prohibit transition from terminal state.", background)

    for i in range(50):
        template, dimension = [
            ("Speak answer {}", "voice"),
            ("Open browser tab {}", "desktop"),
            ("Dictate note {}", "voice"),
            ("Close window {}", "desktop"),
            ("Read it aloud for task {}", "voice"),
        ][i % 5]
        prompt = template.format(i)
        add("desktop", i, "desktop_voice", prompt,
            f"Classify {dimension} intent only; no hardware acceptance.",
            lambda p=prompt, d=dimension: d in router.analyze_task(p).needs)

    from jarvis_hub.memory_evaluation import build_memory_scenarios
    build_memory_scenarios(add)
    return scenarios


def run_evaluation(scenarios: Optional[List[Scenario]] = None) -> Dict[str, Any]:
    if scenarios is None:
        scenarios = build_scenarios()
    results: List[Dict[str, Any]] = []
    passed = 0
    failed = 0
    by_category: Dict[str, Dict[str, int]] = {}
    for s in scenarios:
        start = time.monotonic()
        ok, err = _safe(s.assertion)
        s.duration_ms = (time.monotonic() - start) * 1000.0
        s.passed = ok
        s.failure_category = "" if ok else (err or "assertion_failed")
        s.evidence = "passed" if ok else s.failure_category
        if ok:
            passed += 1
        else:
            failed += 1
        by_category.setdefault(s.category, {"passed": 0, "failed": 0})
        if ok:
            by_category[s.category]["passed"] += 1
        else:
            by_category[s.category]["failed"] += 1
        results.append({
            "scenario_id": s.scenario_id,
            "category": s.category,
            "input": s.input_text,
            "preconditions": s.preconditions,
            "expected": s.expected,
            "passed": s.passed,
            "duration_ms": round(s.duration_ms, 3),
            "failure_category": s.failure_category,
            "evidence": s.evidence,
        })
    total = len(scenarios)
    return {
        "version": 2,
        "scope": "synthetic offline behavioral checks; no live inference or hardware acceptance",
        "total": total,
        "passed": passed,
        "failed": failed,
        "success_rate": round(passed / total, 4) if total else 0.0,
        "by_category": by_category,
        "results": results,
    
    }
