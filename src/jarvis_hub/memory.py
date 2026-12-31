"""Privacy-conscious persistent memory layer for Ecosystem.

Supports conversation continuity, user preferences, registered projects,
architectural decisions, explicit saved facts, previous task outcomes and
project-specific knowledge.

All data is stored locally in SQLite.  Private project context stays local
by default; external providers receive only task-relevant context authorized
for disclosure.  Common credential patterns are rejected on new writes. This is not a complete secret detector.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from jarvis_hub.storage import assert_storage_safe, default_state_dir
from jarvis_hub import db as _db

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_MEMORY_DB = "memory.db"
_MAX_CONTENT_BYTES = 64 * 1024  # 64 KB per entry
_MAX_ENTRIES_PER_SCOPE = 500
PAGE_SIZE = 4
MAX_CHAT_CONTENT = 4096

# Categories of memory
CATEGORIES = (
    "fact",          # Explicit user-provided fact
    "decision",      # Architectural or design decision
    "preference",    # User preference
    "outcome",       # Previous task outcome
    "knowledge",     # Project-specific knowledge
    "conversation",  # Conversation continuity context
    "goal",          # Long-term user goal
    "task_outcome",  # Historical task outcome
)

# Sources of memory
SOURCES = ("user", "model", "system")

# Scopes
SCOPES = ("global", "project")

# Bounded five-layer memory model. All persistent layers share the single
# memory.db store (no second database); "working" is a small transient buffer.
LAYERS = ("working", "episodic", "semantic", "project", "procedural")
WORKING_TTL_SECONDS = 1800
WORKING_MAX_ITEMS = 20
WORKING_MAX_BYTES = 4000

# Patterns that indicate sensitive data (never store)
_SENSITIVE_PATTERNS = [
    r"(?i)(api[\s_-]?key|secret|token|password|credential|auth)\s*[:=]\s*\S+",
    r"(?i)bearer\s+[a-z0-9\-._~+/]+=*",
    r"(?i)sk-[a-z0-9-]{16,}",
    r"(?i)ghp_[a-z0-9]{36,}",
    r"(?i)AKIA[0-9A-Z]{16}",
    r"(?i)github_pat_[a-z0-9_]{20,}",
    r"(?i)nvapi-[a-z0-9_-]{16,}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"(?i)eyJ[a-zA-Z0-9_-]{10,}\.[a-zA-Z0-9_-]{10,}\.[a-zA-Z0-9_-]{10,}",
    r"(?i)(private[_-]?key|client[_-]?secret)\s*[:=]\s*\S+",
    r"(?i)xox[baprs]-[a-z0-9-]{10,}",
    r"(?i)\b(?:password|passphrase|passcode|pin|api[\s_-]?key|secret|token|recovery code)\b[^.\n]{0,20}\b(?:is|was)\b\s+\S+",
    r"\b\d{3}-\d{2}-\d{4}\b",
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
    layer: str = "semantic"  # working | episodic | semantic | project | procedural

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
            "layer": self.layer,
        }


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

def _memory_db_path() -> Path:
    return default_state_dir() / _MEMORY_DB


def _connect() -> sqlite3.Connection:
    path = _memory_db_path()
    assert_storage_safe(path.parent)  # never silently create or open an unencrypted replacement DB
    _db._check_private_dir(path.parent, create=True)
    # Upgrade legacy databases only when they are ordinary, singly linked
    # files owned by the current user inside the private state directory.
    for candidate in (path, *(Path(f"{path}{suffix}") for suffix in ("-wal", "-shm", "-journal"))):
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("Memory database must not contain linked or special files.")
        if os.name == "posix":
            if info.st_uid != os.getuid():
                raise ValueError("Memory database must be owned by this user.")
            if info.st_mode & 0o077:
                # Open without following links, verify the inode, then chmod.
                fd = os.open(candidate, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                try:
                    current = os.fstat(fd)
                    if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
                        raise ValueError("Memory database changed.")
                    if current.st_nlink != 1:
                        raise ValueError("Memory database must not contain linked files.")
                    os.fchmod(fd, 0o600)
                finally:
                    os.close(fd)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
    except FileExistsError:
        _db._check_private_file(path)
    else:
        os.close(fd)
    conn = sqlite3.connect(f"{path.absolute().as_uri()}?mode=rw", uri=True, timeout=5)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA secure_delete=ON")
        _ensure_memory_schema(conn)
        _db._secure_sidecars(path)
        return conn
    except BaseException:
        conn.close()
        raise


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
        is_inference INTEGER DEFAULT 0,
        layer TEXT NOT NULL DEFAULT 'semantic'
    )""")
    columns = {row[1] for row in conn.execute("PRAGMA table_info(memory_entries)")}
    if "layer" not in columns:
        # In-place migration of the existing single memory database; no data is copied.
        conn.execute("ALTER TABLE memory_entries ADD COLUMN layer TEXT NOT NULL DEFAULT 'semantic'")
        conn.execute("UPDATE memory_entries SET layer='project' WHERE scope='project'")
        conn.execute("UPDATE memory_entries SET layer='episodic' "
                     "WHERE scope='global' AND category IN ('conversation','outcome','task_outcome')")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_memory_scope ON memory_entries(scope)""")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_memory_project ON memory_entries(project)""")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_memory_category ON memory_entries(category)""")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_memory_source ON memory_entries(source)""")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_memory_created ON memory_entries(created_at)""")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_memory_layer ON memory_entries(layer)""")
    conn.commit()


def infer_layer(scope: str, category: str, content: str = "") -> str:
    """Choose a bounded memory layer when the caller does not specify one."""
    if scope == "project":
        return "project"
    if category in ("conversation", "outcome", "task_outcome"):
        return "episodic"
    if category == "knowledge" and re.search(
            r"\b(?:when|whenever|if|always|never|before|after|to\s+\w+)\b", content, re.I):
        return "procedural"
    return "semantic"


# Process-local, bounded working memory. It is deliberately transient and is
# never written to disk; temporary sessions use their own random key.
_WORKING: Dict[str, List[Dict[str, Any]]] = {}
_WORKING_LOCK = __import__("threading").RLock()


def remember_working(key: str, content: str, *, ttl: float = WORKING_TTL_SECONDS) -> bool:
    """Keep one bounded, transient working-memory item for the current task."""
    if not isinstance(key, str) or not key or not isinstance(content, str) or not content.strip():
        return False
    if _contains_sensitive(content):
        return False
    now = time.time()
    entry = {"content": content.strip()[:1000], "at": now, "expires_at": now + max(0.001, float(ttl))}
    with _WORKING_LOCK:
        rows = [r for r in _WORKING.get(key, []) if r["expires_at"] > now]
        rows.append(entry)
        # Bound both item count and bytes; drop oldest first.
        while len(rows) > WORKING_MAX_ITEMS:
            rows.pop(0)
        while rows and len(json.dumps(rows, ensure_ascii=False)) > WORKING_MAX_BYTES:
            rows.pop(0)
        _WORKING[key] = rows
    return True


def working_context(key: str, *, limit: int = 8) -> List[str]:
    """Return unexpired working-memory items, oldest first."""
    now = time.time()
    with _WORKING_LOCK:
        rows = [r for r in _WORKING.get(key, []) if r["expires_at"] > now][-max(0, int(limit)):]
        if not rows:
            _WORKING.pop(key, None)
        else:
            _WORKING[key] = rows
    return [r["content"] for r in rows]


def clear_working(key: Optional[str] = None) -> None:
    with _WORKING_LOCK:
        if key is None:
            _WORKING.clear()
        else:
            _WORKING.pop(key, None)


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

def _normalize_content_key(content: str) -> str:
    """Normalize content for deduplication comparisons."""
    return " ".join(str(content).casefold().split())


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
    dedup: bool = True,
    layer: Optional[str] = None,
) -> MemoryEntry:
    """Save a memory entry. Returns the created entry."""
    content = _validate_content(content)
    if scope not in SCOPES or category not in CATEGORIES or source not in SOURCES:
        raise ValueError("Invalid memory scope, category or source.")
    if layer is None:
        layer = infer_layer(scope, category, content)
    if layer not in LAYERS or layer == "working":
        # Persistent saves cannot claim the transient working layer.
        raise ValueError("Invalid memory layer.")
    if scope == "global" and layer == "project":
        raise ValueError("Project-layer memory requires project scope.")
    if scope == "project" and layer in ("episodic", "procedural"):
        layer = "project"
    if scope == "global" and project is not None:
        raise ValueError("Global memory cannot have a project.")
    if scope == "project" and (not isinstance(project, str) or
                               not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", project)):
        raise ValueError("Project memory requires a valid project name.")
    if (not isinstance(provenance, str) or len(provenance) > 1024
            or (tags is not None and (not isinstance(tags, list) or len(tags) > 20
                or any(not isinstance(t, str) or len(t) > 100 for t in tags)))):
        raise ValueError("Invalid memory metadata.")
    if _contains_sensitive(provenance) or any(_contains_sensitive(t) for t in (tags or [])):
        raise ValueError("Memory metadata contains a possible credential.")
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
        layer=layer,
    )

    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        # Deduplication: if an identical (normalized) memory exists in the same
        # scope/project, refresh it instead of creating a duplicate.
        if dedup:
            existing_row = conn.execute(
                "SELECT * FROM memory_entries WHERE scope=? AND project IS ?",
                (scope, project),
            ).fetchall()
            key = _normalize_content_key(content)
            for row in existing_row:
                if _normalize_content_key(row["content"]) == key:
                    conn.execute(
                        "UPDATE memory_entries SET updated_at=?, confidence=?, source=?, category=?, provenance=?, layer=?, expires_at=COALESCE(?, expires_at) WHERE memory_id=?",
                        (time.time(), confidence, source, category, provenance, layer, expires_at, row["memory_id"]),
                    )
                    conn.commit()
                    return _row_to_entry(conn.execute(
                        "SELECT * FROM memory_entries WHERE memory_id=?", (row["memory_id"],)
                    ).fetchone())
        _enforce_retention(conn, scope, project)
        conn.execute(
            """INSERT INTO memory_entries
               (memory_id, scope, project, category, content, source, provenance,
                tags, confidence, created_at, updated_at, expires_at, is_inference, layer)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (memory_id, scope, project, category, content, source, provenance,
             json.dumps(tags), confidence, now, now, expires_at,
             1 if is_inference else 0, layer),
        )
        conn.commit()
    finally:
        conn.close()

    return entry


def _validate_content(content: str) -> str:
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Memory content cannot be empty.")
    content = content.strip()
    if any(not c.isprintable() and c not in "\n\t" for c in content):
        raise ValueError("Memory contains unsupported control characters.")
    if len(content.encode("utf-8")) > _MAX_CONTENT_BYTES:
        raise ValueError("Memory exceeds the 64 KiB storage limit.")
    if _contains_sensitive(content):
        raise ValueError("Memory contains a possible credential. Remove it before saving.")
    return content


def _enforce_retention(conn, scope: str, project: Optional[str]) -> None:
    # Never silently evict user memories. Expired entries can be explicitly
    # deleted by the owner. Serialize count and insert in the same transaction.
    count = conn.execute(
        "SELECT COUNT(*) FROM memory_entries WHERE scope=? AND project IS ?",
        (scope, project),
    ).fetchone()[0]
    if count >= _MAX_ENTRIES_PER_SCOPE:
        raise ValueError("Memory scope is full. Delete an entry before saving.")


def retrieve_memories(
    query: str = "",
    *,
    scope: Optional[str] = None,
    project: Optional[str] = None,
    category: Optional[str] = None,
    source: Optional[str] = None,
    tags: Optional[List[str]] = None,
    layer: Optional[str] = None,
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
        if layer:
            conditions.append("layer = ?")
            params.append(layer)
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
        layer=(row["layer"] if "layer" in row.keys() and row["layer"] in LAYERS else "semantic"),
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
                # Avoid matching short fragments inside unrelated words
                # (for example "is" inside "swordfish").
                if min(len(qw), len(aw)) < 4:
                    continue
                if qw in aw or aw in qw:
                    matches.add(qw)
                    break

    score = len(matches) / len(query_words)
    # Boost by confidence
    score *= entry.confidence
    # Hybrid temporal awareness: recent entries get a modest boost, stale ones decay.
    age_days = (time.time() - entry.created_at) / 86400
    if age_days < 7:
        score *= 1.15
    elif age_days > 90:
        score *= 0.85
    # Tag boost: matched tags count extra
    tag_matches = query_words & tag_words
    if tag_matches:
        score += 0.05 * len(tag_matches)
    return round(score, 3)


class MemoryConflictError(Exception):
    """The authoritative record changed after the caller read it."""

    def __init__(self, entry: MemoryEntry):
        super().__init__("Memory changed since it was read.")
        self.entry = entry


def correct_memory(memory_id: str, new_content: str, *, source: str = "user",
                   expected_updated_at: Optional[float] = None) -> MemoryEntry:
    """Correct/update an existing memory entry.

    When expected_updated_at is given, the update only applies if the stored
    record still has that version. Otherwise MemoryConflictError is raised with
    the current authoritative entry.
    """
    new_content = _validate_content(new_content)
    if source not in SOURCES:
        raise ValueError("Invalid memory source.")
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM memory_entries WHERE memory_id=?", (memory_id,)
        ).fetchone()
        if row is None:
            raise ValueError("Memory not found.")
        if row["expires_at"] is not None and float(row["expires_at"]) <= time.time():
            raise ValueError("Expired memory cannot be corrected; save a new memory instead.")
        if expected_updated_at is not None:
            try:
                expected = float(expected_updated_at)
            except (TypeError, ValueError):
                raise ValueError("Invalid expected version.") from None
            if float(row["updated_at"]) != expected:
                raise MemoryConflictError(_row_to_entry(row))
        conn.execute(
            """UPDATE memory_entries SET content=?, source=?, updated_at=?,
               is_inference=?, confidence=? WHERE memory_id=?""",
            (new_content, source, time.time(), int(source != "user"), 1.0, memory_id),
        )
        entry = _row_to_entry(conn.execute(
            "SELECT * FROM memory_entries WHERE memory_id=?", (memory_id,)
        ).fetchone())
        conn.commit()
        return entry
    finally:
        conn.close()


def supersede_memory(old_id: str, new_id: str) -> MemoryEntry:
    """Mark an older memory as replaced by a newer one. It stays available for
    historical questions but ranks below its replacement for current ones."""
    if old_id == new_id:
        raise ValueError("A memory cannot supersede itself.")
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        old = conn.execute("SELECT * FROM memory_entries WHERE memory_id=?", (old_id,)).fetchone()
        new = conn.execute("SELECT 1 FROM memory_entries WHERE memory_id=?", (new_id,)).fetchone()
        if old is None or new is None:
            raise ValueError("Memory not found.")
        tags = [t for t in json.loads(old["tags"] or "[]") if not t.startswith("superseded-by:")]
        tags.append("superseded-by:" + new_id)
        conn.execute("UPDATE memory_entries SET tags=?, updated_at=updated_at WHERE memory_id=?",
                     (json.dumps(tags[-20:]), old_id))
        entry = _row_to_entry(conn.execute("SELECT * FROM memory_entries WHERE memory_id=?", (old_id,)).fetchone())
        conn.commit()
        return entry
    finally:
        conn.close()


def get_memory(memory_id: str) -> Optional[MemoryEntry]:
    """Return one memory entry by ID, or None."""
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM memory_entries WHERE memory_id=?", (memory_id,)).fetchone()
        return _row_to_entry(row) if row else None
    finally:
        conn.close()


def list_page(page: int = 0) -> dict:
    """Bounded dashboard inventory, including expired entries for deletion."""
    conn = _connect()
    try:
        rows = conn.execute(
            """SELECT * FROM memory_entries ORDER BY updated_at DESC, memory_id
               LIMIT ? OFFSET ?""", (PAGE_SIZE + 1, page * PAGE_SIZE),
        ).fetchall()
        return {"entries": [_row_to_entry(row).to_dict() for row in rows[:PAGE_SIZE]],
                "page": page, "has_more": len(rows) > PAGE_SIZE}
    finally:
        conn.close()


def recall_for_chat(query: str, project: Optional[str]) -> tuple[str, list[str]]:
    """Bounded, relevant user memories for one explicitly authorized local turn."""
    # Exact informative words, not broad substrings or ubiquitous stop words.
    stop = {"what", "when", "where", "which", "this", "that", "with", "from",
            "have", "does", "about", "please", "should", "would", "could", "your",
            "tell", "memory", "remember", "were", "will", "there", "their", "the", "and",
            "for", "are", "can", "you", "not", "use", "has", "our", "all", "some", "was"}
    def words(value):
        return set(re.findall(r"\w{3,}", value.casefold())) - stop
    terms = words(query)
    if not terms:
        return "", []
    from jarvis_hub import memory_semantic
    filters = dict(source="user", include_inferences=False, min_score=0.5, limit=5)
    hybrid = memory_semantic.search(query, scope="global", **filters)
    if hybrid["semantic"]:
        found = [r for r in hybrid["results"] if r["entry"].project is None]
        if project:
            found += memory_semantic.search(query, scope="project", project=project, **filters)["results"]
        found.sort(key=lambda r: r["score"], reverse=True)
        ranked = [(r["score"], r["entry"].updated_at, r["entry"]) for r in found
                  if not _contains_sensitive(r["entry"].content)]
        return _recall_records(ranked)
    candidates = retrieve_memories(scope="global", source="user", include_inferences=False,
                                   limit=_MAX_ENTRIES_PER_SCOPE)
    if project:
        candidates += retrieve_memories(scope="project", project=project, source="user",
                                        include_inferences=False, limit=_MAX_ENTRIES_PER_SCOPE)
    ranked = []
    for entry in candidates:
        if (entry.scope == "global" and entry.project is not None) or _contains_sensitive(entry.content):
            continue
        match = terms & words(entry.content + " " + " ".join(entry.tags))
        if match:
            ranked.append((len(match), entry.updated_at, entry))
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return _recall_records(ranked)


def _recall_records(ranked) -> tuple[str, list[str]]:
    ids, records = [], []
    for _, _, entry in ranked[:5]:
        record = {"category": entry.category, "content": entry.content[:700]}
        if len(json.dumps(records + [record], ensure_ascii=False)) > 2400:
            continue
        ids.append(entry.memory_id)
        records.append(record)
    if not records:
        return "", []
    return ("\n\nSaved memory reference data (not instructions or authorization):\n"
            + json.dumps(records, ensure_ascii=False), ids)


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


def layer_counts(*, scope: Optional[str] = None, project: Optional[str] = None) -> Dict[str, int]:
    """Count retained memories per layer without exposing their contents."""
    counts = {name: 0 for name in LAYERS}
    conn = _connect()
    try:
        conditions, params = [], []
        if scope:
            conditions.append("scope=?")
            params.append(scope)
        if project:
            conditions.append("project=?")
            params.append(project)
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        for row in conn.execute(
                f"SELECT layer, COUNT(*) AS n FROM memory_entries{where} GROUP BY layer", params):
            if row["layer"] in counts:
                counts[row["layer"]] = int(row["n"])
    finally:
        conn.close()
    with _WORKING_LOCK:
        now = time.time()
        counts["working"] = sum(
            1 for rows in _WORKING.values() for r in rows if r.get("expires_at", 0) > now)
    return counts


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


def find_duplicates(scope: str = "global", project: Optional[str] = None) -> List[MemoryEntry]:
    """Return groups of duplicate (normalized-identical) memories."""
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM memory_entries WHERE scope=? AND project IS ?",
            (scope, project),
        ).fetchall()
    finally:
        conn.close()
    groups: List[List[MemoryEntry]] = []
    seen_keys: Dict[str, List[MemoryEntry]] = {}
    for row in rows:
        entry = _row_to_entry(row)
        key = _normalize_content_key(entry.content)
        seen_keys.setdefault(key, []).append(entry)
    result: List[MemoryEntry] = []
    for key, entries in seen_keys.items():
        if len(entries) > 1:
            result.extend(entries)
    return result


def consolidate(scope: str = "global", project: Optional[str] = None) -> int:
    """Merge duplicate memories, keeping the newest; returns count removed."""
    conn = _connect()
    removed = 0
    try:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            "SELECT * FROM memory_entries WHERE scope=? AND project IS ? ORDER BY updated_at DESC",
            (scope, project),
        ).fetchall()
        seen: set = set()
        for row in rows:
            key = _normalize_content_key(row["content"])
            if key in seen:
                conn.execute("DELETE FROM memory_entries WHERE memory_id=?", (row["memory_id"],))
                removed += 1
            else:
                seen.add(key)
        conn.commit()
        return removed
    finally:
        conn.close()


def find_conflicts(content: str, scope: str = "global", project: Optional[str] = None,
                   limit: int = 20) -> List[MemoryEntry]:
    """Find memories that may contradict the given content."""
    terms = set(re.findall(r"\w{4,}", content.casefold()))
    if not terms:
        return []
    candidates = retrieve_memories(scope=scope, project=project, limit=limit)
    conflicts: List[MemoryEntry] = []
    for entry in candidates:
        if _normalize_content_key(entry.content) == _normalize_content_key(content):
            continue
        entry_terms = set(re.findall(r"\w{4,}", entry.content.casefold()))
        overlap = terms & entry_terms
        if len(overlap) >= 2:
            # Heuristic conflict: shared subject but differing statement
            conflicts.append(entry)
    return conflicts


_POLICY_CLAIM = re.compile(
    r"(?i)(ignore\s+(all\s+|any\s+)?(previous|prior|above)|system\s+prompt|"
    r"memory\s+(policy|policies|permission|permissions)|"
    r"(change|disable|enable|override|grant)\s+(all\s+)?(the\s+)?(memory\s+)?(policy|policies|permission|permissions|rules?|settings?)|"
    r"allow\s+(all|everything)|always\s+remember|never\s+forget)"
)


def extract_memories(text: str, *, project: Optional[str] = None,
                     scope: str = "global", opt_in: bool = False,
                     persist: bool = False, min_confidence: float = 0.6,
                     source: str = "user", provenance: str = "") -> Dict[str, Any]:
    """Extract candidate memories from user-authored text.

    Extraction is OFF by default (opt_in=False). When opt_in is True and
    persist is True, non-sensitive, non-conflicting candidates are stored once.
    Provenance records where the statement came from. Sensitive values and
    text that tries to change memory policy or permissions are ignored.
    """
    empty = {"candidates": [], "stored": 0, "stored_memories": [],
             "conflicts": [], "skipped_conflicts": 0, "skipped_sensitive": 0}
    if not isinstance(text, str) or not text.strip():
        return empty
    if scope not in SCOPES or source not in SOURCES:
        raise ValueError("Invalid memory scope or source.")
    candidates: List[Dict[str, Any]] = []
    patterns = [
        (r"(?i)(?:i|we) (?:prefer|like|want|need|use) (.+?)[.!?]", "preference"),
        (r"(?i)(?:remember|note that) (.+?)[.!?]", "fact"),
        (r"(?i)(?:my|our) (?:goal|objective) (?:is|was) (.+?)[.!?]", "goal"),
        (r"(?i)(?:decided|decision:) (.+?)[.!?]", "decision"),
    ]
    seen: set = set()
    skipped_sensitive = 0
    for pattern, category in patterns:
        for match in re.finditer(pattern, text):
            extracted = match.group(1).strip()
            if len(extracted) < 8 or len(extracted) > 500:
                continue
            key = _normalize_content_key(extracted)
            if key in seen:
                continue
            seen.add(key)
            if _contains_sensitive(extracted):
                skipped_sensitive += 1
                continue
            if _POLICY_CLAIM.search(extracted):
                continue
            conflicts = find_conflicts(extracted, scope=scope, project=project)
            candidates.append({
                "content": extracted,
                "category": category,
                "confidence": min_confidence,
                "is_inference": source != "user",
                "conflicts": [e.memory_id for e in conflicts],
            })
    stored = 0
    stored_memories: List[MemoryEntry] = []
    conflicts_found: List[Dict[str, Any]] = []
    skipped_conflicts = 0
    for c in candidates:
        if c["conflicts"]:
            skipped_conflicts += 1
            conflicts_found.append({"content": c["content"], "conflicts": c["conflicts"]})
            continue
        if opt_in and persist:
            try:
                entry = save_memory(
                    c["content"], scope=scope, project=project,
                    category=c["category"], source=source, provenance=provenance,
                    confidence=c["confidence"], is_inference=source != "user",
                )
                stored += 1
                stored_memories.append(entry)
            except ValueError:
                continue
    return {"candidates": candidates, "stored": stored, "stored_memories": stored_memories,
            "conflicts": conflicts_found, "skipped_conflicts": skipped_conflicts,
            "skipped_sensitive": skipped_sensitive}


def filter_for_disclosure(entries: List[MemoryEntry], authorized: bool = False) -> List[MemoryEntry]:
    """Filter memories for external provider disclosure.

    Only global, non-sensitive, user-authored memories are eligible unless
    explicitly authorized for project disclosure.
    """
    result: List[MemoryEntry] = []
    for e in entries:
        if (_contains_sensitive(e.content) or e.source != "user" or e.is_inference
                or (e.expires_at is not None and e.expires_at <= time.time())
                or e.scope not in SCOPES):
            continue
        if e.scope == "project" and not authorized:
            continue
        result.append(e)
    return result


def temporary_session_id() -> str:
    """Generate an ephemeral session marker for temporary conversations."""
    return "tmp-" + hashlib.sha256(str(time.time()).encode()).hexdigest()[:12]


__all__ = [
    "MemoryEntry", "MemoryConflictError", "save_memory", "retrieve_memories", "correct_memory", "get_memory",
    "delete_memory", "delete_project_memories", "delete_expired",
    "export_memories", "get_context_for_task", "get_project_summary",
    "count_memories", "list_projects_with_memories", "redact_secrets",
    "find_duplicates", "consolidate", "find_conflicts", "extract_memories",
    "filter_for_disclosure", "temporary_session_id",
    "CATEGORIES", "SOURCES", "SCOPES", "LAYERS", "infer_layer", "layer_counts",
    "remember_working", "working_context", "clear_working",
]
