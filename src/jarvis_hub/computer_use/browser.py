"""Chrome browser tools over the supported local Chrome DevTools Protocol.

A dedicated, managed Chrome profile is used; the user's personal browser
profile, cookies and credentials are never opened or extracted.  Only
HTTP(S) origins bound into the approved operation are reachable, robots.txt
and HTTP 401/403/429 responses are respected, and no CAPTCHA/authentication
bypass is attempted.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlsplit, urlunsplit

from jarvis_hub.computer_use.contracts import (
    PreparedOperation, ToolContext, ToolDefinition, ToolError, build_prepared, sha256_text,
    truncate_text,
)
from jarvis_hub.computer_use.ws import WebSocketClient, WebSocketClosed
from jarvis_hub.computer_use.paths import (
    check_write_allowed, ensure_directory, resolve_path,
)

MAX_TEXT = 20_000
TAB_RE = re.compile(r"[A-Za-z0-9_-]{4,128}")
SELECTOR_RE = re.compile(r"[^\x00-\x1f]{1,512}", re.DOTALL)
CHROME_CANDIDATES = (
    "google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
)
_CHROME_ENV = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "XDG_RUNTIME_DIR",
               "WAYLAND_DISPLAY", "DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "XAUTHORITY")


def find_chrome() -> Optional[str]:
    configured = os.environ.get("ECOSYSTEM_CHROME_BIN")
    if configured and os.path.isfile(configured) and os.access(configured, os.X_OK):
        return configured
    for name in CHROME_CANDIDATES:
        found = shutil.which(name)
        if found:
            return found
    return None


def normalize_url(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 4096:
        raise ToolError("invalid_arguments", "A non-empty URL is required.")
    if any(not c.isprintable() for c in raw):
        raise ToolError("invalid_arguments", "URL contains control characters.")
    raw = raw.strip()
    try:
        parsed = urlsplit(raw)
        port = parsed.port
    except ValueError:
        raise ToolError("invalid_arguments", "URL is not valid.") from None
    if parsed.scheme not in ("http", "https"):
        raise ToolError("permission_denied", "Browser tools only allow http:// and https:// URLs.", status=403)
    if not parsed.hostname or parsed.username or parsed.password:
        raise ToolError("permission_denied",
                        "URLs with credentials or without a host are not allowed.", status=403)
    host = parsed.hostname.lower()
    if any(c in host for c in " \t\r\n@/\\"):
        raise ToolError("invalid_arguments", "URL host is not valid.")
    netloc = f"[{host}]" if ":" in host else host
    default_port = 443 if parsed.scheme == "https" else 80
    if port is not None and port != default_port:
        netloc += f":{port}"
    path = parsed.path or "/"
    return urlunsplit((parsed.scheme, netloc, path, parsed.query, ""))


def url_origin(raw: str) -> str:
    parsed = urlsplit(raw)
    port = parsed.port
    default_port = 443 if parsed.scheme == "https" else 80
    host = parsed.hostname or ""
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and port != default_port:
        netloc += f":{port}"
    return f"{parsed.scheme}://{netloc}"


def _http_json(port: int, path: str, *, method: str = "GET", timeout: float = 5.0) -> Any:
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        try:
            conn.request(method, path, headers={"Host": f"127.0.0.1:{port}"})
            resp = conn.getresponse()
            raw = resp.read(2 * 1024 * 1024 + 1)
            if len(raw) > 2 * 1024 * 1024:
                raise ToolError("browser_error", "DevTools HTTP response is too large.")
            if resp.status >= 400:
                raise ToolError("browser_error", f"DevTools endpoint answered HTTP {resp.status}.")
            return json.loads(raw.decode("utf-8"))
        finally:
            conn.close()
    except ToolError:
        raise
    except (OSError, http.client.HTTPException, ValueError) as exc:
        raise ToolError("browser_error", f"DevTools endpoint unavailable: {type(exc).__name__}") from None


class CDPConnection:
    def __init__(self, ws_url: str, timeout: float = 15.0):
        self.ws_url = ws_url
        self.timeout = timeout
        self._ws = WebSocketClient(ws_url, timeout=timeout)
        self._lock = threading.RLock()
        self._next_id = 0

    def call(self, method: str, params: Optional[dict] = None, *,
             timeout: Optional[float] = None, cancel_event=None) -> Dict[str, Any]:
        with self._lock:
            self._next_id += 1
            ident = self._next_id
            payload = json.dumps({"id": ident, "method": method, "params": params or {}},
                                 separators=(",", ":"))
            try:
                self._ws.send_text(payload)
            except OSError:
                raise ToolError("browser_closed", "Chrome DevTools connection closed.") from None
            deadline = time.monotonic() + (timeout or self.timeout)
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise ToolError("cancelled", "Browser operation cancelled.")
                if time.monotonic() >= deadline:
                    raise ToolError("timed_out", f"Chrome DevTools call {method} timed out.", status=408)
                try:
                    message = self._ws.recv_text(deadline, cancel_event)
                except ToolError:
                    raise
                except WebSocketClosed:
                    raise ToolError("browser_closed", "Chrome DevTools connection closed.") from None
                except (TimeoutError, OSError):
                    if time.monotonic() >= deadline:
                        raise ToolError("timed_out", f"Chrome DevTools call {method} timed out.",
                                        status=408) from None
                    continue
                try:
                    obj = json.loads(message)
                except ValueError:
                    continue
                if obj.get("id") != ident:
                    continue  # ignore events and unrelated messages
                if "error" in obj:
                    err = obj["error"]
                    message_text = err.get("message", "DevTools command failed") if isinstance(err, dict) else str(err)
                    raise ToolError("browser_error", f"{method}: {str(message_text)[:300]}")
                return obj.get("result") or {}

    def close(self) -> None:
        try:
            self._ws.close()
        except Exception:
            pass


_PAGE_INFO_JS = r"""
(() => {
  const text = document.body && typeof document.body.innerText === 'string' ? document.body.innerText : '';
  const links = Array.from(document.querySelectorAll('a[href]')).slice(0, 100).map(a => ({
    text: (a.innerText || '').trim().slice(0, 200), href: a.href
  }));
  const controls = Array.from(document.querySelectorAll('input,textarea,select,button')).slice(0, 100).map(el => ({
    tag: el.tagName.toLowerCase(), type: el.getAttribute('type'),
    name: el.getAttribute('name'), id: el.id || null,
    placeholder: el.getAttribute('placeholder'),
    text: el.tagName === 'BUTTON' ? (el.innerText || '').trim().slice(0, 100) : null,
    value_exposed: false
  }));
  const nav = performance.getEntriesByType('navigation')[0] || {};
  return JSON.stringify({
    url: location.href, title: document.title, text: text.slice(0, 20000),
    text_truncated: text.length > 20000,
    status: typeof nav.responseStatus === 'number' ? nav.responseStatus : null,
    links, controls, ready_state: document.readyState
  });
})()
"""


def _robots_allows(url: str, *, timeout: float = 2.0) -> tuple[bool, Optional[str]]:
    """Respect robots.txt for the approved origin (simple longest-match rules)."""
    parsed = urlsplit(url)
    origin = url_origin(url)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    conn_cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    try:
        conn = conn_cls(parsed.hostname, parsed.port, timeout=timeout)
        try:
            conn.request("GET", "/robots.txt", headers={
                "User-Agent": "Ecosystem-Computer-Use/1.0", "Accept": "text/plain"})
            resp = conn.getresponse()
            raw = resp.read(64 * 1024 + 1)
            status = resp.status
        finally:
            conn.close()
    except (OSError, http.client.HTTPException):
        return True, None
    if status != 200 or len(raw) > 64 * 1024:
        return True, None
    text = raw.decode("utf-8", errors="ignore")
    in_star = False
    rules: List[tuple[str, str]] = []
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = (part.strip() for part in line.split(":", 1))
        if key.lower() == "user-agent":
            in_star = value == "*"
        elif in_star and key.lower() in ("allow", "disallow") and value:
            rules.append((key.lower(), value))
    best_len = -1
    decision = True
    for kind, prefix in rules:
        if path.startswith(prefix) and len(prefix) >= best_len:
            best_len = len(prefix)
            decision = kind == "allow"
    if not decision:
        return False, f"{origin}/robots.txt disallows this path"
    return True, None


class BrowserManager:
    def __init__(self):
        self._lock = threading.RLock()
        self._proc: Optional[subprocess.Popen] = None
        self._port: Optional[int] = None
        self._profile: Optional[Path] = None
        self._browser_cdp: Optional[CDPConnection] = None
        self._pages: Dict[str, CDPConnection] = {}
        self._tabs: List[Dict[str, Any]] = []
        self._current_tab: Optional[str] = None
        self._headless: Optional[bool] = None
        self._log_path: Optional[Path] = None

    def chrome_bin(self) -> Optional[str]:
        return find_chrome()

    def capabilities(self) -> Dict[str, Any]:
        binary = self.chrome_bin()
        with self._lock:
            running = bool(self._proc is not None and self._proc.poll() is None and self._browser_cdp)
            return {
                "available": bool(binary),
                "binary": binary,
                "running": running,
                "headless": self._headless if running else None,
                "interface": "Chrome DevTools Protocol",
                "profile": "dedicated managed profile (no personal credentials)",
                "domains": "restricted to the origin bound in each approved operation",
                "detail": None if binary else "Google Chrome/Chromium executable was not found.",
            }

    def _clean_env(self) -> Dict[str, str]:
        env = {k: os.environ[k] for k in _CHROME_ENV if k in os.environ}
        env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
        return env

    def _stop_locked(self) -> None:
        pages = list(self._pages.values())
        self._pages.clear()
        if self._browser_cdp is not None:
            try:
                self._browser_cdp.close()
            except Exception:
                pass
            self._browser_cdp = None
        for conn in pages:
            conn.close()
        proc = self._proc
        self._proc = None
        self._port = None
        self._tabs = []
        self._current_tab = None
        self._headless = None
        if proc is not None and proc.poll() is None:
            try:
                if os.name == "posix":
                    os.killpg(proc.pid, signal.SIGTERM)
                else:
                    proc.terminate()
            except (ProcessLookupError, PermissionError, OSError):
                pass
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                try:
                    if os.name == "posix":
                        os.killpg(proc.pid, signal.SIGKILL)
                    else:
                        proc.kill()
                except (ProcessLookupError, PermissionError, OSError):
                    pass
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    pass

    def close(self) -> Dict[str, Any]:
        with self._lock:
            was_running = self._proc is not None
            self._stop_locked()
        return {"closed": was_running, "running": False}

    def emergency_stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def _launch(self, *, headless: bool, timeout: float = 20.0, cancel_event=None) -> Dict[str, Any]:
        binary = self.chrome_bin()
        if not binary:
            raise ToolError("unsupported_capability",
                            "Chrome/Chromium is not installed or not executable.", status=409)
        if os.geteuid() == 0:
            raise ToolError("permission_denied", "Refusing to launch Chrome as root.", status=403)
        from jarvis_hub.computer_use.audit import computer_use_dir
        profile = computer_use_dir() / "chrome-profile"
        ensure_private_dir_path(profile)
        self._log_path = computer_use_dir() / "chrome.log"
        args = [
            binary, "--remote-debugging-port=0", f"--user-data-dir={profile}",
            "--no-first-run", "--no-default-browser-check", "--disable-extensions",
            "--disable-sync", "--disable-background-networking", "--disable-component-update",
            "--disable-default-apps", "--disable-popup-blocking", "--metrics-recording-only",
            "--mute-audio", "--disable-features=Translate,MediaRouter",
            "--password-store=basic", "--use-mock-keychain", "--disable-dev-shm-usage",
            "--window-size=1280,900",
        ]
        if headless:
            args.extend(["--headless=new", "--disable-gpu", "--hide-scrollbars"])
        try:
            log = open(self._log_path, "ab")
        except OSError:
            log = subprocess.DEVNULL
        try:
            proc = subprocess.Popen(args, env=self._clean_env(), stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=log,
                                    start_new_session=(os.name == "posix"), close_fds=True)
        except OSError as exc:
            if log is not subprocess.DEVNULL:
                log.close()
            raise ToolError("unsupported_capability", f"Cannot start Chrome: {exc.strerror}", status=409) from None
        finally:
            if log is not subprocess.DEVNULL:
                try:
                    log.close()
                except OSError:
                    pass
        self._proc = proc
        self._profile = profile
        port_file = profile / "DevToolsActivePort"
        try:
            port_file.unlink(missing_ok=True)
        except OSError:
            pass
        deadline = time.monotonic() + timeout
        port = None
        ws_path = None
        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                self._stop_locked()
                raise ToolError("cancelled", "Chrome launch cancelled.", status=409)
            if proc.poll() is not None:
                self._stop_locked()
                raise ToolError("browser_error", "Chrome exited before opening DevTools.", status=500)
            try:
                lines = port_file.read_text(encoding="ascii").splitlines()
                if len(lines) >= 2 and lines[0].isdigit():
                    port, ws_path = int(lines[0]), lines[1].strip()
                    break
            except OSError:
                pass
            time.sleep(0.05)
        if port is None or ws_path is None:
            self._stop_locked()
            raise ToolError("timed_out", "Chrome did not expose a DevTools endpoint in time.", status=408)
        try:
            cdp = CDPConnection(f"ws://127.0.0.1:{port}{ws_path}", timeout=5.0)
            cdp.call("Browser.getVersion", timeout=5.0, cancel_event=cancel_event)
        except ToolError:
            self._stop_locked()
            raise
        self._port = port
        self._browser_cdp = cdp
        self._headless = headless
        self._tabs = []
        self._current_tab = None
        return self.capabilities()

    def _ensure(self, *, headless: bool = False, cancel_event=None) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None and self._browser_cdp is not None:
                return
            if self._proc is not None:
                self._stop_locked()
            self._launch(headless=headless, cancel_event=cancel_event)

    def _require_browser(self) -> None:
        with self._lock:
            if self._proc is None or self._proc.poll() is not None or self._browser_cdp is None:
                raise ToolError("browser_not_running",
                                "Chrome is not running. Open it with browser.open first.", status=409)

    def _browser_call(self, method: str, params: Optional[dict] = None, *,
                      timeout: float = 10.0, cancel_event=None) -> Dict[str, Any]:
        self._require_browser()
        cdp = self._browser_cdp
        assert cdp is not None
        try:
            return cdp.call(method, params, timeout=timeout, cancel_event=cancel_event)
        except ToolError as exc:
            if exc.code in ("browser_closed", "timed_out", "cancelled"):
                if exc.code == "browser_closed":
                    with self._lock:
                        self._stop_locked()
            raise

    def _refresh_tabs(self) -> List[Dict[str, Any]]:
        self._require_browser()
        assert self._port is not None
        try:
            raw = _http_json(self._port, "/json/list")
        except ToolError:
            return list(self._tabs)
        tabs = []
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict) or item.get("type") != "page":
                continue
            tid = item.get("id")
            if not isinstance(tid, str) or not TAB_RE.fullmatch(tid) or not item.get("webSocketDebuggerUrl"):
                continue
            tabs.append({"tab_id": tid, "title": str(item.get("title") or "")[:300],
                         "url": str(item.get("url") or "")[:2048],
                         "ws": str(item["webSocketDebuggerUrl"])})
        with self._lock:
            self._tabs = tabs
            ids = {t["tab_id"] for t in tabs}
            for stale in list(self._pages):
                if stale not in ids:
                    conn = self._pages.pop(stale)
                    conn.close()
            if self._current_tab not in ids:
                self._current_tab = tabs[0]["tab_id"] if tabs else None
        return tabs

    def _page_ws(self, tab_id: str) -> str:
        for tab in self._refresh_tabs():
            if tab["tab_id"] == tab_id:
                return tab["ws"]
        raise ToolError("tab_not_found", "Browser tab not found.", status=404)

    def _page(self, tab_id: str) -> CDPConnection:
        with self._lock:
            self._require_browser()
            if tab_id in self._pages:
                return self._pages[tab_id]
        ws = self._page_ws(tab_id)
        conn = CDPConnection(ws, timeout=15.0)
        with self._lock:
            self._pages[tab_id] = conn
        return conn

    def _resolve_tab(self, tab_id: Optional[str]) -> str:
        tabs = self._refresh_tabs()
        if not tabs:
            raise ToolError("no_tabs", "No browser tab is open.", status=409)
        if tab_id is None:
            with self._lock:
                if self._current_tab and any(t["tab_id"] == self._current_tab for t in tabs):
                    return self._current_tab
                self._current_tab = tabs[0]["tab_id"]
                return self._current_tab
        if not any(t["tab_id"] == tab_id for t in tabs):
            raise ToolError("tab_not_found", "Browser tab not found.", status=404)
        with self._lock:
            self._current_tab = tab_id
        return tab_id

    def _create_tab(self, *, cancel_event=None) -> str:
        result = self._browser_call("Target.createTarget", {"url": "about:blank"},
                                    cancel_event=cancel_event)
        tab_id = result.get("targetId")
        if not isinstance(tab_id, str):
            raise ToolError("browser_error", "Chrome returned no tab identifier.")
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if any(t["tab_id"] == tab_id for t in self._refresh_tabs()):
                with self._lock:
                    self._current_tab = tab_id
                return tab_id
            time.sleep(0.05)
        raise ToolError("browser_error", "New Chrome tab did not appear.")

    def _close_tab_id(self, tab_id: str, *, cancel_event=None) -> bool:
        try:
            self._browser_call("Target.closeTarget", {"targetId": tab_id},
                               cancel_event=cancel_event)
        except ToolError:
            return False
        with self._lock:
            conn = self._pages.pop(tab_id, None)
            if conn is not None:
                conn.close()
            if self._current_tab == tab_id:
                self._current_tab = None
        self._refresh_tabs()
        return True

    def _evaluate(self, tab_id: str, expression: str, *, timeout: float = 10.0,
                  cancel_event=None, await_promise: bool = False) -> Any:
        conn = self._page(tab_id)
        result = conn.call("Runtime.evaluate", {
            "expression": expression, "returnByValue": True,
            "awaitPromise": await_promise, "userGesture": True,
        }, timeout=timeout, cancel_event=cancel_event)
        if "exceptionDetails" in result:
            text = str((result.get("exceptionDetails") or {}).get("text") or "Page script failed")
            raise ToolError("browser_error", text[:300])
        value = (result.get("result") or {}).get("value")
        return value

    def _page_url(self, tab_id: str, *, cancel_event=None) -> str:
        raw = self._evaluate(tab_id, "location.href", timeout=5.0, cancel_event=cancel_event)
        if not isinstance(raw, str):
            raise ToolError("browser_error", "Cannot read page URL.")
        return raw

    def tab_origin(self, tab_id: Optional[str] = None) -> Dict[str, str]:
        self._require_browser()
        tid = self._resolve_tab(tab_id)
        raw = self._page_url(tid)
        if not raw.startswith(("http://", "https://")):
            raise ToolError("invalid_state", "The tab is not on an authorized web page.", status=409)
        try:
            normalized = normalize_url(raw)
        except ToolError:
            raise ToolError("permission_denied", "The current page URL is not allowed.", status=403) from None
        return {"tab_id": tid, "origin": url_origin(normalized), "url": normalized}

    def _wait_ready(self, tab_id: str, deadline: float, cancel_event=None) -> None:
        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                raise ToolError("cancelled", "Browser operation cancelled.", status=409)
            try:
                state = self._evaluate(tab_id, "document.readyState", timeout=3.0,
                                       cancel_event=cancel_event)
            except ToolError as exc:
                if exc.code == "cancelled":
                    raise
                state = None
            if state == "complete":
                return
            time.sleep(0.1)
        raise ToolError("timed_out", "Page did not finish loading in time.", status=408)

    def _page_info(self, tab_id: str, *, cancel_event=None) -> Dict[str, Any]:
        raw = self._evaluate(tab_id, _PAGE_INFO_JS, cancel_event=cancel_event)
        try:
            info = json.loads(raw) if isinstance(raw, str) else None
        except ValueError:
            info = None
        if not isinstance(info, dict):
            raise ToolError("browser_error", "Cannot read page content.")
        text = info.get("text") or ""
        if not isinstance(text, str):
            text = str(text)
        truncated = bool(info.get("text_truncated"))
        info["text"] = text[:MAX_TEXT]
        info["text_truncated"] = truncated or len(text) > MAX_TEXT
        status = info.get("status")
        url = str(info.get("url") or "")
        if status in (401, 403, 429):
            raise ToolError("access_restricted",
                            f"Website answered HTTP {status}. Authentication, CAPTCHAs and rate limits are not bypassed.",
                            status=403, result={"tab_id": tab_id, "url": url, "http_status": status,
                                                "access_restricted": True})
        info["links"] = info.get("links") if isinstance(info.get("links"), list) else []
        info["controls"] = info.get("controls") if isinstance(info.get("controls"), list) else []
        info["tab_id"] = tab_id
        info["content_type"] = "untrusted_page_content"
        return info

    def navigate(self, tab_id: str, url: str, *, timeout: float = 20.0, cancel_event=None) -> Dict[str, Any]:
        expected_origin = url_origin(url)
        allowed, reason = _robots_allows(url)
        if not allowed:
            raise ToolError("robots_disallowed", reason or "Blocked by robots.txt.", status=403)
        conn = self._page(tab_id)
        result = conn.call("Page.navigate", {"url": url}, timeout=timeout, cancel_event=cancel_event)
        if result.get("errorText"):
            raise ToolError("navigation_failed", str(result["errorText"])[:200])
        self._wait_ready(tab_id, time.monotonic() + timeout, cancel_event)
        current = self._page_url(tab_id, cancel_event=cancel_event)
        try:
            current_origin = url_origin(normalize_url(current))
        except ToolError:
            current_origin = None
        if current_origin != expected_origin:
            try:
                conn.call("Page.navigate", {"url": "about:blank"}, timeout=5.0)
            except ToolError:
                pass
            raise ToolError("origin_not_allowed",
                            "Navigation left the approved origin; the page was not read.", status=403,
                            result={"url": current[:2048], "approved_origin": expected_origin})
        return self._page_info(tab_id, cancel_event=cancel_event)

    # -- high-level operations -------------------------------------------
    def open(self, args: Dict[str, Any], ctx: ToolContext, operation: PreparedOperation) -> Dict[str, Any]:
        url = operation.arguments["url"]
        expected_origin = operation.arguments["origin"]
        headless = operation.arguments["headless"]
        self._ensure(headless=headless, cancel_event=ctx.cancel_event)
        tab_id = self._create_tab(cancel_event=ctx.cancel_event)
        try:
            info = self.navigate(tab_id, url, timeout=operation.arguments.get("timeout", 20),
                                 cancel_event=ctx.cancel_event)
        except ToolError as exc:
            if exc.code in ("origin_not_allowed", "access_restricted", "navigation_failed", "timed_out"):
                if exc.code in ("origin_not_allowed", "navigation_failed"):
                    try:
                        self._close_tab_id(tab_id, cancel_event=None)
                    except ToolError:
                        pass
            raise
        if url_origin(info["url"]) != expected_origin:
            raise ToolError("origin_not_allowed", "Page origin changed unexpectedly.", status=403)
        return {"browser": self.capabilities(), "opened_window": True, "page": info}

    def open_tab(self, operation: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
        self._require_browser()
        url = operation.arguments["url"]
        tab_id = self._create_tab(cancel_event=ctx.cancel_event)
        try:
            info = self.navigate(tab_id, url, timeout=operation.arguments.get("timeout", 20),
                                 cancel_event=ctx.cancel_event)
        except ToolError:
            try:
                self._close_tab_id(tab_id, cancel_event=None)
            except ToolError:
                pass
            raise
        if url_origin(info["url"]) != operation.arguments["origin"]:
            raise ToolError("origin_not_allowed", "Page origin changed unexpectedly.", status=403)
        return {"page": info, "tabs": self.tabs()["tabs"]}

    def tabs(self) -> Dict[str, Any]:
        tabs = self._refresh_tabs()
        with self._lock:
            current = self._current_tab
        public = [{k: t[k] for k in ("tab_id", "title", "url")} for t in tabs]
        return {"tabs": public, "current_tab": current, "count": len(public),
                "untrusted_titles_urls": True}

    def close_tab(self, operation: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
        tab_id = operation.arguments["tab_id"]
        current = self.tab_origin(tab_id)
        if current["origin"] != operation.arguments["origin"]:
            raise ToolError("permission_denied", "Tab origin changed after approval.", status=403)
        closed = self._close_tab_id(tab_id, cancel_event=ctx.cancel_event)
        return {"tab_id": tab_id, "closed": closed, "tabs": self.tabs()["tabs"]}

    def navigate_tool(self, operation: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
        self._require_browser()
        args = operation.arguments
        tab_id = self._resolve_tab(args.get("tab_id"))
        info = self.navigate(tab_id, args["url"], timeout=args.get("timeout", 20),
                             cancel_event=ctx.cancel_event)
        if url_origin(info["url"]) != args["origin"]:
            raise ToolError("origin_not_allowed", "Page origin changed unexpectedly.", status=403)
        return {"page": info}

    def inspect(self, operation: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
        self._require_browser()
        args = operation.arguments
        tab_id = self._resolve_tab(args.get("tab_id"))
        current = self.tab_origin(tab_id)
        if current["origin"] != args["origin"]:
            raise ToolError("permission_denied", "Tab origin changed after approval.", status=403)
        return {"page": self._page_info(tab_id, cancel_event=ctx.cancel_event)}

    def _check_origin_after(self, tab_id: str, expected_origin: str, cancel_event=None) -> Dict[str, str]:
        raw = self._page_url(tab_id, cancel_event=cancel_event)
        try:
            origin = url_origin(normalize_url(raw))
        except ToolError:
            origin = "about:blank"
        if origin != expected_origin:
            raise ToolError("origin_not_allowed",
                            "Action navigated outside the approved origin; the page was not read.",
                            status=403, result={"url": raw[:2048], "approved_origin": expected_origin})
        return {"url": raw, "origin": origin}

    def click(self, operation: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
        self._require_browser()
        args = operation.arguments
        tab_id = self._resolve_tab(args.get("tab_id"))
        current = self.tab_origin(tab_id)
        if current["origin"] != args["origin"]:
            raise ToolError("permission_denied", "Tab origin changed after approval.", status=403)
        selector = json.dumps(args["selector"])
        script = (
            "(() => { const el = document.querySelector(" + selector + ");"
            " if (!el) return JSON.stringify({found:false});"
            " el.scrollIntoView({block:'center'}); el.click();"
            " return JSON.stringify({found:true, tag: el.tagName.toLowerCase()}); })()"
        )
        raw = self._evaluate(tab_id, script, cancel_event=ctx.cancel_event)
        try:
            outcome = json.loads(raw) if isinstance(raw, str) else {}
        except ValueError:
            outcome = {}
        if not outcome.get("found"):
            raise ToolError("not_found", "No page element matches the selector.", status=404)
        time.sleep(0.2)
        after = self._check_origin_after(tab_id, args["origin"], ctx.cancel_event)
        return {"clicked": True, "selector": args["selector"], "element_tag": outcome.get("tag"),
                "url": after["url"], "origin": after["origin"], "used_coordinates": False}

    def type_text(self, operation: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
        self._require_browser()
        args = operation.arguments
        tab_id = self._resolve_tab(args.get("tab_id"))
        current = self.tab_origin(tab_id)
        if current["origin"] != args["origin"]:
            raise ToolError("permission_denied", "Tab origin changed after approval.", status=403)
        selector = json.dumps(args["selector"])
        text = json.dumps(args["text"])
        clear = "true" if args.get("clear") else "false"
        script = (
            "(() => { const el = document.querySelector(" + selector + ");"
            " if (!el) return JSON.stringify({found:false});"
            " el.focus(); el.scrollIntoView({block:'center'});"
            " const text = " + text + "; const clear = " + clear + ";"
            " if (el.isContentEditable) { if (clear) el.textContent = ''; el.textContent += text; }"
            " else if ('value' in el) { if (clear) el.value = ''; el.value += text; }"
            " else return JSON.stringify({found:true, editable:false});"
            " el.dispatchEvent(new Event('input', {bubbles:true}));"
            " el.dispatchEvent(new Event('change', {bubbles:true}));"
            " return JSON.stringify({found:true, editable:true}); })()"
        )
        raw = self._evaluate(tab_id, script, cancel_event=ctx.cancel_event)
        try:
            outcome = json.loads(raw) if isinstance(raw, str) else {}
        except ValueError:
            outcome = {}
        if not outcome.get("found"):
            raise ToolError("not_found", "No page element matches the selector.", status=404)
        if not outcome.get("editable"):
            raise ToolError("invalid_arguments", "Element is not an editable input, textarea or contenteditable.", status=400)
        after = self._check_origin_after(tab_id, args["origin"], ctx.cancel_event)
        return {"typed": True, "selector": args["selector"], "characters": len(args["text"]),
                "value_exposed": False, "url": after["url"], "used_coordinates": False}

    def scroll(self, operation: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
        self._require_browser()
        args = operation.arguments
        tab_id = self._resolve_tab(args.get("tab_id"))
        current = self.tab_origin(tab_id)
        if current["origin"] != args["origin"]:
            raise ToolError("permission_denied", "Tab origin changed after approval.", status=403)
        direction = args["direction"]
        script = {
            "down": "window.scrollBy(0, Math.max(300, Math.floor(window.innerHeight * 0.8)));",
            "up": "window.scrollBy(0, -Math.max(300, Math.floor(window.innerHeight * 0.8)));",
            "top": "window.scrollTo(0, 0);",
            "bottom": "window.scrollTo(0, document.documentElement.scrollHeight);",
        }[direction]
        raw = self._evaluate(
            tab_id,
            "(() => { " + script + " return JSON.stringify({scroll_y: window.scrollY,"
            " scroll_height: document.documentElement.scrollHeight, inner_height: window.innerHeight}); })()",
            cancel_event=ctx.cancel_event,
        )
        try:
            outcome = json.loads(raw) if isinstance(raw, str) else {}
        except ValueError:
            outcome = {}
        after = self._check_origin_after(tab_id, args["origin"], ctx.cancel_event)
        return {"scrolled": True, "direction": direction, **outcome,
                "url": after["url"], "used_coordinates": False}

    def download(self, operation: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
        self._require_browser()
        args = operation.arguments
        directory = Path(args["directory"])
        check_write_allowed(directory)
        ensure_directory(directory, must_exist=True)
        if os.path.realpath(directory) != str(directory):
            raise ToolError("permission_denied", "Download directory changed after approval.", status=403)
        allowed, reason = _robots_allows(args["url"])
        if not allowed:
            raise ToolError("robots_disallowed", reason or "Blocked by robots.txt.", status=403)
        existing = {p.name for p in directory.iterdir() if p.is_file()}
        self._browser_call("Browser.setDownloadBehavior", {
            "behavior": "allow", "downloadPath": str(directory), "eventsEnabled": False,
        }, cancel_event=ctx.cancel_event)
        tab_id = self._create_tab(cancel_event=ctx.cancel_event)
        try:
            conn = self._page(tab_id)
            conn.call("Page.navigate", {"url": args["url"]}, timeout=10.0,
                      cancel_event=ctx.cancel_event)
            deadline = time.monotonic() + args.get("timeout", 30)
            found: Optional[Path] = None
            while time.monotonic() < deadline:
                if ctx.cancelled():
                    raise ToolError("cancelled", "Download cancelled.", status=409)
                partial = any(p.name.endswith(".crdownload") for p in directory.iterdir())
                new_files = [p for p in directory.iterdir()
                             if p.name not in existing and p.is_file()
                             and not p.name.endswith(".crdownload")]
                if new_files and not partial:
                    found = new_files[0]
                    break
                time.sleep(0.1)
            if found is None:
                raise ToolError("download_not_started",
                                "No file was downloaded within the timeout.", status=408)
            from jarvis_hub.computer_use.paths import read_bytes_safe
            data = read_bytes_safe(found, max_bytes=64 * 1024 * 1024)
            from jarvis_hub.computer_use.contracts import sha256_bytes
            return {"url": args["url"], "directory": str(directory), "filename": found.name,
                    "path": str(found), "size_bytes": len(data), "sha256": sha256_bytes(data),
                    "content_type": "untrusted_downloaded_file"}
        finally:
            try:
                self._close_tab_id(tab_id, cancel_event=None)
            except ToolError:
                pass

    def close_browser(self, operation: PreparedOperation, ctx: ToolContext) -> Dict[str, Any]:
        return self.close()


def ensure_private_dir_path(path: Path) -> None:
    from jarvis_hub.storage import ensure_private_dir
    ensure_private_dir(path)
    if os.name == "posix":
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass


def _base_url_prepare(tool: str, args: Dict[str, Any], *, allow_timeout: bool) -> PreparedOperation:
    url = normalize_url(args.get("url"))
    origin = url_origin(url)
    timeout = args.get("timeout", 20)
    if allow_timeout and (type(timeout) is not int or not 1 <= timeout <= 120):
        raise ToolError("invalid_arguments", "timeout must be an integer from 1 through 120 seconds.")
    headless = args.get("headless", False)
    if type(headless) is not bool:
        raise ToolError("invalid_arguments", "headless must be a boolean.")
    normalized: Dict[str, Any] = {"url": url, "origin": origin, "timeout": timeout}
    if tool == "browser.open":
        normalized["headless"] = headless
    scope: Dict[str, Any] = {"url": url, "origin": origin, "timeout": timeout}
    if tool == "browser.open":
        scope["headless"] = headless
        if headless:
            scope["mode"] = "headless managed Chrome"
    summary = f"Open {'headless ' if headless and tool == 'browser.open' else ''}Chrome at {url}"
    return build_prepared(tool, normalized, scope, summary, "browser.control", "medium", True)


def build_tools(manager: BrowserManager) -> List[ToolDefinition]:
    def require_browser_origin(tool: str, args: Dict[str, Any], *, selector: bool = False,
                               text: bool = False, tab_required: bool = False,
                               direction: Optional[str] = None, allow_no_tab: bool = False) -> PreparedOperation:
        tab_id = args.get("tab_id")
        if tab_id is not None:
            if not isinstance(tab_id, str) or not TAB_RE.fullmatch(tab_id):
                raise ToolError("invalid_arguments", "Invalid tab_id.")
        if tab_required and tab_id is None:
            raise ToolError("invalid_arguments", "tab_id is required.")
        try:
            current = manager.tab_origin(tab_id)
        except ToolError as exc:
            if exc.code == "invalid_state" and allow_no_tab:
                current = {"tab_id": None, "origin": "about:blank", "url": "about:blank"}
            else:
                raise
        normalized: Dict[str, Any] = {"tab_id": current["tab_id"], "origin": current["origin"]}
        scope: Dict[str, Any] = {"tab_id": current["tab_id"], "origin": current["origin"],
                                 "current_url": current["url"]}
        if selector:
            sel = args.get("selector")
            if not isinstance(sel, str) or not SELECTOR_RE.fullmatch(sel):
                raise ToolError("invalid_arguments", "selector must be 1-512 printable characters.")
            normalized["selector"] = sel
            scope["selector"] = sel
        if text:
            value = args.get("text")
            if not isinstance(value, str) or len(value) > 4096 or "\x00" in value:
                raise ToolError("invalid_arguments", "text must be at most 4096 characters without NUL.")
            normalized["text"] = value
            normalized["clear"] = bool(args.get("clear", False))
            scope["text_length"] = len(value)
            scope["text_sha256"] = sha256_text(value)
            scope["text_preview"] = value[:120]
            scope["clear"] = normalized["clear"]
        if direction is not None:
            normalized["direction"] = direction
            scope["direction"] = direction
        summary = {
            "browser.inspect": f"Inspect page content at {current['origin']}",
            "browser.click": f"Click {scope.get('selector')!r} on {current['origin']} via DOM (no coordinates)",
            "browser.type": f"Type {scope.get('text_length', 0)} character(s) into {scope.get('selector')!r}",
            "browser.scroll": f"Scroll {direction} on {current['origin']}",
            "browser.close_tab": f"Close tab showing {current['origin']}",
        }[tool]
        return build_prepared(tool, normalized, scope, summary,
                              "browser.read" if tool == "browser.inspect" else "browser.control",
                              "low" if tool == "browser.inspect" else "medium", tool != "browser.inspect")

    def prep_inspect(args):
        return require_browser_origin("browser.inspect", args)

    def prep_click(args):
        return require_browser_origin("browser.click", args, selector=True)

    def prep_type(args):
        return require_browser_origin("browser.type", args, selector=True, text=True)

    def prep_scroll(args):
        direction = args.get("direction")
        if direction not in ("up", "down", "top", "bottom"):
            raise ToolError("invalid_arguments", "direction must be up, down, top or bottom.")
        return require_browser_origin("browser.scroll", args, direction=direction)

    def prep_close_tab(args):
        return require_browser_origin("browser.close_tab", args, tab_required=True)

    def prep_tabs(args):
        if args:
            raise ToolError("invalid_arguments", "browser.tabs takes no arguments.")
        return build_prepared("browser.tabs", {}, {}, "List Chrome tabs",
                              "browser.control", "low", False)

    def prep_close(args):
        return build_prepared("browser.close", {}, {}, "Close the managed Chrome session",
                              "browser.control", "low", True)

    def prep_navigate(args):
        return _base_url_prepare("browser.navigate", args, allow_timeout=True)

    def prep_open_tab(args):
        return _base_url_prepare("browser.open_tab", args, allow_timeout=True)

    def prep_open(args):
        return _base_url_prepare("browser.open", args, allow_timeout=True)

    def prep_download(args):
        url = normalize_url(args.get("url"))
        origin = url_origin(url)
        directory = resolve_path(args.get("directory"), field="directory")
        check_write_allowed(directory)
        ensure_directory(directory, field="directory", must_exist=True)
        timeout = args.get("timeout", 30)
        if type(timeout) is not int or not 1 <= timeout <= 120:
            raise ToolError("invalid_arguments", "timeout must be an integer from 1 through 120 seconds.")
        normalized = {"url": url, "origin": origin, "directory": str(directory), "timeout": timeout}
        scope = {"url": url, "origin": origin, "directory": str(directory),
                 "timeout": timeout, "operation": "download"}
        return build_prepared("browser.download", normalized, scope,
                              f"Download {url} into {directory} from {origin}",
                              "browser.control", "medium", True)

    def exec_open_tab(op, ctx):
        return manager.open_tab(op, ctx)

    def exec_navigate(op, ctx):
        return manager.navigate_tool(op, ctx)

    def exec_inspect(op, ctx):
        return manager.inspect(op, ctx)

    def exec_click(op, ctx):
        return manager.click(op, ctx)

    def exec_type(op, ctx):
        return manager.type_text(op, ctx)

    def exec_scroll(op, ctx):
        return manager.scroll(op, ctx)

    def exec_tabs(op, ctx):
        return manager.tabs()

    def exec_close_tab(op, ctx):
        return manager.close_tab(op, ctx)

    def exec_download(op, ctx):
        return manager.download(op, ctx)

    def exec_close(op, ctx):
        return manager.close_browser(op, ctx)

    def exec_open(op, ctx):
        return manager.open(op.arguments, ctx, op)

    _empty = {"type": "object", "additionalProperties": False, "properties": {}}
    _tab_optional = {
        "type": "object", "additionalProperties": False,
        "properties": {"tab_id": {"type": "string", "minLength": 4, "maxLength": 128}},
    }
    _url_schema = {
        "type": "object", "additionalProperties": False,
        "required": ["url"],
        "properties": {"url": {"type": "string", "minLength": 1, "maxLength": 4096},
                       "timeout": {"type": "integer", "minimum": 1, "maximum": 120}},
    }
    _open_schema = {
        "type": "object", "additionalProperties": False,
        "required": ["url"],
        "properties": {"url": {"type": "string", "minLength": 1, "maxLength": 4096},
                       "headless": {"type": "boolean"},
                       "timeout": {"type": "integer", "minimum": 1, "maximum": 120}},
    }
    _click_schema = {
        "type": "object", "additionalProperties": False,
        "required": ["selector"],
        "properties": {"selector": {"type": "string", "minLength": 1, "maxLength": 512},
                       "tab_id": {"type": "string", "minLength": 4, "maxLength": 128}},
    }
    _type_schema = {
        "type": "object", "additionalProperties": False,
        "required": ["selector", "text"],
        "properties": {"selector": {"type": "string", "minLength": 1, "maxLength": 512},
                       "text": {"type": "string", "maxLength": 4096},
                       "clear": {"type": "boolean"},
                       "tab_id": {"type": "string", "minLength": 4, "maxLength": 128}},
    }
    _scroll_schema = {
        "type": "object", "additionalProperties": False,
        "required": ["direction"],
        "properties": {"direction": {"type": "string", "enum": ["up", "down", "top", "bottom"]},
                       "tab_id": {"type": "string", "minLength": 4, "maxLength": 128}},
    }
    _download_schema = {
        "type": "object", "additionalProperties": False,
        "required": ["url", "directory"],
        "properties": {"url": {"type": "string", "minLength": 1, "maxLength": 4096},
                       "directory": {"type": "string", "minLength": 1, "maxLength": 4096},
                       "timeout": {"type": "integer", "minimum": 1, "maximum": 120}},
    }
    return [
        ToolDefinition("browser.open", "browser",
                       "Launch managed Chrome (if needed), open a new tab, navigate to an approved HTTP(S) URL and return page content.",
                       _open_schema, "browser.control", "medium", True, prep_open, exec_open),
        ToolDefinition("browser.tabs", "browser", "List open tabs in the managed Chrome session.",
                       _empty, "browser.control", "low", False, prep_tabs, exec_tabs),
        ToolDefinition("browser.open_tab", "browser",
                       "Open a new tab in the running managed Chrome and navigate to an approved origin.",
                       _url_schema, "browser.control", "medium", True, prep_open_tab, exec_open_tab),
        ToolDefinition("browser.close_tab", "browser", "Close an approved tab.",
                       {"type": "object", "additionalProperties": False, "required": ["tab_id"],
                        "properties": {"tab_id": {"type": "string", "minLength": 4, "maxLength": 128}}},
                       "browser.control", "low", True, prep_close_tab, exec_close_tab),
        ToolDefinition("browser.navigate", "browser",
                       "Navigate the current tab (or tab_id) to an approved HTTP(S) URL.",
                       {"type": "object", "additionalProperties": False, "required": ["url"],
                        "properties": {"url": {"type": "string", "minLength": 1, "maxLength": 4096},
                                       "tab_id": {"type": "string", "minLength": 4, "maxLength": 128}}},
                       "browser.control", "medium", True, prep_navigate, exec_navigate),
        ToolDefinition("browser.inspect", "browser",
                       "Inspect visible page title, text, links and form control metadata (never input values).",
                       _tab_optional, "browser.read", "low", False, prep_inspect, exec_inspect),
        ToolDefinition("browser.click", "browser",
                       "Click a DOM element by CSS selector (structured, no coordinate clicking).",
                       _click_schema, "browser.control", "medium", True, prep_click, exec_click),
        ToolDefinition("browser.type", "browser",
                       "Type text into an input, textarea or contenteditable element by CSS selector.",
                       _type_schema, "browser.control", "medium", True, prep_type, exec_type),
        ToolDefinition("browser.scroll", "browser",
                       "Scroll the page up, down, to top or bottom using the DOM viewport API.",
                       _scroll_schema, "browser.control", "low", True, prep_scroll, exec_scroll),
        ToolDefinition("browser.download", "browser",
                       "Download a file from an approved URL into an authorized directory.",
                       _download_schema, "browser.control", "medium", True, prep_download, exec_download),
        ToolDefinition("browser.close", "browser",
                       "Close the managed Chrome instance (only the instance started by Ecosystem).",
                       _empty, "browser.control", "low", True, prep_close, exec_close),
    ]

