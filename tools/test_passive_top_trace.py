"""Synthetic checks for the passive diagnostic fixture and output boundary."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fixtures import DIAGNOSTIC_FIXTURE, selected
from passive_top_trace import parse_event, summary
from w17_safe_visual import PASSIVE_LIMITS, check_report


class TraceTests(unittest.TestCase):
    def test_only_passive_mode_accepts_the_diagnostic_fixture(self):
        with patch.dict(os.environ, TV_FIXTURE="U21-DIAG", TV_MODE="passive-trace"):
            self.assertIs(selected(), DIAGNOSTIC_FIXTURE)
        for mode in ("runtime", "calibrate", "upgrade"):
            with patch.dict(os.environ, TV_FIXTURE="U21-DIAG", TV_MODE=mode), self.assertRaises(ValueError):
                selected()
        with self.assertRaises(ValueError):
            check_report({**dict.fromkeys(PASSIVE_LIMITS, 0), "direction_inputs": 1})

    def test_roles_and_flags_must_match_complete_allowlist(self):
        standard = "event=FOCUS control=TAB controlTab=NEW controlOrdinal=SECOND nativeFocused=true"
        self.assertEqual(parse_event(standard), ("FOCUS", ("TAB", "NEW", "SECOND"), {"nativeFocused": True}))
        for changed in (standard + " raw=private", standard.replace("NEW", "PRIVATE-SENTINEL"),
                        standard.replace("TAB controlTab", "MENU controlTab"), standard.replace("true", "1")):
            self.assertIsNone(parse_event(changed))

    def test_only_exact_cold_pid_time_and_tag_can_produce_role(self):
        marks = [("before-cold-start", 100_000, []), ("after-cold-start", 101_000, [123]),
                 ("after-inputs", 108_000, [123]), ("after-visual", 109_000, [123])]
        new = "control=TAB controlTab=NEW controlOrdinal=SECOND nativeFocused=true"
        radio = new.replace("NEW", "RADIO").replace("SECOND", "THIRD")
        records = [
            f"99.000 123 123 I TVTopNavTrace: event=FOCUS {radio}",
            f"103.000 800 800 I TVTopNavTrace: event=FOCUS {radio}",
            f"103.000 123 123 I OtherTag: event=FOCUS {radio}",
            f"103.000 123 123 I TVTopNavTrace: event=BIND {new} boundsAvailable=true",
            f"104.000 123 123 I TVTopNavTrace: event=FOCUS {new}",
            f"105.000 123 123 I TVTopNavTrace: event=DRAW {new} boundsAvailable=true attempted=true succeeded=true",
            f"109.000 123 123 I TVTopNavTrace: event=FOCUS {radio}",
        ]
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            log, time = folder / "log.txt", folder / "marks.jsonl"
            time.write_text("\n".join(json.dumps(row) for row in marks), encoding="ascii")
            log.write_text("\n".join(records), encoding="ascii")
            result = summary(log, time)
            self.assertTrue(result["pid_window_verified"])
            self.assertEqual(result["focused_callback"]["tab"], "NEW")
            self.assertEqual(result["focused_binding"]["tab"], "NEW")
            self.assertTrue(result["focused_draw"]["succeeded"])
            self.assertEqual(result["malformed"], 0)
            log.write_text("\n".join(records + ["106.000 123 123 I TVTopNavTrace: event=FOCUS private-sentinel"]),
                           encoding="ascii")
            result = summary(log, time)
            self.assertEqual(result["malformed"], 1)
            self.assertIsNone(result["focused_callback"])
            self.assertNotIn("private-sentinel", json.dumps(result))
            no_focus = "control=NONE controlTab=NONE controlOrdinal=NONE nativeFocused=false"
            for next_binding, expected in ((radio, "RADIO"), (no_focus, None)):
                update = f"106.000 123 123 I TVTopNavTrace: event=BIND {next_binding} boundsAvailable=false"
                log.write_text("\n".join(records + [update]), encoding="ascii")
                binding = summary(log, time)["focused_binding"]
                self.assertEqual(binding["tab"] if binding else None, expected)
            log.write_text("\n".join(records + ["106.100 123 123 I TVTopNavTrace: event=INPUT key=RIGHT"]),
                           encoding="ascii")
            result = summary(log, time)
            self.assertIsNone(result["focused_callback"])
            self.assertEqual(result["unexpected_input"], 1)
            marks[-1] = ("after-visual", 109_000, [125])
            time.write_text("\n".join(json.dumps(row) for row in marks), encoding="ascii")
            self.assertFalse(summary(log, time)["pid_window_verified"])


if __name__ == "__main__":
    unittest.main()
