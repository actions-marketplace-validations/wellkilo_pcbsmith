"""Read-only access to the KiCad footprint and symbol libraries.

Footprints (``<Lib>.pretty/<Name>.kicad_mod``) are parsed into :class:`Footprint`
objects with pad geometry and a courtyard box. Symbols are read from
``<Lib>.kicad_sym`` files to recover pin names/numbers, so a design can refer to
``U1.TXD`` instead of ``U1.2``.
"""

from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import sexpr
from .sexpr import find, find_all, value

__all__ = ["Pad", "Footprint", "Symbol", "SymbolPin", "KiCadLibrary", "LibraryNotFound",
           "find_kicad_share", "normalize_pin_name"]


class LibraryNotFound(LookupError):
    pass


def _f(x, default=0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


@dataclass
class Pad:
    number: str
    kind: str            # smd | thru_hole | np_thru_hole | connect
    shape: str           # rect | roundrect | circle | oval | trapezoid | custom
    x: float             # footprint-local position, mm (KiCad axes: y grows downwards)
    y: float
    angle: float         # pad rotation relative to the footprint, degrees
    w: float
    h: float
    layers: tuple[str, ...]
    drill: tuple[float, float] | None = None
    rratio: float = 0.0

    @property
    def is_copper(self) -> bool:
        return self.kind != "np_thru_hole" and any(l.endswith(".Cu") for l in self.layers)

    @property
    def through(self) -> bool:
        return self.kind in ("thru_hole", "np_thru_hole") or "*.Cu" in self.layers

    def copper_layers(self) -> list[str]:
        if "*.Cu" in self.layers or "F&B.Cu" in self.layers or self.kind == "thru_hole":
            return ["F.Cu", "B.Cu"]
        return [l for l in self.layers if l in ("F.Cu", "B.Cu")]


@dataclass
class Footprint:
    lib: str
    name: str
    node: list                                     # parsed s-expression of the .kicad_mod file
    pads: list[Pad]
    courtyard: tuple[float, float, float, float]   # xmin, ymin, xmax, ymax (local mm)
    body: tuple[float, float, float, float] | None  # F.Fab outline box, when present
    attr: str = ""
    description: str = ""
    keepouts: list[tuple[tuple[str, ...], list[tuple[float, float]]]] = field(default_factory=list)
    courtyard_rects: list[tuple[float, float, float, float]] = field(default_factory=list)  # exact, when rectilinear
    courtyard_circle: tuple[float, float, float] | None = None   # (x, y, r) when the courtyard is one circle

    omitted_thermal_pads: frozenset[str] = frozenset()

    @property
    def rects(self) -> list[tuple[float, float, float, float]]:
        """The courtyard as rectangles (an L/T-shaped module + antenna keep-out is two), else its box."""
        return self.courtyard_rects or [self.courtyard]

    @property
    def lib_id(self) -> str:
        return f"{self.lib}:{self.name}"

    def without_thermal_vias(self) -> Footprint:
        """Omit optional heatsink holes inside a matching exposed pad on a per-instance copy."""
        exposed = [p for p in self.pads if p.number and p.kind == "smd" and p.is_copper
                   and p.shape == "rect" and not p.angle]
        holes = set()
        nodes = find_all(self.node, "pad")
        for i, (p, node) in enumerate(zip(self.pads, nodes, strict=True)):
            if p.kind != "thru_hole" or value(node, "property") != "pad_prop_heatsink":
                continue
            if any(s.number == p.number and abs(p.x - s.x) + p.w / 2 <= s.w / 2
                   and abs(p.y - s.y) + p.h / 2 <= s.h / 2 for s in exposed):
                holes.add(i)
        if not holes:
            raise ValueError(f"{self.lib_id} has no removable thermal vias")
        remove = {id(nodes[i]) for i in holes}
        return replace(self, node=[n for n in self.node if id(n) not in remove],
                       omitted_thermal_pads=frozenset(self.pads[i].number for i in holes),
                       pads=[p for i, p in enumerate(self.pads) if i not in holes])

    def pad_numbers(self) -> list[str]:
        seen: list[str] = []
        for p in self.pads:
            if p.number and p.number not in seen:
                seen.append(p.number)
        return seen

    @property
    def is_smd(self) -> bool:
        return not any(p.kind == "thru_hole" for p in self.pads)


@dataclass
class SymbolPin:
    number: str
    name: str
    etype: str           # power_in, input, passive, ...
    hidden: bool = False
    unit: int = 0        # 0 = shared by all units


_SUPPLY_RE = re.compile(r"^(GND|AGND|DGND|PGND|VSS|VSSA|VEE|VCC|VCCA|VDD|VDDA|VDDIO|IOVDD|DVDD|AVDD|VBUS|VIN|V\+|V-|EP|EPAD|PAD|SHIELD|NC)\d*$", re.I)


@dataclass
class Symbol:
    lib: str
    name: str
    pins: list[SymbolPin]
    properties: dict[str, str] = field(default_factory=dict)

    @property
    def lib_id(self) -> str:
        return f"{self.lib}:{self.name}"

    def pin_map(self) -> dict[str, list[str]]:
        """normalized pin name -> pad numbers.

        A name shared by several pins is only kept when connecting them together is
        safe (supply/ground pins, or all pins in one unit). Otherwise -- e.g. the two
        "+" inputs of a dual op-amp -- the plain name is left out and per-unit aliases
        such as ``+A`` / ``+B`` are offered instead (see :meth:`ambiguous_names`).
        """
        groups: dict[str, list[SymbolPin]] = {}
        for p in self.pins:
            key = normalize_pin_name(p.name)
            if not key or key == "~":
                continue
            groups.setdefault(key, []).append(p)
        out: dict[str, list[str]] = {}
        for key, pins in groups.items():
            numbers = list(dict.fromkeys(p.number for p in pins))
            units = {p.unit for p in pins}
            safe = (len(numbers) == 1 or _SUPPLY_RE.match(key) or len(units) == 1
                    or all(p.etype in ("power_in", "power_out") for p in pins))
            if safe:
                out[key] = numbers
            else:
                for p in pins:
                    alias = key + (chr(ord("A") + p.unit - 1) if p.unit > 0 else "")
                    out.setdefault(alias, [])
                    if p.number not in out[alias]:
                        out[alias].append(p.number)
        # 'IO20/RXD' is also reachable as 'IO20' and 'RXD' when those are unique
        sources: dict[str, list[str]] = {}
        for key in out:
            if "/" in key:
                for part in key.split("/"):
                    if part and part not in out:
                        sources.setdefault(part, []).append(key)
        for part, keys in sources.items():
            if len(keys) == 1:          # only unambiguous aliases
                out[part] = list(out[keys[0]])
        return out

    def ambiguous_names(self) -> dict[str, list[str]]:
        """plain name -> unit aliases, for names left out of :meth:`pin_map`."""
        pm = self.pin_map()
        out: dict[str, list[str]] = {}
        for p in self.pins:
            key = normalize_pin_name(p.name)
            if key and key != "~" and key not in pm:
                out.setdefault(key, [])
                alias = key + (chr(ord("A") + p.unit - 1) if p.unit > 0 else "")
                if alias not in out[key]:
                    out[key].append(alias)
        return out


def normalize_pin_name(name: str) -> str:
    """'~{RESET}' -> 'RESET', 'V_{IN}' -> 'VIN'; keeps '+', '-', '/' so 'D+' stays 'D+'."""
    s = str(name).strip()
    for mark in ("~{", "_{", "^{"):
        s = s.replace(mark, "")
    s = s.replace("}", "")
    if s.startswith("~") and len(s) > 1:
        s = s[1:]
    return s


# ---------------------------------------------------------------- geometry helpers

def _bbox(points: list[tuple[float, float]]):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


def _shape_points(node: list) -> list[tuple[float, float]]:
    """Representative points of an fp_line / fp_rect / fp_circle / fp_arc / fp_poly."""
    kind = node[0]
    pts: list[tuple[float, float]] = []
    if kind in ("fp_line", "fp_rect"):
        for k in ("start", "end"):
            n = find(node, k)
            if n:
                pts.append((_f(n[1]), _f(n[2])))
    elif kind == "fp_circle":
        c, e = find(node, "center"), find(node, "end")
        if c and e:
            cx, cy = _f(c[1]), _f(c[2])
            r = math.hypot(_f(e[1]) - cx, _f(e[2]) - cy)
            pts += [(cx - r, cy - r), (cx + r, cy + r)]
    elif kind == "fp_arc":
        for k in ("start", "mid", "end"):
            n = find(node, k)
            if n:
                pts.append((_f(n[1]), _f(n[2])))
    elif kind == "fp_poly":
        p = find(node, "pts")
        if p:
            for xy in find_all(p, "xy"):
                pts.append((_f(xy[1]), _f(xy[2])))
    return pts


def _layer_of(node: list) -> str | None:
    lay = find(node, "layer")
    return str(lay[1]) if lay else None


def _parse_pad(node: list) -> Pad:
    number = str(node[1]) if len(node) > 1 else ""
    kind = str(node[2]) if len(node) > 2 else "smd"
    shape = str(node[3]) if len(node) > 3 else "rect"
    at = find(node, "at") or ["at", 0, 0]
    size = find(node, "size") or ["size", 0, 0]
    layers_node = find(node, "layers") or ["layers"]
    drill_node = find(node, "drill")
    drill = None
    if drill_node is not None:
        args = [a for a in drill_node[1:] if not isinstance(a, list)]
        if args and args[0] == "oval":
            dw = _f(args[1]) if len(args) > 1 else 0.0
            dh = _f(args[2]) if len(args) > 2 else dw
            drill = (dw, dh)
        elif args:
            d = _f(args[0])
            drill = (d, d)
    w, h = _f(size[1]), _f(size[2]) if len(size) > 2 else _f(size[1])
    if shape == "custom":
        # anchor size is tiny; use the bbox of the primitives for clearance purposes
        prims = find(node, "primitives")
        pts: list[tuple[float, float]] = []
        if prims:
            for g in prims[1:]:
                if isinstance(g, list):
                    if g[0] == "gr_poly":
                        p = find(g, "pts")
                        if p:
                            pts += [(_f(xy[1]), _f(xy[2])) for xy in find_all(p, "xy")]
                    else:
                        pts += _shape_points(["fp_" + str(g[0])[3:]] + g[1:])
        if pts:
            x0, y0, x1, y1 = _bbox(pts)
            w, h = max(w, 2 * max(abs(x0), abs(x1))), max(h, 2 * max(abs(y0), abs(y1)))
    return Pad(
        number=number, kind=kind, shape=shape,
        x=_f(at[1]), y=_f(at[2]), angle=_f(at[3]) if len(at) > 3 else 0.0,
        w=w, h=h, layers=tuple(str(l) for l in layers_node[1:]),
        drill=drill, rratio=_f(value(node, "roundrect_rratio", 0.0)),
    )


def parse_footprint(text: str, lib: str = "", name: str | None = None) -> Footprint:
    node = sexpr.parse(text)
    if node[0] not in ("footprint", "module"):
        raise ValueError("not a KiCad footprint")
    fp_name = name or str(node[1]).split(":")[-1]
    pads = [_parse_pad(p) for p in find_all(node, "pad")]
    crt: list[tuple[float, float]] = []
    fab: list[tuple[float, float]] = []
    crt_nodes: list[list] = []
    for e in node:
        if isinstance(e, list) and e and str(e[0]).startswith("fp_"):
            layer = _layer_of(e)
            if layer == "F.CrtYd":
                crt += _shape_points(e)
                crt_nodes.append(e)
            elif layer == "F.Fab":
                fab += _shape_points(e)
    if crt:
        courtyard = _bbox(crt)
    else:
        # fall back to pads + body with a 0.25 mm margin (IPC nominal courtyard)
        pts: list[tuple[float, float]] = []
        for p in pads:
            hw, hh = max(p.w, p.h) / 2, max(p.w, p.h) / 2
            pts += [(p.x - hw, p.y - hh), (p.x + hw, p.y + hh)]
        pts += fab
        if not pts:
            pts = [(-0.5, -0.5), (0.5, 0.5)]
        x0, y0, x1, y1 = _bbox(pts)
        courtyard = (x0 - 0.25, y0 - 0.25, x1 + 0.25, y1 + 0.25)
    keepouts = []
    for z in find_all(node, "zone"):
        ko = find(z, "keepout")
        if ko is None:
            continue
        blocked = {str(e[0]) for e in ko[1:] if isinstance(e, list) and len(e) > 1 and str(e[1]) == "not_allowed"}
        if not blocked & {"tracks", "vias"}:
            continue
        lay = find(z, "layers") or find(z, "layer")
        layers = tuple(str(l) for l in lay[1:]) if lay else ("*.Cu",)
        poly = find(z, "polygon")
        pts_node = find(poly, "pts") if poly else None
        if pts_node:
            pts = [(_f(xy[1]), _f(xy[2])) for xy in find_all(pts_node, "xy")]
            if len(pts) >= 3:
                keepouts.append((layers, pts))
    attr_node = find(node, "attr")
    return Footprint(
        lib=lib, name=fp_name, node=node, pads=pads, courtyard=courtyard,
        body=_bbox(fab) if fab else None,
        attr=str(attr_node[1]) if attr_node and len(attr_node) > 1 else "",
        description=str(value(node, "descr", "")),
        keepouts=keepouts,
        courtyard_rects=_rectilinear_rects(crt_nodes) if crt else [],
        courtyard_circle=_one_circle(crt_nodes),
    )


def _one_circle(nodes: list[list]) -> tuple[float, float, float] | None:
    """(x, y, r) of a courtyard drawn as a single circle (test points, round pads), else None."""
    if len(nodes) != 1 or str(nodes[0][0]) != "fp_circle":
        return None
    c, e = find(nodes[0], "center"), find(nodes[0], "end")
    if c is None or e is None:
        return None
    cx, cy, ex, ey = _f(c[1]), _f(c[2]), _f(e[1]), _f(e[2])
    return cx, cy, ((ex - cx) ** 2 + (ey - cy) ** 2) ** 0.5


def _rectilinear_rects(nodes: list[list]) -> list[tuple[float, float, float, float]]:
    """Decompose an axis-aligned courtyard outline into rectangles (scanline, even-odd). Returns []
    when the outline has arcs, circles or diagonal edges (callers then use the bounding box)."""
    segs: set[tuple[float, float, float, float]] = set()
    for e in nodes:
        kind = str(e[0])
        if kind == "fp_line":
            a, b = find(e, "start"), find(e, "end")
            if a is None or b is None:
                return []
            segs.add((round(_f(a[1]), 3), round(_f(a[2]), 3), round(_f(b[1]), 3), round(_f(b[2]), 3)))
        elif kind == "fp_rect":
            a, b = find(e, "start"), find(e, "end")
            if a is None or b is None:
                return []
            x0, y0, x1, y1 = (round(_f(v), 3) for v in (a[1], a[2], b[1], b[2]))
            segs |= {(x0, y0, x1, y0), (x1, y0, x1, y1), (x1, y1, x0, y1), (x0, y1, x0, y0)}
        elif kind == "fp_poly":
            pts = [(round(_f(xy[1]), 3), round(_f(xy[2]), 3)) for xy in find_all(find(e, "pts") or [], "xy")]
            segs |= {(*pts[i], *pts[(i + 1) % len(pts)]) for i in range(len(pts))}
        else:
            return []
    vertical = set()
    ys: set[float] = set()
    for x0, y0, x1, y1 in segs:
        if abs(x0 - x1) < 1e-6 and abs(y0 - y1) > 1e-6:
            vertical.add((x0, min(y0, y1), max(y0, y1)))
        elif abs(y0 - y1) > 1e-6:
            return []                     # diagonal edge
        ys |= {y0, y1}
    ys_sorted = sorted(ys)
    rects: list[tuple[float, float, float, float]] = []
    for ya, yb in zip(ys_sorted, ys_sorted[1:]):
        mid = (ya + yb) / 2
        xs = sorted({x for x, lo, hi in vertical if lo < mid < hi})
        if len(xs) % 2:
            return []
        for xa, xb in zip(xs[::2], xs[1::2]):
            prev = next((r for r in rects if r[0] == xa and r[2] == xb and abs(r[3] - ya) < 1e-6), None)
            if prev:
                rects[rects.index(prev)] = (xa, prev[1], xb, yb)
            else:
                rects.append((xa, ya, xb, yb))
    return rects if len(rects) > 1 else []


# ---------------------------------------------------------------- symbol parsing

def _symbol_blocks(text: str) -> dict[str, tuple[int, int]]:
    """Map top-level symbol name -> (start, end) offsets inside a .kicad_sym file.

    KiCad writes one tab before each top-level ``(symbol "..."``; nested unit
    symbols are indented further, which lets us slice without a full parse.
    """
    starts = [(m.start(), m.group(1)) for m in re.finditer(r'(?m)^\t\(symbol "((?:[^"\\]|\\.)*)"', text)]
    out: dict[str, tuple[int, int]] = {}
    lib_end = len(text.rstrip()) - 1          # the library's own closing parenthesis
    for i, (pos, name) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else lib_end
        out[name.replace('\\"', '"')] = (pos, end)
    return out


def _props(node: list) -> dict[str, str]:
    out = {}
    for p in find_all(node, "property"):
        if len(p) >= 3:
            out[str(p[1])] = str(p[2])
    return out


def _collect_pins(node: list, acc: list[SymbolPin], unit: int = 0):
    for e in node:
        if not isinstance(e, list) or not e:
            continue
        if e[0] == "pin":
            name_n, num_n = find(e, "name"), find(e, "number")
            hidden = "hide" in e[1:] or (find(e, "hide") is not None and value(e, "hide") in ("yes", None))
            acc.append(SymbolPin(number=str(num_n[1]) if num_n else "", name=str(name_n[1]) if name_n else "",
                                 etype=str(e[1]) if len(e) > 1 else "", hidden=bool(hidden), unit=unit))
        elif e[0] == "symbol":
            m = re.search(r"_(\d+)_(\d+)$", str(e[1]) if len(e) > 1 else "")
            _collect_pins(e, acc, int(m.group(1)) if m else unit)


# ---------------------------------------------------------------- library locator

_STD_SHARE_DIRS = [
    "/usr/share/kicad", "/usr/local/share/kicad",
    "/Applications/KiCad/KiCad.app/Contents/SharedSupport",
    r"C:\Program Files\KiCad\10.0\share\kicad", r"C:\Program Files\KiCad\9.0\share\kicad",
]


def cache_dir() -> Path:
    base = os.environ.get("PCBSMITH_CACHE") or os.environ.get("XDG_CACHE_HOME") or os.path.join(Path.home(), ".cache")
    return Path(base) / "pcbsmith" if not os.environ.get("PCBSMITH_CACHE") else Path(base)


def find_kicad_share(extra: list[str | os.PathLike] | None = None) -> Path | None:
    """Directory that contains ``footprints/`` and ``symbols/``."""
    candidates: list[Path] = []
    for env in ("PCBSMITH_KICAD_SHARE",):
        if os.environ.get(env):
            candidates.append(Path(os.environ[env]))
    for env_fp in ("KICAD10_FOOTPRINT_DIR", "KICAD9_FOOTPRINT_DIR"):
        if os.environ.get(env_fp):
            candidates.append(Path(os.environ[env_fp]).parent)
    candidates += [Path(p) for p in (extra or [])]
    candidates += [Path(p) for p in _STD_SHARE_DIRS]
    kc = cache_dir() / "kicad"
    if kc.is_dir():
        candidates += sorted((p for p in kc.iterdir() if p.is_dir()), reverse=True)
    for c in candidates:
        if (c / "footprints").is_dir() and (c / "symbols").is_dir():
            return c
    return None


class KiCadLibrary:
    def __init__(self, share_dir: str | os.PathLike | None = None):
        share = Path(share_dir) if share_dir else find_kicad_share()
        if share is None:
            raise LibraryNotFound(
                "KiCad libraries not found. Install KiCad 9/10, set PCBSMITH_KICAD_SHARE, "
                "or run `pcbsmith setup` to extract them from the KiCad Docker image.")
        self.share = share
        self.fp_dir = share / "footprints"
        self.sym_dir = share / "symbols"
        self._fp_cache: dict[str, Footprint] = {}
        self._sym_text: dict[str, str] = {}
        self._sym_blocks: dict[str, dict[str, tuple[int, int]]] = {}
        self._sym_cache: dict[str, Symbol] = {}

    # ---- footprints
    @staticmethod
    def split_id(lib_id: str) -> tuple[str, str]:
        if ":" not in lib_id:
            raise ValueError(f"footprint/symbol id must look like 'Library:Name', got {lib_id!r}")
        lib, name = lib_id.split(":", 1)
        return lib, name

    def footprint_path(self, lib_id: str) -> Path:
        lib, name = self.split_id(lib_id)
        if lib == "LCSC":   # parts imported by LCSC number (see easyeda.py)
            from .easyeda import footprint_dir
            return footprint_dir() / f"{name}.kicad_mod"
        return self.fp_dir / f"{lib}.pretty" / f"{name}.kicad_mod"

    def has_footprint(self, lib_id: str) -> bool:
        try:
            return self.footprint_path(lib_id).is_file()
        except ValueError:
            return False

    def footprint(self, lib_id: str) -> Footprint:
        if lib_id in self._fp_cache:
            return self._fp_cache[lib_id]
        path = self.footprint_path(lib_id)
        if not path.is_file():
            hint = self.suggest_footprints(lib_id)
            raise LibraryNotFound(f"footprint {lib_id!r} not found in {self.fp_dir}" +
                                  (f"; did you mean: {', '.join(hint)}" if hint else ""))
        lib, name = self.split_id(lib_id)
        fp = parse_footprint(path.read_text(encoding="utf-8"), lib=lib, name=name)
        self._fp_cache[lib_id] = fp
        return fp

    def footprint_libraries(self) -> list[str]:
        return sorted(p.stem for p in self.fp_dir.glob("*.pretty"))

    def suggest_footprints(self, lib_id: str, limit: int = 5) -> list[str]:
        import difflib
        lib, _, name = lib_id.partition(":")
        libdir = self.fp_dir / f"{lib}.pretty"
        names = [f"{lib}:{p.stem}" for p in libdir.glob("*.kicad_mod")] if libdir.is_dir() else []
        if not names:
            libs = difflib.get_close_matches(lib, self.footprint_libraries(), n=3)
            return [f"{l}:" for l in libs]
        return difflib.get_close_matches(lib_id, names, n=limit, cutoff=0.5)

    def search_footprints(self, query: str, limit: int = 30) -> list[str]:
        terms = [t.lower() for t in query.split()]
        hits = []
        for libdir in sorted(self.fp_dir.glob("*.pretty")):
            for p in libdir.glob("*.kicad_mod"):
                fid = f"{libdir.stem}:{p.stem}"
                low = fid.lower()
                if all(t in low for t in terms):
                    hits.append(fid)
        hits.sort(key=lambda s: (len(s), s))
        return hits[:limit]

    # ---- symbols
    def _load_sym_lib(self, lib: str) -> tuple[str, dict[str, tuple[int, int]]]:
        if lib not in self._sym_text:
            path = self.sym_dir / f"{lib}.kicad_sym"
            if not path.is_file():
                raise LibraryNotFound(f"symbol library {lib!r} not found in {self.sym_dir}")
            text = path.read_text(encoding="utf-8")
            self._sym_text[lib] = text
            self._sym_blocks[lib] = _symbol_blocks(text)
        return self._sym_text[lib], self._sym_blocks[lib]

    def symbol(self, lib_id: str) -> Symbol:
        if lib_id in self._sym_cache:
            return self._sym_cache[lib_id]
        lib, name = self.split_id(lib_id)
        text, blocks = self._load_sym_lib(lib)
        if name not in blocks:
            import difflib
            hint = difflib.get_close_matches(name, list(blocks), n=5, cutoff=0.5)
            raise LibraryNotFound(f"symbol {lib_id!r} not found" +
                                  (f"; did you mean: {', '.join(lib + ':' + h for h in hint)}" if hint else ""))
        s, e = blocks[name]
        node = sexpr.parse(text[s:e])
        props = _props(node)
        pins: list[SymbolPin] = []
        _collect_pins(node, pins)
        parent = value(node, "extends")
        if parent:
            base = self.symbol(f"{lib}:{parent}")
            merged = dict(base.properties)
            merged.update(props)
            props = merged
            if not pins:
                pins = list(base.pins)
        sym = Symbol(lib=lib, name=name, pins=pins, properties=props)
        self._sym_cache[lib_id] = sym
        return sym

    # ---- search index (name, description, keywords, default footprint)
    def _index_path(self) -> Path:
        tag = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(self.share.resolve()))[-80:]
        return cache_dir() / f"symbol-index-{tag}.json"

    def symbol_index(self) -> list[dict]:
        path = self._index_path()
        try:
            if path.is_file() and path.stat().st_mtime >= self.sym_dir.stat().st_mtime:
                return json.loads(path.read_text())
        except (OSError, ValueError):
            pass
        rows: list[dict] = []
        prop_re = re.compile(r'\(property "(Description|ki_keywords|Footprint|Value)" "((?:[^"\\]|\\.)*)"')
        for f in sorted(self.sym_dir.glob("*.kicad_sym")):
            text = f.read_text(encoding="utf-8")
            for name, (s, e) in _symbol_blocks(text).items():
                block = text[s:e]
                head = block[:4000]
                props = {m.group(1): m.group(2) for m in prop_re.finditer(head)}
                ext = re.search(r'\(extends "((?:[^"\\]|\\.)*)"\)', head)
                rows.append({"id": f"{f.stem}:{name}", "description": props.get("Description", ""),
                             "keywords": props.get("ki_keywords", ""), "footprint": props.get("Footprint", ""),
                             "extends": ext.group(1) if ext else ""})
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(rows))
        except OSError:
            pass
        return rows

    def search_symbols(self, query: str, limit: int = 20) -> list[dict]:
        terms = [t.lower() for t in query.split() if t]
        scored = []
        for row in self.symbol_index():
            name = row["id"].split(":", 1)[1].lower()
            hay = (row["id"] + " " + row["description"] + " " + row["keywords"]).lower()
            if not all(t in hay for t in terms):
                continue
            score = 0
            for t in terms:
                if name == t:
                    score += 100
                elif name.startswith(t):
                    score += 30
                elif t in name:
                    score += 10
            score -= len(name) * 0.1
            scored.append((score, row))
        scored.sort(key=lambda x: -x[0])
        return [r for _, r in scored[:limit]]
