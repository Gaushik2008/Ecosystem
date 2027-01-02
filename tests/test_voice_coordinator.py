"""Tests for the unified voice/microphone coordinator between JARVIS and EMO."""
from jarvis_hub import db, hq_store
from jarvis_hub.voice_coordinator import coordinator, MicState, reset_coordinator


def test_acquire_and_release_microphone():
    reset_coordinator()
    c = coordinator()

    # EMO acquires the mic for wake listening
    mic = c.acquire("emo-desktop", "WAKE_LISTENING", session="s1", reason="wake word on")
    assert mic.state == "WAKE_LISTENING"
    assert mic.owner == "emo-desktop"
    assert mic.session == "s1"
    assert mic.reason == "wake word on"
    assert mic.sequence == 1

    # State is observable
    gs = c.get_state()
    assert gs.state == "WAKE_LISTENING"
    assert gs.owner == "emo-desktop"

    # EMO transitions to command listening on manual click
    mic = c.transition("emo-desktop", "COMMAND_LISTENING", session="s1", reason="manual click")
    assert mic.state == "COMMAND_LISTENING"
    assert mic.sequence == 2

    # JARVIS cannot preempt EMO's command listening with the same or lower priority
    blocked = c.acquire("jarvis-dashboard", "COMMAND_LISTENING", session="s2")
    assert blocked.owner == "emo-desktop"
    assert blocked.state == "COMMAND_LISTENING"
    assert blocked.reason == "manual click"

    # JARVIS can preempt with INTERRUPTING (barge-in)
    interrupted = c.acquire("jarvis-dashboard", "INTERRUPTING", session="s2", reason="barge in")
    assert interrupted.owner == "jarvis-dashboard"
    assert interrupted.state == "INTERRUPTING"

    # JARVIS releases, mic returns to IDLE
    released = c.release("jarvis-dashboard")
    assert released.state == "IDLE"
    assert released.owner is None

    gs = c.get_state()
    assert gs.state == "IDLE"
    assert gs.owner is None


def test_same_owner_reacquire_keeps_sequence():
    reset_coordinator()
    c = coordinator()

    mic = c.acquire("emo-desktop", "WAKE_LISTENING", session="s1")
    first_seq = mic.sequence

    # Same owner transitions increment the sequence but keep the mic sequence
    mic = c.transition("emo-desktop", "COMMAND_LISTENING", session="s1")
    assert mic.sequence == first_seq + 1

    # Same owner re-acquires keeps its mic sequence
    mic = c.acquire("emo-desktop", "SPEAKING", session="s1")
    assert mic.sequence == first_seq + 1


def test_release_non_owner_returns_none():
    reset_coordinator()
    c = coordinator()

    c.acquire("emo-desktop", "WAKE_LISTENING", session="s1")
    assert c.release("jarvis-dashboard") is None


def test_clear_stale_releases_idle_owner():
    reset_coordinator()
    c = coordinator()

    c.acquire("emo-desktop", "WAKE_LISTENING", session="s1")

    # Manually set the updated_at to the past to simulate staleness
    import time
    old = time.monotonic() - 400
    with db.connect() as conn, db.transaction(conn):
        data, version = hq_store._doc(conn, "voice-mic-ownership-v1")
        data["updated_at"] = old
        hq_store._put_doc(conn, "voice-mic-ownership-v1", data, (version or 0) + 1)

    released = c.clear_stale("emo-desktop", max_idle_seconds=300)
    assert released is not None
    assert released.state == "IDLE"
    assert released.owner is None


def test_clear_stale_does_not_release_active_owner():
    reset_coordinator()
    c = coordinator()

    c.acquire("emo-desktop", "WAKE_LISTENING", session="s1")
    # Recently active: should not be released
    released = c.clear_stale("emo-desktop", max_idle_seconds=300)
    assert released is not None
    assert released.state == "WAKE_LISTENING"
    assert released.owner == "emo-desktop"


def test_all_states_valid():
    reset_coordinator()
    c = coordinator()

    for state in ["IDLE", "WAKE_LISTENING", "COMMAND_LISTENING", "TRANSCRIBING",
                  "THINKING", "SPEAKING", "INTERRUPTING", "MUTED", "ERROR"]:
        mic = c.acquire("emo-desktop", state, session="s1")
        assert mic.state == state
        c.release("emo-desktop")

    gs = c.get_state()
    assert gs.state == "IDLE"
