"""Entry point for the in-browser playground (Pyodide): spec text in, validation + placement (+ a
preview routing on a grid, quickroute.py) + an SVG preview + a KiCad board out. Freerouting, DRC
and fab outputs need Java and KiCad, so they stay in the CLI."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

__all__ = ["run", "catalog", "reference"]


def run(spec_text: str, route: bool = False, budget_s: float = 30.0) -> str:
    """JSON: {ok, errors, warnings, svg, stats, kicad_pcb, kicad_pro, name}; with ``route`` the board
    is also routed by the grid router and stats["routing"] says how far it got."""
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
    tracks, vias, routing, rats, notes = [], [], None, None, list(res.notes)
    if route:
        from .quickroute import quick_route
        q = quick_route(d, budget_s=budget_s)
        tracks, vias = q.tracks, q.vias
        rats = {f.split(":")[0] for f in q.failed} | set(q.skipped)
        routing = {"routed": q.routed, "total": q.total, "vias": len(q.vias), "seconds": q.seconds,
                   "poured": q.skipped, "pour_joined": q.pour_joined, "pour_left": q.pour_left, "grid": q.grid,
                   "failed": q.failed[:12], "violations": q.violations}
        if q.violations:
            notes.append(f"preview routing: {q.violations} clearance violation(s) -- reroute with the CLI")
        notes += [f"not routed in the browser: {f}" for f in q.failed[:12]]
    lines, skipped = assembly_lines(d)
    from .checklist import build_sheet, polarity_marks, render_review_md
    review_md = ""
    try:                               # the production review, as the CLI writes it (minus DRC / files)
        sheet = build_sheet(d, tracks, vias)
        review = sheet.to_dict()
        from .version import __version__
        review_md = ("> From the pcbsmith playground: a preview of the checklist. `pcbsmith build` writes it with the "
                     "board's fingerprint, DRC/ERC results and `pcbsmith signoff`.\n\n"
                     + render_review_md(sheet, __version__, outputs={"kicad_pro": f"{d.name}.kicad_pro"}))
    except Exception as e:  # noqa: BLE001 -- never lose the board because of the checklist
        review = {"error": f"{type(e).__name__}: {e}"}
    bom = [{"refs": ln.refs, "qty": len(ln.refs), "value": ln.value, "footprint": ln.footprint, "lcsc": ln.lcsc,
            "jlc": ln.jlc} for ln in lines]
    bom += [{"refs": [ref], "qty": 1, "value": d.components[ref].value, "footprint": d.components[ref].footprint.name,
             "lcsc": "", "jlc": None, "note": why} for ref, why in skipped]
    with tempfile.TemporaryDirectory() as tmp:
        pro = write_project(d, Path(tmp) / f"{d.name}.kicad_pro").read_text()
    stats = {
        "parts": len([c for c in d.components.values() if c.part.kind not in ("mechanical", "testpoint")]),
        "nets": len(d.nets), "width": d.board.width, "height": d.board.height, "layers": d.board.layers,
        "hpwl": res.hpwl, "basic": sum(1 for ln in lines if ln.jlc == "basic"),
        "extended": sum(1 for ln in lines if ln.jlc == "extended"),
        "back": sorted(c.ref for c in d.components.values() if c.bottom),
        "pairs": [{"name": dp.name, "nets": [dp.p, dp.n], "width": dp.width, "gap": dp.gap,
                   "ohm": dp.est_impedance, "controlled": dp.controlled} for dp in d.diff_pairs],
        "routing": routing,
    }
    return json.dumps({
        "ok": True, "name": d.name, "errors": [], "warnings": d.warnings + notes, "stats": stats,
        "svg": board_svg(d, tracks=tracks or None, vias=vias, rats=rats, marks=polarity_marks(d)),
        "review": review, "review_md": review_md, "bom": bom,
        "kicad_pcb": dumps(BoardWriter(d, tracks=tracks, vias=vias).board_node()) + "\n", "kicad_pro": pro,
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
