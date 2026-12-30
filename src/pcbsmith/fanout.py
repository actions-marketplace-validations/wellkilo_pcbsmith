"""BGA fan-out: every inner ball gets a short track to its own via ("dog-bone"), so the autorouter
can reach the balls it could never squeeze a track to on the top layer.

The vias sit in the diagonal gap between four balls, all of a quadrant leaning the same way
(outwards from the package centre), so no two balls want the same gap. The outer ring escapes on the
surface and keeps its balls free; balls of a plane's net (ground, the 4-layer supply plane) get their
via whatever ring they are in. The via is the board's own if it fits the gap, otherwise the smallest the
fab makes; a pitch too fine for that is reported (it needs via-in-pad / microvias, not done here).
The tracks and vias go to Freerouting as fixed wiring, like the coupled differential pairs.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .board import Track, Via
from .geometry import to_board
from .spec import Component, Design

__all__ = ["Fanout", "fan_out", "is_bga"]


@dataclass
class Fanout:
    ref: str
    pitch: float
    via: tuple[float, float]                 # diameter, drill
    tracks: list[Track] = field(default_factory=list)
    vias: list[Via] = field(default_factory=list)
    note: str = ""


def _grid_pads(c: Component):
    pads = [p for p in c.footprint.pads if p.is_copper and p.kind == "smd" and p.shape in ("circle", "roundrect", "rect")]
    return pads


def is_bga(c: Component) -> bool:
    """A ball grid: 16+ small round SMD pads on one regular grid (or a footprint named like a BGA)."""
    pads = _grid_pads(c)
    if len(pads) < 16:
        return False
    if "BGA" in c.footprint.name.upper():
        return True
    if not all(p.shape == "circle" for p in pads):
        return False
    xs = sorted({round(p.x, 3) for p in pads})
    ys = sorted({round(p.y, 3) for p in pads})
    return len(xs) >= 4 and len(ys) >= 4 and len(xs) * len(ys) >= len(pads) * 0.8


def _pitch(pads) -> float:
    best = math.inf
    for i, a in enumerate(pads):
        for b in pads[i + 1:]:
            d = math.hypot(a.x - b.x, a.y - b.y)
            if 0.2 < d < best:
                best = d
    return round(best, 3)


def fan_out(design: Design) -> list[Fanout]:
    """Dog-bones for every BGA of the placed design."""
    out = []
    for c in design.components.values():
        if c.placed and is_bga(c):
            out.append(_fan_one(design, c))
    return out


def _fan_one(design: Design, c: Component) -> Fanout:
    r, fab = design.rules, design.fab
    pads = _grid_pads(c)
    pitch = _pitch(pads)
    ball = max(min(p.w, p.h) for p in pads)
    clearance = max(r.clearance, r.fine_clearance)
    gap = pitch * math.sqrt(2) / 2                       # ball centre to the diagonal gap's centre
    candidates = [(r.via_diameter, r.via_drill),
                  (max(fab.min_via_diameter, fab.min_via_drill + 2 * fab.min_via_ring), fab.min_via_drill)]
    via = next(((round(d, 3), round(h, 3)) for d, h in candidates if gap - d / 2 - ball / 2 >= clearance - 1e-9), None)
    res = Fanout(c.ref, pitch, via or candidates[-1])
    if via is None:
        res.note = (f"{c.ref}: {pitch:g} mm ball pitch is too fine for {fab.name}'s smallest standard via "
                    f"({candidates[-1][0]:g}/{candidates[-1][1]:g} mm) between the balls -- no fan-out; such BGAs "
                    f"need via-in-pad or microvias")
        return res
    xs = [p.x for p in pads]
    ys = [p.y for p in pads]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    planes = set(design.plane_nets().values()) if design.board.layers > 2 else set()
    width = min(r.track, max(r.fine_track, 0.2))
    layer = "B.Cu" if c.bottom else "F.Cu"
    for p in pads:
        net = design.net_of(c.ref, p.number)
        if not net:
            continue
        outer = min(abs(p.x - x0), abs(p.x - x1), abs(p.y - y0), abs(p.y - y1)) < pitch * 0.5
        if outer and not (design.nets[net].is_ground or net in planes):
            continue                                       # the outer ring escapes on the surface
        sx = 1.0 if p.x >= cx - 1e-6 else -1.0
        sy = 1.0 if p.y >= cy - 1e-6 else -1.0
        lx, ly = p.x + sx * pitch / 2, p.y + sy * pitch / 2
        bx, by = to_board(p.x, p.y, c.x, c.y, c.rot, c.bottom)
        vx, vy = to_board(lx, ly, c.x, c.y, c.rot, c.bottom)
        vx, vy = round(vx, 4), round(vy, 4)
        res.tracks.append(Track(net, layer, width, [(round(bx, 4), round(by, 4)), (vx, vy)]))
        res.vias.append(Via(net, vx, vy, via[0], via[1]))
    return res
