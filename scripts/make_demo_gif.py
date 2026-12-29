"""Render the README demo GIF from a real build: spec -> placed -> routed -> schematic -> pour -> 3D.

    pcbsmith build examples/esp32c3-weather.yaml
    pip install pillow
    python scripts/make_demo_gif.py            # writes docs/images/demo.gif

Every frame comes from the actual example: the YAML is the real spec, the boards are KiCad
renders of the real placement / routing, the numbers come from report.json.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
KEY = "esp32c3-weather"
BUILD = ROOT / "build" / KEY
OUT = ROOT / "docs" / "images" / "demo.gif"
W, H = 960, 540
BG = (7, 13, 11)
PANEL = (6, 11, 9)
LINE = (28, 46, 39)
TEXT = (231, 241, 236)
MUTED = (143, 168, 158)
DIM = (95, 122, 111)
GREEN = (61, 220, 151)
COPPER = (242, 179, 102)
STEPS = ["spec", "place", "route", "schematic", "check", "ship"]


def font(size: int, mono: bool = False, bold: bool = False) -> ImageFont.FreeTypeFont:
    name = ("DejaVuSansMono" if mono else "DejaVuSans") + ("-Bold" if bold else "") + ".ttf"
    for base in ("/usr/share/fonts/truetype/dejavu", "/Library/Fonts", "C:/Windows/Fonts"):
        p = Path(base) / name
        if p.is_file():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


F_CODE = font(12, mono=True)
F_TERM = font(13, mono=True)
F_CAP = font(17, bold=True)
F_SUB = font(14)
F_STEP = font(12, bold=True)


# ------------------------------------------------------------------ board renders

def cached_renders(tmp: Path) -> dict[str, Image.Image]:
    """Renders are slow (~90 s); keep them in build/<example>/gif-cache between layout tweaks."""
    cache = BUILD / "gif-cache"
    names = ["placed", "routed", "final"] + [f"iso{i:02d}" for i in range(12)]
    stamp = (BUILD / f"{KEY}.kicad_pcb").stat().st_mtime
    if cache.is_dir() and all((cache / f"{n}.png").is_file() and (cache / f"{n}.png").stat().st_mtime > stamp
                              for n in names):
        return {n: Image.open(cache / f"{n}.png").convert("RGBA") for n in names}
    out = build_renders(tmp)
    cache.mkdir(exist_ok=True)
    for n, im in out.items():
        im.save(cache / f"{n}.png")
    return out


def build_renders(tmp: Path) -> dict[str, Image.Image]:
    """placed / routed / final top views (identically framed) + iso rotation frames."""
    from pcbsmith.board import BoardWriter, write_project
    from pcbsmith.dsn import read_ses
    from pcbsmith.kicad import KiCadCli
    from pcbsmith.kicadlib import KiCadLibrary
    from pcbsmith.placement import add_mounting_holes
    from pcbsmith.spec import load_design

    rep = json.loads((BUILD / "report.json").read_text())
    lib = KiCadLibrary()
    d = load_design(ROOT / "examples" / f"{KEY}.yaml", kicad=lib)
    add_mounting_holes(d, lib)
    d.board.width, d.board.height = rep["board"]["width_mm"], rep["board"]["height_mm"]
    for ref, p in rep["parts"]["placement"].items():
        c = d.components[ref]
        c.x, c.y, c.rot, c.placed = p["x"], p["y"], p["rot"], True
    ses = read_ses(BUILD / f"{KEY}.ses", d)
    work = tmp / "boards"
    work.mkdir()
    for name, tracks, vias in (("placed", [], []), ("routed", ses.tracks, ses.vias)):
        BoardWriter(d, tracks=tracks, vias=vias, zones=False).write(work / f"{name}.kicad_pcb")
        write_project(d, work / f"{name}.kicad_pro")
    shutil.copy(BUILD / f"{KEY}.kicad_pcb", work / "final.kicad_pcb")
    shutil.copy(BUILD / f"{KEY}.kicad_pro", work / "final.kicad_pro")

    cli = KiCadCli.detect()
    out: dict[str, Image.Image] = {}
    for name in ("placed", "routed", "final"):
        png = work / f"{name}.png"
        cli.render(work / f"{name}.kicad_pcb", png, side="top", zoom=0.95, quality="high", width=1500,
                   height=1125, background="transparent")
        out[name] = Image.open(png).convert("RGBA")
    bbox = out["final"].getchannel("A").getbbox()
    for name in ("placed", "routed", "final"):
        out[name] = out[name].crop(bbox)
    for i, z in enumerate(range(30, 30 + 360, 30)):
        png = work / f"iso{i:02d}.png"
        cli.render(work / "final.kicad_pcb", png, side="top", rotate=f"-38,0,{z}", zoom=0.8, quality="high",
                   width=1100, height=900, background="transparent")
        out[f"iso{i:02d}"] = Image.open(png).convert("RGBA")
        print(f"  iso frame {i + 1}/12", file=sys.stderr)
    return out


# ------------------------------------------------------------------ drawing helpers

def base_frame() -> Image.Image:
    im = Image.new("RGBA", (W, H), BG + (255,))
    d = ImageDraw.Draw(im)
    for x in range(0, W, 24):
        d.line([(x, 0), (x, H)], fill=(10, 19, 16, 255))
    for y in range(0, H, 24):
        d.line([(0, y), (W, y)], fill=(10, 19, 16, 255))
    return im


def glow(im: Image.Image, cx: int, cy: int, rx: int, ry: int, color=(31, 160, 100), strength: int = 60):
    g = Image.new("RGBA", im.size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(g)
    for i in range(40, 0, -1):
        a = int(strength * (1 - i / 40) ** 2)
        gd.ellipse([(cx - rx * i / 40, cy - ry * i / 40), (cx + rx * i / 40, cy + ry * i / 40)], fill=color + (a,))
    im.alpha_composite(g)


def steps_bar(im: Image.Image, active: int):
    d = ImageDraw.Draw(im)
    x = 24
    for i, s in enumerate(STEPS):
        label = f"{i + 1} {s}"
        w = d.textlength(label, font=F_STEP) + 20
        on = i == active
        done = i < active
        fill = (16, 40, 30, 255) if on else (10, 18, 15, 255)
        outline = GREEN if on else ((40, 90, 66) if done else LINE)
        d.rounded_rectangle([(x, 16), (x + w, 40)], radius=12, fill=fill, outline=outline, width=1)
        d.text((x + 10, 21), label, font=F_STEP, fill=GREEN if (on or done) else DIM)
        x += w + 8
    d.text((W - 24 - d.textlength("pcbsmith", font=F_CAP), 17), "pcbsmith", font=F_CAP, fill=TEXT)


def window(im: Image.Image, box, title: str):
    d = ImageDraw.Draw(im)
    x0, y0, x1, y1 = box
    d.rounded_rectangle(box, radius=12, fill=PANEL + (255,), outline=(36, 57, 47), width=1)
    d.rounded_rectangle([(x0, y0), (x1, y0 + 30)], radius=12, fill=(11, 21, 18, 255))
    d.rectangle([(x0, y0 + 18), (x1, y0 + 30)], fill=(11, 21, 18, 255))
    for i, c in enumerate([(242, 107, 91), (242, 179, 102), (61, 220, 151)]):
        d.ellipse([(x0 + 14 + i * 16, y0 + 11), (x0 + 24 + i * 16, y0 + 21)], fill=c)
    d.text((x0 + 70, y0 + 8), title, font=F_TERM, fill=DIM)


YAML_KEY = re.compile(r"^(\s*)([^\s:#][^:]*?)(:)(.*)$")
REF = re.compile(r"\b[A-Z]{1,3}\d+\.[\w+\-/]+")


def draw_yaml_line(d: ImageDraw.ImageDraw, x: float, y: float, line: str):
    comment = ""
    if "#" in line:
        idx = line.index("#")
        line, comment = line[:idx], line[idx:]
    m = YAML_KEY.match(line)
    parts = []
    if m:
        parts += [(m.group(1), TEXT), (m.group(2), (127, 230, 184)), (m.group(3), DIM)]
        rest = m.group(4)
    else:
        rest = line
    pos = 0
    for r in REF.finditer(rest):
        parts.append((rest[pos:r.start()], (207, 227, 218)))
        parts.append((r.group(0), COPPER))
        pos = r.end()
    parts.append((rest[pos:], (207, 227, 218)))
    if comment:
        parts.append((comment, DIM))
    for text, col in parts:
        if text:
            d.text((x, y), text, font=F_CODE, fill=col)
            x += d.textlength(text, font=F_CODE)


def paste_center(im: Image.Image, src: Image.Image, box, shadow: bool = True):
    x0, y0, x1, y1 = box
    s = src.copy()
    s.thumbnail((x1 - x0, y1 - y0), Image.LANCZOS)
    px, py = x0 + (x1 - x0 - s.width) // 2, y0 + (y1 - y0 - s.height) // 2
    if shadow and s.mode == "RGBA":
        sh = Image.new("RGBA", s.size, (0, 0, 0, 0))
        sh.putalpha(s.getchannel("A").point(lambda v: int(v * 0.55)))
        blurred = Image.new("RGBA", im.size, (0, 0, 0, 0))
        blurred.alpha_composite(sh, (px + 6, py + 14))
        from PIL import ImageFilter
        im.alpha_composite(blurred.filter(ImageFilter.GaussianBlur(10)))
    im.alpha_composite(s.convert("RGBA"), (px, py))


def caption(im: Image.Image, title: str, sub: str, x: int, y: int):
    d = ImageDraw.Draw(im)
    d.text((x, y), title, font=F_CAP, fill=TEXT)
    d.text((x, y + 26), sub, font=F_SUB, fill=MUTED)


# ------------------------------------------------------------------ scenes

def main() -> int:
    if not (BUILD / "report.json").is_file():
        print(f"run `pcbsmith build examples/{KEY}.yaml` first", file=sys.stderr)
        return 1
    rep = json.loads((BUILD / "report.json").read_text())
    spec_lines = [ln.rstrip() for ln in (ROOT / "examples" / f"{KEY}.yaml").read_text().splitlines()
                  if ln.strip() and not ln.lstrip().startswith("#")]
    sch_path = ROOT / "docs" / "assets" / "img" / f"{KEY}-sch.webp"
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as tmp:
        r = cached_renders(Path(tmp))
    sch = Image.open(sch_path).convert("RGBA") if sch_path.is_file() else None

    frames: list[tuple[Image.Image, int]] = []
    left = (24, 56, 456, 516)
    right = (480, 56, 936, 516)
    stats = (f"{rep['parts']['count']} parts · {rep['board']['width_mm']:g}×{rep['board']['height_mm']:g} mm · "
             f"{rep['routing']['track_length_mm']:g} mm track · {rep['routing']['vias']} vias")

    # 1. title card
    im = base_frame()
    glow(im, W // 2, 330, 460, 220)
    paste_center(im, r["iso00"], (210, 180, 750, 535))
    d = ImageDraw.Draw(im)
    for txt, f, col, y in (("pcbsmith", font(54, bold=True), TEXT, 40),
                           ("Describe a circuit. Get a board you can order.", font(24, bold=True), GREEN, 112),
                           ("open-source text-to-PCB for AI agents", F_SUB, MUTED, 152)):
        d.text(((W - d.textlength(txt, font=f)) / 2, y), txt, font=f, fill=col)
    frames.append((im, 2200))

    # 2. the spec, typed in
    shown = 0
    visible = 29
    while shown < len(spec_lines):
        shown = min(len(spec_lines), shown + 3)
        im = base_frame()
        steps_bar(im, 0)
        window(im, left, f"examples/{KEY}.yaml")
        d = ImageDraw.Draw(im)
        start = max(0, shown - visible)
        for i, ln in enumerate(spec_lines[start:shown]):
            draw_yaml_line(d, left[0] + 16, left[1] + 42 + i * 15, ln[:58])
        glow(im, 708, 290, 220, 150, strength=35)
        caption(im, "1. Write a short spec", "or let your AI agent write it for you", right[0] + 26, 210)
        d.text((right[0] + 26, 300), "parts:  curated or any KiCad symbol", font=F_SUB, fill=DIM)
        d.text((right[0] + 26, 322), "nets:   REF.PIN by pin name", font=F_SUB, fill=DIM)
        d.text((right[0] + 26, 344), "hints:  edge / near / at", font=F_SUB, fill=DIM)
        frames.append((im, 140))
    frames[-1] = (frames[-1][0], 1600)

    # 3. the build, with the board growing on the right
    term = [f"$ pcbsmith build examples/{KEY}.yaml", "  • placing parts", "  • routing with Freerouting",
            "  • drawing the schematic and running ERC", "  • running KiCad DRC (and filling zones)",
            "  • exporting Gerbers, drill, BOM and CPL", "  • rendering previews"]
    scenes = [
        (1, 1, r["placed"], "2. Auto-placement", "edge connectors face out, caps hug their pins", 1900),
        (2, 2, r["routed"], "3. Autorouting", f"{rep['routing']['track_length_mm']:g} mm of track, {rep['routing']['vias']} vias, 0 unrouted", 1900),
        (3, 3, sch, "4. Schematic + ERC", "real KiCad symbols, ERC 0 errors", 1900),
        (4, 4, r["final"], "5. GND pour + DRC", "JLCPCB rules: 0 errors, 0 unconnected", 1900),
        (5, 5, r["final"], "6. Gerbers · BOM · CPL", "upload the zip to JLCPCB and order", 1500),
    ]

    def build_frame(n_lines: int, step: int, img, title: str, sub: str, light: bool = False, done: bool = False):
        im = base_frame()
        steps_bar(im, step)
        window(im, left, "terminal")
        d = ImageDraw.Draw(im)
        for i, ln in enumerate(term[:n_lines]):
            col = TEXT if i == 0 else MUTED
            if i == 0:
                d.text((left[0] + 16, left[1] + 44), "$", font=F_TERM, fill=GREEN)
                d.text((left[0] + 30, left[1] + 44), ln[2:], font=F_TERM, fill=col)
            else:
                d.text((left[0] + 16, left[1] + 44 + i * 22), ln, font=F_TERM, fill=col)
        if done:
            y = left[1] + 44 + len(term) * 22 + 8
            d.text((left[0] + 16, y), "✓ 0 DRC errors · 0 ERC errors", font=font(14, mono=True, bold=True), fill=GREEN)
            for j, (k, v) in enumerate((("gerbers_zip", "…-gerbers.zip"), ("bom", "…-bom.csv"), ("cpl", "…-cpl.csv"),
                                        ("kicad_pcb", "…weather.kicad_pcb"), ("schematic", "…-schematic.pdf"))):
                d.text((left[0] + 28, y + 30 + j * 21), k, font=F_TERM, fill=COPPER)
                d.text((left[0] + 150, y + 30 + j * 21), v, font=F_TERM, fill=MUTED)
        box = (right[0] + 6, right[1] + 70, right[2] - 6, right[3] - 6)
        if img is not None:
            if light:
                dd = ImageDraw.Draw(im)
                dd.rounded_rectangle(box, radius=10, fill=(245, 244, 239, 255))
                inner = (box[0] + 8, box[1] + 8, box[2] - 8, box[3] - 8)
                paste_center(im, img, inner, shadow=False)
            else:
                glow(im, (box[0] + box[2]) // 2, (box[1] + box[3]) // 2, 210, 160, strength=45)
                paste_center(im, img, box)
        caption(im, title, sub, right[0] + 10, right[1] + 6)
        return im

    for n_lines, step, img, title, sub, dur in scenes:
        frames.append((build_frame(n_lines + 1, step, img, title, sub, light=img is sch), dur))

    # 3D turn-table while "rendering previews"
    for i in range(12):
        im = build_frame(len(term), 5, r[f"iso{i:02d}"], "6. Ready to order", stats)
        frames.append((im, 110))
    frames.append((build_frame(len(term), 5, r["iso00"], "6. Ready to order", stats, done=True), 2600))

    # 4. end card
    im = base_frame()
    glow(im, W // 2, 290, 460, 210)
    paste_center(im, r["iso00"], (230, 120, 730, 448))
    d = ImageDraw.Draw(im)
    for txt, f, col, y in (("pcbsmith", font(44, bold=True), TEXT, 36),
                           ("text-to-PCB for AI agents · KiCad · JLCPCB", F_SUB, MUTED, 94),
                           ("github.com/wellkilo/pcbsmith", font(22, bold=True), GREEN, 458),
                           ("★ star it if it saves you an evening of EDA", F_SUB, COPPER, 494)):
        d.text(((W - d.textlength(txt, font=f)) / 2, y), txt, font=f, fill=col)
    frames.append((im, 3200))

    # one shared palette keeps colours stable between frames and the file small
    sample = Image.new("RGB", (W, H * 4))
    for k, idx in enumerate([0, len(frames) // 3, len(frames) - 8, len(frames) - 1]):
        sample.paste(frames[idx][0].convert("RGB"), (0, H * k))
    pal = sample.quantize(colors=200, method=Image.Quantize.MEDIANCUT)
    imgs = [f.convert("RGB").quantize(palette=pal, dither=Image.Dither.NONE) for f, _ in frames]
    durations = [dur for _, dur in frames]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    imgs[0].save(OUT, save_all=True, append_images=imgs[1:], duration=durations, loop=0, optimize=True,
                 disposal=1)
    print(f"wrote {OUT} ({OUT.stat().st_size / 1e6:.2f} MB, {len(imgs)} frames, "
          f"{sum(durations) / 1000:.1f} s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
