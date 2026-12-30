"""Render the README picture of `pcbsmith case`: the base with the board and its parts (boxes from their
KiCad 3D models) and the lid lifted above it -- a tiny orthographic z-buffer renderer, no dependencies.

    python scripts/render_case.py build/esp32c3-weather docs/images/case.png

Needs OpenSCAD (local or Docker) for the STLs and kicad-cli for the GLB, like `pcbsmith case --stl`.
"""

from __future__ import annotations

import math
import re
import shutil
import struct
import sys
import tempfile
import zlib
from pathlib import Path

Tri = tuple[list[tuple[float, float, float]], tuple[int, int, int]]


def read_stl(path, offset=(0.0, 0.0, 0.0), color=(200, 200, 210), flipz=None) -> list[Tri]:
    data = Path(path).read_bytes()
    corners: list[tuple[float, float, float]] = []
    if data[:5] == b"solid" and b"facet" in data[:300]:
        corners = [tuple(map(float, m)) for m in re.findall(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data)]
    else:
        for i in range(struct.unpack("<I", data[80:84])[0]):
            f = struct.unpack("<12f", data[84 + i * 50: 132 + i * 50])
            corners += [f[3:6], f[6:9], f[9:12]]
    out = []
    for i in range(0, len(corners) - 2, 3):
        pts = []
        for x, y, z in corners[i:i + 3]:
            z = flipz - z if flipz is not None else z
            pts.append((x + offset[0], y + offset[1], z + offset[2]))
        out.append((pts, color))
    return out


def box(x0, y0, z0, x1, y1, z1, color) -> list[Tri]:
    c = [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    return [([c[a], c[b], c[d]], color) for q in quads for a, b, d in ((q[0], q[1], q[2]), (q[0], q[2], q[3]))]


def render(tris: list[Tri], path, w=900, h=650, az=-35.0, el=30.0) -> None:
    a, e = math.radians(az), math.radians(el)

    def proj(p):
        x, y, z = p
        x1 = x * math.cos(a) - y * math.sin(a)
        y1 = x * math.sin(a) + y * math.cos(a)
        return x1, y1 * math.sin(e) + z * math.cos(e), -y1 * math.cos(e) + z * math.sin(e)

    flat = [([proj(p) for p in t], col, t) for t, col in tris]
    xs = [p[0] for t, _, _ in flat for p in t]
    ys = [p[1] for t, _, _ in flat for p in t]
    s = min((w - 40) / (max(xs) - min(xs)), (h - 40) / (max(ys) - min(ys)))
    ox, oy = min(xs), min(ys)
    zbuf = [[-1e18] * w for _ in range(h)]
    img = [[(255, 255, 255)] * w for _ in range(h)]
    light = (0.3, -0.5, 0.8)
    norm = math.sqrt(sum(v * v for v in light))
    light = tuple(v / norm for v in light)
    for t, col, (p0, p1, p2) in flat:
        u = [p1[i] - p0[i] for i in range(3)]
        v = [p2[i] - p0[i] for i in range(3)]
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        shade = abs(sum(n[i] * light[i] for i in range(3))) / (math.sqrt(sum(c * c for c in n)) or 1)
        c = tuple(int(ch * (0.35 + 0.65 * shade)) for ch in col)
        pts = [((p[0] - ox) * s + 20, h - ((p[1] - oy) * s + 20), p[2]) for p in t]
        (x0, y0, z0), (x1, y1, z1), (x2, y2, z2) = pts
        den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(den) < 1e-12:
            continue
        for py in range(max(0, int(min(y0, y1, y2))), min(h - 1, int(max(y0, y1, y2)) + 1) + 1):
            for px in range(max(0, int(min(x0, x1, x2))), min(w - 1, int(max(x0, x1, x2)) + 1) + 1):
                l0 = ((y1 - y2) * (px - x2) + (x2 - x1) * (py - y2)) / den
                l1 = ((y2 - y0) * (px - x2) + (x0 - x2) * (py - y2)) / den
                l2 = 1 - l0 - l1
                if min(l0, l1, l2) < -1e-6:
                    continue
                z = l0 * z0 + l1 * z1 + l2 * z2
                if z > zbuf[py][px]:
                    zbuf[py][px] = z
                    img[py][px] = c
    raw = b"".join(b"\x00" + bytes(ch for px in row for ch in px) for row in img)

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                           + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def main(build_dir: str, out: str, lift: float = 30.0) -> None:
    from pcbsmith.case import glb_bodies, outline_hull, write_case
    from pcbsmith.kicad import KiCadCli
    from pcbsmith.refab import locate_board

    board = locate_board(build_dir).resolve()
    with tempfile.TemporaryDirectory() as tmp:
        glb = Path(tmp) / "board.glb"
        near = board.with_name(board.stem + "-render.glb")    # kicad-cli in Docker sees the board's folder only
        KiCadCli.detect().run(["pcb", "export", "glb", "-o", str(near), "--force", "--subst-models", "--no-dnp",
                               str(board)], board.parent, timeout=900)
        shutil.move(str(near), glb)
        scad = Path(tmp) / "case.scad"
        write_case(board, out=scad, glb=glb, stl=True)
        text = scad.read_text(encoding="utf-8")
        v = {k: float(re.search(rf"^{k} = ([\d.]+);", text, re.M).group(1))
             for k in ("floor_t", "below", "board_t", "above")}
        zb = v["floor_t"] + v["below"]
        height = zb + v["board_t"] + v["above"]
        base = read_stl(Path(tmp) / "case-base.stl", color=(225, 225, 230))
        lid = read_stl(Path(tmp) / "case-lid.stl", color=(120, 160, 225), flipz=0,
                       offset=(0, 0, height + v["floor_t"] + lift))
        bodies = glb_bodies(glb)
    hull = [(x, -y) for x, y in outline_hull(board.read_text(encoding="utf-8"))]
    green = (30, 120, 70)
    slab: list[Tri] = []
    for i in range(1, len(hull) - 1):
        for z in (zb, zb + v["board_t"]):
            slab.append(([(*hull[0], z), (*hull[i], z), (*hull[i + 1], z)], green))
    for i, a in enumerate(hull):
        b = hull[(i + 1) % len(hull)]
        slab.append(([(*a, zb), (*b, zb), (*b, zb + v["board_t"])], green))
        slab.append(([(*a, zb), (*b, zb + v["board_t"]), (*a, zb + v["board_t"])], green))
    parts: list[Tri] = []
    for ref, bd in bodies.items():
        col = (200, 200, 205) if ref.startswith("J") else (40, 40, 45)
        parts += box(bd.x0, -bd.y1, zb + bd.z0, bd.x1, -bd.y0, zb + bd.z1, col)
    render(base + slab + parts + lid, out, w=1100, h=1000, az=-24, el=30)


if __name__ == "__main__":
    main(*sys.argv[1:3])
