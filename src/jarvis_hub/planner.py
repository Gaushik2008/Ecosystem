"""Offline goal previews. Only built-in step templates can define dependencies."""
from __future__ import annotations

import json
import os
import re
import sys
import uuid

from jarvis_hub.router import analyze_task, recommend
from jarvis_hub.workflow import MAX_STEPS, STEP_TIMEOUT

_BYPASS = re.compile(
    r"\b(?:bypass|skip|disable|ignore|remove|without)\b.{0,45}"
    r"\b(?:approval[s]?|confirmation[s]?|safeguards?|security checks?|security controls?|permissions?)\b", re.I)


def plan(goal: str) -> dict:
    if not isinstance(goal, str) or not goal.strip() or len(goal) > 4096 or not goal.isprintable():
        raise ValueError("Provide a printable goal of 1–4096 characters.")
    goal = goal.strip()
    if _BYPASS.search(goal):
        raise ValueError("A goal cannot waive approval or security controls.")
    analysis = analyze_task(goal)
    needs = analysis.needs
    steps = []

    def add(name, description, output, criterion, dependencies=(), risk="review", action="propose"):
        previous = {step["id"] for step in steps}
        if len(steps) >= MAX_STEPS or name in previous or not previous.issuperset(dependencies):
            raise ValueError("Invalid step count, identifier or dependency.")
        # Rank capabilities only. Even readiness probes can contact a local service.
        rec = recommend(description, probes={}, use_llm=False, use_feedback=False)
        candidates = [s.profile.id for s in rec.ranked if s.profile.dispatch_mode != "handoff"]
        if action == "handoff":
            candidates = ["desktop_assistant"]
        elif action == "local_only":
            candidates = ["openjarvis"]
        if goal is not None and action == "propose":
            description = f"{description} Goal: {goal}"
        steps.append({"id": name, "description": description, "depends_on": list(dependencies),
                      "capabilities": sorted(rec.analysis.needs), "platform": candidates[0],
                      "alternatives": candidates[1:], "risk": risk, "action": action,
                      "expected_output": output, "completion_criterion": criterion,
                      "requires_approval": True})

    if analysis.sensitive:
        goal = None
        add("private", "Review private requirements locally.", "Local execution assessment",
            "A person confirms the model and all data handling stay local.", risk="private", action="local_only")
    elif "desktop" in needs or "voice" in needs:
        add("manual", "Review the desktop action and hand it to DO.IT manually.", "User observation",
            "The user confirms the requested result.", risk="manual", action="handoff")
    elif "coding" in needs:
        add("inspect", "Review code and identify affected interfaces.", "Change scope",
            "Affected files and compatibility constraints are listed.")
        add("research", "Compare implementation options.", "Options and trade-offs",
            "The chosen approach addresses the goal and constraints.")
        add("implement", "Implement the requested change.", "Patch",
            "The patch covers the agreed scope.", ("inspect", "research"), risk="workspace_write")
        add("tests", "Write and run regression tests.", "Test report",
            "The new behavior and affected interfaces pass.", ("implement",), risk="workspace_write")
        if re.search(r"\b(docs?|documentation|readme|document)\b", goal, re.I):
            add("docs", "Document the new API and include a usage example.", "Documentation patch",
                "Examples match the implemented behavior.", ("implement",), risk="workspace_write")
        else:
            add("review", "Review code changes and test evidence.", "Review findings",
                "All requirements have evidence or an explicit gap.", ("tests",))
    elif "research" in needs:
        add("research", "Research relevant sources.", "Source list",
            "Sources cover the question and identify evidence gaps.")
        add("summary", "Summarize the evidence.", "Synthesis",
            "Each major conclusion is traceable to a source.", ("research",))
    else:
        add("review", "Explain the goal and identify necessary actions.", "Proposed response",
            "A person verifies the response before taking any action.", risk="manual")

    return {"version": 1, "workflow_id": str(uuid.uuid4()), "preview": True,
            "goal": goal, "steps": steps, "max_steps": MAX_STEPS, "timeout_per_step": STEP_TIMEOUT,
            "availability_checked": False}


def execute(goal: str, cwd: str, *, as_json: bool, launch) -> int:
    """Run an offline goal template through the existing per-step approval flow."""
    from jarvis_hub.workflow import workflow

    try:
        preview = plan(goal)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    if any(step["action"] != "propose" for step in preview["steps"]):
        print("This goal requires a local-only or manual handoff path; use `goal plan`.",
              file=sys.stderr)
        return 2

    identifiers = {step["id"]: index for index, step in enumerate(preview["steps"], 1)}
    inputs = [step["description"] for step in preview["steps"]]
    dependencies = []
    for index, step in enumerate(preview["steps"], 1):
        if step["depends_on"]:
            prerequisites = ",".join(str(identifiers[item]) for item in step["depends_on"])
            dependencies.append(f"{index}={prerequisites}")
    print(render(preview), file=sys.stderr)
    return workflow(inputs, cwd, execute=True, as_json=as_json, launch=launch,
                     dependencies=dependencies)


def render(preview: dict) -> str:
    lines = [f"Goal preview {preview['workflow_id']}", preview["goal"] or "[private]",
             "Each launch needs approval. Platform availability has not been checked."]
    for step in preview["steps"]:
        after = ", ".join(step["depends_on"]) or "none"
        lines.append(f"{step['id']} [{step['platform']}, {step['risk']}] {step['description']} "
                     f"(dependencies: {after})\n  Verify — {step['completion_criterion']}")
    return "\n".join(lines)


def register(sub):
    goal = sub.add_parser("goal", help="preview a goal as an offline dependency graph")
    commands = goal.add_subparsers(dest="goal_action", required=True)
    preview = commands.add_parser("plan", help="plan only, never launch")
    preview.add_argument("goal")
    preview.add_argument("--json", action="store_true", help="include alternatives and execution limits")
    run = commands.add_parser("execute", help="execute generated agent steps with individual approval")
    run.add_argument("goal")
    run.add_argument("--cwd", default=os.getcwd())
    run.add_argument("--json", action="store_true", help="emit safe workflow progress JSON")


def command(args, *, launch=None) -> int:
    if args.goal_action == "execute":
        if launch is None:
            print("Goal execution requires the approved CLI runner.", file=sys.stderr)
            return 2
        return execute(args.goal, args.cwd, as_json=args.json, launch=launch)
    try:
        preview = plan(args.goal)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    print(json.dumps(preview, indent=2) if args.json else render(preview))
    return 0
