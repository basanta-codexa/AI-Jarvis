import json

from ai_jarvis.core import memory as memory_module
from ai_jarvis.core.memory import MemorySystem, extract_durable_fact


def make_memory(monkeypatch, tmp_path):
    monkeypatch.setattr(memory_module, "_VECTOR_AVAILABLE", False)
    monkeypatch.setattr(memory_module, "VECTOR_MEMORY_ENABLED", False)
    return MemorySystem(tmp_path)


def test_conversation_history_persists_and_is_capped(monkeypatch, tmp_path):
    memory = make_memory(monkeypatch, tmp_path)

    for index in range(505):
        memory.add_message("user", f"message {index}")

    assert len(memory.get_all_history()) == 500
    assert memory.get_recent(1)[0]["content"] == "message 504"
    assert json.loads(memory.history_file.read_text(encoding="utf-8")) == (
        memory.get_all_history()
    )
    # Rotated-out messages are preserved, not silently erased.
    archived = json.loads(memory.archive_file.read_text(encoding="utf-8"))
    assert len(archived) == 5
    assert archived[0]["content"] == "message 0"
    assert archived[-1]["content"] == "message 4"


def test_save_history_fsyncs_before_replace(monkeypatch, tmp_path):
    from unittest.mock import Mock

    memory = make_memory(monkeypatch, tmp_path)
    fsync = Mock()
    monkeypatch.setattr(memory_module.os, "fsync", fsync)

    memory.add_message("user", "durable hello")

    assert fsync.call_count >= 1
    assert json.loads(memory.history_file.read_text(encoding="utf-8"))


def test_fallback_memory_can_recall_and_forget(monkeypatch, tmp_path):
    memory = make_memory(monkeypatch, tmp_path)
    memory.remember("My favorite tea is jasmine.")
    memory.remember("I prefer quiet mornings.")

    assert memory.recall("jasmine") == ["My favorite tea is jasmine."]
    assert memory.recall("coffee") == ["No relevant memories found."]

    memory.forget_all()

    assert memory.recall("jasmine") == ["No relevant memories found."]
    assert memory.get_all_history() == []


def test_forget_all_also_removes_archive(monkeypatch, tmp_path):
    memory = make_memory(monkeypatch, tmp_path)
    for index in range(502):
        memory.add_message("user", f"message {index}")
    assert memory.archive_file.exists()

    memory.forget_all()

    assert not memory.archive_file.exists()
    assert memory.get_all_history() == []


def test_fallback_recall_matches_rephrased_question(monkeypatch, tmp_path):
    memory = make_memory(monkeypatch, tmp_path)
    memory.remember("My favourite tea is jasmine.")

    assert memory.recall("what tea do I like?") == ["My favourite tea is jasmine."]


def test_fallback_recall_ranks_by_token_overlap(monkeypatch, tmp_path):
    memory = make_memory(monkeypatch, tmp_path)
    memory.remember("I drive a blue car.")
    memory.remember("My blue car needs new tires.")

    results = memory.recall("blue car tires")

    assert results[0] == "My blue car needs new tires."


def test_fallback_recall_ignores_stopword_only_query(monkeypatch, tmp_path):
    memory = make_memory(monkeypatch, tmp_path)
    memory.remember("I like tea.")

    assert memory.recall("what is it?") == ["No relevant memories found."]


def test_basic_facts_survive_restart_via_sqlite(monkeypatch, tmp_path):
    memory = make_memory(monkeypatch, tmp_path)
    memory.remember("My favourite tea is jasmine.")

    # Simulate an app restart: a brand-new MemorySystem on the same data dir.
    restarted = make_memory(monkeypatch, tmp_path)

    assert restarted.recall("what tea do I like?") == ["My favourite tea is jasmine."]
    assert restarted.get_stats()["structured_memories"] == 1


def test_forget_all_wipes_sqlite_facts(monkeypatch, tmp_path):
    memory = make_memory(monkeypatch, tmp_path)
    memory.remember("A secret worth forgetting.")

    memory.forget_all()
    restarted = make_memory(monkeypatch, tmp_path)

    assert restarted._sqlite.count() == 0
    assert restarted.recall("secret") == ["No relevant memories found."]


def test_extract_durable_fact_recognizes_self_statements():
    cases = {
        "my favourite tea is jasmine": "My favourite tea is jasmine.",
        "My favorite color is blue.": "My favorite color is blue.",
        "my name is Basanta": "My name is Basanta.",
        "I live in Bhubaneswar": "I live in Bhubaneswar.",
        "I am from Odisha": "I am from Odisha.",
        "I am 25 years old": "I am 25 years old.",
        "I like coffee": "I like coffee.",
        "I love playing chess": "I love playing chess.",
        "hello, my favourite food is pizza": "My favourite food is pizza.",
    }
    for text, expected in cases.items():
        assert extract_durable_fact(text) == expected, text


def test_extract_durable_fact_ignores_questions_commands_and_transience():
    rejected = [
        "what is my favourite tea?",
        "is my favourite tea jasmine?",
        "remember that I like tea",          # handled by the memory skill
        "I am happy today",                   # transient mood
        "I don't like coffee",                # negated preference pattern
        "tell me about the moon",
        "open notepad",
        "my favourite tea is what?",          # question value
    ]
    for text in rejected:
        assert extract_durable_fact(text) is None, text


def test_remember_deduplicates_fact_across_paths_and_punctuation(monkeypatch, tmp_path):
    memory = make_memory(monkeypatch, tmp_path)

    first = memory.remember("My favourite tea is jasmine.")
    # Same fact via another path (AI tool), different punctuation/case.
    second = memory.remember("my favourite tea is jasmine")

    assert first.startswith("Noted:")
    assert second.startswith("Already noted:")
    assert memory._sqlite.count() == 1

    # Dedupe also survives restart (keys rebuilt from stored facts).
    restarted = make_memory(monkeypatch, tmp_path)
    assert restarted.remember("MY FAVOURITE TEA IS JASMINE").startswith("Already noted:")
    assert restarted._sqlite.count() == 1


def test_startup_cleanup_removes_stored_duplicates(monkeypatch, tmp_path):
    memory = make_memory(monkeypatch, tmp_path)
    # Bypass MemorySystem's dedupe guard by writing raw duplicates,
    # simulating rows created before the guard existed.
    memory._sqlite.add("My favourite tea is jasmine.")
    memory._sqlite.add("My favourite tea is jasmine")

    restarted = make_memory(monkeypatch, tmp_path)

    assert restarted._sqlite.count() == 1
    assert restarted.recall("jasmine tea") == ["My favourite tea is jasmine."]


def test_fallback_recall_respects_result_limit(monkeypatch, tmp_path):
    memory = make_memory(monkeypatch, tmp_path)
    for note in ("tea one", "tea two", "tea three"):
        memory.remember(note)

    assert len(memory.recall("tea", n=2)) == 2
