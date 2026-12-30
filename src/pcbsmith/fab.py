"""Fabrication outputs: the BOM and placement (CPL) files in the chosen fab's format, and the Gerber zip."""

from __future__ import annotations

import csv
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .spec import Component, Design

__all__ = ["write_bom", "write_cpl", "zip_dir", "jlc_rotation", "AssemblyLine", "assembly_lines", "bom_lines"]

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


def jlc_rotation(c: Component) -> float:
    name = c.footprint.name
    corr = 0.0
    for pat, off in JLC_ROTATION_CORRECTIONS:
        if re.search(pat, name):
            corr = off
            break
    # bottom-side parts: KiCad's orientation is mirrored about the y axis (same rule as kicad-jlcpcb-tools)
    rot = (180 - c.rot) if c.bottom else c.rot
    return (rot + corr) % 360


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
        if c.part.kind == "mechanical":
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


def bom_lines(design: Design) -> list[tuple[list[str], Component]]:
    """Every part to fit (not mechanical, not dnp), grouped by value, footprint and part number --
    for fabs that source parts themselves, so parts without an LCSC number are listed too."""
    groups: dict[tuple, tuple[list[str], Component]] = {}
    for c in sorted(design.components.values(), key=lambda c: _natural(c.ref)):
        if c.part.kind == "mechanical" or c.part.dnp:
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
            w.writerow([c.ref, f"{c.x:.4f}mm", f"{H - c.y:.4f}mm", "Bottom" if c.bottom else "Top", f"{rot:g}"])
    return path


def zip_dir(src: Path, dest: Path) -> Path:
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(src.iterdir()):
            if p.is_file():
                z.write(p, arcname=p.name)
    return dest
