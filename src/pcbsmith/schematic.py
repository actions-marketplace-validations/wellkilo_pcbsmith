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
from .spec import GROUND_NET_RE, Component, Design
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
    return ["justify", "right" if label_angle in (180, 270) else "left"]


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


SUPPLY_RE = re.compile(
    r"^(\+?\d+V\d*|\+?\d+V\d+|V\d+V\d*|VCC.*|VDD.*|AVDD|DVDD|VBUS|VIN|VSYS|VBAT|BAT\+?|VM|VMOT|V_.*|PWR.*|"
    r"\+?3V3|\+?5V|\+?12V|\+?24V|\+?1V8|\+?1V1|VREF)$", re.IGNORECASE)
ANCHOR_KINDS = {"ic", "module", "regulator", "connector", "sensor", "protection", "mechanical", "part"}
BLOCK_ORDER = {"connector": 0, "protection": 1, "regulator": 2, "module": 3, "ic": 3, "part": 4, "sensor": 5}
STUB = 2.54


@dataclass
class _Placed:
    comp: Component
    unit: int
    x: float
    y: float
    rot: int                      # 0 or 180 (2-pin parts are flipped to put ground at the bottom)


@dataclass
class _Block:
    title: str
    members: list[tuple[Component, int]]
    order: tuple = ()


def _is_anchor(c: Component) -> bool:
    npads = len(c.footprint.pad_numbers())
    if c.part.kind in ("resistor", "capacitor", "led", "diode", "crystal", "switch", "transistor"):
        return c.part.kind == "led" and npads > 4
    return c.part.kind in ANCHOR_KINDS or npads > 4


def _rot_pin(p: SymPin, rot: int) -> tuple[float, float, float]:
    if rot % 360 == 180:
        return -p.x, -p.y, (p.angle + 180) % 360
    return p.x, p.y, p.angle % 360


def _rot_box(b: tuple[float, float, float, float], rot: int):
    if rot % 360 == 180:
        return (-b[2], -b[3], -b[0], -b[1])
    return b


def _outward(angle: float) -> str:
    """Direction pointing away from the symbol body for a pin with this (y-up) angle."""
    return {0: "left", 90: "down", 180: "right", 270: "up"}.get(int(round(angle)) % 360, "left")


GND_ROT = {"down": 0, "right": 90, "up": 180, "left": 270}
VCC_ROT = {"up": 0, "left": 90, "down": 180, "right": 270}


def _make_blocks(design: Design, comps: list[Component], infos: dict, psym_nets: set[str]) -> list[_Block]:
    by_ref = {c.ref: c for c in comps}
    explicit: dict[str, list[str]] = {}
    for c in comps:
        if c.hint.block:
            explicit.setdefault(c.hint.block, []).append(c.ref)
    owner: dict[str, str] = {}               # ref -> anchor ref (or "block:<name>")
    for name, refs in explicit.items():
        for r in refs:
            owner[r] = f"block:{name}"
    anchors = [c for c in comps if _is_anchor(c) and c.ref not in owner]
    anchor_refs = {c.ref for c in anchors}
    nets_of: dict[str, set[str]] = {c.ref: set() for c in comps}
    refs_on: dict[str, set[str]] = {}
    for net in design.nets.values():
        for r, _ in net.pins:
            if r in nets_of:
                nets_of[r].add(net.name)
                refs_on.setdefault(net.name, set()).add(r)
    sats = [c for c in comps if c.ref not in anchor_refs and c.ref not in owner]
    for c in sats:                           # 1. near: hints
        tgt = c.hint.near.split(".")[0] if c.hint.near else None
        if tgt in anchor_refs:
            owner[c.ref] = tgt
    for _ in range(len(sats) + 1):           # 2. signal nets to anchors, then to already-owned satellites
        changed = False
        for c in sats:
            if c.ref in owner:
                continue
            votes: dict[str, int] = {}
            for n in nets_of[c.ref]:
                if n in psym_nets:
                    continue
                for r in refs_on.get(n, ()):
                    if r == c.ref:
                        continue
                    tgt = r if r in anchor_refs else owner.get(r)
                    if tgt:
                        votes[tgt] = votes.get(tgt, 0) + (2 if r in anchor_refs else 1)
            if votes:
                owner[c.ref] = max(sorted(votes), key=lambda k: votes[k])
                changed = True
        if not changed:
            break
    for c in sats:                           # 3. supply nets (decoupling caps without hints)
        if c.ref in owner:
            continue
        votes = {}
        for n in nets_of[c.ref]:
            if n in psym_nets and not GROUND_NET_RE.match(n):
                for r in refs_on.get(n, ()):
                    if r in anchor_refs:
                        votes[r] = votes.get(r, 0) + 1
        if votes:
            owner[c.ref] = max(sorted(votes), key=lambda k: votes[k])
    blocks: list[_Block] = []

    def units(c):
        return [(c, u) for u in range(1, infos[c.ref].units + 1)]

    for a in anchors:
        members = units(a) + [m for c in comps if owner.get(c.ref) == a.ref for m in units(c)]
        title = f"{a.ref} · {a.value}"
        if a.part.kind == "mechanical":
            continue
        blocks.append(_Block(title, members, (BLOCK_ORDER.get(a.part.kind, 4), _ref_key(a.ref))))
    for name, refs in explicit.items():
        members = [m for r in refs for m in units(by_ref[r])]
        blocks.append(_Block(name, members, (-1, name)))
    rest = [c for c in comps if c.ref not in anchor_refs and c.ref not in owner]
    mech = [c for c in comps if c.part.kind == "mechanical" and c.ref in anchor_refs]
    if rest:
        blocks.append(_Block("Other parts", [m for c in rest for m in units(c)], (8, "")))
    if mech:
        blocks.append(_Block("Mechanical", [m for c in mech for m in units(c)], (9, "")))
    blocks.sort(key=lambda b: b.order)
    return blocks


def _ref_key(ref: str):
    m = re.match(r"([A-Za-z]+)(\d+)", ref)
    return (m.group(1), int(m.group(2))) if m else (ref, 0)


def write_schematic(design: Design, lib: KiCadLibrary, path: str | Path) -> dict:
    """Write ``path`` and return stats: symbols, labels, power symbols, no_connects, blocks."""
    path = Path(path)
    root = root_uuid(design)
    lib_symbols: dict[str, list] = {}
    infos: dict[str, SymInfo] = {}
    comps = sorted(design.components.values(), key=lambda c: _ref_key(c.ref))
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

    # nets drawn as power symbols: ground and supply rails, unless something on them is a plain output
    net_types: dict[str, set[str]] = {}
    for c in comps:
        for p in infos[c.ref].pins:
            net = _pin_net(design, c, p)
            if net:
                net_types.setdefault(net, set()).add(p.etype)
    psym_nets = {n.name for n in design.nets.values()
                 if (n.is_ground or SUPPLY_RE.match(n.name)) and "output" not in net_types.get(n.name, set())}
    power_syms: dict[str, str] = {}
    for sid in ("power:GND", "power:VCC", "power:PWR_FLAG"):
        try:
            lib_symbols[sid] = flatten_symbol(lib, sid)
            power_syms[sid] = sid
        except LibraryNotFound:
            pass
    if "power:GND" not in power_syms or "power:VCC" not in power_syms:
        psym_nets = set()
    flags = sorted(n for n in set(net_types) | psym_nets
                   if ("power_in" in net_types.get(n, set()) or n in psym_nets)
                   and not net_types.get(n, set()) & {"power_out", "output"})
    if "power:PWR_FLAG" not in power_syms:
        flags = []

    # ------------------------------------------------------------- blocks and their internal layout
    blocks = _make_blocks(design, comps, infos, psym_nets)
    longest = max((len(n) for n in design.nets), default=4)
    label_room = longest * 1.25 + 3.5

    def orient(c: Component, u: int) -> int:
        info = infos[c.ref]
        pins = [p for p in info.pins if p.unit in (0, u)]
        if len(pins) != 2 or _is_anchor(c):
            return 0
        top = max(pins, key=lambda p: p.y)
        bottom = min(pins, key=lambda p: p.y)
        if abs(top.y - bottom.y) < 1e-6:
            return 0
        tn, bn = _pin_net(design, c, top), _pin_net(design, c, bottom)
        if (tn and GROUND_NET_RE.match(tn)) or (bn and bn in psym_nets and not GROUND_NET_RE.match(bn)):
            return 180
        return 0

    def cell(c: Component, u: int, rot: int):
        b = _rot_box(infos[c.ref].bbox[u], rot)
        w = (b[2] - b[0]) + 2 * label_room
        h = (b[3] - b[1]) + 2 * 7.0
        return b, w, h

    laid: list[tuple[_Block, list[tuple[Component, int, int, float, float]], float, float]] = []
    for blk in blocks:
        items, x, y, row_h, bw = [], 0.0, 0.0, 0.0, 0.0
        anchor_first = blk.members and _is_anchor(blk.members[0][0]) and blk.title != "Other parts"
        mem = list(blk.members)
        ax_w = 0.0
        if anchor_first:
            c, u = mem.pop(0)
            b, w, h = cell(c, u, 0)
            items.append((c, u, 0, 0.0 - b[0] + label_room, 7.0 + b[3]))
            ax_w, row_h = w, h
            x = ax_w
        # small groups in three columns; big ones (a keyboard matrix) roughly landscape
        cols = max(1, len(mem)) if len(mem) <= 4 else 3 if len(mem) <= 12 else math.ceil(math.sqrt(len(mem)) * 1.4)
        col_x0 = x
        gx, gy, g_row_h, n_in_row = col_x0, 0.0, 0.0, 0
        for c, u in mem:
            rot = orient(c, u)
            b, w, h = cell(c, u, rot)
            if n_in_row >= cols:
                gx, gy, n_in_row = col_x0, gy + g_row_h, 0
                g_row_h = 0.0
            items.append((c, u, rot, gx - b[0] + label_room, gy + 7.0 + b[3]))
            gx += w
            g_row_h = max(g_row_h, h)
            n_in_row += 1
            bw = max(bw, gx)
        bh = max(row_h, gy + g_row_h)
        bw = max(bw, ax_w)
        laid.append((blk, items, bw, bh))

    # ------------------------------------------------------------- pack blocks on the sheet
    margin, title_h, pad = 15.0, 7.0, 4.0
    flag_area_h = 22.0 if flags else 0.0
    placed: list[_Placed] = []
    rects: list[tuple[str, float, float, float, float]] = []
    paper = PAPERS[-1]
    for paper in PAPERS:
        pw, ph = paper[1], paper[2]
        placed, rects = [], []
        x, y, row_h, ok = margin, margin, 0.0, True
        for blk, items, bw, bh in laid:
            W, H = bw + 2 * pad, bh + 2 * pad + title_h
            if x + W > pw - margin and x > margin:
                x, y, row_h = margin, y + row_h + 6.0, 0.0
            if x + W > pw - margin:
                ok = False
            ox, oy = x + pad, y + pad + title_h
            for c, u, rot, ix, iy in items:
                placed.append(_Placed(c, u, _snap(ox + ix), _snap(oy + iy), rot))
            rects.append((blk.title, x, y, x + W, y + H))
            x += W + 6.0
            row_h = max(row_h, H)
        bottom = y + row_h + flag_area_h
        if ok and bottom < ph - 40:
            break

    # ------------------------------------------------------------- emit
    items: list = []
    stats = {"symbols": 0, "labels": 0, "power_symbols": 0, "no_connects": 0}
    footprint_fields = {}
    pwr_n = 0

    def power_symbol(net: str, x: float, y: float, direction: str, seed: str):
        nonlocal pwr_n
        pwr_n += 1
        ground = bool(GROUND_NET_RE.match(net))
        sid = "power:GND" if ground else "power:VCC"
        rot = (GND_ROT if ground else VCC_ROT)[direction]
        vy = -3.81 if ground else 3.556
        vx, vyy = rotate_pt(0.0, vy, rot)
        ref = f"#PWR{pwr_n:03d}"
        items.append(["symbol", ["lib_id", QStr(sid)], ["at", x, y, rot], ["unit", 1],
                      ["exclude_from_sim", "no"], ["in_bom", "yes"], ["on_board", "yes"], ["dnp", "no"],
                      ["uuid", _uuid(f"{design.name}/pwr/{seed}")],
                      ["property", QStr("Reference"), QStr(ref), ["at", x, y, 0],
                       ["effects", ["font", ["size", 1.27, 1.27]], ["hide", "yes"]]],
                      ["property", QStr("Value"), QStr(net), ["at", round(x + vx, 4), round(y - vyy, 4), 0],
                       ["effects", ["font", ["size", 1.27, 1.27]]]],
                      ["pin", QStr("1"), ["uuid", _uuid(f"{design.name}/pwr/{seed}/pin")]],
                      ["instances", ["project", QStr(design.name),
                                     ["path", QStr("/" + root), ["reference", QStr(ref)], ["unit", 1]]]]])
        stats["power_symbols"] += 1

    for pl in placed:
        c, u, ox, oy, rot = pl.comp, pl.unit, pl.x, pl.y, pl.rot
        info = infos[c.ref]
        b = _rot_box(info.bbox[u], rot)
        sym_props = {str(pp[1]): str(pp[2]) for pp in find_all(info.node, "property")}
        inst = ["symbol", ["lib_id", QStr(info.lib_id)], ["at", ox, oy, rot], ["unit", u],
                ["exclude_from_sim", "no"], ["in_bom", "no" if c.part.kind in ("mechanical", "testpoint") else "yes"],
                ["on_board", "yes"], ["dnp", "no"],   # pcbsmith `dnp` = not assembled by JLCPCB, still fitted
                ["uuid", QStr(symbol_uuid(design, c.ref, u))]]
        fields = _props(c, ox, oy, oy - b[3], oy - b[1], sym_props, info.node)
        if rot:
            for fld in fields[:2]:
                at = find(fld, "at")
                dx, dy = float(at[1]) - ox, oy - float(at[2])
                rx, ry = rotate_pt(dx, dy, rot)
                at[1], at[2] = round(ox + rx, 4), round(oy - ry, 4)
        footprint_fields[c.ref] = {str(f[1]): str(f[2]) for f in fields if f[1] in ("Description", "Datasheet")}
        inst += fields
        unit_pins = [p for p in info.pins if p.unit in (0, u)]
        for p in unit_pins:
            inst.append(["pin", QStr(p.number), ["uuid", _uuid(f"{design.name}/{c.ref}/pin/{p.number}/{u}")]])
        inst.append(["instances", ["project", QStr(design.name),
                                    ["path", QStr("/" + root), ["reference", QStr(c.ref)], ["unit", u]]]])
        items.append(inst)
        stats["symbols"] += 1
        for p in unit_pins:
            net = _pin_net(design, c, p)
            px_, py_, pang = _rot_pin(p, rot)
            px, py = round(ox + px_, 4), round(oy - py_, 4)
            if net and net in psym_nets:
                power_symbol(net, px, py, _outward(pang), f"{c.ref}/{u}/{p.number}")
            elif net:
                ang = _label_angle(pang)
                # Local labels acquire a sheet prefix (/SDA), unlike the flat PCB net names.
                items.append(["global_label", QStr(net), ["shape", "passive"], ["at", px, py, ang],
                              ["effects", ["font", ["size", 1.27, 1.27]], _justify(ang)],
                              ["uuid", _uuid(f"{design.name}/{c.ref}/{u}/{p.number}/label")]])
                stats["labels"] += 1
            elif p.etype != "no_connect":
                items.append(["no_connect", ["at", px, py], ["uuid", _uuid(f"{design.name}/{c.ref}/{u}/{p.number}/nc")]])
                stats["no_connects"] += 1

    for title, x0, y0, x1, y1 in rects:
        items.append(["rectangle", ["start", round(x0, 3), round(y0, 3)], ["end", round(x1, 3), round(y1, 3)],
                      ["stroke", ["width", 0.2], ["type", "dash"]], ["fill", ["type", "none"]],
                      ["uuid", _uuid(f"{design.name}/block/{title}")]])
        items.append(["text", QStr(title), ["exclude_from_sim", "no"], ["at", round(x0 + 2.5, 3), round(y0 + 5.0, 3), 0],
                      ["effects", ["font", ["size", 1.8, 1.8], ["thickness", 0.3], ["bold", "yes"]],
                       ["justify", "left", "bottom"]],
                      ["uuid", _uuid(f"{design.name}/block/{title}/title")]])

    # PWR_FLAGs: one per undriven power net, in a row under the blocks
    if flags:
        fy = _snap(max((r[4] for r in rects), default=margin) + 14)
        fx = margin + 8
        for i, net in enumerate(flags):
            ox, oy = _snap(fx), fy
            ref = f"#FLG{i + 1:02d}"
            items.append(["symbol", ["lib_id", QStr("power:PWR_FLAG")], ["at", ox, oy, 0], ["unit", 1],
                          ["exclude_from_sim", "no"], ["in_bom", "yes"], ["on_board", "yes"], ["dnp", "no"],
                          ["uuid", _uuid(f"{design.name}/flag/{net}")],
                          ["property", QStr("Reference"), QStr(ref), ["at", ox, oy - 3.81, 0],
                           ["effects", ["font", ["size", 1.27, 1.27]], ["hide", "yes"]]],
                          ["property", QStr("Value"), QStr("PWR_FLAG"), ["at", ox, oy - 3.81, 0],
                           ["effects", ["font", ["size", 1.27, 1.27]]]],
                          ["pin", QStr("1"), ["uuid", _uuid(f"{design.name}/flag/{net}/pin")]],
                          ["instances", ["project", QStr(design.name),
                                         ["path", QStr("/" + root), ["reference", QStr(ref)], ["unit", 1]]]]])
            if net in psym_nets:
                power_symbol(net, ox, oy, "down", f"flag/{net}")
            else:
                items.append(["global_label", QStr(net), ["shape", "passive"], ["at", ox, oy, 270],
                              ["effects", ["font", ["size", 1.27, 1.27]], _justify(270)],
                              ["uuid", _uuid(f"{design.name}/flag/{net}/label")]])
            fx += 16 + len(net) * 1.0

    tree = ["kicad_sch", ["version", FORMAT_VERSION], ["generator", QStr("pcbsmith")],
            ["generator_version", QStr(__version__)], ["uuid", QStr(root)], ["paper", QStr(paper[0])],
            ["title_block", ["title", QStr(design.name)], ["date", QStr(date.today().isoformat())], ["rev", QStr("1")],
             ["company", QStr("generated by pcbsmith")], ["comment", 1, QStr(design.description[:120])]],
            ["lib_symbols", *lib_symbols.values()], *items,
            ["sheet_instances", ["path", QStr("/"), ["page", QStr("1")]]], ["embedded_fonts", "no"]]
    path.write_text(dumps(tree) + "\n", encoding="utf-8")
    return {**stats, "footprint_fields": footprint_fields, "box_symbols": boxes, "paper": paper[0], "power_flags": len(flags), "blocks": len(rects)}


def rotate_pt(x: float, y: float, deg: int) -> tuple[float, float]:
    """Rotate a y-up point counter-clockwise by a multiple of 90 degrees."""
    d = deg % 360
    if d == 90:
        return -y, x
    if d == 180:
        return -x, -y
    if d == 270:
        return y, -x
    return x, y
