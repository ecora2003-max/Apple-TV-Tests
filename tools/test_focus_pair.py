"""Synthetic regression tests for the read-only native observer protocol; no Android device."""
from pathlib import Path
import json
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET

import w17_safe_visual as probe
import passive_focus


def blank():
    return dict.fromkeys(probe.LIMITS, 0)


def state():
    root = ET.Element("hierarchy")
    ET.SubElement(root, "node", {"package": probe.PACKAGE, "class": "android.view.View",
                                 "enabled": "true", "focused": "true", "focusable": "true"})
    return probe.focus_state(root)


def packet(code, **fields):
    items = ["INSTRUMENTATION_STATUS: " + key + "=" + str(n) for key, n in fields.items()]
    items.append("INSTRUMENTATION_STATUS_CODE: " + str(code))
    return "\n".join(items) + "\n"


class Tests(unittest.TestCase):
    def test_read_only_survey(self):
        def response(fields):
            return ("".join(f"INSTRUMENTATION_RESULT: {k}={v}\n" for k,v in fields.items()) +
                    "INSTRUMENTATION_CODE: -1\n").encode()

        base = dict(survey=1, complete=1, source=19, method=0, attempts=1)
        passive = dict(**base, risk_phase=0, risk_mask=16, risk_relation=8, risk_complete=1,
                       risk_count=1, risk_enabled=1, risk_focusable=0, risk_clickable=0,
                       risk_setprogress_enabled=0)
        raw = response(passive)
        tv = Mock()
        tv.adb.return_value = subprocess.CompletedProcess([], 0, raw, b"")
        report = passive_focus.read_only_hazard(tv)
        tv.adb.assert_called_once_with("shell", "am", "instrument", "-w", "-r", "-e", "survey",
                                       "1", "tv.applemusic.checks.focus/.FocusProbe", timeout=22,
                                       check=False)
        self.assertEqual(report["risk_mask"], 16)
        self.assertEqual(report["observed"], 1)
        for valid in ({**base, "source": 5, "method": 1}, {**base, "source": 8, "complete": 0},
                      {**passive, "risk_mask": 1024, "risk_setprogress_enabled": 1},
                      {**passive, "complete": 0, "risk_complete": 0, "risk_relation": 16}):
            self.assertEqual(passive_focus.parse_survey(response(valid))["observed"], 1)
        rejected = dict.fromkeys(passive_focus.LIMITS, 0)
        for broken in (raw+raw, b"INSTRUMENTATION_STATUS_CODE: 10\n"+raw,
                       b"PRIVATE\n"+raw, raw[:51], b"x"*5000,
                       response({**passive, "risk_mask": 2048}), response({**passive, "risk_count": 0}),
                       response({**passive, "risk_relation": 17}), response({**passive, "complete": 0}),
                       response({**passive, "risk_clickable": 2}), response({**passive, "risk_phase": 1}),
                       response({**passive, "risk_setprogress_enabled": 1})):
            self.assertEqual(passive_focus.parse_survey(broken), rejected)
        tv.adb.side_effect = RuntimeError("synthetic private failure")
        self.assertEqual(passive_focus.read_only_hazard(tv), rejected)

    def test_xml_lifetime_and_retries(self):
        for samples, calls in (([(state(), 16)], 1), ([(None, 2), (state(), 16)], 1),
                               ([(None, 2), (None, 2)], 0), ([(None, 4)], 0), ([(None, 14)], 0)):
            with self.subTest(samples=samples), patch.object(probe, "app_window", return_value=True), \
                 patch.object(probe, "observation", side_effect=samples) as xml, \
                 patch.object(probe, "observe_pair", return_value=[]) as native:
                report = blank()
                probe.drive(Mock(), Mock(), report, lambda: True)
                self.assertEqual(xml.call_count, len(samples))
                self.assertEqual(native.call_count, calls)
                self.assertEqual(report["initial_xml_attempts"], len(samples))

    def test_no_recorder(self):
        with patch.object(probe, "observation") as xml:
            self.assertEqual(probe.drive(Mock(), Mock(), blank(), lambda: False), [])
            xml.assert_not_called()

    def test_output_schema(self):
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "safe.json"
            path.write_text(json.dumps(blank()))
            self.assertEqual(probe.public_report(path), blank())
            for fields in ({"extra": "SYNTHETIC-SENTINEL"}, {"completed": True}, {"completed": 2}):
                path.write_text(json.dumps({**blank(), **fields}))
                with self.assertRaises(ValueError):
                    probe.public_report(path)

    def test_packets(self):
        text = packet(10, source=5, method=2, attempts=1, from_ns=100)
        self.assertIn(10, probe.packets(text.encode()))
        for broken in (text + text, packet(20, source=100)):
            with self.assertRaises(ValueError):
                probe.packets(broken.encode())

    def test_handshake_with_real_child_process(self):
        for mode, keys, returned in (("moved", ["DOWN", "UP"], 1), ("stayed", ["DOWN"], 0),
                                     ("unaligned", ["DOWN"], 0), ("risk", [], 0), ("expired", [], 0)):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as raw:
                root = Path(raw)
                exe = root / "synthetic-observer"
                initial = dict(source=5, method=2, attempts=1, from_ns=100_000_000)
                following = dict(initial, from_ns=300_000_000)
                output = [packet(10, **initial),
                          packet(20, **initial, end=1 if mode == "stayed" else 2,
                                 after_ns=101_000_000 if mode == "unaligned" else 200_000_000, returned=0)]
                if mode != "stayed":
                    output += [packet(11, **following), packet(21, **following, end=2,
                                                               after_ns=400_000_000, returned=1)]
                if mode == "risk":
                    output = [packet(20, source=19, method=0, attempts=1, risk_phase=1,
                                     risk_mask=16, risk_relation=8, risk_complete=1,
                                     risk_count=1, risk_enabled=1, risk_focusable=0,
                                     risk_clickable=0, risk_setprogress_enabled=0)]
                exe.write_text("#!/usr/bin/env python3\nimport time\n" + "".join(
                    "print(" + repr(data) + ", end='', flush=True)\ntime.sleep(0.16)\n" for data in output))
                exe.chmod(0o700)
                tv, visual, report = Mock(), Mock(), blank()
                tv.args.adb, tv.args.serial, tv.out = str(exe), "emulator-5554", root
                visual.inject.side_effect = [[[125_000_000, 130_000_000]], [[325_000_000, 330_000_000]]]
                now = [900_000_000, 1_100_000_000] if mode == "expired" else [120_000_000, 320_000_000]
                with patch.object(probe, "app_window", return_value=True), patch.object(probe, "device_ns", side_effect=now):
                    result = probe.observe_pair(tv, visual, ("android.view.View", "", "", ""), lambda: True, report)
                self.assertEqual([c.args[1][0] for c in visual.inject.call_args_list],
                                 ["KEYCODE_DPAD_" + key for key in keys])
                self.assertEqual(len(result), len(keys))
                self.assertEqual(report["round_trips_observed"], returned)
                if mode == "risk":
                    self.assertEqual((report["risk_mask"], report["risk_relation"], report["risk_complete"],
                                      report["risk_count"], report["risk_setprogress_enabled"]), (16, 8, 1, 1, 0))


if __name__ == "__main__":
    unittest.main()
