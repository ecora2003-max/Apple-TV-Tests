"""Synthetic regression controls for the real visual calibration probe."""

from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

import focus_calibration as pixels
from scale_estimator import estimate
import w17_safe_visual as visual


def packet_bounds(**regions):
    return {f"{name}_{side}": value for name, rect in regions.items()
            for side, value in zip(("left", "top", "right", "bottom"), rect)}


def encode_png(frame):
    return subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{pixels.W}x{pixels.H}", "-i", "pipe:0", "-frames:v", "1", "-threads", "1",
        "-f", "image2pipe", "-vcodec", "png", "pipe:1"
    ], input=frame.tobytes(), check=True, capture_output=True).stdout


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

    def test_calibrated_post_focus_requires_typed_diagnostics(self):
        packet = dict(source=5, method=2, attempts=1, from_ns=10, after_ns=50, end=2, end_reason=0,
                      source_region=0, target_region=1, hidden_samples=0)
        self.assertEqual(visual.sampled_result(packet, (20, 30), True), 2)
        for key in ("end_reason", "source_region", "target_region", "hidden_samples"):
            self.assertEqual(visual.sampled_result({k: v for k, v in packet.items() if k != key},
                                                   (20, 30), True), 3)

    def test_right_only_handshake_sends_exactly_one_right(self):
        def status(code, **fields):
            return "".join(f"INSTRUMENTATION_STATUS: {key}={value}\n" for key, value in fields.items()) + (
                f"INSTRUMENTATION_STATUS_CODE: {code}\n")

        source = dict(source=5, method=1, attempts=1, from_ns=100_000_000)
        ready = status(10, **source)
        done = status(20, **source, after_ns=180_000_000, end=2, end_reason=0,
                      source_region=1, target_region=1, hidden_samples=0)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runner = root / "observer"
            runner.write_text("#!/usr/bin/env python3\nimport time\n"
                              f"print({ready!r}, end='', flush=True)\ntime.sleep(.22)\n"
                              f"print({done!r}, end='', flush=True)\n")
            runner.chmod(0o700)
            device, capture = Mock(), Mock()
            device.args.adb, device.args.serial, device.out = str(runner), "emulator-5554", root
            capture.inject.return_value = [(130_000_000, 140_000_000)]
            report, observations = dict.fromkeys(visual.CALIBRATION_LIMITS, 0), []
            with patch.object(visual, "app_window", return_value=True), \
                    patch.object(visual, "device_ns", return_value=120_000_000):
                visual.observe_pair(device, capture, None, lambda: True, report, observations, visual.RIGHT_ONLY)
            capture.inject.assert_called_once_with(device, ["KEYCODE_DPAD_RIGHT"], False, [])
            self.assertEqual(report["right_native_end"], 2)
            self.assertEqual(report["direction_inputs"], 1)

    def test_endpoint_input_requires_wide_top_and_both_pre_screens(self):
        def status(code, **fields):
            return "".join(f"INSTRUMENTATION_STATUS: {key}={value}\n" for key, value in fields.items()) + (
                f"INSTRUMENTATION_STATUS_CODE: {code}\n")

        for region, shots, expected in ((11, 2, 1), (1, 2, 0), (11, 1, 0)):
            with self.subTest(region=region, screenshots=shots), tempfile.TemporaryDirectory() as directory:
                screen = b"synthetic-private-png-placeholder"
                source = dict(source=5, method=1, attempts=3, from_ns=100_000_000, source_region=region)
                pre, ready, after = (status(30, capture_ns=20_000_000, capture_deadline_ns=7_520_000_000),
                                     status(10, **source),
                                     status(40, capture_ns=150_000_000, capture_deadline_ns=7_650_000_000))
                done = status(20, **source, after_ns=149_000_000, end=2, end_reason=0,
                              target_region=region, hidden_samples=0, capture_closed_ns=400_000_000)
                root = Path(directory)
                runner = root / "observer"
                runner.write_text("#!/usr/bin/env python3\nimport time\n" + "".join(
                    f"print({part!r}, end='', flush=True)\ntime.sleep(.16)\n"
                    for part in (pre, ready, after, done)))
                runner.chmod(0o700)
                device, capture = Mock(), Mock()
                device.args.adb, device.args.serial, device.out = str(runner), "emulator-5554", root
                capture.inject.return_value = [(130_000_000, 140_000_000)]
                report, endpoints, observations = dict.fromkeys(visual.CALIBRATION_LIMITS, 0), {}, []
                pre_screens = [(30_000_000, 40_000_000, screen)] * shots
                post_screens = [(170_000_000, 190_000_000, screen)] * 2
                with patch.object(visual, "app_window", return_value=True), \
                        patch.object(visual, "device_ns", return_value=120_000_000), \
                        patch.object(visual, "capture_screens",
                                     side_effect=[(pre_screens, 1 if shots == 2 else 2), (post_screens, 1)]):
                    visual.observe_pair(device, capture, None, lambda: True, report, observations,
                                        visual.RIGHT_ONLY, endpoints)
                self.assertEqual(report["direction_inputs"], expected)
                self.assertEqual("packet" in endpoints, bool(expected))
                self.assertNotIn("private-png", str(visual.check_report(report)))

    def test_slow_second_screenshot_survives_capture_window(self):
        mock_device = Mock()
        screenshot = encode_png(self.before)
        mock_device.adb.return_value = SimpleNamespace(returncode=0, stdout=screenshot)
        with patch.object(visual, "device_ns", side_effect=[stamp * pixels.NS_MS for stamp in (150, 1700, 1900, 3600)]):
            samples, status = visual.capture_screens(mock_device, Mock(), 100 * pixels.NS_MS, 7600 * pixels.NS_MS)
        self.assertEqual((len(samples), status), (2, 1))
        wrapped = RuntimeError("synthetic wrapper")
        wrapped.__cause__ = subprocess.TimeoutExpired("mock", 3.5)
        mock_device.adb.side_effect = [SimpleNamespace(returncode=0, stdout=screenshot), wrapped]
        with patch.object(visual, "device_ns", side_effect=[stamp * pixels.NS_MS for stamp in (150, 1700, 1900)]):
            samples, status = visual.capture_screens(mock_device, Mock(), 100 * pixels.NS_MS, 7600 * pixels.NS_MS)
        self.assertEqual((len(samples), status), (1, 3))

    def test_invalid_png_cannot_satisfy_capture_gate(self):
        screenshot = encode_png(self.before)
        mock_device = Mock()
        for damaged in (screenshot[:8], screenshot[:-12], screenshot[:-1] + bytes([screenshot[-1] ^ 1])):
            with self.subTest(size=len(damaged)), patch.object(visual, "device_ns", side_effect=[120, 150]):
                mock_device.adb.return_value = SimpleNamespace(returncode=0, stdout=damaged)
                captures, status = visual.capture_screens(mock_device, Mock(), 100, 100 + 7500 * pixels.NS_MS)
                self.assertEqual((len(captures), status), (0, 5))

    def test_real_png_endpoints_measure_only_localized_changes(self):
        def command(args, **kwargs):
            return subprocess.run(args, check=True, capture_output=True, **kwargs)

        packet = dict(end=2, **packet_bounds(
            source_before=self.src, source_after=self.src, target_before=self.dest, target_after=self.dest))
        capture = {"pre": [(0, 1, encode_png(self.before))] * 2,
                   "post": [(2, 3, encode_png(self.after))] * 2, "packet": packet}
        with tempfile.TemporaryDirectory() as directory:
            report = {}
            pixels.screenshot_metrics(command, Path(directory), f"Physical size: {pixels.W}x{pixels.H}",
                                      capture, report)
        self.assertEqual(report["right_capture_valid"], 1)
        self.assertEqual(report["right_screen_comparable"], 1)
        self.assertEqual(report["right_screen_outside_delta"], 0)
        self.assertEqual(report["right_screen_focus_signal"], 1)

    def test_rendered_scale_measures_pixels_and_rejects_anisotropy(self):
        rng = np.random.default_rng(1705)
        height, width = 272, 416
        x0, y0 = (width - 1) / 2, (height - 1) / 2
        base = rng.normal(size=(height, width))
        for axis in (0, 1):
            for _ in range(2):
                base = sum(np.roll(base, k, axis) * weight for k, weight in zip(range(-2, 3), (1, 4, 6, 4, 1))) / 16
        base = (base - base.min()) / (base.max() - base.min()) * 165 + 40
        y, x = np.indices(base.shape)

        def rgb(data):
            return np.repeat(data[:, :, None], 3, axis=2).astype("uint8")

        def render(scale_x, scale_y):
            sx = np.clip((x - x0 - 2) / scale_x + x0, 0, width - 2.001)
            sy = np.clip((y - y0 + 2) / scale_y + y0, 0, height - 2.001)
            ix, iy = sx.astype(int), sy.astype(int)
            fx, fy = sx - ix, sy - iy
            values = ((1 - fy) * ((1 - fx) * base[iy, ix] + fx * base[iy, ix + 1]) +
                      fy * ((1 - fx) * base[iy + 1, ix] + fx * base[iy + 1, ix + 1]))
            return rgb(.72 * values + 32)

        bounds = (110, 66, 306, 206)
        for scale in (1.0, 1.07, 1 / 1.07):
            with self.subTest(scale=scale):
                actual, overlap = estimate(rgb(base), render(scale, scale), bounds)
                self.assertLessEqual(abs(actual - round(1000 * scale)), 3)
                self.assertGreater(overlap, 850)
        self.assertIsNone(estimate(rgb(base), render(1.07, 1), bounds))
        self.assertIsNone(estimate(rgb(base), rgb(np.zeros_like(base)), bounds))


if __name__ == "__main__":
    unittest.main()
