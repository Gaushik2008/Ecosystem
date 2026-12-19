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

    def create_session(self):
        return self._call("/sessions", "POST", {})

    def list_sessions(self):
        return self._call("/sessions")

    def get_session(self, session_id: str):
        return self._call("/sessions/" + self._id(session_id))

    def submit(self, session_id: str, text: str, *, mode: str = "plan"):
        """Voice/typed input defaults to planning, never external execution."""
        return self._call("/sessions/" + self._id(session_id) + "/turns", "POST",
                          {"text": text, "mode": mode})

    def stop(self, session_id: str, turn_id: str):
        return self._call("/sessions/" + self._id(session_id) + "/stop", "POST",
                          {"turn_id": self._id(turn_id)})

    def overview(self):
        return self._call("/overview")

    def dashboard_link(self, session_id: str):
        """Return a private link for opening in the user's own browser only.

        The token stays in the URL fragment, not an HTTP query or request path.
        Never put this link in logs, notifications or shared reports.
        """
        return self.origin + "/#" + urlencode({"token": self._token, "session": self._id(session_id)})
