"""Operating profiles keep hosted and local inference boundaries explicit."""
import json

import pytest

from jarvis_hub import cli, nebius, operating_profile as op


def test_default_is_hybrid_and_all_profiles_resolve(monkeypatch):
    assert op.operating_profile({}) == "hybrid"
    assert op.operating_profile({"JARVIS_HUB_OPERATING_PROFILE": "LOCAL"}) == "local"
    info = op.info({"JARVIS_HUB_OPERATING_PROFILE": "hackathon"})
    assert info["hosted_provider"] == "nebius" and info["nebius_allowed"] is True
    assert op.info({"JARVIS_HUB_OPERATING_PROFILE": "local"})["hosted_provider"] is None


def test_unknown_profile_fails_closed():
    with pytest.raises(ValueError, match="Unknown operating profile"):
        op.operating_profile({"JARVIS_HUB_OPERATING_PROFILE": "cloud-everything"})
    with pytest.raises(ValueError, match="Unknown operating profile"):
        op.info({"JARVIS_HUB_OPERATING_PROFILE": "free"})


def test_local_profile_refuses_hosted_inference_and_nebius_config(monkeypatch):
    monkeypatch.setenv("JARVIS_HUB_OPERATING_PROFILE", "local")
    with pytest.raises(ValueError, match="Local profile disables hosted inference"):
        op.assert_hosted_inference("nebius")
    monkeypatch.setenv("JARVIS_HUB_NEBIUS_ENABLED", "1")
    monkeypatch.setenv("NEBIUS_API_KEY", "test-credential-not-real")
    monkeypatch.setenv("JARVIS_HUB_NEBIUS_MODEL", "fixture/model")
    with pytest.raises(nebius.NebiusError, match="Local profile disables hosted inference"):
        nebius.prepare("Design an API", allow_cloud=True)
    assert nebius.status()["configured"] is False
    assert nebius.status()["profile"] == "local"


@pytest.mark.parametrize("provider", ["openai", "anthropic", "nim", "openrouter"])
def test_only_nebius_is_allowed_for_hosted_inference(monkeypatch, provider):
    with pytest.raises(ValueError, match="only direct Nebius"):
        op.assert_hosted_inference(provider)
    monkeypatch.setenv("JARVIS_HUB_OPERATING_PROFILE", "hackathon")
    with pytest.raises(ValueError, match="only direct Nebius"):
        op.assert_hosted_inference(provider)


def test_hackathon_profile_url_rules(monkeypatch):
    monkeypatch.setenv("JARVIS_HUB_OPERATING_PROFILE", "hackathon")
    op.assert_hosted_url("https://api.tokenfactory.nebius.com/v1")
    op.assert_hosted_url("http://127.0.0.1:1234/v1")
    for url in ("https://api.openai.com/v1", "https://tokenfactory.nebius.com.evil.invalid/v1",
                "https://evil.invalid/?nebius.com", "https://api.tokenfactory.us-central1.nebius.com.example/v1"):
        with pytest.raises(ValueError, match="Hackathon profile"):
            op.assert_hosted_url(url)


def test_profile_cli(monkeypatch, capsys):
    monkeypatch.setenv("JARVIS_HUB_OPERATING_PROFILE", "hackathon")
    assert cli.main(["profile", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["profile"] == "hackathon" and data["hosted_provider"] == "nebius"
    monkeypatch.setenv("JARVIS_HUB_OPERATING_PROFILE", "nope")
    assert cli.main(["profile"]) == 2
    assert "Unknown operating profile" in capsys.readouterr().out
