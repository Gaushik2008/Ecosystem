"""Sequential CLI workflows. Only the user supplies step inputs."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass

from jarvis_hub import checkpoints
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
    completed_platform: str | None = None

    @property
    def visible_task(self):
        return None if self.proposal.recommendation.analysis.sensitive else self.task

    def report(self):
        p = self.proposal
        if self.completed_platform:
            return {"step": self.number, "depends_on": [self.number - 1] if self.number > 1 else [],
                    "task": self.visible_task, "platform": self.completed_platform, "action": "launch",
                    "reasons": [], "status": self.status, "task_id": self.task_id,
                    "instructions": "Completed in a prior attempt.", "plan": None}
        score = next((s for s in p.recommendation.ranked if s.profile.id == p.platform), None)
        return {"step": self.number, "depends_on": [self.number - 1] if self.number > 1 else [],
                "task": self.visible_task, "platform": p.platform, "action": p.action,
                "reasons": score.reasons if score else [], "status": self.status,
                "task_id": self.task_id, "instructions": p.plan.instructions if p.plan else p.message,
                "plan": p.plan.to_dict() if p.plan else None}


def workflow(inputs: list[str], cwd: str, *, execute: bool, as_json: bool, launch,
             resume=None, reviewed=False) -> int:
    if not 1 <= len(inputs) <= MAX_STEPS or any(
            not t.strip() or len(t) > 4096 or "\0" in t or not t.isprintable() for t in inputs):
        print("Provide 1–5 printable, non-empty steps of up to 4096 characters each.", file=sys.stderr)
        return 2
    if execute and os.environ.get("JARVIS_HUB_ALLOW_RUN") != "1":
        print("Workflow execution requires JARVIS_HUB_ALLOW_RUN=1.", file=sys.stderr)
        return 2

    steps = [Step(i, task, propose(task, cwd, no_llm=True)) for i, task in enumerate(inputs, 1)]
    if not execute:
        return _run(steps, as_json, launch, None)
    try:
        with checkpoints.execution(inputs, cwd, steps, STEP_TIMEOUT, resume, reviewed) as wid:
            print(f"Workflow {wid}", file=sys.stderr)
            return _run(steps, as_json, launch, wid)
    except (OSError, ValueError) as exc:
        print(f"Workflow checkpoint error. {exc}", file=sys.stderr)
        return 1


def _run(steps, as_json, launch, wid):
    execute = wid is not None
    code = 0
    for step in steps:
        if step.status == "succeeded":
            continue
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
        if not checkpoints.checkpoint(wid, step, "awaiting_approval"):
            step.status = "cancelled"
            code = 1
            continue
        if p.action != "launch" or not p.plan or not p.plan.argv:
            step.status = p.action
            checkpoints.checkpoint(wid, step, step.status)
            code = 1
            continue
        try:
            step.task_id, step.status, result = launch(
                p.plan, step.task, STEP_TIMEOUT, require_output=True,
                before_run=lambda task_id: checkpoints.checkpoint(wid, step, "running", task_id))
        except (ValueError, OSError):
            print("Could not record workflow progress. Inspect tasks before retrying.", file=sys.stderr)
            step.status = "unknown"
            checkpoints.checkpoint(wid, step, step.status)
            code = 1
            continue
        if not checkpoints.checkpoint(wid, step, step.status):
            code = 1
        if result:
            # Keep provider text visibly separate from the next approval prompt.
            print("Runner result", json.dumps(result.output if result.ok else result.note), file=sys.stderr)
        if step.status != "succeeded":
            code = 130 if step.status == "interrupted" else 1

    if as_json:
        print(json.dumps({"version": 1, "workflow_id": wid, "preview": not execute, "timeout_per_step": STEP_TIMEOUT,
                          "steps": [s.report() for s in steps]}, indent=2))
    elif execute:
        for step in steps:
            print(f"Step {step.number}  {step.status}  {step.task_id or ''}")
    return code
