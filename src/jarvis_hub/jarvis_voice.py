"""Voice lifecycle controller; audio adapters must honor cancellation.

Existing five states keep their original names and transitions. The additional states model
push-to-talk/user speech, queued processing, interruptions, waiting and recovery explicitly so a
client can render an honest status without guessing. Every state change that invalidates pending
work advances the generation token.
"""
from enum import Enum
from threading import RLock


class State(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    PROCESSING = "processing"
    SPEAKING = "speaking"
    MUTED = "muted"
    USER_SPEAKING = "user_speaking"
    INTERRUPTED = "interrupted"
    WAITING = "waiting"
    DO_NOT_DISTURB = "do_not_disturb"
    ERROR_RECOVERY = "error_recovery"


class VoiceSession:
    def __init__(self):
        self._lock = RLock()
        self._state = State.IDLE
        self._generation = 0
        self._error = None

    @property
    def state(self):
        with self._lock:
            return self._state

    @property
    def error_detail(self):
        with self._lock:
            return self._error

    def _valid(self, token):
        return token == self._generation

    def wake(self):
        with self._lock:
            if self._state != State.IDLE:
                return None
            self._generation += 1
            self._state = State.LISTENING
            return self._generation

    def speech_started(self, token):
        """The local VAD heard the user begin speaking after wake/listening."""
        with self._lock:
            if not self._valid(token) or self._state != State.LISTENING:
                return False
            self._state = State.USER_SPEAKING
            return True

    def speech_ended(self, token):
        """The user paused; the clip is still waiting for its final transcript."""
        with self._lock:
            if not self._valid(token) or self._state != State.USER_SPEAKING:
                return False
            self._state = State.LISTENING
            return True

    def transcript(self, token, text):
        with self._lock:
            if not self._valid(token) or self._state not in (State.LISTENING, State.USER_SPEAKING):
                return False
            if not isinstance(text, str) or not text.strip():
                self._state = State.IDLE
                return False
            self._state = State.THINKING
            return True

    def processing(self, token):
        with self._lock:
            if not self._valid(token) or self._state != State.THINKING:
                return False
            self._state = State.PROCESSING
            return True

    def wait(self, token):
        """A queued local model/voice resource is busy; no audio or work has been discarded."""
        with self._lock:
            if not self._valid(token) or self._state not in (State.THINKING, State.PROCESSING):
                return False
            self._state = State.WAITING
            return True

    def resume(self, token):
        with self._lock:
            if not self._valid(token) or self._state != State.WAITING:
                return False
            self._state = State.PROCESSING
            return True

    def speak(self, token):
        with self._lock:
            if not self._valid(token) or self._state not in (State.THINKING, State.PROCESSING):
                return False
            self._state = State.SPEAKING
            return True

    def interrupt(self, token=None):
        """Barge-in: stop the current turn, keep no stale callback valid."""
        with self._lock:
            if token is not None and not self._valid(token):
                return False
            if self._state not in (State.LISTENING, State.USER_SPEAKING, State.THINKING,
                                   State.PROCESSING, State.WAITING, State.SPEAKING):
                return False
            self._generation += 1
            self._state = State.INTERRUPTED
            return True

    def finish(self, token=None):
        with self._lock:
            # An interrupted turn may be cleaned up by the turn that owned it before the next wake.
            if token is not None and not self._valid(token) and self._state != State.INTERRUPTED:
                return False
            if self._state not in (State.SPEAKING, State.THINKING, State.PROCESSING, State.WAITING,
                                   State.LISTENING, State.USER_SPEAKING, State.INTERRUPTED):
                return False
            self._generation += 1
            self._state = State.IDLE
            return True

    def stop(self, mute=False):
        """Invalidate pending callbacks; caller must also stop physical audio."""
        with self._lock:
            self._generation += 1
            self._error = None
            if mute or self._state == State.MUTED:
                self._state = State.MUTED
            else:
                self._state = State.IDLE

    def unmute(self):
        with self._lock:
            if self._state == State.MUTED:
                self._state = State.IDLE

    def set_do_not_disturb(self, enabled=True):
        """Explicit user boundary: no wake, no spoken barging. Clearing it starts fresh."""
        if type(enabled) is not bool:
            raise ValueError("Do-not-disturb must be true or false.")
        with self._lock:
            if enabled:
                if self._state == State.MUTED:
                    return False
                self._generation += 1
                self._state = State.DO_NOT_DISTURB
                return True
            if self._state != State.DO_NOT_DISTURB:
                return False
            self._generation += 1
            self._state = State.IDLE
            return True

    def error(self, token, detail="Voice turn failed."):
        with self._lock:
            if token is not None and not self._valid(token):
                return False
            if self._state not in (State.LISTENING, State.USER_SPEAKING, State.THINKING,
                                   State.PROCESSING, State.WAITING, State.SPEAKING):
                return False
            self._generation += 1
            self._state = State.ERROR_RECOVERY
            self._error = str(detail)[:160]
            return True

    def recover(self):
        with self._lock:
            if self._state != State.ERROR_RECOVERY:
                return False
            self._generation += 1
            self._state = State.IDLE
            self._error = None
            return True

    def snapshot(self):
        with self._lock:
            return {"state": self._state.value, "generation": self._generation, "error": self._error}
