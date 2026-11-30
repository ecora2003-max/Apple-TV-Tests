#!/usr/bin/env python3
"""Measure a cold relaunch and directional inputs. Only bounded aggregate observations may leave the runner."""
import argparse
import bisect
import json
import os
from pathlib import Path
import re
import shlex
import signal
import sys
import tempfile
import time
from types import SimpleNamespace

PACKAGE = "com.apple.android.music"
HASH = "1d847db46ee8268d7a9efb1990ff27b70c0ae09279f8e6697b34ab80655b9644"
KEYS = ("down", "up", "right", "left")
WIDTH, HEIGHT = 96, 54
NS_MS = 1_000_000
MAX_FRAMES = 12000
# Per-direction outcomes: 0 not reached, 1 no app window, 2 no stable safe focus context,
# 3 focus moved, 4 focus stayed, 5 lost safe postcondition, 6 focus acquired, 7 unknown focus identity.
LIMITS = {
    "fixture_verified": 1, "animations_1x": 1, "animations_restored": 1,
    "cold_process_absent": 1, "cold_leanback_started": 1, "app_window_seen": 1,
    "end_app_window_seen": 1, "mp4_finalized": 1, "decode_complete": 1,
    "winscope_aligned": 1, "decoded_frames": MAX_FRAMES, "first_to_last_frame_ms": 180000,
    "max_frame_gap_ms": 180000, "frame_width": 4096, "frame_height": 4096,
    "nonflat_frames": MAX_FRAMES, "near_black_frames": MAX_FRAMES,
    "changed_frame_pairs": MAX_FRAMES, "launch_bracket_covered": 1,
    "direction_inputs": len(KEYS), "sampled_input_windows": len(KEYS),
    "moving_input_windows": len(KEYS), "round_trips_observed": 2,
    "first_hierarchy_read": 1, "first_mixed_owners": 1, "first_app_nodes": 255,
    "first_focusable": 255, "first_focused": 255, "welcome_marker": 1, "privacy_marker": 1,
    "terms_marker": 1, "signin_marker": 1, "navigation_marker": 1,
    "cleanup_ok": 1, "completed": 1,
    **{key + "_outcome": 7 for key in KEYS},
}


def unique_map(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("invalid evidence")
    return result


def check_report(report):
    if type(report) is not dict or set(report) != set(LIMITS):
        raise ValueError("invalid evidence")
    clean = {}
    for key, limit in LIMITS.items():
        value = report[key]
        if type(value) is not int or not 0 <= value <= limit:
            raise ValueError("invalid evidence")
        clean[key] = value
    return clean


def public_report(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(4097)
    if len(raw) > 4096:
        raise ValueError("invalid evidence")
    return check_report(json.loads(raw, object_pairs_hook=unique_map))


def app_window(tv):
    # On API 34 the per-display dump carries global focus on some image revisions.
    # A single focused owner is required, even if the full dump repeats that line.
    for command in (("dumpsys", "window", "displays"), ("dumpsys", "window")):
        dump = tv.shell(*command, timeout=8)
        fields = set(re.findall(r"^\s*mCurrentFocus=([^\r\n]+)$", dump, flags=re.M))
        if fields:
            return len(fields) == 1 and bool(re.search(
                r"\bu\d+\s+" + re.escape(PACKAGE) + r"/[\w.$]+(?:\s|})", next(iter(fields))))
    return False


def focus_state(root):
    nodes = list(root.iter("node"))
    # Disallow mixed owners, ranges/edits/web content and checkable targets before any injection.
    if not nodes or any(n.get("package") != PACKAGE for n in nodes):
        return None
    if any(n.get("password") == "true" or n.get("checkable") == "true" or
           n.get("class", "").rsplit(".", 1)[-1] in
           {"WebView", "EditText", "SeekBar", "NumberPicker", "Spinner", "RatingBar", "AutoCompleteTextView"}
           for n in nodes):
        return None
    candidates = [n for n in nodes if n.get("enabled") == "true" and n.get("focusable") == "true"]
    focused = [n for n in nodes if n.get("focused") == "true"]
    if not candidates or len(focused) > 1 or (focused and focused[0] not in candidates):
        return None
    # Private in-memory identity only. Never export labels, IDs, coordinates, or their hashes.
    def identity(node):
        return tuple(node.get(k, "") for k in ("class", "resource-id", "text", "content-desc"))
    identities = tuple(identity(n) for n in candidates)
    current = identity(focused[0]) if focused else None
    distinct = current is not None and any(current[1:]) and identities.count(current) == 1
    return identities, current, distinct


def inventory(root, report):
    nodes = list(root.iter("node"))
    app = [n for n in nodes if n.get("package") == PACKAGE]
    ids = {n.get("resource-id") for n in app}
    markers = {
        "welcome_marker": ("welcome_container", "welcome_title", "onboarding_music_note_img"),
        "privacy_marker": ("privacy_layout",), "terms_marker": ("terms_textview",),
        "signin_marker": ("signin_password", "signin_id", "signin_buttons_container"),
        "navigation_marker": ("bottom_navigation_tabs_frame", "bottom_nav_view"),
    }
    report.update(first_hierarchy_read=1, first_mixed_owners=int(len(nodes) != len(app)),
                  first_app_nodes=min(255, len(app)),
                  first_focusable=min(255, sum(n.get("enabled") == n.get("focusable") == "true" for n in app)),
                  first_focused=min(255, sum(n.get("focused") == "true" for n in app)))
    for name, members in markers.items():
        report[name] = int(any(f"{PACKAGE}:id/{member}" in ids for member in members))


def observation(tv, first_report=None):
    # App animations can make UIAutomator time out; unavailable hierarchies never authorize input.
    try:
        if not app_window(tv):
            return None
        ui = tv.ui()
        if not ui or not app_window(tv):
            return None
        if first_report is not None:
            inventory(ui[0], first_report)
        return focus_state(ui[0])
    except Exception:
        return None


def device_ns(tv, visual):
    return visual.clock_ns(tv.shell("cat", "/proc/uptime"))


def drive(tv, visual, report):
    events = []
    previous = None
    for index, key in enumerate(KEYS):
        if not app_window(tv):
            report[key + "_outcome"] = 1
            break
        first = observation(tv, report if index == 0 else None)
        before = observation(tv) if first is not None else None
        if before is None or first != before or not app_window(tv):
            report[key + "_outcome"] = 2
            break
        bracket = visual.inject(tv, ["KEYCODE_DPAD_" + key.upper()], False, [])[0]
        events.append(bracket)
        report["direction_inputs"] += 1
        tv.shell("sleep", "0.7", timeout=5)
        after = observation(tv)
        if after is None:
            report[key + "_outcome"] = 5
            break
        old, new = before[1], after[1]
        if old is None and after[2]:
            outcome = 6
        elif before[2] and after[2] and before[0] == after[0]:
            outcome = 4 if old == new else 3
        else:
            outcome = 7
        report[key + "_outcome"] = outcome
        if index % 2 and previous and outcome == 3 and previous == (new, old, before[0]):
            report["round_trips_observed"] += 1
        previous = (old, new, before[0]) if outcome == 3 else None
    return events


def frame_counts(frames):
    # One sample per actual encoded frame, with no interpolation. "Changed" requires
    # >=1% of downsampled pixels to differ by >=12 levels from the preceding frame.
    # This is a screen-change observation only; animated artwork can change independently.
    flat_limit = (WIDTH * HEIGHT + 99) // 100
    previous = None
    changed = []
    nonflat = black = 0
    for frame in frames:
        nonflat += max(frame) - min(frame) >= 20
        black += sum(x > 16 for x in frame) < flat_limit
        if previous is None:
            changed.append(False)
        else:
            changed.append(sum(abs(a - b) >= 12 for a, b in zip(frame, previous)) >= flat_limit)
        previous = frame
    return nonflat, black, changed


def analyze(video, technical, visual, report, launch, events):
    if not 0 < video.stat().st_size <= 475_000_000:
        raise ValueError("invalid recording")
    probe = technical.command([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_frames", "-show_streams",
        "-show_entries", "frame=best_effort_timestamp_time:stream=width,height", "-of", "json",
        str(video)], timeout=100)
    info = json.loads(probe.stdout)
    count = len(info["frames"])
    if len(info["streams"]) != 1 or not 2 <= count <= MAX_FRAMES:
        raise ValueError("invalid recording")
    pts = [round(float(item["best_effort_timestamp_time"]) * 1_000_000_000) for item in info["frames"]]
    if any(a >= b for a, b in zip(pts, pts[1:])) or not 0 < pts[-1] - pts[0] <= 180_000_000_000:
        raise ValueError("invalid timing")
    width, height = (info["streams"][0][name] for name in ("width", "height"))
    if not all(type(x) is int and 0 < x <= 4096 for x in (width, height)):
        raise ValueError("invalid dimensions")
    size = WIDTH * HEIGHT
    pixels = technical.command([
        "ffmpeg", "-nostdin", "-v", "error", "-threads", "1", "-i", str(video), "-map", "0:v:0",
        "-vf", f"scale={WIDTH}:{HEIGHT}:flags=area", "-vsync", "0", "-threads", "1", "-frames:v",
        str(MAX_FRAMES + 1), "-pix_fmt", "gray", "-an", "-f", "rawvideo", "pipe:1"], timeout=100).stdout
    if len(pixels) != count * size:
        raise ValueError("decode count mismatch")
    data = memoryview(pixels)
    nonflat, black, changed = frame_counts(data[i:i + size] for i in range(0, len(data), size))
    report.update(decode_complete=1, decoded_frames=count, nonflat_frames=nonflat, near_black_frames=black,
                  changed_frame_pairs=sum(changed), frame_width=width, frame_height=height,
                  first_to_last_frame_ms=(pts[-1] - pts[0]) // NS_MS,
                  max_frame_gap_ms=max(b - a for a, b in zip(pts, pts[1:])) // NS_MS)
    try:
        times = visual.elapsed_timestamps(video.read_bytes(), count)
    except visual.VisualError:
        return
    if max(abs((p - pts[0]) - (t - times[0])) for p, t in zip(pts, times)) > 2 * NS_MS:
        return
    report["winscope_aligned"] = 1
    report["launch_bracket_covered"] = int(launch is not None and times[0] <= launch[0] <= launch[1] <= times[-1])
    # An interval is sampled only with an observed baseline and a frame within 1 s of input completion.
    for lo, hi in events:
        before = bisect.bisect_left(times, lo) - 1
        after = bisect.bisect_left(times, hi)
        end = bisect.bisect_right(times, hi + 1000 * NS_MS)
        if before < 0 or lo - times[before] > 500 * NS_MS or after >= end:
            continue
        report["sampled_input_windows"] += 1
        report["moving_input_windows"] += any(changed[before + 1:end])


def run(args, temp, report):
    sys.path.insert(0, os.environ["W17_HARNESS_TOOLS"])
    import android_tv_visual as visual
    import test_android_tv as technical

    if re.fullmatch(r"emulator-[0-9]{4,5}", args.serial) is None:
        raise ValueError("invalid target")
    if re.fullmatch(re.escape(PACKAGE) + r"/[A-Za-z_.$][A-Za-z0-9_.$]*", args.component) is None:
        raise ValueError("invalid component")
    tv = technical.Tv(SimpleNamespace(serial=args.serial, adb="adb", reuse_installed=True), temp, {})
    if tv.property("ro.kernel.qemu") != "1" and tv.property("ro.boot.qemu") != "1":
        raise ValueError("invalid target")
    tv.require_installed_fixture(PACKAGE, HASH)
    report["fixture_verified"] = 1
    def recorder_files():
        output = tv.shell("find /data/local/tmp -maxdepth 1 -name 'tv-visual-*'", timeout=5)
        return {path for path in output.splitlines()
                if re.fullmatch(r"/data/local/tmp/tv-visual-[a-f0-9]{32}\.(?:mp4|pid)", path)}

    initial_recorders = recorder_files()
    original = {key: tv.shell("settings", "get", "global", key) for key in visual.SCALES}
    events, launch = [], None
    try:
        with visual.animations(tv):
            report["animations_1x"] = 1
            tv.shell("am", "force-stop", PACKAGE)
            if tv.shell("pidof", PACKAGE, check=False):
                raise ValueError("process still present")
            report["cold_process_absent"] = 1
            with visual.screenrecord(tv, "cold-context", time_limit=140) as (video, active):
                start = device_ns(tv, visual)
                result = tv.adb("shell", "am", "start", "-W", "-a", "android.intent.action.MAIN", "-c",
                                "android.intent.category.LEANBACK_LAUNCHER", "-n", shlex.quote(args.component),
                                timeout=55, check=False)
                launch = start, device_ns(tv, visual) + 10 * NS_MS
                launched = (not result.returncode and b"Status: ok" in result.stdout and
                            PACKAGE.encode() in result.stdout and
                            bool(tv.shell("pidof", PACKAGE, check=False)))
                report["cold_leanback_started"] = int(launched)
                if launched:
                    for _ in range(10):
                        if app_window(tv):
                            report["app_window_seen"] = 1
                            break
                        time.sleep(0.5)
                    if report["app_window_seen"] and active():
                        events = drive(tv, visual, report)
                report["end_app_window_seen"] = int(app_window(tv))
                tv.shell("sleep", "1.250", timeout=5)
            report["mp4_finalized"] = 1
            analyze(video, technical, visual, report, launch, events)
    finally:
        report["animations_restored"] = int(all(tv.shell("settings", "get", "global", k) == v
                                                for k, v in original.items()))
        # The pinned UI inspector writes its transient XML on the disposable emulator.
        tv.adb("shell", "rm", "-f", technical.XML_PATH)
        for leftover in recorder_files() - initial_recorders:
            tv.adb("shell", "rm", "-f", leftover)
        if recorder_files() - initial_recorders or tv.shell(
                f"test ! -e {technical.XML_PATH} && echo removed") != "removed":
            raise ValueError("device cleanup failed")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--serial", required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--component", required=True)
    args = parser.parse_args()
    os.umask(0o077)
    report = dict.fromkeys(LIMITS, 0)
    try:
        with tempfile.TemporaryDirectory(prefix="w17-private-video-", dir=args.report.parent) as name:
            run(args, Path(name), report)
        report["cleanup_ok"] = 1
        report["completed"] = int(all(report[k] for k in
                                      ("cold_leanback_started", "mp4_finalized", "decode_complete",
                                       "animations_restored", "cleanup_ok")))
    except Exception:
        # All subprocess streams, raw file paths, hierarchy data and error strings stay private.
        pass
    output = json.dumps(check_report(report), separators=(",", ":")).encode("ascii")
    with args.report.open("xb") as stream:
        stream.write(output)
    return 0 if report["completed"] else 1


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        sys.exit(main())
    except Exception:
        sys.exit(1)
