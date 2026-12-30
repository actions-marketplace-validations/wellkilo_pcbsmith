"""Is this board the kind pcbsmith is made for?

pcbsmith is good at low-risk, standard boards: MCU carriers (ESP32 / RP2040 / STM32 / CH32), sensor
and adapter boards, test jigs, LED boards and keyboards. Some circuits need a layout that a
general-purpose placer and autorouter cannot promise, and an engineer has to own them:

- mains or other hazardous voltages (creepage, clearance, isolation slots, fusing),
- switching regulators and high currents (hot loop, switch node, copper for the current),
- high-speed buses (DDR, PCIe, MIPI, HDMI, USB 3, Ethernet: reference planes, stubs, crosstalk),
- precision analog front ends (ground partitioning, guarding),
- chip-down RF (50-ohm feed lines, matching networks, antenna tuning).

:func:`assess` looks for those in the spec -- net names, part names and descriptions -- and says what
to have reviewed by whom. It is a heuristic that errs on the side of asking: a flag is a reason for
an expert to look, not a verdict.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from .spec import Component, Design

__all__ = ["Flag", "Scope", "assess", "net_voltage"]


@dataclass
class Flag:
    key: str                 # mains | high_voltage | switching | current | high_speed | analog | rf
    level: str               # "out": outside what pcbsmith designs; "caution": fine, but an expert should look
    title: str
    detail: str
    refs: list[str] = field(default_factory=list)


@dataclass
class Scope:
    fit: str                 # "standard" | "caution" | "expert"
    kind: str                # what the board looks like: "MCU board (ESP32-C3)", "LED board", ...
    flags: list[Flag] = field(default_factory=list)

    @property
    def summary(self) -> str:
        if self.fit == "standard":
            return f"standard {self.kind}: the kind of board pcbsmith is made for"
        names = ", ".join(dict.fromkeys(f.title[:1].lower() + f.title[1:] if f.title[1:2].islower() else f.title
                                        for f in self.flags))
        if self.fit == "caution":
            return f"{self.kind} with parts an engineer should check: {names}"
        return f"needs an expert layout review ({names}): treat pcbsmith's output as a starting point"

    def to_dict(self) -> dict:
        return {"fit": self.fit, "kind": self.kind, "summary": self.summary, "flags": [asdict(f) for f in self.flags]}


# --- net names --------------------------------------------------------------------------------

_VOLT = re.compile(r"(?<![A-Z0-9])\+?(\d{1,4})V(\d{0,2})(?:AC|DC)?(?![A-Z0-9])", re.IGNORECASE)
_VOLT_SUFFIX = re.compile(r"(?:^|_)(\d{1,4})V(\d{0,2})(?:AC|DC)?$", re.IGNORECASE)
_MAINS_NET = re.compile(r"^(AC_?(L|N|IN|LINE|NEUTRAL|HOT)?\d?|L_?IN|N_?IN|LINE|NEUTRAL|MAINS\w*|HV\w*|PE|"
                        r"\w*_?(110|115|120|220|230|240)V\w*)$", re.IGNORECASE)
_HIGH_SPEED_NET = re.compile(r"(TMDS|HDMI|MIPI|CSI_?D|DSI_?D|PCIE|PCI_E|SATA|SSTX|SSRX|SS_?TX|SS_?RX|USB3|"
                             r"DDR|DQS|^DQ\d|^DM\d|LVDS|RGMII|RMII|^ETH_?(TX|RX)|MDI\d|^TD[+-]|^RD[+-]|"
                             r"^TX[PN]\d?$|^RX[PN]\d?$|^(TX|RX)\d?_?[PN]$|SERDES|^GT[XH]?_)", re.IGNORECASE)
_ANALOG_NET = re.compile(r"^(AGND|GNDA|AVDD|AVCC|VDDA|VREF\w*|REF_?IN\w*|BRIDGE_?[PN+-]\w*|LOADCELL\w*|"
                         r"THERMOCOUPLE\w*|TC_?[PN+-]|RTD_?\w*)$", re.IGNORECASE)

# --- parts -------------------------------------------------------------------------------------

_MAINS_PART = re.compile(r"(\btransformer\b|ac[- ]?dc|hlk-?pm|hi-?link|\bmains\b|\bvaristor\b|\bmov\b|"
                         r"\bx2 cap|\btriac\b|\bopto-?triac\b|moc30|\bsolid[- ]state relay\b|\bssr\b|"
                         r"230 ?vac|220 ?vac|120 ?vac|110 ?vac)", re.IGNORECASE)
_RELAY = re.compile(r"(^relay:|\brelay\b)", re.IGNORECASE)
_ISOLATOR = re.compile(r"(^isolator:|optocoupler|opto-?isolat|digital isolator|\bpc817\b|\bel357\b|\bsi86\d\d|"
                       r"\badum\d)", re.IGNORECASE)
_SWITCHER = re.compile(r"(\bbuck\b|\bboost\b|step[- ]?down|step[- ]?up|\bdc[- ]?dc\b|switching regulator|"
                       r"switch(ing|ed)[- ]mode|\bsepic\b|\bflyback\b|inverting regulator|synchronous rectif|"
                       r"\bmp1584|\blm2596|\bmt3608|\bxl15\d\d|\btps5\d{3}|\btps6\d{4}|\bsy8\d{3}|\bmp2\d{3})",
                       re.IGNORECASE)
_SW_PIN = re.compile(r"^(SW\d?|LX\d?|PH|PHASE|SW_?NODE|SWA|SWB)$", re.IGNORECASE)
_MOTOR = re.compile(r"(motor driver|h-?bridge|\bdrv8\d{3}|\btb6612|\ba4988|\btmc2\d{3}|\bl298|\bl9110|"
                    r"gate driver|\bbldc\b|stepper driver)", re.IGNORECASE)
_POWER_FET_PKG = re.compile(r"(TO-?220|TO-?247|TO-?263|D2PAK|TO-?252|DPAK|PowerPAK|SO-8FL|LFPAK)", re.IGNORECASE)
_HIGH_SPEED_PART = re.compile(r"(\bddr\d?\b|sdram|lpddr|\bpcie?\b|\bmipi\b|\bhdmi\b|\bsata\b|usb ?3|"
                              r"ethernet phy|\bphy\b|\brj45\b|magjack|\blan87|\bksz\d|\bw5500|\bdp83|\brtl8\d|"
                              r"serdes|\blvds\b)", re.IGNORECASE)
_ANALOG_PART = re.compile(r"(instrumentation amp|\binstr\.? amp|\bina\d{3}|\bad62\d|\bhx711|load ?cell|"
                          r"voltage reference|\bref\d{2,4}\b|\blm4040|\badr\d{3}|\bads1[12]\d\d|\bads12\d\d|"
                          r"\bad7\d{3}|\bmcp3[45]\d{2}|\bltc24\d\d|(16|18|20|24)[- ]bit (adc|sigma)|"
                          r"sigma[- ]delta|precision (op-?amp|adc)|thermocouple|\bmax3185|\bmax31865|rtd)",
                          re.IGNORECASE)
_RF_PART = re.compile(r"(\bnrf5\d|\bnrf24|\bsx12\d\d|\bsx126\d|\bcc1101|\bcc2\d{3}|\brfm9\d|\brfm6\d|\blora\b|"
                      r"transceiver ic|rf transceiver|\bbalun\b|\bat86rf|\bsi44\d\d|\bmrf24|\bdw1000|"
                      r"\besp32-?(c3|s3|c6|h2)?\b(?!.*(wroom|wrover|mini|module)))", re.IGNORECASE)
_RF_CONN = re.compile(r"(u\.fl|\bufl\b|\bipex\b|\bmhf\b|\bsma\b|\brp-?sma\b|\bmmcx\b|coaxial)", re.IGNORECASE)
_MODULE = re.compile(r"(module|wroom|wrover|\bmini-1\b|\bpico\b|breakout)", re.IGNORECASE)
_DELIVERS = re.compile(r"(regulator|\bldo\b|converter|driver|charger|power stage|load switch|e-?fuse|"
                       r"power module)", re.IGNORECASE)
_PROTECTION = re.compile(r"(\besd\b|\btvs\b|surge|protection|transient|suppress)", re.IGNORECASE)
_AMPS = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s?(mA|A)\b")


def net_voltage(name: str) -> float | None:
    """3V3 -> 3.3, +5V -> 5, VIN_12V -> 12, 1V8 -> 1.8; None when the name carries no voltage."""
    for rx in (_VOLT_SUFFIX, _VOLT):
        m = rx.search(name)
        if m:
            whole, frac = m.group(1), m.group(2)
            try:
                return float(f"{int(whole)}.{frac}") if frac else float(int(whole))
            except ValueError:
                return None
    return None


def _text(c: Component) -> str:
    p = c.part
    return " ".join(str(x) for x in (p.key, p.symbol_id or "", p.description, p.value, c.footprint.lib_id,
                                     c.footprint.description) if x)


def _kind(c: Component) -> str:
    from .review import kind_of
    return kind_of(c)


def part_current(c: Component) -> float | None:
    """The largest current named in a part's description ("1 A LDO", "1.2 A per channel"), in amps."""
    best = None
    text = c.part.description or ""
    for m in _AMPS.finditer(text):
        if re.match(r"\s*(current[- ])?(limit|peak|surge|pulse|switch)", text[m.end():m.end() + 24], re.I):
            continue                    # "4A current limit" is not what the part delivers
        v = float(m.group(1)) / (1000.0 if m.group(2) == "mA" else 1.0)
        best = v if best is None else max(best, v)
    return best


def switching_regulators(design: Design) -> list[str]:
    """Parts that switch an inductor (a pin named SW/LX on an inductor's net) or say they are buck /
    boost / DC-DC converters."""
    inductor_nets = {n for n, net in design.nets.items()
                     for ref, _ in net.pins if _kind(design.components[ref]) == "inductor"}
    found = []
    for c in design.components.values():
        if _kind(c) in ("resistor", "capacitor", "inductor", "led", "diode", "connector", "switch", "crystal",
                        "mechanical", "ferrite", "fuse"):
            continue
        sw_pin = any(_SW_PIN.match(name) and any(design.net_of(c.ref, pad) in inductor_nets for pad in pads)
                     for name, pads in c.part.pins.items())
        if sw_pin or _SWITCHER.search(_text(c)):
            found.append(c.ref)
    return found


def _profile(design: Design) -> str:
    comps = [c for c in design.components.values() if c.part.kind not in ("mechanical", "testpoint")]
    kinds = [_kind(c) for c in comps]
    mcu_like = [c for c in comps if re.search(r"(mcu|microcontroller|esp32|rp2040|stm32|ch32|atmega|attiny|"
                                              r"nrf5|samd|cortex|risc-v|avr)", _text(c), re.IGNORECASE)]
    if mcu_like:
        names = []
        for c in mcu_like:
            v = c.part.value or c.part.key
            if v not in names:
                names.append(v)
        what = "keyboard" if design.nets and any(n.startswith(("ROW", "COL")) for n in design.nets) and \
            kinds.count("switch") >= 8 else "MCU board"
        return f"{what} ({', '.join(names[:2])})"
    logic = [c for c in comps if re.search(r"(\bcpld\b|\bfpga\b|max ?ii|\bice40|\bgowin|\bepm\d|"
                                           r"\blattice\b)", _text(c), re.IGNORECASE)]
    if logic:
        return f"programmable-logic board ({logic[0].part.value or logic[0].part.key})"
    if any(_MOTOR.search(_text(c)) for c in comps):
        return "motor driver board"
    if kinds.count("led") >= max(3, len(comps) // 3):
        return "LED board"
    if any(re.search(r"(usb.{0,12}(uart|serial)|uart bridge|ch340|cp210|ft232)", _text(c), re.IGNORECASE)
           for c in comps):
        return "USB adapter"
    if any(c.part.kind == "sensor" or re.search(r"\bsensor\b", _text(c), re.IGNORECASE) for c in comps):
        return "sensor board"
    if any(re.search(r"(charger|li-?ion|lipo)", _text(c), re.IGNORECASE) for c in comps):
        return "charger board"
    if kinds and kinds.count("connector") >= max(2, len(comps) // 2):
        return "adapter / breakout board"
    if any(k == "regulator" or re.search(r"regulator|ldo", _text(c), re.IGNORECASE) for k, c in zip(kinds, comps)):
        return "power board"
    return "small board"


def assess(design: Design) -> Scope:
    flags: list[Flag] = []
    comps = design.components
    nets = design.nets

    # --- hazardous / high voltage -----------------------------------------------------------
    mains_nets = sorted(n for n in nets if _MAINS_NET.match(n))
    volts = {n: v for n, net in nets.items() if (v := (net.voltage if net.voltage is not None else net_voltage(n)))
             is not None}
    hv = sorted((n for n, v in volts.items() if v > 60), key=lambda n: -volts[n])
    mains_parts = sorted(c.ref for c in comps.values() if _MAINS_PART.search(_text(c)))
    if mains_nets or hv or mains_parts:
        what = ", ".join((mains_nets + hv)[:4] + mains_parts[:4])
        flags.append(Flag(
            "mains", "out", "Mains / hazardous voltage",
            f"{what}: voltages above 60 V DC or mains need creepage and clearance per IEC 62368-1, isolation "
            f"slots, fusing and safety-rated parts. pcbsmith applies none of that -- a qualified engineer has "
            f"to lay out and approve the high-voltage side (or use a certified power module).",
            mains_nets + hv + mains_parts))
    mid = sorted((n for n, v in volts.items() if 30 < v <= 60), key=lambda n: -volts[n])
    if mid:
        flags.append(Flag(
            "high_voltage", "caution", "30-60 V nets",
            f"{', '.join(mid[:4])}: above 30 V IPC-2221B asks for 0.6 mm between bare outer conductors -- pcbsmith "
            f"keeps that around their copper and KiCad's DRC checks it. Check that the parts on these nets are rated "
            f"for the voltage and their pins spaced for it (a net named without its voltage: `voltages: {{NET: 48}}`).",
            mid))
    relays = sorted(c.ref for c in comps.values() if _RELAY.search(_text(c)) and c.ref not in mains_parts)
    if relays:
        flags.append(Flag(
            "relay", "caution", "Relay contacts",
            f"{', '.join(relays)}: if the contacts switch mains or more than 30 V, the contact side needs the "
            f"clearance and slots of a high-voltage design, and the coil a flyback diode.", relays))
    isolators = sorted(c.ref for c in comps.values() if _ISOLATOR.search(_text(c)))
    if isolators:
        flags.append(Flag(
            "isolation", "caution", "Isolation barrier",
            f"{', '.join(isolators)}: an isolation barrier only isolates if no copper, pour or part crosses it -- "
            f"pcbsmith pours ground across the whole board. Draw the barrier (and the creepage it needs) by hand.",
            isolators))

    # --- switching regulators and current ---------------------------------------------------
    switchers = switching_regulators(design)
    big = [r for r in switchers if (part_current(comps[r]) or 0) > 2]
    if switchers:
        flags.append(Flag(
            "switching", "out" if big else "caution", "Switching regulator",
            f"{', '.join(switchers)}: a DC-DC converter works or fails by its layout -- the input capacitor / "
            f"switch / diode loop as small as possible, a short switch node, the feedback divider away from it. "
            f"pcbsmith keeps the parts near each other but does not lay out the power stage: compare it with the "
            f"datasheet's layout example in KiCad{' -- above 2 A this needs an expert' if big else ''}, or use a "
            f"ready-made module.", switchers))
    motors = sorted(c.ref for c in comps.values() if _MOTOR.search(_text(c)))
    # a rating in the description only means a load current for parts that deliver it (an ESD diode's
    # "5A" is a surge rating, a MOSFET's "5.8A" a maximum)
    heavy = sorted(c.ref for c in comps.values() if c.ref not in switchers and (part_current(c) or 0) > 2
                   and _DELIVERS.search(_text(c)) and not _PROTECTION.search(_text(c)))
    power_fets = sorted(c.ref for c in comps.values() if _POWER_FET_PKG.search(c.footprint.name))
    if motors or heavy or power_fets:
        refs = sorted(set(motors) | set(heavy) | set(power_fets))
        out = bool(heavy)
        flags.append(Flag(
            "current", "out" if out else "caution", "High current",
            f"{', '.join(refs)}: motor drivers and power stages carry amps. pcbsmith routes power nets "
            f"{design.rules.power_track:g} mm wide (about {track_current(design.rules.power_track):.1f} A on an "
            f"outer layer at +10 C) -- check the current paths, thermal pads and vias against the load"
            f"{'; above 2 A an engineer should size the copper' if out else ''}.", refs))

    # --- high speed --------------------------------------------------------------------------
    hs_nets = sorted(n for n in nets if _HIGH_SPEED_NET.search(n))
    hs_parts = sorted(c.ref for c in comps.values() if _HIGH_SPEED_PART.search(_text(c)))
    if hs_nets or hs_parts:
        what = ", ".join(hs_parts[:4] + hs_nets[:6])
        flags.append(Flag(
            "high_speed", "out", "High-speed interface",
            f"{what}: DDR, PCIe, MIPI, HDMI, USB 3, Ethernet and other fast buses need continuous reference "
            f"planes, controlled impedance on the real stackup, short stubs and crosstalk margins. pcbsmith matches "
            f"lengths and (on 4+ layers) sizes pairs for JLCPCB's stackup, but does not do signal-integrity design.",
            hs_parts + hs_nets))

    # --- precision analog -------------------------------------------------------------------
    an_nets = sorted(n for n in nets if _ANALOG_NET.match(n))
    an_parts = sorted(c.ref for c in comps.values() if _ANALOG_PART.search(_text(c)))
    if an_nets or an_parts:
        flags.append(Flag(
            "analog", "caution", "Precision analog",
            f"{', '.join(an_parts[:4] + an_nets[:4])}: pcbsmith pours one ground everywhere and does not separate "
            f"analog and digital return currents or guard sensitive inputs. Keep switching and digital tracks away "
            f"from the analog front end and check its grounding in KiCad.", an_parts + an_nets))

    # --- RF -------------------------------------------------------------------------------------
    rf_chips = sorted(c.ref for c in comps.values() if _RF_PART.search(_text(c)) and not _MODULE.search(_text(c)))
    rf_conns = sorted(c.ref for c in comps.values() if _RF_CONN.search(_text(c)))
    if rf_chips or rf_conns:
        flags.append(Flag(
            "rf", "out" if rf_chips else "caution", "RF",
            f"{', '.join(rf_chips + rf_conns)}: an antenna feed is a 50-ohm controlled-impedance line with a "
            f"matching network that is tuned on the real board. pcbsmith does not design RF -- use a certified "
            f"module with its own antenna (ESP32-*-WROOM style), or have the RF section laid out by an expert.",
            rf_chips + rf_conns))

    fit = "standard" if not flags else ("expert" if any(f.level == "out" for f in flags) else "caution")
    return Scope(fit=fit, kind=_profile(design), flags=flags)


def track_current(width_mm: float, rise_c: float = 10.0, copper_um: float = 35.0, inner: bool = False) -> float:
    """IPC-2221 current capacity (A) of a track: I = k * dT^0.44 * A^0.725, A in mil^2
    (k = 0.048 outer, 0.024 inner layers)."""
    area_mil2 = (width_mm / 0.0254) * (copper_um / 25.4)
    k = 0.024 if inner else 0.048
    return k * rise_c ** 0.44 * area_mil2 ** 0.725
