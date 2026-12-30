"""Regenerate the GitHub Pages site data from the example builds.

    pcbsmith build examples/<name>.yaml        # for every example (fills build/)
    pip install pillow                         # image tooling, only needed here
    python scripts/build_site.py              # --force re-renders images that look up to date

Writes docs/assets/examples.js (specs + stats), compressed renders and schematics in
docs/assets/img/, Draco-compressed 3-D models in docs/assets/glb/ (KiCad's GLB export; Node's npx
for gltf-transform), the social preview card docs/assets/og.png and docs/llms.txt / llms-full.txt. Needs `pdftoppm`
(poppler) to rasterise the schematic PDFs.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml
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
    ("macropad-32u4", "3×3 macropad (QMK)", "3×3 机械键盘小键盘（QMK）"),
    ("ortho-4x12", "48-key ortho keyboard", "48 键直列键盘"),
    ("ws2812-ring", "Round LED ring", "圆形 LED 灯环"),
    ("hex-led-tile", "Hexagonal LED tile", "六边形 LED 拼块"),
    ("heart-badge", "Heart badge (SVG outline)", "爱心徽章（SVG 板框）"),
    ("max2-cpld", "MAX II CPLD (BGA fan-out)", "MAX II CPLD（BGA 扇出）"),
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
    "macropad-32u4": "可直接刷 QMK 的 3×3 机械键盘小键盘：ATmega32U4、USB-C、旋钮编码器，每个按键一个二极管。",
    "ortho-4x12": "可直接刷 QMK 的 48 键直列（4×12，Planck 布局）键盘：ATmega32U4、USB-C，每个按键一个二极管。",
    "ws2812-ring": "50 mm 圆形板上的 12 颗 WS2812B 灯环，中间开 16 mm 圆孔，每颗灯一个去耦电容，排针可级联。",
    "hex-led-tile": "六边形板上的 7 颗 WS2812B，每颗灯一个去耦电容，左右两侧排针可以拼接级联。",
    "heart-badge": "爱心形 LED 徽章：板框直接用 SVG 路径数据画出，12 颗红色 LED 沿边排列，背面 CR2032 电池座，拨动开关供电。",
    "max2-cpld": "四层板上的 Altera MAX II CPLD（EPM240，1.0 mm 间距 BGA-100）：BGA 自动扇出，8 位 IO 总线做了等长，USB-C 供电，带 JTAG。",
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


def _mask_linear(color: str) -> list[float]:
    """The board's solder mask colour (pcbsmith.board.MASK_COLORS) in linear RGB, a bit darker than the
    print colour: in a web viewer the mask is lit directly, in KiCad's renders it sits on FR4."""
    from pcbsmith.board import MASK_COLORS
    hexa = MASK_COLORS.get(color, MASK_COLORS["green"]).lstrip("#")
    srgb = [int(hexa[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in srgb]
    return [round(c * (0.85 if color != "white" else 0.92), 4) for c in lin]


def board_glb(board: Path, dest: Path, color: str = "green", case: bool = False) -> Path | None:
    """Interactive 3-D model for the site: KiCad's GLB export with the materials tuned for a web
    viewer (KiCad's translucent mask and all-metal parts look washed out there), then Draco-compressed
    with gltf-transform (npx) when Node is available -- 3-4 MB becomes ~0.1-0.2 MB."""
    import struct

    from pcbsmith.kicad import KiCadCli
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=board.parent) as tmp:
        raw = Path(tmp) / "raw.glb"
        try:
            KiCadCli.detect().glb(board, raw)
        except RuntimeError as e:
            print(f"  glb export failed: {str(e)[:120]}", file=sys.stderr)
            return None
        data = raw.read_bytes()
        jlen = struct.unpack("<I", data[12:16])[0]
        gltf = json.loads(data[20:20 + jlen])
        mask = _mask_linear(color)
        # KiCad stacks mask and silkscreen 15-40 microns above the copper: from a few hundred mm away
        # that is below the depth-buffer resolution and the copper flickers through. Lift them a bit.
        for node in gltf.get("nodes", []):
            mesh = gltf["meshes"][node["mesh"]] if "mesh" in node else None
            name = (mesh or {}).get("name", "")
            lift = 0.0001 if name.endswith("_soldermask") else 0.00015 if name.endswith("_silkscreen") else 0
            if lift and "translation" not in node:
                acc = gltf["accessors"][mesh["primitives"][0]["attributes"]["POSITION"]]
                top = acc["max"][1] > 0.0008                    # above mid-board: the top side
                node["translation"] = [0.0, lift if top else -lift, 0.0]
        for m in gltf.get("materials", []):
            pbr = m.setdefault("pbrMetallicRoughness", {})
            r, g, b, a = pbr.get("baseColorFactor", [1, 1, 1, 1])
            # translucent layers: the silkscreen (white; black on white boards) and the solder mask
            silk = (max(r, g, b) < 0.2) if color == "white" else (min(r, g, b) > 0.8)
            if m.get("alphaMode") == "BLEND" and not silk:                            # solder mask
                # opaque: a translucent mask a few microns above the copper flickers (depth fighting)
                # in web viewers, worst on big dark boards
                m.pop("alphaMode", None)
                pbr.update(baseColorFactor=[*mask, 1.0], metallicFactor=0.0, roughnessFactor=0.38)
            elif "metallicFactor" not in pbr:
                # KiCad leaves part materials at the glTF default (fully metallic, fully rough), which
                # renders muddy: make bright greys (pins, shields) metal, everything else plastic
                metal = min(r, g, b) > 0.35 and max(r, g, b) - min(r, g, b) < 0.12
                pbr.update(metallicFactor=0.85 if metal else 0.0, roughnessFactor=0.35 if metal else 0.55)
        rest = data[20 + jlen:]
        if case:
            blen = struct.unpack("<I", rest[:4])[0]
            blob = add_case(board, gltf, rest[8:8 + blen], Path(tmp))
            if blob is None:
                return None
            rest = struct.pack("<II", len(blob), 0x004E4942) + blob
        js = json.dumps(gltf, separators=(",", ":")).encode()
        js += b" " * (-len(js) % 4)
        body = struct.pack("<II", len(js), 0x4E4F534A) + js + rest
        fixed = Path(tmp) / "fixed.glb"
        fixed.write_bytes(struct.pack("<III", 0x46546C67, 2, 12 + len(body)) + body)
        if shutil.which("npx"):
            # no palette texture: it is lossy-compressed and smears the colours; plain factors are exact
            r = subprocess.run(["npx", "-y", "@gltf-transform/cli@4", "optimize", str(fixed), str(dest),
                                "--compress", "draco", "--palette", "false", "--texture-compress", "false",
                                "--instance", "false"],     # model-viewer fails on some instanced meshes
                               capture_output=True, text=True)
            if r.returncode == 0 and dest.is_file():
                return dest
            print(f"  gltf-transform failed, keeping the uncompressed model: {r.stderr[-200:]}", file=sys.stderr)
        shutil.copy(fixed, dest)
        return dest


# boards shown in their printed case too (`pcbsmith case`); keyboards need a plate, not a box
CASES = {"esp32c3-weather", "esp32s3-4layer", "stm32f103-usb", "rp2040-minimal", "ch340c-usb-uart", "usb-c-led",
         "ne555-blinker", "lipo-charger", "motor-driver", "ws2812-ring"}


def _stl_triangles(path: Path) -> list[tuple[tuple[float, float, float], ...]]:
    import re
    import struct
    data = path.read_bytes()
    if data[:5] == b"solid" and b"facet" in data[:300]:
        v = [tuple(map(float, m)) for m in re.findall(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data)]
    else:
        v = []
        for i in range(struct.unpack("<I", data[80:84])[0]):
            f = struct.unpack("<12f", data[84 + i * 50:132 + i * 50])
            v += [f[3:6], f[6:9], f[9:12]]
    return [tuple(v[i:i + 3]) for i in range(0, len(v) - 2, 3)]


def add_case(board: Path, gltf: dict, blob: bytes, tmp: Path, lift: float = 22.0) -> bytes | None:
    """Put the board's printed case into its GLB: the base around the board and the lid lifted above
    it, translucent. Returns the new binary chunk (gltf is updated in place), None without OpenSCAD."""
    import re
    import struct

    from pcbsmith.case import write_case
    from pcbsmith.kicadboard import read_board
    res = write_case(board, out=tmp / "case.scad", stl=True)
    if len(res["stl"]) != 2:
        print(f"  case: no STL ({'; '.join(res['notes'])[:160]})", file=sys.stderr)
        return None
    text = (tmp / "case.scad").read_text(encoding="utf-8")
    v = {k: float(re.search(rf"^{k} = ([\d.]+);", text, re.M).group(1)) for k in ("floor_t", "below", "board_t", "above")}
    zb = v["floor_t"] + v["below"]
    height = zb + v["board_t"] + v["above"]
    # where the GLB has the board: match a footprint node with the board file's position of that part
    parts = read_board(board).parts
    ox = oz = None
    for node in gltf.get("nodes", []):
        p = parts.get(node.get("name", ""))
        if p is not None and "translation" in node:
            ox, oz = node["translation"][0] * 1000 - p.x, node["translation"][2] * 1000 - p.y
            break
    if ox is None:
        return None

    def mesh(tris, place) -> tuple[bytes, list[float], list[float], int]:
        out, lo, hi = bytearray(), [1e9] * 3, [-1e9] * 3
        pos, nrm = [], []
        for t in tris:
            q = [place(*p) for p in t]
            u = [q[1][i] - q[0][i] for i in range(3)]
            w = [q[2][i] - q[0][i] for i in range(3)]
            n = (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0])
            ln = (n[0] ** 2 + n[1] ** 2 + n[2] ** 2) ** 0.5 or 1.0
            for p in q:
                pos.append(p)
                nrm.append((n[0] / ln, n[1] / ln, n[2] / ln))
                for i in range(3):
                    lo[i], hi[i] = min(lo[i], p[i]), max(hi[i], p[i])
        for p in pos:
            out += struct.pack("<3f", *p)
        for n in nrm:
            out += struct.pack("<3f", *n)
        return bytes(out), lo, hi, len(pos)

    def base_at(x, y, z):                 # OpenSCAD (y up, z from the case bottom) -> glTF metres, y up
        return ((x + ox) / 1000, (z - zb) / 1000, (-y + oz) / 1000)

    def lid_at(x, y, z):                  # the lid prints upside down: turn it over onto the base, lifted
        return ((x + ox) / 1000, (height + v["floor_t"] - z - zb + lift) / 1000, (-y + oz) / 1000)

    blob = blob + b"\0" * (-len(blob) % 4)
    mats = gltf.setdefault("materials", [])
    for name, stl, place, color in (("case base", "case-base.stl", base_at, [0.55, 0.57, 0.61, 1.0]),
                                    ("case lid", "case-lid.stl", lid_at, [0.35, 0.55, 0.95, 0.45])):
        data, lo, hi, count = mesh(_stl_triangles(tmp / stl), place)
        views = gltf.setdefault("bufferViews", [])
        accs = gltf.setdefault("accessors", [])
        half = len(data) // 2
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": half, "target": 34962})
        accs.append({"bufferView": len(views) - 1, "componentType": 5126, "count": count, "type": "VEC3",
                     "min": lo, "max": hi})
        views.append({"buffer": 0, "byteOffset": len(blob) + half, "byteLength": half, "target": 34962})
        accs.append({"bufferView": len(views) - 1, "componentType": 5126, "count": count, "type": "VEC3"})
        blob += data
        mat = {"name": name, "doubleSided": True,
               "pbrMetallicRoughness": {"baseColorFactor": color, "metallicFactor": 0.0, "roughnessFactor": 0.6}}
        if color[3] < 1:
            mat["alphaMode"] = "BLEND"
        mats.append(mat)
        gltf.setdefault("meshes", []).append({"name": name, "primitives": [{
            "attributes": {"POSITION": len(accs) - 2, "NORMAL": len(accs) - 1}, "material": len(mats) - 1}]})
        gltf["nodes"].append({"name": name, "mesh": len(gltf["meshes"]) - 1})
        gltf["scenes"][gltf.get("scene", 0)]["nodes"].append(len(gltf["nodes"]) - 1)
    gltf["buffers"][0]["byteLength"] = len(blob)
    return blob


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
    def cut(img: Image.Image, box: tuple[int, int]) -> Image.Image:
        bbox = img.getchannel("A").getbbox()
        img = img.crop(bbox) if bbox else img
        img.thumbnail(box, Image.LANCZOS)
        return img

    trio = [IMG / f"{k}-iso.webp" for k in ("macropad-32u4", "ws2812-ring")]
    if all(f.is_file() for f in trio):
        # the board range in one picture: a keyboard, a round LED ring and the ESP32 board in front
        pad = cut(Image.open(trio[0]).convert("RGBA"), (330, 330))
        ring = cut(Image.open(trio[1]).convert("RGBA"), (300, 260))
        main = cut(Image.open(hero).convert("RGBA"), (420, 330))
        card.alpha_composite(pad, (W - pad.width - 40, 36))
        card.alpha_composite(ring, (W - 620, 40))
        card.alpha_composite(main, (W - main.width - 150, H - main.height - 40))
    else:
        board = cut(Image.open(hero).convert("RGBA"), (600, 500))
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


def schema_json() -> None:
    """docs/schema.json: the spec's JSON schema, for editors (`# yaml-language-server: $schema=...`)."""
    from pcbsmith.schema import spec_json_schema
    (ROOT / "docs" / "schema.json").write_text(json.dumps(spec_json_schema(), indent=1) + "\n", encoding="utf-8")


def llms_txt() -> None:
    """docs/llms.txt (what pcbsmith is, for AI agents) and docs/llms-full.txt (the spec reference, the
    curated parts with their pin names, and an example) -- what an agent needs to write a spec."""
    from pcbsmith.playground import catalog
    from pcbsmith.schema import SPEC_REFERENCE
    site = "https://wellkilo.github.io/pcbsmith"
    n = len(list(EXAMPLES.glob("*.yaml")))
    (ROOT / "docs" / "llms.txt").write_text(f"""# pcbsmith

> Open-source text-to-PCB engine for AI agents: a short YAML spec becomes a placed, autorouted,
> DRC-clean KiCad 10 board with schematic, Gerbers, BOM and CPL for JLCPCB.

- Install: `pip install pcbsmith && pcbsmith setup` (needs KiCad 9/10, or Docker)
- Write a spec, then `pcbsmith check board.yaml --json` (fast, fix every error) and
  `pcbsmith build board.yaml --json` (placement, routing, DRC/ERC, fab files)
- MCP server: `claude mcp add pcbsmith -- pcbsmith mcp`; Claude Code skill in skills/pcbsmith
- The board is a draft until a person signs it off: tell the user what `scope` and `review` in the
  report say and point them to build/<name>/<name>-review.html (the checklist for this board); the
  sign-off (`pcbsmith signoff`) is theirs. For production, pin the version in the spec: `pcbsmith: "0.6"`.

## Docs

- [Spec reference, curated parts and an example]({site}/llms-full.txt): everything needed to write a spec
- [README](https://github.com/wellkilo/pcbsmith#readme): features, commands, how it works
- [Examples](https://github.com/wellkilo/pcbsmith/tree/main/examples): {n} specs that build DRC-clean
- [Playground]({site}/playground/): pcbsmith in the browser (validation + placement)
""", encoding="utf-8")
    example = (EXAMPLES / "esp32c3-weather.yaml").read_text(encoding="utf-8")
    (ROOT / "docs" / "llms-full.txt").write_text(
        "# pcbsmith -- writing a spec\n\n" + SPEC_REFERENCE + "\n\n## Curated parts (`part: <key>`)\n\n"
        "Pin names as listed; any other KiCad symbol works with `symbol: Lib:Name` "
        "(`pcbsmith parts show Lib:Name` lists its pins), any LCSC part with `lcsc: Cxxxx`.\n\n"
        + catalog() + "\n\n## Example (examples/esp32c3-weather.yaml)\n\n```yaml\n" + example + "```\n",
        encoding="utf-8")


def fab_zip(key: str, dest: Path) -> Path | None:
    """The files to order an example: Gerbers zip, BOM, CPL, the KiCad board and the report."""
    import zipfile
    b = BUILD / key
    files = [b / f"{key}-gerbers.zip", b / f"{key}-bom.csv", b / f"{key}-cpl.csv", b / f"{key}-assembly.pdf",
             b / f"{key}-assembly-bottom.pdf", b / f"{key}.kicad_pcb", b / "report.md"]
    if not files[0].is_file():
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    readme = (f"{key}: generated by pcbsmith from examples/{key}.yaml (https://github.com/wellkilo/pcbsmith).\n"
              "Upload the Gerbers zip to JLCPCB; for assembly add the BOM and CPL files.\n"
              "These boards are examples: DRC/ERC clean, but not tested as hardware -- review before ordering.\n")
    def add(z, name: str, data: bytes) -> None:   # fixed timestamps: the same files give the same zip
        info = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        z.writestr(info, data)

    entries = [("README.txt", readme.encode())] + [(f.name, f.read_bytes()) for f in files if f.is_file()]
    if dest.is_file():                       # same files: keep the zip as it is (no churn in git)
        try:
            with zipfile.ZipFile(dest) as old:
                if [(i.filename, old.read(i)) for i in old.infolist()] == entries:
                    return dest
        except (zipfile.BadZipFile, OSError):
            pass
    with zipfile.ZipFile(dest, "w") as z:
        for name, data in entries:
            add(z, name, data)
    return dest


def fresh(dest: Path, src: Path) -> bool:
    """An output newer than the board it came from is reused (pass --force to redo everything)."""
    return "--force" not in sys.argv and dest.is_file() and dest.stat().st_mtime > src.stat().st_mtime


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
        hero = BUILD / key / "hero-transparent.png"
        with tempfile.TemporaryDirectory(dir=BUILD / key) as tmp:
            # boards with parts on the back also get a bottom view
            for view in ("iso", "top") + (("bottom",) if "side: bottom" in spec else ()):
                dest = IMG / f"{key}-{view}.webp"
                if fresh(dest, board) and (view != "iso" or key != "esp32c3-weather" or fresh(hero, board)):
                    w, h = Image.open(dest).size
                else:
                    png = render_transparent(board, Path(tmp) / f"{view}.png", view)
                    w, h = save_webp(png, dest, 1400)
                    if key == "esp32c3-weather" and view == "iso":
                        shutil.copy(png, hero)
                views[view] = {"src": f"assets/img/{dest.name}", "w": w, "h": h}
        glb_dest = OUT / "glb" / f"{key}.glb"
        color = ((yaml.safe_load(spec) or {}).get("board") or {}).get("color", "green")
        glb = glb_dest if fresh(glb_dest, board) else board_glb(board, glb_dest, color)
        if glb:
            views["3d"] = {"src": f"assets/glb/{glb.name}"}
        if key in CASES:
            case_dest = OUT / "glb" / f"{key}-case.glb"
            cglb = case_dest if fresh(case_dest, board) else board_glb(board, case_dest, color, case=True)
            if cglb:
                views["case"] = {"src": f"assets/glb/{cglb.name}"}
        pdf = BUILD / key / f"{key}-schematic.pdf"
        if pdf.is_file():
            dest = IMG / f"{key}-sch.webp"
            size = Image.open(dest).size if fresh(dest, pdf) else schematic_png(pdf, dest)
            if size:
                views["sch"] = {"src": f"assets/img/{dest.name}", "w": size[0], "h": size[1]}
        fab = fab_zip(key, OUT / "fab" / f"{key}.zip")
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
            **({"fab": f"assets/fab/{fab.name}"} if fab else {}),
        })
        print(f"{key}: {', '.join(views)}  ({total} s)")
    # descriptions live in the specs; pull them from there for the English summary
    for item in data:
        item["summary"]["en"] = (yaml.safe_load(item["spec"]) or {}).get("description", "")
    (OUT / "examples.js").write_text(
        "// generated by scripts/build_site.py -- do not edit by hand\n"
        "window.PCBSMITH_EXAMPLES = " + json.dumps(data, ensure_ascii=False, indent=1) + ";\n", encoding="utf-8")
    og_card(BUILD / "esp32c3-weather" / "hero-transparent.png", OUT / "og.png")
    llms_txt()
    schema_json()
    print(f"wrote {OUT / 'examples.js'} and {OUT / 'og.png'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
