#!/usr/bin/env python3
"""
Film Frame Crop - detection helper for the Lightroom Classic plugin.

Lightroom renders each selected photo to a small, uncropped JPEG. This script
finds the exposed frame in each JPEG and writes Lightroom crop values
(CropLeft, CropTop, CropRight, CropBottom, CropAngle) to a result file, which
the plugin then applies.

Usage:
    python3 detect_crop.py --check
    python3 detect_crop.py --job JOB.txt --out RESULT.txt [options]

Job file: one line per image, tab separated:
    <id> <TAB> <path to rendered JPEG> <TAB> <Lightroom orientation code, e.g. AB>
At most one line may be a reference, a photo cropped by hand for the others to
follow; it adds two fields:
    ... <TAB> ref <TAB> <CropLeft>,<CropTop>,<CropRight>,<CropBottom>,<CropAngle>

Result file: one line per image, tab separated:
    <id> <TAB> ok <TAB> left <TAB> top <TAB> right <TAB> bottom <TAB> angle <TAB> note
    <id> <TAB> fail <TAB> <reason>
    <id> <TAB> ref <TAB> <note>          (the reference: left as it is)

Requires: numpy, opencv-python  (python3 -m pip install numpy opencv-python)
"""

import argparse
import math
import os
import sys
import traceback
from typing import NamedTuple

import cv2
import numpy as np

WORK_LONG_EDGE = 1200  # analysis resolution (pixels, long edge)

STANDARD_RATIOS = {
    "3:2": 3 / 2,
    "4:3": 4 / 3,
    "1:1": 1.0,
    "7:6": 7 / 6,
    "5:4": 5 / 4,
    "16:9": 16 / 9,
    "65:24": 65 / 24,
}
AUTO_SNAP_TOLERANCE = 0.03  # snap to a standard ratio if within 3 %


# --------------------------------------------------------------------------
# Image input / output
# --------------------------------------------------------------------------


def read_image(path):
    # np.fromfile + imdecode copes with non-ASCII paths on Windows.
    data = np.fromfile(path, dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("could not read rendered image")
    return img


def write_image(path, img):
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 88])
    if ok:
        buf.tofile(path)


# --------------------------------------------------------------------------
# Geometry helpers
#
# A frame is described as (cx, cy, w, h, theta):
#   centre (cx, cy) in pixels, width w along u = (cos t, sin t),
#   height h along v = (-sin t, cos t), theta in degrees.
# Image y points down, so a positive theta is a clockwise tilt on screen.
# --------------------------------------------------------------------------


def axes(theta):
    t = math.radians(theta)
    return np.array([math.cos(t), math.sin(t)]), np.array([-math.sin(t), math.cos(t)])


def rect_corners(rect):
    """Corners in order: top-left, top-right, bottom-right, bottom-left (as seen when straightened)."""
    cx, cy, w, h, theta = rect
    u, v = axes(theta)
    c = np.array([cx, cy])
    return np.array(
        [
            c - u * w / 2 - v * h / 2,
            c + u * w / 2 - v * h / 2,
            c + u * w / 2 + v * h / 2,
            c - u * w / 2 + v * h / 2,
        ]
    )


# --------------------------------------------------------------------------
# Lightroom orientation
#
# Lightroom names orientations with two letters. A, B, C, D are the displayed
# corner positions (top-left, top-right, bottom-right, bottom-left), and the
# code says where the stored image's top-left and top-right corners end up.
# AB = normal, BC = 90 deg CW, CD = 180, DA = 90 deg CCW, BA/DC/AD/CB = mirrored.
# --------------------------------------------------------------------------

_POS = {"A": (0.0, 0.0), "B": (1.0, 0.0), "C": (1.0, 1.0), "D": (0.0, 1.0)}
_NEIGHBOURS = {"A": "BD", "B": "AC", "C": "BD", "D": "CA"}


def orientation_affine(code):
    code = (code or "AB").strip().upper()
    if len(code) != 2 or code[0] not in _POS or code[1] not in _NEIGHBOURS[code[0]]:
        code = "AB"
    p0 = np.array(_POS[code[0]])
    p1 = np.array(_POS[code[1]])
    other = next(c for c in _NEIGHBOURS[code[0]] if c != code[1])
    p2 = np.array(_POS[other])
    # displayed = p0 + s * (p1 - p0) + t * (p2 - p0), (s, t) = stored normalised coords
    return np.column_stack([p1 - p0, p2 - p0]), p0


def stored_to_displayed(pt, code):
    A, p0 = orientation_affine(code)
    return p0 + A @ np.asarray(pt, dtype=float)


def displayed_to_stored(pt, code):
    A, p0 = orientation_affine(code)
    return np.linalg.solve(A, np.asarray(pt, dtype=float) - p0)


def rect_to_lightroom(rect, width, height, orientation, flip_angle=False):
    """
    Lightroom stores a crop as two opposite corners of the (possibly tilted) crop
    rectangle, normalised to the stored, un-oriented image, plus CropAngle: the
    clockwise tilt of the crop in the displayed frame. Opposite corners and an
    angle define the rectangle uniquely.
    """
    corners = rect_corners(rect)
    stored = [displayed_to_stored((x / width, y / height), orientation) for x, y in corners]
    sums = [p[0] + p[1] for p in stored]
    i = int(np.argmin(sums))
    tl, br = stored[i], stored[(i + 2) % 4]
    angle = rect[4]
    if flip_angle:
        angle = -angle
    clamp = lambda x: float(min(1.0, max(0.0, x)))
    return clamp(tl[0]), clamp(tl[1]), clamp(br[0]), clamp(br[1]), float(angle)


def lightroom_to_rect(left, top, right, bottom, angle, width, height, orientation):
    """Inverse of rect_to_lightroom, following the same model (used for testing)."""
    p1 = stored_to_displayed((left, top), orientation) * [width, height]
    p2 = stored_to_displayed((right, bottom), orientation) * [width, height]
    u, v = axes(angle)
    d = p2 - p1
    w, h = d @ u, d @ v
    c = (p1 + p2) / 2
    return (float(c[0]), float(c[1]), float(abs(w)), float(abs(h)), float(angle))


# --------------------------------------------------------------------------
# Frame geometry
# --------------------------------------------------------------------------


def _edges(rect):
    """Positions of the four edges along the frame's own axes (independent of its centre)."""
    cx, cy, w, h, theta = rect
    u, v = axes(theta)
    pu = cx * u[0] + cy * u[1]
    pv = cx * v[0] + cy * v[1]
    return [pu - w / 2, pu + w / 2, pv - h / 2, pv + h / 2]


def _from_edges(e, theta):
    u, v = axes(theta)
    pu, pv = (e[0] + e[1]) / 2, (e[2] + e[3]) / 2
    c = pu * np.asarray(u) + pv * np.asarray(v)
    return (float(c[0]), float(c[1]), float(e[1] - e[0]), float(e[3] - e[2]), theta)


# --------------------------------------------------------------------------
# Frame detection
# --------------------------------------------------------------------------


class Edge(NamedTuple):
    # Signed perpendicular distance from the scan centre, and the tilt of
    # the edge. For horizontal edges work on a quarter-turned view.
    distance: float
    angle: float
    support: float
    polarity: float
    activity: float
    outside: float
    colour: np.ndarray
    inside_colour: np.ndarray


def _peaks(view, sensitivity):
    """Sample many scanlines. Return subpixel centres of distinct colour steps."""
    h, w = view.shape[:2]
    rows = np.unique(np.linspace(2, h - 3, min(h - 4, 144)).astype(int))
    strips = view[rows]
    # The norm sees colour changes even when luminance barely changes.
    diff = strips[:, 2:] - strips[:, :-2]
    grad = np.sqrt((diff * diff).mean(axis=2))
    peak = grad[:, 1:-1]
    y, x = np.where((peak >= 1.6 / sensitivity) & (peak >= grad[:, :-2]) & (peak > grad[:, 2:]))
    left, middle, right = grad[y, x], peak[y, x], grad[y, x + 2]
    offset = 0.5 * (right - left) / (2 * middle - left - right + 1.0e-6)
    # Pixel centres are 0.5, 1.5, ... and the difference spans two pixels.
    return (
        x + 2.5 + offset - w / 2,
        rows[y] + 0.5 - h / 2,
        np.clip(middle * sensitivity / 9.0, 0.45, 1.0),
        diff[y, x + 1].sum(axis=1) > 0,
        len(rows),
    )


def _lines(view, sensitivity, search_angle):
    """Vote for parallel steps, then robustly fit each line to its inliers."""
    h, w = view.shape[:2]
    x, y, weights, sign, n = _peaks(view, sensitivity)
    # Opposite contrast transitions at a thin rebate must not merge.
    for keep in (sign, ~sign):
        yield from _vote(x[keep], y[keep], weights[keep], n, h, w, search_angle)


def _vote(x, y, weights, n, h, w, search_angle):
    if len(x) < n * 0.1:
        return
    radius = math.ceil(math.hypot(w, h) / 2) + 3
    # A true edge contributes votes on many *different* rows. Saturating
    # the weights prevents a black holder from drowning out faint film.
    step = math.degrees(math.atan2(3.0, h))
    count = max(1, math.ceil(search_angle / step))
    angles = np.linspace(-search_angle, search_angle, 2 * count + 1)
    votes = np.empty((len(angles), 2 * radius + 1), np.float32)
    for i, a in enumerate(np.radians(angles)):
        d = np.rint(x * np.cos(a) + y * np.sin(a)).astype(np.int32) + radius
        votes[i] = np.bincount(d, weights, minlength=votes.shape[1])
    votes = cv2.GaussianBlur(votes, (7, 1), 1.1)
    best = votes.max(axis=0)
    maxima = cv2.dilate(best[None, :], np.ones((1, 7), np.uint8))[0]
    indices = np.flatnonzero((best == maxima) & (best > n * 0.034))
    indices = indices[np.argsort(-best[indices])]
    # Keep several alternative lines on both sides, including the holder.
    for k in indices[:18]:
        d = k - radius
        if not 0.055 * w < abs(d) <= 0.52 * w:
            continue
        a = math.radians(angles[votes[:, k].argmax()])
        for tol in (2.1, 1.6, 1.3):
            c, s = math.cos(a), math.sin(a)
            keep = np.abs(x * c + y * s - d) < tol
            if keep.sum() < 0.12 * n:
                break
            xx, yy, wt = x[keep], y[keep], weights[keep]
            mx, my = np.average(xx, weights=wt), np.average(yy, weights=wt)
            denom = np.sum(wt * (yy - my) ** 2)
            if denom < 1:
                break
            a = math.atan(-np.sum(wt * (xx - mx) * (yy - my)) / denom)
            d = mx * math.cos(a) + my * math.sin(a)
        else:
            if abs(math.degrees(a)) <= search_angle + 0.5:
                yield float(d), float(a), float(min(1.0, wt.sum() / n))


def _measure(view, d, a, support, sensitivity):
    """Check that the line separates smooth rebate from picture detail."""
    h, w = view.shape[:2]
    c, s = math.cos(a), math.sin(a)
    along = np.linspace(-0.4 * h, 0.4 * h, 121, dtype=np.float32)[:, None]
    across = d - math.copysign(1.0, d) * np.array([-5, -3, -1.5, 1.5, 3, 5, 9], np.float32)
    X = w / 2 - 0.5 + across * c - along * s
    Y = h / 2 - 0.5 + across * s + along * c
    stripe = cv2.remap(view, X, Y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    outer, before, lo, hi, after, inside, deep = stripe.transpose(1, 0, 2)

    def norm(arr):
        return np.sqrt(np.mean(arr * arr, axis=1))

    # A step should be sharper than local fluctuations on the base.
    jump = norm(before - after)
    signal = norm(hi - lo)
    noise = norm(outer - before)
    floor = 1.6 / sensitivity
    clear = np.minimum(1.0, signal / (floor + 1.5 * noise))
    clear *= np.minimum(1.0, signal / (0.5 * jump + 0.1))
    use = (X[:, 1] >= 0) & (X[:, 1] <= w - 1) & (Y[:, 1] >= 0) & (Y[:, 1] <= h - 1)
    # A thin scratch returns to the same colour almost immediately.
    clear *= np.clip((norm(before - inside) + norm(before - deep) + 1.0) / (jump + 1.0), 0.1, 1.0)
    clear[~use] = 0.0
    if clear.mean() < 0.14:
        return None

    # Compare variation *along* the line on both sides. A second difference
    # cancels illumination gradients. Flat-to-flat edges tend to be holder
    # boundaries, scratches or the edges of a light table.
    def variation(samples):
        return norm(samples[12:] + samples[:-12] - 2 * samples[6:-6]) * 0.5

    outside = variation(before)
    detail = (variation(after) + variation(inside) + variation(deep)) / 3.0
    activity = np.clip((detail - outside) / (5.0 + outside), 0.0, 1.0)
    core = clear[6:-6]
    active = np.sum(activity * core) / max(1.0, core.sum())
    busy = np.sum(np.clip((outside - 1.0) / 6.0, 0.0, 1.0) * core) / max(1.0, core.sum())
    strong = clear > 0.5 * clear.max()
    colour = np.median(before[strong], axis=0)
    inner = np.median(after[strong], axis=0)
    # A shaded rebate can be as dark as the image in one or two
    # channels. Use the channel with the most consistent colour change
    # when the overall intensity step is weak.
    delta = before - after
    direction = np.sign(delta.mean(axis=1))
    median = np.median(delta[strong], axis=0)
    channel = np.argmax(abs(median))
    if abs(median[channel]) > max(10.0, 2 * abs(median.mean())):
        direction = 0.3 * direction + 0.7 * np.sign(delta[:, channel])
    polarity = np.average(direction, weights=clear)
    return Edge(
        d, math.degrees(a), (0.6 * clear.mean() + 0.4 * support), polarity, active, busy, colour, inner
    )


def _behind_rebate(edge, side, width):
    # A second step *inside* the first one with clear film between them
    # usually means the outer step is the holder or a neighbouring frame.
    for inner in side:
        gap = abs(edge.distance) - abs(inner.distance)
        if not (4.0 < gap < 0.13 * width and abs(edge.angle - inner.angle) < 2.5):
            continue
        if inner.support < 0.28 or abs(inner.polarity) < 0.68 or inner.outside > 0.47:
            continue
        # Do not let a gentle fall-off inside the picture disqualify an
        # otherwise distinct exposure edge.
        contrast = np.max(np.abs(inner.inside_colour - inner.colour))
        if contrast < 3.0:
            continue
        # The holder is usually darker than negative film, or brighter
        # than a slide. With matching step directions require evidence of
        # a mount or a scratch, to protect real flat skies and horizons.
        same = edge.polarity * inner.polarity > 0
        extreme = edge.colour.min() > 190 or edge.colour.max() < 50
        scratch = gap < 0.035 * width and np.max(np.abs(inner.colour - edge.colour)) < 8
        if not (extreme or scratch):
            # Two transitions within the scene may enclose a smooth patch.
            # Only count it as a rebate if the inner step is sustained,
            # with a return to a comparable picture level.
            if same or inner.support < 0.5 * edge.support:
                continue
            if (edge.colour - inner.inside_colour).mean() * edge.polarity > 4:
                continue
            if inner.activity < 0.3 and contrast < 0.25 * np.max(abs(edge.inside_colour - edge.colour)):
                continue
        if same and inner.support < 0.42:
            continue
        if (
            scratch
            or np.max(np.abs(inner.colour - edge.inside_colour)) < 32
            or (extreme and inner.activity > 0.25)
        ):
            return True
    return False


MIN_EDGE_SCORE = 0.085
CONFIDENT_EDGE_SCORE = 0.18


def _score(edge, negative):
    """Reward sustained, consistently signed steps with quieter film outside."""
    signed = edge.polarity if negative else -edge.polarity
    score = edge.support * (0.55 + edge.activity) * (1.0 - 0.9 * edge.outside)
    return float(score * max(0.0, signed) ** 3)


def _alignment(edge, angle):
    # Half weight at a 0.55 degree mismatch, allowing for bowed film.
    return 1.0 / (1.0 + ((edge.angle - angle) / 0.55) ** 2)


def _consensus_angle(chosen, scores):
    return float(np.average([e.angle if e else 0.0 for e in chosen], weights=scores))


def _choose(sides, film):
    """Choose one common tilt and film polarity, letting each side vote once."""
    best = None
    modes = ("negative", "positive") if film == "auto" else (film,)
    for mode in modes:
        candidates = []
        for side in sides:
            scored = [(_score(e, mode == "negative"), e) for e in side]
            candidates.append([(s, e) for s, e in scored if s >= MIN_EDGE_SCORE])
        for anchor in (e.angle for side in candidates for _, e in side):
            chosen, scores = [], []
            for side in candidates:
                votes = ((s * _alignment(e, anchor), e) for s, e in side)
                score, edge = max(votes, key=lambda pair: pair[0], default=(0.0, None))
                chosen.append(edge if score >= MIN_EDGE_SCORE else None)
                scores.append(score if score >= MIN_EDGE_SCORE else 0.0)
            value = sum(scores) * (1.0 + 0.15 * sum(s > 0 for s in scores))
            if best is None or value > best[0]:
                best = (value, mode, chosen, scores)

    if best is None or sum(s > 0 for s in best[3]) < 3:
        return best
    # Break close decisions using the film colour on the other sides.
    # Illumination can vary widely, so never require a global match.
    _, mode, chosen, scores = best
    angle = _consensus_angle(chosen, scores)
    base = np.median([e.colour for e in chosen if e], axis=0)

    def rank(edge):
        match = 1.0 / (1.0 + np.mean(abs(edge.colour - base)) / 18.0)
        return _score(edge, mode == "negative") * _alignment(edge, angle) * (1.0 + 0.7 * match)

    for i, side in enumerate(sides):
        if chosen[i] is not None:
            preferred = max(side, key=rank)
            # If the exposure begins with a nearly uniform sky, a later
            # horizon can be stronger. Prefer an equally well-supported
            # outer step when its film side is closer to clear film.
            polarity = 1 if mode == "negative" else -1
            outer = [
                e
                for e in side
                if abs(e.distance) > abs(preferred.distance) + 4
                and e.support >= 0.9 * preferred.support
                and e.outside < 0.15
                and polarity * e.polarity > 0.92
                and abs(e.angle - angle) < 0.25
                and polarity * (e.colour - preferred.colour).mean() > 3.0
                and np.mean(abs(e.colour - base)) < 14.0
                and rank(e) >= 0.65 * rank(preferred)
            ]
            if outer:
                preferred = max(outer, key=rank)
            score = _score(preferred, mode == "negative")
            if score >= MIN_EDGE_SCORE:
                chosen[i] = preferred
                scores[i] = score
    return best


def _colour_edge(candidates, theta):
    """Allow a colour boundary of ambiguous brightness as a fourth side.

    Under uneven backlighting the clear strip can be brighter than the
    exposure in one channel and darker in another. Require support for
    the angle already measured from the three other sides.
    """
    eligible = []
    for edge in candidates:
        delta = edge.colour - edge.inside_colour
        if (
            delta.min() < -8
            and delta.max() > 8
            and edge.support >= 0.55
            and abs(edge.angle - theta) < 0.4
            and edge.outside < 0.7
        ):
            eligible.append(edge)
    if eligible:
        return max(eligible, key=lambda e: e.support * _alignment(e, theta)).distance
    return None


def _weak_edge(view, side, chosen, theta, base, negative, sensitivity):
    """Rescue a faint side once three stronger sides establish the geometry.

    Average across the known span, excluding corners. The film can have a
    gradient, so test the *local* step against fluctuations outside it.
    """
    h, w = view.shape[:2]
    lo, hi = (e.distance for e in (chosen[2:4] if side < 2 else chosen[:2]))
    if side >= 2:
        lo, hi = -hi, -lo
    c, s = math.cos(theta), math.sin(theta)
    sign = -1 if side % 2 == 0 else 1
    along = np.linspace(lo * 0.86 + hi * 0.14, hi * 0.86 + lo * 0.14, 128, dtype=np.float32)[:, None]
    across = sign * np.arange(w // 2, int(w * 0.11), -1, dtype=np.float32)
    X = w / 2 - 0.5 + across * c - along * s
    Y = h / 2 - 0.5 + across * s + along * c
    valid = (X >= 0) & (X <= w - 1) & (Y >= 0) & (Y <= h - 1)
    stripe = cv2.remap(view, X, Y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    mean = stripe.mean(axis=0)
    # The sign of this step reverses on slides.
    lum = mean.mean(axis=1)
    step = (lum[:-4] - lum[4:]) * (1 if negative else -1)
    picks = (
        np.flatnonzero(
            (step[1:-1] >= 0.95 / sensitivity) & (step[1:-1] > step[:-2]) & (step[1:-1] >= step[2:])
        )
        + 1
    )
    for j in picks:
        i = j + 2
        if i < 6 or not valid[:, i - 4].all():
            continue
        band = mean[i - 5 : i - 2]
        if np.max(np.abs(band.mean(axis=0) - base)) > 42:
            continue
        noise = np.ptp(band.mean(axis=1))
        if step[j] < 2.0 * noise:
            continue
        # Reject changes confined to a few objects inside the image.
        jump = (stripe[:, i - 2] - stripe[:, i + 2]).mean(axis=1)
        if np.mean(jump * (1 if negative else -1) > 0.0) > 0.68:
            return float(across[i])
    return None


def _reaches_border(view):
    """Does picture detail extend to this side of the scan?"""
    values = view[:5].mean(axis=0)
    k = max(1, len(values) // 32)
    detail = np.abs(values[2 * k :] + values[: -2 * k] - 2 * values[k:-k]).mean(axis=1)
    return np.percentile(detail, 85) > 7.0


def _limit_tilt(rect, max_angle):
    """Keep the corrected crop inside the exposure when rotation is limited."""
    cx, cy, w, h, angle = rect
    target = min(max_angle, max(-max_angle, angle))
    if target == angle:
        return rect
    delta = math.radians(abs(angle - target))
    c, s = math.cos(delta), math.sin(delta)
    # Both original dimensions constrain the tilted crop:
    # c*w' + s*h' <= w, s*w' + c*h' <= h.
    if min(w, h) * c > 2 * max(w, h) * s:
        w, h = (w * c - h * s) / (c * c - s * s), (h * c - w * s) / (c * c - s * s)
    else:
        factor = min(w / (w * c + h * s), h / (h * c + w * s))
        w, h = w * factor, h * factor
    return (cx, cy, w, h, target)


def _detect_lines(work, film, sensitivity, max_angle):
    """Find a single exposure that straddles the middle of the preview."""
    h, w = work.shape[:2]
    smooth = cv2.GaussianBlur(work.astype(np.float32), (0, 0), 1.15)
    sides = [[], [], [], []]
    views = [smooth, np.ascontiguousarray(np.rot90(smooth))]
    # Detect even when straightening is disabled, then limit the output.
    search_angle = max(8.0, max_angle)
    for i, view in enumerate(views):
        for d, angle, support in _lines(view, sensitivity, search_angle):
            edge = _measure(view, d, angle, support, sensitivity)
            if edge is not None:
                sides[2 * i + int(d > 0)].append(edge)
    for i, side in enumerate(sides):
        # Discount, but do not discard, an edge behind a likely rebate.
        sides[i] = [
            e._replace(support=e.support * 0.12) if _behind_rebate(e, side, views[i // 2].shape[1]) else e
            for e in side
        ]

    best = _choose(sides, film)
    borders = (smooth.transpose(1, 0, 2), smooth.transpose(1, 0, 2)[::-1], smooth, smooth[::-1])
    if best is None or sum(s > 0 for s in best[3]) < 2:
        # Avoid fitting a crop to a horizon or architectural line in a scan
        # that already fills the image. Blank previews should fail instead.
        if sum(_reaches_border(v) for v in borders) >= 3:
            return (w / 2, h / 2, float(w), float(h), 0.0), film, [False] * 4
        raise RuntimeError("no reliable frame edges found")

    _, film_used, chosen, scores = best
    present = sum(s > 0 for s in scores)
    if present == 2 and not (all(chosen[:2]) or all(chosen[2:])):
        raise RuntimeError("only two adjacent frame edges found")
    theta = _consensus_angle(chosen, scores)
    if abs(theta) < 0.025:
        theta = 0.0
    bounds = [e.distance if e else d for e, d in zip(chosen, [-w / 2, w / 2, -h / 2, h / 2])]
    sure = [s >= CONFIDENT_EDGE_SCORE for s in scores]
    rescue = None
    if present == 3:
        i = next(i for i, e in enumerate(chosen) if e is None)
        rescue = _colour_edge(sides[i], theta)
        if rescue is None:
            base = np.median([e.colour for e in chosen if e], axis=0)
            rescue = _weak_edge(
                views[i // 2], i, chosen, math.radians(theta), base, film_used == "negative", sensitivity
            )
        if rescue is not None:
            bounds[i] = rescue
    # Extend to the scan boundary only where the picture really continues.
    # A missing edge against uniform film or a holder is an ambiguous crop.
    for i, edge in enumerate(chosen):
        if edge is None and rescue is None and not _reaches_border(borders[i]):
            raise RuntimeError("could not separate the exposure from its border")
    cx, cy, fw, fh, _ = _from_edges(bounds, theta)
    if fw * fh < 0.15 * w * h or min(fw, fh) < 24:
        raise RuntimeError("frame not found (detected region is too small)")
    return (cx + w / 2, cy + h / 2, fw, fh, theta), film_used, sure


def apply_aspect(rect, aspect):
    cx, cy, w, h, theta = rect
    if aspect in (None, "", "free"):
        return rect, None
    long_, short = max(w, h), min(w, h)
    current = long_ / short
    if aspect == "auto":
        name = min(STANDARD_RATIOS, key=lambda k: abs(current / STANDARD_RATIOS[k] - 1))
        if abs(current / STANDARD_RATIOS[name] - 1) > AUTO_SNAP_TOLERANCE:
            return rect, None
    else:
        name = aspect
    target = STANDARD_RATIOS.get(name)
    if not target:
        return rect, None
    if current > target:
        long_ = short * target  # too long: trim the long side
    else:
        short = long_ / target  # too square: trim the short side
    if w >= h:
        w, h = long_, short
    else:
        w, h = short, long_
    return (cx, cy, w, h, theta), name


def fit_inside(rect, width, height):
    """Trim only the sides that overrun the preview, along their own axes."""
    corners = rect_corners(rect)
    x0, y0 = corners.min(axis=0)
    x1, y1 = corners.max(axis=0)
    if x0 >= 0 and y0 >= 0 and x1 <= width and y1 <= height:
        return rect
    # For |theta| <= 45 degrees the left edge always contains the leftmost
    # corner, and so on. Trimming a side can only improve other constraints.
    c = math.cos(math.radians(rect[4]))
    e = _edges(rect)
    e[0] += max(0.0, -x0) / c
    e[1] -= max(0.0, x1 - width) / c
    e[2] += max(0.0, -y0) / c
    e[3] -= max(0.0, y1 - height) / c
    if e[0] >= e[1] or e[2] >= e[3]:
        raise RuntimeError("frame lies outside the preview")
    return _from_edges(e, rect[4])


def _scale_rect(rect, sx, sy):
    """Account for rounding of the preview's shorter dimension."""
    x, y, w, h, angle = rect
    return (x * sx, y * sy, w * sx, h * sy, angle)


def detect_frame(img, film="auto", sensitivity=1.0, max_angle=5.0, inset_pct=1.0, aspect="free"):
    """Return (crop in rendered pixel coordinates, diagnostic information)."""
    if img is None or img.ndim != 3 or img.shape[2] != 3 or min(img.shape[:2]) < 32:
        raise ValueError("invalid or very small preview")
    if film not in ("negative", "positive", "auto"):
        raise ValueError("unknown film type")
    if not (0 <= max_angle <= 45 and 0 <= inset_pct < 50 and 0.25 <= sensitivity <= 4):
        raise ValueError("invalid straightening, inset or sensitivity setting")
    H, W = img.shape[:2]
    scale = min(1.0, WORK_LONG_EDGE / max(H, W))
    w, h = round(W * scale), round(H * scale)
    if min(w, h) < 32:
        raise ValueError("preview is too narrow")
    work = cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA) if scale < 1 else img
    detected, film_used, sure = _detect_lines(work, film, sensitivity, max_angle)
    frame = _scale_rect(detected, W / w, H / h)
    frame = fit_inside(_limit_tilt(frame, max_angle), W, H)
    inset = inset_pct / 100.0 * min(frame[2], frame[3])
    crop = (frame[0], frame[1], frame[2] - 2 * inset, frame[3] - 2 * inset, frame[4])
    crop, snapped = apply_aspect(crop, aspect)
    if min(crop[2], crop[3]) < 4:
        raise RuntimeError("resulting crop is too small")

    mask = np.zeros((h, w), np.uint8)
    cv2.fillConvexPoly(mask, np.rint(rect_corners(detected)).astype(np.int32), 1)
    info = {
        "film": film_used,
        "threshold": (1.6 / sensitivity, 0.95 / sensitivity),
        "ratio": snapped,
        "work": work,
        "mask": mask,
        "detected": detected,
        "work_rect": _scale_rect(crop, w / W, h / H),
        "sure": sure,
        "frame": frame,
    }
    return crop, info


# --------------------------------------------------------------------------
# Cropping like a reference photo
# --------------------------------------------------------------------------

QUARTER_TURNS = {"BC", "DA", "CB", "AD"}  # orientation codes that swap width and height


def reference_from(crop_rect, frame_rect, orientation):
    """
    Describe a hand-made crop by its size and by where it sits inside the
    frame: the distance of each crop edge from the matching frame edge, along
    the frame's axes. frame_rect may be None when the frame was not found.
    """
    ref = {
        "w": crop_rect[2],
        "h": crop_rect[3],
        "angle": crop_rect[4],
        "quarter": (orientation or "AB").upper() in QUARTER_TURNS,
        "frame": None,
    }
    if frame_rect is not None:
        f = _edges((frame_rect[0], frame_rect[1], frame_rect[2], frame_rect[3], crop_rect[4]))
        c = _edges(crop_rect)
        ref["frame"] = (frame_rect[2], frame_rect[3])
        ref["inset"] = (c[0] - f[0], f[1] - c[1], c[2] - f[2], f[3] - c[3])
    return ref


def _place(f_lo, f_hi, sure_lo, sure_hi, size, in_lo, in_hi, ref_frame, margin):
    """
    Place a crop of the given size along one axis of a detected frame (edges
    f_lo, f_hi). in_lo, in_hi: the reference crop's distance from its frame's
    edges. The crop never reaches past the frame: where the frame is smaller
    than the crop plus margin, the crop is trimmed to fit.
    """
    span = f_hi - f_lo
    if size >= span - 2 * margin:
        return f_lo + margin, f_hi - margin
    if ref_frame is not None and abs(span - ref_frame) > 0.02 * ref_frame:
        # the frame came out a different size from the reference's: one edge is
        # probably wrong, so hang the crop from the edge the detector is sure of
        if sure_lo and not sure_hi:
            lo = min(f_hi - margin - size, f_lo + max(in_lo, margin))
            return lo, lo + size
        if sure_hi and not sure_lo:
            hi = max(f_lo + margin + size, f_hi - max(in_hi, margin))
            return hi - size, hi
    room = span - size  # space left around the crop
    # share the room in the same proportion as the reference crop did
    total = in_lo + in_hi
    share = min(1.0, max(0.0, in_lo / total)) if total > 1e-6 else 0.5
    lo = f_lo + margin + (room - 2 * margin) * share
    return lo, lo + size


def crop_like(ref, frame, sure, orientation, ref_long, long_edge):
    """A crop for a detected frame, the size and position of the reference crop."""
    k = long_edge / float(ref_long)
    w, h = ref["w"] * k, ref["h"] * k
    quarter = (orientation or "AB").upper() in QUARTER_TURNS
    swapped = quarter != ref["quarter"]
    if swapped:
        w, h = h, w
    e = _edges(frame)
    if ref["frame"] is None or swapped:
        # no position to copy: centre the crop on the frame
        return (frame[0], frame[1], min(w, frame[2]), min(h, frame[3]), frame[4])
    ins = [x * k for x in ref["inset"]]
    fw, fh = ref["frame"][0] * k, ref["frame"][1] * k
    margin = 0.002 * max(frame[2], frame[3])  # never closer than this to a frame edge
    x0, x1 = _place(e[0], e[1], sure[0], sure[1], w, ins[0], ins[1], fw, margin)
    y0, y1 = _place(e[2], e[3], sure[2], sure[3], h, ins[2], ins[3], fh, margin)
    return _from_edges([x0, x1, y0, y1], frame[4])


def save_debug(path, info):
    """Show the detected edges and the actual crop without tinting the picture."""
    overlay = info["work"].copy()
    outline = np.rint(rect_corners(info["detected"])).astype(np.int32)
    cyan, amber, red = (255, 240, 0), (0, 180, 255), (0, 0, 255)
    for confident, (i, j) in zip(info["sure"], [(3, 0), (1, 2), (0, 1), (2, 3)]):
        cv2.line(
            overlay, tuple(outline[i]), tuple(outline[j]), cyan if confident else amber, 1, cv2.LINE_AA
        )
    pts = np.rint(rect_corners(info["work_rect"])).astype(np.int32)
    cv2.polylines(overlay, [pts], True, red, 2, cv2.LINE_AA)
    # Keep labels off the scan, including on tight camera copies.
    overlay = cv2.copyMakeBorder(overlay, 0, 38, 0, 0, cv2.BORDER_CONSTANT, value=(24, 24, 24))
    label = f"{info['film']}   {info['work_rect'][4]:.2f} deg"
    if info["ratio"]:
        label += f"   {info['ratio']}"
    size = min(0.58, overlay.shape[1] / 1180.0)
    x = 10
    for part, colour in [(label, (255, 255, 255)), ("edge", cyan), ("uncertain", amber), ("crop", red)]:
        cv2.putText(
            overlay,
            part,
            (x, overlay.shape[0] - 13),
            cv2.FONT_HERSHEY_SIMPLEX,
            size,
            colour,
            1,
            cv2.LINE_AA,
        )
        x += cv2.getTextSize(part, cv2.FONT_HERSHEY_SIMPLEX, size, 1)[0][0] + 16
    write_image(path, overlay)


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------


def run_job(args):
    results = []
    if args.debug_dir:
        try:
            os.makedirs(args.debug_dir, exist_ok=True)
        except OSError:
            if args.verbose:
                traceback.print_exc()
    with open(args.job, "r", encoding="utf-8") as f:
        lines = [ln.rstrip("\r\n") for ln in f if ln.strip()]
    # a line marked "ref" carries a hand-made crop for the others to follow
    ref, ref_long, ref_failed = None, None, False
    for ln in lines:
        parts = ln.split("\t")
        if len(parts) > 4 and parts[3] == "ref":
            pid = parts[0]
            try:
                orientation = parts[2]
                img = read_image(parts[1])
                H, W = img.shape[:2]
                l, t, r, b, a = (float(x) for x in parts[4].split(","))
                crop = lightroom_to_rect(l, t, r, b, a, W, H, orientation)
                try:
                    _, info = detect_frame(
                        img,
                        film=args.film,
                        sensitivity=args.sensitivity,
                        max_angle=args.max_angle,
                        inset_pct=0.0,
                        aspect="free",
                    )
                    frame = info["frame"]
                except (RuntimeError, ValueError, cv2.error):
                    frame = None
                ref, ref_long = reference_from(crop, frame, orientation), max(W, H)
                results.append(
                    "\t".join([pid, "ref", "reference" + ("" if frame else " (frame not found)")])
                )
            except Exception as e:  # noqa: BLE001
                msg = str(e).replace("\t", " ").replace("\n", " ") or e.__class__.__name__
                results.append("\t".join([pid, "fail", "reference: " + msg]))
                ref_failed = True
                if args.verbose:
                    traceback.print_exc()
            break
    for ln in lines:
        parts = ln.split("\t")
        pid = parts[0]
        if len(parts) > 4 and parts[3] == "ref":
            continue
        if ref_failed:
            results.append(f"{pid}\tfail\tthe reference photo could not be read")
            continue
        try:
            path = parts[1]
            orientation = parts[2] if len(parts) > 2 else "AB"
            img = read_image(path)
            H, W = img.shape[:2]
            if ref is not None:
                _, info = detect_frame(
                    img,
                    film=args.film,
                    sensitivity=args.sensitivity,
                    max_angle=args.max_angle,
                    inset_pct=0.0,
                    aspect="free",
                )
                rect = crop_like(ref, info["frame"], info["sure"], orientation, ref_long, max(W, H))
                rect = fit_inside(rect, W, H)
                h, w = info["work"].shape[:2]
                info["work_rect"] = _scale_rect(rect, w / W, h / H)
                info["ratio"] = "like reference"
            else:
                rect, info = detect_frame(
                    img,
                    film=args.film,
                    sensitivity=args.sensitivity,
                    max_angle=args.max_angle,
                    inset_pct=args.inset,
                    aspect=args.aspect,
                )
            l, t, r, b, a = rect_to_lightroom(rect, W, H, orientation, args.flip_angle)
            note = info["film"] + ((" " + info["ratio"]) if info["ratio"] else "")
            results.append("\t".join([pid, "ok"] + [f"{x:.6f}" for x in (l, t, r, b, a)] + [note]))
            if args.debug_dir:
                # Failure to save an optional overlay must not emit a second job result.
                try:
                    save_debug(os.path.join(args.debug_dir, f"{os.path.basename(pid)}_debug.jpg"), info)
                except (OSError, cv2.error):
                    if args.verbose:
                        traceback.print_exc()
        except Exception as e:  # noqa: BLE001 - isolate failures to a single photo
            msg = str(e).replace("\t", " ").replace("\n", " ") or e.__class__.__name__
            results.append(f"{pid}\tfail\t{msg}")
            if args.verbose:
                traceback.print_exc()
    with open(args.out, "w", encoding="utf-8") as f:
        f.write("\n".join(results) + "\n")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--check", action="store_true", help="print versions and exit")
    p.add_argument("--job")
    p.add_argument("--out")
    p.add_argument("--film", default="auto", choices=["auto", "negative", "positive"])
    p.add_argument("--sensitivity", type=float, default=1.0)
    p.add_argument("--max-angle", type=float, default=5.0)
    p.add_argument("--inset", type=float, default=1.0, help="percent of the short side")
    p.add_argument("--aspect", default="free", choices=["free", "auto"] + list(STANDARD_RATIOS))
    p.add_argument("--flip-angle", action="store_true")
    p.add_argument("--debug-dir")
    p.add_argument("--verbose", action="store_true")
    args = p.parse_args(argv)
    if args.check:
        print(f"ok python {sys.version.split()[0]} numpy {np.__version__} opencv {cv2.__version__}")
        return 0
    if not args.job or not args.out:
        p.error("--job and --out are required")
    run_job(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
