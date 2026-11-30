"""Read the active app's native control categories once without a directional-input protocol."""

import re


LIMITS = {
    "observed": 1, "complete": 1, "source": 19, "attempts": 3, "method": 2,
    "risk_mask": 2047, "risk_relation": 31, "risk_count": 256, "risk_enabled": 256,
    "risk_focusable": 256, "risk_clickable": 256, "risk_setprogress_enabled": 256,
}
RISK_FIELDS = {key for key in LIMITS if key.startswith("risk_")}
BASE_FIELDS = {"survey", "complete", "source", "attempts", "method"}
WIRE_LIMITS = {**LIMITS, "survey": 1, "risk_phase": 0, "risk_complete": 1}
RESULT = re.compile(rb"INSTRUMENTATION_RESULT: ([a-z_]+)=(0|[1-9][0-9]{0,3})")


def _blank():
    return dict.fromkeys(LIMITS, 0)


def parse_survey(raw):
    """Return bounded integers only. A malformed or interrupted protocol has no observations."""
    if not isinstance(raw, bytes) or len(raw) > 4096:
        return _blank()
    lines = [line for line in raw.splitlines() if line]
    if not lines or lines[-1] != b"INSTRUMENTATION_CODE: -1":
        return _blank()
    fields = {}
    for line in lines[:-1]:
        match = RESULT.fullmatch(line)
        if not match:
            return _blank()
        key = match[1].decode("ascii")
        value = int(match[2])
        if key not in WIRE_LIMITS or key in fields or value > WIRE_LIMITS[key]:
            return _blank()
        fields[key] = value
    source = fields.get("source", 0)
    if source not in {5, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19}:
        return _blank()
    keys = BASE_FIELDS | RISK_FIELDS | {"risk_phase", "risk_complete"} if source == 19 else BASE_FIELDS
    if fields.keys() != keys or fields["survey"] != 1 or fields["attempts"] == 0:
        return _blank()
    if source == 5 and (fields["complete"] != 1 or fields["method"] == 0):
        return _blank()
    if source != 5 and fields["method"] != 0:
        return _blank()
    if source == 19:
        mask, count, relation = (fields[k] for k in ("risk_mask", "risk_count", "risk_relation"))
        if not mask or not count or not relation or fields["complete"] != fields["risk_complete"]:
            return _blank()
        if (relation & 16 and relation != 16) or (not fields["complete"] and relation != 16):
            return _blank()
        if any(fields[k] > count for k in ("risk_enabled", "risk_focusable", "risk_clickable")):
            return _blank()
        adjusted = fields["risk_setprogress_enabled"]
        if adjusted > fields["risk_enabled"] or (adjusted and not mask & 1024):
            return _blank()
    return {key: 1 if key == "observed" else fields.get(key, 0) for key in LIMITS}


def read_only_hazard(tv):
    try:
        result = tv.adb("shell", "am", "instrument", "-w", "-r", "-e", "survey", "1",
                        "tv.applemusic.checks.focus/.FocusProbe", timeout=22, check=False)
        return parse_survey(result.stdout) if result.returncode == 0 else _blank()
    except Exception:
        # Errors from the device or transport may contain raw context; only return fixed numbers.
        return _blank()
