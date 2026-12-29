"""Small 2-D helpers. Coordinates follow KiCad: mm, +x right, +y down,
positive angles rotate counter-clockwise as seen on screen."""

from __future__ import annotations

import math

Box = tuple[float, float, float, float]  # xmin, ymin, xmax, ymax


def rotate(x: float, y: float, deg: float) -> tuple[float, float]:
    if deg % 360 == 0:
        return x, y
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    # exact values for quarter turns avoid 1e-17 noise in output files
    if deg % 90 == 0:
        c, s = round(c), round(s)
    return x * c + y * s, -x * s + y * c


def rotate_box(b: Box, deg: float) -> Box:
    pts = [rotate(b[0], b[1], deg), rotate(b[2], b[1], deg), rotate(b[0], b[3], deg), rotate(b[2], b[3], deg)]
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def translate_box(b: Box, dx: float, dy: float) -> Box:
    return (b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy)


def inflate(b: Box, d: float) -> Box:
    return (b[0] - d, b[1] - d, b[2] + d, b[3] + d)


def overlaps(a: Box, b: Box) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def contains(outer: Box, inner: Box, eps: float = 1e-9) -> bool:
    return (inner[0] >= outer[0] - eps and inner[1] >= outer[1] - eps and
            inner[2] <= outer[2] + eps and inner[3] <= outer[3] + eps)


def snap(v: float, step: float) -> float:
    return round(round(v / step) * step, 6)


def norm_angle(deg: float) -> float:
    d = deg % 360
    return 0.0 if abs(d) < 1e-9 or abs(d - 360) < 1e-9 else d


def to_board(lx: float, ly: float, x: float, y: float, rot: float, bottom: bool = False) -> tuple[float, float]:
    """Footprint-local point -> board position. Bottom-side footprints are mirrored (local y negated),
    exactly as KiCad stores a footprint flipped left/right."""
    dx, dy = rotate(lx, -ly if bottom else ly, rot)
    return x + dx, y + dy


def local_box(b: Box, rot: float, bottom: bool = False) -> Box:
    """Courtyard-style local box -> rotated (and mirrored for the bottom side) box around the origin."""
    if bottom:
        b = (b[0], -b[3], b[2], -b[1])
    return rotate_box(b, rot)


def in_circle(box: Box, cx: float, cy: float, r: float) -> bool:
    """All four corners of ``box`` within the circle."""
    return all((x - cx) ** 2 + (y - cy) ** 2 <= r * r + 1e-9
               for x in (box[0], box[2]) for y in (box[1], box[3]))


def circle_points(cx: float, cy: float, r: float, n: int = 72) -> list[tuple[float, float]]:
    """Closed polygon (first point repeated) approximating a circle, counter-clockwise on screen."""
    import math
    pts = [(cx + r * math.cos(2 * math.pi * i / n), cy - r * math.sin(2 * math.pi * i / n)) for i in range(n)]
    return pts + [pts[0]]
