"""Local-only checks of the fixed observer protocol, ownership and input-free cold launch."""
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import focus_origin as origin
from fixtures import selected, transfer_fixture


COMPONENT = origin.PACKAGE + "/.MainActivity"
WINDOW = "mCurrentFocus=Window{cafe u0 " + COMPONENT + "}"
ENV = {"TV_MODE": "focus-origin", "TV_FIXTURE": "U24", "TV_CALIBRATION_PLAN": "standard"}
WIRE = (b"INSTRUMENTATION_RESULT: settled_origin=6\n"
        b"INSTRUMENTATION_RESULT: initial_origin=2\nINSTRUMENTATION_CODE: -1\n")


def response(stdout=b"", code=0, stderr=b""):
    return SimpleNamespace(stdout=stdout, stderr=stderr, returncode=code)


class Device:
    def __init__(self, pids=None, windows=None):
        self.pids = iter(pids or ["42"] * 5)
        self.windows = iter(windows or [WINDOW] * 3)
        self.commands = []
        self.gone = response(code=1)
        self.reader = response(WIRE)

    def shell(self, *args, **options):
        self.commands.append(args)
        if args == ("pidof", origin.PACKAGE):
            return next(self.pids)
        if args == ("dumpsys window displays" + origin.FOCUS_LINE,):
            return next(self.windows)
        if args == ("am", "force-stop", origin.PACKAGE):
            return ""
        raise AssertionError(args)

    def adb(self, *args, **options):
        self.commands.append(args)
        if args == ("shell", "am", "start", "-W", "-a", "android.intent.action.MAIN", "-c",
                    "android.intent.category.LEANBACK_LAUNCHER", "-n", COMPONENT):
            return response(("Activity: " + COMPONENT + "\nStatus: ok\n").encode())
        if args == ("shell", "pidof", origin.PACKAGE):
            return self.gone
        if args == ("shell", "am", "instrument", "-w", "-r", "-e", "focus_origin", "1", origin.OBSERVER):
            return self.reader
        raise AssertionError(args)


def check(device):
    return origin.observe(device, lambda seconds, callback: callback(), COMPONENT)


class OriginTests(unittest.TestCase):
    def test_verified_fixture_only(self):
        with patch.dict(os.environ, ENV, clear=True):
            fixture = selected()
            self.assertEqual((fixture.label, fixture.size, fixture.sha256, fixture.source, fixture.version_code), (
                "U24", 94_515_489, "835b61d8003e0a0abf06db85d818fc9e9afb5809c5dea0194b77d6a71bb8c0a2",
                "0e41d80849bcb874923a031797e072c0bd299ba8", "1626"))
            self.assertEqual(transfer_fixture(), fixture)
            with patch("fixtures.U24_SIGNED_IDENTITY", None), self.assertRaises(ValueError):
                transfer_fixture()
        for override in ({"TV_FIXTURE": "U23"}, {"TV_FIXTURE": "U22"}, {"TV_FIXTURE": "W19", "TV_UPGRADE_ROLE": "baseline"},
                         {"TV_CALIBRATION_PLAN": "top-endpoints"}, {"TV_CALIBRATION_PLAN": ""},
                         {"TV_UPGRADE_ROLE": "upgrade"}, {"TV_UPGRADE_ROLE": "baseline"}):
            with self.subTest(override=override), patch.dict(os.environ, ENV | override, clear=True):
                with self.assertRaises(ValueError):
                    transfer_fixture()
                with self.assertRaises(ValueError):
                    selected()

    def test_wire_schema_is_bounded_and_unambiguous(self):
        self.assertEqual(origin.parse_roles(WIRE), ("nested-container", "child-of-nested-fragment"))
        for raw in (WIRE + b"personal", WIRE.replace(b"=2", b"=02"), WIRE.replace(b"=2", b"=9"),
                    WIRE.replace(b"=6", b"=text"), WIRE.replace(b"settled_origin", b"initial_origin"),
                    WIRE.replace(b"settled_origin", b"window_token"), WIRE.replace(b"CODE: -1", b"CODE: 0"),
                    WIRE + b"x" * 257, b"", WIRE.removesuffix(b"INSTRUMENTATION_CODE: -1\n")):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                origin.parse_roles(raw)

    def test_two_lifecycle_launches_one_read_only_instrumentation(self):
        device = Device()
        self.assertEqual(check(device), ("nested-container", "child-of-nested-fragment"))
        self.assertEqual(sum("instrument" in args for args in device.commands), 1)
        self.assertEqual(sum("start" in args for args in device.commands), 2)
        self.assertEqual(sum("force-stop" in args for args in device.commands), 1)

    def test_requires_stable_pid_and_focused_window_token(self):
        for device in (Device(["1", "", "1", "1", "1"]), Device(["1", "2", "2", "3", "3"]),
                       Device(["1", "2", "2", "2", "3"]), Device(["1", "2 3", "2", "2", "2"]),
                       Device(windows=[WINDOW, WINDOW, WINDOW.replace("cafe", "beef")]),
                       Device(windows=[WINDOW, WINDOW, WINDOW.replace("u0", "u1")]),
                       Device(windows=[WINDOW, WINDOW, WINDOW.replace(origin.PACKAGE, "foreign")]),
                       Device(windows=[WINDOW, WINDOW + "\n" + WINDOW.replace("cafe", "b"), WINDOW])):
            with self.subTest(device=device), self.assertRaises(ValueError):
                check(device)

    def test_no_retry_or_observation_after_failed_cold_stop(self):
        for output in (response(b"1"), response(code=0), response(code=1, stderr=b"transport error")):
            device = Device()
            device.gone = output
            with self.assertRaises(ValueError):
                check(device)
            self.assertFalse(any("instrument" in args for args in device.commands))

    def test_transport_error_and_canceled_reader_reject_all_results(self):
        for output in (response(WIRE, 1), response(WIRE, stderr=b"private"), response(WIRE[:-3])):
            device = Device()
            device.reader = output
            with self.assertRaises(ValueError):
                check(device)
            self.assertEqual(sum("instrument" in args for args in device.commands), 1)

    def test_separate_workflow_step_and_fixed_dispatch(self):
        repo = Path(__file__).resolve().parents[1]
        flow = (repo / ".github/workflows/drive-tv.yml").read_text()
        sections = flow.split("      - name: ")
        active = [s for s in sections if "run: " in s and "if: inputs.mode" in s
                  and "'focus-origin'" in s.split("run:", 1)[0]]
        self.assertEqual(len(active), 3)
        self.assertTrue(any("tools/focus_origin.py" in s for s in active))
        for section in active:
            self.assertNotIn("tools/runtime.py", section)
            self.assertNotIn("tools/upgrade.py", section)
        marker = (repo / ".github/workflows/dispatch-drive-probe.yml").read_text()
        self.assertIn('"observe-focus=U24") mode=focus-origin; fixture=U24 ;;', marker)
        self.assertNotIn('"observe-focus=U23"', marker)
        self.assertIn("(inputs.mode == 'focus-origin' && inputs.fixture == 'U24' && inputs.direction_plan == 'standard')", flow)
        self.assertNotIn("inputs.mode == 'focus-origin' && inputs.fixture == 'U23'", flow)


if __name__ == "__main__":
    unittest.main()
