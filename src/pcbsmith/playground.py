"""Entry point for the in-browser playground (Pyodide): spec text in, validation + placement +
an SVG preview + an unrouted KiCad board out. Routing, DRC and fab outputs need KiCad and
Freerouting, so they stay in the CLI."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

__all__ = ["run", "catalog", "reference"]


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


def reference() -> str:
    """The spec format reference (same text as ``pcbsmith schema``)."""
    from .schema import SPEC_REFERENCE
    return SPEC_REFERENCE


def catalog() -> str:
    """Compact listing of the curated parts with their pin names -- what an LLM needs to write a
    spec that only uses parts the playground can resolve."""
    from .kicadlib import KiCadLibrary
    from .parts import PartLibrary

    lib = KiCadLibrary(os.environ.get("PCBSMITH_KICAD_SHARE") or None)
    parts = PartLibrary()
    lines = []
    for key, e in sorted(parts.entries.items()):
        kind = e.get("kind", "")
        if kind == "mechanical":
            continue
        entry: dict = {"part": key}
        extra = ""
        if kind in ("resistor", "capacitor"):
            pk = e["packages"]
            entry.update({"value": next(iter(next(iter(pk.values())).get("values", {"10k": 0})))})
            stocked = sorted({v for d in pk.values() for v in d.get("values", {})},
                             key=lambda v: (len(v), v))
            extra = f" | needs value:, stocked values: {', '.join(stocked)}"
        elif kind == "led" and "colors" in e:
            extra = f" | color: {'|'.join(e['colors'])}"
        elif e.get("footprint_pattern"):
            lo, hi = e.get("count_range", [1, 40])
            entry["count"] = 4
            extra = f" | needs count: {lo}-{hi} (rows: 1|2)"
        try:
            rp = parts.resolve("X1", entry, lib)
        except Exception:  # noqa: BLE001 -- a part the bundled library cannot resolve is left out
            continue
        named = sorted(n for n in rp.pins if not n.isdigit())     # pad numbers work too, names read better
        pins = ", ".join(named or sorted(rp.pins, key=lambda n: (len(n), n)))
        if kind in ("resistor", "capacitor"):
            pins = "1, 2"
        notes = f" | notes: {rp.notes}" if rp.notes else ""
        edge = f" | faces {e['facing']}: put it on an edge" if e.get("facing") else ""
        lines.append(f"- {key} ({kind}): {e.get('description', '')}{extra} | pins: {pins}{edge}{notes}")
    return "\n".join(lines)
