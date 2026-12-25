"""Independent, deterministic assessment of a finished Command Centre workflow.

The executor reports a step as done; this module decides whether the workflow is
done. It re-reads every step's evidence from the task ledger instead of trusting
what the runner cached, and a workflow succeeds only when every step's completion
criterion is backed by evidence that exists. No model is called.

The completion rule (every requirement satisfied, unmet or unknown, each with a
reference to recorded evidence; anything unknown is not success) follows the
assessor design of NVIDIA NOCA (https://github.com/NVIDIA/NOCA, Apache-2.0).
Only the idea is reused; no NOCA code is included.
"""
from __future__ import annotations

import hashlib


def assess(wf: dict, task_detail) -> dict:
    """``task_detail(task_id)`` returns the ledger record or None."""
    rows = []
    for step in wf["steps"]:
        evidence, reason = None, ""
        try:
            detail = task_detail(step["task_id"]) if step.get("task_id") else None
        except Exception:  # noqa: BLE001 - unreadable evidence is unknown, never success
            detail = None
        if detail is None:
            verdict, reason = "unknown", "No task record exists for this step."
        else:
            output = str(detail.get("output") or "")
            evidence = {"task_id": step["task_id"], "state": detail.get("state"),
                        "exit_code": detail.get("exit_code"),
                        "output_sha256": hashlib.sha256(output.encode()).hexdigest() if output else None}
            if detail.get("state") not in ("succeeded", "failed", "cancelled", "timed_out", "denied", "unavailable"):
                verdict, reason = "unknown", f"The task is {detail.get('state')}; its outcome is not known."
            elif detail["state"] != "succeeded" or detail.get("exit_code") not in (0, None):
                verdict, reason = "unmet", f"The task {detail['state']} with exit code {detail.get('exit_code')}."
            elif not output.strip():
                verdict, reason = "unmet", "The task produced no result."
            elif step["state"] != "succeeded":
                verdict, reason = "unmet", f"The step is {step['state']}."
            else:
                verdict = "satisfied"
        rows.append({"step": step["id"], "requirement": step.get("criterion") or step["task"],
                     "verdict": verdict, "reason": reason, "evidence": evidence})
    verdicts = {r["verdict"] for r in rows}
    overall = "satisfied" if verdicts == {"satisfied"} else "unknown" if "unknown" in verdicts and "unmet" not in verdicts else "unmet"
    return {"verdict": overall, "requirements": rows}
