"""Small native-client contract for DO.IT and other trusted local interfaces.

The caller owns microphone, speech synthesis, user interaction and token
storage. This client does not launch models or subprocesses by itself.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
import uuid
from urllib.parse import urlencode

from jarvis_hub.http_client import build_opener

MAX_RESPONSE = 2 * 1024 * 1024


class CompanionError(RuntimeError):
    pass


class CompanionClient:
    """Connect to a running dashboard; obtain the private token from its owner."""

    def __init__(self, port: int, token: str):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("Invalid dashboard port.")
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise ValueError("Invalid local dashboard token.")
        self.origin = f"http://127.0.0.1:{port}"
        self._token = token
        self._opener = build_opener(self.origin)

    @staticmethod
    def _id(value: str) -> str:
        if not isinstance(value, str) or str(uuid.UUID(value)) != value:
            raise ValueError("Invalid session or turn identifier.")
        return value

    def _call(self, path, method="GET", payload=None):
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode()
        request = urllib.request.Request(self.origin + "/v1" + path,
                                         data=data, headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=10) as response:
                raw = response.read(MAX_RESPONSE + 1)
                if len(raw) > MAX_RESPONSE:
                    raise CompanionError("Dashboard response exceeds the limit.")
                value = json.loads(raw)
                if not isinstance(value, dict):
                    raise CompanionError("Invalid dashboard response.")
                return value
        except urllib.error.HTTPError as exc:
            raise CompanionError(f"Dashboard rejected the request (HTTP {exc.code}).") from None
        except (OSError, ValueError):
            raise CompanionError("Dashboard connection or response failed.") from None

    def _raw(self, path, *, last_event_id=None):
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        if last_event_id is not None:
            headers["Last-Event-ID"] = str(last_event_id)
        request = urllib.request.Request(self.origin + "/v1" + path, headers=headers)
        try:
            with self._opener.open(request, timeout=10) as response:
                raw = response.read(MAX_RESPONSE + 1)
                if len(raw) > MAX_RESPONSE:
                    raise CompanionError("Dashboard response exceeds the limit.")
                return raw
        except urllib.error.HTTPError as exc:
            raise CompanionError(f"Dashboard rejected the request (HTTP {exc.code}).") from None
        except (OSError, ValueError):
            raise CompanionError("Dashboard connection or response failed.") from None

    def stream_task(self, task_id: str, *, last_event_id=None, timeout=30):
        """Yield parsed server-sent events for one task until completion."""
        import time as _time
        path = "/tasks/" + self._id(task_id) + "/events"
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "text/event-stream"}
        if last_event_id is not None:
            headers["Last-Event-ID"] = str(int(last_event_id))
        request = urllib.request.Request(self.origin + "/v1" + path, headers=headers)
        deadline = _time.monotonic() + timeout
        event = None
        event_id = None
        data = []
        try:
            response = self._opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            raise CompanionError(f"Dashboard rejected the request (HTTP {exc.code}).") from None
        except OSError:
            raise CompanionError("Dashboard connection failed.") from None
        with response:
            while True:
                if _time.monotonic() >= deadline:
                    raise CompanionError("Task event stream timed out.")
                line = response.readline(64 * 1024 + 1)
                if not line:
                    return
                if len(line) > 64 * 1024:
                    raise CompanionError("Task event exceeds the limit.")
                text = line.decode("utf-8", "replace").rstrip("\r\n")
                if not text:
                    if data:
                        try:
                            value = json.loads("\n".join(data))
                        except ValueError:
                            raise CompanionError("Invalid task event.") from None
                        yield {"event": event or "message", "id": event_id, "data": value}
                        if event == "task_complete":
                            return
                    event = event_id = None
                    data = []
                    continue
                if text.startswith(":"):
                    continue
                field, _, value = text.partition(":")
                if value.startswith(" "):
                    value = value[1:]
                if field == "event":
                    event = value
                elif field == "id":
                    event_id = value
                elif field == "data":
                    data.append(value)

    def create_session(self):
        return self._call("/sessions", "POST", {})

    def list_sessions(self):
        return self._call("/sessions")

    def get_session(self, session_id: str):
        return self._call("/sessions/" + self._id(session_id))

    def submit(self, session_id: str, text: str, *, mode: str = "plan", use_memory: bool = False,
               allow_cloud: bool = False):
        """Voice/typed input defaults to planning, never external execution."""
        if type(use_memory) is not bool or (use_memory and mode != "chat"):
            raise ValueError("Memory recall requires explicit local chat.")
        if type(allow_cloud) is not bool or allow_cloud != (mode in ("nebius", "nebius_plan", "nebius_stream")):
            raise ValueError("Nebius requires explicit per-request cloud consent.")
        payload = {"text": text, "mode": mode}
        if allow_cloud:
            payload["allow_cloud"] = True
        if use_memory:
            payload["use_memory"] = True
        return self._call("/sessions/" + self._id(session_id) + "/turns", "POST", payload)

    def nebius_status(self):
        return self._call("/nebius/status")

    @staticmethod
    def _memory_id(value: str) -> str:
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{16}", value):
            raise ValueError("Invalid memory identifier.")
        return value

    def list_memory(self, page: int = 0):
        if type(page) is not int or not 0 <= page <= 999999:
            raise ValueError("Invalid memory page.")
        return self._call(f"/memory/page/{page}")

    def save_memory(self, content: str, *, category: str = "fact", project: str | None = None):
        return self._call("/memory", "POST", {"content": content, "category": category,
                          "scope": "project" if project is not None else "global", "project": project})

    def correct_memory(self, memory_id: str, content: str):
        return self._call("/memory/" + self._memory_id(memory_id) + "/correct", "POST", {"content": content})

    def delete_memory(self, memory_id: str):
        return self._call("/memory/" + self._memory_id(memory_id), "DELETE")

    def stop(self, session_id: str, turn_id: str):
        return self._call("/sessions/" + self._id(session_id) + "/stop", "POST",
                          {"turn_id": self._id(turn_id)})

    def overview(self):
        return self._call("/overview")

    def health(self):
        return self._call("/health")

    def diagnostics(self):
        return self._call("/diagnostics")

    def providers(self):
        return self._call("/providers")

    def provider(self, provider_id: str):
        return self._call("/providers/" + provider_id)

    def projects(self):
        return self._call("/projects")

    def register_project(self, path: str, name: str | None = None):
        payload = {"path": path}
        if name is not None:
            payload["name"] = name
        return self._call("/projects", "POST", payload)

    def select_project(self, name: str):
        return self._call("/projects/select", "POST", {"name": name})

    def select_provider(self, provider: str | None):
        return self._call("/providers/select", "POST", {"provider": provider})

    def models(self):
        return self._call("/models")

    def select_model(self, model: str | None):
        return self._call("/models/select", "POST", {"model": model})

    def session_work(self, session_id: str):
        return self._call("/sessions/" + self._id(session_id) + "/work")

    def request_computer(self, session_id: str, text: str):
        return self._call("/sessions/" + self._id(session_id) + "/computer-request",
                          "POST", {"text": text})

    def tool_capabilities(self):
        return self._call("/tools/capabilities")

    def create_tool_approval(self, tool: str, arguments: dict, session_id: str | None = None):
        payload = {"tool": tool, "arguments": arguments}
        if session_id is not None:
            payload["session_id"] = self._id(session_id)
        return self._call("/tools/approvals", "POST", payload)

    def list_tool_approvals(self):
        return self._call("/tools/approvals")

    def get_tool_approval(self, approval_id: str):
        return self._call("/tools/approvals/" + self._id(approval_id))

    def approve_tool(self, approval_id: str, scope_digest: str):
        return self._call("/tools/approvals/" + self._id(approval_id) + "/approve",
                          "POST", {"scope_digest": scope_digest})

    def deny_tool(self, approval_id: str):
        return self._call("/tools/approvals/" + self._id(approval_id) + "/deny", "POST", {})

    def execute_tool(self, approval_id: str, session_id: str | None = None):
        payload = {"approval_id": self._id(approval_id)}
        if session_id is not None:
            payload["session_id"] = self._id(session_id)
        return self._call("/tools/execute", "POST", payload)

    def list_tool_runs(self):
        return self._call("/tools/runs")

    def get_tool_run(self, run_id: str):
        return self._call("/tools/runs/" + self._id(run_id))

    def cancel_tool_run(self, run_id: str):
        return self._call("/tools/runs/" + self._id(run_id) + "/cancel", "POST", {})

    def tool_audit(self):
        return self._call("/tools/audit")

    def emergency_stop(self):
        return self._call("/tools/emergency-stop", "POST", {})

    def reset_emergency_stop(self):
        return self._call("/tools/emergency-stop/reset", "POST", {})

    def create_task_approval(self, platform: str, task: str, **options):
        payload = {"platform": platform, "task": task, **options}
        return self._call("/approvals", "POST", payload)

    def list_approvals(self):
        return self._call("/approvals")

    def get_approval(self, approval_id: str):
        return self._call("/approvals/" + self._id(approval_id))

    def approve(self, approval_id: str, scope_digest: str):
        return self._call("/approvals/" + self._id(approval_id) + "/approve", "POST",
                          {"scope_digest": scope_digest})

    def deny(self, approval_id: str):
        return self._call("/approvals/" + self._id(approval_id) + "/deny", "POST", {})

    def submit_task(self, approval_id: str, session_id: str | None = None):
        payload = {"approval_id": self._id(approval_id)}
        if session_id is not None:
            payload["session_id"] = self._id(session_id)
        return self._call("/tasks", "POST", payload)

    def list_tasks(self):
        return self._call("/tasks")

    def get_task(self, task_id: str):
        return self._call("/tasks/" + self._id(task_id))

    def task_logs(self, task_id: str):
        return self._call("/tasks/" + self._id(task_id) + "/logs")

    def cancel_task(self, task_id: str):
        return self._call("/tasks/" + self._id(task_id) + "/cancel", "POST", {})

    def task_artifacts(self, task_id: str):
        return self._call("/tasks/" + self._id(task_id) + "/artifacts")

    def task_artifact_content(self, task_id: str):
        return self._raw("/tasks/" + self._id(task_id) + "/artifacts/content")

    def workflows(self):
        return self._call("/workflows")

    def get_workflow(self, workflow_id: str):
        return self._call("/workflows/" + self._id(workflow_id))

    def workflow_logs(self, workflow_id: str):
        return self._call("/workflows/" + self._id(workflow_id) + "/logs")

    def cancel_workflow(self, workflow_id: str):
        return self._call("/workflows/" + self._id(workflow_id) + "/cancel", "POST", {})

    def workflow_artifacts(self, workflow_id: str):
        return self._call("/workflows/" + self._id(workflow_id) + "/artifacts")

    def workflow_artifact_content(self, workflow_id: str, artifact_id: str):
        return self._raw("/workflows/" + self._id(workflow_id) + "/artifacts/" + self._id(artifact_id))

    def dashboard_link(self, session_id: str):
        """Return a private link for opening in the user's own browser only.

        The token stays in the URL fragment, not an HTTP query or request path.
        Never put this link in logs, notifications or shared reports.
        """
        return self.origin + "/#" + urlencode({"token": self._token, "session": self._id(session_id)})
