"""Synthetic regression controls for the real visual calibration probe."""

from pathlib import Path
from types import SimpleNamespace
import unittest

import numpy as np

import focus_calibration as pixels
import w17_safe_visual as visual


def packet_bounds(**regions):
    return {f"{name}_{side}": value for name, rect in regions.items()
            for side, value in zip(("left", "top", "right", "bottom"), rect)}


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.before = np.zeros((pixels.H, pixels.W, 3), dtype="uint8")
        self.src = (40, 45, 100, 75)
        self.dest = (160, 55, 220, 85)
        self.before[45:75, 40:100, :] = 60
        self.after = self.before.copy()
        self.after[45:75, 40:100, :] = 0
        self.after[55:85, 160:220, :] = 70
        self.regions = (self.src, self.src, self.dest, self.dest)

    def test_detects_two_local_regions_but_rejects_global_change(self):
        measured = dict(pixels.compare_pixels(self.before, self.after, self.regions))
        self.assertEqual(measured["focus_delta"], 60)
        self.assertEqual(measured["outside_delta"], 0)
        self.assertEqual(measured["focus_signal"], 1)
        noisy = np.full_like(self.after, 63)
        noisy[45:75, 40:100] = 0
        noisy[55:85, 160:220] = 70
        measured = dict(pixels.compare_pixels(self.before, noisy, self.regions))
        self.assertEqual(measured["pixel_comparable"], 1)
        self.assertEqual(measured["focus_signal"], 0)

    def test_moved_or_overlapping_nodes_have_no_focus_only_pixel_measure(self):
        local = dict(pixels.compare_pixels(self.before, self.after, (*self.regions[:3], (170, 80, 230, 110))))
        self.assertGreater(local["target_motion"], 0)
        self.assertNotIn("focus_signal", local)
        overlap = dict(pixels.compare_pixels(self.before, self.after, (self.src,) * 4))
        self.assertNotIn("pixel_comparable", overlap)

    def test_capture_gap_does_not_count_as_dense(self):
        times = [0, 100, 200, 250, 325, 400, 485, 550, 650, 750, 1000]
        event = dict(end=2, after_ns=1800 * pixels.NS_MS,
                     **packet_bounds(source_before=self.src, source_after=self.src,
                                     target_before=self.dest, target_after=self.dest))
        samples = [self.before] * 3 + [self.after] * (len(times) - 3)
        frames = SimpleNamespace(stdout=b"".join(frame.tobytes() for frame in samples))
        steps = [("down", (225 * pixels.NS_MS, 290 * pixels.NS_MS), event)]
        result = {}
        pixels.analyze_focus(Path("synthetic.mp4"), lambda *_, **__: frames,
                             [item * pixels.NS_MS for item in times], "Physical size: 480x270", steps, result)
        self.assertEqual(result["down_transition_gap_ms"], 250)
        self.assertEqual(result["down_transition_dense"], 0)
        self.assertEqual(result["down_focus_signal"], 1)

    def test_private_coordinates_never_pass_public_schema(self):
        payload = b"INSTRUMENTATION_STATUS: source_before_left=-5\nINSTRUMENTATION_STATUS_CODE: 20\n"
        self.assertEqual(visual.packets(payload, calibration=True), {20: {"source_before_left": -5}})
        self.assertEqual(visual.packets(payload), {20: {}})
        public = dict.fromkeys(visual.CALIBRATION_LIMITS, 0)
        self.assertNotIn("source_before_left", visual.check_report(public))
        with self.assertRaises(ValueError):
            visual.check_report({**public, "source_before_left": 0})

    def test_post_focus_hazard_prevents_claim_and_next_direction(self):
        packet = dict(source=5, method=2, attempts=1, from_ns=10, after_ns=50, end=2, end_reason=19)
        self.assertEqual(visual.sampled_result(packet, (20, 30)), 3)


if __name__ == "__main__":
    unittest.main()
