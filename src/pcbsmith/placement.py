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

from .geometry import Box, contains, inflate, overlaps, rotate, rotate_box, translate_box
from .spec import Component, Design

__all__ = ["place", "PlacementError", "PlacementResult", "estimate_board_size", "pad_positions"]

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
        dx, dy = rotate(p.x, p.y, rot)
        out.setdefault(p.number, []).append((x + dx, y + dy))
    return out


def _court(c: Component, rot: float) -> Box:
    return rotate_box(c.footprint.courtyard, rot)


def _rot_for_facing(facing: str, edge: str) -> float:
    fx, fy = FACING_VECTORS[facing]
    ox, oy = EDGE_OUTWARD[edge]
    for rot in (0.0, 90.0, 180.0, 270.0):
        rx, ry = rotate(fx, fy, rot)
        if abs(rx - ox) < 1e-6 and abs(ry - oy) < 1e-6:
            return rot
    return 0.0


def estimate_board_size(design: Design) -> tuple[float, float]:
    gap = design.rules.placement_gap
    area = 0.0
    max_w = max_h = 0.0
    for c in design.components.values():
        b = c.footprint.courtyard
        w, h = b[2] - b[0] + gap, b[3] - b[1] + gap
        area += w * h
        max_w, max_h = max(max_w, w), max(max_h, h)
    est = max(area * 2.0, 100.0)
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
        self.board: Box = (0.0, 0.0, width, height)
        self.boxes: dict[str, Box] = {}        # placed courtyard boxes (board-local)
        self.net_weight: dict[str, float] = {}
        self.comp_nets: dict[str, list[str]] = {r: [] for r in design.components}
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

    def feasible(self, c: Component, box: Box, edge_part: bool = False) -> bool:
        if edge_part:
            if not contains(self.board, inflate(box, -1e-6)) and not self._edge_ok(box):
                return False
        elif not contains(self.inner, box):
            return False
        g = self.gap
        target = c.hint.near.split(".")[0] if c.hint.near else None
        for ref, other in self.boxes.items():
            gap = self.d.rules.near_gap if ref == target else g
            if ref != c.ref and overlaps(inflate(box, gap / 2), inflate(other, gap / 2)):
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

    def unplace(self, c: Component):
        c.placed = False
        self.boxes.pop(c.ref, None)

    def ideal_point(self, c: Component, rot: float) -> tuple[float, float]:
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

        def cost(x: float, y: float) -> float:
            total = 0.0
            for w, x0, x1, y0, y1, nb in terms:
                a, b, e, f = x + x0, x + x1, y + y0, y + y1
                if nb is not None:
                    a, b, e, f = min(a, nb[0]), max(b, nb[2]), min(e, nb[1]), max(f, nb[3])
                total += w * ((b - a) + (f - e))
            if near is not None:
                total += NEAR_WEIGHT * math.hypot(x - near[0], y - near[1])
            return total
        return cost

    def search(self, c: Component, rots: list[float], step: float = 0.25, want: int = 14,
               max_radius: float | None = None):
        """Best feasible pose: coarse spiral around the ideal point, then a fine local refinement."""
        net_boxes = self._net_boxes(c.ref)
        target = c.hint.near.split(".")[0] if c.hint.near else None
        # obstacles pre-inflated by the full spacing; a part may sit snug against its `near:` target
        obstacles = [inflate(b, self.d.rules.near_gap if ref == target else self.gap)
                     for ref, b in self.boxes.items() if ref != c.ref]
        inner = self.inner
        R = max_radius if max_radius is not None else math.hypot(self.W, self.H)

        def free(box: Box) -> bool:
            if not (box[0] >= inner[0] - 1e-9 and box[1] >= inner[1] - 1e-9 and
                    box[2] <= inner[2] + 1e-9 and box[3] <= inner[3] + 1e-9):
                return False
            for o in obstacles:
                if box[0] < o[2] and o[0] < box[2] and box[1] < o[3] and o[1] < box[3]:
                    return False
            return True

        best = None
        for rot in rots:
            court = _court(c, rot)
            cost = self._fast_cost_fn(c, rot, net_boxes)
            ix, iy = self.ideal_point(c, rot)
            found = 0
            local_best = None
            for spiral_step, radius in ((step, min(3.0, R)), (1.0, R)):
                for dx, dy in _spiral(spiral_step, radius):
                    x, y = ix + dx, iy + dy
                    box = (court[0] + x, court[1] + y, court[2] + x, court[3] + y)
                    if not free(box):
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
                if free(box):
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
            rot = _rot_for_facing(c.part.facing, edge)
        else:
            b = c.footprint.courtyard
            long_is_x = (b[2] - b[0]) >= (b[3] - b[1])
            along_x = edge in ("top", "bottom")
            rot = 0.0 if long_is_x == along_x else 90.0
        court = _court(c, rot)
        front = rotate_box(c.footprint.body, rot) if (c.part.facing and c.footprint.body) else court
        m = self.d.board.margin if not c.part.facing else 0.0
        net_boxes = self._net_boxes(c.ref)
        best = None
        if edge in ("left", "right"):
            x = (m - front[0]) if edge == "left" else (self.W - m - front[2])
            lo, hi = -court[1] + self.d.board.margin, self.H - self.d.board.margin - court[3]
            ideal = self.ideal_point(c, rot)[1]
            cands = _line_candidates(lo, hi, ideal, 0.25)
            pose = lambda v: (x, v)  # noqa: E731
        else:
            y = (m - front[1]) if edge == "top" else (self.H - m - front[3])
            lo, hi = -court[0] + self.d.board.margin, self.W - self.d.board.margin - court[2]
            ideal = self.ideal_point(c, rot)[0]
            cands = _line_candidates(lo, hi, ideal, 0.25)
            pose = lambda v: (v, y)  # noqa: E731
        for v in cands:
            px, py = pose(v)
            box = self.box_at(c, px, py, rot)
            if not self.feasible(c, box, edge_part=True):
                continue
            k = self.cost(c, px, py, rot, net_boxes)
            if best is None or k < best[0] - 1e-9:
                best = (k, px, py, rot)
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
    inset = 3.5
    return [(inset, inset), (width - inset, inset), (inset, height - inset), (width - inset, height - inset)]


def place(design: Design, refine_passes: int = 3) -> PlacementResult:
    """Place every component of ``design`` in place (sets x/y/rot). Returns board size."""
    auto_size = design.board.width is None or design.board.height is None
    if auto_size:
        w, h = estimate_board_size(design)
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
    # shrink while everything still fits, then leave ~10 % room for the router
    best = (w, h)
    for _ in range(8):
        tw, th = math.floor(best[0] * 0.92), math.floor(best[1] * 0.92)
        if tw < 10 or th < 10 or attempt(tw, th) is None:
            break
        best = (tw, th)
    fw, fh = max(math.ceil(best[0] * 1.1), 10), max(math.ceil(best[1] * 1.1), 10)
    result = attempt(fw, fh)
    if result is None:
        fw, fh = best
        result = attempt(fw, fh)
    design.board.width, design.board.height = float(fw), float(fh)
    design.board.routing_slack_applied = True
    result.notes.append(f"auto-sized board: {fw:g} x {fh:g} mm")
    return result


def _place_once(design: Design, width: float, height: float, refine_passes: int) -> PlacementResult:
    pl = _Placer(design, width, height)
    comps = design.components
    notes: list[str] = []

    # 1. fixed parts
    for c in comps.values():
        if c.hint.at is not None:
            rot = c.hint.rot or 0.0
            pl.commit(c, c.hint.at[0], c.hint.at[1], rot)
            if not contains(pl.board, pl.boxes[c.ref]):
                notes.append(f"{c.ref} at {c.hint.at} extends past the board outline")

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
                # parts hinted `near:` a placed target go first -- smallest first, so decoupling caps
                # claim the spots next to the IC pins before bigger companions (flash, crystal) do
                return (1, 1, -area, conn, 0)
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
