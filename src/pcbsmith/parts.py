"""Curated part library + resolution of design entries into concrete parts."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from importlib import resources
from typing import Any

import yaml

from .kicadlib import KiCadLibrary, LibraryNotFound
from .units import ValueError_, canonical_value

__all__ = ["ResolvedPart", "PartLibrary", "PartError"]


class PartError(ValueError):
    pass


def _as_list(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, (list, tuple)):
        return [str(x) for x in v]
    return [str(v)]


@dataclass
class ResolvedPart:
    key: str                         # curated key, or "kicad" for direct KiCad parts
    kind: str
    prefix: str
    footprint_id: str
    value: str
    lcsc: str | None = None
    jlc: str | None = None           # "basic" | "extended" | None (unknown)
    pins: dict[str, list[str]] = field(default_factory=dict)
    ambiguous: dict[str, list[str]] = field(default_factory=dict)
    required: list[str] = field(default_factory=list)
    description: str = ""
    notes: str = ""
    symbol_id: str | None = None
    facing: str | None = None
    dnp: bool = False
    warnings: list[str] = field(default_factory=list)
    anchor: str | None = None        # "center": `at:` is the courtyard centre (key switches), not the origin
    model: str | None = None         # pcbsmith stand-in 3-D model (models.py) instead of the library one


class PartLibrary:
    def __init__(self, entries: dict[str, dict] | None = None):
        if entries is None:
            text = resources.files("pcbsmith").joinpath("data/parts.yaml").read_text(encoding="utf-8")
            entries = yaml.safe_load(text) or {}
        self.entries: dict[str, dict] = {str(k).lower(): v for k, v in entries.items()}

    # ------------------------------------------------------------------ lookup
    def keys(self) -> list[str]:
        return sorted(self.entries)

    def get(self, key: str) -> dict:
        k = str(key).strip().lower().replace("_", "-")
        if k in self.entries:
            return self.entries[k]
        k2 = k.replace("-", "")
        for name in self.entries:
            if name.replace("-", "") == k2:
                return self.entries[name]
        hint = difflib.get_close_matches(k, self.keys(), n=5, cutoff=0.4)
        raise PartError(f"unknown part {key!r}" + (f"; did you mean: {', '.join(hint)}" if hint else "") +
                        ". Run `pcbsmith parts list` for curated parts, or use `symbol:`/`footprint:` "
                        "to pick any KiCad library part.")

    def search(self, query: str) -> list[tuple[str, dict]]:
        terms = [t.lower() for t in query.split()]
        out = []
        for key, e in sorted(self.entries.items()):
            hay = " ".join([key, str(e.get("description", "")), str(e.get("value", "")), str(e.get("kind", "")),
                            str(e.get("lcsc", ""))]).lower()
            if "values" in str(e) or "colors" in e:
                hay += " " + yaml.safe_dump(e.get("packages", e.get("colors", {}))).lower()
            hay += " " + re.sub(r"(\d)\s+([a-zµ])", r"\1\2", hay)   # "3.3 v" also matches "3.3v"
            if all(t in hay for t in terms):
                out.append((key, e))
        return out

    # ------------------------------------------------------------------ resolve
    def resolve(self, ref: str, entry: dict[str, Any], kicad: KiCadLibrary) -> ResolvedPart:
        if entry.get("part"):
            rp = self._resolve_curated(ref, entry)
        elif entry.get("symbol") or entry.get("footprint"):
            rp = self._resolve_kicad(ref, entry, kicad)
        elif entry.get("lcsc"):
            rp = self._resolve_lcsc(ref, entry)
        else:
            raise PartError(f"{ref}: give `part:` (curated library), `symbol:`/`footprint:` (KiCad library) "
                            f"or just `lcsc: C2040` (any LCSC part, imported automatically)")

        # user overrides
        if entry.get("lcsc") and rp.key != "lcsc":
            rp.lcsc = str(entry["lcsc"]).strip().upper()
            if not rp.lcsc.startswith("C") or not rp.lcsc[1:].isdigit():
                raise PartError(f"{ref}: lcsc must look like 'C25804', got {entry['lcsc']!r}")
            if entry.get("part"):
                rp.jlc = None  # unknown for a user-chosen number
        if entry.get("footprint") and entry.get("part"):
            rp.footprint_id = str(entry["footprint"])
        if "dnp" in entry:
            rp.dnp = bool(entry["dnp"])

        # attach symbol pins and validate against the footprint
        try:
            fp = kicad.footprint(rp.footprint_id)
        except (LibraryNotFound, ValueError) as e:
            raise PartError(f"{ref}: {e}") from None
        pads = set(fp.pad_numbers())
        if rp.symbol_id:
            try:
                sym = kicad.symbol(rp.symbol_id)
            except LibraryNotFound as e:
                raise PartError(f"{ref}: {e}") from None
            spins = sym.pin_map()
            for name, nums in spins.items():
                rp.pins.setdefault(name, nums)
            for name, aliases in sym.ambiguous_names().items():
                if name not in rp.pins:
                    rp.ambiguous[name] = aliases
            if not rp.description:
                rp.description = sym.properties.get("Description", "")
        for p in pads:
            rp.pins.setdefault(p, [p])
        for name, nums in list(rp.pins.items()):
            missing = [n for n in nums if n not in pads]
            if missing:
                if all(n not in pads for n in nums):
                    del rp.pins[name]
                    rp.warnings.append(f"{ref}: pin {name!r} maps to pad(s) {missing} that footprint "
                                       f"{rp.footprint_id} does not have; pin ignored")
                else:
                    rp.pins[name] = [n for n in nums if n in pads]
        return rp

    def _resolve_curated(self, ref: str, entry: dict[str, Any]) -> ResolvedPart:
        key = str(entry["part"])
        e = self.get(key)
        kind = e.get("kind", "part")
        rp = ResolvedPart(
            key=key.lower(), kind=kind, prefix=e.get("prefix", "U"), footprint_id=str(e.get("footprint", "")),
            value=str(e.get("value", key)), lcsc=e.get("lcsc"), jlc=e.get("jlc"),
            pins={str(k): _as_list(v) for k, v in (e.get("pins") or {}).items()},
            required=_as_list(e.get("required")), description=e.get("description", ""),
            notes=str(e.get("notes", "") or "").strip(), symbol_id=e.get("symbol"), facing=e.get("facing"),
            dnp=bool(e.get("dnp", False)), anchor=e.get("anchor"), model=e.get("model"),
        )
        if kind in ("resistor", "capacitor"):
            if entry.get("value") is None:
                raise PartError(f"{ref}: {kind} needs a `value:` (e.g. {'10k' if kind == 'resistor' else '100nF'})")
            try:
                val = canonical_value(kind, entry["value"])
            except ValueError_ as err:
                raise PartError(f"{ref}: {err}") from None
            pkgs: dict = e["packages"]
            pkg = str(entry.get("package") or (e.get("prefer_package") or {}).get(val) or e.get("default_package"))
            if pkg not in pkgs:
                raise PartError(f"{ref}: package {pkg!r} not available for {kind}; choose from {sorted(pkgs)}")
            table = pkgs[pkg].get("values", {})
            lcsc = table.get(val)
            if lcsc is None and not entry.get("package"):
                for other, data in pkgs.items():
                    if val in data.get("values", {}):
                        pkg, lcsc = other, data["values"][val]
                        break
            jlc = pkgs[pkg].get("jlc")
            if isinstance(lcsc, dict):          # per-value override: {lcsc: C25190, jlc: extended}
                jlc = lcsc.get("jlc", jlc)
                lcsc = lcsc.get("lcsc")
            rp.footprint_id = pkgs[pkg]["footprint"]
            rp.value = val
            rp.lcsc = lcsc
            rp.jlc = jlc if lcsc else None
            if lcsc is None and not entry.get("lcsc"):
                near = sorted(table)
                rp.warnings.append(f"{ref}: no curated JLCPCB part for {kind} {val} ({pkg}); it will be left out "
                                   f"of the assembly BOM unless you add `lcsc: Cxxxx`. Stocked values: {', '.join(near)}")
        elif kind == "led" and "colors" in e:
            colors = e["colors"]
            color = str(entry.get("color") or e.get("default_color", "red")).lower()
            if color not in colors:
                raise PartError(f"{ref}: LED color {color!r} not in curated library; choose from {sorted(colors)} "
                                f"or give `footprint:` and `lcsc:` explicitly")
            c = colors[color]
            rp.footprint_id, rp.lcsc, rp.jlc = c["footprint"], c.get("lcsc"), c.get("jlc")
            rp.value = str(entry.get("value") or c.get("value") or f"LED {color}")
        elif e.get("footprint_pattern"):
            count = entry.get("count", entry.get("pins_count"))
            if count is None:
                raise PartError(f"{ref}: {key} needs `count:` (number of pins)")
            lo, hi = e.get("count_range", [1, 40])
            try:
                rows, count = int(entry.get("rows", 1)), int(count)
            except (TypeError, ValueError):
                raise PartError(f"{ref}: `count:` (pins) and `rows:` (1 or 2) are whole numbers") from None
            if rows not in (1, 2):
                raise PartError(f"{ref}: rows must be 1 or 2")
            per_row = count // rows if rows == 2 else count
            if rows == 2 and count % 2:
                raise PartError(f"{ref}: a 2-row header needs an even pin count")
            if not lo <= per_row <= hi:
                raise PartError(f"{ref}: count must be between {lo} and {hi} per row")
            rp.footprint_id = e["footprint_pattern"].format(rows=rows, count=per_row)
            rp.value = str(entry.get("value") or f"{rows}x{per_row:02d}")
        if entry.get("value") is not None and kind not in ("resistor", "capacitor"):
            rp.value = str(entry["value"])
        if not rp.footprint_id:
            raise PartError(f"{ref}: curated part {key!r} has no footprint")
        return rp

    def _resolve_lcsc(self, ref: str, entry: dict[str, Any]) -> ResolvedPart:
        from .easyeda import ImportError_, import_lcsc
        try:
            imp = import_lcsc(str(entry["lcsc"]))
        except ImportError_ as e:
            raise PartError(f"{ref}: {e}") from None
        letters = "".join(ch for ch in ref if ch.isalpha()) or imp.prefix
        return ResolvedPart(key="lcsc", kind="part", prefix=letters, footprint_id=imp.footprint,
                            value=str(entry.get("value") or imp.value), lcsc=imp.lcsc, jlc=imp.jlc,
                            pins={k: list(v) for k, v in imp.pins.items()}, ambiguous=dict(imp.ambiguous),
                            required=_as_list(entry.get("required")),
                            description=f"{imp.description} [{imp.package}]".strip(),
                            facing=entry.get("facing"), dnp=bool(entry.get("dnp", False)))

    def _resolve_kicad(self, ref: str, entry: dict[str, Any], kicad: KiCadLibrary) -> ResolvedPart:
        symbol_id = entry.get("symbol")
        footprint_id = entry.get("footprint")
        value = entry.get("value")
        description = ""
        if symbol_id:
            try:
                sym = kicad.symbol(str(symbol_id))
            except (LibraryNotFound, ValueError) as e:
                raise PartError(f"{ref}: {e}") from None
            if not footprint_id:
                footprint_id = sym.properties.get("Footprint") or None
                if not footprint_id:
                    raise PartError(f"{ref}: symbol {symbol_id} has no default footprint; add `footprint:`")
            value = value or sym.properties.get("Value") or sym.name
            description = sym.properties.get("Description", "")
        letters = "".join(ch for ch in ref if ch.isalpha()) or "U"
        return ResolvedPart(key="kicad", kind="part", prefix=letters, footprint_id=str(footprint_id),
                            value=str(value or str(footprint_id).split(":")[-1]), symbol_id=symbol_id,
                            pins={}, required=_as_list(entry.get("required")), description=description,
                            facing=entry.get("facing"), dnp=bool(entry.get("dnp", False)))
