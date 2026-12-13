"""Bounded dependency-aware CLI workflows with concurrent DAG scheduling and workspace isolation."""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import sys
import threading
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Iterable

from jarvis_hub import checkpoints, workspace
from jarvis_hub.delegate import Proposal, propose
from jarvis_hub.dispatch import build_plan
from jarvis_hub.storage import LockBusy

MAX_STEPS = 5
MAX_WORKERS = 4
STEP_TIMEOUT = 120
FAILURE_POLICIES = ("stop_all", "block_dependents", "continue_independent")
ISOLATION_MODES = ("exclusive_lock", "worktree")


@dataclass
class Step:
    number: int
    task: str
    proposal: Proposal
    depends_on: tuple[int, ...] = ()
    status: str = "planned"
    task_id: str | None = None
    completed_platform: str | None = None
    cwd: str = ""
    effective_cwd: str | None = None

    @property
    def visible_task(self):
        return None if self.proposal.recommendation.analysis.sensitive else self.task

    def report(self):
        p = self.proposal
        if self.completed_platform:
            return {
                "step": self.number,
                "depends_on": list(self.depends_on),
                "task": self.visible_task,
                "platform": self.completed_platform,
                "action": "launch",
                "reasons": [],
                "status": self.status,
                "task_id": self.task_id,
                "instructions": "Completed in a prior attempt.",
                "plan": None,
            }
        score = next((s for s in p.recommendation.ranked if s.profile.id == p.platform), None)
        data = {
            "step": self.number,
            "depends_on": list(self.depends_on),
            "task": self.visible_task,
            "platform": p.platform,
            "action": p.action,
            "reasons": score.reasons if score else [],
            "status": self.status,
            "task_id": self.task_id,
            "instructions": p.plan.instructions if p.plan else p.message,
            "plan": p.plan.to_dict() if p.plan else None,
        }
        if self.effective_cwd:
            data["effective_cwd"] = self.effective_cwd
        return data


@dataclass(frozen=True)
class WorkflowScope:
    allowed_providers: tuple[str, ...]
    allowed_workspaces: tuple[str, ...]
    step_digests: tuple[str, ...]
    max_concurrency: int
    timeout_per_step: int
    max_steps: int
    failure_policy: str
    isolation_mode: str
    allow_artifact_transfer: bool = False

    def to_dict(self) -> dict:
        return {
            "allowed_providers": list(self.allowed_providers),
            "allowed_workspaces": list(self.allowed_workspaces),
            "step_digests": list(self.step_digests),
            "max_concurrency": self.max_concurrency,
            "timeout_per_step": self.timeout_per_step,
            "max_steps": self.max_steps,
            "failure_policy": self.failure_policy,
            "isolation_mode": self.isolation_mode,
            "allow_artifact_transfer": self.allow_artifact_transfer,
        }

    def digest(self) -> str:
        return hashlib.sha256(json.dumps(self.to_dict(), sort_keys=True).encode("utf-8")).hexdigest()


def _step_digest(step: Step) -> str:
    payload = [
        step.number,
        step.task,
        step.proposal.platform,
        str(workspace.canonical_path(step.cwd)),
        list(step.depends_on),
    ]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def build_scope(
    steps: list[Step],
    *,
    max_concurrency: int,
    timeout_per_step: int,
    failure_policy: str,
    isolation_mode: str,
    allowed_providers: Iterable[str] | None = None,
    allowed_workspaces: Iterable[str] | None = None,
    allow_artifact_transfer: bool = False,
) -> WorkflowScope:
    providers = tuple(sorted(
        set(allowed_providers) if allowed_providers is not None
        else {s.proposal.platform for s in steps if s.proposal.platform}
    ))
    workspaces = tuple(sorted(
        {str(workspace.canonical_path(p)) for p in allowed_workspaces}
        if allowed_workspaces is not None
        else {str(workspace.canonical_path(s.cwd)) for s in steps}
    ))
    return WorkflowScope(
        allowed_providers=providers,
        allowed_workspaces=workspaces,
        step_digests=tuple(_step_digest(s) for s in steps),
        max_concurrency=max_concurrency,
        timeout_per_step=timeout_per_step,
        max_steps=MAX_STEPS,
        failure_policy=failure_policy,
        isolation_mode=isolation_mode,
        allow_artifact_transfer=allow_artifact_transfer,
    )


def verify_scope(scope: WorkflowScope, steps: list[Step], *, workers: int, timeout: int,
                 failure_policy: str, isolation_mode: str) -> None:
    if len(steps) > scope.max_steps:
        raise ValueError("Workflow exceeds approved maximum step count.")
    if workers > scope.max_concurrency:
        raise ValueError("Requested concurrency exceeds approved scope.")
    if timeout > scope.timeout_per_step:
        raise ValueError("Requested timeout exceeds approved scope.")
    if failure_policy != scope.failure_policy or isolation_mode != scope.isolation_mode:
        raise ValueError("Execution policy differs from approved scope.")
    if len(steps) != len(scope.step_digests):
        raise ValueError("Workflow step count differs from approved scope.")
    allowed_roots = tuple(Path(p) for p in scope.allowed_workspaces)
    for step, expected_digest in zip(steps, scope.step_digests):
        if _step_digest(step) != expected_digest:
            raise ValueError(f"Step {step.number} changed after scope approval.")
        if step.proposal.platform and step.proposal.platform not in scope.allowed_providers:
            raise ValueError(f"Provider {step.proposal.platform} is not in approved scope.")
        if not workspace.is_within_allowed(step.cwd, allowed_roots):
            raise ValueError(f"Workspace for step {step.number} is outside approved scope.")


def parse_step_cwds(count: int, declarations: list[str] | None, default_cwd: str) -> list[str]:
    resolved_default = str(workspace.canonical_path(default_cwd))
    cwds = [resolved_default] * count
    if not declarations:
        return cwds
    seen = set()
    for decl in declarations:
        try:
            step_text, dir_text = decl.split("=", 1)
            step_num = int(step_text)
        except (AttributeError, TypeError, ValueError) as exc:
            raise ValueError("Step directories must use STEP=PATH.") from exc
        if not 1 <= step_num <= count or step_num in seen:
            raise ValueError("Each --step-cwd must name one valid step once.")
        seen.add(step_num)
        cwds[step_num - 1] = str(workspace.canonical_path(dir_text))
    return cwds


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
            if (
                len(set(sources)) != len(sources)
                or any(not 1 <= source <= count or source == target for source in sources)
            ):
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


def workflow(
    inputs: list[str],
    cwd: str,
    *,
    execute: bool,
    as_json: bool,
    launch,
    resume=None,
    reviewed=False,
    dependencies=None,
    workers: int = 1,
    failure_policy: str = "stop_all",
    isolation_mode: str = "exclusive_lock",
    step_cwds: list[str] | None = None,
    approve_scope: bool = False,
    yes: bool = False,
    allowed_providers: Iterable[str] | None = None,
    allowed_workspaces: Iterable[str] | None = None,
) -> int:
    if not 1 <= len(inputs) <= MAX_STEPS or any(
        not t.strip() or len(t) > 4096 or "\0" in t or not t.isprintable() for t in inputs
    ):
        print("Provide 1–5 printable, non-empty steps of up to 4096 characters each.", file=sys.stderr)
        return 2
    if type(workers) is not int or not 1 <= workers <= MAX_WORKERS:
        print(f"Workers must be an integer between 1 and {MAX_WORKERS}.", file=sys.stderr)
        return 2
    if failure_policy not in FAILURE_POLICIES:
        print(f"Unsupported failure policy: {failure_policy}.", file=sys.stderr)
        return 2
    if isolation_mode not in ISOLATION_MODES:
        print(f"Unsupported isolation mode: {isolation_mode}.", file=sys.stderr)
        return 2
    if execute and os.environ.get("JARVIS_HUB_ALLOW_RUN") != "1":
        print("Workflow execution requires JARVIS_HUB_ALLOW_RUN=1.", file=sys.stderr)
        return 2

    try:
        order, remapped = dependency_order(len(inputs), dependencies)
        per_step_cwds = parse_step_cwds(len(inputs), step_cwds, cwd)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    steps = [
        Step(index, task, propose(task, per_step_cwds[index - 1], no_llm=True),
             remapped[index - 1], cwd=per_step_cwds[index - 1])
        for index, task in enumerate(inputs, 1)
    ]
    if not execute:
        return _run_preview(steps, as_json, order)

    scope_digest = None
    if approve_scope or allowed_providers is not None or allowed_workspaces is not None:
        try:
            scope = build_scope(
                steps,
                max_concurrency=workers,
                timeout_per_step=STEP_TIMEOUT,
                failure_policy=failure_policy,
                isolation_mode=isolation_mode,
                allowed_providers=allowed_providers,
                allowed_workspaces=allowed_workspaces,
            )
            verify_scope(
                scope,
                steps,
                workers=workers,
                timeout=STEP_TIMEOUT,
                failure_policy=failure_policy,
                isolation_mode=isolation_mode,
            )
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if approve_scope:
            if not yes:
                print(
                    f"Approve bounded scope (workers={workers}, policy={failure_policy}, "
                    f"isolation={isolation_mode})? [y/N] ",
                    end="",
                    file=sys.stderr,
                    flush=True,
                )
                try:
                    if input("").strip().lower() not in ("y", "yes"):
                        print("Workflow scope approval declined.", file=sys.stderr)
                        return 1
                except (EOFError, KeyboardInterrupt):
                    return 1
            scope_digest = scope.digest()

    try:
        with checkpoints.execution(
            inputs,
            cwd,
            steps,
            STEP_TIMEOUT,
            resume,
            reviewed,
            max_concurrency=workers,
            failure_policy=failure_policy,
            isolation_mode=isolation_mode,
            scope_digest=scope_digest,
        ) as wid:
            print(f"Workflow {wid}", file=sys.stderr)
            if workers == 1 and not approve_scope and isolation_mode == "exclusive_lock" and not step_cwds:
                return _run_serial(steps, as_json, launch, wid, order)
            return _run_parallel(
                steps,
                as_json,
                launch,
                wid,
                order,
                workers=workers,
                failure_policy=failure_policy,
                isolation_mode=isolation_mode,
                preapproved=bool(approve_scope),
            )
    except (OSError, ValueError) as exc:
        print(f"Workflow checkpoint error. {exc}", file=sys.stderr)
        return 1


def _emit_report(steps, as_json, wid, order, execute: bool) -> None:
    if as_json:
        print(json.dumps({
            "version": 1,
            "workflow_id": wid,
            "preview": not execute,
            "execution_order": order or [step.number for step in steps],
            "timeout_per_step": STEP_TIMEOUT,
            "steps": [s.report() for s in steps],
        }, indent=2))
    elif execute:
        for step in steps:
            print(f"Step {step.number}  {step.status}  {step.task_id or ''}")


def _print_step_banner(step: Step, as_json: bool, execute: bool, lock: threading.Lock | None = None) -> None:
    if as_json and not execute:
        return
    p = step.proposal
    stream = sys.stderr if as_json else sys.stdout
    lines = [f"Step {step.number} — {step.visible_task or '[private]'}"]
    reasons = step.report()["reasons"]
    if reasons:
        lines.append("Why " + ", ".join(reasons))
    deps = step.report()["depends_on"]
    lines.append("Depends on " + (", ".join(map(str, deps)) if deps else "none"))
    lines.append(p.plan.describe() if p.plan else p.message)
    text = "\n".join(lines)
    if lock:
        with lock:
            print(text, file=stream, flush=True)
    else:
        print(text, file=stream, flush=True)


def _run_preview(steps, as_json, order) -> int:
    for index in order:
        _print_step_banner(steps[index - 1], as_json, False)
    _emit_report(steps, as_json, None, order, False)
    return 0


def _run_serial(steps, as_json, launch, wid, order=None) -> int:
    code = 0
    schedule = steps if order is None else [steps[index - 1] for index in order]
    for step in schedule:
        if step.status == "succeeded":
            continue
        p = step.proposal
        if code:
            step.status = "skipped"
            continue
        _print_step_banner(step, as_json, True)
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
                before_run=lambda task_id, st=step: checkpoints.checkpoint(wid, st, "running", task_id),
            )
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

    _emit_report(steps, as_json, wid, order, True)
    return code


def _blocked_dependents(steps: list[Step]) -> set[int]:
    failed_sources = {
        s.number for s in steps
        if s.status not in {"planned", "awaiting_approval", "running", "succeeded"}
    }
    blocked = set()
    changed = True
    while changed:
        changed = False
        for s in steps:
            if s.number not in blocked and s.status == "planned":
                if any(dep in failed_sources or dep in blocked for dep in s.depends_on):
                    blocked.add(s.number)
                    changed = True
    return blocked


def _run_parallel(
    steps: list[Step],
    as_json: bool,
    launch,
    wid: str,
    order: list[int],
    *,
    workers: int,
    failure_policy: str,
    isolation_mode: str,
    preapproved: bool,
) -> int:
    coord = workspace.WorkspaceCoordinator(isolation_mode=isolation_mode)
    io_lock = threading.Lock()
    step_map = {s.number: s for s in steps}
    execution_order = [s.number for s in steps if s.status == "succeeded"]
    active: dict[concurrent.futures.Future, Step] = {}
    stop_scheduling = False
    code = 0

    def _cancel_active_tasks():
        from jarvis_hub import tasks
        for active_step in list(active.values()):
            if active_step.task_id:
                try:
                    tasks.request_cancel(active_step.task_id)
                except (OSError, ValueError):
                    pass

    def _before_run(task_id: str, st: Step) -> bool:
        st.task_id = task_id
        return checkpoints.checkpoint(wid, st, "running", task_id, failure_policy=failure_policy)

    def _execute_step(step: Step, plan):
        return launch(
            plan,
            step.task,
            STEP_TIMEOUT,
            yes=True,
            require_output=True,
            before_run=lambda task_id, st=step: _before_run(task_id, st),
        )

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            while True:
                if checkpoints.is_cancelling(wid):
                    stop_scheduling = True
                    _cancel_active_tasks()

                # Block dependents whose prerequisites failed/blocked/cancelled.
                for num in sorted(_blocked_dependents(steps)):
                    dep_step = step_map[num]
                    dep_step.status = "blocked"
                    checkpoints.checkpoint(wid, dep_step, "blocked", failure_policy=failure_policy)
                    code = code or 1

                if not stop_scheduling:
                    ready = [
                        s for s in steps
                        if s.status == "planned"
                        and all(step_map[d].status == "succeeded" for d in s.depends_on)
                    ]
                    for step in sorted(ready, key=lambda item: item.number):
                        if len(active) >= workers or stop_scheduling:
                            break
                        if isolation_mode == "exclusive_lock" and coord.conflicts(step.cwd):
                            continue
                        _print_step_banner(step, as_json, True, io_lock)
                        if not checkpoints.checkpoint(wid, step, "awaiting_approval", failure_policy=failure_policy):
                            step.status = "cancelled"
                            stop_scheduling = True
                            code = code or 1
                            _cancel_active_tasks()
                            break
                        p = step.proposal
                        if p.action != "launch" or not p.plan or not p.plan.argv:
                            step.status = p.action
                            checkpoints.checkpoint(wid, step, step.status, failure_policy=failure_policy)
                            code = code or 1
                            if failure_policy == "stop_all":
                                stop_scheduling = True
                                _cancel_active_tasks()
                            continue
                        if not preapproved:
                            with io_lock:
                                print("Run this now? [y/N] ", end="", file=sys.stderr, flush=True)
                                try:
                                    confirmed = input("").strip().lower() in ("y", "yes")
                                except (EOFError, KeyboardInterrupt):
                                    confirmed = False
                            if not confirmed:
                                step.status = "cancelled"
                                checkpoints.checkpoint(wid, step, "cancelled", failure_policy=failure_policy)
                                code = code or 1
                                if failure_policy == "stop_all":
                                    stop_scheduling = True
                                    _cancel_active_tasks()
                                continue
                        try:
                            lease = coord.acquire(step.number, step.cwd)
                        except LockBusy:
                            continue
                        step_plan = p.plan
                        if lease.is_worktree:
                            step.effective_cwd = str(lease.effective_path)
                            step_plan = build_plan(p.platform, step.task, step.effective_cwd)
                        step.status = "running"
                        execution_order.append(step.number)
                        fut = pool.submit(_execute_step, step, step_plan)
                        active[fut] = step

                if not active:
                    remaining = [s for s in steps if s.status == "planned"]
                    if stop_scheduling or not remaining:
                        break
                    for rem in remaining:
                        if all(step_map[d].status == "succeeded" for d in rem.depends_on):
                            rem.status = "blocked"
                            checkpoints.checkpoint(wid, rem, "blocked", failure_policy=failure_policy)
                            code = code or 1
                    break

                done, _ = concurrent.futures.wait(
                    active.keys(),
                    timeout=0.05,
                    return_when=concurrent.futures.FIRST_COMPLETED,
                )
                for fut in done:
                    step = active.pop(fut)
                    coord.release(step.number, cleanup_worktree=False)
                    try:
                        step.task_id, step.status, result = fut.result()
                    except (ValueError, OSError):
                        with io_lock:
                            print("Could not record workflow progress. Inspect tasks before retrying.", file=sys.stderr)
                        step.status = "completion_uncertain"
                        checkpoints.checkpoint(wid, step, step.status, failure_policy=failure_policy)
                        code = code or 1
                        if failure_policy == "stop_all":
                            stop_scheduling = True
                            _cancel_active_tasks()
                        continue

                    if not checkpoints.checkpoint(wid, step, step.status, failure_policy=failure_policy):
                        stop_scheduling = True
                        _cancel_active_tasks()
                    if result:
                        with io_lock:
                            print(
                                "Runner result",
                                json.dumps(result.output if result.ok else result.note),
                                file=sys.stderr,
                            )
                    if step.status != "succeeded":
                        code = 130 if step.status == "interrupted" else (code or 1)
                        if failure_policy == "stop_all":
                            stop_scheduling = True
                            _cancel_active_tasks()

        for step in steps:
            if step.status == "planned":
                step.status = "skipped"
        checkpoints.finalize(wid)
    finally:
        for num in list(coord._active):
            coord.release(num, cleanup_worktree=False)

    final_order = execution_order if len(execution_order) == len(steps) else (
        execution_order + [s.number for s in steps if s.number not in execution_order]
    )
    _emit_report(steps, as_json, wid, final_order, True)
    return code
