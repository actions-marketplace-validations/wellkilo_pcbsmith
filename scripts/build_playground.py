"""Build the in-browser playground (docs/playground/): a pcbsmith wheel for Pyodide, the subset of
the KiCad library the curated parts need, and the example specs.

    python scripts/build_playground.py        # needs the KiCad libraries (pcbsmith setup) and uv

The playground runs pcbsmith itself in the browser (Pyodide): spec validation, placement, the SVG
preview and an unrouted KiCad board. Routing, DRC and fab outputs need the CLI.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "playground"
sys.path.insert(0, str(ROOT / "src"))

from pcbsmith.kicadlib import KiCadLibrary, _symbol_blocks  # noqa: E402
from pcbsmith.parts import PartLibrary  # noqa: E402
from pcbsmith.placement import add_mounting_holes  # noqa: E402
from pcbsmith.spec import load_design  # noqa: E402
from pcbsmith.version import __version__  # noqa: E402

PYODIDE = "0.27.2"
EXAMPLES = [  # (file, title) -- specs that only use bundled parts
    ("esp32c3-weather", "ESP32-C3 weather station"), ("esp32s3-4layer", "ESP32-S3 on 4 layers"),
    ("bme280-probe", "BME280 I2C probe"),
    ("usb-c-led", "USB-C 3.3 V supply"), ("ch340c-usb-uart", "CH340C USB-C to UART"),
    ("stm32f103-usb", "STM32F103 USB board"), ("rp2040-minimal", "RP2040 minimal board"),
    ("ne555-blinker", "NE555 LED blinker"), ("ch32v003-blinky", "CH32V003 blinky"),
    ("lipo-charger", "LiPo charger"), ("motor-driver", "Dual motor driver"), ("ws2812-bar", "WS2812 LED bar"),
    ("macropad-32u4", "3x3 macropad (QMK)"), ("ortho-4x12", "48-key ortho keyboard (QMK)"),
    ("ws2812-ring", "Round WS2812 LED ring"), ("hex-led-tile", "Hexagonal LED tile"),
    ("heart-badge", "Heart badge (SVG outline)"), ("max2-cpld", "MAX II CPLD, BGA-100 on 4 layers"),
]


class Recorder(KiCadLibrary):
    """Remembers every footprint and symbol pcbsmith reads."""
    footprints: set[str] = set()
    symbols: set[str] = set()

    def footprint(self, lib_id):
        Recorder.footprints.add(lib_id)
        return super().footprint(lib_id)

    def symbol(self, lib_id):
        Recorder.symbols.add(lib_id)
        return super().symbol(lib_id)


def exercise(lib: Recorder) -> None:
    parts = PartLibrary()
    for key, e in parts.entries.items():
        kind = e.get("kind")
        variants: list[dict] = [{}]
        if kind in ("resistor", "capacitor"):
            variants = [{"value": v, "package": pkg} for pkg, data in e["packages"].items()
                        for v in list(data.get("values", {}))[:1]]
        elif kind == "led" and "colors" in e:
            variants = [{"color": c} for c in e["colors"]]
        elif e.get("footprint_pattern"):
            lo, hi = e.get("count_range", [1, 40])
            variants = [{"count": n} for n in range(max(lo, 1), min(hi, 20) + 1)]
            variants += [{"count": 2 * n, "rows": 2} for n in range(max(lo, 1), min(hi, 20) + 1)]
        for v in variants:
            try:
                rp = parts.resolve("X1", {"part": key, **v}, lib)
                lib.footprint(rp.footprint_id)
            except Exception as err:  # noqa: BLE001 -- some variants (e.g. 2-row x1) do not exist
                print(f"  skip {key} {v}: {err}", file=sys.stderr)
    for name, _ in EXAMPLES:
        d = load_design(ROOT / "examples" / f"{name}.yaml", kicad=lib, parts=parts)
        add_mounting_holes(d, lib)


def library_bundle(lib: Recorder) -> dict:
    fps = {}
    for lib_id in sorted(Recorder.footprints):
        path = lib.footprint_path(lib_id)
        if path.is_file():
            fps[lib_id] = path.read_text(encoding="utf-8")
    syms: dict[str, str] = {}
    by_lib: dict[str, set[str]] = {}
    for lib_id in Recorder.symbols:
        name_lib, name = lib_id.split(":", 1)
        by_lib.setdefault(name_lib, set()).add(name)
    for name_lib, names in sorted(by_lib.items()):
        text = (lib.sym_dir / f"{name_lib}.kicad_sym").read_text(encoding="utf-8")
        blocks = _symbol_blocks(text)
        head = text[:min(s for s, _ in blocks.values())]
        body = "".join("\t" + text[s:e].strip() + "\n" for n, (s, e) in blocks.items() if n in names)
        syms[name_lib] = head.rstrip() + "\n" + body + ")\n"
    return {"footprints": fps, "symbols": syms}


def build_wheel() -> str:
    for old in OUT.glob("pcbsmith-*.whl"):
        old.unlink()
    subprocess.run(["uv", "build", "--wheel", "--out-dir", str(OUT), str(ROOT)], check=True,
                   stdout=subprocess.DEVNULL)
    (OUT / ".gitignore").unlink(missing_ok=True)       # uv drops a "*" .gitignore into --out-dir
    (whl,) = OUT.glob("pcbsmith-*.whl")
    return whl.name


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path, help="use this prebuilt distribution instead of running uv")
    parser.add_argument("--reuse-library", action="store_true", help="reuse the checked-in KiCad library subset")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "kicadlib.json"
    if args.reuse_library:
        bundle = json.loads(path.read_text(encoding="utf-8"))
    else:
        lib = Recorder()
        exercise(lib)
        bundle = library_bundle(lib)
        path.write_text(json.dumps(bundle, separators=(",", ":")), encoding="utf-8")
    if args.wheel:
        wheel = args.wheel.name
        if wheel != f"pcbsmith-{__version__}-py3-none-any.whl":
            parser.error(f"expected the pcbsmith {__version__} wheel")
        shutil.copyfile(args.wheel, OUT / wheel)
        for old in OUT.glob("pcbsmith-*.whl"):
            if old.name != wheel:
                old.unlink()
    else:
        wheel = build_wheel()
    examples = [{"key": k, "title": t, "yaml": (ROOT / "examples" / f"{k}.yaml").read_text(encoding="utf-8")}
                for k, t in EXAMPLES]
    import hashlib
    build = hashlib.sha256((OUT / wheel).read_bytes() + (OUT / "kicadlib.json").read_bytes()).hexdigest()[:12]
    manifest = {"version": __version__, "wheel": wheel, "build": build, "pyodide": PYODIDE, "examples": examples}
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    size = (OUT / "kicadlib.json").stat().st_size / 1e6
    print(f"playground: {len(bundle['footprints'])} footprints, {len(bundle['symbols'])} symbol libraries "
          f"({size:.1f} MB), wheel {wheel}")
    shutil.copy(ROOT / "LICENSE", OUT / "LICENSE-pcbsmith.txt")
    (OUT / "KICAD-LIBRARIES.txt").write_text(KICAD_NOTICE, encoding="utf-8")
    return 0


KICAD_NOTICE = """kicadlib.json holds a subset of the KiCad footprint and symbol libraries
(https://gitlab.com/kicad/libraries), used by the playground to resolve pcbsmith's curated parts.

The KiCad libraries are licensed under CC-BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/),
with this exception: to the extent that the creation of electronic designs that use 'Licensed
Material' can be considered to be 'Adapted Material', the copyright holder waives article 3 of the
license with respect to these designs and any generated files which use data provided as part of
the 'Licensed Material'. (c) The KiCad library contributors.
"""


if __name__ == "__main__":
    raise SystemExit(main())
