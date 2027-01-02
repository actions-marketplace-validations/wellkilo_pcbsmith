"""A dependency-free MCP server (JSON-RPC 2.0 over stdio).

Register with Claude Code:  claude mcp add pcbsmith -- pcbsmith mcp
Tools: spec reference, example specs, reusable modules, part search/info, LCSC lookup/import,
schematic import, check, build (returns the report and, optionally, rendered board images),
stock + cost, fab, panel, jig, preflight, case and diff.
"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import sys
import traceback
from dataclasses import asdict
from pathlib import Path

from .version import __version__

PROTOCOL_VERSION = "2025-06-18"

TOOLS = [
    {
        "name": "pcbsmith_spec_reference",
        "description": "Return the pcbsmith design-spec format reference. Read this before writing a spec.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "pcbsmith_example",
        "description": "A complete, known-good example spec (they all build DRC-clean): pass a name, or nothing "
                       "to list them -- e.g. esp32c3-weather (module + sensor), rp2040-minimal (MCU + flash + USB), "
                       "esp32s3-4layer (4 layers, both sides), macropad-32u4 / ortho-4x12 (key matrix).",
        "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}}},
    },
    {
        "name": "pcbsmith_modules",
        "description": "Browse reusable curated circuit blocks for `modules:` (usb-c-3v3-esd, ldo-3v3, i2c-pullups, "
                       "status-led, reset-rc, lipo-charger, swd-header, ...). Pass a name (or local .yaml path) for "
                       "ports, params and a usage snippet, or omit `name` to list all built-in modules.",
        "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}}},
    },
    {
        "name": "pcbsmith_search_parts",
        "description": "Search the curated part library (with JLCPCB numbers) and all KiCad symbols.",
        "inputSchema": {"type": "object", "properties": {
            "query": {"type": "string", "description": "e.g. 'BME280', 'LDO 3.3', 'USB-C'"},
            "limit": {"type": "integer", "default": 10}}, "required": ["query"]},
    },
    {
        "name": "pcbsmith_part_info",
        "description": "Pins, pads, footprint, LCSC number and design notes of a curated part, or pins of a "
                       "KiCad symbol (pass 'Lib:Name').",
        "inputSchema": {"type": "object", "properties": {"part": {"type": "string"}}, "required": ["part"]},
    },
    {
        "name": "pcbsmith_lcsc_lookup",
        "description": "Live lookup of an LCSC/JLCPCB part number: model, package, basic/extended, stock.",
        "inputSchema": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]},
    },
    {
        "name": "pcbsmith_import_part",
        "description": "Import ANY LCSC/JLCPCB part by number (footprint, pin names, 3D model). Afterwards use it "
                       "in the spec as `U1: {lcsc: C2040}`. Returns the pin names to connect to, the package and "
                       "basic/extended status.",
        "inputSchema": {"type": "object", "properties": {"code": {"type": "string", "description": "e.g. C2040"}},
                        "required": ["code"]},
    },
    {
        "name": "pcbsmith_import_schematic",
        "description": "Turn a KiCad schematic (.kicad_sch path) the user drew into a pcbsmith spec (parts with "
                       "footprints and LCSC numbers, nets, near: hints for decoupling caps). Returns the spec YAML "
                       "and notes (e.g. which connectors need an edge:); review it, then pcbsmith_check/build.",
        "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    },
    {
        "name": "pcbsmith_check",
        "description": "Validate a spec (YAML text or a path) and try placement. Fast, no KiCad needed. "
                       "Returns every error with the fix spelled out, and `review`: the production review on the "
                       "placement (scope, items needing attention: LED currents, LDO heat, protection, ...).",
        "inputSchema": {"type": "object", "properties": {
            "spec": {"type": "string", "description": "YAML spec text or path to a .yaml file"}},
            "required": ["spec"]},
    },
    {
        "name": "pcbsmith_build",
        "description": "Place, autoroute, DRC-check and export a board (KiCad schematic + PCB, Gerbers, JLCPCB "
                       "BOM/CPL, STEP, 3D renders) plus a production review checklist. Takes 15-60 s for simple "
                       "boards, minutes for dense QFN boards. Returns the build report; set include_image to see the "
                       "rendered board. report.scope says whether the board needs an engineer's layout (mains, "
                       "switching power, high-speed, precision analog, RF); report.review lists what a person must "
                       "check before ordering -- tell the user about both and point them to <name>-review.html. "
                       "Never tick that checklist or run `pcbsmith signoff` for the user: sign-off is theirs.",
        "inputSchema": {"type": "object", "properties": {
            "spec": {"type": "string", "description": "YAML spec text or path to a .yaml file"},
            "out_dir": {"type": "string", "description": "output directory (default: build/<name>)"},
            "include_image": {"type": "boolean", "default": True},
            "effort": {"type": "string", "enum": ["fast", "normal"], "default": "fast",
                       "description": "fast skips the route optimizer (quicker, a few more vias)"},
            "render_quality": {"type": "string", "enum": ["basic", "high"], "default": "basic"},
            "layers": {"type": "integer", "enum": [2, 4, 6],
                       "description": "override board.layers from the spec"},
            "fab": {"type": "string", "enum": ["jlcpcb", "pcbway", "oshpark", "aisler"],
                    "description": "override board.fab (design rules, finish, BOM/CPL format)"},
            "case": {"type": "boolean", "default": False,
                     "description": "also write a 3D-printable OpenSCAD enclosure (<name>-case.scad)"}},
            "required": ["spec"]},
    },
    {
        "name": "pcbsmith_stock",
        "description": "Live JLCPCB stock and basic/extended status for every part of a spec, the parts cost "
                       "for `quantity` boards at today's prices (attrition and minimum quantities included) and "
                       "the extended-part loading fees. A part short of stock comes with in-stock stand-ins (the "
                       "same model, or a resistor/capacitor of the same value and package rated at least as well) "
                       "and an extended resistor/capacitor with its basic equivalent: suggest them to the user, "
                       "then set `lcsc:` on the part. A package that does not match the footprint is a problem to fix. Run before telling the user the board is orderable.",
        "inputSchema": {"type": "object", "properties": {
            "spec": {"type": "string", "description": "YAML spec text or path to a .yaml file"},
            "quantity": {"type": "integer", "default": 5, "description": "boards to assemble"}},
            "required": ["spec"]},
    },
    {
        "name": "pcbsmith_fab",
        "description": "After the user edited the board in KiCad: make the fab files (Gerbers, BOM, CPL, STEP, "
                       "renders), run DRC/ERC and rewrite the review checklist from the KiCad board as it is now -- "
                       "nothing is placed or routed again (pcbsmith_build would undo their edits). Lists what was "
                       "changed in KiCad; a changed board needs a new review and sign-off by the user.",
        "inputSchema": {"type": "object", "properties": {
            "target": {"type": "string", "description": "the build folder (build/<name>) or a .kicad_pcb"},
            "spec": {"type": "string", "description": "path of the spec the board came from (default: the one "
                                                      "recorded by the build)"}},
            "required": ["target"]},
    },
    {
        "name": "pcbsmith_jig",
        "description": "For a board built with `test_points:`: the spec of its pogo-pin test fixture (a spring "
                       "probe under every test pad, alignment holes at its mounting holes, a header to the tester). "
                       "Returns the YAML text -- save it, extend it (MCU, relays) and build it with pcbsmith_build.",
        "inputSchema": {"type": "object", "properties": {
            "build_dir": {"type": "string", "description": "the build folder of the board under test (build/<name>)"},
            "probe": {"type": "string", "enum": ["p75", "p100"], "default": "p75",
                      "description": "spring probes: p75 (1.02 mm) or p100 (1.36 mm)"}},
            "required": ["build_dir"]},
    },
    {
        "name": "pcbsmith_preflight",
        "description": "The last look before the user orders a built board: go / check / stop for sign-off (and the "
                       "board unchanged since), DRC/ERC, fab files, parts in stock with packages matching the "
                       "footprints (live JLCPCB), the version pinned, two-sided assembly. Report every stop and "
                       "check to the user; never sign off for them.",
        "inputSchema": {"type": "object", "properties": {
            "build_dir": {"type": "string", "description": "the build folder (build/<name>)"},
            "quantity": {"type": "integer", "default": 5, "description": "boards to assemble"},
            "offline": {"type": "boolean", "default": False,
                        "description": "skip the live JLCPCB stock check"}},
            "required": ["build_dir"]},
    },
    {
        "name": "pcbsmith_panel",
        "description": "Tile a built KiCad board into a manufacturing panel (V-score or mouse-bites) with optional "
                       "SMT tooling rails, 2 mm tooling holes, 3 asymmetric fiducials, isolated per-tile nets for "
                       "clean KiCad DRC, and panel Gerbers / BOM / CPL.",
        "inputSchema": {"type": "object", "properties": {
            "target": {"type": "string", "description": "build folder (build/<name>) or a .kicad_pcb"},
            "rows": {"type": "integer", "minimum": 1, "default": 2},
            "cols": {"type": "integer", "minimum": 1, "default": 2},
            "style": {"type": "string", "enum": ["vcut", "mousebites"], "default": "vcut"},
            "spacing": {"type": "number", "description": "gap between tiles in mm (default 0 for vcut, 2.0 for mousebites)"},
            "rails": {"type": "number", "default": 5.0, "description": "top/bottom tooling rail width in mm (0 to omit)"},
            "out_dir": {"type": "string", "description": "output directory (default: <build_dir>/panel)"},
            "fab": {"type": "boolean", "default": True, "description": "run KiCad DRC and export panel Gerbers"},
            "render": {"type": "boolean", "default": True, "description": "render panel top and iso previews"}},
            "required": ["target"]},
    },
    {
        "name": "pcbsmith_case",
        "description": "A 3D-printable enclosure for a built board: measures every part from its KiCad 3D model "
                       "and writes <name>-case.scad (OpenSCAD) -- openings for connectors at the edge, standoffs at "
                       "the mounting holes, a lid with holes over buttons and LEDs. Returns the outside size and "
                       "what it did; tell the user to check the fit with one test print.",
        "inputSchema": {"type": "object", "properties": {
            "build_dir": {"type": "string", "description": "the build folder (build/<name>)"},
            "stl": {"type": "boolean", "default": False, "description": "also export STL (needs OpenSCAD)"}},
            "required": ["build_dir"]},
    },
    {
        "name": "pcbsmith_diff",
        "description": "What changed between two revisions of a board (build folders or .kicad_pcb files): parts "
                       "added, removed or changed, parts moved, the connections that changed net by net, size, "
                       "routing, DRC and review counts. Use it to tell the user exactly what a new revision changes "
                       "before they review and sign it off again.",
        "inputSchema": {"type": "object", "properties": {
            "old": {"type": "string", "description": "the earlier board: build folder or .kicad_pcb"},
            "new": {"type": "string", "description": "the later board"}},
            "required": ["old", "new"]},
    },
]


def _spec_source(spec: str):
    s = spec.strip()
    if "\n" not in s and (s.endswith((".yaml", ".yml", ".json"))) and Path(s).is_file():
        return Path(s)
    import yaml
    data = yaml.safe_load(s)
    if not isinstance(data, dict):
        raise ValueError("spec must be YAML text with parts/nets or a path to a spec file")
    return data


def _text(obj) -> dict:
    return {"type": "text", "text": obj if isinstance(obj, str) else json.dumps(obj, indent=2, ensure_ascii=False,
                                                                               default=str)}


def call_tool(name: str, args: dict) -> list[dict]:
    if name == "pcbsmith_spec_reference":
        from .schema import SPEC_REFERENCE
        return [_text(SPEC_REFERENCE)]
    if name == "pcbsmith_example":
        from .cli import example_specs
        examples = example_specs()
        key = str(args.get("name") or "")
        if key in examples:
            return [_text(examples[key])]
        listing = {n: next((ln.split(":", 1)[1].strip() for ln in t.splitlines() if ln.startswith("description:")), "")
                   for n, t in examples.items()}
        return [_text({"examples": listing, **({"error": f"no example called {key!r}"} if key else {})})]
    if name == "pcbsmith_modules":
        from .modules import curated_modules, module_info
        key = str(args.get("name") or "").strip()
        if key:
            try:
                return [_text(module_info(key))]
            except (KeyError, FileNotFoundError, ValueError) as e:
                return [_text({"ok": False, "errors": [str(e)]})]
        mods = curated_modules()
        return [_text({"modules": {
            n: {
                "description": str(m.get("description") or ""),
                "ports": [str(p) for p in (m.get("ports") or [])],
                "optional_ports": [str(p) for p in (m.get("optional_ports") or [])],
                "params": dict(m.get("params") or {}),
            }
            for n, m in mods.items()
        }})]
    if name == "pcbsmith_search_parts":
        from .kicadlib import KiCadLibrary
        from .parts import PartLibrary
        q = str(args["query"])
        lim = int(args.get("limit", 10))
        lib = PartLibrary()
        res = [{"source": "curated", "part": k, "description": e.get("description", ""), "lcsc": e.get("lcsc")}
               for k, e in lib.search(q)]
        for row in KiCadLibrary().search_symbols(q, limit=lim):
            res.append({"source": "kicad", "symbol": row["id"], "footprint": row["footprint"],
                        "description": row["description"]})
        return [_text(res[: lim + 10])]
    if name == "pcbsmith_part_info":
        from .kicadlib import KiCadLibrary
        from .parts import PartLibrary
        key = str(args["part"])
        kl = KiCadLibrary()
        if ":" in key:
            sym = kl.symbol(key)
            return [_text({"symbol": key, "footprint": sym.properties.get("Footprint"),
                           "description": sym.properties.get("Description"), "pins": sym.pin_map(),
                           "ambiguous_pins": sym.ambiguous_names()})]
        lib = PartLibrary()
        e = lib.get(key)
        entry = {"part": key}
        if e.get("kind") == "resistor":
            entry["value"] = "10k"
        if e.get("kind") == "capacitor":
            entry["value"] = "100nF"
        if e.get("footprint_pattern"):
            entry["count"] = 4
        rp = lib.resolve("X1", entry, kl)
        info = {"part": key, "kind": rp.kind, "description": rp.description, "footprint": rp.footprint_id,
                "lcsc": rp.lcsc, "jlc": rp.jlc, "notes": rp.notes,
                "pins": {k: v for k, v in rp.pins.items() if [k] != v},
                "ambiguous_pins": rp.ambiguous}
        if "packages" in e:
            info["values"] = {p: sorted(d.get("values", {})) for p, d in e["packages"].items()}
        if "colors" in e:
            info["colors"] = sorted(e["colors"])
        return [_text(info)]
    if name == "pcbsmith_import_part":
        from .easyeda import import_lcsc
        imp = import_lcsc(str(args["code"]))
        info = asdict(imp)
        info.pop("pin_types", None)
        info["pins"] = {k: v for k, v in imp.pins.items() if [k] != v}
        info["usage"] = f"U1: {{lcsc: {imp.lcsc}}}"
        return [_text(info)]
    if name == "pcbsmith_import_schematic":
        import tempfile

        from .importer import import_schematic
        with tempfile.TemporaryDirectory() as tmp:
            out, notes = import_schematic(Path(str(args["path"])), Path(tmp) / "spec.yaml")
            return [_text({"spec_yaml": out.read_text(encoding="utf-8"), "notes": notes})]
    if name == "pcbsmith_lcsc_lookup":
        from .lcsc import lookup
        return [_text(lookup(str(args["code"])))]
    if name == "pcbsmith_check":
        from .kicadlib import KiCadLibrary
        from .placement import PlacementError, add_mounting_holes, place
        from .spec import DesignError, load_design
        lib = KiCadLibrary()
        try:
            d = load_design(_spec_source(str(args["spec"])), kicad=lib)
        except DesignError as e:
            return [_text({"ok": False, "errors": e.errors, "warnings": e.warnings})]
        out = {"ok": True, "name": d.name, "parts": len(d.components), "nets": len(d.nets), "warnings": d.warnings}
        try:
            add_mounting_holes(d, lib)
            res = place(d)
            out["board_mm"] = [d.board.width, d.board.height]
            out["placement_hpwl_mm"] = res.hpwl
            try:              # the production review on the placement: fix what it flags before building
                from .checklist import build_sheet, review_summary
                out["review"] = review_summary(build_sheet(d))
            except Exception as e:  # noqa: BLE001 -- the check itself must not fail on the review
                out["review_error"] = f"{type(e).__name__}: {e}"
        except PlacementError as e:
            out.update({"ok": False, "errors": [str(e)]})
        return [_text(out)]
    if name == "pcbsmith_build":
        from .pipeline import BuildOptions, build
        from .spec import DesignError
        src = _spec_source(str(args["spec"]))
        layers = int(args["layers"]) if args.get("layers") is not None else None
        board_fab = str(args["fab"]) if args.get("fab") else None
        opts = BuildOptions(out_dir=Path(args["out_dir"]) if args.get("out_dir") else None,
                            render_quality=str(args.get("render_quality", "basic")),
                            optimize_routes=str(args.get("effort", "fast")) != "fast",
                            case=bool(args.get("case", False)),
                            layers=layers, board_fab=board_fab)
        try:
            rep = build(src, opts)
        except DesignError as e:
            return [_text({"ok": False, "stage": "spec", "errors": e.errors, "warnings": e.warnings})]
        d = asdict(rep)
        d["parts"].pop("placement", None)
        content = [_text(d)]
        if args.get("include_image", True):
            views = ["render_top"]
            if "assembly_bottom_pdf" in rep.outputs:
                views.append("render_bottom")
            elif "assembly_pdf" not in rep.outputs:
                from .spec import load_design as _ld
                try:   # boards with parts on the back: show that side too
                    if any(c.bottom for c in _ld(src).components.values()):
                        views.append("render_bottom")
                except Exception:
                    pass
            for key in views:
                img = rep.outputs.get(key)
                p = Path(rep.out_dir) / img if img else None
                if p is not None and p.is_file():
                    content.append({"type": "image", "data": base64.b64encode(p.read_bytes()).decode(),
                                    "mimeType": "image/png"})
        return content
    if name == "pcbsmith_fab":
        from .refab import FabOptions, fab_board
        from .spec import DesignError
        try:
            rep = fab_board(str(args["target"]), spec=args.get("spec"), options=FabOptions(render_quality="basic"))
        except DesignError as e:
            return [_text({"ok": False, "stage": "spec", "errors": e.errors, "warnings": e.warnings})]
        except FileNotFoundError as e:
            return [_text({"ok": False, "stage": "fab", "errors": [str(e)]})]
        d = asdict(rep)
        d["parts"].pop("placement", None)
        return [_text(d)]
    if name == "pcbsmith_preflight":
        from .preflight import preflight
        try:
            return [_text(preflight(str(args["build_dir"]), quantity=int(args.get("quantity", 5)),
                                    live=not bool(args.get("offline", False))).to_dict())]
        except FileNotFoundError as e:
            return [_text({"ok": False, "errors": [str(e)]})]
    if name == "pcbsmith_panel":
        from .panel import PanelOptions, panelize
        opts = PanelOptions(
            rows=int(args.get("rows", 2)),
            cols=int(args.get("cols", 2)),
            style=str(args.get("style", "vcut")),
            spacing=float(args["spacing"]) if args.get("spacing") is not None else None,
            rails=float(args.get("rails", 5.0)),
            out_dir=Path(args["out_dir"]) if args.get("out_dir") else None,
            export_fab=bool(args.get("fab", True)),
            render=bool(args.get("render", True)),
        )
        try:
            return [_text(panelize(str(args["target"]), opts).to_dict())]
        except (FileNotFoundError, ValueError, RuntimeError) as e:
            return [_text({"ok": False, "errors": [str(e)]})]
    if name == "pcbsmith_case":
        from .case import write_case
        try:
            return [_text({"ok": True, **write_case(str(args["build_dir"]), stl=bool(args.get("stl")))})]
        except (FileNotFoundError, ValueError, RuntimeError) as e:
            return [_text({"ok": False, "errors": [str(e)]})]
    if name == "pcbsmith_diff":
        from .boarddiff import diff_boards
        try:
            return [_text(diff_boards(str(args["old"]), str(args["new"])).to_dict())]
        except (FileNotFoundError, ValueError) as e:
            return [_text({"ok": False, "errors": [str(e)]})]
    if name == "pcbsmith_jig":
        from .jig import jig_spec
        try:
            text, notes = jig_spec(str(args["build_dir"]), str(args.get("probe", "p75")))
        except (FileNotFoundError, ValueError) as e:
            return [_text({"ok": False, "errors": [str(e)]})]
        return [_text({"ok": True, "spec": text, "notes": notes})]
    if name == "pcbsmith_stock":
        from .fab import TWO_SIDED_NOTE, assembly_lines, bottom_assembly
        from .kicadlib import KiCadLibrary
        from .lcsc import check_stock
        from .spec import DesignError, load_design
        try:
            d = load_design(_spec_source(str(args["spec"])), kicad=KiCadLibrary())
        except DesignError as e:
            return [_text({"ok": False, "errors": e.errors})]
        lines = [(ln.lcsc, ln.refs, ln.value, ln.footprint) for ln in assembly_lines(d)[0]]
        res = check_stock(lines, quantity=int(args.get("quantity", 5)))
        if under := bottom_assembly(d):
            res["two_sided"] = f"{', '.join(under)} {TWO_SIDED_NOTE}"
        return [_text(res)]
    raise KeyError(f"unknown tool {name}")


def _handle(msg) -> dict | None:
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}}
    mid = msg.get("id")
    method = msg.get("method", "")
    params = msg.get("params") or {}
    if method == "initialize":
        result = {"protocolVersion": params.get("protocolVersion", PROTOCOL_VERSION),
                  "capabilities": {"tools": {"listChanged": False}},
                  "serverInfo": {"name": "pcbsmith", "version": __version__},
                  "instructions": "Design PCBs from a YAML spec. Call pcbsmith_spec_reference first, "
                                  "pcbsmith_check while editing, pcbsmith_build to produce the board. The board is a "
                                  "draft until an engineer reviews it: relay report.scope and report.review (the "
                                  "<name>-review.html checklist) to the user, and leave the sign-off to them."}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        name = params.get("name", "")
        try:
            # tools must never write to stdout (it carries the protocol)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                content = call_tool(name, params.get("arguments") or {})
            result = {"content": content, "isError": False}
        except Exception as e:
            result = {"content": [_text(f"{type(e).__name__}: {e}")], "isError": True}
            traceback.print_exc(file=sys.stderr)
    elif method == "ping":
        result = {}
    elif method.startswith("notifications/"):
        return None
    else:
        if mid is None:
            return None
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
    if mid is None:
        return None
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def serve(stdin=None, stdout=None) -> int:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            stdout.write(json.dumps({"jsonrpc": "2.0", "id": None,
                                     "error": {"code": -32700, "message": "parse error"}}) + "\n")
            stdout.flush()
            continue
        msgs = msg if isinstance(msg, list) else [msg]
        replies = [r for r in (_handle(m) for m in msgs) if r is not None]
        if replies:
            out = replies if isinstance(msg, list) else replies[0]
            stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
            stdout.flush()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(serve())
