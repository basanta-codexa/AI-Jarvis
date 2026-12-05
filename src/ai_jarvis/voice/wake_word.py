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

import numpy as np


@dataclass(frozen=True)
class WakeResult:
    """Outcome of one wake-word wait."""

    detected: bool
    remainder: str = ""
    backend: str = "transcript"
    error: str | None = None


class OpenWakeWordDetector:
    """Frame-based keyword detector backed by optional openWakeWord.

    Import and model construction are lazy/guarded: without the ``voice``
    extra (or without its downloaded model) the detector simply reports
    unavailable, and callers fall back to transcript matching.
    """

    backend_name = "openwakeword"
    FRAME_SAMPLES = 1280  # 80 ms at 16 kHz, openWakeWord's expected chunk

    def __init__(self, threshold: float = 0.5, model_name: str = "hey_jarvis"):
        self.threshold = threshold
        self.model_name = model_name
        self._buffer = np.empty(0, dtype=np.int16)
        self._model = None
        self.is_available = False
        self.unavailable_reason = ""
        try:
            from openwakeword.model import Model
            self._model = Model(
                wakeword_models=[model_name], inference_framework="onnx"
            )
            self.is_available = True
        except Exception as exc:  # ImportError, missing model file, etc.
            self.unavailable_reason = f"openWakeWord unavailable ({exc})"

    def reset(self) -> None:
        self._buffer = np.empty(0, dtype=np.int16)
        reset = getattr(self._model, "reset", None)
        if callable(reset):
            try:
                reset()
            except Exception:
                pass

    def feed(self, frame) -> bool:
        return False  # replaced by buffered prediction in the next commit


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
