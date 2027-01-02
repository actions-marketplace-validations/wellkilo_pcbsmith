---
name: pcbsmith
description: Design a printed circuit board from a plain-language request and produce a routed, DRC-checked, JLCPCB-ready KiCad project (Gerbers, BOM, CPL, 3D renders). Use when the user asks to design/make/build a PCB, circuit board, breakout board, dev board or hardware gadget.
---

# pcbsmith — text to PCB

You turn a hardware request into a YAML spec, then `pcbsmith` places parts, autoroutes,
runs KiCad DRC and exports manufacturing files. You do the electrical thinking; the tool
does the geometry and checks.

When the pcbsmith MCP tools are available (installed with the Claude Code plugin), use them —
`pcbsmith_spec_reference`, `pcbsmith_example`, `pcbsmith_modules`, `pcbsmith_search_parts`,
`pcbsmith_part_info`, `pcbsmith_lcsc_lookup`, `pcbsmith_import_part`, `pcbsmith_import_schematic`,
`pcbsmith_check`, `pcbsmith_build` (returns the report and renders to look at), `pcbsmith_stock`,
`pcbsmith_fab`, `pcbsmith_panel`, `pcbsmith_jig`, `pcbsmith_preflight`, `pcbsmith_case`, `pcbsmith_diff`.
Otherwise run the same steps with the `pcbsmith` command line below (`pip install pcbsmith`; builds
need KiCad 9/10 or Docker — `pcbsmith setup`).

## Workflow

1. **Clarify only what changes the circuit**: power source (USB-C, battery, barrel), main
   chip/module, sensors/peripherals, connectors, rough size limit. Assume sensible defaults
   for everything else and say so.
2. **Pick parts**
   - `pcbsmith parts list` — curated parts with verified JLCPCB/LCSC numbers (prefer these;
     `jlc: basic` parts have no extra assembly fee).
   - `pcbsmith parts search "<chip or function>"` — curated + every KiCad symbol.
   - `pcbsmith parts show <part>` — pin names, footprint, design notes. **Read the notes**:
     they list required support parts (pull-ups, decoupling, CC resistors...).
     `pcbsmith parts show Lib:Name` lists the pins of any KiCad symbol.
   - `pcbsmith parts lcsc C12345` — confirm an LCSC number (model, package, stock, basic/extended).
   - `pcbsmith parts import C12345` — use **any** LCSC part: imports footprint, pin names and 3D
     model; then write `U1: {lcsc: C12345}` and connect by the pin names it prints.
3. **Write the spec** (`pcbsmith schema` prints the full format; `pcbsmith init --example` lists 18
   known-good specs — copy the closest one, e.g. `pcbsmith init --example esp32c3-weather`). If the user
   already has a KiCad schematic, start from `pcbsmith import their.kicad_sch` instead. Rules of thumb:
   - Every IC gets a 100 nF decoupling cap with `near: U1.<power pin>` (one per power pin;
     pad numbers work too: `near: U1.22`); regulators get input/output caps per their notes.
     `near:` parts are placed first and snug against their target.
   - USB-C power sink: 5.1k from CC1 and from CC2 to GND (separate resistors).
   - I2C: 4.7k pull-ups on SDA and SCL. Reset pins: 10k pull-up + 1 uF to GND.
   - Connectors and antennas go on an edge: `edge: left|right|top|bottom`.
   - Omit `board.size` unless the user gave one — pcbsmith picks a size and grows the
     board automatically if routing fails.
   - Dense boards, USB 2.0 high-speed, RF modules or "make it small": `board: {layers: 4}`
     (solid GND plane). Small passives can go under an IC with `side: bottom` (note that
     double-sided assembly costs more at JLCPCB).
   - USB data nets named `X_DP`/`X_DM` (or `D+`/`D-`) are length-matched automatically; set
     `diff_pairs: {USB: {nets: [USB_DP, USB_DN], max_skew: 0.15}}` to tighten it, and check
     `diff_pairs` (lengths, skew, estimated impedance) in the build report.
   - Reusable sub-circuits: `pcbsmith modules list` (MCP: `pcbsmith_modules`) shows 12 drop-in blocks
     (`usb-c-3v3-esd`, `ldo-3v3`, `i2c-pullups`, `status-led`, `reset-rc`, `lipo-charger`, `swd-header`, ...);
     use them under `modules:` (or point `use:` at a local `.yaml` file) to avoid repeating boilerplate.
   - Pin references are `REF.PIN`; PIN is a pin name or a pad number.
   - Power paths that carry more than ~0.5 A (motors, LED strings, chargers, the input): declare them,
     `currents: {VM: 2.4, MOTA1: 1.2}` — the tracks are sized for it and the review checks widths and vias.
     Nets above 30 V: put the voltage in the name (`VIN_48V`) or `voltages: {HV: 48}` — their copper keeps the
     IPC-2221B clearance.
   - Boards that will be tested in production (or a test jig's target): `test_points: {nets: [3V3, GND, ...],
     side: bottom}` — bare pads for pogo pins, with their coordinates in `<name>-testpoints.csv`;
     `pcbsmith jig build/<name>` then writes the spec of its test fixture (probes, alignment holes, header).
   - BGAs (1.0 mm pitch; 0.8 mm on 4+ layers at JLCPCB) are fanned out automatically -- use 4 layers and
     put their decoupling capacitors on the back (`side: bottom`); placement keeps the via field clear.
   - Parallel buses (RGB LCD, SDRAM, camera data): `length_groups: {LCD: {nets: "LCD_*", max_skew: 5}}`
     matches their lengths after routing.
   - Board house: JLCPCB by default; `board: {fab: pcbway | oshpark | aisler}` switches the design rules,
     mask/finish, BOM/CPL format and ordering steps to that fab (ask the user where they order).
   - Looks: `board: {color: black|blue|red|purple|yellow|white, text: "NAME rev1"}`; round boards with
     `shape: round`, any polygon with `outline: [[x, y], ...]` (mm, y down), any drawing with
     `outline: shape.svg` or `outline: {path: "M0 0 H40 ... Z"}` (SVG path data in mm: arcs and
     Beziers welcome); holes with `cutouts: [{circle: [x, y, r]}, {rect: [x0, y0, x1, y1]}]`. Header pins are labelled
     with their net names automatically. Ordering from JLCPCB: `board: {order_number: true}` reserves a spot on
     the bottom silkscreen (`top` for the front) for the order number JLCPCB prints on every board.
   - Keyboards / macropads: `matrix: {rows, cols, at: [x, y] of the top-left key centre, row_pins,
     col_pins}` writes the switches (`switch-mx`, 19.05 mm grid), a diode per key and the row/column
     nets; `encoder-ec11` for a knob, `atmega32u4-au` for QMK; give `board.size`. See
     examples/macropad-32u4.yaml and examples/ortho-4x12.yaml.
4. **Validate fast**: `pcbsmith check board.yaml --review --json`. Fix *every* error; each one says what to do.
   `review.attention` lists what the production review flags from the placement (LED currents, LDO heat, missing
   ESD / reverse-polarity protection, far decoupling, crystal load caps): fix those in the spec before building.
5. **Build**: `pcbsmith build board.yaml --json` (15-60 s for simple boards, a few minutes for
   dense QFN boards; add `--effort fast` while iterating). Then read the JSON:
   - `ok: true` → done. Otherwise apply `advice` and the `drc.errors_detail` items, rebuild.
   - Look at `build/<name>/<name>-top.png` (and `-iso.png`) to sanity-check placement.
6. **Check availability and cost**: `pcbsmith stock board.yaml -q 5 --json` — JLCPCB stock of every
   part and the parts cost for 5 boards at today's prices (plus extended-part fees). A part that is short
   comes with `alternatives` (in-stock stand-ins); offer them to the user and set `lcsc:` on the part.
7. **Report back**: board size, part count, basic/extended split, DRC + ERC results, the parts cost,
   the render, and where the files are (`*-gerbers.zip`, `*-bom.csv`, `*-cpl.csv`, `*-schematic.pdf`,
   `*.step`, KiCad project). Mention the `design note:` warnings and anything you assumed.
8. **Hand over for review — the board is a draft until a person signs it off.** Tell the user what
   `scope` in the report says (a standard board, or one with mains / switching power / high-speed /
   precision analog / RF parts that an engineer must lay out), and point them to
   `build/<name>/<name>-review.html`: the checklist made for this board (power tree, pull resistors,
   reset/boot, decoupling distances, current capacity, crystal/antenna, polarity, mechanical fit,
   imported footprints, SMT-preview rotations) and `<name>-bringup.md` for the first boards. Suggest a
   prototype batch first (5 boards, 2 assembled); once they have signed off, `pcbsmith preflight
   build/<name>` is the last look before ordering. **Never tick the checklist or run `pcbsmith signoff`
   yourself** — sign-off is the user's (or their engineer's) decision. For boards headed to production
   suggest pinning the version in the spec (`pcbsmith: "0.7"`) so a later pcbsmith cannot re-route it.
9. **Edited in KiCad?** When the user (or their engineer) changed the board in KiCad after the review, do
   **not** rebuild from the spec — that would place and route again and undo their work. Run
   `pcbsmith fab build/<name>` (MCP: `pcbsmith_fab`): DRC/ERC, Gerbers, BOM/CPL and the review from the
   board as it is, with a list of what was changed in KiCad. Suggest carrying lasting changes (values,
   parts) back into the spec.
10. **An enclosure?** `pcbsmith case build/<name> --stl` (MCP: `pcbsmith_case`) writes a 3D-printable
   OpenSCAD case from the parts' 3D models (connector openings, standoffs, lid with button/LED holes). Tell the
   user its outside size and to check the fit with one test print before printing many.
11. **Panelizing small boards?** `pcbsmith panel build/<name> --rows 2 --cols 3` (MCP: `pcbsmith_panel`) tiles a
   built board into a V-cut or mouse-bite manufacturing panel (with 5 mm SMT tooling rails, 2 mm tooling holes,
   3 asymmetric fiducials, KiCad DRC, panel Gerbers, BOM and CPL).
12. **A new revision of a reviewed board?** Keep the old build folder (copy it, e.g. `build/<name>-rev1`)
   before rebuilding, then run `pcbsmith diff build/<name>-rev1 build/<name>` (MCP: `pcbsmith_diff`) and
   tell the user exactly what changed — parts, values, moves, connections — so the new review starts there.

## Spec example

```yaml
name: usb-c-led
board: {mounting_holes: m3}
parts:
  J1: {part: usb-c-16p, edge: left}
  R1: {part: resistor, value: 5.1k, near: J1}
  R2: {part: resistor, value: 5.1k, near: J1}
  U1: {part: ams1117-3.3}
  C1: {part: capacitor, value: 10uF, near: U1.VIN}
  C2: {part: capacitor, value: 22uF, near: U1.VOUT}
  R3: {part: resistor, value: 1k}
  D1: {part: led, color: green}
  U2: {symbol: "Sensor:BME280", lcsc: C92489}   # any KiCad symbol works too
nets:
  VBUS: [J1.VBUS, U1.VIN, C1.1]
  GND:  [J1.GND, J1.SHIELD, R1.2, R2.2, U1.GND, C1.2, C2.2, D1.K, U2.GND]
  CC1:  [J1.CC1, R1.1]
  CC2:  [J1.CC2, R2.1]
  3V3:  [U1.VOUT, C2.1, R3.1, U2.VDD, U2.VDDIO]
  LED:  [R3.2, D1.A]
```

## Limits (say so when relevant)

- Up to 6 layers (`layers: 4|6`, `rules: {hdi: true}` for microvias). On 4/6 layers USB pairs are
  routed side by side as coupled pairs, on 2 layers only length-matched; impedances are estimates:
  fine for USB 2.0, CAN, RS-485; not for DDR/PCIe/RF matching. Parts on both sides cost more to
  assemble at JLCPCB — use `side: bottom` sparingly.
- pcbsmith is made for low-risk, standard boards (MCU carriers, sensor/adapter boards, test jigs, LED
  boards, keyboards). Mains or anything above 60 V, switching regulators above ~2 A, high-speed buses
  (DDR, PCIe, MIPI, HDMI, USB 3, Ethernet), precision analog front ends and chip-down RF need an
  engineer's layout: say so up front, and treat pcbsmith's board as a starting point for them.
- The generated schematic (`<name>-schematic.pdf`) groups parts into functional blocks automatically;
  add `block: "Power"` (any name) to parts to choose the grouping yourself. Keep the YAML readable
  with comments — it is the design intent.

## MCP alternative

If the `pcbsmith` MCP server is connected (`claude mcp add pcbsmith -- pcbsmith mcp`), use its
17 tools (`pcbsmith_spec_reference`, `pcbsmith_example`, `pcbsmith_modules`, `pcbsmith_search_parts`,
`pcbsmith_part_info`, `pcbsmith_lcsc_lookup`, `pcbsmith_import_part`, `pcbsmith_import_schematic`,
`pcbsmith_check`, `pcbsmith_build`, `pcbsmith_stock`, `pcbsmith_fab`, `pcbsmith_panel`, `pcbsmith_jig`,
`pcbsmith_preflight`, `pcbsmith_case`, `pcbsmith_diff`) instead of the shell commands — `pcbsmith_build` returns the
rendered board as an image so you can inspect it directly.
