"""Optional, explicitly authorized Token Factory reasoning. Never launches tools.

A reservation counts even when inference fails or is cancelled: the upstream
may already have billed it. The local allowance is not a currency spend cap.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone

from jarvis_hub import memory, storage
from jarvis_hub.http_client import build_opener

ENDPOINT = "https://api.tokenfactory.nebius.com/v1"
MAX_PROMPT = 6000
MAX_PROMPT_BYTES = 24000
MAX_RESPONSE = 512 * 1024
MAX_OUTPUT = 24000
READ_TIMEOUT = 60
TOTAL_TIMEOUT = 120
_MODEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,199}")
SYSTEM_PROMPT = (
    "You are Ecosystem's optional expert reasoning assistant. You have no tools, "
    "web access, computer access, saved memory or workspace access. Answer the supplied "
    "question directly. For complex project tasks, state assumptions, propose concrete "
    "ordered steps, identify risks and dependencies, and specify acceptance checks. "
    "Distinguish proposals from completed operations. Never claim to have executed "
    "commands, accessed files, verified tests or consulted sources that were not supplied. "
    "All execution decisions remain with the user and the local approval system."
)


class NebiusError(ValueError):
    """Only safe, fixed messages are supplied to clients."""

    def __init__(self, message, status=503):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Config:
    model: str
    key: str = field(repr=False)
    daily_limit: int = 5
    monthly_limit: int = 25
    max_tokens: int = 2048


def _integer(env, name, default, minimum, maximum):
    raw = env.get(name, str(default))
    if not re.fullmatch(r"[0-9]{1,6}", raw) or not minimum <= int(raw) <= maximum:
        raise NebiusError("Nebius request or token limit is invalid.")
    return int(raw)


def configuration(env=None):
    env = os.environ if env is None else env
    if env.get("JARVIS_HUB_NEBIUS_ENABLED") != "1":
        raise NebiusError("Nebius is disabled. Enable it explicitly in the server environment.")
    key = env.get("NEBIUS_API_KEY", "")
    model = env.get("JARVIS_HUB_NEBIUS_MODEL", "")
    if not key or len(key) > 2048 or any(not 33 <= ord(c) <= 126 for c in key):
        raise NebiusError("Nebius API key is missing or invalid.")
    if not _MODEL.fullmatch(model):
        raise NebiusError("Set a valid Nebius model ID from your Token Factory account.")
    return Config(model, key,
                  _integer(env, "JARVIS_HUB_NEBIUS_DAILY_LIMIT", 5, 0, 1000),
                  _integer(env, "JARVIS_HUB_NEBIUS_MONTHLY_LIMIT", 25, 0, 10000),
                  _integer(env, "JARVIS_HUB_NEBIUS_MAX_TOKENS", 2048, 128, 4096))


def _budget_path():
    return storage.default_state_dir() / "nebius-budget.json"


def _today():
    return datetime.now(timezone.utc).date().isoformat()


def _read_budget(path, day):
    month = day[:7]
    empty = {"day": day, "day_attempts": 0, "month": month, "month_attempts": 0}
    try:
        with path.open("rb") as handle:
            value = json.loads(handle.read(4097))
        if (not isinstance(value, dict) or set(value) != set(empty)
                or not isinstance(value["day"], str) or not isinstance(value["month"], str)
                or datetime.strptime(value["day"], "%Y-%m-%d").date().isoformat() != value["day"]
                or value["month"] != value["day"][:7]
                or value["day"] > day
                or any(type(value[k]) is not int or not 0 <= value[k] <= 10000
                       for k in ("day_attempts", "month_attempts"))
                or value["day_attempts"] > value["month_attempts"]):
            raise ValueError
        if value["month"] == month:
            empty["month_attempts"] = value["month_attempts"]
        if value["day"] == day:
            empty["day_attempts"] = value["day_attempts"]
        return empty
    except FileNotFoundError:
        return empty
    except (OSError, ValueError, RecursionError, TypeError):
        raise NebiusError("Nebius allowance state is unavailable or invalid. No request was sent.") from None


def _remaining(cfg, count):
    return max(0, min(cfg.daily_limit - count["day_attempts"],
                      cfg.monthly_limit - count["month_attempts"]))


def reserve(cfg):
    """Atomically consume one attempt before the network request, across processes."""
    path = _budget_path()
    try:
        with storage.writer_lock(path.with_suffix(".lock"), wait=2):
            count = _read_budget(path, _today())
            if not _remaining(cfg, count):
                raise NebiusError("Nebius request allowance reached. Use local chat.", 429)
            count["day_attempts"] += 1
            count["month_attempts"] += 1
            storage.save_json(path, count)
    except OSError:
        raise NebiusError("Nebius allowance could not be reserved. No request was sent.") from None


def status():
    """Local settings only; never contacts Nebius or reveals the key."""
    enabled = os.environ.get("JARVIS_HUB_NEBIUS_ENABLED") == "1"
    try:
        cfg = configuration()
        count = _read_budget(_budget_path(), _today())
        remaining = _remaining(cfg, count)
        return {"enabled": True, "configured": True, "model": cfg.model,
                "daily_limit": cfg.daily_limit, "daily_attempts": count["day_attempts"],
                "monthly_limit": cfg.monthly_limit, "monthly_attempts": count["month_attempts"],
                "remaining": remaining, "max_tokens": cfg.max_tokens,
                "inference_verified": False,
                "message": "Configured; live inference not checked." if remaining else
                           "Request allowance reached. Use local chat."}
    except NebiusError as exc:
        return {"enabled": enabled, "configured": False, "inference_verified": False,
                "message": str(exc)}


def prepare(text, *, specialist=None, allow_cloud=False):
    """Validate one explicit prompt; no context retrieval, no calls or reservation."""
    if allow_cloud is not True:
        raise NebiusError("Explicit consent to a potentially paid Nebius request is required.", 400)
    cfg = configuration()
    if (not isinstance(text, str) or not text.strip() or len(text) > 4096
            or any(not c.isprintable() and c not in "\n\t" for c in text)):
        raise NebiusError("Enter 1–4096 printable characters.", 400)
    text = text.strip()
    if cfg.key in text or memory.redact_secrets(text) != text:
        raise NebiusError("Potential credentials detected. Use local chat and remove secrets.", 400)
    if specialist is not None:
        from jarvis_hub import agency
        try:
            text = agency.compose(specialist, text)
        except ValueError as exc:
            raise NebiusError(str(exc), 400) from None
    if len(text) > MAX_PROMPT or len(text.encode()) > MAX_PROMPT_BYTES:
        raise NebiusError("Nebius prompt exceeds the input limit.", 400)
    if not _remaining(cfg, _read_budget(_budget_path(), _today())):
        raise NebiusError("Nebius request allowance reached. Use local chat.", 429)
    return cfg, text


def prepare_plan(goal, *, allow_cloud=False):
    """Start with the existing offline template and reject private/manual goals."""
    from jarvis_hub import planner
    cfg, goal = prepare(goal, allow_cloud=allow_cloud)
    try:
        preview = planner.plan(" ".join(goal.split()))
    except ValueError as exc:
        raise NebiusError(str(exc), 400) from None
    if any(step["action"] != "propose" for step in preview["steps"]):
        raise NebiusError("This goal requires local or manual handling. Use Plan only.", 400)
    return cfg, json.dumps({"goal": preview["goal"]}, ensure_ascii=False), preview


def validated_plan(cfg, result, offline):
    """Reuse the existing DAG validator; never give model suggestions launch authority."""
    from jarvis_hub import planner
    fallback = dict(offline, source="offline", executable=False)
    if result["truncated"]:
        return fallback, "Nebius plan was truncated; showing the offline template."
    try:
        steps = planner._validate_suggestion(result["text"], cfg.key)
    except (ValueError, TypeError, RecursionError):
        return fallback, "Nebius plan failed validation; showing the offline template."
    if steps is None:
        return dict(planner.plan("private"), source="offline", executable=False), (
            "Nebius suggested private handling; showing a local-only plan.")
    return dict(offline, steps=steps, source="nebius", executable=False), None


def _parse(raw):
    try:
        body = json.loads(raw)
        choices = body["choices"]
        if not isinstance(choices, list) or len(choices) != 1:
            raise ValueError
        choice = choices[0]
        msg = choice["message"]
        content = msg["content"]
        if (body.get("error") or msg.get("tool_calls") or msg.get("function_call")
                or msg.get("role") != "assistant"
                or not isinstance(content, str) or not content.strip()
                or len(content) > MAX_OUTPUT
                or any(ord(c) < 32 and c not in "\n\r\t" for c in content)
                or choice.get("finish_reason") not in ("stop", "length")):
            raise ValueError
        usage = body.get("usage")
        counts = None
        if isinstance(usage, dict) and all(type(usage.get(k)) is int and 0 <= usage[k] <= 10**8
                                         for k in ("prompt_tokens", "completion_tokens")):
            counts = {k: usage[k] for k in ("prompt_tokens", "completion_tokens")}
        return {"text": content, "usage": counts, "truncated": choice["finish_reason"] == "length"}
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError):
        raise NebiusError("Nebius returned an incomplete or unexpected response.") from None


def complete(cfg, prompt, stop, *, structured_plan=False):
    """Exactly one bounded HTTPS POST. No retries, redirect, fallback or tool execution."""
    if stop.is_set():
        return None
    reserve(cfg)
    if stop.is_set():
        return None
    system_prompt = SYSTEM_PROMPT
    if structured_plan:
        from jarvis_hub import planner
        system_prompt = planner._PROMPT
    body = {"model": cfg.model, "messages": [{"role": "system", "content": system_prompt},
                                             {"role": "user", "content": prompt}],
            "stream": False, "max_tokens": cfg.max_tokens, "n": 1}
    req = urllib.request.Request(ENDPOINT + "/chat/completions", method="POST",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Accept": "application/json",
                                          "Authorization": "Bearer " + cfg.key})
    deadline = time.monotonic() + TOTAL_TIMEOUT
    try:
        with build_opener(ENDPOINT).open(req, timeout=READ_TIMEOUT) as response:
            output = bytearray()
            while not stop.is_set():
                if time.monotonic() > deadline:
                    raise NebiusError("Nebius response exceeded the time limit; usage may have been charged.")
                chunk = response.read1(min(65536, MAX_RESPONSE + 1 - len(output)))
                if not chunk:
                    if time.monotonic() > deadline:
                        raise NebiusError("Nebius response exceeded the time limit; usage may have been charged.")
                    result = _parse(output)
                    if cfg.key in result["text"]:
                        raise NebiusError("Nebius response contained sensitive material.")
                    return result
                output.extend(chunk)
                if len(output) > MAX_RESPONSE:
                    raise NebiusError("Nebius response exceeded the size limit.")
            return None
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        message = {401: "Nebius authentication failed.", 402: "Nebius billing or credit limit reached.",
                   403: "Nebius access denied.", 429: "Nebius rate limit reached."}.get(
                       code, "Nebius request failed.")
        raise NebiusError(message + " No retry was sent; use local chat or check your account.") from None
    except (OSError, ValueError, http.client.HTTPException) as exc:
        if isinstance(exc, NebiusError):
            raise
        raise NebiusError("Nebius connection failed. No retry was sent; usage may have been charged.") from None


def register(sub):
    parser = sub.add_parser("nebius", help="optional, consent-gated Token Factory reasoning")
    actions = parser.add_subparsers(dest="nebius_action", required=True)
    actions.add_parser("status", help="show local configuration and request allowance without a network call")
    ask = actions.add_parser("ask", help="send one potentially paid prompt (no tools, history or memory)")
    ask.add_argument("task")
    ask.add_argument("--specialist", help="curated Agency Agents role")
    ask.add_argument("--approve", action="store_true", help="consent to external disclosure and potential charges")
    ask.add_argument("--json", action="store_true", help="include reported token usage")
    plan = actions.add_parser("plan", help="one potentially paid, validated review-only project plan")
    plan.add_argument("task")
    plan.add_argument("--approve", action="store_true", help="consent to external disclosure and potential charges")
    plan.add_argument("--json", action="store_true", help="include validated plan and reported token usage")


def command(args):
    if args.nebius_action == "status":
        print(json.dumps(status(), indent=2))
        return 0
    try:
        if args.nebius_action == "plan":
            cfg, prompt, offline = prepare_plan(args.task, allow_cloud=args.approve)
            result = complete(cfg, prompt, threading.Event(), structured_plan=True)
            preview, warning = validated_plan(cfg, result, offline)
            result = {"plan": preview, "usage": result["usage"], "warning": warning}
        else:
            cfg, prompt = prepare(args.task, specialist=args.specialist, allow_cloud=args.approve)
            result = complete(cfg, prompt, threading.Event())
    except NebiusError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Stopped waiting; a sent request may still incur usage.", file=sys.stderr)
        return 130
    if args.nebius_action == "plan":
        from jarvis_hub import planner
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            if result["warning"]:
                print(result["warning"], file=sys.stderr)
            print("Review-only plan. No execution or verified provider availability.")
            print(planner.render(result["plan"]))
        return 0
    print(json.dumps(result, indent=2) if args.json else result["text"])
    if not args.json and result["truncated"]:
        print("Output reached the model's completion limit.", file=sys.stderr)
    return 0
