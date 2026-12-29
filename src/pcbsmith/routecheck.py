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

__all__ = ["clearance_violations"]


def _net_clearance(design: Design, net: str) -> float:
    r = design.rules
    n = design.nets.get(net)
    klass = n.klass if n is not None else "Default"
    return {"Fine": r.fine_clearance, "Diff": r.diff_gap}.get(klass, r.clearance)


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


def clearance_violations(design: Design, tracks: list[Track], vias: list[Via], tol: float = 0.002) -> list[str]:
    """Track/via pairs of different nets closer than their netclass clearance (KiCad's rule: the
    larger of the two netclasses' clearances)."""
    copper = design.copper_layers
    items = []          # (layer, net, a, b, half width, label)
    for t in tracks:
        for a, b in zip(t.points, t.points[1:]):
            items.append((t.layer, t.net, a, b, t.width / 2, f"track [{t.net}] on {t.layer}"))
    for v in vias:
        i0, i1 = sorted((copper.index(v.layers[0]), copper.index(v.layers[1])))
        for lay in copper[i0:i1 + 1]:
            items.append((lay, v.net, (v.x, v.y), (v.x, v.y), v.diameter / 2, f"via [{v.net}] at ({v.x:.2f}, {v.y:.2f})"))
    reach = max((_net_clearance(design, n) for n in design.nets), default=0.2)
    cell = 1.0
    grid: dict[tuple, list[int]] = defaultdict(list)
    for i, (lay, _net, a, b, hw, _l) in enumerate(items):
        r = hw + reach
        for gx in range(math.floor((min(a[0], b[0]) - r) / cell), math.floor((max(a[0], b[0]) + r) / cell) + 1):
            for gy in range(math.floor((min(a[1], b[1]) - r) / cell), math.floor((max(a[1], b[1]) + r) / cell) + 1):
                grid[(lay, gx, gy)].append(i)
    clear = {n: _net_clearance(design, n) for n in {it[1] for it in items}}
    seen: set[tuple[int, int]] = set()
    out = []
    for idxs in grid.values():
        for k, i in enumerate(idxs):
            li, ni, ai, bi, hi, labi = items[i]
            for j in idxs[k + 1:]:
                lj, nj, aj, bj, hj, labj = items[j]
                if ni == nj or (i, j) in seen:
                    continue
                seen.add((i, j))
                need = max(clear[ni], clear[nj])
                gap = _seg_seg(ai, bi, aj, bj) - hi - hj
                if gap < need - tol:
                    out.append(f"{labi} and {labj}: {gap:.3f} mm < {need:.3f} mm")
    return out
