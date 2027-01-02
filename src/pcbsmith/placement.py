"""Automatic component placement.

Greedy constructive placement followed by a few improvement passes:

1. fixed parts (``at: [x, y]``) and mounting holes,
2. edge parts (``edge: left``): rotated so the connector faces outwards, then slid
   along the edge,
3. everything else, most-connected first; each part is tried in all four
   rotations at grid positions spiralling out from the centroid of the pads it
   connects to, and the pose with the lowest weighted half-perimeter wire length
   (HPWL) that does not overlap anything wins.

Board-local coordinates: origin at the top-left board corner, mm, +y down.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .geometry import (
    Box,
    box_hits_cutout,
    box_in_polygon,
    contains,
    convex_overlap,
    in_circle,
    inflate,
    local_box,
    overlaps,
    point_in_polygon,
    rotate,
    to_board,
    translate_box,
)
from .spec import Component, Design

__all__ = ["place", "PlacementError", "PlacementResult", "estimate_board_size", "pad_positions", "occupancy_local"]

FACING_VECTORS = {"+x": (1, 0), "-x": (-1, 0), "+y": (0, 1), "-y": (0, -1)}
NEAR_WEIGHT = 4.0   # cost per mm between a part and its `near:` target (decoupling caps must hug their pin)
EDGE_OUTWARD = {"left": (-1, 0), "right": (1, 0), "top": (0, -1), "bottom": (0, 1)}


class PlacementError(RuntimeError):
    pass


@dataclass
class PlacementResult:
    width: float
    height: float
    hpwl: float
    passes: int
    notes: list[str] = field(default_factory=list)


def pad_positions(c: Component, x: float | None = None, y: float | None = None,
                  rot: float | None = None) -> dict[str, list[tuple[float, float]]]:
    """pad number -> absolute positions (board-local) for a component pose."""
    x = c.x if x is None else x
    y = c.y if y is None else y
    rot = c.rot if rot is None else rot
    out: dict[str, list[tuple[float, float]]] = {}
    for p in c.footprint.pads:
        if not p.number:
            continue
        out.setdefault(p.number, []).append(to_board(p.x, p.y, x, y, rot, c.bottom))
    return out


def _edge_body(c: Component) -> Box:
    """Seat the C3 at the antenna feed line, with its 6 mm PCB antenna outside the carrier."""
    fp = c.footprint
    if (fp.lib_id == "RF_Module:ESP32-C3-WROOM-02" and c.part.facing == "-y"
            and fp.body and fp.keepouts):
        x0, y0, x1, y1 = fp.body
        feed = max(y for _, y in fp.keepouts[0][1])
        if y0 < feed <= min(p.y - p.h / 2 for p in fp.pads if p.is_copper) - 0.3:
            return x0, feed, x1, y1
    return fp.body or fp.courtyard


def occupancy_local(c: Component) -> list[Box]:
    """Footprint-local rectangles a part claims: its courtyard (two rectangles for a T-shaped module
    + antenna keep-out). For a connector or module on an edge and facing out (``facing`` + ``edge``),
    whatever lies beyond its body's front face is off the board, so the courtyard is cut there."""
    fp = c.footprint
    rects = fp.rects
    if not (c.hint.edge and c.part.facing and fp.body):
        return rects
    b = _edge_body(c)
    out = []
    for x0, y0, x1, y1 in rects:
        if c.part.facing == "+y":
            y1 = min(y1, b[3])
        elif c.part.facing == "-y":
            y0 = max(y0, b[1])
        elif c.part.facing == "+x":
            x1 = min(x1, b[2])
        elif c.part.facing == "-x":
            x0 = max(x0, b[0])
        if x1 - x0 > 1e-6 and y1 - y0 > 1e-6:
            out.append((x0, y0, x1, y1))
    return out or rects


def _bbox_of(boxes: list[Box]) -> Box:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def _courts(c: Component, rot: float) -> list[Box]:
    return [local_box(b, rot, c.bottom) for b in occupancy_local(c)]


def _court(c: Component, rot: float) -> Box:
    return _bbox_of(_courts(c, rot))


def _side(c: Component) -> str:
    return "bottom" if c.bottom else "top"


def _far_side(c: Component) -> str:
    return "top" if c.bottom else "bottom"


def _through_local(c: Component, rot: float) -> Box | None:
    """What a part occupies on the *other* side of the board (pose-relative): the whole courtyard
    for through-hole parts, just the via field for SMD parts with thermal vias, else nothing."""
    if c.both_sides:
        return _court(c, rot)
    holes = [p for p in c.footprint.pads if p.kind in ("thru_hole", "np_thru_hole")]
    if not holes:
        from .fanout import is_bga
        if is_bga(c):       # the BGA's fan-out vias go through the board under the balls: keep the back clear
            balls = [p for p in c.footprint.pads if p.is_copper and p.kind == "smd"]
            pitch = min((abs(a.x - b.x) + abs(a.y - b.y) for i, a in enumerate(balls) for b in balls[i + 1:]
                         if 0.2 < abs(a.x - b.x) + abs(a.y - b.y)), default=1.0)
            m = pitch / 2 + 0.4
            return local_box((min(p.x for p in balls) - m, min(p.y for p in balls) - m,
                              max(p.x for p in balls) + m, max(p.y for p in balls) + m), rot, c.bottom)
        return None
    xs0 = [p.x - max(p.w, p.h) / 2 for p in holes]
    ys0 = [p.y - max(p.w, p.h) / 2 for p in holes]
    xs1 = [p.x + max(p.w, p.h) / 2 for p in holes]
    ys1 = [p.y + max(p.w, p.h) / 2 for p in holes]
    return local_box((min(xs0), min(ys0), max(xs1), max(ys1)), rot, c.bottom)


def _rot_for_facing(facing: str, edge: str, bottom: bool = False) -> float:
    fx, fy = FACING_VECTORS[facing]
    if bottom:          # mirrored footprint: its local +y now points the other way
        fy = -fy
    ox, oy = EDGE_OUTWARD[edge]
    for rot in (0.0, 90.0, 180.0, 270.0):
        rx, ry = rotate(fx, fy, rot)
        if abs(rx - ox) < 1e-6 and abs(ry - oy) < 1e-6:
            return rot
    return 0.0


def estimate_board_size(design: Design) -> tuple[float, float]:
    gap = design.rules.placement_gap
    top = bottom = 0.0      # parts on the two sides share the board area; THT parts use both sides
    max_w = max_h = 0.0
    for c in design.components.values():
        b = c.footprint.courtyard
        w, h = b[2] - b[0] + gap, b[3] - b[1] + gap
        if c.both_sides or not c.bottom:
            top += w * h
        if c.both_sides or c.bottom:
            bottom += w * h
        max_w, max_h = max(max_w, w), max(max_h, h)
    est = max(max(top, bottom) * 2.0, 100.0)
    w = math.sqrt(est * 1.4)
    h = est / w
    extra = 7.0 if design.board.mounting_holes else 0.0
    w = max(w + extra, max(max_w, max_h) + 2 * design.board.margin + 2)
    h = max(h + extra, min(max_w, max_h) + 2 * design.board.margin + 2)
    return float(math.ceil(w)), float(math.ceil(h))


class _Placer:
    def __init__(self, design: Design, width: float, height: float):
        self.d = design
        self.W, self.H = width, height
        self.gap = design.rules.placement_gap
        m = design.board.margin
        self.inner: Box = (m, m, width - m, height - m)
        # round boards: parts must also sit inside the circle (minus the margin); polygon boards inside
        # the outline, at least the margin away from its edges
        self.round = (width / 2, height / 2, width / 2 - m) if design.board.shape == "round" else None
        self.poly = design.board.outline if design.board.shape == "polygon" else None
        self.cuts = design.board.cutouts
        self.board: Box = (0.0, 0.0, width, height)
        self.boxes: dict[str, Box] = {}        # placed courtyard bounding boxes (board-local)
        self.rects: dict[str, list[Box]] = {}  # the exact courtyard rectangles, on the part's own side
        self.resv: dict[str, list[Box]] = {}   # differential-pair escapes kept free in front of pins
        self.thru: dict[str, Box] = {}         # what through-hole pins/vias block on the other side
        self.net_weight: dict[str, float] = {}
        self.comp_nets: dict[str, list[str]] = {r: [] for r in design.components}
        self.pair_sites = _pair_sites(design)    # ref -> [(pair name, local outward direction)]
        for net in design.nets.values():
            refs = {r for r, _ in net.pins}
            if len(refs) < 2:
                continue
            w = 1.0
            if net.is_ground:
                w = 0.15
            elif net.klass == "Power":
                w = 0.5
            if len(net.pins) > 10:
                w *= 0.5
            if len(refs) == 2:
                w *= 1.4
            self.net_weight[net.name] = w
            for r in refs:
                self.comp_nets[r].append(net.name)

    # ------------------------------------------------------------- geometry
    def box_at(self, c: Component, x: float, y: float, rot: float) -> Box:
        return translate_box(_court(c, rot), x, y)

    def rects_at(self, c: Component, x: float, y: float, rot: float) -> list[Box]:
        return [translate_box(b, x, y) for b in _courts(c, rot)]

    def resv_at(self, c: Component, x: float, y: float, rot: float) -> list[Box]:
        return [translate_box(local_box(b, rot, c.bottom), x, y) for b in c.reserved + c.label_strips]

    def related(self, a: str, b: str) -> bool:
        """Both parts carry the same differential pair: each may sit in the other's pair escape."""
        na = {s[0] for s in self.pair_sites.get(a, [])}
        return bool(na & {s[0] for s in self.pair_sites.get(b, [])})

    def thru_at(self, c: Component, x: float, y: float, rot: float) -> Box | None:
        t = _through_local(c, rot)
        return translate_box(t, x, y) if t is not None else None

    def occupied(self, ref: str, side: str) -> list[Box]:
        """Board area a placed part blocks on one side of the board."""
        if _side(self.d.components[ref]) == side:
            return self.rects[ref]
        t = self.thru.get(ref)
        return [t] if t is not None else []

    def obstacles(self, c: Component, side: str, gap: float, reserved: bool = True) -> list[Box]:
        """Inflated boxes ``c`` must stay out of: placed parts' courtyards (or their through-hole
        footprint on the far side) and -- unless both carry the same pair -- their pair escapes."""
        target = c.hint.near.split(".")[0] if c.hint.near else None
        out = []
        for ref in self.boxes:
            if ref == c.ref:
                continue
            g = self.d.rules.near_gap if ref == target else gap
            out += [inflate(b, g) for b in self.occupied(ref, side)]
            if reserved and _side(self.d.components[ref]) == side and not self.related(c.ref, ref):
                out += [inflate(b, g) for b in self.resv.get(ref, [])]
        return out

    def feasible(self, c: Component, box: Box, edge_part: bool = False, thru: Box | None = None,
                 rects: list[Box] | None = None, pose: tuple[float, float, float] | None = None) -> bool:
        if edge_part:
            if not contains(self.board, inflate(box, -1e-6)) and not self._edge_ok(box):
                return False
            if self.round:
                cx, cy, r = self.round
                if c.part.facing:            # a connector that mates outwards may overhang the circle
                    if math.hypot((box[0] + box[2]) / 2 - cx, (box[1] + box[3]) / 2 - cy) > r:
                        return False
                elif not in_circle(box, cx, cy, r + self.d.board.margin - 0.3):
                    return False             # headers, terminals...: on the board, against its edge
            if self.poly:
                if c.part.facing:
                    if not point_in_polygon((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, self.poly):
                        return False
                elif not box_in_polygon(box, self.poly, 0.3):
                    return False
        elif not contains(self.inner, box) or (self.round and not in_circle(box, *self.round)):
            return False
        elif self.poly and not box_in_polygon(box, self.poly, self.d.board.margin):
            return False
        if self.cuts and any(box_hits_cutout(box, cut, self.d.board.margin) for cut in self.cuts):
            return False
        g = self.gap
        target = c.hint.near.split(".")[0] if c.hint.near else None
        mine_by_side = ((rects or [box], _side(c)), ([thru] if thru is not None else [], _far_side(c)))
        my_resv = self.resv_at(c, *pose) if pose is not None else []
        for ref in self.boxes:
            if ref == c.ref:
                continue
            gap = self.d.rules.near_gap if ref == target else g
            for mine, side in mine_by_side:
                for m in mine:
                    for other in self.occupied(ref, side):
                        if overlaps(inflate(m, gap / 2), inflate(other, gap / 2)):
                            return False
            if self.related(c.ref, ref):
                continue
            o = self.d.components[ref]
            theirs = self.resv.get(ref, []) if _side(o) == _side(c) else []
            for m in rects or [box]:
                if any(overlaps(inflate(m, gap / 2), inflate(r, gap / 2)) for r in theirs):
                    return False
            for r in my_resv:
                if any(overlaps(inflate(r, gap / 2), inflate(other, gap / 2)) for other in self.occupied(ref, _side(c))):
                    return False
        return True

    def _edge_ok(self, box: Box) -> bool:
        # edge parts may overhang the board edge they sit on, but not the other edges
        tol = 6.0
        return box[0] > -tol and box[1] > -tol and box[2] < self.W + tol and box[3] < self.H + tol

    # ------------------------------------------------------------- cost
    def _net_boxes(self, exclude: str) -> dict[str, Box | None]:
        out: dict[str, Box | None] = {}
        comps = self.d.components
        for net_name in self.net_weight:
            xs: list[float] = []
            ys: list[float] = []
            for ref, pad in self.d.nets[net_name].pins:
                if ref == exclude:
                    continue
                oc = comps[ref]
                if not oc.placed:
                    continue
                for (px, py) in pad_positions(oc).get(pad, []):
                    xs.append(px)
                    ys.append(py)
            out[net_name] = (min(xs), min(ys), max(xs), max(ys)) if xs else None
        return out

    def cost(self, c: Component, x: float, y: float, rot: float, net_boxes: dict[str, Box | None]) -> float:
        pads = pad_positions(c, x, y, rot)
        total = 0.0
        for net_name in self.comp_nets[c.ref]:
            w = self.net_weight.get(net_name)
            if w is None:
                continue
            pts = [pt for ref, pad in self.d.nets[net_name].pins if ref == c.ref for pt in pads.get(pad, [])]
            if not pts:
                continue
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            nb = net_boxes.get(net_name)
            if nb is not None:
                xs += [nb[0], nb[2]]
                ys += [nb[1], nb[3]]
            total += w * ((max(xs) - min(xs)) + (max(ys) - min(ys)))
        if c.hint.near:
            tx, ty = self._near_target(c.hint.near)
            if tx is not None:
                total += NEAR_WEIGHT * math.hypot(x - tx, y - ty)
        if c.ref in self.pair_sites:
            total += self._facing_penalty(self._facing_terms(c, rot), x, y)
        return total

    def _facing_terms(self, c: Component, rot: float) -> list:
        """For each differential pair: this part's P/N pin couples at ``rot`` (relative to its origin)
        and, per other placed part on the pair, that part's couples in board coordinates."""
        out = []
        mine_by_pair: dict[str, list] = {}
        for name, a, b, d in self.pair_sites.get(c.ref, []):
            mine_by_pair.setdefault(name, []).append((
                to_board(a.x, a.y, 0.0, 0.0, rot, c.bottom), to_board(b.x, b.y, 0.0, 0.0, rot, c.bottom),
                _unit(rotate(d[0], -d[1] if c.bottom else d[1], rot))))
        for name, mine in mine_by_pair.items():
            targets = []
            for ref, sites in self.pair_sites.items():
                o = self.d.components[ref]
                if ref == c.ref or not o.placed:
                    continue
                theirs = [(to_board(a.x, a.y, o.x, o.y, o.rot, o.bottom), to_board(b.x, b.y, o.x, o.y, o.rot, o.bottom),
                           _unit(rotate(d[0], -d[1] if o.bottom else d[1], o.rot)))
                          for n2, a, b, d in sites if n2 == name]
                if theirs:
                    targets.append(theirs)
            if targets:
                out.append((mine, targets))
        return out

    @staticmethod
    def _facing_penalty(terms, x: float, y: float) -> float:
        """Each other end of a pair costs up to PAIR_FACING_WEIGHT unless one of this part's pin
        couples faces it with the right polarity (P on the same side at both ends), so the pair can
        run straight between them without crossing over."""
        def left(d, base, p):
            return d[0] * (p[1] - base[1]) - d[1] * (p[0] - base[0]) < 0

        total = 0.0
        for mine, targets in terms:
            for theirs in targets:
                best = -1.0
                for pa, pb, da in mine:
                    pa = (pa[0] + x, pa[1] + y)
                    pb = (pb[0] + x, pb[1] + y)
                    ma = ((pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2)
                    for qa, qb, db in theirs:
                        mb = ((qa[0] + qb[0]) / 2, (qa[1] + qb[1]) / 2)
                        if left(da, ma, pa) != left((-db[0], -db[1]), mb, qa):
                            continue
                        v = _unit((mb[0] - ma[0], mb[1] - ma[1]))
                        best = max(best, da[0] * v[0] + da[1] * v[1])
                total += PAIR_FACING_WEIGHT * (1 - best) / 2
        return total

    def _near_target(self, near: str) -> tuple[float | None, float | None]:
        ref, _, pin = near.partition(".")
        t = self.d.components.get(ref)
        if t is None or not t.placed:
            return None, None
        if pin:
            from .spec import _lookup_pin  # local import to avoid a cycle at module load
            pads = _lookup_pin(t.part, pin) or []
            pts = [pt for p in pads for pt in pad_positions(t).get(p, [])]
            if pts:
                return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
        return t.x, t.y

    def total_hpwl(self) -> float:
        nb = {}
        total = 0.0
        for net_name in self.net_weight:
            xs, ys = [], []
            for ref, pad in self.d.nets[net_name].pins:
                for (px, py) in pad_positions(self.d.components[ref]).get(pad, []):
                    xs.append(px)
                    ys.append(py)
            if xs:
                total += (max(xs) - min(xs)) + (max(ys) - min(ys))
        del nb
        return total

    # ------------------------------------------------------------- moves
    def commit(self, c: Component, x: float, y: float, rot: float):
        c.x, c.y, c.rot, c.placed = round(x, 4), round(y, 4), rot % 360, True
        self.boxes[c.ref] = self.box_at(c, c.x, c.y, c.rot)
        self.rects[c.ref] = self.rects_at(c, c.x, c.y, c.rot)
        self.resv[c.ref] = self.resv_at(c, c.x, c.y, c.rot)
        thru = self.thru_at(c, c.x, c.y, c.rot)
        if thru is not None:
            self.thru[c.ref] = thru

    def unplace(self, c: Component):
        c.placed = False
        self.boxes.pop(c.ref, None)
        self.rects.pop(c.ref, None)
        self.resv.pop(c.ref, None)
        self.thru.pop(c.ref, None)

    def ideal_point(self, c: Component, rot: float, skip_ground: bool = False) -> tuple[float, float]:
        """Centre position that puts this part's connected pads on their nets' centroids.

        Parts with a ``near:`` hint search around their target instead: for a decoupling cap on a
        net that spans the whole board, the net centroid is meaningless, the pin is what matters.
        """
        if c.hint.near:
            tx, ty = self._near_target(c.hint.near)
            if tx is not None:
                return tx, ty
        sx = sy = n = 0.0
        own = pad_positions(c, 0.0, 0.0, rot)
        for net_name in self.comp_nets[c.ref]:
            w = self.net_weight.get(net_name, 0.0)
            if skip_ground and self.d.nets[net_name].is_ground:
                continue
            pts = [pt for ref, pad in self.d.nets[net_name].pins if ref != c.ref and self.d.components[ref].placed
                   for pt in pad_positions(self.d.components[ref]).get(pad, [])]
            mine = [pt for ref, pad in self.d.nets[net_name].pins if ref == c.ref for pt in own.get(pad, [])]
            if not pts or not mine:
                continue
            cx = sum(p[0] for p in pts) / len(pts)
            cy = sum(p[1] for p in pts) / len(pts)
            mx = sum(p[0] for p in mine) / len(mine)
            my = sum(p[1] for p in mine) / len(mine)
            sx += w * (cx - mx)
            sy += w * (cy - my)
            n += w
        if c.hint.near:
            tx, ty = self._near_target(c.hint.near)
            if tx is not None:
                sx += 3.0 * tx
                sy += 3.0 * ty
                n += 3.0
        if n == 0:
            return self.W / 2, self.H / 2
        return sx / n, sy / n

    def _fast_cost_fn(self, c: Component, rot: float, net_boxes: dict[str, Box | None]):
        """Pre-computed cost(x, y) for one rotation: weighted HPWL of this part's nets (+ near penalty)."""
        own = pad_positions(c, 0.0, 0.0, rot)
        terms = []
        for net_name in self.comp_nets[c.ref]:
            w = self.net_weight.get(net_name)
            if w is None:
                continue
            pts = [pt for ref, pad in self.d.nets[net_name].pins if ref == c.ref for pt in own.get(pad, [])]
            if not pts:
                continue
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            terms.append((w, min(xs), max(xs), min(ys), max(ys), net_boxes.get(net_name)))
        near = None
        if c.hint.near:
            tx, ty = self._near_target(c.hint.near)
            if tx is not None:
                near = (tx, ty)
        facing = self._facing_terms(c, rot) if c.ref in self.pair_sites else []

        def cost(x: float, y: float) -> float:
            total = 0.0
            for w, x0, x1, y0, y1, nb in terms:
                a, b, e, f = x + x0, x + x1, y + y0, y + y1
                if nb is not None:
                    a, b, e, f = min(a, nb[0]), max(b, nb[2]), min(e, nb[1]), max(f, nb[3])
                total += w * ((b - a) + (f - e))
            if near is not None:
                total += NEAR_WEIGHT * math.hypot(x - near[0], y - near[1])
            if facing:
                total += self._facing_penalty(facing, x, y)
            return total
        return cost

    def search(self, c: Component, rots: list[float], step: float = 0.25, want: int = 14,
               max_radius: float | None = None):
        """Best feasible pose: coarse spiral around the ideal point, then a fine local refinement."""
        net_boxes = self._net_boxes(c.ref)
        # obstacles pre-inflated by the full spacing; a part may sit snug against its `near:` target.
        # Parts on the other side of the board only matter where their pins/vias go through.
        obstacles = self.obstacles(c, _side(c), self.gap)
        far = self.obstacles(c, _far_side(c), self.gap)
        # my own pair escapes must not land on unrelated parts
        resv_obs = [inflate(b, self.gap) for ref in self.boxes if ref != c.ref and not self.related(c.ref, ref)
                    for b in self.occupied(ref, _side(c))] if c.reserved else []
        inner = self.inner
        R = max_radius if max_radius is not None else math.hypot(self.W, self.H)
        thru_local: Box | None = None
        parts_local: list[Box] = []
        resv_local: list[Box] = []

        rnd = self.round
        poly, margin, cuts = self.poly, self.d.board.margin, self.cuts

        def free(box: Box, x: float = 0.0, y: float = 0.0) -> bool:
            if not (box[0] >= inner[0] - 1e-9 and box[1] >= inner[1] - 1e-9 and
                    box[2] <= inner[2] + 1e-9 and box[3] <= inner[3] + 1e-9):
                return False
            if rnd is not None and not in_circle(box, *rnd):
                return False
            if poly is not None and not box_in_polygon(box, poly, margin):
                return False
            if cuts and any(box_hits_cutout(box, cut, margin) for cut in cuts):
                return False
            if len(parts_local) == 1:
                for o in obstacles:
                    if box[0] < o[2] and o[0] < box[2] and box[1] < o[3] and o[1] < box[3]:
                        return False
            else:
                for r in parts_local:
                    b = (r[0] + x, r[1] + y, r[2] + x, r[3] + y)
                    for o in obstacles:
                        if b[0] < o[2] and o[0] < b[2] and b[1] < o[3] and o[1] < b[3]:
                            return False
            if thru_local is not None and far:
                t = (thru_local[0] + x, thru_local[1] + y, thru_local[2] + x, thru_local[3] + y)
                for o in far:
                    if t[0] < o[2] and o[0] < t[2] and t[1] < o[3] and o[1] < t[3]:
                        return False
            for r in resv_local:
                b = (r[0] + x, r[1] + y, r[2] + x, r[3] + y)
                for o in resv_obs:
                    if b[0] < o[2] and o[0] < b[2] and b[1] < o[3] and o[1] < b[3]:
                        return False
            return True

        best = None
        for rot in rots:
            parts_local = _courts(c, rot)
            court = _bbox_of(parts_local)
            thru_local = _through_local(c, rot)
            resv_local = [local_box(b, rot, c.bottom) for b in c.reserved]
            cost = self._fast_cost_fn(c, rot, net_boxes)
            ix, iy = self.ideal_point(c, rot)
            found = 0
            local_best = None
            for spiral_step, radius in ((step, min(3.0, R)), (1.0, R)):
                for dx, dy in _spiral(spiral_step, radius):
                    x, y = ix + dx, iy + dy
                    box = (court[0] + x, court[1] + y, court[2] + x, court[3] + y)
                    if not free(box, x, y):
                        continue
                    k = cost(x, y)
                    if local_best is None or k < local_best[0] - 1e-9:
                        local_best = (k, x, y)
                    found += 1
                    if found >= want:
                        break
                if found >= want:
                    break
            if local_best is None:
                continue
            # fine refinement around the best coarse hit
            k0, bx, by = local_best
            for dx, dy in _spiral(step, 1.0):
                x, y = bx + dx, by + dy
                box = (court[0] + x, court[1] + y, court[2] + x, court[3] + y)
                if free(box, x, y):
                    k = cost(x, y)
                    if k < local_best[0] - 1e-9:
                        local_best = (k, x, y)
            k, x, y = local_best
            if best is None or k < best[0] - 1e-9:
                best = (k, round(x, 4), round(y, 4), rot)
        return best

    def place_edge(self, c: Component):
        edge = c.hint.edge
        assert edge is not None
        if c.hint.rot is not None:
            rot = c.hint.rot
        elif c.part.facing in FACING_VECTORS:
            rot = _rot_for_facing(c.part.facing, edge, c.bottom)
        else:
            b = c.footprint.courtyard
            long_is_x = (b[2] - b[0]) >= (b[3] - b[1])
            along_x = edge in ("top", "bottom")
            rot = 0.0 if long_is_x == along_x else 90.0
        court = _court(c, rot)
        front = local_box(_edge_body(c), rot, c.bottom) if (c.part.facing and c.footprint.body) else court
        m = self.d.board.margin if not c.part.facing else 0.0
        # edge parts go down early, mostly next to fixed parts only: ground (poured, everywhere)
        # must not drag a connector towards whichever fixed part happens to have a GND pin
        net_boxes = {k: (None if self.d.nets[k].is_ground else v) for k, v in self._net_boxes(c.ref).items()}
        best = None
        if edge in ("left", "right"):
            x = (m - front[0]) if edge == "left" else (self.W - m - front[2])
            lo, hi = -court[1] + self.d.board.margin, self.H - self.d.board.margin - court[3]
            ideal = self.ideal_point(c, rot, skip_ground=True)[1]
            cands = _line_candidates(lo, hi, ideal, 0.25)
            pose = lambda v: (x, v)  # noqa: E731
        else:
            y = (m - front[1]) if edge == "top" else (self.H - m - front[3])
            lo, hi = -court[0] + self.d.board.margin, self.W - self.d.board.margin - court[2]
            ideal = self.ideal_point(c, rot, skip_ground=True)[0]
            cands = _line_candidates(lo, hi, ideal, 0.25)
            pose = lambda v: (v, y)  # noqa: E731
        for v in cands:
            px, py = pose(v)
            box = self.box_at(c, px, py, rot)
            if self.round and not c.part.facing:
                # round board: slide the part inwards until its corners are on the board
                cx, cy, r = self.round
                reach = r + self.d.board.margin - 0.3
                if edge in ("top", "bottom"):
                    lim = math.sqrt(max(0.0, reach ** 2 - max(abs(box[0] - cx), abs(box[2] - cx)) ** 2))
                    py += (cy + lim - box[3]) if edge == "bottom" and box[3] > cy + lim else 0.0
                    py += (cy - lim - box[1]) if edge == "top" and box[1] < cy - lim else 0.0
                else:
                    lim = math.sqrt(max(0.0, reach ** 2 - max(abs(box[1] - cy), abs(box[3] - cy)) ** 2))
                    px += (cx + lim - box[2]) if edge == "right" and box[2] > cx + lim else 0.0
                    px += (cx - lim - box[0]) if edge == "left" and box[0] < cx - lim else 0.0
                box = self.box_at(c, px, py, rot)
            if self.poly and not c.part.facing:
                # polygon board: slide the part inwards (0.25 mm steps) until it sits on the board
                step = {"top": (0, 0.25), "bottom": (0, -0.25), "left": (0.25, 0), "right": (-0.25, 0)}[edge]
                for _ in range(int(max(self.W, self.H) / 0.5)):
                    if box_in_polygon(box, self.poly, 0.3):
                        break
                    px, py = px + step[0], py + step[1]
                    box = self.box_at(c, px, py, rot)
            if not self.feasible(c, box, edge_part=True, thru=self.thru_at(c, px, py, rot),
                                 rects=self.rects_at(c, px, py, rot), pose=(px, py, rot)):
                continue
            k = self.cost(c, px, py, rot, net_boxes)
            if best is None or k < best[0] - 1e-9:
                best = (k, px, py, rot)
        if best is None and c.label_strips and self.d.board.labels_optional:
            c.label_strips = []        # no room for its pin labels: place the connector without them
            return self.place_edge(c)
        if best is None:
            need = (court[3] - court[1]) if edge in ("left", "right") else (court[2] - court[0])
            raise PlacementError(f"no room for {c.ref} on the {edge} edge (it needs {need + self.gap:.1f} mm of free "
                                 f"edge between the corners/other edge parts)")
        self.commit(c, best[1], best[2], best[3])


def _line_candidates(lo: float, hi: float, ideal: float, step: float) -> list[float]:
    if hi < lo:
        return []
    vals = []
    n = int((hi - lo) / step) + 1
    for i in range(n + 1):
        v = min(lo + i * step, hi)
        vals.append(round(v, 4))
    vals.sort(key=lambda v: abs(v - ideal))
    return vals


_SPIRAL_CACHE: dict[tuple[float, float], list[tuple[float, float]]] = {}


def _spiral(step: float, radius: float) -> list[tuple[float, float]]:
    key = (step, round(radius, 1))
    if key not in _SPIRAL_CACHE:
        n = int(radius / step) + 1
        pts = [(i * step, j * step) for i in range(-n, n + 1) for j in range(-n, n + 1)
               if (i * i + j * j) * step * step <= radius * radius]
        pts.sort(key=lambda p: (p[0] * p[0] + p[1] * p[1], p[1], p[0]))
        _SPIRAL_CACHE[key] = pts
    return _SPIRAL_CACHE[key]


def _rotations(c: Component) -> list[float]:
    if c.hint.rot is not None:
        return [c.hint.rot % 360]
    return [0.0, 90.0, 180.0, 270.0]


def _corner_holes(design: Design, width: float, height: float) -> list[tuple[float, float]]:
    if design.board.shape == "polygon":         # no corners to speak of: the holes are placed like parts
        return []
    if design.board.shape == "round":           # four holes on the diagonals, 4 mm in from the edge
        r = width / 2 - 4.0
        d = r / math.sqrt(2)
        cx, cy = width / 2, height / 2
        return [(cx - d, cy - d), (cx + d, cy - d), (cx - d, cy + d), (cx + d, cy + d)]
    inset = 3.5
    return [(inset, inset), (width - inset, inset), (inset, height - inset), (width - inset, height - inset)]


PAIR_FACING_WEIGHT = 12.0   # mm of wire length a pair end facing the wrong way is worth


def _unit(v: tuple[float, float]) -> tuple[float, float]:
    n = math.hypot(*v)
    return (v[0] / n, v[1] / n) if n > 1e-12 else (0.0, 0.0)


def _group(items: list) -> dict[str, list[tuple[float, float]]]:
    out: dict[str, list[tuple[float, float]]] = {}
    for name, d in items:
        out.setdefault(name, []).append(d)
    return out


def _couples(design: Design, c: Component, p_net: str, n_net: str):
    """Adjacent P/N pin couples of one part: (pad a, pad b, outward unit vector)."""
    pads = [(p, design.net_of(c.ref, p.number)) for p in c.footprint.pads if p.number and p.is_copper]
    P = [p for p, net in pads if net == p_net]
    N = [p for p, net in pads if net == n_net]
    if not (P and N):
        return []
    xs = [p.x for p, _ in pads]
    ys = [p.y for p, _ in pads]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2     # centre of the pin field
    out = []
    for a in P:
        for b in N:
            if math.hypot(a.x - b.x, a.y - b.y) > 2.6:
                continue
            mx, my = (a.x + b.x) / 2 - cx, (a.y + b.y) / 2 - cy
            if abs(a.y - b.y) >= abs(a.x - b.x):        # a column of pins: the pair leaves along x
                d = (1.0 if mx >= 0 else -1.0, 0.0)
            else:                                        # a row of pins: along y
                d = (0.0, 1.0 if my >= 0 else -1.0)
            out.append((a, b, d))
    return out


def _pair_sites(design: Design) -> dict[str, list]:
    """ref -> [(pair name, P pad, N pad, local outward direction)] for parts carrying a coupled pair."""
    sites: dict[str, list] = {}
    for dp in design.diff_pairs:
        if not dp.coupled:
            continue
        for c in design.components.values():
            for a, b, d in _couples(design, c, dp.p, dp.n):
                sites.setdefault(c.ref, []).append((dp.name, a, b, d))
    return sites


def reserve_pin_labels(design: Design) -> None:
    """Room for the net-name labels next to the pins of edge connectors (silk.py): a strip along
    both sides of the pin row -- the one facing the board edge lies outside the board anyway."""
    for c in design.components.values():
        c.label_strips = []
    if not design.board.pin_labels:
        return
    from .silk import PIN_LABEL_SIZE, _pitch_ok, text_width
    for c in design.components.values():
        if c.part.kind != "connector" or not c.hint.edge or not _pitch_ok(c):
            continue
        pads = [p for p in c.footprint.pads if p.is_copper and p.number]
        names = [design.net_of(c.ref, p.number) or "" for p in pads]
        longest = max((min(len(n), 8) for n in names), default=0)
        if not longest:
            continue
        reach = 0.15 + text_width("M" * longest, PIN_LABEL_SIZE)        # label length beyond the body
        xs, ys = [p.x for p in pads], [p.y for p in pads]
        half = max(max(p.w, p.h) for p in pads) / 2
        x0, y0, x1, y1 = c.footprint.courtyard
        if max(xs) - min(xs) >= max(ys) - min(ys):          # pin row along local x: strips above/below
            c.label_strips += [(min(xs) - half, y0 - reach, max(xs) + half, y0),
                               (min(xs) - half, y1, max(xs) + half, y1 + reach)]
        else:                                                # along local y: strips left/right
            c.label_strips += [(x0 - reach, min(ys) - half, x0, max(ys) + half),
                               (x1, min(ys) - half, x1 + reach, max(ys) + half)]


def reserve_pair_escapes(design: Design, depth: float = 1.2) -> None:
    """Keep the board in front of differential-pair pins free, so the coupled pair can leave them:
    each part gets an extra (footprint-local) rectangle in front of every P/N pin couple."""
    for c in design.components.values():
        c.reserved = []
    for dp in design.diff_pairs:
        if not dp.coupled:
            continue
        for c in design.components.values():
            for a, b, d in _couples(design, c, dp.p, dp.n):
                half = [max(q.w, q.h) / 2 for q in (a, b)]
                # a pin between P and N (ESD array GND/VBUS) needs room for its via between the tracks
                between = any(q.is_copper and q not in (a, b) and _between(q, a, b) for q in c.footprint.pads)
                dd = depth + (design.rules.via_diameter + 2 * design.rules.clearance if between else 0.0)
                if d[0]:
                    edge = max(d[0] * q.x + hh for q, hh in zip((a, b), half))
                    x0, x1 = sorted((d[0] * edge, d[0] * (edge + dd)))
                    y0, y1 = min(a.y, b.y) - 0.55, max(a.y, b.y) + 0.55
                else:
                    edge = max(d[1] * q.y + hh for q, hh in zip((a, b), half))
                    y0, y1 = sorted((d[1] * edge, d[1] * (edge + dd)))
                    x0, x1 = min(a.x, b.x) - 0.55, max(a.x, b.x) + 0.55
                c.reserved.append((x0, y0, x1, y1))


def _between(q, a, b) -> bool:
    L2 = (b.x - a.x) ** 2 + (b.y - a.y) ** 2
    if L2 < 1e-12:
        return False
    t = ((q.x - a.x) * (b.x - a.x) + (q.y - a.y) * (b.y - a.y)) / L2
    off = abs((q.x - a.x) * (b.y - a.y) - (q.y - a.y) * (b.x - a.x)) / math.sqrt(L2)
    return 0.05 < t < 0.95 and off < 0.3


ROUTE_PITCH = 0.45          # mm of board per mm of wire (track + clearance), for the density estimate
MAX_ROUTE_DEMAND = 0.14     # auto-sizing stops shrinking at this wiring density: the RP2040 example
                            # routes about half the time at 0.15 and reliably at 0.13


def _decoupling(design: Design, c: Component) -> bool:
    """A capacitor between a supply rail and ground: it belongs next to its pin before anything else."""
    if c.part.kind != "capacitor" and not c.ref.upper().startswith("C"):
        return False
    nets = {design.net_of(c.ref, p) for p in c.footprint.pad_numbers()}
    nets.discard(None)
    return any(design.nets[n].is_ground for n in nets) and any(design.nets[n].supply for n in nets)


def place(design: Design, refine_passes: int = 3) -> PlacementResult:
    """Place every component of ``design`` in place (sets x/y/rot). Returns board size."""
    reserve_pair_escapes(design)
    reserve_pin_labels(design)
    auto_size = design.board.width is None or design.board.height is None
    # an auto-sized board grows to keep the room for connector pin labels; a fixed one may drop it
    design.board.labels_optional = not auto_size and not design.board.routing_slack_applied
    min_w, min_h = _fixed_extent(design)          # parts placed with `at:` set a lower bound
    round_board = design.board.shape == "round"
    if auto_size:
        w, h = estimate_board_size(design)
        w, h = max(w, min_w), max(h, min_h)
        if round_board:                  # a circle holds about as much as its inscribed square
            w = h = math.ceil(max(w, h) * 1.3)
        if design.board.width is not None:
            w = design.board.width
        if design.board.height is not None:
            h = design.board.height
    else:
        w, h = float(design.board.width), float(design.board.height)

    def attempt(w_: float, h_: float) -> PlacementResult | None:
        for c in design.components.values():
            c.placed = False
        try:
            return _place_once(design, w_, h_, refine_passes)
        except PlacementError as e:
            attempt.err = e  # type: ignore[attr-defined]
            return None

    attempt.err = None  # type: ignore[attr-defined]
    result = attempt(w, h)
    if not auto_size:
        if result is None:
            raise PlacementError(f"{attempt.err}. The board is too small for the parts; enlarge board.size "
                                 f"or remove it to let pcbsmith choose.")
        return result
    if design.board.routing_slack_applied:
        # re-placement after a routing retry: keep the (already grown) size, only grow if needed
        while result is None:
            w, h = math.ceil(w * 1.08), math.ceil(h * 1.08)
            result = attempt(w, h)
        design.board.width, design.board.height = w, h
        return result
    grow = 0
    while result is None and grow < 14:
        w, h = math.ceil(w * 1.08), math.ceil(h * 1.08)
        result = attempt(w, h)
        grow += 1
    if result is None:
        raise PlacementError(f"{attempt.err}; could not fit the parts even on a {w:g} x {h:g} mm board")
    # shrink while everything still fits -- both sides, else one side at a time (a board that only
    # fits when shrunk along one axis would otherwise stay big) -- then leave ~10 % for the router
    best = (w, h)
    aspect = max(w / h, h / w, 1.8)
    for _ in range(12):
        sw, sh = max(math.floor(best[0] * 0.92), min_w), max(math.floor(best[1] * 0.92), min_h)
        if round_board:
            sw = sh = max(sw, sh)
        for tw, th in (((sw, sh),) if round_board else ((sw, sh), (sw, best[1]), (best[0], sh))):
            if (tw, th) == best or tw < 10 or th < 10 or max(tw / th, th / tw) > aspect:
                continue
            res = attempt(tw, th)
            # stop before the wiring gets too dense to route (a failed route costs far more than
            # the few millimetres): estimated track area = HPWL x (track + clearance) vs board area
            if res is not None and res.hpwl * ROUTE_PITCH <= MAX_ROUTE_DEMAND * (tw * 1.1) * (th * 1.1):
                best = (tw, th)
                break
        else:
            break
    fw, fh = max(math.ceil(best[0] * 1.1), 10), max(math.ceil(best[1] * 1.1), 10)
    result = attempt(fw, fh)
    if result is None:
        fw, fh = best
        result = attempt(fw, fh)
    design.board.width, design.board.height = float(fw), float(fh)
    design.board.routing_slack_applied = True
    result.notes.append(f"auto-sized board: {fw:g} x {fh:g} mm")
    return result


def _fixed_pose(c: Component) -> tuple[float, float, float]:
    """Origin and rotation of a part with an `at:` hint."""
    rot = c.hint.rot or 0.0
    x, y = c.hint.at[0], c.hint.at[1]
    if c.part.anchor == "center":       # `at:` names the courtyard centre (key switches)
        x0, y0, x1, y1 = c.footprint.courtyard
        dx, dy = to_board((x0 + x1) / 2, (y0 + y1) / 2, 0.0, 0.0, rot, c.bottom)
        x, y = x - dx, y - dy
    return x, y, rot


def _fixed_extent(design: Design) -> tuple[float, float]:
    """Smallest board (from the top-left corner) that still holds every part placed with `at:`."""
    w = h = 0.0
    for c in design.components.values():
        if c.hint.at is not None:
            x, y, rot = _fixed_pose(c)
            b = translate_box(_court(c, rot), x, y)
            w, h = max(w, b[2]), max(h, b[3])
    m = design.board.margin
    fw, fh = (math.ceil(w + m), math.ceil(h + m)) if w else (0.0, 0.0)
    from .spec import CUTOUT_EDGE, cutout_points
    for cut in design.board.cutouts:      # cut-outs stay where they are: the board must reach past them
        pts = cutout_points(cut)
        fw = max(fw, math.ceil(max(x for x, _ in pts) + max(m, CUTOUT_EDGE) + 0.5))
        fh = max(fh, math.ceil(max(y for _, y in pts) + max(m, CUTOUT_EDGE) + 0.5))
    return fw, fh


def _place_once(design: Design, width: float, height: float, refine_passes: int) -> PlacementResult:
    pl = _Placer(design, width, height)
    comps = design.components
    notes: list[str] = []

    # 1. fixed parts
    for c in comps.values():
        if c.hint.at is not None:
            pl.commit(c, *_fixed_pose(c))
            if not contains(pl.board, pl.boxes[c.ref]):
                notes.append(f"{c.ref} at {c.hint.at} extends past the board outline")
    fixed = [c for c in comps.values() if c.hint.at is not None]

    def quads(c: Component) -> list[list[tuple[float, float]]]:   # the courtyard as rotated rectangles
        return [[to_board(x, y, c.x, c.y, c.rot, c.bottom) for x, y in ((r[0], r[1]), (r[2], r[1]), (r[2], r[3]),
                                                                      (r[0], r[3]))] for r in occupancy_local(c)]
    def round_apart(a: Component, b: Component) -> bool:      # two round courtyards (test pads, probes)
        ca, cb = a.footprint.courtyard_circle, b.footprint.courtyard_circle
        if ca is None or cb is None:
            return False
        pa, pb = to_board(ca[0], ca[1], a.x, a.y, a.rot, a.bottom), to_board(cb[0], cb[1], b.x, b.y, b.rot, b.bottom)
        return math.hypot(pa[0] - pb[0], pa[1] - pb[1]) >= ca[2] + cb[2]
    clash = [f"{a.ref}/{b.ref}" for i, a in enumerate(fixed) for b in fixed[i + 1:]
             if _side(a) == _side(b) and any(overlaps(ra, rb) for ra in pl.rects[a.ref] for rb in pl.rects[b.ref])
             and any(convex_overlap(qa, qb) for qa in quads(a) for qb in quads(b)) and not round_apart(a, b)]
    for c in fixed:
        if any(box_hits_cutout(r, cut) for r in pl.rects[c.ref] for cut in design.board.cutouts):
            notes.append(f"{c.ref} at {c.hint.at} overlaps a board cut-out")
    if clash:
        notes.append(f"parts placed with `at:` overlap: {', '.join(clash[:6])}" + (" ..." if len(clash) > 6 else "")
                     + " -- spread them out (e.g. a bigger ring radius) or KiCad DRC will flag the courtyards")

    # 2. mounting holes
    holes = [c for c in comps.values() if c.part.kind == "mechanical" and not c.placed and c.auto]
    for c, (hx, hy) in zip(holes, _corner_holes(design, width, height)):
        pl.commit(c, hx, hy, 0.0)

    # 3. edge parts, biggest first
    edge_parts = sorted((c for c in comps.values() if c.hint.edge and not c.placed),
                        key=lambda c: -len(c.footprint.pads))
    for c in edge_parts:
        pl.place_edge(c)

    # 4. the rest, most connected to what is already placed first
    remaining = [c for c in comps.values() if not c.placed]
    while remaining:
        def score(c: Component) -> tuple:
            conn = 0.0
            for net_name in pl.comp_nets[c.ref]:
                if any(comps[r].placed for r, _ in design.nets[net_name].pins if r != c.ref):
                    conn += pl.net_weight.get(net_name, 0.0)
            b = c.footprint.courtyard
            area = (b[2] - b[0]) * (b[3] - b[1])
            target_placed = bool(c.hint.near) and comps.get(c.hint.near.split(".")[0], c).placed
            if target_placed:
                # parts hinted `near:` a placed target go first -- decoupling caps before anything else
                # (series resistors and pull-ups of the same size), then smallest first, so the caps
                # claim the spots next to the IC pins before bigger companions (flash, crystal) do
                return (1, 1, 1 if _decoupling(design, c) else 0, -area, conn)
            ready = 1 if not c.hint.near else 0
            return (ready, 0, conn, len(c.footprint.pads), area)
        remaining.sort(key=score, reverse=True)
        c = remaining.pop(0)
        best = pl.search(c, _rotations(c))
        if best is None:
            raise PlacementError(f"could not find room for {c.ref} ({c.part.value})")
        pl.commit(c, best[1], best[2], best[3])

    # 5. improvement passes. Parts that others are `near:` are anchors and stay put, otherwise the
    #    IC would drift towards its signal connectors and leave its decoupling caps behind.
    anchors = {c.hint.near.split(".")[0] for c in comps.values() if c.hint.near}
    movable = [c for c in comps.values() if c.hint.at is None and not c.auto and c.ref not in anchors]
    movable.sort(key=lambda c: 1 if c.hint.near else 0)
    done = 0
    for _ in range(refine_passes):
        improved = False
        for c in movable:
            net_boxes = pl._net_boxes(c.ref)
            current = pl.cost(c, c.x, c.y, c.rot, net_boxes)
            old = (c.x, c.y, c.rot)
            pl.unplace(c)
            if c.hint.edge:
                pl.place_edge(c)
                new = pl.cost(c, c.x, c.y, c.rot, net_boxes)
                if new > current - 1e-6:
                    pl.unplace(c)
                    pl.commit(c, *old)
                else:
                    improved = True
                continue
            c.placed = False
            best = pl.search(c, _rotations(c), want=40)
            if best is not None and best[0] < current - 1e-3:
                pl.commit(c, best[1], best[2], best[3])
                improved = True
            else:
                pl.commit(c, *old)
        done += 1
        if not improved:
            break

    return PlacementResult(width=width, height=height, hpwl=round(pl.total_hpwl(), 2), passes=done, notes=notes)


def add_mounting_holes(design: Design, kicad) -> None:
    """Add H1..H4 M3 holes when the spec asks for them (before placement)."""
    if not design.board.mounting_holes:
        return
    from .parts import PartLibrary
    lib = PartLibrary()
    n = 1
    for _ in range(4):
        while f"H{n}" in design.components:
            n += 1
        ref = f"H{n}"
        rp = lib.resolve(ref, {"part": "mounting-hole-m3"}, kicad)
        fp = kicad.footprint(rp.footprint_id)
        design.components[ref] = Component(ref=ref, part=rp, footprint=fp, auto=True)
        n += 1
