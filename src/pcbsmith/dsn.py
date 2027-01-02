"""Specctra DSN export and SES import for Freerouting.

We generate the DSN straight from our own placement data (no KiCad scripting API
needed): every component becomes its own image with the rotation already
applied, so the router never has to interpret footprint orientation. Units are
micrometres with a resolution of 0.1 um; the DSN y axis points up, so y is
negated on the way out and back in.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

from .board import Track, Via, flip_layer
from .geometry import rotate, to_board
from .kicadlib import Pad
from .sexpr import QStr, dumps, find, find_all, parse
from .spec import Design
from .version import __version__

__all__ = ["write_dsn", "read_ses", "SesResult"]

UM = 1000.0  # mm -> um
MIN_TRACK = 0.127  # JLCPCB minimum track width (mm); the fab's own minimum is design.rules.min_track


def _um(v: float) -> float:
    return round(v * UM, 1)


def _name(s: str) -> str | QStr:
    """Bare token unless it contains whitespace, quotes or parentheses (KiCad's exporter does the same)."""
    return QStr(s) if (not s or re.search(r'[\s()"]', s)) else s


def _pin_id(number: str, dup: int) -> str:
    return number if dup == 0 else f"{number}@{dup}"


def _padstack_shapes(p: Pad, rot_total: float, layers: list[str]) -> tuple[str, list]:
    """Padstack name + shape nodes for a pad rotated by rot_total degrees (pad + footprint)."""
    ang = rot_total % 360
    w, h = p.w, p.h
    quarter = abs(ang % 90) < 1e-6
    if quarter and round(ang / 90) % 2 == 1:
        w, h = h, w
    shapes = []
    kind = p.shape
    if kind == "circle" or (kind == "oval" and abs(w - h) < 1e-6):
        name = f"Round[{'A' if len(layers) > 1 else layers[0][0]}]Pad_{_um(w):g}_um"
        for lay in layers:
            shapes.append(["shape", ["circle", lay, _um(w)]])
    elif kind == "oval" and quarter:
        name = f"Oval[{'A' if len(layers) > 1 else layers[0][0]}]Pad_{_um(w):g}x{_um(h):g}_um"
        if w >= h:
            r = (w - h) / 2
            seg = (-_um(r), 0.0, _um(r), 0.0)
            width = _um(h)
        else:
            r = (h - w) / 2
            seg = (0.0, -_um(r), 0.0, _um(r))
            width = _um(w)
        for lay in layers:
            shapes.append(["shape", ["path", lay, width, *seg]])
    elif quarter:
        name = f"Rect[{'A' if len(layers) > 1 else layers[0][0]}]Pad_{_um(w):g}x{_um(h):g}_um"
        for lay in layers:
            shapes.append(["shape", ["rect", lay, -_um(w / 2), -_um(h / 2), _um(w / 2), _um(h / 2)]])
    else:
        # arbitrary angle: polygon of the rotated rectangle (y flipped for DSN)
        pts = []
        for (x, y) in [(-p.w / 2, -p.h / 2), (p.w / 2, -p.h / 2), (p.w / 2, p.h / 2), (-p.w / 2, p.h / 2)]:
            rx, ry = rotate(x, y, ang)
            pts += [_um(rx), -_um(ry)]
        name = f"Poly[{'A' if len(layers) > 1 else layers[0][0]}]Pad_{_um(p.w):g}x{_um(p.h):g}_{ang:g}deg_um"
        for lay in layers:
            shapes.append(["shape", ["polygon", lay, 0, *pts]])
    return name, shapes


def write_dsn(design: Design, path: str | Path, route_ground: bool = True,
              prerouted: list[Track] | None = None, margin_um: float = 0.1,
              prerouted_vias: list | None = None) -> Path:
    """Specctra DSN for Freerouting. ``prerouted`` tracks (coupled differential pairs) are passed as
    protected wiring: the autorouter keeps them and routes everything else around them.
    ``margin_um`` is added to the clearances (not to a pair's own gap): a hair by default, more when
    routing again after Freerouting left a track a few micrometres too close."""
    d = design
    r = d.rules
    clearance = _um(r.clearance) + margin_um  # a margin so DRC never sees an exact-clearance hit
    W, H = d.board.width, d.board.height
    inset = max(r.edge_clearance - r.clearance, 0.0) + 0.05
    boundary = [(inset, inset), (W - inset, inset), (W - inset, H - inset), (inset, H - inset), (inset, inset)]
    if d.board.shape == "round":
        from .geometry import circle_points
        boundary = circle_points(W / 2, H / 2, W / 2 - inset)
    elif d.board.shape == "polygon":
        from .geometry import offset_polygon
        boundary = offset_polygon(d.board.outline, inset)
        boundary = boundary + boundary[:1]

    copper = d.copper_layers
    plane_nets = {net for lay, net in d.plane_nets().items() if lay in d.solid_planes()}
    padstacks: dict[str, list] = {}
    images: list = []
    placement: list = []
    net_pins: dict[str, list[str]] = {n: [] for n in d.nets}

    def side_layers(layers: list[str] | tuple[str, ...], bottom: bool) -> list[str]:
        """Library copper layers -> this board's layers (all of them for *.Cu, mirrored on the back)."""
        if any(lay in ("*.Cu", "F&B.Cu") for lay in layers):
            return list(copper)
        out = [flip_layer(lay) if bottom else lay for lay in layers]
        return [lay for lay in copper if lay in out]

    for c in sorted(d.components.values(), key=lambda c: c.ref):
        img_name = f"IMG_{c.ref}"
        img: list = ["image", img_name]
        seen: dict[str, int] = {}
        for p in c.footprint.pads:
            dx, dy = to_board(p.x, p.y, 0.0, 0.0, c.rot, c.bottom)
            if p.kind != "np_thru_hole" and not p.copper_layers():
                continue  # paste- or mask-only aperture: not copper, not an obstacle
            if p.kind == "np_thru_hole":
                # mechanical hole: router keep-out (drill + clearance)
                dia = max(p.drill[0] if p.drill else max(p.w, p.h), max(p.w, p.h))
                for lay in copper:
                    img.append(["keepout", QStr(""), ["circle", lay, _um(dia + 2 * r.clearance), _um(dx), -_um(dy)]])
                continue
            layers = list(copper) if p.kind == "thru_hole" else side_layers(p.copper_layers(), c.bottom)
            angle = (c.rot - p.angle) if c.bottom else (c.rot + p.angle)
            ps_name, shapes = _padstack_shapes(p, angle, layers)
            net = d.net_of(c.ref, p.number) if p.number else None
            # exposed pads on a plane net may take a via straight down (thermal via-in-pad);
            # without it a QFN's centre pad has no way out to the plane
            attach = (net in plane_nets and p.kind == "smd" and min(p.w, p.h) >= r.via_diameter + 0.4
                      and p.number not in c.footprint.omitted_thermal_pads)
            if attach:
                ps_name += "_attach"
            if ps_name not in padstacks:
                padstacks[ps_name] = ["padstack", _name(ps_name)] + shapes + [["attach", "on" if attach else "off"]]
            dup = seen.get(p.number, 0)
            seen[p.number] = dup + 1
            pid = _pin_id(p.number or "~", dup)
            img.append(["pin", _name(ps_name), _name(pid), _um(dx), -_um(dy)])
            if net is not None:
                net_pins[net].append(f"{c.ref}-{pid}")
        for layers, poly in c.footprint.keepouts:
            pts = []
            for (kx, ky) in poly:
                rx, ry = to_board(kx, ky, 0.0, 0.0, c.rot, c.bottom)
                pts += [_um(rx), -_um(ry)]
            for lay in side_layers(layers, c.bottom):
                img.append(["keepout", QStr(""), ["polygon", lay, 0, *pts]])
        images.append(img)
        placement.append(["component", img_name, ["place", c.ref, _um(c.x), -_um(c.y), "front", 0]])

    via_names = []
    for a, b, (dia, drill) in via_spans(design):
        name = f"Via[{a}-{b}]_{_um(dia):g}:{_um(drill):g}_um"
        padstacks[name] = ["padstack", QStr(name)] + \
            [["shape", ["circle", lay, _um(dia)]] for lay in copper[a:b + 1]] + [["attach", "off"]]
        via_names.append(name)
    fixed_vias = []          # fixed wiring vias (BGA fan-out): their padstack, not offered to the router
    for v in prerouted_vias or []:
        name = f"Via[0-{len(copper) - 1}]_{_um(v.diameter):g}:{_um(v.drill):g}_um"
        if name not in padstacks:
            padstacks[name] = ["padstack", QStr(name)] + \
                [["shape", ["circle", lay, _um(v.diameter)]] for lay in copper] + [["attach", "off"]]
        fixed_vias.append(["via", QStr(name), _um(v.x), -_um(v.y), ["net", _name(v.net)], ["type", "protect"]])

    networks: list = []
    default_nets, power_nets, fine_nets, diff_nets = [], [], [], []
    custom: dict[tuple[float, float, bool], list] = {}     # (width, clearance, outer only) -> nets
    for name, net in sorted(d.nets.items()):
        pins = net_pins.get(name, [])
        if len(pins) < 2:
            continue
        if net.is_ground and not route_ground:
            continue
        networks.append(["net", _name(name), ["pins"] + [_name(p) for p in pins]])
        if (net.width is not None or net.clearance is not None) and net.klass != "Diff":
            # sized for a current (`currents:`) or spaced for a voltage (`voltages:`): a class of its own
            w = net.width if net.width is not None else {"Power": r.power_track, "Fine": r.fine_track}.get(net.klass,
                                                                                                         r.track)
            c = _um(net.clearance) + margin_um if net.clearance is not None else \
                (_um(r.fine_clearance) + margin_um if net.klass == "Fine" else clearance)
            custom.setdefault((w, c, net.current is not None and len(copper) > 2), []).append(_name(name))
            continue
        {"Power": power_nets, "Fine": fine_nets, "Diff": diff_nets}.get(net.klass, default_nets).append(_name(name))

    def klass(cname, nets, width, clr=clearance, layers=None):
        circuit = ["circuit", ["use_via", *[QStr(v) for v in via_names]]] + ([["use_layer", *layers]] if layers else [])
        return ["class", cname, *nets, circuit, ["rule", ["width", _um(width)], ["clearance", clr]]]

    classes = []
    if default_nets:
        classes.append(klass("kicad_default", default_nets, r.track))
    if power_nets:
        classes.append(klass("Power", power_nets, r.power_track))
    if fine_nets:
        classes.append(klass("Fine", fine_nets, r.fine_track, _um(r.fine_clearance) + margin_um))
    for i, ((w, c, outer_only), nets_) in enumerate(sorted(custom.items()), 1):
        # a current-sized net stays on the outer layers: an inner layer carries half the current at the same width
        classes.append(klass(f"Sized{i}", nets_, w, c, ["F.Cu", "B.Cu"] if outer_only else None))
    if diff_nets:   # the pair's own gap; against other classes the larger clearance wins.
        # On 4 layers pairs stay on the outer layers, right above/below a plane (impedance as sized).
        outer = ["F.Cu", "B.Cu"] if len(copper) > 2 else None
        classes.append(klass("Diff", diff_nets, r.diff_track, _um(r.diff_gap) + 0.1, outer))

    pts = []
    for (x, y) in boundary:
        pts += [_um(x), -_um(y)]
    # 4-layer: In1/In2 are planes. "power" layers are not used for traces; pins of a plane's net
    # reach it through a via.
    solid = d.solid_planes()
    layer_nodes = [["layer", lay, ["type", "power" if lay in solid else "signal"], ["property", ["index", i]]]
                   for i, lay in enumerate(copper)]
    pe = d.rules.edge_clearance + 0.05
    plane_pts = []
    plane_outline = [(pe, pe), (W - pe, pe), (W - pe, H - pe), (pe, H - pe), (pe, pe)]
    if d.board.shape == "round":
        from .geometry import circle_points
        plane_outline = circle_points(W / 2, H / 2, W / 2 - pe)
    elif d.board.shape == "polygon":
        from .geometry import offset_polygon
        plane_outline = offset_polygon(d.board.outline, pe)
        plane_outline = plane_outline + plane_outline[:1]
    for (x, y) in plane_outline:
        plane_pts += [_um(x), -_um(y)]
    # board cut-outs: keep-outs on every copper layer, grown so tracks keep the edge clearance
    cut_keepouts = []
    for kind, g in d.board.cutouts:
        if kind == "circle":
            from .geometry import circle_points
            poly = circle_points(g[0], g[1], g[2] + inset + 0.05)[:-1]
        else:
            from .geometry import offset_polygon
            poly = offset_polygon(list(g), -(inset + 0.05))
        flat = [v for x, y in poly for v in (_um(x), -_um(y))]
        cut_keepouts += [["keepout", QStr(""), ["polygon", lay, 0, *flat, *flat[:2]]] for lay in copper]
    planes = [["plane", _name(net), ["polygon", lay, 0, *plane_pts]]
              for lay, net in d.plane_nets().items() if lay in solid and len(net_pins.get(net, [])) >= 1]
    tree = [
        "pcb", QStr(str(Path(path).name)),
        ["parser", ["string_quote", QStr('"')], ["space_in_quoted_tokens", "on"],
         ["host_cad", QStr("pcbsmith")], ["host_version", QStr(__version__)]],
        ["resolution", "um", 10],
        ["unit", "um"],
        ["structure",
         *layer_nodes,
         ["boundary", ["path", "pcb", 0, *pts]],
         *planes,
         *cut_keepouts,
         ["via", *[QStr(v) for v in via_names]],
         ["rule", ["width", _um(r.track)], ["clearance", clearance],
          ["clearance", clearance, ["type", "default_smd"]],
          ["clearance", round(clearance / 4, 1), ["type", "smd_smd"]]]],
        ["placement", *placement],
        ["library", *images, *padstacks.values()],
        ["network", *networks, *classes],
        ["wiring", *[["wire", ["path", t.layer, _um(t.width), *[v for x, y in t.points for v in (_um(x), -_um(y))]],
                      ["net", _name(t.net)], ["type", "protect"]] for t in (prerouted or [])], *fixed_vias],
    ]
    path = Path(path)
    path.write_text(_dump_dsn(tree) + "\n", encoding="utf-8")
    return path


def via_spans(design: Design) -> list[tuple[int, int, tuple[float, float]]]:
    """Via types the router may use, as (first layer index, last layer index, (pad, hole)): the
    through via always; with ``rules.hdi`` laser microvias from each outer layer to its neighbour and,
    on 6 layers, mechanical buried vias between the inner layers."""
    r = design.rules
    n = len(design.copper_layers)
    spans = [(0, n - 1, (r.via_diameter, r.via_drill))]
    if r.hdi and n >= 4:
        spans += [(0, 1, r.micro_via), (n - 2, n - 1, r.micro_via)]
        if n >= 6:
            spans.append((1, n - 2, r.buried_via))
    return spans


def _dump_dsn(tree) -> str:
    # The string_quote token itself must be written as a bare double quote.
    text = dumps(tree, indent="  ")
    return text.replace('(string_quote "\\"")', '(string_quote ")')


@dataclass
class SesResult:
    tracks: list[Track]
    vias: list[Via]


def read_ses(path: str | Path, design: Design) -> SesResult:
    text = Path(path).read_text(encoding="utf-8")
    # the parser line contains a lone quote character: (string_quote ")
    text = re.sub(r'\(string_quote\s+"\s*\)', "(string_quote QUOTE)", text)
    tree = parse(text)
    routes = find(tree, "routes")
    if routes is None:
        return SesResult([], [])
    res = find(routes, "resolution")
    scale = 1.0
    if res is not None and len(res) >= 3:
        unit, per = str(res[1]).lower(), float(res[2])
        to_mm = {"um": 1e-3, "mm": 1.0, "mil": 0.0254, "inch": 25.4, "cm": 10.0}.get(unit, 1e-3)
        scale = to_mm / per
    r = design.rules
    copper = design.copper_layers
    tracks: list[Track] = []
    vias: list[Via] = []
    net_out = find(routes, "network_out")
    if net_out is None:
        return SesResult([], [])
    for net in find_all(net_out, "net"):
        name = str(net[1])
        for wire in find_all(net, "wire"):
            path_node = find(wire, "path")
            if path_node is None:
                continue
            layer = str(path_node[1])
            width = float(path_node[2]) * scale
            nums = [float(v) for v in path_node[3:] if not isinstance(v, list)]
            pts = [(round(nums[i] * scale, 6), round(-nums[i + 1] * scale, 6)) for i in range(0, len(nums) - 1, 2)]
            if len(pts) >= 2:
                # Freerouting necks tracks down at fine-pitch pads; never below the fab's minimum track
                tracks.append(Track(net=name, layer=layer, width=round(max(width, design.rules.min_track), 4),
                                    points=pts))
        for via in find_all(net, "via"):
            x, y = float(via[2]) * scale, -float(via[3]) * scale
            dia, drill, layers = r.via_diameter, r.via_drill, (copper[0], copper[-1])
            m = re.match(r"Via\[(\d+)-(\d+)\]_([\d.]+):([\d.]+)_um", str(via[1]))
            if m:
                a, b = int(m.group(1)), int(m.group(2))
                if b < len(copper):
                    layers = (copper[a], copper[b])
                dia, drill = float(m.group(3)) / UM, float(m.group(4)) / UM
            vias.append(Via(net=name, x=round(x, 6), y=round(y, 6), diameter=round(dia, 4), drill=round(drill, 4),
                            layers=layers))
    return SesResult(tracks, vias)


def track_length(tracks: list[Track]) -> float:
    total = 0.0
    for t in tracks:
        for (ax, ay), (bx, by) in zip(t.points, t.points[1:]):
            total += math.hypot(bx - ax, by - ay)
    return total
