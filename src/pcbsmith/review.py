"""Design review of a spec: the circuit mistakes that pass ERC but make a board that does not work.

ERC checks that pins are connected sensibly; it cannot know that a USB-C sink needs its own 5.1k on
each CC pin, that a supply net feeding ICs needs decoupling capacitors, that I2C needs pull-ups or
that an LED straight across a supply burns out. These checks catch the omissions an LLM (or a tired
human) typically makes. They are warnings, prefixed "review:", and stay quiet when unsure.
"""

from __future__ import annotations

import re

from .spec import Component, Design

__all__ = ["review", "kind_of", "pin_names", "is_power_pin", "is_source_pin", "is_control_pin"]

_VOLTAGE_PIN = re.compile(r"^\+?\d+V\d*$|^\d+\.\d+V$", re.IGNORECASE)     # module pins: 3V3, 5V, 1.8V
_I2C_RE = re.compile(r"^(?:.*_)?(?:I2C\d*_)?(SDA|SCL)\d*$", re.IGNORECASE)
_POWER_PIN = re.compile(r"^(A|D|IO|U|P)?V(CC|DD|IN|OUT|O$|I$|M|S|BAT|SYS|REG|BUS|IO|\d)", re.IGNORECASE)
_CONTROL_PIN = re.compile(r"^(EN|CHIP_EN|CHIP_PU|RESET|NRST|RST|NRESET|RUN|XRES|BOOT0)$", re.IGNORECASE)
_PASSIVE = {"resistor", "capacitor", "inductor", "led", "diode", "crystal", "connector", "switch", "encoder",
            "mechanical", "fuse", "ferrite", "battery", "testpoint", "part"}
# pins that can feed a rail: regulator and charger outputs, internal regulators, switch nodes
_SOURCE_PIN = re.compile(r"^(V?OUT\w*|VO\d?|VREG\w*|REG\w*|V3|V33|\w*_?OUT|LX\d?|SW\d?|VBAT|BAT\+?|VSYS|"
                         r"\w*CAP\w*|VDDCORE|VCORE|VFB|FB)$", re.IGNORECASE)
_FEEDS = {"connector", "battery", "testpoint"}
# parts power may pass through on its way to a rail
_SERIES = {"switch", "fuse", "ferrite", "inductor", "diode", "mosfet"}


def kind_of(c: Component) -> str:
    """What a part is (resistor, capacitor, ic, connector, ...): its curated kind, else a guess from the
    reference prefix."""
    if c.part.kind not in ("part", "", None):
        return c.part.kind
    prefix = "".join(ch for ch in c.ref if ch.isalpha()).upper()
    return {"R": "resistor", "C": "capacitor", "Y": "crystal", "X": "crystal", "U": "ic", "IC": "ic",
            "LED": "led", "J": "connector", "P": "connector", "CN": "connector", "USB": "connector",
            "BT": "battery", "BAT": "battery", "TP": "testpoint", "SW": "switch", "S": "switch", "F": "fuse",
            "FB": "ferrite", "L": "inductor", "D": "diode", "Q": "mosfet"}.get(prefix, "part")


_kind = kind_of
PASSIVE_KINDS = _PASSIVE


def pin_names(c: Component, pad: str) -> list[str]:
    """The symbol pin names on a pad (a pad can carry several: GND, EP)."""
    return [n for n, pads in c.part.pins.items() if pad in pads]


def is_power_pin(c: Component, pad: str) -> bool:
    """A supply input or output pin: VCC, VDD*, VIN, VOUT, V3, VBAT..."""
    names = [n for n in pin_names(c, pad) if not n.isdigit()]
    return any(_POWER_PIN.match(n) or "VCC" in n.upper() or "VDD" in n.upper() or _VOLTAGE_PIN.match(n)
               for n in names)


def is_source_pin(c: Component, pad: str) -> bool:
    """A pin that can feed a rail: a regulator output, a switch node, an internal regulator."""
    return any(_SOURCE_PIN.match(n) for n in pin_names(c, pad))


def is_control_pin(name: str) -> bool:
    return bool(_CONTROL_PIN.match(name))


# chip family -> strapping pins: (pin name pattern, the level it needs at reset, what goes wrong otherwise)
_STRAPS = [
    (r"esp32-?(c3|c5|c6|c61|h2)", [
        (r"(IO|GPIO)8", "high", "is a strapping pin that must be high at reset for the download mode (BOOT button, "
                                "USB flashing) and has no pull of its own -- add a 10k pull-up to 3V3 (an LED to the "
                                "rail is not enough)"),
    ]),
    (r"esp32-?s[23]", [
        (r"(IO|GPIO)46", "low", "is a strapping pin: pulled high, it blocks the download mode -- leave it low or open"),
        (r"(IO|GPIO)45", "low", "sets the flash voltage at reset: pulled high, a 3.3 V flash will not boot -- leave it "
                                "low or open"),
    ]),
    (r"esp32(?!-?[a-z]\d)", [
        (r"(IO|GPIO)12|MTDI", "low", "sets the flash voltage at reset: pulled high, a 3.3 V flash module will not boot "
                                     "-- leave it low or open (or burn the VDD_SDIO eFuse)"),
        (r"(IO|GPIO)2", "low", "must be low or open at reset for the download mode -- no pull-up on it"),
    ]),
]


def review(design: Design) -> list[str]:
    nets = design.nets
    comps = design.components
    pads_of: dict[str, list[str]] = {}            # ref -> pads that are in some net
    net_of = {}
    for name, net in nets.items():
        for ref, pad in net.pins:
            pads_of.setdefault(ref, []).append(pad)
            net_of[(ref, pad)] = name

    def other_nets(ref: str, pad: str) -> list[str]:
        """Nets on the other pins of a 2-terminal part."""
        return [net_of[(ref, p)] for p in pads_of.get(ref, []) if p != pad]

    def is_ground(n: str | None) -> bool:
        return n is not None and nets[n].is_ground

    def is_supply(n: str | None) -> bool:
        return n is not None and nets[n].supply and not nets[n].is_ground

    def two_terminal_to(net: str, kind: str, test) -> bool:
        """Does ``net`` hold a 2-terminal part of ``kind`` whose other side satisfies ``test``?"""
        for ref, pad in nets[net].pins:
            c = comps[ref]
            if _kind(c) == kind and len(c.footprint.pads) <= 3 and any(test(o) for o in other_nets(ref, pad)):
                return True
        return False

    out: list[str] = []

    # USB-C power sink: one 5.1k from CC1 and one from CC2 to GND
    for c in comps.values():
        cc = {name: c.part.pins.get(name) for name in ("CC1", "CC2")}
        if not all(cc.values()) or c.part.kind != "connector":
            continue
        cc_nets = {name: net_of.get((c.ref, pads[0])) for name, pads in cc.items()}
        if not any(cc_nets.values()):
            out.append(f"review: {c.ref} USB-C: CC1/CC2 are not connected -- a power sink needs a 5.1k "
                       f"resistor from each to GND, or USB-C chargers will not turn on 5 V")
            continue
        if cc_nets["CC1"] and cc_nets["CC1"] == cc_nets["CC2"]:
            out.append(f"review: {c.ref} USB-C: CC1 and CC2 share net {cc_nets['CC1']} -- use a separate 5.1k "
                       f"to GND on each (one shared resistor breaks e-marked cables and some chargers)")
            continue
        for name, n in cc_nets.items():
            if n and not two_terminal_to(n, "resistor", is_ground):
                out.append(f"review: {c.ref} USB-C: {name} (net {n}) has no resistor to GND -- a power sink "
                           f"needs 5.1k from each CC pin to GND")

    # supply nets feeding IC power pins (VCC, VDD.., VIN, VM, V3...) need a capacitor to ground
    def power_pin(ref: str, pad: str) -> bool:
        names = [n for n, pads in comps[ref].part.pins.items() if pad in pads and not n.isdigit()]
        return any(_POWER_PIN.match(n) or "VCC" in n.upper() or "VDD" in n.upper() for n in names)

    for name, net in nets.items():
        if not is_supply(name):
            continue
        ics = sorted({ref for ref, pad in net.pins if _kind(comps[ref]) not in _PASSIVE and power_pin(ref, pad)})
        if not ics:
            continue
        if not two_terminal_to(name, "capacitor", is_ground):
            out.append(f"review: supply {name} feeds {', '.join(ics)} but has no capacitor to GND -- add "
                       f"100 nF per power pin (`near: {ics[0]}.<pin>`) and a bulk capacitor")

    # I2C needs pull-ups (unless a module on the bus brings its own)
    for name, net in nets.items():
        if not _I2C_RE.match(name) or len(net.pins) < 2:
            continue
        if not any(_kind(comps[ref]) not in _PASSIVE | {"connector", "testpoint", "mechanical", "switch"}
                   for ref, _ in net.pins):
            continue                       # only wires between connectors and pads (a test fixture)
        if two_terminal_to(name, "resistor", is_supply):
            continue
        modules = [ref for ref, _ in net.pins if comps[ref].part.kind in ("module",) or
                   "module" in (comps[ref].part.description or "").lower()]
        if modules:
            continue
        out.append(f"review: {name} has no pull-up resistor -- I2C needs one per line (4.7k to the I/O "
                   f"supply) unless a breakout on the bus already has them")

    # crystal pins need load capacitors to ground
    for c in comps.values():
        if _kind(c) != "crystal":
            continue
        signal = []
        for pad in pads_of.get(c.ref, []):
            n = net_of[(c.ref, pad)]
            if not is_ground(n) and n not in signal:
                signal.append(n)
        missing = [n for n in signal if not two_terminal_to(n, "capacitor", is_ground)]
        if signal and missing:
            out.append(f"review: crystal {c.ref}: {', '.join(missing)} has no load capacitor to GND -- add one "
                       f"per crystal pin (see the part's notes for the value)")

    # reset / enable / boot-mode pins left open: pcbsmith marks unused pins no-connect, so ERC stays
    # quiet -- but an ESP32 with EN floating does not start, an STM32 with BOOT0 floating may not boot
    for c in comps.values():
        if _kind(c) in _PASSIVE:
            continue
        for name, pads in c.part.pins.items():
            if not _CONTROL_PIN.match(name) or not pads:
                continue
            if all((c.ref, p) not in net_of for p in pads):
                what = "BOOT0 low (10k to GND)" if name.upper().startswith("BOOT") else \
                    "a pull-up (10k to the supply; ESP32 EN also 1 uF to GND)"
                out.append(f"review: {c.ref}.{name} is not connected -- it usually needs {what}")

    # a rail that feeds chips but has nothing feeding it: no connector, battery, regulator output or
    # switch / fuse / diode / ferrite from a rail that is fed -- usually a forgotten regulator
    def pin_names(ref: str, pad: str) -> list[str]:
        return [n for n, pads in comps[ref].part.pins.items() if pad in pads]

    fed: set[str] = set()
    for name, net in nets.items():
        for ref, pad in net.pins:
            k = _kind(comps[ref])
            if k in _FEEDS or (k not in _PASSIVE and any(_SOURCE_PIN.match(n) for n in pin_names(ref, pad))):
                fed.add(name)
                break
    grew = True
    while grew:                                   # through switches, fuses, diodes, ferrites ...
        grew = False
        for c in comps.values():
            if _kind(c) not in _SERIES:
                continue
            mine = {net_of[(c.ref, p)] for p in pads_of.get(c.ref, [])}
            if len(mine) >= 2 and any(is_supply(n) for n in mine & fed) and not mine <= fed:
                fed |= {n for n in mine if not is_ground(n)}
                grew = True
    for name, net in nets.items():
        if not is_supply(name) or name in fed:
            continue
        ics = sorted({ref for ref, pad in net.pins if _kind(comps[ref]) not in _PASSIVE and power_pin(ref, pad)})
        if ics:
            out.append(f"review: supply {name} feeds {', '.join(ics)} but nothing supplies it -- connect a "
                       f"regulator output, a connector pin or a battery to {name}")

    # ground has to leave the board too
    feeders = [c.ref for c in comps.values() if _kind(c) in ("connector", "battery")]
    gnd = max((n for n in nets.values() if n.is_ground), key=lambda n: len(n.pins), default=None)
    if feeders and gnd is not None and not any(_kind(comps[ref]) in ("connector", "battery") for ref, _ in gnd.pins):
        out.append(f"review: {gnd.name} does not reach any connector or battery ({', '.join(sorted(feeders)[:4])}) "
                   f"-- without a ground return nothing on the board is powered")

    # ESP32 strapping pins: read once at reset, they decide whether the chip can be flashed at all
    for c in comps.values():
        text = f"{c.part.key} {c.part.value} {c.part.description}"
        rules = next((r for fam, r in _STRAPS if re.search(fam, text, re.I)), None)
        if not rules:
            continue
        for pattern, want, why in rules:
            pads = [p for n, ps in c.part.pins.items() if re.fullmatch(pattern, n, re.I) for p in ps]
            nets_ = {net_of[(c.ref, p)] for p in pads if (c.ref, p) in net_of}
            pin = next((n for n, ps in c.part.pins.items() if re.fullmatch(pattern, n, re.I)), pattern)
            up = any(is_supply(n) or two_terminal_to(n, "resistor", is_supply) for n in nets_)
            down = any(is_ground(n) or two_terminal_to(n, "resistor", is_ground) for n in nets_)
            if want == "high" and not up:
                out.append(f"review: {c.ref}.{pin} {why}")
            elif want == "low" and up and not down:
                out.append(f"review: {c.ref}.{pin} {why}")

    # LED straight across a supply
    for c in comps.values():
        if _kind(c) != "led":
            continue
        a = [net_of.get((c.ref, p)) for p in c.part.pins.get("A", [])]
        k = [net_of.get((c.ref, p)) for p in c.part.pins.get("K", [])]
        if a and k and is_supply(a[0]) and is_ground(k[0]):
            out.append(f"review: LED {c.ref} sits straight across {a[0]} and {k[0]} -- add a series resistor "
                       f"(1k for a few mA)")
    return out
