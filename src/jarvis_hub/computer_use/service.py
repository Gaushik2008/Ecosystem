"""Tool execution service: approvals, runs, cancellation, audit and emergency stop."""
from __future__ import annotations

import copy
import json
import re
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

from jarvis_hub.computer_use.audit import AuditLog, computer_use_dir
from jarvis_hub.computer_use.contracts import ToolError, ToolContext, build_prepared
from jarvis_hub.computer_use.engine import ToolEngine
from jarvis_hub.computer_use.permissions import PermissionBroker
from jarvis_hub.dashboard_sessions import SessionError

MAX_RUNS = 128
RUN_TTL = 3600.0
MAX_ACTIVE_RUNS = 8
TERMINAL_RUNS = {"succeeded", "failed", "cancelled", "timed_out", "denied"}
_UUID_RE = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")


class ToolRun:
    def __init__(self, run_id: str, tool: str, approval_id: str,
                 prepared: Any, broker: PermissionBroker, engine: "ToolEngine", on_finish=None):
        self.id = run_id
        self.tool = tool
        self.approval_id = approval_id
        self.prepared = prepared
        self.broker = broker
        self.engine = engine
        self.state = "running"
        self.created_ts = time.time()
        self.started_ts = self.created_ts
        self.finished_ts: Optional[float] = None
        self.result: Optional[Dict[str, Any]] = None
        self.error: Optional[Dict[str, Any]] = None
        self.events: List[Dict[str, Any]] = []
        self.seq = 0
        self.cancel_event = threading.Event()
        self.condition = threading.Condition()
        self._cancel_callbacks: List[Callable[[], None]] = []
        self._thread: Optional[threading.Thread] = None
        self._on_finish = on_finish

    def emit(self, kind: str, payload: Dict[str, Any]) -> None:
        with self.condition:
            self.seq += 1
            item = {"seq": self.seq, "kind": kind, "at": time.time(), **payload}
            self.events.append(item)
            if len(self.events) > 500:
                self.events = self.events[-500:]
            self.condition.notify_all()

    def register_cancel(self, callback: Callable[[], None]) -> None:
        with self.condition:
            self._cancel_callbacks.append(callback)
            cancelled = self.cancel_event.is_set()
        if cancelled:
            callback()

    def cancel(self) -> bool:
        with self.condition:
            if self.state in TERMINAL_RUNS or self.cancel_event.is_set():
                return False
            self.cancel_event.set()
            callbacks = list(self._cancel_callbacks)
            self.state = "cancelling"
            self.emit("state", {"state": "cancelling"})
        for callback in callbacks:
            try:
                callback()
            except Exception:
                pass
        return True

    def public(self) -> Dict[str, Any]:
        with self.condition:
            out = {
                "id": self.id, "tool": self.tool, "state": self.state,
                "approval_id": self.approval_id, "created_at": self.created_ts,
                "started_at": self.started_ts, "finished_at": self.finished_ts,
                "duration_ms": int(((self.finished_ts or time.time()) - self.started_ts) * 1000),
                "result": self.result, "error": self.error,
                "event_count": len(self.events),
            }
            return out

    def run(self) -> None:
        self.emit("state", {"state": self.state})
        ctx = ToolContext(run_id=self.id, cancel_event=self.cancel_event, emit=self.emit,
                          register_cancel=self.register_cancel, cancelled=self.cancel_event.is_set)
        try:
            if ctx.cancelled() or self.broker.emergency_active:
                result = {"ok": False, "state": "cancelled",
                          "error": {"code": "cancelled", "message": "Operation stopped before execution."}}
            else:
                result = self.engine.execute(self.prepared, ctx)
            with self.condition:
                self.result = result
                if result.get("ok"):
                    self.state = "succeeded"
                else:
                    self.state = result.get("state", "failed")
                    self.error = result.get("error")
                self.finished_ts = time.time()
                self.emit("state", {"state": self.state, "result": self.result, "error": self.error})
        except Exception as exc:  # noqa: BLE001
            with self.condition:
                self.state = "failed"
                self.error = {"code": "execution_failed", "message": "Tool execution failed."}
                self.finished_ts = time.time()
                self.emit("state", {"state": self.state, "error": self.error})
        finally:
            try:
                self.broker.mark_run(self.approval_id, self.id)
            finally:
                if self._on_finish:
                    self._on_finish(self.id)

    def wait(self, timeout: float = 0.1) -> None:
        with self.condition:
            self.condition.wait(timeout=timeout)


class ToolService:
    def __init__(self, engine: ToolEngine, *, broker: Optional[PermissionBroker] = None,
                 audit: Optional[AuditLog] = None, sessions=None):
        self.engine = engine
        self.sessions = sessions
        self.audit = audit or engine.audit
        self.broker = broker or PermissionBroker(engine=engine, audit=self.audit)
        self.engine.broker = self.broker
        self._lock = threading.RLock()
        self._runs: Dict[str, ToolRun] = {}
        self._closed = False
        self.broker.register_stop_callback(self._emergency_cancel_all)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            for run in list(self._runs.values()):
                run.cancel()
            self.broker.close()
        self.engine.emergency_stop()

    # -- capabilities ----------------------------------------------------
    def capabilities(self) -> Dict[str, Any]:
        report = self.engine.capabilities()
        report["emergency_stop"] = self.broker.status()
        report["audit"] = {"path": str(self.audit.path), "private": True}
        return report

    # -- approvals -------------------------------------------------------
    def create_approval(self, data: Any) -> Dict[str, Any]:
        if not isinstance(data, dict):
            raise SessionError(400, "Expected a JSON object.")
        if not {"tool", "arguments"} <= data.keys() <= {"tool", "arguments", "session_id"}:
            raise SessionError(400, "Approval requires tool and arguments.")
        tool = data["tool"]
        arguments = data["arguments"]
        if not isinstance(tool, str) or not tool:
            raise SessionError(400, "tool must be a non-empty string.")
        if not isinstance(arguments, dict):
            raise SessionError(400, "arguments must be a JSON object.")
        session_id = data.get("session_id")
        if "session_id" in data:
            if not isinstance(session_id, str) or not _UUID_RE.fullmatch(session_id):
                raise SessionError(400, "Invalid session identifier.")
            if self.sessions is None or not self.sessions.has(session_id):
                raise SessionError(404, "Session not found.")
            if self.sessions.is_temporary(session_id):
                raise SessionError(400, "Temporary conversations cannot create persistent tool records.")
        prepared = self.engine.prepare(tool, arguments)
        with self._lock:
            if self._closed:
                raise SessionError(503, "Tool service is closed.")
            if session_id is not None:
                existing = [r for r in self.broker.list_approvals()["approvals"]
                            if r["scope"].get("session_id") == session_id]
                if len(existing) >= 12:
                    raise SessionError(409, "Conversation operation limit reached. Start a new conversation.")
                self.sessions.note_task_request(session_id, prepared.summary)
                prepared = build_prepared(prepared.tool, prepared.arguments,
                                          {**prepared.scope, "session_id": session_id},
                                          prepared.summary, prepared.capability, prepared.risk,
                                          prepared.mutating, prepared.metadata)
            return self.broker.create_approval(prepared)

    def session_work(self, session_id):
        row = self.sessions.get(session_id)
        approvals = [r for r in self.broker.list_approvals()["approvals"]
                     if r["scope"].get("session_id") == session_id]
        with self._lock:
            runs = [self._runs[rid].public() for rid in row.get("tool_run_ids", [])[-12:]
                    if rid in self._runs]
        for run in runs:
            if run.get("result") is not None:
                run["output"] = json.dumps(run.pop("result"), ensure_ascii=False, indent=2)[:8000]
        return {"tool_approvals": list(reversed(approvals[:12])), "tool_runs": runs}

    def list_approvals(self) -> Dict[str, Any]:
        report = self.broker.list_approvals()
        rows = report["approvals"]
        visible = []
        size = 0
        for row in rows:
            size += len(json.dumps(row).encode("utf-8"))
            if size > 1_500_000:
                break
            visible.append(row)
        return {**report, "approvals": visible, "total": len(rows)}

    def get_approval(self, approval_id: str) -> Dict[str, Any]:
        return self.broker.get_approval(approval_id)

    def approve(self, approval_id: str, data: Any) -> Dict[str, Any]:
        if not isinstance(data, dict) or set(data) != {"scope_digest"}:
            raise SessionError(400, "Approval requires scope_digest.")
        row = self.broker.get_approval(approval_id)
        sid = row["scope"].get("session_id")
        if sid and (self.sessions is None or not self.sessions.has(sid)):
            raise SessionError(409, "Approval conversation no longer exists.")
        return self.broker.approve(approval_id, data["scope_digest"])

    def deny(self, approval_id: str) -> Dict[str, Any]:
        return self.broker.deny(approval_id)

    # -- execution -------------------------------------------------------
    def execute(self, data: Any) -> Dict[str, Any]:
        if not isinstance(data, dict) or not {"approval_id"} <= set(data) <= {"approval_id", "session_id"}:
            raise SessionError(400, "Execution requires approval_id.")
        approval_id = data["approval_id"]
        if not isinstance(approval_id, str):
            raise SessionError(400, "Invalid approval identifier.")
        with self._lock:
            if self._closed:
                raise SessionError(503, "Tool service is closed.")
            if sum(run.state not in TERMINAL_RUNS for run in self._runs.values()) >= MAX_ACTIVE_RUNS:
                raise SessionError(429, "Too many active tool runs.")
            self._prune_runs_locked()
            if len(self._runs) >= MAX_RUNS:
                raise SessionError(429, "Tool run capacity reached.")
            approval = self.broker.get_approval(approval_id)
            sid = approval["scope"].get("session_id")
            if data.get("session_id") != sid:
                raise SessionError(409, "Operation approval is bound to a different conversation.")
            if sid and (self.sessions is None or not self.sessions.has(sid)):
                raise SessionError(404, "Session not found.")
            public, prepared = self.broker.consume(approval_id)
            run_id = str(uuid.uuid4())
            self.audit.append("tool.run.started", approval_id=approval_id, run_id=run_id,
                              tool=public["tool"])
            if sid:
                self.sessions.attach_tool_run(sid, run_id)
            callback = (lambda rid: self.sessions.mark_task(rid, False)) if sid else None
            run = ToolRun(run_id, public["tool"], approval_id, prepared, self.broker, self.engine, callback)
            self._runs[run_id] = run
            self.broker.mark_run(approval_id, run_id)
            run._thread = threading.Thread(target=run.run, daemon=True)
            try:
                run._thread.start()
            except RuntimeError:
                run.state = "failed"
                run.finished_ts = time.time()
                run.error = {"code": "start_failed", "message": "Tool worker could not start."}
                if callback:
                    callback(run_id)
                raise SessionError(503, "Tool worker could not start.") from None
            return {"run": run.public(), "approval": self.broker.get_approval(approval_id)}

    def _prune_runs_locked(self) -> None:
        if len(self._runs) < MAX_RUNS:
            return
        for rid in sorted(self._runs, key=lambda k: self._runs[k].created_ts):
            if len(self._runs) < MAX_RUNS:
                break
            if self._runs[rid].state in TERMINAL_RUNS:
                self._runs.pop(rid, None)

    def list_runs(self) -> Dict[str, Any]:
        with self._lock:
            rows = sorted(self._runs.values(), key=lambda r: r.created_ts, reverse=True)
            # Keep list payload bounded; full retained results are retrieved by ID.
            return {"runs": [{k: v for k, v in r.public().items() if k != "result"}
                             for r in rows[:MAX_RUNS]]}

    def get_run(self, run_id: str) -> Dict[str, Any]:
        if not isinstance(run_id, str) or not _UUID_RE.fullmatch(run_id):
            raise SessionError(400, "Invalid run identifier.")
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                raise SessionError(404, "Run not found.")
            return run.public()

    def cancel_run(self, run_id: str) -> Dict[str, Any]:
        if not isinstance(run_id, str) or not _UUID_RE.fullmatch(run_id):
            raise SessionError(400, "Invalid run identifier.")
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                raise SessionError(404, "Run not found.")
        cancelled = run.cancel()
        self.audit.append("tool.run.cancel_requested", run_id=run_id, tool=run.tool,
                          cancelled=cancelled)
        return {"run": run.public(), "cancellation_requested": cancelled}

    def run_events(self, run_id: str, after: int = 0) -> List[Dict[str, Any]]:
        if not isinstance(run_id, str) or not _UUID_RE.fullmatch(run_id):
            raise SessionError(400, "Invalid run identifier.")
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                raise SessionError(404, "Run not found.")
        with run.condition:
            return [dict(e) for e in run.events if e["seq"] > after]

    def wait_run(self, run_id: str, timeout: float = 0.05) -> Dict[str, Any]:
        public = self.get_run(run_id)
        if public["state"] in ("running", "cancelling", "starting"):
            run = self._runs.get(run_id)
            if run is not None:
                run.wait(timeout)
                public = run.public()
        return public

    # -- emergency stop --------------------------------------------------
    def emergency_stop(self) -> Dict[str, Any]:
        result = self.broker.emergency_stop()
        self._emergency_cancel_all()
        self.engine.emergency_stop()
        try:
            self.audit.append("tool.emergency_stop.completed", cancelled_runs=len(self._runs))
        except (OSError, ValueError):
            result["audit_recorded"] = False
        return result

    def reset_emergency_stop(self) -> Dict[str, Any]:
        return self.broker.reset_emergency_stop()

    def _emergency_cancel_all(self) -> None:
        with self._lock:
            runs = list(self._runs.values())
        for run in runs:
            try:
                run.cancel()
            except Exception:
                pass

    # -- audit -----------------------------------------------------------
    def audit_events(self, limit: int = 100) -> Dict[str, Any]:
        return {"events": self.audit.events(limit=limit),
                "verification": self.audit.verify()}

    def audit_verify(self) -> Dict[str, Any]:
        return self.audit.verify()

