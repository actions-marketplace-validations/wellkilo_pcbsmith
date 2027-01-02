"""Design spec (YAML/JSON) -> validated :class:`Design`.

A spec is deliberately small so that an AI agent can write it reliably::

    name: usb-c-led
    board: {size: [30, 20]}
    parts:
      J1: {part: usb-c-16p, edge: left}
      R1: {part: resistor, value: 5.1k}
      D1: {part: led, color: red}
    nets:
      VBUS: [J1.VBUS, R2.1]
      GND:  [J1.GND, R1.2, D1.K]

Every problem is collected and reported at once, with the fix spelled out.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .kicadlib import Footprint, KiCadLibrary
from .parts import PartError, PartLibrary, ResolvedPart

__all__ = ["Design", "Component", "Net", "Rules", "BoardSpec", "Hint", "DesignError", "load_design",
           "load_spec_dict", "POWER_NET_RE", "check_tool_pin", "current_width", "hv_clearance"]

POWER_NET_RE = re.compile(
    r"^(\+?\d+V\d*|\+?\d+V\d+|V\d+V\d*|GND|AGND|DGND|PGND|GNDA|GNDD|VCC|VDD|VSS|VEE|VBUS|VIN|VOUT|VSYS|VBAT|BAT\+?|"
    r"[+]?3V3|[+]?5V|[+]?12V|[+]?24V|[+]?1V8|[+]?1V1|VPP|VREF|PWR.*|POWER.*|V_.*|VCC_.*|VDD_.*|.*_VCC|.*_VDD|"
    r"VIN_.*|VBAT_.*|VBUS_.*|VM|VMOT.*|.*_\+?\d+V\d*)$",
    re.IGNORECASE)
GROUND_NET_RE = re.compile(r"^(GND|AGND|DGND|PGND|GNDA|GNDD|VSS|0V|GROUND)$", re.IGNORECASE)
REF_RE = re.compile(r"^[A-Za-z]+[0-9]+$")
EDGES = ("left", "right", "top", "bottom")
BOARD_COLORS = ("green", "black", "blue", "red", "purple", "yellow", "white")

KNOWN_TOP = {"name", "description", "board", "rules", "parts", "nets", "power_nets", "version", "notes", "author",
             "pcbsmith", "currents", "voltages", "test_points",
             "diff_pairs", "matrix", "ring", "length_groups", "modules"}
KNOWN_BOARD = {"size", "width", "height", "layers", "thickness", "margin", "mounting_holes", "corner_radius",
               "ground_pour", "origin", "planes", "pin_labels", "color", "shape", "diameter", "text",
               "outline", "cutouts", "fab", "order_number"}
KNOWN_RULES = {"track", "track_width", "power_track", "clearance", "via", "via_diameter", "via_drill", "hdi",
               "edge_clearance", "placement_gap", "near_gap"}
KNOWN_PART = {"part", "value", "package", "color", "count", "rows", "lcsc", "footprint", "symbol", "dnp",
              "at", "rot", "rotation", "edge", "near", "side", "required", "facing", "note", "description", "block", "thermal_vias"}


class DesignError(ValueError):
    def __init__(self, errors: list[str], warnings: list[str] | None = None):
        self.errors = errors
        self.warnings = warnings or []
        super().__init__("\n".join(errors))


@dataclass
class Rules:
    track: float = 0.25
    power_track: float = 0.5
    clearance: float = 0.2
    via_diameter: float = 0.6
    via_drill: float = 0.3
    edge_clearance: float = 0.5
    placement_gap: float = 0.6
    near_gap: float = 0.15          # courtyard spacing between a part and its `near:` target
    fine_track: float = 0.15        # nets touching fine-pitch pads (QFN/TSSOP 0.4-0.5 mm)
    fine_clearance: float = 0.15
    diff_track: float = 0.25        # differential pairs (set from diff_pairs)
    diff_gap: float = 0.15
    min_track: float = 0.127        # the fab's narrowest track: the neck-down floor at fine-pitch pads
    hdi: bool = False               # blind/buried vias: laser microvias outer<->first inner layer,
    micro_via: tuple[float, float] = (0.25, 0.1)     # (pad, hole) -- JLCPCB HDI: 0.1 mm laser hole
    buried_via: tuple[float, float] = (0.45, 0.2)    # mechanical, between the inner layers (6 layers)


@dataclass
class BoardSpec:
    width: float | None = None
    height: float | None = None
    layers: int = 2
    thickness: float = 1.6
    margin: float = 0.8
    mounting_holes: str | None = None
    corner_radius: float = 0.0
    ground_pour: bool = True
    planes: list[str] = field(default_factory=list)   # 4-layer: nets poured on In1.Cu / In2.Cu
    pin_labels: bool = True               # net names on the silkscreen next to connector pins
    color: str = "green"                  # solder mask colour (renders; tell the fab when ordering)
    shape: str = "rect"                   # "rect", "round" (circle, diameter = width) or "polygon"
    outline: list = field(default_factory=list)   # polygon corners (mm, board coordinates)
    text: str = ""                        # a line of silkscreen text (board name, version...)
    order_number: str = ""                # "top"/"bottom": JLCPCB's order-number mark on that silkscreen
    cutouts: list = field(default_factory=list)   # ("circle", (cx, cy, r)) / ("polygon", [(x, y), ...])
    fab: str = "jlcpcb"                   # board house: rules, finish, BOM/CPL format (fabs.py)
    routing_slack_applied: bool = False   # internal: auto-size search already done
    labels_optional: bool = True          # internal: a fixed-size board may drop pin-label room


@dataclass
class Hint:
    at: tuple[float, float] | None = None
    rot: float | None = None
    edge: str | None = None
    near: str | None = None          # "U1" or "U1.VIN"
    side: str = "top"
    block: str | None = None         # schematic block (functional group) name


@dataclass
class Component:
    ref: str
    part: ResolvedPart
    footprint: Footprint
    hint: Hint = field(default_factory=Hint)
    x: float = 0.0
    y: float = 0.0
    rot: float = 0.0
    placed: bool = False
    auto: bool = False               # added by pcbsmith (e.g. mounting holes)
    reserved: list = field(default_factory=list)   # extra local keep-clear boxes (pair escapes)
    label_strips: list = field(default_factory=list)   # local room for connector pin labels (dropped if tight)

    @property
    def value(self) -> str:
        return self.part.value

    @property
    def bottom(self) -> bool:
        return self.hint.side == "bottom"

    @property
    def both_sides(self) -> bool:
        """Through-hole parts and mounting holes occupy both sides of the board. Small plated holes
        (thermal vias under an SMD package) do not make a part through-hole."""
        fp = self.footprint
        if fp.attr == "through_hole":
            return True
        return any(p.kind in ("thru_hole", "np_thru_hole") and (min(p.drill) if p.drill else max(p.w, p.h)) >= 0.5
                   for p in fp.pads)


@dataclass
class Net:
    name: str
    pins: list[tuple[str, str]]      # (ref, pad number) -- one entry per pad number
    klass: str = "Default"           # Default | Power | Fine
    supply: bool = False             # a power rail (named like one or listed in power_nets)
    current: float | None = None     # amps it carries (`currents:`)
    voltage: float | None = None     # volts (`voltages:`, or read from the name: VIN_48V)
    width: float | None = None       # track width sized for `current` (mm), instead of the class width
    clearance: float | None = None   # copper clearance for `voltage` (IPC-2221B), above the board's

    @property
    def is_ground(self) -> bool:
        return bool(GROUND_NET_RE.match(self.name))


@dataclass
class LengthGroup:
    """Nets routed to the same length (a parallel bus: RGB LCD data, SDRAM DQ/address)."""
    name: str
    nets: list[str]
    max_skew: float = 2.5                  # mm between the longest and the shortest net


@dataclass
class DiffPair:
    name: str
    p: str                           # positive net (D+)
    n: str                           # negative net (D-)
    impedance: float = 90.0          # target differential impedance (ohm); USB 2.0 = 90
    max_skew: float = 0.5            # allowed length difference (mm)
    gap: float = 0.15                # resolved edge-to-edge spacing (mm)
    width: float = 0.25              # resolved track width (mm)
    est_impedance: float | None = None
    controlled: bool = False         # True when the stackup lets us hit the impedance (4 layers)
    auto: bool = False               # detected from net names
    coupled: bool | None = None      # route both nets side by side before the autorouter
                                     # (default: on 4/6-layer boards, where the pair has a plane to sit on)


@dataclass
class Design:
    name: str
    board: BoardSpec
    rules: Rules
    components: dict[str, Component]
    nets: dict[str, Net]
    warnings: list[str] = field(default_factory=list)
    description: str = ""
    source: Path | None = None
    diff_pairs: list[DiffPair] = field(default_factory=list)
    length_groups: list[LengthGroup] = field(default_factory=list)

    def net_of(self, ref: str, pad: str) -> str | None:
        return self._pad_net.get((ref, pad))

    @property
    def fab(self):
        """The board house profile (fabs.py) for this board's layer count."""
        from .fabs import get_fab
        return get_fab(self.board.fab, self.board.layers)

    @property
    def copper_layers(self) -> list[str]:
        n = self.board.layers
        return ["F.Cu"] + [f"In{i}.Cu" for i in range(1, n - 1)] + ["B.Cu"]

    def _ground_and_rail(self) -> tuple[str | None, str | None]:
        gnd = next((n.name for n in sorted(self.nets.values(), key=lambda n: -len(n.pins)) if n.is_ground), None)
        rails = sorted((n for n in self.nets.values() if n.supply and not n.is_ground and len(n.pins) >= 2),
                       key=lambda n: (-len(n.pins), n.name))
        return gnd, (rails[0].name if rails else None)

    def plane_nets(self) -> dict[str, str]:
        """Inner layer -> net poured over it.

        4 layers: In1 ground plane, In2 routing + main-supply pour (or a second plane: ``board.planes``).
        6 layers: In1 and In4 ground planes (outer layers both sit over ground, so impedances match),
        In2 routing + ground pour, In3 routing + main-supply pour."""
        n = self.board.layers
        if n < 4:
            return {}
        gnd, rail = self._ground_and_rail()
        planes = [p for p in self.board.planes if p in self.nets]
        if n == 4:
            if not planes:
                planes = [p for p in (gnd, rail or gnd) if p]
            if not planes:
                return {}
            return {"In1.Cu": planes[0], "In2.Cu": planes[1] if len(planes) > 1 else planes[0]}
        first = planes[0] if planes else gnd
        last = planes[1] if len(planes) > 1 else first
        out = {}
        if first:
            out["In1.Cu"] = first
            out["In2.Cu"] = gnd or first
        if rail or gnd:
            out["In3.Cu"] = rail or gnd
        if last:
            out["In4.Cu"] = last
        return out

    def solid_planes(self) -> set[str]:
        """Inner layers kept free of tracks: In1 on 4 layers (and In2 when ``board.planes`` names two
        nets), In1 and In4 on 6 layers. The other inner layers are routed, their spare area poured."""
        if self.board.layers == 4:
            return {"In1.Cu", "In2.Cu"} if len(self.board.planes) >= 2 else {"In1.Cu"}
        if self.board.layers == 6:
            return {"In1.Cu", "In4.Cu"}
        return set()

    def __post_init__(self):
        self._pad_net: dict[tuple[str, str], str] = {}
        for net in self.nets.values():
            for ref, pad in net.pins:
                self._pad_net[(ref, pad)] = net.name


def _num(v, what: str, errors: list[str]) -> float | None:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        errors.append(f"{what}: expected a number, got {v!r}")
        return None


def load_spec_dict(source: str | Path | dict) -> tuple[dict, Path | None]:
    if isinstance(source, dict):
        return source, None
    path = Path(source)
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        data = json.loads(text)
    else:
        data = yaml.safe_load(text)
    if not isinstance(data, dict):
        raise DesignError([f"{path}: top level must be a mapping with `parts:` and `nets:`"])
    return data, path


def _pad_track_limits(components: dict, pad_owner: dict, clearance: float) -> dict[tuple[str, str], float]:
    """(ref, pad) -> widest track that can leave that pad without violating clearance to a neighbour."""
    out: dict[tuple[str, str], float] = {}
    for ref, c in components.items():
        pads = [p for p in c.footprint.pads if p.is_copper and p.number and p.kind == "smd"]
        if len(pads) < 2:
            continue
        for p in pads:
            net = pad_owner.get((ref, p.number))
            if net is None:
                continue
            best = 99.0
            for q in pads:
                if q is p or q.number == p.number or pad_owner.get((ref, q.number)) == net:
                    continue
                dx, dy = q.x - p.x, q.y - p.y
                d = (dx * dx + dy * dy) ** 0.5
                if d < 1e-6 or d > 3.0:
                    continue
                ux, uy = abs(dx) / d, abs(dy) / d
                qw, qh = (q.h, q.w) if int(round(q.angle)) % 180 == 90 else (q.w, q.h)
                half = ux * qw / 2 + uy * qh / 2           # neighbour extent towards this pad
                best = min(best, 2 * (d - half - clearance))
            key = (ref, p.number)
            out[key] = min(out.get(key, 99.0), best)
    return out


def _parse_pin_ref(token: str) -> tuple[str, str] | None:
    s = str(token).strip()
    if "." not in s:
        return None
    ref, pin = s.split(".", 1)
    return ref.strip(), pin.strip()


def _lookup_pin(rp: ResolvedPart, pin: str) -> list[str] | None:
    if pin in rp.pins:
        return rp.pins[pin]
    low = pin.lower()
    hits = [k for k in rp.pins if k.lower() == low]
    if len(hits) == 1:
        return rp.pins[hits[0]]
    return None


CUTOUT_EDGE = 1.0      # mm of board left between a cut-out and the board edge


def cutout_points(cut: tuple) -> list[tuple[float, float]]:
    """A cut-out's outline as points (circles sampled)."""
    import math
    kind, g = cut
    if kind == "circle":
        cx, cy, r = g
        return [(cx + r * math.cos(2 * math.pi * i / 48), cy + r * math.sin(2 * math.pi * i / 48)) for i in range(48)]
    return list(g)


def _check_cutouts(board: BoardSpec, errors: list[str]) -> None:
    """Cut-outs must sit inside the board (a cut that reaches the edge would be a notch in the outline)."""
    import math
    if not board.cutouts or board.width is None or board.height is None:
        return
    W, H, e = board.width, board.height, CUTOUT_EDGE
    inner = None
    if board.shape == "polygon":
        from .geometry import offset_polygon
        inner = offset_polygon(board.outline, e)
    for i, cut in enumerate(board.cutouts):
        pts = cutout_points(cut)
        if board.shape == "round":
            ok = all(math.hypot(x - W / 2, y - H / 2) <= W / 2 - e for x, y in pts)
        elif inner is not None:
            from .geometry import point_in_polygon
            ok = all(point_in_polygon(x, y, inner) for x, y in pts)
        else:
            ok = all(e <= x <= W - e and e <= y <= H - e for x, y in pts)
        if not ok:
            errors.append(f"board.cutouts[{i}]: must lie inside the board with at least {e:g} mm of board "
                          f"around it (coordinates from the top-left corner, in mm)")


def _parse_length_groups(raw, nets: dict, pairs: list, errors: list[str]) -> list[LengthGroup]:
    """`length_groups: {LCD: {nets: [LCD_D0, ..., LCD_PCLK], max_skew: 5}, ADDR: {nets: "A*"}}` -- net
    names or glob patterns (``*``, ``?``, ``[0-9]``); a bare list is ``{nets: [...]}``."""
    import fnmatch
    if raw is None:
        return []
    if not isinstance(raw, dict):
        errors.append("length_groups: name -> {nets: [NET, ...] or \"PATTERN*\", max_skew: mm}")
        return []
    out: list[LengthGroup] = []
    seen: dict[str, str] = {}
    pair_nets = {n for dp in pairs for n in (dp.p, dp.n)}
    for gname, g in raw.items():
        g = {"nets": g} if isinstance(g, (list, str)) else (g if isinstance(g, dict) else {})
        pats = g.get("nets")
        pats = [pats] if isinstance(pats, str) else pats
        if not isinstance(pats, list) or not pats:
            errors.append(f"length_groups.{gname}: needs `nets: [NET, ...]` (names or patterns like LCD_D*)")
            continue
        names: list[str] = []
        for pat in pats:
            hit = [n for n in nets if fnmatch.fnmatchcase(n, str(pat))] if any(ch in str(pat) for ch in "*?[") else \
                ([str(pat)] if str(pat) in nets else [])
            if not hit:
                errors.append(f"length_groups.{gname}: no net called or matching {pat!r}")
            names += [n for n in hit if n not in names]
        try:
            skew = float(g.get("max_skew", 2.5))
        except (TypeError, ValueError):
            skew = -1.0
        if skew <= 0:
            errors.append(f"length_groups.{gname}.max_skew: a length in mm, e.g. 2.5")
            continue
        for n in names:
            if n in pair_nets:
                errors.append(f"length_groups.{gname}: {n} is in a differential pair, which is matched on its own")
            elif n in seen:
                errors.append(f"length_groups.{gname}: {n} is already in length group {seen[n]}")
            elif nets[n].is_ground or nets[n].supply:
                errors.append(f"length_groups.{gname}: {n} is a power net; length groups are for signals")
            seen.setdefault(n, str(gname))
        if len(names) < 2:
            errors.append(f"length_groups.{gname}: needs at least two nets")
            continue
        out.append(LengthGroup(str(gname), names, skew))
    return out


# IPC-2221B table 6-1, B2: bare external conductors, sea level to 3050 m (volts up to -> mm)
IPC_B2 = ((15, 0.1), (30, 0.1), (50, 0.6), (100, 0.6), (150, 0.6), (170, 1.25), (250, 1.25), (300, 1.25),
          (500, 2.5))


def hv_clearance(volts: float) -> float:
    """Copper-to-copper spacing IPC-2221B asks for bare outer conductors at ``volts``."""
    for top, c in IPC_B2:
        if volts <= top:
            return c
    return round(2.5 + (volts - 500) * 0.005, 2)


def current_width(amps: float, rise: float = 10.0, copper_um: float = 35.0) -> float:
    """IPC-2221 outer-layer track width (mm) for ``amps`` at a ``rise`` °C temperature rise."""
    area_mil2 = (amps / (0.048 * rise ** 0.44)) ** (1 / 0.725)
    return area_mil2 / (copper_um / 25.4) * 0.0254


def _currents_and_voltages(data: dict, nets: dict, rules: Rules, errors: list[str], warnings: list[str]) -> None:
    """`currents: {VMOT: 3}` sizes a net's tracks (IPC-2221, +10 °C, 1 oz outer); `voltages: {HV: 48}` (or a
    name like VIN_48V) gives nets above 30 V the IPC-2221B clearance for their copper."""
    from .scope import net_voltage
    for key, apply in (("currents", "current"), ("voltages", "voltage")):
        raw = data.get(key)
        if raw is None:
            continue
        if not isinstance(raw, dict):
            errors.append(f"{key}: map net names to {'amps' if key == 'currents' else 'volts'}, e.g. "
                          f"{{{'VMOT: 3' if key == 'currents' else 'HV: 48'}}}")
            continue
        for name, v in raw.items():
            name = str(name)
            if name not in nets:
                close = [n for n in nets if n.upper() == name.upper()]
                errors.append(f"{key}: {name!r} is not a net of this design" + (f" (did you mean {close[0]!r}?)"
                                                                               if close else ""))
                continue
            x = _num(v, f"{key}.{name}", errors)
            if x is None:
                continue
            if apply == "current" and not 0 < x <= 20:
                errors.append(f"currents.{name}: {v!r} A -- give 0.01-20 A; more needs a copper pour or a bus bar "
                              f"laid out by hand")
                continue
            if apply == "voltage" and not 0 < x <= 1000:
                errors.append(f"voltages.{name}: {v!r} V -- give the highest voltage on the net (0-1000 V)")
                continue
            setattr(nets[name], apply, x)
    for net in nets.values():
        if net.current is not None and not net.is_ground:
            need = current_width(net.current)
            base = rules.power_track if net.klass == "Power" else rules.track
            w = max(base, math.ceil(need / 0.05 - 1e-9) * 0.05)
            if w > 3.0:
                warnings.append(f"currents.{net.name}: {net.current:g} A needs {need:.1f} mm on 1 oz copper; pcbsmith "
                                f"routes 3 mm -- widen it into a pour in KiCad or order 2 oz copper")
                w = 3.0
            net.width = round(w, 3)
        elif net.current is not None:
            warnings.append(f"currents.{net.name}: the ground pour carries it -- check the pour has no narrow necks")
        if net.voltage is None:
            net.voltage = net_voltage(net.name)
        if net.voltage is not None and net.voltage > 30 and not net.is_ground:
            net.clearance = max(rules.clearance, hv_clearance(net.voltage))


def check_tool_pin(pin, running: str | None = None) -> str | None:
    """`pcbsmith: "0.5"` (any 0.5.x) or `"0.5.1"` (exactly) in a spec: the version its board was reviewed
    with. Placement and routing can change between versions, so another version is an error."""
    from .version import __version__
    running = running or __version__
    want = repr(pin) if isinstance(pin, float) else str(pin).strip().lstrip("=v")
    m = re.fullmatch(r"(\d+)\.(\d+)(?:\.(\d+))?", want)
    if not m:
        return (f"pcbsmith: {pin!r} -- pin the version as \"0.5\" (any 0.5.x) or \"0.5.1\" (exactly), in quotes")
    want_parts = [int(g) for g in m.groups() if g is not None]
    have = [int(x) for x in re.match(r"(\d+)\.(\d+)\.?(\d*)", running).groups() if x != ""]
    if have[:len(want_parts)] == want_parts:
        return None
    spec = f"{want}.*" if len(want_parts) == 2 else want
    return (f"this spec pins pcbsmith {want} (`pcbsmith:`) but {running} is running -- placement and routing can "
            f"differ between versions, so the reviewed board would change. Use that version "
            f"(`pip install \"pcbsmith=={spec}\"`, `uvx --from \"pcbsmith=={spec}\" pcbsmith`, or the "
            f"ghcr.io/wellkilo/pcbsmith:{want} image), or update the pin and review the board again")


def _shape_check(data: dict) -> dict:
    """The sections everything else builds on must have the right shape before `matrix:`, `ring:` and
    `test_points:` add to them: parts and nets mappings (a net given as one string of pins becomes a list),
    lists where lists go."""
    errors = []
    for key, what in (("parts", "parts: a mapping of reference -> part, e.g. R1: {part: resistor, value: 1k}"),
                      ("nets", "nets: a mapping of net name -> list of pins, e.g. GND: [U1.GND, C1.2]"),
                      ("board", "board: a mapping, e.g. {size: [40, 30]}"),
                      ("rules", "rules: a mapping, e.g. {track: 0.25}")):
        if data.get(key) is not None and not isinstance(data[key], dict):
            errors.append(what)
    for key in ("power_nets",):
        if data.get(key) is not None and not isinstance(data[key], (list, str)):
            errors.append(f"{key}: a list of net names, e.g. [VBAT, VIN_12V]")
    for name, members in (data.get("nets") if isinstance(data.get("nets"), dict) else {}).items():
        if not isinstance(members, (list, tuple, str)):
            errors.append(f"nets.{name}: expected a list like [U1.VCC, C1.1]")
    if errors:
        raise DesignError(errors)
    if isinstance(data.get("power_nets"), str):
        data = {**data, "power_nets": [data["power_nets"]]}
    nets = data.get("nets")
    if nets and any(isinstance(v, str) for v in nets.values()):
        data = {**data, "nets": {k: ([m for m in re.split(r"[\s,]+", v) if m] if isinstance(v, str) else v)
                                 for k, v in nets.items()}}
    return data


def load_design(source: str | Path | dict, kicad: KiCadLibrary | None = None,
                parts: PartLibrary | None = None, board_overrides: dict | None = None) -> Design:
    data, path = load_spec_dict(source)
    if board_overrides:
        data = dict(data)
        board = data.get("board") if isinstance(data.get("board"), dict) else {}
        data["board"] = {**board, **{k: v for k, v in board_overrides.items() if v is not None}}
    kicad = kicad or KiCadLibrary()
    parts = parts or PartLibrary()
    data = _shape_check(data)
    from .keyboard import expand_matrix
    from .modules import expand_modules
    from .patterns import expand_ring, expand_test_points
    data, errors, warnings = expand_modules(data, base_dir=path.parent if path else None)
    data, e1, w1 = expand_matrix(data)                 # `matrix:` -> switches, diodes, row/col nets
    data, e2, w2 = expand_ring(data)                   # `ring:` -> parts on a circle, chained
    data, e3, w3 = expand_test_points(data)            # `test_points:` -> a test pad per net
    errors += e1 + e2 + e3
    warnings += w1 + w2 + w3

    for k in data:
        if k not in KNOWN_TOP:
            warnings.append(f"unknown top-level key {k!r} ignored")

    if data.get("pcbsmith") is not None:
        problem = check_tool_pin(data["pcbsmith"])
        if problem:
            errors.append(problem)

    name = str(data.get("name") or (path.stem if path else "board"))
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "-", name).strip("-") or "board"
        warnings.append(f"name {name!r} contains characters unsafe for file names; using {safe!r}")
        name = safe

    # ---------------------------------------------------------------- board
    b = data.get("board") or {}
    if not isinstance(b, dict):
        errors.append("board: must be a mapping, e.g. {size: [40, 30]}")
        b = {}
    for k in b:
        if k not in KNOWN_BOARD:
            warnings.append(f"board.{k}: unknown key ignored")
    board = BoardSpec()
    size = b.get("size")
    if size is not None:
        if isinstance(size, (list, tuple)) and len(size) == 2:
            board.width, board.height = _num(size[0], "board.size[0]", errors), _num(size[1], "board.size[1]", errors)
        elif isinstance(size, str) and re.fullmatch(r"\s*[\d.]+\s*[xX×]\s*[\d.]+\s*(mm)?\s*", size):
            w, h = re.split(r"[xX×]", size.replace("mm", ""))
            board.width, board.height = float(w), float(h)
        else:
            errors.append(f"board.size: expected [width, height] in mm, got {size!r}")
    if b.get("width") is not None:
        board.width = _num(b["width"], "board.width", errors)
    if b.get("height") is not None:
        board.height = _num(b["height"], "board.height", errors)
    shape = str(b.get("shape", "rect")).lower()
    if shape in ("round", "circle", "circular"):
        board.shape = "round"
        if b.get("diameter") is not None:
            board.width = board.height = _num(b["diameter"], "board.diameter", errors)
        if board.width is not None and board.height is not None and abs(board.width - board.height) > 1e-6:
            errors.append("board.shape round: give the diameter, e.g. `size: [50, 50]` or `diameter: 50`")
        elif (board.width is None) != (board.height is None):
            board.width = board.height = board.width or board.height
    elif shape not in ("rect", "rectangle"):
        errors.append(f"board.shape: rect (default) or round, got {shape!r}")
    outline = b.get("outline")
    if isinstance(outline, (str, dict)):
        # a drawing: an .svg file (next to the spec) or inline SVG path data in mm
        from .svgshape import SvgError, outline_from_path, outline_from_svg
        fit = (board.width, board.height) if (board.width or board.height) else None
        try:
            if isinstance(outline, dict):
                if not isinstance(outline.get("path"), str):
                    raise SvgError("board.outline: a list of [x, y] corners, an .svg file, or "
                                   "{path: 'M 0 0 H 40 V 30 H 0 Z'} (SVG path data in mm)")
                pts, holes, notes = outline_from_path(outline["path"], fit)
            else:
                f = Path(outline).expanduser()
                if not f.is_absolute():
                    f = (path.parent if path else Path.cwd()) / f
                if f.suffix.lower() != ".svg":
                    raise SvgError(f"board.outline: {outline!r} -- give an .svg file or a list of [x, y] corners")
                pts, holes, notes = outline_from_svg(f, fit)
        except SvgError as e:
            errors.append(str(e))
        else:
            warnings += notes
            board.shape = "polygon"
            board.outline = pts
            board.width = max(x for x, _ in pts)
            board.height = max(y for _, y in pts)
            board.cutouts += [("polygon", h) for h in holes]
    elif outline is not None:
        try:
            pts = [(float(p[0]), float(p[1])) for p in outline]
        except (TypeError, ValueError, IndexError, KeyError):
            pts = []
        if len(pts) < 3 or any(x < 0 or y < 0 for x, y in pts):
            errors.append("board.outline: a list of at least 3 [x, y] corners in mm (from the top-left, "
                          "x right, y down), e.g. [[0, 0], [60, 0], [60, 40], [30, 55], [0, 40]]")
        else:
            board.shape = "polygon"
            board.outline = pts[:-1] if pts[0] == pts[-1] else pts
            board.width = max(x for x, _ in pts)
            board.height = max(y for _, y in pts)
    for dim in (board.width, board.height):
        if dim is not None and not 5 <= dim <= 500:
            errors.append(f"board size {dim} mm is out of range (5..500 mm)")
    try:
        layers = int(b.get("layers", 2))
    except (TypeError, ValueError):
        layers = 0
    if layers not in (2, 4, 6):
        errors.append(f"board.layers: 2, 4 or 6, got {b.get('layers')!r}")
    board.layers = layers if layers in (2, 4, 6) else 2
    from .fabs import FABS, get_fab
    fab_key = str(b.get("fab", "jlcpcb")).lower().replace(" ", "").replace("-", "")
    fab_key = {"jlc": "jlcpcb", "osh": "oshpark", "oshpark": "oshpark", "pcbway": "pcbway"}.get(fab_key, fab_key)
    if fab_key not in FABS:
        errors.append(f"board.fab: one of {', '.join(FABS)}, got {b.get('fab')!r}")
        fab_key = "jlcpcb"
    board.fab = fab_key
    fab = get_fab(fab_key, board.layers)
    if board.layers > fab.max_layers:
        errors.append(f"board.layers: {fab.name} makes up to {fab.max_layers} layers in its standard service")
    planes = b.get("planes")
    if planes is not None:
        planes = [planes] if isinstance(planes, str) else planes
        if not isinstance(planes, list) or not 1 <= len(planes) <= 2:
            errors.append("board.planes: up to two net names for the solid planes, e.g. [GND, +3V3]")
        else:
            board.planes = [str(p) for p in planes]
            if board.layers == 2:
                warnings.append("board.planes: inner planes need `layers: 4` or `6`; ignored")
    board.thickness = _num(b.get("thickness", 1.6), "board.thickness", errors) or 1.6
    board.margin = _num(b.get("margin", board.margin), "board.margin", errors) or board.margin
    board.corner_radius = _num(b.get("corner_radius", 0), "board.corner_radius", errors) or 0.0
    board.ground_pour = bool(b.get("ground_pour", True))
    board.pin_labels = bool(b.get("pin_labels", True))
    cutouts = b.get("cutouts") or []
    if not isinstance(cutouts, list):
        errors.append("board.cutouts: a list, e.g. [{circle: [20, 15, 4]}]")
        cutouts = []
    for i, cut in enumerate(cutouts):
        try:
            if isinstance(cut, dict) and "circle" in cut:
                cx, cy, r = (float(v) for v in cut["circle"])
                if r <= 0:
                    raise ValueError
                board.cutouts.append(("circle", (cx, cy, r)))
            elif isinstance(cut, dict) and "rect" in cut:
                x0, y0, x1, y1 = (float(v) for v in cut["rect"])
                x0, x1, y0, y1 = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
                if x1 - x0 <= 0 or y1 - y0 <= 0:
                    raise ValueError
                board.cutouts.append(("polygon", [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]))
            elif isinstance(cut, dict) and "polygon" in cut and len(cut["polygon"]) >= 3:
                board.cutouts.append(("polygon", [(float(x), float(y)) for x, y in cut["polygon"]]))
            else:
                raise ValueError
        except (TypeError, ValueError):
            errors.append(f"board.cutouts[{i}]: {{circle: [x, y, r]}}, {{rect: [x0, y0, x1, y1]}} or "
                          f"{{polygon: [[x, y], ...]}} in mm")
    _check_cutouts(board, errors)
    if b.get("text") is not None:
        board.text = str(b["text"]).strip()
        if len(board.text) > 40:
            errors.append("board.text: one short line (up to 40 characters), e.g. 'MACROPAD rev1'")
    on = b.get("order_number")
    if on not in (None, False):
        side = "bottom" if on is True else str(on).lower()
        if side not in ("top", "bottom"):
            errors.append("board.order_number: true (bottom silkscreen), top or bottom -- where JLCPCB prints "
                          "its order number")
        elif fab.key != "jlcpcb":
            warnings.append(f"board.order_number: a JLCPCB option ({fab.name} prints no order number); ignored")
        else:
            board.order_number = side
    color = str(b.get("color", fab.default_color)).lower()
    if color not in BOARD_COLORS:
        errors.append(f"board.color: one of {', '.join(BOARD_COLORS)} (solder mask colours), got {color!r}")
    elif color not in fab.colors:
        warnings.append(f"board.color: {fab.name} offers {', '.join(fab.colors)} solder mask; using {fab.default_color}")
        board.color = fab.default_color
    else:
        board.color = color
    mh = b.get("mounting_holes")
    if mh:
        mh_s = str(mh).lower()
        if mh_s in ("true", "yes", "m3"):
            board.mounting_holes = "m3"
        else:
            errors.append(f"board.mounting_holes: only 'm3' is supported, got {mh!r}")

    # ---------------------------------------------------------------- rules
    r = data.get("rules") or {}
    rules = Rules()
    # the fab's limits set the defaults: the narrowest track, the thin "Fine" class, the default via

    def up(v: float) -> float:                             # round up to 0.005 mm
        return math.ceil(v * 200 - 1e-6) / 200
    rules.min_track = fab.min_track
    rules.fine_track = max(rules.fine_track, up(fab.min_track))
    rules.fine_clearance = max(rules.fine_clearance, up(fab.min_clearance))
    rules.via_drill = max(rules.via_drill, fab.min_via_drill)
    rules.via_diameter = max(rules.via_diameter, up(rules.via_drill + 2 * fab.min_via_ring))
    if not isinstance(r, dict):
        errors.append("rules: must be a mapping")
        r = {}
    for k in r:
        if k not in KNOWN_RULES:
            warnings.append(f"rules.{k}: unknown key ignored")
    rules.track = _num(r.get("track", r.get("track_width", rules.track)), "rules.track", errors) or rules.track
    rules.power_track = _num(r.get("power_track", rules.power_track), "rules.power_track", errors) or rules.power_track
    rules.clearance = _num(r.get("clearance", rules.clearance), "rules.clearance", errors) or rules.clearance
    rules.edge_clearance = _num(r.get("edge_clearance", rules.edge_clearance), "rules.edge_clearance", errors) or rules.edge_clearance
    rules.placement_gap = _num(r.get("placement_gap", rules.placement_gap), "rules.placement_gap", errors) or rules.placement_gap
    rules.near_gap = _num(r.get("near_gap", rules.near_gap), "rules.near_gap", errors) or rules.near_gap
    via = r.get("via")
    if isinstance(via, dict):
        rules.via_diameter = _num(via.get("diameter", rules.via_diameter), "rules.via.diameter", errors) or rules.via_diameter
        rules.via_drill = _num(via.get("drill", rules.via_drill), "rules.via.drill", errors) or rules.via_drill
    rules.via_diameter = _num(r.get("via_diameter", rules.via_diameter), "rules.via_diameter", errors) or rules.via_diameter
    rules.via_drill = _num(r.get("via_drill", rules.via_drill), "rules.via_drill", errors) or rules.via_drill
    # the fab's standard capabilities (fabs.py)
    if rules.track < fab.min_track - 1e-9:
        errors.append(f"rules.track {rules.track} mm is below {fab.name}'s {fab.min_track:g} mm minimum")
    if rules.clearance < fab.min_clearance - 1e-9:
        errors.append(f"rules.clearance {rules.clearance} mm is below {fab.name}'s {fab.min_clearance:g} mm minimum")
    rules.hdi = bool(r.get("hdi", False))
    if rules.hdi and board.layers < 4:
        errors.append("rules.hdi: blind/buried vias need `board.layers: 4` or `6`")
    if rules.hdi and not fab.hdi:
        errors.append(f"rules.hdi: laser/buried vias as pcbsmith writes them are JLCPCB's HDI service; "
                      f"not with fab: {board.fab}")
    if rules.via_drill < fab.min_via_drill - 1e-9:
        errors.append(f"rules.via drill {rules.via_drill} mm is below {fab.name}'s {fab.min_via_drill:g} mm standard minimum")
    if board.fab == "aisler" and rules.via_drill > 0.45 + 1e-9:
        errors.append("rules.via drill: AISLER drills vias of 0.3-0.45 mm")
    ring = max(0.125, fab.min_via_ring)
    if rules.via_diameter - rules.via_drill < 2 * ring - 1e-9:
        errors.append(f"rules.via: annular ring too small for {fab.name} (diameter - drill must be >= {2 * ring:g} mm)")

    # ---------------------------------------------------------------- parts
    raw_parts = data.get("parts") or {}
    if not isinstance(raw_parts, dict) or not raw_parts:
        errors.append("parts: must be a non-empty mapping of reference -> part, e.g. R1: {part: resistor, value: 10k}")
        raw_parts = {}
    components: dict[str, Component] = {}
    for ref, entry in raw_parts.items():
        ref = str(ref)
        if isinstance(entry, str):
            entry = {"part": entry}
        if not isinstance(entry, dict):
            errors.append(f"parts.{ref}: must be a mapping like {{part: resistor, value: 10k}}")
            continue
        if not REF_RE.match(ref):
            errors.append(f"parts.{ref}: reference must be letters followed by a number (R1, U2, J3)")
            continue
        for k in entry:
            if k not in KNOWN_PART:
                warnings.append(f"parts.{ref}.{k}: unknown key ignored")
        try:
            rp = parts.resolve(ref, entry, kicad)
        except PartError as e:
            errors.append(str(e))
            continue
        warnings.extend(rp.warnings)
        hint = Hint()
        at = entry.get("at")
        if at is not None:
            if isinstance(at, str) and at.lower() in EDGES:
                hint.edge = at.lower()
            elif isinstance(at, (list, tuple)) and len(at) in (2, 3):
                try:
                    hint.at = (float(at[0]), float(at[1]))
                    if len(at) == 3:
                        hint.rot = float(at[2])
                except (TypeError, ValueError):
                    errors.append(f"parts.{ref}.at: expected [x, y] or [x, y, rotation] in mm")
            else:
                errors.append(f"parts.{ref}.at: expected [x, y], [x, y, rotation] or an edge name {EDGES}")
        rot = entry.get("rot", entry.get("rotation"))
        if rot is not None:
            try:
                hint.rot = float(rot)
            except (TypeError, ValueError):
                errors.append(f"parts.{ref}.rot: expected degrees")
        if entry.get("edge"):
            e_ = str(entry["edge"]).lower()
            if e_ not in EDGES:
                errors.append(f"parts.{ref}.edge: must be one of {EDGES}")
            else:
                hint.edge = e_
        if entry.get("near"):
            hint.near = str(entry["near"])
        if entry.get("block"):
            hint.block = str(entry["block"])
        side = str(entry.get("side", "top")).lower()
        if side not in ("top", "front", "bottom", "back"):
            errors.append(f"parts.{ref}.side: must be top or bottom")
        hint.side = "bottom" if side in ("bottom", "back") else "top"
        try:
            fp = kicad.footprint(rp.footprint_id)
            if not isinstance(entry.get("thermal_vias", True), bool):
                raise ValueError("thermal_vias must be true or false")
            if entry.get("thermal_vias") is False:
                fp = fp.without_thermal_vias()
        except Exception as e:  # already reported by resolve normally
            errors.append(f"parts.{ref}: {e}")
            continue
        components[ref] = Component(ref=ref, part=rp, footprint=fp, hint=hint)

    # near targets must exist
    for c in components.values():
        if c.hint.near:
            tgt = c.hint.near.split(".", 1)[0]
            if tgt not in components and tgt in raw_parts:
                continue
            if tgt not in components:
                errors.append(f"parts.{c.ref}.near: unknown reference {tgt!r}")
            elif tgt == c.ref:
                errors.append(f"parts.{c.ref}.near: a part cannot be near itself")

    # ---------------------------------------------------------------- nets
    raw_nets = data.get("nets") or {}
    if not isinstance(raw_nets, dict):
        errors.append("nets: must be a mapping of net name -> list of pins, e.g. GND: [U1.GND, C1.2]")
        raw_nets = {}
    power_names = {str(n) for n in (data.get("power_nets") or [])}
    nets: dict[str, Net] = {}
    pad_owner: dict[tuple[str, str], str] = {}
    for net_name, members in raw_nets.items():
        net_name = str(net_name)
        if not re.fullmatch(r"[^\s()\"']+", net_name):
            errors.append(f"nets.{net_name!r}: net names cannot contain spaces, quotes or parentheses")
            continue
        if isinstance(members, str):
            members = [m for m in re.split(r"[\s,]+", members) if m]
        if not isinstance(members, (list, tuple)):
            errors.append(f"nets.{net_name}: expected a list like [U1.VCC, C1.1]")
            continue
        pins: list[tuple[str, str]] = []
        for i, tok in enumerate(members):
            pr = _parse_pin_ref(tok)
            if pr is None:
                errors.append(f"nets.{net_name}[{i}]: {tok!r} is not REF.PIN (e.g. U1.VCC or R3.2)")
                continue
            ref, pin = pr
            comp = components.get(ref)
            if comp is None:
                if ref not in raw_parts:
                    hint = [k for k in components if k.upper() == ref.upper()]
                    errors.append(f"nets.{net_name}[{i}]: unknown part {ref!r}" + (f" (did you mean {hint[0]}?)" if hint else ""))
                continue
            pads = _lookup_pin(comp.part, pin)
            if pads is None:
                amb = comp.part.ambiguous.get(pin)
                if amb:
                    errors.append(f"nets.{net_name}[{i}]: {ref}.{pin} is ambiguous on {comp.part.value} "
                                  f"(several units share it); use one of: {', '.join(ref + '.' + a for a in amb)}")
                else:
                    names = [k for k in comp.part.pins if not k.isdigit()]
                    nums = [k for k in comp.part.pins if k.isdigit()]
                    shown = ", ".join(sorted(names)[:40]) or "(only pad numbers)"
                    errors.append(f"nets.{net_name}[{i}]: {ref} ({comp.part.value}, {comp.part.footprint_id}) has no "
                                  f"pin {pin!r}. Pin names: {shown}; pad numbers: {', '.join(sorted(nums, key=int)[:20])}"
                                  + (" ..." if len(nums) > 20 else ""))
                continue
            if pin.upper() == "NC" or pin.upper().startswith("NC") and pin.upper()[2:].isdigit():
                warnings.append(f"nets.{net_name}: {ref}.{pin} is a no-connect pin")
            for pad in pads:
                key = (ref, pad)
                if key in pad_owner and pad_owner[key] != net_name:
                    errors.append(f"{ref} pad {pad} ({ref}.{pin}) is in two nets: {pad_owner[key]!r} and {net_name!r} "
                                  f"-- merge them into one net if they really are the same signal")
                    continue
                if key not in pad_owner:
                    pad_owner[key] = net_name
                    pins.append(key)
        if len({r for r, _ in pins}) < 2 and pins:
            warnings.append(f"nets.{net_name}: connects only one part ({pins[0][0]}); is a pin missing?")
        supply = bool(net_name in power_names or POWER_NET_RE.match(net_name))
        nets[net_name] = Net(name=net_name, pins=pins, klass="Power" if supply else "Default", supply=supply)

    _currents_and_voltages(data, nets, rules, errors, warnings)

    # fine-pitch pads: a net whose pads cannot take its class width (track would violate clearance to the
    # neighbouring pad) is demoted -- Power -> Default width, or to the thin "Fine" class (QFN/TSSOP pins)
    limits = _pad_track_limits(components, pad_owner, rules.clearance)
    demoted, necked = [], []
    for net in nets.values():
        if net.is_ground:
            continue
        lim = min((limits.get(k, 99.0) for k in net.pins), default=99.0)
        width = net.width or (rules.power_track if net.klass == "Power" else rules.track)
        if lim + 1e-9 >= width:
            continue
        if net.width is not None:          # sized for its current: keep it, the router necks down at the pads
            necked.append(f"{net.name} ({width:g} mm, {max(lim, rules.min_track):.2f} mm at the pads)")
            continue
        if net.klass == "Power" and lim + 1e-9 >= rules.track:
            net.klass = "Default"
        else:
            net.klass = "Fine"
        demoted.append(f"{net.name}->{net.klass}")
    if any(d.endswith("Fine") for d in demoted):
        rules.fine_track = max(rules.min_track, min(rules.fine_track, rules.track))

    for p in board.planes:
        if p not in nets:
            errors.append(f"board.planes: {p!r} is not a net of this design")

    diff_pairs = _parse_diff_pairs(data.get("diff_pairs", "auto"), nets, errors, warnings)
    _size_diff_pairs(diff_pairs, board, rules, nets, components, pad_owner, warnings)
    length_groups = _parse_length_groups(data.get("length_groups"), nets, diff_pairs, errors)
    if necked:
        warnings.append(f"currents: {', '.join(necked)} -- these tracks narrow to fit fine-pitch pads; keep those "
                        f"necks short (the review checks the copper)")
    demoted = [d for d in demoted if nets[d.split("->")[0]].klass != "Diff"]   # pairs have their own class
    if demoted:
        warnings.append(f"fine-pitch pads: narrower tracks for {', '.join(demoted)} "
                        f"(Fine = {rules.fine_track:g} mm track / {rules.fine_clearance:g} mm clearance)")

    # required pins
    for c in components.values():
        for req in c.part.required:
            pads = _lookup_pin(c.part, req)
            if not pads:
                continue
            if not any((c.ref, p) in pad_owner for p in pads):
                warnings.append(f"{c.ref} ({c.part.value}): pin {req} is not connected to anything")

    if errors:
        raise DesignError(errors, warnings)
    design = Design(name=name, board=board, rules=rules, components=components, nets=nets, warnings=warnings,
                    description=str(data.get("description", "") or ""), source=path, diff_pairs=diff_pairs,
                    length_groups=length_groups)
    from .review import review
    design.warnings += review(design)        # circuit mistakes ERC cannot see (CC resistors, decoupling...)
    return design


_DP_RE = re.compile(r"^(.*?)(D\+|DP)(.*)$", re.IGNORECASE)


def _pair_name(p: str, n: str) -> str:
    i = 0
    while i < min(len(p), len(n)) and p[i] == n[i]:
        i += 1
    j = 0
    while j < min(len(p), len(n)) - i and p[-1 - j] == n[-1 - j]:
        j += 1
    head = p[:i]
    if head[-1:].upper() == "D":            # the D of D+/DP belongs to the pin, not the bus name
        head = head[:-1]
    head = head.rstrip("_-. ")
    tail = p[len(p) - j:].lstrip("_-. ") if j else ""
    return "_".join(x for x in (head or "USB", tail) if x)


def _parse_diff_pairs(raw, nets: dict[str, Net], errors: list[str], warnings: list[str]) -> list[DiffPair]:
    """`diff_pairs:` -- a list of [P, N] net names or {nets: [P, N], impedance, max_skew, gap}, or a
    mapping name -> either. Absent: USB-style names (X_DP/X_DM, X_D+/X_D-, DPn/DMn) are paired
    automatically; `diff_pairs: []` turns that off."""
    pairs: list[DiffPair] = []
    if raw == "auto":
        used: set[str] = set()
        for name in sorted(nets):
            m = _DP_RE.match(name)
            if not m or name in used or nets[name].supply or nets[name].is_ground:
                continue
            pre, tok, suf = m.groups()
            minus = {"D+": ["D-"], "d+": ["d-"]}.get(tok, [tok[0] + ("M" if tok[1].isupper() else "m"),
                                                          tok[0] + ("N" if tok[1].isupper() else "n")])
            partner = next((pre + t + suf for t in minus if pre + t + suf in nets), None)
            if partner and partner not in used and len(nets[name].pins) >= 2 and len(nets[partner].pins) >= 2:
                used |= {name, partner}
                pairs.append(DiffPair(name=_pair_name(name, partner), p=name, n=partner, auto=True))
        return pairs
    if not raw:
        return []
    items: list[tuple[str | None, object]] = []
    if isinstance(raw, dict):
        items = [(str(k), v) for k, v in raw.items()]
    elif isinstance(raw, list):
        items = [(None, v) for v in raw]
    else:
        errors.append("diff_pairs: expected a list such as [[USB_DP, USB_DM]]")
        return []
    seen: set[str] = set()
    for label, v in items:
        opts: dict = {}
        if isinstance(v, dict):
            opts = v
            v = v.get("nets")
        if not (isinstance(v, (list, tuple)) and len(v) == 2):
            errors.append(f"diff_pairs: {label or v!r}: expected two net names [P, N]")
            continue
        p, n = str(v[0]), str(v[1])
        bad = [x for x in (p, n) if x not in nets]
        if bad:
            errors.append(f"diff_pairs: unknown net(s) {', '.join(bad)}")
            continue
        if p == n or {p, n} & seen:
            errors.append(f"diff_pairs: {p}/{n}: a net can only be in one pair")
            continue
        seen |= {p, n}
        dp = DiffPair(name=str(opts.get("name") or label or _pair_name(p, n)), p=p, n=n)
        for key in ("impedance", "max_skew", "gap"):
            if opts.get(key) is not None:
                val = _num(opts[key], f"diff_pairs.{dp.name}.{key}", errors)
                if val is not None:
                    setattr(dp, key, val)
        dp.controlled = "gap" in opts   # remembered: the user fixed the gap
        if opts.get("coupled") is not None:
            dp.coupled = bool(opts["coupled"])
        pairs.append(dp)
    return pairs


def _size_diff_pairs(pairs: list[DiffPair], board: BoardSpec, rules: Rules, nets: dict[str, Net],
                     components: dict, pad_owner: dict, warnings: list[str]) -> None:
    """Pick width/gap per pair. 4-layer boards: solve for the target impedance over the In1 ground
    plane (JLC04161H-7628 stackup). 2-layer boards cannot control impedance (the reference plane is
    1.5 mm away), so pairs get the normal track width, a tight gap and length matching only."""
    if not pairs:
        return
    from .impedance import diff_z, outer_microstrip, solve_width
    m = outer_microstrip(board.layers, board.thickness)
    for dp in pairs:
        if dp.coupled is None:
            dp.coupled = board.layers >= 4
        user_gap = dp.controlled
        if board.layers >= 4:
            dp.gap = dp.gap if user_gap else 0.15
            try:
                dp.width = round(solve_width(dp.impedance, m, gap=dp.gap), 3)
            except ValueError:
                dp.width = rules.track
            dp.controlled = True
        else:
            dp.gap = dp.gap if user_gap else 0.15     # tight coupling (and room between QFN pins)
            # no impedance to aim for on 2 layers: keep the thin fine-pitch width if the pair touches
            # a QFN/TSSOP, so it escapes the pins as easily as any other signal
            fine = any(nets[n].klass == "Fine" for n in (dp.p, dp.n))
            dp.width = rules.fine_track if fine else rules.track
            dp.controlled = False
        limits = _pad_track_limits(components, pad_owner, dp.gap)
        lim = min((limits.get(k, 99.0) for net in (dp.p, dp.n) for k in nets[net].pins), default=99.0)
        if dp.width > lim + 1e-9:
            warnings.append(f"diff pair {dp.name}: fine-pitch pads limit the track to {max(lim, 0.127):.3g} mm "
                            f"(wanted {dp.width:.3g} mm for {dp.impedance:g} ohm)")
            dp.width = max(round(lim, 3), 0.127)
        dp.width = max(dp.width, 0.127)
        dp.est_impedance = round(diff_z(dp.width, dp.gap, m), 1)
        for net in (dp.p, dp.n):
            nets[net].klass = "Diff"
    rules.diff_track = min(dp.width for dp in pairs)
    rules.diff_gap = min(dp.gap for dp in pairs)
    auto = [dp for dp in pairs if dp.auto]
    if auto:
        warnings.append("differential pairs from net names: " + ", ".join(f"{dp.p}/{dp.n}" for dp in auto) +
                        " (length-matched; set `diff_pairs: []` to turn off)")
