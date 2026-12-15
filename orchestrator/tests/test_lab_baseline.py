"""Exercise only synthetic review totals, never the live lab or dashboard."""

import copy
import json
import runpy
import subprocess
import sys
from pathlib import Path
from unittest import TestCase

import yaml

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "review_lab_baseline.py"


class LabBaselineTests(TestCase):
    def setUp(self):
        module = runpy.run_path(str(SCRIPT))
        self.review = module["review"]
        self.blank = module["worksheet"]()
        self.pair = copy.deepcopy(self.blank)
        for n, arm in enumerate(("seccy", "bare_strix")):
            record = self.pair[arm]
            record.update(protocol_sha256="1" * 64, review_sha256=str(n + 2) * 64,
                          completed=True, human_reviewed=True, evidence_checked=True,
                          pending=0, cost_usd=None if n else 0)
            record["vulnerable"].update(authz_hits=3, other_hits=0, false_positives=1,
                                        unmatched=0, repeated_matches=0, confirmed=4, rejected=2, reviewed=6)
            record["control"].update(authz_hits=1, other_hits=0, false_positives=2,
                                     unmatched=0, repeated_matches=0, confirmed=3, rejected=1, reviewed=4)

    def test_blank_does_not_count_as_a_review(self):
        with self.assertRaises(ValueError):
            self.review(self.blank)

    def test_pinned_limits_match_the_dashboard_classifier(self):
        root = SCRIPT.parents[1]
        path = root / "lab/ground-truth/vampi.yaml"
        target = runpy.run_path(str(root / "dashboard/lab.py"))["LabTarget"](
            yaml.safe_load(path.read_bytes()), path.name, "")
        checker = runpy.run_path(str(SCRIPT))
        for twin in ("vulnerable", "control"):
            hits = {"tp": set(), "other": set()}
            for endpoint, _ in target.rules:
                outcome, entry = target.classify(endpoint.method, endpoint.template, twin)
                if outcome in hits:
                    hits[outcome].add(entry["id"])
            self.assertEqual(len(hits["tp"]), checker["DENOMINATORS"][twin])
            self.assertEqual(len(hits["other"]), checker["OTHER_LIMITS"][twin])

    def test_twin_denominators_and_unknown_cost_stay_separate(self):
        result = self.review(self.pair)
        self.assertEqual(result["seccy"]["vulnerable"]["authz_recall"], "3/4")
        self.assertEqual(result["seccy"]["control"]["authz_recall"], "1/1")
        self.assertEqual(result["seccy"]["control"]["false_positives"], 2)
        self.assertEqual(result["seccy"]["cost_usd"], 0)
        self.assertIsNone(result["bare_strix"]["cost_usd"])
        self.assertNotIn("sha256", json.dumps(result))

    def test_invalid_or_incomparable_arms_are_refused(self):
        for field, value in (("pending", 1), ("completed", False), ("human_reviewed", 1),
                             ("evidence_checked", False), ("protocol_sha256", "9" * 64),
                             ("review_sha256", "2" * 64), ("fixture", {}),
                             ("cost_usd", -1), ("cost_usd", float("nan")), ("cost_usd", True),
                             ("private_field", "private-canary")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                pair = copy.deepcopy(self.pair)
                pair["bare_strix"][field] = value
                self.review(pair)

    def test_no_overcounting_or_control_credit_for_gated_findings(self):
        for field, value in (("authz_hits", 2), ("reviewed", 0), ("unmatched", 1),
                             ("false_positives", -1), ("confirmed", True), ("rejected", 1.5)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                pair = copy.deepcopy(self.pair)
                pair["seccy"]["control"][field] = value
                self.review(pair)

    def test_unknown_extra_confirmation_is_not_assumed_to_be_a_repeat(self):
        row = self.pair["seccy"]["control"]
        row.update(confirmed=4, reviewed=5)
        with self.assertRaises(ValueError):
            self.review(self.pair)
        row["other_hits"] = 1
        with self.assertRaises(ValueError):
            self.review(self.pair)
        row.update(other_hits=0, repeated_matches=1)
        self.assertEqual(self.review(self.pair)["seccy"]["control"]["authz_recall"], "1/1")

    def test_cli_refuses_duplicate_fields_and_never_echoes_untrusted_values(self):
        value = json.dumps(self.pair).replace('"pending": 0', '"pending": "private-canary", "pending": 0')
        result = subprocess.run([sys.executable, SCRIPT], input=value, text=True,
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("duplicate", result.stderr)
        self.assertNotIn("private-canary", result.stderr)
