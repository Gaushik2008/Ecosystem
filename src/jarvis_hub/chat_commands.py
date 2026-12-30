"""Explicit public-only chat commands. Never send conversation or screen context."""
from __future__ import annotations

import http.client
import re
import urllib.parse
import urllib.request
from html.parser import HTMLParser

from jarvis_hub import model_router
from jarvis_hub.http_client import _NoRedirect

_COMMAND = re.compile(r"^(?:please\s+)?(search (?:the )?web for|search online for|ask nvidia)(?:\s*:\s*|\s+|$)(.*)$", re.I | re.S)
_SEARCH = "https://html.duckduckgo.com/html/"
_MAX_BYTES = 512 * 1024


def parse(text):
    match = _COMMAND.fullmatch(text.strip()) if isinstance(text, str) else None
    if not match:
        return None
    return ("nvidia" if match[1].lower() == "ask nvidia" else "web", match[2].strip())


def _public(query):
    # Explicit command is consent for this text only; reject credentials, personal
    # contexts, local paths, URLs and other ambiguous input before any network I/O.
    return (0 < len(query) <= 300 and query.isprintable()
            and not re.search(r"https?://|(?:^|\s)/|\\|\b(?:localhost|screen|screenshot)\b", query, re.I)
            and model_router.classify(query)["label"] == "PUBLIC")


class _Results(HTMLParser):
    def __init__(self):
        super().__init__()
        self.results = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        attrs = dict(attrs)
        if "result__a" in (attrs.get("class") or "").split():
            self.current = [attrs.get("href") or "", []]

    def handle_data(self, data):
        if self.current is not None:
            self.current[1].append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.current is not None:
            link, parts = self.current
            self.current = None
            title = " ".join("".join(parts).split())[:180]
            try:
                parsed = urllib.parse.urlsplit(link)
                if parsed.hostname == "duckduckgo.com" or (not parsed.netloc and parsed.path == "/l/"):
                    link = urllib.parse.parse_qs(parsed.query).get("uddg", [""])[0]
                    parsed = urllib.parse.urlsplit(link)
                if (title and parsed.scheme == "https" and parsed.hostname and "." in parsed.hostname
                        and not parsed.username and not parsed.password and parsed.port in (None, 443)
                        and not any(c.isspace() or not c.isprintable() for c in link)
                        and len(link) <= 500 and (title, link) not in self.results
                        and len(self.results) < 3):
                    self.results.append((title, link))
            except ValueError:
                pass


def _search(query):
    url = _SEARCH + "?" + urllib.parse.urlencode({"q": query})
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "text/html"})
    opener = urllib.request.build_opener(_NoRedirect(), urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=8) as response:
        raw = response.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError("Oversized search result")
    parser = _Results()
    parser.feed(raw.decode("utf-8", errors="replace"))
    return parser.results


def execute(command, stop):
    """Return (model label, text). No memory, previous turns or tools are accepted."""
    kind, query = command
    if stop.is_set():
        return None, ""
    if not _public(query):
        return None, "Please use a short, explicitly public question without personal information, links or credentials. Nothing was sent."
    if kind == "web":
        try:
            hits = _search(query)
        except (OSError, ValueError, http.client.HTTPException):
            hits = []
        if stop.is_set():
            return None, ""
        if not hits:
            return "DuckDuckGo", "Web search did not return results. The search service may be unavailable. No answer was invented."
        return "DuckDuckGo", "Public web search results (titles only; verify the sources):\n" + "\n".join(
            f"{i}. {title}\n{url}" for i, (title, url) in enumerate(hits, 1))
    # Explicit depth selection keeps the same consent, privacy and provider checks.
    deep = re.match(r"^deep(?:\s*:\s*|\s+)(.+)$", query, re.I)
    if deep:
        query = deep[1].strip()
        if not _public(query):
            return None, "That question cannot be sent to NVIDIA. Nothing was sent."
    complex_question = re.search(
        r"\b(?:debug|prove|derive|reason|solve|compare|analy[sz]e|design|algorithm|complexity|optimi[sz]e)\b",
        query, re.I)
    decision = model_router.route(query, mode="deep" if deep or complex_question else "fast")
    if decision["local"] or decision["provider"] != "nvidia":
        return None, "NVIDIA NIM is not enabled or its key/model is unavailable in JARVIS. Check AI model settings. Nothing was sent."
    from jarvis_hub import nim
    result = nim.chat(query, approve=True, model=decision["model"], timeout=20, max_tokens=2048 if deep or complex_question else 1024)
    if stop.is_set():
        return None, ""
    if not result.ok:
        return None, f"NVIDIA NIM could not answer ({result.error_code}). No automatic cloud retry was sent."
    return decision["model"], result.text
