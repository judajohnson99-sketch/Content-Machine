#!/usr/bin/env python3
"""Tests for source-backed subject research: the search-provider abstraction,
the fail-closed adequacy checks, and the once-per-video cache.

No test touches a network - the fixture provider is the local stand-in this
project's tests always use in place of a real vendor.
"""
import json
import shutil
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import subject_research  # noqa: E402


def concept(**overrides):
    base = {
        "id": "test-history-concept",
        "working_title_pattern": "The History of the Suez Canal | Boring Story for Sleep | 60 Minutes",
        "content_format": "Deliberately monotone narration of dry factual material, 60 min",
    }
    base.update(overrides)
    return base


class FakeSearchProvider(subject_research.SearchProvider):
    """Scriptable provider - mirrors FakeProvider in test_generation.py."""

    name = "fake"

    def __init__(self, results=None, configured=True, error=None):
        self._results = results if results is not None else []
        self._configured = configured
        self._error = error

    def configured(self):
        return self._configured

    def search(self, query, max_results=5):
        if self._error:
            raise self._error
        return self._results[:max_results]


class TopicQueryTest(unittest.TestCase):

    def test_takes_the_part_before_the_first_pipe(self):
        self.assertEqual(
            subject_research.topic_query(concept()), "The History of the Suez Canal")

    def test_falls_back_to_content_format_with_no_title_pattern(self):
        c = concept(working_title_pattern="")
        self.assertEqual(subject_research.topic_query(c), c["content_format"])

    def test_none_when_nothing_to_derive_a_topic_from(self):
        self.assertEqual(subject_research.topic_query(
            concept(working_title_pattern="The Science of Roast | 6 Minutes",
                    niche="coffee_brewing")),
            "The Science of Roast coffee brewing")
        self.assertEqual(subject_research.topic_query(
            concept(research_subject="coffee roasting process")), "coffee roasting process")
        self.assertIsNone(subject_research.topic_query(
            concept(working_title_pattern="", content_format="")))


class ResearchSubjectTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._prev_dir = subject_research.SUBJECTS_DIR
        subject_research.SUBJECTS_DIR = self.tmp

    def tearDown(self):
        subject_research.SUBJECTS_DIR = self._prev_dir
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _adequate_results(self):
        return [
            {"title": "A", "url": "https://example.test/a",
             "snippet": "A long enough sentence describing the canal's history in some detail."},
            {"title": "B", "url": "https://example.test/b",
             "snippet": "Another adequately long sentence from a second, independent source."},
        ]

    def test_no_provider_selected_fails_closed(self):
        with self.assertRaises(subject_research.SubjectResearchError):
            subject_research.research_subject("vid-1", concept(), provider=None)

    def test_unconfigured_provider_fails_closed(self):
        provider = FakeSearchProvider(configured=False)
        with self.assertRaises(subject_research.SubjectResearchError):
            subject_research.research_subject("vid-1", concept(), provider=provider)

    def test_too_few_adequate_results_fails_closed_rather_than_publish_thin_facts(self):
        provider = FakeSearchProvider(results=[
            {"title": "A", "url": "https://example.test/a", "snippet": "too short"},
        ])
        with self.assertRaises(subject_research.SubjectResearchError):
            subject_research.research_subject("vid-1", concept(), provider=provider)

    def test_search_failure_fails_closed_not_silently(self):
        provider = FakeSearchProvider(error=subject_research.SearchError("vendor down"))
        with self.assertRaises(subject_research.SubjectResearchError):
            subject_research.research_subject("vid-1", concept(), provider=provider)

    def test_adequate_results_produce_sourced_facts_separate_from_interpretation(self):
        provider = FakeSearchProvider(results=self._adequate_results())
        artifact = subject_research.research_subject("vid-1", concept(), provider=provider)
        self.assertEqual(len(artifact["facts"]), 2)
        for fact in artifact["facts"]:
            self.assertIn("statement", fact)
            self.assertIn("source_url", fact)
        self.assertEqual(artifact["provider"], "fake")
        self.assertEqual(artifact["query"], "The History of the Suez Canal")

    def test_result_is_cached_and_a_second_call_does_not_search_again(self):
        provider = FakeSearchProvider(results=self._adequate_results())
        subject_research.research_subject("vid-1", concept(), provider=provider)

        exploding_provider = FakeSearchProvider(
            error=subject_research.SearchError("must not be called"))
        artifact = subject_research.research_subject(
            "vid-1", concept(), provider=exploding_provider)
        self.assertEqual(len(artifact["facts"]), 2)

    def test_force_re_researches_even_with_a_cache_present(self):
        provider = FakeSearchProvider(results=self._adequate_results())
        subject_research.research_subject("vid-1", concept(), provider=provider)

        provider2 = FakeSearchProvider(results=[
            {"title": "C", "url": "https://example.test/c",
             "snippet": "A third, differently-worded adequately long source sentence."},
            {"title": "D", "url": "https://example.test/d",
             "snippet": "A fourth, differently-worded adequately long source sentence."},
        ])
        artifact = subject_research.research_subject(
            "vid-1", concept(), provider=provider2, force=True)
        self.assertEqual(artifact["facts"][0]["source_url"], "https://example.test/c")

    def test_load_returns_none_when_nothing_cached(self):
        self.assertIsNone(subject_research.load_subject_research("no-such-video"))


class GeminiSearchProviderTest(unittest.TestCase):
    """Parsing of grounding metadata only - the network step is replaced."""

    PAYLOAD = json.dumps({
        "chunks": [
            {"uri": "https://example.test/a", "title": "example.test"},
            {"uri": "https://example.test/b", "title": "example.test"},
            {"uri": None, "title": "no-uri"},
        ],
        "supports": [
            {"text": "Sleep ambience videos commonly run for eight to ten hours.", "chunks": [0]},
            {"text": "Many channels favour a single slow-moving still image.", "chunks": [2, 1]},
            {"text": "", "chunks": [0]},
            {"text": "Dangling reference.", "chunks": [7]},
            {"text": "Sleep ambience videos commonly run for eight to ten hours.", "chunks": [0]},
        ],
    })

    def _provider(self, payload=None):
        provider = subject_research.GeminiSearchProvider()
        provider._run = lambda query: self.PAYLOAD if payload is None else payload
        return provider

    def test_each_result_is_one_sentence_attributed_to_one_url(self):
        with unittest.mock.patch.dict("os.environ", {"GEMINI_API_KEY": "k"}):
            results = self._provider().search("sleep ambience formats")
        self.assertEqual([r["url"] for r in results],
                         ["https://example.test/a", "https://example.test/b"])
        self.assertTrue(all(r["snippet"] and r["title"] for r in results))
        self.assertEqual(results[1]["snippet"],
                         "Many channels favour a single slow-moving still image.")

    def test_max_results_and_empty_grounding(self):
        with unittest.mock.patch.dict("os.environ", {"GEMINI_API_KEY": "k"}):
            self.assertEqual(len(self._provider().search("q", max_results=1)), 1)
            self.assertEqual(self._provider('{"chunks": [], "supports": []}').search("q"), [])

    def test_unconfigured_or_malformed_is_a_search_error_not_results(self):
        with unittest.mock.patch.dict("os.environ", {"GEMINI_API_KEY": ""}):
            with self.assertRaises(subject_research.SearchError):
                self._provider().search("q")
        with unittest.mock.patch.dict("os.environ", {"GEMINI_API_KEY": "k"}):
            with self.assertRaises(subject_research.SearchError):
                self._provider("not json").search("q")

    def test_gemini_is_known_but_never_selected_by_default(self):
        with unittest.mock.patch.dict("os.environ", {"GEMINI_API_KEY": "k"}, clear=False):
            os_env = __import__("os").environ
            os_env.pop("SEARCH_PROVIDER", None); os_env.pop("TEST_MODE", None)
            status = subject_research.provider_status()
        self.assertIn("gemini", status["known"])
        self.assertFalse(status["available"])
        with unittest.mock.patch.dict("os.environ", {"GEMINI_API_KEY": "k", "SEARCH_PROVIDER": "gemini"}):
            selected = subject_research._select_provider()
            # Naming the paid provider puts it in the chain - last, after
            # every free one, so it is only paid for when they come up empty.
            self.assertIsInstance(selected, subject_research.FallbackSearchProvider)
            self.assertIsInstance(selected.providers[-1], subject_research.GeminiSearchProvider)
            self.assertTrue(selected.providers[-1].configured())
            self.assertFalse(any(p.paid for p in selected.providers[:-1]))


class SearchChainTest(unittest.TestCase):
    """The cost-ordered fallback chain and the free providers' parsing.
    Every network call is replaced; nothing here touches a real service."""

    def setUp(self):
        import tempfile
        import provider_health
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = __import__("pathlib").Path(self.tmp.name)
        for name, value in (("STATE_DIR", root), ("HEALTH_PATH", root / "health.json"),
                            ("SPEND_PATH", root / "spend.jsonl")):
            patcher = unittest.mock.patch.object(provider_health, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.health = provider_health

    def provider(self, name, results=None, error=None, paid=False):
        p = FakeSearchProvider(results=results)
        p.name, p.paid = name, paid
        if error:
            p.search = unittest.mock.Mock(side_effect=subject_research.SearchError(error))
        else:
            p.search = unittest.mock.Mock(return_value=results or [])
        return p

    RESULT = [{"title": "T", "url": "https://x.test/1", "snippet": "a" * 60}]

    def test_unset_means_off(self):
        with unittest.mock.patch.dict("os.environ", {}, clear=False):
            __import__("os").environ.pop("SEARCH_PROVIDER", None)
            __import__("os").environ.pop("TEST_MODE", None)
            self.assertIsNone(subject_research._select_provider())

    def test_free_first_paid_last(self):
        with unittest.mock.patch.dict("os.environ", {"SEARCH_PROVIDER": "anthropic,brave"}):
            self.assertEqual(subject_research._chain_names(),
                             ["brave", "searxng", "youtube", "wikipedia", "anthropic"])

    def test_unknown_name_fails_closed(self):
        with unittest.mock.patch.dict("os.environ", {"SEARCH_PROVIDER": "auto,nope"}):
            self.assertIsNone(subject_research._select_provider())

    def test_falls_through_a_failure_and_cools_it_down(self):
        down = self.provider("brave", error="HTTP 402 payment required")
        up = self.provider("wikipedia", results=list(self.RESULT))
        chain = subject_research.FallbackSearchProvider([down, up])
        results = chain.search("rain")
        self.assertEqual(results[0]["provider"], "wikipedia")
        ok, why = self.health.available("search:brave")
        self.assertFalse(ok)
        self.assertIn("402", why)
        # Cooling down: the failed provider is not asked again.
        chain.search("rain")
        self.assertEqual(down.search.call_count, 1)

    def test_every_provider_failing_is_loud(self):
        chain = subject_research.FallbackSearchProvider(
            [self.provider("brave", error="HTTP 500"), self.provider("youtube", error="HTTP 403")])
        with self.assertRaises(subject_research.SearchError) as ctx:
            chain.search("rain")
        self.assertIn("brave", str(ctx.exception))
        self.assertIn("youtube", str(ctx.exception))

    def test_paid_provider_respects_the_daily_limit(self):
        paid = self.provider("anthropic", results=list(self.RESULT), paid=True)
        chain = subject_research.FallbackSearchProvider([paid])
        with unittest.mock.patch.dict("os.environ", {"DAILY_SPEND_LIMIT_USD": "0.05"}):
            chain.search("one")
            with self.assertRaises(subject_research.SearchError) as ctx:
                chain.search("two")
                chain.search("three")
        self.assertIn("daily spending limit", str(ctx.exception))
        self.assertLessEqual(self.health.spent_today(), 0.05)

    def test_wikipedia_keeps_only_pages_about_the_subject(self):
        replies = [
            {"query": {"pages": {"1": {"title": "Ambient music", "fullurl": "https://en.wikipedia.org/wiki/Ambient_music",
                                        "extract": "Ambient music is a genre of music that emphasizes tone and atmosphere."}}}},
            {"query": {"pages": {
                "2": {"index": 1, "title": "Ambient 1: Music for Airports", "fullurl": "https://w/2",
                      "extract": "Ambient 1: Music for Airports is a studio album by Brian Eno."},
                "3": {"index": 2, "title": "Doc (TV series)", "fullurl": "https://w/3",
                      "extract": "Doc is an American medical drama television series about ambient music."}}}},
        ]
        provider = subject_research.WikipediaSearchProvider()
        with unittest.mock.patch.object(subject_research, "_http_json", side_effect=replies):
            results = provider.search("ambient music", 5)
        self.assertEqual([r["title"] for r in results], ["Ambient music"])
        self.assertTrue(results[0]["exact"])

    def test_brave_and_searxng_parse_into_the_common_shape(self):
        with unittest.mock.patch.dict("os.environ", {"BRAVE_API_KEY": "k", "SEARXNG_URL": "http://searx.test"}), \
             unittest.mock.patch.object(subject_research, "_http_json", side_effect=[
                 {"web": {"results": [{"title": "<b>Rain</b>", "url": "https://b.test", "description": "Rain sounds for sleep, long enough to count as a snippet."}]}},
                 {"results": [{"title": "Rain", "url": "https://s.test", "content": "SearXNG says rain helps people sleep, in a long sentence."}]},
             ]):
            brave = subject_research.BraveSearchProvider().search("rain", 3)
            searx = subject_research.SearxngSearchProvider().search("rain", 3)
        self.assertEqual(brave[0]["title"], "Rain")
        self.assertEqual(searx[0]["url"], "https://s.test")


class FixtureSearchProviderTest(unittest.TestCase):
    """The built-in local stand-in TEST_MODE selects automatically."""

    def test_configured_and_returns_adequate_canned_results(self):
        provider = subject_research.FixtureSearchProvider()
        self.assertTrue(provider.configured())
        results = provider.search("some topic")
        self.assertGreaterEqual(len(results), subject_research.MIN_SOURCES)
        for r in results:
            self.assertTrue(r["url"])
            self.assertGreaterEqual(len(r["snippet"]), subject_research.MIN_SNIPPET_CHARS)

    def test_test_mode_selects_the_fixture_provider(self):
        import os
        prev = os.environ.get("TEST_MODE")
        os.environ["TEST_MODE"] = "1"
        try:
            provider = subject_research._select_provider()
        finally:
            if prev is None:
                os.environ.pop("TEST_MODE", None)
            else:
                os.environ["TEST_MODE"] = prev
        self.assertEqual(provider.name, "fixture")

    def test_no_provider_configured_in_production_by_default(self):
        """No SEARCH_PROVIDER set and not TEST_MODE: nothing is selected -
        the production-unconfigured, fail-closed default."""
        import os
        self.assertIsNone(os.environ.get("TEST_MODE"))
        self.assertIsNone(subject_research._select_provider())


if __name__ == "__main__":
    unittest.main()
