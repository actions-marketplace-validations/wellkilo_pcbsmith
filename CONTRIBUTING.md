# Contributing to pcbsmith

Thanks for helping! The most valuable contributions right now:

1. **Curated parts** (`src/pcbsmith/data/parts.yaml`). Every entry needs a KiCad footprint (and
   ideally a KiCad symbol for pin names) plus an LCSC number you verified with
   `pcbsmith parts lcsc Cxxxx`. Mark `jlc: basic` / `jlc: extended` from that output and add
   `notes:` with the support circuitry the part needs.
2. **Example boards** in `examples/` that build with `ok: true`.
3. **Placement / routing quality** improvements (see `placement.py`, `dsn.py`).

## Development

```bash
uv venv && uv pip install -e ".[dev]"     # or: python -m venv .venv && pip install -e ".[dev]"
pcbsmith setup                            # KiCad libraries + Freerouting
pytest -q                                 # integration tests need kicad-cli (local or Docker)
ruff check src tests
```

Keep pull requests focused, add a test for behaviour changes, and run the examples
(`pcbsmith build examples/<file>.yaml`) when touching placement, routing or file writers.

## Website, playground and demo GIF

The site in `docs/` is served by GitHub Pages straight from `main`. After changing examples or the
library, refresh the generated assets (they need the example builds in `build/`, Pillow, and for the
GIF ffmpeg):

```bash
for f in examples/*.yaml; do pcbsmith build "$f"; done
python scripts/build_site.py         # renders, schematic images, docs/assets/examples.js
python scripts/build_playground.py   # pcbsmith wheel + KiCad library subset for docs/playground/
python scripts/make_demo_gif.py      # docs/images/demo.gif (1600x900)
```
