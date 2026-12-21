#!/usr/bin/env python3
"""YouTube intelligence: measured vs metadata vs inferred, against a stand-in
Data API. Nothing here reaches YouTube."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import research  # noqa: E402
import youtube_intel as yi  # noqa: E402

SECRET_COMMENT = "zebrafish violin requests"


def _iso(days_ago):
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


class FakeYouTube:
    """Answers the four Data API endpoints the module calls."""

    def __init__(self, videos):
        self.videos = videos
        self.calls = []

    def configured(self):
        return True

    def _get(self, endpoint, params):
        self.calls.append((endpoint, dict(params)))
        if endpoint == "search":
            ids = [v["id"] for v in self.videos]
            if params.get("publishedAfter"):
                ids = [v["id"] for v in self.videos if v["days"] <= 90]
            return {"items": [{"id": {"videoId": i}} for i in ids]}
        if endpoint == "videos":
            wanted = params["id"].split(",")
            return {"items": [self._item(v) for v in self.videos if v["id"] in wanted]}
        if endpoint == "channels":
            return {"items": [{"id": cid, "snippet": {"title": f"Channel {cid}"},
                               "statistics": {"subscriberCount": "5000", "videoCount": "40"}}
                              for cid in params["id"].split(",")]}
        if endpoint == "commentThreads":
            texts = ["Please make a longer version with no ads",
                     "I use this while studying, thank you",
                     "too loud at the start, ads ruined it",
                     "ads every ten minutes, too loud",
                     "while studying this is perfect",
                     SECRET_COMMENT]
            return {"items": [{"snippet": {"topLevelComment": {"snippet": {
                "textDisplay": t}}}} for t in texts]}
        raise AssertionError(endpoint)

    def _resolve_channel(self, value):
        return "UCchan0"

    @staticmethod
    def _item(v):
        return {
            "id": v["id"],
            "snippet": {"title": v["title"], "channelTitle": "Chan",
                        "channelId": v.get("channel", "UCchan0"),
                        "publishedAt": _iso(v["days"]), "tags": ["coffee", "brew"],
                        "thumbnails": {"medium": {"url": f"https://i.ytimg.com/vi/{v['id']}/mq.jpg"}},
                        "liveBroadcastContent": "none"},
            "contentDetails": {"duration": v["duration"]},
            "statistics": {"viewCount": str(v["views"]), "likeCount": "100",
                           "commentCount": "20"},
        }


def sample_videos():
    out = []
    for i in range(10):
        out.append({"id": f"vid{i:07d}x", "title": f"Coffee Roasting Explained | Part {i}",
                    "days": 30 + i * 40, "duration": f"PT{8 + i}M",
                    "views": 200000 - i * 15000, "channel": f"UCchan{i % 3}"})
    out.append({"id": "short00000x", "title": "Coffee in 30 seconds #shorts", "days": 10,
                "duration": "PT30S", "views": 900000, "channel": "UCchan1"})
    return out


class IntelTestCase(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        for target, value in ((yi, "INTEL_DIR"), (yi, "API_CACHE_DIR")):
            patcher = unittest.mock.patch.object(target, value, self.tmp / value)
            patcher.start()
            self.addCleanup(patcher.stop)
        measure = unittest.mock.patch.object(yi, "measure_thumbnail", side_effect=self._measure)
        measure.start()
        self.addCleanup(measure.stop)

    @staticmethod
    def _measure(url):
        # The three fastest-growing videos get dark, saturated thumbnails.
        dark = url.split("/vi/")[1][:11] in ("vid0000000x", "vid0000001x", "vid0000002x")
        return {"brightness": 0.2 if dark else 0.5, "contrast": 0.2,
                "saturation": 0.4 if dark else 0.2, "centre_emphasis": 0.1,
                "dominant_hues": ["orange"], "temperature": "warm",
                "average_colour": "#553311"}

    def analyze(self, **kw):
        return yi.analyze("intel-test", {"niche": "coffee_brewing"},
                          {"content_format": "a narrated explainer on roasting"},
                          yt=FakeYouTube(sample_videos()), **kw)


class AnalyzeTest(IntelTestCase):

    def test_patterns_keep_their_basis_and_cite_videos(self):
        intel = self.analyze(target_seconds=600)
        bases = {(p["topic"], p["basis"]) for p in intel["patterns"]}
        self.assertIn(("duration", "measured"), bases)
        self.assertIn(("titles", "metadata"), bases)
        self.assertIn(("thumbnails", "measured"), bases)
        self.assertTrue(all(p["basis"] == "inferred" for p in intel["opportunities"]))
        self.assertTrue(all(p["evidence_urls"] for p in intel["patterns"]))

    def test_a_long_form_production_is_not_compared_with_shorts(self):
        intel = self.analyze(target_seconds=600)
        self.assertEqual(intel["compared"], "long-form")
        self.assertEqual(intel["shorts_in_results"], 1)
        self.assertNotIn("short00000x", [v["video_id"] for v in intel["videos"]])

    def test_comments_are_counted_never_kept(self):
        intel = self.analyze()
        dumped = json.dumps(intel)
        self.assertNotIn(SECRET_COMMENT, dumped)
        audience = intel["audience"]
        self.assertIn("studying", audience["viewing_contexts"])
        self.assertIn("too loud", audience["complaints"])
        self.assertGreaterEqual(audience["requests"], 1)

    def test_findings_are_observations_or_interpretations_by_basis(self):
        intel = self.analyze()
        findings = yi.findings_from("intel-test", intel)
        for f in findings:
            expected = "interpretation" if f["basis"] == "inferred" else "observation"
            self.assertEqual(f["kind"], expected)
            self.assertEqual(f["provider"], "youtube-intelligence")

    def test_cached_for_the_same_niche(self):
        yt = FakeYouTube(sample_videos())
        yi.analyze("intel-test", {"niche": "coffee_brewing"}, {}, yt=yt)
        calls = len(yt.calls)
        yi.analyze("intel-test", {"niche": "coffee_brewing"}, {}, yt=yt)
        self.assertEqual(len(yt.calls), calls)

    def test_prompt_block_leads_with_opportunities_and_omits_tags(self):
        block = yi.prompt_block(self.analyze(target_seconds=600))
        self.assertIn("[inferred/", block)
        self.assertNotIn("Tags uploaders reuse", block)

    def test_viewer_searches_and_length_band_shape_the_query(self):
        yt = FakeYouTube(sample_videos())
        intel = yi.analyze("intel-test", {"niche": "adult_sleep"},
                           {"search_queries": ["rain sounds for sleeping"]}, yt=yt,
                           target_seconds=7200)
        searches = [params for endpoint, params in yt.calls if endpoint == "search"]
        self.assertTrue(all(p["q"] == "rain sounds for sleeping" for p in searches))
        self.assertTrue(all(p["videoDuration"] == "long" for p in searches))
        self.assertEqual(intel["duration_band"], "long")

    def test_too_small_a_sample_is_refused(self):
        with self.assertRaises(yi.IntelError):
            yi.analyze("intel-test", {"niche": "coffee_brewing"}, {},
                       yt=FakeYouTube(sample_videos()[:3]))

    def test_unconfigured_youtube_is_reported(self):
        yt = unittest.mock.Mock(configured=lambda: False)
        with self.assertRaises(yi.IntelError) as ctx:
            yi.analyze("intel-test", {"niche": "x"}, {}, yt=yt)
        self.assertIn("YOUTUBE_API_KEY", str(ctx.exception))

    def test_a_pasted_video_link_is_studied(self):
        yt = FakeYouTube(sample_videos())
        ref = yi.analyze_reference("intel-test",
                                   "https://www.youtube.com/watch?v=vid0000001x", yt=yt)
        self.assertEqual(ref["kind"], "video")
        self.assertTrue(any(p["basis"] == "measured" for p in ref["patterns"]))
        self.assertEqual(len(yi.load_intel("intel-test")["references"]), 1)


class MeasureTest(unittest.TestCase):

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not on PATH")
    def test_thumbnail_pixels_are_measured(self):
        png = subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=0xd02010:s=64x36",
             "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "pipe:1"],
            capture_output=True, check=True).stdout
        measured = yi.measure_image_bytes(png)
        self.assertEqual(measured["dominant_hues"][0], "red")
        self.assertEqual(measured["temperature"], "warm")
        self.assertGreater(measured["saturation"], 0.7)

    def test_youtube_links_are_recognised(self):
        self.assertTrue(yi.is_youtube_url("https://youtu.be/abcdefghijk"))
        self.assertTrue(yi.is_youtube_url("www.youtube.com/@somechannel"))
        self.assertFalse(yi.is_youtube_url("how loud should thunder be"))

    def test_disabled_under_test_mode(self):
        with unittest.mock.patch.dict("os.environ", {"TEST_MODE": "1"}):
            self.assertFalse(yi.enabled())
            self.assertIn("TEST_MODE", yi.unavailable_reason())


class MergeFindingsTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        patcher = unittest.mock.patch.object(research, "FINDINGS_DIR", self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_intelligence_can_stand_alone_and_merges_without_duplicates(self):
        finding = research._make_finding("m-test", "observation", "duration",
                                         "Median runtime 9 min.", source_url="https://y/1",
                                         confidence="VERIFIED")
        first = research.merge_findings("m-test", [finding], "youtube-intelligence",
                                        brief={"niche": "coffee"})
        again = research.merge_findings("m-test", [finding], "youtube-intelligence")
        self.assertEqual(len(first["findings"]), 1)
        self.assertEqual(len(again["findings"]), 1)
        self.assertEqual(again["provider"], "youtube-intelligence")
        self.assertEqual(again["topics_covered"], ["duration"])


if __name__ == "__main__":
    unittest.main()
