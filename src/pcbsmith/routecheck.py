"""Fast copper-clearance check of the autorouter's tracks and vias.

Freerouting approximates round shapes with polygons, and once in a while leaves a track a few
hundredths of a millimetre too close to a via of another net. KiCad's DRC catches that later; this
check catches it right after routing, so the board can simply be routed again.
"""

from __future__ import annotations

import math
from collections import defaultdict

from .board import Track, Via
from .spec import Design

__all__ = ["clearance_violations", "nudge_apart", "parallel_vias"]


def _net_clearance(design: Design, net: str) -> float:
    r = design.rules
    n = design.nets.get(net)
    klass = n.klass if n is not None else "Default"
    base = {"Fine": r.fine_clearance, "Diff": r.diff_gap}.get(klass, r.clearance)
    return max(base, n.clearance) if n is not None and n.clearance else base


def _pt_seg(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _seg_seg(a, b, c, d) -> float:
    """Distance between segments ab and cd (0 when they cross)."""
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    o1, o2, o3, o4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
    if ((o1 > 0) != (o2 > 0)) and ((o3 > 0) != (o4 > 0)) and o1 and o2 and o3 and o4:
        return 0.0
    return min(_pt_seg(*a, *c, *d), _pt_seg(*b, *c, *d), _pt_seg(*c, *a, *b), _pt_seg(*d, *a, *b))


def _closest(a, b, c, d) -> tuple[tuple[float, float], tuple[float, float], float]:
    """Closest points p on ab and q on cd, and their distance (segments that cross: distance 0)."""
    if _seg_seg(a, b, c, d) == 0.0:
        return a, a, 0.0
    best = None
    for p, (s0, s1) in ((a, (c, d)), (b, (c, d)), (c, (a, b)), (d, (a, b))):
        dx, dy = s1[0] - s0[0], s1[1] - s0[1]
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - s0[0]) * dx + (p[1] - s0[1]) * dy) / L2))
        q = (s0[0] + t * dx, s0[1] + t * dy)
        dist = math.hypot(p[0] - q[0], p[1] - q[1])
        if best is None or dist < best[2]:
            best = (p, q, dist) if p in (a, b) else (q, p, dist)
    return best


def _pad_items(design: Design) -> list[tuple]:
    """Copper pads as clearance items: a rounded rectangle is its inner rectangle's four edges with
    the corner radius as half width, a circle a point, an oval a segment."""
    from .geometry import rotate, to_board
    copper = design.copper_layers
    out = []
    for c in design.components.values():
        if not c.placed:
            continue
        for p in c.footprint.pads:
            if not p.is_copper:
                continue
            net = design.net_of(c.ref, p.number) or f"(no net) {c.ref}.{p.number}"
            if p.kind == "thru_hole" or p.through:
                layers = copper
            else:
                layers = [("B.Cu" if lay == "F.Cu" else "F.Cu") if c.bottom else lay
                          for lay in p.copper_layers() if lay in ("F.Cu", "B.Cu")]
            w, h = p.w, p.h
            if p.shape == "circle":
                r, iw, ih = w / 2, 0.0, 0.0
            elif p.shape == "oval":
                r = min(w, h) / 2
                iw, ih = w - 2 * r, h - 2 * r
            elif p.shape == "roundrect":
                r = p.rratio * min(w, h)
                iw, ih = w - 2 * r, h - 2 * r
            else:
                r, iw, ih = 0.0, w, h

            pts = []
            for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                lx, ly = rotate(sx * iw / 2, sy * ih / 2, p.angle)
                pts.append(to_board(p.x + lx, p.y + ly, c.x, c.y, c.rot, c.bottom))
            segs = list(zip(pts, pts[1:] + pts[:1])) if iw > 1e-9 and ih > 1e-9 else [(pts[0], pts[2])]
            label = f"pad {p.number} [{net}] of {c.ref}"
            for lay in layers:
                for a, b in segs:
                    out.append((lay, net, a, b, r, label, ("p",)))
    return out


def _violations(design: Design, tracks: list[Track], vias: list[Via], tol: float):
    """[(item i, item j, gap, needed)] plus the items: (layer, net, a, b, half width, label, owner),
    owner = ("t", track index, segment index), ("v", via index) or ("p",) for a pad. Pad against pad
    is the footprint's business, not the router's, and is not checked."""
    copper = design.copper_layers
    items = []
    for ti, t in enumerate(tracks):
        for si, (a, b) in enumerate(zip(t.points, t.points[1:])):
            items.append((t.layer, t.net, a, b, t.width / 2, f"track [{t.net}] on {t.layer}", ("t", ti, si)))
    for vi, v in enumerate(vias):
        i0, i1 = sorted((copper.index(v.layers[0]), copper.index(v.layers[1])))
        for lay in copper[i0:i1 + 1]:
            items.append((lay, v.net, (v.x, v.y), (v.x, v.y), v.diameter / 2,
                          f"via [{v.net}] at ({v.x:.2f}, {v.y:.2f})", ("v", vi)))
    items += _pad_items(design)
    reach = max((_net_clearance(design, n) for n in design.nets), default=0.2)
    cell = 1.0
    grid: dict[tuple, list[int]] = defaultdict(list)
    for i, (lay, _net, a, b, hw, _l, _o) in enumerate(items):
        r = hw + reach
        for gx in range(math.floor((min(a[0], b[0]) - r) / cell), math.floor((max(a[0], b[0]) + r) / cell) + 1):
            for gy in range(math.floor((min(a[1], b[1]) - r) / cell), math.floor((max(a[1], b[1]) + r) / cell) + 1):
                grid[(lay, gx, gy)].append(i)
    clear = {n: _net_clearance(design, n) for n in {it[1] for it in items}}     # (no net): default
    seen: set[tuple[int, int]] = set()
    out = []
    for idxs in grid.values():
        for k, i in enumerate(idxs):
            li, ni, ai, bi, hi = items[i][:5]
            pad_i = items[i][6][0] == "p"
            for j in idxs[k + 1:]:
                lj, nj, aj, bj, hj = items[j][:5]
                if ni == nj or (i, j) in seen or (pad_i and items[j][6][0] == "p"):
                    continue
                seen.add((i, j))
                need = max(clear[ni], clear[nj])
                gap = _seg_seg(ai, bi, aj, bj) - hi - hj
                if gap < need - tol:
                    out.append((i, j, gap, need))
    return out, items


def clearance_violations(design: Design, tracks: list[Track], vias: list[Via], tol: float = 0.0005) -> list[str]:
    """Track/via pairs of different nets closer than their netclass clearance (KiCad's rule: the
    larger of the two netclasses' clearances)."""
    viols, items = _violations(design, tracks, vias, tol)
    return [f"{items[i][5]} and {items[j][5]}: {gap:.3f} mm < {need:.3f} mm" for i, j, gap, need in viols]


def _nudges(si: int, a, b, p, q, dist: float, shift: float):
    """Ways to move segment ``si`` (a-b) so that its point p gets ``shift`` further from q, smallest
    change first: the nearer corner alone -- away from q, or slid along the segment -- then the far
    corner (a pivot about the near one), then the whole segment. Each is [(vertex, (dx, dy))]."""
    nx, ny = (p[0] - q[0]) / dist, (p[1] - q[1]) / dist
    L = math.dist(a, b)
    out = []
    if L > 1e-9:
        t = math.dist(a, p) / L                    # where p sits on the segment, 0 at a
        ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
        for k, frac, sign in ((si, 1 - t, 1.0), (si + 1, t, -1.0)):
            if frac > 0.25:                        # moving this corner moves p by frac of it
                d = min(shift / frac, 0.05)
                out.append([(k, (nx * d, ny * d))])
            if frac > 0.999:                       # p is this corner: slide it along the segment
                out += [[(k, (sign * ux * shift * m, sign * uy * shift * m))] for m in (1.5, 2.5, 4.0)]
    out.append([(si, (nx * shift, ny * shift)), (si + 1, (nx * shift, ny * shift))])
    return out


def nudge_apart(design: Design, tracks: list[Track], vias: list[Via], tol: float = 0.0005) -> int:
    """Fix the autorouter's near misses (a track a few micrometres too close to other copper) by moving
    the offending segment away by the shortfall plus a hair -- kept only when that leaves fewer
    violations and creates none. A shift this small keeps every end on its pad or via. Returns the
    number of violations fixed."""
    viols, items = _violations(design, tracks, vias, tol)
    start = len(viols)
    for _ in range(4):
        if not viols:
            break
        progress = False
        for i, j, gap, need in viols:
            shortfall = need - gap
            if shortfall > 0.05:                  # not a near miss: leave it to a re-route
                continue
            for mover, other in ((j, i), (i, j)):
                owner = items[mover][6]
                if owner[0] != "t":
                    continue
                ti, si = owner[1], owner[2]
                a, b = items[mover][2], items[mover][3]
                p, q, dist = _closest(a, b, items[other][2], items[other][3])
                if dist <= 1e-9:
                    continue
                old = list(tracks[ti].points)
                before = {(x, y) for x, y, _g, _n in viols}
                for moves in _nudges(si, a, b, p, q, dist, shortfall + 0.003):
                    pts = list(old)
                    for k, (dx, dy) in moves:
                        pts[k] = (round(pts[k][0] + dx, 4), round(pts[k][1] + dy, 4))
                    tracks[ti].points = pts
                    trial, _ = _violations(design, tracks, vias, tol)
                    if len(trial) < len(viols) and {(x, y) for x, y, _g, _n in trial} <= before:
                        viols, items = _violations(design, tracks, vias, tol)
                        progress = True
                        break
                    tracks[ti].points = old
                if progress:
                    break
            if progress:
                break
        if not progress:
            break
    return start - len(viols)


def _inside(design: Design, x: float, y: float, r: float) -> bool:
    """A via of radius ``r`` at (x, y) keeps the edge clearance, stays off cut-outs and keep-outs."""
    from .geometry import box_hits_cutout, box_in_polygon, point_in_polygon, to_board
    b = design.board
    e = design.rules.edge_clearance + r
    box = (x - r, y - r, x + r, y + r)
    if b.shape == "round":
        if math.hypot(x - b.width / 2, y - b.width / 2) > b.width / 2 - e:
            return False
    elif b.shape == "polygon":
        if not box_in_polygon(box, b.outline, design.rules.edge_clearance):
            return False
    elif not (e <= x <= b.width - e and e <= y <= b.height - e):
        return False
    if any(box_hits_cutout(box, cut, design.rules.edge_clearance) for cut in b.cutouts):
        return False
    for c in design.components.values():
        for _layers, poly in c.footprint.keepouts:
            pts = [to_board(px, py, c.x, c.y, c.rot, c.bottom) for px, py in poly]
            if point_in_polygon(x, y, pts) or any(_pt_seg(x, y, *a, *q) < r for a, q in zip(pts, pts[1:] + pts[:1])):
                return False
    return True


def parallel_vias(design: Design, tracks: list[Track], vias: list[Via]) -> tuple[int, list[str]]:
    """Nets with a declared current (`currents:`): where they change layer through a via that cannot
    carry it (IPC-2221: a 0.3 mm via ~0.9 A), add vias right beside it, joined to it on both layers by
    short pieces of track -- only where that keeps every clearance and stays off pads. Changes
    ``tracks`` and ``vias`` in place; returns (vias added, notes for the places with no room)."""
    from .scope import track_current
    added, notes = 0, []
    if not any(n.current for n in design.nets.values()):
        return 0, []
    r = design.rules
    pads = _pad_items(design)
    base = len(clearance_violations(design, tracks, vias))
    for net in sorted((n for n in design.nets.values() if n.current and not n.is_ground), key=lambda n: n.name):
        for v in [v for v in vias if v.net == net.name]:
            per = track_current(math.pi * v.drill, copper_um=25.0, inner=True)
            need = math.ceil(net.current / per - 1e-9)
            near = [o for o in vias if o.net == net.name and math.hypot(o.x - v.x, o.y - v.y) < 2.5 * v.diameter]
            if len(near) >= need:
                continue
            layers = sorted({t.layer for t in tracks if t.net == net.name and len(t.points) >= 2 and
                             any(math.hypot(p[0] - v.x, p[1] - v.y) < 0.01 for p in (t.points[0], t.points[-1]))})
            if len(layers) < 2:                 # it joins a pour or a plane, not two tracks: leave it
                continue
            w = net.width or r.power_track           # the link between vias is part of the current path
            for _ in range(need - len(near)):
                spot = None
                for dist in (v.diameter + _net_clearance(design, net.name) + 0.05, 1.5 * v.diameter + 0.4):
                    for k in range(12):
                        a = math.radians(30 * k)
                        cx, cy = round(v.x + dist * math.cos(a), 4), round(v.y + dist * math.sin(a), 4)
                        if not _inside(design, cx, cy, v.diameter / 2):
                            continue
                        # never on a pad (solder would wick into the hole), of any net
                        if any(lay in layers and _pt_seg(cx, cy, *pa, *pb) < v.diameter / 2 + hw + 0.05
                               for lay, _n, pa, pb, hw, _l, _o in pads):
                            continue
                        new_v = Via(net.name, cx, cy, v.diameter, v.drill, v.layers)
                        stubs = [Track(net.name, lay, w, [(v.x, v.y), (cx, cy)]) for lay in layers]
                        if len(clearance_violations(design, tracks + stubs, vias + [new_v])) > base:
                            continue
                        spot = (new_v, stubs)
                        break
                    if spot:
                        break
                if spot is None:
                    notes.append(f"{net.name}: no room for another via beside ({v.x:.1f}, {v.y:.1f})")
                    break
                vias.append(spot[0])
                tracks.extend(spot[1])
                added += 1
    return added, notes
