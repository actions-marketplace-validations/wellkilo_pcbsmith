"""Generate a KiCad schematic (.kicad_sch) from a design.

Symbols come from the KiCad library (curated parts map to Device:R, Device:LED,
Connector:USB_C_Receptacle_USB2.0_16P, ...); parts without a symbol get a simple
generated box symbol. Every connected pin gets a net label at its connection point
(no wires needed), unconnected pins get a no-connect flag, and power nets get a
PWR_FLAG so ERC is clean. Footprints in the board link back to these symbols.
"""

from __future__ import annotations

import copy
import math
import re
import uuid
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .kicadlib import KiCadLibrary, LibraryNotFound, normalize_pin_name
from .sexpr import QStr, dumps, find, find_all, parse, value
from .spec import Component, Design
from .version import __version__

__all__ = ["write_schematic", "symbol_uuid", "schematic_symbol_id"]

GRID = 2.54
FORMAT_VERSION = 20250114          # KiCad 9 schematic format; KiCad 10 reads it natively

KIND_SYMBOLS = {
    "resistor": "Device:R", "capacitor": "Device:C", "led": "Device:LED", "crystal": "Device:Crystal_GND24",
    "switch": "Switch:SW_Push", "mechanical": "Mechanical:MountingHole",
}
KEY_SYMBOLS = {
    "usb-c-16p": "Connector:USB_C_Receptacle_USB2.0_16P", "mosfet-ao3400a": "Transistor_FET:AO3400A",
    "mosfet-ao3401a": "Transistor_FET:AO3401A", "mosfet-si2301": "Transistor_FET:AO3401A",
    "bjt-mmbt3904": "Transistor_BJT:MMBT3904", "diode-1n4148w": "Device:D",
    "diode-b5819w": "Device:D_Schottky", "diode-ss34": "Device:D_Schottky",
}
PAPERS = [("A4", 297, 210), ("A3", 420, 297), ("A2", 594, 420), ("A1", 841, 594)]


def _uuid(seed: str) -> QStr:
    return QStr(str(uuid.uuid5(uuid.NAMESPACE_URL, "pcbsmith-sch:" + seed)))


def symbol_uuid(design: Design, ref: str, unit: int = 1) -> str:
    return str(_uuid(f"{design.name}/{ref}/u{unit}"))


def root_uuid(design: Design) -> str:
    return str(_uuid(f"{design.name}/root"))


def schematic_symbol_id(c: Component) -> str | None:
    if c.part.symbol_id:
        return c.part.symbol_id
    if c.part.key in KEY_SYMBOLS:
        return KEY_SYMBOLS[c.part.key]
    if c.part.key == "header":
        npads = len(c.footprint.pad_numbers())
        rows = 2 if "2x" in c.footprint.name.split("_")[1] else 1
        return f"Connector_Generic:Conn_01x{npads:02d}" if rows == 1 else f"Connector_Generic:Conn_02x{npads // 2:02d}_Odd_Even"
    return KIND_SYMBOLS.get(c.part.kind)


# --------------------------------------------------------------------- symbol library handling

def _raw_symbol(lib: KiCadLibrary, lib_id: str) -> list:
    libname, name = lib.split_id(lib_id)
    text, blocks = lib._load_sym_lib(libname)
    if name not in blocks:
        raise LibraryNotFound(f"symbol {lib_id} not found")
    s, e = blocks[name]
    return parse(text[s:e])


def flatten_symbol(lib: KiCadLibrary, lib_id: str) -> list:
    """Symbol definition for the schematic's lib_symbols section (derived symbols resolved)."""
    libname, name = lib.split_id(lib_id)
    node = _raw_symbol(lib, lib_id)
    parent = value(node, "extends")
    if parent:
        base = flatten_symbol(lib, f"{libname}:{parent}")
        child_props = {str(p[1]): p for p in find_all(node, "property")}
        out = ["symbol", QStr(lib_id)]
        for e in base[2:]:
            if isinstance(e, list) and e and e[0] == "property" and str(e[1]) in child_props:
                out.append(child_props.pop(str(e[1])))
            elif isinstance(e, list) and e and e[0] == "symbol":
                sub = copy.deepcopy(e)
                sub[1] = QStr(re.sub(rf"^{re.escape(str(parent))}_", f"{name}_", str(sub[1])))
                out.append(sub)
            else:
                out.append(e)
        for p in child_props.values():
            out.insert(2, p)
        return out
    node = copy.deepcopy(node)
    node[1] = QStr(lib_id)
    return node


@dataclass
class SymPin:
    number: str
    name: str
    etype: str
    x: float
    y: float          # symbol coordinates, +y up
    angle: float
    unit: int


@dataclass
class SymInfo:
    lib_id: str
    node: list
    pins: list[SymPin]
    units: int
    bbox: dict[int, tuple[float, float, float, float]] = field(default_factory=dict)   # per unit, +y up


def _sym_info(node: list, lib_id: str) -> SymInfo:
    pins: list[SymPin] = []
    pts: dict[int, list[tuple[float, float]]] = {}
    units = 1
    for sub in find_all(node, "symbol"):
        m = re.search(r"_(\d+)_(\d+)$", str(sub[1]))
        unit = int(m.group(1)) if m else 0
        units = max(units, unit)
        acc = pts.setdefault(unit, [])
        for g in sub[2:]:
            if not isinstance(g, list) or not g:
                continue
            if g[0] == "pin":
                at = find(g, "at")
                length = float(value(g, "length", 2.54))
                x, y, ang = float(at[1]), float(at[2]), float(at[3]) if len(at) > 3 else 0.0
                nm, num = find(g, "name"), find(g, "number")
                pins.append(SymPin(number=str(num[1]) if num else "", name=str(nm[1]) if nm else "",
                                   etype=str(g[1]), x=x, y=y, angle=ang, unit=unit))
                acc.append((x, y))
                r = math.radians(ang)
                acc.append((x + length * math.cos(r), y + length * math.sin(r)))
            elif g[0] in ("rectangle",):
                for k in ("start", "end"):
                    n = find(g, k)
                    if n:
                        acc.append((float(n[1]), float(n[2])))
            elif g[0] in ("polyline", "bezier"):
                p = find(g, "pts")
                if p:
                    acc += [(float(xy[1]), float(xy[2])) for xy in find_all(p, "xy")]
            elif g[0] == "circle":
                c, rr = find(g, "center"), value(g, "radius", 0)
                if c:
                    cx, cy, r_ = float(c[1]), float(c[2]), float(rr)
                    acc += [(cx - r_, cy - r_), (cx + r_, cy + r_)]
            elif g[0] == "arc":
                for k in ("start", "mid", "end"):
                    n = find(g, k)
                    if n:
                        acc.append((float(n[1]), float(n[2])))
    info = SymInfo(lib_id=lib_id, node=node, pins=pins, units=units)
    for u in range(1, units + 1):
        p = pts.get(0, []) + pts.get(u, [])
        if not p:
            p = [(-2.54, -2.54), (2.54, 2.54)]
        xs, ys = [q[0] for q in p], [q[1] for q in p]
        info.bbox[u] = (min(xs), min(ys), max(xs), max(ys))
    return info


def _box_symbol(c: Component) -> list:
    """A plain rectangular symbol with one pin per pad, for parts that have no library symbol."""
    pads = c.footprint.pad_numbers()
    names = {}
    for name, nums in c.part.pins.items():
        for n in nums:
            if name != n and n in pads and n not in names:
                names[n] = name
    left, right = pads[: (len(pads) + 1) // 2], pads[(len(pads) + 1) // 2:]
    h = max(len(left), len(right), 1) * GRID + GRID
    w = 10.16 if not names else max(10.16, round((max(len(v) for v in names.values()) * 1.6 + 4) / GRID) * GRID)
    top = round(h / 2 / GRID) * GRID
    sub_pins: list = []
    for i, n in enumerate(left):
        sub_pins.append(["pin", "passive", "line", ["at", -w / 2 - GRID, top - (i + 1) * GRID, 0], ["length", GRID],
                         ["name", QStr(names.get(n, n)), ["effects", ["font", ["size", 1.27, 1.27]]]],
                         ["number", QStr(n), ["effects", ["font", ["size", 1.27, 1.27]]]]])
    for i, n in enumerate(right):
        sub_pins.append(["pin", "passive", "line", ["at", w / 2 + GRID, top - (i + 1) * GRID, 180], ["length", GRID],
                         ["name", QStr(names.get(n, n)), ["effects", ["font", ["size", 1.27, 1.27]]]],
                         ["number", QStr(n), ["effects", ["font", ["size", 1.27, 1.27]]]]])
    sid = f"pcbsmith:{c.ref}"
    rect = ["rectangle", ["start", -w / 2, top], ["end", w / 2, top - h], ["stroke", ["width", 0.254], ["type", "default"]],
            ["fill", ["type", "background"]]]
    return ["symbol", QStr(sid), ["exclude_from_sim", "no"], ["in_bom", "yes"], ["on_board", "yes"],
            ["property", QStr("Reference"), QStr(c.part.prefix), ["at", 0, top + 1.27, 0], ["effects", ["font", ["size", 1.27, 1.27]]]],
            ["property", QStr("Value"), QStr(c.value), ["at", 0, top - h - 1.27, 0], ["effects", ["font", ["size", 1.27, 1.27]]]],
            ["symbol", QStr(f"{c.ref}_0_1"), rect],
            ["symbol", QStr(f"{c.ref}_1_1"), *sub_pins]]


def _pin_net(design: Design, c: Component, p: SymPin) -> str | None:
    """Net of a symbol pin: by pad number, or through the part's pin-name map (USB-C S1 vs SH, ...)."""
    net = design.net_of(c.ref, p.number)
    if net is None and p.name:
        pads = c.part.pins.get(normalize_pin_name(p.name)) or c.part.pins.get(p.name)
        if pads:
            net = next((design.net_of(c.ref, pd) for pd in pads if design.net_of(c.ref, pd)), None)
    return net


# --------------------------------------------------------------------- placement on the sheet

def _snap(v: float) -> float:
    return round(round(v / GRID) * GRID, 4)


def _label_angle(pin_angle: float) -> float:
    # pin angle points from the connection point into the body; the label extends the other way
    return {0: 180, 90: 270, 180: 0, 270: 90}.get(int(round(pin_angle)) % 360, 0)


def _justify(label_angle: float) -> list:
    return ["justify", "right", "bottom"] if label_angle in (180, 270) else ["justify", "left", "bottom"]


def _lib_field(node: list, name: str, x: float, y: float, fallback_y: float, text: str) -> list:
    """Instance field placed where the library symbol puts it (KiCad's own sensible defaults)."""
    for p in find_all(node, "property"):
        if str(p[1]) == name:
            at = find(p, "at")
            eff = copy.deepcopy(find(p, "effects")) or ["effects", ["font", ["size", 1.27, 1.27]]]
            for i in range(len(eff) - 1, 0, -1):          # never inherit a hidden flag for Reference/Value
                if isinstance(eff[i], list) and eff[i][0] == "hide":
                    del eff[i]
            if at is not None:
                ang = float(at[3]) if len(at) > 3 else 0.0
                return ["property", QStr(name), QStr(text), ["at", round(x + float(at[1]), 4),
                                                             round(y - float(at[2]), 4), ang], eff]
    return ["property", QStr(name), QStr(text), ["at", x, fallback_y, 0], ["effects", ["font", ["size", 1.27, 1.27]]]]


def _props(c: Component, x: float, y: float, top: float, bottom: float, sym_props: dict, node: list) -> list:
    hidden = ["effects", ["font", ["size", 1.27, 1.27]], ["hide", "yes"]]
    out = [
        _lib_field(node, "Reference", x, y, _snap(top - 2.54), c.ref),
        _lib_field(node, "Value", x, y, _snap(bottom + 2.54), c.value),
        ["property", QStr("Footprint"), QStr(c.footprint.lib_id), ["at", x, y, 0], hidden],
        ["property", QStr("Datasheet"), QStr(sym_props.get("Datasheet", "~") or "~"), ["at", x, y, 0], copy.deepcopy(hidden)],
        ["property", QStr("Description"), QStr(c.part.description or sym_props.get("Description", "")), ["at", x, y, 0],
         copy.deepcopy(hidden)],
    ]
    if c.part.lcsc:
        out.append(["property", QStr("LCSC"), QStr(c.part.lcsc), ["at", x, y, 0], copy.deepcopy(hidden)])
    return out


def write_schematic(design: Design, lib: KiCadLibrary, path: str | Path) -> dict:
    """Write ``path`` and return stats: symbols, labels, no_connects, generated box symbols."""
    path = Path(path)
    root = root_uuid(design)
    lib_symbols: dict[str, list] = {}
    infos: dict[str, SymInfo] = {}
    comps = sorted(design.components.values(), key=lambda c: (
        {"module": 0, "ic": 0, "sensor": 1, "regulator": 2, "connector": 3}.get(c.part.kind, 5),
        re.sub(r"\d+", "", c.ref), int(re.sub(r"\D", "", c.ref) or 0)))
    boxes = 0
    for c in comps:
        sid = schematic_symbol_id(c)
        node = None
        if sid:
            try:
                node = flatten_symbol(lib, sid)
            except (LibraryNotFound, ValueError):
                node = None
        if node is None:
            node = _box_symbol(c)
            sid = str(node[1])
            boxes += 1
        lib_symbols.setdefault(sid, node)
        infos[c.ref] = _sym_info(lib_symbols[sid], sid)

    # PWR_FLAG wherever a net feeds power inputs but nothing on it drives power (ERC semantics),
    # never on nets with an output pin (that would be an output-vs-power-output conflict)
    net_types: dict[str, set[str]] = {}
    for c in comps:
        for p in infos[c.ref].pins:
            net = _pin_net(design, c, p)
            if net:
                net_types.setdefault(net, set()).add(p.etype)
    power_nets = sorted(n for n, t in net_types.items()
                        if "power_in" in t and not t & {"power_out", "output"})
    flag_node = None
    try:
        flag_node = flatten_symbol(lib, "power:PWR_FLAG")
        lib_symbols["power:PWR_FLAG"] = flag_node
    except LibraryNotFound:
        power_nets = []

    # ---- layout: rows of cells, label room on both sides
    longest = max((len(n) for n in design.nets), default=4)
    label_room = longest * 1.3 + 4
    cells = []
    for c in comps:
        info = infos[c.ref]
        for u in range(1, info.units + 1):
            b = info.bbox[u]
            w = (b[2] - b[0]) + 2 * label_room
            h = (b[3] - b[1]) + 12
            cells.append((c, u, w, h))
    flags_w = 20.0
    total = sum(w * h for _, _, w, h in cells) + len(power_nets) * flags_w * 15
    margin = 15.0
    start = next((i for i, p in enumerate(PAPERS) if p[1] * p[2] * 0.45 > total), len(PAPERS) - 1)
    for paper in PAPERS[start:]:
        pw, ph = paper[1], paper[2]
        x, y, row_h = margin, margin + 5, 0.0
        placed: list[tuple[Component, int, float, float]] = []
        for c, u, w, h in cells:
            if x + w > pw - margin and x > margin:
                x, y, row_h = margin, y + row_h, 0.0
            b = infos[c.ref].bbox[u]
            ox = _snap(x + label_room - b[0])
            oy = _snap(y + 6 + b[3])                  # symbol +y up -> sheet y = oy - sy
            placed.append((c, u, ox, oy))
            x += w
            row_h = max(row_h, h)
        y_flags = y + row_h + 5
        if y_flags + 20 < ph - 40:                    # keep clear of the title block
            break

    items: list = []
    labels = ncs = 0
    for c, u, ox, oy in placed:
        info = infos[c.ref]
        b = info.bbox[u]
        sym_props = {str(p[1]): str(p[2]) for p in find_all(info.node, "property")}
        inst = ["symbol", ["lib_id", QStr(info.lib_id)], ["at", ox, oy, 0], ["unit", u],
                ["exclude_from_sim", "no"], ["in_bom", "no" if c.part.kind == "mechanical" else "yes"],
                ["on_board", "yes"], ["dnp", "yes" if c.part.dnp else "no"],
                ["uuid", QStr(symbol_uuid(design, c.ref, u))]]
        inst += _props(c, ox, oy, oy - b[3], oy - b[1], sym_props, info.node)
        unit_pins = [p for p in info.pins if p.unit in (0, u)]
        for p in unit_pins:
            inst.append(["pin", QStr(p.number), ["uuid", _uuid(f"{design.name}/{c.ref}/pin/{p.number}/{u}")]])
        inst.append(["instances", ["project", QStr(design.name),
                                    ["path", QStr("/" + root), ["reference", QStr(c.ref)], ["unit", u]]]])
        items.append(inst)
        for p in unit_pins:
            net = _pin_net(design, c, p)
            px, py = round(ox + p.x, 4), round(oy - p.y, 4)
            if net:
                ang = _label_angle(p.angle)
                items.append(["label", QStr(net), ["at", px, py, ang],
                              ["effects", ["font", ["size", 1.27, 1.27]], _justify(ang)],
                              ["uuid", _uuid(f"{design.name}/{c.ref}/{u}/{p.number}/label")]])
                labels += 1
            elif p.etype != "no_connect":
                items.append(["no_connect", ["at", px, py], ["uuid", _uuid(f"{design.name}/{c.ref}/{u}/{p.number}/nc")]])
                ncs += 1

    # ---- PWR_FLAGs on power nets (marks them as driven for ERC)
    if flag_node is not None:
        finfo = _sym_info(flag_node, "power:PWR_FLAG")
        fpin = finfo.pins[0]
        fx = margin + 10
        for i, net in enumerate(power_nets):
            ox, oy = _snap(fx), _snap(y_flags + 6)
            ref = f"#FLG{i + 1:02d}"
            items.append(["symbol", ["lib_id", QStr("power:PWR_FLAG")], ["at", ox, oy, 0], ["unit", 1],
                          ["exclude_from_sim", "no"], ["in_bom", "yes"], ["on_board", "yes"], ["dnp", "no"],
                          ["uuid", _uuid(f"{design.name}/flag/{net}")],
                          ["property", QStr("Reference"), QStr(ref), ["at", ox, oy - 3.81, 0],
                           ["effects", ["font", ["size", 1.27, 1.27]], ["hide", "yes"]]],
                          ["property", QStr("Value"), QStr("PWR_FLAG"), ["at", ox, oy - 3.81, 0],
                           ["effects", ["font", ["size", 1.27, 1.27]]]],
                          ["pin", QStr(fpin.number), ["uuid", _uuid(f"{design.name}/flag/{net}/pin")]],
                          ["instances", ["project", QStr(design.name),
                                         ["path", QStr("/" + root), ["reference", QStr(ref)], ["unit", 1]]]]])
            px, py = round(ox + fpin.x, 4), round(oy - fpin.y, 4)
            items.append(["label", QStr(net), ["at", px, py, 270], ["effects", ["font", ["size", 1.27, 1.27]],
                                                                       _justify(270)],
                          ["uuid", _uuid(f"{design.name}/flag/{net}/label")]])
            fx += flags_w

    tree = ["kicad_sch", ["version", FORMAT_VERSION], ["generator", QStr("pcbsmith")],
            ["generator_version", QStr(__version__)], ["uuid", QStr(root)], ["paper", QStr(paper[0])],
            ["title_block", ["title", QStr(design.name)], ["date", QStr(date.today().isoformat())], ["rev", QStr("1")],
             ["company", QStr("generated by pcbsmith")], ["comment", 1, QStr(design.description[:120])]],
            ["lib_symbols", *lib_symbols.values()], *items,
            ["sheet_instances", ["path", QStr("/"), ["page", QStr("1")]]], ["embedded_fonts", "no"]]
    path.write_text(dumps(tree) + "\n", encoding="utf-8")
    return {"symbols": len(placed), "labels": labels, "no_connects": ncs, "box_symbols": boxes,
            "paper": paper[0], "power_flags": len(power_nets)}
