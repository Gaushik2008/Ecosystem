"""Unified voice ownership and microphone coordination between JARVIS and EMO.

All voice/microphone state lives here so JARVIS dashboard, EMO desktop client and any
other surface share a single authoritative microphone owner. Only one surface may hold
the microphone at a time; a manual microphone click always takes priority over passive
wake-word listening.

State machine:

  IDLE             - no microphone activity
  WAKE_LISTENING   - passive wake-word listening (local only)
  COMMAND_LISTENING - active push-to-talk / command capture
  TRANSCRIBING     - audio captured, being transcribed
  THINKING         - model generating a reply
  SPEAKING         - audio playback in progress
  INTERRUPTING     - barge-in / stop requested
  MUTED            - microphone disabled by user
  ERROR            - microphone or voice error

Ownership is recorded in the execution database so every surface (dashboard, EMO, CLI)
sees the same state. A surface that goes away releases the microphone automatically.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from jarvis_hub import db, hq_store

MIC_DOC = "voice-mic-ownership-v1"

# States in priority order for preemption: higher wins.
_STATE_PRIORITY = {
    "IDLE": 0,
    "WAKE_LISTENING": 1,
    "COMMAND_LISTENING": 2,
    "TRANSCRIBING": 3,
    "THINKING": 4,
    "SPEAKING": 5,
    "INTERRUPTING": 6,
    "MUTED": 7,
    "ERROR": 8,
}

VALID_STATES = frozenset(_STATE_PRIORITY)


@dataclass
class MicState:
    state: str = "IDLE"
    owner: Optional[str] = None          # surface id that owns the mic
    session: Optional[str] = None        # conversation/session id
    acquired_at: float = 0.0
    updated_at: float = 0.0
    reason: Optional[str] = None
    sequence: int = 0                    # monotonically increasing per owner


class MicrophoneCoordinator:
    """Singleton coordinator for microphone ownership across JARVIS and EMO.

    All transitions go through :meth:`acquire` / :meth:`release` / :meth:`transition`.
    The state is persisted in the execution database so a surface crash does not leave
    the microphone permanently owned.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sequence = 0
        self._listeners: list[callable] = []

    # ------------------------------------------------------------------ internal

    def _read_state(self, conn) -> tuple[dict, int]:
        data, version = hq_store._doc(conn, MIC_DOC)
        if not data or not isinstance(data, dict):
            data = {}
            version = 0
        return data, version or 0

    def _write_state(self, conn, data: dict, version: int) -> None:
        hq_store._put_doc(conn, MIC_DOC, data, version + 1)

    def _emit(self, state: MicState) -> None:
        for listener in list(self._listeners):
            try:
                listener(state)
            except Exception:
                pass  # a listener must never break coordination

    # ------------------------------------------------------------------ public API

    def add_listener(self, listener: callable) -> None:
        """Register a callback invoked on every state change."""
        with self._lock:
            self._listeners.append(listener)

    def remove_listener(self, listener: callable) -> None:
        with self._lock:
            if listener in self._listeners:
                self._listeners.remove(listener)

    def acquire(
        self,
        owner: str,
        state: str = "COMMAND_LISTENING",
        session: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> MicState:
        """Take microphone ownership for ``owner``.

        A manual click always preempts passive wake listening. Returns the new
        :class:`MicState`.
        """
        if state not in VALID_STATES:
            raise ValueError(f"Invalid microphone state: {state}")
        with self._lock:
            self._sequence += 1
            seq = self._sequence
            now = time.monotonic()
            with db.connect() as conn, db.transaction(conn):
                data, version = self._read_state(conn)
                current_owner = data.get("owner")
                current_state = data.get("state", "IDLE")
                current_seq = data.get("sequence", 0)

                # A manual command click preempts passive wake listening.
                preempt = (
                    state == "COMMAND_LISTENING"
                    and current_state == "WAKE_LISTENING"
                    and current_owner is not None
                    and current_owner != owner
                )
                # Same owner re-acquiring keeps its sequence.
                keep_seq = current_owner == owner

                if not preempt and current_owner is not None and current_owner != owner:
                    # Another surface owns the mic. Only a higher-priority state
                    # (INTERRUPTING, MUTED, ERROR) can preempt it.
                    if _STATE_PRIORITY[state] <= _STATE_PRIORITY.get(current_state, 0):
                        return MicState(
                            state=current_state,
                            owner=current_owner,
                            session=data.get("session"),
                            acquired_at=data.get("acquired_at", now),
                            updated_at=now,
                            reason=data.get("reason") or "owned by another surface",
                            sequence=current_seq,
                        )

                data["owner"] = owner
                data["state"] = state
                data["session"] = session
                data["acquired_at"] = now
                data["updated_at"] = now
                data["reason"] = reason or ""
                data["sequence"] = seq if not keep_seq else current_seq
                self._write_state(conn, data, version)

            mic = MicState(
                state=state,
                owner=owner,
                session=session,
                acquired_at=now,
                updated_at=now,
                reason=reason or "",
                sequence=seq if not keep_seq else current_seq,
            )
            self._emit(mic)
            return mic

    def release(self, owner: str) -> Optional[MicState]:
        """Release microphone ownership held by ``owner``.

        Returns the new state (IDLE with no owner) or None if the owner did not
        hold the mic.
        """
        with self._lock:
            self._sequence += 1
            seq = self._sequence
            now = time.monotonic()
            with db.connect() as conn, db.transaction(conn):
                data, version = self._read_state(conn)
                if data.get("owner") != owner:
                    return None
                data["owner"] = None
                data["state"] = "IDLE"
                data["session"] = None
                data["updated_at"] = now
                data["reason"] = "released"
                data["sequence"] = seq
                self._write_state(conn, data, version)

            mic = MicState(
                state="IDLE",
                owner=None,
                session=None,
                acquired_at=now,
                updated_at=now,
                reason="released",
                sequence=seq,
            )
            self._emit(mic)
            return mic

    def transition(self, owner: str, state: str, session: Optional[str] = None,
                   reason: Optional[str] = None) -> MicState:
        """Transition the current owner's microphone to a new state.

        Only the current owner may transition. Returns the new :class:`MicState`.
        """
        if state not in VALID_STATES:
            raise ValueError(f"Invalid microphone state: {state}")
        with self._lock:
            self._sequence += 1
            seq = self._sequence
            now = time.monotonic()
            with db.connect() as conn, db.transaction(conn):
                data, version = self._read_state(conn)
                if data.get("owner") != owner:
                    # Not the owner: report current state without changing.
                    return MicState(
                        state=data.get("state", "IDLE"),
                        owner=data.get("owner"),
                        session=data.get("session"),
                        acquired_at=data.get("acquired_at", now),
                        updated_at=now,
                        reason=data.get("reason") or "not the owner",
                        sequence=data.get("sequence", 0),
                    )
                data["state"] = state
                data["session"] = session if session is not None else data.get("session")
                data["updated_at"] = now
                data["reason"] = reason or data.get("reason") or ""
                data["sequence"] = seq
                self._write_state(conn, data, version)

            mic = MicState(
                state=state,
                owner=owner,
                session=data.get("session"),
                acquired_at=data.get("acquired_at", now),
                updated_at=now,
                reason=data.get("reason") or "",
                sequence=seq,
            )
            self._emit(mic)
            return mic

    def get_state(self) -> MicState:
        """Return the current microphone state without changing ownership."""
        with self._lock:
            with db.connect() as conn:
                data, version = self._read_state(conn)
            return MicState(
                state=data.get("state", "IDLE"),
                owner=data.get("owner"),
                session=data.get("session"),
                acquired_at=data.get("acquired_at", 0.0),
                updated_at=data.get("updated_at", 0.0),
                reason=data.get("reason") or "",
                sequence=data.get("sequence", 0),
            )

    def is_owner(self, owner: str) -> bool:
        """True if ``owner`` currently holds the microphone."""
        with self._lock:
            with db.connect() as conn:
                data, version = self._read_state(conn)
            return data.get("owner") == owner

    def clear_stale(self, owner: str, max_idle_seconds: float = 300.0) -> Optional[MicState]:
        """Release ownership if ``owner`` has held the mic too long without activity.

        Used on surface exit / pagehide to avoid a permanently stuck microphone.
        """
        with self._lock:
            now = time.monotonic()
            with db.connect() as conn, db.transaction(conn):
                data, version = self._read_state(conn)
                if data.get("owner") != owner:
                    return None
                updated = data.get("updated_at", now)
                if now - updated < max_idle_seconds:
                    return MicState(
                        state=data.get("state", "IDLE"),
                        owner=data.get("owner"),
                        session=data.get("session"),
                        acquired_at=data.get("acquired_at", now),
                        updated_at=updated,
                        reason=data.get("reason") or "",
                        sequence=data.get("sequence", 0),
                    )
                # Release inline to avoid re-acquiring self._lock (deadlock).
                self._sequence += 1
                seq = self._sequence
                now = time.monotonic()
                data["owner"] = None
                data["state"] = "IDLE"
                data["session"] = None
                data["updated_at"] = now
                data["reason"] = "released (stale)"
                data["sequence"] = seq
                self._write_state(conn, data, version)

                mic = MicState(
                    state="IDLE",
                    owner=None,
                    session=None,
                    acquired_at=now,
                    updated_at=now,
                    reason="released (stale)",
                    sequence=seq,
                )
                self._emit(mic)
                return mic


# ---------------------------------------------------------------------------
# Module-level singleton
# ------------------------------------------------------------------

_coordinator: Optional[MicrophoneCoordinator] = None
_coordinator_lock = threading.Lock()


def coordinator() -> MicrophoneCoordinator:
    """Return the singleton microphone coordinator."""
    global _coordinator
    with _coordinator_lock:
        if _coordinator is None:
            _coordinator = MicrophoneCoordinator()
        return _coordinator


def reset_coordinator() -> None:
    """For tests: clear the singleton."""
    global _coordinator
    with _coordinator_lock:
        _coordinator = None


__all__ = [
    "MicState",
    "MicrophoneCoordinator",
    "VALID_STATES",
    "coordinator",
    "reset_coordinator",
]
