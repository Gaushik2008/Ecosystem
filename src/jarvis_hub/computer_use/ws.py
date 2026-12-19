"""Minimal stdlib WebSocket client for local Chrome DevTools connections."""
from __future__ import annotations

import base64
import hashlib
import os
import socket
import struct
import time
from urllib.parse import urlsplit

from jarvis_hub.computer_use.contracts import ToolError


class WebSocketClosed(Exception):
    pass


class WebSocketClient:
    """RFC 6455 client supporting text frames, fragmentation, ping and close."""

    def __init__(self, url: str, *, timeout: float = 10.0):
        parsed = urlsplit(url)
        if parsed.scheme != "ws" or parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ToolError("unsupported_capability", "Only local ws:// DevTools endpoints are supported.",
                            status=409)
        self.host = parsed.hostname or "127.0.0.1"
        self.port = parsed.port or 80
        self.path = parsed.path + ("?" + parsed.query if parsed.query else "")
        self.timeout = timeout
        self.sock = socket.create_connection((self.host, self.port), timeout=timeout)
        self.sock.settimeout(timeout)
        self._buffer = bytearray()
        self._closed = False
        self._handshake()

    def _handshake(self) -> None:
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            f"GET {self.path} HTTP/1.1\r\n"
            f"Host: {self.host}:{self.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(request.encode("ascii"))
        data = bytearray()
        while b"\r\n\r\n" not in data:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ToolError("browser_error", "DevTools closed the WebSocket handshake.")
            data.extend(chunk)
            if len(data) > 65536:
                raise ToolError("browser_error", "DevTools handshake was too large.")
        head, rest = bytes(data).split(b"\r\n\r\n", 1)
        lines = head.decode("iso-8859-1").split("\r\n")
        if not lines or " 101 " not in lines[0] + " ":
            raise ToolError("browser_error", "DevTools refused the WebSocket handshake.")
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        expected = base64.b64encode(hashlib.sha1(
            (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()).decode("ascii")
        if headers.get("sec-websocket-accept") != expected:
            raise ToolError("browser_error", "DevTools WebSocket handshake was invalid.")
        self._buffer.extend(rest)

    def _recv_exact(self, count: int, deadline: float) -> bytes:
        while len(self._buffer) < count:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("WebSocket read timed out.")
            self.sock.settimeout(min(remaining, 0.5))
            try:
                chunk = self.sock.recv(max(4096, count - len(self._buffer)))
            except socket.timeout:
                continue
            if not chunk:
                raise WebSocketClosed("WebSocket closed by peer.")
            self._buffer.extend(chunk)
        out = bytes(self._buffer[:count])
        del self._buffer[:count]
        return out

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        mask = os.urandom(4)
        length = len(payload)
        header = bytearray([0x80 | opcode])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def send_text(self, text: str) -> None:
        if self._closed:
            raise WebSocketClosed("WebSocket is closed.")
        self._send_frame(1, text.encode("utf-8"))

    def recv_text(self, deadline: float, cancel_event=None) -> str:
        fragments: list[bytes] = []
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise ToolError("cancelled", "Operation cancelled.")
            try:
                first = self._recv_exact(2, min(deadline, time.monotonic() + 0.25))
            except TimeoutError:
                if time.monotonic() >= deadline:
                    raise
                # Allow cancellation checks while idle.
                self._wait_socket(deadline, cancel_event)
                continue
            fin = bool(first[0] & 0x80)
            opcode = first[0] & 0x0F
            masked = bool(first[1] & 0x80)
            length = first[1] & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2, deadline))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8, deadline))[0]
            if length > 16 * 1024 * 1024:
                raise ToolError("browser_error", "DevTools frame is too large.")
            mask = self._recv_exact(4, deadline) if masked else b""
            payload = self._recv_exact(length, deadline)
            if masked:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 9:  # ping
                self._send_frame(10, payload)
                continue
            if opcode == 10:  # pong
                continue
            if opcode == 8:  # close
                self._closed = True
                raise WebSocketClosed("DevTools closed the WebSocket.")
            if opcode in (1, 2, 0):
                fragments.append(payload)
                if fin:
                    try:
                        return b"".join(fragments).decode("utf-8")
                    except UnicodeDecodeError:
                        raise ToolError("browser_error", "Invalid UTF-8 from DevTools.") from None

    def _wait_socket(self, deadline: float, cancel_event=None) -> None:
        import select
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        try:
            ready, _, _ = select.select([self.sock], [], [], min(remaining, 0.1))
        except (OSError, ValueError):
            return
        if ready:
            return

    def close(self) -> None:
        if self._closed:
            return
        try:
            self.sock.settimeout(0.5)
            self._send_frame(8, struct.pack("!H", 1000))
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass
        self._closed = True
