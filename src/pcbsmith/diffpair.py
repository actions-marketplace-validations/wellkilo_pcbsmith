"""Differential pairs after routing: measure both nets and match their lengths.

Freerouting routes the two nets of a pair independently (with the pair's width and gap), so their
lengths differ a little. We then add a serpentine ("trombone") to the shorter net, on its longest
straight segment and on the side away from its partner, after checking clearance against every
other piece of copper, the holes and the board edge. KiCad's DRC re-checks the result with a
``skew`` rule (see ``board.write_rules``).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from .board import Track, Via, flip_layer
from .geometry import to_board
from .spec import Design, DiffPair

__all__ = ["PairResult", "GroupResult", "net_length", "match_pairs", "match_groups"]

Pt = tuple[float, float]


@dataclass
class PairResult:
    name: str
    nets: tuple[str, str]
    width: float
    gap: float
    impedance: float
    est_impedance: float | None
    controlled: bool
    length: tuple[float, float] = (0.0, 0.0)
    skew_before: float = 0.0
    skew: float = 0.0
    max_skew: float = 0.5
    meanders: int = 0
    ok: bool = True
    note: str = ""
    vias: tuple[int, int] = (0, 0)
    auto: bool = False
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"name": self.name, "nets": list(self.nets), "width_mm": self.width, "gap_mm": self.gap,
                "target_ohm": self.impedance, "estimated_ohm": self.est_impedance,
                "impedance_controlled": self.controlled, "length_mm": [round(v, 3) for v in self.length],
                "skew_mm": round(self.skew, 3), "skew_before_mm": round(self.skew_before, 3),
                "max_skew_mm": self.max_skew, "meanders": self.meanders, "vias": list(self.vias),
                "ok": self.ok, "auto": self.auto, **({"note": self.note} if self.note else {})}


# ---------------------------------------------------------------------- geometry

def _seg_len(a: Pt, b: Pt) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _pt_seg(p: Pt, a: Pt, b: Pt) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    L2 = dx * dx + dy * dy
    if L2 < 1e-18:
        return _seg_len(p, a)
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _cross(o: Pt, a: Pt, b: Pt) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _intersects(a: Pt, b: Pt, c: Pt, d: Pt) -> bool:
    d1, d2, d3, d4 = _cross(c, d, a), _cross(c, d, b), _cross(a, b, c), _cross(a, b, d)
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0))


def _seg_seg(a: Pt, b: Pt, c: Pt, d: Pt) -> float:
    if _intersects(a, b, c, d):
        return 0.0
    return min(_pt_seg(a, c, d), _pt_seg(b, c, d), _pt_seg(c, a, b), _pt_seg(d, a, b))


def _inside(p: Pt, poly: list[Pt]) -> bool:
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        (xi, yi), (xj, yj) = poly[i], poly[j]
        if (yi > p[1]) != (yj > p[1]) and p[0] < (xj - xi) * (p[1] - yi) / (yj - yi + 1e-300) + xi:
            inside = not inside
        j = i
    return inside


@dataclass
class _Obstacle:
    layers: set[str]
    net: str | None
    kind: str                      # "seg" (a, b, half-width) | "circle" (c, r) | "poly" (points)
    a: Pt = (0.0, 0.0)
    b: Pt = (0.0, 0.0)
    r: float = 0.0
    poly: list[Pt] = field(default_factory=list)
    bbox: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)

    def distance(self, a: Pt, b: Pt) -> float:
        """Edge-to-edge distance from the centre line a-b (callers subtract the track half-width)."""
        if self.kind == "seg":
            return _seg_seg(a, b, self.a, self.b) - self.r
        if self.kind == "circle":
            return _pt_seg(self.a, a, b) - self.r
        if _inside(a, self.poly) or _inside(b, self.poly):
            return -1.0
        n = len(self.poly)
        return min(_seg_seg(a, b, self.poly[i], self.poly[(i + 1) % n]) for i in range(n))


def _bbox(points: list[Pt], grow: float) -> tuple[float, float, float, float]:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs) - grow, min(ys) - grow, max(xs) + grow, max(ys) + grow)


def _obstacles(design: Design, tracks: list[Track], vias: list[Via]) -> list[_Obstacle]:
    copper = set(design.copper_layers)
    out: list[_Obstacle] = []
    for t in tracks:
        for a, b in zip(t.points, t.points[1:]):
            out.append(_Obstacle({t.layer}, t.net, "seg", a, b, t.width / 2, bbox=_bbox([a, b], t.width / 2)))
    for v in vias:
        out.append(_Obstacle(copper, v.net, "circle", (v.x, v.y), r=v.diameter / 2,
                             bbox=_bbox([(v.x, v.y)], v.diameter / 2)))
    for c in design.components.values():
        if not c.placed:
            continue
        for p in c.footprint.pads:
            if p.kind == "np_thru_hole":
                d = max(p.drill[0] if p.drill else 0.0, p.w, p.h)
                cx, cy = to_board(p.x, p.y, c.x, c.y, c.rot, c.bottom)
                out.append(_Obstacle(copper, None, "circle", (cx, cy), r=d / 2, bbox=_bbox([(cx, cy)], d / 2)))
                continue
            if not p.is_copper:
                continue
            if p.kind == "thru_hole" or any(lay in ("*.Cu", "F&B.Cu") for lay in p.layers):
                layers = set(copper)
            else:
                layers = {flip_layer(lay) if c.bottom else lay for lay in p.layers if lay in ("F.Cu", "B.Cu")}
            net = design.net_of(c.ref, p.number) if p.number else None
            cx, cy = to_board(p.x, p.y, c.x, c.y, c.rot, c.bottom)
            if p.shape == "circle":
                out.append(_Obstacle(layers, net, "circle", (cx, cy), r=p.w / 2, bbox=_bbox([(cx, cy)], p.w / 2)))
                continue
            ang = (c.rot - p.angle) if c.bottom else (c.rot + p.angle)
            corners = []
            for dx, dy in ((-p.w / 2, -p.h / 2), (p.w / 2, -p.h / 2), (p.w / 2, p.h / 2), (-p.w / 2, p.h / 2)):
                corners.append(to_board(dx, dy, cx, cy, ang))
            out.append(_Obstacle(layers, net, "poly", poly=corners, bbox=_bbox(corners, 0.0)))
    for c in design.components.values():
        for layers, poly in c.footprint.keepouts:
            pts = [to_board(x, y, c.x, c.y, c.rot, c.bottom) for x, y in poly]
            if any(lay in ("*.Cu", "F&B.Cu") for lay in layers):
                lays = set(copper)
            else:
                lays = {flip_layer(lay) if c.bottom else lay for lay in layers} & copper
            out.append(_Obstacle(lays, None, "poly", poly=pts, bbox=_bbox(pts, 0.0)))
    return out


# ---------------------------------------------------------------------- lengths

def net_length(tracks: list[Track], vias: list[Via], net: str, via_len: float = 0.0) -> float:
    """Routed length of a net: all its track segments plus the stack height per via (as KiCad
    counts it). KiCad's own figure can still differ slightly at pads -- see :func:`kicad_offsets`."""
    total = sum(_seg_len(a, b) for t in tracks if t.net == net for a, b in zip(t.points, t.points[1:]))
    return total + via_len * sum(1 for v in vias if v.net == net)


def _bumps(a: Pt, b: Pt, t0: float, n_bumps: int, pitch: float, amp: float, side: float) -> list[Pt]:
    L = _seg_len(a, b)
    ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
    nx, ny = -uy * side, ux * side

    def at(t: float, h: float) -> Pt:
        return (round(a[0] + ux * t + nx * h, 4), round(a[1] + uy * t + ny * h, 4))

    pts: list[Pt] = []
    for k in range(n_bumps):
        s = t0 + 2 * k * pitch
        pts += [at(s, 0.0), at(s, amp), at(s + pitch, amp), at(s + pitch, 0.0)]
    return pts


def _fits(new_pts: list[Pt], layer: str, half: float, net: str, partner: str, obstacles: list[_Obstacle],
          clearance: float, gap: float, inner: tuple[float, float, float, float]) -> bool:
    for (x, y) in new_pts:
        if not (inner[0] + half <= x <= inner[2] - half and inner[1] + half <= y <= inner[3] - half):
            return False
    segs = list(zip(new_pts, new_pts[1:]))
    bx = _bbox(new_pts, half + clearance + 0.05)
    for o in obstacles:
        if o.net == net or layer not in o.layers:
            continue
        if o.bbox[0] > bx[2] or o.bbox[2] < bx[0] or o.bbox[1] > bx[3] or o.bbox[3] < bx[1]:
            continue
        need = (gap if o.net == partner else clearance) + 0.02
        for a, b in segs:
            if o.distance(a, b) - half < need:
                return False
    return True


def _tune(design: Design, dp: DiffPair, tracks: list[Track], vias: list[Via], net: str, partner: str,
          need: float, obstacles: list[_Obstacle]) -> tuple[float, int]:
    """Add up to ``need`` mm to ``net`` with serpentines. Returns (added length, bumps placed)."""
    r = design.rules
    clearance = max(r.clearance, dp.gap)
    inner = (r.edge_clearance, r.edge_clearance, design.board.width - r.edge_clearance,
             design.board.height - r.edge_clearance)
    added, placed = 0.0, 0
    partner_pts = [p for t in tracks if t.net == partner for p in t.points]
    tried: set[tuple] = set()
    while need - added >= 0.02:
        # (re)collect the straight segments after every insertion: inserting bumps splits segments
        cands = []
        for ti, t in enumerate(tracks):
            if t.net != net:
                continue
            for si, (a, b) in enumerate(zip(t.points, t.points[1:])):
                key = (t.layer, a, b)
                if key not in tried:
                    cands.append((_seg_len(a, b), ti, si, key))
        cands.sort(key=lambda c: -c[0])
        progress = False
        for L, ti, si, key in cands:
            tried.add(key)
            t = tracks[ti]
            before = len(t.points)
            if _bump_segment(t, si, L, need - added, net, partner, partner_pts, obstacles,
                             clearance, dp.gap, inner, out := []):
                added += out[0]
                placed += out[1]
                progress = True
                # never put bumps on bumps: only the straight pieces left of the old segment stay candidates
                new = t.points[si + 1:si + 1 + len(t.points) - before]
                tried.update((t.layer, a, b) for a, b in zip(new, new[1:]))
                break
        if not progress:
            break
    return added, placed


def _bump_segment(t: Track, si: int, L: float, remaining: float, net: str, partner: str, partner_pts: list[Pt],
                  obstacles: list[_Obstacle], clearance: float, gap: float, inner, out: list) -> bool:
    """Try to put serpentine bumps on segment ``si`` of track ``t``; on success append
    (added length, bump count) to ``out``."""
    w = t.width
    a, b = t.points[si], t.points[si + 1]
    pitch = max(2.5 * w, w + clearance + 0.1)      # leg spacing (centre to centre)
    margin = max(0.2, w / 2 + 0.05)
    n_fit = int((L - 2 * margin + pitch) // (2 * pitch))
    if n_fit < 1 or L < 1e-6:
        return False
    mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    nx, ny = -(b[1] - a[1]) / L, (b[0] - a[0]) / L
    side_pref = 1.0
    if partner_pts:        # bump away from the partner trace first
        q = min(partner_pts, key=lambda p: (p[0] - mid[0]) ** 2 + (p[1] - mid[1]) ** 2)
        side_pref = -1.0 if (q[0] - mid[0]) * nx + (q[1] - mid[1]) * ny > 0 else 1.0
    # fewest, tallest bumps that fit; then smaller ones; then fewer of them
    for max_amp in (2.0, 1.5, 1.0, 0.6, 0.35):
        for n_bumps in sorted({min(n_fit, max(1, math.ceil(remaining / (2 * max_amp)))), 1}, reverse=True):
            amp = min(remaining / (2 * n_bumps), max_amp)
            if amp < 0.01:
                return False
            span = (2 * n_bumps - 1) * pitch
            free_len = L - 2 * margin - span
            offsets = sorted({round(margin + free_len * f, 3) for f in (0.5, 0.25, 0.75, 0.0, 1.0)},
                             key=lambda o: abs(o - (margin + free_len / 2)))
            for side in (side_pref, -side_pref):
                for t0 in offsets:
                    pts = _bumps(a, b, t0, n_bumps, pitch, amp, side)
                    if _fits(pts, t.layer, w / 2, net, partner, obstacles, clearance, gap, inner):
                        t.points[si + 1:si + 1] = pts
                        for p0, p1 in zip(pts, pts[1:]):
                            obstacles.append(_Obstacle({t.layer}, net, "seg", p0, p1, w / 2,
                                                       bbox=_bbox([p0, p1], w / 2)))
                        out += [2 * amp * n_bumps, n_bumps]
                        return True
    return False


def match_pairs(design: Design, tracks: list[Track], vias: list[Via],
                offsets: dict[str, float] | None = None) -> list[PairResult]:
    """Report and length-match every differential pair (modifies ``tracks`` in place).

    ``offsets`` (net -> mm) corrects our length estimate towards KiCad's own measurement; see
    :func:`kicad_offsets`."""
    offsets = offsets or {}
    if not design.diff_pairs:
        return []
    via_len = design.board.thickness      # KiCad counts the full stack height per via
    obstacles: list[_Obstacle] | None = None
    results = []
    for dp in design.diff_pairs:
        res = PairResult(name=dp.name, nets=(dp.p, dp.n), width=dp.width, gap=dp.gap, impedance=dp.impedance,
                         est_impedance=dp.est_impedance, controlled=dp.controlled, max_skew=dp.max_skew,
                         auto=dp.auto)
        lp = net_length(tracks, vias, dp.p, via_len) + offsets.get(dp.p, 0.0)
        ln = net_length(tracks, vias, dp.n, via_len) + offsets.get(dp.n, 0.0)
        res.vias = (sum(1 for v in vias if v.net == dp.p), sum(1 for v in vias if v.net == dp.n))
        res.skew_before = abs(lp - ln)
        if lp == 0 or ln == 0:
            res.length, res.skew, res.ok = (lp, ln), res.skew_before, False
            res.note = "not routed"
            results.append(res)
            continue
        target = min(dp.max_skew / 4, 0.1)        # aim well inside the tolerance
        if res.skew_before > target:
            if obstacles is None:
                obstacles = _obstacles(design, tracks, vias)
            short, partner = (dp.p, dp.n) if lp < ln else (dp.n, dp.p)
            _, res.meanders = _tune(design, dp, tracks, vias, short, partner, res.skew_before, obstacles)
            lp = net_length(tracks, vias, dp.p, via_len) + offsets.get(dp.p, 0.0)
            ln = net_length(tracks, vias, dp.n, via_len) + offsets.get(dp.n, 0.0)
        res.length = (round(lp, 3), round(ln, 3))
        res.skew = abs(lp - ln)
        res.ok = res.skew <= dp.max_skew + 1e-6
        if not res.ok:
            res.note = "no room for a serpentine on the shorter net; give the pair more space or raise max_skew"
        results.append(res)
    return results


@dataclass
class GroupResult:
    name: str
    nets: list[str]
    max_skew: float
    lengths: dict[str, float] = field(default_factory=dict)
    skew_before: float = 0.0
    skew: float = 0.0
    meanders: int = 0
    ok: bool = False
    note: str = ""

    def to_dict(self) -> dict:
        return {"name": self.name, "nets": self.nets, "max_skew_mm": self.max_skew,
                "length_mm": {k: round(v, 3) for k, v in self.lengths.items()},
                "skew_before_mm": round(self.skew_before, 3), "skew_mm": round(self.skew, 3),
                "meanders": self.meanders, "ok": self.ok, "note": self.note}


@dataclass
class _Clearance:            # what _tune needs of a "pair": the gap to its partner (none here)
    gap: float


def match_groups(design: Design, tracks: list[Track], vias: list[Via],
                 offsets: dict[str, float] | None = None) -> list[GroupResult]:
    """Length-match every length group (a parallel bus): serpentines on the shorter nets until all are
    within ``max_skew`` of the longest (modifies ``tracks`` in place)."""
    offsets = offsets or {}
    if not design.length_groups:
        return []
    via_len = design.board.thickness
    obstacles: list[_Obstacle] | None = None
    results = []
    for g in design.length_groups:
        res = GroupResult(name=g.name, nets=list(g.nets), max_skew=g.max_skew)

        def lengths(nets: list[str] = g.nets) -> dict[str, float]:
            return {n: net_length(tracks, vias, n, via_len) + offsets.get(n, 0.0) for n in nets}
        lens = lengths()
        missing = [n for n, v in lens.items() if v <= 0]
        res.skew_before = max(lens.values()) - min(lens.values())
        if missing:
            res.lengths, res.skew, res.ok = lens, res.skew_before, False
            res.note = f"not routed: {', '.join(missing)}"
            results.append(res)
            continue
        target = max(lens.values())
        aim = min(g.max_skew / 4, 0.25)            # end well inside the tolerance
        for n in sorted(g.nets, key=lambda k: lens[k]):
            need = target - lens[n] - aim
            if need <= 0.02:
                continue
            if obstacles is None:
                obstacles = _obstacles(design, tracks, vias)
            _, bumps = _tune(design, _Clearance(design.rules.clearance), tracks, vias, n, "", need, obstacles)
            res.meanders += bumps
        res.lengths = lengths()
        res.skew = max(res.lengths.values()) - min(res.lengths.values())
        res.ok = res.skew <= g.max_skew + 1e-6
        if not res.ok:
            short = min(res.lengths, key=res.lengths.get)
            res.note = f"no room for serpentines on {short}; give the bus more space or raise max_skew"
        results.append(res)
    return results


_SKEW_RE = re.compile(r"target net length ([\d.]+) mm \(from ([^)]+)\); actual ([\d.]+) mm")


def kicad_offsets(design: Design, tracks: list[Track], vias: list[Via], drc_items) -> dict[str, float]:
    """KiCad's DRC measures net lengths slightly differently from us (pad entry, via heights). From
    its ``skew_out_of_range`` violations work out, per net, how far our numbers are off."""
    via_len = design.board.thickness
    out: dict[str, float] = {}
    for v in drc_items:
        if getattr(v, "type", "") != "skew_out_of_range":
            continue
        m = _SKEW_RE.search(v.description or "")
        nets = re.findall(r"\[([^\]]+)\]", " ".join(i.get("description", "") for i in v.items))
        if not m or not nets:
            continue
        target, target_net, actual = float(m.group(1)), m.group(2).strip(), float(m.group(3))
        actual_net = nets[0]
        for net, kicad_len in ((target_net, target), (actual_net, actual)):
            if net not in out:
                out[net] = kicad_len - net_length(tracks, vias, net, via_len)
    return out
