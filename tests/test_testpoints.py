"""`test_points:` (bare test pads for probes and pogo-pin fixtures) and decoupling caps placed first."""

import csv
import math

import pytest

from pcbsmith.board import BoardWriter
from pcbsmith.checklist import build_sheet
from pcbsmith.fab import assembly_lines, write_board_testpoints, write_testpoints
from pcbsmith.kicadboard import read_board
from pcbsmith.placement import place
from pcbsmith.silk import label_text
from pcbsmith.spec import DesignError, load_design

SPEC = {
    "name": "tp",
    "board": {"size": [30, 22]},
    "parts": {
        "J1": {"part": "header", "count": 3, "edge": "left"},
        "U1": {"part": "ams1117-3.3"},
        "C1": {"part": "capacitor", "value": "10uF", "near": "U1.VIN"},
        "C2": {"part": "capacitor", "value": "22uF", "near": "U1.VOUT"},
        "R1": {"part": "resistor", "value": "1k"}, "D1": {"part": "led", "color": "red"},
    },
    "nets": {"VIN": ["J1.1", "U1.VIN", "C1.1"], "GND": ["J1.2", "U1.GND", "C1.2", "C2.2", "D1.K"],
             "3V3": ["U1.VOUT", "C2.1", "R1.1", "J1.3"], "LED": ["R1.2", "D1.A"]},
}


def test_spec_forms(kicad_lib):
    d = load_design({**SPEC, "test_points": ["3V3", "GND"]}, kicad=kicad_lib)
    tp1 = d.components["TP1"]
    assert tp1.part.kind == "testpoint" and tp1.value == "3V3" and d.net_of("TP1", "1") == "3V3"
    assert d.net_of("TP2", "1") == "GND" and d.components["TP2"].value == "GND" and not tp1.bottom
    assert label_text(tp1) == "3V3"                                       # the silkscreen says the net
    d = load_design({**SPEC, "test_points": {"nets": ["VIN"], "side": "bottom", "size": 2}}, kicad=kicad_lib)
    assert d.components["TP1"].bottom and d.components["TP1"].footprint.name == "TestPoint_Pad_D2.0mm"
    with pytest.raises(DesignError, match="not a net"):
        load_design({**SPEC, "test_points": ["5V"]}, kicad=kicad_lib)
    with pytest.raises(DesignError, match="pad diameter"):
        load_design({**SPEC, "test_points": {"nets": ["VIN"], "size": 3}}, kicad=kicad_lib)


def test_not_a_part_to_buy(kicad_lib, tmp_path):
    d = load_design({**SPEC, "test_points": {"nets": ["3V3", "GND", "VIN"], "side": "bottom"}}, kicad=kicad_lib)
    place(d)
    lines, skipped = assembly_lines(d)
    assert not any(r.startswith("TP") for ln in lines for r in ln.refs) and not any(r.startswith("TP") for r, _ in skipped)
    rows = list(csv.reader(open(write_testpoints(d, tmp_path / "tp.csv"))))
    assert rows[0] == ["Ref", "Net", "X (mm)", "Y (mm)", "Side", "Pad (mm)"] and len(rows) == 4
    assert {r[1] for r in rows[1:]} == {"3V3", "GND", "VIN"} and all(r[4] == "Bottom" for r in rows[1:])
    tp = d.components["TP1"]
    assert float(rows[1][2]) == pytest.approx(tp.x, abs=1e-3) and float(rows[1][3]) == pytest.approx(22 - tp.y, abs=1e-3)
    # the same from the KiCad board (pcbsmith fab)
    path = tmp_path / "tp.kicad_pcb"
    BoardWriter(d).write(path)
    bf = read_board(path)
    rows2 = list(csv.reader(open(write_board_testpoints(bf.parts.values(), bf.aux_origin, tmp_path / "tp2.csv"))))
    assert rows2 == rows
    text = path.read_text()
    assert '(property "Value" "3V3"' in text and "B.SilkS" in text


def test_review_and_bringup(kicad_lib):
    d = load_design({**SPEC, "test_points": ["3V3", "GND"]}, kicad=kicad_lib)
    place(d)
    sheet = build_sheet(d)
    items = {i.id: i for i in sheet.items}
    assert len(items["layout.testpoints"].details) == 2
    steps = dict(sheet.bringup)
    assert any("between TP1 and TP2" in s for s in steps["Measure before powering (multimeter, ohms)"])
    assert any(s.startswith("3V3 = 3.3 V ±5 % at TP1") for s in steps["Measure the rails"])
    a, b = d.components["TP1"], d.components["TP2"]                  # too close for 100-mil pogo pins
    b.x, b.y = a.x + 1.5, a.y
    items = {i.id: i for i in build_sheet(d).items}
    assert items["layout.testpoints"].status == "warn"


def test_decoupling_caps_first(kicad_lib):
    """A cap and a series resistor both `near:` one pin: the cap gets the spot next to it."""
    spec = {**SPEC, "parts": {**SPEC["parts"], "R2": {"part": "resistor", "value": "10k", "near": "U1.VOUT"}},
            "nets": {**SPEC["nets"], "3V3": SPEC["nets"]["3V3"] + ["R2.1"], "PG": ["R2.2", "J1.3"]}}
    spec["nets"]["3V3"].remove("J1.3")
    d = load_design(spec, kicad=kicad_lib)
    place(d)
    from pcbsmith.placement import pad_positions
    pin = pad_positions(d.components["U1"])[d.components["U1"].part.pins["VOUT"][0]][0]

    def dist(ref):
        c = d.components[ref]
        return min(math.hypot(px - pin[0], py - pin[1]) for pts in pad_positions(c).values() for px, py in pts)
    assert dist("C2") <= dist("R2") + 1e-6


def _dut(tmp_path, side="Bottom"):
    import json
    (tmp_path / "report.json").write_text(json.dumps({
        "name": "dut", "board": {"width_mm": 40, "height_mm": 30},
        "outputs": {"testpoints": "dut-testpoints.csv"},
        "parts": {"placement": {"H1": {"x": 3.5, "y": 3.5, "rot": 0}, "R1": {"x": 9, "y": 9, "rot": 0}}}}))
    (tmp_path / "dut-testpoints.csv").write_text("Ref,Net,X (mm),Y (mm),Side,Pad (mm)\n"
                                                 f"TP1,3V3,10.0,20.0,{side},1.5\nTP2,GND,15.0,20.0,{side},1.5\n")
    return tmp_path


def test_jig(kicad_lib, tmp_path):
    import yaml

    from pcbsmith.jig import jig_spec
    text, notes = jig_spec(_dut(tmp_path))
    spec = yaml.safe_load(text)
    assert spec["name"] == "dut-jig" and spec["board"]["size"] == [40.0, 30.0] and not notes
    assert spec["parts"]["PG1"]["at"] == [10.0, 10.0] and spec["parts"]["PG1"]["value"] == "3V3"   # same place, y down
    assert spec["parts"]["H1"] == {"part": "mounting-hole-m3", "at": [3.5, 3.5]}
    assert spec["nets"]["GND"] == ["PG2.1", "J1.2"]
    d = load_design(spec, kicad=kicad_lib)                                # a spec pcbsmith takes as it is
    assert d.components["PG1"].hint.at == (10.0, 10.0)
    top = jig_spec(_dut(tmp_path / "top", "Top") if (tmp_path / "top").mkdir() is None else None)
    spec = yaml.safe_load(top[0])
    assert spec["parts"]["PG1"]["at"] == [30.0, 10.0] and spec["parts"]["H1"]["at"] == [36.5, 3.5]   # mirrored
    assert any("from above" in n for n in top[1])
    (tmp_path / "dut-testpoints.csv").unlink()
    with pytest.raises(FileNotFoundError, match="test_points"):
        jig_spec(tmp_path)


def test_jig_probes_close_together(kicad_lib):
    """Probes 3.53 mm apart: their round courtyards (3.5 mm) do not touch, though their boxes overlap -- no
    clash note; and nets that only join probes and the header are not an I2C bus asking for pull-ups."""
    from pcbsmith.placement import place
    fp = "TestPoint:TestPoint_THTPad_D2.5mm_Drill1.2mm"
    spec = {"name": "jig", "board": {"size": [30, 20]},
            "parts": {"PG1": {"footprint": fp, "value": "SDA", "at": [12.897, 8.414]},
                      "PG2": {"footprint": fp, "value": "SCL", "at": [9.563, 9.578]},
                      "J1": {"part": "header", "count": 2, "edge": "bottom"}},
            "nets": {"SDA": ["PG1.1", "J1.1"], "SCL": ["PG2.1", "J1.2"]}}
    d = load_design(spec, kicad=kicad_lib)
    assert d.components["PG1"].footprint.courtyard_circle == (0.0, 0.0, 1.75)
    assert not any("overlap" in n for n in place(d).notes)
    assert not any("pull-up" in w for w in d.warnings)
    spec["parts"]["PG2"]["at"] = [10.5, 8.414]                                  # 2.4 mm: they do touch
    d = load_design(spec, kicad=kicad_lib)
    assert any("PG1/PG2" in n for n in place(d).notes)
