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
import zlib
from types import SimpleNamespace

from fixtures import selected
from focus_calibration import METRIC_LIMITS
from new_entry_route import NEW_LIMITS, drive_new_entry
from search_route import ROUTE_LIMITS, drive_search

PACKAGE = "com.apple.android.music"
HASH = selected().sha256
KEYS = ("down", "up")
CALIBRATION_KEYS = KEYS + ("right", "left")
RIGHT_ONLY = ("right",)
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
    "moving_input_windows": len(KEYS), "round_trips_observed": 1,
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
    **{key + "_native_source": 19 for key in KEYS},
    **{key + "_native_end": 5 for key in KEYS},
    **{key + "_native_method": 2 for key in KEYS}, **{key + "_native_tries": 6 for key in KEYS},
    **{key + "_native_post_reason": 19 for key in KEYS},
    "risk_phase": 4, "risk_mask": 2047, "risk_relation": 31, "risk_complete": 1,
    "risk_count": 256, "risk_setprogress_enabled": 256, "risk_enabled": 256, "risk_focusable": 256, "risk_clickable": 256,
    "first_focus_has_resource": 1, "first_focus_has_label": 1, "first_focus_clickable": 1,
    "first_focus_class": 12, "initial_xml_attempts": 2,
    "gdpr_text_signature": 1, "first_candidate_list_changed": 1,
    "first_candidate_count_changed": 1, "first_candidate_roles_changed": 1,
    "first_current_changed": 1,
    **{key + "_outcome": 7 for key in KEYS},
}
CALIBRATION_LIMITS = {
    **LIMITS,
    "direction_inputs": len(CALIBRATION_KEYS),
    "sampled_input_windows": len(CALIBRATION_KEYS),
    "moving_input_windows": len(CALIBRATION_KEYS),
    "risk_phase": 8,
    "round_trips_observed": 2,
    "live_calibration": 3,
    "wide_top_marker": 1,
    "main_content_fragment_seen": 1,
    "main_nav_host_fragment_seen": 1,
    "new_fragment_seen": 1,
    "library_fragment_seen": 1,
    "radio_fragment_seen": 1,
    **{key + "_guard": 19 for key in CALIBRATION_KEYS},
    **{key + "_native_source": 19 for key in CALIBRATION_KEYS},
    **{key + "_native_end": 5 for key in CALIBRATION_KEYS},
    **{key + "_native_method": 2 for key in CALIBRATION_KEYS},
    **{key + "_native_tries": 6 for key in CALIBRATION_KEYS},
    **{key + "_native_post_reason": 19 for key in CALIBRATION_KEYS},
    **{key + "_outcome": 7 for key in CALIBRATION_KEYS},
    **{key + "_source_region": 11 for key in CALIBRATION_KEYS},
    **{key + "_target_region": 11 for key in CALIBRATION_KEYS},
    **{key + "_hidden_samples": 2 for key in CALIBRATION_KEYS},
    **{direction + "_" + metric: limit for direction in CALIBRATION_KEYS
       for metric, limit in METRIC_LIMITS.items()},
    "right_pre_screens": 2, "right_post_screens": 2, "right_capture_valid": 1,
    "right_pre_capture_exit": 7, "right_post_capture_exit": 7,
    "right_screens_changed": 1, "right_screen_comparable": 1, "right_screen_focus_delta": 255,
    "right_screen_outside_delta": 255, "right_screen_focus_signal": 1,
    "right_screen_target_scale": 1140, "right_screen_source_scale": 1140,
    "right_extended_conflicts": 7, "right_extended_hidden": 7,
    "right_source_conflicts": 6, "right_refresh_conflicts": 6,
}
REGIONS = ("source_before", "source_after", "target_before", "target_after")
COORDINATES = {region + "_" + side for region in REGIONS for side in ("left", "top", "right", "bottom")}
PASSIVE_LIMITS = {**LIMITS, "passive_trace": 1, "trace_context_screens": 2, "trace_context_capture_exit": 7,
                  "direction_inputs": 0}
SEARCH_LIMITS = {**LIMITS, **ROUTE_LIMITS, "direction_inputs": 7,
                 "sampled_input_windows": 8, "moving_input_windows": 8}
NEW_ENTRY_LIMITS = {**LIMITS, **NEW_LIMITS, "direction_inputs": 6,
                    "sampled_input_windows": 6, "moving_input_windows": 6}


def unique_map(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("invalid evidence")
    return result


def check_report(report):
    limits = LIMITS
    if type(report) is dict:
        if "new_entry_route" in report:
            limits = NEW_ENTRY_LIMITS
        elif "search_route" in report:
            limits = SEARCH_LIMITS
        elif "passive_trace" in report:
            limits = PASSIVE_LIMITS
        elif "live_calibration" in report:
            limits = CALIBRATION_LIMITS
    if type(report) is not dict or set(report) != set(limits):
        raise ValueError("invalid evidence")
    clean = {}
    for key, limit in limits.items():
        value = report[key]
        if type(value) is not int or not 0 <= value <= limit:
            raise ValueError("invalid evidence")
        clean[key] = value
    return clean


def public_report(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(8193)
    if len(raw) > 8192:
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
    if "live_calibration" in report:
        report["wide_top_marker"] |= int(bool(re.search(r"\b(?:app|com\.apple\.android\.music):id/top_nav_tabs\b",
                                                        text)))
        for key, marker in (("main_content_fragment_seen", "MusicContentFragment"),
                            ("main_nav_host_fragment_seen", "NavHostContainerFragment"),
                            ("new_fragment_seen", "NewTabFragment"),
                            ("library_fragment_seen", "LibraryComposeContentFragment"),
                            ("radio_fragment_seen", "RadioFragment")):
            report[key] = int(bool(re.search(r"(?<![\w$])" + marker + r"\{", text)))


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
    if "wide_top_marker" in report:
        report["wide_top_marker"] = int(f"{PACKAGE}:id/top_nav_tabs" in ids)


def onboarding_signature(tv, root):
    labels = {n.get(field, "").strip() for n in root.iter("node") if n.get("package") == PACKAGE
              for field in ("text", "content-desc") if n.get(field, "").strip()}
    def present(key):
        result = tv.adb("shell", "cmd", "overlay", "lookup", PACKAGE, PACKAGE + ":string/" + key,
                        timeout=4, check=False)
        if result.returncode:
            return False
        value = result.stdout.decode("utf-8", "replace").strip()
        return bool(value and value in labels)
    return int(present("gdpr_button_title") and
               (present("whats_new_title_fresh_install") or present("whats_new_title")))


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
            try:
                first_report["gdpr_text_signature"] = onboarding_signature(tv, ui[0])
            except Exception:
                pass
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


def packets(raw, calibration=False):
    """Read only fully delimited, numeric observer status packets from private raw instrumentation output."""
    result, fields = {}, {}
    limits = {"source": (1, 19), "method": (0, 2), "attempts": (0, 6), "end_reason": (0, 19),
              "end": (0, 4), "from_ns": (1, 2**63-1), "after_ns": (1, 2**63-1), "returned": (0, 1)}
    limits.update({key: (0, bound) for key, bound in LIMITS.items() if key.startswith("risk_")})
    if calibration:
        limits.update({key: (-4096, 8192) for key in COORDINATES})
        limits.update(source_region=(0, 11), target_region=(0, 11), hidden_samples=(0, 2),
                      extended_conflicts=(0, 7), extended_hidden=(0, 7),
                      source_conflicts=(0, 6), refresh_conflicts=(0, 6),
                      capture_ns=(1, 2**63 - 1), capture_deadline_ns=(1, 2**63 - 1),
                      capture_closed_ns=(1, 2**63 - 1))
        limits["risk_phase"] = (0, 8)
    for line in raw.splitlines():
        value = re.fullmatch(rb"INSTRUMENTATION_STATUS: (\w+)=(-?[0-9]{1,19})", line)
        if value:
            key = value[1].decode("ascii")
            if key in limits:
                low, high = limits[key]
                n = int(value[2])
                if key in fields or not low <= n <= high:
                    raise ValueError("invalid observer status")
                fields[key] = n
        code = re.fullmatch(rb"INSTRUMENTATION_STATUS_CODE: ([12][0-3]|30|40)", line)
        if code:
            index = int(code[1])
            if not calibration and (index > 21 or index % 10 > 1):
                continue
            if index in result:
                raise ValueError("repeated observer status")
            result[index] = fields
            fields = {}
    return result


def sampled_result(packet, bracket, calibration=False):
    if (packet.get("source") != 5 or packet.get("method") not in (1, 2) or
            not 1 <= packet.get("attempts", 0) <= 6 or not bracket):
        return 0
    if not packet.get("from_ns", 2**63) <= bracket[0] <= bracket[1] <= packet.get("after_ns", 0):
        return 5
    if packet.get("end_reason", 0) != 0:
        return 3
    end = packet.get("end", 0)
    if calibration and end in (1, 2) and (set(("source_region", "target_region")) - packet.keys() or
            packet.get("end_reason") != 0 or packet.get("hidden_samples") != 0):
        return 3
    return end


def complete_png(data):
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    cursor, header, image_data = 8, False, False
    while cursor + 12 <= len(data):
        size = int.from_bytes(data[cursor:cursor + 4], "big")
        tag, end = data[cursor + 4:cursor + 8], cursor + 8 + size
        if end + 4 > len(data) or zlib.crc32(memoryview(data)[cursor + 4:end]) != int.from_bytes(data[end:end + 4], "big"):
            return False
        if not header:
            if tag != b"IHDR" or size != 13:
                return False
            width = int.from_bytes(data[cursor + 8:cursor + 12], "big")
            height = int.from_bytes(data[cursor + 12:cursor + 16], "big")
            if not 0 < width * height <= 1920 * 1080 or width * 9 != height * 16:
                return False
            header = True
        elif tag == b"IHDR":
            return False
        if tag == b"IDAT" and size:
            image_data = True
        if tag == b"IEND":
            return image_data and size == 0 and end + 4 == len(data)
        cursor = end + 4
    return False


def capture_screens(tv, visual, ready_ns, deadline_ns):
    # Fixed exits: 1 pair complete, 2 clock deadline, 3 ADB timeout, 4 ADB status,
    # 5 invalid PNG, 6 excessive length, 7 clock/transport exception.
    samples = []
    if deadline_ns - ready_ns != 7500 * NS_MS:
        return samples, 2
    try:
        for _ in range(2):
            start = device_ns(tv, visual)
            if not ready_ns - 10 * NS_MS <= start <= deadline_ns:
                return samples, 2
            screenshot = tv.adb("exec-out", "screencap", "-p", timeout=3.5, check=False)
            end = device_ns(tv, visual) + 10 * NS_MS
            if screenshot.returncode:
                return samples, 4
            if len(screenshot.stdout) > 20_000_000:
                return samples, 6
            if not complete_png(screenshot.stdout):
                return samples, 5
            if not start <= end <= deadline_ns:
                return samples, 2
            samples.append((start, end, screenshot.stdout))
    except Exception as error:
        timeout_errors = (TimeoutError, subprocess.TimeoutExpired)
        if isinstance(error, timeout_errors) or isinstance(error.__cause__, timeout_errors):
            return samples, 3
        return samples, 7
    return samples, 1


def observe_pair(tv, visual, identity, recorder_active, report, calibration_steps=None,
                 calibration_keys=CALIBRATION_KEYS, endpoint_capture=None):
    calibration = calibration_steps is not None
    nonce = secrets.token_hex(16)
    keys = calibration_keys if calibration else KEYS
    if calibration and keys not in (CALIBRATION_KEYS, RIGHT_ONLY):
        raise ValueError("unknown direction plan")
    snapshot = endpoint_capture is not None
    if snapshot and (not calibration or keys != RIGHT_ONLY):
        raise ValueError("unknown endpoint plan")
    plan = "3" if snapshot else "2" if keys == RIGHT_ONLY else "1"
    proof = ["-e", "calibration", plan] if calibration else [
        "-e", "nonce", nonce, "-e", "expected", native_token(identity, nonce)]
    args = [tv.args.adb, "-s", tv.args.serial, "shell", "am", "instrument", "-w", "-r",
            *proof, "tv.applemusic.checks.focus/.FocusProbe"]
    sent = [None] * len(keys)
    attempted = [False] * len(keys)
    observed = {}
    with tempfile.TemporaryDirectory(dir=tv.out) as directory:
        log = Path(directory) / "observer"
        with log.open("wb") as store:
            proc = subprocess.Popen(args, stdout=store, stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic() + 45
                while time.monotonic() < deadline:
                    if log.stat().st_size > (32768 if calibration else 8192):
                        break
                    raw = log.read_bytes()
                    observed = packets(raw, calibration)
                    if snapshot and recorder_active() and proc.poll() is None:
                        for code, label in ((30, "pre"), (40, "post")):
                            capture_ready = observed.get(code, {})
                            stamp = capture_ready.get("capture_ns")
                            deadline_ns = capture_ready.get("capture_deadline_ns")
                            if (stamp is not None and deadline_ns is not None and label not in endpoint_capture and
                                    (code == 30 or sent[0]) and app_window(tv)):
                                samples, exit_code = capture_screens(tv, visual, stamp, deadline_ns)
                                endpoint_capture[label] = samples
                                report["right_" + label + "_screens"] = len(samples)
                                report["right_" + label + "_capture_exit"] = exit_code
                    for index, key in enumerate(keys):
                        ready, done = observed.get(10 + index), observed.get(20 + index)
                        if done is not None or attempted[index] or not ready:
                            continue
                        attempted[index] = True
                        if (ready.get("source") != 5 or ready.get("method") not in (1, 2) or
                                not 1 <= ready.get("attempts", 0) <= 6):
                            continue
                        if snapshot:
                            pre = endpoint_capture.get("pre", [])
                            if (ready.get("source_region") != 11 or ready.get("method") != 1 or len(pre) != 2 or
                                    pre[-1][1] > ready.get("from_ns", 0)):
                                continue
                        required_prior = (1, 2) if calibration else (2,)
                        if index and sampled_result(observed.get(19 + index, {}), sent[index - 1],
                                                    calibration) not in required_prior:
                            continue
                        if proc.poll() is not None or not recorder_active() or not app_window(tv):
                            continue
                        # Never honor a stale ready packet, even if the host was temporarily unscheduled.
                        age_ns = device_ns(tv, visual) - ready.get("from_ns", 0)
                        if not -10*NS_MS <= age_ns <= 650*NS_MS or not recorder_active():
                            continue
                        if 20 + index in packets(log.read_bytes(), calibration):
                            continue
                        report["direction_inputs"] += 1
                        sent[index] = visual.inject(tv, ["KEYCODE_DPAD_" + key.upper()], False, [])[0]
                    if proc.poll() is not None:
                        # The pipe can finish between reading the last status and polling the child.
                        observed = packets(log.read_bytes(), calibration)
                        break
                    time.sleep(0.045)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
    for index, key in enumerate(keys):
        packet = observed.get(20 + index)
        if packet is None and index and not sent[index]:
            continue
        packet = packet or {}
        for field in LIMITS:
            if field.startswith("risk_") and field in packet:
                report[field] = packet[field]
        report[key + "_native_method"] = packet.get("method", 0)
        report[key + "_native_tries"] = packet.get("attempts", 0)
        report[key + "_native_post_reason"] = packet.get("end_reason", 0)
        report[key + "_native_source"] = packet.get("source", 1)
        if calibration:
            for field in ("source_region", "target_region", "hidden_samples"):
                report[key + "_" + field] = packet.get(field, 0)
        end = sampled_result(packet, sent[index], calibration)
        if snapshot:
            for field in ("extended_conflicts", "extended_hidden", "source_conflicts", "refresh_conflicts"):
                report["right_" + field] = packet.get(field, 0)
            post = endpoint_capture.get("post", [])
            if (end in (1, 2) and packet.get("target_region") == 11 and len(post) == 2 and
                    post[-1][1] <= packet.get("capture_closed_ns", 0)):
                endpoint_capture["packet"] = packet
        report[key + "_native_end"] = end
        report[key + "_guard"] = 18 if not sent[index] else 16 if end in (1, 2) else 19
        report[key + "_outcome"] = 2 if not sent[index] else 3 if end == 2 else 4 if end == 1 else 7
        if index % 2 and packet.get("returned") == 1 and end == 2 and report[keys[index - 1] + "_native_end"] == 2:
            report["round_trips_observed"] += 1
        if calibration and end in (1, 2):
            calibration_steps.append((key, sent[index], packet))
    return [bracket for bracket in sent if bracket]


def drive(tv, visual, report, recorder_active, calibration_steps=None, calibration_keys=CALIBRATION_KEYS,
          endpoint_capture=None):
    # One initial XML calibration, then exclusively ONE continuously connected native observer.
    # Every source and the optional inverse step require complete independent native risk sweeps.
    if not recorder_active() or not app_window(tv):
        report["down_guard"] = 12 if not recorder_active() else 1
        return []
    for attempt in (1, 2):
        report["initial_xml_attempts"] = attempt
        state, reason = observation(tv, report)
        if state is not None or reason != 2 or attempt == 2:
            break
        time.sleep(0.3)
    if calibration_steps is not None:
        return observe_pair(tv, visual, None, recorder_active, report, calibration_steps, calibration_keys,
                            endpoint_capture)
    if state is None or state[1] is None:
        report["down_guard"] = reason if state is None else 15
        report["down_outcome"] = 2
        return []
    return observe_pair(tv, visual, state[1], recorder_active, report)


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


def analyze(video, technical, visual, report, launch, events, calibration_steps=None, display=None):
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
    if calibration_steps:
        from focus_calibration import analyze_focus
        analyze_focus(video, technical.command, times, display, calibration_steps, report)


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
    steps = [] if args.calibrate else None
    endpoint_capture = {} if args.top_endpoints else None
    display = tv.shell("wm", "size", check=False) if args.calibrate else None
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
                    if report["app_window_seen"] and active() and args.passive_top_trace:
                        observation(tv, report)
                        if active() and app_window(tv):
                            now = device_ns(tv, visual)
                            samples, status = capture_screens(tv, visual, now, now + 7500 * NS_MS)
                            for index, (_, _, png) in enumerate(samples):
                                (temp / f"trace-context-{index}.png").write_bytes(png)
                            report["trace_context_screens"] = len(samples)
                            report["trace_context_capture_exit"] = status
                    elif report["app_window_seen"] and active() and args.search_route:
                        events = drive_search(tv, sys.modules[__name__], visual, active, report, temp,
                                              Path(os.environ["W17_CRASH_TIMELINE"]))
                    elif report["app_window_seen"] and active() and args.new_entry_route:
                        events = drive_new_entry(tv, sys.modules[__name__], visual, active, report, temp,
                                                 Path(os.environ["W17_CRASH_TIMELINE"]))
                    elif report["app_window_seen"] and active():
                        plan = RIGHT_ONLY if args.right_only else CALIBRATION_KEYS
                        events = drive(tv, visual, report, active, steps, plan, endpoint_capture)
                mark(tv, "after-inputs")
                report["end_app_window_seen"] = int(app_window(tv))
                tv.shell("sleep", "1.250", timeout=5)
            report["mp4_finalized"] = 1
            analyze(video, technical, visual, report, launch, events, steps, display)
            if endpoint_capture and "packet" in endpoint_capture:
                from focus_calibration import screenshot_metrics
                screenshot_metrics(technical.command, temp, display, endpoint_capture, report)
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
    parser.add_argument("--calibrate", action="store_true")
    parser.add_argument("--right-only", action="store_true")
    parser.add_argument("--top-endpoints", action="store_true")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--passive-top-trace", action="store_true")
    modes.add_argument("--search-route", action="store_true")
    modes.add_argument("--new-entry-route", action="store_true")
    args = parser.parse_args()
    if args.right_only and not args.calibrate:
        parser.error("Right-only requires calibration")
    if args.top_endpoints and not args.right_only:
        parser.error("Endpoint capture requires the fixed Right-only plan")
    if (args.passive_top_trace or args.search_route or args.new_entry_route) and args.calibrate:
        parser.error("Diagnostic modes have their own input protocol")
    if args.new_entry_route and selected().label != "U22-NEW-DIAG":
        parser.error("New entry requires the fixed diagnostic fixture")
    os.umask(0o077)
    limits = NEW_ENTRY_LIMITS if args.new_entry_route else SEARCH_LIMITS if args.search_route else (
        PASSIVE_LIMITS if args.passive_top_trace else CALIBRATION_LIMITS if args.calibrate else LIMITS)
    report = dict.fromkeys(limits, 0)
    if args.passive_top_trace:
        report["passive_trace"] = 1
    if args.search_route:
        report["search_route"] = 1
    if args.new_entry_route:
        report["new_entry_route"] = 1
    if args.calibrate:
        report["live_calibration"] = 3 if args.top_endpoints else 2 if args.right_only else 1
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
