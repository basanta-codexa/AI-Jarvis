"""
Hybrid memory system:
- Conversation history (JSON, atomic writes, corrupt file backed up)
- Semantic vector memory (ChromaDB) when installed:
  pip install -e ".[vector]"  — otherwise SQLite-backed notes are used
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

try:
    import chromadb
    _VECTOR_AVAILABLE = True
except ImportError:
    _VECTOR_AVAILABLE = False

from ai_jarvis.config.settings import VECTOR_MEMORY_ENABLED
from ai_jarvis.core.sqlite_memory import SQLiteMemoryStore, fact_key as _fact_key

COLLECTION_NAME = "jarvis_memory"
MAX_HISTORY = 500

# Words that carry no recall signal in a natural-language question.
_STOPWORDS = frozenset({
    "a", "an", "the", "is", "are", "was", "were", "be", "been",
    "do", "does", "did", "i", "me", "my", "you", "your", "it", "its",
    "to", "of", "for", "in", "on", "at", "with", "about", "from",
    "what", "who", "when", "where", "why", "how", "which", "tell",
    "please", "that", "this", "have", "has", "had",
})


def _tokens(text: str) -> set[str]:
    return {
        word for word in re.findall(r"[a-z0-9]+", text.lower())
        if word not in _STOPWORDS
    }


# Only explicit, durable self-statements are auto-saved. Questions, commands
# and transient moods ("I am happy") are deliberately ignored.
# Each entry: (pattern, head-builder, value-group-index or 0 for "whole match").
_FACT_PATTERNS = [
    (
        re.compile(r"\bmy (favourite|favorite)\s+([a-z][a-z ]*?)\s+is\s+(.+)", re.IGNORECASE),
        lambda m: f"My {m.group(1).lower()} {m.group(2).strip()} is",
        3,
    ),
    (
        re.compile(r"\bmy name is\s+(.+)", re.IGNORECASE),
        lambda m: "My name is",
        1,
    ),
    (
        re.compile(r"\bi live in\s+(.+)", re.IGNORECASE),
        lambda m: "I live in",
        1,
    ),
    (
        re.compile(r"\bi am from\s+(.+)", re.IGNORECASE),
        lambda m: "I am from",
        1,
    ),
    (
        re.compile(r"\bi am\s+(\d{1,3})\s+years old\b", re.IGNORECASE),
        lambda m: f"I am {m.group(1)} years old",
        0,
    ),
    (
        re.compile(r"\bi (like|love|prefer)\s+(.+)", re.IGNORECASE),
        lambda m: f"I {m.group(1).lower()}",
        2,
    ),
]

_NON_FACT_VALUES = frozenset({
    "what", "who", "where", "when", "why", "how", "you", "it", "that", "this",
})
_COMMAND_PREFIXES = (
    "what", "who", "where", "when", "why", "how", "do ", "does ", "is ",
    "are ", "can ", "could ", "tell", "explain", "remember", "open",
    "search", "send", "find", "close",
)


def _clean_fact_value(value: str) -> str | None:
    first_sentence = re.split(r"[.!?](?:\s|$)", value.strip())[0].strip()
    cleaned = first_sentence.strip().strip(",").strip()
    if len(cleaned) < 2 or len(cleaned) > 80:
        return None
    if cleaned.lower() in _NON_FACT_VALUES or "?" in cleaned:
        return None
    return cleaned


def extract_durable_fact(text: str) -> str | None:
    """Return a normalized durable fact from a clear self-statement, or None."""
    if not text or "?" in text:
        return None
    lower = text.lower().strip()
    if lower.startswith(_COMMAND_PREFIXES):
        return None
    for pattern, head_builder, value_group in _FACT_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        head = head_builder(match).strip()
        if value_group == 0:
            return f"{head}."
        cleaned_value = _clean_fact_value(match.group(value_group))
        if cleaned_value is None:
            return None
        return f"{head} {cleaned_value}."
    return None


class MemorySystem:
    """Hybrid memory: vector store for facts + JSON for conversation history."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.history_file = self.data_dir / "conversation.json"
        self.archive_file = self.data_dir / "conversation.archive.json"
        self.chroma_dir = self.data_dir / "chroma_db"
        self._history: list[dict] = self._load_history()

        self._client = None
        self._collection = None
        self._fallback_notes: list[str] = []

        # Durable structured facts (SQLite). Basic-mode notes used to live
        # only in RAM and vanish on restart; SQLite fixes that. A failure
        # here must never break conversation memory.
        self._sqlite: SQLiteMemoryStore | None = None
        try:
            self._sqlite = SQLiteMemoryStore(self.data_dir / "memory.db")
            removed = self._sqlite.deduplicate()
            if removed:
                logger.info("Removed %d duplicate stored fact(s)", removed)
            stored = self._sqlite.list_recent(limit=1000)
            self._fallback_notes = [row["content"] for row in reversed(stored)]
        except Exception as e:
            logger.warning("SQLite store unavailable: %s", e)
            self._sqlite = None
        # Dedupe guard: the same fact can arrive via explicit "remember",
        # auto-extraction, and the AI's remember_fact tool in one turn.
        self._fact_keys = {_fact_key(note) for note in self._fallback_notes}

        if VECTOR_MEMORY_ENABLED and _VECTOR_AVAILABLE:
            self._init_vector()

    def _init_vector(self):
        try:
            self.chroma_dir.mkdir(parents=True, exist_ok=True)
            self._client = chromadb.PersistentClient(path=str(self.chroma_dir))
            self._collection = self._client.get_or_create_collection(COLLECTION_NAME)
            # ChromaDB supplies its own default embeddings; no extra model
            # download or embedding library is needed.
            logger.info("Vector store initialized (ChromaDB)")
        except Exception as e:
            logger.warning("Vector init failed: %s", e)
            self._collection = None
            self._client = None

    # ── Conversation history ────────────────────────────────────────

    def _load_history(self) -> list[dict]:
        if not self.history_file.exists():
            return []
        try:
            data = json.loads(self.history_file.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            # Never silently drop history — move the corrupt file aside with a
            # unique name so a later corruption cannot overwrite an older copy.
            # Windows clock resolution is ~15ms, so a timestamp alone can
            # collide for two rapid failures — add a UUID to stay unique.
            stamp = datetime.now().strftime("%Y%m%d%H%M%S%f")
            unique = f"{stamp}-{uuid.uuid4().hex[:8]}"
            backup = self.history_file.with_name(
                f"{self.history_file.stem}.corrupt.{unique}.bak"
            )
            try:
                os.replace(self.history_file, backup)
                logger.warning("History file was corrupt; saved as %s", backup.name)
            except OSError:
                logger.error("History file was corrupt and could not be backed up")
            return []

    @staticmethod
    def _atomic_write_json(path: Path, data) -> None:
        """Write JSON via temp file + fsync + atomic replace (crash-safe)."""
        tmp = path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            handle.write(json.dumps(data, indent=2, ensure_ascii=False))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)     # atomic on same filesystem

    def save_history(self):
        self._atomic_write_json(self.history_file, self._history)

    def add_message(self, role: str, content: str):
        entry = {
            "role": role,
            "content": content,
            "timestamp": datetime.now().isoformat(),
        }
        self._history.append(entry)
        if len(self._history) > MAX_HISTORY:
            self._archive_history(self._history[:-MAX_HISTORY])
            self._history = self._history[-MAX_HISTORY:]
        self.save_history()

    def _archive_history(self, entries: list[dict]) -> None:
        """Persist messages rotated out of the active history."""
        archived = []
        if self.archive_file.exists():
            try:
                data = json.loads(self.archive_file.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    archived = data
            except Exception:
                stamp = datetime.now().strftime("%Y%m%d%H%M%S%f")
                unique = f"{stamp}-{uuid.uuid4().hex[:8]}"
                corrupt = self.archive_file.with_name(
                    f"{self.archive_file.stem}.corrupt.{unique}.bak"
                )
                os.replace(self.archive_file, corrupt)
        archived.extend(entries)
        self._atomic_write_json(self.archive_file, archived)

    def get_recent(self, n: int = 10) -> list[dict]:
        return self._history[-n:]

    def get_all_history(self) -> list[dict]:
        return self._history

    # ── Semantic memory (RAG) ──────────────────────────────────────

    def remember(self, text: str, metadata: dict | None = None) -> str:
        """Store a fact in vector memory (or fallback list)."""
        key = _fact_key(text)
        if key and key in self._fact_keys:
            return f"Already noted: {text[:60]}"
        if key:
            self._fact_keys.add(key)
        # Always keep a durable structured copy in SQLite (best effort).
        if self._sqlite is not None:
            try:
                self._sqlite.add(text, source="remember")
            except Exception as e:
                logger.warning("SQLite save failed: %s", e)
        if self._collection:
            mem_id = str(uuid.uuid4())
            self._collection.add(
                documents=[text],
                metadatas=[metadata or {"timestamp": datetime.now().isoformat()}],
                ids=[mem_id],
            )
            return f"Locked into memory: {text[:60]}"
        self._fallback_notes.append(text)
        return f"Noted: {text[:60]}"

    def recall(self, query: str, n: int = 5) -> list[str]:
        """Semantically search memory for relevant facts."""
        if self._collection:
            results = self._collection.query(
                query_texts=[query],
                n_results=n,
                include=["documents", "metadatas"],
            )
            docs = results.get("documents", [[]])[0]
            return docs if docs else ["No relevant memories found."]
        query_lower = query.lower()
        query_tokens = _tokens(query)
        if not query_tokens:
            return ["No relevant memories found."]

        scored: list[tuple[int, int, str]] = []
        for index, note in enumerate(self._fallback_notes):
            if query_lower in note.lower():
                score = 100 + len(query_tokens)   # exact phrase wins
            else:
                score = len(query_tokens & _tokens(note))
            if score:
                scored.append((score, index, note))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [note for _, _, note in scored[:n]] or ["No relevant memories found."]

    def forget_all(self) -> str | None:
        """Erase everything, including the on-disk vector database.

        Returns None on full success, or an error string if the vector store
        could not be wiped. Conversation history is cleared either way.
        """
        self._fallback_notes = []
        self._fact_keys = set()
        sqlite_error = None
        if self._sqlite is not None:
            try:
                self._sqlite.forget_all()
            except Exception as e:
                sqlite_error = f"structured memory could not be erased ({e})"
        self._history = []
        self.save_history()
        if self.archive_file.exists():
            self.archive_file.unlink()

        vector_error = None
        if self._client is not None or self.chroma_dir.exists():
            close = getattr(self._client, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass
            self._client = None
            self._collection = None
            try:
                shutil.rmtree(self.chroma_dir)
            except OSError as e:
                vector_error = f"vector store could not be erased ({e})"

        if VECTOR_MEMORY_ENABLED and _VECTOR_AVAILABLE:
            self._init_vector()   # recreate an empty store for continued use
        if vector_error and sqlite_error:
            return f"{vector_error}; {sqlite_error}"
        return vector_error or sqlite_error

    # ── Tasks (Stage 10, backed by SQLite) ──────────────────────────

    def add_task(self, title: str, due_at: str | None = None) -> str:
        if self._sqlite is None:
            raise RuntimeError("task storage unavailable")
        return self._sqlite.add_task(title, due_at=due_at)

    def list_tasks(self, status: str | None = "pending") -> list[dict]:
        if self._sqlite is None:
            return []
        return self._sqlite.list_tasks(status=status)

    def complete_task_by_title(self, fragment: str) -> str | None:
        """Complete the first pending task matching *fragment*; return its title."""
        if self._sqlite is None:
            return None
        needle = (fragment or "").strip().lower()
        if not needle:
            return None
        pending = self._sqlite.list_tasks(status="pending", limit=100)
        match = next(
            (t for t in pending if t["title"].lower() == needle),
            next((t for t in pending if needle in t["title"].lower()), None),
        )
        if match is None:
            return None
        self._sqlite.complete_task(match["id"])
        return match["title"]

    def get_stats(self) -> dict:
        return {
            "total_messages": len(self._history),
            "vector_memory": "online" if self._collection else "offline",
            "structured_memories": self._sqlite.count() if self._sqlite else 0,
        }
