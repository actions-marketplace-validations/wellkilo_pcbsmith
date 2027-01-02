"""Spec format reference (for humans and agents) and a JSON Schema."""

from __future__ import annotations

SPEC_REFERENCE = """\
pcbsmith spec reference (YAML or JSON)
======================================

name: my-board                    # file-safe name, used for output files
description: what the board does  # optional
# pcbsmith: "0.5"                 # optional: the version this board was reviewed with ("0.5" = any 0.5.x,
#                                 # "0.5.1" = exactly); another version refuses to build it (routing could differ)

board:
  size: [40, 30]                  # mm (width, height). Omit to auto-size.
  # shape: round                  # a circle (size [d, d] or `diameter: d`); `at:` and edges work as usual
  # outline: [[18, 0], [36, 11], [36, 33], [18, 44], [0, 33], [0, 11]]   # any polygon (mm, y down)
  # outline: badge.svg            # or a drawing: an .svg file next to the spec (holes in it become
  #                               # cut-outs; with `size:` it is scaled to fit), or SVG path data in mm:
  # outline: {path: "M25 46 C11 36 1 27 1 15 A13 13 0 0 1 25 9 A13 13 0 0 1 49 15 C49 27 39 36 25 46 Z"}
  # cutouts: [{circle: [20, 15, 4]}, {rect: [2, 2, 8, 6]}]   # holes in the board: circle [x, y, r], rect
  #                                  [x0, y0, x1, y1] or polygon [[x, y], ...]; parts and tracks keep clear
  # fab: jlcpcb                    # board house: jlcpcb (default) | pcbway | oshpark | aisler -- its design
  #                               # rules, solder mask/finish, BOM/CPL format and ordering steps
  mounting_holes: m3              # optional: four M3 holes in the corners
  corner_radius: 1                # optional rounded corners (mm)
  ground_pour: true               # GND copper pour on the outer layers (default true)
  pin_labels: true                # net names on the silkscreen next to header/terminal pins (default true)
  # text: "MACROPAD rev1"         # a line of silkscreen text, put in free space near an edge
  # order_number: true            # JLCPCB: mark where its order number goes (JLCJLCJLCJLC on the bottom
                                  # silkscreen, or `top`); pick "Order Number (Specify Position)"
  color: green                    # solder mask: green, black, blue, red, purple, yellow, white (renders;
                                  # pick the same colour when ordering)
  margin: 0.8                     # keep-out from the board edge for parts (mm)
  layers: 2                       # 2, 4 or 6 (JLCPCB stackups JLC04161H-7628 / JLC06161H-2116).
                                  # 4: In1 solid GND plane, In2 signals + main supply pour (a second
  # planes: [GND, 3V3]            #    solid plane when two nets are given here).
                                  # 6: In1 + In4 GND planes, In2/In3 signals (+ GND / supply pours)

rules:                            # optional; defaults are JLCPCB-safe
  track: 0.25                     # signal track width (mm)
  power_track: 0.5                # width for power/ground nets (mm)
  clearance: 0.2                  # copper-to-copper (mm)
  via: {diameter: 0.6, drill: 0.3}
  hdi: false                      # true (4/6 layers): laser microvias 0.25/0.1 mm (outer <-> first inner
                                  # layer) and buried vias -- JLCPCB HDI service, costs more
  placement_gap: 0.6              # extra space between part courtyards (mm)
  near_gap: 0.15                  # spacing between a `near:` part and its target (raise to 0.3-0.5 to
                                  # leave more routing room around dense QFNs: faster routing)
  # nets on fine-pitch pads (QFN/TSSOP, 0.4-0.5 mm) automatically get 0.15 mm tracks/clearance

parts:                            # reference -> part. References: letters + number (R1, U2, J3)
  # curated parts (see `pcbsmith parts list`), with JLCPCB/LCSC numbers built in:
  R1: {part: resistor, value: 10k}            # 0603; value table picks a JLCPCB basic part
  C1: {part: capacitor, value: 100nF}         # 0603 (10uF/22uF default to 0805)
  D1: {part: led, color: red}                 # red, green, yellow, white
  U1: {part: ams1117-3.3}
  J1: {part: usb-c-16p, edge: left}           # edge connectors face outwards automatically
  J2: {part: header, count: 4}                # 2.54 mm header (rows: 2 for dual-row)
  # any KiCad library part (see `pcbsmith parts search <text>`):
  U2: {symbol: "Sensor:BME280", lcsc: C92489}  # footprint comes from the symbol
  U3: {symbol: "Timer:NE555D", footprint: "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"}
  Q1: {footprint: "Package_TO_SOT_SMD:SOT-23", lcsc: C20917, value: AO3400A}  # pins = pad numbers
  # ANY LCSC part by number -- footprint, pin names and 3D model are imported automatically
  # (`pcbsmith parts import C2040` shows the pin names first):
  U4: {lcsc: C2040}

  # placement hints (all optional):
  #   edge: left|right|top|bottom     put the part on that board edge
  #   near: U1  or  near: U1.VIN      keep close to a part or one of its pins (decoupling caps!)
  #   at: [x, y]  or  [x, y, rot]     fixed position in mm from the top-left corner (footprint
  #                                   origin; the key centre for switch-mx / encoder-ec11)
  #   rot: 90                         fixed rotation (degrees, counter-clockwise)
  #   side: bottom                    mount on the back (decoupling caps under an IC, pull-ups, ...)
  #   block: Power                    schematic group (default: each IC with its support parts)
  # other keys: value, lcsc (override), dnp: true (not assembled), package ("0603"/"0805")

nets:                             # net name -> list of REF.PIN
  GND: [U1.GND, C1.2, J1.GND]     # PIN = pin name (from the part / KiCad symbol) or pad number
  3V3: [U1.VOUT, C1.1, R1.1]
  # names matching GND/VCC/VDD/VBUS/3V3/5V/VIN/VOUT/VBAT... get power track widths;
  # list extra ones in `power_nets: [MOTOR_V]`

currents: {VM: 2.4, MOTA1: 1.2}   # optional: amps a net carries -> its tracks are sized for it (IPC-2221,
                                  # +10 °C, 1 oz outer copper: 1 A 0.3 mm, 3 A 1.4 mm) and kept on the outer layers;
                                  # they neck down only right at fine-pitch pads. The review checks widths and vias.
test_points: [3V3, VBUS, GND, SDA] # optional: a bare test pad per net (TP1..., labelled with the net), for probes
                                  # and pogo-pin test fixtures -- nothing to assemble; <name>-testpoints.csv has
                                  # their coordinates. Or {nets: [...], side: bottom, size: 1.5} (pad Ø 1/1.5/2/2.5 mm;
                                  # on the back for a bed of nails)
voltages: {HV: 48}                # optional: volts on a net whose name does not say it (VIN_48V does). Above 30 V
                                  # its copper keeps the IPC-2221B clearance (31-150 V 0.6 mm, -300 V 1.25 mm,
                                  # -500 V 2.5 mm), checked by KiCad's DRC

matrix:                           # optional: a key-switch matrix (keyboards, macropads) in a few lines
  rows: 3                         # -> SW1..SW9 (switch-mx) on a grid, a diode per key placed next to it
  cols: 3                         #    (D1..D9, diode-1n4148w), nets COL0.., ROW0.. and K1..
  at: [14.95, 42]                 # centre of the top-left key (mm from the board's top-left corner)
  pitch: 19.05                    # key spacing (1u = 19.05 mm), or [x, y]
  row_pins: [U1.PD4, U1.PD6, U1.PD7]   # one MCU pin per row and per column
  col_pins: [U1.PB4, U1.PB5, U1.PB6]
  # skip: [[2, 0]]  (grid positions [row, col] without a key)   diode_direction: col2row | row2col
  # ref_start: 1  (first key number)   switch: switch-mx   diode: diode-1n4148w   diodes: true

ring:                             # optional: parts on a circle (LED rings, clocks)
  part: ws2812b                   # -> D1..D12 every 30 degrees from the top, clockwise, turned along it
  count: 12
  radius: 17                      # mm around `center: [x, y]` (default: the middle of the board)
  power: {VDD: 5V, VSS: GND}      # pin -> net for every part
  chain: [DOUT, DIN]              # each part's DOUT to the next one's DIN; `first:` / `last:` name the ends
  decouple: {value: 100nF, pin: VDD}   # a capacitor next to every part, from that pin's net to ground

modules:                          # optional: reusable sub-circuits (`pcbsmith modules list`, or a local .yaml file)
  pwr:
    use: usb-c-3v3-esd            # built-in block (usb-c-3v3, i2c-pullups, status-led, reset-rc, lipo-charger...)
    edge: left                    # optional: overrides edge of the module's connector; `side:`, `block:`, `near:` work too
    nets: {3V3: 3V3, GND: GND, USB_DP: USB_DP, USB_DN: USB_DN}
  led:
    use: status-led               # or a local file: `./blocks/my-driver.yaml`
    params: {color: green, resistor: 1k}
    nets: {IN: 3V3, GND: GND}

diff_pairs:                       # optional. USB-style names (X_DP/X_DM, X_D+/X_D-) pair up automatically;
  USB: {nets: [USB_DP, USB_DN], impedance: 90, max_skew: 0.15}   # `diff_pairs: []` turns that off
  # on 4/6-layer boards both nets are routed side by side first (`coupled: false` to skip that);
  # lengths are matched after routing (serpentines) and checked by KiCad DRC (skew rule).
  # 4-layer boards: width/gap solved for the impedance over the In1 ground plane (gap: 0.15 default);
  # 2-layer boards cannot control impedance (plane 1.5 mm away) -- tight coupling + length matching only.

length_groups:                    # optional: a parallel bus (RGB LCD, SDRAM...) routed to equal length --
  LCD: {nets: "LCD_*", max_skew: 5}   # names or patterns; serpentines go on the shorter nets after
                                  # routing and KiCad's DRC re-checks the spread (default max_skew 2.5 mm)

Pin names: `pcbsmith parts show <part>` lists them. Multi-unit symbols (e.g. dual op-amps)
use unit suffixes: +A, -A, +B, -B. Names with a slash (IO20/RXD) also answer to each half.

Workflow for agents
-------------------
1. pcbsmith parts search "<chip>"   -> pick curated part or KiCad symbol (+ `parts lcsc Cxxxx` to verify),
   or pcbsmith parts import Cxxxx  -> any LCSC part, then `{lcsc: Cxxxx}` in the spec
2. write the spec; pcbsmith check spec.yaml --json   -> fix every error it lists
3. pcbsmith build spec.yaml --json  -> read report.json: drc.errors, drc.unconnected, erc, advice
   (dense boards with QFN parts can take a few minutes to route; --effort fast skips the optimizer)
4. look at build/<name>/<name>-top.png and -schematic.pdf; adjust hints/size; rebuild until "ok": true
"""


def spec_json_schema() -> dict:
    num = {"type": "number"}
    part = {
        "type": "object",
        "properties": {
            "part": {"type": "string", "description": "curated part key (pcbsmith parts list)"},
            "symbol": {"type": "string", "description": "KiCad symbol id Lib:Name"},
            "footprint": {"type": "string", "description": "KiCad footprint id Lib:Name"},
            "value": {"type": ["string", "number"]},
            "package": {"type": "string"},
            "color": {"type": "string"},
            "count": {"type": "integer", "minimum": 1},
            "rows": {"type": "integer", "enum": [1, 2]},
            "lcsc": {"type": "string", "pattern": "^C[0-9]+$"},
            "dnp": {"type": "boolean"},
            "edge": {"type": "string", "enum": ["left", "right", "top", "bottom"]},
            "near": {"type": "string"},
            "thermal_vias": {"type": "boolean", "default": True,
                             "description": "Keep heatsink holes inside a matching exposed SMD pad."},
            "at": {"type": "array", "items": num, "minItems": 2, "maxItems": 3},
            "rot": num,
            "side": {"type": "string", "enum": ["top", "bottom"]},
            "block": {"type": "string", "description": "schematic block name"},
            "facing": {"type": "string", "enum": ["+x", "-x", "+y", "-y"],
                       "description": "which way the footprint's mating side points (connectors from LCSC)"},
            "rotation": num, "note": {"type": "string"}, "description": {"type": "string"},
        },
        "anyOf": [{"required": ["part"]}, {"required": ["symbol"]}, {"required": ["footprint"]},
                  {"required": ["lcsc"]}],
    }
    return {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "$id": "https://wellkilo.github.io/pcbsmith/schema.json",
        "title": "pcbsmith design spec",
        "type": "object",
        "anyOf": [{"required": ["parts", "nets"]}, {"required": ["modules"]}],
        "properties": {
            "name": {"type": "string", "pattern": "^[A-Za-z0-9_.-]+$"},
            "description": {"type": "string"},
            "currents": {"type": "object", "additionalProperties": {"type": "number", "exclusiveMinimum": 0,
                                                                    "maximum": 20},
                         "description": "amps per net: tracks sized for it (IPC-2221, +10 C, 1 oz outer)"},
            "test_points": {"oneOf": [
                {"type": "array", "items": {"type": "string"}},
                {"type": "object", "properties": {
                    "nets": {"type": "array", "items": {"type": "string"}},
                    "side": {"type": "string", "enum": ["top", "bottom"]},
                    "size": {"type": "number", "enum": [1.0, 1.5, 2.0, 2.5]}}, "required": ["nets"]}],
                "description": "a bare test pad per net, for probes and pogo-pin fixtures"},
            "voltages": {"type": "object", "additionalProperties": {"type": "number", "exclusiveMinimum": 0,
                                                                    "maximum": 1000},
                         "description": "volts per net: above 30 V its copper keeps the IPC-2221B clearance"},
            "pcbsmith": {"type": ["string", "number"], "pattern": "^\\d+\\.\\d+(\\.\\d+)?$",
                         "description": "pcbsmith version this board was reviewed with: \"0.5\" (any 0.5.x) or "
                                        "\"0.5.1\" (exactly)"},
            "board": {"type": "object", "properties": {
                "size": {"type": "array", "items": num, "minItems": 2, "maxItems": 2},
                "mounting_holes": {"type": ["string", "boolean"]},
                "corner_radius": num, "ground_pour": {"type": "boolean"}, "pin_labels": {"type": "boolean"},
                "color": {"type": "string", "enum": ["green", "black", "blue", "red", "purple", "yellow", "white"]},
                "shape": {"type": "string", "enum": ["rect", "round"]}, "diameter": num,
                "outline": {"oneOf": [
                    {"type": "array", "items": {"type": "array", "items": num, "minItems": 2, "maxItems": 2},
                     "minItems": 3},
                    {"type": "string", "description": "an .svg file, relative to the spec"},
                    {"type": "object", "properties": {"path": {"type": "string",
                                                               "description": "SVG path data in mm"}},
                     "required": ["path"]}]},
                "text": {"type": "string", "maxLength": 40},
                "order_number": {"oneOf": [{"type": "boolean"}, {"type": "string", "enum": ["top", "bottom"]}],
                                 "description": "JLCPCB: mark where its order number goes (JLCJLCJLCJLC)"},
                "fab": {"type": "string", "enum": ["jlcpcb", "pcbway", "oshpark", "aisler"]},
                "cutouts": {"type": "array", "items": {"type": "object", "properties": {
                    "circle": {"type": "array", "items": num, "minItems": 3, "maxItems": 3},
                    "rect": {"type": "array", "items": num, "minItems": 4, "maxItems": 4},
                    "polygon": {"type": "array", "items": {"type": "array", "items": num, "minItems": 2,
                                                           "maxItems": 2}, "minItems": 3}}}},
                "margin": num,
                "thickness": num, "layers": {"type": "integer", "enum": [2, 4, 6]},
                "planes": {"type": "array", "items": {"type": "string"}, "maxItems": 2}}},
            "rules": {"type": "object", "properties": {
                "track": num, "power_track": num, "clearance": num, "edge_clearance": num, "placement_gap": num,
                "hdi": {"type": "boolean"},
                "via": {"type": "object", "properties": {"diameter": num, "drill": num}}}},
            "parts": {"type": "object", "patternProperties": {"^[A-Za-z]+[0-9]+$": part},
                      "additionalProperties": False},
            "nets": {"type": "object", "additionalProperties": {
                "type": "array", "items": {"type": "string", "pattern": "^[A-Za-z]+[0-9]+\\..+$"}}},
            "power_nets": {"type": "array", "items": {"type": "string"}},
            "ring": {"type": "object", "description": "parts on a circle, chained, each with a decoupling cap",
                     "required": ["part", "count", "radius"], "properties": {
                         "part": {"type": "string"}, "count": {"type": "integer", "minimum": 2},
                         "radius": num, "center": {"type": "array", "items": num}, "start": num,
                         "clockwise": {"type": "boolean"}, "rotate": {"type": "boolean"},
                         "power": {"type": "object"}, "chain": {"type": "array", "items": {"type": "string"}},
                         "first": {"type": "string"}, "last": {"type": "string"}, "decouple": {"type": "object"}}},
            "matrix": {"type": "object", "description": "key-switch matrix: switches on a grid, a diode per key, "
                       "row/column nets", "required": ["rows", "cols", "at"], "properties": {
                "rows": {"type": "integer", "minimum": 1}, "cols": {"type": "integer", "minimum": 1},
                "at": {"type": "array", "items": num, "minItems": 2, "maxItems": 2},
                "pitch": {"type": ["number", "array"]},
                "row_pins": {"type": "array", "items": {"type": "string"}},
                "col_pins": {"type": "array", "items": {"type": "string"}},
                "skip": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}}},
                "diode_direction": {"type": "string", "enum": ["col2row", "row2col"]},
                "ref_start": {"type": "integer", "minimum": 1}, "switch": {"type": "string"},
                "diode": {"type": "string"}, "diodes": {"type": "boolean"}, "rot": num}},
            "length_groups": {"type": "object", "description": "bus name -> {nets: [NET...] or 'PATTERN*', max_skew}",
                              "additionalProperties": {"type": ["object", "array", "string"], "properties": {
                                  "nets": {"type": ["array", "string"], "items": {"type": "string"}},
                                  "max_skew": num}}},
            "diff_pairs": {"description": "list of [P, N] net names, or name -> {nets: [P, N], impedance, max_skew, gap}",
                           "type": ["array", "object"]},
            "modules": {"type": "object",
                        "description": "reusable sub-circuit instances (`pcbsmith modules list` or a local .yaml file)",
                        "additionalProperties": {"type": "object", "required": ["use"], "properties": {
                            "use": {"type": "string", "description": "curated module name or relative .yaml path"},
                            "nets": {"type": "object", "additionalProperties": {"type": ["string", "null"]}},
                            "params": {"type": "object"},
                            "edge": {"type": "string", "enum": ["left", "right", "top", "bottom"]},
                            "side": {"type": "string", "enum": ["top", "bottom"]},
                            "block": {"type": "string"},
                            "near": {"type": "string"}}}},
        },
    }
