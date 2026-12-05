import asyncio
from datetime import date, timedelta
from types import SimpleNamespace

from ai_jarvis.core import memory as memory_module
from ai_jarvis.core.memory import MemorySystem
from ai_jarvis.skills.tasks import TaskSkill


def make_memory(monkeypatch, tmp_path):
    monkeypatch.setattr(memory_module, "_VECTOR_AVAILABLE", False)
    monkeypatch.setattr(memory_module, "VECTOR_MEMORY_ENABLED", False)
    return MemorySystem(tmp_path)


def make_skill(memory):
    skill = TaskSkill(orchestrator=SimpleNamespace(memory=memory))
    skill.setup()
    return skill


def run(skill, text):
    command = skill.match(text)
    assert command is not None, text
    return asyncio.run(skill.execute(command, text))


def test_memory_task_delegation_and_restart(monkeypatch, tmp_path):
    memory = make_memory(monkeypatch, tmp_path)
    memory.add_task("Buy milk")
    memory.add_task("Call mom", due_at="2026-12-31")

    assert memory.complete_task_by_title("milk") == "Buy milk"
    assert memory.complete_task_by_title("nonexistent") is None

    restarted = make_memory(monkeypatch, tmp_path)
    pending = restarted.list_tasks()
    assert [t["title"] for t in pending] == ["Call mom"]


def test_task_skill_add_list_complete_flow(monkeypatch, tmp_path):
    memory = make_memory(monkeypatch, tmp_path)
    skill = make_skill(memory)
    tomorrow = (date.today() + timedelta(days=1)).isoformat()

    added = run(skill, "add task call mom due tomorrow")
    assert added.success is True
    assert "call mom" in added.response.lower()
    assert tomorrow in added.response

    assert run(skill, "add task buy milk").success is True

    listed = run(skill, "list my tasks")
    assert listed.success is True
    assert "call mom" in listed.response
    assert "buy milk" in listed.response

    done = run(skill, "complete task buy milk")
    assert done.success is True
    assert "buy milk" in done.response.lower()

    listed_again = run(skill, "list my tasks")
    assert "buy milk" not in listed_again.response


def test_task_skill_complete_unknown_task_fails_cleanly(monkeypatch, tmp_path):
    skill = make_skill(make_memory(monkeypatch, tmp_path))
    result = run(skill, "complete task fly to the moon")
    assert result.success is False
    assert "couldn't find" in result.response
