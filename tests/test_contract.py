"""The integration contract describes this system truthfully.

These are the tests that keep the contract honest rather than decorative:
every operation it advertises has to be real, every boundary has to name a
file that exists, and reading it must not touch the network, spend money or
change anything on disk.
"""
import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import contract  # noqa: E402
import worker  # noqa: E402


class ContractShapeTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.document = contract.build()

    def test_it_is_versioned_major_minor(self):
        major, _, minor = contract.CONTRACT_VERSION.partition(".")
        self.assertTrue(major.isdigit() and minor.isdigit(),
                        contract.CONTRACT_VERSION)
        self.assertEqual(self.document["contract_version"],
                         contract.CONTRACT_VERSION)

    def test_it_says_content_machine_stands_alone(self):
        self.assertTrue(self.document["independent"])

    def test_it_is_json_serialisable_as_handed_to_an_orchestrator(self):
        json.dumps(self.document)

    def test_the_static_half_carries_no_host_state(self):
        static = contract.build(include_capabilities=False)
        self.assertNotIn("capabilities", static)
        self.assertIn("operations", static)

    def test_every_operation_declares_cost_and_who_may_finish_it(self):
        self.assertTrue(self.document["operations"])
        ids = set()
        for op in self.document["operations"]:
            self.assertNotIn(op["id"], ids, "duplicate operation id")
            ids.add(op["id"])
            self.assertIn(op["cost"], self.document["cost_classes"], op["id"])
            self.assertIn(op["approval"], (None, "self", "human"), op["id"])
            self.assertTrue(op["summary"], op["id"])
            self.assertTrue(op["http"] or op["cli"], op["id"])
            if op["http"]:
                self.assertIn(op["http"]["method"], ("GET", "POST"), op["id"])
                self.assertTrue(op["http"]["path"].startswith(
                    self.document["api_prefix"]), op["id"])

    def test_a_read_only_operation_never_mutates(self):
        for op in self.document["operations"]:
            if op["approval"] is None:
                self.assertFalse(op["mutates"], op["id"])

    def test_producing_a_video_ends_at_a_human_gate(self):
        by_id = {op["id"]: op for op in self.document["operations"]}
        self.assertEqual(by_id["project.produce"]["approval"], "human")
        self.assertEqual(by_id["review.decide"]["approval"], "human")

    def test_every_boundary_points_at_code_that_exists(self):
        self.assertTrue(self.document["boundaries"])
        import re
        for rule in self.document["boundaries"]:
            self.assertTrue(rule["rule"] and rule["detail"])
            # "scripts/worker.py (claim, TRANSITIONS)" - the parenthesised
            # symbols are a reading aid; the paths are the claim being made.
            bare = re.sub(r"\([^)]*\)", "", rule["enforced_in"])
            for path in (p.strip() for p in bare.split(",")):
                if not path:
                    continue
                self.assertTrue((ROOT / path).exists(),
                                f"{rule['rule']}: {path} does not exist")

    def test_the_production_grade_refusal_is_stated(self):
        rules = " ".join(r["rule"] for r in self.document["boundaries"])
        self.assertIn("production-grade", rules)

    def test_audit_trails_name_a_real_location(self):
        for trail in self.document["audit_trails"]:
            self.assertTrue(trail["subject"] and trail["contents"])
            self.assertTrue(trail["where"])
            if trail["http"]:
                self.assertTrue(trail["http"].startswith(contract.API_PREFIX))

    def test_limits_come_from_the_modules_that_enforce_them(self):
        limits = self.document["limits"]["worker"]
        self.assertEqual(limits["online_window_seconds"], worker.online_seconds())
        self.assertEqual(limits["lease_seconds"], worker.lease_seconds())
        self.assertEqual(limits["max_attempts_default"], worker.DEFAULT_MAX_ATTEMPTS)
        self.assertEqual(limits["verifiable_capabilities"],
                         dict(worker.VERIFIABLE_CAPABILITIES))
        self.assertIn("daily_limit_usd", self.document["limits"]["spend"])

    def test_capabilities_describe_research_gpu_and_narration(self):
        caps = self.document["capabilities"]
        self.assertIn("available", caps["research"])
        self.assertIn("state", caps["depicted_imagery"])
        self.assertIn("available", caps["narration"])


class ContractSideEffectTests(unittest.TestCase):
    """Reading the contract is free in every sense."""

    def test_building_it_writes_nothing_and_contacts_nothing(self):
        import urllib.request

        def refuse(*args, **kwargs):
            raise AssertionError("the contract made a network call")

        before = {p: p.stat().st_mtime for p in (ROOT / ".runtime").glob("*")}
        original = urllib.request.urlopen
        urllib.request.urlopen = refuse
        try:
            contract.build()
        finally:
            urllib.request.urlopen = original
        after = {p: p.stat().st_mtime for p in (ROOT / ".runtime").glob("*")}
        self.assertEqual(before, after)


class ContractCliTests(unittest.TestCase):
    """The CLI entry point loads the repository .env, the way every other
    entry point does. That must not escape into the rest of the suite."""

    def setUp(self):
        from unittest import mock
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_version_alone(self):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = contract.main(["--version"])
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue().strip(), contract.CONTRACT_VERSION)

    def test_json_output_parses(self):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            contract.main(["--json", "--static"])
        document = json.loads(out.getvalue())
        self.assertEqual(document["product"], contract.PRODUCT)

    def test_the_human_summary_lists_the_gates(self):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            contract.main([])
        text = out.getvalue()
        self.assertIn("integration contract", text)
        self.assertIn("human approval", text)
        self.assertIn("boundaries", text)


if __name__ == "__main__":
    unittest.main()
