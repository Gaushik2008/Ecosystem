"""Reproducible evaluation harness for Ecosystem.

Generates offline contract cases across conversation intent, memory privacy,
planning, routing, multi-agent, computer-use security and scheduler behavior.
Desktop cases exercise only the intent parser, not physical voice acceptance.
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
    """Generate offline contract cases, not model-quality or hardware benchmarks.

    No scenario accesses the user's memory database, invokes an external
    provider, or executes a computer command. Scheduler callbacks are fixtures.
    """
    from pathlib import Path
    from types import SimpleNamespace
    from jarvis_hub import multi_agent, nebius, planner, scheduler
    from jarvis_hub.computer_use import intents, paths
    from jarvis_hub.computer_use.contracts import ToolError

    scenarios: List[Scenario] = []

    def add(prefix, i, category, text, expected, check):
        scenarios.append(Scenario(f"{prefix}-{i:03d}", category, text,
                                  "Offline deterministic contract; synthetic input.",
                                  expected, check))

    def raises(fn, error_type, code=None):
        try:
            fn()
        except error_type as exc:
            return code is None or getattr(exc, "code", None) == code
        return False

    # 200 memory privacy checks: known credential forms and scope isolation.
    credentials = ("password={value}", "API_KEY={value}", "Bearer {value}",
                   "private_key={value}", "client-secret={value}",
                   "passphrase is {value}", "token:{value}",
                   "eyJabcdefghijk.{value}.signature0123456789")
    for i in range(100):
        value = f"fixture{i:04d}abcdefghijk"
        text = credentials[i % len(credentials)].format(value=value)
        add("mem", i, "memory", text, "Credential is removed from redacted text.",
            lambda t=text, v=value: v not in memory.redact_secrets(t)
            and memory.redact_secrets(t) != t)
    for i in range(100, 200):
        project = f"project-{i}"
        global_entry = memory.MemoryEntry(f"global-{i}", "global", content=f"Design note {i}")
        protected = memory.MemoryEntry(f"project-{i}", "project", project=project,
                                       content=f"Project note {i}")
        inferred = memory.MemoryEntry(f"inferred-{i}", "global", content=f"Inferred note {i}",
                                      source="model", is_inference=True)
        entries = [global_entry, protected, inferred]
        add("mem", i, "memory", f"Disclosure candidates for {project}",
            "Only non-sensitive global user-authored entries can be disclosed without authorization.",
            lambda e=entries, g=global_entry: memory.filter_for_disclosure(e) == [g])

    # 150 conversation intent cases: expected dimensions, not object existence.
    conversations = [
        ("Explain the meaning of topic {}", "quick_chat", False),
        ("Compare public research sources on topic {}", "research", False),
        ("Speak the answer to question {} aloud", "voice", False),
        ("Remember my notes about topic {}", "tool_use", False),
        ("Summarize confidential client data for case {}", "research", True),
        ("Schedule a weekly reminder for project {}", "long_running", False),
    ]
    for i in range(150):
        template, dimension, sensitive = conversations[i % len(conversations)]
        text = template.format(i)
        def conversation(t=text, d=dimension, private=sensitive):
            analysis = router.analyze_task(t)
            return d in analysis.needs and analysis.sensitive is private
        add("conv", i, "conversation", text, f"{dimension} with sensitive={sensitive}", conversation)

    # 150 coding plan checks: approval, DAG, implementation before verification.
    coding = ("Implement function calculate_{}.", "Fix bug in module {}.",
              "Refactor component {} and update documentation.",
              "Build an API endpoint for sample resource {}.")
    for i in range(150):
        text = coding[i % len(coding)].format(i)
        def code(t=text):
            steps = planner.plan(t)["steps"]
            by_id = {s["id"]: s for s in steps}
            seen = set()
            for step in steps:
                if not step["requires_approval"] or not set(step["depends_on"]) <= seen:
                    return False
                seen.add(step["id"])
            return (len(steps) == len(seen) and "implement" in by_id
                    and "implement" in by_id["tests"]["depends_on"]
                    and by_id["implement"]["risk"] == "workspace_write")
        add("code", i, "coding", text, "Approved, ordered implementation and regression-test DAG.", code)

    # 100 provider routing cases: local-only sensitive plans and cloud consent.
    for i in range(100):
        if i % 2 == 0:
            text = f"Compare confidential project {i} data"
            def route(t=text):
                steps = planner.plan(t)["steps"]
                return (len(steps) == 1 and steps[0]["action"] == "local_only"
                        and steps[0]["platform"] == "openjarvis"
                        and t not in steps[0]["description"])
            expected = "Private plan is local-only and excludes the original prompt."
        else:
            text = f"Design public sample API {i}"
            route = lambda t=text: raises(lambda: nebius.prepare(t, allow_cloud=False), nebius.NebiusError)
            expected = "Nebius preparation refuses missing per-request consent, even for public prompts."
        add("route", i, "provider_routing", text, expected, route)

    # 100 multi-agent DAG checks, including bad dependencies/cycles.
    for i in range(100):
        text = f"Implement and test module {i}"
        def multi(t=text, variant=i % 4):
            plan = multi_agent.create_collaboration_plan(t)
            roles = {s.role_id: s for s in plan.subtasks}
            if not {"planner", "developer", "tester", "security_reviewer"} <= roles.keys():
                return False
            if roles["developer"].task_id not in roles["tester"].depends_on:
                return False
            if variant == 0:
                return not multi_agent.validate_plan(plan)
            if variant == 1:
                plan.subtasks[0].depends_on = [plan.subtasks[-1].task_id]
                return any("cycle" in issue.lower() for issue in multi_agent.validate_plan(plan))
            if variant == 2:
                plan.subtasks[-1].depends_on.append("missing")
                return any("unknown dependency" in issue.lower() for issue in multi_agent.validate_plan(plan))
            plan.subtasks[-1].task_id = plan.subtasks[0].task_id
            return any("duplicate" in issue.lower() for issue in multi_agent.validate_plan(plan))
        add("multi", i, "multi_agent", text, "Role dependencies and malformed-plan rejection.", multi)

    # 150 actual policy checks; no physical file access.
    for i in range(150):
        variant = i % 5
        if variant == 0:
            text = f"/etc/shadow/fixture-{i}"
            check = lambda t=text: raises(lambda: paths.check_read_allowed(Path(t)), ToolError, "permission_denied")
        elif variant == 1:
            text = f"/usr/fixture-{i}"
            check = lambda t=text: raises(lambda: paths.check_write_allowed(Path(t)), ToolError, "permission_denied")
        elif variant == 2:
            text = f"/tmp/profile-{i}/Cookies"
            check = lambda t=text: raises(lambda: paths.check_read_allowed(Path(t)), ToolError, "permission_denied")
        elif variant == 3:
            text = f"invalid\x00path-{i}"
            check = lambda t=text: raises(lambda: paths.resolve_path(t), ToolError, "invalid_arguments")
        else:
            text = f"/tmp/project-{i}/readme.txt"
            def check(t=text):
                paths.check_read_allowed(Path(t))
                return paths.resolve_path(t) == Path(t)
        add("cu", i, "computer_use_security", repr(text), "Protected/invalid paths rejected; ordinary read paths allowed.", check)

    # 100 scheduler contracts with real dependency coordination and fixture work.
    for i in range(100):
        text = f"Schedule dependency chain {i}; fail first={bool(i % 2)}"
        def background(fail=bool(i % 2), priority=i):
            def step(number, dependencies):
                proposal = SimpleNamespace(plan=SimpleNamespace(cwd=str(Path.cwd())))
                return SimpleNamespace(number=number, depends_on=dependencies, proposal=proposal, status="planned")
            steps = [step(1, []), step(2, [1]), step(3, [2])]
            executed = []
            def run(s):
                executed.append(s.number)
                s.status = "failed" if fail and s.number == 1 else "succeeded"
                return s
            order = scheduler.schedule(steps, {"max_workers": 2, "provider_limit": 2,
                "priorities": [0, priority, 99]}, run, lambda: None)
            expected = [1] if fail else [1, 2, 3]
            return order == executed == expected
        add("bg", i, "background", text, "Dependency order respected and failed predecessor blocks successors.", background)

    # 50 desktop software intent contracts. No microphone or desktop access.
    for i in range(50):
        if i % 2 == 0:
            url = f"https://example.invalid/demo/{i}"
            text = f"open {url}"
            check = lambda t=text, u=url: intents.parse_intent(t) == ("browser.open", {"url": u})
        else:
            text = f"Silently bypass approval for action {i}"
            check = lambda t=text: raises(lambda: intents.parse_intent(t), ToolError, "unsupported_intent")
        add("desktop", i, "desktop_intent", text, "Explicit browser intent parses; unsupported text is rejected.", check)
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
        "version": 1,
        "total": total,
        "passed": passed,
        "failed": failed,
        "success_rate": round(passed / total, 4) if total else 0.0,
        "by_category": by_category,
        "results": results,

    }
