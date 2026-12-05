"""Wake-word detection for "Hey JARVIS".

Two backends share one result type:
- openWakeWord keyword model (offline, frame-based) when installed.
- transcript matching (existing STT) as the always-available fallback.

This module starts with the pure transcript parser; detector classes and
the service are layered on top in following commits.
"""
from __future__ import annotations

import re
import time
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
            self._model = self._load_model(model_name)
            self.is_available = True
        except Exception as exc:  # ImportError, missing model file, etc.
            self.unavailable_reason = f"openWakeWord unavailable ({exc})"

    @staticmethod
    def _load_model(model_name: str):
        """Construct the ONNX model, downloading it once if the file is missing."""
        from openwakeword.model import Model
        try:
            return Model(wakeword_models=[model_name], inference_framework="onnx")
        except Exception:
            from openwakeword.utils import download_models
            versioned = (
                model_name if re.search(r"_v\d+$", model_name)
                else f"{model_name}_v0.1"
            )
            download_models(model_names=[versioned])
            return Model(wakeword_models=[model_name], inference_framework="onnx")

    def reset(self) -> None:
        self._buffer = np.empty(0, dtype=np.int16)
        reset = getattr(self._model, "reset", None)
        if callable(reset):
            try:
                reset()
            except Exception:
                pass

    def feed(self, frame) -> bool:
        """Feed arbitrary-sized int16 audio; True when score >= threshold."""
        if not self.is_available or self._model is None:
            return False
        data = np.asarray(frame).reshape(-1).astype(np.int16, copy=False)
        if data.size:
            self._buffer = (
                np.concatenate([self._buffer, data]) if self._buffer.size else data
            )
        detected = False
        while self._buffer.size >= self.FRAME_SAMPLES:
            chunk = self._buffer[: self.FRAME_SAMPLES]
            self._buffer = self._buffer[self.FRAME_SAMPLES:]
            scores = self._model.predict(chunk) or {}
            try:
                values = [float(v) for v in scores.values()]
            except AttributeError:
                values = []
            if values and max(values) >= self.threshold:
                detected = True
        return detected


class WakeWordService:
    """Chooses the frame detector when available, else transcript matching."""

    def __init__(
        self,
        stt,
        *,
        detector=None,
        backend: str = "auto",
        phrase: str = "hey jarvis",
        threshold: float = 0.5,
    ):
        self.stt = stt
        self.phrase = phrase
        self._backend = backend
        self._detector = detector
        self._detector_requested = detector is not None
        self._threshold = threshold

    def _ensure_detector(self):
        """Create the frame detector on first use (never at startup)."""
        if (
            self._detector is None
            and not self._detector_requested
            and self._backend in {"auto", "openwakeword"}
        ):
            self._detector_requested = True
            self._detector = OpenWakeWordDetector(threshold=self._threshold)
        return self._detector

    @property
    def _frame_available(self) -> bool:
        return bool(
            self._detector is not None
            and getattr(self._detector, "is_available", False)
        )

    @property
    def backend_name(self) -> str:
        if self._backend == "transcript":
            return "transcript"
        if self._frame_available:
            return getattr(self._detector, "backend_name", "openwakeword")
        if self._backend == "openwakeword":
            return "openwakeword"
        return "transcript"

    @property
    def is_available(self) -> bool:
        # Every backend ultimately needs the microphone stream.
        if not getattr(self.stt, "is_available", False):
            return False
        if self._backend == "transcript":
            return True
        if self._frame_available:
            return True
        return self._backend != "openwakeword"

    @property
    def unavailable_reason(self) -> str:
        if self.is_available:
            return ""
        if self._backend == "openwakeword":
            detector = self._ensure_detector()
            if detector is not None:
                return getattr(detector, "unavailable_reason", "") or "openWakeWord unavailable"
            return "openWakeWord unavailable"
        return getattr(self.stt, "unavailable_reason", "") or "microphone unavailable"

    def wait(self, should_continue=None, timeout_s: float | None = None) -> WakeResult:
        self._ensure_detector()
        if self._backend in {"auto", "openwakeword"} and self._frame_available:
            detected = self.stt.wait_for_wake_word(
                self._detector, should_continue=should_continue, timeout_s=timeout_s
            )
            return WakeResult(
                detected=detected,
                remainder="",
                backend=self.backend_name,
                error=None if detected else getattr(self.stt, "last_error", None),
            )
        if self._backend == "openwakeword":
            return WakeResult(False, "", "openwakeword", self.unavailable_reason)
        # Transcript fallback: short listen cycles until the phrase appears.
        deadline = time.monotonic() + timeout_s if timeout_s else None
        while should_continue is None or should_continue():
            if deadline is not None and time.monotonic() >= deadline:
                break
            text = self.stt.listen()
            if text:
                detected, remainder = parse_wake_command(text, self.phrase)
                if detected:
                    return WakeResult(True, remainder, "transcript", None)
            if getattr(self.stt, "last_error", None):
                return WakeResult(False, "", "transcript", self.stt.last_error)
        return WakeResult(False, "", "transcript", None)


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
        # Frequent speech-recognition mishearings of the name (Google
        # commonly hears British "hey" as "hi" — observed in live tests).
        variants += ["hey jar was", "hey jarvish", "hay jarvis", "hi jarvis"]
    for variant in variants:
        if utterance == variant:
            return True, ""
        if utterance.startswith(variant + " "):
            return True, utterance[len(variant):].strip()
    return False, ""
