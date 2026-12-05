from ai_jarvis.voice.wake_word import parse_wake_command


def test_parse_exact_wake_phrase_only():
    assert parse_wake_command("hey jarvis") == (True, "")


def test_parse_wake_phrase_with_command_remainder():
    detected, remainder = parse_wake_command("hey jarvis what time is it")
    assert detected is True
    assert remainder == "what time is it"
