"""`pcbsmith case BUILD_DIR`: a 3D-printable enclosure for a built board, as an OpenSCAD file.

Every part is measured from its real KiCad 3D model (the board's GLB export: one node per reference,
meshes with bounding boxes), so the case knows how tall the board is above and below, which
connectors sit at the edge and need an opening in the wall, and where the board can rest without
pressing on a part. The output is a parametric .scad -- wall, clearances, holes for buttons and LEDs
are variables at the top -- with a base (board on standoffs or support posts) and a lid (a lip that
fits inside the walls, tabs that close the openings above the connectors, posts that hold the board
down). OpenSCAD (local, or its Docker image) turns it into STL files to print.

Coordinates in the .scad: mm, x to the right, y up (the board seen from above, as in KiCad), z up
from the bottom of the case.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import struct
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .board import kicad_to_board
from .kicadboard import read_board
from .refab import locate_board
from .sexpr import find, find_all, parse

__all__ = ["Body", "CaseOptions", "case_scad", "glb_bodies", "outline_hull", "write_case"]


@dataclass
class Body:
    """A part's 3D extent in the board frame: x, y in mm (y down, as in the board), z in mm from the
    board's bottom face (the top face is at the board thickness; below 0 is under the board)."""
    ref: str
    x0: float
    y0: float
    x1: float
    y1: float
    z0: float
    z1: float


@dataclass
class CaseOptions:
    wall: float = 2.0            # wall thickness
    floor: float = 1.6           # floor and lid thickness
    gap: float = 0.5             # board edge to the inner wall
    clearance: float = 1.0       # above the tallest part, below the deepest one
    tol: float = 0.2             # lid lip and tabs: play against the base
    edge_reach: float = 2.0      # a connector within this distance of the outline gets an opening
    spacing: float = 15.0        # support / hold-down posts along the edge, about this far apart


# ----------------------------------------------------------------------------- the 3-D models


def _mat(node: dict) -> list[list[float]]:
    if "matrix" in node:                              # column-major
        m = node["matrix"]
        return [[m[c * 4 + r] for c in range(4)] for r in range(4)]
    tx, ty, tz = node.get("translation", [0.0, 0.0, 0.0])
    x, y, z, w = node.get("rotation", [0.0, 0.0, 0.0, 1.0])
    sx, sy, sz = node.get("scale", [1.0, 1.0, 1.0])
    r = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
         [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
         [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
    return [[r[0][0] * sx, r[0][1] * sy, r[0][2] * sz, tx], [r[1][0] * sx, r[1][1] * sy, r[1][2] * sz, ty],
            [r[2][0] * sx, r[2][1] * sy, r[2][2] * sz, tz], [0.0, 0.0, 0.0, 1.0]]


def _mul(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def glb_bodies(glb: str | Path) -> dict[str, Body]:
    """Bounding boxes of every part in a KiCad GLB export (nodes named by reference; glTF is in metres,
    y up: x = KiCad x, z = KiCad y)."""
    data = Path(glb).read_bytes()
    if data[:4] != b"glTF":
        raise ValueError(f"{glb} is not a binary glTF file")
    size = struct.unpack("<I", data[12:16])[0]
    gj = json.loads(data[20:20 + size])
    nodes, meshes, accessors = gj.get("nodes", []), gj.get("meshes", []), gj.get("accessors", [])
    boxes: dict[str, list[float]] = {}
    ident = [[1.0 if i == j else 0.0 for j in range(4)] for i in range(4)]

    def walk(i: int, m, ref: str | None, depth: int = 0):
        if depth > 64:
            return
        nd = nodes[i]
        m = _mul(m, _mat(nd))
        name = nd.get("name")
        if ref is None and name and not name.startswith("=>") and re.fullmatch(r"[A-Za-z_#]+\d+[A-Za-z]?", name):
            ref = name
        if "mesh" in nd and ref:
            for prim in meshes[nd["mesh"]].get("primitives", []):
                acc = accessors[prim["attributes"]["POSITION"]]
                lo, hi = acc.get("min"), acc.get("max")
                if not lo or not hi:
                    continue
                b = boxes.setdefault(ref, [math.inf] * 3 + [-math.inf] * 3)
                for cx in (lo[0], hi[0]):
                    for cy in (lo[1], hi[1]):
                        for cz in (lo[2], hi[2]):
                            p = [m[r][0] * cx + m[r][1] * cy + m[r][2] * cz + m[r][3] for r in range(3)]
                            for k in range(3):
                                b[k] = min(b[k], p[k])
                                b[k + 3] = max(b[k + 3], p[k])
        for c in nd.get("children", []):
            walk(c, m, ref, depth + 1)

    for scene in gj.get("scenes", [{"nodes": list(range(len(nodes)))}])[:1]:
        for root in scene.get("nodes", []):
            walk(root, ident, None)
    out = {}
    for ref, b in boxes.items():
        x0, y0 = kicad_to_board(b[0] * 1000, b[2] * 1000)
        x1, y1 = kicad_to_board(b[3] * 1000, b[5] * 1000)
        out[ref] = Body(ref, round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3),
                        round(b[1] * 1000, 3), round(b[4] * 1000, 3))
    return out


# ----------------------------------------------------------------------------- the outline


def _hull(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Convex hull, counter-clockwise in a y-down frame read as y-up (Andrew's monotone chain)."""
    pts = sorted(set((round(x, 4), round(y, 4)) for x, y in points))
    if len(pts) < 3:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _xy(node, key):
    n = find(node, key)
    return (float(n[1]), float(n[2])) if n is not None and len(n) >= 3 else None


def outline_hull(board_text: str) -> list[tuple[float, float]]:
    """The convex hull of the board's Edge.Cuts (lines, arcs, rectangles, circles, polygons, curves),
    in the board frame."""
    root = parse(board_text)
    pts: list[tuple[float, float]] = []
    for kind in ("gr_line", "gr_rect", "gr_arc", "gr_poly", "gr_circle", "gr_curve"):
        for g in find_all(root, kind):
            lay = find(g, "layer")
            if lay is None or str(lay[1]) != "Edge.Cuts":
                continue
            if kind == "gr_circle":
                c, e = _xy(g, "center"), _xy(g, "end")
                if c and e:
                    r = math.hypot(e[0] - c[0], e[1] - c[1])
                    pts += [(c[0] + r * math.cos(a * math.pi / 32), c[1] + r * math.sin(a * math.pi / 32))
                            for a in range(64)]
                continue
            if kind == "gr_rect":
                a, b = _xy(g, "start"), _xy(g, "end")
                if a and b:
                    pts += [a, (b[0], a[1]), b, (a[0], b[1])]
                continue
            if kind == "gr_arc":
                a, m, b = _xy(g, "start"), _xy(g, "mid"), _xy(g, "end")
                if a and m and b:
                    pts += _arc_points(a, m, b)
                continue
            for key in ("start", "end"):
                if p := _xy(g, key):
                    pts.append(p)
            for xy in find_all(find(g, "pts") or [], "xy"):
                pts.append((float(xy[1]), float(xy[2])))
    return _hull([kicad_to_board(x, y) for x, y in pts])


def _arc_points(a, m, b, n: int = 12) -> list[tuple[float, float]]:
    """Points along the circular arc through a, m, b."""
    ax, ay = a
    bx, by = m
    cx, cy = b
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-9:
        return [a, m, b]
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / d
    r = math.hypot(ax - ux, ay - uy)
    t0, tm, t1 = (math.atan2(p[1] - uy, p[0] - ux) for p in (a, m, b))

    def ccw(s, e):
        return (e - s) % (2 * math.pi)
    span = ccw(t0, t1)
    sign = 1 if ccw(t0, tm) <= span else -1
    if sign < 0:
        span = 2 * math.pi - span
    return [(ux + r * math.cos(t0 + sign * span * i / n), uy + r * math.sin(t0 + sign * span * i / n))
            for i in range(n + 1)]


# ----------------------------------------------------------------------------- the case


@dataclass
class _Edge:
    a: tuple[float, float]
    b: tuple[float, float]

    @property
    def length(self) -> float:
        return math.hypot(self.b[0] - self.a[0], self.b[1] - self.a[1])

    @property
    def u(self) -> tuple[float, float]:
        n = self.length or 1.0
        return (self.b[0] - self.a[0]) / n, (self.b[1] - self.a[1]) / n

    def normal(self, inside: tuple[float, float]) -> tuple[float, float]:
        ux, uy = self.u
        n = (uy, -ux)
        mx, my = (self.a[0] + self.b[0]) / 2, (self.a[1] + self.b[1]) / 2
        if (inside[0] - mx) * n[0] + (inside[1] - my) * n[1] > 0:
            n = (-n[0], -n[1])
        return n                                     # pointing out of the board


@dataclass
class CaseModel:
    name: str
    hull: list[tuple[float, float]]
    thickness: float
    below: float
    above: float
    holes: list[tuple[float, float, float]] = field(default_factory=list)
    supports: list[tuple[float, float]] = field(default_factory=list)
    holddowns: list[tuple[float, float]] = field(default_factory=list)
    openings: list[dict] = field(default_factory=list)
    lid_holes: list[tuple[float, float, float, int, str]] = field(default_factory=list)   # x y d kind ref
    lid_slots: list[tuple[float, float, float, float, str]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


_CONNECTOR = re.compile(r"^(J|P|CN|USB|X|CON)\d", re.I)
_VERTICAL_HEADER = re.compile(r"(PinHeader|PinSocket|IDC-Header).*Vertical", re.I)
_HOLE = re.compile(r"MountingHole_(\d+(?:\.\d+)?)mm", re.I)


def _near(b: Body, x: float, y: float, r: float) -> bool:
    return b.x0 - r <= x <= b.x1 + r and b.y0 - r <= y <= b.y1 + r


def _model(board_path: Path, bodies: dict[str, Body], opt: CaseOptions) -> CaseModel:
    text = board_path.read_text(encoding="utf-8")
    bf = read_board(board_path)
    root = parse(text)
    gen = find(root, "general")
    t = float((find(gen, "thickness") or [0, 1.6])[1]) if gen is not None else 1.6
    hull = outline_hull(text)
    if len(hull) < 3:
        raise ValueError(f"{board_path.name}: no board outline on Edge.Cuts")
    cx = sum(p[0] for p in hull) / len(hull)
    cy = sum(p[1] for p in hull) / len(hull)
    notes: list[str] = []

    fitted = {r: b for r, b in bodies.items() if r in bf.parts and not bf.parts[r].dnp}
    missing = sorted(r for r, p in bf.parts.items()
                     if r not in bodies and not p.dnp and not re.match(r"(TestPoint|MountingHole|Fiducial)",
                                                                       p.footprint_name, re.I))
    if missing:
        notes.append(f"no 3D model for {', '.join(missing[:12])}{' ...' if len(missing) > 12 else ''}: "
                     f"assumed 3 mm tall -- check their height against the case")
        for r in missing:
            p = bf.parts[r]
            z0, z1 = (-3.0, 0.0) if p.bottom else (t, t + 3.0)
            fitted[r] = Body(r, p.x - 1.5, p.y - 1.5, p.x + 1.5, p.y + 1.5, z0, z1)
    tall = max((b.z1 - t for b in fitted.values()), default=0.0)
    deep = max((-b.z0 for b in fitted.values()), default=0.0)
    above = round(max(tall, 1.0) + opt.clearance, 2)
    below = round(max(deep, 1.0) + opt.clearance, 2)      # >= 2 mm: solder joints and pin ends
    m = CaseModel(bf.path.stem, hull, t, below, above, notes=notes)

    for _, p in sorted(bf.parts.items()):
        if hm := _HOLE.search(p.footprint_name):
            m.holes.append((p.x, p.y, float(hm.group(1))))
    if m.holes:                                    # pan-head screws (~2.4 mm for M3) must clear the lid too
        m.above = round(max(m.above, max(d for _, _, d in m.holes) * 0.75 + 0.6), 2)

    edges = [_Edge(hull[i], hull[(i + 1) % len(hull)]) for i in range(len(hull))]
    edges = [e for e in edges if e.length > 0.05]

    def reach(b: Body, e: _Edge) -> tuple[float, float, float]:
        """(how far the body reaches past the edge line, its span along the edge s0, s1)."""
        n = e.normal((cx, cy))
        corners = [(b.x0, b.y0), (b.x1, b.y0), (b.x1, b.y1), (b.x0, b.y1)]
        out = max((x - e.a[0]) * n[0] + (y - e.a[1]) * n[1] for x, y in corners)
        s = [(x - e.a[0]) * e.u[0] + (y - e.a[1]) * e.u[1] for x, y in corners]
        return out, min(s), max(s)

    keys = sorted(r for r, p in bf.parts.items() if re.search(r"(Cherry_MX|Kailh|_MX_|Choc)", p.footprint_name, re.I))
    if keys:
        notes.append(f"key switches ({len(keys)}): a keyboard needs a switch plate and a case made for it -- this "
                     f"is a plain box with the keys inside")
    for r, b in sorted(fitted.items()):
        p = bf.parts.get(r)
        header = bool(p and _VERTICAL_HEADER.search(p.footprint_name))
        for e in edges:
            out, s0, s1 = reach(b, e)
            if s1 < 0 or s0 > e.length:
                continue                                   # beside this edge, not at it
            if out > 0.1 or (out > -opt.edge_reach and _CONNECTOR.match(r) and not header):
                n = e.normal((cx, cy))
                mid = (s0 + s1) / 2
                px, py = e.a[0] + e.u[0] * mid, e.a[1] + e.u[1] * mid
                m.openings.append({"ref": r, "x": round(px, 3), "y": round(py, 3),
                                   "angle": round(math.degrees(math.atan2(-n[1], n[0])), 3),
                                   "width": round(s1 - s0 + 2 * 0.5, 3),
                                   "z0": round(max(b.z0 - t, -1.0), 3), "z1": round(b.z1 - t, 3),
                                   "out": round(max(out, 0.0), 3)})
        if p is None:
            continue
        kind = r.rstrip("0123456789").upper()
        w, h = b.x1 - b.x0, b.y1 - b.y0
        if any(o["ref"] == r for o in m.openings):
            continue
        if kind in ("SW", "S", "BTN") and b.z0 >= t - 0.5 and max(w, h) < 13 and r not in keys:
            m.lid_holes.append((round((b.x0 + b.x1) / 2, 3), round((b.y0 + b.y1) / 2, 3), 4.0, 0, r))
        elif kind in ("D", "LED") and re.search(r"LED", p.footprint_name, re.I) and b.z0 >= t - 0.5:
            d = min(4.0, max(2.0, min(w, h) - 1.0))         # a light hole a little smaller than the LED
            m.lid_holes.append((round((b.x0 + b.x1) / 2, 3), round((b.y0 + b.y1) / 2, 3), round(d, 1), 1, r))
        elif header and b.z1 > t + 3:
            m.lid_slots.append((round(b.x0 - 0.5, 3), round(b.y0 - 0.5, 3), round(b.x1 + 0.5, 3),
                                round(b.y1 + 0.5, 3), r))

    # where the board rests and where the lid holds it: spots ~1.5 mm in from the edge, every ~15 mm
    under = [b for b in fitted.values() if b.z0 < 0.05]
    over = [b for b in fitted.values() if b.z1 > t + 0.05]
    spots = []
    perimeter = sum(e.length for e in edges)
    count = max(4, round(perimeter / opt.spacing))
    walked, k = 0.0, 0
    for e in edges:                                    # evenly along the whole outline
        n = e.normal((cx, cy))
        while k < count and (k + 0.5) * perimeter / count <= walked + e.length:
            s = (k + 0.5) * perimeter / count - walked
            spots.append((e.a[0] + e.u[0] * s - n[0] * 1.5, e.a[1] + e.u[1] * s - n[1] * 1.5))
            k += 1
        walked += e.length
    near_hole = [(x, y, d) for x, y, d in m.holes]
    for x, y in spots:
        if any(math.hypot(x - hx, y - hy) < hd + 3 for hx, hy, hd in near_hole):
            continue
        if not any(_near(b, x, y, 1.6) for b in under):
            m.supports.append((round(x, 3), round(y, 3)))
        if not any(_near(b, x, y, 1.6) for b in over) and not any(
                math.hypot(x - o["x"], y - o["y"]) < o["width"] / 2 + 2 for o in m.openings):
            m.holddowns.append((round(x, 3), round(y, 3)))
    if not m.holes and len(m.supports) < 3:
        notes.append("few places under the board are free of parts: it rests on "
                     f"{len(m.supports)} post(s) -- add mounting holes (`board: {{mounting_holes: m3}}`) for a "
                     f"firm fit")
    return m


def _fmt(v: float) -> str:
    return f"{v:.3f}".rstrip("0").rstrip(".") if abs(v) >= 1e-9 else "0"


def _pts(points) -> str:
    return "[" + ", ".join("[" + ", ".join(_fmt(v) for v in p) + "]" for p in points) + "]"


def case_scad(m: CaseModel, opt: CaseOptions, version: str = "") -> str:
    """The OpenSCAD source: parameters, the measured data, then base(), lid() and the layout."""
    flip = [(x, -y) for x, y in m.hull]                 # board frame (y down) -> OpenSCAD (y up)
    holes = [(x, -y, d) for x, y, d in m.holes]
    openings = [[o["x"], -o["y"], o["angle"], o["width"], o["z0"], o["z1"], o["out"]] for o in m.openings]
    lid_holes = [(x, -y, d, k) for x, y, d, k, _ in m.lid_holes]
    slots = [(x0, -y1, x1, -y0) for x0, y0, x1, y1, _ in m.lid_slots]

    def names(items) -> str:
        return ", ".join(i["ref"] if isinstance(i, dict) else i[-1] for i in items) or "none"
    head = f"""// Enclosure for {m.name} -- written by pcbsmith{(' ' + version) if version else ''} (`pcbsmith case`).
// Heights come from the parts' KiCad 3D models: tallest part {_fmt(m.above - opt.clearance)} mm above the
// board, {_fmt(m.below - opt.clearance)} mm below. Openings in the wall: {names(m.openings)}.
// Holes in the lid: {names(m.lid_holes)}; slots: {names(m.lid_slots)}.
// Print base and lid flat side down (part = "both"); "assembly" shows the board in place.
// Check the fit before printing many: a test print of the base costs less than a wasted batch.

part = "both";          // [both, base, lid, assembly]
wall = {_fmt(opt.wall)};
floor_t = {_fmt(opt.floor)};     // floor and lid thickness
gap = {_fmt(opt.gap)};           // board edge to the inner wall
tol = {_fmt(opt.tol)};           // play of the lid's lip and tabs
board_t = {_fmt(m.thickness)};
below = {_fmt(m.below)};        // floor to the underside of the board
above = {_fmt(m.above)};        // top of the board to the lid
lip = 2.5;              // depth of the lid's lip in the rebate at the top of the walls
button_holes = true;    // holes in the lid over the push buttons
led_holes = true;       // light holes over the LEDs
header_slots = true;    // slots over vertical pin headers
pilot = 0.78;           // pilot hole in the standoffs, times the mounting hole (self-tapping screws)
post_d = 3;             // support posts under the board and hold-down posts in the lid
$fn = 48;

board = {_pts(flip)};
holes = {_pts(holes)};          // mounting holes [x, y, diameter]
supports = {_pts([(x, -y) for x, y in m.supports])};      // the board rests here (nothing below)
holddowns = {_pts([(x, -y) for x, y in m.holddowns])};    // the lid holds it here (nothing above)
openings = {_pts(openings)};    // [x, y at the edge, outward angle, width, z0, z1 above the board top, overhang]
lid_holes = {_pts(lid_holes)};  // [x, y, diameter, 0 button / 1 LED]
lid_slots = {_pts(slots)};      // [x0, y0, x1, y1]
"""
    body = """
z_board = floor_t + below;                 // underside of the board
z_top = z_board + board_t;                 // top of the board
height = z_top + above;                    // the base's walls; the lid sits on them

module outline(d) { offset(delta = d) polygon(board); }

module opening(o) {                       // a slot through the wall, open to the top
    translate([o[0], o[1], z_top + o[4] - 0.5])
        rotate([0, 0, o[2]])
            translate([-1, -o[3] / 2, 0])
                cube([gap + wall + 2, o[3], height]);
}

module base() {
    difference() {
        union() {
            difference() {
                linear_extrude(height) outline(gap + wall);
                translate([0, 0, floor_t]) linear_extrude(height) outline(gap);
            }
            for (h = holes) translate([h[0], h[1], 0]) cylinder(d = max(5, h[2] * 2), h = z_board);
            for (s = supports) translate([s[0], s[1], 0]) cylinder(d = post_d, h = z_board);
        }
        for (h = holes) translate([h[0], h[1], floor_t]) cylinder(d = h[2] * pilot, h = z_board);
        for (o = openings) opening(o);
        translate([0, 0, height - lip]) linear_extrude(lip + 1) outline(gap + wall / 2);   // rebate for the lid
    }
}

module slots2d() {                         // the openings, seen from above
    for (o = openings) translate([o[0], o[1]]) rotate(o[2]) translate([-1, -o[3] / 2]) square([gap + wall + 2, o[3]]);
}

// The lid is modelled the way it prints: outer face on the bed, lip and posts pointing up. Assembled
// it is turned over onto the base, so a height h above its inner face is above - h over the board.
module lid() {
    union() {
        linear_extrude(floor_t) difference() {
            outline(gap + wall);
            for (h = lid_holes) if ((h[3] == 0 && button_holes) || (h[3] == 1 && led_holes))
                translate([h[0], h[1]]) circle(d = h[2]);
            if (header_slots) for (s = lid_slots) translate([s[0], s[1]]) square([s[2] - s[0], s[3] - s[1]]);
        }
        translate([0, 0, floor_t]) linear_extrude(lip - tol) difference() {   // the lip: in the walls' rebate,
            outline(gap + wall / 2 - tol);                                    // clear of the board's edge
            outline(min(0.2, gap / 2));
            slots2d();
        }
        for (o = openings) tab(o);                    // close each opening above its connector
        for (s = holddowns) translate([s[0], s[1], floor_t]) cylinder(d = post_d, h = max(0, above - tol));
    }
}

module tab(o) {                                   // fills the opening from the wall top down to the part
    h = above - o[5] - 0.5;
    if (h > 0.2)
        translate([o[0], o[1], floor_t])
            rotate([0, 0, o[2]])
                translate([gap + tol, -o[3] / 2 + tol, 0])
                    cube([wall - 2 * tol, o[3] - 2 * tol, h]);
}

module board_slab() { color("green") translate([0, 0, z_board]) linear_extrude(board_t) polygon(board); }

span = max([for (p = board) p[0]]) - min([for (p = board) p[0]]) + 2 * (gap + wall) + 10;

if (part == "base") base();
else if (part == "lid") lid();
else if (part == "assembly") {
    base();
    board_slab();
    %translate([0, 0, height + floor_t]) mirror([0, 0, 1]) lid();
} else {
    base();
    translate([span, 0, 0]) lid();
}
"""
    return head + body


OPENSCAD_IMAGE = "openscad/openscad:2021.01"


def _openscad() -> list[str] | None:
    """OpenSCAD on the PATH, else its Docker image (run as the user, like kicad-cli, with no network)."""
    exe = shutil.which("openscad")
    if exe:
        return [exe]
    from .kicad import _docker_info
    docker, rootless = _docker_info()
    if docker:
        user = "0:0" if rootless or not hasattr(os, "getuid") else f"{os.getuid()}:{os.getgid()}"
        return [docker, "run", "--rm", "--network", "none", "--user", user, "-e", "HOME=/tmp",
                "-v", "{dir}:/w", "-w", "/w", OPENSCAD_IMAGE, "openscad"]
    return None


def write_case(target: str | Path, out: str | Path | None = None, options: CaseOptions | None = None,
               stl: bool = False, glb: str | Path | None = None, log=None) -> dict:
    """Measure the built board and write ``<name>-case.scad`` (and with ``stl`` the base and lid STLs).
    Returns {scad, stl: [...], notes, openings, lid_holes, heights}."""
    from . import __version__
    opt = options or CaseOptions()
    board = locate_board(target)
    glb_path = Path(glb) if glb else board.with_name(board.stem + "-case-models.glb")
    if not glb:
        from .kicad import KiCadCli
        if log:
            log("measuring the parts' 3D models (KiCad GLB export)")
        KiCadCli.detect().run(["pcb", "export", "glb", "-o", str(glb_path.resolve()), "--force", "--subst-models",
                               "--no-dnp", str(board.resolve())], board.parent.resolve(), timeout=900)
    bodies = glb_bodies(glb_path)
    if not glb:
        glb_path.unlink(missing_ok=True)
    m = _model(board, bodies, opt)
    scad = Path(out) if out else board.with_name(f"{board.stem}-case.scad")
    scad.write_text(case_scad(m, opt, __version__), encoding="utf-8")
    result = {"scad": str(scad), "stl": [], "notes": list(m.notes),
              "openings": [o["ref"] for o in m.openings], "lid_holes": [h[4] for h in m.lid_holes],
              "lid_slots": [s[4] for s in m.lid_slots], "mounting_holes": len(m.holes),
              "supports": len(m.supports), "holddowns": len(m.holddowns),
              "inside_height_mm": round(m.below + m.thickness + m.above, 2),
              "outside_mm": _outside(m, opt)}
    if stl:
        cmd = _openscad()
        if cmd is None:
            result["notes"].append("OpenSCAD not found (install it, or Docker for its image): open the .scad and "
                                   "export STL yourself")
            return result
        for part in ("base", "lid"):
            dest = scad.with_name(f"{scad.stem}-{part}.stl")
            args = [c.replace("{dir}", str(scad.parent.resolve())) for c in cmd] + \
                ["-D", f'part="{part}"', "-o", dest.name, scad.name]
            if log:
                log(f"OpenSCAD: {dest.name}")
            proc = subprocess.run(args, cwd=str(scad.parent), capture_output=True, text=True, timeout=900)
            if proc.returncode != 0 or not dest.is_file():
                result["notes"].append(f"OpenSCAD failed on the {part}: {(proc.stderr or proc.stdout)[-300:]}")
            else:
                result["stl"].append(str(dest))
    return result


def _outside(m: CaseModel, opt: CaseOptions) -> list[float]:
    xs = [p[0] for p in m.hull]
    ys = [p[1] for p in m.hull]
    grow = 2 * (opt.gap + opt.wall)
    return [round(max(xs) - min(xs) + grow, 1), round(max(ys) - min(ys) + grow, 1),
            round(opt.floor + m.below + m.thickness + m.above + opt.floor, 1)]
