"""Private, append-only, hash-chained audit log for computer-use operations.

The log lives inside the private ``JARVIS_HUB_HOME`` directory.  It never
stores raw screen text, page content, file content, command output or typed
secrets; callers pass only small metadata dictionaries.
"""
from __future__ import annotations

import getpass
import hashlib
import json
import os
import stat
import threading
import time
from pathlib import Path
from typing import Any, Dict, List

from jarvis_hub.storage import default_state_dir, ensure_private_dir, writer_lock

MAX_EVENT_BYTES = 8192
GENESIS = "0" * 64


def computer_use_dir() -> Path:
    path = default_state_dir().expanduser().absolute() / "computer-use"
    ensure_private_dir(path)
    return path


def _harden(path: Path, mode: int) -> None:
    if os.name == "posix":
        try:
            os.chmod(path, mode)
        except OSError:
            pass


class AuditLog:
    """Tamper-evident JSONL audit log with restrictive permissions."""

    def __init__(self, path: Path | None = None, max_events: int = 2000):
        self.path = path or (computer_use_dir() / "audit.jsonl")
        ensure_private_dir(self.path.parent)
        self.lock_path = self.path.with_suffix(".lock")
        self._max_events = max_events
        self._thread_lock = threading.RLock()
        if not self.path.exists():
            fd = os.open(self.path, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
            os.close(fd)
        _harden(self.path, 0o600)
        self._last_cache: tuple[int, str] | None = None

    def _check_private(self) -> None:
        if os.name != "posix":
            return
        st = self.path.lstat()
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            raise OSError("Audit log path is not a regular private file.")
        if hasattr(os, "getuid") and st.st_uid != os.getuid():
            raise OSError("Audit log is owned by another user.")
        if stat.S_IMODE(st.st_mode) & 0o077:
            raise OSError("Audit log permissions are too open.")

    @staticmethod
    def _hash_record(prev_hash: str, payload: Dict[str, Any]) -> str:
        material = json.dumps({"prev": prev_hash, "payload": payload}, sort_keys=True,
                              separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(material).hexdigest()

    def _last_locked(self) -> tuple[int, str]:
        if self._last_cache is not None:
            return self._last_cache
        seq, last_hash = 0, GENESIS
        for record in self._iter_records():
            seq = fit = record.get("seq", seq)
            last_hash = record.get("hash") or (
                self._hash_record(record.get("prev_hash", GENESIS),
                                  {k: v for k, v in record.items() if k not in ("hash", "prev_hash")}))
        self._last_cache = (seq, last_hash)
        return self._last_cache

    def append(self, event: str, actor: str = "local-api", **fields: Any) -> Dict[str, Any]:
        if not isinstance(event, str) or not event or len(event) > 80:
            raise ValueError("Invalid audit event name.")
        payload: Dict[str, Any] = {
            "seq": 0,
            "ts": round(time.time(), 6),
            "event": event,
            "actor": actor if isinstance(actor, str) else "unknown",
            "user": "",
            "pid": os.getpid(),
        }
        try:
            payload["user"] = getpass.getuser()[:64]
        except Exception:
            payload["user"] = ""
        for key, value in fields.items():
            if not isinstance(key, str) or not key.startswith("_"):
                payload[key] = value
        # Enforce a strict size and JSON-safe payload.
        raw = json.dumps(payload, ensure_ascii=False, allow_nan=False, default=str)
        if len(raw.encode("utf-8")) > MAX_EVENT_BYTES:
            payload = {k: (v[:200] if isinstance(v, str) else v) for k, v in payload.items()}
        with self._thread_lock:
            ensure_private_dir(self.path.parent)
            if not self.path.exists():
                fd = os.open(self.path, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
                os.close(fd)
                _harden(self.path, 0o600)
            with writer_lock(self.lock_path, wait=5.0):
                self._check_private()
                self._last_cache = None
                seq, prev_hash = self._last_locked()
                payload["seq"] = seq + 1
                payload["prev_hash"] = prev_hash
                payload["hash"] = self._hash_record(prev_hash, payload)
                line = json.dumps(payload, ensure_ascii=False, allow_nan=False,
                                  separators=(",", ":")) + "\n"
                if len(line.encode("utf-8")) > MAX_EVENT_BYTES * 2:
                    raise ValueError("Audit event is too large.")
                fd = os.open(self.path, os.O_WRONLY | os.O_APPEND)
                try:
                    os.write(fd, line.encode("utf-8"))
                    os.fsync(fd)
                finally:
                    os.close(fd)
                _harden(self.path, 0o600)
                self._last_cache = (payload["seq"], payload["hash"])
                return dict(payload)

    def _iter_records(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        if not self.path.exists():
            return out
        with self.path.open("r", encoding="utf-8", errors="strict") as handle:
            for raw in handle:
                if not raw.strip():
                    continue
                try:
                    rec = json.loads(raw)
                except ValueError:
                    out.append({"seq": -1, "event": "corrupt", "hash": GENESIS, "prev_hash": ""})
                    continue
                if isinstance(rec, dict):
                    out.append(rec)
        return out

    def events(self, *, limit: int = 100) -> List[Dict[str, Any]]:
        limit = max(1, min(int(limit), self._max_events))
        self._check_private()
        records = self._iter_records()
        return [self._public(r) for r in records[-limit:]]

    def verify(self) -> Dict[str, Any]:
        """Return verification status of the hash chain."""
        try:
            self._check_private()
        except OSError as exc:
            return {"ok": False, "events": 0, "error": str(exc)}
        records = self._iter_records()
        prev = GENESIS
        expected_seq = 1
        for index, rec in enumerate(records):
            if rec.get("event") == "corrupt":
                return {"ok": False, "events": len(records),
                        "error": f"Corrupt record at line {index + 1}."}
            if rec.get("seq") != expected_seq or rec.get("prev_hash") != prev:
                return {"ok": False, "events": len(records),
                        "error": f"Chain break at sequence {rec.get('seq')}."}
            payload = {k: v for k, v in rec.items() if k not in ("hash", "prev_hash")}
            if self._hash_record(prev, payload) != rec.get("hash"):
                return {"ok": False, "events": len(records),
                        "error": f"Hash mismatch at sequence {rec.get('seq')}."}
            prev = rec["hash"]
            expected_seq += 1
        return {"ok": True, "events": len(records), "last_hash": prev}

    @staticmethod
    def _public(rec: Dict[str, Any]) -> Dict[str, Any]:
        return dict(rec)
