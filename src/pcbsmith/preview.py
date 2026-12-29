"""Placement preview as SVG -- no KiCad needed (used by ``pcbsmith check --svg`` and the web
playground): board outline, courtyards, pads (top and back side), antenna keep-outs, reference
designators and the ratsnest (shortest connections still to route, per net)."""

from __future__ import annotations

import math
from html import escape

from .geometry import local_box, to_board, translate_box
from .spec import Design

__all__ = ["board_svg"]

COPPER_TOP = "#d9a441"
COPPER_BACK = "#5b9bd5"
BOARD = "#14402f"
EDGE = "#e8d38a"
RAT = "#ffffff"


def _mst(points: list[tuple[float, float]]) -> list[tuple[int, int]]:
    if len(points) < 2:
        return []
    n = len(points)
    inside = [False] * n
    dist = [math.inf] * n
    link = [-1] * n
    dist[0] = 0.0
    edges = []
    for _ in range(n):
        i = min((k for k in range(n) if not inside[k]), key=lambda k: dist[k])
        inside[i] = True
        if link[i] >= 0:
            edges.append((link[i], i))
        for j in range(n):
            if not inside[j]:
                d = math.hypot(points[i][0] - points[j][0], points[i][1] - points[j][1])
                if d < dist[j]:
                    dist[j], link[j] = d, i
    return edges


def _f(v: float) -> str:
    return f"{v:.3f}".rstrip("0").rstrip(".")


def board_svg(design: Design, px_per_mm: float = 12.0, tracks: list | None = None, vias: list | None = None,
              rats: set[str] | None = None) -> str:
    """SVG of the placed design (components must have positions), with ``tracks`` and ``vias`` when
    given; ``rats``: the nets to draw air wires for (default: all)."""
    W, H = design.board.width or 0.0, design.board.height or 0.0
    pad = 2.0
    r = min(design.board.corner_radius, W / 2, H / 2)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{_f(-pad)} {_f(-pad)} {_f(W + 2 * pad)} '
           f'{_f(H + 2 * pad)}" width="{_f((W + 2 * pad) * px_per_mm)}" height="{_f((H + 2 * pad) * px_per_mm)}" '
           f'font-family="ui-monospace,Menlo,Consolas,monospace">',
           '<defs><pattern id="ko" width="0.8" height="0.8" patternUnits="userSpaceOnUse" '
           'patternTransform="rotate(45)"><line x1="0" y1="0" x2="0" y2="0.8" stroke="#ff6b6b" '
           'stroke-width="0.25" stroke-opacity="0.55"/></pattern></defs>',
           (f'<polygon points="{" ".join(f"{_f(x)},{_f(y)}" for x, y in design.board.outline)}" '
            f'fill="{BOARD}" stroke="{EDGE}" stroke-width="0.15"/>') if design.board.shape == "polygon" else
           (f'<circle cx="{_f(W / 2)}" cy="{_f(H / 2)}" r="{_f(W / 2)}" fill="{BOARD}" '
            f'stroke="{EDGE}" stroke-width="0.15"/>') if design.board.shape == "round" else
           (f'<rect x="0" y="0" width="{_f(W)}" height="{_f(H)}" rx="{_f(r)}" fill="{BOARD}" '
            f'stroke="{EDGE}" stroke-width="0.15"/>')]
    for kind, g in design.board.cutouts:      # holes in the board
        if kind == "circle":
            out.append(f'<circle cx="{_f(g[0])}" cy="{_f(g[1])}" r="{_f(g[2])}" fill="#0b0f0d" stroke="{EDGE}" '
                       f'stroke-width="0.15"/>')
        else:
            out.append(f'<polygon points="{" ".join(f"{_f(x)},{_f(y)}" for x, y in g)}" fill="#0b0f0d" '
                       f'stroke="{EDGE}" stroke-width="0.15"/>')
    comps = [c for c in design.components.values() if c.placed]

    # antenna / footprint keep-outs
    for c in comps:
        for _layers, poly in c.footprint.keepouts:
            pts = " ".join(f"{_f(x)},{_f(y)}" for x, y in (to_board(px, py, c.x, c.y, c.rot, c.bottom) for px, py in poly))
            out.append(f'<polygon points="{pts}" fill="url(#ko)" stroke="#ff6b6b" stroke-opacity="0.5" '
                       f'stroke-width="0.08"/>')
    # courtyards: back-side parts dashed
    for c in comps:
        for b in c.footprint.rects:
            x0, y0, x1, y1 = translate_box(local_box(b, c.rot, c.bottom), c.x, c.y)
            dash = ' stroke-dasharray="0.4 0.3"' if c.bottom else ""
            out.append(f'<rect x="{_f(x0)}" y="{_f(y0)}" width="{_f(x1 - x0)}" height="{_f(y1 - y0)}" fill="none" '
                       f'stroke="#b8e0cf" stroke-opacity="0.45" stroke-width="0.08"{dash}/>')
    # tracks (when given)
    for t in tracks or []:
        col = COPPER_TOP if t.layer == "F.Cu" else (COPPER_BACK if t.layer == "B.Cu" else "#8fd19e")
        pts = " ".join(f"{_f(x)},{_f(y)}" for x, y in t.points)
        out.append(f'<polyline points="{pts}" fill="none" stroke="{col}" stroke-opacity="0.85" '
                   f'stroke-width="{_f(t.width)}" stroke-linecap="round" stroke-linejoin="round"/>')
    # pads
    pad_pos: dict[str, list[tuple[float, float]]] = {}
    for c in comps:
        for p in c.footprint.pads:
            if not (p.is_copper or p.kind == "np_thru_hole"):
                continue
            x, y = to_board(p.x, p.y, c.x, c.y, c.rot, c.bottom)
            net = design.net_of(c.ref, p.number) if p.number else None
            if net:
                pad_pos.setdefault(net, []).append((x, y))
            ang = (c.rot - p.angle) if c.bottom else (c.rot + p.angle)
            tht = p.kind in ("thru_hole", "np_thru_hole")
            col = COPPER_TOP if (tht or not c.bottom) else COPPER_BACK
            opacity = "0.95" if (tht or not c.bottom) else "0.7"
            if p.kind == "np_thru_hole":
                d = max(p.drill[0] if p.drill else 0.0, p.w, p.h)
                out.append(f'<circle cx="{_f(x)}" cy="{_f(y)}" r="{_f(d / 2)}" fill="#0b0f0d" stroke="#5c6b63" '
                           f'stroke-width="0.06"/>')
                continue
            title = f"<title>{escape(c.ref)}.{escape(p.number or '')}{' — ' + escape(net) if net else ''}</title>"
            if p.shape == "circle":
                out.append(f'<circle cx="{_f(x)}" cy="{_f(y)}" r="{_f(p.w / 2)}" fill="{col}" fill-opacity="{opacity}">'
                           f'{title}</circle>')
            else:
                rx = min(p.w, p.h) / 2 if p.shape in ("oval", "roundrect") else 0.0
                if p.shape == "roundrect":
                    rx *= 0.5
                out.append(f'<rect x="{_f(-p.w / 2)}" y="{_f(-p.h / 2)}" width="{_f(p.w)}" height="{_f(p.h)}" '
                           f'rx="{_f(rx)}" fill="{col}" fill-opacity="{opacity}" '
                           f'transform="translate({_f(x)} {_f(y)}) rotate({_f(-ang)})">{title}</rect>')
            if tht and p.drill:
                out.append(f'<circle cx="{_f(x)}" cy="{_f(y)}" r="{_f(min(p.drill) / 2)}" fill="#0b0f0d"/>')
    # vias
    for v in vias or []:
        out.append(f'<circle cx="{_f(v.x)}" cy="{_f(v.y)}" r="{_f(v.diameter / 2)}" fill="#d8b46a" fill-opacity="0.9"/>'
                   f'<circle cx="{_f(v.x)}" cy="{_f(v.y)}" r="{_f(v.drill / 2)}" fill="#0b0f0d"/>')
    # ratsnest
    pair_nets = {n for dp in design.diff_pairs for n in (dp.p, dp.n)}
    for net_name, pts in pad_pos.items():
        net = design.nets.get(net_name)
        if net is None or len(pts) < 2 or (rats is not None and net_name not in rats):
            continue
        col = "#ff9ff3" if net_name in pair_nets else RAT
        op = "0.18" if net.is_ground else ("0.75" if net_name in pair_nets else "0.45")
        for i, j in _mst(pts):
            (ax, ay), (bx, by) = pts[i], pts[j]
            out.append(f'<line x1="{_f(ax)}" y1="{_f(ay)}" x2="{_f(bx)}" y2="{_f(by)}" stroke="{col}" '
                       f'stroke-opacity="{op}" stroke-width="0.06"/>')
    # reference designators
    for c in comps:
        if c.part.kind == "mechanical":
            continue
        b = c.footprint.courtyard
        size = max(0.55, min(1.6, 0.35 * min(b[2] - b[0], b[3] - b[1])))
        fill = "#ffffff" if not c.bottom else "#a9cbe8"
        out.append(f'<text x="{_f(c.x)}" y="{_f(c.y)}" font-size="{_f(size)}" fill="{fill}" fill-opacity="0.9" '
                   f'text-anchor="middle" dominant-baseline="central" paint-order="stroke" stroke="#0b2a1f" '
                   f'stroke-width="{_f(size * 0.18)}">{escape(c.ref)}</text>')
    # connector pin labels, as they will be printed on the silkscreen
    if all(c.placed for c in design.components.values()):
        from .silk import layout_pin_labels
        for lab in layout_pin_labels(design):
            rot = f' transform="rotate({_f(-lab.angle)} {_f(lab.x)} {_f(lab.y)})"' if lab.angle else ""
            out.append(f'<text x="{_f(lab.x)}" y="{_f(lab.y)}" font-size="{_f(lab.size)}" fill="#f4f1e8" '
                       f'fill-opacity="0.85" text-anchor="middle" dominant-baseline="central"{rot}>'
                       f'{escape(lab.text)}</text>')
    out.append("</svg>")
    return "\n".join(out)
