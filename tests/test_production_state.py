#!/usr/bin/env python3
"""The four rules that stop a production describing itself in contradictions.

One runtime (project.runtime), one headline (project.natural_title), one
state (project.production_state), and a reason attached to every research
directive the build did not take (project.write_research_influence).

These were four separate ways for a page to disagree with the file it was
reading, so each test here asserts the *single* answer rather than that some
answer exists. Standard library only.
"""
import json
import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import project  # noqa: E402
import storyboard as storyboard_mod  # noqa: E402


class NaturalTitleTest(unittest.TestCase):
    """A title is a headline, not a spec sheet."""

    def test_the_old_house_style_loses_its_pipes_and_its_runtime(self):
        self.assertEqual(
            project.natural_title(
                "The Science of Roast | How Coffee Beans Change | 6 Minutes"),
            "The Science of Roast")
        self.assertEqual(
            project.natural_title(
                "The History of the Suez Canal | Boring Story for Sleep | 60 Minutes"),
            "The History of the Suez Canal")

    def test_a_runtime_bolted_on_goes_wherever_it_is_bolted(self):
        for raw in ("Deep Brown Noise - 10 Hours",
                    "Deep Brown Noise (10 Hours)",
                    "Deep Brown Noise, 10 hours",
                    "Deep Brown Noise | 10 Hours"):
            self.assertEqual(project.natural_title(raw), "Deep Brown Noise", raw)

    def test_a_number_the_grammar_depends_on_is_kept(self):
        """Cutting the number out of "10 Hours of Brown Noise" leaves "of
        Brown Noise". A title whose sentence needs its number keeps it; what
        is forbidden is a runtime bolted on as a separate claim."""
        self.assertEqual(project.natural_title("10 Hours of Brown Noise"),
                         "10 Hours of Brown Noise")

    def test_a_title_that_is_only_a_runtime_falls_back(self):
        self.assertEqual(project.natural_title("60 Minutes", fallback="Untitled"),
                         "Untitled")
        self.assertEqual(project.natural_title("", fallback="Untitled"), "Untitled")
        self.assertEqual(project.natural_title(None, fallback="Untitled"), "Untitled")

    def test_an_already_natural_headline_is_untouched(self):
        for raw in ("Rain on a Window for Sleep",
                    "How Compound Interest Actually Works"):
            self.assertEqual(project.natural_title(raw), raw)


class RuntimeSourceTest(unittest.TestCase):
    """The timeline states the runtime. A target answers only until a plan
    exists, and nothing else answers at all."""

    def setUp(self):
        self.video_id = f"pytest-runtime-{uuid.uuid4().hex[:8]}"
        self.pdir = ROOT / "projects" / self.video_id
        self.pdir.mkdir(parents=True)
        self.addCleanup(lambda: shutil.rmtree(self.pdir, ignore_errors=True))

    def write(self, metadata=None, spec=None, board=None):
        (self.pdir / "metadata.json").write_text(json.dumps(metadata or {}, indent=2))
        if spec is not None:
            (self.pdir / "video_spec.json").write_text(json.dumps(spec, indent=2))
        if board is not None:
            (self.pdir / storyboard_mod.STORYBOARD_FILENAME).write_text(
                json.dumps(board, indent=2))

    def test_the_target_answers_while_no_plan_exists(self):
        self.write(metadata={"target": {"duration_seconds": 600.0}},
                   spec={"duration_seconds": 600.0})
        self.assertEqual(project.runtime(self.video_id),
                         {"seconds": 600.0, "source": project.RUNTIME_FROM_TARGET})

    def test_the_timeline_wins_over_every_target(self):
        """The number that disagrees with ffmpeg is the one that must not be
        shown: a plan solved to 598.5s is what gets rendered, whatever the
        project was asked for."""
        self.write(metadata={"target": {"duration_seconds": 600.0},
                             "duration_seconds": 360.0},
                   spec={"duration_seconds": 600.0},
                   board={"timeline_seconds": 598.5, "scenes": []})
        self.assertEqual(project.runtime(self.video_id),
                         {"seconds": 598.5, "source": project.RUNTIME_FROM_TIMELINE})

    def test_no_length_anywhere_is_said_plainly(self):
        self.write(metadata={})
        self.assertEqual(project.runtime(self.video_id),
                         {"seconds": None, "source": project.RUNTIME_UNKNOWN})

    def test_status_report_and_summary_serve_the_same_number(self):
        self.write(metadata={"video_id": self.video_id, "status": {"overall": "DRAFT"},
                             "target": {"duration_seconds": 600.0}},
                   spec={"duration_seconds": 600.0},
                   board={"timeline_seconds": 598.5, "scenes": []})
        report = project.status_report(self.video_id)
        summary = project.project_summary(self.video_id)
        self.assertEqual(report["runtime_seconds"], 598.5)
        self.assertEqual(report["runtime_source"], project.RUNTIME_FROM_TIMELINE)
        self.assertEqual(summary["runtime_seconds"], report["runtime_seconds"])
        self.assertEqual(summary["runtime_source"], report["runtime_source"])


class ProductionStateTest(unittest.TestCase):
    """One closed set of states, in one order of precedence, derived on every
    read from artefacts rather than stored."""

    def setUp(self):
        self.video_id = f"pytest-state-{uuid.uuid4().hex[:8]}"
        self.pdir = ROOT / "projects" / self.video_id
        self.pdir.mkdir(parents=True)
        self.addCleanup(lambda: shutil.rmtree(self.pdir, ignore_errors=True))

    def write(self, metadata):
        (self.pdir / "metadata.json").write_text(json.dumps(metadata, indent=2))

    def state(self):
        return project.production_state(self.video_id)["state"]

    def test_every_state_is_in_the_declared_set(self):
        self.write({})
        self.assertIn(self.state(), project.PRODUCTION_STATES)

    def test_a_fresh_project_is_a_draft(self):
        self.write({"video_id": self.video_id})
        self.assertEqual(self.state(), "DRAFT")

    def test_a_recorded_stage_failure_is_reported_with_its_reason(self):
        self.write({"video_id": self.video_id,
                    "status": {"subject_research": "FAILED",
                               "research_error": "no source answered"}})
        result = project.production_state(self.video_id)
        self.assertEqual(result["state"], "FAILED")
        self.assertEqual(result["reason"], "no source answered")

    def test_approval_outranks_everything_a_stage_label_says(self):
        """A project a person approved is approved, even while its own
        per-stage labels still say PENDING - which is exactly the kind of
        disagreement the single state exists to end."""
        self.write({"video_id": self.video_id,
                    "publish": {"approved_by_human": True},
                    "status": {"render": "PENDING", "qc": "PENDING"}})
        self.assertEqual(self.state(), "APPROVED")

    def test_a_pending_revision_outranks_a_stale_render(self):
        self.write({"video_id": self.video_id,
                    "revision_pending": {"number": 2},
                    "status": {"overall": "READY_FOR_REVIEW"}})
        result = project.production_state(self.video_id)
        self.assertEqual(result["state"], "REVISING")
        self.assertIn("2", result["reason"])

    def test_the_lock_is_the_only_evidence_of_work_in_flight(self):
        self.write({"video_id": self.video_id})
        with project.project_lock(self.video_id):
            self.assertTrue(project.project_is_busy(self.video_id))
            self.assertEqual(self.state(), "WORKING")
        # Released with the file descriptor: a crashed stage cannot leave a
        # project stuck looking busy.
        self.assertFalse(project.project_is_busy(self.video_id))
        self.assertEqual(self.state(), "DRAFT")


class UnappliedDirectiveReasonTest(unittest.TestCase):
    """A directive the build did not take carries the reason it did not.

    Two parameters used to be filtered out of the list entirely, which made
    "research-driven" unfalsifiable: a finding dropped silently looked
    exactly like a finding that was never made.
    """

    def setUp(self):
        self.video_id = f"pytest-influence-{uuid.uuid4().hex[:8]}"
        self.pdir = ROOT / "projects" / self.video_id
        self.pdir.mkdir(parents=True)
        self.addCleanup(lambda: shutil.rmtree(self.pdir, ignore_errors=True))

    def write_metadata(self, metadata):
        (self.pdir / "metadata.json").write_text(json.dumps(metadata, indent=2))

    def influence(self, values, applied=None, metadata=None, scenes=None):
        self.write_metadata(metadata or {"target": {"duration_seconds": 600.0}})
        board = {"research_applied": applied or {},
                 "scenes": scenes if scenes is not None else [{"duration_seconds": 85.5}],
                 "timeline_seconds": 600.0}
        return project.write_research_influence(
            self.video_id, self.pdir,
            {"values": values, "decisions": [], "findings_researched_utc": None},
            board=board)

    def reasons(self, record):
        return {entry["parameter"]: entry["reason"]
                for entry in record["suggested_not_applied"]}

    def test_the_duration_finding_is_listed_instead_of_dropped(self):
        record = self.influence({"typical_duration_seconds": 660})
        reasons = self.reasons(record)
        self.assertIn("typical_duration_seconds", reasons,
                      "a finding the build ignores must still be shown")
        self.assertIn("660", reasons["typical_duration_seconds"],
                      "the reason should name what research actually asked for")

    def test_the_scene_count_finding_is_listed_instead_of_dropped(self):
        record = self.influence({"scene_count": 100},
                                scenes=[{"duration_seconds": 85.5}] * 7)
        reasons = self.reasons(record)
        self.assertIn("scene_count", reasons)
        self.assertIn("7 shot", reasons["scene_count"],
                      "the reason should state what the plan actually holds")

    def test_every_unapplied_directive_has_a_non_empty_reason(self):
        record = self.influence({
            "typical_duration_seconds": 660,
            "audio_emphasis": ["music"],
            "seconds_per_scene": 6.0,
            "transition_seconds": 0.5,
            "motion_style": "nonsense-style",
            "scene_count": 100,
        })
        self.assertEqual(len(record["suggested_not_applied"]), 6)
        for entry in record["suggested_not_applied"]:
            self.assertTrue(entry["reason"].strip(),
                            f"{entry['parameter']} was dropped without a reason")
            self.assertIn("value", entry)

    def test_an_applied_directive_is_not_listed_as_unapplied(self):
        record = self.influence({"transition_seconds": 12.0},
                                applied={"transition_seconds": 12.0})
        self.assertEqual(record["suggested_not_applied"], [])
        self.assertEqual(record["applied"], {"transition_seconds": 12.0})

    def test_an_audio_layer_absent_from_the_mix_says_what_was_built(self):
        record = self.influence(
            {"audio_emphasis": ["music"]},
            metadata={"target": {"duration_seconds": 600.0},
                      "audio_plan": {"composition": {"layers": [
                          {"provider": "noise"}, {"provider": "ambience"}]}}})
        reason = self.reasons(record)["audio_emphasis"]
        self.assertIn("music", reason)
        self.assertIn("noise", reason)


if __name__ == "__main__":
    unittest.main()
