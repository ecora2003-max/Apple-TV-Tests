"""Estimate rendered scale from private image patches, independent of native box sizes."""

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

PATCH_RADIUS = 6


def gradients(frame):
    luminance = frame.astype(np.float32) @ np.array([.2126, .7152, .0722], dtype=np.float32)
    return np.stack(np.gradient(luminance), axis=-1)


def subpixel(left, center, right):
    curvature = left - 2 * center + right
    return float(np.clip(.5 * (left - right) / curvature, -.5, .5)) if curvature < 0 else 0.


def locate(source, target, x, y, search):
    r = PATCH_RADIUS
    limit = r + search
    height, width = source.shape[:2]
    if x - limit < 0 or y - limit < 0 or x + limit >= width or y + limit >= height:
        return None
    reference = source[y - r:y + r + 1, x - r:x + r + 1]
    reference = reference - reference.mean(axis=(0, 1))
    vectors = reference.reshape(-1, 2)
    eigenvalues = np.linalg.eigvalsh(vectors.T @ vectors)
    if np.mean(reference ** 2) < 9 or eigenvalues[0] < .12 * eigenvalues[1]:
        return None
    window = target[y - limit:y + limit + 1, x - limit:x + limit + 1]
    patches = sliding_window_view(window, (2 * r + 1, 2 * r + 1), axis=(0, 1)).transpose(0, 1, 3, 4, 2)
    patches = patches - patches.mean(axis=(2, 3), keepdims=True)
    direct = np.einsum('ijmnc,mnc->ij', patches, reference)
    norm = np.sqrt((patches ** 2).sum(axis=(2, 3, 4)) * (reference ** 2).sum())
    scores = direct / np.maximum(norm, 1e-7)
    row, col = np.unravel_index(scores.argmax(), scores.shape)
    best = scores[row, col]
    if best < .85 or min(row, col, 2 * search - row, 2 * search - col) <= 0:
        return None
    other = scores.copy()
    other[max(0, row - 2):row + 3, max(0, col - 2):col + 3] = -1
    if best - other.max() < .075:
        return None
    dx = subpixel(scores[row, col - 1], best, scores[row, col + 1])
    dy = subpixel(scores[row - 1, col], best, scores[row + 1, col])
    return np.array((x + col - search + dx, y + row - search + dy)), best


def fit(source, target):
    original_center, new_center = source.mean(axis=0), target.mean(axis=0)
    original, new = source - original_center, target - new_center
    scale = (original * new).sum() / (original ** 2).sum()
    return scale, new_center - scale * original_center


def estimate(before, after, bounds):
    """Return scale×1000 and patch agreement×1000, or None for indeterminate."""
    left, top, right, bottom = bounds
    width, height = right - left, bottom - top
    if width < 78 or height < 64 or width * height > before.shape[0] * before.shape[1] / 3:
        return None
    before_grad, after_grad = gradients(before), gradients(after)
    search = max(12, min(24, max(width, height) // 20 + 4))
    margin = max(18, min(width, height) // 9)
    stride = max(12, min(width, height) // 10)
    origins, matches, agreement = [], [], []
    for y in range(top + margin, bottom - margin, stride):
        for x in range(left + margin, right - margin, stride):
            match = locate(before_grad, after_grad, x, y, search)
            if match is None:
                continue
            point, score = match
            rounded = np.rint(point).astype(int)
            reverse = locate(after_grad, before_grad, *rounded, search)
            if reverse is None or np.linalg.norm(reverse[0] - rounded + point - (x, y)) > .65:
                continue
            origins.append((x, y))
            matches.append(point)
            agreement.append(score)
    if len(origins) < 12:
        return None
    positions, moved = np.asarray(origins), np.asarray(matches)
    best = np.zeros(len(positions), dtype=bool)
    separation = max(50, min(width, height) / 3)
    for i, point in enumerate(positions):
        for j in np.flatnonzero(np.linalg.norm(positions[:i] - point, axis=1) >= separation):
            old, new = positions[[i, j]], moved[[i, j]]
            scale, offset = fit(old, new)
            inliers = np.linalg.norm(moved - (scale * positions + offset), axis=1) <= .8
            if inliers.sum() > best.sum():
                best = inliers
    if best.sum() < 12 or best.mean() < .8:
        return None
    positions, moved = positions[best], moved[best]
    quadrants = ((positions[:, 0] > (left + right) / 2).astype(int) +
                 2 * (positions[:, 1] > (top + bottom) / 2))
    if min(np.bincount(quadrants, minlength=4)) < 2:
        return None
    scale, _ = fit(positions, moved)
    omitted = [fit(positions[quadrants != i], moved[quadrants != i])[0] for i in range(4)]
    if np.ptp(omitted) > .015 or not .88 <= scale <= 1.14:
        return None
    return round(1000 * scale), min(1000, round(1000 * np.median(np.asarray(agreement)[best])))
