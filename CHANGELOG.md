# Changelog

## 0.7.2 — 2027-01-02

- Carry explicit no-connect names from KiCad into PCB pads, trim edge silkscreen and export separate plated and non-plated drills.
- Route USB pairs through the nearer side of ESD arrays first. Update the ESP32-C3 carrier for four layers, antenna overhang, a corrected assembly centroid, address strap and local bypass capacitors. The optional `thermal_vias: false` part setting omits tagged heatsink holes inside a matching exposed land.
- Reposition the USB-C regulator capacitors and check both LED designs and the weather board with KiCad. See the [prototype guide](docs/jlcpcb-prototypes.md). Physical testing is pending.

## 0.7.1 — 2027-01-02

- Ship reusable modules in the Playground and test both README examples against installed wheels before release.
- Require successful ERC when requested, reject missing or stale check reports, and include KiCad schematic parity in DRC results. Global signal labels and matching footprint fields keep the generated schematic and PCB aligned.
- Verify signed manufacturing exports and reject incomplete preflight results. Review warnings before ordering.
- Add the BME280 probe, a 3.3 V I²C example with a Linux logger and bilingual first-board checklist. Hardware measurements are pending.

## 0.7.0 — 2026-12-31

**Highlights**
- **`pcbsmith case`**: a 3D-printable enclosure for any built board, measured from the parts' real 3D models -- and
  on the website, ten example boards sit in theirs.
- **`pcbsmith preflight`**: the last look before ordering -- signed off and unchanged, DRC/ERC, fab files, parts in
  stock with packages that match the footprints, version pinned.
- **Production test**: `test_points:` adds pads for probes and `pcbsmith jig` writes the pogo-pin fixture's spec.
- **A deeper review**: protection at the connectors, LED currents, LDO heat, crystal load capacitors, I2C addresses
  and how the firmware gets in, on top of the 0.5 checklist; `pcbsmith check --review` shows it in a second.
- **Parts and revisions**: in-stock stand-ins for parts that are short, the part number's package against the
  footprint, the cost of two-sided assembly, and `pcbsmith diff` between two revisions of a board.

### Production
- **`pcbsmith case BUILD_DIR`: a case to print.** Every part is measured from its real KiCad 3D model (the board's
  GLB export, one node per reference) and the board gets a parametric OpenSCAD enclosure: openings in the wall for
  connectors at the edge (and anything that overhangs it), closed above them by tabs on the lid; screw standoffs at
  the mounting holes, or support posts where nothing is under the board; a lid that drops into a rebate at the top of
  the walls, with holes over push buttons, light holes over LEDs, slots over vertical pin headers and posts that hold
  the board down. Heights follow the tallest part above and the deepest below; wall, gap, clearance and every hole
  are variables at the top of the file. `--stl` exports base and lid with OpenSCAD (local or its Docker image); MCP
  tool `pcbsmith_case`; `pcbsmith build --case` writes it with every build.
- **`pcbsmith preflight BUILD_DIR`**: the last look before clicking "order", as go / check / stop -- signed off and
  the board unchanged since, DRC/ERC and routing clean, the fab files there, every part in stock for the quantity
  with a package that matches its footprint (live), the version pinned in the spec, two-sided assembly. Exits 1 while
  anything says stop, so CI can gate an order on it.
- **Test pads**: `test_points: [3V3, VBUS, GND, SDA]` (or `{nets: [...], side: bottom, size: 1.5}`) puts a bare test
  pad on each net -- for the probes of the bring-up and the pogo pins of a production test fixture; on the back they
  suit a bed of nails. Nothing to buy or assemble (left out of the BOM and the placement file); the silkscreen names
  the net; `<name>-testpoints.csv` gives each pad's net and position in the placement file's frame for the fixture
  (also from `pcbsmith fab`). The review lists them and flags pads closer than 2.54 mm (standard 100-mil pogo pins),
  and the bring-up plan measures the rails at them.
- **`pcbsmith jig BUILD_DIR`** writes the spec of that board's pogo-pin test fixture: the same outline, a spring
  probe (P75 or P100, soldered into plated holes) under every test pad, alignment holes where the board's mounting
  holes are, and a header that brings every probed net to the tester -- a normal spec to extend (MCU, relays) and
  build. Pads on the back make a bed of nails underneath; pads on the front a fixture pressing from above (mirrored).
- **`pcbsmith diff OLD NEW`**: what changed between two revisions of a board (build folders or `.kicad_pcb` files,
  so edits made in KiCad count too) -- parts added, removed or changed (value, footprint, LCSC number, fitted), parts
  moved, rotated or flipped (a board that grew is not every part moving), the connections that changed net by net
  (a renamed net is one line; pins named from the spec the build recorded), size, routing, and the DRC and review
  counts of both builds. The re-review of rev B starts there; the MCP tool `pcbsmith_diff` gives an agent the same
  list to tell the user.
- **Where JLCPCB's order number goes**: `board: {order_number: true}` puts `JLCJLCJLCJLC` on the bottom silkscreen
  (`top` for the front) in a free spot -- clear of pads, parts, labels and the board text -- and the ordering steps say
  to pick *Order Number (Specify Position)*, so the number lands there and not across the front.

### Review
- **Protection at the connectors** in the review: USB data lines at a connector without an ESD array (USBLC6-2SC6
  suggested), and supplies that a non-USB connector feeds straight into a chip without reverse-polarity protection
  (screw terminals, barrel jacks, headers) -- a header that only brings a regulated rail out is left alone. A JST-PH
  battery connector gets the LiPo pack polarity warning (packs come wired either way round).
- **LED currents** in the review: (drive voltage - the color's forward voltage) / the series resistor, whether a
  rail, a GPIO (at its chip's supply voltage) or a status output that sinks it drives the LED -- above ~20 mA or
  below the forward voltage is flagged, under 0.5 mA called dim.
- **Linear regulator heat** in the review: (Vin - Vout) per 100 mA for every LDO, the current its package can shed
  (SOT-23 ~0.4 W, SOT-223 ~1 W), and with `currents:` on its output the actual watts -- too hot is flagged.
- **Crystal load capacitors** in the review: the two caps in series plus ~4 pF of stray against the crystal's load
  capacitance, with the value that would match. The 12 MHz crystal's note said 15-22 pF for a 20 pF crystal: it now
  says 33 pF (new basic value, C1663), and the RP2040 example uses them.
- **I2C addresses** in the review: for ~30 common chips (BME280, SHT3x, MPU-6050, DS3231, ADS1115, INA219, PCF8574,
  24xx EEPROMs, SSD1306...) the address their address pins select (GND, high, or SDA/SCL where the chip uses them);
  two parts on one address are flagged (an MPU-6050 and a DS3231 are both 0x68), a floating address pin too, and the
  bring-up plan's I2C scan says which addresses to expect.
- **Getting the firmware in** in the review: for each MCU and CPLD, the routes firmware can take -- USB, UART, SWD,
  JTAG, ISP -- whose pins reach a connector, test pads or a USB-UART bridge, and whether they work on a blank chip.
  A board no programmer can reach is flagged (an STM32F103 has no USB bootloader in ROM: without its SWD header or
  UART1 its first firmware cannot go in), and a missing SWD/JTAG header is noted for debugging.
- **ESP32 strapping pins** in the design review (and so in `pcbsmith check`): an ESP32-C3/C6/H2 whose GPIO8 is not
  pulled up (it must be high at reset for the download mode and has no pull of its own -- an LED to the rail is not
  enough), an ESP32-S2/S3 with GPIO46 or GPIO45 pulled high, a classic ESP32 with GPIO12 (flash voltage) or GPIO2
  pulled high.
- The review's decoupling distances are fairer: an ESD array's VBUS pin (a clamp reference) is not asked for a
  capacitor, and a BGA's inner balls are measured with 3 mm more allowance (their capacitors sit at the edge or
  underneath). `pcbsmith doctor` says whether OpenSCAD is there for `pcbsmith case --stl`.

### Parts and ordering
- **Stand-ins for parts that are short**: `pcbsmith stock` (and the MCP tool) lists in-stock parts that can take
  the place of one JLCPCB is out of or low on -- the same model under another listing, or a chip resistor / MLCC of
  the same value and package rated at least as well (voltage, tolerance, power, dielectric), basic parts first --
  and points out the basic equivalent of an extended resistor or capacitor (no loading fee). Suggestions to confirm,
  never swapped silently.
- **Footprint against the part number**: `pcbsmith stock` compares the package LCSC lists for every part with the
  footprint on the board and flags clear disagreements -- a 0805 part number on a 0603 footprint, SOP-8 on an
  SOIC-16, a 7x7 mm QFN on an 8x8 mm one -- as a wrong part number or a wrong footprint. The curated library passes
  (scripts/verify_curated_parts.py checks it too).
- **Two-sided assembly costs more**: when parts would be placed on both sides, the report says so -- JLCPCB does that
  only with Standard PCBA (a stencil and setup per side, several times the Economic one-side price) -- and how to
  avoid it (move them on top, or `dnp` to fit them by hand). Test pads and through-hole parts do not count.

### Boards
- **Decoupling capacitors placed first**: of the parts hinted `near:` an IC pin, capacitors between a rail and ground
  now take their spots before same-size series resistors and pull-ups. Across the 18 examples, power pins with their
  capacitor within 3 mm went from 33 to 43 of 69 (RP2040: 5 → 10 of 15), all still routed with 0 DRC errors.
- The fixture `pcbsmith jig` writes for the flagship checks clean: probes closer than their square outlines allow
  are no longer reported as overlapping (round courtyards are compared as circles), and nets that only join probes
  and a header are not taken for an I2C bus that needs pull-ups.
- The browser router looks further out (3 mm) for room for a plane via next to a crowded pad.

### Examples
- `esp32c3-weather` (the flagship) now does what the review asks for: a USBLC6-2SC6 protects the USB data lines right
  next to the connector, test pads on the back (3V3, VBUS, GND, SDA, SCL) take a pogo-pin fixture, and a 10k
  pull-up on IO8 (it drove only the status LED, which left the strapping pin at a level the chip may read as low:
  the BOOT button could fail to start the download mode) -- still 49 × 36 mm, DRC/ERC clean, the USB pair matched.
- `motor-driver`: the 100 nF capacitor now sits at VM1 (2 mm) instead of 9 mm away, the 10 uF bulk at VM2/VM3.
- `ortho-4x12`: the ATmega32U4 turned so its crystal pins face free board: the crystal is 2 mm from XTAL1 (was 10).
- `stm32f103-usb`: the STM32 turned the same way: the crystal 4 mm from OSC_IN (was 8) and nothing routed under it.

### Agents and web
- **`pcbsmith check --review`** runs the production review on the placement in about a second (scope and the items
  that need attention: LED currents, LDO heat, protection, decoupling...), and the MCP check tool always returns it --
  an agent can fix those before the slow build.
- The website shows ten of the example boards in their printed case ("Case": the real board in the base, the lid
  lifted above it), and its fab downloads are the current builds.
- MCP tools `pcbsmith_jig`, `pcbsmith_diff`, `pcbsmith_case` and `pcbsmith_preflight` (15 tools); the
  playground's Review tab downloads the checklist as Markdown, and test pads work in the browser too.

### Fixes
- **A rebuild on another day no longer lapses a sign-off.** The board fingerprint counted the title-block date that
  KiCad files carry, so rebuilding an unchanged spec the next day reset the review's ticks and invalidated the
  sign-off. It now leaves the date out; reviews and sign-offs recorded by 0.5/0.6 are still recognised.

### Robustness
- A spec of the wrong shape anywhere -- `parts:` or `nets:` that are not mappings, a net that is a number, a header
  `count: near`, a ring with a broken `ref_start`, `cutouts` that is not a list -- is an error that says what to
  write, never a Python traceback (found by mutating every example a few thousand times). A net may also be written
  as one string of pins (`GND: "U1.GND C1.2"`) when `matrix:`, `ring:` or `test_points:` add to it.

## 0.6.0 — 2026-12-30

**Highlights**
- **`pcbsmith fab`**: fixed the board in KiCad after the review? The fab files, DRC/ERC and the review come from
  the board as edited -- nothing is placed or routed again -- with a list of what was changed in KiCad (and a warning
  when a new value still orders the old LCSC part). An unchanged board keeps its sign-off.
- **Copper for the current**: `currents: {VM: 2.4}` sizes the tracks (IPC-2221) and puts vias side by side where the
  net changes layer; the review checks every power path's width and vias.
- **Space for the voltage**: nets above 30 V (`VIN_48V`, `voltages: {HV: 48}`) keep the IPC-2221B clearance,
  checked by KiCad's DRC.

### Production
- **`currents:`** -- `currents: {VM: 2.4, MOTA1: 1.2}` sizes those nets' tracks for the current (IPC-2221, +10 °C,
  1 oz outer copper: 1 A → 0.35 mm, 3 A → 1.4 mm; above 3 mm it says to pour or order 2 oz), keeps them on the outer
  layers of 4/6-layer boards and lets them narrow only right at fine-pitch pads (Freerouting necks down there; the
  browser router too). KiCad gets a net class per width, so its router keeps it when the board is edited. The review
  checks each path against its current: the width it runs at (necks at the pads reported apart) and its vias -- one
  0.3 mm via carries ~0.9 A, and it says how many to put side by side. The motor-driver example declares its currents.
- **Parallel vias**: where a net with a declared current changes layer through a via that cannot carry it, more vias
  go right beside it, joined on both layers by full-width links -- only where every clearance holds, off pads and
  keep-outs (the motor driver: 6 added, VM now changes layer through 3 vias); a place without room is reported and
  flagged by the review, which counts vias side by side as one layer change.
- **High-voltage clearance**: nets above 30 V -- from the name (`VIN_48V`, `+48V`) or `voltages: {HV: 48}` -- keep the
  IPC-2221B clearance for bare outer conductors around their copper (31-150 V 0.6 mm, up to 300 V 1.25 mm, 500 V
  2.5 mm): in the router, and in KiCad's DRC through custom rules (a part's own pads keep its package spacing). The
  review lists them; the scope check still asks for an engineer above 60 V.
- Supply nets named with a voltage suffix (`VIN_48V`, `VBAT_12V`) and motor supplies (`VM`, `VMOT`) are power nets.
- **`pcbsmith fab BUILD_DIR`**: after the review, boards are often fixed in KiCad (a part nudged, a track widened,
  a value changed). Building the spec again would place and route from scratch and lose that, so `fab` takes the
  KiCad board and schematic as they are and does the rest: ERC, DRC (zones refilled in memory, the file is not
  touched), Gerbers and drill, the BOM and placement file from the footprints on the board (values, LCSC numbers,
  positions; the same JLCPCB rotation rules -- byte-identical to the build's for an unedited board), assembly
  drawings, renders, the STEP model and the review. The checklist gets an item with what was changed in KiCad --
  parts moved, turned, flipped, added or deleted, values and LCSC numbers, connections, the outline, the routing --
  and warns when a value changed but the LCSC number still orders the old part. Unchanged boards keep their
  fingerprint and sign-off. Also an MCP tool (`pcbsmith_fab`). `pcbsmith build` records the spec's path so `fab`
  finds it again; KiCad 9 and 10 boards are read.

## 0.5.0 — 2026-12-29

**Highlights**
- **From draft to production**: every board comes with a review checklist made for it -- power tree, pull
  resistors, reset/boot, decoupling distances, current capacity, crystal and antenna, polarity, mechanical fit,
  imported footprints, SMT-preview rotations -- a scope check that says when a board needs an engineer (mains,
  switching power, high-speed, precision analog, RF), a bring-up plan for the first boards, a STEP model, and
  `pcbsmith signoff`: a sign-off tied to the exact board.
- **Locked builds**: `pcbsmith: "0.5"` in a spec, and a GitHub Action that really runs the version you pin (or an
  image digest), keeps the outputs as an artifact and can require the sign-off.
- **Playground, reworked**: a highlighted editor, a zoomable board with pin-1 / polarity marks, and Review, BOM
  and Notes tabs.

### Production
- **Production review** (`<name>-review.html` / `-review.md`): every build writes a checklist made for that
  board, for the engineer who signs it off -- pcbsmith's output is a draft that passed DRC/ERC, not a reviewed
  design. It lists what pcbsmith found and measured: the power tree (source → regulator → rail, with each
  rail's loads and capacitors, internal regulators included), every pull-up/pull-down with its value (a USB-C
  CC resistor that is not 5.1k is flagged), the reset/enable/boot circuits and their buttons, the distance
  from every power pin to its nearest capacitor, the current the power tracks and vias carry (IPC-2221), the
  crystal and antenna areas (copper in the keep-out, other signals under the crystal), every polarised part
  (pin 1, cathodes, +), the mechanical fit (holes, connector positions and overhang), pin maps of parts that
  did not come from pcbsmith's checked library, LCSC-imported footprints, the parts to compare in the fab's
  SMT preview, the parts to fit by hand, and "order 5, assemble 2" first. The HTML page shows the polarity
  map and the renders beside the checklist and keeps ticks in the browser.
- **Scope check**: each build says whether the board is the kind pcbsmith is made for (MCU carriers, sensor,
  adapter, LED and keyboard boards, test jigs) or has something an engineer must lay out: mains or other
  voltages above 60 V (30-60 V: clearance), switching regulators (above 2 A: out of scope), high-current
  stages, high-speed buses (DDR, PCIe, MIPI, HDMI, USB 3, Ethernet), precision analog front ends, chip-down RF,
  relays and isolation barriers.
- **Sign-off**: `pcbsmith signoff build/<name> --by "Name"` accepts a board only when every item is ticked
  and the board is still the one that was reviewed: a fingerprint of the KiCad board and schematic (without
  UUIDs and zone fills) that stays the same when an unchanged spec is rebuilt and changes when anything moves.
  It writes `<name>-signoff.json` with the hashes of the files to order; `--verify` is a CI gate. A rebuild of
  an unchanged board keeps the ticks and the sign-off; a changed board starts a fresh checklist.
- **Bring-up plan** (`<name>-bringup.md`) for the first boards: what to look at, the rail-to-GND resistance
  checks, a current-limited first power-up through the right connector, the rail voltages and where to probe
  them, how to program the board (USB, USB-UART, SWD, JTAG, boot buttons) and what to try first.
- **STEP model** of the assembled board (`<name>.step`) for the enclosure. pcbsmith's stand-in models (USB-C,
  tactile and MX switches, EC11) now come with box STEP files, so they are in it too.
- **Polarity map** (`<name>-polarity.svg`): pin 1, cathodes and + marked on the placement.
- The README has a "From draft to production" section (also in Chinese); the Claude Code skill, the MCP build
  tool and llms.txt tell agents to pass the scope and the checklist on to the user and never to sign off for them.

### Locked builds
- **Version pin in the spec**: `pcbsmith: "0.5"` (any 0.5.x) or `"0.5.1"` (exactly) -- the version the board was
  reviewed with. Another version refuses to build it and says how to get the right one: placement and routing
  can change between versions, and a reviewed board should not.
- **GitHub Action** pinned for real: `uses: wellkilo/pcbsmith@v0.5.0` now runs the 0.5.0 image (it ran `latest`
  before). `version:` takes a version, `latest` or an image digest (`sha256:...`, the whole toolchain bit for bit);
  the outputs are kept as a workflow artifact (`pcbsmith-<name>`), the report goes to the job summary, and
  `require-signoff: true` fails the job unless the board just built is the one that was signed off.
- The build record (`report.json` → `tool`) names the toolchain: pcbsmith, kicad-cli and the KiCad image digest,
  Freerouting's version and a hash of its executable, and a hash of the spec's content.

### Web
- **Playground, reworked**: the editor highlights the spec and numbers its lines; the board sits beside it and stays
  in view, with zoom (wheel or buttons), panning, a read-out of the pad or part under the pointer, and switches for
  pin 1 / polarity marks and the ratsnest. New tabs: **Review** (the same production checklist the CLI writes, with
  the scope check and the bring-up plan), **BOM** (lines, quantities, LCSC links, basic/extended, parts to fit by
  hand) and **Notes**. "Describe it" takes half the room (the no-key flow and the key-safety notes fold away).

## 0.4.0 — 2026-12-29

**Highlights**
- **Describe it with any provider's key, or none**: Anthropic, OpenAI, Gemini, DeepSeek, OpenRouter,
  Qwen, Kimi, Doubao, SiliconFlow, Groq, Mistral, xAI, Together or a local Ollama / LM Studio -- or no key
  at all through any chatbot. The key is kept safe: Python in an isolated worker, only this site's scripts
  in the page, a Content-Security-Policy, memory-only unless you tick "remember".
- **More fabs**: PCBWay, OSH Park and AISLER next to JLCPCB (`board.fab`): their design rules, KiCad DRC
  limits, mask and finish, BOM/CPL format and ordering steps.
- **BGA fan-out**: dog-bone vias for every inner ball, sized to the pitch and the fab.
- **Length groups** for parallel buses (RGB LCD, SDRAM): serpentines until the bus is within `max_skew`,
  re-checked by KiCad's DRC.
- **18 examples**, new: `max2-cpld` (a BGA-100 CPLD on 4 layers with a length-matched bus).

### Boards
- **More fabs**: `board: {fab: jlcpcb | pcbway | oshpark | aisler}` (or `build --fab`). Each profile holds
  the house's standard-service limits (fabs.py, with links to the published capabilities): they set the
  narrowest track (the neck-down floor at fine-pitch pads) and the Fine class, the default via (AISLER
  0.7/0.3 mm), the minimum plated hole library drills are enlarged to (AISLER 0.5 mm), KiCad's DRC
  constraints, the solder mask (OSH Park purple; AISLER green) and finish, the BOM format (PCBWay's
  template, parts without LCSC numbers included), the placement file (only where the fab assembles) and
  the ordering steps in the report. Limits that do not fit -- a 6-layer OSH Park board, HDI outside
  JLCPCB, a too-thin track -- are spec errors. JLCPCB stays the default and is unchanged.

- **Length groups** for parallel buses: `length_groups: {LCD: {nets: "LCD_*", max_skew: 5}}` (names or
  patterns). After routing, the shorter nets get serpentines until the bus is within `max_skew` of its
  longest net (the same tuner as the differential pairs, clearance-checked), KiCad's DRC re-checks the
  spread with a skew rule, and lengths are re-matched to KiCad's own measurement when they differ. An
  8-bit test bus went from 17.6 to 0.25 mm of skew.
- **BGA fan-out**: BGAs are fanned out before routing -- every inner ball gets a short track to its own
  via in the gap between four balls, a quadrant leaning outwards so no two balls share a gap; plane nets
  (ground, the 4-layer supply) get a via in any ring; the via is the board's own if it fits the gap, else
  the smallest the fab makes (JLCPCB now 0.45/0.2 mm on 4+ layers), and a pitch too fine for that is
  reported. The dog-bones go to Freerouting as fixed wiring, and placement keeps the back of a BGA free
  for the vias (back-side decoupling capacitors sit around them). New example: `max2-cpld` -- an Altera
  MAX II CPLD in BGA-100 on 4 layers with an 8-bit bus matched in length; 18 examples.

### Tools
- Releases: the GitHub release is created only once the version is on PyPI and `pip` can install it
  from pypi.org; the release workflow fails otherwise.

### Web
- **Describe it with any provider**: besides Anthropic (official SDK), any OpenAI-compatible API --
  OpenAI, Google Gemini, DeepSeek, OpenRouter, Qwen (DashScope), Kimi (Moonshot), Doubao (Volcengine),
  SiliconFlow, Groq, Mistral, xAI, Together -- or a local server (Ollama, LM Studio). Each provider's
  model list is fetched rather than hard-coded; the spec goes back and forth in a yaml block, so any chat
  model works, with or without function calling.
- **No key needed**: "copy the prompt" for any chatbot (ChatGPT, Claude.ai, Kimi, Doubao, ...), paste
  its answer back, get it checked, placed and routed; a fix-up message to paste back when it is not clean.
- **Key safety**: Python (Pyodide, from a CDN) now runs in a Web Worker that never sees the key -- the
  page also stays responsive while it places and routes; the Anthropic SDK is served from this site
  instead of esm.sh, so no third-party script runs next to the key; a Content-Security-Policy limits the
  page's connections to the listed providers; the key stays in page memory unless "remember on this
  device" is ticked, and "Forget key" deletes it. A key saved by the previous version is kept remembered.

## 0.3.0 — 2026-12-29

**Highlights**
- **Route it in the browser**: the playground places *and routes* a board in the page and downloads it
  as a routed KiCad board; "Describe it" (Claude writes the spec from a sentence) ends with a routed board.
- **Keyboards**: `matrix:` key matrices, Cherry MX switches, EC11 encoders, QMK-ready macropad and
  48-key ortholinear examples.
- **Any board shape**: round, polygon or straight from an SVG drawing, with cut-outs; `ring:` LED
  rings, solder-mask colours, board text and labelled header pins in the renders.
- **Denser boards**: 6 layers, HDI (laser micro and buried) vias, coupled 90 Ω differential pairs.
- **Design review** for the mistakes ERC cannot see (USB-C CC resistors, decoupling, pull-ups, crystal
  caps, floating EN/BOOT0, rails nothing feeds).
- **Tools**: Claude Code plugin, GitHub Action, `pcbsmith import` for KiCad schematics, parts cost at
  today's JLCPCB prices, assembly drawings, editor completion from the published JSON schema.
- **17 example boards**, every one DRC/ERC-clean in CI and in interactive 3D on the website.

### Boards
- **Coupled differential-pair routing**: each pair is routed before the autorouter as one fat trace
  (A* on a 0.1 mm grid, 45° moves, no folds), split into two parallel tracks with fan-ins and passed
  to Freerouting as protected wiring. Placement keeps the area in front of pair pins free and turns
  parts so the pair runs straight with the right polarity; ESD arrays are crossed flow-through with
  room left for their GND/VBUS vias. Joints that cannot be coupled fall back to the autorouter, and
  a board the autorouter cannot finish around the pairs is routed again without them. On by default
  for 4/6-layer boards (`diff_pairs: {USB: {..., coupled: true|false}}`).
- **6-layer boards** (`board.layers: 6`, JLC06161H-2116 stackup): In1 and In4 GND planes, In2/In3
  routing with GND and supply pours; `pcbsmith build --layers 6`.
- **HDI vias** (`rules: {hdi: true}`): 0.25/0.1 mm laser microvias between each outer layer and its
  neighbour plus buried vias on 6 layers, read back from Freerouting, written as KiCad micro/buried
  vias, with JLCPCB HDI rules in the custom DRC file; drill files per via span.
- **Round and polygon boards** (`board: {shape: round, diameter: 50}` or `board: {outline: [[x, y], ...]}`):
  the outline, copper pour and router boundary follow the shape; parts stay inside it and edge connectors
  slide in until they fit. `ring:` puts parts on a circle (LED rings, clocks): turned along it, chained
  DOUT to DIN, a decoupling capacitor next to each.
- **Board cut-outs** (`board: {cutouts: [{circle: [x, y, r]}, {rect: [x0, y0, x1, y1]}, {polygon: [...]}]}`):
  holes in the board on Edge.Cuts; parts, silkscreen and tracks keep clear (router keep-outs grown by the
  edge clearance), the copper pour follows, auto-sized boards grow around them. The LED ring example now
  has a 16 mm hole in the middle.
- **Outlines from drawings**: `board: {outline: badge.svg}` (Inkscape, Figma, Illustrator: paths with
  lines, Beziers and arcs, rects, circles, ellipses, polygons, group transforms; units from the SVG) or
  inline SVG path data in mm, `outline: {path: "M25 46 C11 36 ... Z"}`. The largest shape is the board,
  shapes inside it become cut-outs; `size:` scales the drawing to fit. New example: `heart-badge`.
- Parts placed with `at:` whose courtyards overlap are reported by `check` (exact test for rotated parts).
- **Keyboards**: `matrix:` writes out a key-switch matrix (switches on a grid, a diode per key,
  row/column nets, QMK's COL2ROW by default, its own schematic block); `switch-mx` (Cherry MX,
  hand-soldered), `encoder-ec11`, `atmega32u4-au` and `crystal-16mhz` in the curated library; `at:`
  names the key centre for switches (`anchor: center`).
- **Labelled connectors**: header, JST and screw-terminal pins get their net names on the silkscreen
  (GND, 3V3, TXD, ...), like a commercial breakout board; placement keeps room for the labels next to
  edge connectors (`board: {pin_labels: false}` turns it off).
- `board: {color: black|blue|red|purple|yellow|white}` (JLCPCB's mask colours, in every render) and
  `board: {text: "MACROPAD rev1"}` (a line of silkscreen text in free space).

### Checks and routing
- **Design review** in `check`/`build`/MCP: `review:` warnings for the circuit mistakes ERC cannot see
  -- USB-C CC pins without their own 5.1k to GND, supply nets feeding chips without a capacitor to GND,
  I2C lines without pull-ups, crystals without load capacitors, LEDs straight across a supply, reset /
  enable / BOOT0 pins left unconnected, rails that feed chips but are fed by nothing (no connector,
  battery, regulator output, or switch/fuse/diode from a fed rail -- a forgotten regulator), and a
  ground that never reaches a connector or battery.
- Routing is checked for copper clearance right away -- tracks, vias and pads, to half a micrometre
  (Freerouting occasionally leaves a track a few micrometres too close). A near miss is fixed on the
  spot by nudging the segment (a corner slid or pivoted, or the segment moved) where that creates no
  new conflict; otherwise the board is routed again with 15 um more clearance, so the deterministic
  router does not repeat it, instead of failing DRC.
- An auto-sized board that Freerouting cannot finish (no complete route and no progress for minutes) is
  grown instead of waiting for the full timeout; a few connections left means 6 % more room.
- Auto-sizing also tries shrinking one side at a time and stops at an estimated wiring density the
  router can handle: most examples came out 10-35 % smaller. Boards with parts placed by `at:` are never
  auto-sized smaller than those parts; edge connectors are no longer pulled towards fixed parts by their
  ground pins.

### Tools
- **Claude Code plugin**: the repository is a plugin marketplace -- `/plugin install pcbsmith
  --marketplace wellkilo/pcbsmith` installs the skill and the MCP server (run with `uvx`) in one step.
- **Editor support**: the spec's JSON schema is published at
  https://wellkilo.github.io/pcbsmith/schema.json and `pcbsmith init` writes the `yaml-language-server`
  line that makes VS Code / JetBrains / Neovim complete keys and flag mistakes as you type.
- **`pcbsmith import board.kicad_sch`**: a schematic drawn in KiCad becomes a spec (KiCad exports the
  netlist): symbols, footprints, values, LCSC numbers and nets, known footprints mapped to curated parts,
  `near:` hints for decoupling capacitors -- so pcbsmith can place and route hand-drawn schematics.
- **GitHub Action**: `uses: wellkilo/pcbsmith@main` with `spec: board.yaml` builds a board in CI with the
  all-in-one image.
- `pcbsmith stock` (and the MCP tool) estimates the parts cost at today's JLCPCB prices, including
  attrition and JLCPCB's minimum quantities (`-q` boards).
- The examples ship in the wheel: `pcbsmith init --example usb-c-led` copies one (the README's quick
  start now works after a plain `pip install`); `--example` alone lists them.
- `pcbsmith parts show Lib:Name` lists the pins of any KiCad symbol (and says when it needs a footprint).
- `pcbsmith check --svg preview.svg`: placement preview without KiCad (`pcbsmith.preview`), with the
  connector pin labels; `--watch` checks again on every save and keeps a self-reloading preview page.
- MCP: `pcbsmith_example` (known-good example specs), `pcbsmith_import_schematic`.
- Every build writes an assembly drawing (`<name>-assembly.pdf`, and `-assembly-bottom.pdf` for parts on
  the back): outline, silkscreen and fab layers in black and white, for soldering the hand-placed parts.
- Docker mode works on Windows (board folder mounted at /work).

### Web
- **Route it in the browser**: the playground's new button routes the placed board with a grid router
  that runs in the page (quickroute.py: two layers, 45-degree grid moves straightened afterwards, vias,
  neck-down at fine-pitch pads, netclass clearances to pads, tracks and the board edge, an exact clearance
  check at the end) -- a preview of how the board routes, downloadable as a routed KiCad board. On 2 layers
  ground is routed too, last and best effort (the pour joins the rest); on 4/6 layers every surface pad
  of a plane's net gets its own fan-out via. Boards it routes completely come out DRC-clean in KiCad
  (checked on the USB-C LED, ESP32-C3, 4-layer ESP32-S3, CH340C, heart and ring examples); the CLI still
  routes with Freerouting and checks with KiCad DRC.
- **Playground** (docs/playground): pcbsmith itself runs in the browser (Pyodide) with the KiCad
  footprints/symbols of the curated parts — validation, placement, an SVG preview with ratsnest and
  keep-outs, an unrouted KiCad board to download, shareable links. **Describe it**: type what the
  board should do and Claude (with the visitor's own API key, called from the page) writes the spec,
  runs pcbsmith's checks in the page and fixes what they report until the board places cleanly.
- Website: every example can be **spun in 3D** (KiCad's GLB export, Draco-compressed, shown with
  `<model-viewer>`), opened in the playground, and its Gerbers, BOM, CPL and KiCad board downloaded;
  `llms.txt` / `llms-full.txt` for AI agents.
- **Better-looking renders**: every board carries a stackup (JLCPCB-green mask unless `color:` says
  otherwise, white silk, HASL/ENIG pads) that the renders use; stand-in 3-D models for parts KiCad ships
  without one (USB-C receptacle, MX switch, EC11 encoder with knob, 5 mm tactile switch).
- New examples: a QMK 3×3 macropad (`macropad-32u4`), a 48-key ortholinear keyboard (`ortho-4x12`),
  a round 12-LED ring (`ws2812-ring`), a hexagonal LED tile (`hex-led-tile`) and a heart-shaped
  badge drawn as SVG path data (`heart-badge`) -- 17 in all, every one DRC- and ERC-clean in CI.
- README demo GIF redrawn at 2× (1600×900) with ffmpeg palettes, plus a 4-layer scene.

### Fixes
- Placement on outlines with many corners (SVG drawings) is ~25x faster: polygon containment looks
  only at the edges near a part (an edge index), with the same exact result.
- Windows: a router that has to be stopped is stopped with everything it started (`taskkill /T`); the
  test suite runs on Windows and macOS in CI.
- Silkscreen text is measured with KiCad's real stroke-font width (capitals advance ~0.95 x size, not
  0.72): board text, reference and pin labels no longer run into each other; board text also avoids the
  exact courtyards of parts turned off the 90-degree grid (LED rings).
- The last symbol of a KiCad symbol library failed to parse ("unbalanced ')'").
- Serpentines are no longer stacked on earlier serpentines.
- Repeated design notes are grouped (`SW1-SW9`); Freerouting's profile telemetry is off.

## 0.2.0 — 2026-12-29

- **4-layer boards** (`board.layers: 4`): JLCPCB JLC04161H-7628 stackup written into the board,
  In1 = solid GND plane (Freerouting gives every ground pin its own via; exposed pads may take a
  via-in-pad), In2 = routing layer with a pour of the main supply (or a second solid plane with
  `board.planes: [GND, 3V3]`), Gerbers include the inner layers.
- **Back-side parts** (`side: bottom`): footprints mirrored exactly like KiCad flips them (pads,
  graphics, texts, chamfers, custom pads, zones), per-side placement occupancy (through-hole parts
  block both sides, thermal-via fields only where the vias are), back silkscreen, CPL `Bottom` layer
  with mirrored JLCPCB rotation.
- **Differential pairs** (`diff_pairs:`, or detected from USB names such as `USB_DP/USB_DM`): own
  net class, width/gap solved for the target impedance on 4-layer boards (Hammerstad–Jensen +
  IPC-2141 coupling), serpentine length matching after routing, a `.kicad_dru` skew rule so KiCad
  DRC verifies it, and per-pair lengths/skew/impedance in `report.json`.
- Placement uses the exact courtyard shape of T/L-shaped footprints (an ESP32 module plus its
  antenna keep-out is two rectangles), and edge-facing parts only claim the board up to their front
  face: the ESP32-C3 example shrank from 53×39 to 49×36 mm.
- Fix: footprint keep-out zones (e.g. ESP32 antenna keep-outs) are now written in board
  coordinates, as KiCad expects. Before, they ended up off the board and the GND pour filled
  under the antenna.
- `pcbsmith build --layers 4` tries any spec on four layers; build advice suggests it when routing
  is incomplete. The MCP build tool also returns the bottom render of double-sided boards.
- Website: nine example boards with a bottom view; README example table covers all twelve examples.
- New example `esp32s3-4layer` (USB-C + ESD + 90 Ω USB pair, parts on both sides); 16 more curated
  parts and 6 more reference circuits (STM32F103, CH32V003, LiPo charger, motor driver, WS2812 bar,
  LCSC import); schematic functional blocks and power symbols; import any LCSC part by number.

## 0.1.0 — first public version

- YAML/JSON design spec with all-at-once validation and fix-it error messages.
- Curated part library (LCSC numbers verified against LCSC + JLCPCB, basic/extended flags) and
  access to every KiCad symbol/footprint with pin-name connections (multi-unit symbols get
  `+A`/`+B` style aliases, `IO20/RXD` answers to both halves).
- Automatic placement: edge-facing connectors, `near:` hints, fixed `at:` positions, compact
  auto-sizing (grows and retries if routing fails).
- Autorouting through Freerouting (auto-downloaded, checksum-verified, telemetry off) via our own
  Specctra DSN/SES writer/reader, footprint keep-outs (antennas) respected.
- Per-pad track-width limits: nets on fine-pitch pads (QFN 0.4 mm) automatically use a thin class.
- KiCad 10 project output: PCB with GND pour, schematic with net labels + PWR_FLAGs, ERC, DRC with
  schematic parity, JLCPCB design rules, sub-minimum library drills enlarged to 0.3 mm.
- Fab outputs: Gerber zip, drill files, JLCPCB BOM + CPL (rotation corrections), 3D renders,
  schematic PDF, `report.json` / `report.md` with concrete next steps.
- Agent integrations: CLI with `--json`, Claude Code skill, dependency-free MCP server whose build
  tool returns the rendered board as an image.
- kicad-cli runs locally or through the official Docker image (rootless Docker supported); newer
  kicad-cli flags are dropped automatically on older KiCad 9 builds.
- Readable silkscreen: reference designators are laid out horizontally next to their parts, off the
  pads and other parts, or hidden when there is no room.
- `pcbsmith stock` / MCP `pcbsmith_stock`: live JLCPCB stock + basic/extended check with the
  extended-part fee estimate; `scripts/verify_curated_parts.py` + a weekly CI job keep the curated
  library honest.
- `--effort fast`, `rules.near_gap`, Dockerfile for a one-command setup.
- Project website (GitHub Pages, English/中文) with an interactive example explorer, README demo GIF,
  release automation: PyPI trusted publishing, GitHub releases and a GHCR Docker image.
