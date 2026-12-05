import numpy as np

from ai_jarvis.voice.wake_word import (
    OpenWakeWordDetector, WakeResult, parse_wake_command,
)


def test_openwakeword_detector_reports_availability_honestly():
    detector = OpenWakeWordDetector()
    assert detector.backend_name == "openwakeword"
    assert isinstance(detector.is_available, bool)
    if not detector.is_available:
        assert "openWakeWord unavailable" in detector.unavailable_reason
        assert detector.feed(np.zeros(1280, dtype=np.int16)) is False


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


def test_parse_normalizes_case_punctuation_and_whitespace():
    assert parse_wake_command("  Hey JARVIS,  what time is it?!") == (
        True, "what time is it",
    )
    assert parse_wake_command("HEY JARVIS!!!") == (True, "")
