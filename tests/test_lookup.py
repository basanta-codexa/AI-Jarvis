import io
import json
import urllib.error
from contextlib import nullcontext

from ai_jarvis.core.lookup import (
    duckduckgo_answer, web_results, wikipedia_search, wikipedia_summary,
)


def fake_opener(payload, recorder=None):
    """Return an opener that serves *payload* as a fake HTTP response."""
    body = json.dumps(payload).encode("utf-8") if not isinstance(payload, bytes) else payload

    def opener(request, timeout=None):
        if recorder is not None:
            recorder.append((request, timeout))
        return nullcontext(io.BytesIO(body))

    return opener


def test_wikipedia_summary_returns_extract_and_builds_correct_request():
    seen = []
    opener = fake_opener(
        {
            "query": {
                "pages": {
                    "123": {
                        "title": "Python (programming language)",
                        "extract": "Python is a high-level programming language.",
                    }
                }
            }
        },
        recorder=seen,
    )

    result = wikipedia_summary("Python programming", opener=opener)

    assert result == "Python is a high-level programming language."
    request, timeout = seen[0]
    assert "titles=Python+programming" in request.full_url
    assert "explaintext=1" in request.full_url
    assert request.headers["User-agent"] == "AI-JARVIS/2.0 (personal assistant; contact: local user)"
    assert timeout == 5.0


def test_wikipedia_summary_collapses_whitespace_and_truncates():
    long_text = "word " * 400
    opener = fake_opener({"query": {"pages": {"1": {"extract": long_text}}}})

    result = wikipedia_summary("anything", opener=opener)

    assert "\n" not in result
    assert len(result) <= 601
    assert result.endswith("…")


def test_wikipedia_summary_returns_none_for_missing_page():
    opener = fake_opener({"query": {"pages": {"-1": {"missing": "", "title": "Nope"}}}})

    assert wikipedia_summary("no such page", opener=opener) is None


def test_wikipedia_summary_returns_none_for_empty_query():
    assert wikipedia_summary("   ", opener=fake_opener({})) is None


def test_wikipedia_summary_survives_network_error():
    def broken(request, timeout=None):
        raise urllib.error.URLError("offline")

    assert wikipedia_summary("Python", opener=broken) is None


def test_wikipedia_summary_survives_bad_json():
    opener = fake_opener(b"<html>not json</html>")

    assert wikipedia_summary("Python", opener=opener) is None


def test_wikipedia_search_returns_clean_titles_and_snippets():
    seen = []
    opener = fake_opener(
        {
            "query": {
                "search": [
                    {
                        "title": "Artificial intelligence",
                        "snippet": '<span class="searchmatch">AI</span> &amp; machine learning',
                    },
                    {"title": "Machine learning", "snippet": "A field of study."},
                ]
            }
        },
        recorder=seen,
    )

    result = wikipedia_search("AI & machine learning", opener=opener)

    assert "Artificial intelligence: AI & machine learning" in result
    assert "https://en.wikipedia.org/wiki/Artificial_intelligence" in result
    assert "https://en.wikipedia.org/wiki/Machine_learning" in result
    assert "Machine learning: A field of study." in result
    assert "<span" not in result
    assert "srsearch=AI+%26+machine+learning" in seen[0][0].full_url
    assert "srlimit=3" in seen[0][0].full_url


def test_wikipedia_search_returns_none_for_empty_results_or_query():
    assert wikipedia_search("nothing", opener=fake_opener({"query": {"search": []}})) is None
    assert wikipedia_search("  ", opener=fake_opener({})) is None


def test_wikipedia_search_survives_network_error():
    def broken(request, timeout=None):
        raise OSError("offline")

    assert wikipedia_search("AI", opener=broken) is None


def test_duckduckgo_answer_prefers_direct_answer():
    seen = []
    opener = fake_opener(
        {"Answer": "42", "AbstractText": "A number.", "AbstractSource": "Wikipedia"},
        recorder=seen,
    )

    result = duckduckgo_answer("the answer", opener=opener)

    assert result == "42"
    assert "format=json" in seen[0][0].full_url
    assert "q=the+answer" in seen[0][0].full_url


def test_duckduckgo_answer_falls_back_to_abstract_with_source():
    opener = fake_opener({"AbstractText": "A short explanation.", "AbstractSource": "Wikipedia"})

    assert duckduckgo_answer("anything", opener=opener) == "[Wikipedia] A short explanation."


RSS = b"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>Bing: test</title>
<item><title>Result One</title><description>A  B snippet.</description></item>
<item><title>Result Two</title><description>Second &amp; final.</description></item>
</channel></rss>"""


def test_web_results_parses_rss_titles_and_snippets():
    seen = []
    opener = fake_opener(RSS, recorder=seen)

    result = web_results("ipl 2025 final", opener=opener)

    assert result.splitlines()[0] == "Result One: A B snippet."
    assert "Result Two: Second & final." in result
    assert "q=ipl+2025+final" in seen[0][0].full_url
    assert "format=rss" in seen[0][0].full_url


def test_web_results_respects_limit():
    result = web_results("anything", limit=1, opener=fake_opener(RSS))
    assert len(result.splitlines()) == 1


def test_web_results_returns_none_for_empty_or_broken():
    assert web_results("  ", opener=fake_opener(RSS)) is None
    broken_xml = fake_opener(b"<html>not xml</html>")
    assert web_results("x", opener=broken_xml) is None

    def broken(request, timeout=None):
        raise OSError("offline")

    assert web_results("x", opener=broken) is None


def test_lookup_malformed_payloads_return_none():
    assert wikipedia_summary("x", opener=fake_opener({})) is None
    assert wikipedia_search("x", opener=fake_opener({"query": {}})) is None
    empty_rss = fake_opener(b"<rss><channel></channel></rss>")
    assert web_results("x", opener=empty_rss) is None


def test_web_results_skips_blank_titles():
    rss = b"""<?xml version="1.0" encoding="utf-8"?>
    <rss version="2.0"><channel>
    <item><title>   </title><description>junk</description></item>
    <item><title>Real Result</title><description>kept</description></item>
    </channel></rss>"""

    result = web_results("x", opener=fake_opener(rss))

    assert result == "Real Result: kept"


def test_duckduckgo_answer_returns_none_for_empty_or_broken():
    assert duckduckgo_answer("nothing", opener=fake_opener({})) is None
    assert duckduckgo_answer("  ", opener=fake_opener({})) is None

    def broken(request, timeout=None):
        raise OSError("offline")

    assert duckduckgo_answer("AI", opener=broken) is None
