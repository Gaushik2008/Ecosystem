"""Explicit, stateless NVIDIA NIM chat; never an implicit routing fallback."""
from __future__ import annotations

import json
import http.client
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from jarvis_hub.http_client import _NoRedirect

ENDPOINT = "https://integrate.api.nvidia.com/v1/chat/completions"
MAX_PROMPT = 32_768
MAX_RESPONSE = 2 * 1024 * 1024
MODEL_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}")
ACCEPTANCE_TEXT = "ECOSYSTEM_NIM_OK"


@dataclass(frozen=True)
class NimResult:
    ok: bool
    text: str = ""
    error_code: str | None = None
    usage: dict | None = None

    def report(self) -> dict:
        return {"ok": self.ok, "text": self.text, "error_code": self.error_code,
                "usage": self.usage}


def status(model: str | None = None) -> dict:
    model = model if model is not None else os.environ.get("JARVIS_HUB_NIM_MODEL", "")
    valid_model = bool(MODEL_PATTERN.fullmatch(model))
    key = os.environ.get("NVIDIA_API_KEY", "")
    key_present = bool(key and len(key) <= 4096 and key.isascii() and
                       all(33 <= ord(c) <= 126 for c in key))
    return {"provider": "nvidia_nim", "endpoint": ENDPOINT,
            "configured": key_present and valid_model, "credential_configured": key_present,
            "model": model if valid_model else None,
            "live_verified": False, "automatic_routing": False}


def _opener():
    # Do not forward credentials via redirects or environment-configured HTTP proxies.
    return urllib.request.build_opener(_NoRedirect(), urllib.request.ProxyHandler({}))


def _http_error(code: int) -> str:
    if code in (401, 403):
        return "authentication_failed"
    if code == 429:
        return "rate_limited"
    if 500 <= code <= 599:
        return "upstream_unavailable"
    if code == 404:
        return "model_or_endpoint_unavailable"
    if 300 <= code <= 399:
        return "redirect_refused"
    return "request_rejected"


def chat(prompt: str, *, approve: bool = False, model: str | None = None,
         timeout: int = 60, max_tokens: int = 1024) -> NimResult:
    """Send only explicitly approved text; never load memory, files or tools."""
    if approve is not True:
        return NimResult(False, error_code="approval_required")
    config = status(model)
    if not config["configured"]:
        return NimResult(False, error_code="not_configured")
    if (type(timeout) is not int or not 1 <= timeout <= 120 or
            type(max_tokens) is not int or not 1 <= max_tokens <= 4096 or
            not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_PROMPT):
        return NimResult(False, error_code="invalid_request")
    from jarvis_hub.router import analyze_task
    from jarvis_hub.memory import _contains_sensitive
    if analyze_task(prompt).sensitive or _contains_sensitive(prompt):
        return NimResult(False, error_code="sensitive_input_refused")
    from jarvis_hub import model_router
    if model_router.classify(prompt)["label"] != "PUBLIC":
        return NimResult(False, error_code="not_public_refused")  # private, mixed or unclear text never leaves this computer
    request = urllib.request.Request(
        ENDPOINT, data=json.dumps({"model": config["model"],
                                    "messages": [{"role": "user", "content": prompt}],
                                    "max_tokens": max_tokens, "stream": False}).encode(),
        headers={"Authorization": "Bearer " + os.environ["NVIDIA_API_KEY"],
                 "Content-Type": "application/json", "Accept": "application/json"},
        method="POST")
    deadline = time.monotonic() + timeout
    try:
        with _opener().open(request, timeout=timeout) as response:
            if response.status != 200:
                return NimResult(False, error_code=_http_error(response.status))
            if response.headers.get_content_type() != "application/json":
                return NimResult(False, error_code="invalid_response")
            chunks = bytearray()
            while True:
                if time.monotonic() >= deadline:
                    return NimResult(False, error_code="timeout")
                chunk = response.read1(min(65536, MAX_RESPONSE + 1 - len(chunks)))
                if not chunk:
                    break
                chunks.extend(chunk)
                if len(chunks) > MAX_RESPONSE:
                    return NimResult(False, error_code="response_too_large")
            if time.monotonic() >= deadline:
                return NimResult(False, error_code="timeout")
            data = json.loads(chunks)
        choice = data["choices"][0]
        if not isinstance(choice, dict) or choice.get("finish_reason") != "stop":
            return NimResult(False, error_code="incomplete_response")
        message = choice["message"]
        text = message["content"]
        if (not isinstance(text, str) or not text.strip() or message.get("tool_calls")
                or message.get("function_call")):
            return NimResult(False, error_code="invalid_response")
        raw_usage = data.get("usage")
        usage = {k: raw_usage[k] for k in ("prompt_tokens", "completion_tokens", "total_tokens")
                 if type(raw_usage.get(k)) is int and raw_usage[k] >= 0} if isinstance(raw_usage, dict) else {}
        return NimResult(True, text=text, usage=usage or None)
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        return NimResult(False, error_code=_http_error(code))
    except TimeoutError:
        return NimResult(False, error_code="timeout")
    except urllib.error.URLError as exc:
        return NimResult(False, error_code="timeout" if isinstance(exc.reason, TimeoutError) else "connection_failed")
    except KeyboardInterrupt:
        return NimResult(False, error_code="cancelled")
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError):
        return NimResult(False, error_code="invalid_response")
    except (OSError, EOFError, http.client.HTTPException):
        return NimResult(False, error_code="connection_failed")


def register(sub) -> None:
    parser = sub.add_parser("nim", help="explicit NVIDIA NIM chat (cloud; no automatic routing)")
    actions = parser.add_subparsers(dest="nim_action", required=True)
    check = actions.add_parser("status", help="inspect local configuration without network access")
    check.add_argument("--model")
    for action in ("chat", "acceptance"):
        run = actions.add_parser(action, help="send one approved request; provider charges may apply")
        run.add_argument("--model")
        run.add_argument("--timeout", type=int, default=60)
        run.add_argument("--approve", action="store_true", help="authorize sending text to NVIDIA")
        if action == "chat":
            run.add_argument("prompt", nargs="?", help="only this text will be sent")
            run.add_argument("--stdin", action="store_true", help="read prompt from stdin instead of argv")
            run.add_argument("--max-tokens", type=int, default=1024)
        run.add_argument("--json", action="store_true")


def command(args) -> int:
    if args.nim_action == "status":
        print(json.dumps(status(args.model), indent=2))
        return 0
    if not args.approve:
        result = NimResult(False, error_code="approval_required")
    else:
        if args.nim_action == "acceptance":
            prompt = f"Reply with exactly {ACCEPTANCE_TEXT} and nothing else."
            limit = 128
        else:
            if args.stdin == (args.prompt is not None):
                print("Provide either a prompt or --stdin, not both.", file=sys.stderr)
                return 2
            prompt = sys.stdin.read(MAX_PROMPT + 1) if args.stdin else args.prompt
            limit = args.max_tokens
        result = chat(prompt, approve=True, model=args.model, timeout=args.timeout, max_tokens=limit)
        if args.nim_action == "acceptance" and result.ok and result.text.strip() != ACCEPTANCE_TEXT:
            result = NimResult(False, error_code="acceptance_mismatch", usage=result.usage)
    if args.json:
        print(json.dumps(result.report(), ensure_ascii=True))
    elif result.ok:
        # JSON escaping is intentionally used in the terminal to prevent model output
        # from injecting control sequences or clickable terminal commands.
        print(json.dumps(result.text, ensure_ascii=True))
    else:
        print("NIM: " + str(result.error_code), file=sys.stderr)
    return 0 if result.ok else 130 if result.error_code == "cancelled" else 1
