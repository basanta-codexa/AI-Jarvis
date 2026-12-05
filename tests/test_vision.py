import asyncio
from types import SimpleNamespace

from ai_jarvis.skills.vision import ScreenshotSkill


def make_skill(tmp_path, taker=None):
    orch = SimpleNamespace(data_dir=tmp_path)
    if taker is not None:
        orch.screenshot_taker = taker
    skill = ScreenshotSkill(orch)
    skill.setup()
    return skill


def run(skill, text):
    command = skill.match(text)
    assert command is not None, text
    return asyncio.run(skill.execute(command, text))


def test_screenshot_saves_timestamped_png_via_injected_taker(tmp_path):
    captured = []

    def fake_taker(path):
        captured.append(path)
        path.write_bytes(b"fake-png-bytes")

    skill = make_skill(tmp_path, taker=fake_taker)
    result = run(skill, "take a screenshot")

    assert result.success is True
    assert len(captured) == 1
    saved = captured[0]
    assert saved.exists()
    assert saved.parent == tmp_path / "screenshots"
    assert saved.name.startswith("screenshot-") and saved.suffix == ".png"
    assert str(saved) in result.response


def test_screenshot_failure_is_reported_cleanly(tmp_path):
    def broken_taker(path):
        raise RuntimeError("no display")

    skill = make_skill(tmp_path, taker=broken_taker)
    result = run(skill, "screenshot")

    assert result.success is False
    assert "Couldn't take a screenshot" in result.response
