import pytest

from jarvis_hub import model_router as mr, nim

PRIVATE = [
    "my password is hunter2", "summarise my WhatsApp chat with Priya", "reply to this email from my manager",
    "call me on +91 98765 43210", "what is in ~/Documents/tax-2026.pdf", "my salary is 12 lakh, how much tax",
    "I was diagnosed with asthma, what medication helps", "review our private repository's auth code",
    "what do you remember about me", "here is my api key sk-abcdefghijklmnop1234", "explain this confidential NDA clause",
    "my Aadhaar is 1234 5678 9012", "contact me at someone@example.com",
]
PUBLIC = [
    "What is the time complexity of binary search?", "Explain TCP three-way handshake.", "Solve 12 * 17.",
    "Write a Python function that reverses a list.", "What is photosynthesis?", "Difference between a mutex and a semaphore?",
]


@pytest.mark.parametrize("text", PRIVATE)
def test_private_text_never_qualifies_for_cloud(text, monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "x" * 20)
    mr.save(cloud=True, providers={"nvidia": True})
    assert mr.classify(text)["label"] in ("PRIVATE", "MIXED")
    decision = mr.route(text)
    assert decision["local"] is True and decision["provider"] == "ollama"
    assert not mr.cloud_allowed(text, "nvidia", "nvidia/nemotron-3.5-lightning-30b-a3b")


@pytest.mark.parametrize("text", PUBLIC)
def test_public_text_is_local_until_cloud_provider_key_and_confirmed_model_are_all_present(text, monkeypatch):
    assert mr.classify(text)["label"] == "PUBLIC"
    assert mr.route(text)["local"] is True and mr.settings()["cloud"] is False  # the default
    mr.save(cloud=True)
    assert mr.route(text)["local"] is True  # no provider switched on
    mr.save(providers={"nvidia": True, "groq": True})
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "x" * 20)
    assert mr.route(text)["local"] is True  # nvidia has no key; groq's ids are not confirmed
    monkeypatch.setenv("NVIDIA_API_KEY", "x" * 20)
    fast, deep = mr.route(text, "fast"), mr.route(text, "deep")
    assert (fast["local"], fast["model"]) == (False, "nvidia/nemotron-3.5-lightning-30b-a3b")
    assert deep["model"] == "nvidia/nemotron-3.5-super-vl-120b-a12b" and deep["fallback"]["local"] is True
    assert mr.route(text, screenshot=True)["local"] is True and mr.route(text, memory=True)["local"] is True


def test_unclear_and_empty_text_stays_local(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "x" * 20)
    mr.save(cloud=True, providers={"nvidia": True})
    for text in ("", "   ", "I am not sure what to do about this", "what should we do about our plan"):
        assert mr.classify(text)["label"] == "UNKNOWN" and mr.route(text)["local"] is True
    assert mr.classify("x" * 500 + " ping someone@example.com")["label"] == "MIXED"
    with pytest.raises(ValueError):
        mr.save(providers={"evil": True})
    with pytest.raises(ValueError):
        mr.save(cloud="yes")


def test_identity_comes_from_the_running_configuration(monkeypatch):
    for q in ("Which model are you using?", "What is your model?", "Are you using Qwen?", "Are you online?",
              "Are you using cloud AI?", "Who developed you?", "Are you running locally?", "Which voice are you using?"):
        assert mr.asks_identity(q), q
    for q in ("What is the time?", "Explain the OSI model.", "Which sorting algorithm is fastest?"):
        assert not mr.asks_identity(q), q
    monkeypatch.setattr(mr, "_local_model", lambda: "some-model:1b")
    who = mr.identity()
    assert who["model"] == "some-model:1b" and who["local"] is True and who["provider"] == "Ollama"
    assert "some-model:1b through Ollama, locally on your laptop" in who["sentence"] and "not being sent to the cloud" in who["sentence"]
    monkeypatch.setattr(mr, "_local_model", lambda: None)
    assert "No local model is selected" in mr.identity()["sentence"]


def test_explicit_nim_chat_refuses_anything_not_public(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "x" * 20)
    assert nim.chat("summarise my WhatsApp chat with Priya", approve=True, model="nvidia/nemotron-3.5-lightning-30b-a3b").error_code == "not_public_refused"
