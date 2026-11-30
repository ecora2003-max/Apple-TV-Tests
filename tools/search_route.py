"""Drive only the verified diagnostic toolbar route to the anonymous search landing."""

import json
import re
import time

from crash_summary import ENTRY, PACKAGE
from passive_top_trace import MAX_EVENTS, parse_event


MENU = ("MENU", "NONE", "NONE")
TABS = {"HOME", "NEW", "RADIO", "LIBRARY", "SEARCH"}
ORDINALS = ("NONE", "FIRST", "SECOND", "THIRD", "FOURTH", "FIFTH")
LANDING_VETO = {"privacy_layout", "terms_textview", "signin_buttons_container", "welcome_container",
                "offers_main", "search_upsell_cta_button"}
TRACE_BOOLS = {"true", "false"}
READY_MAX_AGE_NS = 850_000_000
MAX_TRACE_BYTES = 262_144
INPUT_FIELDS = (
    "key", "topRegistered", "topOwnsInput", "sourceNativeConfirmed", "sourcePending",
    "source", "sourceTab", "sourceOrdinal", "handled", "shortEdge",
    "shortTarget", "shortTargetTab", "shortTargetOrdinal",
    "logicalAfter", "logicalAfterTab", "logicalAfterOrdinal",
    "confirmed", "confirmedTab", "confirmedOrdinal", "pending", "nativeConfirmed",
)
ROUTE_LIMITS = {
    "search_route": 1,
    "route_confirmed_steps": len(ORDINALS),
    "route_trace_edges": len(ORDINALS) - 1,
    "route_center_inputs": 1,
    "route_valid_screen_pairs": len(ORDINALS) + 3,
    "route_stop": 11,
    "route_landing_header": 1,
    "route_genre_tiles": 255,
    "route_landing_veto": 1,
    "route_landing_directions": 2,
    "route_genre_focus": 1,
    **{f"route_step_{index}": len(ORDINALS) for index in range(len(ORDINALS))},
}
# Fixed route_stop values. 1=no single cold PID/window, 2=no expected trace state,
# 3=no valid recorded screenshot pair, 4=no fresh exact top focus, 5=source changed,
# 6=no expected trace edge, 7=Search landing absent, 8=loss of recorder,
# 9=route survey complete, 10=unexpected bounded transport/observer failure.
# 11=genre markers present but the ensuing safe native focus proof did not settle.
ROUTE_COMPONENT = "tv.applemusic.checks.focus/.FocusProbe"


def coherent_input(message):
    fields = message.split(" ")
    if len(fields) != 1 + len(INPUT_FIELDS):
        return None
    values = {}
    for name, field in zip(INPUT_FIELDS, fields[1:]):
        prefix = name + "="
        if not field.startswith(prefix):
            return None
        values[name] = field[len(prefix):]
    controls = {"NONE", "MENU", "TAB", "LEADING", "TRAILING", "OVERFLOW"}
    tabs = {"NONE", "LIBRARY", "NEW", "HOME", "RADIO", "SEARCH", "OTHER"}
    ordinals = {"NONE", "FIRST", "SECOND", "THIRD", "FOURTH", "FIFTH"}
    for prefix in ("source", "shortTarget", "logicalAfter", "confirmed"):
        control, tab, ordinal = (values[prefix + suffix] for suffix in ("", "Tab", "Ordinal"))
        if control not in controls or tab not in tabs or ordinal not in ordinals:
            return None
        if (control == "TAB") != (tab != "NONE") or (control != "TAB" and ordinal != "NONE"):
            return None
    if values["key"] not in {"UP", "DOWN", "LEFT", "RIGHT", "OK", "BACK", "OTHER"}:
        return None
    if values["shortEdge"] not in {"NOT_APPLICABLE", "STOP", "TOP", "OTHER_REGION"}:
        return None
    for name in ("topRegistered", "topOwnsInput", "sourceNativeConfirmed", "sourcePending", "handled",
                 "pending", "nativeConfirmed"):
        if values[name] not in TRACE_BOOLS:
            return None
    return values


def trace_snapshot(raw, pid, cold_ms, now_ms):
    """Read fixed role/edge events for only the current, marked cold app process."""
    if len(raw) > MAX_TRACE_BYTES or not cold_ms <= now_ms <= cold_ms + 130_000:
        return None
    callbacks, binding, inputs = {}, None, []
    focus_revision = None
    observed = 0
    for line in raw.decode("ascii", "replace").splitlines():
        match = ENTRY.match(line)
        if not match:
            continue
        sec, frac, actor, _, tag, message = match.groups()
        stamp = int(sec) * 1000 + int(frac[:3].ljust(3, "0"))
        if int(actor) != pid or tag.strip() != "TVTopNavTrace":
            continue
        if stamp < cold_ms:
            continue
        if stamp > now_ms or observed == MAX_EVENTS:
            return None
        observed += 1
        if message.startswith("event=INPUT "):
            event = coherent_input(message)
            if event is None:
                return None
            inputs.append(event)
            continue
        parsed = parse_event(message)
        if parsed is None:
            return None
        kind, role, flags = parsed
        if kind == "BIND":
            next_binding = role if flags["nativeFocused"] else None
            if next_binding != binding:
                binding = next_binding
                focus_revision = (stamp, observed, kind)
        elif kind == "FOCUS":
            callbacks[role] = flags["nativeFocused"]
            focus_revision = (stamp, observed, kind)
    active = [role for role, focused in callbacks.items() if focused and role[0] != "NONE"]
    role = binding if len(active) == 1 and binding == active[0] else None
    return role, focus_revision, inputs


def actual_app(tv):
    rows = tv.shell("pidof", PACKAGE, check=False, timeout=4).split()
    return int(rows[0]) if len(rows) == 1 and rows[0].isascii() and rows[0].isdigit() else None


def cold_context(tv, timeline):
    try:
        rows = [json.loads(line) for line in timeline.read_text(encoding="ascii").splitlines()]
        before = [(stamp, pids) for name, stamp, pids in rows if name == "before-cold-start"]
        after = [(stamp, pids) for name, stamp, pids in rows if name == "after-cold-start"]
        if len(before) != 1 or len(after) != 1 or before[0][1] or len(after[0][1]) != 1:
            return None
        start, end = before[0][0], after[0][0]
        pid = after[0][1][0]
        if (type(start) is int and type(end) is int and start < end <= start + 60_000 and
                type(pid) is int and 0 < pid == actual_app(tv)):
            return pid, start
    except (OSError, ValueError, TypeError):
        return None
    return None


def snapshot(tv, context):
    pid, start = context
    if actual_app(tv) != pid:
        return None
    utc = tv.shell("date", "+%s%N", timeout=4)
    if re.fullmatch(r"[0-9]{19}", utc) is None:
        return None
    log = tv.adb("logcat", "-d", "-v", "epoch", "--pid=" + str(pid),
                 "-s", "TVTopNavTrace:I", "*:S", timeout=4, check=False)
    if log.returncode:
        return None
    # Sampling date before logcat rejects concurrent updates instead of hiding them.
    return trace_snapshot(log.stdout, pid, start, int(utc) // 1_000_000)


def await_role(tv, context, previous, expected_inputs, active):
    deadline = time.monotonic() + 4
    while active() and time.monotonic() < deadline:
        state = snapshot(tv, context)
        if state and state[0] is not None and (
                previous is None or (state[0] != previous and len(state[2]) > expected_inputs)):
            return state
        time.sleep(0.15)
    return None


def role_fields(event, prefix):
    return tuple(event[prefix + suffix] for suffix in ("", "Tab", "Ordinal"))


def next_original_tab(previous, following, seen):
    control, tab, ordinal = following
    return (control == "TAB" and tab in TABS and tab not in seen and ordinal in ORDINALS[1:]
            and ORDINALS.index(ordinal) == ORDINALS.index(previous[2]) + 1)


def verified_right(events, previous, following):
    # One ADB press emits a down and an up; accept at most that bounded pair.
    if not 1 <= len(events) <= 2 or any(event["key"] != "RIGHT" for event in events):
        return False
    return any(role_fields(event, "source") == previous
               and role_fields(event, "shortTarget") == following
               and event["shortEdge"] == "TOP" and event["sourcePending"] == "false"
               and all(event[name] == "true" for name in
                       ("topRegistered", "topOwnsInput", "sourceNativeConfirmed", "handled"))
               for event in events)


def parse_native_probe(raw, roles=(1, 2, 3)):
    if len(raw) > 4096 or raw.splitlines()[-1:] != [b"INSTRUMENTATION_CODE: -1"]:
        return None
    required = {"source", "method", "attempts", "role", "clickable", "confirmed_ns"}
    fields = {}
    for line in raw.splitlines():
        token = re.fullmatch(rb"INSTRUMENTATION_RESULT: (\w+)=([0-9]{1,19})", line)
        if token:
            name, number = token[1].decode("ascii"), int(token[2])
            if name in fields:
                return None
            fields[name] = number
    if not required <= fields.keys():
        return None
    if not (fields["source"] == 5 and fields["method"] == 1 and 3 <= fields["attempts"] <= 6 and
            fields["role"] in roles and
            fields["clickable"] in (0, 1) and 0 < fields["confirmed_ns"] < 2**63):
        return None
    return fields


def confirmed_native(tv, landing=False, new_entry=False):
    mode = "3" if new_entry else "2" if landing else "1"
    probe = tv.adb("shell", "am", "instrument", "-w", "-r", "-e", "route_probe", mode,
                   ROUTE_COMPONENT, timeout=10, check=False)
    return parse_native_probe(probe.stdout, (1, 4) if new_entry else (1, 2, 3)) if not probe.returncode else None


def landing_markers(root):
    prefix = PACKAGE + ":id/"
    def resource(node):
        value = node.get("resource-id", "")
        return value[len(prefix):] if node.get("package") == PACKAGE and value.startswith(prefix) else ""
    header, tiles, veto = False, 0, False
    for node in root.iter("node"):
        name = resource(node)
        veto |= name in LANDING_VETO
        if name == "floating_search_bar":
            header |= any(resource(child) == "dummyView" for child in node.iter("node"))
        if name == "landing_search_recycler":
            tiles = min(255, max(tiles, sum(resource(child) == "search_landing_tile_image"
                                            for child in node.iter("node"))))
    return int(header), tiles, int(veto)


def fresh_native(runner, tv, visual, native):
    if native is None:
        return False
    age = runner.device_ns(tv, visual) - native["confirmed_ns"]
    return -10_000_000 <= age <= READY_MAX_AGE_NS


def record_landing(tv, runner, visual, active, report, target, context, events):
    if not active() or not runner.app_window(tv):
        return 7
    views = tv.ui()
    if not views or not active() or not runner.app_window(tv):
        return 7
    header, tiles, veto = landing_markers(views[0])
    runner.fragment_inventory(tv, report)
    report.update(route_landing_header=header, route_genre_tiles=tiles, route_landing_veto=veto)
    if not header or not report["search_fragment_seen"] or veto:
        return 7
    expected = None
    for offset in range(3):
        if not active() or actual_app(tv) != context[0] or not runner.app_window(tv):
            return 8
        if not save_screen_pair(tv, runner, visual, target, len(ORDINALS) + offset):
            return 3
        report["route_valid_screen_pairs"] += 1
        if not tiles:
            return 9
        native = confirmed_native(tv, landing=True)
        if native is None:
            return 11
        role = native["role"]
        if expected is not None and role != expected:
            return 11
        if role == 3:
            report["route_genre_focus"] = 1
            return 9
        if role == 1:
            trace = snapshot(tv, context)
            if trace is None or trace[0] is None or trace[0][1] != "SEARCH":
                return 11
        if not active() or not fresh_native(runner, tv, visual, native):
            return 11
        report["direction_inputs"] += 1
        report["route_landing_directions"] += 1
        events.append(visual.inject(tv, ["KEYCODE_DPAD_DOWN"], False, [])[0])
        expected = 2 if role == 1 else 3
    return 11


def save_screen_pair(tv, runner, visual, target, stage):
    stamp = runner.device_ns(tv, visual)
    samples, status = runner.capture_screens(tv, visual, stamp, stamp + 7_500_000_000)
    if status != 1 or len(samples) != 2:
        return 0
    for index, (_, _, png) in enumerate(samples):
        (target / f"search-stage-{stage}-{index}.png").write_bytes(png)
    return 1


def drive_search(tv, runner, visual, active, report, target, timeline):
    events = []
    try:
        report["route_stop"] = drive_search_steps(tv, runner, visual, active, report, target,
                                                 timeline, events)
    except Exception:
        # No exception can release any unreviewed ADB output from the public job.
        report["route_stop"] = 10
    return events


def drive_search_steps(tv, runner, visual, active, report, target, timeline, events,
                       goal="SEARCH", prepare_goal=None, complete_goal=None, start_guard=None):
    if goal != "SEARCH" and (goal != "NEW" or prepare_goal is None or complete_goal is None):
        raise ValueError("unreviewed toolbar destination")
    context = cold_context(tv, timeline)
    if context is None or not runner.app_window(tv):
        return 1
    if start_guard is not None and start_guard(context) is None:
        return 12
    expected_inputs = 0
    previous_role = None
    seen = set()
    for stage in range(len(ORDINALS)):
        if not active():
            return 8
        state = await_role(tv, context, previous_role, expected_inputs, active)
        if state is None:
            return 2
        role, revision, inputs = state
        if previous_role is None:
            if role != MENU or inputs:
                return 5
        else:
            if (not next_original_tab(previous_role, role, seen) or
                    not verified_right(inputs[expected_inputs:], previous_role, role)):
                return 6
            report["route_trace_edges"] += 1
        at_goal = role[1] == goal
        center = at_goal and goal == "SEARCH"
        if stage == len(ORDINALS) - 1 and not at_goal:
            return 6
        ticket = None
        if at_goal and prepare_goal is not None:
            ticket = prepare_goal(context)
            if ticket is None:
                return 12
        if not save_screen_pair(tv, runner, visual, target, stage):
            return 3
        report["route_valid_screen_pairs"] += 1
        if not runner.app_window(tv) or not active():
            return 1
        native = confirmed_native(tv)
        if native is None or native["role"] != 1 or (center and not native["clickable"]):
            return 4
        if snapshot(tv, context) != (role, revision, inputs):
            return 5
        if not active():
            return 8
        if not fresh_native(runner, tv, visual, native):
            return 4
        report["route_confirmed_steps"] += 1
        report[f"route_step_{stage}"] = ("MENU", "LIBRARY", "NEW", "HOME", "RADIO", "SEARCH").index(
            role[1] if role[0] == "TAB" else role[0]) + 1
        if at_goal and complete_goal is not None:
            return complete_goal(context, ticket, role, revision, inputs, native, events)
        expected_inputs = len(inputs)
        if center:
            report["route_center_inputs"] = 1
        else:
            report["direction_inputs"] += 1
        # The only activation in this fixed plan requires exact confirmed native Search.
        key = "KEYCODE_DPAD_CENTER" if center else "KEYCODE_DPAD_RIGHT"
        bracket = visual.inject(tv, [key], False, [])[0]
        events.append(bracket)
        if center:
            return record_landing(tv, runner, visual, active, report, target, context, events)
        seen.add(role[1])
        previous_role = role
    return 6
