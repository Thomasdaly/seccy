"""Portable tests of the offline VM's input and result boundaries."""

import io
import re
import runpy
import subprocess
from pathlib import Path
from unittest import TestCase

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "verify_reproduction_vm.py"


class ReproductionVMTests(TestCase):
    def setUp(self):
        self.module = runpy.run_path(str(SCRIPT))

    def test_archive_entries_have_correct_lengths_and_padding(self):
        buf = io.BytesIO()
        self.module["entry"](buf, 3, "init", 0o100755, b"hello")
        data = buf.getvalue()
        self.assertEqual(data[:6], b"070701")
        self.assertEqual(int(data[54:62], 16), 5)
        self.assertEqual(int(data[94:102], 16), 5)
        self.assertEqual(data[110:], b"init\0\0hello\0\0\0")

    def test_vm_refuses_partial_reordered_or_failed_proofs(self):
        check = self.module["check_boot"]
        lines = [b"SECCY:offline", b"SECCY:clean", b"SECCY:refused", b"SECCY:clean", b"SECCY:shutdown"]
        check(subprocess.CompletedProcess([], 0, b"\r\n".join(lines), b""))
        for code, records in [(0, lines[:-1]), (0, lines[:2] + lines[3:]), (1, lines),
                              (0, lines + [b"SECCY:fail"]), (0, lines[::-1])]:
            with self.subTest(code=code, records=records), self.assertRaises(RuntimeError):
                check(subprocess.CompletedProcess([], code, b"\n".join(records), b""))

    def test_guest_ram_fits_the_initramfs_and_its_unpacked_copy(self):
        # 1536M passed 4 of 8 boots; the 175 MB initramfs unpack failed when short.
        # 2560M passed 8 of 8 on the same host.
        match = re.search(r'"-m", "(\d+)M"', SCRIPT.read_text(encoding="ascii"))
        self.assertIsNotNone(match)
        self.assertGreaterEqual(int(match.group(1)), 2560)

    def test_nested_guest_has_only_a_synthetic_negative_control(self):
        make = self.module["guest_spec"]
        good, bad = make(False), make(True)
        self.assertEqual(good["process"]["env"], [])
        self.assertEqual(bad["process"]["env"], ["SYNTHETIC_CANARY=refuse"])
        self.assertNotEqual(good["process"]["user"]["uid"], 0)
        self.assertTrue(good["root"]["readonly"])
        self.assertFalse(any(good["process"]["capabilities"].values()))
        self.assertTrue(all(m["type"] in ("proc", "tmpfs") for m in good["mounts"]))
        bad["process"]["env"] = []
        self.assertEqual(good, bad)
