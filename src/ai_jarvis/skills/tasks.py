"""Tasks skill: add, list and complete tasks stored in SQLite."""
from __future__ import annotations

import re
from datetime import date, timedelta

from ai_jarvis.skills.base import BaseSkill, SkillResult


def _split_due(raw: str) -> tuple[str, str | None]:
    """Split 'buy milk due tomorrow' into ('buy milk', '<iso-date>')."""
    match = re.search(r"\s+due\s+(.+)$", raw.strip(), flags=re.IGNORECASE)
    if not match:
        return raw.strip().strip(" .?"), None
    title = raw[: match.start()].strip().strip(" .?")
    due_text = match.group(1).strip().strip(" .?")
    lowered = due_text.lower()
    if lowered == "tomorrow":
        due = (date.today() + timedelta(days=1)).isoformat()
    elif lowered == "today":
        due = date.today().isoformat()
    else:
        due = due_text
    return title, due


class TaskSkill(BaseSkill):
    name = "tasks"
    description = "Add, list and complete tasks"
    version = "2.0.0"

    def setup(self):
        self.register_command(
            r"\b(?:add|new) task\b(.+)",
            self._handle_add,
            "Add a task",
            ["add task buy milk", "add task call mom due tomorrow"],
            priority=15,
        )
        self.register_command(
            r"\b(?:list|show)(?: my)? tasks?\b|\bmy tasks\b",
            self._handle_list,
            "List pending tasks",
            ["list my tasks", "my tasks"],
            priority=15,
        )
        self.register_command(
            r"\b(?:complete|finish) task\b(.+)",
            self._handle_complete,
            "Complete a task by title",
            ["complete task buy milk"],
            priority=15,
        )
        self.register_command(
            r"\bmark task\b(.+?)\s+as done\b",
            self._handle_complete,
            "Mark a task done by title",
            ["mark task buy milk as done"],
            priority=15,
        )

    def _handle_add(self, text: str) -> SkillResult:
        raw = re.sub(r"\b(?:add|new) task\b", "", text, flags=re.IGNORECASE)
        raw = re.sub(r"^\s*(?:called|named|to)\s+", "", raw.strip(), flags=re.IGNORECASE)
        title, due = _split_due(raw)
        if not title:
            return SkillResult(success=False, response="What task should I add?")
        try:
            self.orchestrator.memory.add_task(title, due_at=due)
        except Exception as e:
            return SkillResult(success=False, response=f"Couldn't add the task: {e}")
        suffix = f" (due {due})" if due else ""
        return SkillResult(success=True, response=f"Task added: {title}{suffix}.")

    def _handle_list(self, text: str) -> SkillResult:
        try:
            tasks = self.orchestrator.memory.list_tasks(status="pending")
        except Exception as e:
            return SkillResult(success=False, response=f"Couldn't list tasks: {e}")
        if not tasks:
            return SkillResult(success=True, response="You have no pending tasks.")
        lines = []
        for task in tasks:
            due = f" (due {task['due_at']})" if task.get("due_at") else ""
            lines.append(f"- {task['title']}{due}")
        return SkillResult(
            success=True, response="Your pending tasks:\n" + "\n".join(lines)
        )

    def _handle_complete(self, text: str) -> SkillResult:
        query = re.sub(
            r"\b(?:complete|finish|mark|task|done|as)\b",
            " ", text, flags=re.IGNORECASE,
        )
        query = re.sub(r"\s+", " ", query).strip(" .?")
        if not query:
            return SkillResult(success=False, response="Which task should I complete?")
        try:
            done_title = self.orchestrator.memory.complete_task_by_title(query)
        except Exception as e:
            return SkillResult(success=False, response=f"Couldn't complete the task: {e}")
        if done_title is None:
            return SkillResult(
                success=False,
                response=f"I couldn't find a pending task matching '{query}'.",
            )
        return SkillResult(success=True, response=f"Marked complete: {done_title}.")
