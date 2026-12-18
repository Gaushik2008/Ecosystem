"""Bounded coordinator for explicitly approved POSIX workflows."""
from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

from jarvis_hub import artifacts, checkpoints, db
from jarvis_hub.providers import build_plan


def schedule(steps, limits, run, cancel):
    """Submit each ready step once. On failure drain live work and stop dispatch."""
    capacity = min(limits["max_workers"], limits["provider_limit"])
    paths = {step.number: Path(step.proposal.plan.cwd).resolve(strict=True) for step in steps}
    pending = sorted(steps, key=lambda s: (-limits["priorities"][s.number - 1], s.number))
    active = {}
    completed = set()
    stopped = False
    order = []
    with ThreadPoolExecutor(max_workers=capacity) as pool:
        try:
            while active or (pending and not stopped):
                for step in list(pending):
                    if stopped or len(active) >= capacity:
                        break
                    if not completed.issuperset(step.depends_on):
                        continue
                    target = paths[step.number]
                    if any(target.is_relative_to(other) or other.is_relative_to(target)
                           for other in active.values()):
                        continue
                    pending.remove(step)
                    order.append(step.number)
                    active[pool.submit(run, step)] = target
                if not active:
                    raise ValueError("No runnable steps in workflow.")
                done, _ = wait(active, return_when=FIRST_COMPLETED)
                for future in done:
                    del active[future]
                    step = future.result()
                    if step.status == "succeeded":
                        completed.add(step.number)
                    else:
                        stopped = True
        except KeyboardInterrupt:
            cancel()
            raise
    return order


def execute(wid, steps, limits, launch, timeout, guard, deadline):
    def worker(step):
        def record(status, task_id=None):
            return checkpoints.checkpoint(wid, step, status, task_id, defer_terminal=True)

        if not record("awaiting_approval"):
            step.status = "cancelled"
            return step

        def before_run(task_id):
            return bool(guard()) and record("running", task_id)

        try:
            with db.connect(read_only=True) as conn:
                task_input = step.task + artifacts.context_for_step(conn, wid, step)
            plan = (step.proposal.plan if task_input == step.task else
                    build_plan(step.proposal.platform, task_input, step.proposal.plan.cwd))
            plan.expected_artifact = step.proposal.plan.expected_artifact
            options = {"before_run": before_run, "guard": guard, "deadline": deadline,
                       "retries": limits["max_retries"]}
            if limits.get("fallback_providers"):
                options.update(fallback_providers=limits["fallback_providers"],
                               retry_budget=limits["max_retries"])
            step.task_id, step.status, result = launch(
                plan, task_input, timeout, yes=True, require_output=True, **options)
        except (ValueError, OSError):
            step.status = "unknown"
        record(step.status)
        if step.status == "succeeded":
            try:
                artifacts.publish_for_dependents(wid, step, steps, result, limits)
            except (OSError, ValueError):
                step.status = "failed"
                record(step.status)
        return step

    try:
        order = schedule(steps, limits, worker, lambda: checkpoints.request_cancel(wid))
    except KeyboardInterrupt:
        checkpoints.finish_parallel(wid)
        raise
    row = checkpoints.finish_parallel(wid)
    for step, saved in zip(steps, row["steps"]):
        step.status = saved["status"]
        step.task_id = saved["task_id"]
    return order, row["state"]
