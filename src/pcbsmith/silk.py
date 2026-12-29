"""Place reference designators so they do not sit on pads or on each other.

For every part we try just above, below, right and left of its courtyard (text always
horizontal, so the board reads one way), keep the first spot that is clear of all pads,
already placed labels and the board edge, and hide the label when nothing fits --
assembly uses the CPL file, not the silkscreen.
"""

from __future__ import annotations

from dataclasses import dataclass

from .geometry import Box, inflate, overlaps, rotate, rotate_box, translate_box
from .spec import Component, Design

__all__ = ["SilkLabel", "layout_references", "text_size"]


@dataclass
class SilkLabel:
    local_x: float       # footprint-local (unrotated) position, as stored in the board file
    local_y: float
    angle: float         # absolute text angle
    size: float
    hidden: bool = False


def text_size(c: Component) -> float:
    b = c.footprint.courtyard
    return 0.8 if min(b[2] - b[0], b[3] - b[1]) < 3.2 else 1.0


def _text_box(cx: float, cy: float, text: str, size: float) -> Box:
    w = len(text) * size * 0.72 + 0.2
    h = size + 0.2
    return (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)


def layout_references(design: Design) -> dict[str, SilkLabel]:
    comps = [c for c in design.components.values() if c.placed]
    pad_boxes: list[Box] = []
    for c in comps:
        for p in c.footprint.pads:
            if not p.is_copper:
                continue
            px, py = rotate(p.x, p.y, c.rot)
            pw, ph = (p.h, p.w) if int(round(p.angle + c.rot)) % 180 == 90 else (p.w, p.h)
            pad_boxes.append(inflate((c.x + px - pw / 2, c.y + py - ph / 2, c.x + px + pw / 2, c.y + py + ph / 2), 0.15))
    courts: dict[str, Box] = {c.ref: inflate(translate_box(rotate_box(c.footprint.courtyard, c.rot), c.x, c.y), -0.1)
                              for c in comps}
    board: Box = (0.3, 0.3, design.board.width - 0.3, design.board.height - 0.3)
    placed: list[Box] = []
    out: dict[str, SilkLabel] = {}
    # big parts first: they have the most room and the most visible labels
    order = sorted(comps, key=lambda c: -((c.footprint.courtyard[2] - c.footprint.courtyard[0]) *
                                          (c.footprint.courtyard[3] - c.footprint.courtyard[1])))
    for c in order:
        if c.part.kind == "mechanical":
            continue
        size = text_size(c)
        court = translate_box(rotate_box(c.footprint.courtyard, c.rot), c.x, c.y)
        cx, cy = (court[0] + court[2]) / 2, (court[1] + court[3]) / 2
        tw = len(c.ref) * size * 0.72 + 0.2
        th = size + 0.2
        candidates = [
            (cx, court[1] - th / 2 - 0.1),                 # above
            (cx, court[3] + th / 2 + 0.1),                 # below
            (court[2] + tw / 2 + 0.1, cy),                 # right
            (court[0] - tw / 2 - 0.1, cy),                 # left
            (cx, cy),                                      # centre (fine on big bodies without pads there)
        ]
        choice = None
        for (tx, ty) in candidates:
            box = _text_box(tx, ty, c.ref, size)
            if not (box[0] >= board[0] and box[1] >= board[1] and box[2] <= board[2] and box[3] <= board[3]):
                continue
            if any(overlaps(box, pb) for pb in pad_boxes) or any(overlaps(box, q) for q in placed):
                continue
            if (tx, ty) != (cx, cy) and any(overlaps(box, cb) for ref, cb in courts.items() if ref != c.ref):
                continue   # don't write on top of another part
            choice = (tx, ty, box)
            break
        if choice is None:
            out[c.ref] = SilkLabel(0.0, 0.0, 0.0, size, hidden=True)
            continue
        tx, ty, box = choice
        placed.append(box)
        lx, ly = rotate(tx - c.x, ty - c.y, -c.rot)
        out[c.ref] = SilkLabel(round(lx, 4), round(ly, 4), 0.0, size)
    return out
