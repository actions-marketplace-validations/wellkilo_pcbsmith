"""Regenerate the GitHub Pages site data from the example builds.

    pcbsmith build examples/<name>.yaml        # for every example (fills build/)
    pip install pillow                         # image tooling, only needed here
    python scripts/build_site.py

Writes docs/assets/examples.js (specs + stats), compressed renders and schematics in
docs/assets/img/, and the social preview card docs/assets/og.png. Needs `pdftoppm`
(poppler) to rasterise the schematic PDFs.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps  # noqa: I001

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
EXAMPLES = ROOT / "examples"
OUT = ROOT / "docs" / "assets"
IMG = OUT / "img"

# display order + titles (the site is bilingual)
BOARDS = [
    ("esp32c3-weather", "ESP32-C3 weather station", "ESP32-C3 气象站"),
    ("esp32s3-4layer", "ESP32-S3 on 4 layers", "ESP32-S3 四层板"),
    ("stm32f103-usb", "STM32F103 USB board", "STM32F103 USB 开发板"),
    ("rp2040-minimal", "RP2040 minimal board", "RP2040 最小系统板"),
    ("ch340c-usb-uart", "CH340C USB-C to UART", "CH340C USB-C 转串口"),
    ("usb-c-led", "USB-C 3.3 V supply", "USB-C 3.3V 电源板"),
    ("ne555-blinker", "NE555 LED blinker", "NE555 LED 闪烁灯"),
    ("lipo-charger", "LiPo charger", "锂电池充电板"),
    ("motor-driver", "Dual motor driver", "双路电机驱动"),
]
SUMMARY_ZH = {
    "esp32c3-weather": "ESP32-C3-WROOM-02 + BME280 Wi-Fi 气象站，USB-C 供电并直接通过原生 USB 烧录。",
    "rp2040-minimal": "RP2040 + 16 MB QSPI Flash 最小系统板：USB-C、12 MHz 晶振、1.1 V 内核、SWD 和 GPIO 排针。",
    "ch340c-usb-uart": "CH340C USB 转串口模块，带自动复位 DTR 线和 3.3 V 稳压输出。",
    "usb-c-led": "USB-C 5 V 输入，AMS1117 稳压到 3.3 V，带电源指示灯、排针和安装孔。",
    "ne555-blinker": "经典 NE555 无稳态多谐振荡器，让 LED 以约 1.4 Hz 闪烁，5～12 V 供电。",
    "esp32s3-4layer": "ESP32-S3-WROOM-1 四层板：USB-C + USBLC6 静电保护，90 Ω 等长 USB 差分对走在完整地平面上，元件双面放置。",
    "stm32f103-usb": "STM32F103C8T6 + USB-C 全速设备：AP2112K 3.3 V 稳压、8 MHz 晶振、SWD、复位按键和 LED。",
    "lipo-charger": "USB-C 供电的 MCP73831 单节锂电池充电板（500 mA），带充电指示灯和 JST-PH 电池座。",
    "motor-driver": "TB6612FNG 双路直流电机驱动（每路 1.2 A），接线端子接电机和电源，排针接控制信号。",
}


def render_transparent(board: Path, dest_png: Path, view: str) -> Path:
    """Re-render a built board with a transparent background (floats on the dark site)."""
    from pcbsmith.kicad import KiCadCli
    cli = KiCadCli.detect()
    if view == "iso":
        cli.render(board, dest_png, side="top", rotate="-35,0,30", zoom=0.85, quality="high",
                   width=1800, height=1350, background="transparent")
    else:   # "top" or "bottom"
        cli.render(board, dest_png, side=view, zoom=0.95, quality="high", width=1800, height=1350,
                   background="transparent")
    return dest_png


def save_webp(src: Path, dest: Path, width: int) -> tuple[int, int]:
    im = Image.open(src).convert("RGBA")
    bbox = im.getchannel("A").getbbox()          # crop to the board itself
    if bbox:
        pad = 24
        l, t, r, b = bbox
        im = im.crop((max(0, l - pad), max(0, t - pad), min(im.width, r + pad), min(im.height, b + pad)))
    if im.width > width:
        im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
    im.save(dest, "WEBP", quality=86, method=6)
    return im.size


def _content_bbox(im: Image.Image):
    """Bounding box of pixels that differ from the (vertical gradient) background."""
    w, h = im.size
    px = im.load()
    left_col = [px[1, y] for y in range(h)]
    xs, ys = [], []
    step = 2
    for y in range(0, h, step):
        br, bgc, bb = left_col[y]
        for x in range(0, w, step):
            r, g, b = px[x, y]
            if abs(r - br) + abs(g - bgc) + abs(b - bb) > 40:
                xs.append(x)
                ys.append(y)
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def schematic_png(pdf: Path, dest: Path) -> tuple[int, int] | None:
    if not shutil.which("pdftoppm"):
        print("pdftoppm not found; skipping schematic images", file=sys.stderr)
        return None
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp) / "sch"
        subprocess.run(["pdftoppm", "-png", "-r", "150", "-singlefile", str(pdf), str(base)], check=True)
        im = Image.open(str(base) + ".png").convert("RGB")
        # crop to the drawing content (the sheet has wide empty margins)
        gray = ImageOps.grayscale(im)
        inv = ImageOps.invert(gray).point(lambda v: 255 if v > 40 else 0)
        bbox = inv.getbbox()
        if bbox:
            l, t, r, b = bbox
            im = im.crop((max(0, l - 20), max(0, t - 20), min(im.width, r + 20), min(im.height, b + 20)))
        if im.width > 1800:
            im = im.resize((1800, round(im.height * 1800 / im.width)), Image.LANCZOS)
        im.save(dest, "WEBP", quality=90, method=6)
        return im.size


def og_card(hero: Path, dest: Path) -> None:
    W, H = 1200, 630
    card = Image.new("RGBA", (W, H), (9, 16, 13, 255))
    draw = ImageDraw.Draw(card)
    # faint grid + a green glow behind the board
    for x in range(0, W, 30):
        draw.line([(x, 0), (x, H)], fill=(14, 26, 21, 255))
    for y in range(0, H, 30):
        draw.line([(0, y), (W, y)], fill=(14, 26, 21, 255))
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for i in range(60, 0, -1):
        a = int(70 * (1 - i / 60) ** 2)
        gd.ellipse([(860 - i * 5, 330 - i * 4), (860 + i * 5, 330 + i * 4)], fill=(31, 160, 100, a))
    card = Image.alpha_composite(card, glow)
    board = Image.open(hero).convert("RGBA")
    bbox = board.getchannel("A").getbbox()
    if bbox:
        board = board.crop(bbox)
    board.thumbnail((600, 500), Image.LANCZOS)
    card.alpha_composite(board, (W - board.width - 36, (H - board.height) // 2 + 10))
    draw = ImageDraw.Draw(card)

    def font(size: int, bold: bool = True):
        for name in ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf",):
            for base in ("/usr/share/fonts/truetype/dejavu", "/Library/Fonts", "C:/Windows/Fonts"):
                p = Path(base) / name
                if p.is_file():
                    return ImageFont.truetype(str(p), size)
        return ImageFont.load_default()

    draw.text((64, 110), "pcbsmith", font=font(76), fill=(236, 245, 240))
    draw.text((66, 214), "Describe a circuit.", font=font(34), fill=(61, 220, 151))
    draw.text((66, 260), "Get a board you can order.", font=font(34), fill=(242, 179, 102))
    lines = ["Open-source text-to-PCB for AI agents", "auto-placement · autorouting",
             "KiCad DRC + ERC · schematic", "Gerbers · BOM · CPL for JLCPCB"]
    for i, ln in enumerate(lines):
        draw.text((68, 340 + i * 36), ln, font=font(23, bold=False), fill=(150, 175, 165))
    draw.rounded_rectangle([(64, 516), (448, 566)], radius=25, outline=(61, 220, 151), width=2)
    draw.text((86, 529), "github.com/wellkilo/pcbsmith", font=font(21, bold=False), fill=(214, 236, 226))
    card.convert("RGB").save(dest, "PNG", optimize=True)


def main() -> int:
    IMG.mkdir(parents=True, exist_ok=True)
    data = []
    for key, title_en, title_zh in BOARDS:
        spec = (EXAMPLES / f"{key}.yaml").read_text(encoding="utf-8")
        rep_path = BUILD / key / "report.json"
        if not rep_path.is_file():
            print(f"missing {rep_path}; run `pcbsmith build examples/{key}.yaml` first", file=sys.stderr)
            return 1
        rep = json.loads(rep_path.read_text(encoding="utf-8"))
        views = {}
        board = BUILD / key / f"{key}.kicad_pcb"
        with tempfile.TemporaryDirectory(dir=BUILD / key) as tmp:
            # boards with parts on the back also get a bottom view
            for view in ("iso", "top") + (("bottom",) if "side: bottom" in spec else ()):
                png = render_transparent(board, Path(tmp) / f"{view}.png", view)
                dest = IMG / f"{key}-{view}.webp"
                w, h = save_webp(png, dest, 1400)
                views[view] = {"src": f"assets/img/{dest.name}", "w": w, "h": h}
                if key == "esp32c3-weather" and view == "iso":
                    shutil.copy(png, BUILD / key / "hero-transparent.png")
        pdf = BUILD / key / f"{key}-schematic.pdf"
        if pdf.is_file():
            dest = IMG / f"{key}-sch.webp"
            size = schematic_png(pdf, dest)
            if size:
                views["sch"] = {"src": f"assets/img/{dest.name}", "w": size[0], "h": size[1]}
        total = round(sum(s["seconds"] for s in rep["stages"]))
        data.append({
            "key": key, "title": {"en": title_en, "zh": title_zh},
            "summary": {"en": rep.get("description") or "", "zh": SUMMARY_ZH.get(key, "")},
            "spec": spec,
            "stats": {"parts": rep["parts"]["count"], "width": rep["board"]["width_mm"],
                      "layers": rep["board"].get("layers", 2),
                      "height": rep["board"]["height_mm"], "vias": rep["routing"].get("vias"),
                      "track": rep["routing"].get("track_length_mm"), "drc": rep["drc"]["errors"],
                      "unconnected": rep["drc"]["unconnected"], "erc": (rep.get("erc") or {}).get("errors"),
                      "basic": rep["parts"]["jlc_basic"], "extended": rep["parts"]["jlc_extended"],
                      "seconds": total},
            "views": views,
        })
        print(f"{key}: {', '.join(views)}  ({total} s)")
    # descriptions live in the specs; pull them from there for the English summary
    import yaml
    for item in data:
        item["summary"]["en"] = (yaml.safe_load(item["spec"]) or {}).get("description", "")
    (OUT / "examples.js").write_text(
        "// generated by scripts/build_site.py -- do not edit by hand\n"
        "window.PCBSMITH_EXAMPLES = " + json.dumps(data, ensure_ascii=False, indent=1) + ";\n", encoding="utf-8")
    og_card(BUILD / "esp32c3-weather" / "hero-transparent.png", OUT / "og.png")
    print(f"wrote {OUT / 'examples.js'} and {OUT / 'og.png'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
