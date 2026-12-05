"""
Text-To-Speech engine using Windows PowerShell System.Speech (built-in, reliable).
Queue-based worker thread so TTS never blocks the GUI.
"""
from __future__ import annotations

import base64
import queue
import re
import subprocess
import threading
import os
from typing import Optional

from ai_jarvis.config.settings import TTS_RATE, TTS_VOLUME, TTS_VOICE_INDEX


def _clean_for_speech(text: str) -> str:
    """Strip markdown/separators so the voice never reads "dash dash dash".

    Bullets, horizontal rules, emphasis and code markers are visual-only —
    they should not be spoken. Sentences and punctuation are preserved.
    """
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)   # code blocks
    text = re.sub(r"^\s*(?:---+|\*\*\*+|___+|===+)\s*$", " ", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*[-*•]\s+", "", text, flags=re.MULTILINE)  # bullets
    text = re.sub(r"^\s*#{1,6}\s*", "", text, flags=re.MULTILINE)  # headers
    text = re.sub(r"[`*_~]", "", text)                          # emphasis markers
    text = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]", "", text)  # emoji
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _speech_timeout(text: str) -> float:
    """Generous cap for one spoken sentence.

    The naive words/rate estimate equals the speech duration itself, so adding
    only a few seconds kills PowerShell mid-sentence once startup, voice
    selection and punctuation pauses are counted. Allow 2x plus 30s.
    """
    words = len(text.split())
    return max(30.0, words * 60.0 / max(TTS_RATE, 1) * 2 + 30)


class TTS:
    """Text-to-speech with a queue-based worker thread (non-blocking)."""

    def __init__(self):
        self._use_powershell = self._check_powershell()
        self._queue: "queue.Queue[str | None]" = queue.Queue()
        self._worker = threading.Thread(target=self._run, daemon=True)
        self.on_idle = None            # optional callable, fired when speech finishes
        self._is_speaking = False
        self._worker.start()
        if self._use_powershell:
            print("[TTS] PowerShell System.Speech backend active")
        else:
            print("[TTS] No TTS backend available")

    def _check_powershell(self) -> bool:
        if os.name != "nt":
            return False
        try:
            result = subprocess.run(
                ["powershell", "-Command", "Get-Host"],
                capture_output=True, timeout=3,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            return result.returncode == 0
        except Exception:
            return False

    @property
    def is_available(self) -> bool:
        return self._use_powershell

    @property
    def is_speaking(self) -> bool:
        return bool(getattr(self, "_is_speaking", False))

    def speak(self, text: str) -> None:
        """Queue text to be spoken. Non-blocking — returns immediately."""
        cleaned = _clean_for_speech(text)
        if not cleaned:
            return
        self._queue.put(cleaned)

    def wait_idle(self) -> None:
        """Block until every queued utterance has finished speaking.

        Used by the wake-word flow so the microphone only opens after the
        "Yes, sir?" acknowledgement has finished (no self-hearing).
        """
        self._queue.join()

    def _run(self):
        """Worker thread: pulls from queue and speaks each item."""
        while True:
            item = self._queue.get()
            if item is None:  # shutdown signal
                self._queue.task_done()
                break
            self._is_speaking = True
            self._speak_now(item)
            self._is_speaking = False
            # Fired only when JARVIS has finished everything it had to say
            if self.on_idle and self._queue.empty():
                try:
                    self.on_idle()
                except Exception:
                    pass
            self._queue.task_done()

    def _speak_now(self, text: str) -> None:
        """Speak a single item using PowerShell."""
        if self._use_powershell:
            self._speak_powershell(text)

    def _speak_powershell(self, text: str) -> None:
        """Speak using Windows PowerShell System.Speech."""
        try:
            speech_rate = max(-10, min(10, round((TTS_RATE - 175) / 10)))
            text_b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
            ps_script = f"""
$ErrorActionPreference = 'Stop'
$text = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{text_b64}'))
Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {{
    $voices = @($synth.GetInstalledVoices() | Where-Object {{ $_.Enabled }})
    if ($voices.Count -gt 0) {{
        $voiceIndex = [Math]::Min({TTS_VOICE_INDEX}, $voices.Count - 1)
        $synth.SelectVoice($voices[$voiceIndex].VoiceInfo.Name)
    }}
    $synth.Rate = {speech_rate}
    $synth.Volume = {int(TTS_VOLUME * 100)}
    $synth.Speak($text)
}} finally {{
    $synth.Dispose()
}}
"""
            encoded_script = base64.b64encode(
                ps_script.encode("utf-16le")
            ).decode("ascii")
            timeout = _speech_timeout(text)
            subprocess.run(
                [
                    "powershell", "-NoProfile", "-NonInteractive",
                    "-EncodedCommand", encoded_script,
                ],
                capture_output=True, timeout=timeout,
                creationflags=subprocess.CREATE_NO_WINDOW,
                check=True,
            )
        except subprocess.CalledProcessError as e:
            detail = (e.stderr or e.stdout or b"").decode(
                "utf-8", errors="replace"
            ).strip()
            print(f"[TTS] PowerShell synthesis failed: {detail or e}")
        except Exception as e:
            print(f"[TTS] PowerShell error: {e}")

    def set_rate(self, rate: int) -> None:
        global TTS_RATE
        TTS_RATE = rate

    def set_volume(self, volume: float) -> None:
        global TTS_VOLUME
        TTS_VOLUME = max(0.0, min(1.0, volume))

    def shutdown(self):
        """Signal the worker thread to stop, waiting for pending speech to finish."""
        self._queue.put(None)
        self._worker.join(timeout=8)
