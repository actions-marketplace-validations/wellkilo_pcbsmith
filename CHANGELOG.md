# Changelog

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
