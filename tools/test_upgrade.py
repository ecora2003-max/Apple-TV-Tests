"""Targeted offline tests for the API 34 package state and rejected replacement."""
from contextlib import nullcontext
from dataclasses import replace
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import upgrade


DUMP = """Packages:
  Package [com.apple.android.music] (cafe):
    versionCode=1621 minSdk=30 targetSdk=36
    lastUpdateTime=2026-11-30 03:01:02
    User 0: ceDataInode=4021 installed=true hidden=false
      firstInstallTime=2026-11-30 03:01:00
    User 10: ceDataInode=4011 installed=true hidden=false
      firstInstallTime=2026-11-29 03:00:00

Shared users:
  firstInstallTime=2000-01-01 00:00:00
"""
LISTED = "package:com.apple.android.music uid:10172"


class UpgradeTests(unittest.TestCase):
    def test_only_target_users_package_state_is_compared(self):
        old = upgrade.package_state(DUMP, LISTED, "0", "+0000")
        self.assertEqual((old.code, old.inode, old.first.day), (1621, 4021, 30))
        other = upgrade.package_state(DUMP, LISTED.replace("10172", "1010172"), "10", "+0000")
        self.assertEqual((other.inode, other.first.day), (4011, 29))
        new = replace(old, code=1622, last=old.last.replace(second=8))
        self.assertTrue(all(upgrade.change_checks(old, new).values()))
        changed = upgrade.change_checks(old, replace(new, first=other.first, uid="111", inode=777))
        self.assertFalse(changed["same_first_install_time"] or changed["same_uid"] or changed["ce_data_inode_same"])
        self.assertIsNone(upgrade.change_checks(old, replace(new, inode=None))["ce_data_inode_same"])

    def test_missing_user_and_ambiguous_package_data_fail_closed(self):
        for data, listing, user in [(DUMP, LISTED, "33"), (DUMP + DUMP, LISTED, "0"),
                                    (DUMP.replace("installed=true", "installed=false"), LISTED, "0"),
                                    (DUMP, LISTED + "\n" + LISTED, "0"),
                                    (DUMP.replace("firstInstallTime", "time"), LISTED, "0")]:
            with self.subTest(user=user), self.assertRaises(ValueError):
                upgrade.package_state(data, listing, user, "+0000")

    def test_u22_profile_checks_exact_version_progression(self):
        state = upgrade.package_state(DUMP, LISTED, "0", "+0000")
        baseline = replace(state, code=1623)
        updated = replace(baseline, code=1624, last=baseline.last.replace(second=8))
        pair = upgrade.U22_UPGRADE_FIXTURES
        expected = upgrade.change_checks(baseline, updated, pair["baseline"], pair["upgrade"])
        self.assertTrue(all(expected.values()))
        self.assertTrue(expected["version_step_1623_to_1624"])
        unexpected = upgrade.change_checks(state, updated, pair["baseline"], pair["upgrade"])
        self.assertFalse(unexpected["version_step_1623_to_1624"])

    def test_u24_profile_verifies_only_1625_to_1626(self):
        profile = {"TV_FIXTURE": "U24", "TV_MODE": "upgrade", "TV_CALIBRATION_PLAN": "standard"}
        with patch("fixtures.U24_SIGNED_IDENTITY", (1, "a" * 64, "b" * 40)), patch.dict(os.environ, profile, clear=True):
            pair = upgrade.u24_upgrade_pair()
        state = upgrade.package_state(DUMP, LISTED, "0", "+0000")
        before = replace(state, code=1625)
        after = replace(before, code=1626, last=before.last.replace(second=8))
        def version_matches(start, end):
            return upgrade.change_checks(start, end, pair["baseline"], pair["upgrade"])["version_step_1625_to_1626"]

        self.assertTrue(version_matches(before, after))
        self.assertFalse(version_matches(replace(before, code=1624), after))
        self.assertFalse(version_matches(before, replace(after, code=1625)))

    def test_crash_scope_excludes_prior_events_other_apps_and_normal_kill(self):
        lines = [
            "1000.100 46 47 I am_crash: [0,721,com.apple.android.music,1,Error]",
            "1000.500 46 47 I am_anr: [0,722,com.apple.android.music2,1]",
            "1000.501 46 47 I am_kill: [0,721,com.apple.android.music,1,update]",
            "1000.502 721 721 E AndroidRuntime: Process: com.apple.android.music, PID: 722",
        ]
        self.assertEqual(upgrade.crash_window("\n".join(lines), 1000500), {"app_crash": False, "app_anr": False})
        lines += ["1000.503 721 721 E AndroidRuntime: Process: com.apple.android.music, PID: 721",
                  "1000.505 46 47 I am_anr: [0,723,com.apple.android.music:child,1]"]
        self.assertEqual(upgrade.crash_window("\n".join(lines), 1000500), {"app_crash": True, "app_anr": True})
        with self.assertRaises(ValueError):
            upgrade.crash_window("\n".join(lines), 1000600)

    def test_replace_calls_adb_once_and_accepts_only_final_success(self):
        with tempfile.TemporaryDirectory() as temp:
            tv = MagicMock(out=Path(temp))
            apk = Path(temp) / "upgrade.apk"
            for code, stdout, expected in [(0, b"Performing Push Install\nSuccess\n", True),
                                            (1, b"Success\n", False), (0, b"Failure [reason]\n", False)]:
                tv.adb.reset_mock()
                tv.adb.return_value = SimpleNamespace(returncode=code, stdout=stdout, stderr=b"")
                self.assertIs(upgrade.replacement(tv, apk), expected)
                tv.adb.assert_called_once_with("install", "--no-streaming", "-r", str(apk), timeout=150, check=False)

    def test_rejection_rechecks_original_stops_before_upgrade_launch_and_closes_avd(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            tv = MagicMock()
            tv.owned.pid = 7
            tv.require_installed_fixture.return_value = "0"
            harness = MagicMock()
            harness.exclusive.return_value = nullcontext()
            def create(args, out, report):
                report["device"] = {"api": "34"}
                return tv
            harness.Tv.side_effect = create
            state = upgrade.package_state(DUMP, LISTED, "0", "+0000")
            report = {"ok": False, "baseline_launch": {}, "upgrade_launch": {}}
            with (patch.object(upgrade, "input_component", return_value="example"),
                  patch.object(upgrade, "has_kvm_vm", return_value=True),
                  patch.object(upgrade, "snapshot", return_value=state) as snap,
                  patch.object(upgrade, "launch", return_value=True) as launch,
                  patch.object(upgrade.time, "sleep"),
                  patch.object(upgrade, "replacement", return_value=False) as replace_apk):
                upgrade.device_run(harness, folder, folder, report)
            self.assertFalse(report["ok"] or report["replacement_accepted"])
            self.assertTrue(report["rejected_update_left_baseline"])
            self.assertEqual(snap.call_count, 2)
            self.assertEqual(launch.call_count, 1)
            replace_apk.assert_called_once()
            tv.require_installed_fixture.assert_called_with(upgrade.PACKAGE, upgrade.BASELINE.sha256, previous_user="0")
            tv.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
