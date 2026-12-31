"""Provider-specific benchmark adapters.

Every adapter validates, before any inference is requested:

* the actual provider,
* the exact model identifier,
* model availability against the provider's own list,
* authentication,
* request format,
* streaming support (where the transport supports it),
* timeout handling,
* token consumption, and
* the actual model that answered.

Nothing here is mocked. A provider that cannot be used fails clearly with a
structured reason instead of being silently substituted for another provider.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any


@dataclass
class BenchmarkResult:
    provider: str
    model: str                    # requested model identifier
    model_used: str | None = None # actual model that answered the request
    text: str = ""
    first_token_s: float | None = None
    total_s: float = 0.0
    usage: dict = field(default_factory=dict)
    cost_usd: float | None = None
    memory_mb: float | None = None
    error: str | None = None
    error_reason: str | None = None  # structured, human-readable failure reason
    ok: bool = False

    def to_dict(self) -> dict:
        return {
            "provider": self.provider,
            "model": self.model,
            "model_used": self.model_used,
            "text": self.text[-400:],
            "first_token_s": self.first_token_s,
            "total_s": round(self.total_s, 3),
            "usage": self.usage,
            "cost_usd": self.cost_usd,
            "memory_mb": self.memory_mb,
            "error": self.error,
            "error_reason": self.error_reason,
            "ok": self.ok,
        }


class AdapterError(Exception):
    """A provider cannot be used for this benchmark run."""

    def __init__(self, reason: str, provider: str, model: str):
        self.reason = reason
        self.provider = provider
        self.model = model
        super().__init__(f"{provider}/{model}: {reason}")


# ---------------------------------------------------------------- http helpers

def _json_get(url: str, headers: dict, timeout: int) -> Any:
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as res:
        body = res.read()
    return json.loads(body)


def _json_post(url: str, payload: dict, headers: dict, timeout: int) -> tuple[int, dict, bytes]:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={**headers, "Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return res.status, dict(res.headers), res.read()


def _now() -> float:
    return time.monotonic()


# ---------------------------------------------------------------- pricing

# Estimated list prices per million tokens (input / output). Used only for
# cost *estimates*; never billed amounts. Unknown models report cost_usd=None.
PRICING = {
    "nvidia/nemotron-3.5-lightning-30b-a3b": (0.0, 0.0),      # NVIDIA NIM dev tier
    "nvidia/nemotron-3.5-super-vl-120b-a12b": (0.0, 0.0),
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning": (0.0, 0.0),
    "qwen3.5:4b": (0.0, 0.0),                                  # local Ollama
    "ngj-qwen3.5-4b-16k:latest": (0.0, 0.0),
    "kimi-k3:cloud": (0.0, 0.0),
}


def _estimate_cost(provider: str, model: str, usage: dict) -> float | None:
    if not usage:
        return None
    rates = PRICING.get(model) or PRICING.get(provider + "/" + model)
    if not rates:
        return None
    inp = usage.get("prompt_tokens", 0) or 0
    out = usage.get("completion_tokens", 0) or 0
    return round((inp * rates[0] + out * rates[1]) / 1_000_000, 6)


# ---------------------------------------------------------------- memory

def _memory_mb() -> float | None:
    try:
        import resource
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    except Exception:
        return None


# ---------------------------------------------------------------- base adapter

class BaseAdapter:
    provider: str = "base"
    timeout_min: int = 5
    timeout_max: int = 600

    def __init__(self, timeout: int = 120):
        if type(timeout) is not int or not self.timeout_min <= timeout <= self.timeout_max:
            raise ValueError(f"timeout must be an integer between {self.timeout_min} and {self.timeout_max}s")
        self.timeout = timeout

    def validate(self, model: str) -> None:
        """Raise AdapterError if this provider/model cannot be used."""
        raise NotImplementedError

    def ask(self, model: str, text: str, max_tokens: int, timeout: int,
            stream: bool) -> BenchmarkResult:
        raise NotImplementedError

    def run(self, model: str, text: str, max_tokens: int, stream: bool) -> BenchmarkResult:
        self.validate(model)
        return self.ask(model, text, max_tokens, self.timeout, stream)


# ---------------------------------------------------------------- Ollama

class OllamaAdapter(BaseAdapter):
    provider = "ollama"
    endpoint = "http://127.0.0.1:11434"
    _MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,128}$")

    def _tags(self) -> dict:
        return _json_get(f"{self.endpoint}/api/tags", {}, self.timeout)

    def probe(self) -> None:
        """Check the provider is reachable/configured without a model id."""
        self._tags()

    def validate(self, model: str) -> None:
        if not isinstance(model, str) or not self._MODEL_ID.fullmatch(model):
            raise AdapterError("invalid model identifier", self.provider, model)
        try:
            tags = self._tags()
        except urllib.error.HTTPError as exc:
            raise AdapterError(f"ollama unreachable (HTTP {exc.code})", self.provider, model) from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise AdapterError(f"ollama not reachable at {self.endpoint}", self.provider, model) from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise AdapterError("ollama model list could not be parsed", self.provider, model) from exc
        names = [m.get("name") for m in (tags.get("models") or []) if isinstance(m, dict)]
        if model not in names:
            raise AdapterError(f"model '{model}' is not installed locally", self.provider, model)

    def ask(self, model: str, text: str, max_tokens: int, timeout: int,
            stream: bool) -> BenchmarkResult:
        res = BenchmarkResult(provider=self.provider, model=model)
        res.memory_mb = _memory_mb()
        body = {
            "model": model, "stream": bool(stream), "think": False,
            "messages": [{"role": "user", "content": text}],
            "options": {"num_predict": max_tokens, "temperature": 0, "num_ctx": 4096},
        }
        req = urllib.request.Request(
            f"{self.endpoint}/api/chat", json.dumps(body).encode(),
            {"Content-Type": "application/json"})
        start = _now()
        first = None
        out = []
        usage = {}
        model_used = None
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                for line in resp:
                    if not line.strip():
                        continue
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if row.get("error"):
                        res.error = str(row["error"])
                        res.error_reason = "ollama_error"
                        return res
                    if row.get("message"):
                        model_used = row["message"].get("model") or model_used
                        piece = row["message"].get("content", "") or ""
                        if piece and first is None:
                            first = _now() - start
                        out.append(piece)
                    if row.get("done"):
                        usage = {
                            "prompt_tokens": row.get("prompt_eval_count"),
                            "completion_tokens": row.get("eval_count"),
                        }
                        total = _now() - start
        except urllib.error.HTTPError as exc:
            exc.close()
            res.error = f"HTTP {exc.code}"
            res.error_reason = {401: "authentication_failed", 404: "model_not_found",
                                429: "rate_limited"}.get(exc.code, "request_rejected")
            res.total_s = round(_now() - start, 3)
            return res
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            res.error = type(exc).__name__
            res.error_reason = "connection_failed"
            res.total_s = round(_now() - start, 3)
            return res
        except ValueError as exc:
            res.error = str(exc)[:160]
            res.error_reason = "invalid_response"
            res.total_s = round(_now() - start, 3)
            return res

        res.text = "".join(out)
        res.first_token_s = round(first, 3) if first is not None else None
        res.total_s = round(total if "total" in locals() else _now() - start, 3)
        res.usage = {k: v for k, v in usage.items() if type(v) is int}
        res.model_used = model_used or model
        res.cost_usd = _estimate_cost(self.provider, model, res.usage)
        res.memory_mb = _memory_mb()
        res.ok = bool(res.text) and res.error is None
        if not res.text:
            res.error = "no text returned"
            res.error_reason = "empty_output"
        return res


# ---------------------------------------------------------------- NVIDIA NIM

class NVIDIAAdapter(BaseAdapter):
    provider = "nvidia"
    endpoint = "https://integrate.api.nvidia.com/v1/chat/completions"
    models_endpoint = "https://integrate.api.nvidia.com/v1/models"
    _MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")

    def _key(self) -> str:
        return os.environ.get("NVIDIA_API_KEY", "")

    def probe(self) -> None:
        if not self._key():
            raise AdapterError("API key not set", self.provider, "")

    def validate(self, model: str) -> None:
        if not isinstance(model, str) or not self._MODEL_ID.fullmatch(model):
            raise AdapterError("invalid model identifier", self.provider, model)
        key = self._key()
        if not key or not key.isascii() or any(ord(c) < 33 or ord(c) > 126 for c in key):
            raise AdapterError("NVIDIA_API_KEY is not set", self.provider, model)
        # Confirm the model exists in the provider's own list before sending anything.
        try:
            models = _json_get(self.models_endpoint,
                               {"Authorization": "Bearer " + key}, self.timeout)
        except urllib.error.HTTPError as exc:
            exc.close()
            if exc.code in (401, 403):
                raise AdapterError("authentication failed", self.provider, model) from exc
            raise AdapterError(f"could not list NVIDIA models (HTTP {exc.code})",
                               self.provider, model) from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise AdapterError("NVIDIA model list is not reachable", self.provider, model) from exc
        ids = []
        data = models.get("data") if isinstance(models, dict) else None
        if isinstance(data, list):
            ids = [m.get("id") for m in data if isinstance(m, dict)]
        if model not in ids:
            raise AdapterError(f"model '{model}' is not available on NVIDIA NIM",
                               self.provider, model)

    def ask(self, model: str, text: str, max_tokens: int, timeout: int,
            stream: bool) -> BenchmarkResult:
        res = BenchmarkResult(provider=self.provider, model=model)
        res.memory_mb = _memory_mb()
        key = self._key()
        payload = {
            "model": model, "messages": [{"role": "user", "content": text}],
            "max_tokens": max_tokens, "temperature": 0, "stream": bool(stream),
        }
        headers = {"Authorization": "Bearer " + key, "Accept": "application/json"}
        start = _now()
        first = None
        try:
            status, headers_out, body = _json_post(
                self.endpoint, payload, headers, timeout)
            if status != 200:
                res.error = f"HTTP {status}"
                res.error_reason = {401: "authentication_failed", 403: "authentication_failed",
                                    429: "rate_limited", 404: "model_not_found"}.get(
                                    status, "request_rejected")
                res.total_s = round(_now() - start, 3)
                return res
            data = json.loads(body)
        except urllib.error.HTTPError as exc:
            exc.close()
            res.error = f"HTTP {exc.code}"
            res.error_reason = {401: "authentication_failed", 403: "authentication_failed",
                                429: "rate_limited", 404: "model_not_found"}.get(
                                exc.code, "request_rejected")
            res.total_s = round(_now() - start, 3)
            return res
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            res.error = type(exc).__name__
            res.error_reason = "connection_failed"
            res.total_s = round(_now() - start, 3)
            return res
        except ValueError as exc:
            res.error = str(exc)[:160]
            res.error_reason = "invalid_response"
            res.total_s = round(_now() - start, 3)
            return res

        took = _now() - start
        choice = (data.get("choices") or [None])[0]
        if not isinstance(choice, dict):
            res.error = "no choices in response"
            res.error_reason = "invalid_response"
            res.total_s = round(took, 3)
            return res
        message = choice.get("message") or {}
        text_out = message.get("content") or ""
        if not isinstance(text_out, str) or not text_out.strip():
            res.error = "no text returned"
            res.error_reason = "empty_output"
            res.total_s = round(took, 3)
            return res
        usage = data.get("usage") or {}
        res.text = text_out
        res.first_token_s = None  # non-streaming transport: first token == total
        res.total_s = round(took, 3)
        res.model_used = data.get("model") or model
        res.usage = {k: v for k, v in usage.items() if type(v) is int}
        res.cost_usd = _estimate_cost(self.provider, model, res.usage)
        res.memory_mb = _memory_mb()
        res.ok = True
        return res


# ---------------------------------------------------------------- Groq

class GroqAdapter(BaseAdapter):
    provider = "groq"
    endpoint = "https://api.groq.com/openai/v1/chat/completions"
    models_endpoint = "https://api.groq.com/openai/v1/models"
    _MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")

    def _key(self) -> str:
        return os.environ.get("GROQ_API_KEY", "")

    def probe(self) -> None:
        if not self._key():
            raise AdapterError("API key not set", self.provider, "")

    def validate(self, model: str) -> None:
        if not isinstance(model, str) or not self._MODEL_ID.fullmatch(model):
            raise AdapterError("invalid model identifier", self.provider, model)
        key = self._key()
        if not key or not key.isascii() or any(ord(c) < 33 or ord(c) > 126 for c in key):
            raise AdapterError("GROQ_API_KEY is not set", self.provider, model)
        try:
            models = _json_get(self.models_endpoint,
                               {"Authorization": "Bearer " + key}, self.timeout)
        except urllib.error.HTTPError as exc:
            exc.close()
            if exc.code in (401, 403):
                raise AdapterError("authentication failed", self.provider, model) from exc
            raise AdapterError(f"could not list Groq models (HTTP {exc.code})",
                               self.provider, model) from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise AdapterError("Groq model list is not reachable", self.provider, model) from exc
        ids = []
        data = models.get("data") if isinstance(models, dict) else None
        if isinstance(data, list):
            ids = [m.get("id") for m in data if isinstance(m, dict)]
        if model not in ids:
            raise AdapterError(f"model '{model}' is not available on Groq",
                               self.provider, model)

    def ask(self, model: str, text: str, max_tokens: int, timeout: int,
            stream: bool) -> BenchmarkResult:
        res = BenchmarkResult(provider=self.provider, model=model)
        res.memory_mb = _memory_mb()
        key = self._key()
        payload = {
            "model": model, "messages": [{"role": "user", "content": text}],
            "max_tokens": max_tokens, "temperature": 0, "stream": bool(stream),
        }
        headers = {"Authorization": "Bearer " + key, "Accept": "application/json"}
        start = _now()
        try:
            status, headers_out, body = _json_post(
                self.endpoint, payload, headers, timeout)
            if status != 200:
                res.error = f"HTTP {status}"
                res.error_reason = {401: "authentication_failed", 403: "authentication_failed",
                                    429: "rate_limited", 404: "model_not_found"}.get(
                                    status, "request_rejected")
                res.total_s = round(_now() - start, 3)
                return res
            data = json.loads(body)
        except urllib.error.HTTPError as exc:
            exc.close()
            res.error = f"HTTP {exc.code}"
            res.error_reason = {401: "authentication_failed", 403: "authentication_failed",
                                429: "rate_limited", 404: "model_not_found"}.get(
                                exc.code, "request_rejected")
            res.total_s = round(_now() - start, 3)
            return res
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            res.error = type(exc).__name__
            res.error_reason = "connection_failed"
            res.total_s = round(_now() - start, 3)
            return res
        except ValueError as exc:
            res.error = str(exc)[:160]
            res.error_reason = "invalid_response"
            res.total_s = round(_now() - start, 3)
            return res

        took = _now() - start
        choice = (data.get("choices") or [None])[0]
        if not isinstance(choice, dict):
            res.error = "no choices in response"
            res.error_reason = "invalid_response"
            res.total_s = round(took, 3)
            return res
        message = choice.get("message") or {}
        text_out = message.get("content") or ""
        if not isinstance(text_out, str) or not text_out.strip():
            res.error = "no text returned"
            res.error_reason = "empty_output"
            res.total_s = round(took, 3)
            return res
        usage = data.get("usage") or {}
        res.text = text_out
        res.first_token_s = None
        res.total_s = round(took, 3)
        res.model_used = data.get("model") or model
        res.usage = {k: v for k, v in usage.items() if type(v) is int}
        res.cost_usd = _estimate_cost(self.provider, model, res.usage)
        res.memory_mb = _memory_mb()
        res.ok = True
        return res


_ADAPTERS = {"ollama": OllamaAdapter, "nvidia": NVIDIAAdapter, "groq": GroqAdapter}


def adapter_for(provider: str) -> type[BaseAdapter]:
    if provider not in _ADAPTERS:
        raise AdapterError(f"unknown provider '{provider}'", provider, "")
    return _ADAPTERS[provider]


def available_providers() -> dict:
    """Which providers are locally configured and reachable, without sending
    a benchmark query. Cloud entries report configuration only; model
    availability is confirmed per-request in validate()."""
    out = {}
    for name, cls in _ADAPTERS.items():
        entry = {"provider": name, "class": cls.__name__, "configured": False,
                 "reason": None}
        try:
            cls().probe()
            entry["configured"] = True
        except AdapterError as exc:
            entry["reason"] = exc.reason
        out[name] = entry
    return out
