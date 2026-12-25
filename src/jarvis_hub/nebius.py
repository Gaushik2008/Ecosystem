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
MAX_LINE = 64 * 1024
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
    fast_model: str = ""
    reasoning_model: str = ""
    timeout: int = TOTAL_TIMEOUT
    input_price: float = 0.0
    output_price: float = 0.0
    price_configured: bool = False


def _integer(env, name, default, minimum, maximum):
    raw = env.get(name, str(default))
    if not re.fullmatch(r"[0-9]{1,6}", raw) or not minimum <= int(raw) <= maximum:
        raise NebiusError("Nebius request or token limit is invalid.")
    return int(raw)


def _price(env, name):
    raw = env.get(name, "")
    if raw == "":
        return None
    if not re.fullmatch(r"[0-9]{1,4}(\.[0-9]{1,6})?", raw):
        raise NebiusError("Nebius price setting is invalid. Use a non-negative number.")
    value = float(raw)
    if not 0 <= value <= 1000:
        raise NebiusError("Nebius price setting is invalid. Use a non-negative number.")
    return value


def configuration(env=None):
    env = os.environ if env is None else env
    from jarvis_hub import operating_profile as profiles
    try:
        if profiles.operating_profile(env) == "local":
            raise NebiusError("Local profile disables hosted inference. Use local chat.")
    except ValueError as exc:
        raise NebiusError(str(exc)) from None
    if env.get("JARVIS_HUB_NEBIUS_ENABLED") != "1":
        raise NebiusError("Nebius is disabled. Enable it explicitly in the server environment.")
    key = env.get("NEBIUS_API_KEY", "")
    model = env.get("JARVIS_HUB_NEBIUS_MODEL", "")
    if not key or len(key) > 2048 or any(not 33 <= ord(c) <= 126 for c in key):
        raise NebiusError("Nebius API key is missing or invalid.")
    if not _MODEL.fullmatch(model):
        raise NebiusError("Set a valid Nebius model ID from your Token Factory account.")
    fast = env.get("JARVIS_HUB_NEBIUS_FAST_MODEL", "")
    reasoning = env.get("JARVIS_HUB_NEBIUS_REASONING_MODEL", "")
    if any(value and not _MODEL.fullmatch(value) for value in (fast, reasoning)):
        raise NebiusError("Set valid Nebius model IDs for the fast and reasoning roles.")
    input_price = _price(env, "JARVIS_HUB_NEBIUS_INPUT_PRICE_PER_MILLION")
    output_price = _price(env, "JARVIS_HUB_NEBIUS_OUTPUT_PRICE_PER_MILLION")
    return Config(model, key,
                  _integer(env, "JARVIS_HUB_NEBIUS_DAILY_LIMIT", 5, 0, 1000),
                  _integer(env, "JARVIS_HUB_NEBIUS_MONTHLY_LIMIT", 25, 0, 10000),
                  _integer(env, "JARVIS_HUB_NEBIUS_MAX_TOKENS", 2048, 128, 4096),
                  fast_model=fast, reasoning_model=reasoning,
                  timeout=_integer(env, "JARVIS_HUB_NEBIUS_TIMEOUT", TOTAL_TIMEOUT, 5, 300),
                  input_price=input_price or 0.0, output_price=output_price or 0.0,
                  price_configured=input_price is not None or output_price is not None)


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
        from jarvis_hub import operating_profile as profiles, usage
        return {"enabled": True, "configured": True, "provider": "nebius",
                "profile": profiles.operating_profile(), "model": cfg.model,
                "fast_model": cfg.fast_model or None,
                "reasoning_model": cfg.reasoning_model or None,
                "base_url": ENDPOINT,
                "daily_limit": cfg.daily_limit, "daily_attempts": count["day_attempts"],
                "monthly_limit": cfg.monthly_limit, "monthly_attempts": count["month_attempts"],
                "remaining": remaining, "max_tokens": cfg.max_tokens,
                "timeout": cfg.timeout,
                "price_configured": cfg.price_configured,
                "usage": usage.summary(),
                "inference_verified": False,
                "message": "Configured; live inference not checked." if remaining else
                           "Request allowance reached. Use local chat."}
    except NebiusError as exc:
        try:
            from jarvis_hub import operating_profile as profiles
            profile = profiles.operating_profile()
        except ValueError:
            profile = None
        return {"enabled": enabled, "configured": False, "provider": "nebius",
                "profile": profile, "inference_verified": False, "message": str(exc)}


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


def _token_counts(usage):
    if isinstance(usage, dict) and all(type(usage.get(k)) is int and 0 <= usage[k] <= 10**8
                                       for k in ("prompt_tokens", "completion_tokens")):
        return {k: usage[k] for k in ("prompt_tokens", "completion_tokens")}
    return None


def _estimated_cost(cfg, counts):
    if not counts or not cfg.price_configured:
        return None
    return (counts["prompt_tokens"] / 1_000_000 * cfg.input_price
            + counts["completion_tokens"] / 1_000_000 * cfg.output_price)


def _record_usage(cfg, counts):
    from jarvis_hub import usage
    usage.record("cloud", prompt_tokens=(counts or {}).get("prompt_tokens"),
                 completion_tokens=(counts or {}).get("completion_tokens"),
                 estimated_cost=_estimated_cost(cfg, counts))


def _valid_tool_calls(value, allowed_names=None):
    if not isinstance(value, list) or not value:
        raise ValueError
    calls = []
    for item in value[:16]:
        if not isinstance(item, dict) or set(item) - {"id", "type", "function", "index"}:
            raise ValueError
        fn = item.get("function")
        if not isinstance(fn, dict) or set(fn) != {"name", "arguments"}:
            raise ValueError
        name = fn["name"]
        args = fn["arguments"]
        if (not isinstance(name, str) or not _MODEL.fullmatch(name) or not isinstance(args, str)
                or len(args) > MAX_OUTPUT or (allowed_names is not None and name not in allowed_names)):
            raise ValueError
        calls.append({"name": name, "arguments": args})
    return calls


def _validate_tools(tools, tool_choice):
    if not isinstance(tools, list) or not 1 <= len(tools) <= 16:
        raise NebiusError("Provide 1-16 tool definitions in OpenAI format.", 400)
    names = set()
    for tool in tools:
        if (not isinstance(tool, dict) or tool.get("type") != "function"
                or not isinstance(tool.get("function"), dict)
                or not isinstance(tool["function"].get("name"), str)
                or not _MODEL.fullmatch(tool["function"]["name"])
                or "parameters" in tool["function"] and not isinstance(tool["function"]["parameters"], dict)):
            raise NebiusError("Tool definitions must use the OpenAI function format.", 400)
        names.add(tool["function"]["name"])
    if tool_choice is None:
        return names, None
    if isinstance(tool_choice, str) and tool_choice in ("auto", "none", "required"):
        return names, tool_choice
    if (isinstance(tool_choice, dict) and tool_choice.get("type") == "function"
            and isinstance(tool_choice.get("function"), dict)
            and tool_choice["function"].get("name") in names):
        return names, tool_choice
    raise NebiusError("Invalid tool_choice. Use auto, none, required or a defined function.", 400)


def _validate_response_format(response_format):
    if response_format is None:
        return None
    if not isinstance(response_format, dict) or response_format.get("type") not in (
            "text", "json_object", "json_schema"):
        raise NebiusError("response_format must use OpenAI text, json_object or json_schema format.", 400)
    if response_format["type"] == "json_schema":
        schema = response_format.get("json_schema")
        if (not isinstance(schema, dict) or not isinstance(schema.get("name"), str)
                or not isinstance(schema.get("schema"), dict)):
            raise NebiusError("json_schema response_format needs name and schema.", 400)
    return response_format


def _parse(raw, *, allow_tools=False, allowed_tools=None):
    try:
        body = json.loads(raw)
        choices = body["choices"]
        if not isinstance(choices, list) or len(choices) != 1:
            raise ValueError
        choice = choices[0]
        msg = choice["message"]
        content = msg.get("content")
        calls = None
        if allow_tools and msg.get("tool_calls"):
            calls = _valid_tool_calls(msg["tool_calls"], allowed_tools)
            if content is not None and not isinstance(content, str):
                raise ValueError
            content = content or ""
        if (body.get("error") or msg.get("function_call")
                or (not allow_tools and msg.get("tool_calls"))
                or msg.get("role") != "assistant"
                or not isinstance(content, str) or (not content.strip() and not calls)
                or len(content) > MAX_OUTPUT
                or any(ord(c) < 32 and c not in "\n\r\t" for c in content)
                or choice.get("finish_reason") not in (
                    ("stop", "length", "tool_calls") if allow_tools and calls else ("stop", "length"))):
            raise ValueError
        counts = _token_counts(body.get("usage"))
        result = {"text": content, "usage": counts,
                  "truncated": choice["finish_reason"] == "length"}
        if allow_tools:
            result["tool_calls"] = calls or []
        return result
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError):
        raise NebiusError("Nebius returned an incomplete or unexpected response.") from None


def _request_body(cfg, prompt, system_prompt, *, stream, response_format=None,
                  tools=None, tool_choice=None):
    body = {"model": cfg.model, "messages": [{"role": "system", "content": system_prompt},
                                             {"role": "user", "content": prompt}],
            "stream": stream, "max_tokens": cfg.max_tokens, "n": 1}
    if stream:
        body["stream_options"] = {"include_usage": True}
    if response_format is not None:
        body["response_format"] = response_format
    if tools is not None:
        body["tools"] = tools
        if tool_choice is not None:
            body["tool_choice"] = tool_choice
    return body


def _check_endpoint():
    from jarvis_hub import operating_profile as profiles
    try:
        profiles.assert_hosted_url(ENDPOINT)
    except ValueError as exc:
        raise NebiusError(str(exc)) from None


def complete(cfg, prompt, stop, *, structured_plan=False, response_format=None,
             tools=None, tool_choice=None):
    """Exactly one bounded HTTPS POST. No retries, redirect, fallback or tool execution."""
    if stop.is_set():
        return None
    response_format = _validate_response_format(response_format)
    allowed_tools = None
    if tools is not None:
        allowed_tools, tool_choice = _validate_tools(tools, tool_choice)
    _check_endpoint()
    reserve(cfg)
    if stop.is_set():
        return None
    system_prompt = SYSTEM_PROMPT
    if structured_plan:
        from jarvis_hub import planner
        system_prompt = planner._PROMPT
    body = _request_body(cfg, prompt, system_prompt, stream=False,
                         response_format=response_format, tools=tools, tool_choice=tool_choice)
    req = urllib.request.Request(ENDPOINT + "/chat/completions", method="POST",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Accept": "application/json",
                                          "Authorization": "Bearer " + cfg.key})
    deadline = time.monotonic() + cfg.timeout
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
                    result = _parse(output, allow_tools=tools is not None,
                                    allowed_tools=allowed_tools)
                    if cfg.key in result["text"]:
                        raise NebiusError("Nebius response contained sensitive material.")
                    _record_usage(cfg, result["usage"])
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


def stream_complete(cfg, prompt, stop, emit, *, response_format=None):
    """One bounded SSE request. Emits text pieces; never executes tool calls."""
    if not callable(emit):
        raise NebiusError("Streaming requires an output callback.", 400)
    if stop.is_set():
        return None
    response_format = _validate_response_format(response_format)
    _check_endpoint()
    reserve(cfg)
    if stop.is_set():
        return None
    body = _request_body(cfg, prompt, SYSTEM_PROMPT, stream=True,
                         response_format=response_format)
    req = urllib.request.Request(ENDPOINT + "/chat/completions", method="POST",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Accept": "text/event-stream",
                                          "Authorization": "Bearer " + cfg.key})
    deadline = time.monotonic() + cfg.timeout
    text = []
    total = 0
    output = 0
    counts = None
    truncated = False
    try:
        with build_opener(ENDPOINT).open(req, timeout=READ_TIMEOUT) as response:
            while not stop.is_set():
                if time.monotonic() > deadline:
                    raise NebiusError("Nebius response exceeded the time limit; usage may have been charged.")
                line = response.readline(MAX_LINE + 1)
                total += len(line)
                if not line or len(line) > MAX_LINE or total > MAX_RESPONSE:
                    raise NebiusError("Nebius returned an incomplete or oversized stream.")
                line = line.strip()
                if not line.startswith(b"data:"):
                    if line.startswith(b":"):
                        continue
                    continue
                data = line[5:].strip()
                if data == b"[DONE]":
                    break
                if len(data) > MAX_LINE:
                    raise NebiusError("Nebius returned an oversized stream event.")
                try:
                    event = json.loads(data)
                except (ValueError, RecursionError):
                    raise NebiusError("Nebius returned an unexpected stream event.") from None
                if not isinstance(event, dict) or event.get("error"):
                    raise NebiusError("Nebius returned an unexpected stream event.")
                if event.get("usage") is not None:
                    counts = _token_counts(event.get("usage")) or counts
                choices = event.get("choices") or []
                if not isinstance(choices, list) or len(choices) > 1:
                    raise NebiusError("Nebius returned an unexpected stream event.")
                if not choices:
                    continue
                choice = choices[0]
                delta = choice.get("delta", {})
                if not isinstance(delta, dict) or delta.get("tool_calls") or delta.get("function_call"):
                    raise NebiusError("Nebius stream attempted an unsupported tool call.")
                piece = delta.get("content") or ""
                if (not isinstance(piece, str) or output + len(piece) > MAX_OUTPUT
                        or any(ord(c) < 32 and c not in "\n\r\t" for c in piece)
                        or cfg.key in piece):
                    raise NebiusError("Nebius response contained unsupported or sensitive material.")
                finish = choice.get("finish_reason")
                if finish not in (None, "stop", "length"):
                    raise NebiusError("Nebius stream ended unexpectedly.")
                if finish == "length":
                    truncated = True
                if piece:
                    output += len(piece)
                    text.append(piece)
                    if not stop.is_set():
                        emit(piece)
                    else:
                        break
        if stop.is_set() and not text:
            return None
        full = "".join(text)
        if not full.strip():
            raise NebiusError("Nebius returned an empty stream.")
        _record_usage(cfg, counts)
        return {"text": full, "usage": counts, "truncated": truncated, "streamed": True}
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


def discover_models(cfg):
    """List model IDs visible to this key. Never reserves request allowance."""
    _check_endpoint()
    req = urllib.request.Request(ENDPOINT + "/models", method="GET",
                                 headers={"Accept": "application/json",
                                          "Authorization": "Bearer " + cfg.key})
    try:
        with build_opener(ENDPOINT).open(req, timeout=READ_TIMEOUT) as response:
            raw = response.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise NebiusError("Nebius model list exceeded the size limit.")
        body = json.loads(raw)
        data = body.get("data")
        if not isinstance(data, list):
            raise ValueError
        models = [{"id": item["id"], "owned_by": item.get("owned_by")}
                  for item in data[:500]
                  if isinstance(item, dict) and isinstance(item.get("id"), str)
                  and _MODEL.fullmatch(item["id"])]
        return {"provider": "nebius", "base_url": ENDPOINT, "models": models,
                "verified_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        raise NebiusError({401: "Nebius authentication failed.",
                           403: "Nebius access denied."}.get(
                               code, "Nebius model discovery failed.")) from None
    except (OSError, ValueError, http.client.HTTPException, KeyError, TypeError, RecursionError):
        raise NebiusError("Nebius model discovery failed. Check the endpoint and key.") from None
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
    for action, help_text in (("models", "list model IDs from the Token Factory account (no request allowance used)"),
                              ("connect", "check key, endpoint and model discovery with explicit consent")):
        p = actions.add_parser(action, help=help_text)
        p.add_argument("--approve", action="store_true",
                       help="consent to contact Nebius Token Factory")
        p.add_argument("--json", action="store_true", help="emit JSON")
    ask = actions.add_parser("ask", help="send one potentially paid prompt (no tools, history or memory)")
    ask.add_argument("task")
    ask.add_argument("--specialist", help="curated Agency Agents role")
    ask.add_argument("--approve", action="store_true", help="consent to external disclosure and potential charges")
    ask.add_argument("--json", action="store_true", help="include reported token usage")
    ask.add_argument("--stream", action="store_true", help="stream text with server-sent events")
    ask.add_argument("--role", choices=("default", "fast", "reasoning"), default="default",
                     help="use the configured fast or reasoning model role")
    plan = actions.add_parser("plan", help="one potentially paid, validated review-only project plan")
    plan.add_argument("task")
    plan.add_argument("--approve", action="store_true", help="consent to external disclosure and potential charges")
    plan.add_argument("--json", action="store_true", help="include validated plan and reported token usage")


def _role_model(cfg, role="default"):
    from dataclasses import replace
    chosen = {"fast": cfg.fast_model, "reasoning": cfg.reasoning_model}.get(role)
    return replace(cfg, model=chosen) if chosen else cfg


def command(args):
    if args.nebius_action == "status":
        print(json.dumps(status(), indent=2))
        return 0
    try:
        if args.nebius_action in ("models", "connect"):
            if not args.approve:
                raise NebiusError("Explicit consent is required. Add --approve to contact Nebius.", 400)
            cfg = configuration()
            found = discover_models(cfg)
            if args.nebius_action == "models":
                out = found
            else:
                ids = [item["id"] for item in found["models"]]
                out = {"provider": "nebius", "connected": True, "base_url": ENDPOINT,
                       "model": cfg.model, "model_listed": cfg.model in ids,
                       "model_count": len(ids), "inference_verified": False,
                       "message": "Endpoint and key accepted; run a prompt to verify inference."}
            print(json.dumps(out, indent=2) if args.json or args.nebius_action == "models"
                  else f"Connected to {out['base_url']}. {out['model_count']} models visible.")
            return 0
        if args.nebius_action == "plan":
            cfg, prompt, offline = prepare_plan(args.task, allow_cloud=args.approve)
            result = complete(cfg, prompt, threading.Event(), structured_plan=True)
            preview, warning = validated_plan(cfg, result, offline)
            result = {"plan": preview, "usage": result["usage"], "warning": warning}
        else:
            cfg, prompt = prepare(args.task, specialist=args.specialist, allow_cloud=args.approve)
            cfg = _role_model(cfg, getattr(args, "role", "default"))
            if getattr(args, "stream", False) and not args.json:
                def emit(piece):
                    print(piece, end="", flush=True)
                result = stream_complete(cfg, prompt, threading.Event(), emit)
                if result is None:
                    return 1
                print()
                if result["truncated"]:
                    print("Output reached the model's completion limit.", file=sys.stderr)
                return 0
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
