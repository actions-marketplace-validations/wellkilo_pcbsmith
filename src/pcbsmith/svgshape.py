"""Board outlines drawn in a vector editor: `board: {outline: badge.svg}` or inline SVG path data.

The largest closed shape in the drawing becomes the board outline, closed shapes inside it become
cut-outs. Paths (lines, Bezier curves, arcs), rects, circles, ellipses, polygons and group transforms
are understood; curves are flattened to segments of about 0.5 mm. Units come from the SVG's
width/height and viewBox (Inkscape: mm; Figma, Illustrator: px at 96 dpi). The drawing is moved so
its top-left corner is the board origin, and can be scaled to a given size.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

__all__ = ["SvgError", "outline_from_svg", "outline_from_path"]

Pt = tuple[float, float]
_SEG_MM = 0.5                    # target length of the segments a curve is cut into
_SKIP = {"defs", "clipPath", "mask", "symbol", "marker", "pattern", "title", "desc", "metadata", "style", "text"}


class SvgError(ValueError):
    pass


# ---------------------------------------------------------------------------- path data
class _Scanner:
    """Reads SVG path data: commands, numbers and the one-character arc flags."""

    _num = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")

    def __init__(self, d: str):
        self.d, self.i = d, 0

    def _skip(self) -> None:
        while self.i < len(self.d) and self.d[self.i] in " \t\r\n,":
            self.i += 1

    def command(self) -> str | None:
        self._skip()
        if self.i < len(self.d) and self.d[self.i].isalpha():
            self.i += 1
            return self.d[self.i - 1]
        return None

    def more(self) -> bool:
        self._skip()
        return self.i < len(self.d) and not self.d[self.i].isalpha()

    def number(self) -> float:
        self._skip()
        m = self._num.match(self.d, self.i)
        if not m:
            raise SvgError(f"SVG path: expected a number at {self.d[self.i:self.i + 12]!r}")
        self.i = m.end()
        return float(m.group())

    def flag(self) -> bool:
        self._skip()
        if self.i >= len(self.d) or self.d[self.i] not in "01":
            raise SvgError("SVG path: arc flags must be 0 or 1")
        self.i += 1
        return self.d[self.i - 1] == "1"


def _cubic(p0: Pt, p1: Pt, p2: Pt, p3: Pt, mm: float) -> list[Pt]:
    length = (math.dist(p0, p1) + math.dist(p1, p2) + math.dist(p2, p3)) * mm
    n = max(4, min(96, math.ceil(length / _SEG_MM)))
    out = []
    for k in range(1, n + 1):
        t = k / n
        u = 1 - t
        out.append((u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0],
                    u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1]))
    return out


def _quad(p0: Pt, p1: Pt, p2: Pt, mm: float) -> list[Pt]:
    c1 = (p0[0] + 2 / 3 * (p1[0] - p0[0]), p0[1] + 2 / 3 * (p1[1] - p0[1]))
    c2 = (p2[0] + 2 / 3 * (p1[0] - p2[0]), p2[1] + 2 / 3 * (p1[1] - p2[1]))
    return _cubic(p0, c1, c2, p2, mm)


def _arc(p0: Pt, rx: float, ry: float, phi_deg: float, large: bool, sweep: bool, p1: Pt, mm: float) -> list[Pt]:
    """SVG elliptical arc (endpoint parameterisation, SVG 1.1 appendix F.6.5) as points after p0."""
    if p0 == p1:
        return []
    rx, ry = abs(rx), abs(ry)
    if rx == 0 or ry == 0:
        return [p1]
    phi = math.radians(phi_deg % 360)
    cp, sp = math.cos(phi), math.sin(phi)
    dx, dy = (p0[0] - p1[0]) / 2, (p0[1] - p1[1]) / 2
    x1, y1 = cp * dx + sp * dy, -sp * dx + cp * dy
    lam = x1 * x1 / (rx * rx) + y1 * y1 / (ry * ry)
    if lam > 1:
        rx, ry = rx * math.sqrt(lam), ry * math.sqrt(lam)
    num = rx * rx * ry * ry - rx * rx * y1 * y1 - ry * ry * x1 * x1
    den = rx * rx * y1 * y1 + ry * ry * x1 * x1
    co = math.sqrt(max(0.0, num / den)) if den else 0.0
    if large == sweep:
        co = -co
    cx1, cy1 = co * rx * y1 / ry, -co * ry * x1 / rx
    cx = cp * cx1 - sp * cy1 + (p0[0] + p1[0]) / 2
    cy = sp * cx1 + cp * cy1 + (p0[1] + p1[1]) / 2

    def ang(ux: float, uy: float, vx: float, vy: float) -> float:
        a = math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)
        return a

    t1 = ang(1, 0, (x1 - cx1) / rx, (y1 - cy1) / ry)
    dt = ang((x1 - cx1) / rx, (y1 - cy1) / ry, (-x1 - cx1) / rx, (-y1 - cy1) / ry)
    if not sweep and dt > 0:
        dt -= 2 * math.pi
    elif sweep and dt < 0:
        dt += 2 * math.pi
    n = max(4, min(180, math.ceil(abs(dt) * max(rx, ry) * mm / _SEG_MM)))
    out = []
    for k in range(1, n + 1):
        t = t1 + dt * k / n
        x, y = rx * math.cos(t), ry * math.sin(t)
        out.append((cp * x - sp * y + cx, sp * x + cp * y + cy))
    out[-1] = p1
    return out


def parse_path(d: str, mm: float = 1.0) -> list[tuple[list[Pt], bool]]:
    """SVG path data -> subpaths as (points, closed). ``mm`` = millimetres per path unit (it only
    sets how finely curves are cut)."""
    sc = _Scanner(d)
    subs: list[tuple[list[Pt], bool]] = []
    pts: list[Pt] = []
    cur: Pt = (0.0, 0.0)
    start: Pt = (0.0, 0.0)
    ctrl: Pt | None = None             # last control point, for the S/s and T/t shorthands
    prev = ""                          # previous command (upper case)
    cmd = sc.command()
    if cmd is None:
        if d.strip():
            raise SvgError("SVG path data must start with a command (M x y ...)")
        return []
    while cmd is not None:
        rel = cmd.islower()
        c = cmd.upper()
        if c == "Z":
            if len(pts) >= 2:
                subs.append((pts, True))
            pts, cur, ctrl, prev = [], start, None, "Z"
        else:
            while True:
                ox, oy = cur if rel else (0.0, 0.0)
                if c == "M":
                    p = (ox + sc.number(), oy + sc.number())
                    if len(pts) >= 2:
                        subs.append((pts, False))
                    pts, start, cur, ctrl, prev = [p], p, p, None, "M"
                    c = "L"                      # more pairs after M are line-tos
                    if not sc.more():
                        break
                    continue
                if not pts:                      # drawing on after Z: from the subpath's start
                    pts = [cur]
                if c == "L":
                    p = (ox + sc.number(), oy + sc.number())
                    pts.append(p)
                    cur, ctrl = p, None
                elif c == "H":
                    p = (ox + sc.number(), cur[1])
                    pts.append(p)
                    cur, ctrl = p, None
                elif c == "V":
                    p = (cur[0], oy + sc.number())
                    pts.append(p)
                    cur, ctrl = p, None
                elif c in "CS":
                    if c == "C":
                        p1 = (ox + sc.number(), oy + sc.number())
                    else:
                        p1 = (2 * cur[0] - ctrl[0], 2 * cur[1] - ctrl[1]) if ctrl and prev in "CS" else cur
                    p2 = (ox + sc.number(), oy + sc.number())
                    p3 = (ox + sc.number(), oy + sc.number())
                    pts += _cubic(cur, p1, p2, p3, mm)
                    cur, ctrl = p3, p2
                elif c in "QT":
                    if c == "Q":
                        p1 = (ox + sc.number(), oy + sc.number())
                    else:
                        p1 = (2 * cur[0] - ctrl[0], 2 * cur[1] - ctrl[1]) if ctrl and prev in "QT" else cur
                    p2 = (ox + sc.number(), oy + sc.number())
                    pts += _quad(cur, p1, p2, mm)
                    cur, ctrl = p2, p1
                elif c == "A":
                    rx, ry, phi = sc.number(), sc.number(), sc.number()
                    large, sweep = sc.flag(), sc.flag()
                    p = (ox + sc.number(), oy + sc.number())
                    pts += _arc(cur, rx, ry, phi, large, sweep, p, mm)
                    cur, ctrl = p, None
                else:
                    raise SvgError(f"SVG path: unknown command {cmd!r}")
                prev = c
                if not sc.more():
                    break
        cmd = sc.command()
        if cmd is None and sc.d[sc.i:].strip():
            raise SvgError(f"SVG path: cannot read {sc.d[sc.i:sc.i + 12]!r}")
    if len(pts) >= 2:
        subs.append((pts, False))
    return subs


# ---------------------------------------------------------------------------- SVG documents
Matrix = tuple[float, float, float, float, float, float]       # a b c d e f
_ID: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _mul(m: Matrix, n: Matrix) -> Matrix:
    a, b, c, d, e, f = m
    a2, b2, c2, d2, e2, f2 = n
    return (a * a2 + c * b2, b * a2 + d * b2, a * c2 + c * d2, b * c2 + d * d2,
            a * e2 + c * f2 + e, b * e2 + d * f2 + f)


def _transform(text: str | None) -> Matrix:
    m = _ID
    for name, args in re.findall(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)", text or ""):
        v = [float(x) for x in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", args)]
        if name == "matrix" and len(v) == 6:
            t = tuple(v)
        elif name == "translate" and v:
            t = (1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0.0)
        elif name == "scale" and v:
            t = (v[0], 0, 0, v[1] if len(v) > 1 else v[0], 0, 0)
        elif name == "rotate" and v:
            a = math.radians(v[0])
            t = (math.cos(a), math.sin(a), -math.sin(a), math.cos(a), 0, 0)
            if len(v) == 3:
                t = _mul(_mul((1, 0, 0, 1, v[1], v[2]), t), (1, 0, 0, 1, -v[1], -v[2]))
        elif name == "skewX" and v:
            t = (1, 0, math.tan(math.radians(v[0])), 1, 0, 0)
        elif name == "skewY" and v:
            t = (1, math.tan(math.radians(v[0])), 0, 1, 0, 0)
        else:
            continue
        m = _mul(m, t)          # type: ignore[arg-type]
    return m


def _apply(m: Matrix, p: Pt) -> Pt:
    a, b, c, d, e, f = m
    return (a * p[0] + c * p[1] + e, b * p[0] + d * p[1] + f)


_UNITS = {"mm": 1.0, "cm": 10.0, "in": 25.4, "pt": 25.4 / 72, "pc": 25.4 / 6, "px": 25.4 / 96, "": 25.4 / 96}


def _length_mm(text: str | None) -> float | None:
    m = re.fullmatch(r"\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*(mm|cm|in|pt|pc|px|)\s*", text or "")
    return float(m.group(1)) * _UNITS[m.group(2)] if m else None


def _local(el) -> str:
    return el.tag.rsplit("}", 1)[-1]


def _num_attr(el, name: str, default: float = 0.0) -> float:
    try:
        return float(re.sub(r"[a-z%]+$", "", el.get(name, "") or "") or default)
    except ValueError:
        return default


def _shapes(el, m: Matrix, mm: float, out: list[tuple[list[Pt], bool]]) -> None:
    tag = _local(el)
    if tag in _SKIP or "display:none" in (el.get("style") or "").replace(" ", "") or el.get("display") == "none":
        return
    m = _mul(m, _transform(el.get("transform")))
    subs: list[tuple[list[Pt], bool]] = []
    if tag == "path":
        subs = parse_path(el.get("d") or "", mm)
    elif tag in ("polygon", "polyline"):
        v = [float(x) for x in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", el.get("points") or "")]
        pts = list(zip(v[0::2], v[1::2]))
        if len(pts) >= 3:
            subs = [(pts, tag == "polygon")]
    elif tag == "rect":
        x, y, w, h = (_num_attr(el, k) for k in ("x", "y", "width", "height"))
        rx, ry = el.get("rx"), el.get("ry")
        rx_ = _num_attr(el, "rx") if rx is not None else (_num_attr(el, "ry") if ry is not None else 0.0)
        ry_ = _num_attr(el, "ry") if ry is not None else rx_
        rx_, ry_ = min(rx_, w / 2), min(ry_, h / 2)
        if w > 0 and h > 0:
            if rx_ > 0 and ry_ > 0:
                d = (f"M{x + rx_},{y} H{x + w - rx_} A{rx_},{ry_} 0 0 1 {x + w},{y + ry_} V{y + h - ry_} "
                     f"A{rx_},{ry_} 0 0 1 {x + w - rx_},{y + h} H{x + rx_} A{rx_},{ry_} 0 0 1 {x},{y + h - ry_} "
                     f"V{y + ry_} A{rx_},{ry_} 0 0 1 {x + rx_},{y} Z")
                subs = parse_path(d, mm)
            else:
                subs = [([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], True)]
    elif tag in ("circle", "ellipse"):
        cx, cy = _num_attr(el, "cx"), _num_attr(el, "cy")
        rx = _num_attr(el, "r") if tag == "circle" else _num_attr(el, "rx")
        ry = _num_attr(el, "r") if tag == "circle" else _num_attr(el, "ry")
        if rx > 0 and ry > 0:
            subs = parse_path(f"M{cx - rx},{cy} A{rx},{ry} 0 1 1 {cx + rx},{cy} A{rx},{ry} 0 1 1 {cx - rx},{cy} Z", mm)
    for pts, closed in subs:
        out.append(([_apply(m, p) for p in pts], closed))
    for child in el:
        _shapes(child, m, mm, out)


# ---------------------------------------------------------------------------- shapes -> board
def _area(p: list[Pt]) -> float:
    return sum(p[i][0] * p[(i + 1) % len(p)][1] - p[(i + 1) % len(p)][0] * p[i][1] for i in range(len(p))) / 2


def _simplify(p: list[Pt], eps: float) -> list[Pt]:
    """Drop repeated points and points within ``eps`` of the line through their neighbours (Douglas-Peucker)."""
    q = [p[0]]
    for x in p[1:]:
        if math.dist(x, q[-1]) > 1e-6:
            q.append(x)
    if len(q) > 2 and math.dist(q[0], q[-1]) < 1e-6:
        q.pop()
    if len(q) < 4:
        return q

    def dp(a: int, b: int, keep: set[int]) -> None:
        (x1, y1), (x2, y2) = q[a], q[b % len(q)]
        L = math.hypot(x2 - x1, y2 - y1)
        best, idx = 0.0, -1
        for i in range(a + 1, b):
            x, y = q[i]
            dist = (abs((x2 - x1) * (y1 - y) - (x1 - x) * (y2 - y1)) / L) if L > 1e-12 else math.hypot(x - x1, y - y1)
            if dist > best:
                best, idx = dist, i
        if best > eps and idx > 0:
            keep.add(idx)
            dp(a, idx, keep)
            dp(idx, b, keep)

    far = max(range(len(q)), key=lambda i: math.dist(q[0], q[i]))
    keep = {0, far}
    dp(0, far, keep)
    dp(far, len(q), keep)
    return [q[i] for i in sorted(keep)]


def _to_board(subs: list[tuple[list[Pt], bool]], size: tuple[float | None, float | None] | None,
              what: str, canvas: tuple[float, float, float, float] | None = None
              ) -> tuple[list[Pt], list[list[Pt]], list[str]]:
    notes: list[str] = []
    closed = []
    for pts, is_closed in subs:
        if not is_closed and len(pts) >= 3 and math.dist(pts[0], pts[-1]) > 0.05:
            continue                                  # an open line: not a shape
        q = _simplify(pts, 0.01)
        if len(q) >= 3 and abs(_area(q)) > 0.01:
            closed.append(q)
    if not closed:
        raise SvgError(f"{what}: no closed shape found (the board outline must be a closed path, rect, "
                       f"circle or polygon)")
    closed.sort(key=lambda p: -abs(_area(p)))
    if canvas and len(closed) > 1 and len(closed[0]) == 4:
        # a background rectangle as big as the drawing (Figma and Illustrator exports have one)
        cx0, cy0, cx1, cy1 = canvas
        tol = 0.01 * max(cx1 - cx0, cy1 - cy0)
        bx0, by0 = min(x for x, _ in closed[0]), min(y for _, y in closed[0])
        bx1, by1 = max(x for x, _ in closed[0]), max(y for _, y in closed[0])
        if max(abs(bx0 - cx0), abs(by0 - cy0), abs(bx1 - cx1), abs(by1 - cy1)) <= tol:
            closed = closed[1:]
            notes.append(f"{what}: the background rectangle (as big as the drawing) was ignored")
    outer = closed[0]
    x0, y0 = min(x for x, _ in outer), min(y for _, y in outer)
    w, h = max(x for x, _ in outer) - x0, max(y for _, y in outer) - y0
    k = 1.0
    if size and (size[0] or size[1]):
        ks = [s / d for s, d in zip(size, (w, h)) if s and d > 0]
        k = min(ks)
    def tr(p: list[Pt]) -> list[Pt]:
        return [(round((x - x0) * k, 4), round((y - y0) * k, 4)) for x, y in p]
    from .geometry import point_in_polygon
    outline = _simplify(tr(outer), 0.02)
    holes = []
    for p in closed[1:]:
        q = _simplify(tr(p), 0.02)
        if all(point_in_polygon(x, y, outline) for x, y in q):
            if any(all(point_in_polygon(x, y, h_) for x, y in q) for h_ in holes):
                notes.append(f"{what}: a shape inside a cut-out was ignored")
                continue
            holes.append(q)
        else:
            notes.append(f"{what}: a shape outside the board outline was ignored")
    return outline, holes, notes


def outline_from_path(d: str, size: tuple[float | None, float | None] | None = None
                      ) -> tuple[list[Pt], list[list[Pt]], list[str]]:
    """Inline SVG path data in mm -> (outline, cut-outs, notes)."""
    return _to_board(parse_path(d, 1.0), size, "board.outline path")


def outline_from_svg(path: str | Path, size: tuple[float | None, float | None] | None = None
                     ) -> tuple[list[Pt], list[list[Pt]], list[str]]:
    """An SVG file -> (outline, cut-outs, notes), in mm with the top-left corner at (0, 0)."""
    import xml.etree.ElementTree as ET
    path = Path(path)
    try:
        root = ET.fromstring(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise SvgError(f"board.outline: cannot read {path}: {e.strerror or e}") from e
    except ET.ParseError as e:
        raise SvgError(f"board.outline: {path.name} is not valid SVG ({e})") from e
    if _local(root) != "svg":
        raise SvgError(f"board.outline: {path.name} is not an SVG file")
    vb = [float(v) for v in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", root.get("viewBox") or "")]
    wmm, hmm = _length_mm(root.get("width")), _length_mm(root.get("height"))
    m = _ID
    mm = 25.4 / 96                                     # user unit = 1 px by default
    if len(vb) == 4 and vb[2] > 0 and vb[3] > 0:
        sx = (wmm / vb[2]) if wmm else (hmm / vb[3] if hmm else 25.4 / 96)
        sy = (hmm / vb[3]) if hmm else sx
        m = (sx, 0.0, 0.0, sy, -vb[0] * sx, -vb[1] * sy)
        mm = (sx + sy) / 2
    else:
        m = (mm, 0.0, 0.0, mm, 0.0, 0.0)
    subs: list[tuple[list[Pt], bool]] = []
    for child in root:
        _shapes(child, m, mm, subs)
    canvas = None
    if len(vb) == 4:
        (cx0, cy0), (cx1, cy1) = _apply(m, (vb[0], vb[1])), _apply(m, (vb[0] + vb[2], vb[1] + vb[3]))
        canvas = (min(cx0, cx1), min(cy0, cy1), max(cx0, cx1), max(cy0, cy1))
    elif wmm and hmm:
        canvas = (0.0, 0.0, wmm, hmm)
    return _to_board(subs, size, f"board.outline {path.name}", canvas)
