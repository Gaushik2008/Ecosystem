"""Sequential CLI workflows. Only the user supplies step inputs."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass

from jarvis_hub.delegate import Proposal, propose

MAX_STEPS = 5
STEP_TIMEOUT = 120


@dataclass
class Step:
    number: int
    task: str
    proposal: Proposal
    status: str = "planned"
    task_id: str | None = None

    @property
    def visible_task(self):
        return None if self.proposal.recommendation.analysis.sensitive else self.task

    def report(self):
        p = self.proposal
        score = next((s for s in p.recommendation.ranked if s.profile.id == p.platform), None)
        return {"step": self.number, "depends_on": [self.number - 1] if self.number > 1 else [],
                "task": self.visible_task, "platform": p.platform, "action": p.action,
                "reasons": score.reasons if score else [], "status": self.status,
                "task_id": self.task_id, "instructions": p.plan.instructions if p.plan else p.message,
                "plan": p.plan.to_dict() if p.plan else None}


def workflow(inputs: list[str], cwd: str, *, execute: bool, as_json: bool, launch) -> int:
    if not 1 <= len(inputs) <= MAX_STEPS or any(
            not t.strip() or len(t) > 4096 or "\0" in t or not t.isprintable() for t in inputs):
        print("Provide 1–5 printable, non-empty steps of up to 4096 characters each.", file=sys.stderr)
        return 2
    if execute and os.environ.get("JARVIS_HUB_ALLOW_RUN") != "1":
        print("Workflow execution requires JARVIS_HUB_ALLOW_RUN=1.", file=sys.stderr)
        return 2

    steps = [Step(i, task, propose(task, cwd, no_llm=True)) for i, task in enumerate(inputs, 1)]
    code = 0
    for step in steps:
        p = step.proposal
        if code:
            step.status = "skipped"
            continue
        if not as_json or execute:
            stream = sys.stderr if as_json else sys.stdout
            print(f"Step {step.number} — {step.visible_task or '[private]'}", file=stream)
            reasons = step.report()["reasons"]
            if reasons:
                print("Why", ", ".join(reasons), file=stream)
            print(p.plan.describe() if p.plan else p.message, file=stream, flush=True)
        if not execute:
            continue
        if p.action != "launch" or not p.plan or not p.plan.argv:
            step.status = p.action
            code = 1
            continue
        try:
            step.task_id, step.status, result = launch(p.plan, step.task, STEP_TIMEOUT, require_output=True)
        except (ValueError, OSError):
            print("Could not record workflow progress. Inspect tasks before retrying.", file=sys.stderr)
            step.status = "unknown"
            code = 1
            continue
        if result:
            # Keep provider text visibly separate from the next approval prompt.
            print("Runner result", json.dumps(result.output if result.ok else result.note), file=sys.stderr)
        if step.status != "succeeded":
            code = 130 if step.status == "interrupted" else 1

    if as_json:
        print(json.dumps({"version": 1, "preview": not execute, "timeout_per_step": STEP_TIMEOUT,
                          "steps": [s.report() for s in steps]}, indent=2))
    elif execute:
        for step in steps:
            print(f"Step {step.number}  {step.status}  {step.task_id or ''}")
    return code
