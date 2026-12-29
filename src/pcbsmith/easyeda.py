"""Import any LCSC part (footprint, pin names, 3D model) by its part number.

Data comes from the public EasyEDA component API (the same source as JLCPCB's part
library). The footprint is converted to a KiCad ``.kicad_mod``, the symbol pins give the
pin-name map, and the STEP model is downloaded when one exists. Everything is cached in
``~/.cache/pcbsmith/lcsc`` so a part only needs network access once.

EasyEDA footprint units are 10 mil (0.254 mm) on a canvas whose origin is the
footprint's ``head.x/head.y``; the y axis points down, as in KiCad.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import urllib.request
import uuid as _uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .kicadlib import Symbol, SymbolPin, cache_dir
from .sexpr import QStr, dumps

__all__ = ["ImportedPart", "ImportError_", "import_lcsc", "load_imported", "lcsc_root", "footprint_dir",
           "model_dir", "convert_footprint", "parse_symbol_pins"]

API = "https://easyeda.com/api/products/{code}/components?version=6.4.19.5"
STEP_URL = "https://modules.easyeda.com/qAxj6KHrDKw4blvCG8QJPs7Y/{uuid}"
UNIT = 0.254
LIB = "LCSC"
_UA = {"User-Agent": "pcbsmith (+https://github.com/wellkilo/pcbsmith)"}

ETYPES = {"0": "unspecified", "1": "input", "2": "output", "3": "bidirectional", "4": "power_in"}
GRAPHIC_LAYERS = {"3": "F.SilkS", "4": "B.SilkS", "13": "F.Fab", "14": "B.Fab", "99": "F.Fab"}


class ImportError_(RuntimeError):
    pass


def lcsc_root() -> Path:
    return cache_dir() / "lcsc"


def footprint_dir() -> Path:
    return lcsc_root() / f"{LIB}.pretty"


def model_dir() -> Path:
    return lcsc_root() / f"{LIB}.3dshapes"


def _meta_path(code: str) -> Path:
    return lcsc_root() / "parts" / f"{code}.json"


@dataclass
class ImportedPart:
    lcsc: str
    footprint: str                       # "LCSC:C2040"
    value: str
    package: str = ""
    description: str = ""
    manufacturer: str = ""
    prefix: str = "U"
    pins: dict[str, list[str]] = field(default_factory=dict)
    ambiguous: dict[str, list[str]] = field(default_factory=dict)
    pin_types: dict[str, str] = field(default_factory=dict)       # pad number -> electrical type
    model: bool = False
    jlc: str | None = None
    datasheet: str | None = None
    smd: bool = True


# ---------------------------------------------------------------------------- network

def _get(url: str, timeout: int = 40) -> bytes:
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def fetch_component(code: str) -> dict:
    try:
        data = json.loads(_get(API.format(code=code)))
    except Exception as e:  # network, JSON
        raise ImportError_(f"could not reach the EasyEDA part API for {code}: {e}") from None
    if not data.get("success") or not data.get("result"):
        raise ImportError_(f"{code} is not in the EasyEDA/LCSC library (check the number with `pcbsmith parts lcsc`)")
    res = data["result"]
    if not res.get("packageDetail") or not res["packageDetail"].get("dataStr"):
        raise ImportError_(f"{code} has no footprint in the EasyEDA library")
    return res


# ---------------------------------------------------------------------------- symbol

def parse_symbol_pins(result: dict) -> list[SymbolPin]:
    """Pins from the EasyEDA symbol (and sub-parts of multi-unit symbols)."""
    sources = [(0, result.get("dataStr") or {})]
    for i, sub in enumerate(result.get("subparts") or [], start=1):
        sources.append((i, sub.get("dataStr") or {}))
    pins: list[SymbolPin] = []
    for unit, ds in sources:
        for shape in ds.get("shape") or []:
            if not isinstance(shape, str) or not shape.startswith("P~"):
                continue
            segs = shape.split("^^")
            head = segs[0].split("~")
            name = segs[3].split("~")[4] if len(segs) > 3 and len(segs[3].split("~")) > 4 else ""
            number = segs[4].split("~")[4] if len(segs) > 4 and len(segs[4].split("~")) > 4 else ""
            if not number and len(head) > 3:
                number = head[3]
            if not number:
                continue
            etype = ETYPES.get(head[2] if len(head) > 2 else "0", "unspecified")
            pins.append(SymbolPin(number=number.strip(), name=(name or number).strip(), etype=etype, unit=unit))
    return pins


# ---------------------------------------------------------------------------- footprint

def _f(v, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _arc_mid(x1: float, y1: float, r: float, large: bool, sweep: bool, x2: float, y2: float):
    """Midpoint of an SVG circular arc (endpoint parametrisation, rx == ry)."""
    dx, dy = (x1 - x2) / 2, (y1 - y2) / 2
    d2 = dx * dx + dy * dy
    if d2 == 0:
        return None
    r = max(r, math.sqrt(d2))
    k = math.sqrt(max(r * r / d2 - 1, 0.0))
    if large == sweep:
        k = -k
    cx = (x1 + x2) / 2 + k * dy
    cy = (y1 + y2) / 2 - k * dx
    a1 = math.atan2(y1 - cy, x1 - cx)
    a2 = math.atan2(y2 - cy, x2 - cx)
    da = a2 - a1
    if sweep and da < 0:
        da += 2 * math.pi
    if not sweep and da > 0:
        da -= 2 * math.pi
    am = a1 + da / 2
    return cx + r * math.cos(am), cy + r * math.sin(am)


def _path_points(path: str) -> list[tuple[float, float]]:
    nums = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?(?:e-?\d+)?", path)]
    return [(nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]


def convert_footprint(ds: dict, name: str, description: str = "") -> tuple[str, dict]:
    """EasyEDA footprint dataStr -> (.kicad_mod text, info about the 3D model and pads)."""
    hx, hy = _f(ds["head"].get("x")), _f(ds["head"].get("y"))

    def X(v) -> float:
        return round((_f(v) - hx) * UNIT, 4)

    def Y(v) -> float:
        return round((_f(v) - hy) * UNIT, 4)

    def L(v) -> float:
        return round(_f(v) * UNIT, 4)

    seq = 0

    def uid() -> QStr:
        nonlocal seq
        seq += 1
        return QStr(str(_uuid.uuid5(_uuid.NAMESPACE_URL, f"pcbsmith-lcsc:{name}:{seq}")))

    pads: list[list] = []
    graphics: list[list] = []
    box: list[tuple[float, float]] = []
    model = None
    any_tht = False

    for shape in ds.get("shape") or []:
        if not isinstance(shape, str):
            continue
        f = shape.split("~")
        kind = f[0]
        if kind == "PAD" and len(f) > 15:
            pshape, cx, cy, w, h, layer = f[1], f[2], f[3], f[4], f[5], f[6]
            number, hole_r, points, rot, hole_len, plated = f[8], _f(f[9]), f[10], _f(f[11]), _f(f[13]), f[15]
            x, y, pw, ph = X(cx), Y(cy), max(L(w), 0.01), max(L(h), 0.01)
            if layer == "11":
                ptype = "thru_hole" if plated != "N" else "np_thru_hole"
                layers = [QStr("*.Cu"), QStr("*.Mask")]
                any_tht = True
            elif layer == "2":
                ptype, layers = "smd", [QStr("B.Cu"), QStr("B.Paste"), QStr("B.Mask")]
            else:
                ptype, layers = "smd", [QStr("F.Cu"), QStr("F.Paste"), QStr("F.Mask")]
            node: list = ["pad", QStr(number if ptype != "np_thru_hole" else ""), ptype]
            coords = [_f(v) for v in points.split()] if points else []
            poly = []
            for i in range(0, len(coords) - 1, 2):
                pt = (round(X(coords[i]) - x, 4), round(Y(coords[i + 1]) - y, 4))
                if not poly or pt != poly[-1]:
                    poly.append(pt)
            if len(poly) > 1 and poly[0] == poly[-1]:
                poly.pop()
            custom = (pshape == "POLYGON" or (pshape == "RECT" and rot % 90 != 0)) and len(poly) >= 3
            if custom:
                a = round(max(min(pw, ph) * 0.3, 0.05), 4)
                node += ["custom", ["at", x, y], ["size", a, a], ["layers", *layers],
                         ["options", ["clearance", "outline"], ["anchor", "rect"]],
                         ["primitives", ["gr_poly", ["pts", *[["xy", px, py] for px, py in poly]],
                                         ["width", 0], ["fill", "yes"]]]]
                for px, py in poly:
                    box.append((x + px, y + py))
            else:
                ks = {"RECT": "rect", "OVAL": "oval", "ELLIPSE": "circle" if abs(pw - ph) < 1e-3 else "oval"}.get(pshape, "rect")
                at = ["at", x, y] + ([round(rot % 360, 3)] if rot % 360 else [])
                node += [ks, at, ["size", pw, ph], ["layers", *layers]]
                c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))
                for ex, ey in ((-pw / 2, -ph / 2), (pw / 2, -ph / 2), (pw / 2, ph / 2), (-pw / 2, ph / 2)):
                    box.append((x + ex * c + ey * s, y - ex * s + ey * c))
            if ptype != "smd":
                d = round(max(L(2 * hole_r), 0.1), 4)
                if hole_len > 0:
                    sl = L(hole_len)
                    drill = ["drill", "oval", d, sl] if ph >= pw else ["drill", "oval", sl, d]
                else:
                    drill = ["drill", d]
                idx = 4 if not custom else 4
                node.insert(idx + 2, drill)
            node.append(["uuid", uid()])
            pads.append(node)
        elif kind == "HOLE" and len(f) > 3:
            x, y, d = X(f[1]), Y(f[2]), round(L(2 * _f(f[3])), 4)
            pads.append(["pad", QStr(""), "np_thru_hole", "circle", ["at", x, y], ["size", d, d], ["drill", d],
                         ["layers", QStr("*.Cu"), QStr("*.Mask")], ["uuid", uid()]])
            box += [(x - d / 2, y - d / 2), (x + d / 2, y + d / 2)]
            any_tht = True
        elif kind == "TRACK" and len(f) > 4:
            layer = GRAPHIC_LAYERS.get(f[2])
            pts = _path_points(f[4])
            if layer and len(pts) >= 2:
                w = max(L(f[1]), 0.1 if "Fab" in layer else 0.12)
                for (ax, ay), (bx, by) in zip(pts, pts[1:]):
                    graphics.append(["fp_line", ["start", X(ax), Y(ay)], ["end", X(bx), Y(by)],
                                     ["stroke", ["width", w], ["type", "solid"]], ["layer", QStr(layer)], ["uuid", uid()]])
                if f[2] == "99":
                    box += [(X(px), Y(py)) for px, py in pts]
        elif kind == "CIRCLE" and len(f) > 5:
            layer = GRAPHIC_LAYERS.get(f[5])
            if layer and _f(f[3]) > 0:
                cx, cy, r = X(f[1]), Y(f[2]), L(f[3])
                graphics.append(["fp_circle", ["center", cx, cy], ["end", round(cx + r, 4), cy],
                                 ["stroke", ["width", max(L(f[4]), 0.1)], ["type", "solid"]], ["fill", "no"],
                                 ["layer", QStr(layer)], ["uuid", uid()]])
        elif kind == "ARC" and len(f) > 4:
            layer = GRAPHIC_LAYERS.get(f[2])
            m = re.match(r"\s*M\s*([-\d.]+)[\s,]+([-\d.]+)\s*A\s*([-\d.]+)[\s,]+([-\d.]+)[\s,]+([-\d.]+)[\s,]+([01])[\s,]+([01])[\s,]+([-\d.]+)[\s,]+([-\d.]+)", f[4])
            if layer and m:
                x1, y1, rx, ry, _rot, large, sweep, x2, y2 = m.groups()
                mid = _arc_mid(_f(x1), _f(y1), (_f(rx) + _f(ry)) / 2, large == "1", sweep == "1", _f(x2), _f(y2))
                if mid:
                    graphics.append(["fp_arc", ["start", X(x1), Y(y1)], ["mid", X(mid[0]), Y(mid[1])],
                                     ["end", X(x2), Y(y2)], ["stroke", ["width", max(L(f[1]), 0.1)], ["type", "solid"]],
                                     ["layer", QStr(layer)], ["uuid", uid()]])
        elif kind == "SOLIDREGION" and len(f) > 3:
            pts = _path_points(f[3])
            if f[1] in ("99", "100"):
                box += [(X(px), Y(py)) for px, py in pts]
            elif f[1] in ("3", "4") and len(pts) >= 3:
                graphics.append(["fp_poly", ["pts", *[["xy", X(px), Y(py)] for px, py in pts]],
                                 ["stroke", ["width", 0], ["type", "solid"]], ["fill", "yes"],
                                 ["layer", QStr(GRAPHIC_LAYERS[f[1]])], ["uuid", uid()]])
        elif kind == "SVGNODE" and len(f) > 1:
            try:
                node = json.loads("~".join(f[1:]))
                attrs = node.get("attrs") or {}
                if attrs.get("uuid") and (attrs.get("c_etype") == "outline3D" or node.get("layerid") == "19"):
                    ox, oy = (attrs.get("c_origin") or "0,0").split(",")[:2]
                    rot = [(_f(v)) for v in (attrs.get("c_rotation") or "0,0,0").split(",")[:3]]
                    model = {"uuid": attrs["uuid"], "title": attrs.get("title", ""),
                             "offset": [round((_f(ox) - hx) * UNIT, 4), round(-(_f(oy) - hy) * UNIT, 4),
                                        round(_f(attrs.get("z")) * UNIT, 4)],
                             "rotate": [round(-r % 360, 3) for r in rot]}
            except (ValueError, KeyError):
                pass

    if not pads:
        raise ImportError_(f"{name}: the EasyEDA footprint has no pads")
    xs = [p[0] for p in box] or [0.0]
    ys = [p[1] for p in box] or [0.0]
    cx0, cy0, cx1, cy1 = min(xs) - 0.25, min(ys) - 0.25, max(xs) + 0.25, max(ys) + 0.25
    crt = ["fp_rect", ["start", round(cx0, 3), round(cy0, 3)], ["end", round(cx1, 3), round(cy1, 3)],
           ["stroke", ["width", 0.05], ["type", "solid"]], ["fill", "no"], ["layer", QStr("F.CrtYd")], ["uuid", uid()]]
    font = ["effects", ["font", ["size", 1, 1], ["thickness", 0.15]]]
    fp = ["footprint", QStr(name), ["version", 20241229], ["generator", QStr("pcbsmith")],
          ["layer", QStr("F.Cu")], ["descr", QStr(description[:250])], ["tags", QStr("LCSC " + name)],
          ["property", QStr("Reference"), QStr("REF**"), ["at", 0, round(cy0 - 1, 3), 0], ["layer", QStr("F.SilkS")],
           ["uuid", uid()], font],
          ["property", QStr("Value"), QStr(name), ["at", 0, round(cy1 + 1, 3), 0], ["layer", QStr("F.Fab")],
           ["uuid", uid()], ["effects", ["font", ["size", 1, 1], ["thickness", 0.15]]]],
          ["attr", "through_hole" if any_tht else "smd"],
          *graphics, crt, *pads]
    if model:
        fp.append(["model", QStr(f"${{KIPRJMOD}}/3dmodels/{name}.step"), ["offset", ["xyz", *model["offset"]]],
                   ["scale", ["xyz", 1, 1, 1]], ["rotate", ["xyz", *model["rotate"]]]])
    info = {"model": model, "smd": not any_tht, "pads": len(pads)}
    return dumps(fp) + "\n", info


# ---------------------------------------------------------------------------- import

def load_imported(code: str) -> ImportedPart | None:
    p = _meta_path(code.upper())
    if not p.is_file() or not (footprint_dir() / f"{code.upper()}.kicad_mod").is_file():
        return None
    data = json.loads(p.read_text(encoding="utf-8"))
    return ImportedPart(**data)


def import_lcsc(code: str, refresh: bool = False, with_model: bool = True) -> ImportedPart:
    code = code.strip().upper()
    if not re.fullmatch(r"C\d+", code):
        raise ImportError_(f"LCSC part numbers look like C2040, got {code!r}")
    if not refresh:
        cached = load_imported(code)
        if cached:
            return cached
    res = fetch_component(code)
    sym_head = (res.get("dataStr") or {}).get("head") or {}
    para = sym_head.get("c_para") or {}
    pk = res["packageDetail"]
    package = (pk.get("dataStr", {}).get("head", {}).get("c_para") or {}).get("package") or pk.get("title") or ""
    value = para.get("Manufacturer Part") or para.get("name") or res.get("title") or code
    description = (res.get("description") or "").strip() or f"{value} {package}".strip()
    text, info = convert_footprint(pk["dataStr"], code, f"{value} ({package}) imported from LCSC {code}")
    footprint_dir().mkdir(parents=True, exist_ok=True)
    (footprint_dir() / f"{code}.kicad_mod").write_text(text, encoding="utf-8")

    pins = parse_symbol_pins(res)
    sym = Symbol(lib=LIB, name=code, pins=pins)
    prefix = re.sub(r"[^A-Za-z]", "", str(para.get("pre") or "U")) or "U"
    part = ImportedPart(lcsc=code, footprint=f"{LIB}:{code}", value=str(value), package=str(package),
                        description=description, manufacturer=str(para.get("Manufacturer") or ""),
                        prefix=prefix[:3].upper(), pins=sym.pin_map(), ambiguous=sym.ambiguous_names(),
                        pin_types={p.number: p.etype for p in pins}, smd=info["smd"],
                        datasheet=(pk.get("dataStr", {}).get("head", {}).get("c_para") or {}).get("link"))
    if with_model and info["model"]:
        try:
            blob = _get(STEP_URL.format(uuid=info["model"]["uuid"]), timeout=60)
            if blob[:12].startswith(b"ISO-10303"):
                model_dir().mkdir(parents=True, exist_ok=True)
                (model_dir() / f"{code}.step").write_bytes(blob)
                part.model = True
        except Exception:
            part.model = False
    try:
        from .lcsc import search_jlc
        hit = next((h for h in search_jlc(code, 5) if h["lcsc"] == code), None)
        if hit:
            part.jlc = hit.get("jlc_library")
            if hit.get("description") and len(part.description) < 20:
                part.description = hit["description"]
    except Exception:
        pass
    _meta_path(code).parent.mkdir(parents=True, exist_ok=True)
    _meta_path(code).write_text(json.dumps(asdict(part), indent=1, ensure_ascii=False), encoding="utf-8")
    return part


def copy_models(codes: list[str], dest: Path) -> list[str]:
    """Copy cached STEP models next to a KiCad project (footprints reference ${KIPRJMOD}/3dmodels)."""
    copied = []
    for code in sorted(set(codes)):
        src = model_dir() / f"{code}.step"
        if src.is_file():
            (dest / "3dmodels").mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / "3dmodels" / f"{code}.step")
            copied.append(code)
    return copied
