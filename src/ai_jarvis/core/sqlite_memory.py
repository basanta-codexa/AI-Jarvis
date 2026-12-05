"""SQLite-backed structured memory (Stage 5 foundation).

This module is intentionally NOT wired into the orchestrator yet. It proves
the storage layer for goal Stage 5 (structured memories with category,
importance and timestamps) alongside the existing JSON/Chroma memory, so a
later step can swap storage behind the same interface safely.
"""
from __future__ import annotations

import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'fact',
    importance INTEGER NOT NULL DEFAULT 3,
    source TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memories_created
    ON memories(created_at);
"""


class SQLiteMemoryStore:
    """Durable structured facts in a single local SQLite file."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def add(
        self,
        content: str,
        category: str = "fact",
        importance: int = 3,
        source: str | None = None,
    ) -> str:
        text = (content or "").strip()
        if not text:
            raise ValueError("memory content must not be empty")
        if not 1 <= importance <= 5:
            raise ValueError("importance must be between 1 and 5")
        memory_id = uuid.uuid4().hex
        created_at = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._conn.execute(
                "INSERT INTO memories (id, content, category, importance, source, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (memory_id, text, category, importance, source, created_at),
            )
            self._conn.commit()
        return memory_id

    def list_recent(self, limit: int = 10) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, content, category, importance, source, created_at"
                " FROM memories ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def search(self, term: str, limit: int = 5) -> list[dict]:
        needle = (term or "").strip()
        if not needle:
            return []
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, content, category, importance, source, created_at"
                " FROM memories WHERE content LIKE ?"
                " ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (f"%{needle}%", limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM memories").fetchone()
        return int(row[0])

    def forget_all(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM memories")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
