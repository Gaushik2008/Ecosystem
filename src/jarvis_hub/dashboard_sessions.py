"""Ephemeral shared sessions. No launch authority, disk persistence or replay."""
from __future__ import annotations

import copy
import threading
import uuid
from datetime import datetime, timezone

from jarvis_hub import dashboard_chat, memory, planner, preferences

MAX_SESSIONS = 16
MAX_TURNS = 12


class SessionError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Sessions:
    def __init__(self):
        self._lock = threading.Lock()
        self._sessions = {}
        self._active = None
        self._stop = None
        self._closed = False
        self._active_tasks = set()

    def mark_task(self, task_id, active):
        with self._lock:
            if active:
                self._active_tasks.add(task_id)
            else:
                self._active_tasks.discard(task_id)

    def create(self, temporary=False):
        if type(temporary) is not bool:
            raise SessionError(400, "Temporary must be true or false.")
        with self._lock:
            if self._closed or len(self._sessions) >= MAX_SESSIONS:
                raise SessionError(409, "Session limit reached. Delete an inactive session.")
            sid = str(uuid.uuid4())
            self._sessions[sid] = {"id": sid, "created_at": _now(), "turns": [],
                                    "task_ids": [], "temporary": temporary}
            return copy.deepcopy(self._sessions[sid])

    def _get(self, sid):
        if sid not in self._sessions:
            raise SessionError(404, "Session not found.")
        return self._sessions[sid]

    def is_temporary(self, sid):
        with self._lock:
            return bool(self._get(sid).get("temporary"))

    def list(self):
        with self._lock:
            return [{"id": row["id"], "created_at": row["created_at"],
                     "turn_count": len(row["turns"]), "task_count": len(row["task_ids"]) + len(row.get("tool_run_ids", [])),
                     "title": " ".join(row["turns"][0]["input"].split())[:80] if row["turns"] else row.get("task_title", "New conversation"),
                     "state": row["turns"][-1]["state"] if row["turns"] else "idle"}
                    for row in reversed(list(self._sessions.values()))
                    if not row.get("temporary")]

    def get(self, sid):
        with self._lock:
            return copy.deepcopy(self._get(sid))

    def has(self, sid):
        with self._lock:
            return sid in self._sessions and not self._closed

    def note_task_request(self, sid, title):
        """Retain only the first request title, without feeding it to chat."""
        with self._lock:
            row = self._get(sid)
            if self._closed:
                raise SessionError(503, "Sessions are closing.")
            row.setdefault("task_title", " ".join(title.split())[:80])

    def attach_task(self, sid, task_id, *, reserve=False):
        if str(uuid.UUID(task_id)) != task_id:
            raise SessionError(400, "Invalid task identifier.")
        with self._lock:
            row = self._get(sid)
            if self._closed:
                raise SessionError(503, "Sessions are closing.")
            if task_id not in row["task_ids"]:
                row["task_ids"].append(task_id)
            if reserve:
                self._active_tasks.add(task_id)
            return copy.deepcopy(row)

    def attach_tool_run(self, sid, run_id):
        with self._lock:
            row = self._get(sid)
            if self._closed:
                raise SessionError(503, "Sessions are closing.")
            row.setdefault("tool_run_ids", []).append(run_id)
            self._active_tasks.add(run_id)

    def delete(self, sid):
        with self._lock:
            row = self._get(sid)
            if self._active == sid:
                raise SessionError(409, "Stop and wait for the active request before deleting.")
            if any(task_id in self._active_tasks for task_id in row["task_ids"] + row.get("tool_run_ids", [])):
                raise SessionError(409, "Stop or wait for linked tasks before deleting.")
            del self._sessions[sid]

    def stop(self, sid, turn_id):
        with self._lock:
            row = self._get(sid)
            if self._active != sid or row["turns"][-1]["id"] != turn_id:
                raise SessionError(409, "This request is no longer active.")
            self._stop.set()
            row["turns"][-1]["state"] = "stopping"
            return copy.deepcopy(row)

    def submit(self, sid, text, mode, specialist=None, use_memory=False):
        if (not isinstance(text, str) or not text.strip() or len(text) > dashboard_chat.MAX_PROMPT
                or any(not c.isprintable() and c not in "\n\t" for c in text)
                or mode not in ("chat", "plan")):
            raise SessionError(400, "Enter 1–4096 characters and choose chat or plan.")
        if type(use_memory) is not bool or (use_memory and mode != "chat"):
            raise SessionError(400, "Memory recall is only available for local chat.")
        text = text.strip()
        prompt = text
        if specialist is not None:
            if mode != "chat":
                raise SessionError(400, "Specialists are only available in local chat.")
            from jarvis_hub import agency
            try:
                prompt = agency.compose(specialist, text)
            except ValueError as exc:
                raise SessionError(400, str(exc)) from None
        memory_ids = []
        if use_memory:
            try:
                project = preferences.load()["project"]
                reference, memory_ids = memory.recall_for_chat(text, project)
                prompt += reference
            except Exception:
                raise SessionError(503, "Saved memory is unavailable. Disable recall or check local storage.") from None
        # Preview plans are synchronous, deterministic and cannot launch.
        preview = None
        if mode == "plan":
            try:
                preview = planner.plan(" ".join(text.split()))
            except ValueError as exc:
                raise SessionError(400, str(exc)) from None
        with self._lock:
            row = self._get(sid)
            if self._closed or self._active == sid or (mode == "chat" and self._active is not None):
                raise SessionError(409, "A local model request is already active.")
            if len(row["turns"]) >= MAX_TURNS:
                raise SessionError(409, "Conversation limit reached. Start a new session.")
            turn = {"id": str(uuid.uuid4()), "input": text, "mode": mode,
                    "state": "succeeded" if preview is not None else "running",
                    "created_at": _now(), "output": "", "error": None, "model": None}
            if specialist is not None:
                turn["specialist"] = specialist
            if use_memory:
                turn["memory_ids"] = memory_ids
                turn["memory_project"] = project
            temporary = bool(row.get("temporary"))
            if preview is not None:
                turn["plan"] = preview
                row["turns"].append(turn)
                return copy.deepcopy(row)
            context = []
            remaining = dashboard_chat.MAX_CONTEXT - len(prompt)
            for old in reversed(row["turns"]):
                # Recalled facts must not leak into later turns through model
                # output after recall is disabled or the active project changes.
                if old["mode"] != "chat" or old["state"] != "succeeded" or "memory_ids" in old:
                    continue
                cost = len(old["input"]) + len(old["output"])
                if cost > remaining:
                    break
                remaining -= cost
                context[0:0] = [{"role": "user", "content": old["input"]},
                                {"role": "assistant", "content": old["output"]}]
            context.append({"role": "user", "content": prompt})
            row["turns"].append(turn)
            stop = threading.Event()
            self._stop = stop
            self._active = sid
            try:
                threading.Thread(target=self._run, args=(turn, context, stop, temporary), daemon=True).start()
            except RuntimeError:
                row["turns"].pop()
                self._active = self._stop = None
                raise SessionError(503, "Unable to start the local model request.") from None
            return copy.deepcopy(row)

    def _maybe_extract(self, turn, temporary):
        """Opt-in local memory extraction from the user's own successful message."""
        if temporary:
            return
        try:
            if not preferences.memory_extraction():
                return
            project = preferences.load()["project"]
            scope = "project" if project else "global"
            result = memory.extract_memories(
                turn.get("input", ""), scope=scope, project=project,
                opt_in=True, persist=True, source="user",
                provenance=f"conversation:{turn['id']}",
            )
            with self._lock:
                turn["memory_stored"] = int(result.get("stored", 0))
                if result.get("skipped_conflicts"):
                    turn["memory_conflicts"] = int(result["skipped_conflicts"])
        except Exception:
            pass

    def _run(self, turn, context, stop, temporary=False):
        def emit(piece):
            with self._lock:
                if not stop.is_set():
                    turn["output"] += piece

        model = None
        error = None
        try:
            model = dashboard_chat.stream_reply(context, emit, stop)
        except Exception:
            # Do not reflect arbitrary upstream error strings, URLs or prompt
            # fragments to clients. The model/settings page offers diagnostics.
            error = "Local response failed. Check the Ollama service and selected model."
        finally:
            with self._lock:
                turn["model"] = model
                turn["error"] = None if stop.is_set() else error
            if not stop.is_set() and not error:
                self._maybe_extract(turn, temporary)
            with self._lock:
                turn["state"] = "cancelled" if stop.is_set() else "failed" if error else "succeeded"
                self._active = self._stop = None

    def close(self):
        with self._lock:
            self._closed = True
            if self._stop is not None:
                self._stop.set()
