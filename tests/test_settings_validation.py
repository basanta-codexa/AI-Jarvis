from ai_jarvis.config import settings


def test_env_number_parses_valid_values(monkeypatch):
    monkeypatch.setenv("AI_TEMPERATURE", "0.9")
    assert settings._env_number("AI_TEMPERATURE", 0.7, float) == 0.9

    monkeypatch.setenv("AI_MAX_TOKENS", "512")
    assert settings._env_number("AI_MAX_TOKENS", 600, int) == 512


def test_env_number_uses_default_for_garbage(monkeypatch):
    monkeypatch.setenv("AI_MAX_RETRIES", "not-a-number")
    assert settings._env_number("AI_MAX_RETRIES", 1, int) == 1


def test_env_number_uses_default_for_out_of_range(monkeypatch):
    monkeypatch.setenv("AI_TEMPERATURE", "99")
    assert settings._env_number(
        "AI_TEMPERATURE", 0.7, float, minimum=0.0, maximum=2.0
    ) == 0.7

    monkeypatch.setenv("AI_MAX_TOKENS", "-5")
    assert settings._env_number("AI_MAX_TOKENS", 600, int, minimum=1) == 600


def test_ollama_is_a_valid_local_provider():
    assert "ollama" in settings._VALID_PROVIDERS
    assert settings.OPENAI_BASE_URL_OLLAMA == "http://127.0.0.1:11434/v1"


def test_default_request_timeout_is_longer_for_local_ollama():
    # Cold local model load + generation can exceed the 30s cloud default
    # (observed APITimeoutError on the first clock/calendar question).
    assert settings._default_request_timeout("ollama") == 120.0
    assert settings._default_request_timeout("openai") == 30.0


def test_window_geometry_is_single_sourced_in_settings():
    from ai_jarvis.ui import gui as gui_module

    assert settings.WINDOW_WIDTH == 1000
    assert settings.WINDOW_HEIGHT == 720
    assert gui_module.WINDOW_WIDTH == settings.WINDOW_WIDTH
    assert gui_module.WINDOW_HEIGHT == settings.WINDOW_HEIGHT
    assert not hasattr(gui_module, "WINDOW_W")
    # Dead duplicate flags removed during consolidation.
    assert not hasattr(settings, "ENABLE_VECTOR_MEMORY")
    assert not hasattr(settings, "LOG_LEVEL")


def test_wake_word_settings_are_sane():
    assert isinstance(settings.WAKE_WORD_ENABLED, bool)
    assert settings.WAKE_WORD_PHRASE  # non-empty
    assert settings.WAKE_WORD_BACKEND in {"auto", "openwakeword", "transcript"}
    assert 0.0 <= settings.WAKE_WORD_THRESHOLD <= 1.0
    assert settings.WAKE_WORD_TIMEOUT >= 0.0


def test_current_settings_are_sane_types():
    assert 0.0 <= settings.AI_TEMPERATURE <= 2.0
    assert settings.AI_MAX_TOKENS >= 1
    assert settings.AI_REQUEST_TIMEOUT >= 1.0
    assert settings.AI_MAX_RETRIES >= 0
    assert settings.AI_PROVIDER in settings._VALID_PROVIDERS
