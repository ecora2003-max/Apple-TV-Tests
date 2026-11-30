#!/usr/bin/env python3
"""Measure a cold relaunch and directional inputs. Only bounded aggregate observations may leave the runner."""
import argparse
import bisect
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import secrets
import subprocess
import signal
import sys
import tempfile
import time
from types import SimpleNamespace

from fixtures import selected

PACKAGE = "com.apple.android.music"
HASH = selected().sha256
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
    "offer_layout_marker": 1, "offer_close_marker": 1, "first_password_control": 1,
    "first_web_control": 1, "first_edit_control": 1, "first_range_control": 1,
    "first_checkable_control": 1, "first_focus_kind": 8, "fragment_dump_ok": 1,
    "gdpr_fragment_seen": 1, "offer_fragment_seen": 1, "home_fragment_seen": 1,
    "search_fragment_seen": 1, "child_terms_fragment_seen": 1, "privacy_required_flag": 1,
    "cleanup_ok": 1, "completed": 1,
    **{key + "_guard": 19 for key in KEYS},
    **{key + "_native_source": 18 for key in KEYS},
    **{key + "_native_end": 5 for key in KEYS},
    **{key + "_native_method": 2 for key in KEYS}, **{key + "_native_tries": 6 for key in KEYS},
    **{key + "_native_post_reason": 18 for key in KEYS},
    "first_focus_has_resource": 1, "first_focus_has_label": 1, "first_focus_clickable": 1,
    "first_focus_class": 12, "first_candidate_list_changed": 1,
    "first_candidate_count_changed": 1, "first_candidate_roles_changed": 1,
    "first_current_changed": 1,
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


# Guard reasons: 0 not evaluated; 1 external window; 2 no hierarchy; 3 mixed/unknown owners;
# 4 password; 5 web content; 6 editable content; 7 active range; 8 active checkable;
# 9 no eligible candidates; 10 ambiguous or ineligible focus; 11 unstable identity;
# 12 recording stopped; 13 untrusted focus amid interactive form controls; 14 window changed;
# 15 conflicting focus between snapshots; 16 safe; 17 observation error.
def control_kind(node):
    cls = node.get("class", "").rsplit(".", 1)[-1]
    if node.get("password") == "true":
        return 1
    if cls == "WebView":
        return 2
    if cls in {"EditText", "AutoCompleteTextView", "MultiAutoCompleteTextView"}:
        return 3
    if cls in {"SeekBar", "NumberPicker", "Spinner", "RatingBar", "AbsSeekBar"}:
        return 4
    if node.get("checkable") == "true" or cls in {"Switch", "SwitchCompat", "CompoundButton",
                                                  "RadioButton", "CheckBox", "ToggleButton"}:
        return 5
    if cls in {"Button", "TextView", "ImageButton", "ImageView", "CustomTextButton", "CustomTextView"}:
        return 6
    return 7


def inspect_focus(root):
    nodes = list(root.iter("node"))
    if not nodes or any(n.get("package") != PACKAGE for n in nodes):
        return None, 3
    kinds = {n: control_kind(n) for n in nodes}
    for kind, reason in ((1, 4), (2, 5), (3, 6)):
        if kind in kinds.values():
            return None, reason
    candidates = [n for n in nodes if n.get("enabled") == "true" and n.get("focusable") == "true"]
    focused = [n for n in nodes if n.get("focused") == "true"]
    if not candidates:
        return None, 9
    if len(focused) > 1 or (focused and focused[0] not in candidates):
        return None, 10

    def identity(node):
        return tuple(node.get(k, "") for k in ("class", "resource-id", "text", "content-desc"))
    identities = tuple(identity(n) for n in candidates)
    current = identity(focused[0]) if focused else None
    distinct = current is not None and any(current[1:]) and identities.count(current) == 1
    if any(kind in (4, 5) for kind in kinds.values()):
        if not focused:
            return None, 13
        parents = {child: parent for parent in nodes for child in parent if child.tag == "node"}
        focus = focused[0]
        branch = list(focus.iter("node"))
        ancestor = focus
        while ancestor in parents:
            ancestor = parents[ancestor]
            branch.append(ancestor)
        for kind, reason in ((4, 7), (5, 8)):
            if any(kinds[node] == kind for node in branch):
                return None, reason
        # Permit a pure directional gesture only from a unique ordinary focus target outside
        # every range/checkable subtree. The next input gets its own full before/after guards.
        if kinds[focus] != 6 or not distinct or focus.get("clickable") != "true":
            return None, 13
    return (identities, current, distinct), 16


def focus_state(root):
    return inspect_focus(root)[0]


def fragment_inventory(tv, report):
    # Inspect only fixed diagnostic class tokens in the private Activity dump. A mention is
    # NOT proof that a fragment currently owns focus and never authorizes input.
    try:
        dump = tv.shell("dumpsys", "activity", "top", timeout=12)
    except Exception:
        return
    sections = re.split(r"(?m)^\s*ACTIVITY ", dump)[1:]
    current = [section for section in sections if section.startswith(PACKAGE + "/")]
    if not current:
        return
    text = "\n".join(current)
    report["fragment_dump_ok"] = 1
    markers = {
        "gdpr_fragment_seen": ("WhatsNewAndGDPRFragment",),
        "offer_fragment_seen": ("GoogleWelcomeUpsellFragment", "WelcomeUpsellFragment"),
        "home_fragment_seen": ("ListenNowFragment",),
        "search_fragment_seen": ("SearchLandingFragment",),
        "child_terms_fragment_seen": ("ChildAccountCreationICloudTermsFragment",
                                     "ChildAccountCreationITunesTermsFragment"),
    }
    for key, classes in markers.items():
        report[key] = int(any(re.search(r"(?<![\w$])" + name + r"\{", text) for name in classes))
    report["privacy_required_flag"] = int(bool(report["gdpr_fragment_seen"] and
                                              re.search(r"\bneeds_privacy_acceptance=true\b", text)))


def inventory(root, report):
    nodes = list(root.iter("node"))
    app = [n for n in nodes if n.get("package") == PACKAGE]
    ids = {n.get("resource-id") for n in app}
    markers = {
        "welcome_marker": ("welcome_container", "welcome_title", "onboarding_music_note_img"),
        "privacy_marker": ("privacy_layout",), "terms_marker": ("terms_textview",),
        "signin_marker": ("signin_password", "signin_id", "signin_buttons_container"),
        "navigation_marker": ("bottom_navigation_tabs_frame", "bottom_nav_view", "bottom_navigation_root_flat",
                              "bottom_navigation_root_stacked", "bottom_navigation"),
        "offer_layout_marker": ("offers_main", "offers_bg"),
    }
    report.update(first_hierarchy_read=1, first_mixed_owners=int(len(nodes) != len(app)),
                  first_app_nodes=min(255, len(app)),
                  first_focusable=min(255, sum(n.get("enabled") == n.get("focusable") == "true" for n in app)),
                  first_focused=min(255, sum(n.get("focused") == "true" for n in app)))
    kinds = [control_kind(n) for n in app]
    focused = [n for n in app if n.get("focused") == "true"]
    report.update(first_password_control=int(1 in kinds), first_web_control=int(2 in kinds),
                  first_edit_control=int(3 in kinds), first_range_control=int(4 in kinds),
                  first_checkable_control=int(5 in kinds),
                  first_focus_kind=control_kind(focused[0]) if len(focused) == 1 else 8 if focused else 0)
    if len(focused) == 1:
        focus = focused[0]
        classes = ("android.view.View", "android.view.ViewGroup", "android.widget.FrameLayout",
                   "android.widget.LinearLayout", "android.widget.ScrollView", "android.widget.HorizontalScrollView",
                   "android.widget.ListView", "android.widget.GridView", "androidx.recyclerview.widget.RecyclerView",
                   "androidx.compose.ui.platform.AndroidComposeView", "androidx.compose.ui.platform.ComposeView")
        name = focus.get("class")
        report.update(first_focus_class=classes.index(name) + 1 if name in classes else 12,
                      first_focus_has_resource=int(bool(focus.get("resource-id"))),
                      first_focus_has_label=int(bool(focus.get("text") or focus.get("content-desc"))),
                      first_focus_clickable=int(focus.get("clickable") == "true"))
    report["offer_close_marker"] = int(all(f"{PACKAGE}:id/{member}" in ids
                                          for member in ("offers_main", "close_button", "offer_btn")))
    for name, members in markers.items():
        report[name] = int(any(f"{PACKAGE}:id/{member}" in ids for member in members))


def observation(tv, first_report=None):
    try:
        if not app_window(tv):
            return None, 1
        ui = tv.ui()
        if not ui:
            return None, 2
        if not app_window(tv):
            return None, 14
        if first_report is not None:
            inventory(ui[0], first_report)
            fragment_inventory(tv, first_report)
        return inspect_focus(ui[0])
    except Exception:
        return None, 17


def device_ns(tv, visual):
    return visual.clock_ns(tv.shell("cat", "/proc/uptime"))


def native_token(identity, nonce):
    digest = hashlib.sha256(nonce.encode("ascii"))
    for value in identity:
        data = value.encode("utf-8")
        digest.update(len(data).to_bytes(4, "big"))
        digest.update(data)
    return digest.hexdigest()


def parse_native(raw):
    values = {}
    limits = {"source": (1, 18), "method": (0, 2), "attempts": (0, 6), "end_reason": (0, 18),
              "end": (0, 4), "from_ns": (1, 2**63-1), "after_ns": (1, 2**63-1)}
    for key, (low, high) in limits.items():
        hits = re.findall(rb"(?m)^INSTRUMENTATION_RESULT: " + key.encode() + rb"=([0-9]{1,19})\r?$", raw)
        if len(hits) == 1 and low <= int(hits[0]) <= high:
            values[key] = int(hits[0])
    good = re.search(rb"(?m)^INSTRUMENTATION_CODE: -1\r?$", raw) and {"source","end"} <= values.keys()
    return values if good else {}


def guarded_direction(tv, visual, key, identity, recorder_active, report=None):
    # The expected private XML identity is salted independently for each invocation and never exported.
    # Android holds its native input-focus references in one UiAutomation connection across the input.
    nonce = secrets.token_hex(16)
    args = [tv.args.adb, "-s", tv.args.serial, "shell", "am", "instrument", "-w", "-r",
            "-e", "nonce", nonce, "-e", "expected", native_token(identity, nonce),
            "tv.applemusic.checks.focus/.FocusProbe"]
    with tempfile.TemporaryDirectory(dir=tv.out) as directory:
        log = Path(directory) / "observer"
        with log.open("wb") as store:
            proc = subprocess.Popen(args, stdout=store, stderr=subprocess.STDOUT)
            bracket = None
            try:
                deadline = time.monotonic() + 20
                while proc.poll() is None and time.monotonic() < deadline:
                    if log.stat().st_size > 8192:
                        return 1, 0, bracket
                    sample = log.read_bytes()
                    if (b"INSTRUMENTATION_STATUS: ready=1" in sample and
                            re.search(rb"(?m)^INSTRUMENTATION_STATUS_CODE: 1\r?$", sample)):
                        if proc.poll() is None and recorder_active() and app_window(tv):
                            bracket = visual.inject(tv, ["KEYCODE_DPAD_" + key.upper()], False, [])[0]
                        break
                    time.sleep(0.045)
                try:
                    proc.wait(timeout=max(1, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    return 1, 0, bracket
                if proc.returncode or log.stat().st_size > 8192:
                    return 1, 0, bracket
                observed = parse_native(log.read_bytes())
                if report is not None:
                    report[key + "_native_method"] = observed.get("method", 0)
                    report[key + "_native_tries"] = observed.get("attempts", 0)
                    report[key + "_native_post_reason"] = observed.get("end_reason", 0)
                source = observed.get("source", 1)
                if source != 5 or bracket is None:
                    return source, 0, bracket
                if not (observed.get("from_ns", 2**63) <= bracket[0] <= bracket[1] <=
                        observed.get("after_ns", 0)):
                    return source, 5, bracket
                return source, observed["end"], bracket
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)


def drive(tv, visual, report, recorder_active):
    events = []
    previous = None
    for index, key in enumerate(KEYS):
        outcome_key, guard_key = key + "_outcome", key + "_guard"
        if not recorder_active():
            report[guard_key] = 12
            break
        if not app_window(tv):
            report[outcome_key] = report[guard_key] = 1
            break
        first, reason = observation(tv, report if index == 0 else None)
        if first is None:
            report[outcome_key], report[guard_key] = 2, reason
            break
        before, reason = observation(tv)
        if before is None:
            report[outcome_key], report[guard_key] = 2, reason
            break
        if index == 0:
            report["first_candidate_list_changed"] = int(first[0] != before[0])
            report["first_candidate_count_changed"] = int(len(first[0]) != len(before[0]))
            report["first_candidate_roles_changed"] = int([x[:2] for x in first[0]] != [x[:2] for x in before[0]])
            report["first_current_changed"] = int(first[1] != before[1])
        if first[1] != before[1] or before[1] is None:
            report[outcome_key], report[guard_key] = 2, 15
            break
        if not app_window(tv):
            report[outcome_key], report[guard_key] = 1, 14
            break
        if not recorder_active():
            report[guard_key] = 12
            break
        source, native_end, bracket = guarded_direction(tv, visual, key, before[1], recorder_active, report)
        report[key + "_native_source"] = source
        report[key + "_native_end"] = native_end
        if bracket is None:
            report[outcome_key], report[guard_key] = 2, 18
            break
        report[guard_key] = 16
        events.append(bracket)
        report["direction_inputs"] += 1
        tv.shell("sleep", "0.7", timeout=5)
        after, reason = observation(tv)
        if after is None:
            report[key + "_outcome"], report[guard_key] = 5, reason
            break
        old, new = before[1], after[1]
        if native_end not in (1, 2):
            report[outcome_key], report[guard_key] = 7, 19
            break
        outcome = 3 if native_end == 2 else 4
        report[key + "_outcome"] = outcome
        named = before[2] and after[2] and before[0] == after[0] and old != new
        if index % 2 and named and previous and outcome == 3 and previous == (new, old, before[0]):
            report["round_trips_observed"] += 1
        previous = (old, new, before[0]) if outcome == 3 and named else None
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
    from crash_summary import mark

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
            mark(tv, "before-force-stop")
            tv.shell("am", "force-stop", PACKAGE)
            if tv.shell("pidof", PACKAGE, check=False):
                raise ValueError("process still present")
            report["cold_process_absent"] = 1
            with visual.screenrecord(tv, "cold-context", time_limit=140) as (video, active):
                mark(tv, "before-cold-start")
                start = device_ns(tv, visual)
                result = tv.adb("shell", "am", "start", "-W", "-a", "android.intent.action.MAIN", "-c",
                                "android.intent.category.LEANBACK_LAUNCHER", "-n", shlex.quote(args.component),
                                timeout=55, check=False)
                launch = start, device_ns(tv, visual) + 10 * NS_MS
                launched = (not result.returncode and b"Status: ok" in result.stdout and
                            PACKAGE.encode() in result.stdout and
                            bool(tv.shell("pidof", PACKAGE, check=False)))
                mark(tv, "after-cold-start")
                report["cold_leanback_started"] = int(launched)
                if launched:
                    for _ in range(10):
                        if app_window(tv):
                            report["app_window_seen"] = 1
                            break
                        time.sleep(0.5)
                    if report["app_window_seen"] and active():
                        events = drive(tv, visual, report, active)
                mark(tv, "after-inputs")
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
