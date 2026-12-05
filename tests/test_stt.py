import numpy as np
import pytest
from unittest.mock import Mock

from ai_jarvis.voice import stt


def test_rms_of_silence_is_zero():
    assert stt._rms(np.zeros((480, 1), dtype=np.int16)) == 0.0


def test_rms_of_constant_signal_matches_amplitude():
    block = np.full((480, 1), 1000, dtype=np.int16)
    assert stt._rms(block) == pytest.approx(1000.0, rel=1e-3)


def test_rms_of_empty_block_is_zero():
    assert stt._rms(np.array([], dtype=np.int16).reshape(0, 1)) == 0.0


def test_stt_constructs_and_reports_boolean_availability():
    instance = stt.STT()
    assert isinstance(instance.is_available, bool)
    if not instance.is_available:
        assert instance.unavailable_reason  # always explains why


class FakeStream:
    """Yields scripted sound levels (int16 amplitudes) block by block."""

    def __init__(self, amplitudes):
        self._amplitudes = list(amplitudes)
        self._index = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, block_size):
        amp = self._amplitudes[self._index] if self._index < len(self._amplitudes) else 0
        self._index += 1
        return np.full((block_size, 1), amp, dtype=np.int16), False


def make_stt_instance():
    instance = stt.STT.__new__(stt.STT)   # skip device query — unit test the VAD only
    instance.recognizer = None
    instance.mic_available = True
    instance._unavailable_reason = ""
    instance.last_error = None
    instance.on_speech_start = Mock()
    instance.on_volume = Mock()
    instance._cached_threshold = 1000.0
    return instance


def test_capture_fires_speech_start_and_volume():
    instance = make_stt_instance()
    blocks = [0] * 10 + [2000] * 40 + [0] * 40   # onset, then ~1.2s of silence
    stream = FakeStream(blocks)

    frames = instance._capture_phrase(stream, 1000.0)

    assert frames
    instance.on_speech_start.assert_called_once()
    assert any(call.args[0] > 0.5 for call in instance.on_volume.call_args_list)


def test_successful_listen_clears_stale_unavailable_reason(monkeypatch):
    from types import SimpleNamespace as NS

    class FakeInputStream:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, block_size):
            return np.zeros((block_size, 1), dtype=np.int16), False

    monkeypatch.setattr(stt, "sd", NS(InputStream=FakeInputStream))
    instance = stt.STT.__new__(stt.STT)
    instance.mic_available = True
    instance._unavailable_reason = "Microphone error (old failure)"
    instance.last_error = None
    instance._cached_threshold = None
    instance._calibrate = lambda stream, force=True: 1000.0
    block = np.full((480, 1), 2000, dtype=np.int16)
    instance._capture_phrase = lambda stream, threshold: [block] * 20
    instance._transcribe = lambda audio: "hello jarvis"

    assert instance.listen() == "hello jarvis"
    assert instance.unavailable_reason == ""


def test_capture_ignores_single_noise_spike_before_speech():
    instance = make_stt_instance()
    # One loud block surrounded by silence must NOT start recording.
    blocks = [0] * 5 + [2000] + [0] * 60
    frames = instance._capture_phrase(FakeStream(blocks), 1000.0)
    assert frames == []
    instance.on_speech_start.assert_not_called()


def test_calibration_is_refreshed_when_forced():
    instance = make_stt_instance()
    instance._cached_threshold = 9999.0
    stream = FakeStream([100] * 20)
    assert instance._calibrate(stream, force=True) != 9999.0


def test_wait_for_wake_word_returns_true_on_detection(monkeypatch):
    from types import SimpleNamespace as NS

    class FakeDetector:
        FRAME_SAMPLES = 1280
        is_available = True

        def __init__(self):
            self.calls = 0

        def feed(self, frame):
            self.calls += 1
            return self.calls >= 2

    monkeypatch.setattr(stt, "sd", NS(
        InputStream=lambda **kwargs: FakeStream([0, 2000, 2000])
    ))
    instance = make_stt_instance()
    detector = FakeDetector()

    assert instance.wait_for_wake_word(detector) is True
    assert detector.calls == 2
    assert any(call.args[0] > 0.5 for call in instance.on_volume.call_args_list)


def test_wait_for_wake_word_respects_stop_and_zero_timeout(monkeypatch):
    from types import SimpleNamespace as NS

    class FakeDetector:
        FRAME_SAMPLES = 1280
        is_available = True

        def __init__(self):
            self.calls = 0

        def feed(self, frame):
            self.calls += 1
            return True

    monkeypatch.setattr(stt, "sd", NS(
        InputStream=lambda **kwargs: FakeStream([2000] * 10)
    ))
    instance = make_stt_instance()

    stopped = FakeDetector()
    assert instance.wait_for_wake_word(
        stopped, should_continue=lambda: False
    ) is False
    assert stopped.calls == 0

    timed_out = FakeDetector()
    assert instance.wait_for_wake_word(timed_out, timeout_s=0) is False
    assert timed_out.calls == 0


def test_wait_for_wake_word_reports_stream_errors(monkeypatch):
    from types import SimpleNamespace as NS

    class BrokenStream:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, block_size):
            raise RuntimeError("device unplugged")

    class FakeDetector:
        FRAME_SAMPLES = 1280
        is_available = True

        def feed(self, frame):
            return False

    monkeypatch.setattr(stt, "sd", NS(InputStream=lambda **kwargs: BrokenStream()))
    instance = make_stt_instance()

    assert instance.wait_for_wake_word(FakeDetector()) is False
    assert "Wake-word error" in instance.last_error
    assert instance.unavailable_reason == instance.last_error


def test_wait_for_wake_word_skips_stream_when_detector_unavailable(monkeypatch):
    from types import SimpleNamespace as NS

    opener = Mock()
    monkeypatch.setattr(stt, "sd", NS(InputStream=opener))
    instance = make_stt_instance()
    detector = NS(is_available=False, FRAME_SAMPLES=1280)

    assert instance.wait_for_wake_word(detector) is False
    opener.assert_not_called()


def test_calibration_preserves_speech_that_starts_during_calibration():
    instance = make_stt_instance()
    stream = FakeStream([100] * 10 + [2000] * 10)

    threshold, pre_frames = instance._calibrate_with_frames(stream, force=True)

    assert threshold <= 2000
    assert len(pre_frames) == 10
    assert all(stt._rms(block) == 2000 for block in pre_frames)


def test_calibration_quiet_room_uses_floor_and_no_pre_frames():
    instance = make_stt_instance()
    stream = FakeStream([50] * 20)

    threshold, pre_frames = instance._calibrate_with_frames(stream, force=True)

    assert threshold == stt.NOISE_FLOOR
    assert pre_frames == []


def test_listen_prepends_calibration_speech_frames(monkeypatch):
    from types import SimpleNamespace as NS

    class FakeInputStream:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, block_size):
            return np.zeros((block_size, 1), dtype=np.int16), False

    monkeypatch.setattr(stt, "sd", NS(InputStream=FakeInputStream))
    instance = make_stt_instance()
    block = np.full((480, 1), 2000, dtype=np.int16)
    instance._calibrate_with_frames = lambda stream, force=True: (
        1000.0, [block] * 5,
    )
    instance._capture_phrase = lambda stream, threshold: [block] * 20
    seen = {}

    def fake_transcribe(audio):
        seen["samples"] = len(audio.get_raw_data()) // 2
        return "hello"

    instance._transcribe = fake_transcribe

    assert instance.listen() == "hello"
    assert seen["samples"] == 25 * 480


def test_wait_for_wake_word_resets_detector_before_listening(monkeypatch):
    from types import SimpleNamespace as NS

    class FakeDetector:
        FRAME_SAMPLES = 1280
        is_available = True
        reset = Mock()

        def feed(self, frame):
            return True

    monkeypatch.setattr(stt, "sd", NS(
        InputStream=lambda **kwargs: FakeStream([2000])
    ))
    instance = make_stt_instance()

    assert instance.wait_for_wake_word(FakeDetector()) is True
    FakeDetector.reset.assert_called_once_with()


def test_capture_waits_for_speech_and_gives_up_quietly(monkeypatch):
    monkeypatch.setattr(stt, "STT_TIMEOUT", 0.15)   # shrink the wait — no real-time delay
    instance = make_stt_instance()
    stream = FakeStream([0] * 50)

    frames = instance._capture_phrase(stream, 1000.0)

    assert frames == []
    instance.on_speech_start.assert_not_called()
