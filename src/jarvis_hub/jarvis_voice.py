"""Voice lifecycle controller; audio adapters must honor cancellation."""
from enum import Enum
from threading import RLock

class State(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    MUTED = "muted"

class VoiceSession:
    def __init__(self):
        self._lock = RLock()
        self._state = State.IDLE
        self._generation = 0

    @property
    def state(self):
        with self._lock:
            return self._state

    def wake(self):
        with self._lock:
            if self._state != State.IDLE:
                return None
            self._generation += 1
            self._state = State.LISTENING
            return self._generation

    def transcript(self, token, text):
        with self._lock:
            if token != self._generation or self._state != State.LISTENING:
                return False
            if not isinstance(text, str) or not text.strip():
                self._state = State.IDLE
                return False
            self._state = State.THINKING
            return True

    def speak(self, token):
        with self._lock:
            if token != self._generation or self._state != State.THINKING:
                return False
            self._state = State.SPEAKING
            return True

    def finish(self, token):
        with self._lock:
            if token != self._generation or self._state not in (State.SPEAKING, State.THINKING, State.LISTENING):
                return False
            self._generation += 1
            self._state = State.IDLE
            return True

    def stop(self, mute=False):
        """Invalidate pending callbacks; caller must also stop physical audio."""
        with self._lock:
            self._generation += 1
            if mute or self._state == State.MUTED:
                self._state = State.MUTED
            else:
                self._state = State.IDLE

    def unmute(self):
        with self._lock:
            if self._state == State.MUTED:
                self._state = State.IDLE
