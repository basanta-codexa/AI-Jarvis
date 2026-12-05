import asyncio
from pathlib import Path
from types import SimpleNamespace

from ai_jarvis.core.plugin_manager import PluginManager
from ai_jarvis.skills import research as research_module
from ai_jarvis.skills.research import ResearchSkill
from ai_jarvis.skills.system import SystemSkill
from ai_jarvis.skills.web import WebSkill


def make_skill(tmp_path):
    orch = SimpleNamespace(
        data_dir=tmp_path,
        plugins=SimpleNamespace(skills={}),
    )
    skill = ResearchSkill(orch)
    skill.setup()
    return skill


def fake_sources(monkeypatch, **overrides):
    values = {
        "wikipedia_summary": "AI startups are young companies building AI products.",
        "wikipedia_search": "Artificial intelligence: Overview article.",
        "duckduckgo_answer": "AI startups raised funding in 2026.",
        "web_results": "Latest AI startup news snippet.",
    }
    values.update(overrides)
    for name, value in values.items():
        monkeypatch.setattr(research_module, name, lambda topic, *a, e=value: e)


def run_skill(skill, text):
    command = skill.match(text)
    assert command is not None
    return asyncio.run(skill.execute(command, text))


def test_research_saves_sourced_report(monkeypatch, tmp_path):
    fake_sources(monkeypatch)
    skill = make_skill(tmp_path)

    result = run_skill(skill, "research ai startups")

    assert result.success is True
    report = tmp_path / "reports" / "ai-startups.md"
    assert report.exists()
    content = report.read_text(encoding="utf-8")
    assert "# Research: ai startups" in content
    assert "AI startups are young companies" in content
    assert "## Sources" in content
    assert "https://en.wikipedia.org/wiki/ai_startups" in content
    assert "ai-startups.md" in result.response


def test_research_fails_cleanly_when_no_sources(monkeypatch, tmp_path):
    fake_sources(
        monkeypatch,
        wikipedia_summary=None, wikipedia_search=None,
        duckduckgo_answer=None, web_results=None,
    )
    skill = make_skill(tmp_path)

    result = run_skill(skill, "research zzz obscure topic")

    assert result.success is False
    assert "couldn't find reliable sources" in result.response
    assert list(tmp_path.rglob("*.md")) == []


def test_research_routes_ahead_of_web_search():
    orch = SimpleNamespace(data_dir=Path("."), plugins=None)
    manager = PluginManager(orch)
    orch.plugins = manager
    for cls in (SystemSkill, WebSkill, ResearchSkill):
        skill = cls(orch)
        skill.setup()
        manager.skills[skill.name] = skill
        for command in skill.commands:
            manager.command_index.append((command, skill))

    assert manager.find_skill("research ai startups")[1].name == "research"
    assert manager.find_skill("search for python")[1].name == "web"
