"""Shared local API state for tasks, approvals, projects, workflows and diagnostics.

This module is deliberately a thin layer over the existing orchestration engine:
it reuses ``cli._foreground``, the task ledger, the workflow checkpoints and the
artifact store instead of implementing a second execution engine.
"""
from __future__ import annotations

import copy
import hashlib
import hmac
import json
import os
import re
import sys
import threading
import time
import uuid
from datetime import datetime, timezone

from jarvis_hub import (
    __version__,
    artifacts,
    checkpoints,
    db,
    ecosystem,
    preferences,
    providers,
    tasks,
    verification,
)
from jarvis_hub.dashboard_sessions import SessionError
from jarvis_hub.profiles import DEFAULT_PROFILES
from jarvis_hub.providers import PROVIDERS, build_plan
from jarvis_hub.verification import VerificationError

APPROVAL_TTL = 600.0
MAX_APPROVALS = 256
MAX_API_TASKS_ACTIVE = 8
MAX_RUN_RECORDS = 128
MAX_RESULT_OUTPUT = 100_000
MAX_ARTIFACT_BYTES = artifacts.MAX_ARTIFACT_BYTES
MAX_TASK_TEXT = 4096
MAX_SESSION_WORK = 12
AUTO_PROVIDERS = ("openjarvis", "claude_code_fcc", "freebuff", "codex")
MAX_TIMEOUT = 3600
UUID_RE = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
DIGEST_RE = re.compile(r"[0-9a-f]{64}")
TERMINAL = set(db.TASK_TERMINAL) | set(tasks.TERMINAL)
TASK_KEYS = (
    "id", "platform", "state", "created_at", "updated_at", "exit_code",
    "execution_seconds", "queue_seconds", "priority", "recovery_pending",
)


def _iso(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")


def _uuid(value, message="Invalid identifier."):
    if not isinstance(value, str) or not UUID_RE.fullmatch(value):
        raise SessionError(400, message)
    return value


def _expect_fields(data, *, required=(), optional=()):
    if not isinstance(data, dict):
        raise SessionError(400, "Expected a JSON object.")
    allowed = set(required) | set(optional)
    if not set(required) <= set(data) <= allowed:
        raise SessionError(400, "Unexpected or missing JSON fields.")
    return data


def _task_text(value):
    if (not isinstance(value, str) or not value.strip() or len(value) > MAX_TASK_TEXT
            or any(not c.isprintable() and c not in "\n\t" for c in value)):
        raise SessionError(400, "Task must be 1-4096 printable characters.")
    return value.strip()


def _positive_timeout(value):
    if type(value) is not int or not 1 <= value <= MAX_TIMEOUT:
        raise SessionError(400, "Timeout must be an integer from 1 through 3600.")
    return value


class LocalApi:
    """Process-local approval store and in-memory results over persistent tasks."""

    def __init__(self, sessions, *, approval_ttl=APPROVAL_TTL):
        self.sessions = sessions
        self._lock = threading.RLock()
        self._approvals = {}
        self._runs = {}
        self._closed = False
        self._approval_ttl = approval_ttl
        self._started = time.monotonic()

    # -- approvals -----------------------------------------------------
    def close(self):
        with self._lock:
            self._closed = True
            for rec in self._approvals.values():
                if rec["state"] in ("pending", "approved"):
                    rec["state"] = "expired"
                    rec["expires_at"] = _iso(time.time())
            self._runs.clear()

    def _expire_locked(self, now):
        for rec in self._approvals.values():
            if rec["state"] in ("pending", "approved") and rec["expires_ts"] <= now:
                rec["state"] = "expired"

    def _approval_locked(self, approval_id):
        rec = self._approvals.get(approval_id)
        if rec is None:
            raise SessionError(404, "Approval not found.")
        return rec

    def _prune_approvals_locked(self, now):
        if len(self._approvals) < MAX_APPROVALS:
            return
        for aid, rec in list(self._approvals.items()):
            terminal = rec["state"] in ("denied", "expired", "consumed")
            if terminal and now - rec["created_ts"] >= self._approval_ttl * 2:
                del self._approvals[aid]
        while len(self._approvals) >= MAX_APPROVALS:
            terminal = [(rec["created_ts"], aid) for aid, rec in self._approvals.items()
                        if rec["state"] in ("denied", "expired", "consumed")]
            if not terminal:
                raise SessionError(409, "Approval limit reached. Wait for pending approvals to expire.")
            _, aid = min(terminal)
            del self._approvals[aid]

    @staticmethod
    def _approval_public(rec):
        return {
            "version": 1,
            "id": rec["id"],
            "kind": rec.get("kind", "task"),
            "state": rec["state"],
            "created_at": rec["created_at"],
            "expires_at": rec["expires_at"],
            "decided_at": rec.get("decided_at"),
            "consumed_at": rec.get("consumed_at"),
            "scope_digest": rec["scope_digest"],
            "scope": copy.deepcopy(rec["scope"]),
            "plan": copy.deepcopy(rec["plan_public"]),
            "task_id": rec.get("task_id"),
            "route": copy.deepcopy(rec.get("route")),
        }

    def _resolve_task_cwd(self, data):
        project = data.get("project")
        raw_cwd = data.get("cwd")
        if project is not None and raw_cwd is not None:
            raise SessionError(400, "Provide project or cwd, not both.")
        if project is not None:
            if not isinstance(project, str) or not project:
                raise SessionError(400, "Invalid project name.")
            try:
                settings = preferences.load()
            except (OSError, ValueError):
                raise SessionError(400, "Project preferences are unavailable.") from None
            path = settings["projects"].get(project)
            if path is None:
                raise SessionError(400, "Unknown project.")
            if not os.path.isdir(path):
                raise SessionError(400, "Project directory is missing.")
            return project, os.path.realpath(path)
        if raw_cwd is not None:
            if (not isinstance(raw_cwd, str) or not raw_cwd.strip() or len(raw_cwd) > 4096
                    or "\0" in raw_cwd or not raw_cwd.isprintable()):
                raise SessionError(400, "Invalid working directory.")
            chosen = os.path.abspath(os.path.expanduser(raw_cwd.strip()))
            if not os.path.isdir(chosen):
                raise SessionError(400, "Working directory does not exist.")
            return None, os.path.realpath(chosen)
        try:
            chosen = preferences.resolve_cwd()
        except (OSError, ValueError, KeyError):
            raise SessionError(400, "Working directory is unavailable.") from None
        if not os.path.isdir(chosen):
            raise SessionError(400, "Working directory does not exist.")
        return None, os.path.realpath(chosen)

    def _auto_route(self, task):
        """Choose a detected execution provider using local heuristics only."""
        from jarvis_hub import router
        if router.analyze_task(task).sensitive:
            raise SessionError(400, "Automatic routing refuses potentially sensitive tasks. Use local chat or explicitly review a provider.")
        candidates = {pid: DEFAULT_PROFILES[pid] for pid in AUTO_PROVIDERS
                      if pid in PROVIDERS and "foreground" in PROVIDERS[pid].capabilities}
        probes = {pid: (lambda pid=pid: ecosystem._provider_ready(pid)[0]) for pid in candidates}
        ranked = router.recommend(task, profiles=candidates, probes=probes, use_llm=False,
                                  use_feedback=True, use_history=True)
        ready = [row for row in ranked.ranked if row.available is True and row.score > 0]
        selected = preferences.selected_provider()
        if selected is not None:
            match = next((row for row in ready if row.profile.id == selected), None)
            if not match:
                raise SessionError(409, "Preferred provider is not detected or cannot run this task. Choose another provider explicitly or change routing preferences.")
            chosen = match
            reason = "User routing preference"
        elif ready:
            chosen = ready[0]
            reason = "Highest-scoring detected foreground provider"
        else:
            raise SessionError(409, "No eligible foreground provider detected. Configure a provider or select one explicitly.")
        return chosen.profile.id, {"method": reason, "score": chosen.score,
                                  "reasons": chosen.reasons, "warnings": chosen.warnings,
                                  "inference_verified": False}

    def background_status(self):
        from jarvis_hub import supervisor
        try:
            status = supervisor.status()
        except (OSError, ValueError, RuntimeError):
            status = {"running": False, "accepting": False}
        return {"version": 1, "supported": os.name == "posix",
                "run_enabled": os.environ.get("JARVIS_HUB_ALLOW_RUN") == "1",
                "running": status.get("running") is True,
                "accepting": status.get("accepting") is True}

    def create_background_approval(self, data):
        from jarvis_hub.worker import validate
        _expect_fields(data, required=("kind", "platform", "task"),
                       optional=("project", "cwd", "timeout", "durable", "priority"))
        if data["platform"] != "openjarvis":
            raise SessionError(400, "Background execution supports OpenJarvis only.")
        status = self.background_status()
        if not status["supported"] or not status["run_enabled"]:
            raise SessionError(403, "Background execution requires POSIX and JARVIS_HUB_ALLOW_RUN=1.")
        if not status["running"] or not status["accepting"]:
            raise SessionError(409, "Start the supervisor before requesting background work.")
        durable = data.get("durable", False)
        priority = data.get("priority", 0)
        if type(durable) is not bool or type(priority) is not int or not 0 <= priority <= 9:
            raise SessionError(400, "Invalid persistence choice or queue priority.")
        task = _task_text(data["task"])
        project, cwd = self._resolve_task_cwd(data)
        timeout = _positive_timeout(data.get("timeout", 120))
        request = {"op": "submit", "approve": True, "platform": "openjarvis",
                   "task": task, "cwd": cwd, "timeout": timeout,
                   "durable": durable, "priority": priority}
        try:
            plan, binding = validate(request)
        except (OSError, ValueError, RuntimeError):
            raise SessionError(400, "Background task is sensitive, unsupported, or OpenJarvis is unavailable.") from None
        request["binding"] = binding
        scope = {"platform": "openjarvis", "mode": "background", "task": task,
                 "cwd": cwd, "project": project, "timeout": timeout, "argv": list(plan.argv),
                 "durable": durable, "priority": priority,
                 "expected_artifact": None, "supervisor_binding": binding}
        digest = hashlib.sha256(json.dumps(scope, sort_keys=True, separators=(",", ":"),
                                            ensure_ascii=False).encode("utf-8")).hexdigest()
        now = time.time()
        with self._lock:
            if self._closed:
                raise SessionError(503, "Local API is shutting down.")
            self._expire_locked(now)
            self._prune_approvals_locked(now)
            aid = str(uuid.uuid4())
            rec = {"id": aid, "kind": "background", "state": "pending", "created_ts": now,
                   "expires_ts": now + self._approval_ttl, "created_at": _iso(now),
                   "expires_at": _iso(now + self._approval_ttl), "scope": scope, "scope_digest": digest,
                   "plan": plan, "plan_public": plan.to_dict(), "request": request}
            self._approvals[aid] = rec
            return self._approval_public(rec)

    def _submit_background_locked(self, rec):
        from jarvis_hub import supervisor
        from jarvis_hub.worker import validate
        status = self.background_status()
        if not status["run_enabled"] or not status["supported"]:
            raise SessionError(403, "Background execution is disabled.")
        if not status["running"] or not status["accepting"]:
            raise SessionError(409, "Supervisor is not accepting work.")
        request = copy.deepcopy(rec["request"])
        try:
            if validate(request)[1] != request["binding"]:
                raise ValueError("Binding changed")
        except (OSError, ValueError, RuntimeError):
            raise SessionError(409, "Launch parameters changed. Request a new approval.") from None
        # A failed socket acknowledgement is ambiguous: consume before RPC
        # and never retry implicitly because the daemon may have queued it.
        rec.update(state="consumed", consumed_at=_iso(time.time()), consumed_ts=time.time())
        try:
            row = supervisor.rpc(request)
            tid = _uuid(row["id"])
        except (OSError, ValueError, KeyError, TypeError, SessionError):
            raise SessionError(503, "Queue submission was not confirmed. Check task history before creating another request.") from None
        rec["task_id"] = tid
        return {**self._safe_task(row), "version": 1, "approval_id": rec["id"],
                "payload_persisted": bool(row.get("payload_persisted"))}

    def create_task_approval(self, data):
        if isinstance(data, dict) and data.get("kind") == "background":
            return self.create_background_approval(data)
        _expect_fields(
            data,
            required=("platform", "task"),
            optional=("kind", "project", "cwd", "timeout", "expected_artifact", "specialist", "session_id"),
        )
        if data.get("kind", "task") != "task":
            raise SessionError(400, "Only task approvals are supported.")
        platform = data["platform"]
        if not isinstance(platform, str):
            raise SessionError(400, "Invalid platform.")
        task = _task_text(data["task"])
        original_task = task
        route = None
        if platform == "auto":
            platform, route = self._auto_route(task)
        session_id = data.get("session_id")
        if "session_id" in data:
            _uuid(session_id, "Invalid session identifier.")
            if not self.sessions.has(session_id):
                raise SessionError(404, "Session not found.")
            if self.sessions.is_temporary(session_id):
                raise SessionError(400, "Temporary conversations cannot create persistent task records.")
        provider = PROVIDERS.get(platform)
        if (provider is None or provider.mode == "handoff" or provider.id == "review"
                or "foreground" not in provider.capabilities):
            raise SessionError(400, "Platform does not support foreground tasks.")
        specialist = data.get("specialist")
        if "specialist" in data:
            from jarvis_hub import agency
            from jarvis_hub.router import analyze_task
            if platform not in agency.RUNNERS:
                raise SessionError(400, "Specialist execution requires a supported provider.")
            if os.environ.get("JARVIS_HUB_ALLOW_RUN") != "1":
                raise SessionError(403, "Specialist execution requires JARVIS_HUB_ALLOW_RUN=1.")
            if analyze_task(task).sensitive:
                raise SessionError(400, "Task appears sensitive. Use local tool-free chat.")
            try:
                task = _task_text(agency.compose(specialist, task))
            except ValueError as exc:
                raise SessionError(400, str(exc)) from None
        timeout = _positive_timeout(data.get("timeout", 600))
        project, cwd = self._resolve_task_cwd(data)
        expected_artifact = data.get("expected_artifact")
        if expected_artifact is not None:
            try:
                expected_artifact = verification.validate_path(expected_artifact)
            except VerificationError:
                raise SessionError(400, "Invalid expected artifact path.") from None
        try:
            plan = build_plan(platform, task, cwd)
        except (OSError, ValueError):
            raise SessionError(400, "Unable to build a launch plan.") from None
        if not plan.argv or plan.mode == "handoff":
            raise SessionError(400, "Provider cannot run a foreground task.")
        plan.expected_artifact = expected_artifact
        scope = {
            "platform": plan.platform_id,
            "mode": plan.mode,
            "task": task,
            "cwd": plan.cwd,
            "project": project,
            "timeout": timeout,
            "expected_artifact": plan.expected_artifact,
            "argv": list(plan.argv),
        }
        if specialist is not None:
            scope["specialist"] = specialist
        if session_id is not None:
            scope["session_id"] = session_id
        canonical = {
            **scope,
            "stdin": plan.stdin,
            "env": sorted([list(item) for item in plan.env_extra.items()]),
            "version": 1,
        }
        digest = hashlib.sha256(
            json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        now = time.time()
        with self._lock:
            if self._closed:
                raise SessionError(503, "Local API is shutting down.")
            self._expire_locked(now)
            self._prune_approvals_locked(now)
            if session_id is not None:
                count = sum(rec["scope"].get("session_id") == session_id
                            for rec in self._approvals.values())
                if count >= MAX_SESSION_WORK:
                    raise SessionError(409, "Conversation task-request limit reached. Start a new conversation.")
                self.sessions.note_task_request(session_id, original_task)
            aid = str(uuid.uuid4())
            record = {
                "id": aid,
                "state": "pending",
                "created_ts": now,
                "expires_ts": now + self._approval_ttl,
                "created_at": _iso(now),
                "expires_at": _iso(now + self._approval_ttl),
                "decided_at": None,
                "consumed_at": None,
                "scope": scope,
                "scope_digest": digest,
                "plan": plan,
                "plan_public": plan.to_dict(),
                "request": {"task": task, "timeout": timeout, "cwd": cwd},
                "route": route,
            }
            self._approvals[aid] = record
            return self._approval_public(record)

    def list_approvals(self):
        now = time.time()
        with self._lock:
            self._expire_locked(now)
            records = sorted(self._approvals.values(), key=lambda rec: rec["created_ts"], reverse=True)
            return {"version": 1, "approvals": [self._approval_public(rec) for rec in records[:50]]}

    def session_work(self, session_id):
        row = self.sessions.get(_uuid(session_id, "Invalid session identifier."))
        with self._lock:
            self._expire_locked(time.time())
            approvals = [self._approval_public(rec) for rec in self._approvals.values()
                         if rec["scope"].get("session_id") == session_id]
        task_ids = row["task_ids"][-MAX_SESSION_WORK:]
        results = []
        for task_id in task_ids:
            detail = self.task_detail(task_id)
            if detail is None:
                run = self.run_public(task_id)
                detail = {"id": task_id, "state": run["state"] if run else "unavailable"}
                if run and run["error"]:
                    detail["error"] = run["error"]
            result = {key: detail[key] for key in
                      ("id", "state", "platform", "error", "exit_code", "finished", "result", "artifacts")
                      if key in detail}
            output = detail.get("output")
            if isinstance(output, str):
                result["output"] = output[:8000]
                result["output_truncated"] = len(output) > 8000
            results.append(result)
        return {"version": 1, "approvals": approvals[-MAX_SESSION_WORK:], "tasks": results,
                "task_count": len(row["task_ids"])}

    def get_approval(self, approval_id):
        approval_id = _uuid(approval_id, "Invalid approval identifier.")
        with self._lock:
            self._expire_locked(time.time())
            return self._approval_public(self._approval_locked(approval_id))

    @staticmethod
    def _check_digest(rec, supplied):
        if not isinstance(supplied, str) or not DIGEST_RE.fullmatch(supplied):
            raise SessionError(400, "Invalid approval scope digest.")
        if not hmac.compare_digest(rec["scope_digest"], supplied):
            raise SessionError(409, "Approval scope digest does not match.")

    def approve(self, approval_id, data):
        _expect_fields(data, required=("scope_digest",))
        approval_id = _uuid(approval_id, "Invalid approval identifier.")
        now = time.time()
        with self._lock:
            self._expire_locked(now)
            rec = self._approval_locked(approval_id)
            self._check_digest(rec, data["scope_digest"])
            if rec["state"] == "expired":
                raise SessionError(409, "Approval expired.")
            if rec["scope"].get("session_id") and not self.sessions.has(rec["scope"]["session_id"]):
                rec["state"] = "expired"
                raise SessionError(409, "Approval conversation no longer exists.")
            if rec["state"] == "approved":
                return self._approval_public(rec)
            if rec["state"] == "pending":
                rec["state"] = "approved"
                rec["decided_ts"] = now
                rec["decided_at"] = _iso(now)
                return self._approval_public(rec)
            raise SessionError(409, f"Approval is already {rec['state']}.")

    def deny(self, approval_id, data):
        _expect_fields(data)
        approval_id = _uuid(approval_id, "Invalid approval identifier.")
        now = time.time()
        with self._lock:
            self._expire_locked(now)
            rec = self._approval_locked(approval_id)
            if rec["state"] == "denied":
                return self._approval_public(rec)
            if rec["state"] in ("pending", "approved"):
                rec["state"] = "denied"
                rec["decided_ts"] = now
                rec["decided_at"] = _iso(now)
                return self._approval_public(rec)
            raise SessionError(409, f"Approval is already {rec['state']}.")

    # -- task submission / execution ----------------------------------
    def _prune_runs_locked(self):
        finished = [(run["created_ts"], tid) for tid, run in self._runs.items() if run["finished"]]
        while len(self._runs) > MAX_RUN_RECORDS and finished:
            _, tid = min(finished)
            self._runs.pop(tid, None)
            finished = [(run["created_ts"], other) for other, run in self._runs.items() if run["finished"]]

    def submit_task(self, data):
        _expect_fields(data, required=("approval_id",), optional=("session_id",))
        approval_id = _uuid(data["approval_id"], "Invalid approval identifier.")
        session_id = data.get("session_id")
        if session_id is not None:
            _uuid(session_id, "Invalid session identifier.")
            if not self.sessions.has(session_id):
                raise SessionError(404, "Session not found.")
            if self.sessions.is_temporary(session_id):
                raise SessionError(400, "Temporary conversations cannot create persistent task records.")
        now = time.time()
        with self._lock:
            if self._closed:
                raise SessionError(503, "Local API is shutting down.")
            self._expire_locked(now)
            rec = self._approval_locked(approval_id)
            bound = rec["scope"].get("session_id")
            if bound is not None and session_id != bound:
                raise SessionError(409, "Approval is bound to a different conversation.")
            if rec["state"] == "consumed":
                raise SessionError(409, "Approval was already used.")
            if rec["state"] == "expired":
                raise SessionError(409, "Approval expired.")
            if rec["state"] != "approved":
                raise SessionError(409, f"Approval is {rec['state']}, not approved.")
            if rec.get("kind") == "background":
                if session_id is not None:
                    raise SessionError(400, "Background approvals are not bound to ephemeral conversations.")
                return self._submit_background_locked(rec)
            if sum(1 for run in self._runs.values() if not run["finished"]) >= MAX_API_TASKS_ACTIVE:
                raise SessionError(409, "Too many active API tasks.")
            if rec["expires_ts"] <= now:
                rec["state"] = "expired"
                raise SessionError(409, "Approval expired.")
            if rec["scope"].get("specialist") is not None and os.environ.get("JARVIS_HUB_ALLOW_RUN") != "1":
                raise SessionError(403, "Specialist execution is disabled.")
            task_id = str(uuid.uuid4())
            # Reserve the linked task before consuming or starting the worker,
            # so deleting a session cannot race an authorized execution.
            if session_id is not None:
                self.sessions.attach_task(session_id, task_id, reserve=True)
            rec["state"] = "consumed"
            rec["consumed_ts"] = now
            rec["consumed_at"] = _iso(now)
            rec["task_id"] = task_id
            plan = rec["plan"]
            request = rec["request"]
            run = {
                "task_id": task_id,
                "approval_id": approval_id,
                "session_id": session_id,
                "created_ts": now,
                "finished": False,
                "started": False,
                "start_error": None,
                "state": "awaiting_approval",
                "output": None,
                "result": None,
                "error": None,
                "artifact": None,
            }
            self._runs[task_id] = run
            self._prune_runs_locked()
            started = threading.Event()

            def worker():
                self._run_task(task_id, run, plan, request["task"], request["timeout"], started)

            try:
                threading.Thread(
                    target=worker, name="ecosystem-api-task", daemon=True
                ).start()
            except RuntimeError:
                run["finished"] = True
                run["start_error"] = "Unable to start the task worker."
                run["error"] = "Unable to start the task worker."
                self.sessions.mark_task(task_id, False)
                raise SessionError(503, "Unable to start the task worker.") from None
        if not started.wait(5):
            raise SessionError(503, "Task startup was not confirmed.")
        with self._lock:
            start_error = run["start_error"]
        if start_error:
            raise SessionError(503, "Task could not be started.")
        task = self.task_detail(task_id)
        response = dict(task or {
            "version": 1, "id": task_id, "state": "awaiting_approval",
            "platform": plan.platform_id, "created_at": _iso(now), "updated_at": _iso(now),
        })
        response["approval_id"] = approval_id
        if session_id is not None and run["session_id"] == session_id:
            response["session_id"] = session_id
        return response

    def _run_task(self, task_id, run, plan, task, timeout, started):
        final_state = "failed"
        result = None
        state_error = None

        def mark_started():
            with self._lock:
                run["started"] = True
            self.sessions.mark_task(task_id, True)
            started.set()

        try:
            # Reuse the existing CLI foreground orchestration rather than
            # duplicating task creation, approval binding, dispatch, fallback
            # and cancellation handling here.
            from jarvis_hub.cli import _foreground
            _, final_state, result = _foreground(
                plan, task, timeout, yes=True, task_id=task_id, started=mark_started
            )
        except Exception:
            state_error = "Task execution failed."
            try:
                item = tasks.get(task_id)
                if item is not None and item["state"] not in TERMINAL:
                    tasks.transition(task_id, "interrupted")
            except Exception:
                pass
        output_text = None
        result_public = None
        artifact_public = None
        if result is not None:
            output_text = result.output if isinstance(result.output, str) else ""
            output_text = output_text[:MAX_RESULT_OUTPUT]
            result_public = {
                "ok": bool(result.ok),
                "cancelled": bool(result.cancelled),
                "error_code": result.error_code,
                "exit_code": result.exit_code,
                "duration_ms": result.duration_ms,
                "verification": copy.deepcopy(result.verification),
                "note": result.note,
            }
            if (result.ok and plan.expected_artifact
                    and isinstance(result.verification, dict)
                    and result.verification.get("status") == "passed"):
                sha = result.verification.get("sha256")
                if isinstance(sha, str) and DIGEST_RE.fullmatch(sha):
                    try:
                        content = verification.read_artifact(
                            plan.cwd, plan.expected_artifact, sha, max_bytes=MAX_ARTIFACT_BYTES
                        )
                        artifact_public = {
                            "name": plan.expected_artifact,
                            "sha256": sha,
                            "size_bytes": len(content),
                            "content": content,
                        }
                    except (OSError, ValueError):
                        artifact_public = None
        elif final_state == "cancelled":
            result_public = {"ok": False, "cancelled": True, "error_code": "cancelled"}
        elif state_error:
            result_public = {"ok": False, "error": state_error}
        with self._lock:
            if not run["started"]:
                run["start_error"] = "Task could not be started."
                run["error"] = state_error or "Task could not be started."
            elif state_error:
                run["error"] = state_error
            run.update({
                "finished": True,
                "state": final_state,
                "output": output_text,
                "result": result_public,
                "artifact": artifact_public,
            })
            if not started.is_set():
                started.set()
        self.sessions.mark_task(task_id, False)

    def run_public(self, task_id):
        with self._lock:
            run = self._runs.get(task_id)
            if run is None:
                return None
            return {
                "task_id": run["task_id"],
                "approval_id": run["approval_id"],
                "session_id": run["session_id"],
                "state": run["state"],
                "finished": run["finished"],
                "output": run["output"],
                "result": copy.deepcopy(run["result"]),
                "error": run["error"],
                "started": run["started"],
            }

    def task_artifacts_public(self, task_id):
        with self._lock:
            run = self._runs.get(task_id)
            artifact = run.get("artifact") if run else None
            if not artifact:
                return []
            return [{
                "name": artifact["name"],
                "sha256": artifact["sha256"],
                "size_bytes": artifact["size_bytes"],
                "download": f"/v1/tasks/{task_id}/artifacts/content",
            }]

    def task_artifact(self, task_id):
        with self._lock:
            run = self._runs.get(task_id)
            artifact = run.get("artifact") if run else None
            return copy.deepcopy(artifact)

    # -- task and workflow inspection ---------------------------------
    @staticmethod
    def _safe_task(detail):
        public = {key: detail[key] for key in TASK_KEYS if key in detail}
        public["events"] = [
            {key: event[key] for key in ("state", "at") if key in event}
            for event in detail.get("events", [])
        ]
        return public

    def task_detail(self, task_id):
        if not isinstance(task_id, str) or not UUID_RE.fullmatch(task_id):
            raise SessionError(400, "Invalid task identifier.")
        response = ecosystem.run_command("/tasks show " + task_id)
        if not response["ok"]:
            return None
        detail = self._safe_task(response["structured"])
        detail["version"] = 1
        run = self.run_public(task_id)
        if run is not None:
            detail["approval_id"] = run["approval_id"]
            if run["session_id"] is not None:
                detail["session_id"] = run["session_id"]
            detail["started"] = run["started"]
            detail["finished"] = run["finished"]
            if run["output"] is not None:
                detail["output"] = run["output"]
            if run["result"] is not None:
                detail["result"] = run["result"]
            if run["error"] is not None:
                detail["error"] = run["error"]
            detail["artifacts"] = self.task_artifacts_public(task_id)
        return detail

    def task_logs(self, task_id):
        detail = self.task_detail(task_id)
        if detail is None:
            raise SessionError(404, "Task not found.")
        events = []
        if db.db_path().exists():
            try:
                with db.connect(read_only=True) as conn:
                    events = db.get_entity_events(conn, "task", task_id)
            except (OSError, ValueError, FileNotFoundError):
                events = []
        if not events:
            events = [
                {"seq": None, "entity_type": "task", "entity_id": task_id,
                 "category": "state", "state": event.get("state"),
                 "detail": None, "at": event.get("at"), "at_ts": None}
                for event in detail.get("events", [])
            ]
        run = self.run_public(task_id)
        return {
            "version": 1,
            "task_id": task_id,
            "task": detail,
            "events": events,
            "output": run["output"] if run is not None else None,
            "result": run["result"] if run is not None else None,
            "output_available": bool(run is not None and run["output"] is not None),
            "artifacts": self.task_artifacts_public(task_id),
        }

    def list_tasks(self):
        response = ecosystem.run_command("/tasks list")
        if not response["ok"]:
            raise SessionError(503, "Task metadata unavailable.")
        return response["structured"]

    def cancel_task(self, task_id):
        if not isinstance(task_id, str) or not UUID_RE.fullmatch(task_id):
            raise SessionError(400, "Invalid task identifier.")
        item = tasks.get(task_id)
        if item is None:
            from jarvis_hub import supervisor
            try:
                background = next(
                    (row for row in supervisor.snapshot() if row["id"] == task_id), None
                )
            except (OSError, ValueError):
                background = None
            if background is None:
                raise SessionError(404, "Task not found.")
            if background["state"] in TERMINAL:
                return {"version": 1, "id": task_id, "state": background["state"],
                        "cancellation_requested": False}
            try:
                cancelled = supervisor.rpc({"op": "cancel", "id": task_id})
                state = cancelled.get("state", background["state"])
                return {"version": 1, "id": task_id, "state": state,
                        "cancellation_requested": state in ("cancelled", "cancellation_requested")}
            except (OSError, ValueError):
                return {"version": 1, "id": task_id, "state": background["state"],
                        "cancellation_requested": False}
        updated = tasks.request_cancel(task_id)
        if updated is None:
            raise SessionError(404, "Task not found.")
        return {
            "version": 1,
            "id": task_id,
            "state": updated["state"],
            "cancellation_requested": bool(updated.get("cancellation_requested")),
        }

    @staticmethod
    def _workflow_row(workflow_id):
        if not isinstance(workflow_id, str) or not UUID_RE.fullmatch(workflow_id):
            raise SessionError(400, "Invalid workflow identifier.")
        try:
            row, = checkpoints.public_rows(workflow_id)
        except ValueError:
            raise SessionError(404, "Workflow not found.") from None
        row = dict(row)
        row.pop("binding", None)
        return row

    def list_workflows(self):
        try:
            rows = checkpoints.public_rows()
        except (OSError, ValueError):
            raise SessionError(503, "Workflow metadata unavailable.") from None
        public = []
        for row in rows:
            item = dict(row)
            item.pop("binding", None)
            public.append(item)
        return {"version": 1, "workflows": public}

    def workflow_detail(self, workflow_id):
        row = self._workflow_row(workflow_id)
        row["version"] = 1
        events = []
        if db.db_path().exists():
            try:
                with db.connect(read_only=True) as conn:
                    events = db.get_entity_events(conn, "workflow", workflow_id)
            except (OSError, ValueError, FileNotFoundError):
                events = []
        row["events"] = events
        return row

    def workflow_logs(self, workflow_id):
        row = self.workflow_detail(workflow_id)
        return {
            "version": 1,
            "workflow_id": workflow_id,
            "workflow": row,
            "events": row.get("events", []),
        }

    def cancel_workflow(self, workflow_id):
        if not isinstance(workflow_id, str) or not UUID_RE.fullmatch(workflow_id):
            raise SessionError(400, "Invalid workflow identifier.")
        try:
            row = checkpoints.request_cancel(workflow_id)
        except ValueError as exc:
            if "not found" in str(exc).lower():
                raise SessionError(404, "Workflow not found.") from None
            raise SessionError(409, "Workflow cancellation failed. Inspect task history and retry.") from None
        public = dict(row)
        public.pop("binding", None)
        public["version"] = 1
        return public

    # -- artifacts -----------------------------------------------------
    def workflow_artifacts(self, workflow_id):
        self._workflow_row(workflow_id)
        if not db.db_path().exists():
            return {"version": 1, "workflow_id": workflow_id, "artifacts": []}
        try:
            with db.connect(read_only=True) as conn:
                rows = db.list_workflow_artifacts(conn, workflow_id)
        except (OSError, ValueError, FileNotFoundError):
            raise SessionError(503, "Artifact metadata unavailable.") from None
        result = []
        for row in rows:
            result.append({
                "id": row["id"],
                "producer_step": row["producer_step"],
                "consumer_step": row["consumer_step"],
                "provider_id": row["provider_id"],
                "sha256": row["sha256"],
                "size_bytes": row["size_bytes"],
                "created_at": _iso(row["created_ts"]),
                "expires_at": _iso(row["expires_ts"]),
                "download": f"/v1/workflows/{workflow_id}/artifacts/{row['id']}",
            })
        return {"version": 1, "workflow_id": workflow_id, "artifacts": result}

    def workflow_artifact(self, workflow_id, artifact_id):
        self._workflow_row(workflow_id)
        if (not isinstance(artifact_id, str) or not UUID_RE.fullmatch(artifact_id)):
            raise SessionError(400, "Invalid artifact identifier.")
        if not db.db_path().exists():
            raise SessionError(404, "Artifact not found.")
        try:
            with db.connect(read_only=True) as conn:
                row = db.get_workflow_artifact(conn, workflow_id, artifact_id)
                if row is None:
                    raise SessionError(404, "Artifact not found.")
                reference = row["id"] + "." + row["auth_mac"]
                resolved = artifacts.resolve(conn, reference, workflow_id, row["consumer_step"])
                content = bytes(resolved["content"])
                return {
                    "workflow_id": workflow_id,
                    "artifact_id": artifact_id,
                    "producer_step": row["producer_step"],
                    "consumer_step": row["consumer_step"],
                    "provider_id": row["provider_id"],
                    "sha256": row["sha256"],
                    "size_bytes": len(content),
                    "content": content,
                }
        except SessionError:
            raise
        except (OSError, ValueError, FileNotFoundError):
            raise SessionError(404, "Artifact not found or failed integrity verification.") from None

    # -- provider, project, model and diagnostics metadata -------------
    def providers(self):
        rows = []
        selected = preferences.selected_provider()
        for row in ecosystem.agent_status():
            item = dict(row)
            pid = item["id"]
            provider = PROVIDERS.get(pid)
            item["capabilities"] = sorted(provider.capabilities) if provider else []
            item["foreground_supported"] = bool(
                provider and provider.mode != "handoff" and provider.id != "review"
                and "foreground" in provider.capabilities
            )
            state = ecosystem.provider_state(pid)
            item["state"] = state
            item["inference_verified"] = False  # historical task success is not a live inference probe
            rows.append(item)
        return {"version": 1, "providers": rows, "selected": selected}

    def provider_detail(self, provider_id):
        if not isinstance(provider_id, str) or not re.fullmatch(r"[a-z0-9_]{1,32}", provider_id):
            raise SessionError(400, "Invalid provider identifier.")
        rows = self.providers()["providers"]
        row = next((item for item in rows if item["id"] == provider_id), None)
        if row is None:
            raise SessionError(404, "Provider not found.")
        profile = DEFAULT_PROFILES.get(provider_id)
        if profile is not None:
            row = dict(row)
            row["pros"] = list(profile.pros)
            row["cons"] = list(profile.cons)
            row["best_for"] = list(profile.best_for)
        return row

    def projects(self):
        rows = []
        for row in preferences.projects_snapshot():
            item = dict(row)
            item["branch"] = ecosystem._git_branch(item["path"]) if item["exists"] else "unavailable"
            rows.append(item)
        return {"version": 1, "projects": rows}

    def add_project(self, data):
        _expect_fields(data, required=("path",), optional=("name",))
        try:
            result = preferences.add_project(data["path"], data.get("name"))
        except (OSError, ValueError) as exc:
            raise SessionError(400, str(exc)) from None
        return {"version": 1, **result}

    def health(self):
        db_present = db.db_path().exists()
        db_readable = None
        if db_present:
            try:
                with db.connect(read_only=True) as conn:
                    conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
                db_readable = True
            except Exception:
                db_readable = False
        with self._lock:
            active_tasks = sum(1 for run in self._runs.values() if not run["finished"])
            pending = sum(1 for rec in self._approvals.values() if rec["state"] == "pending")
            approved = sum(1 for rec in self._approvals.values() if rec["state"] == "approved")
        status = "ok" if db_readable is not False else "degraded"
        return {
            "version": 1,
            "status": status,
            "service": "ecosystem-local-api",
            "jarvis_hub_version": __version__,
            "loopback_only": True,
            "auth": "bearer",
            "uptime_seconds": round(time.monotonic() - self._started, 1),
            "database": {"present": db_present, "readable": db_readable},
            "run_gate": os.environ.get("JARVIS_HUB_ALLOW_RUN") == "1",
            "active_api_tasks": active_tasks,
            "pending_approvals": pending,
            "approved_approvals": approved,
        }

    def diagnostics(self):
        from jarvis_hub import doctor, metrics
        details = {}
        try:
            checks = doctor.run_checks(service_details=details)
        except Exception:
            checks = []
        try:
            report = metrics.snapshot()
        except Exception:
            report = None
        try:
            from jarvis_hub import supervisor
            sup = supervisor.status()
        except Exception:
            sup = None
        try:
            provider_rows = self.providers()["providers"]
        except Exception:
            provider_rows = None
        return {
            "version": 1,
            "health": self.health(),
            "runtime": {
                "python": sys.version.split()[0],
                "node": providers.node_runtime(),
            },
            "providers": provider_rows,
            "checks": [
                {"label": label, "status": status, "detail": detail}
                for label, status, detail in checks
            ],
            "services": details,
            "supervisor": sup,
            "metrics": report,
        }
