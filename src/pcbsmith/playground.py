"""Entry point for the in-browser playground (Pyodide): spec text in, validation + placement +
an SVG preview + an unrouted KiCad board out. Routing, DRC and fab outputs need KiCad and
Freerouting, so they stay in the CLI."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

__all__ = ["run"]


def run(spec_text: str) -> str:
    """JSON: {ok, errors, warnings, svg, stats, kicad_pcb, kicad_pro, name}."""
    import yaml

    from .board import BoardWriter, write_project
    from .fab import assembly_lines
    from .kicadlib import KiCadLibrary, LibraryNotFound
    from .placement import PlacementError, add_mounting_holes, place
    from .preview import board_svg
    from .sexpr import dumps
    from .spec import DesignError, load_design

    def fail(errors, warnings=()):
        return json.dumps({"ok": False, "errors": list(errors), "warnings": list(warnings)})

    try:
        data = yaml.safe_load(spec_text)
    except yaml.YAMLError as e:
        return fail([f"YAML: {e}"])
    if not isinstance(data, dict):
        return fail(["the spec must be a mapping with `parts:` and `nets:`"])
    online = [ref for ref, p in (data.get("parts") or {}).items()
              if isinstance(p, dict) and p.get("lcsc") and not (p.get("part") or p.get("symbol") or p.get("footprint"))]
    if online:
        return fail([f"{', '.join(online)}: importing parts by LCSC number needs the CLI (`pip install pcbsmith`), "
                     f"the playground has no network access to EasyEDA"])
    try:
        lib = KiCadLibrary(os.environ.get("PCBSMITH_KICAD_SHARE") or None)
        d = load_design(data, kicad=lib)
    except DesignError as e:
        return fail(e.errors, e.warnings)
    except LibraryNotFound as e:
        return fail([f"{e} -- the playground only bundles the footprints/symbols of the curated parts; "
                     f"any KiCad part works with the CLI"])
    try:
        add_mounting_holes(d, lib)
        res = place(d)
    except PlacementError as e:
        return fail([str(e)], d.warnings)
    lines, skipped = assembly_lines(d)
    with tempfile.TemporaryDirectory() as tmp:
        pro = write_project(d, Path(tmp) / f"{d.name}.kicad_pro").read_text()
    stats = {
        "parts": len([c for c in d.components.values() if c.part.kind != "mechanical"]),
        "nets": len(d.nets), "width": d.board.width, "height": d.board.height, "layers": d.board.layers,
        "hpwl": res.hpwl, "basic": sum(1 for ln in lines if ln.jlc == "basic"),
        "extended": sum(1 for ln in lines if ln.jlc == "extended"),
        "back": sorted(c.ref for c in d.components.values() if c.bottom),
        "pairs": [{"name": dp.name, "nets": [dp.p, dp.n], "width": dp.width, "gap": dp.gap,
                   "ohm": dp.est_impedance, "controlled": dp.controlled} for dp in d.diff_pairs],
    }
    return json.dumps({
        "ok": True, "name": d.name, "errors": [], "warnings": d.warnings + res.notes, "stats": stats,
        "svg": board_svg(d), "kicad_pcb": dumps(BoardWriter(d).board_node()) + "\n", "kicad_pro": pro,
    })
