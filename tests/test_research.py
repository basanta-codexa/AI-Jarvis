import asyncio
from pathlib import Path
from types import SimpleNamespace

from ai_jarvis.core.plugin_manager import PluginManager
from ai_jarvis.skills import research as research_module
from ai_jarvis.skills.research import ResearchSkill, _report_preview, _slug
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


def test_report_preview_is_clean_capped_and_prefers_summary():
    # Summary wins; newlines collapse.
    assert _report_preview("Line one.\nLine two.", "quick", "live", "topic") == (
        "Line one. Line two."
    )
    # Live fallback uses only the first result line, never the whole blob.
    preview = _report_preview(
        None, None, "Result One: snippet one.\nResult Two: snippet two.", "topic"
    )
    assert preview == "Result One: snippet one."
    assert "Result Two" not in preview
    # Long text is capped at a word boundary.
    long_preview = _report_preview("word " * 100, None, None, "topic")
    assert len(long_preview) <= 161
    assert long_preview.endswith("…")


def test_research_reply_preview_excludes_other_live_results(monkeypatch, tmp_path):
    fake_sources(
        monkeypatch,
        wikipedia_summary=None, wikipedia_search=None, duckduckgo_answer=None,
        web_results="First result snippet.\nSecond result snippet.",
    )
    skill = make_skill(tmp_path)

    result = run_skill(skill, "research moon bases")

    assert "First result snippet." in result.response
    assert "Second result snippet" not in result.response


def test_slug_edges():
    assert _slug("!!!") == "report"
    assert _slug("  AI   Startups!! ") == "ai-startups"
    long_slug = _slug("word " * 40)
    assert len(long_slug) <= 60
    assert not long_slug.endswith("-")


def test_research_punctuation_only_topic_fails_without_file(monkeypatch, tmp_path):
    fake_sources(
        monkeypatch,
        wikipedia_summary=None, wikipedia_search=None,
        duckduckgo_answer=None, web_results=None,
    )
    skill = make_skill(tmp_path)

    result = run_skill(skill, "research !!!")

    assert result.success is False
    assert list(tmp_path.rglob("*.md")) == []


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
