"""`pcbsmith case`: the enclosure from the parts' 3-D extents -- openings, lid holes, posts, the .scad."""

import json
import struct

from pcbsmith.board import ORIGIN, BoardWriter
from pcbsmith.case import CaseOptions, _model, glb_bodies, outline_hull, write_case
from pcbsmith.kicadboard import read_board
from pcbsmith.placement import place
from pcbsmith.spec import load_design

SPEC = {
    "name": "boxed",
    "board": {"size": [40, 30], "mounting_holes": "m3"},
    "parts": {
        "J1": {"part": "usb-c-16p", "edge": "left"},
        "J2": {"part": "header", "count": 4, "edge": "right"},
        "R1": {"part": "resistor", "value": "5.1k"}, "R2": {"part": "resistor", "value": "5.1k"},
        "R3": {"part": "resistor", "value": "1k"},
        "D1": {"part": "led", "color": "green"},
        "SW1": {"part": "button-ts1187a"},
    },
    "nets": {
        "VBUS": ["J1.VBUS", "R3.1", "J2.1"],
        "GND": ["J1.GND", "R1.2", "R2.2", "D1.K", "SW1.2", "J2.2"],
        "CC1": ["J1.CC1", "R1.1"], "CC2": ["J1.CC2", "R2.1"],
        "LED": ["R3.2", "D1.A"], "BTN": ["SW1.1", "J2.3"],
    },
}

HEIGHT = {"J1": 3.3, "J2": 8.5, "D1": 0.8, "SW1": 1.5}      # above the board top, mm


def _glb(path, boxes):
    """A minimal GLB like KiCad's: a node per reference (metres, y up, x/z = KiCad x/y) holding a mesh
    whose POSITION accessor has the part's box as min/max."""
    nodes, meshes, accessors = [{"children": []}], [], []
    for ref, (x0, y0, x1, y1, z0, z1) in boxes.items():
        cx, cy = (x0 + x1) / 2 + ORIGIN[0], (y0 + y1) / 2 + ORIGIN[1]
        hx, hy = (x1 - x0) / 2, (y1 - y0) / 2
        accessors.append({"componentType": 5126, "count": 2, "type": "VEC3",
                          "min": [-hx / 1000, z0 / 1000, -hy / 1000], "max": [hx / 1000, z1 / 1000, hy / 1000]})
        meshes.append({"primitives": [{"attributes": {"POSITION": len(accessors) - 1}}]})
        nodes[0]["children"].append(len(nodes))
        nodes.append({"name": ref, "translation": [cx / 1000, 0, cy / 1000], "children": [len(nodes) + 1]})
        nodes.append({"name": f"=>[0:1:1:{len(nodes)}]", "mesh": len(meshes) - 1})
    doc = json.dumps({"asset": {"version": "2.0"}, "scenes": [{"nodes": [0]}], "nodes": nodes, "meshes": meshes,
                      "accessors": accessors}).encode()
    doc += b" " * (-len(doc) % 4)
    path.write_bytes(b"glTF" + struct.pack("<II", 2, 20 + len(doc)) + struct.pack("<I", len(doc)) + b"JSON" + doc)
    return path


def _board(kicad_lib, tmp_path):
    d = load_design(SPEC, kicad=kicad_lib)
    from pcbsmith.placement import add_mounting_holes
    add_mounting_holes(d, kicad_lib)
    place(d)
    path = tmp_path / "boxed.kicad_pcb"
    BoardWriter(d).write(path)
    bf = read_board(path)
    boxes = {}
    for ref, p in bf.parts.items():
        if ref.startswith("H"):
            continue
        h = HEIGHT.get(ref, 0.5)
        w = 9.0 if ref == "J1" else 2.0
        boxes[ref] = (p.x - w / 2, p.y - 2, p.x + w / 2, p.y + 2, 1.6, 1.6 + h)
    x0, y0, x1, y1, z0, z1 = boxes["J1"]                       # the USB-C overhangs the left edge a little
    boxes["J1"] = (-0.6, y0, x1, y1, z0, z1)
    x0, y0, x1, y1, z0, z1 = boxes["J2"]                       # header pins below the board
    boxes["J2"] = (x0, y0, x1, y1, -1.5, z1)
    return path, boxes


def test_glb_bodies_and_outline(kicad_lib, tmp_path):
    path, boxes = _board(kicad_lib, tmp_path)
    bodies = glb_bodies(_glb(tmp_path / "m.glb", boxes))
    assert set(bodies) == set(boxes)
    b = bodies["J2"]
    assert (round(b.x0, 2), round(b.z0, 2), round(b.z1, 2)) == (round(boxes["J2"][0], 2), -1.5, 10.1)
    hull = outline_hull(path.read_text(encoding="utf-8"))
    xs, ys = [p[0] for p in hull], [p[1] for p in hull]
    assert (min(xs), min(ys), max(xs), max(ys)) == (0, 0, 40, 30)


def test_case_model(kicad_lib, tmp_path):
    path, boxes = _board(kicad_lib, tmp_path)
    m = _model(path, glb_bodies(_glb(tmp_path / "m.glb", boxes)), CaseOptions())
    assert [o["ref"] for o in m.openings] == ["J1"]
    assert m.openings[0]["angle"] == 180 and m.openings[0]["out"] >= 0.5      # the left wall, overhanging
    assert [s[-1] for s in m.lid_slots] == ["J2"]                              # vertical header: from above
    assert sorted(h[-1] for h in m.lid_holes) == ["D1", "SW1"]
    assert {h[3] for h in m.lid_holes if h[-1] == "D1"} == {1}                  # a light hole
    assert len(m.holes) == 4 and m.above == 9.5 and m.below == 2.5            # 8.5 + 1 / 1.5 + 1
    for x, y in m.supports:                                                     # nothing under the posts
        assert not any(b[0] - 1.6 <= x <= b[2] + 1.6 and b[1] - 1.6 <= y <= b[3] + 1.6 and b[4] < 0.05
                       for b in boxes.values())


def test_write_case_scad(kicad_lib, tmp_path):
    path, boxes = _board(kicad_lib, tmp_path)
    res = write_case(path, glb=_glb(tmp_path / "m.glb", boxes), options=CaseOptions(wall=2.4))
    scad = (tmp_path / "boxed-case.scad").read_text(encoding="utf-8")
    assert res["scad"].endswith("boxed-case.scad") and res["openings"] == ["J1"] and not res["stl"]
    for needle in ("module base()", "module lid()", "wall = 2.4;", "above = 9.5;", "part = \"both\";",
                   "openings = [[", "holes = [[", "Openings in the wall: J1."):
        assert needle in scad, needle
    assert res["outside_mm"][:2] == [round(40 + 2 * (0.5 + 2.4), 1), round(30 + 2 * (0.5 + 2.4), 1)]
    assert (tmp_path / "m.glb").exists()                       # a given GLB is left alone


def test_lid_clears_screw_heads(kicad_lib, tmp_path):
    path, boxes = _board(kicad_lib, tmp_path)
    low = {r: (x0, y0, x1, y1, z0, min(z1, 2.4)) for r, (x0, y0, x1, y1, z0, z1) in boxes.items()}   # 0.8 mm parts
    m = _model(path, glb_bodies(_glb(tmp_path / "low.glb", low)), CaseOptions())
    assert m.above == 3.0                         # not 2 mm: an M3 pan head is ~2.4 mm tall
