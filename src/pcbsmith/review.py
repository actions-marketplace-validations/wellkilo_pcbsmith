"""Design review of a spec: the circuit mistakes that pass ERC but make a board that does not work.

ERC checks that pins are connected sensibly; it cannot know that a USB-C sink needs its own 5.1k on
each CC pin, that a supply net feeding ICs needs decoupling capacitors, that I2C needs pull-ups or
that an LED straight across a supply burns out. These checks catch the omissions an LLM (or a tired
human) typically makes. They are warnings, prefixed "review:", and stay quiet when unsure.
"""

from __future__ import annotations

import re

from .spec import Component, Design

__all__ = ["review"]

_I2C_RE = re.compile(r"^(?:.*_)?(?:I2C\d*_)?(SDA|SCL)\d*$", re.IGNORECASE)
_POWER_PIN = re.compile(r"^(A|D|IO|U|P)?V(CC|DD|IN|OUT|O$|I$|M|S|BAT|SYS|REG|BUS|IO|\d)", re.IGNORECASE)
_CONTROL_PIN = re.compile(r"^(EN|CHIP_EN|CHIP_PU|RESET|NRST|RST|NRESET|RUN|XRES|BOOT0)$", re.IGNORECASE)
_PASSIVE = {"resistor", "capacitor", "inductor", "led", "diode", "crystal", "connector", "switch", "encoder",
            "mechanical", "fuse", "ferrite", "part"}


def _kind(c: Component) -> str:
    if c.part.kind not in ("part", "", None):
        return c.part.kind
    prefix = "".join(ch for ch in c.ref if ch.isalpha()).upper()
    return {"R": "resistor", "C": "capacitor", "Y": "crystal", "X": "crystal", "U": "ic",
            "LED": "led"}.get(prefix, "part")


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
