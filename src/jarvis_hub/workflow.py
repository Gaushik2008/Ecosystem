"""Bounded dependency-aware CLI workflows. Only the user supplies step inputs."""
from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass

from jarvis_hub import artifacts, checkpoints, db, policy
from jarvis_hub.delegate import Proposal, propose
from jarvis_hub.providers import build_plan

MAX_STEPS = 5
STEP_TIMEOUT = 120


@dataclass
class Step:
    number: int
    task: str
    proposal: Proposal
    depends_on: tuple[int, ...] = ()
    status: str = "planned"
    task_id: str | None = None
    completed_platform: str | None = None

    @property
    def visible_task(self):
        return None if self.proposal.recommendation.analysis.sensitive else self.task

    def report(self):
        p = self.proposal
        if self.completed_platform:
            return {"step": self.number, "depends_on": list(self.depends_on),
                    "task": self.visible_task, "platform": self.completed_platform, "action": "launch",
                    "reasons": [], "status": self.status, "task_id": self.task_id,
                    "instructions": "Completed in a prior attempt.", "plan": None}
        score = next((s for s in p.recommendation.ranked if s.profile.id == p.platform), None)
        return {"step": self.number, "depends_on": list(self.depends_on),
                "task": self.visible_task, "platform": p.platform, "action": p.action,
                "reasons": score.reasons if score else [], "status": self.status,
                "task_id": self.task_id, "instructions": p.plan.instructions if p.plan else p.message,
                "plan": p.plan.to_dict() if p.plan else None}


def dependency_order(count: int, declarations=None):
    """Return topological order and dependency sets using 1-based step IDs."""
    if declarations is None:
        deps = [set() if index == 1 else {index - 1} for index in range(1, count + 1)]
    else:
        deps = [set() for _ in range(count)]
        declared = set()
        for declaration in declarations:
            try:
                target_text, source_text = declaration.split("=", 1)
                target = int(target_text)
                sources = [] if not source_text else [int(item) for item in source_text.split(",")]
            except (AttributeError, TypeError, ValueError) as exc:
                raise ValueError("Dependencies must use STEP=PREREQUISITE[,PREREQUISITE].") from exc
            if not 1 <= target <= count or target in declared:
                raise ValueError("Each dependency declaration must name one valid step once.")
            if (len(set(sources)) != len(sources)
                    or any(not 1 <= source <= count or source == target for source in sources)):
                raise ValueError("Dependencies must name distinct, other steps in this workflow.")
            deps[target - 1].update(sources)
            declared.add(target)

    remaining = [set(items) for items in deps]
    order = []
    while len(order) < count:
        ready = [index + 1 for index, sources in enumerate(remaining) if not sources]
        ready = [item for item in ready if item not in order]
        if not ready:
            raise ValueError("Workflow dependencies contain a cycle.")
        selected = min(ready)
        order.append(selected)
        for sources in remaining:
            sources.discard(selected)
    return order, [tuple(sorted(items)) for items in deps]


def workflow(inputs: list[str], cwd: str, *, execute: bool, as_json: bool, launch,
             resume=None, reviewed=False, dependencies=None, policy_path=None, approval=None) -> int:
    if not 1 <= len(inputs) <= MAX_STEPS or any(
            not t.strip() or len(t) > 4096 or "\0" in t or not t.isprintable() for t in inputs):
        print("Provide 1–5 printable, non-empty steps of up to 4096 characters each.", file=sys.stderr)
        return 2
    if execute and os.environ.get("JARVIS_HUB_ALLOW_RUN") != "1":
        print("Workflow execution requires JARVIS_HUB_ALLOW_RUN=1.", file=sys.stderr)
        return 2

    try:
        order, remapped = dependency_order(len(inputs), dependencies)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    limits = None
    directories = [cwd] * len(inputs)
    if policy_path is not None:
        try:
            limits = policy.load(policy_path)
            directories = limits.get("workspaces", directories)
            if len(directories) != len(inputs):
                raise ValueError("Missing step workspace.")
        except (ValueError, OSError):
            print("Invalid workflow policy.", file=sys.stderr)
            return 2
    parallel = limits is not None and limits["version"] >= 2
    steps = [Step(index, task, propose(task, directories[index - 1], no_llm=True), remapped[index - 1])
             for index, task in enumerate(inputs, 1)]
    if any(step.proposal.platform == "omega" for step in steps):
        print("Omega is explicit foreground only. Use jarvis-hub run --platform omega.", file=sys.stderr)
        return 2
    if parallel and "artifacts" in limits:
        for step, artifact in zip(steps, limits["artifacts"]):
            if step.proposal.plan:
                step.proposal.plan.expected_artifact = artifact
    guard = deadline = None
    if policy_path is not None or approval is not None:
        try:
            if not policy_path or resume or (execute != (approval is not None)):
                raise ValueError("Use --policy for preview, then --execute with --policy and --approve-scope.")
            fingerprint, executable = policy.scope(limits, steps, STEP_TIMEOUT)
            if not execute:
                return _run(steps, as_json, launch, None, order, fingerprint=fingerprint, parallel=parallel)
            if fingerprint != approval:
                raise ValueError("Workflow scope changed. Review a new policy preview.")
            deadline = time.monotonic() + limits["max_seconds"]

            def guard():
                try:
                    current = policy.scope(policy.load(policy_path), steps, STEP_TIMEOUT)
                except (ValueError, OSError, RuntimeError):
                    return None
                return current[1] if current[0] == approval and time.monotonic() < deadline else None
        except (ValueError, OSError, RuntimeError):
            print("Policy denied. Review the policy and exact workflow preview.", file=sys.stderr)
            return 2
    if not execute:
        return _run(steps, as_json, launch, None, order)
    try:
        with checkpoints.execution(inputs, cwd, steps, STEP_TIMEOUT, resume, reviewed,
                                   parallel_scope=approval if parallel else None) as wid:
            print(f"Workflow {wid}", file=sys.stderr)
            if parallel:
                from jarvis_hub import scheduler
                actual, state = scheduler.execute(wid, steps, limits, launch, STEP_TIMEOUT, guard, deadline)
                _report(steps, as_json, wid, actual, state=state)
                return 0 if state == "succeeded" else 1
            return _run(steps, as_json, launch, wid, order, guard=guard, deadline=deadline,
                        fallback_providers=limits.get("fallback_providers", ()) if limits else (),
                        retry_budget=limits["max_retries"] if limits else 0,
                        limits=limits)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError) as exc:
        print(f"Workflow checkpoint error. {exc}", file=sys.stderr)
        return 1


def run_prepared(steps, cwd, *, execute, as_json, launch, step_timeout=STEP_TIMEOUT):
    """Execute trusted, prebuilt serial specialist plans through existing checkpoints.

    Only internal catalog code constructs these plans; there is no public
    arbitrary argv interface. No automatic fallback or resume is allowed.
    """
    if not 1 <= len(steps) <= MAX_STEPS:
        raise ValueError("Invalid specialist workflow size.")
    if type(step_timeout) is not int or not 1 <= step_timeout <= 600:
        raise ValueError("Step timeout must be an integer from 1 to 600 seconds.")
    if execute and os.environ.get("JARVIS_HUB_ALLOW_RUN") != "1":
        raise ValueError("Workflow execution requires JARVIS_HUB_ALLOW_RUN=1.")
    order = list(range(1, len(steps) + 1))
    if not execute:
        return _run(steps, as_json, launch, None, order, step_timeout=step_timeout)
    # Bind the exact stage instructions, selected provider and artifact path.
    inputs = [json.dumps([step.task, step.proposal.platform,
                          step.proposal.plan.expected_artifact], ensure_ascii=False)
              for step in steps]
    with checkpoints.execution(inputs, cwd, steps, step_timeout, None, False) as wid:
        print(f"Workflow {wid}", file=sys.stderr)
        return _run(steps, as_json, launch, wid, order, step_timeout=step_timeout)


def _run(steps, as_json, launch, wid, order=None, *, guard=None, deadline=None, fingerprint=None,
         parallel=False, fallback_providers=(), retry_budget=0, limits=None,
         step_timeout=STEP_TIMEOUT):
    if fingerprint and not as_json:
        print("Approval scope", fingerprint)
    execute = wid is not None
    code = 0
    schedule = steps if order is None else [steps[index - 1] for index in order]
    for step in schedule:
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
            dependencies = step.report()["depends_on"]
            print("Depends on", ", ".join(map(str, dependencies)) if dependencies else "none", file=stream)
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
            def before_run(task_id):
                if guard and not guard():
                    return False
                return checkpoints.checkpoint(wid, step, "running", task_id)

            options = {}
            if guard:
                options = {"yes": True, "deadline": deadline, "guard": guard,
                           "retries": retry_budget}
                if fallback_providers:
                    options.update(fallback_providers=fallback_providers, retry_budget=retry_budget)
            with db.connect(read_only=True) as conn:
                task_input = step.task + artifacts.context_for_step(conn, wid, step)
            plan = p.plan if task_input == step.task else build_plan(p.platform, task_input, p.plan.cwd)
            plan.expected_artifact = p.plan.expected_artifact
            if task_input != step.task and not guard:
                # Interactive approval must see the exact dependency-bearing
                # input, not only the original plan. SDK stdin is not in argv.
                stream = sys.stderr if as_json else sys.stdout
                print("Verified dependency context (untrusted data):",
                      json.dumps(task_input[len(step.task):], ensure_ascii=True),
                      file=stream, flush=True)
            step.task_id, step.status, result = launch(
                plan, task_input, step_timeout, require_output=True, before_run=before_run, **options)
        except (ValueError, OSError):
            print("Could not record workflow progress. Inspect tasks before retrying.", file=sys.stderr)
            step.status = "unknown"
            checkpoints.checkpoint(wid, step, step.status)
            code = 1
            continue
        if not checkpoints.checkpoint(wid, step, step.status):
            code = 1
        if step.status == "succeeded":
            try:
                artifacts.publish_for_dependents(wid, step, steps, result, limits)
            except (OSError, ValueError):
                step.status = "failed"
                checkpoints.checkpoint(wid, step, step.status)
                code = 1
        if result:
            # Keep provider text visibly separate from the next approval prompt.
            print("Runner result", json.dumps(result.output if result.ok else result.note), file=sys.stderr)
        if step.status != "succeeded":
            code = 130 if step.status == "interrupted" else 1

    _report(steps, as_json, wid, order, fingerprint=fingerprint, parallel=parallel,
            step_timeout=step_timeout)
    return code


def _report(steps, as_json, wid, order, *, fingerprint=None, state=None, parallel=False,
            step_timeout=STEP_TIMEOUT):
    if as_json:
        order_field = "submission_order" if state else "topological_order" if parallel else "execution_order"
        print(json.dumps({**({"state": state} if state else {}),
                          **({"approval_scope": fingerprint} if fingerprint else {}),
                          "version": 1, "workflow_id": wid, "preview": wid is None,
                          order_field: order if order is not None else [step.number for step in steps],
                          "timeout_per_step": step_timeout,
                          "steps": [s.report() for s in steps]}, indent=2))
    elif wid is not None:
        for step in steps:
            print(f"Step {step.number}  {step.status}  {step.task_id or ''}")
