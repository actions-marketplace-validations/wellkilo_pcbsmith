"""End-to-end build: spec -> placement -> routing -> DRC -> fab outputs -> renders -> report."""

from __future__ import annotations

import json
import math
import shutil
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .board import BoardWriter, write_project, write_rules
from .diffpair import kicad_offsets, match_groups, match_pairs
from .dsn import read_ses, track_length, write_dsn
from .fab import TWO_SIDED_NOTE, assembly_lines, bottom_assembly, write_bom, write_cpl, write_testpoints, zip_dir
from .fanout import fan_out
from .kicad import DrcReport, KiCadCli
from .kicadlib import KiCadLibrary
from .pairroute import route_pairs
from .parts import PartLibrary
from .placement import add_mounting_holes, place
from .routecheck import clearance_violations, nudge_apart, parallel_vias
from .router import Freerouting
from .schematic import write_schematic
from .scope import assess
from .spec import Design, load_design
from .version import __version__

__all__ = ["BuildOptions", "BuildReport", "build", "advise"]


@dataclass
class BuildOptions:
    out_dir: Path | None = None
    route: bool = True
    fab: bool = True
    render: bool = True
    zones: bool = True
    passes: int = 100
    render_quality: str = "high"
    kicad_mode: str | None = None       # "local" | "docker" | None (auto)
    kicad_major: int | None = None      # force output format (9 or 10)
    schematic: bool = True
    optimize_routes: bool = True        # Freerouting optimizer pass (slower, fewer vias / shorter tracks)
    clean: bool = True
    step: bool = True                   # STEP model of the assembled board (enclosure design)
    review: bool = True                 # production review checklist, polarity map, bring-up plan
    case: bool = False                  # a 3D-printable enclosure (OpenSCAD) from the parts' 3D models
    layers: int | None = None           # override board.layers while keeping the spec path intact
    board_fab: str | None = None        # override board.fab while keeping the spec path intact


@dataclass
class BuildReport:
    name: str
    ok: bool
    out_dir: str
    board: dict = field(default_factory=dict)
    parts: dict = field(default_factory=dict)
    routing: dict = field(default_factory=dict)
    drc: dict = field(default_factory=dict)
    erc: dict = field(default_factory=dict)
    diff_pairs: list[dict] = field(default_factory=list)
    length_groups: list[dict] = field(default_factory=list)
    outputs: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    advice: list[str] = field(default_factory=list)
    stages: list[dict] = field(default_factory=list)
    tool: dict = field(default_factory=dict)
    scope: dict = field(default_factory=dict)       # is this a board for pcbsmith? (scope.py)
    review: dict = field(default_factory=dict)      # production review: fingerprint, item counts, sign-off

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, ensure_ascii=False)


def advise(design: Design, drc: DrcReport | None, unrouted: int | None) -> list[str]:
    """Concrete next steps an agent (or a human) can apply to the spec."""
    tips: list[str] = []
    if unrouted:
        more = ("" if design.board.layers >= 4 else
                ", or switch to `board: {layers: 4}` (a solid ground plane frees most of the routing space)")
        tips.append(f"{unrouted} connection(s) could not be routed: enlarge board.size by ~15% "
                    f"(currently {design.board.width:g}x{design.board.height:g} mm), raise rules.placement_gap, "
                    f"move connected parts closer with `near:` hints{more}.")
    if drc is None:
        return tips
    kinds = {}
    for v in drc.errors:
        kinds.setdefault(v.type, []).append(v)
    if drc.unconnected and not unrouted:
        tips.append(f"DRC reports {len(drc.unconnected)} unconnected item(s) after routing; "
                    f"try a larger board or fewer parts on the crowded side.")
    if "courtyards_overlap" in kinds:
        tips.append("Courtyards overlap: a fixed `at:` position collides with another part; move it or drop `at:`.")
    if "copper_edge_clearance" in kinds:
        tips.append("Copper too close to the board edge: increase board.margin or rules.edge_clearance.")
    if "clearance" in kinds or "shorting_items" in kinds:
        tips.append("Clearance/short errors: increase rules.clearance slightly (e.g. 0.2 -> 0.25) and rebuild.")
    if "hole_clearance" in kinds or "hole_to_hole" in kinds:
        tips.append("Holes too close: keep parts away from mounting holes (larger board) or remove mounting_holes.")
    if "skew_out_of_range" in kinds:
        tips.append("A differential pair or length group is not length-matched: give it more room (larger board, "
                    "fewer parts next to it), or raise its `max_skew` in `diff_pairs:` / `length_groups:` (USB "
                    "full-speed and most parallel buses at tens of MHz tolerate several mm).")
    for v in drc.errors:
        if v.type not in ("courtyards_overlap", "copper_edge_clearance", "clearance", "shorting_items",
                          "hole_clearance", "hole_to_hole", "skew_out_of_range"):
            tips.append(f"Fix DRC error '{v.type}': {v.description}")
            break
    return tips


ROUTE_PATIENCE = 420   # seconds without a complete route before an auto-sized board is grown instead


def _autoroute(design, out: Path, fr, opt, prerouted: list, pair_routes: list, log, patience=None,
               margin_um: float = 0.1, fixed: tuple = ((), ())):
    """One Freerouting run (with the coupled pairs as protected wiring, falling back to routing
    them with everything else). ``fixed`` = (tracks, vias) always kept as protected wiring (the BGA
    fan-out). Returns (run, tracks, vias, prerouted actually kept)."""
    fixed_tracks, fixed_vias = list(fixed[0]), list(fixed[1])
    dsn = write_dsn(design, out / f"{design.name}.dsn", prerouted=prerouted + fixed_tracks, margin_um=margin_um,
                    prerouted_vias=fixed_vias)
    run = fr.route(dsn, out / f"{design.name}.ses", passes=opt.passes, optimize=opt.optimize_routes,
                   patience=patience)
    tracks, vias = [], []
    if prerouted and (not run.ok or run.unrouted):
        # the autorouter could not finish around the coupled pairs: route this placement again
        # without them (pairs then only get length-matched, as before) before growing the board
        log("autorouting around the coupled pairs failed; routing them with everything else")
        retry = fr.route(write_dsn(design, out / f"{design.name}.dsn", margin_um=margin_um, prerouted=fixed_tracks,
                                   prerouted_vias=fixed_vias), out / f"{design.name}.ses",
                         passes=opt.passes, optimize=opt.optimize_routes, patience=patience)
        if retry.ok and (not retry.unrouted or not run.ok or retry.unrouted < (run.unrouted or 0)):
            run, prerouted = retry, []
            for pr in pair_routes:
                pr.skipped.append("dropped: the autorouter could not finish the board around the pair")
                pr.tracks, pr.joints = [], 0
        else:
            write_dsn(design, out / f"{design.name}.dsn", prerouted=prerouted + fixed_tracks, margin_um=margin_um,
                      prerouted_vias=fixed_vias)
            run = fr.route(out / f"{design.name}.dsn", out / f"{design.name}.ses", passes=opt.passes,
                           optimize=opt.optimize_routes, patience=patience)
    if run.ok:
        ses = read_ses(out / f"{design.name}.ses", design)
        tracks, vias = ses.tracks, ses.vias
        tracks += [t for t in prerouted + fixed_tracks if not _has_track(tracks, t)]
        vias += [v for v in fixed_vias if not any(o.net == v.net and abs(o.x - v.x) < 2e-3 and abs(o.y - v.y) < 2e-3
                                                for o in vias)]
    return run, tracks, vias, prerouted


def ref_ranges(refs: list[str]) -> str:
    """["SW1", "SW2", "SW3", "SW5"] -> "SW1-SW3, SW5" (natural order, runs collapsed)."""
    import re
    parsed = sorted(((m.group(1), int(m.group(2))) if (m := re.fullmatch(r"([A-Za-z]+)(\d+)", r)) else (r, -1)
                     for r in refs), key=lambda t: (t[0], t[1]))
    out: list[str] = []
    i = 0
    while i < len(parsed):
        pre, n = parsed[i]
        j = i
        while n >= 0 and j + 1 < len(parsed) and parsed[j + 1] == (pre, parsed[j][1] + 1):
            j += 1
        if n < 0:
            out.append(pre)
        elif j - i >= 2:
            out.append(f"{pre}{n}-{pre}{parsed[j][1]}")
        else:
            out += [f"{pre}{k}" for _, k in parsed[i:j + 1]]
        i = j + 1
    return ", ".join(out)


def _has_track(tracks: list, t) -> bool:
    """Freerouting normally hands protected wiring back in the session; compare with a little slack."""
    def close(a, b):
        return len(a) == len(b) and all(abs(p[0] - q[0]) < 2e-3 and abs(p[1] - q[1]) < 2e-3 for p, q in zip(a, b))
    return any(o.net == t.net and o.layer == t.layer and (close(o.points, t.points) or close(o.points[::-1], t.points))
               for o in tracks)


def _add_coupling(report: BuildReport, pair_routes: list) -> None:
    by_name = {pr.pair: pr for pr in pair_routes}
    for d in report.diff_pairs:
        pr = by_name.get(d["name"])
        if pr is None:
            continue
        d["coupled_joints"] = pr.joints
        d["coupled_length_mm"] = round(pr.coupled_length, 2)
        if pr.skipped:
            d["coupled_notes"] = pr.skipped


def _stage(report: BuildReport, name: str):
    class _S:
        def __enter__(self):
            self.t = time.time()
            return self

        def __exit__(self, *exc):
            report.stages.append({"stage": name, "seconds": round(time.time() - self.t, 2),
                                  "ok": exc[0] is None})
            return False
    return _S()


def build(spec: str | Path | dict, options: BuildOptions | None = None,
          log: Callable[[str], None] | None = None) -> BuildReport:
    opt = options or BuildOptions()
    log = log or (lambda s: None)
    lib = KiCadLibrary()
    parts = PartLibrary()

    overrides = {k: v for k, v in (("layers", opt.layers), ("fab", opt.board_fab)) if v is not None}
    design = load_design(spec, kicad=lib, parts=parts, board_overrides=overrides or None)  # raises DesignError with every problem listed
    out = Path(opt.out_dir) if opt.out_dir else Path("build") / design.name
    if opt.clean and out.exists():
        for sub in ("gerbers",):
            shutil.rmtree(out / sub, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    out = out.resolve()
    report = BuildReport(name=design.name, ok=False, out_dir=str(out), warnings=list(design.warnings))
    report.tool = {"pcbsmith": __version__, "kicad_libraries": str(lib.share),
                   "spec_sha256": _spec_hash(spec, overrides or None)}
    if design.source:                     # `pcbsmith fab` finds the spec again from here
        report.tool["spec"] = str(Path(design.source).resolve())
    scope = assess(design)
    report.scope = scope.to_dict()
    for f in scope.flags:
        why = "outside what pcbsmith designs" if f.level == "out" else "have an engineer check it"
        report.warnings.append(f"scope: {f.title} ({', '.join(f.refs[:4])}) -- {why}; see the production review")

    auto_sized = design.board.width is None or design.board.height is None
    add_mounting_holes(design, lib)
    cli = KiCadCli.detect(opt.kicad_mode)
    major = opt.kicad_major or cli.major()
    report.tool["kicad_cli"] = cli.describe()
    digest = cli.image_digest()
    if digest:
        report.tool["kicad_image"] = digest
    board_path = out / f"{design.name}.kicad_pcb"

    tracks, vias, unrouted = [], [], None
    max_attempts = 4 if (auto_sized and opt.route) else 1
    for attempt in range(max_attempts):
        with _stage(report, "place" if attempt == 0 else f"place (retry {attempt})"):
            log("placing parts" if attempt == 0 else
                f"routing was incomplete; growing board to {design.board.width:g}x{design.board.height:g} mm")
            pres = place(design)
            report.board = {"width_mm": design.board.width, "height_mm": design.board.height,
                            "layers": design.board.layers, "fab": design.board.fab, "color": design.board.color,
                            "thickness_mm": design.board.thickness, "placement_hpwl_mm": pres.hpwl,
                            "auto_sized": auto_sized, "attempts": attempt + 1}
            if design.board.order_number:
                report.board["order_number"] = design.board.order_number
        write_project(design, out / f"{design.name}.kicad_pro")
        if not opt.route:
            break
        pair_routes = []
        if any(dp.coupled for dp in design.diff_pairs):
            with _stage(report, "pairs" if attempt == 0 else f"pairs (retry {attempt})"):
                log("routing differential pairs side by side")
                pair_routes = route_pairs(design)
        prerouted = [t for pr in pair_routes for t in pr.tracks]
        fanouts = fan_out(design)                 # BGA dog-bones: fixed wiring in every attempt
        for f in fanouts:
            if f.note and f.note not in report.warnings:
                report.warnings.append(f.note)
            elif f.vias:
                log(f"fanning out {f.ref}: {len(f.vias)} balls to {f.via[0]:g}/{f.via[1]:g} mm vias ({f.pitch:g} mm pitch)")
        fixed = ([t for f in fanouts for t in f.tracks], [v for f in fanouts for v in f.vias])
        with _stage(report, "route" if attempt == 0 else f"route (retry {attempt})"):
            fr = Freerouting.locate()
            report.tool.setdefault("freerouting", fr.describe())
            best, bad, nudged = None, [], 0
            for clean_try in range(2):
                log("routing with Freerouting" if clean_try == 0 else
                    f"the autorouter left {len(bad)} clearance violation(s) ({bad[0]}); routing again")
                # an auto-sized board that can still grow does not wait for Freerouting's last-ditch
                # strategies: if it is not fully routed after a few minutes, a slightly bigger board is
                # the faster way to a finished one
                patience = ROUTE_PATIENCE if attempt < max_attempts - 1 else None
                # Freerouting is deterministic: the second run gets 15 um more clearance, so it routes
                # differently instead of repeating the same near miss
                run, tracks, vias, prerouted = _autoroute(design, out, fr, opt, prerouted, pair_routes, log,
                                                          patience, margin_um=0.1 if clean_try == 0 else 15.0,
                                                          fixed=fixed)
                unrouted = run.unrouted
                # Freerouting's polygon approximations occasionally leave a track a few hundredths of a
                # millimetre too close to a via; check right away and route again rather than ship it
                bad = clearance_violations(design, tracks, vias) if run.ok and not unrouted else []
                if bad:                   # a few micrometres short: move the segment rather than re-route
                    fixed = nudge_apart(design, tracks, vias)
                    if fixed:
                        log(f"moved {fixed} track segment(s) a few micrometres to clear a near miss")
                    nudged += fixed
                    bad = clearance_violations(design, tracks, vias)
                score = (not run.ok, unrouted or 0, len(bad))
                if best is None or score < best[0]:
                    best = (score, run, tracks, vias, prerouted, bad)
                if not bad:
                    break
            _, run, tracks, vias, prerouted, bad = best
            unrouted = run.unrouted
            report.routing = {"ok": run.ok and not unrouted, "unrouted": unrouted, "seconds": run.seconds,
                              "segments": sum(max(len(t.points) - 1, 0) for t in tracks), "vias": len(vias),
                              "track_length_mm": round(track_length(tracks), 1), "router": "freerouting"}
            if clean_try:
                report.routing["clearance_reroutes"] = clean_try
            if nudged:
                report.routing["nudged_segments"] = nudged
            if bad:
                report.warnings.append(f"the autorouter left {len(bad)} clearance violation(s) in two attempts, "
                                       f"e.g. {bad[0]} -- see the DRC report")
            if not run.ok:
                report.routing["log"] = run.log_tail[-10:]
        if report.routing["ok"] or attempt == max_attempts - 1:
            break
        # auto-sized board that did not route: give the router more room and try again (a little
        # more room when only a few connections were left, so the board stays compact)
        grow = 1.06 if unrouted is not None and unrouted <= 4 else 1.12
        design.board.width = float(math.ceil(design.board.width * grow))
        design.board.height = float(math.ceil(design.board.height * grow))
        for c in design.components.values():
            c.placed = False
    report.warnings += pres.notes

    pair_results = []
    if design.diff_pairs and tracks:
        with _stage(report, "length-match"):
            log("matching differential pair lengths")
            pair_results = match_pairs(design, tracks, vias)
            report.diff_pairs = [p.to_dict() for p in pair_results]
            _add_coupling(report, pair_routes)
            if report.routing:
                report.routing["track_length_mm"] = round(track_length(tracks), 1)
            for p in pair_results:
                if not p.ok:
                    report.warnings.append(f"diff pair {p.name}: skew {p.skew:.2f} mm > {p.max_skew:g} mm ({p.note})")
    group_results = []
    if design.length_groups and tracks:
        with _stage(report, "length-groups"):
            log("matching the lengths of " + ", ".join(g.name for g in design.length_groups))
            group_results = match_groups(design, tracks, vias)
            report.length_groups = [g.to_dict() for g in group_results]
            if report.routing:
                report.routing["track_length_mm"] = round(track_length(tracks), 1)
            for g in group_results:
                if not g.ok:
                    report.warnings.append(f"length group {g.name}: skew {g.skew:.2f} mm > {g.max_skew:g} mm ({g.note})")
    if tracks and any(n.current for n in design.nets.values()):
        # a current-carrying net changing layer through one small via: put more beside it where there is room
        added, notes = parallel_vias(design, tracks, vias)
        if added:
            log(f"added {added} via(s) beside the vias of current-carrying nets")
            report.routing.update({"parallel_vias": added, "vias": len(vias),
                                   "track_length_mm": round(track_length(tracks), 1)})
        report.warnings += notes
    # KiCad re-checks the matching: skew rules for every pair the user asked for, and for detected
    # pairs that we managed to match (a detected pair that could not be matched is only a warning)
    write_rules(design, out / f"{design.name}.kicad_dru",
                [dp for dp, res in zip(design.diff_pairs, pair_results or [None] * len(design.diff_pairs))
                 if not dp.auto or (res is not None and res.ok)])

    sch_path = out / f"{design.name}.kicad_sch"
    have_sch = False
    footprint_fields = {}
    nc_nets = {}
    if opt.schematic:
        with _stage(report, "schematic"):
            log("drawing the schematic and running ERC")
            try:
                stats = write_schematic(design, lib, sch_path)
                erc = cli.erc(sch_path)
                have_sch = True
                footprint_fields = stats.get("footprint_fields", {})
                if stats.get("no_connects"):
                    try:
                        nc_nets = cli.no_connect_nets(sch_path)
                    except Exception as exc:
                        report.warnings.append(f"could not export unconnected pin names: {exc}")
                report.erc = {**erc.summary(), "ok": not erc.errors, "symbols": stats["symbols"],
                              "errors_detail": [v.short() for v in erc.errors[:20]],
                              "warnings_detail": [v.short() for v in erc.warnings[:10]]}
            except Exception as e:  # never lose the board because of the schematic
                detail = f"schematic generation or ERC failed: {type(e).__name__}: {e}"
                report.erc = {"ok": False, "errors_detail": [detail]}
                report.warnings.append(detail)

    with _stage(report, "write"):
        writer = BoardWriter(design, kicad_major=major, tracks=tracks, vias=vias, zones=opt.zones,
                             schematic=have_sch, footprint_fields=footprint_fields, nc_nets=nc_nets)
        writer.write(board_path)
        report.warnings += writer.fab_notes()
        from .easyeda import copy_models
        from .models import write_models
        copy_models([c.footprint.name for c in design.components.values() if c.footprint.lib == "LCSC"], out)
        write_models([c.part.model for c in design.components.values() if c.part.model], out)

    with _stage(report, "drc"):
        log("running KiCad DRC (and filling zones)")
        drc = cli.drc(board_path, refill_zones=opt.zones, save_board=opt.zones, schematic_parity=have_sch)
        offsets = kicad_offsets(design, tracks, vias, drc.errors) if (pair_results or group_results) else {}
        if offsets:
            # KiCad measured the lengths a little differently: match again in its terms and re-check
            log("re-matching lengths to KiCad's measurement")
            if pair_results:
                again = match_pairs(design, tracks, vias, offsets)
                for first, second in zip(pair_results, again):
                    second.skew_before = first.skew_before
                    second.meanders += first.meanders
                pair_results = again
                report.diff_pairs = [p.to_dict() for p in pair_results]
                _add_coupling(report, pair_routes)
            if group_results:
                again_g = match_groups(design, tracks, vias, offsets)
                for first, second in zip(group_results, again_g):
                    second.skew_before = first.skew_before
                    second.meanders += first.meanders
                group_results = again_g
                report.length_groups = [g.to_dict() for g in group_results]
            writer = BoardWriter(design, kicad_major=major, tracks=tracks, vias=vias, zones=opt.zones,
                                 schematic=have_sch, footprint_fields=footprint_fields, nc_nets=nc_nets)
            writer.write(board_path)
            drc = cli.drc(board_path, refill_zones=opt.zones, save_board=opt.zones, schematic_parity=have_sch)
        report.drc = {**drc.summary(), "ok": drc.ok,
                      "errors_detail": [v.short() for v in drc.errors[:20]],
                      "unconnected_detail": [v.short() for v in drc.unconnected[:20]],
                      "warnings_detail": [v.short() for v in drc.warnings[:10]],
                      "report": str(board_path.with_name(board_path.stem + "-drc.json").name)}

    outputs: dict[str, str] = {"kicad_pcb": board_path.name, "kicad_pro": f"{design.name}.kicad_pro"}
    if have_sch:
        outputs["kicad_sch"] = sch_path.name
        try:
            cli.sch_export(sch_path, out / f"{design.name}-schematic.pdf")
            outputs["schematic_pdf"] = f"{design.name}-schematic.pdf"
        except RuntimeError as e:
            report.warnings.append(f"schematic PDF export failed: {str(e)[:200]}")
    if opt.fab:
        with _stage(report, "fab"):
            log("exporting Gerbers, drill, BOM and CPL")
            gdir = out / "gerbers"
            cli.gerbers(board_path, gdir, copper=design.copper_layers)
            zip_dir(gdir, out / f"{design.name}-gerbers.zip")
            write_bom(design, out / f"{design.name}-bom.csv")
            outputs.update({"gerbers_zip": f"{design.name}-gerbers.zip", "bom": f"{design.name}-bom.csv"})
            if write_testpoints(design, out / f"{design.name}-testpoints.csv"):    # for a test fixture
                outputs["testpoints"] = f"{design.name}-testpoints.csv"
            if design.fab.assembly:                   # a placement file only where the fab assembles
                write_cpl(design, out / f"{design.name}-cpl.csv")
                outputs["cpl"] = f"{design.name}-cpl.csv"
            else:
                (out / f"{design.name}-cpl.csv").unlink(missing_ok=True)
            if opt.step:    # the assembled board for the enclosure design
                try:
                    _p, problems = cli.step(board_path, out / f"{design.name}.step")
                    outputs["step"] = f"{design.name}.step"
                    if problems:
                        report.warnings.append(f"STEP model: some 3D models are missing from it ({problems[0][:120]})")
                except RuntimeError as e:
                    report.warnings.append(f"STEP export failed: {str(e)[:160]}")
            if opt.case:    # a case to print, measured from the parts' 3D models
                try:
                    from .case import write_case
                    res = write_case(board_path)
                    outputs["case_scad"] = Path(res["scad"]).name
                    report.warnings += [f"case: {n}" for n in res["notes"]]
                except (RuntimeError, ValueError, OSError) as e:
                    report.warnings.append(f"case failed: {str(e)[:160]}")
            try:            # assembly drawing(s): which part goes where, for the parts you solder yourself
                cli.assembly_pdf(board_path, out / f"{design.name}-assembly.pdf")
                outputs["assembly_pdf"] = f"{design.name}-assembly.pdf"
                if any(c.bottom for c in design.components.values()):
                    cli.assembly_pdf(board_path, out / f"{design.name}-assembly-bottom.pdf", bottom=True)
                    outputs["assembly_bottom_pdf"] = f"{design.name}-assembly-bottom.pdf"
            except RuntimeError as e:
                report.warnings.append(f"assembly drawing failed: {str(e)[:160]}")
    if opt.render:
        with _stage(report, "render"):
            log("rendering previews")
            for side, rot, fname in (("top", None, "top"), ("bottom", None, "bottom"),
                                     ("top", "-35,0,30", "iso")):
                p = out / f"{design.name}-{fname}.png"
                try:
                    # long boards (keyboards, LED bars) look tiny in the 3-D view at the usual zoom
                    aspect = max(design.board.width, design.board.height) / min(design.board.width,
                                                                                 design.board.height)
                    zoom = 0.9 if fname != "iso" else (0.85 if aspect < 1.8 else min(1.35, 0.85 * aspect / 1.6))
                    cli.render(board_path, p, side=side, rotate=rot, quality=opt.render_quality,
                               width=1600, height=1200, zoom=zoom)
                    outputs[f"render_{fname}"] = p.name
                except RuntimeError as e:
                    report.warnings.append(f"render {fname} failed: {str(e)[:200]}")

    lines, skipped = assembly_lines(design)
    report.parts = {
        "count": len([c for c in design.components.values() if c.part.kind not in ("mechanical", "testpoint")]),
        "assembled_lines": len(lines),
        "jlc_basic": sum(1 for ln in lines if ln.jlc == "basic"),
        "jlc_extended": sum(1 for ln in lines if ln.jlc == "extended"),
        "jlc_unknown": sum(1 for ln in lines if ln.jlc not in ("basic", "extended")),
        "not_assembled": [f"{r}: {why}" for r, why in skipped],
        "placement": {c.ref: {"x": c.x, "y": c.y, "rot": c.rot} for c in sorted(design.components.values(),
                                                                              key=lambda c: c.ref)},
    }
    report.outputs = outputs
    report.ok = bool(drc.ok and (not opt.route or report.routing.get("ok"))
                     and (not opt.schematic or report.erc.get("ok")))
    report.advice = advise(design, drc, unrouted)
    by_note: dict[tuple[str, str], list[str]] = {}
    for c in design.components.values():
        if c.part.notes:
            by_note.setdefault((c.part.value, c.part.notes), []).append(c.ref)
    report.warnings += [f"design note: {ref_ranges(refs)} ({value}): {text}" for (value, text), refs in by_note.items()]
    if opt.fab and design.board.fab == "jlcpcb" and report.parts["jlc_basic"] + report.parts["jlc_extended"]:
        report.advice.append("Before ordering assembly, check part rotations in JLCPCB's placement preview.")
    elif opt.fab and design.fab.assembly and design.board.fab != "jlcpcb":
        report.advice.append(f"Before ordering assembly, check part rotations in {design.fab.name}'s placement preview "
                             f"(the CPL carries KiCad's angles).")
    if opt.fab and design.board.fab == "jlcpcb" and (under := bottom_assembly(design)):
        report.advice.append(f"{ref_ranges(under)} {TWO_SIDED_NOTE}.")
    if opt.review:
        with _stage(report, "review"):
            log("writing the production review checklist")
            _write_review(design, report, out, board_path, sch_path if have_sch else None, tracks, vias, scope)
    (out / "report.json").write_text(report.to_json() + "\n", encoding="utf-8")
    (out / "report.md").write_text(render_markdown(report), encoding="utf-8")
    return report


def _spec_hash(spec, board_overrides: dict | None = None) -> str:
    """Hash of the spec's content (not its formatting or comments): which spec a build came from."""
    import hashlib

    from .spec import load_spec_dict
    try:
        data, _ = load_spec_dict(spec)
        if board_overrides:
            data = dict(data)
            board = data.get("board") if isinstance(data.get("board"), dict) else {}
            data["board"] = {**board, **board_overrides}
        return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:16]
    except Exception:  # noqa: BLE001 -- the build reports spec problems itself
        return ""


def _write_review(design: Design, report: BuildReport, out: Path, board_path: Path, sch_path: Path | None,
                  tracks: list, vias: list, scope, extra: list | None = None) -> None:
    """<name>-review.md / -review.html (the checklist), -polarity.svg, -bringup.md. Ticks of an earlier
    review survive when the board did not change (same fingerprint)."""
    from .checklist import (
        board_fingerprint,
        board_fingerprints,
        build_sheet,
        parse_ticks,
        polarity_marks,
        render_bringup_md,
        render_review_md,
    )
    from .preview import board_svg
    from .reviewpage import render_review_html
    from .signoff import order_file_problems, read_signoff, signoff_line
    name = design.name
    svg = board_svg(design, rats=set(), marks=polarity_marks(design), title=f"{name}: pin 1, cathodes, plus")
    (out / f"{name}-polarity.svg").write_text(svg, encoding="utf-8")
    report.outputs["polarity_svg"] = f"{name}-polarity.svg"
    fp = board_fingerprint([board_path] + ([sch_path] if sch_path else []))
    same = board_fingerprints([board_path] + ([sch_path] if sch_path else []))   # incl. the 0.5/0.6 form
    rep = asdict(report)
    sheet = build_sheet(design, tracks, vias, report=rep, scope=scope, extra=extra)
    sheet.fingerprint = fp
    md_path = out / f"{name}-review.md"
    ticks: dict[str, bool] = {}
    if md_path.is_file():
        old_fp, old_ticks = parse_ticks(md_path.read_text(encoding="utf-8"))
        if old_fp in same:
            ticks = old_ticks
        elif old_fp and any(old_ticks.values()):
            report.warnings.append(f"the board changed since the last review (fingerprint {old_fp} -> {fp}): "
                                   f"its checklist starts again")
    md = render_review_md(sheet, __version__, ticks, report.outputs)
    signed = read_signoff(out, name)
    if signed and signed.get("fingerprint") in same:
        problems = order_file_problems(out, report.outputs, signed)
        if problems:
            report.warnings.append(f"review: {problems[0]} -- review the exports and sign off again")
            signed = None
        else:
            md = md.replace("_Not signed off yet._", signoff_line(signed))
    elif signed:
        report.warnings.append(f"{name}-signoff.json is for an earlier board (fingerprint {signed.get('fingerprint')}): "
                               f"review and sign off again before ordering")
        signed = None
    md_path.write_text(md, encoding="utf-8")
    (out / f"{name}-review.html").write_text(render_review_html(sheet, md, __version__, rep, svg, ticks),
                                             encoding="utf-8")
    (out / f"{name}-bringup.md").write_text(render_bringup_md(sheet), encoding="utf-8")
    report.outputs.update({"review_html": f"{name}-review.html", "review": f"{name}-review.md",
                           "bringup": f"{name}-bringup.md"})
    report.review = {"fingerprint": fp, "items": len(sheet.items), **sheet.counts(),
                     "ticked": sum(1 for i in sheet.items if ticks.get(i.id)),
                     "signed_off": ({"by": signed.get("signed_by"), "at": signed.get("signed_at")} if signed else None)}


def _stackup_note(layers: int, pairs: bool) -> str:
    from .board import STACKUPS
    if layers not in STACKUPS:
        return ""
    return f", stackup {STACKUPS[layers][0]}" + (" — add impedance control for the diff pairs" if pairs else "")


def render_markdown(r: BuildReport) -> str:
    status = "✅ requested checks passed" if r.ok else "⚠️ needs attention"
    b = r.board
    lines = [f"# {r.name} — {status}", ""]
    if "render_iso" in r.outputs:
        lines += [f"![{r.name}]({r.outputs['render_iso']})", ""]
    lines += [
        f"- Board: {round(b.get('width_mm'), 2):g} × {round(b.get('height_mm'), 2):g} mm, {b.get('layers', 2)} layers, "
        f"{b.get('thickness_mm'):g} mm",
        f"- Parts: {r.parts.get('count')} ({r.parts.get('jlc_basic')} basic / {r.parts.get('jlc_extended')} extended "
        f"JLCPCB lines)",
    ]
    if r.routing:
        lines.append(f"- Routing: {'complete' if r.routing.get('ok') else 'INCOMPLETE'} — "
                     f"{r.routing.get('track_length_mm')} mm of track, {r.routing.get('vias')} vias, "
                     f"{r.routing.get('seconds')} s")
    d = r.drc
    lines.append(f"- DRC: {d.get('errors')} errors, {d.get('unconnected')} unconnected, {d.get('warnings')} warnings")
    if "errors" in r.erc:
        count = r.erc.get("warnings", 0)
        lines.append(f"- Schematic ERC: {r.erc['errors']} errors, {count} warning{'' if count == 1 else 's'}")
    else:
        lines.append("- Schematic ERC: no result")
    lines += [f"- {e}" for e in r.erc.get("errors_detail", []) + r.erc.get("warnings_detail", [])]
    for p in r.diff_pairs:
        imp = (f"≈{p['estimated_ohm']:g} Ω (target {p['target_ohm']:g} Ω)" if p.get("impedance_controlled")
               else "impedance not controlled (2-layer)")
        lines.append(f"- Diff pair {p['name']} ({'/'.join(p['nets'])}): {p['width_mm']:g}/{p['gap_mm']:g} mm, {imp}; "
                     f"lengths {p['length_mm'][0]:g}/{p['length_mm'][1]:g} mm, skew {p['skew_mm']:g} mm"
                     f"{' after ' + str(p['meanders']) + ' serpentine bump(s)' if p['meanders'] else ''}")
    for g in r.length_groups:
        lens = list(g["length_mm"].values())
        lines.append(f"- Length group {g['name']} ({len(g['nets'])} nets): {min(lens):g}-{max(lens):g} mm, skew "
                     f"{g['skew_mm']:g} mm (max {g['max_skew_mm']:g})"
                     f"{' after ' + str(g['meanders']) + ' serpentine bump(s)' if g['meanders'] else ''}")
    if r.scope or r.review:
        lines += ["", "## Production review", ""]
        if r.scope:
            lines.append(f"- Scope: {r.scope.get('summary')}")
            for f in r.scope.get("flags", []):
                lines.append(f"  - {'⛔' if f['level'] == 'out' else '⚠️'} **{f['title']}**: {f['detail']}")
        rv, files = r.review, r.outputs
        if rv:
            lines.append(f"- Checklist for the engineer who signs it off: `{files.get('review_html')}` (or "
                         f"`{files.get('review')}`) — {rv['items']} items, {rv.get('warn', 0)} need attention, "
                         f"{rv.get('check', 0)} to check, {rv.get('ok', 0)} passed; board fingerprint `{rv['fingerprint']}`")
            so = rv.get("signed_off")
            lines.append(f"- Signed off by {so['by']} on {so['at']}" if so else
                         f"- Not signed off yet: tick every item, then run `pcbsmith signoff {r.out_dir} --by \"Your Name\"`")
        if files.get("bringup"):
            lines.append(f"- Bring-up plan for the first boards: `{files['bringup']}`")
        if files.get("step"):
            lines.append(f"- 3D model for the enclosure: `{files['step']}`")
    lines += ["", "## Files", ""]
    for k, v in r.outputs.items():
        lines.append(f"- `{v}` ({k})")
    if r.drc.get("errors_detail") or r.drc.get("unconnected_detail"):
        lines += ["", "## DRC problems", ""] + [f"- {x}" for x in r.drc["errors_detail"] + r.drc["unconnected_detail"]]
    if r.advice:
        lines += ["", "## Next steps", ""] + [f"- {x}" for x in r.advice]
    if r.warnings:
        lines += ["", "## Warnings", ""] + [f"- {x}" for x in r.warnings]
    from .fabs import get_fab
    fab = get_fab(b.get("fab", "jlcpcb"), b.get("layers", 2))
    if r.parts.get("not_assembled") and fab.key == "jlcpcb":
        lines += ["", "## Not assembled by JLCPCB", ""] + [f"- {x}" for x in r.parts["not_assembled"]]
    fields = {"zip": r.outputs.get("gerbers_zip", "gerbers.zip"), "bom": r.outputs.get("bom", "bom.csv"),
              "cpl": r.outputs.get("cpl", "cpl.csv"), "layers": b.get("layers", 2), "color": b.get("color", "green"),
              "stackup": _stackup_note(b.get("layers", 2), bool(r.diff_pairs)) if fab.key == "jlcpcb" else ""}
    lines += ["", f"## Ordering from {fab.name}", "",
              "Automated checks (DRC, ERC, routing completeness) do not prove the circuit is right: work through the "
              "production review above and sign it off before ordering, and order a prototype batch first (5 boards, "
              "2 of them assembled).", ""]
    steps = [step.format(**fields) for step in fab.order]
    if b.get("order_number") and fab.key == "jlcpcb":
        steps.insert(1, f"Under *Mark on PCB* pick *Order Number (Specify Position)*: the number goes over "
                        f"`JLCJLCJLCJLC` on the {b['order_number']} silkscreen.")
    lines += [f"{i}. {step}" for i, step in enumerate(steps, 1)]
    if fab.key != "jlcpcb" and b.get("layers", 2) > 2:
        lines.append(f"{len(steps) + 1}. The impedance figures assume JLCPCB's stackup: ask {fab.name} for theirs "
                     f"before relying on them.")
    lines.append("")
    return "\n".join(lines)
