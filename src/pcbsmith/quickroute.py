"""A small grid router for previews where Freerouting is not available -- the browser playground.

Two copper layers, a grid of 0.1-0.2 mm, 45-degree moves, vias, one net after another (shortest
first) with a couple of re-ordered passes. Every track and via keeps its netclass clearance from
pads, other tracks and the board edge on the grid. It is no Freerouting: no push-and-shove, no
optimisation, and nothing here is checked by KiCad's DRC -- it shows in seconds that a placement
routes, and roughly how. The CLI routes with Freerouting and checks the result with KiCad.

Ground (and the inner planes of 4/6-layer boards) is left to the copper pour, as on the real board.
"""

from __future__ import annotations

import heapq
import math
import time
from array import array
from dataclasses import dataclass, field

from .board import Track, Via
from .geometry import rotate, to_board
from .spec import Design

__all__ = ["QuickRoute", "quick_route"]

_DIRS = ((1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1))
FREE, BLOCKED = -1, -2
HOLE_CLEARANCE = 0.25            # copper to a non-plated hole (KiCad's and JLCPCB's usual minimum)


@dataclass
class QuickRoute:
    tracks: list[Track] = field(default_factory=list)
    vias: list[Via] = field(default_factory=list)
    routed: int = 0                  # connections made
    failed: list[str] = field(default_factory=list)   # "NET: REF.PAD -> REF.PAD"
    skipped: list[str] = field(default_factory=list)  # nets left to a pour / plane
    pour_joined: int = 0             # 2 layers: ground connections also drawn as tracks (best effort)
    pour_left: int = 0               # ... and those left to the copper pour alone
    seconds: float = 0.0
    grid: float = 0.2
    violations: int = 0              # clearance problems the grid let through (exact check afterwards)

    @property
    def total(self) -> int:
        return self.routed + len(self.failed)


# ---------------------------------------------------------------------------- geometry helpers
def _seg_dist(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


class _Shape:
    """A pad, track segment or via: a convex polygon (possibly a point or segment) grown by r."""

    __slots__ = ("pts", "r", "bbox")

    def __init__(self, pts: list[tuple[float, float]], r: float):
        self.pts, self.r = pts, r
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        self.bbox = (min(xs) - r, min(ys) - r, max(xs) + r, max(ys) + r)

    def dist(self, x: float, y: float) -> float:
        """Distance from (x, y) to the copper (negative inside)."""
        pts = self.pts
        n = len(pts)
        if n == 1:
            return math.hypot(x - pts[0][0], y - pts[0][1]) - self.r
        if n == 2:
            return _seg_dist(x, y, *pts[0], *pts[1]) - self.r
        d = min(_seg_dist(x, y, *pts[i], *pts[(i + 1) % n]) for i in range(n))
        pos = neg = False                          # inside a convex polygon: on one side of every edge
        for i in range(n):
            (x1, y1), (x2, y2) = pts[i], pts[(i + 1) % n]
            cr = (x2 - x1) * (y - y1) - (y2 - y1) * (x - x1)
            pos, neg = pos or cr > 0, neg or cr < 0
        return (-d if not (pos and neg) else d) - self.r


def _pad_shape(c, p) -> _Shape:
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
    corners = []
    for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        lx, ly = rotate(sx * iw / 2, sy * ih / 2, p.angle)
        corners.append(to_board(p.x + lx, p.y + ly, c.x, c.y, c.rot, c.bottom))
    if iw <= 1e-9 and ih <= 1e-9:
        return _Shape([corners[0]], r)
    if iw <= 1e-9 or ih <= 1e-9:
        return _Shape([corners[0], corners[2]], r)
    return _Shape(corners, r)


# ---------------------------------------------------------------------------- the grid
class _Grid:
    def __init__(self, design: Design, g: float, classes: dict[str, tuple[float, float]], via_r: float):
        self.d, self.g = design, g
        self.nx = int(math.ceil(design.board.width / g)) + 1
        self.ny = int(math.ceil(design.board.height / g)) + 1
        n = self.nx * self.ny
        self.layers = ["F.Cu", "B.Cu"]
        self.classes = classes                      # class -> (track half width, clearance)
        self.via_r = via_r
        self.copper = [array("h", [FREE]) * n for _ in self.layers]
        # per class: where a track centre of that class may not go (another net's copper too close)
        self.halo = {k: [array("h", [FREE]) * n for _ in self.layers] for k in classes}
        self.via_halo = [array("h", [FREE]) * n for _ in self.layers]

    def grow(self, r: float) -> float:
        """A keep-out radius for track centres on grid points: a diagonal step between two points
        that are both ``r`` from a corner passes closer than ``r`` in the middle, so add that."""
        h = self.g * 0.7072
        return r + (r - math.sqrt(max(r * r - h * h, 0.0))) + 0.002

    def mark(self, shape: _Shape, layer: int, net: int, klass_clear: float) -> None:
        """Copper of ``net`` on ``layer``: blocks other nets' track centres by their half width plus
        the larger clearance, and other nets' vias likewise."""
        g, nx, ny = self.g, self.nx, self.ny
        reach = max(self.grow(hw + max(clr, klass_clear)) for hw, clr in self.classes.values())
        reach = max(reach, self.via_r + max(clr for _, clr in self.classes.values()))
        x0, y0, x1, y1 = shape.bbox
        ix0, iy0 = max(0, int((x0 - reach) / g)), max(0, int((y0 - reach) / g))
        ix1, iy1 = min(nx - 1, int(math.ceil((x1 + reach) / g))), min(ny - 1, int(math.ceil((y1 + reach) / g)))
        copper = self.copper[layer]
        halos = [(self.halo[k][layer], self.grow(hw + max(clr, klass_clear))) for k, (hw, clr) in self.classes.items()]
        vh = self.via_halo[layer]
        vreach = self.via_r + max(max(clr for _, clr in self.classes.values()), klass_clear)
        for iy in range(iy0, iy1 + 1):
            y = iy * g
            row = iy * nx
            for ix in range(ix0, ix1 + 1):
                x = ix * g
                dd = shape.dist(x, y)
                if dd >= reach:
                    continue
                k = row + ix
                if dd <= g * 0.5:                  # on the copper (within half a cell)
                    v = copper[k]
                    copper[k] = net if v in (FREE, net) else BLOCKED
                for arr, r in halos:
                    if dd < r:
                        v = arr[k]
                        arr[k] = net if v in (FREE, net) else BLOCKED
                if dd < vreach:
                    v = vh[k]
                    vh[k] = net if v in (FREE, net) else BLOCKED

    def block(self, shape: _Shape, grow: float, layers: tuple[int, ...]) -> None:
        """Block every cell within ``grow`` of ``shape`` (antenna keep-outs)."""
        g, nx = self.g, self.nx
        x0, y0, x1, y1 = shape.bbox
        cells = [iy * nx + ix
                 for iy in range(max(0, int((y0 - grow) / g)), min(self.ny - 1, int(math.ceil((y1 + grow) / g))) + 1)
                 for ix in range(max(0, int((x0 - grow) / g)), min(nx - 1, int(math.ceil((x1 + grow) / g))) + 1)
                 if shape.dist(ix * g, iy * g) < grow]
        for li in layers:
            for arr in [self.copper[li], self.via_halo[li]] + [h[li] for h in self.halo.values()]:
                for k in cells:
                    arr[k] = BLOCKED


# ---------------------------------------------------------------------------- routing
def _crossings(poly: list[tuple[float, float]], y: float) -> list[float]:
    xs = []
    n = len(poly)
    for i in range(n):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xs.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
    xs.sort()
    return xs


def _edge_mask(design: Design, inset: float, g: float, nx: int, ny: int) -> array:
    """FREE where a track centre (or via) keeps ``inset`` from the board edge and the cut-outs,
    BLOCKED elsewhere -- built row by row from the allowed x intervals."""
    from .geometry import offset_polygon
    b = design.board
    W, H = b.width, b.height
    mask = array("h", [BLOCKED]) * (nx * ny)
    free_row = array("h", [FREE]) * nx
    blocked_row = array("h", [BLOCKED]) * nx
    inner = offset_polygon(b.outline, inset) if b.shape == "polygon" else None
    cuts = []
    for kind, gm in b.cutouts:
        if kind == "circle":
            cuts.append(("circle", (gm[0], gm[1], gm[2] + inset)))
        else:
            cuts.append(("poly", offset_polygon(list(gm), -inset)))
    for iy in range(ny):
        y = iy * g
        if b.shape == "round":
            R, cy = W / 2 - inset, H / 2
            if abs(y - cy) > R:
                continue
            half = math.sqrt(R * R - (y - cy) ** 2)
            spans = [(W / 2 - half, W / 2 + half)]
        elif inner is not None:
            xs = _crossings(inner, y)
            spans = list(zip(xs[0::2], xs[1::2]))
        else:
            if y < inset or y > H - inset:
                continue
            spans = [(inset, W - inset)]
        row = iy * nx
        for x0, x1 in spans:
            i0, i1 = max(0, math.ceil(x0 / g - 1e-9)), min(nx - 1, math.floor(x1 / g + 1e-9))
            if i1 >= i0:
                mask[row + i0:row + i1 + 1] = free_row[:i1 - i0 + 1]
        for kind, gm in cuts:                         # holes in the board
            if kind == "circle":
                ccx, ccy, cr = gm
                if abs(y - ccy) >= cr:
                    continue
                half = math.sqrt(cr * cr - (y - ccy) ** 2)
                holes = [(ccx - half, ccx + half)]
            else:
                xs = _crossings(gm, y)
                holes = list(zip(xs[0::2], xs[1::2]))
            for x0, x1 in holes:
                i0, i1 = max(0, math.floor(x0 / g)), min(nx - 1, math.ceil(x1 / g))
                if i1 >= i0:
                    mask[row + i0:row + i1 + 1] = blocked_row[:i1 - i0 + 1]
    return mask


def _path_to_items(path: list[tuple[int, int]], grid: _Grid, net: str, width: float, neck_width: float,
                   neck: set[int], via: tuple[float, float]) -> tuple[list[Track], list[Via]]:
    """Grid path [(layer, cell)] -> tracks (corners only; thinner on any step that touches ``neck``,
    where the route was planned for the thin width) and vias."""
    g, nx = grid.g, grid.nx
    tracks: list[Track] = []
    vias: list[Via] = []

    def xy(k: int) -> tuple[float, float]:
        return (round((k % nx) * g, 4), round((k // nx) * g, 4))

    run: list[tuple[float, float]] = [xy(path[0][1])]
    run_w = None
    for (la, ka), (lb, kb) in zip(path, path[1:]):
        if la != lb:                                  # a via
            if len(run) >= 2:
                tracks.append(Track(net, grid.layers[la], run_w, _corners(run)))
            x, y = xy(kb)
            vias.append(Via(net, x, y, via[0], via[1]))
            run, run_w = [(x, y)], None
            continue
        w = neck_width if (ka in neck or kb in neck) else width
        if run_w is not None and w != run_w:
            tracks.append(Track(net, grid.layers[la], run_w, _corners(run)))
            run = [run[-1]]
        run_w = w
        run.append(xy(kb))
    if len(run) >= 2:
        tracks.append(Track(net, grid.layers[path[-1][0]], run_w, _corners(run)))
    return tracks, vias


def _corners(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out = [pts[0]]
    for i in range(1, len(pts) - 1):
        (ax, ay), (bx, by), (cx, cy) = out[-1], pts[i], pts[i + 1]
        if abs((bx - ax) * (cy - by) - (by - ay) * (cx - bx)) > 1e-9:
            out.append(pts[i])
    out.append(pts[-1])
    return out


def quick_route(design: Design, budget_s: float = 25.0, max_cells: int = 1_500_000) -> QuickRoute:
    """Route the placed ``design`` on a grid. Returns tracks, vias and what could not be routed."""
    t0 = time.time()
    r = design.rules
    fine = any(min(p.w, p.h) < 0.35 for c in design.components.values() if c.placed
               for p in c.footprint.pads if p.is_copper)
    area = (design.board.width or 0) * (design.board.height or 0)
    g = 0.1 if fine and area / 0.01 * 2 <= max_cells else 0.2
    if area / (g * g) * 2 > max_cells:
        g = round(math.sqrt(area * 2 / max_cells) + 0.05, 1)
    widths = {"Default": r.track, "Power": r.power_track, "Fine": r.fine_track, "Diff": r.diff_track}
    clears = {"Fine": r.fine_clearance}
    classes = {k: (widths[k] / 2, clears.get(k, r.clearance)) for k in widths}
    # "Neck": a normal net thinned to the Fine width right at a fine-pitch pad (as Freerouting does)
    classes["Neck"] = (r.fine_track / 2, r.clearance)
    # nets sized for a current or spaced for a voltage (`currents:` / `voltages:`) get a class of their own
    for n in design.nets.values():
        if (n.width is not None or n.clearance is not None) and n.klass != "Diff":
            base_w, base_c = classes.get(n.klass, classes["Default"])
            classes["net:" + n.name] = ((n.width / 2) if n.width is not None else base_w,
                                        n.clearance if n.clearance is not None else base_c)

    def klass_of(name: str) -> str:
        return _klass(design, classes, name)
    result = QuickRoute(grid=g)

    # nets to route: not ground (poured), not an inner plane's net
    planes = set(design.plane_nets().values()) if design.board.layers > 2 else set()
    nets = []
    for name, net in design.nets.items():
        if len(net.pins) < 2:
            continue
        if (net.is_ground and design.board.ground_pour) or name in planes:
            result.skipped.append(name)
            continue
        nets.append(name)
    net_id = {name: i for i, name in enumerate(design.nets)}

    # every copper pad on its own -- a footprint may repeat a number (the two tabs of a battery
    # holder, the four legs of a tactile switch, a regulator's tab), and KiCad wants each one joined
    pads: dict[tuple[str, str, int], list[tuple[int, _Shape]]] = {}
    count: dict[tuple[str, str], int] = {}
    all_pads: list[tuple[int, int, _Shape, float]] = []      # (layer, net id, shape, clearance)
    for c in design.components.values():
        if not c.placed:
            continue
        for p in c.footprint.pads:
            if p.kind == "np_thru_hole":             # a bare hole: no copper near it on any layer
                hx, hy = to_board(p.x, p.y, c.x, c.y, c.rot, c.bottom)
                hole = _Shape([(hx, hy)], max(p.drill or (p.w, p.h)) / 2)
                for li in (0, 1):
                    all_pads.append((li, -10 - len(all_pads), hole, HOLE_CLEARANCE))
                continue
            if not p.is_copper:
                continue
            net = design.net_of(c.ref, p.number)
            nid = net_id.get(net, -10 - len(all_pads)) if net else -10 - len(all_pads)
            shape = _pad_shape(c, p)
            if p.kind == "thru_hole" or p.through:
                lays = [0, 1]
            else:
                lays = [1 if (c.bottom == ("F.Cu" in p.copper_layers())) else 0]
            klass = klass_of(net) if net else "Default"
            clr = classes.get(klass, classes["Default"])[1]
            for li in lays:
                all_pads.append((li, nid, shape, clr))
            if net:
                i = count.get((c.ref, p.number), 0)
                count[(c.ref, p.number)] = i + 1
                pads[(c.ref, p.number, i)] = [(li, shape) for li in lays]

    def connections(name: str) -> list[tuple[tuple[str, str, int], tuple[str, str, int]]]:
        """Pad pairs to join, in nearest-neighbour (Prim) order."""
        pins = [(ref, num, i) for ref, num in dict.fromkeys(design.nets[name].pins)
                for i in range(count.get((ref, num), 0))]
        if len(pins) < 2:
            return []
        def centre(pin):
            s = pads[pin][0][1]
            return (sum(x for x, _ in s.pts) / len(s.pts), sum(y for _, y in s.pts) / len(s.pts))
        pos = {pin: centre(pin) for pin in pins}
        tree, rest, out = [pins[0]], set(pins[1:]), []
        while rest:
            a, b = min(((a, b) for a in tree for b in rest), key=lambda ab: math.dist(pos[ab[0]], pos[ab[1]]))
            out.append((a, b))
            tree.append(b)
            rest.discard(b)
        return out

    hpwl = {}
    for name in nets:
        conns = connections(name)
        hpwl[name] = sum(math.dist(_c(pads[a]), _c(pads[b])) for a, b in conns)
    order = sorted(nets, key=lambda n: hpwl[n])
    best: QuickRoute | None = None
    for _attempt in range(3):
        if time.time() - t0 > budget_s * 0.6 and best is not None:
            break
        # on 2 layers ground is routed too, last and best effort: the pour joins whatever is left
        extra = result.skipped if design.board.layers == 2 else []
        fanout = result.skipped if design.board.layers > 2 else []
        res = _route_pass(design, g, classes, order, net_id, pads, all_pads, connections,
                          budget_s - (time.time() - t0), extra, fanout)
        res.skipped = result.skipped
        res.grid = g
        if best is None or len(res.failed) < len(best.failed):
            best = res
        if not res.failed:
            break
        failed_nets = list(dict.fromkeys(f.split(":")[0] for f in res.failed))
        order = failed_nets + [n for n in order if n not in failed_nets]
    from .routecheck import clearance_violations, nudge_apart
    if clearance_violations(design, best.tracks, best.vias):
        nudge_apart(design, best.tracks, best.vias)
    best.violations = len(clearance_violations(design, best.tracks, best.vias))
    best.seconds = round(time.time() - t0, 2)
    return best


def _klass(design, classes: dict, name: str) -> str:
    """The class a net routes with: its own (sized / spaced, ``net:NAME``) or its kind's."""
    return "net:" + name if "net:" + name in classes else design.nets[name].klass


def _c(entries) -> tuple[float, float]:
    s = entries[0][1]
    return (sum(x for x, _ in s.pts) / len(s.pts), sum(y for _, y in s.pts) / len(s.pts))


def _route_pass(design, g, classes, order, net_id, pads, all_pads, connections, budget,
                best_effort: list[str] = (), fanout: list[str] = ()) -> QuickRoute:
    t0 = time.time()
    r = design.rules
    via_r = r.via_diameter / 2
    grid = _Grid(design, g, classes, via_r)
    nx = grid.nx
    out = QuickRoute()
    edge = r.edge_clearance
    masks: dict[float, array] = {}                   # board edge and cut-outs, per class width
    for k, (hw, _clr) in classes.items():
        inset = round(grid.grow(edge + hw), 4)
        if inset not in masks:
            masks[inset] = _edge_mask(design, inset, g, nx, grid.ny)
        grid.halo[k] = [array("h", masks[inset]) for _ in range(2)]
    vmask = _edge_mask(design, edge + via_r, g, nx, grid.ny)
    grid.via_halo = [array("h", vmask) for _ in range(2)]
    for c in design.components.values():             # keep-outs (antennas)
        if not c.placed:
            continue
        for layers, poly in c.footprint.keepouts:
            pts = [to_board(x, y, c.x, c.y, c.rot, c.bottom) for x, y in poly]
            shape = _Shape(pts, 0.0)
            lis = tuple(i for i, lay in enumerate(grid.layers)
                        if lay in layers or "*.Cu" in layers or "F&B.Cu" in layers) or (0, 1)
            grid.block(shape, 0.2, lis)
    for li, nid, shape, clr in all_pads:
        grid.mark(shape, li, nid, clr)

    via_cost = 1.2 / g                               # a via costs about 1.2 mm of track
    for name in list(order) + list(best_effort):
        poured = name in best_effort
        if time.time() - t0 > budget:
            if poured:
                out.pour_left += len(connections(name))
            else:
                out.failed += [f"{name}: out of time" for _ in connections(name)]
            continue
        nid = net_id[name]
        klass = _klass(design, classes, name)
        hw, clr = classes.get(klass, classes["Default"])
        halo = grid.halo.get(klass, grid.halo["Default"])
        nhw = classes["Neck"][0]
        neckable = (klass in ("Default", "Power", "Diff") or klass.startswith("net:")) and nhw < hw
        copper = grid.copper
        tree: set[tuple[int, int]] = set()            # (layer, cell) of this net's routed copper
        net_neck: set[int] = set()                    # where this net has gone thin so far
        for a, b in connections(name):
            # next to the two pads a thick track may neck down to the Fine width -- and so may a
            # branch that starts on a part of the net that is thin already
            neck = (_near_cells(grid, pads[a] + pads[b], 0.8) | net_neck) if neckable else set()
            ph = grid.halo["Neck"] if neck else halo
            src = _pad_cells(grid, pads[a], nid, ph) | tree
            dst = _pad_cells(grid, pads[b], nid, ph)
            path = _astar(grid, src, dst, nid, halo, copper, via_cost, max(0.5, budget - (time.time() - t0)),
                          neck, grid.halo["Neck"])
            if path is None:
                if poured:
                    out.pour_left += 1
                else:
                    out.failed.append(f"{name}: {a[0]}.{a[1]} -> {b[0]}.{b[1]}")
                continue
            if poured:
                out.pour_joined += 1
            else:
                out.routed += 1
            path = _smooth(path, grid, nid, halo, neck, grid.halo["Neck"])
            tracks, vias = _path_to_items(path, grid, name, hw * 2, nhw * 2, neck,
                                          (r.via_diameter, r.via_drill))
            out.tracks += tracks
            out.vias += vias
            for t in tracks:
                for (ax, ay), (bx, by) in zip(t.points, t.points[1:]):
                    grid.mark(_Shape([(ax, ay), (bx, by)], t.width / 2), grid.layers.index(t.layer), nid, clr)
            for v in vias:
                for li in range(2):
                    grid.mark(_Shape([(v.x, v.y)], via_r), li, nid, clr)
            tree.update(path)
            net_neck |= neck

    # 4/6 layers: every surface pad of a plane's net gets a short track to its own via (the plane
    # does the rest), as on the real board
    for name in fanout:
        nid = net_id[name]
        klass = _klass(design, classes, name)
        hw, clr = classes.get(klass, classes["Default"])
        nhw = classes["Neck"][0]
        for (ref, num, _i), entries in pads.items():
            if design.net_of(ref, num) != name or len(entries) != 1 or time.time() - t0 > budget:
                continue                              # through-hole pads reach the planes already
            li, shape = entries[0]
            neck = _near_cells(grid, entries, 0.8)
            src = _pad_cells(grid, entries, nid, grid.halo["Neck"])
            path = None
            for reach in (1.6, 3.0):                  # a crowded pad: look a little further out for room
                spots = _via_spots(grid, shape, nid, via_r, reach)
                if spots:
                    path = _astar(grid, src, {(li, k) for k in spots}, nid, grid.halo.get(klass, grid.halo["Default"]),
                                  grid.copper, 1e9, 1.0, neck, grid.halo["Neck"])
                if path is not None:
                    break
            if path is None:
                out.pour_left += 1
                continue
            out.pour_joined += 1
            end = path[-1][1]
            tracks, _ = _path_to_items(path, grid, name, hw * 2, nhw * 2, neck, (r.via_diameter, r.via_drill))
            x, y = round((end % nx) * g, 4), round((end // nx) * g, 4)
            via = Via(name, x, y, r.via_diameter, r.via_drill)
            out.tracks += tracks
            out.vias.append(via)
            for t in tracks:
                for (ax, ay), (bx, by) in zip(t.points, t.points[1:]):
                    grid.mark(_Shape([(ax, ay), (bx, by)], t.width / 2), grid.layers.index(t.layer), nid, clr)
            for lj in range(2):
                grid.mark(_Shape([(x, y)], via_r), lj, nid, clr)
    return out


def _via_spots(grid: _Grid, shape: _Shape, nid: int, via_r: float, reach: float = 1.6) -> set[int]:
    """Cells within ``reach`` of a pad where a via of ``nid`` fits (clear on both outer layers) without
    sitting on the pad itself."""
    g, nx = grid.g, grid.nx
    out: set[int] = set()
    x0, y0, x1, y1 = shape.bbox
    for iy in range(max(0, int((y0 - reach) / g)), min(grid.ny - 1, int(math.ceil((y1 + reach) / g))) + 1):
        for ix in range(max(0, int((x0 - reach) / g)), min(nx - 1, int(math.ceil((x1 + reach) / g))) + 1):
            k = iy * nx + ix
            if all(grid.via_halo[li][k] in (FREE, nid) and grid.copper[li][k] in (FREE, nid) for li in (0, 1)) \
                    and shape.dist(ix * g, iy * g) > via_r + 0.1:
                out.add(k)
    return out


def _smooth(path: list[tuple[int, int]], grid: _Grid, nid: int, halo, neck: set[int], neck_halo,
            lookahead: int = 80) -> list[tuple[int, int]]:
    """Pull the grid path straight: from each corner, jump to the furthest later cell on the same
    layer that a straight line reaches through free cells (and without crossing in or out of the
    neck zone, so the track width along it stays the one it was checked for)."""
    nx = grid.nx
    cop = grid.copper

    def free(li: int, k: int, in_neck: bool) -> bool:
        if (k in neck) != in_neck:
            return False
        c = cop[li][k]
        h = (neck_halo if in_neck else halo)[li][k]
        return (c == FREE or c == nid) and (h == FREE or h == nid)

    def clear(li: int, a: int, b: int) -> bool:
        ax, ay, bx, by = a % nx, a // nx, b % nx, b // nx
        in_neck = a in neck
        if (b in neck) != in_neck:
            return False
        steps = int(max(abs(bx - ax), abs(by - ay)) * 3) + 1
        for i in range(1, steps):
            x, y = ax + (bx - ax) * i / steps, ay + (by - ay) * i / steps
            x0, y0 = int(x), int(y)
            for cx, cy in ((x0, y0), (x0 + 1, y0), (x0, y0 + 1), (x0 + 1, y0 + 1)):
                if (cx != x or cy != y) and abs(cx - x) < 1 and abs(cy - y) < 1:
                    if not free(li, cy * nx + cx, in_neck):
                        return False
        return True

    out = [path[0]]
    i, n = 0, len(path)
    while i < n - 1:
        li, k = path[i]
        if path[i + 1][0] != li:                     # a via: keep it
            out.append(path[i + 1])
            i += 1
            continue
        best = i + 1
        for j in range(min(n - 1, i + lookahead), i + 1, -1):
            if path[j][0] == li and all(path[m][0] == li for m in range(i + 1, j)) and clear(li, k, path[j][1]):
                best = j
                break
        out.append(path[best])
        i = best
    return out


def _near_cells(grid: _Grid, entries, reach: float) -> set[int]:
    """Cells within the pads' bounding boxes grown by ``reach`` (both layers)."""
    g, nx = grid.g, grid.nx
    out: set[int] = set()
    for _li, shape in entries:
        x0, y0, x1, y1 = shape.bbox
        ix0, ix1 = max(0, int((x0 - reach) / g)), min(nx - 1, int(math.ceil((x1 + reach) / g)))
        for iy in range(max(0, int((y0 - reach) / g)), min(grid.ny - 1, int(math.ceil((y1 + reach) / g))) + 1):
            out.update(range(iy * nx + ix0, iy * nx + ix1 + 1))
    return out


def _pad_cells(grid: _Grid, entries, nid: int, halo) -> set[tuple[int, int]]:
    """Grid cells on a pad's copper, on each of its layers -- those clear of other nets' keep-outs
    (a track ending there keeps its clearance), else the one nearest the pad's centre."""
    g, nx = grid.g, grid.nx
    cells = set()
    for li, shape in entries:
        mine = []
        x0, y0, x1, y1 = shape.bbox
        for iy in range(max(0, int(y0 / g) - 1), min(grid.ny - 1, int(math.ceil(y1 / g)) + 1) + 1):
            for ix in range(max(0, int(x0 / g) - 1), min(nx - 1, int(math.ceil(x1 / g)) + 1) + 1):
                if shape.dist(ix * g, iy * g) <= 0.0:
                    k = iy * nx + ix
                    if halo[li][k] in (FREE, nid):
                        mine.append((li, k))
        if not mine:
            cx = sum(x for x, _ in shape.pts) / len(shape.pts)
            cy = sum(y for _, y in shape.pts) / len(shape.pts)
            mine.append((li, int(round(cy / g)) * nx + int(round(cx / g))))
        cells.update(mine)
    return cells


def _astar(grid: _Grid, src: set, dst: set, nid: int, halo, copper, via_cost: float, budget: float,
           neck: set[int] = frozenset(), neck_halo=None):
    """A short path from any source cell to any destination cell: 8 directions per layer and vias
    between the two layers; a cell is free for ``nid`` when no other net's copper or clearance zone
    covers it. The heuristic is weighted a little (faster, slightly longer routes)."""
    nx, ny = grid.nx, grid.ny
    N = nx * ny
    vh0, vh1 = grid.via_halo
    cop = copper
    hal = halo
    nh = neck_halo if neck_halo is not None else halo
    dst_set = {li * N + k for li, k in dst}
    tx = sum(k % nx for _, k in dst) / len(dst)
    ty = sum(k // nx for _, k in dst) / len(dst)
    W = 1.5

    def free(li: int, k: int) -> bool:
        c = cop[li][k]
        if c != FREE and c != nid:
            return False
        h = nh[li][k] if k in neck else hal[li][k]
        return h == FREE or h == nid

    best = array("d", [1e18]) * (2 * N)
    prev = array("i", [-1]) * (2 * N)
    heap: list = []
    for li, k in src:
        node = li * N + k
        best[node] = 0.0
        dx, dy = abs(k % nx - tx), abs(k // nx - ty)
        heapq.heappush(heap, (W * (max(dx, dy) + 0.41421356 * min(dx, dy)), 0.0, node))
    deadline = time.time() + budget
    expanded = 0
    push, pop = heapq.heappush, heapq.heappop
    while heap:
        _f, gcost, node = pop(heap)
        if gcost > best[node] + 1e-9:
            continue
        if node in dst_set:
            path = []
            cur = node
            while cur != -1:
                path.append((cur // N, cur % N))
                cur = prev[cur]
            return path[::-1]
        expanded += 1
        if expanded & 4095 == 0 and time.time() > deadline:
            return None
        li, k = divmod(node, N)
        ix, iy = k % nx, k // nx
        base = li * N
        for dx, dy in _DIRS:
            jx, jy = ix + dx, iy + dy
            if jx < 0 or jy < 0 or jx >= nx or jy >= ny:
                continue
            j = jy * nx + jx
            nb = base + j
            if nb not in dst_set and not free(li, j):
                continue
            if dx and dy:
                if not (free(li, iy * nx + jx) or free(li, jy * nx + ix)):
                    continue                          # no squeezing diagonally between two obstacles
                ng = gcost + 1.41421356
            else:
                ng = gcost + 1.0
            if ng < best[nb] - 1e-9:
                best[nb] = ng
                prev[nb] = node
                ex, ey = abs(jx - tx), abs(jy - ty)
                push(heap, (ng + W * (max(ex, ey) + 0.41421356 * min(ex, ey)), ng, nb))
        # a via to the other layer
        oj = 1 - li
        nb = oj * N + k
        v0, v1 = vh0[k], vh1[k]
        if (v0 == FREE or v0 == nid) and (v1 == FREE or v1 == nid) and (nb in dst_set or free(oj, k)):
            ng = gcost + via_cost
            if ng < best[nb] - 1e-9:
                best[nb] = ng
                prev[nb] = node
                ex, ey = abs(ix - tx), abs(iy - ty)
                push(heap, (ng + W * (max(ex, ey) + 0.41421356 * min(ex, ey)), ng, nb))
    return None
