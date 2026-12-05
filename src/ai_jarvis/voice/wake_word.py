"""Wake-word detection for "Hey JARVIS".

Two backends share one result type:
- openWakeWord keyword model (offline, frame-based) when installed.
- transcript matching (existing STT) as the always-available fallback.

This module starts with the pure transcript parser; detector classes and
the service are layered on top in following commits.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class WakeResult:
    """Outcome of one wake-word wait."""

    detected: bool
    remainder: str = ""
    backend: str = "transcript"
    error: str | None = None


def _normalize(text: str) -> str:
    lowered = re.sub(r"[^a-z0-9 ]", " ", (text or "").lower())
    return re.sub(r"\s+", " ", lowered).strip()


def parse_wake_command(text: str, phrase: str = "hey jarvis") -> tuple[bool, str]:
    """Detect a wake phrase at the START of an utterance.

    Returns (detected, remainder) where remainder is any command spoken
    after the wake phrase ("" when the user only said the wake phrase).
    Matching is case- and punctuation-insensitive.
    """
    utterance = _normalize(text)
    wake = _normalize(phrase) or "hey jarvis"
    variants = [wake]
    if wake == "hey jarvis":
        # Frequent speech-recognition mishearings of the name.
        variants += ["hey jar was", "hey jarvish", "hay jarvis"]
    for variant in variants:
        if utterance == variant:
            return True, ""
        if utterance.startswith(variant + " "):
            return True, utterance[len(variant):].strip()
    return False, ""
