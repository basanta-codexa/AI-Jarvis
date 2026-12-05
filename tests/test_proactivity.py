from datetime import datetime

from ai_jarvis.core.proactivity import due_task_reminders

NOW = datetime(2026, 12, 5, 12, 0, 0)


def task(title, due_at=None, status="pending"):
    return {"title": title, "due_at": due_at, "status": status}


def test_overdue_and_due_soon_are_reported():
    reminders = due_task_reminders([
        task("Submit report", "2026-12-04"),
        task("Call mom", "2026-12-06T11:00:00"),
    ], now=NOW)

    assert reminders == [
        "Overdue: Submit report (was due 2026-12-04)",
        "Due soon: Call mom (due 2026-12-06T11:00:00)",
    ]


def test_future_completed_undated_and_invalid_are_ignored():
    reminders = due_task_reminders([
        task("Future thing", "2026-12-07"),                 # >24h away
        task("Already done", "2026-12-04", status="completed"),
        task("No date at all"),
        task("Bad date", "tomorrow-ish"),
    ], now=NOW)

    assert reminders == []


def test_exact_boundaries():
    reminders = due_task_reminders([
        task("Exactly now", "2026-12-05T12:00:00"),
        task("Exactly 24h", "2026-12-06T12:00:00"),
        task("24h and a second", "2026-12-06T12:00:01"),
        task("Capital status", "2026-12-04", status="Pending"),
    ], now=NOW)

    assert reminders == [
        "Due soon: Exactly now (due 2026-12-05T12:00:00)",
        "Due soon: Exactly 24h (due 2026-12-06T12:00:00)",
    ]


def test_timezone_aware_due_dates_are_included():
    reminders = due_task_reminders([
        task("Watch launch", "2026-12-05T18:00:00Z"),
    ], now=NOW)

    assert len(reminders) == 1
    assert "Watch launch" in reminders[0]
