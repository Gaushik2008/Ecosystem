import os
import ipaddress
import socket

import pytest


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch, tmp_path):
    """Keep tests independent of the developer's settings and local state."""
    for key in list(os.environ):
        if key.startswith("JARVIS_HUB_") or key in {"CODEBUFF_API_KEY", "NVIDIA_API_KEY", "NEBIUS_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "WEB_AI_PROXY", "OPENJARVIS_HOME", "OPENJARVIS_CONFIG"}:
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("JARVIS_HUB_HOME", str(tmp_path))
    monkeypatch.setenv("JARVIS_HUB_SEMANTIC", "0")  # hermetic: never call the developer's Ollama
    if os.environ.get("ECOSYSTEM_TTS_TEST") != "1":  # hermetic: ignore the developer's installed local voice
        from jarvis_hub import voice_tts
        monkeypatch.setattr(voice_tts, "_roots", lambda: [])
    from jarvis_hub import voice_tts as _kokoro_voice  # hermetic: ignore the developer's installed Kokoro voice
    monkeypatch.setattr(_kokoro_voice, "kokoro_engine", lambda: None)  # (the real-synthesis tests put it back)
    from jarvis_hub import voice_tts as _speech  # no speech state carried from one test to the next
    monkeypatch.setattr(_speech, "_state", {"owner": None, "error": None, "verified": {}, "seen": {}, "said": {}, "plan": None})

    monkeypatch.setenv("OPENJARVIS_CONFIG", str(tmp_path / "isolated-openjarvis.toml"))
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "openjarvis"))
    # Workflows wait while the machine is short of memory or overloaded; tests must not depend on that.
    monkeypatch.setattr("jarvis_hub.jarvis_health.pressure", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def loopback_only(monkeypatch):
    """Reject external DNS and sockets; tests use synthetic local HTTP fixtures."""
    original_resolve = socket.getaddrinfo
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex

    def allowed(host):
        if host in (None, "", "localhost"):
            return True
        try:
            return ipaddress.ip_address(host).is_loopback
        except (ValueError, TypeError):
            return False

    def check(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6) and not allowed(address[0]):
            raise OSError("External network denied in tests")

    def resolve(host, *args, **kwargs):
        if not allowed(host):
            raise OSError("External DNS denied in tests")
        return original_resolve(host, *args, **kwargs)

    def connect(sock, address):
        check(sock, address)
        return original_connect(sock, address)

    def connect_ex(sock, address):
        check(sock, address)
        return original_connect_ex(sock, address)

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
