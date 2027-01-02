"""Place reference designators so they do not sit on pads or on each other.

For every part we try just above, below, right and left of its courtyard (text always
horizontal, so the board reads one way), keep the first spot that is clear of all pads,
already placed labels and the board edge, and hide the label when nothing fits --
assembly uses the CPL file, not the silkscreen.
"""

from __future__ import annotations

from dataclasses import dataclass

from .geometry import Box, convex_overlap, in_circle, inflate, local_box, overlaps, rotate, to_board, translate_box
from .spec import Component, Design

__all__ = ["PinLabel", "SilkLabel", "layout_board_text", "layout_pin_labels", "layout_references", "text_size",
           "text_width"]


@dataclass
class SilkLabel:
    local_x: float       # footprint-local (unrotated) position, as stored in the board file
    local_y: float
    angle: float         # absolute text angle
    size: float
    hidden: bool = False


def label_text(c) -> str:
    """What a part's silkscreen label says: its reference -- a test pad says which net it probes."""
    return c.part.value if c.part.kind == "testpoint" and c.part.value else c.ref


def text_size(c: Component) -> float:
    b = c.footprint.courtyard
    return 0.8 if min(b[2] - b[0], b[3] - b[1]) < 3.2 else 1.0


def text_width(text: str, size: float) -> float:
    """Width of ``text`` in KiCad's stroke font at ``size`` mm, with the stroke and a small margin
    (measured from kicad-cli SVG exports: capitals and digits advance about 0.95 x size)."""
    return size * (0.95 * len(text) - 0.25) + 0.2


def _text_box(cx: float, cy: float, text: str, size: float) -> Box:
    w = text_width(text, size)
    h = size + 0.2
    return (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)


def _sides(c: Component) -> tuple[str, ...]:
    return ("top", "bottom") if c.both_sides else (("bottom",) if c.bottom else ("top",))


def pin_label_box(lab: PinLabel) -> Box:
    tl = text_width(lab.text, lab.size)
    w, h = (tl, lab.size + 0.2) if lab.angle == 0.0 else (lab.size + 0.2, tl)
    return (lab.x - w / 2, lab.y - h / 2, lab.x + w / 2, lab.y + h / 2)


def layout_references(design: Design, avoid: list[PinLabel] | tuple = ()) -> dict[str, SilkLabel]:
    """Labels go on the silkscreen of the part's own side; only pads and parts on that side
    (through-hole ones count for both) are obstacles -- and the connector pin labels in ``avoid``."""
    comps = [c for c in design.components.values() if c.placed]
    pad_boxes: dict[str, list[Box]] = {"top": [], "bottom": []}
    for c in comps:
        for p in c.footprint.pads:
            if not p.is_copper:
                continue
            px, py = to_board(p.x, p.y, c.x, c.y, c.rot, c.bottom)
            ang = (c.rot - p.angle) if c.bottom else (c.rot + p.angle)
            pw, ph = (p.h, p.w) if int(round(ang)) % 180 == 90 else (p.w, p.h)
            box = inflate((px - pw / 2, py - ph / 2, px + pw / 2, py + ph / 2), 0.15)
            for side in (("top", "bottom") if p.kind in ("thru_hole", "np_thru_hole") else _sides(c)):
                pad_boxes[side].append(box)
    courts: dict[str, list[Box]] = {c.ref: [inflate(b, -0.1) for b in _courts(c)] for c in comps}
    board: Box = (0.3, 0.3, design.board.width - 0.3, design.board.height - 0.3)
    rnd = _round(design, 0.3)
    placed: dict[str, list[Box]] = {"top": [], "bottom": []}
    for lab in avoid:
        placed["bottom" if lab.bottom else "top"].append(pin_label_box(lab))
    out: dict[str, SilkLabel] = {}
    # big parts first: they have the most room and the most visible labels
    order = sorted(comps, key=lambda c: -((c.footprint.courtyard[2] - c.footprint.courtyard[0]) *
                                          (c.footprint.courtyard[3] - c.footprint.courtyard[1])))
    by_ref = {c.ref: c for c in comps}
    for c in order:
        if c.part.kind == "mechanical":
            continue
        side = "bottom" if c.bottom else "top"
        size = text_size(c)
        court = _court(c)
        cx, cy = (court[0] + court[2]) / 2, (court[1] + court[3]) / 2
        txt = label_text(c)
        tw = text_width(txt, size)
        th = size + 0.2
        candidates = [
            (cx, court[1] - th / 2 - 0.2),                 # above
            (cx, court[3] + th / 2 + 0.2),                 # below
            (court[2] + tw / 2 + 0.2, cy),                 # right
            (court[0] - tw / 2 - 0.2, cy),                 # left
            (cx, cy),                                      # centre (fine on big bodies without pads there)
        ]
        choice = None
        for (tx, ty) in candidates:
            box = _text_box(tx, ty, txt, size)
            if not (box[0] >= board[0] and box[1] >= board[1] and box[2] <= board[2] and box[3] <= board[3]):
                continue
            if not _on_board(design, box, rnd, 0.3):
                continue
            if any(overlaps(box, pb) for pb in pad_boxes[side]) or \
                    any(overlaps(inflate(box, 0.25), q) for q in placed[side]):   # a gap between labels
                continue
            if (tx, ty) != (cx, cy) and any(overlaps(box, cb) for ref, cbs in courts.items()
                                            if ref != c.ref and side in _sides(by_ref[ref]) for cb in cbs):
                continue   # don't write on top of another part
            choice = (tx, ty, box)
            break
        if choice is None:
            out[c.ref] = SilkLabel(0.0, 0.0, 0.0, size, hidden=True)
            continue
        tx, ty, box = choice
        placed[side].append(box)
        # stored footprint-local: KiCad draws it at footprint position + rotate(local, orientation) on
        # either side (the back-side mirroring is already part of the stored coordinates)
        lx, ly = rotate(tx - c.x, ty - c.y, -c.rot)
        out[c.ref] = SilkLabel(round(lx, 4), round(ly, 4), 0.0, size)
    return out


@dataclass
class PinLabel:
    text: str
    x: float             # board position of the text centre
    y: float
    angle: float         # 0 = horizontal, 90 = reading bottom to top
    size: float
    bottom: bool = False


PIN_LABEL_SIZE = 0.8


def _pitch_ok(c: Component) -> bool:
    """Through-hole connectors with room between pins (headers, JST, terminal blocks) -- not USB-C."""
    tht = [p for p in c.footprint.pads if p.kind == "thru_hole" and p.number]
    if len(tht) < 2 or len(tht) != len([p for p in c.footprint.pads if p.is_copper and p.number]):
        return False
    pitch = min(((a.x - b.x) ** 2 + (a.y - b.y) ** 2) ** 0.5 for i, a in enumerate(tht) for b in tht[i + 1:])
    return pitch >= 1.9


def layout_pin_labels(design: Design, refs: dict[str, SilkLabel] | None = None) -> list[PinLabel]:
    """Net names next to the pins of through-hole connectors (headers, JST, screw terminals), the
    way breakout boards are labelled: beside each pin, away from the row, skipped where they would
    hit a pad, another part, a reference or the board edge."""
    if not design.board.pin_labels:
        return []
    comps = [c for c in design.components.values() if c.placed]
    pad_boxes: list[Box] = []
    for c in comps:
        for p in c.footprint.pads:
            if p.is_copper:
                px, py = to_board(p.x, p.y, c.x, c.y, c.rot, c.bottom)
                ang = (c.rot - p.angle) if c.bottom else (c.rot + p.angle)
                pw, ph = (p.h, p.w) if int(round(ang)) % 180 == 90 else (p.w, p.h)
                pad_boxes.append(inflate((px - pw / 2, py - ph / 2, px + pw / 2, py + ph / 2), 0.2))
    taken: list[Box] = []
    for c in comps:                                  # reference labels already placed, if any
        lab = (refs or {}).get(c.ref)
        if lab is not None and not lab.hidden:
            dx, dy = rotate(lab.local_x, lab.local_y, c.rot)
            taken.append(_text_box(c.x + dx, c.y + dy, c.ref, lab.size))
    board: Box = (0.4, 0.4, design.board.width - 0.4, design.board.height - 0.4)
    rnd = _round(design, 0.4)
    out: list[PinLabel] = []
    size = PIN_LABEL_SIZE
    for c in sorted(comps, key=lambda c: c.ref):
        if c.part.kind != "connector" or not _pitch_ok(c):
            continue
        others = [cb for o in comps if o.ref != c.ref and (o.both_sides or o.bottom == c.bottom or c.both_sides)
                  for cb in (inflate(b, -0.1) for b in _courts(o))]
        pads = [(p, to_board(p.x, p.y, c.x, c.y, c.rot, c.bottom)) for p in c.footprint.pads
                if p.is_copper and p.number]
        xs, ys = [q[1][0] for q in pads], [q[1][1] for q in pads]
        horizontal = (max(xs) - min(xs)) >= (max(ys) - min(ys))      # the pin row runs along x
        mid = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
        court = _court(c)                    # labels start just outside the body (header plastic, ...)
        mine: list[PinLabel] = []
        boxes: list[Box] = []
        complete = True
        for p, (px, py) in pads:
            net = design.net_of(c.ref, p.number)
            if not net:
                continue
            text = net if len(net) <= 8 else net[:7] + "~"
            tl = text_width(text, size)
            # outward from the row (2-row headers: each row on its own side), then the other side
            if horizontal:
                first = -1 if py <= mid[1] + 1e-6 else 1
                spots = [(px, (court[1] - 0.15 - tl / 2) if s < 0 else (court[3] + 0.15 + tl / 2), 90.0)
                         for s in (first, -first)]
            else:
                first = -1 if px <= mid[0] + 1e-6 else 1
                spots = [((court[0] - 0.15 - tl / 2) if s < 0 else (court[2] + 0.15 + tl / 2), py, 0.0)
                         for s in (first, -first)]
            for tx, ty, ang in spots:
                w, h = (tl, size + 0.2) if ang == 0.0 else (size + 0.2, tl)
                box = (tx - w / 2, ty - h / 2, tx + w / 2, ty + h / 2)
                if not (box[0] >= board[0] and box[1] >= board[1] and box[2] <= board[2] and box[3] <= board[3]):
                    continue
                if not _on_board(design, box, rnd, 0.4):
                    continue
                if any(overlaps(box, b) for b in pad_boxes) or any(overlaps(box, b) for b in taken + boxes):
                    continue
                if any(overlaps(box, b) for b in others):
                    continue
                boxes.append(box)
                mine.append(PinLabel(text, round(tx, 4), round(ty, 4), ang, size, c.bottom and not c.both_sides))
                break
            else:
                complete = False
        if complete:                     # a connector is labelled completely or not at all
            taken += boxes
            out += mine
    return out


def layout_board_text(design: Design, refs: dict[str, SilkLabel], pins: list[PinLabel], text: str | None = None,
                      bottom: bool = False, avoid: tuple = ()) -> PinLabel | None:
    """Room for `board.text` (or ``text``) on the top (or ``bottom``) silkscreen: along the bottom or top
    edge, then the sides and corners -- the first spot clear of pads, parts and the labels already placed."""
    text = design.board.text if text is None else text
    if not text or not all(c.placed for c in design.components.values()):
        return None
    W, H = design.board.width, design.board.height
    comps = [c for c in design.components.values() if c.placed]
    blocked: list[Box] = []
    tilted: list[list[tuple[float, float]]] = []     # courtyards of parts turned off the 90-degree grid
    for c in comps:
        here = c.bottom == bottom                         # a part on the side the text goes on
        if here or c.both_sides:
            if abs(c.rot % 90) > 1e-6:                   # LED rings: their bounding boxes would block too much
                tilted += _court_quads(c, 0.2)
            else:
                blocked += [inflate(b, 0.2) for b in _courts(c)]
        for p in c.footprint.pads:
            if p.is_copper and (p.kind == "thru_hole" or here):
                px, py = to_board(p.x, p.y, c.x, c.y, c.rot, c.bottom)
                blocked.append((px - p.w / 2 - 0.3, py - p.h / 2 - 0.3, px + p.w / 2 + 0.3, py + p.h / 2 + 0.3))
        lab = refs.get(c.ref)
        if lab is not None and not lab.hidden and here:
            dx, dy = rotate(lab.local_x, lab.local_y, c.rot)
            blocked.append(inflate(_text_box(c.x + dx, c.y + dy, label_text(c), lab.size), 0.3))
    blocked += [pin_label_box(lab) for lab in pins if lab.bottom == bottom]
    blocked += [pin_label_box(lab) for lab in avoid if lab is not None and lab.bottom == bottom]
    rnd = _round(design, 1.0)
    for size in (1.5, 1.2, 1.0):
        tl = text_width(text, size)
        h = size + 0.2
        m = 1.2 + h / 2
        spots = [(W / 2, H - m), (W / 2, m), (W / 2, H / 2),
                 (1.2 + tl / 2, H - m), (W - 1.2 - tl / 2, H - m), (1.2 + tl / 2, m), (W - 1.2 - tl / 2, m)]
        if design.board.shape == "round":           # round: the middle, then outwards
            n = int((H / 2 - m) / 0.5)
            spots = [(W / 2, H / 2 + sgn * 0.5 * i) for i in range(n + 1) for sgn in (1, -1)]
        elif design.board.shape != "rect":          # polygon: the middle, then up from the bottom
            n = int((H - 2 * m) / 0.5)
            cx, cy = _centroid(design.board.outline)
            spots = [(cx, cy + d) for d in (0.0, 1.0, -1.0, 2.0, -2.0)]
            spots += [(W / 2 + dx, H - m - 0.5 * i) for i in range(n + 1) for dx in (0.0, -W / 6, W / 6)]
        for x, y in spots:
            box = (x - tl / 2, y - h / 2, x + tl / 2, y + h / 2)
            if box[0] < 1.0 or box[1] < 1.0 or box[2] > W - 1.0 or box[3] > H - 1.0:
                continue
            if not _on_board(design, box, rnd, 1.0):
                continue
            if any(overlaps(box, b) for b in blocked):
                continue
            quad = [(box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3])]
            if any(convex_overlap(quad, q) for q in tilted):
                continue
            return PinLabel(text, round(x, 4), round(y, 4), 0.0, size, bottom=bottom)
    return None


def _centroid(poly: list[tuple[float, float]]) -> tuple[float, float]:
    """Area centroid of a polygon."""
    a = cx = cy = 0.0
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        k = x1 * y2 - x2 * y1
        a += k
        cx += (x1 + x2) * k
        cy += (y1 + y2) * k
    if abs(a) < 1e-9:
        return sum(x for x, _ in poly) / len(poly), sum(y for _, y in poly) / len(poly)
    return cx / (3 * a), cy / (3 * a)


def _on_board(design: Design, box: Box, rnd, inset: float) -> bool:
    """Inside a round board's circle / a polygon board's outline (rectangular boards: always), and
    clear of the board's cut-outs."""
    if rnd is not None and not in_circle(box, *rnd):
        return False
    if design.board.cutouts:
        from .geometry import box_hits_cutout
        if any(box_hits_cutout(box, cut, inset) for cut in design.board.cutouts):
            return False
    if design.board.shape == "polygon":
        from .geometry import box_in_polygon
        return box_in_polygon(box, design.board.outline, inset)
    return True


def _round(design: Design, inset: float):
    """(cx, cy, r) of a round board shrunk by ``inset``, else None."""
    if design.board.shape != "round":
        return None
    w = design.board.width
    return (w / 2, design.board.height / 2, w / 2 - inset)


def _courts(c: Component) -> list[Box]:
    from .placement import occupancy_local
    return [translate_box(local_box(b, c.rot, c.bottom), c.x, c.y) for b in occupancy_local(c)]


def _court_quads(c: Component, grow: float = 0.0) -> list[list[tuple[float, float]]]:
    """The courtyard rectangles as (possibly rotated) quadrilaterals on the board."""
    from .placement import occupancy_local
    out = []
    for b in occupancy_local(c):
        x0, y0, x1, y1 = b[0] - grow, b[1] - grow, b[2] + grow, b[3] + grow
        out.append([to_board(x, y, c.x, c.y, c.rot, c.bottom) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))])
    return out


def _court(c: Component) -> Box:
    bs = _courts(c)
    return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))
