<div align="center">

# pcbsmith

**Describe a circuit. Get a routed, DRC-clean, JLCPCB-ready PCB.**

The open-source text-to-PCB engine for AI agents — Claude Code, Codex, Cursor or any MCP client
writes a short YAML spec, pcbsmith does placement, autorouting, KiCad DRC and fab outputs.

[![CI](https://github.com/wellkilo/pcbsmith/actions/workflows/ci.yml/badge.svg)](https://github.com/wellkilo/pcbsmith/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/pcbsmith.svg?color=3ddc97)](https://pypi.org/project/pcbsmith/)
[![License: MIT](https://img.shields.io/badge/license-MIT-3ddc97.svg)](https://github.com/wellkilo/pcbsmith/blob/main/LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3ddc97.svg)](https://github.com/wellkilo/pcbsmith/blob/main/pyproject.toml)
[![KiCad 10](https://img.shields.io/badge/KiCad-9%20%7C%2010-f2b366.svg)](https://www.kicad.org/)
[![Website](https://img.shields.io/badge/website-wellkilo.github.io%2Fpcbsmith-3ddc97.svg)](https://wellkilo.github.io/pcbsmith/)

**[Website](https://wellkilo.github.io/pcbsmith/)** · [English](https://github.com/wellkilo/pcbsmith/blob/main/README.md) · [中文](https://github.com/wellkilo/pcbsmith/blob/main/README.zh-CN.md)

<img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/demo.gif" width="800" alt="pcbsmith demo: a YAML spec becomes a placed, routed, DRC-clean ESP32-C3 board">

*A real run: the 45-line spec of an ESP32-C3 weather station (USB-C, LDO, BME280, buttons, LED) becomes a
placed, autorouted, DRC- and ERC-clean board with Gerbers, BOM and CPL in about a minute.*

</div>

---

## Why

LLMs can now reason about circuits, but turning that into a board you can order still means hours
in an EDA tool. Existing AI+KiCad tools either stop at the schematic or drive the KiCad GUI one click
at a time. pcbsmith is a **headless, deterministic pipeline** with a tiny input format that agents
write reliably:

```
spec.yaml ─► validate ─► auto-place ─► autoroute ─► schematic + ERC ─► GND pour + DRC ─► Gerbers / BOM / CPL / PDF / 3D
   ▲                                                                                        │
   └──────────────────────────── report.json (errors + concrete fixes) ◄────────────────────┘
```

* **Agent-first**: every error says exactly what to change; `--json` everywhere; an MCP server whose
  build tool returns the rendered board as an image the model can look at.
* **Real parts**: a curated library whose LCSC numbers were verified against LCSC and JLCPCB
  (with *basic*/*extended* status), **all ~23k KiCad symbols and footprints** with pin names
  (`U1.TXD`, `U2.VDDIO`, ...), and **any LCSC part by number** — `U1: {lcsc: C2040}` imports the
  footprint, pin names and 3D model automatically.
* **Manufacturable by default**: JLCPCB 2-layer design rules, edge connectors facing outwards,
  antenna keep-outs respected, fine-pitch (QFN 0.4 mm) nets auto-narrowed, tiny library drills fixed,
  readable silkscreen, JLCPCB-format BOM and pick-and-place files, live stock check before you order.
* **Standard outputs**: a normal KiCad 10 project — schematic (with ERC and a PDF), linked PCB
  (DRC with schematic parity), Gerbers — that you can open, tweak and own.

## Quick start

```bash
pip install pcbsmith          # Python ≥ 3.10
pcbsmith setup                # downloads Freerouting; fetches KiCad libraries via Docker if KiCad isn't installed
pcbsmith build examples/usb-c-led.yaml
```

Or with nothing but Docker (KiCad 10, Freerouting and pcbsmith in one image):

```bash
docker run --rm -v "$PWD:/work" --user "$(id -u):$(id -g)" ghcr.io/wellkilo/pcbsmith build my-board.yaml
```

Requirements: **KiCad 9/10** *or* **Docker** (pcbsmith then uses the official `kicad/kicad` image —
nothing else to install). Freerouting is downloaded automatically (no Java needed).

```text
$ pcbsmith build examples/esp32c3-weather.yaml
  • placing parts
  • routing with Freerouting
  • drawing the schematic and running ERC
  • running KiCad DRC (and filling zones)
  • exporting Gerbers, drill, BOM and CPL
  • rendering previews
✅ esp32c3-weather: 53×39 mm, 19 parts, DRC 0 errors / 0 unconnected, ERC 0 errors, 401.1 mm track, 14 vias
   kicad_pcb      build/esp32c3-weather/esp32c3-weather.kicad_pcb
   kicad_sch      build/esp32c3-weather/esp32c3-weather.kicad_sch
   schematic_pdf  build/esp32c3-weather/esp32c3-weather-schematic.pdf
   gerbers_zip    build/esp32c3-weather/esp32c3-weather-gerbers.zip
   bom            build/esp32c3-weather/esp32c3-weather-bom.csv
   cpl            build/esp32c3-weather/esp32c3-weather-cpl.csv
   render_iso     build/esp32c3-weather/esp32c3-weather-iso.png
```

Upload the zip to JLCPCB; for assembly add the BOM and CPL files.

## Gallery

Every board below was generated from the spec in [`examples/`](https://github.com/wellkilo/pcbsmith/blob/main/examples) with `pcbsmith build`, no manual edits.

| | |
|---|---|
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/ch340c-usb-uart-iso.png" width="400"><br>**CH340C USB-C to UART** — 29×21 mm, 13 parts | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/ne555-blinker-iso.png" width="400"><br>**NE555 LED blinker** — 22×16 mm, 9 parts |
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/rp2040-minimal-iso.png" width="400"><br>**RP2040 minimal board** — QFN-56 + QSPI flash + crystal, 33 parts | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/usb-c-led-iso.png" width="400"><br>**USB-C 3.3 V supply** — 40×26 mm, mounting holes |
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/esp32c3-weather-schematic.png" width="400"><br>**Generated schematic** (ESP32-C3 weather station), ERC clean | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/esp32c3-weather-top.png" width="400"><br>**Top view** — GND pour, antenna keep-out, USB-C on the edge |

### Example builds

All examples are rebuilt in CI. Times are end-to-end on one machine (KiCad via Docker), including
schematic, DRC, Gerbers and three high-quality renders.

| example | parts | board | vias | DRC / ERC | time |
|---|---|---|---|---|---|
| [`ne555-blinker`](https://github.com/wellkilo/pcbsmith/blob/main/examples/ne555-blinker.yaml) | 9 | 22×16 mm | 4 | 0 / 0 errors | 30 s |
| [`usb-c-led`](https://github.com/wellkilo/pcbsmith/blob/main/examples/usb-c-led.yaml) | 9 | 40×26 mm | 6 | 0 / 0 errors | 31 s |
| [`ch340c-usb-uart`](https://github.com/wellkilo/pcbsmith/blob/main/examples/ch340c-usb-uart.yaml) | 13 | 29×21 mm | 5 | 0 / 0 errors | 38 s |
| [`esp32c3-weather`](https://github.com/wellkilo/pcbsmith/blob/main/examples/esp32c3-weather.yaml) | 19 | 53×39 mm | 14 | 0 / 0 errors | 66 s |
| [`rp2040-minimal`](https://github.com/wellkilo/pcbsmith/blob/main/examples/rp2040-minimal.yaml) | 33 | 48×33 mm | 47 | 0 / 0 errors | ~8 min (5.5 min with `--effort fast`) |

## Use it from your AI agent

**Claude Code skill** — copy the skill and just ask for a board:

```bash
mkdir -p ~/.claude/skills && cp -r skills/pcbsmith ~/.claude/skills/
# then: "design me a USB-C powered ESP32-C3 board with a BME280 sensor and two buttons"
```

**MCP server** (Claude Code, Claude Desktop, Cursor, Codex, ...):

```bash
claude mcp add pcbsmith -- pcbsmith mcp
```

Tools: `pcbsmith_spec_reference`, `pcbsmith_search_parts`, `pcbsmith_part_info`,
`pcbsmith_lcsc_lookup`, `pcbsmith_check`, `pcbsmith_build` (returns the report + a render),
`pcbsmith_stock` (live JLCPCB availability of the BOM).

**Any agent with a shell** — the CLI is the API: `pcbsmith schema`, `pcbsmith check spec.yaml --json`,
`pcbsmith build spec.yaml --json`.

## The spec

```yaml
name: usb-c-led
board: {mounting_holes: m3}            # size optional: auto-sized, grows if routing fails

parts:
  J1: {part: usb-c-16p, edge: left}    # curated part, faces the board edge
  R1: {part: resistor, value: 5.1k, near: J1}
  R2: {part: resistor, value: 5.1k, near: J1}
  U1: {part: ams1117-3.3}
  C1: {part: capacitor, value: 10uF, near: U1.VIN}
  C2: {part: capacitor, value: 22uF, near: U1.VOUT}
  R3: {part: resistor, value: 1k}
  D1: {part: led, color: green}
  U2: {symbol: "Sensor:BME280", lcsc: C92489}   # or any KiCad symbol

nets:
  VBUS: [J1.VBUS, U1.VIN, C1.1]
  GND:  [J1.GND, J1.SHIELD, R1.2, R2.2, U1.GND, C1.2, C2.2, D1.K, U2.GND]
  CC1:  [J1.CC1, R1.1]
  CC2:  [J1.CC2, R2.1]
  3V3:  [U1.VOUT, C2.1, R3.1, U2.VDD, U2.VDDIO]
  LED:  [R3.2, D1.A]
```

`pcbsmith schema` prints the full reference. Mistakes come back as fixes, all at once:

```text
✗ unknown part 'ams1117'; did you mean: ams1117-5.0, ams1117-3.3
✗ nets.FB[0]: U2.+ is ambiguous on LM358 (several units share it); use one of: U2.+A, U2.+B
✗ R4 pad 1 (R4.1) is in two nets: 'SDA' and 'SCL' -- merge them into one net if they really are the same signal
! U1 (AMS1117-3.3): pin VIN is not connected to anything
```

## Commands

| command | what it does |
|---|---|
| `pcbsmith build SPEC` | full pipeline → KiCad schematic + PCB, schematic PDF, Gerbers zip, BOM, CPL, renders, `report.json`/`report.md` |
| `pcbsmith check SPEC` | validate + trial placement in < 1 s, no KiCad needed |
| `pcbsmith parts list / show / search` | curated parts, pin names, design notes, KiCad symbol search |
| `pcbsmith parts lcsc C2040` | live LCSC/JLCPCB lookup: model, package, basic/extended, stock |
| `pcbsmith parts import C2040` | import any LCSC part (footprint, pin names, 3D model); use it as `{lcsc: C2040}` |
| `pcbsmith stock SPEC` | live JLCPCB stock + basic/extended check of the whole BOM, with the extended-part fee estimate |
| `pcbsmith footprints QUERY` | search KiCad footprints |
| `pcbsmith init` / `schema` / `doctor` / `setup` / `mcp` | starter spec, format reference, environment check, setup, MCP server |

## How it works

* **Placement** — greedy constructive placement (edge parts → most-connected first) on a coarse-to-fine
  spiral search minimising weighted half-perimeter wire length, then improvement passes. `near:` hints
  pull decoupling capacitors to the right pin. Auto-sized boards are shrunk to fit, then given routing slack.
* **Routing** — a Specctra DSN is generated straight from the placement (no KiCad scripting API), routed
  by [Freerouting](https://github.com/freerouting/freerouting), and the session is imported back.
  If an auto-sized board does not route completely, it grows and retries.
* **Schematic** — real KiCad symbols (generated boxes as a fallback) are laid out on a sheet with a net
  label on every connected pin, no-connect flags elsewhere and PWR_FLAGs where needed; `kicad-cli` runs ERC
  and exports a PDF. Footprints are linked to their symbols, so DRC also checks schematic/PCB parity.
* **Checking & outputs** — `kicad-cli` fills the GND pour, runs DRC with JLCPCB rules, plots Gerbers and
  drill files and renders 3D previews. BOM/CPL are written in JLCPCB's format with rotation corrections.

## How it compares

| | input | placement | routing | DRC'd fab files | headless |
|---|---|---|---|---|---|
| **pcbsmith** | YAML spec (agent-written) | ✅ auto | ✅ auto (Freerouting) | ✅ schematic + Gerbers + BOM + CPL | ✅ CLI / MCP / Docker |
| KiCad MCP servers | chat → GUI actions | manual / agent-driven | partial | via KiCad | needs KiCad running |
| atopile / tscircuit / SKiDL | code (own language) | manual in KiCad / own editor | manual / experimental | via KiCad | partial |
| text-to-schematic tools | prompt | — | — | schematic only | ✅ |

pcbsmith happily coexists with these: its output is a plain KiCad project.

## Limitations

2-layer boards, top-side parts, no length/impedance-matched routing (fine for USB full-speed, I²C,
SPI, UART — not for DDR, PCIe or RF matching networks). The generated schematic is label-based and
functional rather than pretty. Autorouted boards are a strong start; review power and safety-critical designs.

## Roadmap

- [x] KiCad schematic generation from the spec (ERC + PDF + PCB parity)
- [ ] nicer schematic layout (functional blocks, power symbols)
- [x] import any LCSC part (footprint + pin names + 3D model) by part number
- [ ] 4-layer boards and bottom-side placement
- [ ] differential pairs / length matching for USB HS
- [ ] more curated parts and reference circuits (RP2040, STM32, CH32V, chargers, motor drivers)

Contributions welcome — especially curated parts with verified LCSC numbers (see `src/pcbsmith/data/parts.yaml`).

## License

MIT. pcbsmith calls KiCad (GPL) and Freerouting (GPL) as separate programs; generated boards are yours.
