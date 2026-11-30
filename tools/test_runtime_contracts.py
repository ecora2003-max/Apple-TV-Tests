"""Offline regression checks for fixed fixture identity and private crash classification."""
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import crash_summary
import fixture
from fixtures import (CALIBRATION_FIXTURES, FIXTURES, U22_UPGRADE_FIXTURES, U23_UPGRADE_FIXTURES, UPGRADE_FIXTURES, Fixture,
                      selected, transfer_fixture)


class FixtureIdentityTests(unittest.TestCase):
    def test_upgrade_pair_requires_the_fixed_w19_path(self):
        self.assertEqual(UPGRADE_FIXTURES["baseline"].version_code, "1621")
        self.assertEqual(UPGRADE_FIXTURES["upgrade"].version_code, "1622")
        with patch.dict(os.environ, {"TV_FIXTURE": "W19", "TV_MODE": "upgrade", "TV_UPGRADE_ROLE": "baseline"}):
            self.assertIs(transfer_fixture(), UPGRADE_FIXTURES["baseline"])
        for wave, role in (("W18", "baseline"), ("W19", "arbitrary")):
            with self.subTest(wave=wave, role=role), patch.dict(os.environ, {"TV_FIXTURE": wave, "TV_MODE": "upgrade", "TV_UPGRADE_ROLE": role}):
                with self.assertRaises(ValueError):
                    transfer_fixture()

    def test_u22_upgrade_selects_only_the_pinned_u21_u22_pair(self):
        with patch.dict(os.environ, {"TV_FIXTURE": "U22", "TV_MODE": "upgrade", "TV_UPGRADE_ROLE": "baseline"}):
            self.assertIs(transfer_fixture(), CALIBRATION_FIXTURES["U21"])
            self.assertIs(selected(), U22_UPGRADE_FIXTURES["upgrade"])
            self.assertEqual(selected().version_code, "1624")
        with patch.dict(os.environ, {"TV_FIXTURE": "U22", "TV_MODE": "runtime", "TV_UPGRADE_ROLE": "baseline"}):
            with self.assertRaises(ValueError):
                transfer_fixture()

    def test_u23_upgrade_selects_only_the_pinned_u22_u23_pair(self):
        with patch.dict(os.environ, {"TV_FIXTURE": "U23", "TV_MODE": "upgrade", "TV_UPGRADE_ROLE": "baseline"}):
            self.assertIs(transfer_fixture(), U22_UPGRADE_FIXTURES["upgrade"])
            self.assertIs(selected(), U23_UPGRADE_FIXTURES["upgrade"])
            self.assertEqual(selected().version_code, "1625")
        with patch.dict(os.environ, {"TV_FIXTURE": "U23", "TV_MODE": "upgrade", "TV_UPGRADE_ROLE": "upgrade"}):
            self.assertIs(transfer_fixture(), U23_UPGRADE_FIXTURES["upgrade"])
        for mode, role in (("runtime", "baseline"), ("calibrate", "upgrade"), ("upgrade", "arbitrary")):
            with self.subTest(mode=mode, role=role), patch.dict(os.environ, {"TV_FIXTURE": "U23", "TV_MODE": mode, "TV_UPGRADE_ROLE": role}):
                with self.assertRaises(ValueError):
                    transfer_fixture()

    def test_u24_uses_the_signed_u23_baseline_and_standard_upgrade_only(self):
        profile = {"TV_FIXTURE": "U24", "TV_MODE": "upgrade", "TV_CALIBRATION_PLAN": "standard"}
        identity = (1234, "a" * 64, "b" * 40)
        with patch("fixtures.U24_SIGNED_IDENTITY", identity), patch.dict(os.environ, profile, clear=True):
            candidate = selected()
            self.assertEqual((candidate.label, candidate.version_code, candidate.version_name), ("U24", "1626", "7.0.0"))
            self.assertEqual((candidate.size, candidate.sha256, candidate.source), identity)
            with patch.dict(os.environ, TV_UPGRADE_ROLE="baseline"):
                baseline = transfer_fixture()
                self.assertIs(baseline, U23_UPGRADE_FIXTURES["upgrade"])
                self.assertEqual((baseline.version_code, baseline.size, baseline.sha256), ("1625", 94_482_721,
                    "d7079eb9acbf2bc632c2d8198f37ad0b2937ed1aa500f6c9cbe0b37755c258bb"))
            with patch.dict(os.environ, TV_UPGRADE_ROLE="upgrade"):
                self.assertEqual(transfer_fixture(), candidate)
            with patch.dict(os.environ, TV_UPGRADE_ROLE="arbitrary"), self.assertRaises(ValueError):
                transfer_fixture()
            for mode in ("runtime", "calibrate", "search-route", "new-entry-route", "passive-trace", "upgrade"):
                for plan in ("standard", "right-only", "top-endpoints"):
                    if (mode, plan) == ("upgrade", "standard"):
                        continue
                    with self.subTest(mode=mode, plan=plan), patch.dict(os.environ,
                            TV_MODE=mode, TV_CALIBRATION_PLAN=plan, TV_UPGRADE_ROLE="baseline"):
                        with self.assertRaises(ValueError):
                            selected()
                        with self.assertRaises(ValueError):
                            transfer_fixture()
            del os.environ["TV_CALIBRATION_PLAN"]
            with self.assertRaises(ValueError):
                selected()

    def test_u24_without_a_reviewed_candidate_blocks_both_transfers(self):
        profile = {"TV_FIXTURE": "U24", "TV_MODE": "upgrade", "TV_CALIBRATION_PLAN": "standard"}
        with patch("fixtures.U24_SIGNED_IDENTITY", None), patch.dict(os.environ, profile, clear=True):
            with self.assertRaisesRegex(ValueError, "not been pinned"):
                selected()
            for role in ("baseline", "upgrade"):
                with patch.dict(os.environ, TV_UPGRADE_ROLE=role), self.assertRaisesRegex(ValueError, "not been pinned"):
                    transfer_fixture()

    def test_u24_identity_rejects_truncated_hashes_and_the_old_package(self):
        profile = {"TV_FIXTURE": "U24", "TV_MODE": "upgrade", "TV_CALIBRATION_PLAN": "standard"}
        for identity in ((0, "a" * 64, "b" * 40), (1, "a" * 63, "b" * 40),
                         (1, "a" * 64, "b" * 39), (1, U23_UPGRADE_FIXTURES["upgrade"].sha256, "b" * 40)):
            with self.subTest(identity=identity), patch("fixtures.U24_SIGNED_IDENTITY", identity), \
                    patch.dict(os.environ, profile, clear=True), self.assertRaisesRegex(ValueError, "invalid U24"):
                selected()

    def test_u23_calibration_only_uses_reviewed_top_endpoint_plan(self):
        with patch.dict(os.environ, {"TV_FIXTURE": "U23", "TV_MODE": "calibrate", "TV_CALIBRATION_PLAN": "top-endpoints"}):
            self.assertIs(selected(), U23_UPGRADE_FIXTURES["upgrade"])
        with patch.dict(os.environ, {"TV_FIXTURE": "U23", "TV_MODE": "calibrate", "TV_CALIBRATION_PLAN": "standard"}):
            with self.assertRaises(ValueError):
                selected()

    def test_selectors_are_fixed_and_w18_w19_differ_despite_same_size(self):
        with patch.dict(os.environ, {"TV_FIXTURE": "W19", "TV_MODE": "runtime"}):
            self.assertIs(selected(), FIXTURES["W19"])
        with patch.dict(os.environ, {"TV_FIXTURE": "arbitrary", "TV_MODE": "runtime"}):
            with self.assertRaises(ValueError):
                selected()
        self.assertEqual(FIXTURES["W18"].size, FIXTURES["W19"].size)
        self.assertNotEqual(FIXTURES["W18"].sha256, FIXTURES["W19"].sha256)

    def test_visual_upgrades_use_only_the_reviewed_calibration_path(self):
        for key in ("U19", "U21"):
            with self.subTest(key=key), patch.dict(os.environ, {"TV_FIXTURE": key, "TV_MODE": "calibrate"}):
                self.assertIs(transfer_fixture(), CALIBRATION_FIXTURES[key])
                self.assertEqual(len(selected().source), 40)
                self.assertNotEqual(selected().sha256, FIXTURES["W19"].sha256)
            with patch.dict(os.environ, {"TV_FIXTURE": key, "TV_MODE": "runtime"}):
                with self.assertRaises(ValueError):
                    transfer_fixture()

    def test_wrong_same_size_bytes_stop_before_android_tooling(self):
        original = b"red"
        pin = Fixture("synthetic", "synthetic", len(original), hashlib.sha256(original).hexdigest(), "0" * 40)
        with tempfile.TemporaryDirectory() as temporary, patch.object(fixture, "PIN", pin):
            path = Path(temporary) / "fixture"
            path.write_bytes(b"blu")
            with self.assertRaises(ValueError):
                fixture.verify(path, Path(temporary))


class CrashClassificationTests(unittest.TestCase):
    def test_matching_process_and_phase_with_no_raw_messages(self):
        records = (
            "100.001 420 420 E AndroidRuntime: Process: com.apple.android.music.other, PID: 420",
            "103.001 741 741 E AndroidRuntime: Process: com.apple.android.music, PID: 741",
            "103.002 741 741 E AndroidRuntime: java.lang.IllegalStateException: private-synthetic-message",
            "103.003 741 741 E AndroidRuntime:   at android.app.Activity.test(Activity.java:20)",
            "103.004 741 741 E AndroidRuntime: Caused by: java.net.UnknownHostException: secret-test-host",
            "103.005 741 741 E AndroidRuntime:   at java.net.InetAddress.resolve(InetAddress.java:20)",
            "103.006 20 20 I am_crash: [0,741,com.apple.android.music,0,java.lang.IllegalStateException,private,src,1]",
            "103.100 742 742 E AndroidRuntime: Process: com.apple.android.music, PID: 900",
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            log = root / "log"
            log.write_text("\n".join(records))
            marks = root / "time"
            stamps = [("before-install", 100000, []), ("after-cold-start", 102000, [741]),
                      ("after-visual", 104000, [743])]
            marks.write_text("\n".join(json.dumps(item) for item in stamps))
            report = crash_summary.summarize(log, marks, root)
        self.assertEqual(report["strict_crash_pids"], 1)
        self.assertEqual(report["phases"], ["after-cold-start"])
        self.assertTrue(report["matched_cold_pid"])
        self.assertFalse(report["matched_final_pid"])
        self.assertEqual(report["deepest_exceptions"], ["java.net.UnknownHostException"])
        self.assertEqual(report["deepest_frame_family"], ["network-library"])
        text = json.dumps(report)
        for sensitive in ("private", "secret-test-host", "InetAddress", "741", "743"):
            self.assertNotIn(sensitive, text)


if __name__ == "__main__":
    unittest.main()
