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
