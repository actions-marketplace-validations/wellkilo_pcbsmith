"""Board-house profiles: rules, defaults, KiCad project limits and fab files follow `board.fab`."""

import csv
import json

import pytest

from pcbsmith.board import BoardWriter, write_project
from pcbsmith.fab import write_bom, write_cpl
from pcbsmith.placement import place
from pcbsmith.spec import DesignError, load_design

SPEC = {
    "name": "fabs",
    "parts": {
        "J1": {"part": "header", "count": 2, "edge": "left"},
        "R1": {"part": "resistor", "value": "1k"},
        "D1": {"part": "led", "color": "red"},
        "U1": {"symbol": "Device:R", "footprint": "Resistor_SMD:R_0805_2012Metric", "value": "22k"},
    },
    "nets": {"V": ["J1.1", "R1.1", "U1.1"], "A": ["R1.2", "D1.A"], "GND": ["J1.2", "D1.K", "U1.2"]},
}


def _design(kicad_lib, fab=None, **board):
    spec = {**SPEC, "board": {**({"fab": fab} if fab else {}), **board}}
    return load_design(spec, kicad=kicad_lib)


def test_jlcpcb_stays_the_default(kicad_lib, tmp_path):
    d = _design(kicad_lib)
    assert d.board.fab == "jlcpcb" and d.board.color == "green"
    r = d.rules
    assert (r.fine_track, r.fine_clearance, r.via_diameter, r.via_drill, r.min_track) == (0.15, 0.15, 0.6, 0.3, 0.127)
    rules = json.loads(write_project(d, tmp_path / "a.kicad_pro").read_text())["board"]["design_settings"]["rules"]
    assert (rules["min_track_width"], rules["min_clearance"], rules["min_via_diameter"], rules["min_via_annular_width"],
            rules["min_through_hole_diameter"], rules["min_copper_edge_clearance"]) == (0.127, 0.127, 0.5, 0.1, 0.3, 0.3)


def test_fab_profiles_set_rules(kicad_lib, tmp_path):
    osh = _design(kicad_lib, "oshpark")
    assert osh.board.color == "purple" and osh.rules.fine_track == 0.155 and osh.rules.min_track == 0.1524
    rules = json.loads(write_project(osh, tmp_path / "o.kicad_pro").read_text())["board"]["design_settings"]["rules"]
    assert rules["min_track_width"] == 0.1524 and rules["min_copper_edge_clearance"] == 0.381
    place(osh)
    assert '(copper_finish "ENIG")' in str(BoardWriter(osh).board_node()).replace("'", '"') or \
        "ENIG" in str(BoardWriter(osh).stackup_nodes())

    ais = _design(kicad_lib, "aisler")
    assert (ais.rules.via_diameter, ais.rules.via_drill, ais.rules.fine_track) == (0.7, 0.3, 0.2)
    four = _design(kicad_lib, "oshpark", layers=4)
    assert four.rules.min_track == 0.127                     # the 4-layer service is finer

    w = _design(kicad_lib, "oshpark", color="red")           # OSH Park is purple (or After Dark black)
    assert w.board.color == "purple" and any("OSH Park offers" in x for x in w.warnings)


def test_fab_limits_are_checked(kicad_lib):
    with pytest.raises(DesignError, match="AISLER"):
        load_design({**SPEC, "board": {"fab": "aisler"}, "rules": {"via": {"diameter": 0.6, "drill": 0.3}}},
                    kicad=kicad_lib)
    with pytest.raises(DesignError, match="0.2 mm minimum"):
        load_design({**SPEC, "board": {"fab": "aisler"}, "rules": {"track": 0.15}}, kicad=kicad_lib)
    with pytest.raises(DesignError, match="up to 4 layers"):
        load_design({**SPEC, "board": {"fab": "oshpark", "layers": 6}}, kicad=kicad_lib)
    with pytest.raises(DesignError, match="JLCPCB's HDI"):
        load_design({**SPEC, "board": {"fab": "pcbway", "layers": 4}, "rules": {"hdi": True}}, kicad=kicad_lib)
    with pytest.raises(DesignError, match="board.fab"):
        load_design({**SPEC, "board": {"fab": "seeed"}}, kicad=kicad_lib)


def test_fab_files(kicad_lib, tmp_path):
    jlc = _design(kicad_lib)
    place(jlc)
    rows = list(csv.reader(open(write_bom(jlc, tmp_path / "j.csv"))))
    assert rows[0] == ["Comment", "Designator", "Footprint", "LCSC Part #"]
    assert not any("U1" in r[1] for r in rows[1:])            # no LCSC number: not assembled at JLCPCB

    pcbway = _design(kicad_lib, "pcbway")
    place(pcbway)
    rows = list(csv.reader(open(write_bom(pcbway, tmp_path / "p.csv"))))
    assert rows[0][:3] == ["Item #", "Designator", "Qty"]
    assert any("U1" in r[1] for r in rows[1:])                # PCBWay sources it: listed
    cpl = list(csv.reader(open(write_cpl(pcbway, tmp_path / "pc.csv"))))
    assert cpl[0] == ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"] and len(cpl) >= 4


def test_ordering_steps_in_the_report():
    from pcbsmith.pipeline import BuildReport, render_markdown
    rep = BuildReport(name="x", ok=True, out_dir=".")
    rep.board = {"width_mm": 20, "height_mm": 10, "layers": 2, "thickness_mm": 1.6, "fab": "oshpark", "color": "purple"}
    rep.outputs = {"gerbers_zip": "x-gerbers.zip", "bom": "x-bom.csv"}
    md = render_markdown(rep)
    assert "## Ordering from OSH Park" in md and "oshpark.com" in md and "x-gerbers.zip" in md
    rep.board["fab"] = "jlcpcb"
    assert "jlcpcb.com" in render_markdown(rep)


def test_bottom_assembly(kicad_lib):
    """SMD parts to place on both sides mean JLCPCB's Standard PCBA; test pads and THT parts do not count."""
    import copy

    from pcbsmith.fab import bottom_assembly
    spec = copy.deepcopy(SPEC)
    assert bottom_assembly(load_design(spec, kicad=kicad_lib)) == []
    spec["parts"]["R1"]["side"] = "bottom"
    spec["test_points"] = {"nets": [next(iter(spec["nets"]))], "side": "bottom"}
    assert bottom_assembly(load_design(spec, kicad=kicad_lib)) == ["R1"]
    spec["parts"] = {r: {**p, "side": "bottom"} for r, p in spec["parts"].items() if r != "J1"}
    spec["nets"] = {n: [m for m in pins if not m.startswith("J1.")] for n, pins in spec["nets"].items()}
    assert bottom_assembly(load_design(spec, kicad=kicad_lib)) == []          # all on one side: Economic
