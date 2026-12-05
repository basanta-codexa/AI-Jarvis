"""
Speech-To-Text using sounddevice (microphone) + SpeechRecognition (Google Web Speech).

Why sounddevice instead of PyAudio: PyAudio needs platform-specific PortAudio
binaries and fails to install on many machines. sounddevice ships prebuilt
wheels and exposes the same microphone access more reliably.

How listen() works (kept simple on purpose):
  1. Calibrate — ~0.6s of ambient noise sets a speech threshold.
  2. Wait for speech — blocks above the threshold start recording.
  3. Stop on silence — ~0.8s below threshold ends the phrase.
  4. Transcribe — the captured audio goes to Google Web Speech.
"""
from __future__ import annotations

import time

import numpy as np               # hard dependency — always available
import speech_recognition as sr

from ai_jarvis.config.settings import STT_TIMEOUT, STT_PHRASE_LIMIT

try:
    import sounddevice as sd
    _CAPTURE_AVAILABLE = True
except Exception:                # sounddevice/PortAudio missing (e.g. CI without libportaudio2)
    sd = None
    _CAPTURE_AVAILABLE = False

SAMPLE_RATE = 16000          # Hz — what Google Web Speech expects
BLOCK = 480                  # frames per read (30 ms at 16 kHz)
CALIBRATION_BLOCKS = 20      # ~0.6s of ambient noise
SILENCE_SECONDS = 0.8        # pause that ends a phrase
NOISE_MULTIPLIER = 1.6       # speech must exceed this × room noise
NOISE_FLOOR = 120.0          # low enough that quiet speech still registers
ONSET_BLOCKS = 2             # consecutive loud blocks before recording starts
MIN_PHRASE_SECONDS = 0.3     # shorter captures are treated as accidental clicks


def _rms(block: np.ndarray) -> float:
    """Volume of one audio block (root mean square, int16 scale)."""
    samples = block.astype(np.float32).reshape(-1)
    return float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0


class STT:
    """Speech-to-text with mic detection and adaptive silence cut-off."""

    def __init__(self):
        self.recognizer = sr.Recognizer()
        self.mic_available, self._unavailable_reason = self._check_mic()
        self.last_error: str | None = None   # surfaced to the UI when recognising fails
        self.on_speech_start = None           # optional callable, fired at voice onset
        self.on_volume = None                 # optional callable(level 0..1) for a live meter
        self._cached_threshold: float | None = None  # reuse room calibration between listens

    # ── Mic handling ──────────────────────────────────────────────

    @staticmethod
    def _check_mic() -> tuple[bool, str]:
        if not _CAPTURE_AVAILABLE:
            return False, "sounddevice/PortAudio not installed"
        try:
            devices = sd.query_devices()
            has_input = any(d.get("max_input_channels", 0) > 0 for d in devices)
            if has_input:
                return True, ""
            return False, "No input device found"
        except Exception as e:
            return False, f"sounddevice unavailable ({e})"

    @property
    def is_available(self) -> bool:
        return self.mic_available

    @property
    def unavailable_reason(self) -> str:
        return self._unavailable_reason

    # ── Listening ─────────────────────────────────────────────────

    def listen(self) -> str | None:
        """Record one spoken phrase and return the transcript (or None)."""
        if not self.mic_available:
            return None
        self.last_error = None

        try:
            with sd.InputStream(
                samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=BLOCK,
            ) as stream:
                threshold, pre_frames = self._calibrate_with_frames(stream, force=True)
                frames = self._capture_phrase(stream, threshold)
                if pre_frames:
                    frames = pre_frames + frames
        except Exception as e:
            self._cached_threshold = None              # recalibrate next time
            self._unavailable_reason = f"Microphone error ({e})"
            self.last_error = self._unavailable_reason
            print(f"[STT] {self._unavailable_reason}")
            return None

        if not frames:
            return None
        self._unavailable_reason = ""   # mic demonstrably works now
        if len(frames) * BLOCK / SAMPLE_RATE < MIN_PHRASE_SECONDS:
            return None                      # too short to be real speech
        raw = np.concatenate(frames).astype(np.int16).tobytes()
        return self._transcribe(sr.AudioData(raw, SAMPLE_RATE, 2))

    def wait_for_wake_word(
        self, detector, should_continue=None, timeout_s: float | None = None
    ) -> bool:
        """Stream audio into a frame detector until it fires or asked to stop."""
        if not self.mic_available or not getattr(detector, "is_available", False):
            return False
        self.last_error = None
        # Fresh streaming state per wait: without reset, the previous
        # detection's audio window keeps re-triggering on later speech
        # (observed live: repeated "Yes?" loops).
        reset = getattr(detector, "reset", None)
        if callable(reset):
            try:
                reset()
            except Exception:
                pass
        frame_samples = int(getattr(detector, "FRAME_SAMPLES", 1280))
        started = time.monotonic()
        try:
            with sd.InputStream(
                samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                blocksize=frame_samples,
            ) as stream:
                while should_continue is None or should_continue():
                    if timeout_s is not None and time.monotonic() - started >= timeout_s:
                        break
                    frame = stream.read(frame_samples)[0]
                    self._emit_level(_rms(frame))
                    if detector.feed(frame):
                        self._unavailable_reason = ""
                        self._emit_level(0.0)
                        return True
        except Exception as e:
            self._unavailable_reason = f"Wake-word error ({e})"
            self.last_error = self._unavailable_reason
            print(f"[STT] {self._unavailable_reason}")
        self._emit_level(0.0)
        return False

    def _emit_level(self, volume: float):
        """Forward the mic level (0..1) to the UI, if a callback is set."""
        cb = self.on_volume
        if not cb:
            return
        try:
            cb(min(1.0, max(0.0, volume / 3000.0)))
        except Exception:
            pass

    def _calibrate(self, stream, force: bool = False) -> float:
        threshold, _ = self._calibrate_with_frames(stream, force=force)
        return threshold

    def _calibrate_with_frames(self, stream, force: bool = False):
        """Measure room noise before each listen.

        A stale threshold is the usual cause of "I have to shout" / "it fires
        too early", so calibration is refreshed every time unless a cached
        value is explicitly reused. Returns (threshold, pre_frames) where
        pre_frames are calibration blocks that already contain ongoing
        speech — otherwise the first ~0.6s of an utterance is silently
        discarded while calibrating (observed in live wake tests).
        """
        if self._cached_threshold is not None and not force:
            return self._cached_threshold, []
        blocks = [stream.read(BLOCK)[0] for _ in range(CALIBRATION_BLOCKS)]
        volumes = [_rms(block) for block in blocks]
        self._cached_threshold = max(
            NOISE_FLOOR, float(np.median(volumes)) * NOISE_MULTIPLIER
        )
        start = 0
        for index, volume in enumerate(volumes):
            if volume < self._cached_threshold:
                start = index + 1
        pre_frames = blocks[start:] if start < len(blocks) else []
        return self._cached_threshold, pre_frames

    def _capture_phrase(self, stream, threshold: float) -> list[np.ndarray]:
        """Wait for speech to start, then record until silence."""
        frames: list[np.ndarray] = []
        waited = 0.0
        speaking = False
        onset = 0
        silence = 0.0
        recorded = 0.0

        while True:
            block = stream.read(BLOCK)[0]
            volume = _rms(block)
            now_delta = BLOCK / SAMPLE_RATE
            self._emit_level(volume)

            if not speaking:
                # Require sustained loudness so a single noise spike cannot
                # start recording ("fires too early").
                onset = onset + 1 if volume >= threshold else 0
                if onset >= ONSET_BLOCKS:
                    speaking = True
                    frames.append(block)
                    recorded += now_delta
                    if self.on_speech_start:
                        try:
                            self.on_speech_start()        # let the UI show "hearing you…"
                        except Exception:
                            pass
                elif (waited := waited + now_delta) >= STT_TIMEOUT:
                    self._emit_level(0.0)
                    return []
                continue

            frames.append(block)
            recorded += now_delta
            silence = 0.0 if volume >= threshold else silence + now_delta
            if silence >= SILENCE_SECONDS or recorded >= STT_PHRASE_LIMIT:
                self._emit_level(0.0)
                return frames

    # ── Transcription ─────────────────────────────────────────────

    def _transcribe(self, audio: sr.AudioData) -> str | None:
        try:
            return self.recognizer.recognize_google(audio)
        except sr.UnknownValueError:
            return None                      # speech not understood
        except sr.RequestError as e:
            # Google Web Speech server timeout / unreachable — usually means
            # the connection dropped or the service is slow that moment.
            self.last_error = f"Speech service unreachable ({e}) — check your internet connection."
            print(f"[STT] Speech service error: {e}")
            return None
