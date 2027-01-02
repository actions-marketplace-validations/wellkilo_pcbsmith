"""pcbsmith command line."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .version import __version__

# editors with YAML language support (VS Code + Red Hat YAML, JetBrains, Neovim) complete and check
# a spec against the published JSON schema when its first line says so
SCHEMA_MODELINE = "# yaml-language-server: $schema=https://wellkilo.github.io/pcbsmith/schema.json\n"

EXAMPLE_SPEC = """\
# pcbsmith design spec -- edit and run: pcbsmith build {name}.yaml
name: {name}
description: USB-C powered 3.3 V board with a power LED.

board:
  # size: [40, 26]      # mm; omit to let pcbsmith choose
  # layers: 4           # solid GND plane on In1 (JLC04161H-7628 stackup)
  mounting_holes: m3

parts:
  J1: {{part: usb-c-16p, edge: left}}
  R1: {{part: resistor, value: 5.1k, near: J1}}   # CC pull-downs make chargers supply 5 V
  R2: {{part: resistor, value: 5.1k, near: J1}}
  U1: {{part: ams1117-3.3}}
  C1: {{part: capacitor, value: 10uF, near: U1.VIN}}
  C2: {{part: capacitor, value: 22uF, near: U1.VOUT}}   # add `side: bottom` to mount it on the back
  R3: {{part: resistor, value: 1k}}
  D1: {{part: led, color: green}}

nets:
  VBUS: [J1.VBUS, U1.VIN, C1.1]
  GND:  [J1.GND, J1.SHIELD, R1.2, R2.2, U1.GND, C1.2, C2.2, D1.K]
  CC1:  [J1.CC1, R1.1]
  CC2:  [J1.CC2, R2.1]
  3V3:  [U1.VOUT, C2.1, R3.1]
  LED:  [R3.2, D1.A]
"""


def _print_json(obj) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))


def _err(msg: str) -> None:
    print(msg, file=sys.stderr)


# ----------------------------------------------------------------------------- commands

def cmd_build(a) -> int:
    from .pipeline import BuildOptions, build
    from .spec import DesignError
    opts = BuildOptions(out_dir=Path(a.output) if a.output else None, route=not a.no_route, fab=not a.no_fab,
                        render=not a.no_render, zones=not a.no_pour, passes=a.passes,
                        render_quality=a.quality, kicad_mode=a.kicad, kicad_major=a.kicad_format,
                        schematic=not a.no_schematic, optimize_routes=a.effort != "fast",
                        step=not a.no_step, review=not a.no_review, case=a.case,
                        layers=getattr(a, "layers", None), board_fab=getattr(a, "fab", None))
    log = (lambda s: None) if a.json else (lambda s: print(f"  • {s}", file=sys.stderr))
    try:
        report = build(a.spec, opts, log=log)
    except DesignError as e:
        if a.json:
            _print_json({"ok": False, "stage": "spec", "errors": e.errors, "warnings": e.warnings})
        else:
            _err("Spec has problems:")
            for x in e.errors:
                _err(f"  ✗ {x}")
            for x in e.warnings:
                _err(f"  ! {x}")
        return 2
    except Exception as e:  # environment / tool failures
        if a.json:
            _print_json({"ok": False, "stage": "build", "errors": [f"{type(e).__name__}: {e}"]})
        else:
            _err(f"build failed: {type(e).__name__}: {e}")
        return 3
    if a.json:
        from dataclasses import asdict
        d = asdict(report)
        if not a.verbose:
            d["parts"].pop("placement", None)
        _print_json(d)
    else:
        out = Path(report.out_dir)
        layers = report.board.get("layers", 2)
        print(("✅ " if report.ok else "⚠️  ") + f"{report.name}: "
              f"{round(report.board['width_mm'], 2):g}×{round(report.board['height_mm'], 2):g} mm" +
              (f", {layers} layers" if layers != 2 else "") + ", "
              f"{report.parts['count']} parts, DRC {report.drc['errors']} errors / "
              f"{report.drc['unconnected']} unconnected" +
              (f", ERC {report.erc['errors']} errors" if "errors" in report.erc else ", ERC unavailable") +
              (f", {report.routing.get('track_length_mm')} mm track, {report.routing.get('vias')} vias"
               if report.routing else ""))
        for p in report.diff_pairs:
            imp = f", ≈{p['estimated_ohm']:g} Ω" if p.get("impedance_controlled") else ""
            print(f"   {'✓' if p['ok'] else '✗'} pair {p['name']}: {p['length_mm'][0]:g}/{p['length_mm'][1]:g} mm, "
                  f"skew {p['skew_mm']:g} mm (max {p['max_skew_mm']:g}){imp}")
        for k, v in report.outputs.items():
            print(f"   {k:14s} {out / v}")
        for x in report.drc.get("errors_detail", []) + report.drc.get("unconnected_detail", []):
            print(f"   ✗ {x}")
        for x in report.erc.get("errors_detail", []):
            print(f"   ✗ {x}")
        for x in report.advice:
            print(f"   → {x}")
        # the design review is about whether the board works: always shown; the rest with --verbose
        review = [x for x in report.warnings if x.startswith(("review:", "scope:", "the board changed since"))
                  or "signoff.json is for an earlier board" in x]
        for x in (report.warnings if a.verbose else review):
            print(f"   ! {x}")
        if not a.verbose and len(report.warnings) > len(review):
            print(f"   ({len(report.warnings) - len(review)} more notes: --verbose or report.md)")
        if report.scope:
            print(f"   scope          {report.scope['summary']}")
        if report.review:
            rv = report.review
            so = rv.get("signed_off")
            print(f"   review         {rv['items']} items, {rv.get('warn', 0)} need attention -- " +
                  (f"signed off by {so['by']} ({so['at']})" if so else
                   f"not signed off: open {out / report.outputs.get('review_html', '')}"))
        print(f"   report         {out / 'report.md'}")
    return 0 if report.ok else 1


def cmd_fab(a) -> int:
    from .refab import FabOptions, fab_board
    from .spec import DesignError
    opts = FabOptions(fab=a.fab, render=not a.no_render, render_quality=a.quality, step=not a.no_step,
                      review=not a.no_review, kicad_mode=a.kicad)
    log = (lambda s: None) if a.json else (lambda s: print(f"  • {s}", file=sys.stderr))
    try:
        report = fab_board(a.target, spec=a.spec, options=opts, log=log)
    except DesignError as e:
        if a.json:
            _print_json({"ok": False, "stage": "spec", "errors": e.errors, "warnings": e.warnings})
        else:
            _err("Spec has problems:")
            for x in e.errors:
                _err(f"  ✗ {x}")
        return 2
    except (FileNotFoundError, RuntimeError) as e:
        if a.json:
            _print_json({"ok": False, "stage": "fab", "errors": [str(e)]})
        else:
            _err(f"fab failed: {e}")
        return 3
    if a.json:
        from dataclasses import asdict
        d = asdict(report)
        d["parts"].pop("placement", None)
        _print_json(d)
        return 0 if report.ok else 1
    out = Path(report.out_dir)
    b = report.board
    print(("✅ " if report.ok else "⚠️  ") + f"{report.name} (as edited in KiCad): {b['width_mm']:g}×{b['height_mm']:g} mm, "
          f"{report.parts['count']} parts, DRC {report.drc['errors']} errors / {report.drc['unconnected']} unconnected" +
          (f", ERC {report.erc['errors']} errors" if "errors" in report.erc else ", ERC unavailable") +
          f", {report.routing['track_length_mm']} mm track, {report.routing['vias']} vias")
    for k, v in report.outputs.items():
        print(f"   {k:14s} {out / v}")
    for x in report.drc.get("errors_detail", []) + report.drc.get("unconnected_detail", []):
        print(f"   ✗ {x}")
    for x in report.erc.get("errors_detail", []):
        print(f"   ✗ {x}")
    for x in report.advice:
        print(f"   → {x}")
    for x in report.warnings:
        if not x.startswith("design note:"):
            print(f"   ! {x}")
    if report.review:
        rv = report.review
        so = rv.get("signed_off")
        print(f"   review         {rv['items']} items, {rv.get('warn', 0)} need attention -- " +
              (f"signed off by {so['by']} ({so['at']})" if so else
               f"not signed off: open {out / report.outputs.get('review_html', '')}"))
    print(f"   report         {out / 'report.md'}")
    return 0 if report.ok else 1


def cmd_jig(a) -> int:
    from .jig import jig_spec
    try:
        text, notes = jig_spec(a.build_dir, a.probe)
    except (FileNotFoundError, ValueError) as e:
        if a.json:
            _print_json({"ok": False, "errors": [str(e)]})
        else:
            _err(f"✗ {e}")
        return 2
    name = text.split("name: ", 1)[1].split("\n", 1)[0].strip() if "name: " in text else "jig"
    out = Path(a.output) if a.output else Path(f"{name}.yaml")
    if out.exists() and not a.force:
        msg = f"{out} exists (--force to overwrite)"
        if a.json:
            _print_json({"ok": False, "errors": [msg]})
        else:
            _err(f"✗ {msg}")
        return 2
    out.write_text(text, encoding="utf-8")
    if a.json:
        _print_json({"ok": True, "path": str(out), "notes": notes})
        return 0
    print(f"✓ wrote {out} -- the test fixture's spec; build it with `pcbsmith build {out}`")
    for n in notes:
        print(f"  ! {n}")
    return 0


def cmd_preflight(a) -> int:
    from .preflight import preflight
    try:
        pf = preflight(a.build_dir, quantity=a.quantity, live=not a.offline)
    except FileNotFoundError as e:
        if a.json:
            _print_json({"ok": False, "problems": [str(e)]})
        else:
            _err(f"✗ {e}")
        return 2
    if a.json:
        _print_json(pf.to_dict())
    else:
        print(pf.render())
    return 0 if pf.ok else 1


def cmd_panel(a) -> int:
    from .panel import PanelOptions, panelize
    opts = PanelOptions(
        rows=a.rows, cols=a.cols, style=a.style, spacing=a.spacing, rails=a.rails,
        out_dir=Path(a.output) if a.output else None, fab=a.fab,
        export_fab=not a.no_fab, render=not a.no_render, render_quality=a.quality, kicad_mode=a.kicad,
    )
    log = (lambda s: None) if a.json else (lambda s: print(f"  • {s}", file=sys.stderr))
    try:
        rep = panelize(a.target, opts, log=log)
    except (FileNotFoundError, ValueError, RuntimeError) as e:
        if a.json:
            _print_json({"ok": False, "errors": [str(e)]})
        else:
            _err(f"✗ {e}")
        return 2
    if a.json:
        _print_json(rep.to_dict())
        return 0 if rep.ok else 1
    out = Path(rep.out_dir)
    drc_txt = (f", DRC {rep.drc['errors']} errors / {rep.drc['unconnected']} unconnected"
               if rep.drc else "")
    print(("✅ " if rep.ok else "⚠️  ") + f"{rep.name}: {rep.rows}×{rep.cols} ({rep.count} boards, {rep.style}), "
          f"{rep.panel_mm[0]:g}×{rep.panel_mm[1]:g} mm"
          + (f", {rep.rails_mm:g} mm rails ({rep.tooling_holes} tooling holes, {rep.fiducials} fiducials)"
             if rep.rails_mm > 0 else "") + drc_txt)
    for k, v in rep.outputs.items():
        print(f"   {k:14s} {out / v}")
    for n in rep.notes:
        print(f"   • {n}")
    for w in rep.warnings:
        print(f"   ! {w}")
    return 0 if rep.ok else 1


def cmd_case(a) -> int:
    from .case import CaseOptions, write_case
    opt = CaseOptions(wall=a.wall, gap=a.gap, clearance=a.clearance)
    try:
        res = write_case(a.build_dir, out=a.output, options=opt, stl=a.stl,
                         log=None if a.json else (lambda m: print(f"  {m}", file=sys.stderr)))
    except (FileNotFoundError, ValueError, RuntimeError) as e:
        if a.json:
            _print_json({"ok": False, "problems": [str(e)]})
        else:
            _err(f"✗ {e}")
        return 2
    if a.json:
        _print_json({"ok": True, **res})
        return 0
    w, h, z = res["outside_mm"]
    print(f"✓ wrote {res['scad']} -- {w:g} × {h:g} × {z:g} mm outside, {res['inside_height_mm']:g} mm inside")
    print(f"  openings in the wall: {', '.join(res['openings']) or 'none'}; holes in the lid: "
          f"{', '.join(res['lid_holes'] + res['lid_slots']) or 'none'}")
    print(f"  board held by {res['mounting_holes']} screw standoff(s), {res['supports']} support post(s) and "
          f"{res['holddowns']} hold-down post(s) in the lid")
    for f in res["stl"]:
        print(f"✓ wrote {f}")
    for n in res["notes"]:
        print(f"  ! {n}")
    if not a.stl:
        print("  open it in OpenSCAD (the variables at the top adjust it), or run again with --stl")
    return 0


def cmd_diff(a) -> int:
    from .boarddiff import diff_boards
    try:
        d = diff_boards(a.old, a.new)
    except (FileNotFoundError, ValueError) as e:
        if a.json:
            _print_json({"ok": False, "problems": [str(e)]})
        else:
            _err(f"✗ {e}")
        return 2
    if a.json:
        _print_json(d.to_dict())
    else:
        text = d.render(limit=10_000 if a.all else 40)
        if a.output:
            Path(a.output).write_text(text, encoding="utf-8")
            print(f"✓ wrote {a.output}")
        else:
            print(text.rstrip())
    return 0


def cmd_signoff(a) -> int:
    from .signoff import sign, verify
    try:
        res = verify(a.build_dir) if a.verify else sign(a.build_dir, a.by or "", a.review)
    except FileNotFoundError as e:
        if a.json:
            _print_json({"ok": False, "problems": [str(e)]})
        else:
            _err(f"✗ {e}")
        return 2
    if a.json:
        _print_json(res.to_dict())
    elif res.ok:
        rec = res.record
        if a.verify:
            print(f"✓ {res.name}: signed off by {rec.get('signed_by')} on {rec.get('signed_at')} -- the board is "
                  f"unchanged (fingerprint {res.fingerprint})")
        else:
            print(f"✓ {res.name}: signed off by {rec['signed_by']} ({len(rec['items'])} items, fingerprint "
                  f"{res.fingerprint}) -> {res.path}")
            print("  order exactly the Gerber zip, BOM and CPL of this build; a rebuild of a changed board needs a "
                  "new review")
    else:
        for p in res.problems:
            _err(f"✗ {p}")
    return 0 if res.ok else 1


def cmd_check(a) -> int:
    if getattr(a, "watch", False):
        return _watch_check(a)
    return _check_once(a)


def _watch_check(a) -> int:
    """Re-check (and redraw the preview) whenever the spec changes; the HTML page next to the SVG
    reloads itself, so a browser tab shows the placement while you edit."""
    import time
    spec = Path(a.spec)
    if a.svg:
        page = Path(a.svg).with_suffix(".html")
        page.write_text(f'<!doctype html><meta charset="utf-8"><title>{spec.name} -- pcbsmith</title>'
                        f'<body style="margin:0;background:#0b1410"><img id="p" alt="" '
                        f'style="width:100%;height:100vh;object-fit:contain"><script>const f="{Path(a.svg).name}";'
                        f'const r=()=>{{p.src=f+"?"+Date.now()}};r();setInterval(r,1500)</script>',
                        encoding="utf-8")
        print(f"watching {spec} -- open {page} in a browser (it reloads by itself); Ctrl-C to stop", flush=True)
    else:
        print(f"watching {spec}; Ctrl-C to stop")
    last = None
    try:
        while True:
            m = spec.stat().st_mtime if spec.exists() else None
            if m != last:
                last = m
                print(f"\n--- {time.strftime('%H:%M:%S')} {spec}")
                try:
                    _check_once(a)
                except Exception as e:  # noqa: BLE001 -- keep watching through half-typed YAML
                    _err(f"✗ {type(e).__name__}: {e}")
                sys.stdout.flush()
            time.sleep(0.7)
    except KeyboardInterrupt:
        return 0


def _check_once(a) -> int:
    from .kicadlib import KiCadLibrary
    from .placement import PlacementError, add_mounting_holes, place
    from .spec import DesignError, load_design
    try:
        lib = KiCadLibrary()
        d = load_design(a.spec, kicad=lib)
    except DesignError as e:
        if a.json:
            _print_json({"ok": False, "errors": e.errors, "warnings": e.warnings})
        else:
            for x in e.errors:
                _err(f"✗ {x}")
            for x in e.warnings:
                _err(f"! {x}")
        return 2
    result = {"ok": True, "name": d.name, "parts": len(d.components), "nets": len(d.nets), "warnings": d.warnings}
    if not a.no_place:
        try:
            add_mounting_holes(d, lib)
            res = place(d)
            result["board"] = [d.board.width, d.board.height]
            result["placement"] = {c.ref: [c.x, c.y, c.rot] for c in d.components.values()}
            result["placement_hpwl_mm"] = res.hpwl
            notes = [n for n in res.notes if not n.startswith("auto-sized board")]
            d.warnings += notes                      # e.g. fixed parts that overlap
            if a.svg:
                from .preview import board_svg
                Path(a.svg).write_text(board_svg(d), encoding="utf-8")
                result["svg"] = a.svg
            if getattr(a, "review", False):
                from .checklist import build_sheet, review_summary
                result["review"] = review_summary(build_sheet(d))
        except PlacementError as e:
            result["ok"] = False
            result["errors"] = [str(e)]
    if a.json:
        _print_json(result)
    else:
        if result["ok"]:
            print(f"✓ {d.name}: {result['parts']} parts, {result['nets']} nets" +
                  (f", fits on {round(d.board.width, 2):g}×{round(d.board.height, 2):g} mm" if "board" in result else ""))
        else:
            for x in result.get("errors", []):
                _err(f"✗ {x}")
        for x in d.warnings:
            print(f"! {x}")
        rv = result.get("review")
        if rv:
            print(f"review: {rv['scope']} -- {rv['counts']['warn']} item(s) need attention, {rv['counts']['check']} "
                  f"to check (the build writes the full checklist)")
            for it in rv["attention"]:
                for line in it["lines"]:
                    print(f"  ⚠ {it['title']}: {line.replace('  ⚠', '').strip()}")
    return 0 if result["ok"] else 2


def _part_summary(key: str, e: dict) -> dict:
    out = {"key": key, "kind": e.get("kind"), "description": e.get("description", "")}
    if "packages" in e:
        out["values"] = {pkg: sorted(d.get("values", {})) for pkg, d in e["packages"].items()}
    if "colors" in e:
        out["colors"] = sorted(e["colors"])
    for k in ("value", "footprint", "footprint_pattern", "lcsc", "jlc", "symbol", "notes"):
        if e.get(k):
            out[k] = e[k]
    return out


def cmd_parts(a) -> int:
    from .parts import PartError, PartLibrary
    lib = PartLibrary()
    if a.parts_cmd == "list":
        rows = [_part_summary(k, e) for k, e in sorted(lib.entries.items()) if not a.kind or e.get("kind") == a.kind]
        if a.json:
            _print_json(rows)
        else:
            for r in rows:
                extra = r.get("lcsc") or ("values: " + "; ".join(f"{p}: {', '.join(v)}" for p, v in r["values"].items())
                                          if r.get("values") else ("colors: " + ", ".join(r["colors"]) if r.get("colors") else ""))
                print(f"{r['key']:20s} {str(r['kind']):11s} {r['description'][:60]:60s} {extra}")
        return 0
    if a.parts_cmd == "show":
        if ":" in a.key and a.key.lower() not in lib.entries:
            return _show_kicad_part(a, lib)
        try:
            e = lib.get(a.key)
        except PartError as err:
            _err(str(err))
            return 2
        info = _part_summary(a.key, e)
        try:
            from .kicadlib import KiCadLibrary
            kl = KiCadLibrary()
            entry = {"part": a.key}
            if e.get("kind") in ("resistor", "capacitor"):
                entry["value"] = "10k" if e["kind"] == "resistor" else "100nF"
            if e.get("footprint_pattern"):
                entry["count"] = 4
            rp = lib.resolve("X1", entry, kl)
            info["pins"] = {k: v for k, v in rp.pins.items() if [k] != v}
            info["pads"] = kl.footprint(rp.footprint_id).pad_numbers()
            if rp.ambiguous:
                info["ambiguous_pins"] = rp.ambiguous
        except Exception as err:  # libraries may be missing
            info["pins_error"] = str(err)
        if a.json:
            _print_json(info)
        else:
            for k, v in info.items():
                print(f"{k:12s} {v}")
        return 0
    if a.parts_cmd == "search":
        res = [{"source": "curated", **_part_summary(k, e)} for k, e in lib.search(a.query)]
        if not a.curated_only:
            try:
                from .kicadlib import KiCadLibrary
                kl = KiCadLibrary()
                for row in kl.search_symbols(a.query, limit=a.limit):
                    res.append({"source": "kicad", "symbol": row["id"], "footprint": row["footprint"],
                                "description": row["description"]})
            except Exception as err:
                res.append({"source": "kicad", "error": str(err)})
        if a.json:
            _print_json(res)
        else:
            for r in res:
                if r["source"] == "curated":
                    print(f"[curated] {r['key']:22s} {r.get('description', '')[:70]}")
                else:
                    print(f"[kicad]   {r.get('symbol', ''):40s} {r.get('footprint', ''):45s} {r.get('description', '')[:50]}")
        return 0
    if a.parts_cmd == "import":
        from .easyeda import ImportError_, import_lcsc
        try:
            imp = import_lcsc(a.code, refresh=a.refresh)
        except ImportError_ as err:
            if a.json:
                _print_json({"ok": False, "error": str(err)})
            else:
                _err(f"import failed: {err}")
            return 3
        from dataclasses import asdict
        info = asdict(imp)
        info.pop("pin_types", None)
        info["usage"] = f"U1: {{lcsc: {imp.lcsc}}}"
        if a.json:
            _print_json(info)
        else:
            print(f"✓ {imp.lcsc}  {imp.value}  ({imp.package})  {imp.manufacturer}")
            print(f"  footprint  {imp.footprint}  ({'SMD' if imp.smd else 'through-hole'}, 3D model: {'yes' if imp.model else 'no'})")
            print(f"  jlcpcb     {imp.jlc or 'unknown'}")
            names = {k: v for k, v in imp.pins.items() if [k] != v}
            print(f"  pins       {names if names else 'pad numbers only'}")
            if imp.ambiguous:
                print(f"  ambiguous  {imp.ambiguous}")
            print(f"  use it as  {info['usage']}")
        return 0
    if a.parts_cmd == "lcsc":
        from .lcsc import lookup
        try:
            info = lookup(a.code)
        except Exception as err:
            if a.json:
                _print_json({"ok": False, "error": str(err)})
            else:
                _err(f"lookup failed: {err}")
            return 3
        if a.json:
            _print_json(info)
        else:
            for k, v in info.items():
                print(f"{k:14s} {v}")
        return 0
    return 2


def _show_kicad_part(a, lib) -> int:
    """`parts show Lib:Name` -- pin names of any KiCad symbol (or the pads of a footprint)."""
    from .kicadlib import KiCadLibrary
    from .parts import PartError
    try:
        kl = KiCadLibrary()
    except Exception as err:  # noqa: BLE001
        _err(str(err))
        return 3
    rp, errors = None, []
    for field_ in ("symbol", "footprint"):
        try:
            rp = lib.resolve("X1", {field_: a.key}, kl)
            break
        except (PartError, Exception) as err:  # noqa: BLE001 -- try the other kind
            errors.append(str(err))
    if rp is None and "no default footprint" in errors[0]:
        sym = kl.symbol(a.key)              # symbol without a default footprint: pins, and a hint
        info = {"key": a.key, "symbol": a.key, "footprint": None,
                "description": sym.properties.get("Description", ""),
                "usage": f'X1: {{symbol: "{a.key}", footprint: "<Lib:Footprint>"}}  (this symbol has no default footprint)',
                "pins": {p.name: p.number for p in sym.pins if p.name and p.name != "~"} or
                        {p.number: p.number for p in sym.pins}}
        if a.json:
            _print_json(info)
        else:
            for k, v in info.items():
                print(f"{k:12s} {v}")
        return 0
    if rp is None:
        _err(f"no KiCad symbol or footprint named {a.key!r} ({errors[0]}); try `pcbsmith parts search`")
        return 2
    usage = f"{{symbol: \"{a.key}\"}}" if rp.symbol_id else f"{{footprint: \"{a.key}\"}}"
    info = {"key": a.key, "kind": rp.kind, "symbol": rp.symbol_id, "footprint": rp.footprint_id,
            "description": rp.description, "usage": f"U1: {usage}  (add lcsc: Cxxxx for assembly)",
            "pins": {k: v for k, v in rp.pins.items() if [k] != v},
            "pads": kl.footprint(rp.footprint_id).pad_numbers()}
    if rp.ambiguous:
        info["ambiguous_pins"] = rp.ambiguous
    if a.json:
        _print_json(info)
    else:
        for k, v in info.items():
            print(f"{k:12s} {v}")
    return 0


def cmd_stock(a) -> int:
    """Check JLCPCB stock / basic-extended status for a spec or a JLCPCB BOM csv."""
    import csv

    from .lcsc import check_stock
    lines: list[tuple[str, list[str], str]] = []
    if a.source.endswith(".csv"):
        with open(a.source, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                code = (row.get("LCSC Part #") or row.get("LCSC") or "").strip()
                if code:
                    lines.append((code, [r.strip() for r in row.get("Designator", "").split(",")], row.get("Comment", ""),
                                  row.get("Footprint", "")))
    else:
        from .fab import TWO_SIDED_NOTE, assembly_lines, bottom_assembly
        from .kicadlib import KiCadLibrary
        from .spec import DesignError, load_design
        try:
            d = load_design(a.source, kicad=KiCadLibrary())
        except DesignError as e:
            for x in e.errors:
                _err(f"✗ {x}")
            return 2
        lines = [(ln.lcsc, ln.refs, ln.value, ln.footprint) for ln in assembly_lines(d)[0]]
    res = check_stock(lines, quantity=a.quantity)
    if not a.source.endswith(".csv") and (under := bottom_assembly(d)):
        res["two_sided"] = f"{', '.join(under)} {TWO_SIDED_NOTE}"
    if a.json:
        _print_json(res)
    else:
        for r in res["lines"]:
            cost = f"${r['cost_usd']:>7.2f}" if "cost_usd" in r else " " * 8
            print(f"{r['status']:13s} {r['lcsc']:9s} {str(r.get('jlc_library', '')):9s} stock {str(r.get('jlc_stock', '?')):>9s}"
                  f"  {cost}  {r['value'][:22]:22s} {','.join(r['refs'])}")
        print(f"parts for {res['quantity']} board(s): ~${res['parts_cost_usd']:.2f} at today's JLCPCB prices "
              f"(attrition and minimum quantities included"
              + (f"; {res['unpriced_lines']} line(s) without a price" if res["unpriced_lines"] else "") + ")")
        print(f"{res['extended_parts']} extended part type(s) -> ~${res['extended_fee_estimate_usd']} loading fees "
              f"(basic parts are free); board, setup and assembly fees not included")
        for p in res["problems"]:
            print(f"✗ {p}")
        for p in res.get("suggestions", []):
            print(f"  ! {p}")
        if res.get("two_sided"):
            print(f"  ! {res['two_sided']}")
        if any(r.get("alternatives") for r in res["lines"]):
            print("  stand-ins are suggestions: check the datasheet, then set `lcsc:` on the part in the spec")
    return 0 if res["ok"] else 1


def cmd_footprints(a) -> int:
    from .kicadlib import KiCadLibrary
    hits = KiCadLibrary().search_footprints(a.query, limit=a.limit)
    if a.json:
        _print_json(hits)
    else:
        print("\n".join(hits) if hits else "no matches")
    return 0


def cmd_doctor(a) -> int:
    from .setup import doctor
    info = doctor()
    if a.json:
        _print_json(info)
    else:
        for k, v in info.items():
            mark = "✓" if v.get("ok") else "✗"
            print(f"{mark} {k:18s} {v.get('detail', '')}")
            if not v.get("ok") and v.get("fix"):
                print(f"    fix: {v['fix']}")
    return 0 if all(v.get("ok") for v in info.values()) else 1


def cmd_setup(a) -> int:
    from .setup import setup
    try:
        info = setup(log=lambda s: print(f"  • {s}", file=sys.stderr))
    except Exception as e:
        _err(f"setup failed: {e}")
        return 3
    missing = [k for k, v in info.items() if str(v).startswith("missing")]
    if a.json:
        _print_json(info)
    else:
        for k, v in info.items():
            print(f"{'✗' if k in missing else '✓'} {k:18s} {v}")
    return 3 if missing else 0


def example_specs() -> dict[str, str]:
    """name -> YAML text of the bundled examples (in the wheel: pcbsmith/examples; in a checkout:
    the repository's examples/ folder)."""
    from importlib import resources
    out: dict[str, str] = {}
    bundled = resources.files("pcbsmith").joinpath("examples")
    candidates = [bundled] if bundled.is_dir() else []
    repo = Path(__file__).resolve().parents[2] / "examples"
    if repo.is_dir():
        candidates.append(repo)
    for folder in candidates:
        for f in sorted(folder.iterdir(), key=lambda f: f.name):
            if f.name.endswith(".yaml"):
                out.setdefault(f.name[:-5], f.read_text(encoding="utf-8"))
    return out


def cmd_init(a) -> int:
    if a.example is not None:
        examples = example_specs()
        if a.example not in examples:
            if a.example != "list":
                _err(f"no example called {a.example!r}")
            print("examples (pcbsmith init --example NAME):")
            for name, text in examples.items():
                desc = next((ln.split(":", 1)[1].strip() for ln in text.splitlines()
                             if ln.startswith("description:")), "")
                print(f"  {name:20s} {desc[:90]}")
            return 0 if a.example == "list" else 2
        target = a.path if a.path != "board.yaml" else f"{a.example}.yaml"
        path = Path(target if target.endswith((".yaml", ".yml")) else target + ".yaml")
        text = examples[a.example]
    else:
        path = Path(a.path if a.path.endswith((".yaml", ".yml")) else a.path + ".yaml")
        text = EXAMPLE_SPEC.format(name=path.stem)
    if path.exists() and not a.force:
        _err(f"{path} exists (use --force to overwrite)")
        return 2
    if "yaml-language-server" not in text:
        text = SCHEMA_MODELINE + text
    path.write_text(text, encoding="utf-8")
    print(f"wrote {path}; next: pcbsmith build {path}")
    return 0


def cmd_import(a) -> int:
    from .importer import import_schematic
    from .kicad import KiCadNotFound
    src = Path(a.schematic)
    if src.suffix != ".kicad_sch" or not src.is_file():
        msg = f"{src}: expected a KiCad schematic (.kicad_sch)"
        if a.json:
            _print_json({"ok": False, "errors": [msg]})
        else:
            _err(msg)
        return 2
    out = Path(a.output) if a.output else src.with_suffix(".yaml")
    if out.exists() and not a.force:
        msg = f"{out} exists (use --force to overwrite, or -o another.yaml)"
        if a.json:
            _print_json({"ok": False, "errors": [msg]})
        else:
            _err(msg)
        return 2
    try:
        path, notes = import_schematic(src, out)
    except (KiCadNotFound, RuntimeError) as e:
        if a.json:
            _print_json({"ok": False, "errors": [f"netlist export failed: {e}"]})
        else:
            _err(f"netlist export failed: {e}")
        return 3
    if a.json:
        _print_json({"ok": True, "path": str(path), "notes": notes})
        return 0
    print(f"wrote {path}")
    for n in notes:
        print(f"  ! {n}")
    print(f"next: pcbsmith check {path}  (then pcbsmith build {path})")
    return 0


def cmd_schema(a) -> int:
    from .schema import SPEC_REFERENCE, spec_json_schema
    if a.json:
        _print_json(spec_json_schema())
    else:
        print(SPEC_REFERENCE)
    return 0


def cmd_mcp(a) -> int:
    from .mcp_server import serve
    return serve()


def cmd_modules(a) -> int:
    from .modules import curated_modules, module_info
    if a.modules_cmd == "list":
        mods = curated_modules()
        rows = [
            {
                "module": name,
                "ports": [str(p) for p in (m.get("ports") or [])],
                "optional_ports": [str(p) for p in (m.get("optional_ports") or [])],
                "params": dict(m.get("params") or {}),
                "description": str(m.get("description") or ""),
            }
            for name, m in mods.items()
        ]
        if a.json:
            _print_json(rows)
            return 0
        for r in rows:
            ports = ", ".join(r["ports"])
            opt = f" (opt: {', '.join(r['optional_ports'])})" if r["optional_ports"] else ""
            print(f"  {r['module']:18s} [{ports}{opt}]  {r['description']}")
        return 0
    if a.modules_cmd == "show":
        try:
            info = module_info(a.name)
        except (KeyError, FileNotFoundError, ValueError) as e:
            if a.json:
                _print_json({"ok": False, "errors": [str(e)]})
            else:
                _err(f"✗ {e}")
            return 2
        if a.json:
            _print_json(info)
            return 0
        print(f"{info['module']} ({info['source']}): {info['description']}")
        print(f"  ports:          {', '.join(info['ports']) or '(none)'}")
        if info["optional_ports"]:
            print(f"  optional_ports: {', '.join(info['optional_ports'])}")
        if info["params"]:
            print(f"  params:         {', '.join(f'{k}={v}' for k, v in info['params'].items())}")
        print(f"  parts:          {', '.join(info['parts'].keys())}")
        print("\n" + info["usage"])
        return 0
    return 2


# ----------------------------------------------------------------------------- parser

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pcbsmith", description="Text-to-PCB engine for AI agents.")
    p.add_argument("--version", action="version", version=f"pcbsmith {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="place, route, check and export a board from a spec")
    b.add_argument("spec")
    b.add_argument("-o", "--output", help="output directory (default: build/<name>)")
    b.add_argument("--no-route", action="store_true")
    b.add_argument("--no-fab", action="store_true", help="skip Gerber/BOM/CPL export")
    b.add_argument("--no-render", action="store_true")
    b.add_argument("--no-pour", action="store_true", help="no GND copper pour")
    b.add_argument("--no-schematic", action="store_true", help="skip schematic generation")
    b.add_argument("--passes", type=int, default=100, help="Freerouting max passes")
    b.add_argument("--layers", type=int, choices=[2, 4, 6], help="override board.layers from the spec")
    b.add_argument("--fab", choices=["jlcpcb", "pcbway", "oshpark", "aisler"],
                   help="override board.fab: that board house's rules, finish, BOM/CPL format and ordering steps")
    b.add_argument("--effort", choices=["fast", "normal"], default="normal",
                   help="fast skips Freerouting's optimizer (quicker, a few more vias)")
    b.add_argument("--quality", choices=["basic", "high"], default="high", help="render quality")
    b.add_argument("--kicad", choices=["local", "docker"], help="force kicad-cli mode")
    b.add_argument("--kicad-format", type=int, choices=[9, 10], help="board file format to write")
    b.add_argument("--no-step", action="store_true", help="skip the STEP model (3D, for the enclosure)")
    b.add_argument("--case", action="store_true", help="also write a 3D-printable enclosure (<name>-case.scad, "
                                                       "see `pcbsmith case`)")
    b.add_argument("--no-review", action="store_true",
                   help="skip the production review checklist, polarity map and bring-up plan")
    b.add_argument("--json", action="store_true", help="machine-readable report on stdout")
    b.add_argument("-v", "--verbose", action="store_true")
    b.set_defaults(func=cmd_build)

    fb = sub.add_parser("fab", help="fab files, DRC/ERC and the review from a KiCad board as edited (after the review, "
                                     "in KiCad) -- nothing is placed or routed again")
    fb.add_argument("target", help="the build folder (build/<name>), a .kicad_pcb or a .kicad_pro")
    fb.add_argument("--spec", help="the spec the board came from (default: the one recorded by `pcbsmith build`); "
                                   "needed for the review checklist")
    fb.add_argument("--fab", choices=["jlcpcb", "pcbway", "oshpark", "aisler"], help="board house for the BOM/CPL format")
    fb.add_argument("--no-render", action="store_true")
    fb.add_argument("--no-step", action="store_true")
    fb.add_argument("--no-review", action="store_true")
    fb.add_argument("--quality", choices=["basic", "high"], default="high", help="render quality")
    fb.add_argument("--kicad", choices=["local", "docker"], help="force kicad-cli mode")
    fb.add_argument("--json", action="store_true")
    fb.set_defaults(func=cmd_fab)

    jg = sub.add_parser("jig", help="write the spec of a pogo-pin test fixture for a board built with test_points: "
                                    "probes under its test pads, alignment holes, a header to the tester")
    jg.add_argument("build_dir", help="the folder `pcbsmith build` wrote for the board under test")
    jg.add_argument("-o", "--output", help="spec to write (default: <name>-jig.yaml)")
    jg.add_argument("--probe", choices=["p75", "p100"], default="p75",
                    help="spring probes: p75 (1.02 mm, 1.2 mm holes) or p100 (1.36 mm, 1.5 mm holes)")
    jg.add_argument("--force", action="store_true")
    jg.add_argument("--json", action="store_true")
    jg.set_defaults(func=cmd_jig)

    pf = sub.add_parser("preflight", help="the last look before ordering: signed off and unchanged, DRC/ERC, fab "
                                          "files, parts in stock with matching packages, version pinned")
    pf.add_argument("build_dir", help="the folder `pcbsmith build` wrote (build/<name>)")
    pf.add_argument("-q", "--quantity", type=int, default=5, help="boards to assemble (default 5)")
    pf.add_argument("--offline", action="store_true", help="skip the live JLCPCB stock check")
    pf.add_argument("--json", action="store_true")
    pf.set_defaults(func=cmd_preflight)

    pn = sub.add_parser("panel", help="tile a built KiCad board into a V-cut or mouse-bite manufacturing panel "
                                      "(with tooling rails, fiducials, panel Gerbers, BOM and CPL)")
    pn.add_argument("target", help="the folder `pcbsmith build` wrote, or a .kicad_pcb")
    pn.add_argument("--rows", type=int, default=2, help="panel rows (default 2)")
    pn.add_argument("--cols", type=int, default=2, help="panel columns (default 2)")
    pn.add_argument("--style", choices=["vcut", "mousebites"], default="vcut",
                    help="vcut (zero-gap V-score, default) or mousebites (routed tabs with 0.5 mm holes)")
    pn.add_argument("--spacing", type=float, help="gap between boards in mm (default: 0 for vcut, 2.0 for mousebites)")
    pn.add_argument("--rails", type=float, default=5.0,
                    help="top/bottom SMT tooling rail width in mm with tooling holes & fiducials (default 5; 0 to omit)")
    pn.add_argument("-o", "--output", help="output directory (default: <build_dir>/panel)")
    pn.add_argument("--fab", choices=["jlcpcb", "pcbway", "oshpark", "aisler"], default="jlcpcb",
                    help="board house for BOM/CPL format")
    pn.add_argument("--no-fab", action="store_true", help="skip KiCad DRC and Gerber export (only write .kicad_pcb + BOM/CPL)")
    pn.add_argument("--no-render", action="store_true", help="skip panel 3D renders")
    pn.add_argument("--quality", choices=["basic", "high"], default="basic", help="render quality")
    pn.add_argument("--kicad", choices=["local", "docker"], help="force kicad-cli mode")
    pn.add_argument("--json", action="store_true")
    pn.set_defaults(func=cmd_panel)

    cs = sub.add_parser("case", help="a 3D-printable enclosure for a built board (OpenSCAD, from the parts' "
                                     "KiCad 3D models): openings for edge connectors, standoffs, a lid")
    cs.add_argument("build_dir", help="the folder `pcbsmith build` wrote, or a .kicad_pcb")
    cs.add_argument("-o", "--output", help="the .scad to write (default: <name>-case.scad next to the board)")
    cs.add_argument("--stl", action="store_true", help="also write <name>-case-base.stl and -lid.stl (needs "
                                                        "OpenSCAD, or Docker for its image)")
    cs.add_argument("--wall", type=float, default=2.0, help="wall thickness, mm (default 2)")
    cs.add_argument("--gap", type=float, default=0.5, help="board edge to the inner wall, mm (default 0.5)")
    cs.add_argument("--clearance", type=float, default=1.0,
                    help="space above the tallest part and below the deepest, mm (default 1)")
    cs.add_argument("--json", action="store_true")
    cs.set_defaults(func=cmd_case)

    df = sub.add_parser("diff", help="what changed between two revisions of a board: parts, positions, "
                                     "connections, outline, routing (build folders or .kicad_pcb files)")
    df.add_argument("old", help="the earlier board: a build folder, .kicad_pro or .kicad_pcb")
    df.add_argument("new", help="the later board")
    df.add_argument("-o", "--output", help="write the comparison as Markdown to this file")
    df.add_argument("--all", action="store_true", help="list every change (default: 40 per section)")
    df.add_argument("--json", action="store_true")
    df.set_defaults(func=cmd_diff)

    so = sub.add_parser("signoff", help="accept a reviewed board: every checklist item ticked and the board unchanged "
                                        "(writes <name>-signoff.json); --verify checks an existing sign-off")
    so.add_argument("build_dir", help="the folder `pcbsmith build` wrote (build/<name>)")
    so.add_argument("--by", help="who signs off (required unless --verify)")
    so.add_argument("--review", help="the ticked checklist, if not <build_dir>/<name>-review.md (e.g. saved from "
                                     "the HTML page)")
    so.add_argument("--verify", action="store_true", help="only check that a sign-off exists for the board as it is now")
    so.add_argument("--json", action="store_true")
    so.set_defaults(func=cmd_signoff)

    c = sub.add_parser("check", help="validate a spec (and try placement) without KiCad")
    c.add_argument("spec")
    c.add_argument("--no-place", action="store_true")
    c.add_argument("--svg", metavar="FILE", help="write a placement preview (SVG: parts, pads, ratsnest)")
    c.add_argument("--review", action="store_true",
                   help="also run the production review on the placement (scope, power tree, LEDs, LDO heat, ...)")
    c.add_argument("--watch", action="store_true",
                   help="check again on every save (with --svg: a self-reloading preview page next to it)")
    c.add_argument("--json", action="store_true")
    c.set_defaults(func=cmd_check)

    pa = sub.add_parser("parts", help="browse the part library")
    psub = pa.add_subparsers(dest="parts_cmd", required=True)
    pl = psub.add_parser("list")
    pl.add_argument("--kind")
    pl.add_argument("--json", action="store_true")
    ps = psub.add_parser("show", help="pins of a curated part or of any KiCad symbol (Lib:Name)")
    ps.add_argument("key", help="curated key (usb-c-16p) or KiCad symbol/footprint id (Sensor:BME280)")
    ps.add_argument("--json", action="store_true")
    pq = psub.add_parser("search", help="search curated parts and all KiCad symbols")
    pq.add_argument("query")
    pq.add_argument("--curated-only", action="store_true")
    pq.add_argument("--limit", type=int, default=15)
    pq.add_argument("--json", action="store_true")
    pi = psub.add_parser("import", help="import any LCSC part (footprint, pin names, 3D model) by number")
    pi.add_argument("code")
    pi.add_argument("--refresh", action="store_true", help="download again even if cached")
    pi.add_argument("--json", action="store_true")
    pc = psub.add_parser("lcsc", help="look up an LCSC/JLCPCB part number (live)")
    pc.add_argument("code")
    pc.add_argument("--json", action="store_true")
    pa.set_defaults(func=cmd_parts)

    mo = sub.add_parser("modules", help="browse reusable curated circuit blocks for `modules:`")
    msub = mo.add_subparsers(dest="modules_cmd", required=True)
    ml = msub.add_parser("list", help="list all built-in reusable circuit modules")
    ml.add_argument("--json", action="store_true")
    ms = msub.add_parser("show", help="show ports, params, parts and usage of a curated module or local .yaml")
    ms.add_argument("name", help="module key (e.g. usb-c-3v3-esd) or path to a local module .yaml")
    ms.add_argument("--json", action="store_true")
    mo.set_defaults(func=cmd_modules)

    st = sub.add_parser("stock", help="live JLCPCB stock, basic/extended and parts cost for a spec or BOM csv")
    st.add_argument("source", help="spec .yaml/.json or a JLCPCB BOM .csv")
    st.add_argument("-q", "--quantity", type=int, default=5, help="number of boards to assemble")
    st.add_argument("--json", action="store_true")
    st.set_defaults(func=cmd_stock)

    f = sub.add_parser("footprints", help="search KiCad footprints")
    f.add_argument("query")
    f.add_argument("--limit", type=int, default=30)
    f.add_argument("--json", action="store_true")
    f.set_defaults(func=cmd_footprints)

    d = sub.add_parser("doctor", help="check that KiCad, its libraries and Freerouting are available")
    d.add_argument("--json", action="store_true")
    d.set_defaults(func=cmd_doctor)

    s = sub.add_parser("setup", help="download Freerouting and fetch KiCad libraries (Docker) if missing")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_setup)

    i = sub.add_parser("init", help="write a starter spec, or one of the examples (--example NAME)")
    i.add_argument("path", nargs="?", default="board.yaml")
    i.add_argument("--example", nargs="?", const="list", metavar="NAME",
                   help="copy a bundled example (e.g. usb-c-led, macropad-32u4); without NAME: list them")
    i.add_argument("--force", action="store_true")
    i.set_defaults(func=cmd_init)

    im = sub.add_parser("import", help="turn a KiCad schematic (.kicad_sch) into a spec: placement and routing "
                                       "for a schematic you drew yourself")
    im.add_argument("schematic")
    im.add_argument("-o", "--output", help="spec to write (default: next to the schematic, .yaml)")
    im.add_argument("--force", action="store_true")
    im.add_argument("--json", action="store_true")
    im.set_defaults(func=cmd_import)

    sc = sub.add_parser("schema", help="print the spec format reference (or JSON schema with --json)")
    sc.add_argument("--json", action="store_true")
    sc.set_defaults(func=cmd_schema)

    m = sub.add_parser("mcp", help="run as an MCP server over stdio")
    m.set_defaults(func=cmd_mcp)
    return p


def main(argv: list[str] | None = None) -> int:
    if os.name == "nt":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
