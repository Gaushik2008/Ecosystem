"""Multi-step workflows for the Command Centre, built on the existing planner and the
LocalApi approval/task pipeline (no second execution engine).

Approval model: approving the plan authorises only its "review" steps, each at the
exact scope shown (agent, directory, task text, timeout, argv). Every step that may
write to the workspace stops for its own approval. A step whose scope differs at run
time from the approved one fails instead of running. Crash recovery never re-runs a
step on its own: interrupted steps pause the workflow until the user retries."""
from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from typing import Optional

from jarvis_hub import assessor, db, ecosystem, hq_store, inference, jarvis_health, planner
from jarvis_hub.providers import PROVIDERS

STEP_TIMEOUT = 600
MAX_PARALLEL = 1  # laptop limit: one agent (one AI inference) at a time, in one workflow at a time
TERMINAL_TASK = {"succeeded", "failed", "cancelled", "timed_out", "interrupted", "denied", "unavailable"}
ACTIVE = {"running", "paused", "awaiting_approval"}


class WorkflowError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class Runner:
    def __init__(self, api, closed: threading.Event, *, poll: float = 0.25):
        self.api, self.closed, self.poll = api, closed, poll
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.workers: dict[tuple[str, str], threading.Thread] = {}
        self._recover()
        self.thread = threading.Thread(target=self._loop, daemon=True, name="hq-workflows")
        self.thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Call after ``closed`` is set: wait for the scheduler and step threads, so nothing is saved later."""
        self.wake.set()
        for thread in [self.thread, *list(self.workers.values())]:
            thread.join(timeout)

    # persistence ---------------------------------------------------------------
    def _load(self, wid: str) -> dict:
        with db.connect() as conn:
            body, _ = hq_store._doc(conn, "workflow:" + wid)
        if body is None:
            raise WorkflowError("Workflow not found.", 404)
        return body

    def _save(self, wf: dict, event: Optional[str] = None, step: Optional[str] = None) -> dict:
        wf["updated_at"] = _now()
        with db.connect() as conn, db.transaction(conn):
            _, version = hq_store._doc(conn, "workflow:" + wf["id"])
            hq_store._put_doc(conn, "workflow:" + wf["id"], wf, version + 1)
            if event:
                db.record_event(conn, "workflow", wf["id"], event, state=wf["state"],
                                detail={"step": step, "goal": wf["goal"][:120],
                                        "step_state": next((s["state"] for s in wf["steps"] if s["id"] == step), None)})
        return wf

    def list(self) -> list[dict]:
        with db.connect() as conn:
            rows = conn.execute("SELECT body_json FROM hq_documents WHERE name LIKE 'workflow:%' "
                                "ORDER BY updated_ts DESC LIMIT 20").fetchall()
        return [json.loads(r[0]) for r in rows]

    def get(self, wid: str) -> dict:
        return self._load(wid)

    def trace(self, wid: str) -> dict:
        """The workflow's recorded events in order, with its assessment."""
        wf = self._load(wid)
        with db.connect() as conn:
            events = db.get_entity_events(conn, "workflow", wid)
        return {"version": 1, "workflow_id": wid, "state": wf["state"], "events": events,
                "assessment": (wf.get("report") or {}).get("assessment")}

    def _recover(self) -> None:
        for wf in self.list():
            if wf["state"] == "running" or any(s["state"] == "running" for s in wf["steps"]):
                for s in wf["steps"]:
                    if s["state"] == "running":
                        s.update(state="interrupted", note="The dashboard stopped while this step ran. "
                                 "Inspect its task, then retry if it is safe.")
                wf["state"] = "paused"
                self._save(wf, "recovered")

    # planning --------------------------------------------------------------------
    def create(self, goal: str) -> dict:
        try:
            plan = planner.plan(goal)
        except ValueError as exc:
            raise WorkflowError(str(exc)) from None
        if any(s["action"] != "propose" for s in plan["steps"]):
            raise WorkflowError("This goal needs a local-only or manual hand-off; use a single task instead.")
        try:
            from jarvis_hub import preferences
            cwd = preferences.resolve_cwd()
        except (OSError, ValueError, KeyError):
            raise WorkflowError("Working directory is unavailable. Select a project first.") from None
        steps = []
        for s in plan["steps"]:
            agent = next((pid for pid in [s["platform"], *s["alternatives"]]
                          if pid in PROVIDERS and "foreground" in PROVIDERS[pid].capabilities
                          and PROVIDERS[pid].mode != "handoff" and ecosystem._provider_ready(pid)[0] is True), None)
            if agent is None:
                raise WorkflowError(f"No ready agent can run the '{s['id']}' step.", 409)
            preview = self.api.create_task_approval({"platform": agent, "task": s["description"], "cwd": cwd,
                                                     "timeout": STEP_TIMEOUT})
            self.api.deny(preview["id"], {})  # display only: the real approval is created when the step runs
            scope = {"id": s["id"], "platform": agent, "task": s["description"], "cwd": preview["scope"]["cwd"],
                     "timeout": STEP_TIMEOUT, "argv": preview["scope"]["argv"], "risk": s["risk"],
                     "depends_on": s["depends_on"]}
            steps.append({**scope, "expected_output": s["expected_output"],
                          "criterion": s["completion_criterion"], "digest": _digest(scope),
                          "state": "pending", "attempts": 0, "task_id": None, "output": "", "note": ""})
        wf = {"id": str(uuid.uuid4()), "goal": plan["goal"], "state": "planned", "created_at": _now(),
              "steps": steps, "plan_digest": _digest([s["digest"] for s in steps]), "report": None}
        return self._save(wf, "planned")

    # user actions ---------------------------------------------------------------
    def approve(self, wid: str, digest) -> dict:
        with self.lock:
            wf = self._load(wid)
            if wf["state"] != "planned":
                raise WorkflowError(f"Workflow is {wf['state']}.", 409)
            if digest != wf["plan_digest"]:
                raise WorkflowError("The plan changed. Review it again.", 409)
            for s in wf["steps"]:
                s["approved"] = s["risk"] == "review"  # write steps need their own approval
            wf["state"] = "running"
            self._save(wf, "approved")
        self.wake.set()
        return wf

    def approve_step(self, wid: str, step_id: str, digest) -> dict:
        with self.lock:
            wf = self._load(wid)
            step = self._step(wf, step_id)
            if step["state"] != "awaiting_approval" or digest != step["digest"]:
                raise WorkflowError("This step is not waiting for that exact approval.", 409)
            step.update(approved=True, state="pending")
            if wf["state"] == "awaiting_approval":
                wf["state"] = "running"
            self._save(wf, "step_approved", step_id)
        self.wake.set()
        return wf

    def control(self, wid: str, action: str) -> dict:
        with self.lock:
            wf = self._load(wid)
            if action == "pause" and wf["state"] in ("running", "awaiting_approval"):
                wf["state"] = "paused"
            elif action == "resume" and wf["state"] == "paused":
                wf["state"] = "running"
            elif action == "cancel" and wf["state"] in ACTIVE | {"planned"}:
                for s in wf["steps"]:
                    if s["state"] == "running" and s["task_id"]:
                        try:
                            self.api.cancel_task(s["task_id"])
                        except Exception:  # noqa: BLE001 - report below, keep cancelling others
                            s["note"] = "Cancellation request failed; check the task."
                    if s["state"] in ("pending", "awaiting_approval", "blocked"):
                        s["state"] = "cancelled"
                wf["state"] = "cancelled"
            else:
                raise WorkflowError(f"Cannot {action} a {wf['state']} workflow.", 409)
            self._save(wf, action)
        self.wake.set()
        return wf

    def retry(self, wid: str, step_id: str) -> dict:
        with self.lock:
            wf = self._load(wid)
            step = self._step(wf, step_id)
            if step["state"] not in ("failed", "interrupted") or wf["state"] in ("cancelled", "succeeded"):
                raise WorkflowError("Only a failed or interrupted step of an open workflow can be retried.", 409)
            step.update(state="pending", note="", output="",
                        approved=step["risk"] == "review")  # a write step asks again before any new attempt
            for s in wf["steps"]:
                if s["state"] == "blocked":
                    s["state"] = "pending"
            wf["state"] = "running"
            wf["report"] = None
            self._save(wf, "retry", step_id)
        self.wake.set()
        return wf

    @staticmethod
    def _step(wf, step_id):
        step = next((s for s in wf["steps"] if s["id"] == step_id), None)
        if step is None:
            raise WorkflowError("Step not found.", 404)
        return step

    # scheduling -----------------------------------------------------------------
    def _loop(self) -> None:
        idle_wait = 1.0
        while not self.closed.is_set():
            # Event-driven: actions and finished steps call wake.set(); the timeout is only a safety net.
            self.wake.wait(idle_wait)
            self.wake.clear()
            if self.closed.is_set():
                return  # never schedule after shutdown
            try:
                everything = sorted(self.list(), key=lambda wf: (wf["created_at"], wf["id"]))
                active = [wf for wf in everything if wf["state"] in ("running", "awaiting_approval")]
                # One workflow runs agents at a time: the one already running a step, else the oldest.
                owner = next((wf for wf in everything if any(s["state"] == "running" for s in wf["steps"])), None) \
                    or next((wf for wf in active if wf["state"] == "running"), None)
                for wf in active:
                    self._schedule(wf["id"], owner is None or wf["id"] == owner["id"])
                idle_wait = 1.0 if active else 30.0
            except Exception:  # noqa: BLE001 - a failed pass is retried on the next wake
                idle_wait = 1.0

    def _schedule(self, wid: str, may_start: bool = True) -> None:
        with self.lock:
            wf = self._load(wid)
            if wf["state"] not in ("running", "awaiting_approval"):
                return
            done = {s["id"] for s in wf["steps"] if s["state"] == "succeeded"}
            failed = {s["id"] for s in wf["steps"] if s["state"] in ("failed", "interrupted", "blocked", "cancelled")}
            changed = None
            for s in wf["steps"]:
                if s["state"] == "pending" and set(s["depends_on"]) & failed:
                    s["state"], changed = "blocked", s["id"]
                    failed.add(s["id"])
            running = sum(1 for s in wf["steps"] if s["state"] == "running")
            busy = {s["cwd"] for s in wf["steps"] if s["state"] == "running"}
            waiting = False
            pressure = jarvis_health.pressure() if may_start else None
            for s in wf["steps"]:
                if s["state"] != "pending" or not set(s["depends_on"]) <= done:
                    continue
                if not s.get("approved"):
                    s["state"], changed, waiting = "awaiting_approval", s["id"], True
                    continue
                if not may_start or running >= MAX_PARALLEL or s["cwd"] in busy:
                    continue  # the workspace lock allows one agent per directory, so share-a-directory steps queue
                if pressure:  # resource-aware: start nothing new while the laptop is short of memory or overloaded
                    if s["note"] != pressure:
                        s["note"], changed = pressure, s["id"]
                    continue
                busy.add(s["cwd"])
                s.update(state="running", attempts=s["attempts"] + 1, note="")
                running += 1
                self._save(wf, "step_started", s["id"])
                worker = threading.Thread(target=self._run_step, args=(wid, dict(s)), daemon=True)
                self.workers[(wid, s["id"])] = worker
                worker.start()
            states = {s["state"] for s in wf["steps"]}
            if states <= {"succeeded"}:
                # The executor's word is not enough: an independent check of the recorded evidence decides.
                verdicts = {r["step"]: r for r in assessor.assess(wf, self.api.task_detail)["requirements"]}
                for s in wf["steps"]:
                    if verdicts[s["id"]]["verdict"] != "satisfied":
                        s.update(state="failed", note="Assessment: " + verdicts[s["id"]]["reason"])
                wf["state"] = "succeeded" if all(s["state"] == "succeeded" for s in wf["steps"]) else "failed"
                changed = changed or "done"
            elif not states & {"pending", "running", "awaiting_approval"}:
                wf["state"], changed = "failed", changed or "done"
            elif waiting or ("awaiting_approval" in states and "running" not in states):
                wf["state"] = "awaiting_approval"
            if wf["state"] in ("succeeded", "failed"):
                wf["report"] = {**self._report(wf), "assessment": assessor.assess(wf, self.api.task_detail)}
            if changed:
                self._save(wf, "finished" if wf["state"] in ("succeeded", "failed") else "step_state",
                           None if changed == "done" else changed)

    def _run_step(self, wid: str, planned: dict) -> None:
        state, note, output, task_id = "failed", "", "", None
        try:
            rec = self.api.create_task_approval({"platform": planned["platform"], "task": planned["task"],
                                                 "cwd": planned["cwd"], "timeout": planned["timeout"]})
            scope = rec["scope"]
            if (scope["platform"], scope["cwd"], scope["task"], scope["argv"]) != (
                    planned["platform"], planned["cwd"], planned["task"], planned["argv"]):
                self.api.deny(rec["id"], {})
                raise WorkflowError("The step's command or directory changed after approval; it was not run.")
            self.api.approve(rec["id"], {"scope_digest": rec["scope_digest"]})  # bound to the user's approval
            task_id = self.api.submit_task({"approval_id": rec["id"]})["id"]
            self._update_step(wid, planned["id"], task_id=task_id)
            shown = ""
            while True:
                detail = self.api.task_detail(task_id) or {}
                if detail.get("state") in TERMINAL_TASK:
                    break
                reason = inference.waiting_reason("agent") or ""  # the step's task queues for the shared model
                if reason != shown:
                    shown = reason
                    self._update_step(wid, planned["id"], note=reason)
                if self.closed.wait(self.poll):
                    return  # shutting down: recovery marks this step interrupted on the next start
            output = str(detail.get("output") or detail.get("error") or "")[-4000:]
            # Deterministic verification: success, exit code 0 and a non-empty result.
            if detail["state"] == "succeeded" and detail.get("exit_code") in (0, None) and output.strip():
                state = "succeeded"
            else:
                note = f"Task {detail['state']}" + (f", exit code {detail.get('exit_code')}" if detail.get("exit_code") not in (None, 0) else "") \
                    + ("" if output.strip() else ", no output")
                state = "cancelled" if detail["state"] == "cancelled" else "failed"
        except Exception as exc:  # noqa: BLE001 - every failure is recorded on the step
            note = str(exc)[:300]
        try:
            self._update_step(wid, planned["id"], state=state, note=note, output=output, task_id=task_id)
        except Exception:  # noqa: BLE001 - storage gone (shutdown); recovery marks the step interrupted
            return
        self.wake.set()

    def _update_step(self, wid, step_id, **fields):
        with self.lock:
            wf = self._load(wid)
            step = self._step(wf, step_id)
            if wf["state"] == "cancelled" and fields.get("state") not in (None, "cancelled"):
                fields["state"] = "cancelled"
            step.update(fields)
            self._save(wf, "step_" + fields["state"] if "state" in fields else "step_task", step_id)

    @staticmethod
    def _report(wf) -> dict:
        return {"state": wf["state"], "finished_at": _now(),
                "steps": [{"id": s["id"], "state": s["state"], "agent": s["platform"], "attempts": s["attempts"],
                           "note": s["note"], "output_tail": s["output"][-600:]} for s in wf["steps"]]}
