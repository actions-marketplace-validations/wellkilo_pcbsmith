"""`pcbsmith fab`: a KiCad board read back after it was edited -- positions, nets, BOM/CPL, edits."""

import copy
import json

import pytest

from pcbsmith.board import BoardWriter
from pcbsmith.fab import write_board_bom, write_board_cpl, write_bom, write_cpl
from pcbsmith.kicadboard import read_board
from pcbsmith.placement import place
from pcbsmith.refab import _apply_board, locate_board
from pcbsmith.sexpr import QStr, dumps, find, find_all, parse
from pcbsmith.spec import load_design

SPEC = {
    "name": "refab",
    "board": {"size": [34, 24]},
    "parts": {
        "J1": {"part": "header", "count": 3, "edge": "left"},
        "U1": {"part": "ams1117-3.3"},
        "C1": {"part": "capacitor", "value": "10uF", "near": "U1.VIN"},
        "C2": {"part": "capacitor", "value": "22uF", "near": "U1.VOUT", "side": "bottom"},
        "R1": {"part": "resistor", "value": "1k", "rot": 90},
        "D1": {"part": "led", "color": "red"},
    },
    "nets": {
        "VIN": ["J1.1", "U1.VIN", "C1.1"],
        "GND": ["J1.2", "U1.GND", "C1.2", "C2.2", "D1.K"],
        "3V3": ["U1.VOUT", "C2.1", "R1.1", "J1.3"],
        "LED": ["R1.2", "D1.A"],
    },
}


def _board(kicad_lib, tmp_path, major=10):
    d = load_design(copy.deepcopy(SPEC), kicad=kicad_lib)
    place(d)
    path = tmp_path / "refab.kicad_pcb"
    BoardWriter(d, kicad_major=major).write(path)
    return d, path


@pytest.mark.parametrize("major", [9, 10])
def test_read_board_round_trip(kicad_lib, tmp_path, major):
    d, path = _board(kicad_lib, tmp_path, major)
    bf = read_board(path)
    for c in d.components.values():
        bp = bf.parts[c.ref]
        assert (round(bp.x, 3), round(bp.y, 3), bp.rot % 360, bp.bottom) == \
            (round(c.x, 3), round(c.y, 3), c.rot % 360, c.bottom), c.ref
        assert bp.value == c.value and bp.lcsc == (c.part.lcsc or "")
    for net in d.nets.values():
        for ref, pad in net.pins:
            assert bf.parts[ref].pads.get(pad) == net.name, (ref, pad)
    assert bf.outline == (0.0, 0.0, 34.0, 24.0) and bf.aux_origin == (0.0, 24.0)
    assert bf.copper_layers == ["F.Cu", "B.Cu"]
    # the BOM and placement file from the board are the build's own
    for writer, board_writer, args in ((write_bom, write_board_bom, ()), (write_cpl, write_board_cpl, (bf.aux_origin,))):
        a, b = tmp_path / "a.csv", tmp_path / "b.csv"
        writer(d, a)
        board_writer(bf.parts.values(), "jlcpcb", *args, b)
        assert a.read_text() == b.read_text()


def test_edits_are_found(kicad_lib, tmp_path):
    d, path = _board(kicad_lib, tmp_path)
    before = {"parts": {"placement": {c.ref: {"x": c.x, "y": c.y, "rot": c.rot} for c in d.components.values()}},
              "routing": {"track_length_mm": 0.0, "vias": 0}}
    root = parse(path.read_text())
    for fp in find_all(root, "footprint"):
        props = {str(p[1]): p for p in find_all(fp, "property") if len(p) >= 3}
        ref = str(props["Reference"][2])
        if ref == "D1":                                    # nudged and turned
            at = find(fp, "at")
            turned = ((float(at[3]) if len(at) > 3 else 0.0) + 90) % 360
            at[1] = str(float(at[1]) + 1.5)
            at[2:] = [at[2], f"{turned:g}"]
        if ref == "R1":                                    # a new value, the old LCSC number
            props["Value"][2] = QStr("2.2k")
    root = [e for e in root if not (isinstance(e, list) and e and e[0] == "footprint" and
                                    any(str(p[2]) == "J1" for p in find_all(e, "property") if len(p) >= 3))]
    path.write_text(dumps(root))
    fresh = load_design(copy.deepcopy(SPEC), kicad=kicad_lib)
    changes, warnings = _apply_board(fresh, read_board(path), before)
    text = "\n".join(changes)
    assert "D1 moved 1.50 mm, turned 90°" in text
    assert "R1 value 1k → 2.2k" in text and "still the 1k part" in text
    assert "J1 is not on the board any more" in text
    assert any("LCSC" in w for w in warnings) and fresh.components["R1"].part.value == "2.2k"
    assert fresh.components["D1"].rot == turned


def test_locate_board(tmp_path):
    with pytest.raises(FileNotFoundError):
        locate_board(tmp_path)
    (tmp_path / "x.kicad_pcb").write_text("(kicad_pcb)")
    assert locate_board(tmp_path).name == "x.kicad_pcb"
    assert locate_board(tmp_path / "x.kicad_pro").name == "x.kicad_pcb"
    (tmp_path / "report.json").write_text(json.dumps({"outputs": {"kicad_pcb": "x.kicad_pcb"}}))
    (tmp_path / "y.kicad_pcb").write_text("(kicad_pcb)")
    assert locate_board(tmp_path).name == "x.kicad_pcb"


@pytest.mark.kicad
def test_fab_after_an_edit(kicad_lib, have_backend, tmp_path):
    from pcbsmith.pipeline import BuildOptions, build
    from pcbsmith.refab import FabOptions, fab_board
    spec = tmp_path / "refab.yaml"
    import yaml
    spec.write_text(yaml.safe_dump(SPEC))
    out = tmp_path / "out"
    rep = build(str(spec), BuildOptions(out_dir=out, render=False, step=False))
    assert rep.ok and rep.tool["spec"] == str(spec.resolve())
    again = fab_board(out, options=FabOptions(render=False, step=False))       # nothing changed
    assert again.ok and again.review["fingerprint"] == rep.review["fingerprint"]
    assert not any(i for i in again.advice if "change(s) made in KiCad" in i)
    for f, kind in ((out / "refab.kicad_pcb", "footprint"), (out / "refab.kicad_sch", "symbol")):
        root = parse(f.read_text())
        for node in find_all(root, kind):
            props = {str(p[1]): p for p in find_all(node, "property") if len(p) >= 3}
            if "Reference" in props and str(props["Reference"][2]) == "R1":
                props["Value"][2] = QStr("1.5k")
        f.write_text(dumps(root))
    edited = fab_board(out, options=FabOptions(render=False, step=False))
    assert edited.ok, edited.drc
    assert edited.review["fingerprint"] != rep.review["fingerprint"]
    md = (out / "refab-review.md").read_text()
    assert "Changes made in KiCad" in md and "R1 value 1k → 1.5k" in md
    assert "1.5k" in (out / "refab-bom.csv").read_text()


def test_board_diff(kicad_lib, tmp_path):
    """`pcbsmith diff`: what changed between two revisions -- parts, positions, connections, size."""
    from pcbsmith.boarddiff import diff_boards
    from pcbsmith.cli import main
    a_dir, b_dir = tmp_path / "a", tmp_path / "b"
    a_dir.mkdir()
    b_dir.mkdir()
    d = load_design(copy.deepcopy(SPEC), kicad=kicad_lib)
    place(d)
    BoardWriter(d).write(a_dir / "refab.kicad_pcb")
    assert diff_boards(a_dir, a_dir / "refab.kicad_pcb").same

    spec = copy.deepcopy(SPEC)                      # rev B: R1 2.2k, a capacitor more, D1 on its own net
    spec["parts"]["R1"]["value"] = "2.2k"
    spec["parts"]["C3"] = {"part": "capacitor", "value": "100nF"}
    spec["nets"]["3V3"].append("C3.1")
    spec["nets"]["GND"].append("C3.2")
    d2 = load_design(spec, kicad=kicad_lib)
    place(d2)
    d2.components["J1"].rot = (d2.components["J1"].rot + 180) % 360
    BoardWriter(d2).write(b_dir / "refab.kicad_pcb")
    diff = diff_boards(a_dir, b_dir)
    assert not diff.same
    assert diff.added == ["C3 (100nF, C_0603_1608Metric, C14663)"] and not diff.removed
    assert diff.changed[0].startswith("R1: value 1k → 2.2k")
    assert any(m.startswith("J1: ") and "rotated" in m for m in diff.moved)
    assert "3V3: +C3.1" in diff.nets and "GND: +C3.2" in diff.nets
    # with the spec the build recorded, pins get their names
    import yaml
    (b_dir / "spec.yaml").write_text(yaml.safe_dump(spec), encoding="utf-8")
    (b_dir / "report.json").write_text(json.dumps({"tool": {"spec": str(b_dir / "spec.yaml")},
                                                   "outputs": {"kicad_pcb": "refab.kicad_pcb"}}), encoding="utf-8")
    assert diff_boards(a_dir, b_dir).nets == diff.nets        # capacitor pins have no names to add
    spec["nets"]["VIN"].remove("U1.VIN")                     # rev C: the regulator loses its input
    d3 = load_design(spec, kicad=kicad_lib)
    for c in d3.components.values():
        c.x, c.y, c.rot, c.placed = d2.components[c.ref].x, d2.components[c.ref].y, d2.components[c.ref].rot, True
    BoardWriter(d3).write(b_dir / "refab.kicad_pcb")
    vin = next(n for n in diff_boards(a_dir, b_dir).nets if n.startswith("VIN"))
    assert "(VIN)" in vin and vin.startswith("VIN: -U1."), vin
    md = diff.render()
    assert "## Parts added" in md and "## Connections" in md
    assert main(["diff", str(a_dir), str(b_dir), "--json"]) == 0
    assert main(["diff", str(a_dir), str(tmp_path / "nowhere")]) == 2
