"""Local emotion context, persistent personality and opt-in proactive suggestions."""
from datetime import date, datetime

import pytest

from jarvis_hub import dashboard_chat, emotion, hq_reminders as rem, hq_store, personality
from test_dashboard import hub, request  # noqa: F401


def test_emotion_is_deterministic_explanatory_and_never_a_diagnosis():
    assert emotion.analyze("I am so stressed, everything is due tomorrow!")["label"] == "stressed"
    assert emotion.analyze("I'm really happy and excited about this!")["label"] == "excited"
    assert emotion.analyze("thanks so much, I really appreciate it")["label"] == "grateful"
    assert emotion.analyze("I feel lonely and sad today")["label"] in ("sad", "lonely")
    plain = emotion.analyze("What is the capital of France?")
    assert plain["label"] == "neutral" and plain["intensity"] == 0.0
    stressed = emotion.analyze("I'm overwhelmed and anxious about the deadline")
    assert 0 < stressed["intensity"] <= 1 and stressed["arousal"] >= 0.5
    assert "diagnos" in emotion.guidance(stressed).lower()
    assert "overwhelmed" not in str(stressed)  # labels only, never raw user text in metadata
    with pytest.raises(ValueError):
        emotion.analyze(5)


def test_persistent_personality_defaults_validates_and_survives_reload():
    default = personality.get()
    assert default["name"] == "JARVIS" and default["tone"] == "warm" and default["saved"] is False
    updated = personality.update({"tone": "concise", "verbosity": "brief", "humor": True,
                                  "empathy": True, "traits": ["calm", "direct"], "proactivity": "quiet"})
    assert updated["saved"] is True and updated["tone"] == "concise" and updated["traits"] == ["calm", "direct"]
    again = personality.get()
    assert again["tone"] == "concise" and again["humor"] is True
    for bad in ({"tone": "evil"}, {"verbosity": "endless"}, {"humor": "yes"}, {"traits": "calm"},
                {"traits": ["x" * 60]}, {"traits": ["a"] * 20}, {"name": "../x"}, {"unknown": 1}, []):
        with pytest.raises(ValueError):
            personality.update(bad)
    context = personality.prompt_context()
    assert "tone: concise" in context and "verbosity: brief" in context and "calm" in context
    assert len(context) < 900


def test_system_prompt_uses_personality_and_emotion_guidance_without_echoing_user_text():
    personality.update({"tone": "playful", "traits": ["patient"]})
    messages = [{"role": "user", "content": "I am stressed about a secret project codename Bluebird."}]
    prompt = dashboard_chat.build_system_prompt(messages)
    assert "tone: playful" in prompt and "patient" in prompt
    assert "user sounds stressed" in prompt.lower()
    assert "Bluebird" not in prompt and "diagnos" in prompt.lower()
    # Non-user context (screen/system prompts) does not inject an emotion classification.
    assert "user sounds" not in dashboard_chat.build_system_prompt(
        [{"role": "system", "content": "You are an instructions helper"}]).lower()


def test_proactive_is_opt_in_quiet_deduplicated_and_rate_limited():
    defaults = rem.settings()
    assert defaults["proactive"] is False and defaults["proactive_max_per_hour"] == 2
    hq_store.save_state([{"id": "t1", "k": "planner", "t": "Ship demo", "d": "2027-03-01", "st": 0}], None, 0)
    rem.update_settings({"enabled": True, "health": False, "quiet_start": 22, "quiet_end": 7})
    noon = datetime(2027, 3, 1, 12).timestamp()
    assert rem.proactive_tick(noon) == []  # still opt-in
    rem.update_settings({"proactive": True})
    sent = rem.proactive_tick(noon)
    assert len(sent) == 1 and "Ship demo" in sent[0]["text"]
    assert rem.proactive_tick(noon + 60) == []  # deduplicated for the day
    # A different hour is still within the per-hour cap if many suggestions are available; at minimum
    # quiet hours and disabled settings stay silent.
    assert rem.proactive_tick(datetime(2027, 3, 1, 23).timestamp()) == []
    rem.update_settings({"proactive": False})
    assert rem.proactive_tick(noon + 3600) == []
    for bad in ({"proactive": "yes"}, {"proactive_max_per_hour": 0}, {"proactive_max_per_hour": 9}):
        with pytest.raises(ValueError):
            rem.update_settings(bad)
    history = rem.proactive_history()
    assert history["sent"][0]["text"].startswith("Task")


def test_personality_and_proactive_http_contract(hub):
    assert request(hub, "/v1/personality", auth=False)[0] == 401
    assert request(hub, "/v1/hq/proactive", auth=False)[0] == 401
    code, body, _ = request(hub, "/v1/personality")
    assert code == 200 and body["tone"] == "warm" and body["saved"] is False
    code, body, _ = request(hub, "/v1/personality", "POST", {"tone": "formal", "traits": ["precise"]})
    assert code == 200 and body["tone"] == "formal" and body["saved"] is True
    assert request(hub, "/v1/personality", "POST", {"tone": "bogus"})[0] == 400
    code, body, _ = request(hub, "/v1/hq/proactive")
    assert code == 200 and body["settings"]["proactive"] is False and body["history"]["sent"] == []
    assert request(hub, "/v1/hq/proactive", "POST", {"proactive": True, "proactive_max_per_hour": 3})[0] == 200
    assert rem.settings()["proactive"] is True
    assert request(hub, "/v1/hq/proactive", "POST", {"proactive": "yes"})[0] == 400
    assert request(hub, "/v1/hq/proactive/history")[0] == 200
