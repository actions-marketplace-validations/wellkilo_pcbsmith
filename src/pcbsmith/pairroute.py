"""Coupled routing of differential pairs, before the autorouter runs.

Freerouting routes nets one by one, so the two halves of a pair would wander apart. Instead we
route each pair ourselves first, as one "fat" trace (both tracks plus the gap) on a fine grid:

1. Pair *sites* are places where a P pad and an N pad sit next to each other (connector pins,
   ESD chip, MCU pins, a pair of series resistors). Neighbouring sites are joined along a minimum
   spanning tree.
2. For each joint, both ends get an *escape point* just outside their pad row; an A* search on a
   0.1 mm grid (45-degree moves, bends penalised) finds the centre line between them, keeping
   ``width + gap/2 + clearance`` away from every pad, hole, keep-out and the board edge.
3. The centre line is offset to both sides, short fan-ins connect the pads, and the result is
   checked against all copper. It is handed to Freerouting as *protected* wiring, so the
   autorouter routes everything else around it (and finishes the leftover stubs, e.g. the second
   D+/D- pad of a USB-C receptacle).

Joints that cannot be coupled (pair polarity swapped between the ends, no room, ends on
different layers) are simply left to the autorouter, like before.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field

from .board import Track
from .diffpair import _Obstacle, _obstacles, _seg_seg
from .geometry import to_board
from .spec import Design, DiffPair

__all__ = ["PairRoute", "route_pairs"]

Pt = tuple[float, float]
GRID = 0.1                                       # mm
DIRS = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]   # 45-degree steps, +y down
SITE_PAD_DIST = 2.6                              # P and N pads closer than this form a pair site
SITE_MERGE = 3.0                                 # couples closer than this belong to the same site


@dataclass
class _Pad:
    ref: str
    number: str
    net: str
    pos: Pt
    layers: set[str]
    ext: Pt                                      # half extents along board x / y
    comp: Pt                                     # centre of the owning part


@dataclass
class PairRoute:
    pair: str
    tracks: list[Track] = field(default_factory=list)
    joints: int = 0                              # joints routed as a coupled pair
    skipped: list[str] = field(default_factory=list)

    @property
    def coupled_length(self) -> float:
        return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for t in self.tracks for a, b in zip(t.points, t.points[1:])) / 2


def _unit(v: Pt) -> Pt:
    n = math.hypot(*v)
    return (v[0] / n, v[1] / n) if n > 1e-12 else (0.0, 0.0)


def _dir_index(d: Pt) -> int | None:
    """Index into DIRS for an (almost) axis-aligned or diagonal unit vector."""
    for i, (dx, dy) in enumerate(DIRS):
        u = _unit((dx, dy))
        if abs(u[0] - d[0]) < 1e-6 and abs(u[1] - d[1]) < 1e-6:
            return i
    return None


def _pads(design: Design, nets: set[str]) -> list[_Pad]:
    out = []
    for c in design.components.values():
        if not c.placed:
            continue
        for p in c.footprint.pads:
            if not p.number or not p.is_copper:
                continue
            net = design.net_of(c.ref, p.number)
            if net not in nets:
                continue
            if p.kind == "thru_hole" or any(lay in ("*.Cu", "F&B.Cu") for lay in p.layers):
                layers = set(design.copper_layers)
            else:
                layers = {("B." if c.bottom else "F.") + "Cu"} if "F.Cu" in p.layers else \
                    {("F." if c.bottom else "B.") + "Cu"}
            ang = ((c.rot - p.angle) if c.bottom else (c.rot + p.angle)) % 180
            if abs(ang - 90) < 1e-6:
                ext = (p.h / 2, p.w / 2)
            elif abs(ang) < 1e-6 or abs(ang - 180) < 1e-6:
                ext = (p.w / 2, p.h / 2)
            else:
                r = max(p.w, p.h) / 2
                ext = (r, r)
            out.append(_Pad(c.ref, p.number, net, to_board(p.x, p.y, c.x, c.y, c.rot, c.bottom), layers, ext,
                            (c.x, c.y)))
    return out


# ---------------------------------------------------------------------- the grid

class _Grid:
    def __init__(self, design: Design, layer: str, obstacles: list[_Obstacle], inflate: float, edge: float):
        self.nx = int(math.ceil(design.board.width / GRID)) + 1
        self.ny = int(math.ceil(design.board.height / GRID)) + 1
        self.blocked = bytearray(self.nx * self.ny)
        nx, ny = self.nx, self.ny
        # board edge
        e = int(math.ceil(edge / GRID))
        for iy in range(ny):
            row = iy * nx
            if iy < e or iy >= ny - e:
                self.blocked[row:row + nx] = b"\x01" * nx
            else:
                self.blocked[row:row + e] = b"\x01" * e
                self.blocked[row + nx - e:row + nx] = b"\x01" * e
        for o in obstacles:
            if layer not in o.layers:
                continue
            self._paint(o, inflate)

    def _paint(self, o: _Obstacle, r: float):
        x0, y0, x1, y1 = o.bbox
        ix0, iy0 = max(0, int((x0 - r) / GRID)), max(0, int((y0 - r) / GRID))
        ix1, iy1 = min(self.nx - 1, int(math.ceil((x1 + r) / GRID))), min(self.ny - 1, int(math.ceil((y1 + r) / GRID)))
        nx = self.nx
        blocked = self.blocked
        rect = o.kind == "poly" and len(o.poly) == 4 and all(
            abs(a[0] - b[0]) < 1e-9 or abs(a[1] - b[1]) < 1e-9 for a, b in zip(o.poly, o.poly[1:] + o.poly[:1]))
        if o.kind == "circle":
            cx, cy, rr = o.a[0], o.a[1], (o.r + r) ** 2
            dist = None
        elif rect:
            dist = None
        else:
            def dist(x, y):
                return o.distance((x, y), (x, y))
        r2 = r * r
        for iy in range(iy0, iy1 + 1):
            y = iy * GRID
            row = iy * nx
            for ix in range(ix0, ix1 + 1):
                k = row + ix
                if blocked[k]:
                    continue
                x = ix * GRID
                if o.kind == "circle":
                    hit = (x - cx) ** 2 + (y - cy) ** 2 < rr
                elif rect:
                    dx = max(x0 - x, 0.0, x - x1)
                    dy = max(y0 - y, 0.0, y - y1)
                    hit = dx * dx + dy * dy < r2
                else:
                    hit = dist(x, y) < r
                if hit:
                    blocked[k] = 1

    def free(self, ix: int, iy: int) -> bool:
        return 0 <= ix < self.nx and 0 <= iy < self.ny and not self.blocked[iy * self.nx + ix]

    def astar(self, start: tuple[int, int], d0: int, goal: tuple[int, int], d_end: int, min_run: int,
              run0: int = 0, max_expand: int = 600_000) -> list[tuple[int, int]] | None:
        """Cheapest 45-degree path. Turning costs extra, U-turns are not allowed, and straight runs
        between turns are at least ``min_run`` cells -- otherwise the offset tracks would fold."""
        if not (self.free(*start) and self.free(*goal)):
            return None
        turn_cost = {0: 0.0, 1: 2.5, 2: 7.0}
        gx, gy = goal
        cap = min_run

        def h(ix: int, iy: int) -> float:
            dx, dy = abs(ix - gx), abs(iy - gy)
            return max(dx, dy) + (math.sqrt(2) - 1) * min(dx, dy)

        s0 = (start[0], start[1], d0, min(run0, cap))
        best: dict[tuple[int, int, int, int], float] = {s0: 0.0}
        prev: dict[tuple[int, int, int, int], tuple[int, int, int, int] | None] = {s0: None}
        heap = [(h(*start), 0.0, s0)]
        expanded = 0
        while heap:
            f, g, node = heapq.heappop(heap)
            ix, iy, d, run = node
            if g > best.get(node, math.inf) + 1e-9:
                continue
            if (ix, iy) == goal:
                path = []
                cur: tuple[int, int, int, int] | None = node
                while cur is not None:
                    path.append((cur[0], cur[1]))
                    cur = prev[cur]
                return path[::-1]
            expanded += 1
            if expanded > max_expand:
                return None
            for dd in (0, 1, -1, 2, -2):
                if dd and run < cap:
                    continue
                nd = (d + dd) % 8
                dx, dy = DIRS[nd]
                jx, jy = ix + dx, iy + dy
                if not self.free(jx, jy):
                    continue
                if dx and dy and not (self.free(ix + dx, iy) and self.free(ix, iy + dy)):
                    continue        # no squeezing diagonally between two blocked cells
                step = math.sqrt(2) if dx and dy else 1.0
                ng = g + step + turn_cost[abs(dd)]
                nrun = 1 if dd else min(run + 1, cap)
                if (jx, jy) == goal:
                    t = abs(((d_end - nd + 4) % 8) - 4)
                    if t > 2 or (t and nrun < cap):
                        continue
                    ng += turn_cost[t]
                key = (jx, jy, nd, nrun)
                if ng < best.get(key, math.inf) - 1e-9:
                    best[key] = ng
                    prev[key] = node
                    heapq.heappush(heap, (ng + h(jx, jy), ng, key))
        return None


def _polyline(cells: list[tuple[int, int]]) -> list[Pt]:
    """Grid path -> vertices where the direction changes."""
    pts = [cells[0]]
    for a, b, c in zip(cells, cells[1:], cells[2:]):
        if (b[0] - a[0], b[1] - a[1]) != (c[0] - b[0], c[1] - b[1]):
            pts.append(b)
    pts.append(cells[-1])
    return [(round(x * GRID, 4), round(y * GRID, 4)) for x, y in pts]


def _offset(poly: list[Pt], h: float) -> list[Pt]:
    """Offset a polyline by ``h`` to its left (mitred corners; corners are 45 or 90 degrees)."""
    dirs = [_unit((b[0] - a[0], b[1] - a[1])) for a, b in zip(poly, poly[1:])]
    norms = [(d[1], -d[0]) for d in dirs]          # left of the travel direction with +y down
    out = [(poly[0][0] + norms[0][0] * h, poly[0][1] + norms[0][1] * h)]
    for j in range(1, len(poly) - 1):
        n1, n2 = norms[j - 1], norms[j]
        k = 1 + n1[0] * n2[0] + n1[1] * n2[1]
        out.append((poly[j][0] + h * (n1[0] + n2[0]) / k, poly[j][1] + h * (n1[1] + n2[1]) / k))
    out.append((poly[-1][0] + norms[-1][0] * h, poly[-1][1] + norms[-1][1] * h))
    return [(round(x, 4), round(y, 4)) for x, y in out]


def _clean(poly: list[Pt]) -> list[Pt]:
    out: list[Pt] = []
    for p in poly:
        if out and math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) < 1e-4:
            continue
        if len(out) >= 2:
            a, b = out[-2], out[-1]
            cross = (b[0] - a[0]) * (p[1] - b[1]) - (b[1] - a[1]) * (p[0] - b[0])
            dot = (b[0] - a[0]) * (p[0] - b[0]) + (b[1] - a[1]) * (p[1] - b[1])
            if abs(cross) < 1e-6 and dot > 0:
                out[-1] = p
                continue
        out.append(p)
    return out


# ---------------------------------------------------------------------- sites

@dataclass
class _Couple:
    p: _Pad
    n: _Pad

    @property
    def mid(self) -> Pt:
        return ((self.p.pos[0] + self.n.pos[0]) / 2, (self.p.pos[1] + self.n.pos[1]) / 2)


def _sites(pads: list[_Pad], dp: DiffPair, layer: str) -> list[list[_Couple]]:
    P = [p for p in pads if p.net == dp.p and layer in p.layers]
    N = [p for p in pads if p.net == dp.n and layer in p.layers]
    def near(a: _Pad, b: _Pad) -> bool:
        return math.hypot(a.pos[0] - b.pos[0], a.pos[1] - b.pos[1]) <= SITE_PAD_DIST

    # pins of one part first (connector, MCU, ESD chip); pads left over may pair up across two
    # parts sitting side by side (series resistors R3/R4)
    couples = [_Couple(a, b) for a in P for b in N if a.ref == b.ref and near(a, b)]
    used = {id(x) for c in couples for x in (c.p, c.n)}
    couples += [_Couple(a, b) for a in P for b in N
                if a.ref != b.ref and id(a) not in used and id(b) not in used and near(a, b)]
    sites: list[list[_Couple]] = []
    for c in couples:
        # one site per pin group: couples on the same part(s) that sit close together
        home = next((s for s in sites if any(math.hypot(c.mid[0] - o.mid[0], c.mid[1] - o.mid[1]) <= SITE_MERGE
                                             and {c.p.ref, c.n.ref} & {o.p.ref, o.n.ref} for o in s)), None)
        if home is None:
            sites.append([c])
        else:
            home.append(c)
    return sites


def _centroid(site: list[_Couple]) -> Pt:
    xs = [c.mid[0] for c in site]
    ys = [c.mid[1] for c in site]
    return (sum(xs) / len(xs), sum(ys) / len(ys))


def _mst(points: list[Pt]) -> list[tuple[int, int]]:
    if len(points) < 2:
        return []
    inside = {0}
    edges = []
    while len(inside) < len(points):
        best = None
        for i in inside:
            for j in range(len(points)):
                if j in inside:
                    continue
                dd = math.hypot(points[i][0] - points[j][0], points[i][1] - points[j][1])
                if best is None or dd < best[0]:
                    best = (dd, i, j)
        assert best is not None
        edges.append((best[1], best[2]))
        inside.add(best[2])
    return edges


# ---------------------------------------------------------------------- one joint

@dataclass
class _End:
    couple: _Couple
    D: Pt                    # outward direction (towards the trunk), axis-aligned or diagonal
    E: Pt                    # escape point: where the centre line starts
    lead: Pt                 # first grid point of the A* search, ``E + D * lead``


def _pin_between(design: Design, c: _Couple) -> bool:
    """Another pin sits between the P and N pins (an ESD array's GND/VBUS pin): the pair has to stay
    apart there long enough for that pin's via to fit between the two tracks."""
    if c.p.ref != c.n.ref:
        return False
    comp = design.components[c.p.ref]
    (ax, ay), (bx, by) = c.p.pos, c.n.pos
    L2 = (bx - ax) ** 2 + (by - ay) ** 2
    for q in comp.footprint.pads:
        if not q.is_copper or q.number in (c.p.number, c.n.number):
            continue
        qx, qy = to_board(q.x, q.y, comp.x, comp.y, comp.rot, comp.bottom)
        t = ((qx - ax) * (bx - ax) + (qy - ay) * (by - ay)) / L2 if L2 else -1
        if 0.05 < t < 0.95 and abs((qx - ax) * (by - ay) - (qy - ay) * (bx - ax)) / math.sqrt(L2) < 0.3:
            return True
    return False


def _end(c: _Couple, towards: Pt, s: float, w: float, lead: float, extra: float) -> _End | None:
    M = c.mid
    T = _unit((c.n.pos[0] - c.p.pos[0], c.n.pos[1] - c.p.pos[1]))
    n1 = (-T[1], T[0])
    same_part = c.p.ref == c.n.ref
    if same_part:
        v = (M[0] - c.p.comp[0], M[1] - c.p.comp[1])
        if math.hypot(*v) < 0.05:
            v = (towards[0] - M[0], towards[1] - M[1])
    else:
        v = (towards[0] - M[0], towards[1] - M[1])
    D = n1 if v[0] * n1[0] + v[1] * n1[1] >= 0 else (-n1[0], -n1[1])
    if _dir_index(D) is None:
        return None                                   # pads at an odd angle: leave to the autorouter
    far = max((q.pos[0] - M[0]) * D[0] + (q.pos[1] - M[1]) * D[1] + abs(D[0]) * q.ext[0] + abs(D[1]) * q.ext[1]
              for q in (c.p, c.n))
    pitch = math.hypot(c.n.pos[0] - c.p.pos[0], c.n.pos[1] - c.p.pos[1])
    jog = abs(pitch - s) / 2
    e = far + jog + w / 2 + 0.15 + extra
    # snap the A* start onto the grid, then put E exactly behind it along D
    lx = round((M[0] + D[0] * (e + lead)) / GRID) * GRID
    ly = round((M[1] + D[1] * (e + lead)) / GRID) * GRID
    E = (lx - D[0] * lead, ly - D[1] * lead)
    return _End(c, D, (round(E[0], 4), round(E[1], 4)), (round(lx, 4), round(ly, 4)))


def _fanin(pad: _Pad, D: Pt, target: Pt) -> list[Pt]:
    """Pad centre -> straight out along D -> 45-degree jog -> ``target`` (a trunk end)."""
    along = (target[0] - pad.pos[0]) * D[0] + (target[1] - pad.pos[1]) * D[1]
    side = abs((target[0] - pad.pos[0]) * -D[1] + (target[1] - pad.pos[1]) * D[0])
    a = along - side
    if a <= 1e-6:
        return [pad.pos, target]
    knee = (pad.pos[0] + D[0] * a, pad.pos[1] + D[1] * a)
    return [pad.pos, (round(knee[0], 4), round(knee[1], 4)), target]


def _left_of(d: Pt, base: Pt, p: Pt) -> bool:
    # +y is down, so "left of the travel direction" is a negative cross product on screen axes
    return d[0] * (p[1] - base[1]) - d[1] * (p[0] - base[0]) < 0


def _trim_ends(poly: list[Pt], pads: tuple[_Pad, _Pad]) -> list[Pt]:
    """For clearance checks, start/end the polyline where it leaves its pads: track copper inside
    a (wider) pad of the same net adds nothing."""
    out = list(poly)
    for idx, nxt, pad in ((0, 1, pads[0]), (-1, -2, pads[1])):
        a, b = out[idx], out[nxt]
        if math.hypot(a[0] - pad.pos[0], a[1] - pad.pos[1]) > 1e-6:
            continue
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if L < 1e-9:
            continue
        d = ((b[0] - a[0]) / L, (b[1] - a[1]) / L)
        inside = min(abs(d[0]) * pad.ext[0] + abs(d[1]) * pad.ext[1], L) - 1e-3
        if inside > 0:
            out[idx] = (a[0] + d[0] * inside, a[1] + d[1] * inside)
    return out


def _check(polys: dict[str, list[Pt]], layer: str, w: float, gap: float, clearance: float,
           obstacles: list[_Obstacle], inner: tuple[float, float, float, float],
           ends: dict[str, tuple[_Pad, _Pad]] | None = None) -> bool:
    half = w / 2
    if ends:
        polys = {net: _trim_ends(poly, ends[net]) if net in ends else poly for net, poly in polys.items()}
    for net, poly in polys.items():
        for x, y in poly:
            if not (inner[0] + half <= x <= inner[2] - half and inner[1] + half <= y <= inner[3] - half):
                return False
        partner = next(n for n in polys if n != net)
        for o in obstacles:
            if layer not in o.layers or o.net == net:
                continue
            need = (gap if o.net == partner else clearance) + 0.002
            for a, b in zip(poly, poly[1:]):
                if o.distance(a, b) - half < need:
                    return False
    (na, pa), (nb, pb) = polys.items()
    for a, b in zip(pa, pa[1:]):
        for c, d in zip(pb, pb[1:]):
            if _seg_seg(a, b, c, d) - w < gap - 1e-6:
                return False
    return True


def _direct_joint(dp: DiffPair, ca: _Couple, cb: _Couple, A: _End, B: _End) -> dict[str, list[Pt]] | None:
    """Pin groups right in front of each other (an ESD chip next to its connector): join each pad
    to its partner pad with a short straight-out / across / straight-in path."""
    polys = {}
    for net, pa, pb in ((dp.p, ca.p, cb.p), (dp.n, ca.n, cb.n)):
        a = abs(A.D[0]) * pa.ext[0] + abs(A.D[1]) * pa.ext[1] + 0.05
        b = abs(B.D[0]) * pb.ext[0] + abs(B.D[1]) * pb.ext[1] + 0.05
        polys[net] = _clean([pa.pos, (pa.pos[0] + A.D[0] * a, pa.pos[1] + A.D[1] * a),
                             (pb.pos[0] + B.D[0] * b, pb.pos[1] + B.D[1] * b), pb.pos])
    (_, P), (_, N) = polys.items()
    if any(_seg_seg(a, b, c, d) < 1e-9 for a, b in zip(P, P[1:]) for c, d in zip(N, N[1:])):
        return None                                   # they would cross: wrong couple for this side
    return polys


def _route_joint(design: Design, dp: DiffPair, layer: str, ca: _Couple, cb: _Couple, grid: _Grid,
                 obstacles: list[_Obstacle]) -> list[Track] | str:
    w, gap = dp.width, dp.gap
    s = w + gap                                        # centre-to-centre spacing
    r = design.rules
    clearance = max(r.clearance, gap)
    inner = (r.edge_clearance, r.edge_clearance, design.board.width - r.edge_clearance,
             design.board.height - r.edge_clearance)
    min_run = max(3, int(math.ceil(s / GRID)) + 1)
    lead = min_run * GRID
    ends = {dp.p: (ca.p, cb.p), dp.n: (ca.n, cb.n)}
    reason = "no room for the coupled pair"
    via_room = r.via_diameter + 2 * r.clearance          # a via between the tracks, before they meet
    room_a = via_room if _pin_between(design, ca) else 0.0
    room_b = via_room if _pin_between(design, cb) else 0.0
    for extra in (0.0, 0.3, 0.7, 1.2):
        A = _end(ca, cb.mid, s, w, lead, extra + room_a)
        B = _end(cb, ca.mid, s, w, lead, extra + room_b)
        if A is None or B is None:
            return "pads at an angle"
        dA, dB = A.D, (-B.D[0], -B.D[1])
        facing = (B.E[0] - A.E[0]) * dA[0] + (B.E[1] - A.E[1]) * dA[1]
        if facing < 2 * lead and dA[0] * dB[0] + dA[1] * dB[1] > 0.99:
            polys = _direct_joint(dp, ca, cb, A, B)
            if polys and _check(polys, layer, w, gap, clearance, obstacles, inner, ends):
                return [Track(net, layer, w, poly) for net, poly in polys.items()]
            return "pin groups too close for a coupled run"
        # polarity: P must be on the same side of the pair at both ends
        if _left_of(dA, A.E, ca.p.pos) != _left_of(dB, B.E, cb.p.pos):
            return "P/N swap sides between the ends (needs a crossover)"
        i0, i1 = _dir_index(A.D), _dir_index(dB)
        start = (int(round(A.lead[0] / GRID)), int(round(A.lead[1] / GRID)))
        goal = (int(round(B.lead[0] / GRID)), int(round(B.lead[1] / GRID)))
        cells = grid.astar(start, i0, goal, i1, min_run, run0=min_run)  # type: ignore[arg-type]
        if cells is None or len(cells) < 2:
            continue
        centre = _clean([A.E] + _polyline(cells) + [B.E])
        if len(centre) < 2:
            continue
        left, right = _offset(centre, s / 2), _offset(centre, -s / 2)
        p_left = _left_of(dA, A.E, ca.p.pos)
        tp, tn = (left, right) if p_left else (right, left)
        P = _clean(_fanin(ca.p, A.D, tp[0])[:-1] + tp + _fanin(cb.p, B.D, tp[-1])[::-1][1:])
        N = _clean(_fanin(ca.n, A.D, tn[0])[:-1] + tn + _fanin(cb.n, B.D, tn[-1])[::-1][1:])
        if _check({dp.p: P, dp.n: N}, layer, w, gap, clearance, obstacles, inner, ends):
            return [Track(dp.p, layer, w, P), Track(dp.n, layer, w, N)]
        reason = "no room next to the pads"
    return reason


# ---------------------------------------------------------------------- entry point

def route_pairs(design: Design) -> list[PairRoute]:
    """Route every coupled-enabled differential pair; returns protected tracks per pair."""
    pairs = [dp for dp in design.diff_pairs if getattr(dp, "coupled", True)]
    if not pairs:
        return []
    obstacles = _obstacles(design, [], [])
    results = []
    grids: dict[tuple[str, float], _Grid] = {}
    for dp in pairs:
        res = PairRoute(dp.name)
        pads = _pads(design, {dp.p, dp.n})
        layer = next((lay for lay in ("F.Cu", "B.Cu") if len(_sites(pads, dp, lay)) >= 2), None)
        if layer is None:
            res.skipped.append("fewer than two places where the pair's pads sit side by side")
            results.append(res)
            continue
        sites = _sites(pads, dp, layer)
        inflate = dp.width + dp.gap / 2 + max(design.rules.clearance, dp.gap) + 0.03
        key = (layer, round(inflate, 3))
        if key not in grids:
            grids[key] = _Grid(design, layer, obstacles, inflate,
                               dp.width + dp.gap / 2 + design.rules.edge_clearance + 0.05)
        grid = grids[key]
        cents = [_centroid(s) for s in sites]
        used: dict[int, list[_Couple]] = {}           # site -> couples the joints landed on
        for i, j in _mst(cents):
            # try the couples facing each other first; a USB-C receptacle offers both polarities
            cas = sorted(sites[i], key=lambda c: math.hypot(c.mid[0] - cents[j][0], c.mid[1] - cents[j][1]))[:3]
            cbs = sorted(sites[j], key=lambda c: math.hypot(c.mid[0] - cents[i][0], c.mid[1] - cents[i][1]))[:3]
            out: list[Track] | str = "no couples"
            reasons: list[str] = []
            # Try both USB-C polarities on the near face of a flow-through
            # array before taking a long detour to its opposite face.
            candidates = [(a, b) for a in cas for b in cbs]
            for ca, cb in sorted(candidates, key=lambda ab: math.dist(ab[0].mid, ab[1].mid)):
                out = _route_joint(design, dp, layer, ca, cb, grid, obstacles)
                if not isinstance(out, str):
                    break
                reasons.append(out)
            if isinstance(out, str):
                why = "no room for the coupled pair" if "no room for the coupled pair" in reasons else reasons[0]
                res.skipped.append(f"{cas[0].p.ref} -> {cbs[0].p.ref}: {why}")
                continue
            res.tracks += out
            res.joints += 1
            used.setdefault(i, []).append(ca)
            used.setdefault(j, []).append(cb)
            _keep_clear(out, layer, obstacles, grids, inflate)
        # flow-through parts (USB ESD arrays): the pair enters on one side and leaves on the other;
        # join the two pin pairs straight across, both nets the same length
        for couples in used.values():
            if len(couples) < 2:
                continue
            a, b = couples[0], couples[1]
            if a.p is b.p or a.n is b.n:
                continue
            polys = {dp.p: [a.p.pos, b.p.pos], dp.n: [a.n.pos, b.n.pos]}
            ends = {dp.p: (a.p, b.p), dp.n: (a.n, b.n)}
            r = design.rules
            inner = (r.edge_clearance, r.edge_clearance, design.board.width - r.edge_clearance,
                     design.board.height - r.edge_clearance)
            if _check(polys, layer, dp.width, dp.gap, max(r.clearance, dp.gap), obstacles, inner, ends):
                straight = [Track(net, layer, dp.width, poly) for net, poly in polys.items()]
                res.tracks += straight
                _keep_clear(straight, layer, obstacles, grids, inflate)
        results.append(res)
    return results


def _keep_clear(tracks: list[Track], layer: str, obstacles: list[_Obstacle], grids: dict, inflate: float) -> None:
    """Later joints and pairs must keep clear of tracks already placed."""
    for t in tracks:
        for a, b in zip(t.points, t.points[1:]):
            ob = _Obstacle({layer}, t.net, "seg", a, b, t.width / 2,
                           bbox=(min(a[0], b[0]) - t.width / 2, min(a[1], b[1]) - t.width / 2,
                                 max(a[0], b[0]) + t.width / 2, max(a[1], b[1]) + t.width / 2))
            obstacles.append(ob)
            for g in grids.values():
                g._paint(ob, inflate)
