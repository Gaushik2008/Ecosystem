"""Tool execution service: approvals, runs, cancellation, audit and emergency stop."""
from __future__ import annotations

import copy
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

from jarvis_hub.computer_use.audit import AuditLog, computer_use_dir
from jarvis_hub.computer_use.contracts import ToolError
from jarvis_hub.computer_use.engine import ToolEngine
from jarvis_hub.computer_use.permissions import PermissionBroker
from jarvis_hub.dashboard_sessions import SessionError

MAX_RUNS = 128
RUN_TTL = 3600.0


class ToolRun:
    def __init__(self, run_id: str, tool: str, approval_id: str,
                 prepared: Any, broker: PermissionBroker, engine: "ToolEngine"):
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

    def emit(self, kind: str, payload: Dict[str, Any]) -> None:
        with self.condition:
            self.seq += 1
            item = {"seq": self.seq, "kind": kind, "at": time.time(), **payload}
            self.events.append(item)
            if len(self.events) > 500:
                self.events = self.events[-500:]
            self.condition.notify_all()

    def register_cancel(self, callback: Callable[[], None]) -> None:
        self._cancel_callbacks.append(callback)

    def cancel(self) -> bool:
        if self.state in ("succeeded", "failed", "cancelled", "timed_out"):
            return False
        self.cancel_event.set()
        for callback in list(self._cancel_callbacks):
            try:
                callback()
            except Exception:
                pass
        self.state = "cancelling"
        self.emit("state", {"state": "cancelling"})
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
        self.emit("state", {"state": "running"})
        ctx = self.engine.make_context(self)
        try:
            result = self.engine.execute_prepared(self.prepared, ctx)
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
                self.error = {"code": "execution_failed", "message": str(exc)[:500]}
                self.finished_ts = time.time()
                self.emit("state", {"state": self.state, "error": self.error})
        finally:
            self.broker.mark_run(self.approval_id, self.id)

    def wait(self, timeout: float = 0.1) -> None:
        with self.condition:
            self.condition.wait(timeout=timeout)


class ToolService:
    def __init__(self, engine: ToolEngine, *, broker: Optional[PermissionBroker] = None,
                 audit: Optional[AuditLog] = None):
        self.engine = engine
        self.audit = audit or AuditLog()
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

    # -- capabilities ----------------------------------------------------
    def capabilities(self) -> Dict[str, Any]:
        report = self.engine.capability_report()
        report["emergency_stop"] = self.broker.status()
        report["audit"] = {"path": str(self.audit.path), "private": True}
        return report

    # -- approvals -------------------------------------------------------
    def create_approval(self, data: Any) -> Dict[str, Any]:
        if not isinstance(data, dict):
            raise SessionError(400, "Expected a JSON object.")
        if set(data) != {"tool", "arguments"}:
            raise SessionError(400, "Approval requires tool and arguments.")
        tool = data["tool"]
        arguments = data["arguments"]
        if not isinstance(tool, str) or not tool:
            raise SessionError(400, "tool must be a non-empty string.")
        if not isinstance(arguments, dict):
            raise SessionError(400, "arguments must be a JSON object.")
        prepared = self.engine.prepare(tool, arguments)
        return self.broker.create_approval(prepared)

    def list_approvals(self) -> Dict[str, Any]:
        return self.broker.list_approvals()

    def get_approval(self, approval_id: str) -> Dict[str, Any]:
        return self.broker.get_approval(approval_id)

    def approve(self, approval_id: str, data: Any) -> Dict[str, Any]:
        if not isinstance(data, dict) or set(data) != {"scope_digest"}:
            raise SessionError(400, "Approval requires scope_digest.")
        return self.broker.approve(approval_id, data["scope_digest"])

    def deny(self, approval_id: str) -> Dict[str, Any]:
        return self.broker.deny(approval_id)

    # -- execution -------------------------------------------------------
    def execute(self, data: Any) -> Dict[str, Any]:
        if not isinstance(data, dict) or not {"approval_id"} <= set(data) <= {"approval_id"}:
            raise SessionError(400, "Execution requires approval_id.")
        approval_id = data["approval_id"]
        if not isinstance(approval_id, str):
            raise SessionError(400, "Invalid approval identifier.")
        public, prepared = self.broker.consume(approval_id)
        run_id = str(uuid.uuid4())
        run = ToolRun(run_id, public["tool"], approval_id, prepared, self.broker, self.engine)
        self.broker.mark_run(approval_id, run_id)
        with self._lock:
            if self._closed:
                raise SessionError(503, "Tool service is closed.")
            self._runs[run_id] = run
            self._prune_runs_locked()
        self.audit.append("tool.run.started", approval_id=approval_id, run_id=run_id,
                          tool=public["tool"])
        run._thread = threading.Thread(target=run.run, daemon=True)
        run._thread.start()
        return {"run": run.public(), "approval": public}

    def _prune_runs_locked(self) -> None:
        if len(self._runs) < MAX_RUNS:
            return
        for rid in sorted(self._runs, key=lambda k: self._runs[k].created_ts):
            if len(self._runs) < MAX_RUNS:
                break
            if self._runs[rid].state in ("succeeded", "failed", "cancelled", "timed_out"):
                self._runs.pop(rid, None)

    def list_runs(self) -> Dict[str, Any]:
        with self._lock:
            rows = sorted(self._runs.values(), key=lambda r: r.created_ts, reverse=True)
            return {"runs": [r.public() for r in rows[:MAX_RUNS]]}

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
        self.audit.append("tool.emergency_stop.completed", cancelled_runs=len(self._runs))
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


# Engine helper methods are implemented in engine.py; keep import late to avoid cycles.
import re

_UUID_RE = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")


def _make_engine_context(service_placeholder):
    return None


# Patch ToolEngine with helper methods at import time.
from jarvis_hub.computer_use.engine import ToolEngine as _ToolEngine


def _context_for(self, run):
    return None


def _make_context(self, run):
    from jarvis_hub.computer_use.contracts import ToolContext
    return ToolContext(
        run_id=run.id,
        cancel_event=run.cancel_event,
        emit=run.emit,
        register_cancel=run.register_cancel,
        cancelled=lambda: run.cancel_event.is_set(),
    )


def _execute_prepared(self, prepared, ctx):
    return self.execute(prepared, ctx)


def _capability_report(self):
    return self.capabilities()


def _emergency(self):
    self.terminal_manager.stop_all() if hasattr(self, "terminal_manager") else None
    if hasattr(self, "browser_manager"):
        self.browser_manager.emergency_stop()


_ToolEngine.context_for = _context_for
_ToolEngine.make_context = _make_context
_ToolEngine.execute_prepared = _execute_prepared
_ToolEngine.capability_report = _capability_report
_ToolEngine.emergency_stop = _emergency
