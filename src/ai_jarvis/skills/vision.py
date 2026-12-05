"""Vision skill (foundation): capture a screenshot to a timestamped PNG.

Capture is injectable via ``orchestrator.screenshot_taker`` (a callable that
receives the destination path), so tests never touch the real screen. The
default taker uses Pillow's ImageGrab (Windows/macOS; Linux/X11).
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from ai_jarvis.config import settings
from ai_jarvis.skills.base import BaseSkill, SkillResult


def _default_capture(path: Path) -> None:
    from PIL import ImageGrab
    ImageGrab.grab().save(path)


class ScreenshotSkill(BaseSkill):
    name = "vision"
    description = "Capture a screenshot of the screen"
    version = "2.0.0"

    def __init__(self, orchestrator):
        super().__init__(orchestrator)
        self._capture = getattr(orchestrator, "screenshot_taker", None) or _default_capture

    def setup(self):
        self.register_command(
            r"\b(?:take a screenshot|capture my screen|screenshot)\b",
            self._handle_screenshot,
            "Take a screenshot and save it",
            ["take a screenshot", "screenshot"],
            priority=15,
        )

    def _unique_path(self, directory: Path) -> Path:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        candidate = directory / f"screenshot-{stamp}.png"
        counter = 1
        while candidate.exists():
            candidate = directory / f"screenshot-{stamp}-{counter}.png"
            counter += 1
        return candidate

    def _handle_screenshot(self, text: str) -> SkillResult:
        data_dir = getattr(self.orchestrator, "data_dir", None) or settings.MEMORY_DIR
        shots_dir = Path(data_dir) / "screenshots"
        try:
            shots_dir.mkdir(parents=True, exist_ok=True)
            path = self._unique_path(shots_dir)
            self._capture(path)
        except Exception as e:
            return SkillResult(success=False, response=f"Couldn't take a screenshot: {e}")
        return SkillResult(success=True, response=f"Screenshot saved to {path}.")
