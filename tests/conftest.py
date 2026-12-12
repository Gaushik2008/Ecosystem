import pytest


@pytest.fixture(autouse=True)
def _no_llm_env(monkeypatch):
    monkeypatch.delenv("CODEBUFF_API_KEY", raising=False)
    monkeypatch.delenv("JARVIS_HUB_LLM_ALLOW_SENSITIVE", raising=False)
    monkeypatch.delenv("JARVIS_HUB_DOIT_DIR", raising=False)
    """Keep tests independent of the developer's classifier settings."""
    for k in ("JARVIS_HUB_ALLOW_RUN", "JARVIS_HUB_OVERRIDES", "JARVIS_HUB_LLM_URL", "JARVIS_HUB_LLM_MODEL", "JARVIS_HUB_LLM_KEY",
              "JARVIS_HUB_LLM_ALLOW_REMOTE", "JARVIS_HUB_LLM_TIMEOUT"):
        monkeypatch.delenv(k, raising=False)
