"""Privacy-conscious persistent memory layer for Ecosystem.

Supports conversation continuity, user preferences, registered projects,
architectural decisions, explicit saved facts, previous task outcomes and
project-specific knowledge.

All data is stored locally in SQLite.  Private project context stays local
by default; external providers receive only task-relevant context authorized
for disclosure.  Credentials, tokens and sensitive data are never stored.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from jarvis_hub.storage import default_state_dir, ensure_private_dir, writer_lock
from jarvis_hub import db as _db

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_MEMORY_DB = "memory.db"
_MAX_CONTENT_BYTES = 64 * 1024  # 64 KB per entry
_MAX_ENTRIES_PER_SCOPE = 500
_RETENTION_DAYS_DEFAULT = 90

# Categories of memory
CATEGORIES = (
    "fact",          # Explicit user-provided fact
    "decision",      # Architectural or design decision
    "preference",    # User preference
    "outcome",       # Previous task outcome
    "knowledge",     # Project-specific knowledge
    "conversation",  # Conversation continuity context
)

# Sources of memory
SOURCES = ("user", "model", "system")

# Scopes
SCOPES = ("global", "project")

# Patterns that indicate sensitive data (never store)
_SENSITIVE_PATTERNS = [
    r"(?i)(api[_-]?key|secret|token|password|credential|auth)\s*[:=]\s*\S+",
    r"(?i)bearer\s+[a-z0-9\-._~+/]+=*",
    r"(?i)sk-[a-z0-9]{20,}",
    r"(?i)ghp_[a-z0-9]{36,}",
    r"(?i)github_pat_[a-z0-9_]{20,}",
    r"(?i)nvapi-[a-z0-9_-]{16,}",
    r"(?i)AKIA[0-9A-Z]{16}",
]

# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class MemoryEntry:
    memory_id: str
    scope: str  # global or project
    project: Optional[str] = None
    category: str = "fact"
    content: str = ""
    source: str = "user"  # user, model, system
    provenance: str = ""  # Where this came from
    tags: List[str] = field(default_factory=list)
    confidence: float = 1.0
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    expires_at: Optional[float] = None
    is_inference: bool = False  # True if model-generated

    def to_dict(self) -> Dict[str, Any]:
        return {
            "memory_id": self.memory_id,
            "scope": self.scope,
            "project": self.project,
            "category": self.category,
            "content": self.content,
            "source": self.source,
            "provenance": self.provenance,
            "tags": self.tags,
            "confidence": self.confidence,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "expires_at": self.expires_at,
            "is_inference": self.is_inference,
        }


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

def _memory_db_path() -> Path:
    return default_state_dir() / _MEMORY_DB


def _connect() -> sqlite3.Connection:
    path = _memory_db_path()
    ensure_private_dir(path.parent)
    if path.is_symlink():
        raise ValueError("Memory database must not be a symlink.")
    conn = sqlite3.connect(str(path))
    if os.name == "posix":
        os.chmod(path, 0o600)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    _ensure_memory_schema(conn)
    return conn


def _ensure_memory_schema(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS memory_entries (
        memory_id TEXT PRIMARY KEY,
        scope TEXT NOT NULL,
        project TEXT,
        category TEXT NOT NULL,
        content TEXT NOT NULL,
        source TEXT NOT NULL,
        provenance TEXT DEFAULT '',
        tags TEXT DEFAULT '[]',
        confidence REAL DEFAULT 1.0,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        expires_at REAL,
        is_inference INTEGER DEFAULT 0
    )""")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_memory_scope ON memory_entries(scope)""")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_memory_project ON memory_entries(project)""")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_memory_category ON memory_entries(category)""")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_memory_source ON memory_entries(source)""")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_memory_created ON memory_entries(created_at)""")
    conn.commit()


# ---------------------------------------------------------------------------
# Secret redaction
# ---------------------------------------------------------------------------

def redact_secrets(text: str) -> str:
    """Remove credentials, tokens and sensitive data from text."""
    result = text
    for pattern in _SENSITIVE_PATTERNS:
        result = re.sub(pattern, "[REDACTED]", result)
    return result


def _contains_sensitive(text: str) -> bool:
    """Check if text contains sensitive data."""
    for pattern in _SENSITIVE_PATTERNS:
        if re.search(pattern, text):
            return True
    return False


# ---------------------------------------------------------------------------
# Core memory operations
# ---------------------------------------------------------------------------

def _gen_id(content: str, scope: str, project: Optional[str]) -> str:
    """Generate a unique memory ID."""
    seed = f"{content}:{scope}:{project or ''}:{time.time()}"
    return hashlib.sha256(seed.encode()).hexdigest()[:16]


def save_memory(
    content: str,
    *,
    scope: str = "global",
    project: Optional[str] = None,
    category: str = "fact",
    source: str = "user",
    provenance: str = "",
    tags: Optional[List[str]] = None,
    confidence: float = 1.0,
    is_inference: bool = False,
    expires_at: Optional[float] = None,
) -> MemoryEntry:
    """Save a memory entry. Returns the created entry."""
    if not content or not content.strip():
        raise ValueError("Memory content cannot be empty.")
    if scope not in SCOPES:
        raise ValueError(f"Invalid scope: {scope}. Use: {SCOPES}")
    if category not in CATEGORIES:
        raise ValueError(f"Invalid category: {category}. Use: {CATEGORIES}")
    if source not in SOURCES:
        raise ValueError(f"Invalid source: {source}. Use: {SOURCES}")

    # Redact secrets
    content = redact_secrets(content.strip())
    if _contains_sensitive(content):
        raise ValueError("Memory content contains sensitive data that cannot be stored.")

    # Truncate if too long
    if len(content.encode("utf-8")) > _MAX_CONTENT_BYTES:
        content = content[:_MAX_CONTENT_BYTES // 2] + "... [truncated]"

    # For project scope, require project name
    if scope == "project" and not project:
        raise ValueError("Project scope requires a project name.")

    memory_id = _gen_id(content, scope, project)
    now = time.time()
    tags = tags or []

    entry = MemoryEntry(
        memory_id=memory_id,
        scope=scope,
        project=project,
        category=category,
        content=content,
        source=source,
        provenance=provenance,
        tags=tags,
        confidence=confidence,
        created_at=now,
        updated_at=now,
        expires_at=expires_at,
        is_inference=is_inference,
    )

    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _enforce_retention(conn, scope, project)
        conn.execute(
            """INSERT INTO memory_entries
               (memory_id, scope, project, category, content, source, provenance,
                tags, confidence, created_at, updated_at, expires_at, is_inference)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (memory_id, scope, project, category, content, source, provenance,
             json.dumps(tags), confidence, now, now, expires_at,
             1 if is_inference else 0),
        )
        conn.commit()
    finally:
        conn.close()

    return entry


class MemoryCapacityError(ValueError):
    """Scope is full; never evict records implicitly."""


def _enforce_retention(conn: sqlite3.Connection, scope: str, project: Optional[str]) -> None:
    """Refuse a new record rather than silently deleting important user data.

    Run inside the same write transaction as insertion.
    """
    if scope == "project":
        count = conn.execute(
            "SELECT COUNT(*) FROM memory_entries WHERE scope=? AND project=?",
            (scope, project),
        ).fetchone()[0]
    else:
        count = conn.execute(
            "SELECT COUNT(*) FROM memory_entries WHERE scope=?",
            (scope,),
        ).fetchone()[0]
    if count >= _MAX_ENTRIES_PER_SCOPE:
        raise MemoryCapacityError("Memory scope is full. Review or delete records before saving more.")


def retrieve_memories(
    query: str = "",
    *,
    scope: Optional[str] = None,
    project: Optional[str] = None,
    category: Optional[str] = None,
    source: Optional[str] = None,
    tags: Optional[List[str]] = None,
    limit: int = 20,
    include_expired: bool = False,
    include_inferences: bool = True,
) -> List[MemoryEntry]:
    """Retrieve memories matching criteria, ranked by relevance."""
    conn = _connect()
    try:
        conditions = []
        params: List[Any] = []

        if scope:
            conditions.append("scope = ?")
            params.append(scope)
        if project:
            conditions.append("project = ?")
            params.append(project)
        if category:
            conditions.append("category = ?")
            params.append(category)
        if source:
            conditions.append("source = ?")
            params.append(source)
        if not include_expired:
            conditions.append("(expires_at IS NULL OR expires_at > ?)")
            params.append(time.time())
        if not include_inferences:
            conditions.append("is_inference = 0")

        where = " AND ".join(conditions) if conditions else "1=1"

        # Fetch all matching
        rows = conn.execute(
            f"SELECT * FROM memory_entries WHERE {where} ORDER BY created_at DESC",
            params,
        ).fetchall()

        entries = []
        for row in rows:
            entry = _row_to_entry(row)
            # Tag filtering
            if tags:
                if not any(t in entry.tags for t in tags):
                    continue
            # Relevance ranking
            if query:
                score = _relevance_score(entry, query)
                if score <= 0:
                    continue
                entry.confidence = min(1.0, entry.confidence * (1 + score * 0.1))
            entries.append(entry)

        # Sort by relevance (if query) or recency
        if query:
            entries.sort(key=lambda e: _relevance_score(e, query), reverse=True)
        else:
            entries.sort(key=lambda e: e.created_at, reverse=True)

        return entries[:limit]
    finally:
        conn.close()


def _row_to_entry(row: sqlite3.Row) -> MemoryEntry:
    tags = json.loads(row["tags"]) if row["tags"] else []
    return MemoryEntry(
        memory_id=row["memory_id"],
        scope=row["scope"],
        project=row["project"],
        category=row["category"],
        content=row["content"],
        source=row["source"],
        provenance=row["provenance"] or "",
        tags=tags,
        confidence=row["confidence"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        expires_at=row["expires_at"],
        is_inference=bool(row["is_inference"]),
    )


def _relevance_score(entry: MemoryEntry, query: str) -> float:
    """Simple keyword-based relevance scoring."""
    query_words = set(query.lower().split())
    content_words = set(entry.content.lower().split())
    # Also check tags
    tag_words = set()
    for tag in entry.tags:
        tag_words.update(tag.lower().split())
    all_words = content_words | tag_words

    if not query_words:
        return 0.0

    matches = query_words & all_words
    if not matches:
        # Check substring match
        matches = set()
        for qw in query_words:
            for aw in all_words:
                if qw in aw or aw in qw:
                    matches.add(qw)
                    break

    score = len(matches) / len(query_words)
    # Boost by confidence
    score *= entry.confidence
    # Boost recent entries slightly
    age_days = (time.time() - entry.created_at) / 86400
    if age_days < 7:
        score *= 1.1
    return round(score, 3)


def correct_memory(memory_id: str, new_content: str, *, source: str = "user") -> MemoryEntry:
    """Correct/update an existing memory entry."""
    if (not isinstance(new_content, str) or not new_content.strip()
            or len(new_content.encode("utf-8")) > _MAX_CONTENT_BYTES or source not in SOURCES):
        raise ValueError("Invalid corrected memory.")
    new_content = redact_secrets(new_content.strip())
    if _contains_sensitive(new_content):
        raise ValueError("Corrected content contains sensitive data.")

    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM memory_entries WHERE memory_id = ?", (memory_id,)
        ).fetchone()
        if not row:
            raise ValueError(f"Memory not found: {memory_id}")

        old_entry = _row_to_entry(row)
        now = time.time()
        if old_entry.expires_at is not None and old_entry.expires_at <= now:
            raise ValueError("Archived memory cannot be corrected.")
        _enforce_retention(conn, old_entry.scope, old_entry.project)

        # Save correction as new entry, mark old as expired
        new_id = _gen_id(new_content, old_entry.scope, old_entry.project)
        conn.execute(
            """INSERT INTO memory_entries
               (memory_id, scope, project, category, content, source, provenance,
                tags, confidence, created_at, updated_at, expires_at, is_inference)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (new_id, old_entry.scope, old_entry.project, old_entry.category,
             new_content, source, f"Corrected from {memory_id}",
             json.dumps(old_entry.tags), old_entry.confidence, now, now,
             old_entry.expires_at, 1 if (source == "model") else 0),
        )
        # Expire old entry
        conn.execute(
            "UPDATE memory_entries SET expires_at = ? WHERE memory_id = ?",
            (now, memory_id),
        )
        conn.commit()

        return _row_to_entry(conn.execute(
            "SELECT * FROM memory_entries WHERE memory_id = ?", (new_id,)
        ).fetchone())
    finally:
        conn.close()


def delete_memory(memory_id: str) -> bool:
    """Delete a memory entry. Returns True if deleted."""
    conn = _connect()
    try:
        cursor = conn.execute(
            "DELETE FROM memory_entries WHERE memory_id = ?", (memory_id,)
        )
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def delete_project_memories(project: str) -> int:
    """Delete all memories for a project. Returns count deleted."""
    conn = _connect()
    try:
        cursor = conn.execute(
            "DELETE FROM memory_entries WHERE project = ?", (project,)
        )
        conn.commit()
        return cursor.rowcount
    finally:
        conn.close()


def delete_expired() -> int:
    """Delete all expired memories. Returns count deleted."""
    conn = _connect()
    try:
        cursor = conn.execute(
            "DELETE FROM memory_entries WHERE expires_at IS NOT NULL AND expires_at <= ?",
            (time.time(),),
        )
        conn.commit()
        return cursor.rowcount
    finally:
        conn.close()


def export_memories(
    *,
    scope: Optional[str] = None,
    project: Optional[str] = None,
    category: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Export memories as a list of dicts."""
    entries = retrieve_memories(
        scope=scope, project=project, category=category,
        limit=10000, include_expired=True,
    )
    return [e.to_dict() for e in entries]


def get_context_for_task(
    task: str,
    project: Optional[str] = None,
    *,
    max_entries: int = 10,
    authorized_for_disclosure: bool = False,
) -> str:
    """Get relevant memory context for a task.

    By default, only global memories are included. Project-specific memories
    are included only if authorized_for_disclosure is True (for external providers).
    """
    entries = []

    # Always include global memories
    global_entries = retrieve_memories(
        query=task, scope="global", limit=max_entries,
    )
    entries.extend(global_entries)

    # Include project memories only if authorized
    if project and authorized_for_disclosure:
        project_entries = retrieve_memories(
            query=task, scope="project", project=project, limit=max_entries,
        )
        entries.extend(project_entries)

    if not entries:
        return ""

    # Build context string
    lines = ["## Relevant Memory Context"]
    for e in entries[:max_entries]:
        tag = f"[{e.category}]"
        source_tag = f" (from {e.source})" if e.source != "user" else ""
        inference_tag = " [inference]" if e.is_inference else ""
        lines.append(f"- {tag} {e.content}{source_tag}{inference_tag}")

    return "\n".join(lines)


def get_project_summary(project: str) -> str:
    """Get a summary of all memories for a project."""
    entries = retrieve_memories(scope="project", project=project, limit=100)
    if not entries:
        return f"No memories found for project '{project}'."

    lines = [f"## Project Memory: {project}"]
    by_category: Dict[str, List[MemoryEntry]] = {}
    for e in entries:
        by_category.setdefault(e.category, []).append(e)

    for cat, items in by_category.items():
        lines.append(f"\n### {cat.title()} ({len(items)})")
        for e in items:
            lines.append(f"- {e.content} [{e.source}]")

    return "\n".join(lines)


def count_memories(
    *,
    scope: Optional[str] = None,
    project: Optional[str] = None,
) -> int:
    """Count memory entries."""
    conn = _connect()
    try:
        if scope and project:
            return conn.execute(
                "SELECT COUNT(*) FROM memory_entries WHERE scope=? AND project=?",
                (scope, project),
            ).fetchone()[0]
        elif scope:
            return conn.execute(
                "SELECT COUNT(*) FROM memory_entries WHERE scope=?", (scope,)
            ).fetchone()[0]
        else:
            return conn.execute("SELECT COUNT(*) FROM memory_entries").fetchone()[0]
    finally:
        conn.close()


def list_projects_with_memories() -> List[str]:
    """List projects that have memories."""
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT DISTINCT project FROM memory_entries WHERE project IS NOT NULL"
        ).fetchall()
        return [r["project"] for r in rows]
    finally:
        conn.close()


__all__ = [
    "MemoryEntry", "save_memory", "retrieve_memories", "correct_memory",
    "delete_memory", "delete_project_memories", "delete_expired",
    "export_memories", "get_context_for_task", "get_project_summary",
    "count_memories", "list_projects_with_memories", "redact_secrets",
    "CATEGORIES", "SOURCES", "SCOPES",
]
