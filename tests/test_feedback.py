import json

import pytest

from jarvis_hub.cli import main
from jarvis_hub.mcp_server import call_tool
from jarvis_hub.router import recommend
from jarvis_hub.profiles import load_profiles

# Restrict to the two providers under test so new providers don't interfere.
_PROFILES = {k: v for k, v in load_profiles().items() if k in ("freebuff", "claude_code_fcc")}

READY = {"freebuff": lambda: True, "claude_code_fcc": lambda: True}


def record(task="write code for example42", outcome="helpful", platform="freebuff"):
    return main(["feedback", "record", "--platform", platform, "--outcome", outcome, task])


def score(task="fix a bug", probes=READY, **kwargs):
    return next(s for s in recommend(task, probes=probes, **kwargs).ranked if s.profile.id == "freebuff")


def test_explicit_local_feedback_changes_only_matching_tasks(tmp_path, monkeypatch, capsys):
    before = score().score
    unrelated = score("compare books").score
    assert not (tmp_path / "feedback.json").exists()
    monkeypatch.setenv("JARVIS_HUB_LLM_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setattr("jarvis_hub.classifier.classify", lambda *a: pytest.fail("unexpected LLM"))
    assert record() == 0
    data = (tmp_path / "feedback.json").read_text()
    assert "example42" not in data and "coding" in data
    monkeypatch.delenv("JARVIS_HUB_LLM_URL")
    assert before < score().score <= before + 10
    assert score(use_feedback=False).score == before and score("compare books").score == unrelated
    capsys.readouterr()
    assert main(["feedback", "show"]) == 0
    assert json.loads(capsys.readouterr().out)["freebuff"]["coding"]["helpful"] == 1
    monkeypatch.setattr("jarvis_hub.router.default_probes", lambda: READY)
    assert "local feedback" in call_tool("platform_recommend", {"task": "write code"})["content"][0]["text"]


def test_repeated_choices_can_change_a_close_ranking():
    assert recommend("implement code", probes=READY).best.profile.id == "claude_code_fcc"
    for _ in range(10):
        assert record() == 0
        assert record(outcome="unhelpful", platform="claude_code_fcc") == 0
    assert recommend("implement code", probes=READY, profiles=_PROFILES).best.profile.id == "freebuff"
    assert 85 < score(profiles=_PROFILES).score <= 95


def test_unavailable_and_sensitive_scores_stay_unchanged():
    down = {"freebuff": lambda: False}
    before = (score(probes=down).score, score("confidential code").score)
    assert record() == 0
    assert (score(probes=down).score, score("confidential code").score) == before


def test_private_feedback_is_refused(tmp_path):
    assert record("write confidential code") != 0
    assert not (tmp_path / "feedback.json").exists()


def test_invalid_feedback_does_not_break_routing_or_get_overwritten(tmp_path):
    path = tmp_path / "feedback.json"
    path.write_text('{"freebuff": [1]}')
    assert score().score == 85
    assert record() != 0
    assert main(["feedback", "clear"]) != 0
    assert path.read_text() == '{"freebuff": [1]}'
    assert main(["feedback", "clear", "--yes"]) == 0
    assert not path.exists()
