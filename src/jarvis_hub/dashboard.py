"""Authenticated loopback-only Jarvis dashboard and versioned companion API.

No arbitrary command, filesystem, launch or approval endpoint is exposed.
Existing CLI/MCP remains responsible for consequential execution.
"""
from __future__ import annotations

import argparse
import hmac
import json
import re
import secrets
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from urllib.parse import urlsplit

from jarvis_hub import dashboard_chat, ecosystem, metrics, preferences
from jarvis_hub.dashboard_sessions import Sessions, SessionError
from jarvis_hub.providers import PROVIDERS

MAX_BODY = 32 * 1024
MAX_RESPONSE = 2 * 1024 * 1024
MAX_CONNECTIONS = 8
ID = r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}"
ASSETS = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8")}


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("Duplicate JSON field.")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError("Non-finite JSON value.")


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
        self.token = secrets.token_urlsafe(32)
        self.sessions = Sessions()
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        super().__init__(("127.0.0.1", port), Handler)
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
        self.sessions.close()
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

    def _send(self, status, data, content_type="application/json; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "connect-src 'self'; img-src 'self'; frame-ancestors 'none'; "
                         "base-uri 'none'; form-action 'none'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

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

    def _check_host(self):
        if self.headers.get_all("Host", []) != [self.server.authority]:
            raise SessionError(403, "Invalid local host.")
        origins = self.headers.get_all("Origin", [])
        if origins and origins != [self.server.origin]:
            raise SessionError(403, "Cross-origin requests are not allowed.")

    def _check_auth(self):
        headers = self.headers.get_all("Authorization", [])
        expected = "Bearer " + self.server.token
        if len(headers) != 1 or not hmac.compare_digest(headers[0].encode(), expected.encode()):
            raise SessionError(401, "A valid local session token is required.")

    def _dispatch(self, method, path):
        sessions = self.server.sessions
        if method == "GET":
            if path == "/v1/overview":
                return 200, _snapshot()
            if path == "/v1/models":
                try:
                    return 200, dashboard_chat.model_info()
                except Exception:
                    raise SessionError(503, "Local Ollama model discovery unavailable.") from None
            if path == "/v1/sessions":
                return 200, {"sessions": sessions.list()}
            if match := re.fullmatch(r"/v1/tasks/(" + ID + ")", path):
                response = ecosystem.run_command("/tasks show " + match[1])
                if not response["ok"]:
                    raise SessionError(404, "Task details unavailable.")
                detail = response["structured"]
                keys = ("id", "platform", "state", "created_at", "updated_at", "exit_code",
                        "execution_seconds", "queue_seconds", "priority", "recovery_pending")
                public = {key: detail[key] for key in keys if key in detail}
                public["events"] = [{key: event[key] for key in ("state", "at") if key in event}
                                    for event in detail.get("events", [])]
                return 200, public
            if match := re.fullmatch(r"/v1/sessions/(" + ID + ")", path):
                return 200, sessions.get(match[1])
        if method == "POST":
            if path == "/v1/sessions":
                _expect(self._body())
                return 201, sessions.create()
            if match := re.fullmatch(r"/v1/sessions/(" + ID + ")/turns", path):
                data = self._body()
                _expect(data, "text", "mode")
                return 202, sessions.submit(match[1], data["text"], data["mode"])
            if match := re.fullmatch(r"/v1/sessions/(" + ID + ")/stop", path):
                data = self._body()
                _expect(data, "turn_id")
                return 200, sessions.stop(match[1], data["turn_id"])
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
            if match := re.fullmatch(r"/v1/sessions/(" + ID + ")", path):
                sessions.delete(match[1])
                return 200, {"deleted": True}
        raise SessionError(404, "Unknown dashboard endpoint.")

    def _route(self, method):
        try:
            self._check_host()
            parsed = urlsplit(self.path)
            if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment or self.path != parsed.path:
                raise SessionError(400, "Invalid request path.")
            path = parsed.path
            if method in ("GET", "HEAD") and path in ASSETS:
                name, content_type = ASSETS[path]
                data = files("jarvis_hub").joinpath("dashboard_assets", name).read_bytes()
                self._send(200, data, content_type)
                return
            self._check_auth()
            code, value = self._dispatch(method, path)
            self._json(code, value)
        except SessionError as exc:
            self._json(exc.status, {"error": str(exc)})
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


def register(sub):
    p = sub.add_parser("dashboard", help="start the authenticated local graphical dashboard")
    p.add_argument("--port", type=int, default=8765, help="loopback port (default 8765; 0 = auto)")


def command(args: argparse.Namespace):
    if not 0 <= args.port <= 65535:
        print("Invalid dashboard port.")
        return 2
    try:
        server = DashboardServer(args.port)
    except OSError:
        print("Cannot bind the dashboard port. Choose another port.")
        return 1
    with server:
        print("Jarvis dashboard — open this private URL in your browser:", flush=True)
        print(f"{server.origin}/#token={server.token}", flush=True)
        print("Keep the URL private. Ctrl+C stops the dashboard and clears its sessions.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0
