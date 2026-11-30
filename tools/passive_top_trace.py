"""Reduce passive toolbar diagnostics to fixed roles and booleans from one actual PID."""

import json

from crash_summary import ENTRY


CONTROLS = {"NONE", "MENU", "TAB", "LEADING", "TRAILING", "OVERFLOW"}
TABS = {"NONE", "LIBRARY", "NEW", "HOME", "RADIO", "SEARCH", "OTHER"}
ORDINALS = {"NONE", "FIRST", "SECOND", "THIRD", "FOURTH", "FIFTH"}
FLAGS = {
    "BIND": ("nativeFocused", "boundsAvailable"),
    "FOCUS": ("nativeFocused",),
    "DRAW": ("nativeFocused", "boundsAvailable", "attempted", "succeeded"),
}
MARKERS = ("before-cold-start", "after-cold-start", "after-inputs", "after-visual")
MAX_EVENTS = 512


def capture_window(markers):
    marks = {}
    for row in markers.read_text(encoding="ascii").splitlines():
        phase, stamp, pids = json.loads(row)
        if phase in MARKERS:
            if phase in marks or type(stamp) is not int or not isinstance(pids, list):
                return None
            marks[phase] = stamp, pids
    if set(marks) != set(MARKERS):
        return None
    times = [marks[phase][0] for phase in MARKERS]
    pids = [marks[phase][1] for phase in MARKERS[1:]]
    if not times[0] < times[1] <= times[2] <= times[3] or times[2] - times[0] > 120_000:
        return None
    if any(len(row) != 1 or type(row[0]) is not int or row[0] <= 0 or row != pids[0] for row in pids):
        return None
    return times[0], times[2], pids[0][0]


def parse_event(message):
    columns = message.split(" ")
    event = columns[0].removeprefix("event=")
    if event not in FLAGS or columns[0] != "event=" + event:
        return None
    names = ("control", "controlTab", "controlOrdinal") + FLAGS[event]
    if len(columns) != len(names) + 1:
        return None
    values = []
    for name, field in zip(names, columns[1:]):
        prefix = name + "="
        if not field.startswith(prefix):
            return None
        values.append(field[len(prefix):])
    control, tab, ordinal, *states = values
    if control not in CONTROLS or tab not in TABS or ordinal not in ORDINALS:
        return None
    if (control == "TAB") != (tab != "NONE") or (control != "TAB" and ordinal != "NONE"):
        return None
    if any(state not in ("true", "false") for state in states):
        return None
    return event, (control, tab, ordinal), dict(zip(FLAGS[event], (state == "true" for state in states)))


def summary(log, markers):
    result = {
        "pid_window_verified": False, "overflow": False, "malformed": 0, "unexpected_input": 0,
        "bind_events": 0, "focus_events": 0, "draw_events": 0, "focused_binding": None,
        "focused_callback": None, "focused_draw": None,
    }
    window = capture_window(markers)
    if window is None:
        return result
    start, end, pid = window
    result["pid_window_verified"] = True
    state = {event: {} for event in FLAGS}
    observed = 0
    with log.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            match = ENTRY.match(line)
            if not match:
                continue
            sec, frac, actor, _, tag, message = match.groups()
            stamp = int(sec) * 1000 + int(frac[:3].ljust(3, "0"))
            if int(actor) != pid or tag.strip() != "TVTopNavTrace" or not start <= stamp <= end:
                continue
            if observed == MAX_EVENTS:
                result["overflow"] = True
                break
            observed += 1
            if message.startswith("event=INPUT "):
                result["unexpected_input"] += 1
                continue
            parsed = parse_event(message)
            if parsed is None:
                result["malformed"] += 1
                continue
            event, role, flags = parsed
            result[event.lower() + "_events"] += 1
            if event == "BIND":
                # A BIND message is one snapshot of the whole toolbar, including no focus.
                state[event].clear()
            state[event][role] = flags

    if result["overflow"] or result["unexpected_input"] or result["malformed"]:
        return result
    for event, key in (("BIND", "focused_binding"), ("FOCUS", "focused_callback"), ("DRAW", "focused_draw")):
        active = [(role, flags) for role, flags in state[event].items() if flags["nativeFocused"]]
        if len(active) == 1 and active[0][0][0] != "NONE":
            (control, tab, ordinal), flags = active[0]
            result[key] = {"control": control, "tab": tab, "ordinal": ordinal, **flags}
    return result
