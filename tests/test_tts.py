from unittest.mock import Mock

from ai_jarvis.voice.tts import TTS, _clean_for_speech, _speech_timeout


def make_tts(monkeypatch, speak_now):
    monkeypatch.setattr(TTS, "_check_powershell", staticmethod(lambda: False))
    monkeypatch.setattr(TTS, "_speak_now", speak_now)
    return TTS()


def test_clean_for_speech_removes_dashes_and_markdown():
    raw = "Here's what I can do:\n• Save a note\n• Search memory\n\n-------\n**Bold word** and `code`."
    result = _clean_for_speech(raw)
    assert "-------" not in result
    assert "•" not in result
    assert "**" not in result
    assert "`" not in result
    assert "Bold word and code." in result
    result2 = _clean_for_speech("Hello\n\nWorld.")
    assert result2 == "Hello World."


def test_clean_for_speech_strips_emoji():
    assert _clean_for_speech("Hello 😄 sir ✅") == "Hello sir"
    assert _clean_for_speech("😄") == ""


def test_speak_queues_nothing_for_emoji_only(monkeypatch):
    tts = make_tts(monkeypatch, lambda self, text: None)
    tts.speak("😄")
    assert tts._queue.empty()
    tts.shutdown()


def test_speak_queues_cleaned_text(monkeypatch):
    tts = make_tts(monkeypatch, lambda self, text: None)
    tts.speak("A\n• B\n---")
    assert tts._queue.get_nowait() == "A B"
    tts.shutdown()


def test_speech_timeout_is_generous_enough_not_to_cut_off_speech():
    # The reported failure: 214 words at 175 wpm gave a ~83s timeout and the
    # process was killed mid-sentence. New cap must be well above that.
    text = " ".join(["word"] * 214)
    timeout = _speech_timeout(text)
    assert timeout >= 150
    assert timeout > 214 * 60 / 175  # strictly above the pure speech duration


def test_speech_timeout_has_a_floor_for_short_text():
    assert _speech_timeout("hi") >= 30


def test_is_speaking_tracks_worker_state(monkeypatch):
    seen_during_speech = []
    holder = {}

    def fake_speak(self, text):
        seen_during_speech.append(holder["tts"].is_speaking)

    tts = make_tts(monkeypatch, fake_speak)
    holder["tts"] = tts

    assert tts.is_speaking is False
    tts.speak("checking state")
    tts.wait_idle()
    assert seen_during_speech == [True]
    assert tts.is_speaking is False
    tts.shutdown()


def test_wait_idle_blocks_until_speech_done(monkeypatch):
    spoken = []
    tts = make_tts(monkeypatch, lambda self, text: spoken.append(text))

    tts.speak("Yes, sir?")
    tts.wait_idle()

    assert spoken == ["Yes, sir?"]
    tts.shutdown()


def test_wait_idle_with_empty_queue_returns_immediately(monkeypatch):
    tts = make_tts(monkeypatch, lambda self, text: None)

    tts.wait_idle()  # must not hang

    assert tts.is_speaking is False
    tts.shutdown()


def test_on_idle_fires_when_queue_drains(monkeypatch):
    spoken = []
    tts = make_tts(monkeypatch, lambda self, text: spoken.append(text))
    idle = Mock()
    tts.on_idle = idle

    tts.speak("All systems nominal.")
    tts._queue.join()          # worker marks the item done after on_idle

    assert spoken == ["All systems nominal."]
    idle.assert_called_once()
    tts.shutdown()


def test_on_idle_not_fired_for_shutdown_sentinel(monkeypatch):
    tts = make_tts(monkeypatch, lambda self, text: None)
    idle = Mock()
    tts.on_idle = idle

    tts.shutdown()
    tts._queue.join()

    idle.assert_not_called()
