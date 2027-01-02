"""Ephemeral sessions with separate opt-in local recall. No launch authority or replay."""
from __future__ import annotations

import copy
import threading
import time
import uuid
from datetime import datetime, timezone

from jarvis_hub import chat_commands, dashboard_chat, inference, memory, model_router, nebius, planner, preferences

MAX_SESSIONS = 16
MAX_TURNS = 128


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
            if row.get("temporary"):
                raise SessionError(400, "Temporary conversations cannot create persistent task or tool records.")
            row.setdefault("task_title", " ".join(title.split())[:80])

    def attach_task(self, sid, task_id, *, reserve=False):
        if str(uuid.UUID(task_id)) != task_id:
            raise SessionError(400, "Invalid task identifier.")
        with self._lock:
            row = self._get(sid)
            if self._closed:
                raise SessionError(503, "Sessions are closing.")
            if row.get("temporary"):
                raise SessionError(400, "Temporary conversations cannot create persistent task or tool records.")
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
            if row.get("temporary"):
                raise SessionError(400, "Temporary conversations cannot create persistent task or tool records.")
            row.setdefault("tool_run_ids", []).append(run_id)
            self._active_tasks.add(run_id)

    def delete(self, sid):
        with self._lock:
            row = self._get(sid)
            if self._active == sid:
                raise SessionError(409, "Stop and wait for the active request before deleting.")
            if any(task_id in self._active_tasks for task_id in row["task_ids"] + row.get("tool_run_ids", [])):
                raise SessionError(409, "Stop or wait for linked tasks before deleting.")
            if any(t.get("shared_chat") for t in row["turns"]):
                from jarvis_hub import continuity
                continuity.update(sid)
            del self._sessions[sid]

    def stop(self, sid, turn_id):
        with self._lock:
            row = self._get(sid)
            if self._active != sid or row["turns"][-1]["id"] != turn_id:
                raise SessionError(409, "This request is no longer active.")
            self._stop.set()
            row["turns"][-1]["state"] = "stopping"
            return copy.deepcopy(row)

    def submit(self, sid, text, mode, specialist=None, use_memory=False, allow_cloud=False):
        if (not isinstance(text, str) or not text.strip() or len(text) > dashboard_chat.MAX_PROMPT
                or any(not c.isprintable() and c not in "\n\t" for c in text)
                or mode not in ("chat", "plan", "nebius", "nebius_plan", "nebius_stream")):
            raise SessionError(400, "Enter 1–4096 characters and choose chat or a plan/reasoning mode.")
        if type(use_memory) is not bool or (use_memory and mode != "chat"):
            raise SessionError(400, "Memory recall is only available for local chat.")
        cloud_modes = ("nebius", "nebius_plan", "nebius_stream")
        if type(allow_cloud) is not bool or (allow_cloud and mode not in cloud_modes):
            raise SessionError(400, "Cloud consent applies only to Nebius reasoning.")
        text = text.strip()
        command = chat_commands.parse(text) if mode == "chat" else None
        if command and (use_memory or specialist is not None):
            raise SessionError(400, "Public commands cannot use memory or specialists.")
        prompt = text
        cloud = cloud_preview = None
        if mode in cloud_modes:
            try:
                if mode == "nebius_plan":
                    if specialist is not None:
                        raise nebius.NebiusError("Specialists are only available for reasoning.", 400)
                    cloud, prompt, cloud_preview = nebius.prepare_plan(text, allow_cloud=allow_cloud)
                else:
                    cloud, prompt = nebius.prepare(text, specialist=specialist, allow_cloud=allow_cloud)
            except nebius.NebiusError as exc:
                raise SessionError(exc.status, str(exc)) from None
        elif specialist is not None:
            if mode != "chat":
                raise SessionError(400, "Specialists are only available in local chat.")
            from jarvis_hub import agency
            try:
                prompt = agency.compose(specialist, text)
            except ValueError as exc:
                raise SessionError(400, str(exc)) from None
        memory_ids = []
        temporary = bool(self.is_temporary(sid))
        pipeline = None
        project = None
        if mode == "chat" and not command and cloud is None:
            try:
                from jarvis_hub import intelligence
                project = preferences.load()["project"]
                pipeline = intelligence.process(
                    text, previous=self.get(sid)["turns"], use_memory=bool(use_memory),
                    temporary=temporary, project=project,
                    screenshot=any(t.get("screen") for t in self.get(sid)["turns"][-2:]),
                    transport="local_chat")
            except Exception:
                pipeline = None  # deterministic metadata must never block a chat turn
        if use_memory and temporary:
            raise SessionError(400, "Memory recall is disabled in temporary conversations.")
        if use_memory:
            try:
                # The shared pipeline already retrieved this turn's memory once;
                # reuse it instead of paying for a second hybrid search.
                if pipeline is not None and "memory" in pipeline:
                    reference = pipeline["memory"]["reference"]
                    memory_ids = pipeline["memory"]["ids"]
                else:
                    project = preferences.load()["project"]
                    query = (pipeline or {}).get("references", {}).get("query") or text
                    reference, memory_ids = memory.recall_for_chat(query, project)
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
            if self._closed or self._active == sid or (mode in ("chat", "nebius", "nebius_plan", "nebius_stream") and self._active is not None):
                raise SessionError(409, "A model request is already active.")
            if len(row["turns"]) >= MAX_TURNS:
                raise SessionError(409, "Conversation limit reached. Start a new session.")
            turn = {"id": str(uuid.uuid4()), "input": text, "mode": mode,
                    "state": "succeeded" if preview is not None else "running",
                    "created_at": _now(), "output": "", "error": None, "model": None}
            if pipeline is not None:
                refs = pipeline.get("references") or {}
                route = pipeline.get("route") or {}
                turn["intent"] = (pipeline.get("intent") or {}).get("primary")
                turn["privacy"] = (pipeline.get("privacy") or {}).get("label")
                turn["route"] = {k: route.get(k) for k in ("provider", "model", "local", "why")}
                if refs.get("resolved"):
                    turn["reference"] = {"kind": refs.get("kind"), "turn_id": refs.get("references_turn")}
            if mode == "chat" and not command and not specialist and not use_memory:
                from jarvis_hub import planner_chat
                last = row["turns"][-1] if row["turns"] else {}
                prior = last.get("planner_query") if last.get("state") == "succeeded" else None
                planner_text = ((pipeline or {}).get("normalized") or text)
                spec = planner_chat.intent(planner_text, prior)
                if spec:
                    turn["planner_query"] = spec
            if command:
                turn["public_command"] = command[0]
            if specialist is not None:
                turn["specialist"] = specialist
            if cloud is not None:
                turn["provider"] = "nebius"
                turn["model"] = cloud.model
            if use_memory:
                turn["memory_ids"] = memory_ids
                turn["memory_project"] = project
            temporary = bool(row.get("temporary"))
            from jarvis_hub import continuity
            if mode == "chat" and not specialist and not command and continuity.CONTROL.fullmatch(text):
                if temporary:
                    raise SessionError(400, "Change shared settings outside temporary chat.")
                try:
                    turn.update(output=continuity.control(text), state="succeeded",
                                model="Local settings", local_control=True)
                except Exception:
                    raise SessionError(503, "Could not access local settings.") from None
                row["turns"].append(turn)
                return copy.deepcopy(row)
            shared = []
            save = None
            extraction_project = None
            if mode == "chat" and not temporary and not command and "planner_query" not in turn:
                try:
                    settings = preferences.load()
                    if not specialist:
                        turn["workspace"] = settings.get("project")
                        try:
                            shared, epoch = continuity.read(settings.get("project"), sid)
                            if epoch and not use_memory:
                                save = (sid, settings.get("project"), epoch)
                                turn["shared_chat"] = True
                        except Exception:
                            turn["warning"] = "Shared history unavailable."
                        try:
                            prompt += continuity.grounding(text, settings)
                            intel = (pipeline or {}).get("project_intel") or {}
                            if intel.get("summary"):
                                prompt += intel["summary"]
                        except Exception:
                            turn["warning"] = "Local project context unavailable."
                    # Tuple distinguishes global scope (None) from no extraction.
                    if settings["memoryExtraction"]:
                        extraction_project = (settings.get("project"),)
                except (OSError, ValueError):
                    pass
            if preview is not None:
                turn["plan"] = preview
                row["turns"].append(turn)
                return copy.deepcopy(row)
            from jarvis_hub.chat_history import history
            context = []
            if cloud is None and mode == "chat" and not command:
                # Shared cross-client continuity is project-scoped above; turns
                # already in this open session remain this session's context.
                prior = [t for t in row["turns"] if not t.get("local_control")]
                combined = sorted(shared + prior, key=lambda t: t.get("created_at", ""))
                context = history(combined, text, dashboard_chat.MAX_CONTEXT - len(prompt))
            context.append({"role": "user", "content": prompt})
            row["turns"].append(turn)
            stop = threading.Event()
            self._stop = stop
            self._active = sid
            try:
                threading.Thread(target=self._run, args=(turn, context, stop, cloud, cloud_preview, extraction_project, save), daemon=True).start()
            except RuntimeError:
                row["turns"].pop()
                self._active = self._stop = None
                raise SessionError(503, "Unable to start the model request.") from None
            return copy.deepcopy(row)

    def _maybe_extract(self, turn, extraction_project):
        """Called under the session lock, only for a successful, opted-in local turn."""
        if extraction_project is None:
            return
        try:
            if not preferences.memory_extraction():
                return
            project = extraction_project[0]
            # A project switch or removal must not redirect a private memory.
            if preferences.load()["project"] != project:
                return
            scope = "project" if project else "global"
            result = memory.extract_memories(
                turn.get("input", ""), scope=scope, project=project,
                opt_in=True, persist=True, source="user",
                provenance=f"conversation:{turn['id']}",
            )
            turn["memory_stored"] = int(result.get("stored", 0))
            if result.get("skipped_conflicts"):
                turn["memory_conflicts"] = int(result["skipped_conflicts"])
        except Exception:
            # Extraction failures never fail the user's completed chat turn.
            pass

    def _run(self, turn, context, stop, cloud=None, cloud_preview=None, extraction_project=None, save=None):
        def emit(piece):
            with self._lock:
                if not stop.is_set():
                    turn["output"] += piece

        model = cloud.model if cloud is not None else None
        error = None
        result = proposed_plan = warning = None
        started = time.monotonic()
        try:
            if cloud is None:
                def waiting(reason):
                    with self._lock:
                        turn.pop("waiting", None)
                        if reason:
                            turn["waiting"] = reason

                # One inference at a time: queue behind a running agent task; Stop cancels the wait.
                if turn.get("public_command"):
                    model, reply = chat_commands.execute(chat_commands.parse(turn["input"]), stop)
                    emit(reply)
                elif "planner_query" in turn:
                    from jarvis_hub import hq_store, planner_chat
                    model = "Local planner"
                    try:
                        emit(planner_chat.answer(turn["planner_query"], hq_store.get_state()["items"]))
                    except Exception:
                        error = "I couldn't read the local planner. Check storage and try again."
                elif model_router.asks_identity(turn.get("input")):
                    # Which model, provider and voice: read from the running configuration, never
                    # from what the model says about itself.
                    who = model_router.identity()
                    emit(who["sentence"])
                    model = who["model"]
                else:
                    with inference.slot("chat", cancelled=stop.is_set, timeout=dashboard_chat.CHAT_SECONDS, waiting=waiting):
                        waiting(None)
                        model = dashboard_chat.stream_reply(context, emit, stop)
            elif turn.get("mode") == "nebius_stream":
                result = nebius.stream_complete(cloud, context[-1]["content"], stop, emit)
            else:
                result = nebius.complete(cloud, context[-1]["content"], stop,
                                         structured_plan=cloud_preview is not None)
                if result is not None and not stop.is_set():
                    if cloud_preview is not None:
                        proposed_plan, warning = nebius.validated_plan(cloud, result, cloud_preview)
                    else:
                        emit(result["text"])
        except nebius.NebiusError as exc:
            error = str(exc)
        except inference.Timeout:
            error = "The model stayed busy with another request. Try again when it finishes."
        except Exception:
            # Do not reflect arbitrary upstream error strings, URLs or prompt
            # fragments to clients. The model/settings page offers diagnostics.
            error = ("Nebius response failed. No retry was sent; use local chat." if cloud is not None
                     else "Local response failed. Check the Ollama service and selected model.")
        finally:
            with self._lock:
                turn.pop("waiting", None)
                turn["model"] = model
                if cloud is not None and result is not None:
                    turn["usage"] = result["usage"]
                    turn["truncated"] = result["truncated"]
                    if proposed_plan is not None and not stop.is_set():
                        turn["plan"] = proposed_plan
                        turn["warning"] = warning
                turn["error"] = None if stop.is_set() else error

                # Verify the result before anything is persisted or reported as
                # trusted. A non-empty answer is not, by itself, factually
                # verified; failed, cancelled, contradictory and unsupported
                # answers must not enter trusted memory.  Successful request
                # execution is separate from factual correctness: a turn can
                # execute fine (state=succeeded) while its verification state is
                # CONTRADICTED/UNVERIFIED, and such results are not persisted to
                # trusted memory.
                verification = None
                verified = False
                if cloud is None and not turn.get("public_command") and not stop.is_set() and not error:
                    try:
                        from jarvis_hub import intelligence
                        # verify_answer_safe guarantees a verification exception
                        # is recorded as FAILED - never VERIFIED.
                        verification = intelligence.verify_answer_safe(
                            turn.get("input", ""), turn.get("output", ""))
                        turn["verification"] = verification
                        turn["verification_state"] = verification.get("state")
                        # ok is True only when nothing contradicted the answer
                        # (VERIFIED or ordinary UNVERIFIED conversation). A
                        # contradicted or failed result must not be trusted.
                        verified = bool(verification.get("ok"))
                    except Exception:
                        verification = {
                            "ok": False, "state": intelligence.FAILED,
                            "issues": ["verification_error"], "checked": ["non_empty"],
                            "verification_coverage": False,
                        }
                        turn["verification"] = verification
                        turn["verification_state"] = intelligence.FAILED
                        verified = False

                # Persist eligible verified information only, after verification.
                if (cloud is None and not turn.get("public_command") and not stop.is_set()
                        and not error and verified):
                    self._maybe_extract(turn, extraction_project)
                    if save and turn["output"]:
                        try:
                            from jarvis_hub import continuity
                            continuity.update(save[0], turn, save[1], save[2])
                        except Exception:
                            turn["warning"] = "Could not save shared history."

                # Record the authoritative execution record: what actually answered,
                # its latency, and whether the result was verified.  This is what the
                # dashboard and EMO display as the serving model.
                latency = time.monotonic() - started
                route_info = turn.get("route") or {}
                recommended = route_info.get("provider") or "ollama"
                actual_provider = "ollama" if cloud is None else "nebius"
                fallback_reason = None
                if route_info.get("local") is False and actual_provider == "ollama":
                    fallback_reason = route_info.get("why") or "cloud unavailable"
                privacy = turn.get("privacy") or {}
                rec = model_router.ExecutionRecord(
                    requested_provider=route_info.get("provider") or "ollama",
                    recommended_provider=recommended,
                    actual_provider=actual_provider,
                    actual_model=model,
                    routing_reason=route_info.get("why") or "",
                    privacy_classification=privacy.get("label", "UNKNOWN") if isinstance(privacy, dict) else str(privacy),
                    fallback_reason=fallback_reason,
                    measured_latency_s=latency,
                    verification_result=turn.get("verification") or {},
                    profile=model_router.settings().get("profile", "AUTO"),
                    local=(cloud is None),
                )
                turn["execution"] = rec.to_dict()
                model_router.record_execution(rec)

                turn["state"] = "cancelled" if stop.is_set() else "failed" if error else "succeeded"
                self._active = self._stop = None

    def close(self):
        with self._lock:
            self._closed = True
            if self._stop is not None:
                self._stop.set()
