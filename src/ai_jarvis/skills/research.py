"""Research skill: gather key-free sources into a saved markdown report."""
from __future__ import annotations

import re
import urllib.parse
from pathlib import Path

from ai_jarvis.config import settings
from ai_jarvis.core.lookup import (
    duckduckgo_answer, web_results, wikipedia_search, wikipedia_summary,
)
from ai_jarvis.skills.base import BaseSkill, SkillResult


def _slug(topic: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", topic.lower()).strip("-")[:60].rstrip("-")
    return slug or "report"


def _report_preview(summary, quick, live, topic: str) -> str:
    """One clean sentence for the spoken/chat reply.

    Preference: summary → quick answer → first live-result line → topic.
    Whitespace (incl. newlines between results) is collapsed and the
    preview is capped so TTS never reads a raw multi-result blob.
    """
    candidate = summary or quick or None
    if candidate is None and live:
        candidate = next((ln for ln in live.splitlines() if ln.strip()), None)
    text = " ".join((candidate or topic).split())
    if len(text) > 160:
        return text[:160].rsplit(" ", 1)[0].rstrip(".,;:") + "…"
    return text.rstrip(".") + "."


class ResearchSkill(BaseSkill):
    name = "research"
    description = "Research a topic across sources and save a report"
    version = "2.0.0"

    def setup(self):
        self.register_command(
            r"\bresearch\b(.+)",
            self._handle_research,
            "Research a topic and save a sourced report",
            ["research ai startups", "research the history of chess"],
            priority=15,
        )

    def _handle_research(self, text: str) -> SkillResult:
        topic = re.sub(r"\bresearch\b", "", text, flags=re.IGNORECASE).strip(" .?")
        if not topic:
            return SkillResult(success=False, response="What should I research?")

        summary = wikipedia_summary(topic)
        wiki_hits = wikipedia_search(topic, 3)
        quick = duckduckgo_answer(topic)
        live = web_results(topic, 3)
        if not any([summary, wiki_hits, quick, live]):
            return SkillResult(
                success=False,
                response=f"I couldn't find reliable sources on '{topic}' right now.",
            )

        sources = [
            "https://en.wikipedia.org/wiki/"
            + urllib.parse.quote(topic.replace(" ", "_")),
            "https://en.wikipedia.org/w/index.php?search="
            + urllib.parse.quote_plus(topic),
            "https://duckduckgo.com/?q=" + urllib.parse.quote_plus(topic),
            "https://www.bing.com/search?q=" + urllib.parse.quote_plus(topic),
        ]
        sections = [f"# Research: {topic}", ""]
        if summary:
            sections += ["## Summary", summary, ""]
        if wiki_hits:
            sections += ["## Related Wikipedia articles", wiki_hits, ""]
        if quick:
            sections += ["## Quick answer", quick, ""]
        if live:
            sections += ["## Live web results", live, ""]
        sections += ["## Sources"] + [f"- {url}" for url in sources] + [""]

        data_dir = getattr(self.orchestrator, "data_dir", None) or settings.MEMORY_DIR
        reports_dir = Path(data_dir) / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)
        path = reports_dir / f"{_slug(topic)}.md"
        path.write_text("\n".join(sections), encoding="utf-8")

        preview = _report_preview(summary, quick, live, topic)
        return SkillResult(
            success=True,
            response=f"Research saved to {path}. {preview}",
        )
