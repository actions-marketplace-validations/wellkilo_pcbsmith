"""``pcbsmith fab``: the fab files, the checks and the review from a KiCad board *as it is now*.

The review often ends in KiCad: a part nudged away from a connector, a power track widened, a via
added. Building the spec again would place and route from scratch and lose that work, so this
command takes the board (and schematic) as edited and only does what follows: KiCad's ERC and DRC,
Gerbers and drill files, the BOM and placement file in the fab's format (from the footprints on the
board: their positions, values and LCSC numbers), assembly drawings, renders, the STEP model -- and,
with the spec the board came from, the production review again, with an item listing what was
changed in KiCad. Nothing is placed, routed or moved; the board file is not modified.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from .checklist import Item
from .fab import board_lines, write_board_bom, write_board_cpl, write_board_testpoints, zip_dir
from .kicad import KiCadCli
from .kicadboard import BoardFile, read_board
from .kicadlib import KiCadLibrary
from .pipeline import BuildReport, _spec_hash, _stage, _write_review, render_markdown
from .placement import add_mounting_holes
from .scope import assess
from .spec import Design, load_design
from .version import __version__

__all__ = ["FabOptions", "fab_board", "locate_board"]


@dataclass
class FabOptions:
    fab: str | None = None              # board house; default: the board's last build, else JLCPCB
    render: bool = True
    render_quality: str = "high"
    step: bool = True
    review: bool = True
    kicad_mode: str | None = None


def locate_board(target: str | Path) -> Path:
    """A .kicad_pcb, a .kicad_pro next to one, or a folder holding one (a pcbsmith build folder)."""
    p = Path(target)
    if p.is_dir():
        rep = p / "report.json"
        if rep.is_file():
            name = (json.loads(rep.read_text(encoding="utf-8")).get("outputs") or {}).get("kicad_pcb")
            if name and (p / name).is_file():
                return p / name
        boards = sorted(p.glob("*.kicad_pcb"))
        if len(boards) == 1:
            return boards[0]
        raise FileNotFoundError(f"{p} holds {len(boards) or 'no'} .kicad_pcb files -- name the board itself")
    if p.suffix == ".kicad_pro":
        p = p.with_suffix(".kicad_pcb")
    if p.suffix != ".kicad_pcb" or not p.is_file():
        raise FileNotFoundError(f"no KiCad board at {target} (give a .kicad_pcb, or the folder `pcbsmith build` wrote)")
    return p


def _apply_board(design: Design, bf: BoardFile, prev: dict) -> tuple[list[str], list[str]]:
    """Move the spec's parts to where they are on the board; return (what changed in KiCad, warnings)."""
    changes: list[str] = []
    warnings: list[str] = []
    before = (prev.get("parts") or {}).get("placement") or {}
    for ref, c in sorted(design.components.items()):
        bp = bf.parts.get(ref)
        if bp is None:
            changes.append(f"{ref} is not on the board any more (deleted in KiCad?)")
            warnings.append(f"{ref} is in the spec but not on the board")
            c.placed = True                       # keep its last position for the review's geometry
            if ref in before:
                c.x, c.y, c.rot = before[ref]["x"], before[ref]["y"], before[ref]["rot"]
            continue
        spec_side = c.hint.side
        c.x, c.y, c.rot, c.placed = bp.x, bp.y, bp.rot, True
        c.hint.side = "bottom" if bp.bottom else "top"
        if ref in before:
            o = before[ref]
            moved = math.hypot(bp.x - o["x"], bp.y - o["y"])
            turned = abs((bp.rot - o["rot"] + 180) % 360 - 180)
            if moved > 0.01 or turned > 0.01:
                changes.append(f"{ref} moved {moved:.2f} mm" + (f", turned {turned:g}°" if turned > 0.01 else ""))
        if (spec_side == "bottom") != bp.bottom:
            changes.append(f"{ref} flipped to the {'back' if bp.bottom else 'front'}")
        if bp.value and bp.value != c.part.value:
            changes.append(f"{ref} value {c.part.value} → {bp.value}")
            if bp.lcsc and bp.lcsc == (c.part.lcsc or ""):
                # the classic slip: a new value, but the BOM still orders the old part
                changes.append(f"{ref}: its LCSC number {bp.lcsc} is still the {c.part.value} part -- give it the "
                               f"{bp.value} part's number (`pcbsmith parts lcsc`), or the fab fits {c.part.value}")
                warnings.append(f"{ref}: value changed to {bp.value} in KiCad but LCSC {bp.lcsc} is the "
                                f"{c.part.value} part -- the assembly would fit the old value")
            c.part.value = bp.value
        if (bp.lcsc or "") != (c.part.lcsc or "") and c.part.kind != "mechanical":
            changes.append(f"{ref} LCSC number {c.part.lcsc or '(none)'} → {bp.lcsc or '(none)'}")
            c.part.lcsc = bp.lcsc or None
    for ref, bp in sorted(bf.parts.items()):
        if ref not in design.components and not ref.startswith("#"):
            changes.append(f"{ref} {bp.value} was added in KiCad -- not in the spec, so the checklist does not cover it")
            warnings.append(f"{ref} ({bp.value}) is on the board but not in the spec: add it to the spec")
    mism = []
    for net in design.nets.values():
        for ref, pad in net.pins:
            bp = bf.parts.get(ref)
            if bp is None or pad not in bp.pads:
                continue
            if bp.pads[pad] != net.name:
                mism.append(f"{ref}.{pad}: {net.name} in the spec, {bp.pads[pad]} on the board")
    if mism:
        changes += [f"connection changed -- {m}" for m in mism[:10]] + ([f"… {len(mism) - 10} more"] if len(mism) > 10 else [])
        warnings.append(f"{len(mism)} pad connection(s) differ from the spec (e.g. {mism[0]}): update the spec too")
    W, H = bf.width, bf.height
    if W and H:
        if design.board.width and design.board.height and (abs(W - design.board.width) > 0.01 or
                                                           abs(H - design.board.height) > 0.01):
            changes.append(f"board outline {design.board.width:g} × {design.board.height:g} → {W:g} × {H:g} mm")
        design.board.width, design.board.height = W, H
    pr = prev.get("routing") or {}
    if pr.get("track_length_mm") is not None:
        now_len, now_v = round(bf.track_length(), 1), len(bf.vias)
        if abs(now_len - pr["track_length_mm"]) > 0.05 or now_v != pr.get("vias"):
            changes.append(f"routing: {pr['track_length_mm']:g} → {now_len:g} mm of track, {pr.get('vias')} → {now_v} vias")
    return changes, warnings


def fab_board(target: str | Path, spec: str | Path | None = None, options: FabOptions | None = None,
              log: Callable[[str], None] | None = None) -> BuildReport:
    opt = options or FabOptions()
    log = log or (lambda s: None)
    board_path = locate_board(target).resolve()
    out, name = board_path.parent, board_path.stem
    prev: dict = {}
    if (out / "report.json").is_file():
        try:
            prev = json.loads((out / "report.json").read_text(encoding="utf-8"))
        except ValueError:
            prev = {}
    report = BuildReport(name=name, ok=False, out_dir=str(out))
    report.tool = {"pcbsmith": __version__, "source": "KiCad board as edited (pcbsmith fab)"}
    log("reading the KiCad board")
    bf = read_board(board_path)

    lib = KiCadLibrary()
    design: Design | None = None
    spec_src = spec or (prev.get("tool") or {}).get("spec")
    if spec_src and Path(spec_src).is_file():
        design = load_design(spec_src, kicad=lib)           # DesignError: the caller reports it
        add_mounting_holes(design, lib)
        report.tool.update({"spec": str(Path(spec_src).resolve()), "spec_sha256": _spec_hash(spec_src)})
    elif spec_src:
        report.warnings.append(f"spec {spec_src} not found: no review checklist (give it with --spec)")
    else:
        report.warnings.append("no spec for this board: fab files and checks only, no review checklist "
                               "(give the spec with --spec)")
    fab_key = opt.fab or (design.board.fab if design else None) or (prev.get("board") or {}).get("fab") or "jlcpcb"
    changes: list[str] = []
    scope = None
    if design is not None:
        design.board.fab = fab_key
        changes, warns = _apply_board(design, bf, prev)
        report.warnings += warns
        scope = assess(design)
        report.scope = scope.to_dict()

    from .fabs import get_fab
    layers = len(bf.copper_layers)
    fab = get_fab(fab_key, layers) if fab_key in ("jlcpcb", "pcbway", "oshpark", "aisler") else get_fab("jlcpcb", layers)
    cli = KiCadCli.detect(opt.kicad_mode)
    report.tool["kicad_cli"] = cli.describe()
    digest = cli.image_digest()
    if digest:
        report.tool["kicad_image"] = digest

    sch = out / f"{name}.kicad_sch"
    have_sch = sch.is_file()
    outputs: dict[str, str] = {"kicad_pcb": board_path.name}
    if (out / f"{name}.kicad_pro").is_file():
        outputs["kicad_pro"] = f"{name}.kicad_pro"
    if have_sch:
        outputs["kicad_sch"] = sch.name
        with _stage(report, "erc"):
            log("running ERC on the schematic")
            erc = cli.erc(sch)
            report.erc = {**erc.summary(), "ok": not erc.errors,
                          "errors_detail": [v.short() for v in erc.errors[:20]],
                          "warnings_detail": [v.short() for v in erc.warnings[:10]]}
        try:
            cli.sch_export(sch, out / f"{name}-schematic.pdf")
            outputs["schematic_pdf"] = f"{name}-schematic.pdf"
        except RuntimeError as e:
            report.warnings.append(f"schematic PDF export failed: {str(e)[:200]}")
    with _stage(report, "drc"):
        log("running KiCad DRC (zones refilled in memory; the board file is not changed)")
        drc = cli.drc(board_path, refill_zones=True, save_board=False, schematic_parity=have_sch)
        report.drc = {**drc.summary(), "ok": drc.ok,
                      "errors_detail": [v.short() for v in drc.errors[:20]],
                      "unconnected_detail": [v.short() for v in drc.unconnected[:20]],
                      "warnings_detail": [v.short() for v in drc.warnings[:10]],
                      "report": f"{name}-drc.json"}
    with _stage(report, "fab"):
        log("exporting Gerbers, drill, BOM and CPL")
        gdir = out / "gerbers"
        if gdir.is_dir():
            for f in gdir.iterdir():
                if f.is_file():
                    f.unlink()
        cli.gerbers(board_path, gdir, copper=bf.copper_layers)
        zip_dir(gdir, out / f"{name}-gerbers.zip")
        parts = list(bf.parts.values())
        write_board_bom(parts, fab_key, out / f"{name}-bom.csv")
        outputs.update({"gerbers_zip": f"{name}-gerbers.zip", "bom": f"{name}-bom.csv"})
        origin = bf.aux_origin or ((bf.outline[0], bf.outline[3]) if bf.outline else (0.0, 0.0))
        if fab.assembly:
            write_board_cpl(parts, fab_key, origin, out / f"{name}-cpl.csv")
            outputs["cpl"] = f"{name}-cpl.csv"
        if write_board_testpoints(parts, origin, out / f"{name}-testpoints.csv"):
            outputs["testpoints"] = f"{name}-testpoints.csv"
        try:
            cli.assembly_pdf(board_path, out / f"{name}-assembly.pdf")
            outputs["assembly_pdf"] = f"{name}-assembly.pdf"
            if any(p.bottom for p in parts):
                cli.assembly_pdf(board_path, out / f"{name}-assembly-bottom.pdf", bottom=True)
                outputs["assembly_bottom_pdf"] = f"{name}-assembly-bottom.pdf"
        except RuntimeError as e:
            report.warnings.append(f"assembly drawing failed: {str(e)[:160]}")
        if opt.step:
            try:
                _p, problems = cli.step(board_path, out / f"{name}.step")
                outputs["step"] = f"{name}.step"
                if problems:
                    report.warnings.append(f"STEP model: some 3D models are missing from it ({problems[0][:120]})")
            except RuntimeError as e:
                report.warnings.append(f"STEP export failed: {str(e)[:160]}")
    if opt.render:
        with _stage(report, "render"):
            log("rendering previews")
            aspect = max(bf.width, bf.height) / max(min(bf.width, bf.height), 1e-6) if bf.width else 1.0
            for side, rot, fname in (("top", None, "top"), ("bottom", None, "bottom"), ("top", "-35,0,30", "iso")):
                p = out / f"{name}-{fname}.png"
                zoom = 0.9 if fname != "iso" else (0.85 if aspect < 1.8 else min(1.35, 0.85 * aspect / 1.6))
                try:
                    cli.render(board_path, p, side=side, rotate=rot, quality=opt.render_quality, width=1600,
                               height=1200, zoom=zoom)
                    outputs[f"render_{fname}"] = p.name
                except RuntimeError as e:
                    report.warnings.append(f"render {fname} failed: {str(e)[:200]}")

    pb = prev.get("board") or {}
    report.board = {"width_mm": round(bf.width, 3), "height_mm": round(bf.height, 3), "layers": layers, "fab": fab_key,
                    "color": design.board.color if design else pb.get("color", "green"),
                    "thickness_mm": design.board.thickness if design else pb.get("thickness_mm", 1.6),
                    "edited_in_kicad": True}
    report.routing = {"ok": not drc.unconnected, "unrouted": len(drc.unconnected),
                      "segments": sum(max(len(t.points) - 1, 0) for t in bf.tracks), "vias": len(bf.vias),
                      "track_length_mm": round(bf.track_length(), 1), "router": "as edited in KiCad"}
    lines, skipped = board_lines(bf.parts.values(), fab_key)
    jlc = {c.ref: c.part.jlc for c in design.components.values()} if design else {}
    report.parts = {
        "count": len([p for p in bf.parts.values() if not p.footprint_name.startswith(("MountingHole", "TestPoint"))]),
        "assembled_lines": len(lines),
        "jlc_basic": sum(1 for refs, _p in lines if jlc.get(refs[0]) == "basic"),
        "jlc_extended": sum(1 for refs, _p in lines if jlc.get(refs[0]) == "extended"),
        "jlc_unknown": sum(1 for refs, _p in lines if jlc.get(refs[0]) not in ("basic", "extended")),
        "not_assembled": [f"{r}: {why}" for r, why in skipped],
        "placement": {p.ref: {"x": p.x, "y": p.y, "rot": p.rot} for p in sorted(bf.parts.values(), key=lambda p: p.ref)},
    }
    report.outputs = outputs
    report.ok = bool(drc.ok and (not report.erc or report.erc.get("ok", True)))
    if changes:
        report.advice.append(f"{len(changes)} change(s) made in KiCad since pcbsmith built the board -- listed in the "
                             f"review; carry lasting ones back into the spec")
    if design is not None and opt.review:
        with _stage(report, "review"):
            log("writing the production review checklist")
            extra = [Item("layout.edits", "layout", "Changes made in KiCad",
                          "These edits were made after pcbsmith built the board: check each one, and carry the ones "
                          "that should last into the spec (a rebuild from the spec would undo them).", "check",
                          changes)] if changes else []
            _write_review(design, report, out, board_path, sch if have_sch else None, bf.tracks, bf.vias, scope,
                          extra=extra)
    (out / "report.json").write_text(json.dumps(asdict(report), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "report.md").write_text(render_markdown(report), encoding="utf-8")
    return report
