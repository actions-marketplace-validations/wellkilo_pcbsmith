"""Read a KiCad board file back: footprints (position, side, value, LCSC number, attributes, pad nets),
tracks, vias, the outline and the drill/place origin -- what ``pcbsmith fab`` needs to make the fab
files and the review from a board someone edited in KiCad, without placing or routing it again.

Coordinates are converted to pcbsmith's board frame (``kicad_to_board``: the generated board's top-left
corner at 0, 0, y down). KiCad 9 (numbered nets) and KiCad 10 (named nets) boards are both read.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .board import Track, Via, kicad_to_board
from .sexpr import QStr, find, find_all, parse

__all__ = ["BoardPart", "BoardFile", "read_board"]


@dataclass
class BoardPart:
    ref: str
    value: str
    lib_id: str
    x: float
    y: float
    rot: float
    bottom: bool
    lcsc: str = ""
    dnp: bool = False
    exclude_bom: bool = False
    exclude_pos: bool = False
    through_hole: bool = False
    pads: dict[str, str] = field(default_factory=dict)     # pad number -> net name

    @property
    def footprint_name(self) -> str:
        return self.lib_id.split(":", 1)[-1]


@dataclass
class BoardFile:
    path: Path
    parts: dict[str, BoardPart]
    tracks: list[Track]
    vias: list[Via]
    outline: tuple[float, float, float, float] | None      # bounding box of Edge.Cuts, board frame
    aux_origin: tuple[float, float] | None                  # drill/place origin, board frame
    copper_layers: list[str]

    @property
    def width(self) -> float:
        return (self.outline[2] - self.outline[0]) if self.outline else 0.0

    @property
    def height(self) -> float:
        return (self.outline[3] - self.outline[1]) if self.outline else 0.0

    def track_length(self) -> float:
        import math
        return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for t in self.tracks for a, b in zip(t.points, t.points[1:]))


def _num(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _net(node: list, table: dict[int, str]) -> str:
    n = find(node, "net")
    if n is None or len(n) < 2:
        return ""
    if len(n) >= 3:                                  # KiCad 9: (net 3 "GND")
        return str(n[2])
    v = n[1]
    if isinstance(v, QStr):                          # KiCad 10: (net "GND")
        return str(v)
    s = str(v)
    try:
        return table.get(int(float(s)), s)           # KiCad 9 tracks: (net 3)
    except ValueError:
        return s


def _xy(node: list, key: str) -> tuple[float, float] | None:
    e = find(node, key)
    if e is None or len(e) < 3:
        return None
    return _num(e[1]), _num(e[2])


def read_board(path: str | Path) -> BoardFile:
    path = Path(path)
    root = parse(path.read_text(encoding="utf-8"))
    table: dict[int, str] = {}
    for n in find_all(root, "net"):                  # KiCad 9's net table at the top level
        if len(n) >= 3:
            try:
                table[int(n[1])] = str(n[2])
            except (TypeError, ValueError):
                pass

    copper: list[str] = []
    layers = find(root, "layers")
    for e in (layers or [])[1:]:
        if isinstance(e, list) and len(e) >= 2 and str(e[1]).endswith(".Cu"):
            copper.append(str(e[1]))
    order = {"F.Cu": -1, "B.Cu": 999}
    copper.sort(key=lambda n: order.get(n, int("".join(ch for ch in n if ch.isdigit()) or 0)))

    parts: dict[str, BoardPart] = {}
    for fp in find_all(root, "footprint"):
        lib_id = str(fp[1]) if len(fp) > 1 else ""
        at = find(fp, "at") or ["at", 0, 0]
        x, y = kicad_to_board(_num(at[1]), _num(at[2]))
        rot = _num(at[3]) if len(at) > 3 else 0.0
        layer = find(fp, "layer")
        props = {str(p[1]): str(p[2]) for p in find_all(fp, "property") if len(p) >= 3}
        ref = props.get("Reference", "")
        if not ref:
            ft = next((t for t in find_all(fp, "fp_text") if len(t) >= 3 and str(t[1]) == "reference"), None)
            ref = str(ft[2]) if ft else ""
        if not ref:
            continue
        attr = find(fp, "attr") or []
        flags = {str(a) for a in attr[1:] if not isinstance(a, list)}
        dnp_node = find(fp, "dnp")
        pads = {}
        for pad in find_all(fp, "pad"):
            if len(pad) > 1 and str(pad[1]):
                net = _net(pad, table)
                if net and str(pad[1]) not in pads:
                    pads[str(pad[1])] = net
        parts[ref] = BoardPart(
            ref=ref, value=props.get("Value", ""), lib_id=lib_id, x=round(x, 4), y=round(y, 4), rot=rot % 360,
            bottom=bool(layer and str(layer[1]) == "B.Cu"), lcsc=props.get("LCSC", "").strip(),
            dnp="dnp" in flags or bool(dnp_node and len(dnp_node) > 1 and str(dnp_node[1]) in ("yes", "true")),
            exclude_bom="exclude_from_bom" in flags, exclude_pos="exclude_from_pos_files" in flags,
            through_hole="through_hole" in flags, pads=pads)

    tracks: list[Track] = []
    for seg in find_all(root, "segment"):
        a, b = _xy(seg, "start"), _xy(seg, "end")
        lay = find(seg, "layer")
        if a and b and lay:
            tracks.append(Track(_net(seg, table), str(lay[1]), _num((find(seg, "width") or [0, 0])[1]),
                                [kicad_to_board(*a), kicad_to_board(*b)]))
    for arc in find_all(root, "arc"):
        a, m, b = _xy(arc, "start"), _xy(arc, "mid"), _xy(arc, "end")
        lay = find(arc, "layer")
        if a and m and b and lay:
            tracks.append(Track(_net(arc, table), str(lay[1]), _num((find(arc, "width") or [0, 0])[1]),
                                [kicad_to_board(*a), kicad_to_board(*m), kicad_to_board(*b)]))
    vias: list[Via] = []
    for v in find_all(root, "via"):
        at = _xy(v, "at")
        if not at:
            continue
        lay = find(v, "layers")
        span = (str(lay[1]), str(lay[2])) if lay is not None and len(lay) >= 3 else ("F.Cu", "B.Cu")
        x, y = kicad_to_board(*at)
        vias.append(Via(_net(v, table), x, y, _num((find(v, "size") or [0, 0])[1]),
                        _num((find(v, "drill") or [0, 0])[1]), span))

    pts: list[tuple[float, float]] = []
    for kind in ("gr_line", "gr_rect", "gr_arc", "gr_poly", "gr_circle", "gr_curve"):
        for g in find_all(root, kind):
            lay = find(g, "layer")
            if lay is None or str(lay[1]) != "Edge.Cuts":
                continue
            if kind == "gr_circle":
                c, e = _xy(g, "center"), _xy(g, "end")
                if c and e:
                    r = ((e[0] - c[0]) ** 2 + (e[1] - c[1]) ** 2) ** 0.5
                    pts += [(c[0] - r, c[1] - r), (c[0] + r, c[1] + r)]
                continue
            for key in ("start", "end", "mid", "center"):
                p = _xy(g, key)
                if p:
                    pts.append(p)
            for xy in find_all(find(g, "pts") or [], "xy"):
                pts.append((_num(xy[1]), _num(xy[2])))
    outline = None
    if pts:
        (x0, y0), (x1, y1) = kicad_to_board(min(p[0] for p in pts), min(p[1] for p in pts)), \
            kicad_to_board(max(p[0] for p in pts), max(p[1] for p in pts))
        outline = (round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4))
    setup = find(root, "setup") or []
    aux = find(setup, "aux_axis_origin")
    aux_origin = kicad_to_board(_num(aux[1]), _num(aux[2])) if aux is not None and len(aux) >= 3 else None
    return BoardFile(path, parts, tracks, vias, outline, aux_origin, copper or ["F.Cu", "B.Cu"])
