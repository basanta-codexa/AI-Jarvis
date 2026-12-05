"""SQLite-backed structured memory (goal Stage 5).

Durable structured facts (category, importance, timestamps) stored locally.
`MemorySystem` wires this in as the durable copy behind basic-mode recall,
alongside JSON conversation history and optional ChromaDB semantic memory.
"""
from __future__ import annotations

import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path


def fact_key(text: str) -> str:
    """Normalized identity of a fact, ignoring case and punctuation."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", text.lower())).strip()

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
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    due_at TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_status_due
    ON tasks(status, due_at);
CREATE TABLE IF NOT EXISTS action_logs (
    id TEXT PRIMARY KEY,
    tool_name TEXT NOT NULL,
    input_json TEXT,
    result_json TEXT,
    approved INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_action_logs_created
    ON action_logs(created_at);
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

    def deduplicate(self) -> int:
        """Delete normalized-duplicate rows, keeping the earliest of each.

        Returns how many rows were removed. Safe on an empty store.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, content FROM memories"
                " ORDER BY created_at ASC, rowid ASC"
            ).fetchall()
            seen: set[str] = set()
            duplicate_ids = []
            for row in rows:
                key = fact_key(row["content"])
                if key and key in seen:
                    duplicate_ids.append(row["id"])
                elif key:
                    seen.add(key)
            if duplicate_ids:
                self._conn.executemany(
                    "DELETE FROM memories WHERE id = ?",
                    [(mid,) for mid in duplicate_ids],
                )
                self._conn.commit()
            return len(duplicate_ids)

    # ── Tasks (Stage 10 foundation; not wired into chat yet) ────────

    def add_task(self, title: str, due_at: str | None = None) -> str:
        text = (title or "").strip()
        if not text:
            raise ValueError("task title must not be empty")
        due = due_at.strip() if isinstance(due_at, str) and due_at.strip() else None
        task_id = uuid.uuid4().hex
        created_at = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._conn.execute(
                "INSERT INTO tasks (id, title, status, due_at, created_at)"
                " VALUES (?, ?, 'pending', ?, ?)",
                (task_id, text, due, created_at),
            )
            self._conn.commit()
        return task_id

    def list_tasks(self, status: str | None = None, limit: int = 20) -> list[dict]:
        query = (
            "SELECT id, title, status, due_at, created_at, completed_at FROM tasks"
        )
        params: tuple = ()
        if status:
            query += " WHERE status = ?"
            params = (status,)
        query += " ORDER BY (due_at IS NULL), due_at ASC, created_at ASC, rowid ASC LIMIT ?"
        with self._lock:
            rows = self._conn.execute(query, (*params, limit)).fetchall()
        return [dict(row) for row in rows]

    def complete_task(self, task_id: str) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE tasks SET status = 'completed', completed_at = ? WHERE id = ?",
                (datetime.now(timezone.utc).isoformat(), task_id),
            )
            self._conn.commit()
            return cursor.rowcount > 0

    def delete_task(self, task_id: str) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM tasks WHERE id = ?", (task_id,)
            )
            self._conn.commit()
            return cursor.rowcount > 0

    # ── Audit log (Stage 12 foundation) ─────────────────────────────

    def log_action(
        self,
        tool_name: str,
        input_json: str | None = None,
        result_json: str | None = None,
        approved: int = 1,
    ) -> str:
        log_id = uuid.uuid4().hex
        created_at = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._conn.execute(
                "INSERT INTO action_logs (id, tool_name, input_json, result_json, approved, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (log_id, tool_name, input_json, result_json, approved, created_at),
            )
            self._conn.commit()
        return log_id

    def list_action_logs(self, limit: int = 20) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, tool_name, input_json, result_json, approved, created_at"
                " FROM action_logs ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def forget_all(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM memories")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
