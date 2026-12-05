import pytest

from ai_jarvis.core.sqlite_memory import SQLiteMemoryStore


def make_store(tmp_path):
    return SQLiteMemoryStore(tmp_path / "memory.db")


def test_add_and_list_recent_newest_first(tmp_path):
    store = make_store(tmp_path)
    first = store.add("My favourite tea is jasmine")
    second = store.add("Meeting at 3pm", category="schedule", importance=5, source="voice")

    recent = store.list_recent()

    assert [m["id"] for m in recent] == [second, first]
    assert recent[0]["category"] == "schedule"
    assert recent[0]["importance"] == 5
    assert recent[0]["source"] == "voice"
    assert recent[0]["created_at"]  # timestamp recorded
    assert store.count() == 2
    store.close()


def test_search_matches_content_case_insensitively(tmp_path):
    store = make_store(tmp_path)
    store.add("I love jasmine tea")
    store.add("I prefer quiet mornings")

    results = store.search("JASMINE")

    assert [r["content"] for r in results] == ["I love jasmine tea"]
    assert store.search("   ") == []
    store.close()


def test_memories_persist_across_reopen(tmp_path):
    db = tmp_path / "memory.db"
    store = SQLiteMemoryStore(db)
    store.add("Durable fact")
    store.close()

    reopened = SQLiteMemoryStore(db)
    assert reopened.count() == 1
    assert reopened.list_recent()[0]["content"] == "Durable fact"
    reopened.close()


def test_forget_all_clears_everything(tmp_path):
    store = make_store(tmp_path)
    store.add("Secret fact")
    store.forget_all()
    assert store.count() == 0
    assert store.list_recent() == []
    store.close()


def test_deduplicate_keeps_earliest_and_removes_variants(tmp_path):
    store = make_store(tmp_path)
    store.add("My favourite tea is jasmine.")
    store.add("my favourite tea is jasmine")       # duplicate, no period
    store.add("MY FAVOURITE TEA IS JASMINE!")      # duplicate, case/punct
    store.add("I live in Odisha")

    removed = store.deduplicate()

    assert removed == 2
    assert store.count() == 2
    contents = [r["content"] for r in store.list_recent()]
    assert "My favourite tea is jasmine." in contents  # earliest kept
    # Idempotent: a second pass removes nothing.
    assert store.deduplicate() == 0
    store.close()


def test_tasks_add_list_and_complete(tmp_path):
    db = tmp_path / "memory.db"
    store = SQLiteMemoryStore(db)
    later = store.add_task("Prepare demo", due_at="2026-12-31")
    sooner = store.add_task("Buy groceries", due_at="2026-01-01")
    undated = store.add_task("Read a book")

    tasks = store.list_tasks()
    # Dated tasks first (soonest due first), undated last.
    assert [t["id"] for t in tasks] == [sooner, later, undated]
    assert tasks[0]["status"] == "pending"
    assert tasks[0]["created_at"]

    assert store.complete_task(sooner) is True
    assert store.complete_task("missing-id") is False
    assert [t["title"] for t in store.list_tasks(status="pending")] == [
        "Prepare demo", "Read a book",
    ]
    completed = store.list_tasks(status="completed")
    assert completed[0]["completed_at"]

    store.close()
    reopened = SQLiteMemoryStore(db)
    assert len(reopened.list_tasks()) == 3   # persisted across reopen
    reopened.close()


def test_tasks_delete_and_validation(tmp_path):
    store = make_store(tmp_path)
    task_id = store.add_task("Temporary task")
    assert store.delete_task(task_id) is True
    assert store.delete_task(task_id) is False
    assert store.list_tasks() == []

    with pytest.raises(ValueError):
        store.add_task("   ")
    store.close()


def test_action_log_roundtrip(tmp_path):
    store = make_store(tmp_path)
    store.log_action("get_time", "{}", "The current local time is 1 PM.")
    store.log_action("whatsapp_send", '{"message": "hi"}', "sent", approved=0)

    logs = store.list_action_logs()

    assert [row["tool_name"] for row in logs] == ["whatsapp_send", "get_time"]
    assert logs[0]["approved"] == 0
    assert logs[0]["created_at"]
    store.close()


def test_add_validates_input(tmp_path):
    store = make_store(tmp_path)
    with pytest.raises(ValueError):
        store.add("   ")
    with pytest.raises(ValueError):
        store.add("x", importance=9)
    store.close()
