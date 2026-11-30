"""Measure real captured pixels against native, private focus bounds."""

import bisect
import re


NS_MS = 1_000_000
W, H = 480, 270
MAX_FRAMES = 900
METRIC_LIMITS = {
    "pixel_comparable": 1,
    "focus_signal": 1,
    "focus_delta": 255,
    "outside_delta": 255,
    "target_motion": 1000,
    "target_size_change": 1000,
    "transition_frames": 1000,
    "transition_gap_ms": 3000,
    "transition_dense": 1,
    "rendered_target_scale": 1140,
    "rendered_target_score": 1000,
    "rendered_source_scale": 1140,
    "rendered_source_score": 1000,
}


def screen_size(raw):
    sizes = dict(re.findall(r"(?m)^(Physical|Override) size: ([0-9]{2,4}x[0-9]{2,4})$", raw))
    size = sizes.get("Override", sizes.get("Physical"))
    if not size:
        return None
    width, height = map(int, size.split("x"))
    if not 0 < width <= 4096 or not 0 < height <= 4096:
        return None
    return (width, height) if width * 9 == height * 16 else None


def region(packet, prefix, display, resolution=(W, H)):
    coords = tuple(packet.get(prefix + "_" + side) for side in ("left", "top", "right", "bottom"))
    if any(value is None for value in coords):
        return None
    x0, y0, x1, y1 = coords
    dw, dh = display
    if not (0 <= x0 < x1 <= dw and 0 <= y0 < y1 <= dh):
        return None
    width, height = resolution
    return round(x0 * width / dw), round(y0 * height / dh), round(x1 * width / dw), round(y1 * height / dh)


def union(a, b):
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def size(rect):
    return rect[2] - rect[0], rect[3] - rect[1]


def translation(before, after):
    return max(abs(before[0] + before[2] - after[0] - after[2]) / (2 * W),
               abs(before[1] + before[3] - after[1] - after[3]) / (2 * H))


def area_change(before, after):
    first, second = size(before), size(after)
    return max(abs(a - b) / max(a, b, 1) for a, b in zip(first, second))


def compare_pixels(before, after, regions):
    import numpy as np

    src_before, src_after, dest_before, dest_after = regions
    if dest_before is not None and dest_after is not None:
        yield "target_motion", round(1000 * translation(dest_before, dest_after))
        yield "target_size_change", round(1000 * area_change(dest_before, dest_after))
    if any(rect is None for rect in regions):
        return
    if any(translation(a, b) > 0.01 or area_change(a, b) > 0.15
           for a, b in ((src_before, src_after), (dest_before, dest_after))):
        return
    source = union(src_before, src_after)
    target = union(dest_before, dest_after)
    if max(source[0], target[0]) < min(source[2], target[2]) and max(source[1], target[1]) < min(source[3], target[3]):
        return
    for roi in (source, target):
        width, height = size(roi)
        if width < 6 or height < 6 or width * height > W * H / 3:
            return
    # RGB max-channel distance detects a gray fill and a chromatic one. Keep only
    # the 90th percentile over each exact native item, never its location or image.
    delta = np.max(np.abs(after.astype(np.int16) - before.astype(np.int16)), axis=2)
    remaining = np.ones((H, W), dtype=bool)
    changes = []
    for x0, y0, x1, y1 in (source, target):
        changes.append(round(float(np.percentile(delta[y0:y1, x0:x1], 90))))
        remaining[max(0, y0 - 3):min(H, y1 + 3), max(0, x0 - 3):min(W, x1 + 3)] = False
    background = round(float(np.percentile(delta[remaining], 90)))
    foreground = min(changes)
    yield "pixel_comparable", 1
    yield "focus_delta", foreground
    yield "outside_delta", background
    # This is a localized visual signal, not a contrast or viewing-distance pass.
    yield "focus_signal", int(foreground >= 12 and foreground >= background + 8)


def analyze_focus(video, command, times, display_raw, steps, report):
    import numpy as np

    display = screen_size(display_raw)
    if display is None or not 0 < len(times) <= MAX_FRAMES:
        return
    pixels = command([
        "ffmpeg", "-nostdin", "-v", "error", "-threads", "1", "-i", str(video), "-map", "0:v:0",
        "-vf", f"scale={W}:{H}:flags=area", "-vsync", "0", "-threads", "1",
        "-frames:v", str(MAX_FRAMES + 1), "-pix_fmt", "rgb24", "-an", "-f", "rawvideo", "pipe:1"
    ], timeout=100).stdout
    if len(pixels) != len(times) * W * H * 3:
        return
    frames = np.frombuffer(pixels, dtype="uint8").reshape(len(times), H, W, 3)
    scale_steps = []
    regions = ("source_before", "source_after", "target_before", "target_after")
    for direction, (lo, hi), packet in steps:
        begin = bisect.bisect_left(times, lo) - 1
        end = bisect.bisect_right(times, min(packet["after_ns"], hi + 1500 * NS_MS)) - 1
        if begin < 0 or end <= begin:
            continue
        if lo - times[begin] > 1500 * NS_MS or times[end] - hi < 250 * NS_MS:
            continue
        gaps = [(b - a) // NS_MS for a, b in zip(times[begin:end], times[begin + 1:end + 1])]
        report[direction + "_transition_frames"] = end - begin + 1
        report[direction + "_transition_gap_ms"] = min(3000, max(gaps))
        report[direction + "_transition_dense"] = int(max(gaps) <= 140 and end - begin >= 3)
        if packet["end"] == 2:
            bounds = [region(packet, name, display) for name in regions]
            for name, value in compare_pixels(frames[begin], frames[end], bounds):
                report[direction + "_" + name] = value
            if (report.get(direction + "_pixel_comparable") and report.get(direction + "_outside_delta", 255) <= 8 and
                    begin > 0 and end > begin + 2 and lo - times[begin - 1] <= 1500 * NS_MS and
                    times[end - 1] - hi >= 250 * NS_MS and
                    endpoint_stable(frames, begin, end, bounds)):
                scale_steps.append((direction, begin, end, packet))
    if scale_steps:
        rendered_scale(video, command, display, regions, scale_steps, report)


def endpoint_stable(frames, begin, end, bounds):
    import numpy as np

    for index, selected in ((begin, (bounds[0], bounds[2])), (end, (bounds[1], bounds[3]))):
        for x0, y0, x1, y1 in selected:
            current = frames[index, y0:y1, x0:x1].astype(np.int16)
            previous = frames[index - 1, y0:y1, x0:x1].astype(np.int16)
            if np.percentile(np.max(np.abs(current - previous), axis=2), 90) > 8:
                return False
    return True


def rendered_scale(video, command, display, regions, steps, report):
    import numpy as np

    width, height = report.get("frame_width", 0), report.get("frame_height", 0)
    if width <= 0 or height <= 0 or width * height > 1920 * 1080 or width * 9 != height * 16:
        return
    positions = sorted({index for _, first, last, _ in steps for index in (first, last)})
    selector = "+".join(f"eq(n\\,{index})" for index in positions)
    pixels = command([
        "ffmpeg", "-nostdin", "-v", "error", "-threads", "1", "-i", str(video), "-map", "0:v:0",
        "-vf", "select=" + selector, "-vsync", "0", "-threads", "1",
        "-frames:v", str(len(positions)), "-pix_fmt", "rgb24", "-an", "-f", "rawvideo", "pipe:1"
    ], timeout=45).stdout
    if len(pixels) != len(positions) * width * height * 3:
        return
    frames = dict(zip(positions, np.frombuffer(pixels, dtype="uint8").reshape(len(positions), height, width, 3)))
    for direction, first, last, packet in steps:
        boxes = [region(packet, name, display, (width, height)) for name in regions]
        for role, (scale, score) in local_scales(frames[first], frames[last], boxes).items():
            report[f"{direction}_rendered_{role}_scale"] = scale
            report[f"{direction}_rendered_{role}_score"] = score


def local_scales(before, after, boxes):
    from scale_estimator import estimate

    scales = {role: estimate(before, after, bounds)
              for role, bounds in (("source", boxes[0]), ("target", boxes[2]))}
    source, target = scales["source"], scales["target"]
    # A matching non-neutral scale for both independent regions could be a scene transform.
    if source and target and abs(source[0] - target[0]) <= 15 and abs(source[0] - 1000) > 15:
        return {}
    return {role: fitted for role, fitted in scales.items() if fitted}


def screenshot_metrics(command, private, display_raw, capture, report):
    import numpy as np

    display = screen_size(display_raw)
    if display is None:
        return
    paths = []
    records = capture["pre"] + capture["post"]
    for index, (_, _, data) in enumerate(records):
        if data[12:16] != b"IHDR":
            return
        dims = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        if dims != display or dims[0] * dims[1] > 1920 * 1080:
            return
        path = private / f"endpoint-{index}.png"
        path.write_bytes(data)
        paths.append(path)

    def decode(path, resolution):
        width, height = resolution
        pixels = command([
            "ffmpeg", "-nostdin", "-v", "error", "-threads", "1", "-i", str(path),
            "-vf", f"scale={width}:{height}:flags=area", "-frames:v", "1", "-threads", "1",
            "-pix_fmt", "rgb24", "-an", "-f", "rawvideo", "pipe:1"
        ], timeout=20).stdout
        return np.frombuffer(pixels, dtype="uint8").reshape(height, width, 3)

    frames = np.stack([decode(path, (W, H)) for path in paths])
    report["right_capture_valid"] = 1
    general = np.max(np.abs(frames[3].astype(np.int16) - frames[1].astype(np.int16)), axis=2)
    report["right_screens_changed"] = int(np.mean(general >= 12) >= .01)
    packet = capture["packet"]
    if packet["end"] != 2:
        return
    regions = ("source_before", "source_after", "target_before", "target_after")
    boxes = [region(packet, name, display) for name in regions]
    metrics = dict(compare_pixels(frames[1], frames[3], boxes))
    if not metrics.get("pixel_comparable") or not endpoint_stable(frames, 1, 3, boxes):
        return
    report["right_screen_comparable"] = 1
    for name in ("focus_delta", "outside_delta", "focus_signal"):
        report["right_screen_" + name] = metrics[name]
    if metrics["outside_delta"] <= 8:
        boxes = [region(packet, name, display, display) for name in regions]
        for role, (scale, _) in local_scales(decode(paths[1], display), decode(paths[3], display), boxes).items():
            report[f"right_screen_{role}_scale"] = scale
