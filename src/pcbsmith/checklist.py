"""Production review: a checklist made for one board, for the engineer who signs it off.

pcbsmith's output is a draft that passed DRC and ERC -- not a board anyone has checked. Before money
is spent, a person should look at the things automated checks cannot judge. This module works out
*which* things, for this board: the power tree, every pull resistor and its value, the reset/boot
circuits, how far each power pin's capacitor is, how much current the power tracks carry, the
crystal and antenna areas, every polarised part, the mechanical fit, the footprints that came from
LCSC and the placement rotations to compare with the fab's preview. Each item is a checkbox with what
pcbsmith measured; ``pcbsmith signoff`` accepts the board only when every box is ticked and the
board is still the one that was reviewed (its fingerprint, see :func:`board_fingerprint`).

It also writes a bring-up plan for the first boards (what to measure before and after power).
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .geometry import to_board
from .review import is_control_pin, is_power_pin, is_source_pin, kind_of, pin_names
from .scope import Scope, assess, net_voltage, part_current, track_current
from .spec import Component, Design

__all__ = ["Item", "Sheet", "SECTIONS", "build_sheet", "board_fingerprint", "board_fingerprints", "polarity_marks",
           "parse_ticks",
           "review_summary",
           "render_review_md", "render_bringup_md"]

SECTIONS = (("scope", "Is this a board for pcbsmith?"), ("schematic", "Schematic"), ("layout", "Layout"),
            ("parts", "Parts and assembly"), ("order", "First order"))
_SIMPLE = {"resistor", "capacitor", "inductor", "ferrite", "fuse", "led", "mechanical", "testpoint"}
_I2C = re.compile(r"^(?:.*_)?(?:I2C\d*_)?(SDA|SCL)\d*$", re.IGNORECASE)
_CC = re.compile(r"^(?:.*_)?CC[12]$", re.IGNORECASE)
_BOOT = [  # chip family (part text) -> pins that select the boot mode
    (re.compile(r"esp32-?(c2|c3|c5|c6|h2|p4)", re.I), re.compile(r"^(IO|GPIO)9$", re.I)),
    (re.compile(r"esp32", re.I), re.compile(r"^(IO|GPIO)0$", re.I)),
    (re.compile(r"rp2040|rp2350", re.I), re.compile(r"^QSPI_?SS(_?N)?$", re.I)),
    (re.compile(r"atmega\d+u\d", re.I), re.compile(r"^(HWB|PE2)$", re.I)),
    (re.compile(r".", re.I), re.compile(r"^(BOOT\d?|BOOTSEL|nBOOT\d?|PROG|ISP|UPDI)$", re.I)),
]


@dataclass
class Item:
    id: str                  # stable: ticks survive a rebuild of an unchanged board
    section: str
    title: str
    text: str                # what to check
    status: str = "check"    # ok: pcbsmith found nothing wrong (confirm) | check: needs eyes | warn: likely a problem
    details: list[str] = field(default_factory=list)


@dataclass
class Sheet:
    name: str
    scope: Scope
    items: list[Item] = field(default_factory=list)
    bringup: list[tuple[str, list[str]]] = field(default_factory=list)
    fingerprint: str = ""

    def counts(self) -> dict:
        out = {"ok": 0, "check": 0, "warn": 0}
        for it in self.items:
            out[it.status] = out.get(it.status, 0) + 1
        return out

    def to_dict(self) -> dict:
        return {"name": self.name, "fingerprint": self.fingerprint, "scope": self.scope.to_dict(),
                "counts": self.counts(), "items": [asdict(i) for i in self.items],
                "bringup": [{"step": t, "lines": lines} for t, lines in self.bringup]}


# ----------------------------------------------------------------------------- helpers

def _ohms(value: str) -> float | None:
    """'5.1k' / '5k1' / '4R7' / '10 kΩ' / '1M' -> ohms."""
    v = str(value).strip().replace("Ω", "").replace("ohm", "").replace(" ", "")
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([RrKkMm]?)(\d*)", v)
    if not m:
        return None
    whole, unit, frac = m.groups()
    mult = {"": 1, "r": 1, "k": 1e3, "m": 1e6}[unit.lower()]
    num = float(f"{whole}.{frac}") if frac and "." not in whole else float(whole)
    return num * mult


def _fmt_ohms(r: float) -> str:
    for div, unit in ((1e6, "M"), (1e3, "k")):
        if r >= div:
            return f"{r / div:g}{unit}"
    return f"{r:g} Ω"


class _Ctx:
    def __init__(self, design: Design, tracks, vias):
        self.d = design
        self.tracks = tracks or []
        self.vias = vias or []
        self.comps = design.components
        self.nets = design.nets
        self.pads_of: dict[str, list[str]] = {}
        for net in design.nets.values():
            for ref, pad in net.pins:
                self.pads_of.setdefault(ref, []).append(pad)
        self.placed = all(c.placed for c in design.components.values())
        self._kinds = {r: kind_of(c) for r, c in design.components.items()}
        # rails: supply-named nets, and any other net that reaches a chip's power pin (VM of a motor driver)
        self.rails = {n for n, net in design.nets.items() if not net.is_ground and (net.supply or any(
            self._kinds[r] not in _SIMPLE | {"connector", "crystal", "switch"} and is_power_pin(self.comps[r], p)
            for r, p in net.pins))}

    def kind(self, ref: str) -> str:
        return self._kinds[ref]

    def net(self, ref: str, pad: str) -> str | None:
        return self.d.net_of(ref, pad)

    def ground(self, n: str | None) -> bool:
        return n is not None and self.nets[n].is_ground

    def supply(self, n: str | None) -> bool:
        return n is not None and n in self.rails

    def other_nets(self, ref: str, pad: str) -> list[str]:
        return [self.net(ref, p) for p in self.pads_of.get(ref, []) if p != pad]

    def pad_xy(self, c: Component, number: str) -> tuple[float, float] | None:
        for p in c.footprint.pads:
            if p.number == number and p.is_copper:
                return to_board(p.x, p.y, c.x, c.y, c.rot, c.bottom)
        return None

    def caps_to_ground(self, net: str) -> list[tuple[Component, str]]:
        """(capacitor, its pad on ``net``) for capacitors between ``net`` and a ground."""
        out = []
        for ref, pad in self.nets[net].pins:
            c = self.comps[ref]
            if self.kind(ref) == "capacitor" and any(self.ground(o) for o in self.other_nets(ref, pad)):
                out.append((c, pad))
        return out

    def label(self, c: Component, pad: str) -> str:
        names = [n for n in pin_names(c, pad) if not n.isdigit() and n != pad]
        return f"{c.ref}.{names[0]}" if names else f"{c.ref} pad {pad}"

    def desc(self, c: Component) -> str:
        v = c.part.value or c.part.key
        return f"{c.ref} {v}" if v and v != c.ref else c.ref


def _dist(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _seg_hits_box(a, b, box, step: float = 0.2) -> bool:
    x0, y0, x1, y1 = box
    n = max(1, int(_dist(a, b) / step))
    for i in range(n + 1):
        t = i / n
        x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
        if x0 <= x <= x1 and y0 <= y <= y1:
            return True
    return False


def _seg_hits_poly(a, b, poly, step: float = 0.2) -> bool:
    from .geometry import point_in_polygon
    n = max(1, int(_dist(a, b) / step))
    return any(point_in_polygon(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n, poly)
               for i in range(n + 1))


def _court_box(c: Component) -> tuple[float, float, float, float]:
    from .geometry import local_box, translate_box
    boxes = [translate_box(local_box(b, c.rot, c.bottom), c.x, c.y) for b in c.footprint.rects]
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def _pitch(c: Component) -> float | None:
    pads = [p for p in c.footprint.pads if p.is_copper]
    if len(pads) < 8:
        return None
    best = math.inf
    for i, a in enumerate(pads):
        for b in pads[i + 1:]:
            if a.number == b.number:
                continue
            d = math.hypot(a.x - b.x, a.y - b.y)
            if 0.2 < d < best:
                best = d
    return round(best, 2) if best < math.inf else None


# ----------------------------------------------------------------------------- schematic

def _power_tree(x: _Ctx) -> tuple[list[str], list[str]]:
    """Indented lines source -> regulator -> rail, with each rail's loads and capacitors; and the
    supply nets nothing feeds."""
    from .spec import POWER_NET_RE
    supplies = [n for n in x.nets if x.supply(n)]
    feeders: dict[str, list[str]] = {n: [] for n in supplies}
    edges: dict[str, list[tuple[str, str]]] = {n: [] for n in supplies}     # net -> [(label, child net)]
    loads: dict[str, list[str]] = {n: [] for n in supplies}
    outputs: dict[str, set[str]] = {n: set() for n in supplies}               # refs feeding the net
    for c in x.comps.values():
        k = x.kind(c.ref)
        pads = x.pads_of.get(c.ref, [])
        on = {p: x.net(c.ref, p) for p in pads if x.supply(x.net(c.ref, p))}
        if not on:
            continue
        if k in ("connector", "battery", "testpoint"):
            by_net: dict[str, list[str]] = {}
            for p, n in on.items():
                by_net.setdefault(n, []).append(x.label(c, p).split(".", 1)[-1])
            for n, names in by_net.items():
                feeders[n].append(f"{c.ref} {c.part.value or k} ({', '.join(dict.fromkeys(names))})")
            continue
        if k in ("switch", "fuse", "ferrite", "diode", "inductor", "mosfet", "transistor", "protection"):
            nets_ = list(dict.fromkeys(on.values()))
            if len(nets_) == 2:                 # power passes through: orient later (from the fed side)
                a, b = nets_
                edges[a].append((f"{x.desc(c)}", b))
                edges[b].append((f"{x.desc(c)}", a))
            continue
        if k in _SIMPLE or k == "crystal":
            continue
        outs = {n for p, n in on.items() if _is_output(c, p)}
        ins = {n for p, n in on.items() if is_power_pin(c, p) and not _is_output(c, p)}
        amps = part_current(c)
        rating = f" ({amps:g} A)" if amps and amps >= 1 else (f" ({amps * 1000:g} mA)" if amps else "")
        for o in outs:                      # an MCU's internal regulator feeds a rail it also uses (RP2040 1V1)
            outputs[o].add(c.ref)
            for i in ins - outs:
                edges[i].append((f"{x.desc(c)}{rating}", o))
        for n in ins:
            names = [x.label(c, p).split(".", 1)[-1] for p, nn in on.items()
                     if nn == n and is_power_pin(c, p) and not _is_output(c, p)]
            loads[n].append(f"{c.ref} ({', '.join(dict.fromkeys(names))})")
    # nets listed in power_nets only for wider tracks (motor outputs) are no rails
    supplies = [n for n in supplies if loads[n] or outputs[n] or x.caps_to_ground(n) or POWER_NET_RE.match(n)
                or net_voltage(n)]
    # a connector on a regulated rail brings it out (a header for a sensor), it does not feed it
    brought_out = {n: feeders[n] for n in supplies if outputs[n] and feeders[n]}
    for n in brought_out:
        feeders[n] = []
    roots = [n for n in supplies if feeders[n]] or [n for n in supplies if outputs[n]]
    lines: list[str] = []
    seen: set[str] = set()

    def caps(n: str) -> str:
        cs = [f"{c.ref} {c.part.value}" for c, _ in x.caps_to_ground(n)]
        return f"; caps {', '.join(cs)}" if cs else "; no capacitor to GND"

    def visit(n: str, depth: int, via: str = "") -> None:
        seen.add(n)
        v = net_voltage(n)
        head = f"{'   ' * depth}{'└─ ' + via + ' → ' if via else ''}{n}{f' ({v:g} V)' if v else ''}"
        src = f" ← {', '.join(feeders[n])}" if feeders[n] and not via else ""
        ld = f"; loads {', '.join(loads[n])}" if loads[n] else ""
        out = f"; also on {', '.join(brought_out[n])}" if n in brought_out else ""
        lines.append(head + src + caps(n) + ld + out)
        for label, child in edges[n]:
            if child not in seen:
                visit(child, depth + 1, label)

    for r in sorted(roots, key=lambda n: (-len(feeders[n]), n)):
        if r not in seen:
            visit(r, 0)
    unfed = [n for n in supplies if n not in seen and (loads[n] or x.caps_to_ground(n))]
    for n in unfed:
        lines.append(f"{n}: nothing feeds it{'; loads ' + ', '.join(loads[n]) if loads[n] else ''}")
    return lines, unfed


_OUT_PIN = re.compile(r"^(V?OUT\w*|VO\d?|\w*_V?OUT\d?|V3|V33|LX\d?|SW\d?|VSYS|BAT\+?|VBAT|REGOUT\w*)$", re.I)
_IN_PIN = re.compile(r"(IN\b|_IN|VIN|^IN\d?$|VCC$)", re.I)


def _is_output(c: Component, pad: str) -> bool:
    """A pin that drives a rail (regulator / charger output, switch node) -- stricter than the review's
    source pins: VREG_VIN of an MCU's internal regulator is an input, an MCU's VBAT a backup input."""
    charger = re.search(r"charg", f"{c.part.description} {c.part.key}", re.I)
    return any(_OUT_PIN.match(n) and not _IN_PIN.search(n) and (charger or not re.fullmatch(r"V?BAT\+?", n, re.I))
               for n in pin_names(c, pad))


def _pulls(x: _Ctx) -> tuple[list[str], list[str]]:
    lines, problems = [], []
    for c in sorted(x.comps.values(), key=lambda c: c.ref):
        if x.kind(c.ref) != "resistor":
            continue
        pads = x.pads_of.get(c.ref, [])
        if len(pads) != 2:
            continue
        a, b = (x.net(c.ref, p) for p in pads)
        for sig, rail in ((a, b), (b, a)):
            if sig is None or rail is None or x.supply(sig) or x.ground(sig):
                continue
            if not (x.supply(rail) or x.ground(rail)):
                continue
            if any(x.kind(r) == "led" for r, _ in x.nets[sig].pins):
                continue                                  # an LED's series resistor, not a pull
            r = _ohms(c.part.value)
            kind = "pull-down" if x.ground(rail) else "pull-up"
            line = f"{sig}: {c.ref} {c.part.value} {kind} to {rail}"
            if _CC.match(sig) and x.ground(rail) and r is not None and abs(r - 5100) > 260:
                problems.append(f"{c.ref}: {sig} needs 5.1k to GND for a USB-C power sink, it has {c.part.value}")
                line += "  ⚠ USB-C sinks need 5.1k"
            if _I2C.match(sig) and kind == "pull-up" and r is not None and not 1000 <= r <= 10000:
                problems.append(f"{c.ref}: {c.part.value} on {sig} is outside the usual 1k-10k I2C pull-up range")
                line += "  ⚠ I2C pull-ups are usually 2.2k-10k"
            lines.append(line)
    return lines, problems


def _boot_pin(c: Component, name: str) -> bool:
    text = f"{c.part.key} {c.part.value} {c.part.description}"
    for family, pins in _BOOT:
        if family.search(text):
            if pins.match(name):
                return True
            if family.pattern != ".":
                break
    return bool(_BOOT[-1][1].match(name))


def _attached(x: _Ctx, net: str, ref: str) -> list[str]:
    out = []
    for r, pad in x.nets[net].pins:
        if r == ref:
            continue
        c = x.comps[r]
        k = x.kind(r)
        others = [o for o in x.other_nets(r, pad) if o]
        if k == "resistor" and others:
            out.append(f"{r} {c.part.value} to {others[0]}")
        elif k == "capacitor" and others:
            out.append(f"{r} {c.part.value} to {others[0]}")
        elif k == "switch":
            out.append(f"button {r}" + (f" to {others[0]}" if others else ""))
        elif k == "connector":
            out.append(f"{x.label(c, pad)} (brought out)")
        else:
            out.append(x.label(c, pad))
    return out


def _control_pins(x: _Ctx) -> tuple[list[str], list[str]]:
    lines, floating = [], []
    for c in sorted(x.comps.values(), key=lambda c: c.ref):
        if x.kind(c.ref) in _SIMPLE | {"connector", "switch", "crystal", "diode"}:
            continue
        for name, pads in c.part.pins.items():
            if not pads or not (is_control_pin(name) or _boot_pin(c, name)):
                continue
            net = next((x.net(c.ref, p) for p in pads if x.net(c.ref, p)), None)
            if net is None:
                lines.append(f"{c.ref}.{name}: not connected")
                if is_control_pin(name):
                    floating.append(f"{c.ref}.{name}")
                continue
            att = _attached(x, net, c.ref)
            if x.supply(net) or x.ground(net):
                att = [f"tied to {net}"]
            lines.append(f"{c.ref}.{name} ({net}): {', '.join(att) if att else 'nothing else on the net'}")
    return lines, floating


def _decoupling(x: _Ctx) -> tuple[list[str], str]:
    lines, worst = [], "ok"
    order = {"ok": 0, "check": 1, "warn": 2}
    for c in sorted(x.comps.values(), key=lambda c: c.ref):
        k = x.kind(c.ref)
        if k in _SIMPLE | {"connector", "battery", "switch", "crystal", "diode", "testpoint", "encoder"}:
            continue
        if k == "protection" or _ESD.search(f"{c.part.description} {c.part.value} {c.part.key}"):
            continue                       # an ESD array's VBUS pin is a clamp reference, not a supply
        module = k == "module" or "module" in (c.part.description or "").lower()
        near, far = (6.0, 12.0) if module else (3.0, 8.0)
        cx0, cy0, cx1, cy1 = c.footprint.courtyard
        for pad in dict.fromkeys(x.pads_of.get(c.ref, [])):
            net = x.net(c.ref, pad)
            if not x.supply(net) or not is_power_pin(c, pad):
                continue
            fp = next((q for q in c.footprint.pads if q.number == pad and q.is_copper), None)
            inner = fp is not None and min(fp.x - cx0, cx1 - fp.x, fp.y - cy0, cy1 - fp.y) > 1.6
            pad_near, pad_far = (near + 3.0, far + 3.0) if inner and not module else (near, far)
            caps = x.caps_to_ground(net)
            if not caps:
                lines.append(f"{x.label(c, pad)} {net}: no capacitor to GND on the net  ⚠")
                worst = "warn"
                continue
            if not x.placed:
                lines.append(f"{x.label(c, pad)} {net}: {', '.join(f'{cc.ref} {cc.part.value}' for cc, _ in caps)}")
                continue
            here = x.pad_xy(c, pad)
            best = None
            for cc, cpad in caps:
                p = x.pad_xy(cc, cpad)
                if here and p:
                    dd = _dist(here, p)
                    if best is None or dd < best[0]:
                        best = (dd, cc)
            if best is None:
                continue
            dd, cc = best
            st = "ok" if dd <= pad_near else ("check" if dd <= pad_far else "warn")   # BGA balls: from the edge
            mark = {"ok": "✓", "check": "· farther than usual", "warn": "⚠ far"}[st]
            lab = x.label(c, pad)
            if lab.endswith(f"pad {pad}") is False and sum(1 for q in x.pads_of[c.ref] if x.label(c, q) == lab) > 1:
                lab += f" (pad {pad})"
            lines.append(f"{lab} {net}: nearest {cc.ref} {cc.part.value} at {dd:.1f} mm {mark}")
            if order[st] > order[worst]:
                worst = st
    return lines, worst


_USB_DATA_PIN = re.compile(r"^(D[+-]\d?|DP\d?|DN\d?|DM\d?|D_?[PN]\d?|USB_?D[PMN+-])$", re.I)
_ESD = re.compile(r"(\besd\b|\btvs\b|usblc|prtr5v|srv05|tpd\de|ip42\d\d|esd\d|rclamp|transient|suppress)", re.I)


def _protection(x: _Ctx) -> tuple[list[str], list[str]]:
    """(lines, refs short of it): ESD protection on USB data lines at a connector, and reverse-polarity
    protection where a non-USB connector or a battery feeds a rail directly."""
    lines, short = [], []

    def protects(n: str) -> bool:
        return any(x.kind(r) == "protection" or _ESD.search(f"{x.comps[r].part.description} {x.comps[r].part.value} "
                                                             f"{x.comps[r].part.key}") for r, _ in x.nets[n].pins)
    for c in sorted(x.comps.values(), key=lambda c: c.ref):
        if x.kind(c.ref) != "connector":
            continue
        data = sorted({n for name, pads in c.part.pins.items() if _USB_DATA_PIN.match(name)
                       for p in pads if (n := x.net(c.ref, p))})
        if data:
            bare = [n for n in data if not protects(n)]
            if bare:
                lines.append(f"{c.ref} {c.part.value}: no ESD protection on {', '.join(bare)} -- a TVS array at the "
                             f"connector (USBLC6-2SC6, LCSC C7519) keeps discharges off the chip")
                short.append(c.ref)
            else:
                lines.append(f"{c.ref} {c.part.value}: ESD protection on {', '.join(data)} ✓")
    usb = re.compile(r"usb", re.I)

    def is_usb(c: Component) -> bool:
        return bool(usb.search(f"{c.part.value} {c.part.description} {c.footprint.name}"))
    for c in sorted(x.comps.values(), key=lambda c: c.ref):
        k = x.kind(c.ref)
        if k not in ("connector", "battery") or is_usb(c):
            continue                              # USB is keyed: it cannot be plugged in reversed
        battery = k == "battery" or bool(re.search(r"(JST|PH-|_PH_|S2B-PH|B2B-PH|BAT)", f"{c.part.value} "
                                                    f"{c.footprint.name}", re.I))
        for n in sorted({x.net(c.ref, p) for p in x.pads_of.get(c.ref, [])} - {None}):
            if not x.supply(n):
                continue
            pins = x.nets[n].pins
            loads = sorted({r for r, p in pins if r != c.ref and x.kind(r) not in _SIMPLE | {"connector"} and
                            is_power_pin(x.comps[r], p) and not _is_output(x.comps[r], p)})
            regulated = any(_is_output(x.comps[r], p) for r, p in pins if x.kind(r) not in _SIMPLE)
            usb_fed = any(x.kind(r) == "connector" and is_usb(x.comps[r]) for r, _ in pins)
            guard = [r for r, _ in pins if x.kind(r) in ("diode", "mosfet", "transistor", "protection", "fuse")]
            header = bool(re.search(r"(PinHeader|PinSocket|header)", f"{c.footprint.name} {c.part.key}", re.I))
            if guard or not (battery or loads) or (header and not battery and (regulated or usb_fed)):
                continue                          # a rail brought out on a header, or already protected
            if battery and (loads or regulated):
                lines.append(f"{c.ref} {c.part.value} (battery) on {n}: LiPo packs on JST-PH come wired either way "
                             f"round -- check the pack against {c.ref}'s + pin, or add reverse protection (a P-MOSFET) "
                             f"if packs may vary")
                short.append(c.ref)
            elif loads:
                lines.append(f"{c.ref} {c.part.value} feeds {n} directly ({', '.join(loads)}): a supply connected the "
                             f"wrong way round reaches them -- a series Schottky (SS34, LCSC C8678) or a P-MOSFET "
                             f"protects them, if the connector can be reversed")
                short.append(c.ref)
    return lines, short


# ----------------------------------------------------------------------------- programming access

_USB_M, _USB_P = r"USB_?D[MN-]|D-|DM|DN", r"USB_?D[P+]|D\+|DP"
_JTAG = {"JTAG": ("TCK", "TMS", "TDI", "TDO")}
# chip family -> the ways firmware gets in (route -> pin name patterns, all of which must reach the outside),
# and the routes that work on a blank chip -- a debug port or a ROM bootloader, for some chips of the family only
_FLASH = [
    (r"stm32|gd32|ch32v[23]|ch32f", {"SWD": ("SWDIO|PA13", "SWCLK|PA14"), "USB": (_USB_M + "|PA11", _USB_P + "|PA12"),
                                    "UART": ("PA9(/.*)?", "PA10(/.*)?")},
     {"SWD": None, "UART": None, "USB": r"stm32(f0[47]|f2|f4|f7|h7|l4|l5|g0b|g0c|g4|u5)|ch32v[23]"}),
    (r"ch32v00", {"SWIO": ("SWIO|PD1",)}, {"SWIO": None}),
    (r"atmega\d+u\d", {"USB": (_USB_M, _USB_P), "ISP": ("PB1", "PB2", "PB3", "RESET")}, {"USB": None, "ISP": None}),
    (r"atmega(8|48|88|168|328)", {"ISP": ("PB3", "PB4", "PB5", "RESET(/.*)?")}, {"ISP": None}),
    (r"rp2040|rp2350", {"USB": (_USB_M, _USB_P), "SWD": ("SWDIO", "SWCLK")}, {"USB": None, "SWD": None}),
    (r"esp32", {"USB": (_USB_M, _USB_P), "UART": (r"(U0)?TXD0?|IO\d+/TXD", r"(U0)?RXD0?|IO\d+/RXD")},
     {"UART": None, "USB": r"esp32-?(s2|s3|c3|c5|c6|h2|p4)"}),
    (r"\bepm\d|max ?ii|cpld|fpga|ice40|gw[12]n|lfe5", _JTAG, {"JTAG": None}),
    (r"mcu|microcontroller|cortex|risc-?v", {"SWD": ("SWDIO", "SWCLK"), "UPDI": ("UPDI",), **_JTAG},
     {"SWD": None, "UPDI": None, "JTAG": None}),
]
_BRIDGE = re.compile(r"(usb.{0,12}(uart|serial)|ch34\d|cp210|ft232)", re.I)


def _outside(x: _Ctx, net: str, ref: str) -> list[str]:
    """Connectors, test pads and USB-UART bridges on ``net`` or one series resistor away from it."""
    nets = [net]
    for r, p in x.nets[net].pins:
        if r != ref and x.kind(r) in ("resistor", "ferrite") and len(x.pads_of.get(r, [])) == 2:
            nets += [n for n in x.other_nets(r, p) if n and n != net and not x.supply(n) and not x.ground(n)]
    return sorted({r for n in nets for r, _ in x.nets[n].pins if r != ref and (
        x.kind(r) in ("connector", "testpoint") or _BRIDGE.search(f"{x.comps[r].part.description} "
                                                                 f"{x.comps[r].part.value}"))})


def _programming(x: _Ctx) -> tuple[list[str], list[str]]:
    """(lines, chips with no way in): for each MCU / CPLD the routes firmware can take -- USB, UART, SWD,
    JTAG, ISP -- whose pins all reach a connector, test pads or a USB-UART bridge."""
    lines, stuck = [], []
    for c in sorted(x.comps.values(), key=lambda c: c.ref):
        if x.kind(c.ref) not in ("ic", "module", "part"):
            continue
        text = f"{c.part.key} {c.part.value} {c.part.description}"
        fam = next(((routes, blank) for family, routes, blank in _FLASH if re.search(family, text, re.I)), None)
        if fam is None:
            continue
        routes, blank = fam
        found, missing = [], []
        for route, patterns in routes.items():
            groups = [[(n, p) for n, pads in c.part.pins.items() if re.fullmatch(pat, n, re.I) for p in pads]
                      for pat in patterns]
            if not all(groups):
                continue                              # the chip does not have that interface
            names = [next((n for n, _ in g if not n.isdigit()), g[0][0]) for g in groups]
            reach = [{r for _, p in g if (n := x.net(c.ref, p)) for r in _outside(x, n, c.ref)} for g in groups]
            on_blank = route in blank and (blank[route] is None or bool(re.search(blank[route], text, re.I)))
            if all(reach):
                found.append((route, sorted(set().union(*reach)), on_blank))
            else:
                missing.append((route, names, on_blank))
        if not found and not missing:
            continue
        say = [f"{route} at {', '.join(at)} ✓" + ("" if first else f" (once a {route} bootloader is flashed: the "
                                                                 f"chip has none in ROM)") for route, at, first in found]
        if not any(first for *_, first in found):
            need = [f"{route} ({', '.join(names)})" for route, names, first in missing if first]
            lines.append(f"⚠ {x.desc(c)}: no way in for the first firmware -- bring "
                         f"{' or '.join(need) or 'its programming pins'} and GND to a header or test pads"
                         + (f"; {'; '.join(say)}" if say else ""))
            stuck.append(c.ref)
            continue
        debug = [f"{route} ({', '.join(names)})" for route, names, _ in missing if route in ("SWD", "SWIO", "JTAG")]
        lines.append(f"{x.desc(c)}: {'; '.join(say)}" + (f"; {', '.join(debug)} not brought out -- test pads or a "
                                                         f"header let a probe debug it and recover a bad flash"
                                                         if debug else ""))
    return lines, stuck


def _pin_maps(x: _Ctx) -> list[Item]:
    items = []
    for c in sorted(x.comps.values(), key=lambda c: c.ref):
        if c.part.key not in ("kicad", "lcsc") or x.kind(c.ref) in _SIMPLE | {"crystal", "switch"}:
            continue
        pads = list(dict.fromkeys(x.pads_of.get(c.ref, [])))
        if len(c.footprint.pad_numbers()) < 3 or not pads:
            continue
        def key(p: str):
            m = re.match(r"([A-Za-z]*)(\d+)", p)
            return (m.group(1), int(m.group(2))) if m else (p, 0)
        lines = []
        for p in sorted(pads, key=key):
            names = [n for n in pin_names(c, p) if n != p]
            lines.append(f"pad {p}{' ' + '/'.join(names[:2]) if names else ''} → {x.net(c.ref, p)}")
        more = len(lines) - 48
        lines = lines[:48] + ([f"… {more} more"] if more > 0 else [])
        src = f"LCSC {c.part.lcsc}" if c.part.key == "lcsc" else (c.part.symbol_id or c.footprint.lib_id)
        items.append(Item(
            f"sch.pins.{c.ref}", "schematic", f"{c.ref} pin assignment ({c.part.value})",
            f"{c.ref} comes from {src}, not from pcbsmith's checked parts: compare each pin's net with the "
            f"datasheet pinout (power, ground and the exposed pad especially).", "check", lines))
    return items


# ----------------------------------------------------------------------------- layout

def _currents(x: _Ctx) -> tuple[list[str], str]:
    """Lines per power net -- its current if declared, the width it runs at (short necks at fine-pitch pads
    apart), what that and its vias carry -- and the worst status."""
    d, r = x.d, x.d.rules
    planes = {}
    for layer, n in d.plane_nets().items():
        planes.setdefault(n, []).append(layer)
    lines, worst = [], "check"
    if not x.tracks:
        lines.append(f"power nets {r.power_track:g} mm wide ≈ {track_current(r.power_track):.1f} A, signals "
                     f"{r.track:g} mm ≈ {track_current(r.track):.1f} A (IPC-2221, outer layer, 1 oz, +10 °C)")
        for n in sorted(d.nets):
            net = d.nets[n]
            if net.current is not None:
                lines.append(f"{n}: {net.current:g} A declared -- routed {net.width or r.power_track:g} mm wide")
        return lines, worst
    for n in sorted(x.nets):
        net = x.nets[n]
        if not (net.supply or net.current is not None) or (net.is_ground and d.board.ground_pour):
            continue
        ts = [t for t in x.tracks if t.net == n and len(t.points) >= 2]
        vs = [v for v in x.vias if v.net == n]
        if not ts and n not in planes:
            continue
        parts, bad = [], False
        if ts:
            nominal = net.width or (r.power_track if net.klass == "Power" else
                                    r.fine_track if net.klass == "Fine" else r.track)
            pads_xy = [q for ref, pad in net.pins if (q := x.pad_xy(x.comps[ref], pad))]

            def neck(t, nominal=nominal, pads_xy=pads_xy) -> bool:   # thinner than its class, at its own pads
                return t.width < nominal - 1e-6 and any(min(_dist(t.points[0], q), _dist(t.points[-1], q)) <= 1.5
                                                        for q in pads_xy)
            seg = [(t.width, t.layer, sum(_dist(a, b) for a, b in zip(t.points, t.points[1:])), neck(t)) for t in ts]
            main = [s for s in seg if not s[3]] or seg
            w, layer = min(main, key=lambda s: s[0])[:2]
            amps = track_current(w, inner=layer.startswith("In"))
            head = f"{net.current:g} A declared; " if net.current is not None else ""
            parts.append(f"{head}runs ≥ {w:g} mm on {layer} ≈ {amps:.1f} A")
            necks = [s for s in seg if s[3]]
            if necks:
                parts.append(f"necks to {min(s[0] for s in necks):g} mm over {sum(s[2] for s in necks):.1f} mm at pads")
            if net.current is not None and amps + 1e-6 < net.current:
                parts[-1] += "  ⚠ too narrow"
                bad = True
        if n in planes:
            parts.append(f"poured on {', '.join(planes[n])}")
        if vs:
            via = min(vs, key=lambda v: v.drill)
            per = track_current(math.pi * via.drill, copper_um=25.0, inner=True)   # barrel ~ inner conductor
            groups = _via_groups(vs)                 # vias side by side share the current
            weakest = min(len(g) for g in groups)
            parts.append(f"{len(vs)} via(s) ≈ {per:.1f} A each" +
                         (f", {weakest}+ side by side at each layer change" if weakest > 1 else ""))
            if net.current is not None and weakest * per + 1e-6 < net.current:
                need = math.ceil(net.current / per - 1e-9)
                short = sum(1 for g in groups if len(g) < need)
                parts[-1] += (f"  ⚠ where the {net.current:g} A path changes layer, use {need} vias side by side "
                              f"({short} place(s) have fewer)")
                bad = True
        lines.append(f"{n}: " + "; ".join(parts) + ("" if bad or net.current is None else "  ✓"))
        if bad:
            worst = "warn"
    lines.append("(IPC-2221 estimates: 1 oz copper, +10 °C; declare currents with `currents: {NET: amps}` to size the "
                 "tracks)")
    return lines, worst


def _via_groups(vias) -> list[list]:
    """Vias of one net grouped by proximity (within 2.5 diameters): the places where it changes layer."""
    groups: list[list] = []
    for v in vias:
        hit = [g for g in groups if any(math.hypot(o.x - v.x, o.y - v.y) < 2.5 * max(o.diameter, v.diameter)
                                        for o in g)]
        merged = [v] + [o for g in hit for o in g]
        groups = [g for g in groups if g not in hit] + [merged]
    return groups


def _crystals(x: _Ctx) -> list[Item]:
    items = []
    for c in sorted(x.comps.values(), key=lambda c: c.ref):
        if x.kind(c.ref) != "crystal" or not x.placed:
            continue
        sig = [n for n in dict.fromkeys(x.net(c.ref, p) for p in x.pads_of.get(c.ref, [])) if n and not x.ground(n)]
        if not sig:
            continue
        lines, worst, load_caps = [], 0.0, []
        for n in sig:
            mine = next((p for p in x.pads_of[c.ref] if x.net(c.ref, p) == n), None)
            here = x.pad_xy(c, mine) if mine else None
            for ref, pad in x.nets[n].pins:
                o = x.comps[ref]
                if ref == c.ref or x.kind(ref) in _SIMPLE:
                    continue
                p = x.pad_xy(o, pad)
                if here and p:
                    dd = _dist(here, p)
                    worst = max(worst, dd)
                    lines.append(f"{n}: {c.ref} to {x.label(o, pad)} {dd:.1f} mm")
            caps = x.caps_to_ground(n)
            if caps:
                lines.append(f"{n}: load cap {', '.join(f'{cc.ref} {cc.part.value}' for cc, _ in caps)}")
                load_caps.append(caps[0][0])
            if x.tracks:
                length = sum(_dist(a, b) for t in x.tracks if t.net == n for a, b in zip(t.points, t.points[1:]))
                lines.append(f"{n}: {length:.1f} mm of track")
        box = _court_box(c)
        foreign = sorted({f"{t.net} ({t.layer})" for t in x.tracks if t.net not in sig and not x.ground(t.net)
                          and any(_seg_hits_box(a, b, box) for a, b in zip(t.points, t.points[1:]))})
        foreign += sorted({f"via {v.net}" for v in x.vias if v.net not in sig and not x.ground(v.net)
                           and box[0] <= v.x <= box[2] and box[1] <= v.y <= box[3]})
        if foreign:
            lines.append("other signals under the crystal: " + ", ".join(foreign))
        status = "warn" if foreign else ("ok" if worst <= 6 else ("check" if worst <= 10 else "warn"))
        cl = _crystal_load(c)
        vals = [_farads(cc.part.value) for cc in load_caps]
        if cl and len(vals) == 2 and all(vals):
            eff = vals[0] * vals[1] / (vals[0] + vals[1]) * 1e12 + 4.0      # series pair + ~4 pF stray
            want = 2 * (cl - 4.0)
            std = min((10, 12, 15, 18, 22, 27, 33, 39, 47), key=lambda e: abs(e - want))
            if abs(eff - cl) > 3:
                lines.append(f"load: {load_caps[0].part.value} + {load_caps[1].part.value} give ~{eff:.0f} pF with ~4 pF "
                             f"of stray, the crystal wants {cl:g} pF -- {std} pF each would match (the frequency is "
                             f"pulled otherwise; a large mismatch can stop it starting)  ⚠")
                status = "check" if status == "ok" else status
            else:
                lines.append(f"load: ~{eff:.0f} pF for a {cl:g} pF crystal ✓")
        items.append(Item(f"layout.crystal.{c.ref}", "layout", f"Crystal {c.ref}",
                          "The crystal sits close to its chip with short traces, its load capacitors next to it and "
                          "no other signal running underneath.", status, lines))
    return items


def _antennas(x: _Ctx) -> list[Item]:
    items = []
    d = x.d
    W, H = d.board.width or 0, d.board.height or 0
    for c in sorted(x.comps.values(), key=lambda c: c.ref):
        if not c.footprint.keepouts or not x.placed:
            continue
        polys = [[to_board(px, py, c.x, c.y, c.rot, c.bottom) for px, py in poly] for _l, poly in c.footprint.keepouts]
        lines, bad = [], []
        for poly in polys:
            xs, ys = [p[0] for p in poly], [p[1] for p in poly]
            edge_gap = min(min(xs) - 0, W - max(xs), min(ys) - 0, H - max(ys))
            if d.board.shape == "rect":
                lines.append("antenna area reaches the board edge ✓" if edge_gap <= 1.0 else
                             f"antenna area is {edge_gap:.1f} mm inside the board -- put the antenna end on an edge "
                             f"(or over it), copper around it detunes it")
            for t in x.tracks:
                if any(_seg_hits_poly(a, b, poly) for a, b in zip(t.points, t.points[1:])):
                    bad.append(f"track {t.net} ({t.layer})")
            for v in x.vias:
                from .geometry import point_in_polygon
                if point_in_polygon(v.x, v.y, poly):
                    bad.append(f"via {v.net}")
            for o in x.comps.values():
                if o.ref == c.ref or not o.placed:
                    continue
                from .geometry import point_in_polygon
                if any(point_in_polygon(*to_board(p.x, p.y, o.x, o.y, o.rot, o.bottom), poly)
                       for p in o.footprint.pads if p.is_copper):
                    bad.append(f"{o.ref} pads")
        if bad:
            lines.append("copper inside the keep-out: " + ", ".join(sorted(set(bad))))
        elif x.tracks:
            lines.append("no tracks, vias or pads inside the keep-out ✓")
        in_edge = all("✓" in ln for ln in lines if "antenna area" in ln)
        items.append(Item(f"layout.antenna.{c.ref}", "layout", f"Antenna of {c.ref}",
                          "Nothing copper under or next to the module's antenna (no ground pour, tracks or parts), "
                          "and the antenna end at the board edge -- the enclosure should not put metal there either.",
                          "warn" if bad else ("ok" if in_edge else "check"), lines))
    return items


def polarity_marks(design: Design) -> list[tuple[Component, str, str]]:
    """(component, pad number, label) for every part whose orientation matters: diode / LED cathodes,
    polarised capacitors' +, pin 1 of ICs, modules, transistors, crystals with 4 pads and connectors."""
    out = []
    for c in sorted(design.components.values(), key=lambda c: c.ref):
        if not c.placed or c.part.kind == "mechanical":
            continue
        k = kind_of(c)
        nums = c.footprint.pad_numbers()
        fpn = c.footprint.name.upper()
        if k in ("led", "diode"):
            cath = (c.part.pins.get("K") or c.part.pins.get("CATHODE") or c.part.pins.get("KA") or
                    (["1"] if "1" in nums else []))
            if cath and len(nums) <= 3:
                out.append((c, cath[0], "K"))
            elif "1" in nums:
                out.append((c, "1", "1"))
        elif k == "capacitor" and re.search(r"(CP_|CPOL|ELEC|TANTAL)", fpn):
            out.append((c, "1", "+"))
        elif k == "battery":
            plus = c.part.pins.get("+") or c.part.pins.get("VBAT") or (["1"] if "1" in nums else [])
            if plus:
                out.append((c, plus[0], "+"))
        elif k in ("resistor", "capacitor", "inductor", "ferrite", "fuse", "switch", "encoder", "testpoint"):
            continue
        elif len(nums) >= 3 or (k == "crystal" and len(nums) >= 4):
            first = "1" if "1" in nums else ("A1" if "A1" in nums else nums[0])
            out.append((c, first, "1"))
    return out


def _farads(value: str) -> float | None:
    """'22pF' / '100nF' / '10uF' / '22p' -> farads."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([pnuµm]?)F?\s*", str(value), re.I)
    if not m:
        return None
    return float(m.group(1)) * {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "": 1.0}[m.group(2).lower()]


def _crystal_load(c: Component) -> float | None:
    """The crystal's load capacitance from its description ('12 MHz crystal, 3225, 20 pF load', LCSC '20pF')."""
    text = f"{c.part.description} {c.part.value}"
    m = re.search(r"(\d+(?:\.\d+)?)\s?pF(?:\s*load)?", text, re.I)
    return float(m.group(1)) if m else None


_LDO = re.compile(r"(\bldo\b|low[- ]dropout|linear regulator|\bams1117|\blm1117|\bxc62\d\d|\bme62\d\d|\bap2112|"
                  r"\bht7[0-9]{3}|\brt9013|\bmcp1700|\blp298)", re.I)
_PKG_W = ((r"SOT-23", 0.4), (r"SOT-89", 0.6), (r"SOT-223", 1.0), (r"TO-252|DPAK", 1.5), (r"TO-263|D2PAK", 2.0),
          (r"TO-220", 1.5), (r"SOIC|SOP", 0.6), (r"DFN|QFN|SON", 0.6))


def _rail_volts(x: _Ctx, n: str) -> float | None:
    """A rail's voltage: declared, in its name (3V3, VIN_12V), 5 V for VBUS, 4.2 V for a Li-ion battery."""
    net = x.nets[n]
    v = net.voltage if net.voltage is not None else net_voltage(n)
    if v is None and "VBUS" in n.upper():
        return 5.0
    if v is None and "BAT" in n.upper():
        return 4.2
    return v


_VF = {"R": ("red", 2.0), "Y": ("yellow", 2.0), "O": ("orange", 2.0), "G": ("green", 2.1), "W": ("white", 3.0),
       "B": ("blue", 3.0)}


def _led_currents(x: _Ctx) -> tuple[list[str], str]:
    """Each indicator LED's current: (drive voltage - forward voltage) / its series resistor."""
    lines, status = [], "check"

    def drive_volts(n: str, sink: bool = False) -> tuple[float | None, str]:
        net = x.nets[n]
        v = net.voltage if net.voltage is not None else net_voltage(n)
        if v is not None or x.ground(n):
            return (0.0 if x.ground(n) else v), n
        if "VBUS" in n.upper():
            return 5.0, n
        for r, p in net.pins:                      # a GPIO / status output: sources its supply, sinks to 0 V
            c = x.comps[r]
            if x.kind(r) not in _SIMPLE | {"connector"} and not is_power_pin(c, p):
                if sink:
                    return 0.0, f"a pin of {r}"
                for q in x.pads_of.get(r, []):
                    m = x.net(r, q)
                    if m and x.supply(m) and is_power_pin(c, q) and (vv := _rail_volts(x, m)):
                        return vv, f"a {vv:g} V pin of {r}"
                return 3.3, f"a pin of {r} (3.3 V assumed)"
        return None, n
    for c in sorted(x.comps.values(), key=lambda c: c.ref):
        if x.kind(c.ref) != "led" or not c.part.pins.get("A") or not c.part.pins.get("K"):
            continue
        a, k = x.net(c.ref, c.part.pins["A"][0]), x.net(c.ref, c.part.pins["K"][0])
        if not a or not k:
            continue
        m = re.search(r"([RYOGWB])$", c.part.value.strip(), re.I)
        color, vf = _VF.get(m.group(1).upper(), ("", 2.0)) if m else ("", 2.0)
        res = None
        for side, other in ((a, k), (k, a)):
            for r, p in x.nets[side].pins:
                if x.kind(r) == "resistor" and r != c.ref:
                    far = [o for o in x.other_nets(r, p) if o]
                    if far and _ohms(x.comps[r].part.value):
                        res = (x.comps[r], far[0], side == a, other)
                        break
            if res:
                break
        if res is None:
            continue
        rc, far, anode_side, other = res
        hi, lo = (far, other) if anode_side else (other, far)
        vh, src = drive_volts(hi)
        vl, _ = drive_volts(lo, sink=True)
        if vh is None or vl is None:
            continue
        amps = (vh - vl - vf) / _ohms(rc.part.value)
        label = f"{c.ref} {c.part.value}" + (f" ({color}, ~{vf:g} V)" if color else f" (~{vf:g} V assumed)")
        if amps <= 0:
            lines.append(f"{label}: {vh:g} V from {src} is below its forward voltage -- it will not light  ⚠")
            status = "warn"
            continue
        ma = amps * 1000
        mark = "  ⚠ above the ~20 mA a small LED takes" if ma > 20 else ("  · dim" if ma < 0.5 else "  ✓")
        if ma > 20:
            status = "warn"
        lines.append(f"{label}: ({vh - vl:g} V - {vf:g} V) / {rc.part.value} ({rc.ref}) ≈ {ma:.1f} mA{mark}")
    return lines, status


def _i2c_devices(x: _Ctx, sda: str) -> list[tuple]:
    """(part, chip, address or None, how) for every part on the I2C bus of ``sda`` that pcbsmith knows."""
    from .i2c import address_of, chip_of
    scl = {n for n in x.nets if re.match(r"^(?:.*_)?(?:I2C\d*_)?SCL\d*$", n, re.I)}
    out = []
    seen = set()
    for r, _p in x.nets[sda].pins:
        c = x.comps[r]
        if r in seen or x.kind(r) in _SIMPLE | {"connector", "crystal", "switch"}:
            continue
        seen.add(r)
        chip = chip_of(f"{c.part.key} {c.part.value} {c.part.symbol_id or ''} {c.part.description}")
        if chip is None:
            out.append((c, None, None, ""))
            continue

        def level(pin: str, c=c):
            for name, pads in c.part.pins.items():
                if name.upper() == pin.upper() or pin.upper() in [h.upper() for h in name.split("/")]:
                    n = next((x.net(c.ref, q) for q in pads if x.net(c.ref, q)), None)
                    if n is None:
                        return None
                    if x.ground(n):
                        return 0
                    if x.supply(n):
                        return 1
                    if n == sda:
                        return "SDA"
                    if n in scl:
                        return "SCL"
                    # A dedicated, populated 0-ohm address strap has the rail's level.
                    pins = x.nets[n].pins
                    if len(pins) == 2:
                        for ref, pad in pins:
                            part = x.comps[ref].part
                            if x.kind(ref) == "resistor" and not part.dnp and _ohms(part.value) == 0:
                                far = x.other_nets(ref, pad)
                                if len(far) == 1:
                                    if x.ground(far[0]):
                                        return 0
                                    if x.supply(far[0]):
                                        return 1
                    return None
            return None
        addr, how = address_of(chip, level)
        out.append((c, chip, addr, how))
    return out


def _i2c(x: _Ctx) -> tuple[list[str], str]:
    lines, status = [], "ok"
    for sda in sorted(n for n in x.nets if re.match(r"^(?:.*_)?(?:I2C\d*_)?SDA\d*$", n, re.I)):
        devs = _i2c_devices(x, sda)
        known = [(c, chip, a, how) for c, chip, a, how in devs if chip is not None]
        if not known:
            continue
        by_addr: dict[int, list[str]] = {}
        for c, chip, a, how in known:
            if a is None:
                lines.append(f"{sda}: {c.ref} {c.part.value} ({chip.name}): address unknown -- {how}  ⚠")
                status = "warn"
                continue
            lines.append(f"{sda}: {c.ref} {c.part.value} at 0x{a:02X}" + (f" ({how})" if how != "fixed" else " (fixed)"))
            by_addr.setdefault(a, []).append(c.ref)
        for a, refs in sorted(by_addr.items()):
            if len(refs) > 1:
                lines.append(f"{sda}: {' and '.join(refs)} all answer to 0x{a:02X} -- they cannot share the bus: change "
                             f"an address pin or put them on separate buses  ⚠")
                status = "warn"
        for c, chip, _a, _h in devs:
            if chip is None and not re.search(r"(mcu|microcontroller|esp32|rp2040|stm32|ch32|atmega|module)",
                                              f"{c.part.description} {c.part.value}", re.I):
                lines.append(f"{sda}: {c.ref} {c.part.value}: address not known to pcbsmith -- check its datasheet")
                status = "check" if status == "ok" else status
    return lines, status


def _ldo_heat(x: _Ctx) -> tuple[list[str], str]:
    """Heat in each linear regulator: (Vin - Vout) x the current declared on its output."""
    from .scope import switching_regulators
    lines, status = [], "check"
    switchers = set(switching_regulators(x.d))
    for c in sorted(x.comps.values(), key=lambda c: c.ref):
        if c.ref in switchers or not _LDO.search(f"{c.part.description} {c.part.value} {c.part.key}"):
            continue
        pads = x.pads_of.get(c.ref, [])
        outs = {x.net(c.ref, p) for p in pads if _is_output(c, p) and x.supply(x.net(c.ref, p))}
        ins = {x.net(c.ref, p) for p in pads if x.supply(x.net(c.ref, p)) and is_power_pin(c, p) and not _is_output(c, p)}
        if not outs or not ins:
            continue
        nin, nout = sorted(ins)[0], sorted(outs)[0]

        def volts(n: str) -> float | None:
            net = x.nets[n]
            v = net.voltage if net.voltage is not None else net_voltage(n)
            return v if v is not None else (5.0 if "VBUS" in n.upper() else 4.2 if "BAT" in n.upper() else None)
        vin = volts(nin)
        m = re.search(r"-(\d+(?:\.\d+)?)\b", c.part.value)
        vout = volts(nout) or (float(m.group(1)) if m else None)
        if vin is None or vout is None or vin <= vout:
            continue
        drop = vin - vout
        limit = next((w for pat, w in _PKG_W if re.search(pat, c.footprint.name, re.I)), 0.5)
        amps = x.nets[nout].current
        head = f"{c.ref} {c.part.value}: {vin:g} V → {vout:g} V drops {drop:.1f} V, {drop * 0.1:.2f} W per 100 mA"
        if amps:
            watts = drop * amps
            ok = watts <= limit
            lines.append(f"{head}; at {amps:g} A ({nout}) {watts:.2f} W of the ~{limit:g} W its package sheds"
                         + ("  ✓" if ok else "  ⚠ too hot: a switching regulator, a lower input voltage or more copper"))
            if not ok:
                status = "warn"
        else:
            lines.append(f"{head} (its package sheds ~{limit:g} W, so ~{limit / drop * 1000:.0f} mA) -- declare "
                         f"`currents: {{{nout}: …}}` to check it")
    return lines, status


def _polarity(x: _Ctx) -> list[str]:
    lines = []
    for c, pad, label in polarity_marks(x.d):
        what = {"K": "cathode", "+": "plus", "1": "pin 1"}[label]
        xy = x.pad_xy(c, pad)
        at = f" at ({xy[0]:.1f}, {xy[1]:.1f})" if xy else ""
        lines.append(f"{c.ref} {c.part.value}: {what} = pad {pad}{at}, rotation {c.rot:g}°"
                     f"{', back side' if c.bottom else ''}")
    return lines


def _mechanical(x: _Ctx) -> list[str]:
    d = x.d
    b = d.board
    W, H = b.width or 0, b.height or 0
    shape = {"round": "round", "polygon": "custom outline"}.get(b.shape, "rectangular")
    lines = [f"board {W:g} × {H:g} mm, {b.thickness:g} mm thick, {shape}"
             + (f", corner radius {b.corner_radius:g} mm" if b.corner_radius and b.shape == "rect" else "")]
    for c in sorted(x.comps.values(), key=lambda c: c.ref):
        if not c.placed:
            continue
        if c.part.kind == "mechanical":
            drill = max((min(p.drill) for p in c.footprint.pads if p.drill), default=0)
            lines.append(f"{c.ref} hole Ø{drill:g} mm at ({c.x:.2f}, {c.y:.2f}) mm from the top-left corner")
    for c in sorted(x.comps.values(), key=lambda c: c.ref):
        if not c.placed or x.kind(c.ref) not in ("connector", "battery", "switch", "encoder"):
            continue
        x0, y0, x1, y1 = _court_box(c)
        over = max(0.0, -x0, -y0, x1 - W, y1 - H) if b.shape == "rect" else 0.0
        edge = c.hint.edge or ""
        lines.append(f"{c.ref} {c.part.value}{' on the ' + edge + ' edge' if edge else ''} at ({c.x:.1f}, {c.y:.1f})"
                     + (f", sticks out {over:.1f} mm" if over > 0.05 else ""))
    return lines


# ----------------------------------------------------------------------------- parts

def _parts_items(x: _Ctx, report: dict | None) -> list[Item]:
    from .fab import JLC_ROTATION_CORRECTIONS, assembly_lines
    d = x.d
    items = []
    imported = [c for c in x.comps.values() if c.footprint.lib == "LCSC"]
    if imported:
        items.append(Item(
            "parts.footprints", "parts", "Footprints imported from LCSC",
            "These land patterns came from EasyEDA/LCSC: compare pad sizes, pitch and pin 1 with each datasheet's "
            "recommended footprint (imports are occasionally off by a pad size or rotated 90/180°).", "check",
            [f"{c.ref} {c.part.lcsc} {c.part.value} -- {c.part.description[:80]}" for c in
             sorted(imported, key=lambda c: c.ref)]))
    chosen = [c for c in x.comps.values() if c.part.key == "kicad" and c.part.lcsc]
    if chosen:
        items.append(Item(
            "parts.lcsc_match", "parts", "LCSC numbers you chose",
            "The part behind each LCSC number must come in the package of the footprint it is placed with "
            "(open the LCSC page and compare).", "check",
            [f"{c.ref} {c.part.lcsc} ↔ {c.footprint.lib_id}" for c in sorted(chosen, key=lambda c: c.ref)]))
    lines, skipped = assembly_lines(d)
    if d.fab.assembly and lines:
        assembled = {r for ln in lines for r in ln.refs}
        corrected, unknown = [], []
        for c in sorted(x.comps.values(), key=lambda c: c.ref):
            if c.ref not in assembled:
                continue
            rule = next((off for pat, off in JLC_ROTATION_CORRECTIONS if re.search(pat, c.footprint.name)), None)
            if rule and d.board.fab == "jlcpcb":
                corrected.append(f"{c.ref} {c.footprint.name}: +{rule:g}° for JLCPCB's library")
            elif x.kind(c.ref) not in _SIMPLE | {"switch"} and len(c.footprint.pad_numbers()) >= 3:
                unknown.append(f"{c.ref} {c.footprint.name}: no correction known -- check it")
        diodes = [f"{c.ref} {c.part.value}: the cathode side" for c in sorted(x.comps.values(), key=lambda c: c.ref)
                  if c.ref in assembled and x.kind(c.ref) in ("led", "diode")]
        items.append(Item(
            "parts.rotation", "parts", f"Placement rotations ({d.fab.name}'s SMT preview)",
            f"After uploading the BOM and CPL, compare every part below in {d.fab.name}'s placement preview: pin 1, "
            f"cathode and connector openings must match the silkscreen.", "check", corrected + unknown + diodes))
    if skipped:
        items.append(Item("parts.hand", "parts", "Parts you fit yourself",
                          "Not in the assembly order: buy them and solder them, or give them an LCSC number.", "check",
                          [f"{r}: {why}" for r, why in skipped]))
    ext = sum(1 for ln in lines if ln.jlc == "extended")
    items.append(Item(
        "parts.stock", "parts", "Stock and price",
        f"Right before ordering, run `pcbsmith stock {d.source.name if d.source else d.name + '.yaml'} -q 5`: every "
        f"line in stock, nothing end-of-life"
        + (f"; {ext} extended part line(s) -- JLCPCB charges a setup fee for each" if ext else "") + ".",
        "check"))
    return items


# ----------------------------------------------------------------------------- bring-up

def _bringup(x: _Ctx, sheet_items: list[Item]) -> list[tuple[str, list[str]]]:
    d = x.d
    steps: list[tuple[str, list[str]]] = []
    look = []
    marks = polarity_marks(d)
    if marks:
        look.append("orientation of " + ", ".join(f"{c.ref} ({'cathode' if lbl == 'K' else 'pin 1' if lbl == '1' else '+'})"
                                                  for c, _p, lbl in marks[:12]) + (" …" if len(marks) > 12 else "")
                    + f" -- compare with {d.name}-polarity.svg")
    fine = [f"{c.ref} ({p:g} mm pitch)" for c in sorted(x.comps.values(), key=lambda c: c.ref)
            if (p := _pitch(c)) and p <= 0.65]
    if fine:
        look.append("solder bridges between the pins of " + ", ".join(fine))
    look.append("no part missing, lifted or shifted; no flux or solder balls between pads")
    steps.append(("Look before powering", look))

    rails = [n for n in x.nets if x.supply(n)]
    pads = {}                                   # net -> its test pad (`test_points:`), the place to probe
    for c in sorted(x.comps.values(), key=lambda c: c.ref):
        if x.kind(c.ref) == "testpoint":
            pads.setdefault(x.net(c.ref, "1"), c.ref)
    gnd_tp = next((r for n, r in pads.items() if n and x.ground(n)), None)
    meas = []
    for n in sorted(rails):
        caps = x.caps_to_ground(n)
        where = (f"between {pads[n]} and {gnd_tp or 'GND'}" if n in pads else
                 f"across {caps[0][0].ref}" if caps else "between the rail and GND")
        meas.append(f"{n} to GND: no short (more than ~1 kΩ, rising while capacitors charge) -- probe {where}")
    if meas:
        steps.append(("Measure before powering (multimeter, ohms)", meas))

    feed = []
    for n in sorted(rails):
        for ref, _pad in x.nets[n].pins:
            c = x.comps[ref]
            if x.kind(ref) in ("connector", "battery"):
                v = net_voltage(n) or (5.0 if "VBUS" in n.upper() else (3.7 if x.kind(ref) == "battery" else None))
                volts = f"{v:g} V" if v else "its rated voltage"
                feed.append(f"feed {n} through {ref} ({c.part.value}) at {volts} from a current-limited supply -- start "
                            f"at 100 mA (USB: a USB power meter) and note the idle current: ____ mA")
                break
    if feed:
        feed.append("anything hot within seconds, or the supply sitting at its limit: switch off and look again")
        steps.append(("First power-up", feed))

    reg = []
    for c in sorted(x.comps.values(), key=lambda c: c.ref):
        if x.kind(c.ref) in _SIMPLE | {"connector", "battery", "switch", "crystal"}:
            continue
        for p in dict.fromkeys(x.pads_of.get(c.ref, [])):
            n = x.net(c.ref, p)
            if not x.supply(n) or not is_source_pin(c, p):
                continue
            m = re.search(r"(\d+(?:\.\d+)?)(?:V|\b)", c.part.value.split("-")[-1]) if "-" in c.part.value else None
            v = net_voltage(n) or (float(m.group(1)) if m else None)
            caps = x.caps_to_ground(n)
            expect = f"{v:g} V ±5 %" if v else "(its set voltage)"
            where = pads.get(n) or (caps[0][0].ref if caps else x.label(c, p))
            reg.append(f"{n} = {expect} at {where} ({c.ref} output)")
    if reg:
        steps.append(("Measure the rails", list(dict.fromkeys(reg))))

    prog = []
    nets = set(x.nets)
    mcus = [c for c in x.comps.values() if re.search(r"(mcu|microcontroller|esp32|rp2040|stm32|ch32|atmega|cortex|risc-v)",
                                                     f"{c.part.description} {c.part.value}", re.I)]
    usb_pairs = [dp for dp in d.diff_pairs if re.search(r"USB", f"{dp.name}{dp.p}", re.I)]
    bridge = [c for c in x.comps.values() if re.search(r"(usb.{0,12}(uart|serial)|ch34\d|cp210|ft232)",
                                                       f"{c.part.description} {c.part.value}", re.I)]
    if bridge:
        prog.append(f"USB-UART {', '.join(c.ref for c in bridge)}: plug in USB -- a serial port appears "
                    f"(CH340 needs the WCH driver on older Windows)")
    elif usb_pairs and mcus:
        prog.append(f"native USB of {mcus[0].ref} ({mcus[0].part.value}): plug in USB -- it should enumerate (or its "
                    f"ROM bootloader does, see the boot pins below)")
    swd = sorted(n for n in nets if re.search(r"SWDIO|SWCLK|SWIO", n, re.I))
    if swd:
        prog.append(f"SWD ({', '.join(swd)}): connect a debug probe (ST-Link, CMSIS-DAP, WCH-Link) with GND and the "
                    f"target voltage")
    jtag = sorted(n for n in nets if re.fullmatch(r"(\w*_)?(TCK|TMS|TDI|TDO)", n, re.I))
    if len(jtag) >= 4:
        prog.append(f"JTAG ({', '.join(jtag)}): connect the programmer (USB-Blaster / FT2232 for CPLDs and FPGAs)")
    for c in sorted(x.comps.values(), key=lambda c: c.ref):
        for name, pads in c.part.pins.items():
            net = next((x.net(c.ref, p) for p in pads if x.net(c.ref, p)), None)
            if not net or not (is_control_pin(name) or _boot_pin(c, name)):
                continue
            buttons = [r for r, _ in x.nets[net].pins if x.kind(r) == "switch"]
            for b in buttons:
                if is_control_pin(name) and not name.upper().startswith("BOOT"):
                    prog.append(f"{b} resets {c.ref} ({name})")
                else:
                    prog.append(f"hold {b} ({c.ref}.{name}) while resetting or plugging in: the chip starts its "
                                f"bootloader instead of the firmware")
    if prog:
        steps.append(("Program it", prog))

    periph = []
    for n in sorted(nets):
        if _I2C.match(n) and n.upper().endswith(("SDA", "SDA0", "SDA1")):
            devs = [x.desc(x.comps[r]) for r, _ in x.nets[n].pins if x.kind(r) not in _SIMPLE | {"connector"}
                    and r not in {m.ref for m in mcus}]
            if devs:
                addrs = {c.ref: a for c, _chip, a, _h in _i2c_devices(x, n) if a is not None}
                found = [f"0x{addrs[d.split()[0]]:02X} ({d})" if d.split()[0] in addrs else d for d in devs]
                periph.append(f"I2C scan on {n}: expect {', '.join(found)}"
                              + ("" if all(d.split()[0] in addrs for d in devs) else " (other addresses: see the datasheets)"))
    leds = [x.desc(c) for c in sorted(x.comps.values(), key=lambda c: c.ref) if x.kind(c.ref) == "led"]
    if leds:
        periph.append(f"LEDs light: {', '.join(leds[:8])}{' …' if len(leds) > 8 else ''}")
    keys = [c.ref for c in x.comps.values() if x.kind(c.ref) == "switch"]
    if keys:
        periph.append(f"every button/switch does what it should ({len(keys)})")
    if periph:
        steps.append(("Check the parts work", periph))
    steps.append(("Write it down", ["idle current, rail voltages and every result per board (number them); fix the spec "
                                     "or the KiCad board before ordering more"]))
    return steps


# ----------------------------------------------------------------------------- the sheet

def build_sheet(design: Design, tracks=None, vias=None, report: dict | None = None,
                scope: Scope | None = None, extra: list[Item] | None = None) -> Sheet:
    """The review checklist for a placed (and, from the CLI, routed) design. ``report`` (the build
    report as a dict) adds the DRC/ERC results and the output file names; ``extra`` items go first in
    their sections (`pcbsmith fab`: what changed in KiCad)."""
    x = _Ctx(design, tracks, vias)
    scope = scope or assess(design)
    items: list[Item] = []
    rep = report or {}
    if scope.fit == "standard":
        items.append(Item("scope.fit", "scope", "Board type",
                          f"pcbsmith classes this as a standard {scope.kind}. Confirm it has no mains or other high "
                          f"voltage, no power stage above ~2 A, no high-speed bus (DDR, PCIe, MIPI, HDMI, USB 3, "
                          f"Ethernet), no precision analog front end and no chip-down RF -- those need an engineer's "
                          f"layout.", "ok"))
    for f in scope.flags:
        items.append(Item(f"scope.{f.key}", "scope", f.title, f.detail, "warn" if f.level == "out" else "check",
                          [", ".join(f.refs)] if f.refs else []))

    tree, unfed = _power_tree(x)
    if tree:
        items.append(Item("sch.power", "schematic", "Power tree",
                          "Every rail is fed from the right source, each regulator is rated for what hangs on it, and "
                          "every rail has its input/output capacitors.", "warn" if unfed else "check", tree))
    pulls, bad = _pulls(x)
    if pulls:
        items.append(Item("sch.pulls", "schematic", "Pull-up and pull-down resistors",
                          "Each value suits its job (I2C 2.2k-10k to the I/O supply, USB-C CC 5.1k to GND, enable/reset "
                          "10k) and goes to the right rail.", "warn" if bad else "check", pulls + bad))
    ctl, floating = _control_pins(x)
    if ctl:
        items.append(Item("sch.reset", "schematic", "Reset, enable and boot pins",
                          "Reset/enable pins are pulled to their inactive level (with an RC delay where the datasheet "
                          "asks), boot-mode pins sit at the level for normal start-up, and the buttons reach them.",
                          "warn" if floating else "check", ctl))
    dec, worst = _decoupling(x)
    if dec:
        items.append(Item("sch.decoupling", "schematic", "Decoupling capacitors",
                          "Every power pin has its capacitor on the same net, close to the pin (100 nF within ~3 mm, "
                          "bulk capacitors near the regulator / module).", worst, dec))
    i2c_lines, i2c_status = _i2c(x)
    if i2c_lines:
        items.append(Item("sch.i2c", "schematic", "I2C addresses",
                          "Every part on a bus has its own address, set by its address pins as intended (the firmware "
                          "and the bring-up's I2C scan use these).", i2c_status, i2c_lines))
    led_lines, led_status = _led_currents(x)
    if led_lines:
        items.append(Item("sch.leds", "schematic", "LED currents",
                          "Each LED gets a current it is rated for and that is bright enough (1-5 mA for an indicator; "
                          "a GPIO also has to supply it).", led_status, led_lines))
    heat, heat_status = _ldo_heat(x)
    if heat:
        items.append(Item("sch.ldo_heat", "schematic", "Linear regulator heat",
                          "An LDO burns (Vin - Vout) x I as heat: the load current must stay within what its package "
                          "can shed on this board's copper (SOT-23 ~0.4 W, SOT-223 ~1 W).", heat_status, heat))
    prot, short = _protection(x)
    if prot:
        items.append(Item("sch.protection", "schematic", "Protection at the connectors",
                          "What reaches the board from outside is protected where it needs to be: ESD diodes on data "
                          "lines that a person plugs in, reverse-polarity protection on supplies and batteries that "
                          "can be connected the wrong way round (a keyed connector does not need it).", "check", prot))
    prog, stuck = _programming(x)
    if prog:
        items.append(Item("sch.programming", "schematic", "Getting the firmware in",
                          "Every chip that runs firmware can get it on a blank board: its ROM bootloader (USB, UART) or "
                          "a debug port (SWD, JTAG, ISP) reaches a connector, test pads or a USB-UART bridge -- check "
                          "against the programmer you will use.", "warn" if stuck else "ok", prog))
    items += _pin_maps(x)
    for i, w in enumerate(w for w in design.warnings if w.startswith("review:")):
        items.append(Item(f"sch.finding.{i + 1}", "schematic", "Design review finding", w[len("review:"):].strip(),
                          "warn"))
    notes = []
    for c in sorted(design.components.values(), key=lambda c: c.ref):
        if c.part.notes:
            notes.append(f"{c.ref} ({c.part.value}): {c.part.notes}")
    if notes:
        items.append(Item("sch.notes", "schematic", "Part notes",
                          "What each part's notes ask for is on the board (pull-ups, strapping, capacitor values).",
                          "check", list(dict.fromkeys(notes))))

    drc, erc = rep.get("drc") or {}, rep.get("erc") or {}
    if drc:
        clean = drc.get("errors") == 0 and drc.get("unconnected") == 0 and erc.get("errors") == 0
        lines = [f"DRC: {drc.get('errors')} errors, {drc.get('unconnected')} unconnected, {drc.get('warnings')} warnings"]
        if "errors" in erc:
            lines.append(f"ERC: {erc['errors']} errors, {erc.get('warnings')} warnings")
        else:
            lines.append("ERC unavailable. Generate and check the schematic before ordering.")
        lines += [f"✗ {e}" for e in (erc.get("errors_detail") or [])[:8]]
        lines += [f"· {w}" for w in (erc.get("warnings_detail") or [])[:6]]
        lines += [f"✗ {e}" for e in (drc.get("errors_detail") or [])[:8]]
        lines += [f"· {w}" for w in (drc.get("warnings_detail") or [])[:6]]
        status = "check" if drc.get("warnings") or erc.get("warnings") else "ok"
        items.append(Item("layout.drc", "layout", "KiCad DRC and ERC",
                          "Confirm there are no errors and review each warning.",
                          status if clean else "warn", lines))
    cur_lines, cur_status = _currents(x)
    items.append(Item("layout.current", "layout", "Copper for the current",
                      "Tracks and vias of every power path carry its current (motor, LED strings, chargers, the input "
                      "connector) -- declare it (`currents:`) or widen the copper in KiCad where they do not.",
                      cur_status, cur_lines))
    hv = sorted((n for n in design.nets.values() if n.clearance and n.clearance > design.rules.clearance + 1e-9),
                key=lambda n: n.name)
    if hv:
        items.append(Item(
            "layout.hv", "layout", "High-voltage spacing",
            "The copper of these nets keeps the IPC-2221B clearance for bare outer conductors (KiCad's DRC checks it); "
            "the pads of one part keep its package's spacing -- check those parts are rated for the voltage. Mains or "
            "anything above 60 V also needs creepage per IEC 62368-1, slots and an engineer.", "check",
            [f"{n.name}: {n.voltage:g} V → {n.clearance:g} mm to other copper" for n in hv]))
    items += _crystals(x)
    items += _antennas(x)
    pol = _polarity(x)
    if pol:
        items.append(Item("layout.polarity", "layout", "Polarity and pin 1",
                          f"Each mark below matches the silkscreen and the footprint (see {design.name}-polarity.svg); "
                          f"LED and diode cathodes point the way the circuit needs.", "check", pol))
    if x.placed:
        step = rep.get("outputs", {}).get("step")
        items.append(Item("layout.mechanical", "layout", "Mechanical fit",
                          "Outline, mounting holes, connector openings and tall parts fit the enclosure"
                          + (f" -- open `{step}` in your CAD tool" if step else "") + ".", "check", _mechanical(x)))
    tps = sorted((c for c in design.components.values() if c.part.kind == "testpoint" and c.placed),
                 key=lambda c: int(c.ref[2:]) if c.ref[2:].isdigit() else 0)
    if tps:
        H = design.board.height or 0.0
        lines, close = [], []
        for c in tps:
            pad = next((p.w for p in c.footprint.pads if p.is_copper), 0.0)
            lines.append(f"{c.ref} {c.value}: ({c.x:.2f}, {H - c.y:.2f}) mm from the bottom-left corner, "
                         f"{'back' if c.bottom else 'front'}, pad Ø{pad:g} mm")
        for i, a in enumerate(tps):
            for b in tps[i + 1:]:
                d = math.hypot(a.x - b.x, a.y - b.y)
                if a.bottom == b.bottom and d < 2.54:
                    close.append(f"{a.ref}-{b.ref} {d:.1f} mm")
        if close:
            lines.append("closer than 2.54 mm (standard 100-mil pogo pins): " + ", ".join(close) + "  ⚠")
        out_csv = rep.get("outputs", {}).get("testpoints") or f"{design.name}-testpoints.csv"
        items.append(Item("layout.testpoints", "layout", "Test pads",
                          f"Each pad is on the net it is named for, free to reach (not under a part, a connector or a "
                          f"cable), and at least 2.54 mm from the next one for standard pogo pins; a fixture takes its "
                          f"coordinates from `{out_csv}` (the placement file's frame).",
                          "warn" if close else "check", lines))
    items += _parts_items(x, report)
    first = (f"Order 5 boards and have 2 of them assembled ({design.fab.name}: PCBA quantity 2), bring them up with "
             f"{design.name}-bringup.md, and only then order more." if design.fab.assembly else
             f"Order the minimum batch from {design.fab.name}, assemble one or two, bring them up with "
             f"{design.name}-bringup.md, and only then order more.")
    items.append(Item("order.evt", "order", "Prototype batch first", first, "check"))
    items.append(Item("order.files", "order", "Order exactly these files",
                      "Upload the Gerber zip, BOM and CPL of this build: a rebuild can move parts and tracks, and the "
                      "review would no longer match.", "check"))
    for it in reversed(extra or []):            # first in its section
        at = next((i for i, o in enumerate(items) if o.section == it.section), len(items))
        items.insert(at, it)
    sheet = Sheet(design.name, scope, items)
    sheet.bringup = _bringup(x, items)
    return sheet


def review_summary(sheet: Sheet) -> dict:
    """What an agent should act on before a build: the scope verdict and the items that need attention,
    with their flagged lines (placement-only -- the build adds DRC, routing and current checks)."""
    attention = []
    for it in sheet.items:
        if it.status != "warn":
            continue
        flagged = [d for d in it.details if "⚠" in d] or it.details[:3]
        attention.append({"id": it.id, "title": it.title, "lines": flagged[:6]})
    return {"scope": sheet.scope.summary, "fit": sheet.scope.fit, "counts": sheet.counts(), "attention": attention}


# ----------------------------------------------------------------------------- fingerprint, files

_VOLATILE = {"uuid", "tstamp", "tstamps", "filled_polygon", "fill_segments", "generator", "generator_version",
             "island", "net_tie_pad_groups"}


def _normalise(node, volatile=frozenset(_VOLATILE | {"date"})):
    if isinstance(node, list):
        if node and isinstance(node[0], str) and node[0] in volatile:
            return None
        out = []
        for e in node:
            n = _normalise(e, volatile)
            if n is not None:
                out.append(n)
        return out
    if isinstance(node, float):
        return round(node, 4)
    return node


def board_fingerprint(paths: list[Path]) -> str:
    """A short hash of what the board *is*: the KiCad board and schematic without their UUIDs, zone
    fills, tool versions and title-block dates -- the same for a rebuild that produced the same board
    (on any day), different as soon as a part, a track or a value moves."""
    return _fingerprint(paths, b"pcbsmith-board-v2", frozenset(_VOLATILE | {"date"}))


def board_fingerprints(paths: list[Path]) -> set[str]:
    """The fingerprint and its pcbsmith 0.5/0.6 form (which still counted the title-block date), so a
    review or sign-off recorded by those versions is recognised."""
    return {board_fingerprint(paths), _fingerprint(paths, b"pcbsmith-board-v1", frozenset(_VOLATILE))}


def _fingerprint(paths: list[Path], salt: bytes, volatile: frozenset) -> str:
    from .sexpr import parse
    h = hashlib.sha256(salt)
    for p in paths:
        p = Path(p)
        if not p.is_file():
            continue
        try:
            tree = _normalise(parse(p.read_text(encoding="utf-8")), volatile)
            h.update(repr(tree).encode("utf-8"))
        except Exception:  # noqa: BLE001 -- not an s-expression: hash the bytes
            h.update(p.read_bytes())
    return h.hexdigest()[:16]


_TICK = re.compile(r"^\s*- \[([ xX])\] .*<!-- id:([\w.\-]+) -->\s*$")


def parse_ticks(text: str) -> tuple[str | None, dict[str, bool]]:
    """(fingerprint, {item id: ticked}) from a review markdown file."""
    m = re.search(r"Board fingerprint: `([0-9a-f]+)`", text)
    ticks = {}
    for line in text.splitlines():
        t = _TICK.match(line)
        if t:
            ticks[t.group(2)] = t.group(1).lower() == "x"
    return (m.group(1) if m else None), ticks


def _md_escape(s: str) -> str:
    return s.replace("\n", " ")


def render_review_md(sheet: Sheet, version: str = "", ticks: dict[str, bool] | None = None,
                     outputs: dict | None = None) -> str:
    ticks = ticks or {}
    outputs = outputs or {}
    c = sheet.counts()
    badge = {"ok": "✓ OK", "check": "• CHECK", "warn": "⚠ WARN"}
    lines = [f"# {sheet.name} — production review", "",
             f"Board fingerprint: `{sheet.fingerprint}`" + (f" (pcbsmith {version})" if version else ""), "",
             f"**Scope:** {sheet.scope.summary}", "",
             f"{len(sheet.items)} items: {c['warn']} need attention, {c['check']} to check, {c['ok']} passed pcbsmith's "
             f"checks (confirm them too).", "",
             "Check the DRC and ERC results before approving this draft. Work through every item in KiCad "
             f"(`{outputs.get('kicad_pro', sheet.name + '.kicad_pro')}`), tick it here or in `{sheet.name}-review.html`, "
             f"then run `pcbsmith signoff <build dir> --by \"Your Name\"`. Rebuilding a changed board resets the ticks.", ""]
    for key, title in SECTIONS:
        its = [i for i in sheet.items if i.section == key]
        if not its:
            continue
        lines += [f"## {title}", ""]
        for it in its:
            mark = "x" if ticks.get(it.id) else " "
            lines.append(f"- [{mark}] **{it.title}** ({badge[it.status]}) — {_md_escape(it.text)} <!-- id:{it.id} -->")
            for d in it.details:
                lines.append(f"    - {_md_escape(d)}")
        lines.append("")
    lines += ["## Sign-off", "", "_Not signed off yet._", ""]
    return "\n".join(lines)


def render_bringup_md(sheet: Sheet) -> str:
    lines = [f"# {sheet.name} — bring-up plan", "",
             "For the first boards (EVT): go step by step, on one board first, and write the results down.", ""]
    for i, (title, steps) in enumerate(sheet.bringup, 1):
        lines += [f"## {i}. {title}", ""] + [f"- [ ] {s}" for s in steps] + [""]
    return "\n".join(lines)
