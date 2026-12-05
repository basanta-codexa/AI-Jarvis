from unittest.mock import Mock

from ai_jarvis.ui.gui import JarvisGUI, status_line


def make_status(ai="offline", stt="offline", vector="offline", facts=0, wake=None):
    status = {
        "ai": ai,
        "stt": stt,
        "memory": {"vector_memory": vector, "structured_memories": facts},
    }
    if wake is not None:
        status["wake_word"] = wake
    return status


def test_status_line_reports_online_ai_and_available_subsystems():
    assert status_line(make_status("online", "online", "online")) == "Online · mic ready · memory on"


def test_status_line_reports_wake_states():
    on = status_line(make_status(wake={
        "enabled": True, "available": True, "backend": "openwakeword",
    }))
    assert on.endswith("wake on (openWakeWord)")

    ready = status_line(make_status(wake={
        "enabled": False, "available": True, "backend": "transcript",
    }))
    assert ready.endswith("wake ready")

    unavailable = status_line(make_status(wake={
        "enabled": False, "available": False, "backend": "unavailable",
    }))
    assert unavailable.endswith("wake unavailable")


def test_status_line_marks_configured_ai_as_unverified():
    line = status_line(make_status("configured"))
    assert line.startswith("Key set (unverified)")
    assert not line.startswith("Online")


def test_status_line_reports_verified_online_ai():
    assert status_line(make_status("online")).startswith("Online")


def test_status_line_reports_offline_when_provider_unavailable():
    assert status_line(make_status("fallback")).startswith("Offline mode")
    assert status_line(make_status("offline")).startswith("Offline mode")


def _gui_with_fake_root(exists=True, raises=False, closing=False):
    gui = JarvisGUI.__new__(JarvisGUI)

    def winfo_exists():
        if raises:
            raise RuntimeError("main thread is not in main loop")
        return exists

    gui.root = type("R", (), {
        "after": Mock(),
        "winfo_exists": staticmethod(winfo_exists),
    })()
    gui._closing = closing
    return gui


def test_safe_after_schedules_on_live_window():
    gui = _gui_with_fake_root()
    callback = Mock()
    gui._safe_after(0, callback, "x")
    gui.root.after.assert_called_once_with(0, callback, "x")


def test_safe_after_refuses_destroyed_or_raising_root():
    for gui in (_gui_with_fake_root(exists=False), _gui_with_fake_root(raises=True)):
        gui._safe_after(0, Mock())   # must not raise
        gui.root.after.assert_not_called()


def test_safe_after_still_schedules_close_while_closing():
    # Graceful close sets _closing, then schedules _on_close via on_idle.
    gui = _gui_with_fake_root(closing=True)
    gui._safe_after(0, Mock())
    gui.root.after.assert_called_once()


def test_status_line_reports_stored_fact_count():
    assert status_line(make_status(facts=1)).endswith("· 1 fact")
    assert status_line(make_status(facts=12)).endswith("· 12 facts")
    assert "fact" not in status_line(make_status(facts=0))


def test_status_line_notes_missing_mic_and_basic_memory():
    line = status_line(make_status("offline", "offline", "offline"))
    assert "no mic" in line
    assert "memory basic" in line
