"""Modular computer-use engine for Ecosystem.

Every tool call goes through the same contract: capability discovery,
strict input validation, a central permission broker with operation-scoped,
one-time approvals, execution with cancellation, structured results and a
private hash-chained audit log.  Screen, page, file and command output is
always treated as untrusted data.
"""
from __future__ import annotations

from jarvis_hub.computer_use.contracts import ToolError, ToolCancelled, PreparedOperation
from jarvis_hub.computer_use.audit import AuditLog
from jarvis_hub.computer_use.permissions import PermissionBroker
from jarvis_hub.computer_use.engine import ToolEngine
from jarvis_hub.computer_use.service import ToolService

__all__ = [
    "AuditLog", "PermissionBroker", "PreparedOperation", "ToolCancelled",
    "ToolEngine", "ToolError", "ToolService",
]
