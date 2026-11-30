"""Classify app crashes against private device-time markers. Never return raw log data."""
import json
import os
from pathlib import Path
import re

PACKAGE = "com.apple.android.music"
PHASES = ("before-install", "after-initial-launch", "before-force-stop",
          "before-cold-start", "after-cold-start", "after-inputs", "after-visual")
EXCEPTIONS = {
    "java.lang.NullPointerException", "java.lang.ClassCastException", "java.lang.VerifyError",
    "java.lang.NoSuchMethodError", "java.lang.NoSuchFieldError", "java.lang.NoClassDefFoundError",
    "java.lang.IllegalArgumentException", "java.lang.IllegalStateException",
    "java.lang.IndexOutOfBoundsException", "java.lang.ArrayIndexOutOfBoundsException",
    "java.lang.AbstractMethodError", "java.lang.IncompatibleClassChangeError",
    "java.lang.UnsatisfiedLinkError", "java.lang.OutOfMemoryError", "java.lang.RuntimeException",
    "java.lang.SecurityException", "java.lang.ClassNotFoundException", "java.lang.ExceptionInInitializerError",
    "java.util.concurrent.RejectedExecutionException", "java.util.concurrent.TimeoutException",
    "java.net.SocketTimeoutException", "java.net.UnknownHostException", "java.io.IOException",
    "android.os.DeadObjectException", "android.os.RemoteException", "android.view.InflateException",
    "android.content.res.Resources$NotFoundException", "android.content.ActivityNotFoundException",
    "android.app.RemoteServiceException", "android.app.ForegroundServiceStartNotAllowedException",
    "android.app.RemoteServiceException$ForegroundServiceDidNotStartInTimeException",
    "android.app.RemoteServiceException$BadForegroundServiceNotificationException",
    "android.view.WindowManager$BadTokenException", "android.os.NetworkOnMainThreadException",
    "android.database.sqlite.SQLiteException", "android.database.sqlite.SQLiteCantOpenDatabaseException",
    "android.media.MediaDrm$MediaDrmStateException", "android.media.UnsupportedSchemeException",
    "android.media.NotProvisionedException", "android.media.DeniedByServerException",
    "java.lang.NoSuchMethodException", "java.lang.IllegalAccessError", "java.lang.StackOverflowError",
    "java.util.ConcurrentModificationException", "kotlinx.coroutines.JobCancellationException",
    "kotlin.UninitializedPropertyAccessException", "kotlin.KotlinNullPointerException",
}
ENTRY = re.compile(r"^\s*(\d+)\.(\d+)\s+(?:\S+\s+)?(\d+)\s+(\d+)\s+[VDIWEFS]\s+([^:]+?)\s*:\s?(.*)$")
PROCESS = re.compile(r"^Process:\s*([\w.:]+),\s*PID:\s*(\d+)(?:\s|$)")
EVENT = re.compile(r"^\[\s*\d+\s*,\s*(\d+)\s*,\s*([\w.:]+)\s*(?:,|\])")
EXCEPTION = re.compile(r"^\s*(?:Caused by:\s*)?([\w.$]+(?:Exception|Error))(?::|\s*$)")
FRAME = re.compile(r"^\s*at\s+([\w.$]+)\.([\w$<>]+)\(([^():]*)(?::(\d+))?\)")


def mark(tv, name):
    target = os.environ.get("W17_CRASH_TIMELINE")
    if not target or name not in PHASES:
        return
    try:
        # Device wall time and process ID are private, used only to correlate the log stream.
        sample = tv.shell("date +%s%N; pidof com.apple.android.music || true", timeout=6).splitlines()
        if not sample or not re.fullmatch(r"\d{19}", sample[0]):
            return
        pids = [int(pid) for row in sample[1:] for pid in row.split() if pid.isdigit()]
        with Path(target).open("a", encoding="ascii") as stream:
            stream.write(json.dumps([name, int(sample[0]) // 1_000_000, pids]) + "\n")
    except Exception:
        # Missing optional timestamps are reported as unmapped. Keep the device test running.
        return


def app_kind(name):
    if name == PACKAGE:
        return "main"
    return "child" if name.startswith(PACKAGE + ":") else None


def exception_kind(name):
    if name in EXCEPTIONS:
        return name
    return owner(name)


def owner(symbol):
    if symbol.startswith("tv.applemusic.navigation."):
        return "companion"
    if symbol.startswith("com.apple."):
        return "apple"
    if symbol.startswith(("androidx.", "android.", "com.android.")):
        return "android"
    if symbol.startswith(("java.net.", "javax.net.", "okhttp3.", "org.chromium.net.")):
        return "network-library"
    if symbol.startswith(("java.", "javax.", "kotlin.", "kotlinx.", "dalvik.")):
        return "language-runtime"
    return "other"


def android_area(symbol, method):
    if symbol.startswith(("android.view.", "android.widget.", "androidx.recyclerview.")):
        if method in {"measure", "onMeasure", "layout", "onLayout", "setMeasuredDimension"}:
            return "view-measure-layout"
        if method in {"draw", "onDraw", "dispatchDraw", "drawChild"}:
            return "view-rendering"
        if method in {"dispatchKeyEvent", "requestFocus", "clearFocus", "focusSearch"}:
            return "view-input-focus"
        return "view-other"
    for prefix, kind in (("android.content.res.", "resources"), ("androidx.compose.", "compose"),
                         ("android.animation.", "animation"), ("android.graphics.", "graphics"),
                         ("android.app.", "activity-service"), ("android.os.", "framework-runtime"),
                         ("android.media.", "media")):
        if symbol.startswith(prefix):
            return kind
    return "framework-other" if owner(symbol) == "android" else "outside-framework"


def public_companion_sources(source):
    """Only symbols and lines in this pinned, public checkout can be reported."""
    index = {}
    for path in source.rglob("*.java"):
        lines = path.read_text(errors="replace").splitlines()
        package = next((line.strip()[8:-1] for line in lines if
                        re.fullmatch(r"package tv\.applemusic\.navigation(?:\.\w+)*;", line.strip())), None)
        if package:
            index[package + "." + path.stem] = (path.name, len(lines))
    return index


def summarize(log, marks, source):
    timeline = []
    if marks.is_file():
        for line in marks.read_text().splitlines():
            name, stamp, pids = json.loads(line)
            if name in PHASES and type(stamp) is int and isinstance(pids, list):
                timeline.append((stamp, name, pids))
    timeline.sort()
    starts = [row[0] for row in timeline if row[1] == "before-install"]
    start = starts[0] if starts else 0
    pids = {name: set(ids) for _, name, ids in timeline}
    rows = []
    with log.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            entry = ENTRY.match(line)
            if not entry:
                continue
            sec, frac, pid, _, tag, message = entry.groups()
            stamp = int(sec) * 1000 + int(frac[:3].ljust(3, "0"))
            if stamp >= start and tag.strip() in {"AndroidRuntime", "am_crash", "am_anr", "am_proc_died", "am_kill"}:
                rows.append((stamp, int(pid), tag.strip(), message))

    def phase(stamp):
        return next((name for time, name, _ in reversed(timeline) if time <= stamp), "unmapped")

    hits = []
    event_exceptions = []
    deaths = set()
    windows = []
    for i, (stamp, pid, tag, message) in enumerate(rows):
        if tag == "AndroidRuntime":
            match = PROCESS.match(message)
            if match and int(match[2]) == pid and app_kind(match[1]):
                hits.append((stamp, pid, app_kind(match[1]), "runtime-process"))
                windows.append((i, stamp, pid))
        elif (match := EVENT.match(message)) and (kind := app_kind(match[2])):
            target = int(match[1])
            if tag in {"am_crash", "am_anr"}:
                hits.append((stamp, target, kind, tag))
                if tag == "am_crash":
                    fields = message.split(",", 5)
                    if len(fields) >= 5:
                        event_exceptions.append(exception_kind(fields[4].strip().rstrip("]")))
            elif tag in {"am_proc_died", "am_kill"}:
                deaths.add((phase(stamp), kind, tag))

    def capped(vals):
        return sorted(set(vals))[:16]

    result = {"timeline_markers": len({name for _, name, _ in timeline}),
              "strict_crash_pids": min(8, len({pid for _, pid, _, sig in hits if sig != "am_anr"})),
              "signals": capped(signal for *_, signal in hits),
              "processes": capped(kind for _, _, kind, _ in hits),
              "phases": capped(phase(stamp) for stamp, *_ in hits),
              "death_events": capped(":".join(row) for row in deaths),
              "matched_initial_pid": any(pid in pids.get("after-initial-launch", set()) for _, pid, _, _ in hits),
              "matched_cold_pid": any(pid in pids.get("after-cold-start", set()) for _, pid, _, _ in hits),
              "matched_final_pid": any(pid in pids.get("after-visual", set()) for _, pid, _, _ in hits),
              "cold_pid_at_end": bool(pids["after-cold-start"] & pids["after-visual"])
              if pids.get("after-cold-start") and pids.get("after-visual") else None}
    names, roots, origins, areas, companion = [], [], [], [], []
    index = None
    for i, stamp, pid in windows:
        causes = []
        frame_origin = None
        frame_area = None
        for next_stamp, next_pid, tag, message in rows[i+1:]:
            if next_stamp > stamp + 3500:
                break
            if next_pid != pid or tag != "AndroidRuntime":
                continue
            if message.startswith(("FATAL EXCEPTION:", "Process:")):
                break
            problem = EXCEPTION.match(message)
            if problem:
                causes.append(exception_kind(problem[1]))
                frame_origin = None
                frame_area = None
                continue
            frame = FRAME.match(message)
            if not frame:
                continue
            klass, method, filename, number = frame.groups()
            if frame_origin is None:
                frame_origin = owner(klass)
                frame_area = android_area(klass, method)
            if owner(klass) == "companion":
                if index is None:
                    index = public_companion_sources(source)
                public_name = klass.split("$", 1)[0]
                known = index.get(public_name)
                if known:
                    lineno = int(number) if number and filename == known[0] and 1 <= int(number) <= known[1] else 0
                    companion.append(f"{public_name}:{lineno}")
        if causes:
            names.extend(causes)
            roots.append(causes[-1])
        if frame_origin:
            origins.append(frame_origin)
            areas.append(frame_area)
    result.update(exceptions=capped(names), event_exceptions=capped(event_exceptions), deepest_exceptions=capped(roots),
                  deepest_frame_family=capped(origins), deepest_frame_area=capped(areas),
                  public_companion_frames=capped(companion))
    return result
