"""Write KiCad board (.kicad_pcb) and project (.kicad_pro) files.

The writer targets KiCad 10 (format 20260206, nets referenced by name) and can
also emit the KiCad 9 flavour (format 20241229, numbered nets) for older installs.
Footprints are copied from the library and transformed the way KiCad stores
them on a board: pad and text angles are absolute, graphics stay local.
"""

from __future__ import annotations

import copy
import json
import uuid
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .geometry import to_board
from .sexpr import QStr, dumps, find, find_all, value
from .spec import Component, Design
from .version import __version__

__all__ = ["Track", "Via", "BoardWriter", "ORIGIN", "write_project", "board_to_kicad", "kicad_to_board"]

ORIGIN = (100.0, 100.0)          # board top-left corner in KiCad page coordinates (mm)
ORDER_MARK = "JLCJLCJLCJLC"      # JLCPCB prints its order number over this text ("Specify Position")
FORMAT_VERSION = {10: 20260206, 9: 20241229}

LAYERS_2 = [
    (0, "F.Cu", "signal"), (2, "B.Cu", "signal"),
    (9, "F.Adhes", "user", "F.Adhesive"), (11, "B.Adhes", "user", "B.Adhesive"),
    (13, "F.Paste", "user"), (15, "B.Paste", "user"),
    (5, "F.SilkS", "user", "F.Silkscreen"), (7, "B.SilkS", "user", "B.Silkscreen"),
    (1, "F.Mask", "user"), (3, "B.Mask", "user"),
    (17, "Dwgs.User", "user", "User.Drawings"), (19, "Cmts.User", "user", "User.Comments"),
    (21, "Eco1.User", "user", "User.Eco1"), (23, "Eco2.User", "user", "User.Eco2"),
    (25, "Edge.Cuts", "user"), (27, "Margin", "user"),
    (31, "F.CrtYd", "user", "F.Courtyard"), (29, "B.CrtYd", "user", "B.Courtyard"),
    (35, "F.Fab", "user"), (33, "B.Fab", "user"),
]
# inner copper layers (KiCad numbering): "power" = solid plane (no tracks), "mixed" = tracks + pour
LAYERS_INNER = [(4, "In1.Cu"), (6, "In2.Cu"), (8, "In3.Cu"), (10, "In4.Cu")]

# JLCPCB's default 1.6 mm stackups: 1 oz outer, 0.5 oz inner copper
STACKUP_4 = [   # JLC04161H-7628
    ("F.Cu", "copper", 0.035), ("dielectric 1", "prepreg", 0.2104, 4.4), ("In1.Cu", "copper", 0.0152),
    ("dielectric 2", "core", 1.065, 4.6), ("In2.Cu", "copper", 0.0152), ("dielectric 3", "prepreg", 0.2104, 4.4),
    ("B.Cu", "copper", 0.035),
]
STACKUP_6 = [   # JLC06161H-2116
    ("F.Cu", "copper", 0.035), ("dielectric 1", "prepreg", 0.2234, 4.137), ("In1.Cu", "copper", 0.0152),
    ("dielectric 2", "core", 0.3, 4.6), ("In2.Cu", "copper", 0.0152), ("dielectric 3", "prepreg", 0.4168, 4.4),
    ("In3.Cu", "copper", 0.0152), ("dielectric 4", "core", 0.3, 4.6), ("In4.Cu", "copper", 0.0152),
    ("dielectric 5", "prepreg", 0.2234, 4.137), ("B.Cu", "copper", 0.035),
]
STACKUPS = {4: ("JLC04161H-7628", STACKUP_4), 6: ("JLC06161H-2116", STACKUP_6)}
GRAPHIC_POINTS = ("start", "end", "mid", "center", "xy")


# solder mask colours JLCPCB offers (RGBA, for the 3-D renders) and the silkscreen that goes with them
MASK_COLORS = {"green": "#0D5C34E6", "black": "#151515F2", "blue": "#123A8AE6", "red": "#A0181CE6",
               "purple": "#4A2270E6", "yellow": "#D9AE00E6", "white": "#F2F2F0F2"}
MASK_COLOR = MASK_COLORS["green"]


def flip_layer(name: str) -> str:
    """F.* <-> B.* (copper, silk, mask, paste, fab, courtyard, adhesive); other layers unchanged."""
    if name.startswith("F."):
        return "B." + name[2:]
    if name.startswith("B."):
        return "F." + name[2:]
    return name


def _mirror_y(node: list):
    """Negate the y of every point (start/end/mid/center/xy) inside a graphic, recursively."""
    for e in node:
        if isinstance(e, list) and e:
            if e[0] in GRAPHIC_POINTS and len(e) >= 3 and not isinstance(e[2], list):
                e[2] = _r(-float(e[2]))
            else:
                _mirror_y(e)


def _flip_layers(node: list):
    for e in node:
        if isinstance(e, list) and e and e[0] in ("layer", "layers"):
            for i in range(1, len(e)):
                if not isinstance(e[i], list):
                    e[i] = QStr(flip_layer(str(e[i])))


@dataclass
class Track:
    net: str
    layer: str
    width: float
    points: list[tuple[float, float]]          # board-local mm


@dataclass
class Via:
    net: str
    x: float
    y: float
    diameter: float
    drill: float
    layers: tuple[str, str] = ("F.Cu", "B.Cu")    # first and last copper layer it connects

    def kind(self, copper: list[str]) -> str:
        """through | micro (adjacent layers, one of them outer) | blind (outer to inner) | buried."""
        a, b = sorted((copper.index(self.layers[0]), copper.index(self.layers[1])))
        if a == 0 and b == len(copper) - 1:
            return "through"
        if b - a == 1 and (a == 0 or b == len(copper) - 1):
            return "micro"
        return "blind" if a == 0 or b == len(copper) - 1 else "buried"


def board_to_kicad(x: float, y: float) -> tuple[float, float]:
    return round(ORIGIN[0] + x, 6), round(ORIGIN[1] + y, 6)


def kicad_to_board(x: float, y: float) -> tuple[float, float]:
    return x - ORIGIN[0], y - ORIGIN[1]


def _uuid(seed: str) -> QStr:
    return QStr(str(uuid.uuid5(uuid.NAMESPACE_URL, "pcbsmith:" + seed)))


def _r(v: float) -> float:
    return round(v, 6)


@dataclass
class BoardWriter:
    design: Design
    kicad_major: int = 10
    tracks: list[Track] = field(default_factory=list)
    vias: list[Via] = field(default_factory=list)
    zones: bool = True
    schematic: bool = False          # link footprints to the generated schematic's symbols
    footprint_fields: dict[str, dict[str, str]] = field(default_factory=dict)

    # Singleton net names belong only to the saved PCB, never to the router or pours.
    nc_nets: dict[tuple[str, str], str] = field(default_factory=dict)

    def __post_init__(self):
        self.nc_nets = {key: n for key, n in self.nc_nets.items()
                        if n not in self.design.nets and not self.design.net_of(*key)}
        names = set(self.design.nets).union(self.nc_nets.values())
        self.net_index = {name: i + 1 for i, name in enumerate(sorted(names))}
        self.notes: list[str] = []
        self._enlarged: dict[str, int] = {}
        self._dropped: dict[tuple[str, str], int] = {}
        from .silk import layout_board_text, layout_pin_labels, layout_references
        placed = all(c.placed for c in self.design.components.values())
        # connector pin labels first (their room was reserved during placement), then references
        self.pin_labels = layout_pin_labels(self.design) if placed else []
        self.silk = layout_references(self.design, avoid=self.pin_labels) if placed else {}
        self.board_text = layout_board_text(self.design, self.silk, self.pin_labels) if placed else None
        if self.design.board.text and placed and self.board_text is None:
            self.notes.append(f"board.text {self.design.board.text!r}: no free spot on the top silkscreen")
        side = self.design.board.order_number
        self.order_mark = layout_board_text(self.design, self.silk, self.pin_labels, text=ORDER_MARK,
                                            bottom=side == "bottom", avoid=(self.board_text,)) \
            if placed and side else None
        if side and placed and self.order_mark is None:
            self.notes.append(f"board.order_number: no free spot for {ORDER_MARK} on the {side} silkscreen "
                              f"(JLCPCB will print the order number where it finds room)")

    # ------------------------------------------------------------------ nets
    def _net_node(self, name: str | None) -> list | None:
        if not name:
            return None
        if self.kicad_major >= 10:
            return ["net", QStr(name)]
        return ["net", self.net_index[name], QStr(name)]

    def _net_ref(self, name: str) -> list:
        # segments / vias: KiCad 9 stores only the number
        if self.kicad_major >= 10:
            return ["net", QStr(name)]
        return ["net", self.net_index[name]]

    # ------------------------------------------------------------------ footprint
    def footprint_node(self, c: Component) -> list:
        src = copy.deepcopy(c.footprint.node)
        seed = f"{self.design.name}/{c.ref}"
        x, y = board_to_kicad(c.x, c.y)
        rot = c.rot % 360
        back = c.bottom
        copper = self.design.copper_layers
        out: list = ["footprint", QStr(c.footprint.lib_id)]
        counter = 0

        def new_uuid() -> QStr:
            nonlocal counter
            counter += 1
            return _uuid(f"{seed}/{counter}")

        def fix_uuid(node: list):
            for e in node:
                if isinstance(e, list) and e and e[0] == "uuid":
                    e[1] = new_uuid()

        def add_angle(node: list, move: bool = True):
            """Library-local (at x y angle) -> board file form: the angle becomes absolute; on the back
            side the footprint is mirrored (local y negated, local angles reversed)."""
            at = find(node, "at")
            if at is None:
                return
            base = float(at[3]) if len(at) > 3 else 0.0
            ang = ((rot - base) if back else (base + rot)) % 360
            if back and move:
                at[2] = _r(-float(at[2]))
            del at[3:]
            if ang:
                at.append(_r(ang))

        def to_back(node: list):
            """Mirror a footprint item to the bottom side (layers swapped, y negated, text mirrored)."""
            if not back:
                return
            _flip_layers(node)
            if node[0] in ("property", "fp_text"):
                eff = find(node, "effects")
                if eff is not None:
                    just = find(eff, "justify")
                    if just is None:
                        eff.append(["justify", "mirror"])
                    elif "mirror" not in [str(v) for v in just[1:]]:
                        just.append("mirror")
            elif node[0] == "pad":
                drill = find(node, "drill")
                off = find(drill, "offset") if drill else None
                if off is not None and len(off) > 2:
                    off[2] = _r(-float(off[2]))
                delta = find(node, "rect_delta")
                if delta is not None and len(delta) > 2:
                    delta[1] = _r(-float(delta[1]))
                cham = find(node, "chamfer")
                if cham is not None:
                    swap = {"top_left": "bottom_left", "bottom_left": "top_left",
                            "top_right": "bottom_right", "bottom_right": "top_right"}
                    cham[1:] = [swap.get(str(v), v) for v in cham[1:]]
                prims = find(node, "primitives")
                if prims is not None:
                    _mirror_y(prims)
            elif node[0] != "zone":
                _mirror_y(node)

        def place_zone(node: list) -> bool:
            """Footprint zones are stored in board coordinates (graphics and pads stay local). Returns
            False when the zone is only on copper layers this board does not have."""
            def walk(n: list):
                for e in n:
                    if isinstance(e, list) and e:
                        if e[0] == "xy" and len(e) >= 3:
                            bx, by = to_board(float(e[1]), float(e[2]), c.x, c.y, rot, back)
                            e[1], e[2] = board_to_kicad(bx, by)
                        elif e[0] in ("polygon", "pts"):
                            walk(e)
            walk(node)
            lay = find(node, "layers") or find(node, "layer")
            if lay is None:
                return True
            names = [str(v) for v in lay[1:] if not isinstance(v, list)]
            if any(n in ("*.Cu", "F&B.Cu") for n in names):
                keep = list(copper)
            else:
                keep = [n for n in names if n in copper or not n.endswith(".Cu")]
            if not keep:
                return False
            lay[:] = [lay[0]] + [QStr(n) for n in keep]
            return True

        fields = dict(self.footprint_fields.get(c.ref, {}))
        if c.part.lcsc:
            fields["LCSC"] = c.part.lcsc
        placed_header = False
        for child in src[2:]:
            if not isinstance(child, list) or not child:
                continue
            head = child[0]
            if head in ("version", "generator", "generator_version", "uuid", "at"):
                continue
            if head == "layer" and not placed_header:
                out.append(["layer", QStr("B.Cu" if back else "F.Cu")])
                out.append(["uuid", _uuid(seed)])
                out.append(["at", x, y] + ([_r(rot)] if rot else []))
                placed_header = True
                continue
            if head == "property":
                name = str(child[1]) if len(child) > 1 else ""
                laid_out = False
                if name == "Reference":
                    child[2] = QStr(c.ref)
                    if c.part.kind == "testpoint":                 # its net name is printed instead
                        if find(child, "hide") is None:
                            child.insert(3, ["hide", "yes"])
                    else:
                        self._tidy_reference(c, child)
                        lab = self.silk.get(c.ref)
                        laid_out = lab is not None and not lab.hidden   # angle already absolute (horizontal)
                elif name == "Value":
                    child[2] = QStr(c.value)
                    if c.part.kind == "testpoint":   # the net it probes, on the silkscreen where silk.py found room
                        lay = find(child, "layer")
                        if lay is not None:
                            lay[1] = QStr("F.SilkS")
                        child[:] = [e for e in child if not (isinstance(e, list) and e and e[0] == "hide")]
                        self._tidy_reference(c, child)
                        lab = self.silk.get(c.ref)
                        laid_out = lab is not None and not lab.hidden
                elif name in fields or name == "LCSC":
                    child[2] = QStr(fields.pop(name, ""))
                if not laid_out:
                    add_angle(child)
                to_back(child)
                fix_uuid(child)
            elif (head == "fp_poly" and c.hint.edge and c.footprint.lib_id == "RF_Module:ESP32-C3-WROOM-02"
                  and value(child, "layer") == "F.SilkS"):
                # With the antenna overhanging, keep the pin-1 triangle beside
                # the land, clear of both its mask opening and the routed edge.
                points = find_all(find(child, "pts") or [], "xy")
                if points and min(float(pt[2]) for pt in points) < -7.0:
                    for pt in points:
                        pt[1], pt[2] = _r(float(pt[1]) - 1.0), _r(float(pt[2]) + 0.5)
                to_back(child)
                fix_uuid(child)
            elif head == "fp_line" and not self._clip_edge_silk(c, child):
                continue
            elif head == "fp_text":
                add_angle(child)
                to_back(child)
                fix_uuid(child)
            elif head == "pad":
                add_angle(child)
                to_back(child)
                if self._fab_safe_drill(c, child):
                    continue                               # a thermal via the fab cannot drill
                for i in range(len(child) - 1, -1, -1):
                    e = child[i]
                    if isinstance(e, list) and e and e[0] in ("net", "uuid"):
                        del child[i]
                net = self.design.net_of(c.ref, str(child[1])) if child[1] else None
                if child[1] and not net and child[2] != "np_thru_hole":
                    net = self.nc_nets.get((c.ref, str(child[1])))
                node = self._net_node(net)
                if node:
                    child.append(node)
                child.append(["uuid", new_uuid()])
            elif head == "zone":
                if not place_zone(child):
                    continue
                to_back(child)
                fix_uuid(child)
            elif head == "model" and c.part.model:
                if not c.part.model.startswith("lib:"):
                    continue                               # replaced by the pcbsmith model below
                path = str(child[1])                       # another model from the KiCad library
                cut = path.find("3DMODEL_DIR}/")
                base = path[:cut + len("3DMODEL_DIR}/")] if cut >= 0 else "${KICAD10_3DMODEL_DIR}/"
                child[1] = QStr(base + c.part.model[4:])
            else:
                to_back(child)
                fix_uuid(child)
            out.append(child)
        if not placed_header:
            out.insert(2, ["at", x, y] + ([_r(rot)] if rot else []))
            out.insert(2, ["layer", QStr("B.Cu" if back else "F.Cu")])
        if c.part.model and not c.part.model.startswith("lib:"):
            from .models import model_path
            out.append(["model", QStr(model_path(c.part.model)), ["offset", ["xyz", 0, 0, 0]],
                        ["scale", ["xyz", 1, 1, 1]], ["rotate", ["xyz", 0, 0, 0]]])
        for name, text in fields.items():
            if not text or text == "~":
                continue
            fab = ["effects", ["font", ["size", 1, 1], ["thickness", 0.15]]] + ([["justify", "mirror"]] if back else [])
            prop = ["property", QStr(name), QStr(text), ["at", 0, 0, _r(rot)] if rot else ["at", 0, 0],
                    ["layer", QStr("B.Fab" if back else "F.Fab")], ["hide", "yes"], ["uuid", new_uuid()], fab]
            # insert after the last existing property to keep KiCad's ordering
            idx = max((i for i, e in enumerate(out) if isinstance(e, list) and e and e[0] == "property"), default=4)
            out.insert(idx + 1, prop)
        if self.schematic:
            from .schematic import symbol_uuid
            idx = max((i for i, e in enumerate(out) if isinstance(e, list) and e and e[0] == "property"), default=4)
            out[idx + 1:idx + 1] = [["path", QStr("/" + symbol_uuid(self.design, c.ref, 1))],
                                    ["sheetname", QStr("/")], ["sheetfile", QStr(f"{self.design.name}.kicad_sch")]]
        return out

    def _tidy_reference(self, c: Component, prop: list):
        """Place the reference where silk.py found room (horizontal, off the pads), or hide it."""
        def hide():
            if find(prop, "hide") is None:
                prop.insert(3, ["hide", "yes"])

        if c.part.kind == "mechanical":
            hide()
            return
        label = self.silk.get(c.ref)
        size = label.size if label else (0.8 if min(c.footprint.courtyard[2] - c.footprint.courtyard[0],
                                                     c.footprint.courtyard[3] - c.footprint.courtyard[1]) < 3.2 else 1.0)
        eff = find(prop, "effects")
        font = find(eff, "font") if eff else None
        if font is not None:
            for i in range(len(font) - 1, 0, -1):
                if isinstance(font[i], list) and font[i][0] in ("size", "thickness"):
                    del font[i]
            font.insert(1, ["thickness", 0.15])
            font.insert(1, ["size", size, size])
        if label is None:
            return
        if label.hidden:
            hide()
            return
        at = find(prop, "at")
        if at is not None:
            at[1:] = [label.local_x, label.local_y, label.angle]
        if eff is not None:   # centred text so the computed box is where KiCad draws it
            for i in range(len(eff) - 1, 0, -1):
                if isinstance(eff[i], list) and eff[i][0] == "justify":
                    del eff[i]

    def _clip_edge_silk(self, c: Component, line: list) -> bool:
        """Trim only silkscreen strokes of edge parts. Keep Fab, courtyards and copper intact."""
        b = self.design.board
        if not c.hint.edge or b.shape != "rect" or value(line, "layer") not in ("F.SilkS", "B.SilkS"):
            return True
        a, z = find(line, "start"), find(line, "end")
        if not (a and z and b.width and b.height):
            return True
        # Clip the segment parametrically in board coordinates, then interpolate
        # the original local endpoints (also works for rotated and flipped parts).
        inset = 0.25 + float(value(find(line, "stroke") or line, "width", 0.12)) / 2
        p, q = [to_board(float(v[1]), float(v[2]), c.x, c.y, c.rot, c.bottom) for v in (a, z)]
        lo, hi = 0.0, 1.0
        for start, end, limit in zip(p, q, (b.width, b.height)):
            if abs(end - start) < 1e-9:
                if not inset <= start <= limit - inset:
                    return False
                continue
            t1, t2 = ((bound - start) / (end - start) for bound in (inset, limit - inset))
            lo, hi = max(lo, min(t1, t2)), min(hi, max(t1, t2))
            if lo >= hi:
                return False
        for i in (1, 2):
            base, delta = float(a[i]), float(z[i]) - float(a[i])
            a[i], z[i] = _r(base + lo * delta), _r(base + hi * delta)
        return a[1:3] != z[1:3]

    def _fab_safe_drill(self, c: Component, pad: list) -> bool:
        """Enlarge library drills below the fab's minimum plated hole (e.g. 0.2 mm thermal vias; 0.5 mm
        at AISLER) when the pad's copper leaves the fab's annular ring around the bigger hole."""
        fab = self.design.fab
        min_drill, min_ring = fab.min_pth_drill, fab.min_pth_ring
        drill = find(pad, "drill")
        size = find(pad, "size")
        if drill is None or size is None or str(pad[2]) != "thru_hole":
            return False
        nums = [i for i, v in enumerate(drill) if i > 0 and not isinstance(v, list) and v != "oval"]
        try:
            vals = [float(drill[i]) for i in nums]
            pad_min = min(float(size[1]), float(size[2]) if len(size) > 2 else float(size[1]))
        except (TypeError, ValueError):
            return False
        if not vals or min(vals) >= min_drill - 1e-9:
            return False
        if pad_min - min_drill < 2 * min_ring - 1e-9:
            num = str(pad[1])
            if any(p.number == num and p.kind == "smd" for p in c.footprint.pads):
                # a thermal via under an exposed pad (modules, QFNs): only there for heat, and the pad
                # connects without it -- leave it out rather than ship a hole the fab cannot drill
                self._dropped[(c.ref, num)] = self._dropped.get((c.ref, num), 0) + 1
                return True
            self.notes.append(f"{c.ref}: pad {pad[1]} has a {min(vals):g} mm drill below {fab.name}'s {min_drill:g} mm "
                              f"minimum and its copper is too small to enlarge it")
            return False
        for i in nums:
            if float(drill[i]) < min_drill:
                drill[i] = min_drill
        self._enlarged[c.ref] = self._enlarged.get(c.ref, 0) + 1
        return False

    def fab_notes(self) -> list[str]:
        out = list(self.notes)
        for (ref, num), n in sorted(self._dropped.items()):
            out.append(f"{ref}: left out {n} thermal via(s) under pad {num} -- {self.design.fab.name} drills plated "
                       f"holes from {self.design.fab.min_pth_drill:g} mm and their copper is too small")
        for ref, n in sorted(self._enlarged.items()):
            out.append(f"{ref}: enlarged {n} drill(s) from the library footprint to {self.design.fab.min_pth_drill:g} mm "
                       f"({self.design.fab.name} standard minimum)")
        return out

    # ------------------------------------------------------------------ outline
    def pin_label_nodes(self) -> list[list]:
        """Connector pin net names and the board text (silk.py) as board texts on the silkscreen."""
        out = []
        extra = [lab for lab in (self.board_text, self.order_mark) if lab]
        for i, lab in enumerate(self.pin_labels + extra):
            x, y = board_to_kicad(lab.x, lab.y)
            thick = max(0.12, lab.size * 0.15, self.design.fab.min_text_thickness)
            eff = ["effects", ["font", ["size", lab.size, lab.size], ["thickness", _r(thick)]]]
            if lab.bottom:
                eff.append(["justify", "mirror"])
            out.append(["gr_text", QStr(lab.text), ["at", _r(x), _r(y)] + ([_r(lab.angle)] if lab.angle else []),
                        ["layer", QStr("B.SilkS" if lab.bottom else "F.SilkS")],
                        ["uuid", _uuid(f"{self.design.name}/pinlabel/{i}/{lab.text}")], eff])
        return out

    def outline_nodes(self) -> list[list]:
        return self._outer_outline() + self._cutout_nodes()

    def _cutout_nodes(self) -> list[list]:
        """Holes in the board (board.cutouts): closed shapes on Edge.Cuts inside the outline. KiCad
        keeps zones and DRC clear of them like of the outer edge."""
        d = self.design
        stroke = ["stroke", ["width", 0.05], ["type", "default"]]
        out = []
        for i, (kind, g) in enumerate(d.board.cutouts):
            uid = ["uuid", _uuid(f"{d.name}/cutout/{i}")]
            if kind == "circle":
                cx, cy = board_to_kicad(g[0], g[1])
                ex, ey = board_to_kicad(g[0] + g[2], g[1])
                out.append(["gr_circle", ["center", _r(cx), _r(cy)], ["end", _r(ex), _r(ey)], stroke,
                            ["fill", "no"], ["layer", QStr("Edge.Cuts")], uid])
            else:
                pts = [["xy", *map(_r, board_to_kicad(x, y))] for x, y in g]
                out.append(["gr_poly", ["pts", *pts], stroke, ["fill", "no"], ["layer", QStr("Edge.Cuts")], uid])
        return out

    def _outer_outline(self) -> list[list]:
        d = self.design
        w, h = d.board.width, d.board.height
        x0, y0 = board_to_kicad(0, 0)
        x1, y1 = board_to_kicad(w, h)
        stroke = ["stroke", ["width", 0.05], ["type", "default"]]
        if d.board.shape == "polygon":
            pts = [["xy", *map(_r, board_to_kicad(x, y))] for x, y in d.board.outline]
            return [["gr_poly", ["pts", *pts], stroke, ["fill", "no"], ["layer", QStr("Edge.Cuts")],
                     ["uuid", _uuid(d.name + "/outline")]]]
        if d.board.shape == "round":
            cx, cy = board_to_kicad(w / 2, h / 2)
            ex, ey = board_to_kicad(w, h / 2)
            return [["gr_circle", ["center", _r(cx), _r(cy)], ["end", _r(ex), _r(ey)], stroke, ["fill", "no"],
                     ["layer", QStr("Edge.Cuts")], ["uuid", _uuid(d.name + "/outline")]]]
        r = min(d.board.corner_radius, w / 2 - 0.1, h / 2 - 0.1)
        if r <= 0:
            return [["gr_rect", ["start", x0, y0], ["end", x1, y1], stroke, ["fill", "no"],
                     ["layer", QStr("Edge.Cuts")], ["uuid", _uuid(d.name + "/outline")]]]
        import math
        k = r * (1 - math.sqrt(0.5))
        nodes = []
        segs = [((x0 + r, y0), (x1 - r, y0)), ((x1, y0 + r), (x1, y1 - r)),
                ((x1 - r, y1), (x0 + r, y1)), ((x0, y1 - r), (x0, y0 + r))]
        arcs = [((x1 - r, y0), (x1 - k, y0 + k), (x1, y0 + r)), ((x1, y1 - r), (x1 - k, y1 - k), (x1 - r, y1)),
                ((x0 + r, y1), (x0 + k, y1 - k), (x0, y1 - r)), ((x0, y0 + r), (x0 + k, y0 + k), (x0 + r, y0))]
        for i, (a, b) in enumerate(segs):
            nodes.append(["gr_line", ["start", _r(a[0]), _r(a[1])], ["end", _r(b[0]), _r(b[1])], stroke,
                          ["layer", QStr("Edge.Cuts")], ["uuid", _uuid(f"{d.name}/outline/l{i}")]])
        for i, (a, m, b) in enumerate(arcs):
            nodes.append(["gr_arc", ["start", _r(a[0]), _r(a[1])], ["mid", _r(m[0]), _r(m[1])], ["end", _r(b[0]), _r(b[1])],
                          stroke, ["layer", QStr("Edge.Cuts")], ["uuid", _uuid(f"{d.name}/outline/a{i}")]])
        return nodes

    # ------------------------------------------------------------------ zones
    def _zone(self, net_name: str, layers: list[str], name: str, clearance: float) -> list:
        d = self.design
        inset = d.rules.edge_clearance
        w, h = d.board.width, d.board.height
        if d.board.shape == "polygon":
            from .geometry import offset_polygon
            pts = [board_to_kicad(x, y) for x, y in offset_polygon(d.board.outline, inset)]
        elif d.board.shape == "round":
            from .geometry import circle_points
            pts = [board_to_kicad(x, y) for x, y in circle_points(w / 2, h / 2, w / 2 - inset)[:-1]]
        else:
            pts = [board_to_kicad(inset, inset), board_to_kicad(w - inset, inset),
                   board_to_kicad(w - inset, h - inset), board_to_kicad(inset, h - inset)]
        zone = ["zone", ["net", QStr(net_name)] if self.kicad_major >= 10 else ["net", self.net_index[net_name]]]
        if self.kicad_major < 10:
            zone.append(["net_name", QStr(net_name)])
        zone += [
            ["layers"] + [QStr(lay) for lay in layers],
            ["uuid", _uuid(f"{d.name}/zone/{name}")],
            ["name", QStr(name)],
            ["hatch", "edge", 0.5],
            ["connect_pads", ["clearance", _r(clearance)]],
            ["min_thickness", 0.25],
            ["filled_areas_thickness", "no"],
            ["fill", ["thermal_gap", 0.4], ["thermal_bridge_width", 0.4], ["island_removal_mode", 0]],
            ["polygon", ["pts"] + [["xy", _r(x), _r(y)] for x, y in pts]],
        ]
        return zone

    def zone_nodes(self) -> list[list]:
        """GND pour on the outer layers; on 4-layer boards also the inner planes (In1 = GND,
        In2 = main supply by default)."""
        d = self.design
        if not self.zones:
            return []
        clearance = max(d.rules.clearance, 0.25)
        out = []
        gnd = next((n for n in d.nets.values() if n.is_ground and n.pins), None)
        planes = d.plane_nets()
        by_net: dict[str, list[str]] = {}
        if gnd and d.board.ground_pour:
            by_net[gnd.name] = ["F.Cu", "B.Cu"]
        for layer, net in planes.items():
            by_net.setdefault(net, []).append(layer)
        order = {name: i for i, name in enumerate(d.copper_layers)}
        for net, layers in by_net.items():
            layers = sorted(set(layers), key=lambda n: order.get(n, 99))
            label = "GND pour" if gnd and net == gnd.name and "F.Cu" in layers else f"{net} plane"
            out.append(self._zone(net, layers, label, clearance))
        return out

    # ------------------------------------------------------------------ copper
    def track_nodes(self) -> list[list]:
        out = []
        n = 0
        for t in self.tracks:
            for (ax, ay), (bx, by) in zip(t.points, t.points[1:]):
                if abs(ax - bx) < 1e-6 and abs(ay - by) < 1e-6:
                    continue
                n += 1
                sx, sy = board_to_kicad(ax, ay)
                ex, ey = board_to_kicad(bx, by)
                out.append(["segment", ["start", sx, sy], ["end", ex, ey], ["width", _r(t.width)],
                            ["layer", QStr(t.layer)], self._net_ref(t.net), ["uuid", _uuid(f"{self.design.name}/seg{n}")]])
        copper = self.design.copper_layers
        for i, v in enumerate(self.vias):
            vx, vy = board_to_kicad(v.x, v.y)
            kind = v.kind(copper)
            head = ["via"] if kind == "through" else ["via", "blind" if kind == "buried" and self.kicad_major < 10 else kind]
            out.append(head + [["at", vx, vy], ["size", _r(v.diameter)], ["drill", _r(v.drill)],
                               ["layers", QStr(v.layers[0]), QStr(v.layers[1])], self._net_ref(v.net),
                               ["uuid", _uuid(f"{self.design.name}/via{i}")]])
        return out

    # ------------------------------------------------------------------ board
    def layer_table(self) -> list[tuple]:
        copper = self.design.copper_layers
        if len(copper) > 2:
            solid = self.design.solid_planes()
            inner = [(n, name, "power" if name in solid else "mixed") for n, name in LAYERS_INNER if name in copper]
            return LAYERS_2[:1] + inner + LAYERS_2[1:]
        return LAYERS_2

    def stackup_nodes(self) -> list[list]:
        """Physical stackup (JLCPCB's defaults): impedance on multilayer boards, and the colours of
        the 3-D views -- green mask, white silkscreen, HASL (2 layers) or ENIG pads."""
        d = self.design
        if d.board.layers in STACKUPS:
            _, layers = STACKUPS[d.board.layers]
        else:   # plain 2-layer board
            core = round(d.board.thickness - 2 * 0.035 - 2 * 0.01, 4)
            layers = [("F.Cu", "copper", 0.035), ("dielectric 1", "core", core, 4.5), ("B.Cu", "copper", 0.035)]
        color = d.board.color if d.board.color in MASK_COLORS else "green"
        silk = ["color", QStr("Black" if color == "white" else "White")]
        mask = ["color", QStr(MASK_COLORS[color])]
        st: list = ["stackup",
                    ["layer", QStr("F.SilkS"), ["type", QStr("Top Silk Screen")], silk],
                    ["layer", QStr("F.Paste"), ["type", QStr("Top Solder Paste")]],
                    ["layer", QStr("F.Mask"), ["type", QStr("Top Solder Mask")], mask, ["thickness", 0.01]]]
        for name, kind, thick, *er in layers:
            node = ["layer", QStr(name), ["type", QStr(kind)]]
            if er:
                node.append(["color", QStr("FR4 natural")])
            node.append(["thickness", thick])
            if er:
                node += [["material", QStr("FR4")], ["epsilon_r", er[0]], ["loss_tangent", 0.02]]
            st.append(node)
        st += [["layer", QStr("B.Mask"), ["type", QStr("Bottom Solder Mask")], mask, ["thickness", 0.01]],
               ["layer", QStr("B.Paste"), ["type", QStr("Bottom Solder Paste")]],
               ["layer", QStr("B.SilkS"), ["type", QStr("Bottom Silk Screen")], silk],
               ["copper_finish", QStr(d.fab.finish or ("ENIG" if d.board.layers > 2 else "HAL SnPb"))],
               ["dielectric_constraints", "no"]]
        return [st]

    def board_node(self) -> list:
        d = self.design
        ver = FORMAT_VERSION.get(self.kicad_major, FORMAT_VERSION[10])
        ox, oy = board_to_kicad(0, d.board.height)  # drill/place origin: bottom-left corner
        node: list = [
            "kicad_pcb",
            ["version", ver],
            ["generator", QStr("pcbsmith")],
            ["generator_version", QStr(__version__)],
            ["general", ["thickness", d.board.thickness], ["legacy_teardrops", "no"]],
            ["paper", QStr("A4")],
            ["title_block", ["title", QStr(d.name)], ["date", QStr(date.today().isoformat())],
             ["rev", QStr("1")], ["company", QStr("generated by pcbsmith")]],
            ["layers"] + [[n, QStr(name), kind] + [QStr(x) for x in rest] for (n, name, kind, *rest) in self.layer_table()],
            ["setup"] + self.stackup_nodes() + [
             ["pad_to_mask_clearance", 0],
             ["allow_soldermask_bridges_in_footprints", "no"],
             ["tenting", ["front", "yes"], ["back", "yes"]] if self.kicad_major >= 10 else ["tenting", "front", "back"],
             ["aux_axis_origin", _r(ox), _r(oy)],
             ["grid_origin", _r(ox), _r(oy)]],
        ]
        if self.kicad_major < 10:
            node.append(["net", 0, QStr("")])
            for name, idx in sorted(self.net_index.items(), key=lambda kv: kv[1]):
                node.append(["net", idx, QStr(name)])
        for c in sorted(d.components.values(), key=lambda c: c.ref):
            node.append(self.footprint_node(c))
        node += self.outline_nodes()
        node += self.pin_label_nodes()
        node += self.track_nodes()
        node += self.zone_nodes()
        node.append(["embedded_fonts", "no"])
        return node

    def write(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dumps(self.board_node()) + "\n", encoding="utf-8")
        return path


# ---------------------------------------------------------------------- project

def write_project(design: Design, path: str | Path) -> Path:
    """Write a .kicad_pro with the fab's design rules (fabs.py) and the net classes."""
    r = design.rules
    fab = design.fab
    path = Path(path)
    sized = sorted((n for n in design.nets.values() if n.width is not None and n.klass != "Diff"), key=lambda n: n.name)
    power = sorted(n.name for n in design.nets.values() if n.klass == "Power" and n.width is None)
    fine = sorted(n.name for n in design.nets.values() if n.klass == "Fine" and n.width is None)
    diff = sorted(n.name for n in design.nets.values() if n.klass == "Diff")
    widths = sorted({n.width for n in sized})
    sized_class = {w: f"Current {w:g} mm" for w in widths}

    def netclass(name, track, priority, clearance=None):
        return {"bus_width": 12, "clearance": clearance if clearance is not None else r.clearance,
                "diff_pair_gap": r.diff_gap, "diff_pair_via_gap": r.diff_gap,
                "diff_pair_width": r.diff_track, "line_style": 0, "microvia_diameter": 0.3, "microvia_drill": 0.1,
                "name": name, "pcb_color": "rgba(0, 0, 0, 0.000)", "priority": priority,
                "schematic_color": "rgba(0, 0, 0, 0.000)", "track_width": track, "tuning_profile": "",
                "via_diameter": r.via_diameter, "via_drill": r.via_drill, "wire_width": 6}

    severities = {
        # footprints are copied straight from the KiCad library; no fp-lib-table is shipped with the project
        "lib_footprint_issues": "ignore", "lib_footprint_mismatch": "ignore",
        # cosmetic: silkscreen clipped by pads is common with dense placement and JLC trims it anyway
        "silk_over_copper": "warning", "silk_overlap": "ignore", "silk_edge_clearance": "warning",
        "text_height": "warning", "text_thickness": "warning",
        "courtyards_overlap": "error", "copper_edge_clearance": "error", "clearance": "error",
        "unconnected_items": "error", "shorting_items": "error", "track_dangling": "warning",
        "via_dangling": "warning", "isolated_copper": "warning", "starved_thermal": "warning",
        "solder_mask_bridge": "warning", "footprint_type_mismatch": "ignore", "missing_courtyard": "ignore",
        "npth_inside_courtyard": "ignore", "pth_inside_courtyard": "ignore",
    }
    pro = {
        "board": {
            "design_settings": {
                "defaults": {"board_outline_line_width": 0.05, "copper_line_width": 0.2},
                "rule_severities": severities,
                "rules": {
                    # the fab's standard capabilities: KiCad's DRC checks the board against them
                    "min_clearance": fab.min_clearance, "min_track_width": fab.min_track, "min_connection": 0.0,
                    "min_via_diameter": fab.min_via_diameter, "min_via_annular_width": fab.min_via_ring,
                    "min_through_hole_diameter": min(fab.min_via_drill, fab.min_pth_drill),
                    "min_hole_to_hole": fab.hole_to_hole, "min_hole_clearance": fab.hole_clearance,
                    "min_copper_edge_clearance": fab.edge_clearance,
                    "min_silk_clearance": 0.0, "min_text_height": fab.min_text_height,
                    "min_text_thickness": fab.min_text_thickness,
                    "min_microvia_diameter": 0.2, "min_microvia_drill": 0.1, "min_groove_width": 0.0,
                    "min_resolved_spokes": 1, "max_error": 0.005, "solder_mask_to_copper_clearance": 0.0,
                    "allow_blind_buried_vias": r.hdi, "allow_microvias": r.hdi, "use_height_for_length_calcs": True,
                },
                "track_widths": [0.0, r.track, r.power_track],
                "via_dimensions": [{"diameter": 0.0, "drill": 0.0}, {"diameter": r.via_diameter, "drill": r.via_drill}],
                "diff_pair_dimensions": [{"gap": 0.0, "via_gap": 0.0, "width": 0.0}] +
                                        [{"gap": dp.gap, "via_gap": dp.gap, "width": dp.width}
                                         for dp in design.diff_pairs],
                "drc_exclusions": [],
                "meta": {"version": 2},
            },
        },
        "erc": {"erc_exclusions": [], "meta": {"version": 0},
                "rule_severities": {"lib_symbol_issues": "ignore", "footprint_link_issues": "ignore",
                                    "lib_symbol_mismatch": "ignore", "simulation_model_issue": "ignore",
                                    "no_connect_dangling": "warning"}},
        "boards": [],
        "libraries": {"pinned_footprint_libs": [], "pinned_symbol_libs": []},
        "meta": {"filename": path.name, "version": 3},
        "net_settings": {
            "classes": [netclass("Default", r.track, 2147483647), netclass("Power", r.power_track, 0),
                        netclass("Fine", r.fine_track, 1, r.fine_clearance)] +
                       ([netclass("Diff", r.diff_track, 2, r.diff_gap)] if diff else []) +
                       # nets sized for their current (`currents:`): KiCad's router keeps the width when edited
                       [netclass(sized_class[w], w, 3 + i) for i, w in enumerate(widths)],
            "meta": {"version": 5},
            "net_colors": None,
            "netclass_assignments": None,
            "netclass_patterns": [{"netclass": "Power", "pattern": n} for n in power] +
                                 [{"netclass": "Fine", "pattern": n} for n in fine] +
                                 [{"netclass": "Diff", "pattern": n} for n in diff] +
                                 [{"netclass": sized_class[n.width], "pattern": n.name} for n in sized],
        },
        "pcbnew": {"page_layout_descr_file": ""},
        "sheets": [],
        "text_variables": {},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pro, indent=2) + "\n", encoding="utf-8")
    return path


def write_rules(design: Design, path: Path, pairs: list | None = None) -> Path | None:
    """Custom DRC rules (.kicad_dru, picked up by KiCad next to the project): differential-pair and
    length-group skew limits, so KiCad's own DRC verifies the length matching, and the HDI via limits (JLCPCB:
    0.1 mm laser holes with 0.075 mm rings) when blind/buried vias are on."""
    pairs = design.diff_pairs if pairs is None else pairs
    path = Path(path)
    r = design.rules
    hv = sorted((n for n in design.nets.values() if n.clearance and n.clearance > r.clearance + 1e-9),
                key=lambda n: n.name)
    if not pairs and not r.hdi and not design.length_groups and not hv:
        if path.exists():
            path.unlink()
        return None
    lines = ["(version 1)"]
    for dp in pairs:
        cond = f"A.NetName == '{dp.p}' || A.NetName == '{dp.n}'"
        lines += [f'(rule "diff pair {dp.name}: skew"', f'  (condition "{cond}")',
                  f"  (constraint skew (max {dp.max_skew:g}mm)))"]
    for g in design.length_groups:         # a bus: KiCad checks the spread between its longest and shortest net
        cond = " || ".join(f"A.NetName == '{n}'" for n in g.nets)
        lines += [f'(rule "length group {g.name}: skew"', f'  (condition "{cond}")',
                  f"  (constraint skew (max {g.max_skew:g}mm)))"]
    for n in hv:   # IPC-2221B for bare conductors; a part's own pads keep the spacing of its package
        lines += [f'(rule "{n.voltage:g} V net {n.name}: copper"',
                  f"  (condition \"A.NetName == '{n.name}' && A.Type != 'Pad'\")",
                  f"  (constraint clearance (min {n.clearance:g}mm)))",
                  f'(rule "{n.voltage:g} V net {n.name}: pads to other copper"',
                  f"  (condition \"A.NetName == '{n.name}' && A.Type == 'Pad' && B.Type != 'Pad'\")",
                  f"  (constraint clearance (min {n.clearance:g}mm)))"]
    if r.hdi:
        (mpad, mhole), (bpad, bhole) = r.micro_via, r.buried_via
        lines += ['(rule "HDI laser microvias"', "  (condition \"A.Type == 'Via' && A.Via_Type == 'Micro'\")",
                  f"  (constraint via_diameter (min {mpad:g}mm))", f"  (constraint hole_size (min {mhole:g}mm))",
                  f"  (constraint annular_width (min {(mpad - mhole) / 2 - 0.001:g}mm)))",
                  '(rule "HDI buried vias"',
                  "  (condition \"A.Type == 'Via' && A.Via_Type != 'Through' && A.Via_Type != 'Micro'\")",
                  f"  (constraint via_diameter (min {bpad:g}mm))", f"  (constraint hole_size (min {bhole:g}mm))",
                  f"  (constraint annular_width (min {(bpad - bhole) / 2 - 0.001:g}mm)))"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def pad_world_positions(c: Component) -> list[tuple[str, float, float]]:
    """(pad number, board-local x, y) for every pad of a placed component."""
    out = []
    for p in c.footprint.pads:
        out.append((p.number, *to_board(p.x, p.y, c.x, c.y, c.rot, c.bottom)))
    return out
