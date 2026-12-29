"""Render the README demo GIF from real builds: spec -> placed -> routed -> schematic -> pour -> 3D.

    pcbsmith build examples/esp32c3-weather.yaml
    pcbsmith build examples/esp32s3-4layer.yaml      # the closing "4 layers" scene
    pip install pillow                                # + ffmpeg on PATH for the best palette
    python scripts/make_demo_gif.py                   # writes docs/images/demo.gif

Every frame comes from the actual examples: the YAML is the real spec, the boards are KiCad
renders of the real placement / routing, the numbers come from report.json.

The GIF is drawn at 1600x900 -- twice the 800 px it is shown at in the README -- so it stays sharp
on high-DPI screens. ffmpeg's palettegen/paletteuse (error-diffusion dithering, only the changed
rectangle re-encoded per frame) keeps the 3D renders smooth; Pillow is the fallback.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
KEY = "esp32c3-weather"
KEY4 = "esp32s3-4layer"
BUILD = ROOT / "build" / KEY
BUILD4 = ROOT / "build" / KEY4
OUT = ROOT / "docs" / "images" / "demo.gif"

S = 5 / 3                       # layout is designed on a 960x540 grid, drawn at 1600x900
W, H = 1600, 900
BG = (7, 13, 11)
PANEL = (6, 11, 9)
LINE = (28, 46, 39)
TEXT = (231, 241, 236)
MUTED = (150, 175, 165)
DIM = (100, 128, 117)
GREEN = (61, 220, 151)
COPPER = (242, 179, 102)
STEPS = ["spec", "place", "route", "schematic", "check", "ship"]


def u(v: float) -> int:
    """Design units (960x540 grid) -> pixels."""
    return int(round(v * S))


def ub(box) -> tuple[int, int, int, int]:
    return tuple(u(v) for v in box)  # type: ignore[return-value]


FONT_DIRS = ("/usr/share/fonts/truetype/roboto/unhinted/RobotoTTF", "/usr/share/fonts/truetype/dejavu",
             "/Library/Fonts", "C:/Windows/Fonts")


def font(size: float, mono: bool = False, bold: bool = False) -> ImageFont.FreeTypeFont:
    if mono:
        names = ["DejaVuSansMono-Bold.ttf" if bold else "DejaVuSansMono.ttf"]
    else:
        names = ["Roboto-Bold.ttf" if bold else "Roboto-Regular.ttf",
                 "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"]
    for name in names:
        for base in FONT_DIRS:
            p = Path(base) / name
            if p.is_file():
                return ImageFont.truetype(str(p), u(size))
    return ImageFont.load_default()


def _dejavu() -> Path | None:
    for base in FONT_DIRS:
        p = Path(base) / "DejaVuSans.ttf"
        if p.is_file():
            return p
    return None


F_CODE = font(13.2, mono=True)
F_TERM = font(14, mono=True)
F_CAP = font(21, bold=True)
F_SUB = font(15.5)
F_STEP = font(12.5, bold=True)
F_SMALL = font(14)


# ------------------------------------------------------------------ board renders

def _load_design(key: str):
    from pcbsmith.kicadlib import KiCadLibrary
    from pcbsmith.placement import add_mounting_holes
    from pcbsmith.spec import load_design
    build = ROOT / "build" / key
    rep = json.loads((build / "report.json").read_text())
    lib = KiCadLibrary()
    d = load_design(ROOT / "examples" / f"{key}.yaml", kicad=lib)
    add_mounting_holes(d, lib)
    d.board.width, d.board.height = rep["board"]["width_mm"], rep["board"]["height_mm"]
    for ref, p in rep["parts"]["placement"].items():
        c = d.components[ref]
        c.x, c.y, c.rot, c.placed = p["x"], p["y"], p["rot"], True
    return d


NAMES = ["placed", "routed", "final"] + [f"iso{i:02d}" for i in range(12)] + ["l4_iso", "l4_bottom"]


def cached_renders(tmp: Path) -> dict[str, Image.Image]:
    """Renders are slow (several minutes); each one is kept in build/<example>/gif-cache-2x and
    reused while it is newer than the boards."""
    cache = BUILD / "gif-cache-2x"
    cache.mkdir(exist_ok=True)
    stamp = max((BUILD / f"{KEY}.kicad_pcb").stat().st_mtime, (BUILD4 / f"{KEY4}.kicad_pcb").stat().st_mtime)

    def fresh(n: str) -> bool:
        f = cache / f"{n}.png"
        return f.is_file() and f.stat().st_mtime > stamp

    if not all(fresh(n) for n in NAMES):
        build_renders(tmp, cache, skip={n for n in NAMES if fresh(n)})
    return {n: Image.open(cache / f"{n}.png").convert("RGBA") for n in NAMES}


def build_renders(tmp: Path, cache: Path, skip: set[str]) -> None:
    """placed / routed / final top views (identically framed), iso turn-table frames, and the
    4-layer board from the top (3D) and the back -- written to ``cache`` one by one."""
    from pcbsmith.board import BoardWriter, write_project
    from pcbsmith.dsn import read_ses
    from pcbsmith.kicad import KiCadCli

    d = _load_design(KEY)
    ses = read_ses(BUILD / f"{KEY}.ses", d)
    work = tmp / "boards"
    work.mkdir()
    for name, tracks, vias in (("placed", [], []), ("routed", ses.tracks, ses.vias)):
        BoardWriter(d, tracks=tracks, vias=vias, zones=False).write(work / f"{name}.kicad_pcb")
        write_project(d, work / f"{name}.kicad_pro")
    for src, name in ((BUILD / KEY, "final"), (BUILD4 / KEY4, "l4")):   # kicad-cli (Docker) sees one folder
        shutil.copy(src.with_suffix(".kicad_pcb"), work / f"{name}.kicad_pcb")
        shutil.copy(src.with_suffix(".kicad_pro"), work / f"{name}.kicad_pro")
        if (src.parent / "3dmodels").is_dir():       # ${KIPRJMOD}/3dmodels: pcbsmith's stand-in models
            shutil.copytree(src.parent / "3dmodels", work / "3dmodels", dirs_exist_ok=True)

    cli = KiCadCli.detect()

    def render(name: str, board: str, **kw) -> Image.Image:
        png = work / f"{name}.png"
        cli.render(work / f"{board}.kicad_pcb", png, quality="high", background="transparent", **kw)
        print(f"  rendered {name}", file=sys.stderr)
        return Image.open(png).convert("RGBA")

    tops = {}
    if not {"placed", "routed", "final"} <= skip:
        for name in ("placed", "routed", "final"):
            tops[name] = render(name, name, side="top", zoom=0.95, width=2400, height=1800)
        bbox = tops["final"].getchannel("A").getbbox()
        for name, im in tops.items():
            im.crop(bbox).save(cache / f"{name}.png")
    for i, z in enumerate(range(30, 30 + 360, 30)):
        if f"iso{i:02d}" not in skip:
            render(f"iso{i:02d}", "final", side="top", rotate=f"-38,0,{z}", zoom=0.8, width=1800,
                   height=1470).save(cache / f"iso{i:02d}.png")
    if "l4_iso" not in skip:
        render("l4_iso", "l4", side="top", rotate="-38,0,30", zoom=0.8, width=1800, height=1470).save(cache / "l4_iso.png")
    if "l4_bottom" not in skip:
        render("l4_bottom", "l4", side="bottom", zoom=0.95, width=1800, height=1350).save(cache / "l4_bottom.png")


# ------------------------------------------------------------------ drawing helpers

def base_frame() -> Image.Image:
    im = Image.new("RGBA", (W, H), BG + (255,))
    d = ImageDraw.Draw(im)
    for x in range(0, W, u(24)):
        d.line([(x, 0), (x, H)], fill=(10, 19, 16, 255), width=1)
    for y in range(0, H, u(24)):
        d.line([(0, y), (W, y)], fill=(10, 19, 16, 255), width=1)
    return im


def glow(im: Image.Image, cx: float, cy: float, rx: float, ry: float, color=(31, 160, 100), strength: int = 60):
    """Soft radial glow (design units)."""
    g = Image.new("RGBA", (W // 4, H // 4), (0, 0, 0, 0))
    gd = ImageDraw.Draw(g)
    k = S / 4
    for i in range(40, 0, -1):
        a = int(strength * (1 - i / 40) ** 2)
        gd.ellipse([(cx * k - rx * k * i / 40, cy * k - ry * k * i / 40),
                    (cx * k + rx * k * i / 40, cy * k + ry * k * i / 40)], fill=color + (a,))
    im.alpha_composite(g.resize((W, H), Image.BICUBIC).filter(ImageFilter.GaussianBlur(6)))


def steps_bar(im: Image.Image, active: int):
    d = ImageDraw.Draw(im)
    x = 24.0
    for i, s in enumerate(STEPS):
        label = f"{i + 1}  {s}"
        w = d.textlength(label, font=F_STEP) / S + 22
        on = i == active
        done = i < active
        fill = (16, 40, 30, 255) if on else (10, 18, 15, 255)
        outline = GREEN if on else ((40, 90, 66) if done else LINE)
        d.rounded_rectangle(ub((x, 15, x + w, 41)), radius=u(13), fill=fill, outline=outline, width=2)
        d.text((u(x + 11), u(28)), label, font=F_STEP, fill=GREEN if (on or done) else DIM, anchor="lm")
        x += w + 8
    d.text((W - u(24), u(28)), "pcbsmith", font=F_CAP, fill=TEXT, anchor="rm")


def window(im: Image.Image, box, title: str):
    d = ImageDraw.Draw(im)
    x0, y0, x1, y1 = box
    d.rounded_rectangle(ub(box), radius=u(12), fill=PANEL + (255,), outline=(36, 57, 47), width=2)
    d.rounded_rectangle(ub((x0, y0, x1, y0 + 30)), radius=u(12), fill=(11, 21, 18, 255))
    d.rectangle(ub((x0 + 1, y0 + 18, x1 - 1, y0 + 30)), fill=(11, 21, 18, 255))
    for i, c in enumerate([(242, 107, 91), (242, 179, 102), (61, 220, 151)]):
        d.ellipse(ub((x0 + 14 + i * 16, y0 + 10.5, x0 + 25 + i * 16, y0 + 21.5)), fill=c)
    d.text((u(x0 + 72), u(y0 + 16)), title, font=F_TERM, fill=DIM, anchor="lm")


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
        parts.append((rest[pos:r.start()], (210, 228, 220)))
        parts.append((r.group(0), COPPER))
        pos = r.end()
    parts.append((rest[pos:], (210, 228, 220)))
    if comment:
        parts.append((comment, DIM))
    px = u(x)
    for text, col in parts:
        if text:
            d.text((px, u(y)), text, font=F_CODE, fill=col)
            px += d.textlength(text, font=F_CODE)


def paste_center(im: Image.Image, src: Image.Image, box, shadow: bool = True):
    x0, y0, x1, y1 = ub(box)
    s = src.copy()
    s.thumbnail((x1 - x0, y1 - y0), Image.LANCZOS)
    px, py = x0 + (x1 - x0 - s.width) // 2, y0 + (y1 - y0 - s.height) // 2
    if shadow and s.mode == "RGBA":
        sh = Image.new("RGBA", s.size, (0, 0, 0, 0))
        sh.putalpha(s.getchannel("A").point(lambda v: int(v * 0.55)))
        blurred = Image.new("RGBA", im.size, (0, 0, 0, 0))
        blurred.alpha_composite(sh, (px + u(6), py + u(14)))
        im.alpha_composite(blurred.filter(ImageFilter.GaussianBlur(u(10))))
    im.alpha_composite(s.convert("RGBA"), (px, py))


def caption(im: Image.Image, title: str, sub: str, x: float, y: float):
    d = ImageDraw.Draw(im)
    d.text((u(x), u(y)), title, font=F_CAP, fill=TEXT)
    d.text((u(x), u(y + 30)), sub, font=F_SUB, fill=MUTED)


def centered(d: ImageDraw.ImageDraw, txt: str, f, col, y: float):
    d.text((W / 2, u(y)), txt, font=f, fill=col, anchor="mt")


# ------------------------------------------------------------------ encoding

def save_gif(frames: list[tuple[Image.Image, int]], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which("ffmpeg"):
        with tempfile.TemporaryDirectory() as tmp:
            tmpd = Path(tmp)
            lines = ["ffconcat version 1.0"]
            last = len(frames) - 1
            for i, (im, dur) in enumerate(frames):
                im.convert("RGB").save(tmpd / f"f{i:03d}.png")
                # the concat demuxer needs the last file listed twice, and the GIF muxer then shows
                # it twice with the same delay: give each copy half of the time
                lines += [f"file f{i:03d}.png", f"duration {(dur / 2 if i == last else dur) / 1000:.3f}"]
            lines += [f"file f{last:03d}.png"]
            (tmpd / "list.txt").write_text("\n".join(lines) + "\n")
            vf = ("split[a][b];[a]palettegen=max_colors=256:stats_mode=full[p];"
                  "[b][p]paletteuse=dither=sierra2_4a:diff_mode=rectangle")
            base = ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(tmpd / "list.txt"), "-vf", vf]
            for timing in (["-fps_mode", "vfr"], ["-vsync", "vfr"]):     # ffmpeg >= 5 / older
                if subprocess.run(base + timing + ["-loop", "0", str(out)]).returncode == 0:
                    return
            raise RuntimeError("ffmpeg could not write the GIF")
        return
    # Pillow fallback: one shared palette, dithered
    sample = Image.new("RGB", (W, H * 4))
    for k, idx in enumerate([0, len(frames) // 3, len(frames) - 8, len(frames) - 1]):
        sample.paste(frames[idx][0].convert("RGB"), (0, H * k))
    pal = sample.quantize(colors=255, method=Image.Quantize.MEDIANCUT)
    imgs = [f.convert("RGB").quantize(palette=pal, dither=Image.Dither.FLOYDSTEINBERG) for f, _ in frames]
    imgs[0].save(out, save_all=True, append_images=imgs[1:], duration=[d for _, d in frames], loop=0,
                 optimize=True, disposal=1)


# ------------------------------------------------------------------ scenes

def main() -> int:
    for build, key in ((BUILD, KEY), (BUILD4, KEY4)):
        if not (build / "report.json").is_file():
            print(f"run `pcbsmith build examples/{key}.yaml` first", file=sys.stderr)
            return 1
    rep = json.loads((BUILD / "report.json").read_text())
    rep4 = json.loads((BUILD4 / "report.json").read_text())
    spec_lines = [ln.rstrip() for ln in (ROOT / "examples" / f"{KEY}.yaml").read_text().splitlines()
                  if ln.strip() and not ln.lstrip().startswith("#")]
    sch_path = ROOT / "docs" / "assets" / "img" / f"{KEY}-sch.webp"
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as tmp:
        r = cached_renders(Path(tmp))
    sch = Image.open(sch_path).convert("RGBA") if sch_path.is_file() else None

    frames: list[tuple[Image.Image, int]] = []
    left = (24, 56, 456, 520)
    right = (480, 56, 936, 520)
    stats = (f"{rep['parts']['count']} parts · {rep['board']['width_mm']:g}×{rep['board']['height_mm']:g} mm · "
             f"{rep['routing']['track_length_mm']:g} mm track · {rep['routing']['vias']} vias")

    # 1. title card
    im = base_frame()
    glow(im, 480, 335, 470, 225)
    paste_center(im, r["iso00"], (200, 176, 760, 535))
    d = ImageDraw.Draw(im)
    centered(d, "pcbsmith", font(56, bold=True), TEXT, 34)
    centered(d, "Describe a circuit. Get a board you can order.", font(25, bold=True), GREEN, 106)
    centered(d, "open-source text-to-PCB for AI agents", font(16), MUTED, 146)
    frames.append((im, 2200))

    # 2. the spec, typed in
    shown = 0
    visible = 27
    while shown < len(spec_lines):
        shown = min(len(spec_lines), shown + 3)
        im = base_frame()
        steps_bar(im, 0)
        window(im, left, f"examples/{KEY}.yaml")
        d = ImageDraw.Draw(im)
        start = max(0, shown - visible)
        for i, ln in enumerate(spec_lines[start:shown]):
            if len(ln) > 54 and "#" in ln:          # drop a comment rather than cut it in half
                ln = ln[:ln.index("#")].rstrip()
            draw_yaml_line(d, left[0] + 16, left[1] + 42 + i * 15.8, ln[:54])
        glow(im, 708, 290, 220, 150, strength=35)
        caption(im, "1. Write a short spec", "or let your AI agent write it for you", right[0] + 26, 200)
        for j, (k, v) in enumerate((("parts", "curated, any KiCad symbol, any LCSC number"),
                                    ("nets", "REF.PIN by pin name"),
                                    ("hints", "edge / near / at / side"))):
            d.text((u(right[0] + 26), u(292 + j * 26)), k, font=F_SMALL, fill=COPPER)
            d.text((u(right[0] + 86), u(292 + j * 26)), v, font=F_SMALL, fill=DIM)
        frames.append((im, 140))
    frames[-1] = (frames[-1][0], 1700)

    # 3. the build, with the board growing on the right
    term = [f"$ pcbsmith build examples/{KEY}.yaml", "  • placing parts", "  • routing with Freerouting",
            "  • matching differential pair lengths", "  • drawing the schematic and running ERC",
            "  • running KiCad DRC (and filling zones)", "  • exporting Gerbers, drill, BOM and CPL",
            "  • rendering previews"]
    pairs = rep.get("diff_pairs") or []
    pair_txt = (f"USB pair length-matched (skew {pairs[0]['skew_mm']:g} mm)" if pairs else "")
    scenes = [
        (1, 1, r["placed"], "2. Auto-placement", "edge connectors face out, caps hug their pins", 1900),
        (3, 2, r["routed"], "3. Autorouting",
         f"{rep['routing']['track_length_mm']:g} mm of track, {rep['routing']['vias']} vias, 0 unrouted", 1900),
        (4, 3, sch, "4. Schematic + ERC", "real KiCad symbols, ERC 0 errors", 1900),
        (5, 4, r["final"], "5. GND pour + DRC", "JLCPCB rules: 0 errors, 0 unconnected", 1900),
        (6, 5, r["final"], "6. Gerbers · BOM · CPL", "upload the zip to JLCPCB and order", 1500),
    ]

    def build_frame(n_lines: int, step: int, img, title: str, sub: str, light: bool = False, done: bool = False):
        im = base_frame()
        steps_bar(im, step)
        window(im, left, "terminal")
        d = ImageDraw.Draw(im)
        y0 = left[1] + 46
        for i, ln in enumerate(term[:n_lines]):
            if i == 0:
                d.text((u(left[0] + 16), u(y0)), "$", font=F_TERM, fill=GREEN)
                d.text((u(left[0] + 30), u(y0)), ln[2:], font=F_TERM, fill=TEXT)
            else:
                d.text((u(left[0] + 16), u(y0 + i * 22)), ln, font=F_TERM, fill=MUTED)
        if done:
            y = y0 + len(term) * 22 + 10
            d.text((u(left[0] + 16), u(y)), "✓ DRC 0 errors · ERC 0 errors", font=font(14.5, mono=True, bold=True),
                   fill=GREEN)
            if pair_txt:
                d.text((u(left[0] + 16), u(y + 22)), "✓ " + pair_txt, font=font(13, mono=True), fill=GREEN)
            for j, (k, v) in enumerate((("gerbers_zip", "…-gerbers.zip"), ("bom", "…-bom.csv"), ("cpl", "…-cpl.csv"),
                                        ("kicad_pcb", "…weather.kicad_pcb"), ("schematic", "…-schematic.pdf"))):
                d.text((u(left[0] + 28), u(y + 52 + j * 21)), k, font=F_TERM, fill=COPPER)
                d.text((u(left[0] + 160), u(y + 52 + j * 21)), v, font=F_TERM, fill=MUTED)
        box = (right[0] + 6, right[1] + 74, right[2] - 6, right[3] - 6)
        if img is not None:
            if light:
                dd = ImageDraw.Draw(im)
                dd.rounded_rectangle(ub(box), radius=u(10), fill=(245, 244, 239, 255))
                inner = (box[0] + 8, box[1] + 8, box[2] - 8, box[3] - 8)
                paste_center(im, img, inner, shadow=False)
            else:
                glow(im, (box[0] + box[2]) / 2, (box[1] + box[3]) / 2, 210, 160, strength=45)
                paste_center(im, img, box)
        caption(im, title, sub, right[0] + 10, right[1] + 4)
        return im

    for n_lines, step, img, title, sub, dur in scenes:
        frames.append((build_frame(n_lines + 1, step, img, title, sub, light=img is sch), dur))

    # 3D turn-table while "rendering previews"
    for i in range(12):
        frames.append((build_frame(len(term), 5, r[f"iso{i:02d}"], "6. Ready to order", stats), 110))
    frames.append((build_frame(len(term), 5, r["iso00"], "6. Ready to order", stats, done=True), 2600))

    # 4. the same flow on four layers, parts on both sides
    im = base_frame()
    glow(im, 480, 300, 470, 210, strength=50)
    d = ImageDraw.Draw(im)
    centered(d, "Four layers · parts on both sides · differential pairs", font(25, bold=True), TEXT, 30)
    p4 = (rep4.get("diff_pairs") or [{}])[0]
    centered(d, (f"examples/{KEY4}.yaml — solid GND plane, {p4.get('target_ohm', 90):g} Ω USB pair "
                 f"length-matched to {p4.get('skew_mm', 0):g} mm, DRC 0 errors"), font(15), MUTED, 70)
    paste_center(im, r["l4_iso"], (24, 104, 492, 486))
    paste_center(im, r["l4_bottom"], (500, 124, 936, 466))
    d.text((u(258), u(500)), "top (3D)", font=F_SMALL, fill=DIM, anchor="mt")
    d.text((u(718), u(500)), "back side: decoupling, pull-ups", font=F_SMALL, fill=DIM, anchor="mt")
    frames.append((im, 3000))

    # 5. end card: more of the example boards (the site's transparent renders, scripts/build_site.py)
    im = base_frame()
    glow(im, 480, 280, 470, 200)
    d = ImageDraw.Draw(im)
    centered(d, "pcbsmith", font(46, bold=True), TEXT, 22)
    n_examples = len(list((ROOT / "examples").glob("*.yaml")))
    centered(d, f"text-to-PCB for AI agents · KiCad · JLCPCB · {n_examples} example boards, all DRC-clean",
             font(16), MUTED, 80)
    gallery = [(ROOT / "docs" / "assets" / "img" / f"{k}-iso.webp", t) for k, t in
               (("macropad-32u4", "QMK macropad"), ("rp2040-minimal", "RP2040 + QSPI flash"),
                ("esp32s3-4layer", "ESP32-S3 · 4 layers"))]
    gallery = [(Image.open(f).convert("RGBA"), t) for f, t in gallery if f.is_file()]
    if gallery:
        w = 912 / len(gallery)
        for i, (g, t) in enumerate(gallery):
            box = (24 + i * w + 8, 112, 24 + (i + 1) * w - 8, 396)
            paste_center(im, g, box)
            d.text((u((box[0] + box[2]) / 2), u(406)), t, font=F_SMALL, fill=DIM, anchor="mt")
    else:
        paste_center(im, r["iso00"], (230, 124, 730, 446))
    centered(d, "github.com/wellkilo/pcbsmith", font(24, bold=True), GREEN, 456)
    star = ImageFont.truetype(str(_dejavu()), u(16)) if _dejavu() else font(16)   # Roboto has no ★
    centered(d, "★ star it if it saves you an evening of EDA", star, COPPER, 494)
    frames.append((im, 3200))

    save_gif(frames, OUT)
    total = sum(dur for _, dur in frames)
    print(f"wrote {OUT} ({OUT.stat().st_size / 1e6:.2f} MB, {len(frames)} frames, {total / 1000:.1f} s, {W}x{H})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
