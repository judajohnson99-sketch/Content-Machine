#!/usr/bin/env python3
"""YouTube is off in code: with CM_YOUTUBE_INTEL missing, 0 or 1, and a key
present, no path opens a connection to it. The network is a recording stub."""
import os
import re
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import project  # noqa: E402
import provider_health  # noqa: E402
import research  # noqa: E402
import subject_research  # noqa: E402
import youtube_guard  # noqa: E402
import youtube_intel  # noqa: E402

FLAGS = (None, "0", "1")
KEYS = ("a-real-looking-key", "proxy")
VIDEO = "https://www.youtube.com/watch?v=abcdefghijk"
BRIEF = {"niche": "coffee_brewing"}


class NetworkUsed(AssertionError):
    pass


class GuardTest(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.requests = []

        def urlopen(request, *args, **kwargs):
            self.requests.append(getattr(request, "full_url", request))
            raise NetworkUsed(self.requests[-1])

        root = Path(tmp.name)
        for patcher in (
                unittest.mock.patch("urllib.request.urlopen", urlopen),
                unittest.mock.patch.object(youtube_intel, "INTEL_DIR", root / "intel"),
                unittest.mock.patch.object(youtube_intel, "API_CACHE_DIR", root / "api"),
                unittest.mock.patch.object(provider_health, "available",
                                           lambda key: (True, ""))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def under_every_setting(self, check):
        """Run ``check`` for each flag value and kind of key, outside TEST_MODE."""
        for flag in FLAGS:
            for key in KEYS:
                env = {k: v for k, v in os.environ.items()
                       if k not in ("TEST_MODE", "CM_YOUTUBE_INTEL")}
                env["YOUTUBE_API_KEY"] = key
                if flag is not None:
                    env["CM_YOUTUBE_INTEL"] = flag
                with self.subTest(flag=flag, key=key), \
                        unittest.mock.patch.dict(os.environ, env, clear=True):
                    self.requests.clear()
                    check()
                    self.assertEqual(self.requests, [])

    def test_pipeline_competitor_intelligence(self):
        def check():
            status = {}
            self.assertIsNone(project._run_youtube_intelligence(
                "guard-test", BRIEF, {}, status, force=True))
            self.assertEqual(status["youtube_intelligence"], "UNAVAILABLE")
            self.assertEqual(status["youtube_intelligence_error"], youtube_guard.REASON)
            self.assertFalse(youtube_intel.enabled())
        self.under_every_setting(check)

    def test_direct_analysis(self):
        def check():
            with self.assertRaisesRegex(youtube_intel.IntelError, "disabled"):
                youtube_intel.analyze("guard-test", BRIEF, {}, force=True)
        self.under_every_setting(check)

    def test_pasted_link(self):
        def check():
            for url in (VIDEO, "https://www.youtube.com/@somechannel"):
                with self.assertRaisesRegex(youtube_intel.IntelError, "disabled"):
                    youtube_intel.analyze_reference("guard-test", url, force=True)
        self.under_every_setting(check)

    def test_thumbnail_download(self):
        def check():
            self.assertIsNone(youtube_intel.measure_thumbnail(
                "https://i.ytimg.com/vi/abcdefghijk/mq.jpg"))
        self.under_every_setting(check)

    def test_search_provider_directly_and_in_the_chain(self):
        def check():
            provider = subject_research.YouTubeSearchProvider()
            self.assertFalse(provider.configured())
            self.assertEqual(provider.setup_hint(), youtube_guard.REASON)
            with self.assertRaisesRegex(subject_research.SearchError, "disabled"):
                provider.search("coffee roasting")
            chain = subject_research.FallbackSearchProvider([provider])
            self.assertFalse(chain.configured())
            with self.assertRaises(subject_research.SearchError):
                chain.search("coffee roasting")
        self.under_every_setting(check)

    def test_format_research_and_the_raw_request(self):
        def check():
            provider = research.YouTubeProvider()
            self.assertFalse(provider.configured())
            self.assertEqual(provider.detail(), youtube_guard.REASON)
            with self.assertRaisesRegex(research.ResearchError, "disabled"):
                provider.observe("coffee_brewing")
            with self.assertRaisesRegex(research.ResearchError, "disabled"):
                provider._get("search", {"q": "x"})
        self.under_every_setting(check)

    def test_named_channel_or_video(self):
        def check():
            for ref in ({"type": "channel", "value": "@example"},
                        {"type": "video", "value": VIDEO}):
                with self.assertRaisesRegex(research.ResearchError, "disabled"):
                    research.YouTubeProvider().describe_seed(ref)
        self.under_every_setting(check)

    def test_a_named_channel_falls_back_to_the_search_provider(self):
        ref = {"type": "channel", "value": "@example"}
        web = unittest.mock.Mock()
        web.name = "stand-in"
        def check():
            with unittest.mock.patch.object(research, "cached_search",
                                            return_value=([], False)) as search:
                _, used = research._seed_findings(
                    "guard-test", ref, "q", web, research.YouTubeProvider(), True)
            search.assert_called_once()
            self.assertEqual(used, "stand-in")
        self.under_every_setting(check)

    def test_no_unguarded_youtube_address_in_the_scripts(self):
        """A new caller has to be added here, and so guarded, on purpose."""
        address = re.compile(r"googleapis\.com/youtube|youtubei|ytimg\.com/|youtube\.com/oembed")
        found = {p.name for p in (ROOT / "scripts").glob("*.py")
                 if address.search(p.read_text(encoding="utf-8"))}
        self.assertEqual(found, {"research.py", "subject_research.py"})


if __name__ == "__main__":
    unittest.main()
