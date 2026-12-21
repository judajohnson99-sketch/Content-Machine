#!/usr/bin/env python3
"""Niche, Format and Creative Style: adoption, forking, editing, and what
the style changes about the build."""
import json
import shutil
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import creative_profile as cp  # noqa: E402
import goal  # noqa: E402
import research  # noqa: E402

CATALOGUE = {"concepts": [{
    "id": "shared-rain", "niche": "adult_sleep", "content_format": "8h rain loop",
    "target_audience": "adults", "visual_concept": "dark window, rain",
    "audio_concept": "rain", "spec_template": "templates/long_slow_motion_ambient.json",
    "procedural_visuals_acceptable": True, "audio_source_requirement": "synthesisable_now",
}]}


class ProfileTestCase(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "concepts.json").write_text(json.dumps(CATALOGUE))
        for target, name, value in (
                (goal, "DERIVED_DIR", self.tmp / "derived"),
                (cp, "CONCEPTS_PATH", self.tmp / "concepts.json"),
                (cp, "PROJECTS_DIR", self.tmp / "projects"),
                (research, "BRIEFS_DIR", self.tmp / "briefs")):
            patcher = unittest.mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def make_project(self, video_id="p1", **metadata):
        pdir = self.tmp / "projects" / video_id
        pdir.mkdir(parents=True)
        base = {"video_id": video_id, "selected_title": "", "concept": "", "description": "",
                "audience": "", "visual_style": "", "tags": [], "experiment": {}}
        base.update(metadata)
        (pdir / "metadata.json").write_text(json.dumps(base))
        return video_id

    def metadata(self, video_id="p1"):
        return json.loads((self.tmp / "projects" / video_id / "metadata.json").read_text())


class AdoptionTest(ProfileTestCase):

    def test_a_known_niche_is_adopted_without_a_model_call(self):
        self.make_project(selected_title="Coffee roasting", experiment={"niche": "coffee"})
        with unittest.mock.patch.object(goal, "derive_plan") as derive:
            concept = cp.ensure_concept("p1")
        derive.assert_not_called()
        self.assertEqual(concept["niche"], "coffee")
        self.assertTrue(concept["derived_from_project"])
        self.assertEqual(self.metadata()["experiment"]["concept_id"], "p1")

    def test_a_production_with_no_words_asks_for_its_niche(self):
        self.make_project()
        with self.assertRaises(cp.ProfileError) as ctx:
            cp.ensure_concept("p1")
        self.assertIn("Niche", str(ctx.exception))

    def test_an_inference_failure_is_reported_not_guessed(self):
        self.make_project(selected_title="Some long production title here")
        with unittest.mock.patch.object(goal, "derive_plan", side_effect=RuntimeError("no credit")):
            with self.assertRaises(cp.ProfileError) as ctx:
                cp.ensure_concept("p1")
        self.assertIn("no credit", str(ctx.exception))

    def test_imported_audio_is_recorded_as_existing_audio(self):
        self.make_project(experiment={"niche": "lofi"},
                          ingestion={"inputs": [{"selected_path": "/x/track.mp3"}]})
        self.assertEqual(cp.ensure_concept("p1")["audio_source_requirement"],
                         "licensed_or_recorded")


class EditTest(ProfileTestCase):

    def test_editing_a_shared_concept_forks_it(self):
        self.make_project(experiment={"concept_id": "shared-rain"})
        profile = cp.set_profile("p1", {"niche": "Focus Study",
                                        "style": {"pacing": "brisk"}}, editor="owner")
        self.assertEqual(profile["niche"], "focus_study")
        self.assertEqual(profile["style"]["pacing"], "brisk")
        self.assertFalse(profile["shared_concept"])
        catalogue = json.loads((self.tmp / "concepts.json").read_text())
        self.assertEqual(catalogue["concepts"][0]["niche"], "adult_sleep")
        meta = self.metadata()
        self.assertEqual(meta["experiment"]["concept_id"], "p1")
        self.assertEqual(meta["experiment"]["forked_concept_from"], "shared-rain")
        self.assertTrue(meta["profile_pending"]["force_research"])
        self.assertTrue(meta["profile_pending"]["force_creative"])

    def test_a_niche_edit_updates_the_research_brief(self):
        self.make_project(experiment={"concept_id": "shared-rain"})
        research.save_brief("p1", {"niche": "adult_sleep", "likes": ["rain"]})
        cp.set_profile("p1", {"niche": "coffee"})
        brief = research.load_brief("p1")
        self.assertEqual(brief["niche"], "coffee")
        self.assertEqual(brief["likes"], ["rain"])

    def test_a_visual_edit_clears_only_visual_plans(self):
        self.make_project(experiment={"concept_id": "shared-rain"},
                          visual_plan={"prompt": "p", "direction": {"x": 1}},
                          audio_plan={"composition": {"layers": [1]}})
        cp.set_profile("p1", {"style": {"visual": "bright kitchen, morning light"}})
        meta = self.metadata()
        self.assertNotIn("direction", meta["visual_plan"])
        self.assertIn("composition", meta["audio_plan"])
        self.assertFalse(meta["profile_pending"]["force_research"])
        self.assertEqual(meta["visual_style"], "bright kitchen, morning light")

    def test_competitor_search_is_editable_and_reruns_research(self):
        self.make_project(experiment={"concept_id": "shared-rain"})
        profile = cp.set_profile("p1", {"search": "rain sounds for sleeping, , rain on window"})
        self.assertEqual(profile["search"], ["rain sounds for sleeping", "rain on window"])
        self.assertTrue(self.metadata()["profile_pending"]["force_research"])

    def test_bad_choices_are_refused(self):
        self.make_project(experiment={"concept_id": "shared-rain"})
        with self.assertRaises(cp.ProfileError):
            cp.set_profile("p1", {"style": {"pacing": "frantic"}})
        with self.assertRaises(cp.ProfileError):
            cp.set_profile("p1", {"niche": "   "})

    def test_no_change_records_nothing(self):
        self.make_project(experiment={"concept_id": "shared-rain"})
        cp.set_profile("p1", {"niche": "adult_sleep"})
        self.assertNotIn("profile_pending", self.metadata())


class StyleDirectivesTest(unittest.TestCase):

    def concept(self, pacing, source):
        return {"spec_template": "templates/explainer_slideshow.json",
                "creative_style": {"pacing": pacing, "editing": "cuts", "source": source}}

    def test_an_operator_style_overrides_research(self):
        merged, applied = cp.merge_directives(
            {"seconds_per_scene": 20.0, "scene_count": 30}, self.concept("brisk", "operator"),
            600, 6.0)
        self.assertEqual(merged["seconds_per_scene"], 3.0)
        self.assertNotIn("scene_count", merged)
        self.assertEqual(merged["transition_seconds"], 0.2)
        self.assertTrue(all(d["origin"] == "style" for d in applied))

    def test_an_inferred_style_only_fills_gaps(self):
        merged, applied = cp.merge_directives(
            {"seconds_per_scene": 20.0}, self.concept("brisk", "inferred"), 600, 6.0)
        self.assertEqual(merged["seconds_per_scene"], 20.0)
        self.assertEqual(merged["transition_seconds"], 0.2)
        self.assertEqual([d["parameter"] for d in applied], ["transition_seconds"])

    def test_older_concepts_get_a_style_from_their_template(self):
        style = cp.creative_style({"spec_template": "templates/long_static_ambient.json"})
        self.assertEqual((style["pacing"], style["editing"]), ("slow", "dissolves"))

    def test_older_concepts_keep_their_edit_until_a_style_is_saved(self):
        merged, applied = cp.merge_directives(
            {"seconds_per_scene": 9.0}, {"spec_template": "templates/long_static_ambient.json"},
            1800, 15.0)
        self.assertEqual(merged, {"seconds_per_scene": 9.0})
        self.assertEqual(applied, [])


class DerivedStyleTest(unittest.TestCase):

    def test_a_goal_plan_carries_an_editable_style(self):
        plan = goal.sanitize_plan({"niche": "coffee_brewing", "shape": "explainer",
                                   "narration": "narrated", "pacing": "brisk",
                                   "editing": "cuts", "tone": "curious"}, "a coffee explainer")
        concept = goal.concept_from_plan(plan, "c1", "a coffee explainer")
        self.assertEqual(concept["creative_style"],
                         {"tone": "curious", "pacing": "brisk", "editing": "cuts",
                          "source": "inferred"})

    def test_an_invalid_pacing_falls_back_by_shape(self):
        plan = goal.sanitize_plan({"shape": "ambient_motion", "pacing": "warp"}, "rain sounds")
        self.assertEqual(plan["pacing"], "slow")


if __name__ == "__main__":
    unittest.main()
