"""The engagement gate refuses non-lab runs without a valid record. Offline only."""

import datetime as dt
import io
import os
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import yaml

import harness
from harness import engagement
from harness.config import LAB_HOST, REPO
from harness.engagement import EngagementRefused, check

TODAY = dt.date(2026, 12, 14)
LAB = [f"{LAB_HOST}:5061", f"{LAB_HOST}:5062"]


def record(**overrides):
    base = {
        "program": "example-program",
        "platform": "example-platform",
        "policy_url": "https://example.invalid/policy",
        "enrolled_on": "2026-12-01",
        "reviewed_on": "2026-12-10",
        "expires_on": "2027-01-10",
        "reviewed_by": "reviewer",
        "automation_permitted": True,
        "test_accounts_owned": True,
        "max_rps": 2,
        "scope": ["api.example.invalid:443"],
        "out_of_scope": ["admin.example.invalid:443"],
        "data_handling": "own test accounts only; delete artifacts after triage",
        "disclosure_channel": "platform report form",
    }
    base.update(overrides)
    return {key: value for key, value in base.items() if value is not None}


class EngagementGateTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "engagement.yaml"

    def _check(self, rec=None, *, program="example-program", scope=("api.example.invalid:443",), rps=1.0):
        if rec is not None:
            self.path.write_text(yaml.safe_dump(rec))
        return check(program, list(scope), rps, today=TODAY, environ={engagement.ENV_VAR: str(self.path)})

    def test_lab_run_needs_no_record(self):
        self.assertIsNone(check("lab", LAB, 4, today=TODAY, environ={}))
        self.assertIsNone(check("lab", LAB[:1], 4, today=TODAY, environ={}))

    def test_non_lab_without_record_is_refused(self):
        for program, scope in (("example-program", LAB), ("lab", ["api.example.invalid:443"]),
                               ("lab", LAB + ["api.example.invalid:443"])):
            with self.subTest(program=program, scope=scope), self.assertRaisesRegex(EngagementRefused, "requires"):
                check(program, scope, 1, today=TODAY, environ={})

    def test_valid_record_is_accepted(self):
        self.assertEqual(self._check(record())["program"], "example-program")

    def test_each_required_field_is_checked(self):
        for name in record():
            with self.subTest(name), self.assertRaises(EngagementRefused):
                self._check(record(**{name: None}))

    def test_last_day_at_the_rate_limit_and_subset_of_scope_are_accepted(self):
        rec = record(expires_on=TODAY, max_rps=0.5,
                     scope=["API.example.invalid:443", "other.example.invalid:443"])
        self.assertEqual(self._check(rec, rps=0.5)["program"], "example-program")

    def test_ambiguous_permissions_are_refused_before_yaml_can_overwrite_them(self):
        valid = yaml.safe_dump(record())
        for extra in ("automation_permitted: false", "max_rps: 0.1",
                      "out_of_scope: [api.example.invalid:443]", "<<: {automation_permitted: false}"):
            with self.subTest(extra), self.assertRaises(EngagementRefused):
                self.path.write_text(extra + "\n" + valid)
                self._check()

    def test_record_does_not_interpret_yaml_tags_or_aliases_as_attestations(self):
        prefix = yaml.safe_dump(record(automation_permitted=None, test_accounts_owned=None))
        for fields in ("automation_permitted: &ok true\ntest_accounts_owned: *ok",
                       "automation_permitted: !!bool true\ntest_accounts_owned: true"):
            with self.subTest(fields), self.assertRaises(EngagementRefused):
                self.path.write_text(prefix + fields + "\n")
                self._check()

    def test_permissions_require_literal_true(self):
        for field in ("automation_permitted", "test_accounts_owned"):
            for value in ("yes", "on", "True", "!!bool invalid"):
                with self.subTest(field=field, value=value), self.assertRaises(EngagementRefused):
                    self.path.write_text(yaml.safe_dump(record(**{field: None})) + f"{field}: {value}\n")
                    self._check()

    def test_bad_record_values_are_refused_without_printing_private_data(self):
        for contents in (b"expires_on: \xff", b"expires_on: 2026-02-30",
                         b"program: [", b"expires_on: !!timestamp invalid",
                         b"private-marker: unexpected field"):
            self.path.write_bytes(b"platform: private-marker\n" + contents)
            with self.subTest(contents):
                with self.assertRaises(EngagementRefused) as refused:
                    self._check()
                self.assertNotIn("private-marker", str(refused.exception))

    def test_rate_must_be_an_unambiguous_decimal(self):
        for value in ("1:30", "0x10", ".nan", ".inf"):
            with self.subTest(value), self.assertRaises(EngagementRefused):
                self.path.write_text(yaml.safe_dump(record(max_rps=None)) + f"max_rps: {value}\n")
                self._check()

    def test_invalid_rate_cannot_pass_the_pre_connection_check(self):
        for rate in (0, -1, float("nan"), float("inf"), 5e-324):
            with self.subTest(rate=rate), self.assertRaises(EngagementRefused):
                self._check(record(), rps=rate)
        with self.assertRaises(EngagementRefused):
            self._check(record(max_rps=10**400))

    def test_empty_or_invalid_configured_scope_is_refused_even_for_lab(self):
        for scope in ([], ["bad-entry"], ["*.example.invalid:443"]):
            with self.subTest(scope=scope), self.assertRaises(EngagementRefused):
                check("lab", scope, 1, today=TODAY, environ={})

    def test_each_invalid_record_is_refused(self):
        cases = {
            "missing disclosure channel": (record(disclosure_channel=None), {}),
            "blank data handling": (record(data_handling="  "), {}),
            "program mismatch": (record(program="other"), {}),
            "expired": (record(expires_on="2026-12-13"), {}),
            "future enrollment": (record(enrolled_on="2026-12-15"), {}),
            "future review": (record(reviewed_on="2026-12-15"), {}),
            "review before enrollment": (record(reviewed_on="2026-11-30"), {}),
            "bad date": (record(expires_on="soon"), {}),
            "timestamp instead of date": (record(expires_on=dt.datetime(2027, 1, 10)), {}),
            "automation not permitted": (record(automation_permitted=False), {}),
            "automation string": (record(automation_permitted="true"), {}),
            "accounts not owned": (record(test_accounts_owned=None), {}),
            "rate above policy": (record(max_rps=0.5), {}),
            "boolean max_rps": (record(max_rps=True), {}),
            "scope not listed": (record(), {"scope": ("api.example.invalid:443", "other.example.invalid:443")}),
            "scope excluded": (record(out_of_scope=["api.example.invalid:443"]), {}),
            "ambiguous exclusion": (record(out_of_scope=["*.example.invalid:443"]), {}),
            "space in exclusion": (record(out_of_scope=[" api.example.invalid:443"]), {}),
            "trailing dot in exclusion": (record(out_of_scope=["api.example.invalid.:443"]), {}),
            "same lab host, other port": (record(scope=[f"{LAB_HOST}:443"]), {"scope": [f"{LAB_HOST}:443"]}),
            "empty scope": (record(), {"scope": ()}),
            "lab mixed in": (record(scope=["api.example.invalid:443", LAB[0]]), {"scope": ("api.example.invalid:443", LAB[0])}),
            "lab label": (record(program="lab"), {"program": "lab"}),
            "scope not a list": (record(scope="api.example.invalid:443"), {}),
            "bad scope entry": (record(scope=["https://api.example.invalid"]), {}),
        }
        for name, (rec, kwargs) in cases.items():
            with self.subTest(name), self.assertRaises(EngagementRefused):
                self._check(rec, **kwargs)

    def test_unreadable_or_malformed_record_is_refused(self):
        with self.assertRaisesRegex(EngagementRefused, "could not be read"):
            self._check()
        self.path.write_text("program: [")
        with self.assertRaisesRegex(EngagementRefused, "not valid YAML"):
            self._check()
        self.path.write_text("- a list")
        with self.assertRaisesRegex(EngagementRefused, "mapping"):
            self._check()

    def test_record_inside_repository_is_refused(self):
        with self.assertRaisesRegex(EngagementRefused, "outside the repository"):
            check("example-program", ["api.example.invalid:443"], 1, today=TODAY,
                  environ={engagement.ENV_VAR: str(REPO / "engagement.yaml")})

    def test_symlink_to_a_repository_file_is_refused(self):
        self.path.symlink_to(REPO / "README.md")
        with self.assertRaisesRegex(EngagementRefused, "outside the repository"):
            self._check()

    def test_record_size_is_bounded_before_parsing(self):
        self.path.write_text(yaml.safe_dump(record()) + "#" + "x" * 65536)
        with self.assertRaisesRegex(EngagementRefused, "64 KiB"):
            self._check()

    def test_hard_link_cannot_mask_a_record_in_the_checkout(self):
        checkout = self.path.parent / "checkout"
        checkout.mkdir()
        original = checkout / "private.yaml"
        original.write_text(yaml.safe_dump(record()))
        self.path.hardlink_to(original)
        with patch("harness.engagement.REPO", checkout), self.assertRaises(EngagementRefused):
            self._check()

    def test_record_replaced_after_inspection_is_refused(self):
        self.path.write_text(yaml.safe_dump(record(automation_permitted=False)))
        replacement = self.path.with_name("other.yaml")
        replacement.write_text(yaml.safe_dump(record()))
        original_stat = Path.stat
        path = self.path.resolve()

        def replace_after_stat(file, **kwargs):
            inspected = original_stat(file, **kwargs)
            if file == path and replacement.exists():
                replacement.replace(path)
            return inspected

        with patch.object(Path, "stat", replace_after_stat), self.assertRaises(EngagementRefused):
            self._check()

    def test_cli_refuses_before_database_or_network(self):
        self._assert_cli_refuses({}, "^engagement refused: non-lab run requires")

    def test_record_cannot_change_the_selected_lab_target(self):
        self.path.write_text(yaml.safe_dump(record(enrolled_on="2000-01-01", reviewed_on="2000-01-02",
                                                  expires_on="9999-12-31")))
        self._assert_cli_refuses({engagement.ENV_VAR: str(self.path)}, "^scope violation:")

    def test_missing_control_host_stops_before_database(self):
        self._assert_cli_refuses({"HARNESS_SCOPE_ALLOWLIST": LAB[0]}, "^scope violation:", program="lab")

    def test_invalid_rate_does_not_print_its_value(self):
        self._assert_cli_refuses({"HARNESS_RATE_LIMIT_RPS": "private-marker"}, "^configuration refused:")

    def _assert_cli_refuses(self, extra_env, expected, *, program="example-program"):
        env = {"HARNESS_SCOPE_ALLOWLIST": "api.example.invalid:443", "HARNESS_DATABASE_URL": "synthetic",
               "HARNESS_RATE_LIMIT_RPS": "1", "HARNESS_KILL_SWITCH": str(self.path.parent / "stop"),
               **extra_env}
        with (patch.dict(os.environ, env, clear=True),
              patch("sys.argv", ["harness", "--program", program]),
              patch("harness.loop.SharedDispatch.connect") as connect,
              patch("socket.socket", side_effect=AssertionError("socket opened")),
              redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()),
              self.assertRaises(SystemExit) as raised):
            harness.main()
        connect.assert_not_called()
        self.assertRegex(str(raised.exception.code), expected)
        self.assertNotIn("private-marker", str(raised.exception.code))
