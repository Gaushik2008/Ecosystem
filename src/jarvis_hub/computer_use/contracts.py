"""Shared contracts, errors and JSON-schema subset validation for tools."""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

MAX_ARGS_BYTES = 512 * 1024
MAX_STRING = 262_144


class ToolError(Exception):
    """Structured tool failure.  ``code`` is stable and machine readable."""

    def __init__(self, code: str, message: str, *, status: int = 400,
                 details: Optional[dict] = None, result: Optional[dict] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details or {}
        self.result = result or {}

    def to_dict(self) -> dict:
        out = {"code": self.code, "message": self.message}
        if self.details:
            out["details"] = self.details
        return out


class ToolCancelled(Exception):
    """Raised by a handler when cancellation interrupted the operation."""

    def __init__(self, result: Optional[dict] = None):
        super().__init__("Operation cancelled.")
        self.result = result or {}


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def truncate_text(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit], True


def build_prepared(tool: str, arguments: Dict[str, Any], scope: Dict[str, Any],
                   summary: str, capability: str, risk: str, mutating: bool,
                   metadata: Optional[Dict[str, Any]] = None) -> "PreparedOperation":
    digest = hashlib.sha256(canonical_json({
        "version": 1, "kind": "computer_use", "tool": tool,
        "arguments": arguments, "scope": scope,
    }).encode("utf-8")).hexdigest()
    return PreparedOperation(tool=tool, arguments=arguments, scope=scope, digest=digest,
                             summary=summary, capability=capability, risk=risk,
                             mutating=mutating, metadata=metadata or {})


@dataclass
class PreparedOperation:
    """Validated, canonicalized operation bound to one approval."""

    tool: str
    arguments: Dict[str, Any]
    scope: Dict[str, Any]
    digest: str
    summary: str
    capability: str
    risk: str
    mutating: bool
    metadata: Dict[str, Any] = field(default_factory=dict)

    def public_scope(self) -> Dict[str, Any]:
        return json.loads(json.dumps(self.scope, ensure_ascii=False))


@dataclass
class ToolContext:
    run_id: str
    cancel_event: Any
    emit: Callable[[str, dict], None]
    register_cancel: Callable[[Callable[[], None]], None]
    cancelled: Callable[[], bool]


@dataclass
class ToolDefinition:
    name: str
    group: str
    description: str
    input_schema: Dict[str, Any]
    capability: str
    risk: str
    mutating: bool
    prepare: Callable[[Dict[str, Any]], PreparedOperation]
    execute: Callable[[PreparedOperation, ToolContext], Dict[str, Any]]

    def public(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "group": self.group,
            "description": self.description,
            "capability": self.capability,
            "risk": self.risk,
            "mutating": self.mutating,
            "requires_approval": True,
            "input_schema": self.input_schema,
        }


def _type_ok(value: Any, expected: str) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return type(value) is bool
    if expected == "integer":
        return type(value) is int
    if expected == "number":
        return (type(value) in (int, float)) and math.isfinite(value)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    if expected == "null":
        return value is None
    return False


def validate_schema(schema: Dict[str, Any], value: Any, path: str = "$") -> None:
    """Validate the small, strict JSON Schema subset used by tool contracts."""
    if not isinstance(schema, dict):
        raise ToolError("invalid_arguments", f"{path}: invalid schema.")
    expected = schema.get("type")
    if expected:
        types = expected if isinstance(expected, list) else [expected]
        if not any(_type_ok(value, t) for t in types):
            raise ToolError("invalid_arguments", f"{path}: expected {' or '.join(types)}.")
    if "enum" in schema and value not in schema["enum"]:
        raise ToolError("invalid_arguments", f"{path}: value is not allowed.")
    if isinstance(value, str):
        if len(value) > schema.get("maxLength", MAX_STRING):
            raise ToolError("invalid_arguments", f"{path}: string is too long.")
        if len(value) < schema.get("minLength", 0):
            raise ToolError("invalid_arguments", f"{path}: string is too short.")
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value):
            raise ToolError("invalid_arguments", f"{path}: string format is not allowed.")
        if schema.get("no_control"):
            if any((not c.isprintable()) and c not in "\n\t" for c in value):
                raise ToolError("invalid_arguments", f"{path}: control characters are not allowed.")
    if type(value) in (int, float):
        if "minimum" in schema and value < schema["minimum"]:
            raise ToolError("invalid_arguments", f"{path}: value is below the minimum.")
        if "maximum" in schema and value > schema["maximum"]:
            raise ToolError("invalid_arguments", f"{path}: value is above the maximum.")
    if isinstance(value, list):
        if len(value) > schema.get("maxItems", 1000):
            raise ToolError("invalid_arguments", f"{path}: too many items.")
        if len(value) < schema.get("minItems", 0):
            raise ToolError("invalid_arguments", f"{path}: too few items.")
        item_schema = schema.get("items")
        if item_schema:
            for index, item in enumerate(value):
                validate_schema(item_schema, item, f"{path}[{index}]")
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        for key in required:
            if key not in value:
                raise ToolError("invalid_arguments", f"{path}.{key}: field is required.")
        if schema.get("additionalProperties") is False:
            extra = [key for key in value if key not in properties]
            if extra:
                raise ToolError("invalid_arguments",
                                f"{path}.{extra[0]}: unknown field.")
        for key, item in value.items():
            if key in properties:
                validate_schema(properties[key], item, f"{path}.{key}")
            elif schema.get("additionalProperties") is True:
                continue
    try:
        encoded = json.dumps(value, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        raise ToolError("invalid_arguments", f"{path}: value is not JSON serialisable.") from None
    if len(encoded) > MAX_ARGS_BYTES:
        raise ToolError("invalid_arguments", "Tool arguments are too large.")


AUDIT_SAFE_ARG_KEYS = {
    "path", "source", "destination", "directory", "cwd", "url", "origin",
    "tab_id", "selector", "app_id", "window_id", "role", "name", "process_id",
    "argv0", "keys", "direction", "headless", "overwrite", "recursive",
}


def audit_safe_metadata(scope: Dict[str, Any]) -> Dict[str, Any]:
    """Extract only small, non-content fields from a public scope for audit."""
    out: Dict[str, Any] = {}
    for key in AUDIT_SAFE_ARG_KEYS:
        value = scope.get(key)
        if isinstance(value, (str, int, float, bool)) and len(str(value)) <= 300:
            out[key] = value
    if isinstance(scope.get("argv"), list):
        argv = scope["argv"]
        out["argv_count"] = len(argv)
        out["argv0"] = argv[0] if argv else ""
    return out
