"""Authenticated loopback-only Jarvis dashboard and versioned local API.

All privileged operations require the per-process bearer token and an exact
loopback Host. Task launches additionally require a structured one-time
approval bound to the exact launch scope. Execution reuses the existing CLI
orchestration engine and SQLite task ledger.
"""
from __future__ import annotations

import argparse
import os
import hmac
import json
import re
import secrets
import signal
import select
import socket
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from urllib.parse import urlsplit


def _discovery_path() -> Path:
    home = os.environ.get("JARVIS_HUB_HOME")
    base = Path(home) if home else Path.home() / ".local" / "share" / "jarvis-hub"
    return base / "dashboard.json"

from jarvis_hub import checkpoints, dashboard_chat, db, ecosystem, hq_reminders, hq_store, hq_workflows, inference, model_router, screen, voice_coordinator, voice_local, voice_tts, memory, metrics, nebius, preferences
from jarvis_hub.computer_use.engine import ToolEngine
from jarvis_hub.computer_use.autonomy import TaskLoop
from jarvis_hub.computer_use.contracts import ToolError
from jarvis_hub.computer_use.service import ToolService
from jarvis_hub.http_client import build_opener
from jarvis_hub.dashboard_sessions import Sessions, SessionError
from jarvis_hub.local_api import LocalApi, UUID_RE
from jarvis_hub.storage import save_json, writer_lock
from jarvis_hub.providers import PROVIDERS

MAX_BODY = 32 * 1024
MAX_RESPONSE = 2 * 1024 * 1024
MAX_CONNECTIONS = 32
MEMORY_ID = r"[0-9a-f]{16}"
ID = r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}"
TERMINAL_TASKS = set(db.TASK_TERMINAL) | {"succeeded", "failed", "cancelled", "interrupted"}
ASSETS = {"/": ("hq.html", "text/html; charset=utf-8"),  # the Command Centre is the landing page
          "/assistant": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8"),
          "/hud.js": ("hud.js", "text/javascript; charset=utf-8"),
          "/hq": ("hq.html", "text/html; charset=utf-8"),
          "/hq.js": ("hq.js", "text/javascript; charset=utf-8"),
          "/speech.js": ("speech.js", "text/javascript; charset=utf-8"),
          "/hq.css": ("hq.css", "text/css; charset=utf-8"),
          "/manrope.woff2": ("manrope.woff2", "font/woff2"),
          **{f"/{n}.woff2": (f"{n}.woff2", "font/woff2") for n in (
              "chakra-petch-300", "chakra-petch-500", "chakra-petch-700", "jetbrains-mono-300", "jetbrains-mono-500")}}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; "
       "connect-src 'self'; img-src 'self'; font-src 'self'; frame-ancestors 'none'; "
       "base-uri 'none'; form-action 'none'")


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("Duplicate JSON field.")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError("Non-finite JSON value.")


# The command bar is not an approval channel: only inspection commands run there.
_READ_ONLY_ACTIONS = {"help": {""}, "status": {""}, "doctor": {""}, "agents": {"", "list"},
                      "models": {"", "list"}, "tasks": {"", "list", "show"}, "workflows": {"", "list", "show"},
                      "projects": {"", "list"}, "history": {""}, "logs": {""}, "settings": {"", "show"},
                      "services": {"", "status"}, "memory": {"", "list", "search"}, "agency": {"", "list"}}


def _read_only_command(text):
    import shlex
    try:
        parts = shlex.split(text.strip()) if len(text) <= 512 else []
    except ValueError:
        return False
    if not parts or not parts[0].startswith("/"):
        return False
    action = parts[1] if len(parts) > 1 else ""  # exact case, as the handlers compare it
    return action in _READ_ONLY_ACTIONS.get(parts[0][1:], ())


def _expect(data, *keys):
    if not isinstance(data, dict) or set(data) != set(keys):
        raise SessionError(400, "Unexpected or missing JSON fields.")


def _snapshot():
    """Reuse the established metadata APIs, no task payloads or approval hashes."""
    result = {"version": 1, "errors": {}}
    for key in ("tasks", "workflows", "projects", "settings", "agents"):
        try:
            response = ecosystem.run_command("/" + key)
            if not response["ok"]:
                raise ValueError
            result[key] = response["structured"]
        except Exception:
            result[key] = None
            result["errors"][key] = "Metadata unavailable."
    if result["tasks"] is not None:
        keys = ("id", "platform", "state", "created_at", "updated_at", "exit_code",
                "execution_seconds", "queue_seconds", "priority", "recovery_pending")
        result["tasks"] = {
            kind: [{key: row[key] for key in keys if key in row}
                   for row in result["tasks"][kind]]
            for kind in ("foreground", "background")
        }
    if result["workflows"] is not None:
        result["workflows"] = [
            {"id": row["id"], "state": row["state"], "updated_at": row["updated_at"],
             "steps": [{key: step[key] for key in ("step", "status", "platform", "depends_on",
                                                   "task_id") if key in step}
                       for step in row.get("steps", [])]}
            for row in result["workflows"]
        ]
    if result["settings"] is not None:
        result["settings"] = {key: result["settings"][key] for key in ("provider", "model", "project")}
        try:
            configured = ecosystem._openjarvis_config()["default_model"]
            result["settings"]["default_model"] = (
                configured if ecosystem._MODEL_RE.fullmatch(configured) else None)
        except (OSError, ValueError):
            result["settings"]["default_model"] = None
    if result["agents"] is not None:
        for row in result["agents"]["providers"]:
            row["capabilities"] = sorted(PROVIDERS[row["id"]].capabilities)
            row["inference_verified"] = False
            # The existing CLI calls a discovered executable 'ready'. Do not
            # turn that into a dashboard claim of successful inference.
            if row["status"] == "ready":
                row["status"] = "detected (unverified)"
    if result["projects"] is not None:
        for row in result["projects"]:
            row["branch"] = ecosystem._git_branch(row["path"]) if row["exists"] else "unavailable"
    try:
        result["metrics"] = metrics.snapshot()
    except Exception:
        result["metrics"] = None
        result["errors"]["metrics"] = "Metrics unavailable."
    return result


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = MAX_CONNECTIONS

    def __init__(self, port=8765):
        self.closed = threading.Event()
        # Bind first: socketserver calls server_close() when the port is taken, before anything below exists.
        self.sessions = self.api = self.tools = self.workflows = self.computer_task = None
        super().__init__(("127.0.0.1", port), Handler)
        self.token = secrets.token_urlsafe(32)
        self.sessions = Sessions()
        self.api = LocalApi(self.sessions)
        self.tools = ToolService(ToolEngine(), sessions=self.sessions)
        self.computer_task = TaskLoop(self.tools)
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self.desktop = 0  # open event streams from the DO.IT/EMO desktop app
        self.desktop_lock = threading.Lock()
        threading.Thread(target=hq_reminders.loop, args=(self.closed,), daemon=True,
                         name="hq-reminders").start()
        self.workflows = hq_workflows.Runner(self.api, self.closed)
        voice_tts.warm()  # load the local voice in the background so the first reply does not wait for it
        self.authority = f"127.0.0.1:{self.server_port}"
        self.origin = f"http://{self.authority}"

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # No request data, prompt or token in console error logs.
        pass

    def server_close(self):
        self.closed.set()
        voice_tts.shutdown()
        for part, end in ((self.workflows, "stop"), (self.computer_task, "close"), (self.tools, "close"), (self.api, "close"),
                          (self.sessions, "close")):
            if part is not None:
                getattr(part, end)()
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "Ecosystem"
    sys_version = ""

    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def log_message(self, *args):
        pass

    def _security_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", CSP)

    def _send(self, status, data, content_type="application/json; charset=utf-8", headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self._security_headers()
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _send_artifact(self, content, sha256):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self._security_headers()
        self.send_header("ETag", '"' + sha256 + '"')
        self.send_header("X-Content-SHA256", sha256)
        self.send_header("Content-Disposition", 'attachment; filename="artifact-' + sha256[:12] + '.txt"')
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def _json(self, status, value):
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8", errors="replace")
        if len(raw) > MAX_RESPONSE:
            status, raw = 503, b'{"error":"Response exceeds the dashboard limit."}'
        self._send(status, raw)

    def _body(self):
        if (self.headers.get_all("Transfer-Encoding") or
                len(self.headers.get_all("Content-Length", [])) != 1):
            raise SessionError(400, "A single Content-Length is required.")
        if self.headers.get_all("Content-Type", []) != ["application/json"]:
            raise SessionError(415, "Content-Type must be application/json.")
        raw_length = self.headers["Content-Length"]
        if not re.fullmatch(r"[0-9]{1,9}", raw_length):
            raise SessionError(400, "Invalid Content-Length.")
        length = int(raw_length)
        if length > MAX_BODY:
            raise SessionError(413, "Request is too large.")
        try:
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError
            return json.loads(raw, object_pairs_hook=_unique,
                              parse_constant=_reject_constant)
        except (ValueError, RecursionError, socket.timeout):
            raise SessionError(400, "Invalid JSON body.") from None

    def _audio_body(self):
        """Raw WAV upload for local speech recognition (bounded separately from JSON)."""
        if (self.headers.get_all("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) != 1
                or self.headers.get_all("Content-Type", []) != ["audio/wav"]):
            raise SessionError(415, "Send one audio/wav body with a Content-Length.")
        raw_length = self.headers["Content-Length"]
        if not re.fullmatch(r"[0-9]{1,9}", raw_length) or int(raw_length) > voice_local.MAX_WAV_BYTES:
            raise SessionError(413, "Audio clip is too large.")
        raw = self.rfile.read(int(raw_length))
        if len(raw) != int(raw_length):
            raise SessionError(400, "Incomplete audio body.")
        return raw

    def _screen_frame_body(self):
        if (self.headers.get_all("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) != 1
                or self.headers.get_all("Content-Type", []) != ["image/png"]):
            raise SessionError(415, "Send one PNG frame with a Content-Length.")
        length = self.headers["Content-Length"]
        if not re.fullmatch(r"[0-9]{1,9}", length) or not 0 < int(length) <= screen.LIVE_MAX_BYTES:
            raise SessionError(413, "Screen frame is too large.")
        raw = self.rfile.read(int(length))
        if len(raw) != int(length):
            raise SessionError(400, "Incomplete screen frame.")
        return raw

    def _client_gone(self):
        """True when the client closed the connection while its request was still waiting."""
        try:
            readable, _, _ = select.select([self.connection], [], [], 0)
            return bool(readable) and self.connection.recv(1, socket.MSG_PEEK) == b""
        except (OSError, ValueError):
            return True

    def _empty_body(self):
        """Accept an empty body or one empty JSON object for side-effect POSTs."""
        lengths = self.headers.get_all("Content-Length", [])
        transfer = self.headers.get_all("Transfer-Encoding")
        if not lengths and not transfer:
            if self.headers.get_all("Content-Type"):
                raise SessionError(400, "Missing request body.")
            return {}
        data = self._body()
        if data != {}:
            raise SessionError(400, "Expected an empty JSON object.")
        return data

    def _check_host(self):
        if self.headers.get_all("Host", []) != [self.server.authority]:
            raise SessionError(403, "Invalid local host.")
        origins = self.headers.get_all("Origin", [])
        if origins and origins != [self.server.origin]:
            raise SessionError(403, "Cross-origin requests are not allowed.")
        site = self.headers.get_all("Sec-Fetch-Site", [])
        if site and site not in (["same-origin"], ["none"]):
            raise SessionError(403, "Cross-site browser requests are not allowed.")
        for header in ("Forwarded", "X-Forwarded-Host", "X-Forwarded-For", "X-Forwarded-Proto"):
            if self.headers.get_all(header):
                raise SessionError(403, "Proxied requests are not allowed.")

    def _check_auth(self):
        headers = self.headers.get_all("Authorization", [])
        expected = "Bearer " + self.server.token
        if len(headers) != 1 or not hmac.compare_digest(headers[0].encode(), expected.encode()):
            raise SessionError(401, "A valid local session token is required.")

    def _dispatch(self, method, path):
        sessions = self.server.sessions
        api = self.server.api
        if method == "GET":
            if path == "/v1/overview":
                return 200, _snapshot()
            if path == "/v1/health":
                return 200, api.health()
            if path == "/v1/diagnostics":
                return 200, api.diagnostics()
            if path == "/v1/models":
                try:
                    info = dashboard_chat.model_info()
                except Exception:
                    raise SessionError(503, "Local Ollama model discovery unavailable.") from None
                return 200, {**info, "version": 1}
            if path == "/v1/nebius/status":
                return 200, {"version": 1, **nebius.status()}
            if path == "/v1/costs":
                from jarvis_hub import usage
                try:
                    summary = usage.summary()
                except usage.UsageError:
                    raise SessionError(503, "Local usage ledger is unavailable.") from None
                return 200, {"version": 1, **summary, "nebius": nebius.status()}
            if path == "/v1/profile":
                from jarvis_hub import operating_profile
                try:
                    return 200, operating_profile.info()
                except ValueError as exc:
                    raise SessionError(400, str(exc)) from None
            if path == "/v1/local/status":
                from jarvis_hub import local_ai
                return 200, local_ai.status()
            if path == "/v1/agency":
                from jarvis_hub import agency
                return 200, {"version": 1, "agents": agency.public_list()}
            if path == "/v1/providers":
                return 200, api.providers()
            if match := re.fullmatch(r"/v1/providers/([a-z0-9_]{1,32})", path):
                return 200, api.provider_detail(match[1])
            if path == "/v1/projects":
                return 200, api.projects()
            if path == "/v1/projects/graph":
                from jarvis_hub import projects_intel
                return 200, projects_intel.graph()
            if path == "/v1/memory":
                return 200, {"version": 1, **memory.list_page()}
            if match := re.fullmatch(r"/v1/memory/page/([0-9]{1,6})", path):
                return 200, {"version": 1, **memory.list_page(int(match[1]))}
            if match := re.fullmatch(r"/v1/memory/(" + MEMORY_ID + ")", path):
                entry = memory.get_memory(match[1])
                if entry is None:
                    raise SessionError(404, "Memory not found.")
                return 200, {"version": 1, **entry.to_dict()}
            if path == "/v1/memory/search":
                from urllib.parse import parse_qs, urlparse
                params = parse_qs(urlsplit(self.path).query)
                query = params.get("q", [""])[0]
                scope = params.get("scope", [None])[0]
                project = params.get("project", [None])[0]
                try:
                    limit = min(max(int(params.get("limit", ["20"])[0]), 1), 100)
                except ValueError:
                    raise SessionError(400, "Invalid search limit.") from None
                if len(query) > 256:
                    raise SessionError(400, "Search query is too long.")
                if params.get("mode", [""])[0] == "hybrid" and query.strip():
                    from jarvis_hub import memory_semantic
                    found = memory_semantic.search(query, scope=scope, project=project, limit=limit)
                    return 200, {"version": 1, "semantic": found["semantic"], "note": found["note"],
                                 "entries": [{**r["entry"].to_dict(), "score": r["score"], "score_parts": r["parts"]}
                                             for r in found["results"]]}
                return 200, {"version": 1, "entries": [e.to_dict() for e in memory.retrieve_memories(
                    query=query, scope=scope, project=project, limit=limit)]}
            if path == "/v1/memory/extraction":
                return 200, {"version": 1, "enabled": preferences.memory_extraction()}
            if path == "/v1/hq":
                return 200, hq_store.get_state()
            if path == "/v1/hq/timer":
                return 200, hq_store.timer_state()
            if path == "/v1/hq/activity":
                return 200, hq_store.activity()
            if path == "/v1/hq/vitals":
                return 200, hq_store.vitals()
            if path == "/v1/hq/status":
                return 200, self._status()
            if path == "/v1/hq/reminders":
                return 200, hq_reminders.settings()
            if path == "/v1/hq/proactive":
                return 200, {"settings": hq_reminders.settings(),
                             "history": hq_reminders.proactive_history()}
            if path == "/v1/hq/proactive/history":
                return 200, hq_reminders.proactive_history()
            if path == "/v1/hq/weekly":
                return 200, hq_reminders.weekly_summary()
            if path == "/v1/hq/conflicts":
                items = hq_store.get_state()["items"]
                return 200, {"conflicts": hq_reminders.conflicts(items, __import__("datetime").date.today()),
                             "followups": hq_reminders.followups(items, __import__("datetime").date.today())}
            if path == "/v1/personality":
                from jarvis_hub import personality
                return 200, personality.get()
            if path == "/v1/voice/status":
                return 200, {**voice_local.status(), "speech": voice_tts.status()}
            if path == "/v1/inference":
                return 200, inference.status()
            if path == "/v1/screen":
                return 200, screen.status()
            if match := re.fullmatch(r"/v1/screen/partial/([0-9a-f]{32})", path):
                return 200, screen.partial(match[1])
            if path == "/v1/router":
                return 200, model_router.status()
            if path == "/v1/hq/workflows":
                return 200, {"version": 1, "workflows": self.server.workflows.list()}
            if match := re.fullmatch(r"/v1/hq/workflows/(" + ID + ")(/trace)?", path):
                try:
                    return 200, self.server.workflows.trace(match[1]) if match[2] else self.server.workflows.get(match[1])
                except hq_workflows.WorkflowError as exc:
                    raise SessionError(exc.status, str(exc)) from None
            if path == "/v1/hq/briefing":
                return 200, hq_reminders.briefing()
            if path == "/v1/sessions":
                return 200, {"sessions": sessions.list()}
            if match := re.fullmatch(r"/v1/sessions/(" + ID + ")/work", path):
                return 200, {**api.session_work(match[1]), **self.server.tools.session_work(match[1])}
            if path == "/v1/background/status":
                return 200, api.background_status()
            if path == "/v1/approvals":
                return 200, api.list_approvals()
            if match := re.fullmatch(r"/v1/approvals/(" + ID + ")", path):
                return 200, api.get_approval(match[1])
            if match := re.fullmatch(r"/v1/computer-task/(" + ID + ")", path):
                return 200, self.server.computer_task.status(match[1])
            if path == "/v1/tools/capabilities":
                return 200, self.server.tools.capabilities()
            if path == "/v1/tools/approvals":
                return 200, self.server.tools.list_approvals()
            if match := re.fullmatch(r"/v1/tools/approvals/(" + ID + ")", path):
                return 200, self.server.tools.get_approval(match[1])
            if path == "/v1/tools/runs":
                return 200, self.server.tools.list_runs()
            if match := re.fullmatch(r"/v1/tools/runs/(" + ID + ")", path):
                return 200, self.server.tools.get_run(match[1])
            if path == "/v1/tools/audit":
                return 200, self.server.tools.audit_events()
            if path == "/v1/tasks":
                return 200, api.list_tasks()
            if match := re.fullmatch(r"/v1/tasks/(" + ID + ")", path):
                detail = api.task_detail(match[1])
                if detail is None:
                    raise SessionError(404, "Task not found.")
                return 200, detail
            if match := re.fullmatch(r"/v1/tasks/(" + ID + ")/logs", path):
                return 200, api.task_logs(match[1])
            if match := re.fullmatch(r"/v1/tasks/(" + ID + ")/artifacts", path):
                if api.task_detail(match[1]) is None:
                    raise SessionError(404, "Task not found.")
                return 200, {"version": 1, "task_id": match[1],
                             "artifacts": api.task_artifacts_public(match[1])}
            if match := re.fullmatch(r"/v1/tasks/(" + ID + r")/artifacts/content", path):
                if api.task_detail(match[1]) is None:
                    raise SessionError(404, "Task not found.")
                artifact = api.task_artifact(match[1])
                if not artifact:
                    raise SessionError(404, "Artifact not found.")
                self._send_artifact(artifact["content"], artifact["sha256"])
                return None
            if path == "/v1/workflows":
                return 200, api.list_workflows()
            if match := re.fullmatch(r"/v1/workflows/(" + ID + ")", path):
                return 200, api.workflow_detail(match[1])
            if match := re.fullmatch(r"/v1/workflows/(" + ID + ")/logs", path):
                return 200, api.workflow_logs(match[1])
            if match := re.fullmatch(r"/v1/workflows/(" + ID + ")/artifacts", path):
                return 200, api.workflow_artifacts(match[1])
            if match := re.fullmatch(r"/v1/workflows/(" + ID + ")/artifacts/(" + ID + ")", path):
                artifact = api.workflow_artifact(match[1], match[2])
                self._send_artifact(artifact["content"], artifact["sha256"])
                return None
            if match := re.fullmatch(r"/v1/sessions/(" + ID + ")", path):
                return 200, sessions.get(match[1])
        if method == "POST":
            if path == "/v1/approvals":
                return 201, api.create_task_approval(self._body())
            if match := re.fullmatch(r"/v1/approvals/(" + ID + ")/approve", path):
                return 200, api.approve(match[1], self._body())
            if match := re.fullmatch(r"/v1/approvals/(" + ID + ")/deny", path):
                return 200, api.deny(match[1], self._empty_body())
            if match := re.fullmatch(r"/v1/sessions/(" + ID + ")/computer-request", path):
                from jarvis_hub.computer_use.intents import parse_intent
                data = self._body()
                _expect(data, "text")
                tool, arguments = parse_intent(data["text"])
                return 201, self.server.tools.create_approval(
                    {"tool": tool, "arguments": arguments, "session_id": match[1]})
            if path == "/v1/computer-task/start":
                data = self._body()
                if not isinstance(data, dict) or not {"goal"} <= set(data) <= {"goal", "lease", "mode", "workspace", "policy_confirmed"}:
                    raise SessionError(400, "Provide goal and optional live sharing lease.")
                return 201, self.server.computer_task.start(data["goal"], data.get("lease"), mode=data.get("mode", "manual"), workspace=data.get("workspace"), policy_confirmed=data.get("policy_confirmed", False))
            if match := re.fullmatch(r"/v1/computer-task/(" + ID + ")/(step|approve|cancel)", path):
                task_id, operation = match.groups()
                data = self._body()
                allowed = {"frame", "scope_digest"} if operation == "approve" else {"frame"} if operation == "step" else set()
                if not isinstance(data, dict) or set(data) - allowed:
                    raise SessionError(400, "Unexpected task fields.")
                if data.get("frame") is not None and (not isinstance(data["frame"], str) or not re.fullmatch(r"[0-9a-f]{32}", data["frame"])):
                    raise SessionError(400, "Invalid live frame.")
                try:
                    if operation == "step":
                        return 200, self.server.computer_task.step(task_id, data.get("frame"), cancelled=self._client_gone)
                    if operation == "approve":
                        return 200, self.server.computer_task.approve(task_id, data.get("scope_digest"), data.get("frame"))
                    return 200, self.server.computer_task.cancel(task_id)
                except screen.ScreenError as exc:
                    raise SessionError(exc.status, str(exc)) from None
            if path == "/v1/tools/approvals":
                return 201, self.server.tools.create_approval(self._body())
            if match := re.fullmatch(r"/v1/tools/approvals/(" + ID + ")/approve", path):
                return 200, self.server.tools.approve(match[1], self._body())
            if match := re.fullmatch(r"/v1/tools/approvals/(" + ID + ")/deny", path):
                self._empty_body()
                return 200, self.server.tools.deny(match[1])
            if path == "/v1/tools/execute":
                return 202, self.server.tools.execute(self._body())
            if match := re.fullmatch(r"/v1/tools/runs/(" + ID + ")/cancel", path):
                self._empty_body()
                return 200, self.server.tools.cancel_run(match[1])
            if path == "/v1/tools/emergency-stop":
                self._empty_body()
                return 200, self.server.tools.emergency_stop()
            if path == "/v1/tools/emergency-stop/reset":
                self._empty_body()
                return 200, self.server.tools.reset_emergency_stop()
            if path == "/v1/tasks":
                return 202, api.submit_task(self._body())
            if match := re.fullmatch(r"/v1/tasks/(" + ID + ")/cancel", path):
                self._empty_body()
                return 200, api.cancel_task(match[1])
            if match := re.fullmatch(r"/v1/workflows/(" + ID + ")/cancel", path):
                self._empty_body()
                return 200, api.cancel_workflow(match[1])
            if path == "/v1/projects":
                return 201, api.add_project(self._body())
            if path == "/v1/sessions":
                data = self._body()
                if not isinstance(data, dict) or set(data) - {"temporary"}:
                    raise SessionError(400, "Unexpected JSON fields.")
                temporary = data.get("temporary", False)
                if type(temporary) is not bool:
                    raise SessionError(400, "Temporary must be true or false.")
                return 201, sessions.create(temporary=temporary)
            if path == "/v1/memory":
                data = self._body()
                _expect(data, "content", "category", "scope", "project")
                if (not isinstance(data["content"], str) or len(data["content"]) > memory.MAX_CHAT_CONTENT
                        or not isinstance(data["category"], str) or not isinstance(data["scope"], str)):
                    raise SessionError(400, "Provide up to 4096 characters and a valid memory category and scope.")
                if data["scope"] == "project":
                    if (not isinstance(data["project"], str)
                            or data["project"] not in preferences.load()["projects"]):
                        raise SessionError(400, "Choose a registered project.")
                try:
                    entry = memory.save_memory(**data, source="user")
                except ValueError as exc:
                    raise SessionError(400, str(exc)) from None
                return 201, entry.to_dict()
            if match := re.fullmatch(r"/v1/memory/(" + MEMORY_ID + ")/correct", path):
                data = self._body()
                if not isinstance(data, dict) or "content" not in data or set(data) - {"content", "expected_updated_at"}:
                    raise SessionError(400, "Unexpected or missing JSON fields.")
                if not isinstance(data["content"], str) or len(data["content"]) > memory.MAX_CHAT_CONTENT:
                    raise SessionError(400, "Provide up to 4096 characters.")
                expected = data.get("expected_updated_at")
                if expected is not None and (isinstance(expected, bool) or not isinstance(expected, (int, float))):
                    raise SessionError(400, "Invalid expected version.")
                try:
                    entry = memory.correct_memory(match[1], data["content"], expected_updated_at=expected)
                except memory.MemoryConflictError as exc:
                    return 409, {"error": "Memory changed since it was read.", "current": exc.entry.to_dict()}
                except ValueError as exc:
                    raise SessionError(400, str(exc)) from None
                return 200, entry.to_dict()
            if match := re.fullmatch(r"/v1/memory/(" + MEMORY_ID + ")/supersede", path):
                data = self._body()
                _expect(data, "by")
                if not isinstance(data["by"], str) or not re.fullmatch(MEMORY_ID, data["by"]):
                    raise SessionError(400, "Provide the id of the replacing memory.")
                try:
                    return 200, memory.supersede_memory(match[1], data["by"]).to_dict()
                except ValueError as exc:
                    raise SessionError(404 if "not found" in str(exc) else 400, str(exc)) from None
            if path == "/v1/memory/consolidate":
                data = self._body()
                scope = data.get("scope", "global")
                project = data.get("project")
                removed = memory.consolidate(scope=scope, project=project)
                return 200, {"version": 1, "removed": removed}
            if path == "/v1/memory/export":
                data = self._body()
                entries = memory.export_memories(
                    scope=data.get("scope"), project=data.get("project"),
                    category=data.get("category"))
                return 200, {"version": 1, "entries": entries}
            if path == "/v1/memory/conflicts":
                data = self._body()
                _expect(data, "content", "scope", "project")
                conflicts = memory.find_conflicts(
                    data["content"], scope=data["scope"], project=data["project"])
                return 200, {"version": 1, "conflicts": [e.to_dict() for e in conflicts]}
            if path == "/v1/memory/extract":
                data = self._body()
                _expect(data, "text", "scope", "project", "opt_in", "persist")
                if type(data["opt_in"]) is not bool or type(data["persist"]) is not bool:
                    raise SessionError(400, "Extraction consent and persistence must be booleans.")
                result = memory.extract_memories(
                    data["text"], scope=data["scope"], project=data["project"],
                    opt_in=data["opt_in"], persist=data["persist"])
                return 200, {"version": 1, **result}
            if match := re.fullmatch(r"/v1/sessions/(" + ID + ")/turns", path):
                data = self._body()
                allowed = {"text", "mode", "specialist", "use_memory", "allow_cloud"}
                if not isinstance(data, dict) or not {"text", "mode"} <= data.keys() or data.keys() - allowed:
                    raise SessionError(400, "Unexpected or missing JSON fields.")
                if "specialist" in data and not isinstance(data["specialist"], str):
                    raise SessionError(400, "Invalid specialist identifier.")
                return 202, sessions.submit(match[1], data["text"], data["mode"],
                                            data.get("specialist"), data.get("use_memory", False),
                                            data.get("allow_cloud", False))
            if match := re.fullmatch(r"/v1/sessions/(" + ID + ")/stop", path):
                data = self._body()
                _expect(data, "turn_id")
                if not isinstance(data["turn_id"], str):
                    raise SessionError(400, "Invalid turn identifier.")
                return 200, sessions.stop(match[1], data["turn_id"])
            if path == "/v1/hq/state":
                data = self._body()
                _expect(data, "items", "dash", "base_version")
                try:
                    return 200, hq_store.save_state(data["items"], data["dash"], data["base_version"])
                except hq_store.Conflict as exc:
                    return 409, {"error": str(exc), "state": exc.state}
                except ValueError as exc:
                    raise SessionError(400, str(exc)) from None
            if path == "/v1/hq/import":
                data = self._body()
                _expect(data, "items", "dash")
                try:
                    return 200, hq_store.import_browser(data["items"], data["dash"])
                except ValueError as exc:
                    raise SessionError(400, str(exc)) from None
            if path == "/v1/hq/timer":
                data = self._body()
                if not isinstance(data, dict) or not {"action"} <= set(data) <= {"action", "minutes"}:
                    raise SessionError(400, "Unexpected or missing JSON fields.")
                try:
                    return 200, hq_store.timer_action(data["action"], data.get("minutes"))
                except ValueError as exc:
                    raise SessionError(400, str(exc)) from None
            if path == "/v1/hq/reminders":
                try:
                    return 200, hq_reminders.update_settings(self._body())
                except ValueError as exc:
                    raise SessionError(400, str(exc)) from None
            if path == "/v1/hq/proactive":
                try:
                    return 200, {"settings": hq_reminders.update_settings(self._body()),
                                 "history": hq_reminders.proactive_history()}
                except ValueError as exc:
                    raise SessionError(400, str(exc)) from None
            if path == "/v1/hq/proactive/snooze":
                data = self._body()
                if not isinstance(data, dict) or set(data) != {"key", "minutes"}:
                    raise SessionError(400, "Provide a suggestion key and minutes to snooze.")
                try:
                    return 200, hq_reminders.snooze(data["key"], data["minutes"])
                except ValueError as exc:
                    raise SessionError(400, str(exc)) from None
            if path == "/v1/personality":
                from jarvis_hub import personality
                try:
                    return 200, personality.update(self._body())
                except ValueError as exc:
                    raise SessionError(400, str(exc)) from None
            if path == "/v1/voice/settings":
                try:
                    voice_tts.update_settings(self._body())
                except ValueError as exc:
                    raise SessionError(400, str(exc)) from None
                return 200, voice_tts.status()
            if path == "/v1/voice/provider":
                try:
                    return 200, voice_tts.save_provider(self._body())
                except ValueError as exc:
                    raise SessionError(400, str(exc)) from None
            if path in ("/v1/voice/provider/test", "/v1/voice/cache/clear"):
                self._empty_body()
                try:
                    return 200, voice_tts.test_provider() if path.endswith("test") else voice_tts.clear_cache()
                except voice_tts.SpeechError as exc:
                    raise SessionError(exc.status, str(exc)) from None
            if path == "/v1/voice/claim":
                data = self._body()
                _expect(data, "owner", "key")
                try:
                    return 200, voice_tts.claim(data["owner"], data["key"])
                except voice_tts.SpeechError as exc:
                    raise SessionError(exc.status, str(exc)) from None
            if path == "/v1/voice/mic":
                mic = voice_coordinator.coordinator().get_state()
                return 200, {
                    "state": mic.state,
                    "owner": mic.owner,
                    "session": mic.session,
                    "acquired_at": mic.acquired_at,
                    "updated_at": mic.updated_at,
                    "reason": mic.reason,
                    "sequence": mic.sequence,
                }
            if path == "/v1/voice/mic/acquire":
                data = self._body()
                _expect(data, "owner")
                try:
                    mic = voice_coordinator.coordinator().acquire(
                        data["owner"],
                        state=data.get("state", "COMMAND_LISTENING"),
                        session=data.get("session"),
                        reason=data.get("reason"),
                    )
                except ValueError as exc:
                    raise SessionError(400, str(exc)) from None
                return 200, {
                    "state": mic.state,
                    "owner": mic.owner,
                    "session": mic.session,
                    "acquired_at": mic.acquired_at,
                    "updated_at": mic.updated_at,
                    "reason": mic.reason,
                    "sequence": mic.sequence,
                }
            if path == "/v1/voice/mic/release":
                data = self._body()
                _expect(data, "owner")
                mic = voice_coordinator.coordinator().release(data["owner"])
                if mic is None:
                    raise SessionError(409, "Owner does not hold the microphone.")
                return 200, {
                    "state": mic.state,
                    "owner": mic.owner,
                    "session": mic.session,
                    "acquired_at": mic.acquired_at,
                    "updated_at": mic.updated_at,
                    "reason": mic.reason,
                    "sequence": mic.sequence,
                }
            if path == "/v1/voice/mic/transition":
                data = self._body()
                _expect(data, "owner", "state")
                try:
                    mic = voice_coordinator.coordinator().transition(
                        data["owner"],
                        data["state"],
                        session=data.get("session"),
                        reason=data.get("reason"),
                    )
                except ValueError as exc:
                    raise SessionError(400, str(exc)) from None
                return 200, {
                    "state": mic.state,
                    "owner": mic.owner,
                    "session": mic.session,
                    "acquired_at": mic.acquired_at,
                    "updated_at": mic.updated_at,
                    "reason": mic.reason,
                    "sequence": mic.sequence,
                }
            if path in ("/v1/router/route", "/v1/router/settings"):
                data = self._body()
                if not isinstance(data, dict):
                    raise SessionError(400, "Provide a JSON object.")
                if path == "/v1/router/route":
                    if set(data) - {"text", "mode"} or not isinstance(data.get("text"), str) or len(data["text"]) > 32768:
                        raise SessionError(400, "Provide text and an optional mode.")
                    decision = model_router.route(data["text"], data.get("mode"))
                    return 200, {**decision, "identity": model_router.identity(decision)["sentence"]}
                if set(data) - {"cloud", "mode", "providers"}:
                    raise SessionError(400, "Unexpected JSON fields.")
                try:
                    return 200, model_router.save(**data)
                except ValueError as exc:
                    raise SessionError(400, str(exc)) from None
            if path == "/v1/screen/live/start":
                self._empty_body()
                try:
                    return 201, screen.live_start()
                except screen.ScreenError as exc:
                    raise SessionError(exc.status, str(exc)) from None
            if match := re.fullmatch(r"/v1/screen/live/(frame|heartbeat|stop)/([0-9a-f]{32})", path):
                operation, lease = match.groups()
                try:
                    if operation == "frame":
                        return 200, screen.live_frame(lease, self._screen_frame_body(), cancelled=self._client_gone)
                    self._empty_body()
                    return 200, screen.live_heartbeat(lease) if operation == "heartbeat" else screen.live_stop(lease)
                except screen.ScreenError as exc:
                    raise SessionError(exc.status, str(exc)) from None
            if path == "/v1/screen/clear":
                if self._body() != {}:
                    raise SessionError(400, "Send an empty JSON object.")
                screen.forget()
                return 200, {"cleared": True}
            if path in ("/v1/screen/settings", "/v1/screen/capture", "/v1/screen/ask"):
                data = self._body()
                try:
                    if path == "/v1/screen/settings":
                        if not isinstance(data, dict) or set(data) != {"enabled"} or type(data["enabled"]) is not bool:
                            raise SessionError(400, "Provide enabled as true or false.")
                        return 200, screen.set_enabled(data["enabled"])
                    if path == "/v1/screen/capture":
                        if (not isinstance(data, dict) or set(data) - {"select", "prepare", "defer"} or type(data.get("select", False)) is not bool
                                or type(data.get("prepare", False)) is not bool or type(data.get("defer", False)) is not bool):
                            raise SessionError(400, "Provide optional select, prepare and defer flags.")
                        started = time.monotonic()
                        shot = screen.capture(data.get("select", False), cancelled=self._client_gone)
                        out = {"id": shot, "capture_seconds": round(time.monotonic() - started, 2)}
                        if data.get("defer"):
                            out["context"] = screen.prepare_background(shot)
                        elif data.get("prepare"):
                            out["context"] = screen.prepare(shot, cancelled=self._client_gone)
                        return 201, out
                    if (not isinstance(data, dict) or not {"id", "question"} <= set(data) <= {"id", "question", "study", "keep"}
                            or not isinstance(data["id"], str) or type(data.get("study", False)) is not bool or type(data.get("keep", False)) is not bool
                            or not re.fullmatch(r"[0-9a-f]{32}", data["id"])):
                        raise SessionError(400, "Provide a capture id and a question.")
                    return 200, screen.ask(data["id"], data["question"], study=data.get("study", False), keep=data.get("keep", False), cancelled=self._client_gone)
                except screen.ScreenError as exc:
                    raise SessionError(exc.status, str(exc)) from None
            if path == "/v1/inference/lease":
                data = self._body()
                if (not isinstance(data, dict) or set(data) - {"label", "wait"} or not isinstance(data.get("label", ""), str)
                        or type(data.get("wait", 60)) is not int or not 0 <= data.get("wait", 60) <= 120):
                    raise SessionError(400, "Provide an optional label and a wait of 0-120 seconds.")
                lease_id = inference.lease(data.get("label", "")[:80] or "DO.IT", wait=data.get("wait", 60),
                                           closed=self.server.closed)
                if lease_id is None:
                    return 409, {"error": "The model is busy with another request.", "inference": inference.status()}
                return 201, {"id": lease_id, "ttl": 180}
            if match := re.fullmatch(r"/v1/inference/lease/([0-9a-f]{32})/renew", path):
                self._empty_body()
                if not inference.renew(match[1]):
                    raise SessionError(404, "That lease has ended.")
                return 200, {"id": match[1], "ttl": 180}
            if path == "/v1/voice/stop":
                data = self._body()
                if not isinstance(data, dict) or set(data) - {"owner"}:
                    raise SessionError(400, "Unexpected JSON fields.")
                try:
                    return 200, voice_tts.stop(data.get("owner", "all"))
                except voice_tts.SpeechError as exc:
                    raise SessionError(exc.status, str(exc)) from None
            if path == "/v1/voice/speak":
                data = self._body()
                if not isinstance(data, dict) or not {"text", "owner"} <= set(data) <= {"text", "owner", "preview"}:
                    raise SessionError(400, "Unexpected or missing JSON fields.")
                try:
                    audio, mime, used = voice_tts.speak(data["text"], data["owner"], preview=data.get("preview") is True,
                                                        cancelled=self._client_gone)
                except voice_tts.SpeechError as exc:
                    raise SessionError(exc.status, str(exc)) from None
                self._send(200, audio, mime, {"X-Voice": used})
                return None
            if path == "/v1/voice/transcribe":
                try:
                    return 200, voice_local.transcribe(self._audio_body())
                except voice_local.VoiceError as exc:
                    raise SessionError(exc.status, str(exc)) from None
            if path == "/v1/hq/workflows" or path.startswith("/v1/hq/workflows/"):
                runner = self.server.workflows
                try:
                    if path == "/v1/hq/workflows":
                        data = self._body()
                        _expect(data, "goal")
                        return 201, runner.create(data["goal"])
                    if match := re.fullmatch(r"/v1/hq/workflows/(" + ID + ")/(approve|pause|resume|cancel)", path):
                        data = self._body()
                        if match[2] == "approve":
                            _expect(data, "digest")
                            return 200, runner.approve(match[1], data["digest"])
                        _expect(data)
                        return 200, runner.control(match[1], match[2])
                    if match := re.fullmatch(r"/v1/hq/workflows/(" + ID + r")/steps/([a-z][a-z0-9_]{0,31})/(approve|retry)", path):
                        data = self._body()
                        if match[3] == "approve":
                            _expect(data, "digest")
                            return 200, runner.approve_step(match[1], match[2], data["digest"])
                        _expect(data)
                        return 200, runner.retry(match[1], match[2])
                except hq_workflows.WorkflowError as exc:
                    raise SessionError(exc.status, str(exc)) from None
                except SessionError:
                    raise
                raise SessionError(404, "Not found.")
            if path == "/v1/hq/command":
                data = self._body()
                _expect(data, "text")
                if not isinstance(data["text"], str) or not _read_only_command(data["text"]):
                    raise SessionError(400, "The command bar runs read-only commands such as /status, /tasks, "
                                            "/agents or /models. Change settings in the assistant view.")
                return 200, ecosystem.run_command(data["text"], client="dashboard")
            if path == "/v1/memory/extraction":
                data = self._body()
                _expect(data, "enabled")
                try:
                    enabled = preferences.set_memory_extraction(data["enabled"])
                except ValueError as exc:
                    raise SessionError(400, str(exc)) from None
                return 200, {"version": 1, "enabled": enabled}
            if path == "/v1/projects/select":
                data = self._body()
                _expect(data, "name")
                return 200, preferences.use_project(data["name"])
            if path == "/v1/providers/select":
                data = self._body()
                _expect(data, "provider")
                return 200, {"provider": preferences.set_provider(data["provider"])["provider"]}
            if path == "/v1/models/select":
                data = self._body()
                _expect(data, "model")
                model = data["model"]
                if model is not None:
                    if not isinstance(model, str):
                        raise SessionError(400, "Invalid model identifier.")
                    if model not in dashboard_chat.model_info()["models"]:
                        raise SessionError(400, "Model is not reported by local Ollama.")
                return 200, {"model": preferences.set_model(model)["model"]}
        if method == "DELETE":
            if match := re.fullmatch(r"/v1/inference/lease/([0-9a-f]{32})", path):
                return 200, {"released": inference.release(match[1])}
            if match := re.fullmatch(r"/v1/memory/(" + MEMORY_ID + ")", path):
                if not memory.delete_memory(match[1]):
                    raise SessionError(404, "Memory not found.")
                return 200, {"deleted": True}
            if match := re.fullmatch(r"/v1/sessions/(" + ID + ")", path):
                sessions.delete(match[1])
                return 200, {"deleted": True}
        raise SessionError(404, "Unknown dashboard endpoint.")

    # -- Server-sent events --------------------------------------------
    def _last_event_id(self, *, default):
        headers = self.headers.get_all("Last-Event-ID", [])
        if len(headers) > 1:
            raise SessionError(400, "A single Last-Event-ID is required.")
        if not headers:
            return default
        raw = headers[0].strip()
        if not re.fullmatch(r"[0-9]{1,19}", raw):
            raise SessionError(400, "Invalid Last-Event-ID.")
        return int(raw)

    def _sse_headers(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Connection", "close")
        self._security_headers()
        self.end_headers()
        self.close_connection = True

    def _sse_raw(self, text):
        try:
            self.wfile.write(text.encode("utf-8"))
            self.wfile.flush()
            return True
        except (OSError, ValueError, socket.timeout):
            return False

    def _sse_event(self, event, value, event_id=None):
        try:
            raw = json.dumps(value, ensure_ascii=False, allow_nan=False,
                             separators=(",", ":"))
        except (TypeError, ValueError):
            return False
        if len(raw) > MAX_RESPONSE:
            raw = '{"version":1,"error":"Event exceeds the response limit."}'
        lines = []
        if event_id is not None:
            lines.append(f"id: {event_id}\n")
        if event:
            lines.append(f"event: {event}\n")
        lines.append(f"data: {raw}\n\n")
        return self._sse_raw("".join(lines))

    def _status(self):
        """What is verifiably working right now, one part at a time. Nothing here runs a model."""
        health = self.server.api.health()
        try:
            info = dashboard_chat.model_info()
            ready = info["selected"] in info["models"]
            ai = {"state": "ready" if ready else "no_model", "model": info["selected"],
                  "detail": "Ollama is running and the selected model is installed." if ready
                  else "Ollama is running but no installed model is selected. Choose one on the assistant page."}
        except Exception:
            ai = {"state": "unreachable", "model": None,
                  "detail": "The local AI service (Ollama) did not answer. Conversation needs it."}
        try:
            speech = voice_tts.status()
            voice = {"state": "ready" if speech["active"] else "unavailable", "active": speech["active"],
                     "label": speech["label"], "enabled": speech["settings"]["enabled"]}
        except Exception:
            voice = {"state": "unavailable", "active": None, "label": None, "enabled": False}
        try:
            from jarvis_hub import memory
            counts = memory.layer_counts()
            mem = {"layers": counts, "semantic_db": True}
        except Exception:
            mem = {"layers": {}, "semantic_db": False}
        try:
            from jarvis_hub import screen as screen_mod
            scr = screen_mod.status()
            scr_extra = screen_mod.ocr_diagnostics()
        except Exception:
            scr = {"active": False, "capturing": False}
            scr_extra = {"ocr_engines": {}, "ocr_cache": 0}
        try:
            from jarvis_hub import voice_local
            asr = voice_local.status()
        except Exception:
            asr = {"available": False, "engine": None}
        # The microphone itself is owned by the EMO desktop process; the hub can only
        # observe shared local ASR availability and never invents a live mic state.
        mic = {"owner": "emo-desktop", "reported": False, "local_asr": bool(asr.get("available")),
               "asr_engine": asr.get("engine")}
        from jarvis_hub import __version__
        return {"version": 1, "runtime_version": __version__,
                "dashboard": {"state": health["status"], "database": health["database"]},
                "ai": ai, "voice": voice, "desktop": {"connected": self.server.desktop > 0},
                "memory": mem,
                "screen": {"active": bool(scr.get("live")), "capturing": bool(scr.get("live")),
                           "enabled": bool(scr.get("enabled")), "live": bool(scr.get("live")),
                           "stored": bool(scr.get("stored")), **scr_extra},
                "microphone": mic,
                "health": {"state": health["status"],
                           "alerts": health.get("alerts", []) if isinstance(health, dict) else []},
                "latency": {"dashboard_ms": round(health.get("latency_ms", 0.0), 2)
                            if isinstance(health.get("latency_ms"), (int, float)) else None}}


    def _stream_global(self):
        if self.headers.get("X-Jarvis-Client") != "desktop":
            return self._stream_events()
        with self.server.desktop_lock:
            self.server.desktop += 1
        try:
            self._stream_events()
        finally:
            with self.server.desktop_lock:
                self.server.desktop -= 1

    def _stream_events(self):
        cursor = self._last_event_id(default=None)
        self._sse_headers()
        if not self._sse_raw(": connected\n\n"):
            return
        if cursor is None:
            cursor = 0
            if db.db_path().exists():
                try:
                    with db.connect(read_only=True) as conn:
                        cursor = db.latest_event_id(conn)
                except (OSError, ValueError, FileNotFoundError):
                    cursor = 0
        keepalive = time.monotonic()
        while not self.server.closed.is_set():
            events = []
            if db.db_path().exists():
                try:
                    with db.connect(read_only=True) as conn:
                        events = db.events_after(conn, cursor, limit=200)
                except (OSError, ValueError, FileNotFoundError):
                    events = []
            for event in events:
                cursor = max(cursor, event["seq"])
                if not self._sse_event(event["entity_type"],
                                       {"version": 1, "type": event["entity_type"], **event},
                                       event_id=event["seq"]):
                    return
            if time.monotonic() - keepalive >= 10:
                if not self._sse_raw(": keepalive\n\n"):
                    return
                keepalive = time.monotonic()
            self.server.closed.wait(0.1)

    def _stream_task(self, task_id):
        cursor = self._last_event_id(default=0)
        detail = self.server.api.task_detail(task_id)
        if detail is None:
            raise SessionError(404, "Task not found.")
        self._sse_headers()
        if not self._sse_raw(": connected\n\n"):
            return
        keepalive = time.monotonic()
        emitted_legacy = False
        while not self.server.closed.is_set():
            events = []
            if db.db_path().exists():
                try:
                    with db.connect(read_only=True) as conn:
                        events = db.get_entity_events(conn, "task", task_id, after_id=cursor, limit=500)
                except (OSError, ValueError, FileNotFoundError):
                    events = []
            if events:
                for event in events:
                    cursor = max(cursor, event["seq"])
                    if not self._sse_event(
                        "task",
                        {"version": 1, "type": "task", **event, "task_id": task_id},
                        event_id=event["seq"],
                    ):
                        return
            elif cursor == 0 and not emitted_legacy:
                # Legacy JSON-only task ledgers have no runtime_events table.
                for index, event in enumerate(detail.get("events", []), 1):
                    if not self._sse_event(
                        "task",
                        {"version": 1, "type": "task", "task_id": task_id,
                         "category": "state", "state": event.get("state"),
                         "detail": None, "at": event.get("at")},
                        event_id=index,
                    ):
                        return
                emitted_legacy = True
                cursor = 1
            latest = self.server.api.task_detail(task_id)
            if latest is None:
                return
            detail = latest
            if detail["state"] in TERMINAL_TASKS:
                run = self.server.api.run_public(task_id)
                if run is not None and not run["finished"]:
                    deadline = time.monotonic() + 2.0
                    while time.monotonic() < deadline and not self.server.closed.is_set():
                        time.sleep(0.02)
                        run = self.server.api.run_public(task_id)
                        if run is None or run["finished"]:
                            break
                    detail = self.server.api.task_detail(task_id) or detail
                # Drain any final state/verification events committed before
                # the terminal snapshot was observed.
                if db.db_path().exists():
                    try:
                        with db.connect(read_only=True) as conn:
                            tail = db.get_entity_events(conn, "task", task_id,
                                                        after_id=cursor, limit=500)
                    except (OSError, ValueError, FileNotFoundError):
                        tail = []
                    for event in tail:
                        cursor = max(cursor, event["seq"])
                        if not self._sse_event(
                            "task",
                            {"version": 1, "type": "task", **event, "task_id": task_id},
                            event_id=event["seq"],
                        ):
                            return
                self._sse_event(
                    "task_complete",
                    {"version": 1, "type": "task_complete", "task_id": task_id,
                     "task": detail},
                    event_id=cursor,
                )
                return
            if time.monotonic() - keepalive >= 10:
                if not self._sse_raw(": keepalive\n\n"):
                    return
                keepalive = time.monotonic()
            self.server.closed.wait(0.1)

    def _stream_workflow(self, workflow_id):
        row = self.server.api.workflow_detail(workflow_id)
        self._sse_headers()
        if not self._sse_raw(": connected\n\n"):
            return
        last = None
        sequence = 0
        keepalive = time.monotonic()
        while not self.server.closed.is_set():
            try:
                row = self.server.api.workflow_detail(workflow_id)
            except SessionError:
                return
            snapshot = json.dumps(row, sort_keys=True)
            if snapshot != last:
                last = snapshot
                sequence += 1
                if not self._sse_event(
                    "workflow",
                    {"version": 1, "type": "workflow", "workflow_id": workflow_id,
                     "workflow": row},
                    event_id=sequence,
                ):
                    return
            if row["state"] not in checkpoints.ACTIVE:
                self._sse_event(
                    "workflow_complete",
                    {"version": 1, "type": "workflow_complete", "workflow_id": workflow_id,
                     "state": row["state"]},
                    event_id=sequence,
                )
                return
            if time.monotonic() - keepalive >= 10:
                if not self._sse_raw(": keepalive\n\n"):
                    return
                keepalive = time.monotonic()
            self.server.closed.wait(0.25)

    def _stream_tool_run(self, run_id):
        try:
            run = self.server.tools.get_run(run_id)
        except SessionError:
            raise
        self._sse_headers()
        if not self._sse_raw(": connected\n\n"):
            return
        cursor = 0
        keepalive = time.monotonic()
        while not self.server.closed.is_set():
            try:
                events = self.server.tools.run_events(run_id, cursor)
            except SessionError:
                return
            for event in events:
                cursor = max(cursor, event["seq"])
                if not self._sse_event("tool", {"version": 1, "type": "tool", **event,
                                                "run_id": run_id}, event_id=event["seq"]):
                    return
            try:
                run = self.server.tools.get_run(run_id)
            except SessionError:
                return
            if run["state"] in ("succeeded", "failed", "cancelled", "timed_out", "denied"):
                if not self._sse_event("tool_complete", {"version": 1, "run": run},
                                       event_id=run.get("seq")):
                    return
                return
            if time.monotonic() - keepalive >= 10:
                if not self._sse_raw(": keepalive\n\n"):
                    return
                keepalive = time.monotonic()
            self.server.closed.wait(0.1)

    def _route(self, method):
        try:
            self._check_host()
            parsed = urlsplit(self.path)
            if parsed.scheme or parsed.netloc or parsed.fragment:
                raise SessionError(400, "Invalid request path.")
            # Only the read-only memory search route accepts query parameters.
            # Every other route requires the exact path with no query string.
            if parsed.query and not (method in ("GET", "HEAD") and parsed.path == "/v1/memory/search"):
                raise SessionError(400, "Invalid request path.")
            expected_path = parsed.path + (("?" + parsed.query) if parsed.query else "")
            if self.path != expected_path:
                raise SessionError(400, "Invalid request path.")
            path = parsed.path
            if method in ("GET", "HEAD") and path in ASSETS:
                name, content_type = ASSETS[path]
                data = files("jarvis_hub").joinpath("dashboard_assets", name).read_bytes()
                self._send(200, data, content_type)
                return
            if method not in ("GET", "HEAD", "POST", "DELETE"):
                raise SessionError(405, "Method not allowed.")
            self._check_auth()
            if method == "GET":
                if path == "/v1/events":
                    self._stream_global()
                    return
                if match := re.fullmatch(r"/v1/tasks/(" + ID + ")/events", path):
                    self._stream_task(match[1])
                    return
                if match := re.fullmatch(r"/v1/tools/runs/(" + ID + ")/events", path):
                    self._stream_tool_run(match[1])
                    return
                if match := re.fullmatch(r"/v1/workflows/(" + ID + ")/events", path):
                    self._stream_workflow(match[1])
                    return
            result = self._dispatch(method, path)
            if result is None:
                return
            code, value = result
            self._json(code, value)
        except SessionError as exc:
            self._json(exc.status, {"error": str(exc)})
        except ToolError as exc:
            self._json(exc.status, {"error": exc.message[:500], "code": exc.code})
        except ValueError:
            self._json(400, {"error": "Invalid request or unavailable configuration."})
        except (OSError, RuntimeError):
            self._json(503, {"error": "Local service unavailable."})
        except Exception:
            self._json(500, {"error": "Unable to process the request."})

    def do_GET(self):
        self._route("GET")

    def do_HEAD(self):
        self._route("HEAD")

    def do_POST(self):
        self._route("POST")

    def do_DELETE(self):
        self._route("DELETE")

    def do_PUT(self):
        self._route("PUT")

    def do_PATCH(self):
        self._route("PATCH")

    def do_OPTIONS(self):
        self._route("OPTIONS")


def register(sub):
    p = sub.add_parser("dashboard", help="start the authenticated local dashboard and API")
    p.add_argument("--port", type=int, default=8765, help="loopback port (default 8765; 0 = auto)")


def _publish_discovery(path, server):
    db._check_private_dir(path.parent, create=True)
    with writer_lock(path.with_name("dashboard.lock"), wait=1):
        db._check_private_file(path)
        save_json(path, {"origin": server.origin, "port": server.server_port, "token": server.token})


def _remove_discovery(path, server):
    db._check_private_dir(path.parent, create=False)
    with writer_lock(path.with_name("dashboard.lock"), wait=1):
        db._check_private_file(path)
        try:
            with path.open("r", encoding="utf-8") as handle:
                entry = json.loads(handle.read(4096))
        except (OSError, ValueError):
            return
        if isinstance(entry, dict) and entry.get("token") == server.token:
            path.unlink(missing_ok=True)


def _running():
    """The launch link of a healthy JARVIS already published for this user, or None."""
    try:
        path = _discovery_path()
        db._check_private_file(path)
        with path.open("r", encoding="utf-8") as handle:
            entry = json.loads(handle.read(4096))
        port, token = entry["port"], entry["token"]
        if type(port) is not int or not 0 < port < 65536 or not re.fullmatch(r"[A-Za-z0-9_-]{20,100}", token):
            return None
        origin = f"http://127.0.0.1:{port}"
        req = urllib.request.Request(origin + "/v1/health", headers={"Authorization": "Bearer " + token})
        with build_opener(origin).open(req, timeout=3) as response:
            body = json.loads(response.read(4096))
        if body.get("service") == "ecosystem-local-api":
            return f"{origin}/#token={token}"
    except Exception:
        pass
    return None


def command(args: argparse.Namespace):
    if not 0 <= args.port <= 65535:
        print("Invalid dashboard port.")
        return 2
    try:
        server = DashboardServer(args.port)
    except OSError:
        link = _running()
        if link:  # reuse the instance that is already serving instead of starting a second one
            print("JARVIS is already running. Open this private URL in your browser:", flush=True)
            print(link, flush=True)
            return 0
        print(f"Port {args.port} is in use by another program. Stop it or choose another port with --port.")
        return 1
    discovery = _discovery_path()
    try:
        _publish_discovery(discovery, server)
    except (OSError, ValueError):
        print("Private dashboard discovery unavailable; use the printed launch URL.", flush=True)
    with server:
        print("Jarvis dashboard and local API — open this private URL in your browser:", flush=True)
        print(f"{server.origin}/#token={server.token}", flush=True)
        print("Keep the URL private. Ctrl+C stops the service and clears its sessions.", flush=True)
        def _terminate(*_):
            raise KeyboardInterrupt  # SIGTERM stops like Ctrl+C, so discovery is removed
        previous = signal.signal(signal.SIGTERM, _terminate) if hasattr(signal, "SIGTERM") else None
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if previous is not None:
                signal.signal(signal.SIGTERM, previous)
    try:
        _remove_discovery(discovery, server)
    except (OSError, ValueError):
        pass
    return 0



