<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/logo-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/logo-light.svg">
  <img alt="pcbsmith" src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/logo-dark.svg" width="320">
</picture>

### Describe a circuit. Get a routed, DRC-clean, fab-ready PCB.

*The open-source text-to-PCB engine for AI agents — Claude Code, Codex, Cursor, or any MCP client writes a tiny YAML spec; pcbsmith handles placement, autorouting, KiCad 10 schematic/ERC/DRC, fab outputs, and even a 3D-printable case.*

[![CI](https://img.shields.io/github/actions/workflow/status/wellkilo/pcbsmith/ci.yml?branch=main&label=CI&labelColor=0e1a16&color=3ddc97)](https://github.com/wellkilo/pcbsmith/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/github/v/release/wellkilo/pcbsmith?label=PyPI&labelColor=0e1a16&color=3ddc97)](https://pypi.org/project/pcbsmith/)
[![License: MIT](https://img.shields.io/badge/license-MIT-3ddc97?labelColor=0e1a16)](https://github.com/wellkilo/pcbsmith/blob/main/LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3ddc97?labelColor=0e1a16)](https://github.com/wellkilo/pcbsmith/blob/main/pyproject.toml)
[![KiCad 9 | 10](https://img.shields.io/badge/KiCad-9%20%7C%2010-f2b366?labelColor=0e1a16)](https://www.kicad.org/)
[![MCP Ready](https://img.shields.io/badge/MCP-17%20tools-f2b366?labelColor=0e1a16)](#use-it-from-your-ai-agent)

**[Interactive Playground (Browser)](https://wellkilo.github.io/pcbsmith/playground/)** · **[3D Board Gallery](https://wellkilo.github.io/pcbsmith/#examples)** · **[Agent Docs (`llms-full.txt`)](https://wellkilo.github.io/pcbsmith/llms-full.txt)** · **[中文文档](https://github.com/wellkilo/pcbsmith/blob/main/README.zh-CN.md)**

<br>

<img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/demo.gif" width="820" alt="pcbsmith demo: a 45-line YAML spec becomes a placed, routed, DRC-clean ESP32-C3 board">

*45 lines of YAML (ESP32-C3 + USB-C + ESD + LDO + BME280 + buttons + LED) → placed, autorouted, DRC- and ERC-clean KiCad 10 project with JLCPCB Gerbers, BOM, CPL, STEP, and 3D renders in ~1 minute.*

</div>

---

## 10-Second Taste

Install the revised designs with `python -m pip install pcbsmith==0.7.2` or download the [v0.7.2 JLCPCB files](https://github.com/wellkilo/pcbsmith/releases/tag/v0.7.2). See the [JLCPCB prototype guide](docs/jlcpcb-prototypes.md) for stackup, assembly and first-board checks. Hardware validation is pending.

Write a tiny declarative spec (compose built-in sub-circuits with `modules:`, or wire raw KiCad/LCSC parts directly):

```yaml
name: usb-c-led
board: {mounting_holes: m3}                   # auto-sized; grows & retries if routing is tight

modules:
  pwr:
    use: usb-c-3v3
    edge: left
    params: {ldo_rot: 270, c2_rot: 0}
    nets: {3V3: 3V3, GND: GND}
  led: {use: status-led, params: {color: green}, nets: {IN: 3V3, GND: GND}}
```

Run `pcbsmith build usb-c-led.yaml` — one deterministic, headless pipeline:

```text
spec.yaml ─► validate ─► auto-place ─► Freerouting ─► schematic + ERC ─► GND pour + DRC ─► Gerbers / BOM / CPL / STEP / Case
   ▲                                                                                                │
   └─────────────────────── report.json (structured fixes) + 3D render (MCP) ◄──────────────────────┘
```

### Why pcbsmith?

| | |
|---|---|
| **Agent-native feedback loop** | Every error states the exact fix; `--json` everywhere; 17 MCP tools including 3D renders returned directly to the model so Claude/Codex can visually inspect its own layout. |
| **Real parts, zero hallucinated footprints** | Verified curated library, **all ~23k KiCad symbols & footprints** by pin name (`U1.TXD`), **any LCSC part by number** (`{lcsc: C2040}`), plus 12 drop-in `modules:` (`usb-c-3v3-esd`, `lipo-charger`, `i2c-pullups`, ...). |
| **2 / 4 / 6 layers, any shape, keyboards** | Solid GND planes, bottom-side parts, coupled 90 Ω USB diff pairs, parallel-bus length matching, automatic BGA fan-out, HDI microvias, SVG/round outlines, and `matrix:` for QMK keyboards. |
| **4 board houses out of the box** | **JLCPCB**, **PCBWay**, **OSH Park**, and **AISLER** (`board: {fab: oshpark}`) — each house's DRC limits, mask/finish, BOM/CPL format, plus live JLCPCB stock, pricing, and package-match checks. |
| **Draft → production workflow** | Per-board review checklist (`review.html`), scope guard, `signoff`, `preflight`, `diff`, `pcbsmith fab` (keep manual KiCad edits!), V-cut/mouse-bite panelization (`pcbsmith panel`), pogo-pin test fixtures (`pcbsmith jig`), and **3D-printable enclosures** (`pcbsmith case`). |
| **Standard KiCad 10 output** | Plain `.kicad_sch` + `.kicad_pcb` (with schematic parity) that you can open, tweak, and own — plus `pcbsmith import board.kicad_sch` to place & route an existing KiCad schematic. |

---

## Quick Start

### Option 1: Try in your browser (zero install)

Open the **[Interactive Playground](https://wellkilo.github.io/pcbsmith/playground/)** (runs pcbsmith in WebAssembly). Pick an example or describe a board in plain English — bring a key from any provider (Anthropic, OpenAI, Gemini, DeepSeek, Ollama, ...) or use no key at all, then click **Place it** and **Route it**.

<a href="https://wellkilo.github.io/pcbsmith/playground/"><img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/playground-routed.png" width="820" alt="pcbsmith browser playground: ESP32-C3 board placed and routed in WebAssembly"></a>

### Option 2: CLI (`pip` or Docker)

```bash
pip install pcbsmith                   # Python >= 3.10 (needs local KiCad 9/10 OR Docker)
pcbsmith setup                         # downloads Freerouting; fetches KiCad libs via Docker if needed
pcbsmith init --example usb-c-led      # copies a starter spec (`--example` lists all 19)
pcbsmith build usb-c-led.yaml
```

Or run with **nothing but Docker** (KiCad 10, Freerouting, OpenSCAD, and pcbsmith in one image):

```bash
docker run --rm -v "$PWD:/work" --user "$(id -u):$(id -g)" ghcr.io/wellkilo/pcbsmith build my-board.yaml
```

<details><summary><b>Example terminal output (<code>pcbsmith build examples/esp32c3-weather.yaml</code>)</b></summary>

```text
$ pcbsmith build examples/esp32c3-weather.yaml
  • placing parts
  • routing differential pairs side by side
  • routing with Freerouting
  • matching differential pair lengths
  • drawing the schematic and running ERC
  • running KiCad DRC (and filling zones)
  • exporting Gerbers, drill, BOM and CPL
  • rendering previews
  • writing the production review checklist
✅ esp32c3-weather: 50×36 mm, 4 layers, 27 parts, DRC 0 errors / 0 unconnected, ERC 0 errors, 464.6 mm track, 16 vias
   ✓ pair USB: 26.471/26.471 mm, skew 0 mm (max 0.5), ≈90 Ω
   ✓ pair USB_MCU: 2.75/2.75 mm, skew 0 mm (max 0.5), ≈90 Ω
   kicad_pcb      build/esp32c3-weather/esp32c3-weather.kicad_pcb
   kicad_sch      build/esp32c3-weather/esp32c3-weather.kicad_sch
   schematic_pdf  build/esp32c3-weather/esp32c3-weather-schematic.pdf
   gerbers_zip    build/esp32c3-weather/esp32c3-weather-gerbers.zip
   bom            build/esp32c3-weather/esp32c3-weather-bom.csv
   cpl            build/esp32c3-weather/esp32c3-weather-cpl.csv
   step           build/esp32c3-weather/esp32c3-weather.step
   testpoints     build/esp32c3-weather/esp32c3-weather-testpoints.csv
   render_iso     build/esp32c3-weather/esp32c3-weather-iso.png
   review_html    build/esp32c3-weather/esp32c3-weather-review.html
   bringup        build/esp32c3-weather/esp32c3-weather-bringup.md
   scope          standard MCU board (ESP32-C3-WROOM-02-N4): the kind of board pcbsmith is made for
   review         21 items, 0 need attention -- not signed off: open build/esp32c3-weather/esp32c3-weather-review.html
```

</details>

### Option 3: Hardware-as-Code in GitHub Actions

```yaml
# .github/workflows/pcb.yml
on: push
jobs:
  board:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: wellkilo/pcbsmith@v0.7.2        # pinned image; use `version: sha256:...` to pin bit-for-bit
        with: {spec: hardware/board.yaml}     # optional: require-signoff: true, args: "--layers 4"
```

---

## Use It From Your AI Agent

**Claude Code Plugin** (skill + MCP server via `uvx pcbsmith mcp` in one step):

```text
/plugin install pcbsmith --marketplace wellkilo/pcbsmith
```

*(On Claude Code older than 2.1.275: `/plugin marketplace add wellkilo/pcbsmith`, then `/plugin install pcbsmith@pcbsmith`.)*

Then just prompt:
> *"Design me a USB-C powered ESP32-C3 board with a BME280 sensor, ESD protection, and two buttons."*

**MCP Server** (Claude Code, Claude Desktop, Cursor, Codex, or any MCP client):

```bash
claude mcp add pcbsmith -- pcbsmith mcp
```

**Skill only** (drives the CLI directly): `mkdir -p ~/.claude/skills && cp -r skills/pcbsmith ~/.claude/skills/`

**Single-file agent docs**: [`llms-full.txt`](https://wellkilo.github.io/pcbsmith/llms-full.txt) (spec format + curated parts + complete example).

<details><summary><b>All 17 MCP tools</b></summary>

`pcbsmith_spec_reference`, `pcbsmith_example`, `pcbsmith_modules` (browse reusable sub-circuit blocks), `pcbsmith_import_schematic`, `pcbsmith_search_parts`, `pcbsmith_part_info`, `pcbsmith_lcsc_lookup`, `pcbsmith_import_part`, `pcbsmith_check`, `pcbsmith_build` (returns report + 3D renders; supports `layers`, `fab`, `case`), `pcbsmith_stock` (live JLCPCB stock, pricing, stand-ins & package check), `pcbsmith_fab` (regenerate fab files & review after manual KiCad edits), `pcbsmith_panel` (V-cut or mouse-bite panelization with rails, tooling holes, fiducials & panel BOM/CPL/Gerbers), `pcbsmith_jig` (pogo-pin test fixture spec), `pcbsmith_diff` (revision diff), `pcbsmith_case` (3D-printable enclosure), `pcbsmith_preflight` (final go/check/stop gate before ordering).

</details>

---

## Build a BME280 probe

[Follow the build and first-board checks](docs/bme280-probe.en.md) · [YAML](examples/bme280-probe.yaml) · [Linux CSV logger](scripts/read_probe.py)

The 24 × 18 mm board moves the sensor away from the heat of a host CPU. The walkthrough covers connector wiring, test points, a KiCad ERC warning and the first ten readings to collect. Software checks are complete. Hardware measurements are pending.

## Gallery

Every board below was generated straight from [`examples/`](https://github.com/wellkilo/pcbsmith/blob/main/examples) with `pcbsmith build` — **zero manual edits**. Spin every board in interactive 3D on the **[website](https://wellkilo.github.io/pcbsmith/#examples)**.

| | |
|---|---|
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/macropad-32u4-iso.png" width="400"><br>**QMK Macropad** — 9 Cherry MX keys + diodes, EC11 knob, ATmega32U4 + USB-C | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/ortho-4x12-iso.png" width="400"><br>**48-Key Ortholinear Keyboard** — 117 parts, 234×105 mm, 6-line `matrix:` |
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/esp32s3-4layer-iso.png" width="400"><br>**ESP32-S3 (4 Layers)** — solid GND plane, coupled 90 Ω USB pair, 58×38 mm | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/esp32s3-4layer-bottom.png" width="400"><br>**…and its back side** — decoupling, EN pull-up & CC resistors underneath |
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/max2-cpld-iso.png" width="400"><br>**MAX II CPLD (BGA-100)** — automatic dog-bone fan-out + 8-bit matched bus | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/heart-badge-iso.png" width="400"><br>**SVG Heart Badge** — SVG path outline, 12 LEDs, CR2032 on the back |
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/rp2040-minimal-iso.png" width="400"><br>**RP2040 Minimal Board** — QFN-56 + QSPI flash + crystal, 33 parts | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/ws2812-ring-iso.png" width="400"><br>**Round LED Ring** — `shape: round` + centre `cutouts:`, 12 WS2812B |
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/esp32c3-weather-schematic.png" width="400"><br>**Earlier schematic example** — functional blocks, power symbols, ERC clean | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/case.png" width="400"><br>**3D-Printable Case (`pcbsmith case`)** — connector cutouts, standoffs & lid holes |

<details><summary><b>18 CI-verified example builds (0 DRC / 0 ERC errors)</b></summary>

Times are end-to-end (KiCad via Docker) on one busy machine, including schematic, DRC, Gerbers and three renders. Updated rows marked “basic” use basic render quality.

| example | parts | board | vias | DRC / ERC | time | highlights |
|---|---:|---|---:|---|---|---|
| [`ne555-blinker`](https://github.com/wellkilo/pcbsmith/blob/main/examples/ne555-blinker.yaml) | 9 | 22×14 mm | 4 | 0 / 0 | 42 s | classic 555 astable |
| [`ch32v003-blinky`](https://github.com/wellkilo/pcbsmith/blob/main/examples/ch32v003-blinky.yaml) | 7 | 20×20 mm | 3 | 0 / 0 | 35 s | RISC-V MCU, SOP-8 |
| [`usb-c-led`](https://github.com/wellkilo/pcbsmith/blob/main/examples/usb-c-led.yaml) | 9 | 40×26 mm | 5 | 0 / 0 | 12 s (basic) | USB-C sink, LDO, hand-fit J2 |
| [`lipo-charger`](https://github.com/wellkilo/pcbsmith/blob/main/examples/lipo-charger.yaml) | 11 | 26×35 mm | 8 | 0 / 0 | 34 s | MCP73831 + JST-PH |
| [`ch340c-usb-uart`](https://github.com/wellkilo/pcbsmith/blob/main/examples/ch340c-usb-uart.yaml) | 13 | 32×21 mm | 8 | 0 / 0 | 59 s | USB pair length-matched, labelled header |
| [`lcsc-import-demo`](https://github.com/wellkilo/pcbsmith/blob/main/examples/lcsc-import-demo.yaml) | 8 | 32×19 mm | 9 | 0 / 0 | 70 s | parts imported by LCSC number |
| [`ws2812-bar`](https://github.com/wellkilo/pcbsmith/blob/main/examples/ws2812-bar.yaml) | 19 | 76×16 mm | 17 | 0 / 0 | 46 s | 8 LEDs at fixed positions |
| [`ws2812-ring`](https://github.com/wellkilo/pcbsmith/blob/main/examples/ws2812-ring.yaml) | 26 | 50×50 mm | 26 | 0 / 0 | 45 s | round board + centre cut-out, 12 LEDs |
| [`hex-led-tile`](https://github.com/wellkilo/pcbsmith/blob/main/examples/hex-led-tile.yaml) | 17 | 36.1×44 mm | 10 | 0 / 0 | 41 s | hexagonal `outline:`, tileable |
| [`heart-badge`](https://github.com/wellkilo/pcbsmith/blob/main/examples/heart-badge.yaml) | 26 | 56×50.3 mm | 6 | 0 / 0 | 66 s | SVG path outline, CR2032 on the back |
| [`motor-driver`](https://github.com/wellkilo/pcbsmith/blob/main/examples/motor-driver.yaml) | 8 | 47×51 mm | 14 | 0 / 0 | 38 s | TB6612FNG, 2.4 A / 1.2 A `currents:` + parallel vias |
| [`esp32c3-weather`](https://github.com/wellkilo/pcbsmith/blob/main/examples/esp32c3-weather.yaml) | 27 | 50×36 mm | 16 | 0 / 0 | 24 s (basic) | 4 layers, antenna overhang, USB ESD, bottom test pads |
| [`stm32f103-usb`](https://github.com/wellkilo/pcbsmith/blob/main/examples/stm32f103-usb.yaml) | 24 | 35×30 mm | 16 | 0 / 0 | 69 s | LQFP-48, crystal, SWD |
| [`esp32s3-4layer`](https://github.com/wellkilo/pcbsmith/blob/main/examples/esp32s3-4layer.yaml) | 18 | 58×38 mm | 29 | 0 / 0 | 60 s | 4 layers, double-sided, coupled 90 Ω USB pair |
| [`macropad-32u4`](https://github.com/wellkilo/pcbsmith/blob/main/examples/macropad-32u4.yaml) | 40 | 68×92 mm | 18 | 0 / 0 | 79 s | QMK macropad: 9 MX switches, EC11 knob |
| [`ortho-4x12`](https://github.com/wellkilo/pcbsmith/blob/main/examples/ortho-4x12.yaml) | 117 | 234×105 mm | 38 | 0 / 0 | 4.6 min | 48-key ortholinear keyboard (`matrix:`) |
| [`rp2040-minimal`](https://github.com/wellkilo/pcbsmith/blob/main/examples/rp2040-minimal.yaml) | 33 | 50×38 mm | 52 | 0 / 0 | 4.8 min | QFN-56, QSPI flash, two USB pairs |
| [`max2-cpld`](https://github.com/wellkilo/pcbsmith/blob/main/examples/max2-cpld.yaml) | 22 | 43×36 mm | 38 | 0 / 0 | 53 s | BGA-100 auto fan-out, 8-bit length-matched bus |

</details>

---

## From Draft to Production

pcbsmith's output is a DRC/ERC-clean **draft**, not a blindly orderable black box. Every build ships the guardrails an engineer uses to review, tweak, test, and order safely:

<img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/review.png" width="820" alt="Per-board production review checklist: scope check, polarity map, and measured design checks">

1. **Per-board Review & Scope Check** (`<name>-review.html` + `<name>-bringup.md`): automatically flags boards needing manual engineering (mains / >60 V, >2 A switchers, DDR/PCIe/MIPI/Ethernet, precision analog, chip-down RF) and measures your power tree, decoupling distances, LED currents, LDO heat, crystal load caps, I2C address collisions, ESD/reverse-polarity protection, firmware programming access, and polarity map.
2. **Sign-off, Preflight & Revision Diffs**:
   ```bash
   pcbsmith signoff build/my-board --by "Ada Lovelace"   # fingerprint-locked sign-off
   pcbsmith preflight build/my-board -q 5                # go/check/stop: sign-off, DRC/ERC, live stock & package match
   pcbsmith diff build/rev-a build/rev-b                 # exact parts, moves, nets & check deltas between revisions
   ```
3. **Keep Your Manual KiCad Edits** (`pcbsmith fab build/my-board`): nudged a part or widened a trace in KiCad? Regenerate DRC/ERC, Gerbers, BOM, CPL, STEP, and the review checklist directly from your edited board — without re-placing or re-routing.
4. **Power, Test Fixtures & 3D Enclosures**:
   * `currents: {VM: 2.4}` sizes copper (IPC-2221) and places parallel vias; `voltages: {HV: 48}` enforces IPC-2221B clearance in KiCad DRC.
   * `test_points: {nets: [3V3, VBUS, GND, SDA], side: bottom}` places probe pads and `pcbsmith jig` generates a matching pogo-pin test fixture spec.
   * `pcbsmith case build/my-board --stl` measures real KiCad 3D models to emit a parametric OpenSCAD base + lid with connector openings, standoffs, and LED/button holes.
   * Pin builds in your spec (`pcbsmith: "0.7"`) so a future upgrade can never re-route a signed-off board.

<details><summary><b>Ordering step by step (JLCPCB, PCBWay, OSH Park, AISLER)</b></summary>

**JLCPCB (default):**
1. `pcbsmith stock board.yaml -q 5` — live stock, parts cost, extended-part fees, in-stock stand-ins for short parts, and package-vs-footprint mismatch checks.
2. Upload `build/<name>/<name>-gerbers.zip` at jlcpcb.com (set `board: {order_number: true}` to control where JLCPCB prints its order number).
3. Turn on *PCB Assembly*, upload `<name>-bom.csv` and `<name>-cpl.csv`, and sanity-check the SMT rotation preview. Start with a small prototype batch (5 boards, 2 assembled) and bring them up with `<name>-bringup.md`.

**PCBWay, OSH Park, or AISLER:**
Set `board: {fab: pcbway | oshpark | aisler}` (or `--fab oshpark`). That house's published design limits drive routing, KiCad DRC, solder mask & finish (OSH Park purple/ENIG), BOM/CPL format, and ordering notes in `report.md`.

</details>

---

## How It Compares

| | input | placement | routing | DRC'd fab files | headless |
|---|---|---|---|---|---|
| **pcbsmith** | YAML spec (+ `modules:`) | ✅ auto, both sides | ✅ Freerouting, 2/4/6 layers, coupled pairs | ✅ schematic + Gerbers + BOM + CPL + STEP + case | ✅ CLI / MCP / Docker / WASM |
| KiCad GUI MCPs | chat → GUI clicks | manual / agent-driven | partial | via KiCad GUI | needs GUI running |
| atopile / tscircuit / SKiDL | custom DSL / code | manual or own editor | manual / experimental | via KiCad | partial |
| Text-to-schematic tools | prompt | — | — | schematic only | ✅ |

pcbsmith happily coexists with all of them: its output is a standard KiCad 10 project, and `pcbsmith import board.kicad_sch` brings existing KiCad schematics in.

---

## Spec Syntax & Commands

<details><summary><b>Full YAML syntax examples (parts, 4 layers, diff pairs, keyboards, editor schema)</b></summary>

Specs written by `pcbsmith init` include `# yaml-language-server: $schema=https://wellkilo.github.io/pcbsmith/schema.json` for autocomplete and live diagnostics in VS Code, JetBrains, and Neovim.

**Raw parts + KiCad symbols + LCSC import:**
```yaml
parts:
  J1: {part: usb-c-16p, edge: left}
  U1: {part: ams1117-3.3}
  U2: {symbol: "Sensor:BME280", lcsc: C92489}     # any of ~23k KiCad symbols
  U3: {lcsc: C2040}                               # ANY LCSC part (imports footprint, pins & 3D model)
  C1: {part: capacitor, value: 10uF, near: U1.VIN}
```

**4 layers, bottom-side parts, coupled 90 Ω differential pairs:**
```yaml
board: {layers: 4}                                # In1 = solid GND plane, In2 = signals + 3V3 pour
parts:
  C3: {part: capacitor, value: 22uF, near: U1.3V3, side: bottom}
diff_pairs:
  USB: {nets: [USB_DP, USB_DN], impedance: 90, max_skew: 0.15}
```

**Keyboards & custom shapes:**
```yaml
board: {size: [234, 105], color: black, text: ORTHO 4x12 rev1}   # or shape: round, outline: badge.svg, cutouts: [...]
matrix:
  rows: 4
  cols: 12
  at: [12.2, 36]
  row_pins: [U1.PF4, U1.PF5, U1.PF6, U1.PF7]
  col_pins: [U1.PB0, U1.PB1, U1.PB2, U1.PB3, U1.PB4, U1.PB5, U1.PB6, U1.PB7, U1.PD0, U1.PD1, U1.PD2, U1.PD3]
```

**Actionable errors & pre-build design review:**
```text
✗ unknown part 'ams1117'; did you mean: ams1117-5.0, ams1117-3.3
! review: J1 USB-C: CC2 (net CC2) has no resistor to GND -- a power sink needs 5.1k from each CC pin to GND
! review: SDA has no pull-up resistor -- I2C needs one per line (4.7k to the I/O supply)
```

</details>

<details><summary><b>CLI command reference (18 commands)</b></summary>

| command | what it does |
|---|---|
| `pcbsmith build SPEC` | full pipeline → KiCad schematic + PCB, PDF, Gerbers, BOM, CPL, STEP, renders, review checklist, bring-up plan (`--layers 4`, `--fab oshpark`, `--effort fast`, `--case`) |
| `pcbsmith fab BUILD_DIR` | regenerate DRC/ERC, fab files & review after manual KiCad edits (no re-place/route) |
| `pcbsmith panel BUILD_DIR` | tile a built board into a V-cut or mouse-bite panel (`--rows`, `--cols`, `--rails 5`) with tooling holes, fiducials, KiCad DRC, panel Gerbers, BOM & CPL |
| `pcbsmith case BUILD_DIR` | 3D-printable OpenSCAD enclosure from real KiCad 3D models (`--stl` exports base + lid) |
| `pcbsmith jig BUILD_DIR` | pogo-pin test fixture spec for boards with `test_points:` |
| `pcbsmith preflight BUILD_DIR` | final go/check/stop gate before ordering (sign-off, DRC/ERC, live stock, package match, version pin) |
| `pcbsmith diff OLD NEW` | part, move, net, outline, routing & check diff between two revisions |
| `pcbsmith signoff BUILD_DIR --by NAME` | fingerprint-locked review sign-off (`--verify` for CI gates) |
| `pcbsmith check SPEC` | validate + trial placement in <1 s without KiCad (`--review`, `--svg`, `--watch`) |
| `pcbsmith import board.kicad_sch` | convert an existing KiCad schematic into a pcbsmith spec |
| `pcbsmith modules list / show` | browse 12 curated reusable circuit blocks for `modules:` (or inspect local `.yaml` modules) |
| `pcbsmith parts list / show / search` | curated library + all ~23k KiCad symbols (`parts show Lib:Name`) |
| `pcbsmith parts lcsc / import C2040` | live LCSC/JLCPCB lookup or import any part (footprint, pin names, 3D model) |
| `pcbsmith stock SPEC -q 10` | live JLCPCB stock, pricing, extended fees, in-stock stand-ins & package check |
| `pcbsmith footprints QUERY` | search KiCad footprints |
| `pcbsmith init` / `schema` / `doctor` / `setup` / `mcp` | starter spec (`init --example`), format reference / JSON Schema, environment check, setup, MCP server |

</details>

<details><summary><b>How it works under the hood</b></summary>

* **Placement**: greedy constructive placement (edge parts → most-connected first) via coarse-to-fine spiral search minimizing weighted HPWL + improvement passes. Decoupling caps are placed first near their target pins; auto-sized boards shrink to fit and grow automatically if routing stalls.
* **Routing**: Specctra DSN generated straight from placement, routed by [Freerouting](https://github.com/freerouting/freerouting), imported back and clearance-checked. Coupled differential pairs are pre-routed on a 0.1 mm A* grid (45° moves) and protected during autorouting, then length-matched with serpentines and verified by KiCad `.kicad_dru` skew rules.
* **Schematic & Checking**: parts grouped into functional blocks with real KiCad symbols, power symbols, and linked footprints; `kicad-cli` runs ERC, fills pours, runs DRC with fab rules, plots Gerbers/drill/STEP, and renders 3D views.

</details>

### Honest Limitations

Up to 6 layers. Impedance formulas are closed-form estimates (great for USB 2.0, CAN, RS-485, modest LVDS; not for DDR, PCIe, or RF matching networks). BGA fan-out supports pitches down to the fab's smallest standard via (1.0 mm; 0.8 mm on 4+ layers at JLCPCB; no via-in-pad). Outlines support rectangles, circles, polygons, and SVG paths with cut-outs (no routed THT slots yet). Autorouted boards are a strong 80% draft — pcbsmith does **not** replace manual engineering for mains/safety isolation, high-power switchers, precision analog, or chip-down RF.

---

## Roadmap

### Next up

- [ ] **Fabricated hardware showcase**: real JLCPCB-assembled prototype photos + bring-up logs for flagship examples (`esp32c3-weather`, `macropad-32u4`)
- [ ] **Routed slots & richer mechanical constraints**: plated/non-plated THT slots, component height keep-out zones, DXF outline import
- [ ] **Broader distributor & part support**: DigiKey / Mouser / LCSC cross-referencing and more curated modules (RP2350, STM32G0/C0, ESP32-C6, USB-PD sinks)

<details><summary><b>Shipped in 0.1–0.7+ (27 milestones)</b></summary>

- [x] Panelization (`pcbsmith panel`, `pcbsmith_panel`): V-score and mouse-bite panel generation with 5 mm SMT tooling rails, 2 mm tooling holes, 3 asymmetric fiducials, isolated per-tile nets for clean KiCad DRC, and panel Gerbers / BOM / CPL

- [x] Reusable circuit blocks (`modules:`): 12 curated blocks (`usb-c-3v3-esd`, `lipo-charger`, `i2c-pullups`, `reset-rc`, ...) + local/nested YAML modules with automatic designator allocation and net scoping (`pcbsmith modules`, `pcbsmith_modules`)
- [x] KiCad schematic generation from the spec (ERC + PDF + PCB parity)
- [x] nicer schematic layout (functional blocks, power symbols)
- [x] import any LCSC part (footprint + pin names + 3D model) by part number
- [x] 4-layer boards (solid GND plane, JLC04161H-7628 stackup) and bottom-side placement
- [x] differential pairs: impedance-sized width/gap, length matching, KiCad skew check
- [x] more curated parts and reference circuits (RP2040, STM32, CH32V, chargers, motor drivers)
- [x] coupled differential-pair routing (both nets side by side, not just length-matched)
- [x] 6-layer stackups, blind/buried (HDI) vias
- [x] web playground: paste a spec, get it placed in the browser
- [x] "describe it": Claude writes the spec in the playground and fixes what pcbsmith reports
- [x] every example board in interactive 3D on the website
- [x] keyboards: key switches on a 19.05 mm grid, rotary encoders, a QMK macropad example
- [x] parts cost at today's JLCPCB prices (`pcbsmith stock`)
- [x] any board shape: round, polygon, an SVG drawing, with cut-outs
- [x] design review for the mistakes ERC cannot see (CC resistors, decoupling, pull-ups, unfed rails...)
- [x] routing in the playground: a grid router that runs in the page (a preview next to Freerouting)
- [x] rules for more fabs: PCBWay, OSH Park and AISLER next to JLCPCB (`board.fab`)
- [x] BGA fan-out and length groups for parallel buses (SDRAM, RGB LCD)
- [x] production review: per-board checklist, scope check, `pcbsmith signoff`, bring-up plan, STEP, locked builds
- [x] fab files, checks and the review from a KiCad board you edited after the review (`pcbsmith fab`)
- [x] net currents in the spec (`currents: {VMOT: 3}`) sizing the copper, and high-voltage clearances (IPC-2221B)
- [x] test pads and a pogo-pin test fixture (`test_points:`, `pcbsmith jig`)
- [x] the review checks protection, LED currents, LDO heat, crystal load caps, I2C addresses and programming access
- [x] what changed between two revisions (`pcbsmith diff`), stand-ins for parts that are out of stock
- [x] a 3D-printable case from the parts' 3D models (`pcbsmith case`)

</details>

---

## Contributing & Community

* **Built a real board with pcbsmith?** [Share a photo & bring-up notes](https://github.com/wellkilo/pcbsmith/issues/new?template=showcase.yml) — we'd love to feature real fabricated boards here!
* **Contributions welcome**: especially verified curated parts (`src/pcbsmith/data/parts.yaml`), reusable circuit blocks (`src/pcbsmith/data/modules.yaml`), and example boards — see [CONTRIBUTING.md](https://github.com/wellkilo/pcbsmith/blob/main/CONTRIBUTING.md).
* **License**: MIT. pcbsmith invokes KiCad (GPL) and Freerouting (GPL) as separate programs; every generated board is yours.
