"""One AI inference at a time across JARVIS: chat replies and agent launches share a slot.

Everything that starts inference takes ``slot()`` first: the local chat reply
(``dashboard_sessions``) and every provider launch (``dispatch`` and the background
``worker``). Workflows and voice requests reach the model through those two paths.

- Inside a process, waiters are served first come, first served, so nothing starves.
- Across processes (dashboard, CLI, background worker) an OS file lock in
  ``JARVIS_HUB_HOME`` gives exclusion. The kernel drops it when the holder exits or
  crashes, so a dead holder can never block others.
- A waiter polls its own cancel check and deadline, so cancellation, timeouts and
  shutdown always get out; the slot is released in ``finally``.
- A program launched while the slot is held gets ``JARVIS_HUB_INFERENCE_HELD=1``. If it
  calls back into JARVIS (an agent using the hub's MCP tools), that call is part of the
  same operation and does not wait for its own parent.

shortcut: between processes the lock is polled, so order there is not strictly first
come, first served; upgrade to a broker only if several JARVIS processes queue at once.
"""
from __future__ import annotations

import os
import threading
import time
import uuid
from collections import deque
from contextlib import ExitStack, contextmanager

from jarvis_hub import storage

HELD_ENV = "JARVIS_HUB_INFERENCE_HELD"
POLL = 0.05
_WORDS = {"chat": "a chat reply", "agent": "an agent task"}
_lock = threading.Lock()
_queue: deque = deque()
_active = None


class Cancelled(Exception):
    """The caller cancelled while waiting."""


class Timeout(Exception):
    """The deadline passed while waiting."""


def _path():
    return storage.default_state_dir() / "inference.lock"


def _reason(kind):
    return f"Waiting for the model: {_WORDS.get(kind, 'another request')} is using it."


@contextmanager
def slot(kind: str, label: str = "", *, cancelled=None, timeout: float | None = None, waiting=None):
    """Hold the inference slot. ``waiting(reason)`` is called when the caller has to queue.

    Raises ``Cancelled`` or ``Timeout`` instead of entering the block."""
    global _active
    if os.environ.get(HELD_ENV) == "1":  # launched by the current holder: same operation
        yield
        return
    ticket = {"kind": kind, "label": label[:80], "since": time.time(), "reason": None}
    deadline = None if timeout is None else time.monotonic() + timeout
    with _lock:
        _queue.append(ticket)
    stack = ExitStack()
    try:
        while True:
            if cancelled and cancelled():
                raise Cancelled
            if deadline is not None and time.monotonic() >= deadline:
                raise Timeout
            with _lock:
                holder = _active
                if holder is None and _queue[0] is ticket:
                    try:
                        stack.enter_context(storage.writer_lock(_path()))
                    except storage.LockBusy:
                        holder = {"kind": "other"}  # another JARVIS process holds it
                    else:
                        _queue.popleft()
                        _active = ticket
                        ticket.update(since=time.time(), reason=None)
                        break
                reason = _reason((holder or _queue[0])["kind"])
            if ticket["reason"] != reason:
                ticket["reason"] = reason
                if waiting:
                    waiting(reason)
            time.sleep(POLL)
        yield
    finally:
        with _lock:
            if ticket in _queue:
                _queue.remove(ticket)
            if _active is ticket:
                _active = None
        stack.close()


def status() -> dict:
    """Who holds the slot and who waits, for display. No prompts or paths are included."""
    now = time.time()

    def row(t):
        return {"kind": t["kind"], "label": t["label"], "seconds": round(now - t["since"], 1),
                **({"reason": t["reason"]} if t.get("reason") else {})}

    with _lock:
        active = row(_active) if _active else None
        waiting = [row(t) for t in _queue]
    if active is None:
        try:
            with storage.writer_lock(_path()):
                pass
        except storage.LockBusy:
            active = {"kind": "other", "label": "another JARVIS process", "seconds": None}
        except OSError:
            pass
    return {"version": 1, "limit": 1, "active": active, "waiting": waiting}


def waiting_reason(kind: str):
    """Why a queued request of this kind in this process is waiting, or None."""
    with _lock:
        return next((t["reason"] for t in _queue if t["kind"] == kind and t["reason"]), None)


_leases: dict[str, dict] = {}  # id -> {"done": Event, "deadline": monotonic seconds}


def lease(label: str, *, wait: float = 60, ttl: float = 180, closed=None) -> str | None:
    """Hold the slot for a client that runs its own model (DO.IT's local chat) until ``release``.

    Returns a lease id, or None when the slot stayed busy for ``wait`` seconds. A lease ends by
    itself ``ttl`` seconds after it was taken or last renewed, or at shutdown, so a client that
    crashed cannot block others while a long reply keeps its slot by renewing."""
    lease_id, got, done = uuid.uuid4().hex, threading.Event(), threading.Event()
    stopping = (lambda: done.is_set() or closed.is_set()) if closed is not None else done.is_set

    def hold():
        try:
            with slot("chat", label, cancelled=stopping, timeout=wait):
                got.set()
                entry["deadline"] = time.monotonic() + ttl
                while not done.wait(0.5) and time.monotonic() < entry["deadline"] and not stopping():
                    pass
        except (Cancelled, Timeout):
            pass
        finally:
            done.set()
            _leases.pop(lease_id, None)
            got.set()

    entry = _leases[lease_id] = {"done": done, "deadline": 0.0, "ttl": ttl}
    threading.Thread(target=hold, daemon=True, name="inference-lease").start()
    got.wait(wait + 1)
    if done.is_set() or not got.is_set():
        done.set()
        return None
    return lease_id


def renew(lease_id: str) -> bool:
    """Push a live lease's end ``ttl`` seconds into the future. False when it already ended."""
    entry = _leases.get(lease_id)
    if entry is None or entry["done"].is_set():
        return False
    entry["deadline"] = time.monotonic() + entry["ttl"]
    return True


def release(lease_id: str) -> bool:
    entry = _leases.pop(lease_id, None)
    if entry is not None:
        entry["done"].set()
    return entry is not None
