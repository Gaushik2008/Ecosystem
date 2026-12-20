"""Central permission broker: operation-scoped approvals, emergency stop.

Approvals are bound to the exact canonicalized tool call (including resolved
paths, origins and previews) by ``scope_digest``.  A pending approval must be
explicitly approved by the authenticated local client, is valid for a short
TTL, and is consumed exactly once.  The broker always checks the emergency
stop latch before preparing, approving or consuming an operation.
"""
from __future__ import annotations

import copy
import hashlib
import hmac
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from jarvis_hub.computer_use.audit import AuditLog, computer_use_dir
from jarvis_hub.computer_use.contracts import PreparedOperation, canonical_json, sha256_text, ToolError
from jarvis_hub.storage import ensure_private_dir

APPROVAL_TTL = 600.0
MAX_APPROVALS = 256
DIGEST_RE = __import__("re").compile(r"[0-9a-f]{64}")
UUID_RE = __import__("re").compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
TERMINAL_STATES = {"denied", "consumed", "expired"}


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")


def _scope_digest(tool: str, arguments: Dict[str, Any], scope: Dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json({
        "version": 1, "kind": "computer_use", "tool": tool,
        "arguments": arguments, "scope": scope,
    }).encode("utf-8")).hexdigest()


class PermissionBroker:
    def __init__(self, *, engine=None, audit: Optional[AuditLog] = None,
                 approval_ttl: float = APPROVAL_TTL):
        self.engine = engine
        self.audit = audit or AuditLog()
        self._approval_ttl = float(approval_ttl)
        self._lock = threading.RLock()
        self._approvals: Dict[str, Dict[str, Any]] = {}
        self._closed = False
        self._stop_marker = computer_use_dir() / "emergency-stop"
        self._stop_callbacks: List = []

    # -- emergency stop --------------------------------------------------
    def _stop_active(self) -> bool:
        return os.path.lexists(self._stop_marker)

    @property
    def emergency_active(self) -> bool:
        return self._stop_active()

    def register_stop_callback(self, callback) -> None:
        with self._lock:
            if callback not in self._stop_callbacks:
                self._stop_callbacks.append(callback)

    def emergency_stop(self, actor: str = "local-api") -> Dict[str, Any]:
        with self._lock:
            ensure_private_dir(self._stop_marker.parent)
            try:
                try:
                    fd = os.open(self._stop_marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                except FileExistsError:
                    pass  # Existing marker remains latched; never follow links.
                else:
                    try:
                        os.write(fd, _iso(time.time()).encode("ascii"))
                        os.fsync(fd)
                    finally:
                        os.close(fd)
            except OSError as exc:
                raise ToolError("emergency_stop_failed", f"Cannot latch emergency stop: {exc}",
                                status=503) from None
            for rec in self._approvals.values():
                if rec["state"] in ("pending", "approved"):
                    rec["state"] = "expired"
                    rec["expires_at"] = _iso(time.time())
            callbacks = list(self._stop_callbacks)
            try:
                self.audit.append("emergency_stop.engaged", actor=actor)
            except (OSError, ValueError):
                pass  # Safety stop must remain possible even when audit is unavailable.
        # Cancel active work and stop managed processes without holding locks.
        for callback in callbacks:
            try:
                callback()
            except Exception:
                pass
        return self.status()

    def reset_emergency_stop(self, actor: str = "local-api") -> Dict[str, Any]:
        with self._lock:
            self.audit.append("emergency_stop.reset_requested", actor=actor)
            try:
                self._stop_marker.unlink(missing_ok=True)
            except OSError as exc:
                raise ToolError("emergency_stop_failed", f"Cannot reset emergency stop: {exc}",
                                status=503) from None
        return self.status()

    def status(self) -> Dict[str, Any]:
        return {"active": self.emergency_active, "since": self._stop_since()}

    def _stop_since(self) -> Optional[str]:
        try:
            info = self._stop_marker.lstat()
            if not __import__("stat").S_ISREG(info.st_mode) or info.st_nlink != 1:
                return None
            with self._stop_marker.open("r", encoding="ascii") as handle:
                return handle.read(40).strip()
        except (OSError, UnicodeError):
            return None

    def _require_not_stopped(self) -> None:
        if self._stop_active():
            raise ToolError("emergency_stop", "Emergency stop is active. Reset it before using tools.",
                            status=423)

    # -- approvals -------------------------------------------------------
    def _expire_locked(self, now: float) -> None:
        for rec in self._approvals.values():
            if rec["state"] in ("pending", "approved") and rec["expires_ts"] <= now:
                rec["state"] = "expired"

    def _prune_locked(self, now: float) -> None:
        self._expire_locked(now)
        if len(self._approvals) < MAX_APPROVALS:
            return
        for aid in sorted(list(self._approvals), key=lambda k: self._approvals[k]["created_ts"]):
            if self._approvals[aid]["state"] in TERMINAL_STATES:
                self._approvals.pop(aid, None)
            if len(self._approvals) < MAX_APPROVALS:
                break
        if len(self._approvals) >= MAX_APPROVALS:
            raise ToolError("capacity", "Approval capacity reached; deny or wait for pending approvals.", status=429)

    def _public(self, rec: Dict[str, Any]) -> Dict[str, Any]:
        out = {
            "id": rec["id"],
            "kind": "tool",
            "tool": rec["tool"],
            "state": rec["state"],
            "capability": rec["capability"],
            "risk": rec["risk"],
            "mutating": rec["mutating"],
            "summary": rec["summary"],
            "scope": copy.deepcopy(rec["scope"]),
            "scope_digest": rec["scope_digest"],
            "created_at": _iso(rec["created_ts"]),
            "expires_at": _iso(rec["expires_ts"]),
            "decided_at": _iso(rec["decided_ts"]) if rec.get("decided_ts") else None,
            "consumed_at": _iso(rec["consumed_ts"]) if rec.get("consumed_ts") else None,
            "run_id": rec.get("run_id"),
        }
        return out

    def create_approval(self, prepared: PreparedOperation, *, actor: str = "local-api") -> Dict[str, Any]:
        self._require_not_stopped()
        digest = _scope_digest(prepared.tool, prepared.arguments, prepared.scope)
        if digest != prepared.digest:
            raise ToolError("scope_mismatch", "Prepared operation digest did not match.", status=409)
        now = time.time()
        approval_id = str(uuid.uuid4())
        rec = {
            "id": approval_id,
            "tool": prepared.tool,
            "state": "pending",
            "capability": prepared.capability,
            "risk": prepared.risk,
            "mutating": bool(prepared.mutating),
            "summary": prepared.summary,
            "scope": prepared.public_scope(),
            "scope_digest": digest,
            "created_ts": now,
            "expires_ts": now + self._approval_ttl,
            "decided_ts": None,
            "consumed_ts": None,
            "run_id": None,
            "prepared": prepared,
            "actor": actor,
        }
        with self._lock:
            if self._closed:
                raise ToolError("unavailable", "Tool service is closed.", status=503)
            self._require_not_stopped()
            self._prune_locked(now)
            self.audit.append("tool.approval.created", actor=actor, approval_id=approval_id,
                              tool=prepared.tool, capability=prepared.capability,
                              risk=prepared.risk, scope_digest=digest)
            self._approvals[approval_id] = rec
            public = self._public(rec)
        return public

    def list_approvals(self) -> Dict[str, Any]:
        with self._lock:
            self._expire_locked(time.time())
            rows = sorted(self._approvals.values(), key=lambda r: r["created_ts"], reverse=True)
            return {"approvals": [self._public(r) for r in rows[:MAX_APPROVALS]],
                    "emergency_stop": self.status()}

    def get_approval(self, approval_id: str) -> Dict[str, Any]:
        if not isinstance(approval_id, str) or not UUID_RE.fullmatch(approval_id):
            raise ToolError("invalid_request", "Invalid approval identifier.", status=400)
        with self._lock:
            self._expire_locked(time.time())
            rec = self._approvals.get(approval_id)
            if rec is None:
                raise ToolError("not_found", "Approval not found.", status=404)
            return self._public(rec)

    def _approval_locked(self, approval_id: str) -> Dict[str, Any]:
        if not isinstance(approval_id, str) or not UUID_RE.fullmatch(approval_id):
            raise ToolError("invalid_request", "Invalid approval identifier.", status=400)
        self._expire_locked(time.time())
        rec = self._approvals.get(approval_id)
        if rec is None:
            raise ToolError("not_found", "Approval not found.", status=404)
        return rec

    def approve(self, approval_id: str, scope_digest: Any, *, actor: str = "local-api") -> Dict[str, Any]:
        if not isinstance(scope_digest, str) or not DIGEST_RE.fullmatch(scope_digest):
            raise ToolError("invalid_request", "A valid scope_digest is required.", status=400)
        with self._lock:
            self._require_not_stopped()
            rec = self._approval_locked(approval_id)
            if rec["state"] != "pending":
                self.audit.append("tool.approval.rejected", actor=actor, approval_id=approval_id,
                                  tool=rec["tool"], reason=f"state:{rec['state']}")
                raise ToolError("approval_not_pending",
                                f"Approval is {rec['state']}, not pending.", status=409)
            if not hmac.compare_digest(rec["scope_digest"].encode("ascii"), scope_digest.encode("ascii")):
                self.audit.append("tool.approval.rejected", actor=actor, approval_id=approval_id,
                                  tool=rec["tool"], reason="scope_digest_mismatch")
                raise ToolError("scope_digest_mismatch",
                                "Approval scope digest does not match this operation.", status=409)
            self.audit.append("tool.approval.approved", actor=actor, approval_id=approval_id,
                              tool=rec["tool"], scope_digest=rec["scope_digest"])
            rec["state"] = "approved"
            rec["decided_ts"] = time.time()
            rec["actor"] = actor
            return self._public(rec)

    def deny(self, approval_id: str, *, actor: str = "local-api") -> Dict[str, Any]:
        with self._lock:
            rec = self._approval_locked(approval_id)
            if rec["state"] not in ("pending", "approved"):
                raise ToolError("approval_not_pending",
                                f"Approval is {rec['state']}, not pending or approved.", status=409)
            rec["state"] = "denied"
            rec["decided_ts"] = time.time()
            self.audit.append("tool.approval.denied", actor=actor, approval_id=approval_id,
                              tool=rec["tool"])
            return self._public(rec)

    def consume(self, approval_id: str, *, actor: str = "local-api") -> tuple[Dict[str, Any], PreparedOperation]:
        with self._lock:
            self._require_not_stopped()
            rec = self._approval_locked(approval_id)
            if rec["state"] == "consumed":
                self.audit.append("tool.approval.replay_blocked", actor=actor,
                                  approval_id=approval_id, tool=rec["tool"])
                raise ToolError("approval_consumed",
                                "Approval was already used. Create a new operation approval.", status=409)
            if rec["state"] != "approved":
                self.audit.append("tool.approval.rejected", actor=actor, approval_id=approval_id,
                                  tool=rec["tool"], reason=f"state:{rec['state']}")
                raise ToolError("approval_not_approved",
                                f"Approval is {rec['state']}; it must be approved first.", status=409)
            self.audit.append("tool.approval.consumed", actor=actor, approval_id=approval_id,
                              tool=rec["tool"], scope_digest=rec["scope_digest"])
            rec["state"] = "consumed"
            rec["consumed_ts"] = time.time()
            return self._public(rec), rec["prepared"]

    def mark_run(self, approval_id: str, run_id: str) -> None:
        with self._lock:
            rec = self._approvals.get(approval_id)
            if rec is not None:
                rec["run_id"] = run_id

    def close(self) -> None:
        with self._lock:
            self._closed = True
            for rec in self._approvals.values():
                if rec["state"] in ("pending", "approved"):
                    rec["state"] = "expired"
                    rec["expires_at"] = _iso(time.time())
