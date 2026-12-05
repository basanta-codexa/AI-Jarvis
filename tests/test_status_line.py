from unittest.mock import Mock

from ai_jarvis.ui import gui as gui_module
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


def _wake_gui(available=True):
    from types import SimpleNamespace

    gui = _gui_with_fake_root()
    gui._listening = False
    gui._wake_enabled = False
    gui._busy = False
    gui._wake_thread = None
    gui.caption_var = SimpleNamespace(set=Mock())
    gui.wake_btn = SimpleNamespace(configure=Mock())
    gui.orch = SimpleNamespace(
        wake_word_available=available,
        wake_word_unavailable_reason="no microphone",
        set_wake_word_enabled=Mock(return_value=available),
    )
    gui._ensure_wake_loop = Mock()
    return gui


def test_toggle_wake_refuses_when_unavailable():
    gui = _wake_gui(available=False)

    gui._toggle_wake()

    assert gui._wake_enabled is False
    gui.orch.set_wake_word_enabled.assert_not_called()
    assert "unavailable" in gui.caption_var.set.call_args.args[0]


def test_toggle_wake_enables_and_disables():
    gui = _wake_gui(available=True)

    gui._toggle_wake()
    assert gui._wake_enabled is True
    gui.orch.set_wake_word_enabled.assert_called_with(True)
    gui._ensure_wake_loop.assert_called_once_with()

    gui._toggle_wake()
    assert gui._wake_enabled is False
    gui.orch.set_wake_word_enabled.assert_called_with(False)


def test_auto_listen_wake_mode_only_clears_busy():
    gui = _wake_gui()
    gui._wake_enabled = True
    gui._busy = True
    gui._start_listening = Mock()

    gui._auto_listen()

    assert gui._busy is False
    gui._start_listening.assert_not_called()

    gui._wake_enabled = False
    gui._auto_listen()
    gui._start_listening.assert_called_once_with()


def test_poll_busy_clears_when_not_speaking_and_reschedules_when_speaking():
    from types import SimpleNamespace

    gui = _wake_gui()
    gui._busy = True
    gui.root.after.reset_mock()
    gui.orch.tts = SimpleNamespace(is_speaking=True)
    gui._poll_busy()
    assert gui._busy is True
    assert gui.root.after.call_args.args[1] == gui._poll_busy

    gui.orch.tts.is_speaking = False
    gui._poll_busy()
    assert gui._busy is False


def test_maybe_auto_wake_respects_setting(monkeypatch):
    gui = _wake_gui()
    gui._toggle_wake = Mock()

    monkeypatch.setattr(gui_module, "WAKE_WORD_ENABLED", True)
    gui._maybe_auto_wake()
    gui._toggle_wake.assert_called_once_with()

    gui._toggle_wake.reset_mock()
    monkeypatch.setattr(gui_module, "WAKE_WORD_ENABLED", False)
    gui._maybe_auto_wake()
    gui._toggle_wake.assert_not_called()


def test_stop_listening_resumes_wake_loop():
    from types import SimpleNamespace

    gui = _wake_gui()
    gui.orch.stt = SimpleNamespace(on_speech_start=Mock())
    gui.mic_btn = SimpleNamespace(configure=Mock())
    gui._set_level = Mock()
    gui._listening = True
    gui._wake_enabled = True

    gui._stop_listening("Stopped.")

    assert gui._listening is False
    gui._ensure_wake_loop.assert_called_once_with()


def test_on_close_stops_wake_and_shuts_down():
    gui = _wake_gui()
    gui._wake_enabled = True
    gui.root.destroy = Mock()
    gui.orch.shutdown = Mock()

    gui._on_close()

    assert gui._wake_enabled is False
    gui.orch.shutdown.assert_called_once()
    gui.root.destroy.assert_called_once()


def test_disable_wake_resets_flag_button_and_orchestrator():
    gui = _wake_gui()
    gui._wake_enabled = True

    gui._disable_wake("Wake word off.")

    assert gui._wake_enabled is False
    gui.orch.set_wake_word_enabled.assert_called_with(False)
    assert gui.wake_btn.configure.call_args.kwargs["fg_color"] != "red"
    gui.caption_var.set.assert_called_with("Wake word off.")


def test_maybe_auto_wake_skips_when_already_enabled(monkeypatch):
    gui = _wake_gui()
    gui._wake_enabled = True
    gui._toggle_wake = Mock()
    monkeypatch.setattr(gui_module, "WAKE_WORD_ENABLED", True)

    gui._maybe_auto_wake()

    gui._toggle_wake.assert_not_called()


def test_wake_display_formats_phrase(monkeypatch):
    gui = _wake_gui()
    monkeypatch.setattr(gui_module, "WAKE_WORD_PHRASE", "hey jarvis")
    assert gui._wake_display() == "Hey JARVIS"

    monkeypatch.setattr(gui_module, "WAKE_WORD_PHRASE", "hey computer")
    assert gui._wake_display() == "Hey Computer"


def test_status_line_notes_missing_mic_and_basic_memory():
    line = status_line(make_status("offline", "offline", "offline"))
    assert "no mic" in line
    assert "memory basic" in line
