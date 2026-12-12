import os

import pytest


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch, tmp_path):
    """Keep tests independent of the developer's settings and local state."""
    for key in list(os.environ):
        if key.startswith("JARVIS_HUB_") or key == "CODEBUFF_API_KEY":
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("JARVIS_HUB_HOME", str(tmp_path))
