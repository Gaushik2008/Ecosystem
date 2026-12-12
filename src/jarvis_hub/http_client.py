"""Shared URL validation and direct, redirect-free loopback connections."""

import urllib.request
from urllib.parse import urlsplit

LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def endpoint_host(url: str):
    if not isinstance(url, str):
        return None
    try:
        parsed = urlsplit(url)
        if (parsed.scheme in ("http", "https") and parsed.port != 0
                and parsed.username is None and not parsed.query and not parsed.fragment
                and not any(ord(c) <= 32 for c in url)):
            return parsed.hostname
    except ValueError:
        pass
    return None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def build_opener(url: str):
    handlers = [_NoRedirect()]
    if endpoint_host(url) in LOOPBACK:
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)
