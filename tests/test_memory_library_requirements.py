"""Regression contracts for the original memory-library requirements (PR #43),
checked against the unified memory architecture that superseded it."""
import subprocess
import time

import pytest

from jarvis_hub import memory, providers
from test_dashboard import create, eventually, fake_ollama, hub, request  # noqa: F401  (fixtures)


def test_capacity_refuses_instead_of_evicting(monkeypatch):
    monkeypatch.setattr(memory, "_MAX_ENTRIES_PER_SCOPE", 3)
    ids = [memory.save_memory(f"Preference number {i} is kept.").memory_id for i in range(3)]
    with pytest.raises(ValueError, match="full"):
        memory.save_memory("One more preference.")
    assert {e.memory_id for e in memory.retrieve_memories(limit=10)} == set(ids)


def test_saved_memory_survives_dashboard_restart(hub):
    code, saved, _ = request(hub, "/v1/memory", "POST", {"content": "Editor is Neovim.", "category": "preference",
                                                          "scope": "global", "project": None})
    assert code == 201
    from jarvis_hub.dashboard import DashboardServer
    from test_dashboard import serving
    with serving(DashboardServer(0)) as second:
        assert request(second, f"/v1/memory/{saved['memory_id']}")[1]["content"] == "Editor is Neovim."


def test_search_finds_saved_memory_and_validates_input(hub):
    memory.save_memory("Deploys go through Vercel previews.")
    memory.save_memory("Lunch is at noon.")
    code, body, _ = request(hub, "/v1/memory/search?q=vercel&limit=30")
    assert code == 200 and [e["content"] for e in body["entries"]] == ["Deploys go through Vercel previews."]
    assert request(hub, "/v1/memory/search?q=x&limit=abc")[0] == 400
    assert request(hub, "/v1/memory/search?q=" + "a" * 300)[0] == 400
    assert request(hub, "/v1/memory/search?q=vercel", auth=False)[0] == 401


def test_delete_removes_memory(hub):
    entry = memory.save_memory("Temporary fact to delete.")
    assert request(hub, f"/v1/memory/{entry.memory_id}", "DELETE")[0] == 200
    assert request(hub, f"/v1/memory/{entry.memory_id}")[0] == 404


@pytest.mark.parametrize("secret", ["nvapi-abcdefghijklmnop1234", "github_pat_abcdefghijklmnopqrstuvwx"])
def test_provider_keys_are_rejected(secret):
    with pytest.raises(ValueError):
        memory.save_memory(f"My key {secret}")


def test_expired_memory_cannot_be_corrected():
    entry = memory.save_memory("Short-lived note.", expires_at=time.time() + 0.2)
    time.sleep(0.3)
    with pytest.raises(ValueError, match="Expired"):
        memory.correct_memory(entry.memory_id, "Corrected note.")


def test_recall_is_opt_in_and_user_authored_only(hub, fake_ollama):
    memory.save_memory("Database choice is SQLite.")
    memory.save_memory("Database choice is MongoDB.", source="model", is_inference=True)
    sid = create(hub)
    path = f"/v1/sessions/{sid}/turns"
    turn = request(hub, path, "POST", {"text": "Which database choice?", "mode": "chat"})[1]["turns"][-1]
    assert not turn.get("memory_ids")
    eventually(hub, sid, {"succeeded"})
    turn = request(hub, path, "POST", {"text": "Which database choice?", "mode": "chat",
                                       "use_memory": True})[1]["turns"][-1]
    assert len(turn["memory_ids"]) == 1
    eventually(hub, sid, {"succeeded"})
    sent = fake_ollama[0][-1]["messages"]
    assert any("SQLite" in m["content"] for m in sent) and not any("MongoDB" in m["content"] for m in sent)


def test_claude_website_readiness_never_contacts_network(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("network probe"))
    assert providers.PROVIDERS["claude_website"].available() is None


def test_supersede_api(hub):
    old = memory.save_memory("Phone is a Redmi.", dedup=False)
    new = memory.save_memory("Phone is a Pixel now.", dedup=False)
    assert request(hub, f"/v1/memory/{old.memory_id}/supersede", "POST", {"by": new.memory_id}, auth=False)[0] == 401
    code, body, _ = request(hub, f"/v1/memory/{old.memory_id}/supersede", "POST", {"by": new.memory_id})
    assert code == 200 and f"superseded-by:{new.memory_id}" in body["tags"]
    assert request(hub, f"/v1/memory/{old.memory_id}/supersede", "POST", {"by": "../x"})[0] == 400
    assert request(hub, f"/v1/memory/{old.memory_id}/supersede", "POST", {"by": "0" * 16})[0] == 404
