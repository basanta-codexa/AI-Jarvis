"""Proactive reminders (Stage 11 foundation).

Pure checker over task dicts: given the current time, return human-readable
reminders for pending tasks that are overdue or due within 24 hours.
Scheduling/notification wiring comes in a later step; this logic is fully
testable in isolation.
"""
from __future__ import annotations

from datetime import datetime, timedelta


def _parse_due(raw) -> datetime | None:
    try:
        return datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def due_task_reminders(tasks, now: datetime | None = None) -> list[str]:
    """Return reminder strings for overdue / due-within-24h pending tasks."""
    current = now or datetime.now()
    reminders: list[str] = []
    for task in tasks or []:
        if task.get("status", "pending") != "pending":
            continue
        due_raw = task.get("due_at")
        if not due_raw:
            continue
        due = _parse_due(due_raw)
        if due is None:
            continue
        if due.tzinfo is not None:
            # Compare in current's frame: aware stays aware, naive goes local.
            due = due.astimezone(current.tzinfo) if current.tzinfo else (
                due.astimezone().replace(tzinfo=None)
            )
        title = str(task.get("title") or "(untitled task)").strip()
        delta = due - current
        if delta < timedelta(0):
            reminders.append(f"Overdue: {title} (was due {due_raw})")
        elif delta <= timedelta(hours=24):
            reminders.append(f"Due soon: {title} (due {due_raw})")
    return reminders
