"""``pcbsmith panel``: V-score and mouse-bite panelization of a built KiCad board.

Tiles any KiCad 9 or 10 ``.kicad_pcb`` into a ``rows x cols`` manufacturing panel:
- **V-score (`style="vcut"`, default)**: zero-gap array with one clean outer ``Edge.Cuts`` outline,
  full-length V-cut score lines on ``Eco1.User`` (exported into the Gerber zip), and optional
  top/bottom tooling rails (default 5 mm) carrying 4 x 2.0 mm NPTH tooling holes and 3 asymmetric
  SMT optical fiducials (1.0 mm copper / 2.0 mm mask opening).
- **Mouse-bites (`style="mousebites"`)**: routed gaps (default 2.0 mm) with breakaway tabs and
  0.5 mm NPTH perforations on 0.8 mm pitch so boards with non-rectangular edges or side overhang can
  still be panelized.

Every tile gets isolated net names (``T1_GND``, ``T2_GND``, ...) and unique references (``R1_1``,
``R1_2``, ...) so KiCad DRC passes with 0 errors and 0 unconnected items, and the panel's BOM and
CPL merge quantities and panel-origin coordinates automatically.
"""

from __future__ import annotations

import copy
import json
import math
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .board import ORIGIN, kicad_to_board
from .fab import write_board_bom, write_board_cpl, zip_dir
from .kicad import KiCadCli
from .kicadboard import read_board
from .refab import locate_board
from .sexpr import QStr, dumps, find, find_all, fmt_num, parse

__all__ = ["PanelOptions", "PanelReport", "panelize"]

_UUID_NS = uuid.UUID("7f3b98e1-2a0e-4d1c-9c42-2f0a8e19b3d4")


def _uid(key: str) -> str:
    return str(uuid.uuid5(_UUID_NS, key))


@dataclass
class PanelOptions:
    rows: int = 2
    cols: int = 2
    style: str = "vcut"             # "vcut" | "mousebites"
    spacing: float | None = None    # mm between tiles (default: 0 for vcut, 2.0 for mousebites)
    rails: float = 5.0              # mm top/bottom tooling rail width (0 to omit)
    out_dir: Path | None = None
    fab: str = "jlcpcb"
    export_fab: bool = True         # run KiCad DRC + export Gerbers/drill
    render: bool = True
    render_quality: str = "basic"
    kicad_mode: str | None = None


@dataclass
class PanelReport:
    name: str
    ok: bool
    out_dir: str
    style: str
    rows: int
    cols: int
    count: int
    board_mm: list[float]
    panel_mm: list[float]
    spacing_mm: float
    rails_mm: float
    tooling_holes: int = 0
    fiducials: int = 0
    drc: dict = field(default_factory=dict)
    outputs: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _num(v, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _edge_bbox(root: list) -> tuple[float, float, float, float]:
    """Bounding box (x0, y0, x1, y1) of all Edge.Cuts geometry in KiCad sheet coordinates."""
    xs: list[float] = []
    ys: list[float] = []
    for tag in ("gr_line", "gr_rect", "gr_arc", "gr_circle", "gr_poly"):
        for node in find_all(root, tag):
            layer = find(node, "layer")
            if not (layer and len(layer) >= 2 and str(layer[1]) == "Edge.Cuts"):
                continue
            if tag == "gr_circle":
                c, e = find(node, "center"), find(node, "end")
                if c and e and len(c) >= 3 and len(e) >= 3:
                    cx, cy = _num(c[1]), _num(c[2])
                    r = math.hypot(_num(e[1]) - cx, _num(e[2]) - cy)
                    xs += [cx - r, cx + r]
                    ys += [cy - r, cy + r]
                continue
            for key in ("start", "end", "mid"):
                pt = find(node, key)
                if pt and len(pt) >= 3:
                    xs.append(_num(pt[1]))
                    ys.append(_num(pt[2]))
            pts = find(node, "pts")
            if pts:
                for xy in find_all(pts, "xy"):
                    if len(xy) >= 3:
                        xs.append(_num(xy[1]))
                        ys.append(_num(xy[2]))
    if not xs or not ys:
        raise ValueError("source board has no Edge.Cuts outline to panelize")
    return min(xs), min(ys), max(xs), max(ys)


def _is_interior_cutout(node: list, bbox: tuple[float, float, float, float], eps: float = 0.25) -> bool:
    """True when an Edge.Cuts shape lies strictly inside the outer bounding box (e.g. a board cutout)."""
    x0, y0, x1, y1 = bbox
    xs: list[float] = []
    ys: list[float] = []
    tag = str(node[0]) if node else ""
    if tag == "gr_circle":
        c, e = find(node, "center"), find(node, "end")
        if not (c and e and len(c) >= 3 and len(e) >= 3):
            return False
        cx, cy = _num(c[1]), _num(c[2])
        r = math.hypot(_num(e[1]) - cx, _num(e[2]) - cy)
        xs, ys = [cx - r, cx + r], [cy - r, cy + r]
    else:
        for key in ("start", "end", "mid"):
            pt = find(node, key)
            if pt and len(pt) >= 3:
                xs.append(_num(pt[1]))
                ys.append(_num(pt[2]))
        pts = find(node, "pts")
        if pts:
            for xy in find_all(pts, "xy"):
                if len(xy) >= 3:
                    xs.append(_num(xy[1]))
                    ys.append(_num(xy[2]))
    if not xs or not ys:
        return False
    return min(xs) > x0 + eps and max(xs) < x1 - eps and min(ys) > y0 + eps and max(ys) < y1 - eps


def _translate_xy(node: list, dx: float, dy: float) -> None:
    if len(node) >= 3:
        node[1] = fmt_num(_num(node[1]) + dx)
        node[2] = fmt_num(_num(node[2]) + dy)


def _rewrite_uuids(node: list, prefix: str, counter: list[int]) -> None:
    if not isinstance(node, list) or not node:
        return
    if node[0] == "uuid" and len(node) >= 2:
        counter[0] += 1
        node[1] = QStr(_uid(f"{prefix}/{counter[0]}"))
        return
    for child in node[1:]:
        if isinstance(child, list):
            _rewrite_uuids(child, prefix, counter)


def _rewrite_net_node(node: list, net_name_map: dict[str, str], net_id_map: dict[int, tuple[int, str]]) -> None:
    """Rewrite a `(net ...)` or `(net_name ...)` S-expression for KiCad 9 or 10."""
    tag = node[0]
    if tag == "net_name" and len(node) >= 2:
        old = str(node[1])
        if old in net_name_map:
            node[1] = QStr(net_name_map[old])
        return
    if tag != "net" or len(node) < 2:
        return
    if len(node) >= 3:                                  # KiCad 9 pad/zone: (net 3 "GND")
        try:
            old_id = int(float(str(node[1])))
        except ValueError:
            old_id = 0
        if old_id in net_id_map:
            new_id, new_name = net_id_map[old_id]
            node[1] = str(new_id)
            node[2] = QStr(new_name)
        elif str(node[2]) in net_name_map:
            node[2] = QStr(net_name_map[str(node[2])])
    else:                                               # KiCad 10: (net "GND") OR KiCad 9 track/via: (net 3)
        v = node[1]
        if isinstance(v, QStr):
            if str(v) in net_name_map:
                node[1] = QStr(net_name_map[str(v)])
        else:
            try:
                old_id = int(float(str(v)))
            except ValueError:
                old_id = 0
            if old_id in net_id_map:
                node[1] = str(net_id_map[old_id][0])
            elif str(v) in net_name_map:
                node[1] = QStr(net_name_map[str(v)])


def _rewrite_all_nets(node: list, net_name_map: dict[str, str], net_id_map: dict[int, tuple[int, str]]) -> None:
    if not isinstance(node, list) or not node:
        return
    if node[0] in ("net", "net_name"):
        _rewrite_net_node(node, net_name_map, net_id_map)
        return
    for child in node[1:]:
        if isinstance(child, list):
            _rewrite_all_nets(child, net_name_map, net_id_map)


def _translate_entity(node: list, dx: float, dy: float, tile_idx: int,
                      net_name_map: dict[str, str], net_id_map: dict[int, tuple[int, str]],
                      uuid_counter: list[int]) -> list:
    out = copy.deepcopy(node)
    tag = str(out[0])
    if tag == "footprint":
        at = find(out, "at")
        if at:
            _translate_xy(at, dx, dy)
        # Rename Reference property (KiCad 8/9/10) and legacy fp_text reference
        for prop in find_all(out, "property"):
            if len(prop) >= 3 and str(prop[1]) == "Reference":
                ref = str(prop[2])
                if ref and not ref.startswith("#"):
                    prop[2] = QStr(f"{ref}_{tile_idx}")
        for ft in find_all(out, "fp_text"):
            if len(ft) >= 3 and str(ft[1]) == "reference":
                ref = str(ft[2])
                if ref and not ref.startswith("#"):
                    ft[2] = QStr(f"{ref}_{tile_idx}")
        _rewrite_all_nets(out, net_name_map, net_id_map)
    elif tag in ("segment", "arc", "via"):
        for key in ("start", "mid", "end", "at"):
            pt = find(out, key)
            if pt:
                _translate_xy(pt, dx, dy)
        _rewrite_all_nets(out, net_name_map, net_id_map)
    elif tag == "zone":
        for poly_tag in ("polygon", "filled_polygon"):
            for poly in find_all(out, poly_tag):
                pts = find(poly, "pts")
                if pts:
                    for xy in find_all(pts, "xy"):
                        _translate_xy(xy, dx, dy)
        _rewrite_all_nets(out, net_name_map, net_id_map)
    elif tag in ("gr_line", "gr_rect", "gr_circle", "gr_arc", "gr_poly", "gr_text"):
        for key in ("start", "mid", "end", "center", "at"):
            pt = find(out, key)
            if pt:
                _translate_xy(pt, dx, dy)
        pts = find(out, "pts")
        if pts:
            for xy in find_all(pts, "xy"):
                _translate_xy(xy, dx, dy)
    _rewrite_uuids(out, f"tile{tile_idx}/{tag}", uuid_counter)
    return out


def _collect_source_nets(root: list) -> tuple[bool, list[tuple[int, str]], list[str]]:
    """Detect whether the board uses KiCad 9 numbered top-level `(net ID "NAME")` declarations
    or KiCad 10 named `(net "NAME")` references, and collect all non-empty net names."""
    numbered: list[tuple[int, str]] = []
    for n in find_all(root, "net"):
        if len(n) >= 3:
            try:
                numbered.append((int(float(str(n[1]))), str(n[2])))
            except ValueError:
                pass
    names: set[str] = {name for _, name in numbered if name}

    def _walk(node):
        if not isinstance(node, list) or not node:
            return
        if node[0] == "net":
            if len(node) >= 3 and str(node[2]):
                names.add(str(node[2]))
            elif len(node) == 2 and isinstance(node[1], QStr) and str(node[1]):
                names.add(str(node[1]))
        elif node[0] == "net_name" and len(node) >= 2 and str(node[1]):
            names.add(str(node[1]))
        else:
            for ch in node[1:]:
                if isinstance(ch, list):
                    _walk(ch)

    for ch in root[1:]:
        if isinstance(ch, list) and ch and ch[0] != "net":
            _walk(ch)
    return bool(numbered), numbered, sorted(names)


def _gr_line(x0: float, y0: float, x1: float, y1: float, layer: str, width: float, uid_key: str) -> list:
    return [
        "gr_line",
        ["start", fmt_num(x0), fmt_num(y0)],
        ["end", fmt_num(x1), fmt_num(y1)],
        ["stroke", ["width", fmt_num(width)], ["type", "solid"]],
        ["layer", QStr(layer)],
        ["uuid", QStr(_uid(uid_key))],
    ]


def _gr_rect_edge(x0: float, y0: float, x1: float, y1: float, uid_prefix: str) -> list[list]:
    """Four closed Edge.Cuts segments forming a rectangle."""
    return [
        _gr_line(x0, y0, x1, y0, "Edge.Cuts", 0.05, f"{uid_prefix}/t"),
        _gr_line(x1, y0, x1, y1, "Edge.Cuts", 0.05, f"{uid_prefix}/r"),
        _gr_line(x1, y1, x0, y1, "Edge.Cuts", 0.05, f"{uid_prefix}/b"),
        _gr_line(x0, y1, x0, y0, "Edge.Cuts", 0.05, f"{uid_prefix}/l"),
    ]


def _gr_text(text: str, x: float, y: float, layer: str, uid_key: str, rot: float = 0.0) -> list:
    at = ["at", fmt_num(x), fmt_num(y)] + ([fmt_num(rot)] if rot else [])
    return [
        "gr_text", QStr(text), at,
        ["layer", QStr(layer)],
        ["uuid", QStr(_uid(uid_key))],
        ["effects", ["font", ["size", "1", "1"], ["thickness", "0.15"]]],
    ]


def _tooling_hole_fp(ref: str, x: float, y: float, drill: float = 2.0) -> list:
    return [
        "footprint", QStr(f"pcbsmith:ToolingHole_{drill:g}mm"),
        ["layer", QStr("F.Cu")],
        ["uuid", QStr(_uid(f"tooling/{ref}"))],
        ["at", fmt_num(x), fmt_num(y)],
        ["property", QStr("Reference"), QStr(ref), ["at", "0", "0", "0"], ["layer", QStr("F.Fab")],
         ["hide", "yes"], ["uuid", QStr(_uid(f"tooling/{ref}/ref"))],
         ["effects", ["font", ["size", "0.8", "0.8"], ["thickness", "0.12"]]]],
        ["property", QStr("Value"), QStr("ToolingHole"), ["at", "0", "0", "0"], ["layer", QStr("F.Fab")],
         ["hide", "yes"], ["uuid", QStr(_uid(f"tooling/{ref}/val"))],
         ["effects", ["font", ["size", "0.8", "0.8"], ["thickness", "0.12"]]]],
        ["attr", "exclude_from_pos_files", "exclude_from_bom"],
        ["pad", QStr(""), "np_thru_hole", "circle", ["at", "0", "0"],
         ["size", fmt_num(drill), fmt_num(drill)], ["drill", fmt_num(drill)],
         ["layers", QStr("*.Cu"), QStr("*.Mask")], ["uuid", QStr(_uid(f"tooling/{ref}/pad"))]],
    ]


def _fiducial_fp(ref: str, x: float, y: float) -> list:
    """JLCPCB-standard SMT fiducial: 1.0 mm bare copper circle with 2.0 mm solder mask clearance."""
    return [
        "footprint", QStr("pcbsmith:Fiducial_1mm_Mask2mm"),
        ["layer", QStr("F.Cu")],
        ["uuid", QStr(_uid(f"fid/{ref}"))],
        ["at", fmt_num(x), fmt_num(y)],
        ["property", QStr("Reference"), QStr(ref), ["at", "0", "0", "0"], ["layer", QStr("F.Fab")],
         ["hide", "yes"], ["uuid", QStr(_uid(f"fid/{ref}/ref"))],
         ["effects", ["font", ["size", "0.8", "0.8"], ["thickness", "0.12"]]]],
        ["property", QStr("Value"), QStr("Fiducial"), ["at", "0", "0", "0"], ["layer", QStr("F.Fab")],
         ["hide", "yes"], ["uuid", QStr(_uid(f"fid/{ref}/val"))],
         ["effects", ["font", ["size", "0.8", "0.8"], ["thickness", "0.12"]]]],
        ["attr", "smd", "exclude_from_pos_files", "exclude_from_bom"],
        ["pad", QStr(""), "smd", "circle", ["at", "0", "0"], ["size", "1", "1"],
         ["layers", QStr("F.Cu"), QStr("F.Mask")], ["solder_mask_margin", "0.5"],
         ["uuid", QStr(_uid(f"fid/{ref}/pad"))]],
    ]


def _mousebite_fp(ref: str, cx: float, cy: float, vertical: bool, holes: int = 5,
                  drill: float = 0.5, pitch: float = 0.8) -> list:
    """A line of NPTH mouse-bite perforations across a breakaway tab (0.5 mm drill, 0.8 mm pitch)."""
    pads = []
    half = (holes - 1) * pitch / 2.0
    for i in range(holes):
        off = i * pitch - half
        px, py = (0.0, off) if vertical else (off, 0.0)
        pads.append([
            "pad", QStr(""), "np_thru_hole", "circle",
            ["at", fmt_num(px), fmt_num(py)],
            ["size", fmt_num(drill), fmt_num(drill)], ["drill", fmt_num(drill)],
            ["layers", QStr("*.Cu"), QStr("*.Mask")],
            ["uuid", QStr(_uid(f"mb/{ref}/{i}"))],
        ])
    return [
        "footprint", QStr("pcbsmith:MouseBite_5x0.5mm"),
        ["layer", QStr("F.Cu")],
        ["uuid", QStr(_uid(f"mb/{ref}"))],
        ["at", fmt_num(cx), fmt_num(cy)],
        ["property", QStr("Reference"), QStr(ref), ["at", "0", "0", "0"], ["layer", QStr("F.Fab")],
         ["hide", "yes"], ["uuid", QStr(_uid(f"mb/{ref}/ref"))],
         ["effects", ["font", ["size", "0.8", "0.8"], ["thickness", "0.12"]]]],
        ["property", QStr("Value"), QStr("MouseBite"), ["at", "0", "0", "0"], ["layer", QStr("F.Fab")],
         ["hide", "yes"], ["uuid", QStr(_uid(f"mb/{ref}/val"))],
         ["effects", ["font", ["size", "0.8", "0.8"], ["thickness", "0.12"]]]],
        ["attr", "exclude_from_pos_files", "exclude_from_bom"],
        *pads,
    ]


def _set_aux_origin(root: list, ox: float, oy: float) -> None:
    setup = find(root, "setup")
    if setup is None:
        setup = ["setup"]
        root.append(setup)
    aux = find(setup, "aux_axis_origin")
    if aux is None:
        setup.append(["aux_axis_origin", fmt_num(ox), fmt_num(oy)])
    else:
        aux[1], aux[2] = fmt_num(ox), fmt_num(oy)
    plot = find(setup, "pcbplotparams")
    if plot is not None:
        use_aux = find(plot, "useauxorigin")
        if use_aux is None:
            plot.append(["useauxorigin", "true"])
        else:
            use_aux[1] = "true"


def _add_mousebite_slots(px0: float, py0: float, bw: float, bh: float, rows: int, cols: int,
                         spacing: float, rails: float) -> tuple[list[list], list[list]]:
    """Build routed Edge.Cuts slots + MouseBite footprints between tiles (and rails)."""
    edges: list[list] = []
    bites: list[list] = []
    tab_w = 4.6
    mb_i = 0

    def _slot_h(y0: float, y1: float, x_start: float, x_end: float, tag: str) -> None:
        nonlocal mb_i
        span = x_end - x_start
        if span <= tab_w + 3.0:
            # Too narrow for a split slot: place one mouse-bite bridge centered on the seam
            mb_i += 1
            bites.append(_mousebite_fp(f"#MB{mb_i}", (x_start + x_end) / 2, y0, vertical=False))
            mb_i += 1
            bites.append(_mousebite_fp(f"#MB{mb_i}", (x_start + x_end) / 2, y1, vertical=False))
            return
        mid = (x_start + x_end) / 2
        edges.extend(_gr_rect_edge(x_start + 0.5, y0, mid - tab_w / 2, y1, f"{tag}/L"))
        edges.extend(_gr_rect_edge(mid + tab_w / 2, y0, x_end - 0.5, y1, f"{tag}/R"))
        mb_i += 1
        bites.append(_mousebite_fp(f"#MB{mb_i}", mid, y0, vertical=False))
        mb_i += 1
        bites.append(_mousebite_fp(f"#MB{mb_i}", mid, y1, vertical=False))

    def _slot_v(x0: float, x1: float, y_start: float, y_end: float, tag: str) -> None:
        nonlocal mb_i
        span = y_end - y_start
        if span <= tab_w + 3.0:
            mb_i += 1
            bites.append(_mousebite_fp(f"#MB{mb_i}", x0, (y_start + y_end) / 2, vertical=True))
            mb_i += 1
            bites.append(_mousebite_fp(f"#MB{mb_i}", x1, (y_start + y_end) / 2, vertical=True))
            return
        mid = (y_start + y_end) / 2
        edges.extend(_gr_rect_edge(x0, y_start + 0.5, x1, mid - tab_w / 2, f"{tag}/T"))
        edges.extend(_gr_rect_edge(x0, mid + tab_w / 2, x1, y_end - 0.5, f"{tag}/B"))
        mb_i += 1
        bites.append(_mousebite_fp(f"#MB{mb_i}", x0, mid, vertical=True))
        mb_i += 1
        bites.append(_mousebite_fp(f"#MB{mb_i}", x1, mid, vertical=True))

    # Horizontal gaps between rows
    for r in range(rows - 1):
        gy0 = py0 + rails + r * (bh + spacing) + bh
        gy1 = gy0 + spacing
        for c in range(cols):
            tx0 = px0 + c * (bw + spacing)
            _slot_h(gy0, gy1, tx0, tx0 + bw, f"slotH/{r}/{c}")

    # Vertical gaps between columns
    for c in range(cols - 1):
        gx0 = px0 + c * (bw + spacing) + bw
        gx1 = gx0 + spacing
        for r in range(rows):
            ty0 = py0 + rails + r * (bh + spacing)
            _slot_v(gx0, gx1, ty0, ty0 + bh, f"slotV/{r}/{c}")

    # Rail separation slots if rails > 0 (routed seam along the rail boundary using mouse-bites)
    if rails > 0:
        # Top rail sits at [py0, py0 + rails], boards start at py0 + rails; place mouse-bite perforations on the seam
        for c in range(cols):
            tx0 = px0 + c * (bw + spacing)
            mid = tx0 + bw / 2
            mb_i += 1
            bites.append(_mousebite_fp(f"#MB{mb_i}", mid, py0 + rails, vertical=False))
            mb_i += 1
            bites.append(_mousebite_fp(f"#MB{mb_i}", mid, py0 + rails + rows * bh + (rows - 1) * spacing,
                                       vertical=False))

    return edges, bites


def _write_panel_project(src_board: Path, dst_pcb: Path, count: int) -> Path | None:
    """Copy the source board's `.kicad_pro` (fab design rules, DRC severities, netclasses) next to
    the panel board and expand netclass patterns/assignments across all tiles `T1_..TN_`."""
    src_pro = src_board.with_suffix(".kicad_pro")
    if not src_pro.is_file():
        return None
    try:
        pro = json.loads(src_pro.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    dst_pro = dst_pcb.with_suffix(".kicad_pro")
    if isinstance(pro.get("meta"), dict):
        pro["meta"]["filename"] = dst_pro.name
    ns = pro.get("net_settings")
    if isinstance(ns, dict):
        if isinstance(ns.get("netclass_patterns"), list):
            expanded = []
            for item in ns["netclass_patterns"]:
                if isinstance(item, dict) and item.get("pattern"):
                    pat = str(item["pattern"])
                    for i in range(1, count + 1):
                        expanded.append({**item, "pattern": f"T{i}_{pat}"})
                else:
                    expanded.append(item)
            ns["netclass_patterns"] = expanded
        if isinstance(ns.get("netclass_assignments"), dict):
            ns["netclass_assignments"] = {
                f"T{i}_{k}": v
                for k, v in ns["netclass_assignments"].items()
                for i in range(1, count + 1)
            }
    dst_pro.write_text(json.dumps(pro, indent=2) + "\n", encoding="utf-8")
    return dst_pro


def panelize(target: str | Path, options: PanelOptions | None = None,
             log: Callable[[str], None] | None = None) -> PanelReport:
    """Create a manufacturing panel from a built KiCad board or build folder."""
    opt = options or PanelOptions()
    log = log or (lambda s: None)
    if opt.rows < 1 or opt.cols < 1 or opt.rows * opt.cols < 2:
        raise ValueError("panel needs at least 2 boards (e.g. --rows 2 --cols 2)")
    if opt.style not in ("vcut", "mousebites"):
        raise ValueError(f"panel style must be 'vcut' or 'mousebites', got {opt.style!r}")
    if opt.rails < 0:
        raise ValueError("rails width must be >= 0 mm")

    spacing = (0.0 if opt.style == "vcut" else 2.0) if opt.spacing is None else float(opt.spacing)
    if spacing < 0:
        raise ValueError("spacing must be >= 0 mm")
    if opt.style == "mousebites" and spacing < 1.6:
        raise ValueError("mousebites style needs spacing >= 1.6 mm (2.0 mm recommended for a 2 mm router bit)")

    board_path = locate_board(target)
    src_dir = board_path.parent
    fab = opt.fab
    prev_report = src_dir / "report.json"
    if prev_report.is_file():
        try:
            prev = json.loads(prev_report.read_text(encoding="utf-8"))
            if opt.fab == "jlcpcb" and (prev.get("board") or {}).get("fab"):
                fab = prev["board"]["fab"]
        except Exception:
            pass

    root = parse(board_path.read_text(encoding="utf-8"))
    bx0, by0, bx1, by1 = _edge_bbox(root)
    bw, bh = round(bx1 - bx0, 4), round(by1 - by0, 4)

    rails = float(opt.rails)
    pw = round(opt.cols * bw + (opt.cols - 1) * spacing, 4)
    ph = round(opt.rows * bh + (opt.rows - 1) * spacing + 2 * rails, 4)
    px0, py0 = bx0, by0

    is_kicad9, numbered_nets, all_net_names = _collect_source_nets(root)

    # Separate board header/setup metadata from tileable body elements
    body_tags = {"footprint", "segment", "arc", "via", "zone",
                 "gr_line", "gr_rect", "gr_circle", "gr_arc", "gr_poly", "gr_text"}
    header_nodes: list = [root[0]]
    body_nodes: list[list] = []
    for ch in root[1:]:
        if not isinstance(ch, list) or not ch:
            header_nodes.append(ch)
            continue
        if ch[0] == "net":
            continue  # re-emitted per tile below for KiCad 9
        if ch[0] in body_tags:
            body_nodes.append(ch)
        else:
            header_nodes.append(copy.deepcopy(ch))

    panel_root = list(header_nodes)
    _set_aux_origin(panel_root, px0, py0 + ph)

    # Build per-tile net tables and cloned entities
    tile_entities: list[list] = []
    next_net_id = 1
    if is_kicad9:
        panel_root.append(["net", "0", QStr("")])

    uuid_counter = [0]
    for r in range(opt.rows):
        for c in range(opt.cols):
            idx = r * opt.cols + c + 1
            dx = c * (bw + spacing)
            dy = rails + r * (bh + spacing)
            net_name_map = {n: f"T{idx}_{n}" for n in all_net_names}
            net_id_map: dict[int, tuple[int, str]] = {}
            if is_kicad9:
                for old_id, old_name in numbered_nets:
                    if old_id == 0 or not old_name:
                        net_id_map[old_id] = (0, "")
                    else:
                        new_name = net_name_map.get(old_name, f"T{idx}_{old_name}")
                        net_id_map[old_id] = (next_net_id, new_name)
                        panel_root.append(["net", str(next_net_id), QStr(new_name)])
                        next_net_id += 1
            for node in body_nodes:
                layer = find(node, "layer")
                if layer and len(layer) >= 2 and str(layer[1]) == "Edge.Cuts":
                    # Drop tile outer edges; keep interior cutouts (e.g. LED ring centre holes)
                    if not _is_interior_cutout(node, (bx0, by0, bx1, by1)):
                        continue
                tile_entities.append(_translate_entity(node, dx, dy, idx, net_name_map, net_id_map, uuid_counter))

    panel_root.extend(tile_entities)

    # Outer panel Edge.Cuts rectangle
    panel_root.extend(_gr_rect_edge(px0, py0, px0 + pw, py0 + ph, "panel/outer"))

    # Scoring lines or mouse-bites
    notes: list[str] = []
    warnings: list[str] = []
    if opt.style == "vcut":
        if spacing > 0:
            warnings.append(f"V-cut with spacing={spacing:g} mm creates twin score lines; 0 mm is standard for V-cut")
        # Horizontal V-cuts
        h_ys: list[float] = []
        if rails > 0:
            h_ys.append(py0 + rails)
        for r in range(1, opt.rows):
            h_ys.append(py0 + rails + r * (bh + spacing))
            if spacing > 0:
                h_ys.append(py0 + rails + r * (bh + spacing) - spacing)
        if rails > 0:
            h_ys.append(py0 + ph - rails)
        for i, y in enumerate(sorted(set(round(v, 4) for v in h_ys))):
            panel_root.append(_gr_line(px0, y, px0 + pw, y, "Eco1.User", 0.15, f"vcut/h/{i}"))
            panel_root.append(_gr_text("V-CUT", px0 + 3.0, y - 0.8, "Eco1.User", f"vcut/ht/{i}"))
        # Vertical V-cuts
        v_xs: list[float] = []
        for c in range(1, opt.cols):
            v_xs.append(px0 + c * (bw + spacing))
            if spacing > 0:
                v_xs.append(px0 + c * (bw + spacing) - spacing)
        for i, x in enumerate(sorted(set(round(v, 4) for v in v_xs))):
            panel_root.append(_gr_line(x, py0, x, py0 + ph, "Eco1.User", 0.15, f"vcut/v/{i}"))
            panel_root.append(_gr_text("V-CUT", x + 1.0, py0 + max(2.0, rails / 2), "Eco1.User", f"vcut/vt/{i}", rot=90))
    else:
        slots, bites = _add_mousebite_slots(px0, py0, bw, bh, opt.rows, opt.cols, spacing, rails)
        panel_root.extend(slots)
        panel_root.extend(bites)
        notes.append(f"added {len(bites)} mouse-bite perforation groups (0.5 mm drill, 0.8 mm pitch)")

    # Tooling holes and 3 asymmetric SMT fiducials on the top/bottom rails
    tooling_count = 0
    fiducial_count = 0
    if rails >= 3.0:
        tx_off = min(5.0, max(2.5, pw * 0.12))
        ty_top = py0 + rails / 2.0
        ty_bot = py0 + ph - rails / 2.0
        holes = [
            ("#TOOL1", px0 + tx_off, ty_top),
            ("#TOOL2", px0 + pw - tx_off, ty_top),
            ("#TOOL3", px0 + tx_off, ty_bot),
            ("#TOOL4", px0 + pw - tx_off, ty_bot),
        ]
        for ref, hx, hy in holes:
            panel_root.append(_tooling_hole_fp(ref, hx, hy, drill=2.0))
        tooling_count = len(holes)

        # 3 asymmetric fiducials (top-left, top-right, bottom-left) shifted inward from tooling holes
        fx_off = tx_off + 5.0 if pw >= 26.0 else tx_off + 3.0
        if pw > 2 * fx_off + 4.0:
            fids = [
                ("#FID1", px0 + fx_off, ty_top),
                ("#FID2", px0 + pw - fx_off, ty_top),
                ("#FID3", px0 + fx_off, ty_bot),
            ]
            for ref, fx, fy in fids:
                panel_root.append(_fiducial_fp(ref, fx, fy))
            fiducial_count = len(fids)
    elif rails > 0:
        warnings.append(f"rails={rails:g} mm is too narrow for 2 mm tooling holes and fiducials (use >= 5 mm for SMT)")
    else:
        notes.append("no tooling rails (rails=0): add `--rails 5` if you plan to order SMT assembly")

    # Manufacturing advisory checks
    if pw <= 100.0 and ph <= 100.0:
        notes.append(f"panel {pw:g} x {ph:g} mm fits inside JLCPCB's 100 x 100 mm prototype tier")
    else:
        notes.append(f"panel {pw:g} x {ph:g} mm exceeds 100 x 100 mm (standard area pricing applies)")
    if opt.style == "vcut" and (pw < 70.0 or ph < 70.0):
        notes.append("JLCPCB V-cut panelization recommends panels >= 70 x 70 mm for SMT rails")

    # Check if any board footprint sits right on an internal seam (possible overhanging connector!)
    src_bf = read_board(board_path)
    ox_b, oy_b = kicad_to_board(bx0, by0)
    for bp in src_bf.parts.values():
        if bp.ref.startswith("#") or bp.footprint_name.startswith("MountingHole"):
            continue
        is_edge_conn = any(k in bp.footprint_name.lower() for k in ("usb", "jst", "esp32", "wroom", "barrel"))
        if not is_edge_conn:
            continue
        rel_x, rel_y = bp.x - ox_b, bp.y - oy_b
        near_int_x = opt.cols > 1 and (rel_x < 4.0 or bw - rel_x < 4.0)
        near_int_y = opt.rows > 1 and (rel_y < 4.0 or bh - rel_y < 4.0)
        if opt.style == "vcut" and (near_int_x or near_int_y):
            warnings.append(f"{bp.ref} ({bp.footprint_name}) sits near a board edge facing an internal V-cut seam -- "
                            f"check for overhang or use `--style mousebites --spacing 2`")

    # Write outputs
    name = board_path.stem
    out = Path(opt.out_dir) if opt.out_dir else src_dir / "panel"
    out.mkdir(parents=True, exist_ok=True)
    out = out.resolve()

    panel_pcb = out / f"{name}-panel.kicad_pcb"
    panel_pcb.write_text(dumps(panel_root) + "\n", encoding="utf-8")
    panel_pro = _write_panel_project(board_path, panel_pcb, opt.rows * opt.cols)

    # Generate panel BOM and CPL directly from the written panel board
    panel_bf = read_board(panel_pcb)
    panel_origin = panel_bf.aux_origin or (px0 - ORIGIN[0], py0 + ph - ORIGIN[1])
    bom_path = write_board_bom(list(panel_bf.parts.values()), fab, out / f"{name}-panel-bom.csv")
    cpl_path = write_board_cpl(list(panel_bf.parts.values()), fab, panel_origin, out / f"{name}-panel-cpl.csv")

    outputs: dict[str, str] = {
        "kicad_pcb": panel_pcb.name,
        **({"kicad_pro": panel_pro.name} if panel_pro else {}),
        "bom": bom_path.name,
        "cpl": cpl_path.name,
    }
    drc_summary: dict = {}
    ok = True

    if opt.export_fab or opt.render:
        cli = KiCadCli.detect(opt.kicad_mode)
        if opt.export_fab:
            log("running KiCad DRC on the panel (and refilling zones)")
            drc = cli.drc(panel_pcb, refill_zones=True, save_board=True)
            drc_summary = drc.summary()
            ok = bool(drc.ok)
            log("exporting panel Gerbers and drill files")
            gdir = out / "gerbers"
            extra = ["Eco1.User"] if opt.style == "vcut" else []
            cli.gerbers(panel_pcb, gdir, copper=panel_bf.copper_layers or ["F.Cu", "B.Cu"], extra_layers=extra)
            gz = zip_dir(gdir, out / f"{name}-panel-gerbers.zip")
            outputs["gerbers_zip"] = gz.name
        if opt.render:
            log("rendering panel previews")
            for side, rot, fname in (("top", None, "top"), ("top", "-35,0,30", "iso")):
                png = out / f"{name}-panel-{fname}.png"
                try:
                    cli.render(panel_pcb, png, side=side, rotate=rot, quality=opt.render_quality,
                               width=1600, height=1200, zoom=0.85)
                    outputs[f"render_{fname}"] = png.name
                except RuntimeError as e:
                    warnings.append(f"render {fname} failed: {str(e)[:160]}")

    rep = PanelReport(
        name=f"{name}-panel",
        ok=ok,
        out_dir=str(out),
        style=opt.style,
        rows=opt.rows,
        cols=opt.cols,
        count=opt.rows * opt.cols,
        board_mm=[round(bw, 2), round(bh, 2)],
        panel_mm=[round(pw, 2), round(ph, 2)],
        spacing_mm=spacing,
        rails_mm=rails,
        tooling_holes=tooling_count,
        fiducials=fiducial_count,
        drc=drc_summary,
        outputs=outputs,
        notes=notes,
        warnings=warnings,
    )
    (out / "panel-report.json").write_text(json.dumps(rep.to_dict(), indent=2, ensure_ascii=False) + "\n",
                                           encoding="utf-8")
    return rep
