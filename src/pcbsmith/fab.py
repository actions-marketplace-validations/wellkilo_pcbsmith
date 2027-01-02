"""Fabrication outputs: the BOM and placement (CPL) files in the chosen fab's format, and the Gerber zip."""

from __future__ import annotations

import csv
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .geometry import to_board
from .spec import Component, Design

__all__ = ["write_bom", "write_cpl", "zip_dir", "jlc_rotation", "jlc_angle", "AssemblyLine", "assembly_lines",
           "bom_lines", "board_lines", "write_board_bom", "write_board_cpl", "write_testpoints",
           "write_board_testpoints"]

# Rotation corrections between KiCad library orientation and JLCPCB's part library, from the
# community database used by JLCKicadTools / kicad-jlcpcb-tools. Always confirm in JLCPCB's
# placement preview before ordering.
JLC_ROTATION_CORRECTIONS: list[tuple[str, float]] = [
    (r"^SOT-223", 180),
    (r"^SOT-23", 180),
    (r"^SOT-353", 180),
    (r"^QFN-", 270),
    (r"^LQFP-", 270),
    (r"^TQFP-", 270),
    (r"^SOP-(?!18_)", 270),
    (r"^TSSOP-", 270),
    (r"^DFN-", 270),
    (r"^SOIC-", 270),
]


def jlc_angle(footprint_name: str, rot: float, bottom: bool) -> float:
    """The rotation JLCPCB's placement expects for a footprint at KiCad angle ``rot``."""
    corr = 0.0
    for pat, off in JLC_ROTATION_CORRECTIONS:
        if re.search(pat, footprint_name):
            corr = off
            break
    # bottom-side parts: KiCad's orientation is mirrored about the y axis (same rule as kicad-jlcpcb-tools)
    r = (180 - rot) if bottom else rot
    return (r + corr) % 360


def _centroid(lib_id: str, x: float, y: float, rot: float, bottom: bool, fab: str) -> tuple[float, float]:
    # The KiCad C3 origin is the centre of the castellation rows. The module
    # body (including antenna) spans -13.1 .. +6.9 mm in local Y.
    if fab == "jlcpcb" and lib_id == "RF_Module:ESP32-C3-WROOM-02":
        return to_board(0, -3.1, x, y, rot, bottom)
    return x, y


def jlc_rotation(c: Component) -> float:
    return jlc_angle(c.footprint.name, c.rot, c.bottom)


@dataclass
class AssemblyLine:
    refs: list[str]
    value: str
    footprint: str
    lcsc: str
    jlc: str | None


def _natural(ref: str):
    m = re.match(r"([A-Za-z]+)(\d+)", ref)
    return (m.group(1), int(m.group(2))) if m else (ref, 0)


def assembly_lines(design: Design) -> tuple[list[AssemblyLine], list[tuple[str, str]]]:
    """Grouped BOM lines for JLCPCB assembly, plus (ref, reason) for parts left out."""
    groups: dict[tuple[str, str, str], AssemblyLine] = {}
    skipped: list[tuple[str, str]] = []
    for c in sorted(design.components.values(), key=lambda c: _natural(c.ref)):
        if c.part.kind in ("mechanical", "testpoint"):         # nothing to buy or fit
            continue
        if c.part.dnp:
            skipped.append((c.ref, "marked dnp (hand-soldered / not assembled)"))
            continue
        if not c.part.lcsc:
            skipped.append((c.ref, "no LCSC part number"))
            continue
        key = (c.part.lcsc, c.value, c.footprint.name)
        if key not in groups:
            groups[key] = AssemblyLine([], c.value, c.footprint.name, c.part.lcsc, c.part.jlc)
        groups[key].refs.append(c.ref)
    return list(groups.values()), skipped


def bottom_assembly(design: Design) -> list[str]:
    """Parts the fab would place on the bottom when there are parts to place on top as well -- a second
    assembly side, which JLCPCB only does with its Standard PCBA service (one stencil and setup per side)."""
    lines, _ = assembly_lines(design)
    refs = [r for ln in lines for r in ln.refs]
    smd = [design.components[r] for r in refs if not design.components[r].both_sides]
    bottom = sorted((c.ref for c in smd if c.bottom), key=_natural)
    return bottom if bottom and any(not c.bottom for c in smd) else []


TWO_SIDED_NOTE = ("on the bottom while other parts are on top: JLCPCB places both sides only with Standard PCBA (a "
                  "stencil and setup per side, several times the Economic one-side price) -- put them on top if "
                  "they fit, or mark them `dnp` to fit by hand")


def bom_lines(design: Design) -> list[tuple[list[str], Component]]:
    """Every part to fit (not mechanical, not dnp), grouped by value, footprint and part number --
    for fabs that source parts themselves, so parts without an LCSC number are listed too."""
    groups: dict[tuple, tuple[list[str], Component]] = {}
    for c in sorted(design.components.values(), key=lambda c: _natural(c.ref)):
        if c.part.kind in ("mechanical", "testpoint") or c.part.dnp:
            continue
        key = (c.value, c.footprint.name, c.part.lcsc or "")
        groups.setdefault(key, ([], c))[0].append(c.ref)
    return list(groups.values())


def _mpn(c: Component) -> str:
    """A manufacturer part number where pcbsmith has one (imported LCSC parts, ICs named by part)."""
    if getattr(c.part, "mpn", None):
        return c.part.mpn
    return c.value if c.part.kind not in ("resistor", "capacitor", "led", "connector") and c.value else ""


def write_bom(design: Design, path: Path) -> Path:
    fab = design.board.fab
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if fab == "jlcpcb":
            lines, _ = assembly_lines(design)
            w.writerow(["Comment", "Designator", "Footprint", "LCSC Part #"])
            for ln in lines:
                w.writerow([ln.value, ",".join(ln.refs), ln.footprint, ln.lcsc])
        else:       # PCBWay's BOM template columns; AISLER and hand assembly read the same
            w.writerow(["Item #", "Designator", "Qty", "Manufacturer", "Mfg Part #", "Description / Value",
                        "Package/Footprint", "Type", "LCSC Part #"])
            for i, (refs, c) in enumerate(bom_lines(design), 1):
                tht = any(p.kind == "thru_hole" for p in c.footprint.pads)
                w.writerow([i, ",".join(refs), len(refs), getattr(c.part, "manufacturer", "") or "", _mpn(c),
                            c.value, c.footprint.name, "THT" if tht else "SMD", c.part.lcsc or ""])
    return path


def write_cpl(design: Design, path: Path) -> Path:
    fab = design.board.fab
    if fab == "jlcpcb":
        lines, _ = assembly_lines(design)
        refs = {r for ln in lines for r in ln.refs}
    else:
        refs = {r for refs_, _c in bom_lines(design) for r in refs_}
    H = design.board.height
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        for c in sorted(design.components.values(), key=lambda c: _natural(c.ref)):
            if c.ref not in refs:
                continue
            # origin = bottom-left board corner (the drill/place origin used for the Gerbers), +y up;
            # JLCPCB gets its library's rotation offsets, other fabs KiCad's own angle
            rot = jlc_rotation(c) if fab == "jlcpcb" else (((180 - c.rot) if c.bottom else c.rot) % 360)
            x, y = _centroid(c.footprint.lib_id, c.x, c.y, c.rot, c.bottom, fab)
            w.writerow([c.ref, f"{x:.4f}mm", f"{H - y:.4f}mm", "Bottom" if c.bottom else "Top", f"{rot:g}"])
    return path


def board_lines(parts, fab: str = "jlcpcb") -> tuple[list[tuple[list[str], object]], list[tuple[str, str]]]:
    """BOM lines from the footprints of a KiCad board (kicadboard.BoardPart): grouped by value, footprint
    and LCSC number; JLCPCB lines need an LCSC number. Returns (lines, [(ref, why left out)])."""
    groups: dict[tuple, tuple[list[str], object]] = {}
    skipped = []
    for p in sorted(parts, key=lambda p: _natural(p.ref)):
        if p.exclude_bom or p.ref.startswith("#") or p.footprint_name.startswith("MountingHole"):
            continue
        if p.dnp:
            skipped.append((p.ref, "marked dnp (not fitted)"))
            continue
        if fab == "jlcpcb" and not p.lcsc:
            skipped.append((p.ref, "no LCSC part number"))
            continue
        key = (p.value, p.footprint_name, p.lcsc)
        groups.setdefault(key, ([], p))[0].append(p.ref)
    return list(groups.values()), skipped


def write_board_bom(parts, fab: str, path: Path) -> Path:
    """The BOM of an edited KiCad board, in the fab's format (see write_bom)."""
    lines, _ = board_lines(parts, fab)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if fab == "jlcpcb":
            w.writerow(["Comment", "Designator", "Footprint", "LCSC Part #"])
            for refs, p in lines:
                w.writerow([p.value, ",".join(refs), p.footprint_name, p.lcsc])
        else:
            w.writerow(["Item #", "Designator", "Qty", "Manufacturer", "Mfg Part #", "Description / Value",
                        "Package/Footprint", "Type", "LCSC Part #"])
            for i, (refs, p) in enumerate(lines, 1):
                w.writerow([i, ",".join(refs), len(refs), "", "", p.value, p.footprint_name,
                            "THT" if p.through_hole else "SMD", p.lcsc])
    return path


def write_board_cpl(parts, fab: str, origin: tuple[float, float], path: Path) -> Path:
    """The placement file of an edited KiCad board: positions from the drill/place ``origin`` (+y up),
    JLCPCB's rotation corrections or KiCad's angle -- the same rules as write_cpl."""
    lines, _ = board_lines(parts, fab)
    refs = {r for rs, _p in lines for r in rs}
    ox, oy = origin
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        for p in sorted(parts, key=lambda p: _natural(p.ref)):
            if p.ref not in refs or p.exclude_pos:
                continue
            rot = jlc_angle(p.footprint_name, p.rot, p.bottom) if fab == "jlcpcb" else \
                (((180 - p.rot) if p.bottom else p.rot) % 360)
            x, y = _centroid(p.lib_id, p.x, p.y, p.rot, p.bottom, fab)
            w.writerow([p.ref, f"{x - ox:.4f}mm", f"{oy - y:.4f}mm", "Bottom" if p.bottom else "Top", f"{rot:g}"])
    return path


def _tp_rows(items, origin: tuple[float, float]) -> list[list[str]]:
    ox, oy = origin
    return [[ref, net, f"{x - ox:.4f}", f"{oy - y:.4f}", "Bottom" if bottom else "Top", f"{dia:g}"]
            for ref, net, x, y, bottom, dia in sorted(items, key=lambda t: _natural(t[0]))]


def write_testpoints(design: Design, path: Path) -> Path | None:
    """Test pads (`test_points:`) for a probe or pogo-pin fixture: net and position in mm from the
    drill/place origin (bottom-left corner, +y up -- the placement file's frame), side, pad diameter."""
    items = []
    for c in design.components.values():
        if c.part.kind != "testpoint" or not c.placed:
            continue
        pad = next((p for p in c.footprint.pads if p.is_copper), None)
        items.append((c.ref, design.net_of(c.ref, "1") or c.value, c.x, c.y, c.bottom, pad.w if pad else 0.0))
    return _write_tp(items, (0.0, design.board.height), path)


def write_board_testpoints(parts, origin: tuple[float, float], path: Path) -> Path | None:
    """The same from the footprints of a KiCad board (`pcbsmith fab`)."""
    items = [(p.ref, next(iter(p.pads.values()), p.value), p.x, p.y, p.bottom,
              float(m.group(1)) if (m := re.search(r"D(\d+(?:\.\d+)?)mm", p.footprint_name)) else 0.0)
             for p in parts if p.footprint_name.startswith("TestPoint")]
    return _write_tp(items, origin, path)


def _write_tp(items, origin, path: Path) -> Path | None:
    if not items:
        path.unlink(missing_ok=True)
        return None
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Ref", "Net", "X (mm)", "Y (mm)", "Side", "Pad (mm)"])
        w.writerows(_tp_rows(items, origin))
    return path


def zip_dir(src: Path, dest: Path) -> Path:
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(src.iterdir()):
            if p.is_file():
                z.write(p, arcname=p.name)
    return dest
