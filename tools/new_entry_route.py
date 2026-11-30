"""One guarded Down from the original New tab to a proven mounted editorial entry."""

from functools import partial
import re
import time

from crash_summary import ENTRY
from passive_top_trace import MAX_EVENTS
from search_route import (MAX_TRACE_BYTES, ORDINALS, ROUTE_LIMITS, actual_app, confirmed_native,
                          drive_search_steps, fresh_native, role_fields, save_screen_pair, snapshot)


ENTRY_TAG = "TVNewEntryTrace"
ENTRY_LINE = re.compile(r"event=NEW_ENTRY state=(READY|ABSENT|FOCUSED) kind=(NONE|HEADING|CARD)")
ENTRY_KINDS = {"HEADING": 1, "CARD": 2}
# Last prepare_entry observation: 0 means not sampled. NO_EVENT means the parser
# found no matching in-window line. The trace contents stay local.
ENTRY_OBSERVATIONS = {
    "NO_EVENT": 1, "REJECTED": 2, "UNAVAILABLE": 3, "STALE": 4,
    "ABSENT": 5, "FOCUSED": 6, "READY": 7,
}
NEW_LIMITS = {
    **ROUTE_LIMITS,
    "new_entry_route": 1,
    "route_stop": 15,
    "route_new_fragment": 1,
    "route_entry_observation": max(ENTRY_OBSERVATIONS.values()),
    "route_entry_ready_kind": len(ENTRY_KINDS),
    "route_entry_focused_kind": len(ENTRY_KINDS),
    "route_entry_down": 1,
    "route_entry_consumed": 1,
    "route_entry_post_native": 1,
}
# 12: No mounted READY New entry. 13: Ready or source changed before Down.
# 14: No matching handled DOWN and FOCUSED entry. 15: post Capture/focus unavailable.


def parse_entry_observation(raw, pid, start_ms, now_ms):
    if len(raw) > MAX_TRACE_BYTES or not start_ms <= now_ms <= start_ms + 130_000:
        return "REJECTED", None
    last, count = None, 0
    for line in raw.decode("ascii", "replace").splitlines():
        match = ENTRY.match(line)
        if not match:
            continue
        sec, frac, actor, _, tag, message = match.groups()
        if int(actor) != pid or tag.strip() != ENTRY_TAG:
            continue
        stamp = int(sec) * 1000 + int(frac[:3].ljust(3, "0"))
        if stamp < start_ms:
            continue
        event = ENTRY_LINE.fullmatch(message)
        if stamp > now_ms or count == MAX_EVENTS or event is None or (last and stamp < last[2]):
            return "REJECTED", None
        state, kind = event.groups()
        if (state == "ABSENT") != (kind == "NONE"):
            return "REJECTED", None
        # The app emits ABSENT before changing the identity of its registered entry.
        if last and last[0] != "ABSENT" and state != "ABSENT" and kind != last[1]:
            return "REJECTED", None
        count += 1
        last = state, kind, stamp, count
    if last is None:
        return "NO_EVENT", None
    if last[2] < now_ms - 45_000:
        return "STALE", None
    return last[0], last


def entry_observation(tv, context):
    pid, start = context
    if actual_app(tv) != pid:
        return "UNAVAILABLE", None
    utc = tv.shell("date", "+%s%N", timeout=4)
    if re.fullmatch(r"[0-9]{19}", utc) is None:
        return "UNAVAILABLE", None
    log = tv.adb("logcat", "-d", "-v", "epoch", "--pid=" + str(pid), "-s",
                 ENTRY_TAG + ":I", "*:S", timeout=4, check=False)
    if log.returncode:
        return "UNAVAILABLE", None
    now_ms = int(utc) // 1_000_000
    return parse_entry_observation(log.stdout, pid, start, now_ms)


def entry_snapshot(tv, context):
    return entry_observation(tv, context)[1]


def prepare_entry(tv, runner, active, report, context):
    report["route_entry_observation"] = 0
    if not active() or not runner.app_window(tv):
        return None
    native_scope = {"live_calibration": 1, "wide_top_marker": 0}
    runner.fragment_inventory(tv, native_scope)
    report["route_new_fragment"] = native_scope.get("new_fragment_seen", 0)
    observation, entry = entry_observation(tv, context)
    report["route_entry_observation"] = ENTRY_OBSERVATIONS[observation]
    if not report["route_new_fragment"] or entry is None or entry[0] != "READY":
        return None
    report["route_entry_ready_kind"] = ENTRY_KINDS[entry[1]]
    return entry


def compatible_down(events, role):
    return (1 <= len(events) <= 2 and all(event["key"] == "DOWN" for event in events) and
            any(role_fields(event, "source") == role and event["shortEdge"] == "OTHER_REGION" and
                event["sourcePending"] == "false" and all(event[name] == "true" for name in
                     ("topRegistered", "topOwnsInput", "sourceNativeConfirmed", "handled"))
                for event in events))


def wait_entry_focus(tv, active, context, ticket, role, prior_inputs):
    deadline = time.monotonic() + 4
    while active() and time.monotonic() < deadline:
        entry = entry_snapshot(tv, context)
        top = snapshot(tv, context)
        # A subsequent replacement, even of the same role, invalidates this attempt.
        if entry and entry[3] > ticket[3] + 1:
            return None
        if (entry and entry[:2] == ("FOCUSED", ticket[1]) and entry[3] == ticket[3] + 1 and
                top is not None and top[2][:len(prior_inputs)] == prior_inputs and
                compatible_down(top[2][len(prior_inputs):], role)):
            return entry
        time.sleep(0.15)
    return None


def complete_entry(tv, runner, visual, active, report, target,
                   context, ticket, role, revision, inputs, native, events):
    if (ticket is None or role[1] != "NEW" or not native["clickable"] or not active() or
            entry_snapshot(tv, context) != ticket or snapshot(tv, context) != (role, revision, inputs) or
            not fresh_native(runner, tv, visual, native)):
        return 13
    # Direction only. Entry readiness asserts the app already registered the intended target.
    report["direction_inputs"] += 1
    report["route_entry_down"] = 1
    events.append(visual.inject(tv, ["KEYCODE_DPAD_DOWN"], False, [])[0])
    focused = wait_entry_focus(tv, active, context, ticket, role, inputs)
    if focused is None:
        return 14
    report["route_entry_consumed"] = 1
    report["route_entry_focused_kind"] = ENTRY_KINDS[focused[1]]
    if not active() or not runner.app_window(tv):
        return 15
    native_post = confirmed_native(tv, new_entry=True)
    if native_post is None or native_post["role"] != 4 or entry_snapshot(tv, context) != focused:
        return 15
    report["route_entry_post_native"] = 1
    if not save_screen_pair(tv, runner, visual, target, len(ORDINALS)):
        return 15
    if not active() or entry_snapshot(tv, context) != focused:
        return 15
    report["route_valid_screen_pairs"] += 1
    return 9


def drive_new_entry(tv, runner, visual, active, report, target, timeline):
    events = []
    prepare = partial(prepare_entry, tv, runner, active, report)
    complete = partial(complete_entry, tv, runner, visual, active, report, target)
    try:
        report["route_stop"] = drive_search_steps(tv, runner, visual, active, report, target, timeline,
                                                 events, "NEW", prepare, complete, prepare)
    except Exception:
        report["route_stop"] = 10
    return events
