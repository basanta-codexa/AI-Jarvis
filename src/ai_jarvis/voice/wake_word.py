"""Wake-word detection for "Hey JARVIS".

Two backends share one result type:
- openWakeWord keyword model (offline, frame-based) when installed.
- transcript matching (existing STT) as the always-available fallback.

This module starts with the pure transcript parser; detector classes and
the service are layered on top in following commits.
"""
from __future__ import annotations


def parse_wake_command(text: str, phrase: str = "hey jarvis") -> tuple[bool, str]:
    """Detect a wake phrase at the START of an utterance.

    Returns (detected, remainder) where remainder is any command spoken
    after the wake phrase ("" when the user only said the wake phrase).
    """
    utterance = (text or "").strip().lower()
    wake = (phrase or "hey jarvis").strip().lower()
    if utterance == wake:
        return True, ""
    if utterance.startswith(wake + " "):
        return True, utterance[len(wake):].strip(" ,:-")
    return False, ""
