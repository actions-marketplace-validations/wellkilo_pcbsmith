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


def point_in_polygon(x: float, y: float, poly: list[tuple[float, float]]) -> bool:
    """Even-odd rule; ``poly`` is a list of vertices (not repeated at the end)."""
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _seg_box_dist(a: tuple[float, float], b: tuple[float, float], box: Box) -> float:
    """Distance between segment ab and a box (0 when they touch or cross)."""
    import math
    x0, y0, x1, y1 = box
    # the segment crosses the box (Liang-Barsky clipping)
    dx, dy = b[0] - a[0], b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
        if p == 0:
            if q < 0:
                break
        else:
            t = q / p
            if p < 0:
                t0 = max(t0, t)
            else:
                t1 = min(t1, t)
    else:
        if t0 <= t1:
            return 0.0

    def pt_seg(px, py):
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((px - a[0]) * dx + (py - a[1]) * dy) / L2))
        return math.hypot(px - (a[0] + t * dx), py - (a[1] + t * dy))

    def pt_box(px, py):
        return math.hypot(max(x0 - px, 0.0, px - x1), max(y0 - py, 0.0, py - y1))

    return min(pt_seg(x0, y0), pt_seg(x1, y0), pt_seg(x0, y1), pt_seg(x1, y1), pt_box(*a), pt_box(*b))


class _PolyIndex:
    """Edges of a polygon bucketed on a coarse grid (and in horizontal strips), so that containment
    tests look at the few edges nearby instead of all of them -- outlines drawn in SVG have hundreds."""

    CELL = 2.0

    def __init__(self, poly: list[tuple[float, float]]):
        import math
        from collections import defaultdict
        self.poly, c = poly, self.CELL
        self.bbox = (min(x for x, _ in poly), min(y for _, y in poly), max(x for x, _ in poly), max(y for _, y in poly))
        self.cells: dict[tuple[int, int], list[int]] = defaultdict(list)
        self.strips: dict[int, list[int]] = defaultdict(list)
        n = len(poly)
        for i in range(n):
            (ax, ay), (bx, by) = poly[i], poly[(i + 1) % n]
            gx0, gx1 = math.floor(min(ax, bx) / c), math.floor(max(ax, bx) / c)
            for gy in range(math.floor(min(ay, by) / c), math.floor(max(ay, by) / c) + 1):
                self.strips[gy].append(i)
                for gx in range(gx0, gx1 + 1):
                    self.cells[(gx, gy)].append(i)

    def near(self, box: Box, r: float) -> set[int]:
        import math
        c = self.CELL
        out: set[int] = set()
        for gx in range(math.floor((box[0] - r) / c), math.floor((box[2] + r) / c) + 1):
            for gy in range(math.floor((box[1] - r) / c), math.floor((box[3] + r) / c) + 1):
                out.update(self.cells.get((gx, gy), ()))
        return out

    def inside(self, x: float, y: float) -> bool:
        """Even-odd rule over the edges that span y (all of them are in y's strip)."""
        import math
        poly, n, inside = self.poly, len(self.poly), False
        for i in self.strips.get(math.floor(y / self.CELL), ()):
            x1, y1 = poly[i]
            x2, y2 = poly[(i + 1) % n]
            if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
                inside = not inside
        return inside


_POLY_INDEX: dict[int, tuple[list, _PolyIndex]] = {}


def _poly_index(poly: list[tuple[float, float]]) -> _PolyIndex:
    hit = _POLY_INDEX.get(id(poly))
    if hit is not None and hit[0] is poly:
        return hit[1]
    if len(_POLY_INDEX) > 64:
        _POLY_INDEX.clear()
    idx = _PolyIndex(poly)
    _POLY_INDEX[id(poly)] = (poly, idx)          # the polygon is kept alive, so its id stays unique
    return idx


def box_in_polygon(box: Box, poly: list[tuple[float, float]], inset: float = 0.0) -> bool:
    """``box`` inside the polygon and at least ``inset`` away from its edges."""
    idx = _poly_index(poly)
    bx0, by0, bx1, by1 = idx.bbox
    if box[0] < bx0 or box[1] < by0 or box[2] > bx1 or box[3] > by1:
        return False
    n = len(poly)
    for i in idx.near(box, inset):             # edges further away than that cannot be within inset
        if _seg_box_dist(poly[i], poly[(i + 1) % n], box) < inset - 1e-9:
            return False
    return all(idx.inside(x, y) for x in (box[0], box[2]) for y in (box[1], box[3]))


def offset_polygon(poly: list[tuple[float, float]], d: float) -> list[tuple[float, float]]:
    """Polygon moved inwards by ``d`` (mitred corners; fine for board outlines without needle tips)."""
    n = len(poly)
    area = sum(poly[i][0] * poly[(i + 1) % n][1] - poly[(i + 1) % n][0] * poly[i][1] for i in range(n))
    sgn = 1.0 if area > 0 else -1.0          # with y down, area > 0 means clockwise on screen
    lines = []
    for i in range(n):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % n]
        ex, ey = x2 - x1, y2 - y1
        L = (ex * ex + ey * ey) ** 0.5 or 1.0
        nx, ny = -ey / L * sgn, ex / L * sgn            # inward normal
        lines.append(((x1 + nx * d, y1 + ny * d), (ex, ey)))
    out = []
    for i in range(n):
        (p1, d1), (p2, d2) = lines[i - 1], lines[i]
        den = d1[0] * d2[1] - d1[1] * d2[0]
        if abs(den) < 1e-12:
            out.append(p2)
            continue
        t = ((p2[0] - p1[0]) * d2[1] - (p2[1] - p1[1]) * d2[0]) / den
        out.append((p1[0] + t * d1[0], p1[1] + t * d1[1]))
    return out


def convex_overlap(p: list[tuple[float, float]], q: list[tuple[float, float]], eps: float = 1e-6) -> bool:
    """Do two convex polygons overlap (separating axis test; touching edges do not count)?"""
    for poly in (p, q):
        n = len(poly)
        for i in range(n):
            (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % n]
            nx, ny = y1 - y2, x2 - x1
            pa = [nx * x + ny * y for x, y in p]
            qa = [nx * x + ny * y for x, y in q]
            if max(pa) <= min(qa) + eps or max(qa) <= min(pa) + eps:
                return False
    return True


def box_hits_cutout(box: Box, cut: tuple, margin: float = 0.0) -> bool:
    """Does ``box`` come within ``margin`` of a board cut-out: ("circle", (cx, cy, r)) or ("polygon", pts)?"""
    import math
    kind, g = cut
    if kind == "circle":
        cx, cy, r = g
        dx = max(box[0] - cx, 0.0, cx - box[2])
        dy = max(box[1] - cy, 0.0, cy - box[3])
        return math.hypot(dx, dy) < r + margin
    n = len(g)
    if point_in_polygon((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, g):
        return True
    if any(box[0] <= x <= box[2] and box[1] <= y <= box[3] for x, y in g):
        return True
    return any(_seg_box_dist(g[i], g[(i + 1) % n], box) < margin for i in range(n))
