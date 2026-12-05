from unittest.mock import Mock

import numpy as np

from ai_jarvis.voice.wake_word import (
    OpenWakeWordDetector, WakeResult, WakeWordService, parse_wake_command,
)


def test_openwakeword_detector_reports_availability_honestly():
    detector = OpenWakeWordDetector()
    assert detector.backend_name == "openwakeword"
    assert isinstance(detector.is_available, bool)
    if not detector.is_available:
        assert "openWakeWord unavailable" in detector.unavailable_reason
        assert detector.feed(np.zeros(1280, dtype=np.int16)) is False


def make_frame_detector(scores, threshold=0.5):
    detector = OpenWakeWordDetector.__new__(OpenWakeWordDetector)
    detector.threshold = threshold
    detector.model_name = "hey_jarvis"
    detector._buffer = np.empty(0, dtype=np.int16)
    detector.is_available = True
    detector.unavailable_reason = ""
    remaining = iter(scores)
    chunks = []

    class FakeModel:
        def predict(self, chunk):
            chunks.append(np.asarray(chunk).copy())
            return {"hey_jarvis_v0.1": next(remaining, 0.0)}

    detector._model = FakeModel()
    detector._chunks = chunks
    return detector


def test_detector_buffers_partial_frames_until_1280_samples():
    detector = make_frame_detector([0.1])
    frame = np.zeros(480, dtype=np.int16)

    assert detector.feed(frame) is False
    assert detector.feed(frame) is False
    assert detector._chunks == []          # nothing predicted yet
    assert detector.feed(frame) is False   # 1440 samples -> one prediction
    assert [len(c) for c in detector._chunks] == [1280]
    assert detector._buffer.size == 160    # leftover retained


def test_detector_detects_at_or_above_threshold():
    frame = np.zeros(1280, dtype=np.int16)
    assert make_frame_detector([0.5]).feed(frame) is True
    assert make_frame_detector([0.49]).feed(frame) is False


def test_detector_tolerates_empty_or_missing_scores():
    from types import SimpleNamespace

    frame = np.zeros(1280, dtype=np.int16)
    for scores in ({}, None):
        detector = make_frame_detector([0.9])
        detector._model = SimpleNamespace(predict=lambda chunk, s=scores: s)
        assert detector.feed(frame) is False


def test_detector_ignores_empty_frames():
    detector = make_frame_detector([0.9])

    assert detector.feed(np.empty(0, dtype=np.int16)) is False
    assert detector.feed(np.zeros(480, dtype=np.int16)) is False
    assert detector.feed(np.empty(0, dtype=np.int16)) is False

    assert detector._chunks == []
    assert detector._buffer.size == 480


def test_detector_reset_clears_partial_buffer_and_model_state():
    detector = make_frame_detector([0.9])
    detector.feed(np.zeros(480, dtype=np.int16))
    assert detector._buffer.size == 480

    reset = Mock()
    detector._model.reset = reset
    detector.reset()

    assert detector._buffer.size == 0
    reset.assert_called_once()


class FakeFrameSTT:
    is_available = True
    unavailable_reason = ""
    last_error = None

    def __init__(self, detected=True):
        self._detected = detected
        self.wait_calls = []

    def wait_for_wake_word(self, detector, should_continue=None, timeout_s=None):
        self.wait_calls.append((detector, should_continue, timeout_s))
        return self._detected

    def listen(self):
        return None


def test_service_prefers_available_frame_detector():
    stt = FakeFrameSTT(detected=True)
    detector = make_frame_detector([0.9])
    service = WakeWordService(stt, detector=detector, backend="auto")

    result = service.wait(timeout_s=12)

    assert result.detected is True
    assert result.backend == "openwakeword"
    assert stt.wait_calls[0][2] == 12


def test_service_falls_back_to_transcript_backend_name():
    unavailable = OpenWakeWordDetector.__new__(OpenWakeWordDetector)
    unavailable.is_available = False
    unavailable.backend_name = "openwakeword"
    unavailable.unavailable_reason = "openWakeWord unavailable (no model)"
    service = WakeWordService(
        FakeFrameSTT(), detector=unavailable, backend="auto"
    )

    assert service.backend_name == "transcript"
    assert service.is_available is True


class FakeTranscriptSTT:
    is_available = True
    unavailable_reason = ""
    last_error = None

    def __init__(self, utterances):
        self._utterances = list(utterances)

    def listen(self):
        return self._utterances.pop(0) if self._utterances else None

    def wait_for_wake_word(self, detector, should_continue=None, timeout_s=None):
        raise AssertionError("transcript backend must not use frame wait")


def test_service_transcript_loop_detects_wake_with_remainder():
    stt = FakeTranscriptSTT([None, "background noise", "hey jarvis what time is it"])
    service = WakeWordService(stt, detector=None, backend="transcript")

    result = service.wait()

    assert result.detected is True
    assert result.remainder == "what time is it"
    assert result.backend == "transcript"


def test_service_transcript_loop_wake_only():
    stt = FakeTranscriptSTT(["Hey Jarvis!"])
    service = WakeWordService(stt, detector=None, backend="transcript")

    result = service.wait()

    assert result.detected is True
    assert result.remainder == ""


def test_service_transcript_loop_stops_on_mic_error():
    class ErrorSTT(FakeTranscriptSTT):
        def listen(self):
            self.last_error = "Speech service unreachable — check internet"
            return None

    service = WakeWordService(ErrorSTT([]), detector=None, backend="transcript")
    result = service.wait()

    assert result.detected is False
    assert "Speech service unreachable" in result.error


def test_service_openwakeword_only_reports_unavailable():
    unavailable = OpenWakeWordDetector.__new__(OpenWakeWordDetector)
    unavailable.is_available = False
    unavailable.backend_name = "openwakeword"
    unavailable.unavailable_reason = "openWakeWord unavailable (no model)"
    service = WakeWordService(
        FakeTranscriptSTT([]), detector=unavailable, backend="openwakeword"
    )

    result = service.wait()

    assert service.is_available is False
    assert result.detected is False
    assert result.backend == "openwakeword"
    assert "openWakeWord unavailable" in result.error


def test_service_creates_frame_detector_lazily(monkeypatch):
    from ai_jarvis.voice import wake_word as wake_module

    created = []

    class FakeDetector:
        backend_name = "openwakeword"
        is_available = False
        unavailable_reason = "openWakeWord unavailable (fake)"

        def __init__(self, threshold=0.5, model_name="hey_jarvis"):
            created.append(threshold)

    monkeypatch.setattr(wake_module, "OpenWakeWordDetector", FakeDetector)
    stt = FakeTranscriptSTT(["hey jarvis"])
    service = WakeWordService(stt, backend="auto")

    assert created == []                 # nothing built at construction
    result = service.wait()
    assert result.detected is True       # fell back to transcript
    assert created == [0.5]              # built exactly once, on first wait


def test_service_explicit_transcript_backend_ignores_frame_detector():
    stt = FakeTranscriptSTT(["hey jarvis open notepad"])
    service = WakeWordService(
        stt, detector=make_frame_detector([0.9]), backend="transcript"
    )

    result = service.wait()

    assert result.detected is True
    assert result.backend == "transcript"
    assert result.remainder == "open notepad"
    assert service.backend_name == "transcript"


def test_service_transcript_loop_respects_stop_flag():
    stt = FakeTranscriptSTT(["hey jarvis"])
    service = WakeWordService(stt, detector=None, backend="transcript")

    result = service.wait(should_continue=lambda: False)

    assert result.detected is False
    assert stt._utterances == ["hey jarvis"]  # listen() never called


def test_service_supports_custom_wake_phrase():
    stt = FakeTranscriptSTT(["hey computer open notepad"])
    service = WakeWordService(
        stt, detector=None, backend="transcript", phrase="hey computer"
    )

    result = service.wait()

    assert result.detected is True
    assert result.remainder == "open notepad"


def test_detector_downloads_model_once_when_file_missing(monkeypatch):
    import sys
    from types import SimpleNamespace as NS

    attempts = {"n": 0}

    class FakeModel:
        def __init__(self, wakeword_models=None, inference_framework=None):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise RuntimeError("NO_SUCHFILE")

    downloads = []
    monkeypatch.setitem(sys.modules, "openwakeword.model", NS(Model=FakeModel))
    monkeypatch.setitem(sys.modules, "openwakeword.utils", NS(
        download_models=lambda model_names=None: downloads.append(model_names)
    ))

    detector = OpenWakeWordDetector()

    assert detector.is_available is True
    assert attempts["n"] == 2
    assert downloads == [["hey_jarvis_v0.1"]]


def test_service_transcript_loop_respects_timeout():
    service = WakeWordService(
        FakeTranscriptSTT([]), detector=None, backend="transcript"
    )

    result = service.wait(timeout_s=0.25)

    assert result.detected is False
    assert result.backend == "transcript"
    assert result.error is None


def test_wake_result_defaults():
    result = WakeResult(detected=True)
    assert result.remainder == ""
    assert result.backend == "transcript"
    assert result.error is None


def test_parse_exact_wake_phrase_only():
    assert parse_wake_command("hey jarvis") == (True, "")


def test_parse_wake_phrase_with_command_remainder():
    detected, remainder = parse_wake_command("hey jarvis what time is it")
    assert detected is True
    assert remainder == "what time is it"


def test_parse_rejects_bare_or_nonleading_mentions():
    # Bare name or mid-sentence mention must not activate passive listening.
    assert parse_wake_command("jarvis") == (False, "")
    assert parse_wake_command("tell me about hey jarvis movies") == (False, "")
    assert parse_wake_command("hey jarvison what time is it") == (False, "")
    assert parse_wake_command("what did hey jarvis say") == (False, "")


def test_parse_accepts_common_mishearings():
    assert parse_wake_command("hey jar was what time is it") == (
        True, "what time is it",
    )
    assert parse_wake_command("hay jarvis") == (True, "")
    assert parse_wake_command("hi Jarvis what time is it") == (
        True, "what time is it",
    )


def test_parse_supports_custom_phrase():
    assert parse_wake_command(
        "hey computer open notepad", phrase="hey computer"
    ) == (True, "open notepad")
    assert parse_wake_command("hey computer open notepad") == (False, "")


def test_parse_handles_tabs_and_extra_spaces():
    assert parse_wake_command("hey\tjarvis   what   time") == (True, "what time")
    assert parse_wake_command("...hey jarvis, open notepad") == (
        True, "open notepad",
    )


def test_parse_normalizes_case_punctuation_and_whitespace():
    assert parse_wake_command("  Hey JARVIS,  what time is it?!") == (
        True, "what time is it",
    )
    assert parse_wake_command("HEY JARVIS!!!") == (True, "")
