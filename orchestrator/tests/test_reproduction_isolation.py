"""Offline checks for the verifier. The actual gVisor trial runs on Linux."""

import os
import runpy
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "verify_reproduction_isolation.py"


class ReproductionIsolationTests(TestCase):
    def test_unverified_archive_is_refused_without_extracting_or_echoing_it(self):
        with TemporaryDirectory() as work:
            archive = Path(work) / "private-canary.tar.bz2"
            archive.write_bytes(b"private-canary")
            result = subprocess.run([sys.executable, "-I", "-S", SCRIPT, archive],
                                    capture_output=True, timeout=10, env={"SECRET": "private-canary"})
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"checksum", result.stderr)
            self.assertNotIn(b"private-canary", result.stderr + result.stdout)
            self.assertEqual(list(Path(work).iterdir()), [archive])

    def test_guest_has_no_host_mounts_keys_or_privileges(self):
        with patch.dict(os.environ, {"API_KEY": "private-canary"}):
            spec = runpy.run_path(str(SCRIPT))["guest_spec"]("/tmp/marker", 4567)
        self.assertNotIn("private-canary", str(spec))
        process = spec["process"]
        self.assertTrue(process["noNewPrivileges"])
        self.assertNotEqual(process["user"]["uid"], 0)
        self.assertFalse(any(process["capabilities"].values()))
        self.assertFalse(process["env"])
        self.assertTrue(spec["root"]["readonly"])
        self.assertEqual(spec["root"]["path"], "rootfs")
        self.assertIn({"type": "network"}, spec["linux"]["namespaces"])
        self.assertTrue(all(m["type"] in ("proc", "tmpfs") for m in spec["mounts"]))
        self.assertNotIn("hooks", spec)

    def test_exit_zero_without_complete_verified_output_never_passes(self):
        verify = runpy.run_path(str(SCRIPT))["check_result"]
        for code, output in [(0, b""), (0, b"ok\n"), (1, b"private-canary"), (0, b"private-canary")]:
            with self.subTest(code=code, output=output):
                result = subprocess.CompletedProcess([], code, output, b"private-canary")
                with self.assertRaises(RuntimeError) as failure:
                    verify(result)
                self.assertNotIn("private-canary", str(failure.exception))

    def test_negative_control_requires_the_expected_specific_refusal(self):
        verify = runpy.run_path(str(SCRIPT))["check_result"]
        verify(subprocess.CompletedProcess([], 1, b"", b"environment\n"), negative_control=True)
        for code, stdout, stderr in ((0, b"isolated synthetic trial passed\n", b""),
                                     (1, b"", b"unrelated failure\n"), (128, b"", b"environment\n")):
            with self.subTest(code=code), self.assertRaises(RuntimeError):
                verify(subprocess.CompletedProcess([], code, stdout, stderr), negative_control=True)

    def test_success_marker_does_not_hide_unexpected_diagnostics(self):
        verify = runpy.run_path(str(SCRIPT))["check_result"]
        with self.assertRaises(RuntimeError):
            verify(subprocess.CompletedProcess([], 0, b"isolated synthetic trial passed\n", b"canary"))
