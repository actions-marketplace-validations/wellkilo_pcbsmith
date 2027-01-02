"""Tests for `pcbsmith panel`: V-cut and mouse-bite panelization, KiCad 9/10 net scoping, BOM/CPL, CLI & MCP."""

from __future__ import annotations

import csv
import json
import zipfile

import pytest

from pcbsmith import cli
from pcbsmith.kicadboard import read_board
from pcbsmith.mcp_server import call_tool
from pcbsmith.panel import PanelOptions, panelize
from pcbsmith.sexpr import find, find_all, parse

KICAD10_BOARD = """(kicad_pcb (version 20241229) (generator "pcbsmith")
  (general (thickness 1.6))
  (layers
    (0 "F.Cu" signal)
    (2 "B.Cu" signal)
    (21 "Eco1.User" user "User.Eco1")
    (25 "Edge.Cuts" user)
  )
  (setup
    (aux_axis_origin 100 115)
    (pcbplotparams (useauxorigin true))
  )
  (gr_line (start 100 100) (end 120 100) (stroke (width 0.05) (type default)) (layer "Edge.Cuts") (uuid "a1"))
  (gr_line (start 120 100) (end 120 115) (stroke (width 0.05) (type default)) (layer "Edge.Cuts") (uuid "a2"))
  (gr_line (start 120 115) (end 100 115) (stroke (width 0.05) (type default)) (layer "Edge.Cuts") (uuid "a3"))
  (gr_line (start 100 115) (end 100 100) (stroke (width 0.05) (type default)) (layer "Edge.Cuts") (uuid "a4"))
  (gr_circle (center 110 107.5) (end 112 107.5) (stroke (width 0.05) (type default)) (fill no) (layer "Edge.Cuts") (uuid "c1"))
  (footprint "Resistor_SMD:R_0603_1608Metric" (layer "F.Cu") (uuid "f1") (at 105 105 0)
    (property "Reference" "R1" (at 0 0 0) (layer "F.SilkS") (uuid "p1"))
    (property "Value" "10k" (at 0 0 0) (layer "F.Fab") (uuid "p2"))
    (property "LCSC" "C25804" (at 0 0 0) (layer "F.Fab") (uuid "p3"))
    (pad "1" smd rect (at -0.8 0) (size 0.8 0.95) (layers "F.Cu" "F.Mask") (net "GND") (uuid "pd1"))
    (pad "2" smd rect (at 0.8 0) (size 0.8 0.95) (layers "F.Cu" "F.Mask") (net "SIG") (uuid "pd2"))
  )
  (footprint "Resistor_SMD:R_0603_1608Metric" (layer "F.Cu") (uuid "f2") (at 115 110 90)
    (property "Reference" "R2" (at 0 0 0) (layer "F.SilkS") (uuid "p4"))
    (property "Value" "1k" (at 0 0 0) (layer "F.Fab") (uuid "p5"))
    (property "LCSC" "C21190" (at 0 0 0) (layer "F.Fab") (uuid "p6"))
    (pad "1" smd rect (at -0.8 0) (size 0.8 0.95) (layers "F.Cu" "F.Mask") (net "SIG") (uuid "pd3"))
    (pad "2" smd rect (at 0.8 0) (size 0.8 0.95) (layers "F.Cu" "F.Mask") (net "GND") (uuid "pd4"))
  )
  (segment (start 105.8 105) (end 115 109.2) (width 0.25) (layer "F.Cu") (net "SIG") (uuid "s1"))
  (via (at 104.2 105) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "GND") (uuid "v1"))
  (zone (net "GND") (net_name "GND") (layer "B.Cu") (uuid "z1")
    (polygon (pts (xy 100.5 100.5) (xy 119.5 100.5) (xy 119.5 114.5) (xy 100.5 114.5)))
  )
)
"""

KICAD9_BOARD = """(kicad_pcb (version 20240108) (generator "pcbsmith")
  (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
  (setup (aux_axis_origin 100 115))
  (net 0 "")
  (net 1 "GND")
  (net 2 "SIG")
  (gr_rect (start 100 100) (end 120 115) (stroke (width 0.05) (type default)) (layer "Edge.Cuts") (uuid "r1"))
  (footprint "Resistor_SMD:R_0603_1608Metric" (layer "F.Cu") (uuid "f1") (at 105 105 0)
    (property "Reference" "R1" (at 0 0 0) (layer "F.SilkS") (uuid "p1"))
    (property "Value" "10k" (at 0 0 0) (layer "F.Fab") (uuid "p2"))
    (property "LCSC" "C25804" (at 0 0 0) (layer "F.Fab") (uuid "p3"))
    (pad "1" smd rect (at -0.8 0) (size 0.8 0.95) (layers "F.Cu" "F.Mask") (net 1 "GND") (uuid "pd1"))
    (pad "2" smd rect (at 0.8 0) (size 0.8 0.95) (layers "F.Cu" "F.Mask") (net 2 "SIG") (uuid "pd2"))
  )
  (segment (start 105.8 105) (end 112 105) (width 0.25) (layer "F.Cu") (net 2) (uuid "s1"))
)
"""


def test_vcut_panel_2x3_kicad10_geometry_nets_bom_cpl(tmp_path):
    src = tmp_path / "mini.kicad_pcb"
    src.write_text(KICAD10_BOARD, encoding="utf-8")
    (tmp_path / "mini.kicad_pro").write_text(json.dumps({
        "meta": {"filename": "mini.kicad_pro", "version": 3},
        "board": {"design_settings": {"rule_severities": {"starved_thermal": "warning"}}},
        "net_settings": {"netclass_patterns": [{"netclass": "Power", "pattern": "GND"}]},
    }), encoding="utf-8")
    out_dir = tmp_path / "panel_out"

    rep = panelize(src, PanelOptions(rows=2, cols=3, style="vcut", rails=5.0, out_dir=out_dir,
                                     export_fab=False, render=False))
    assert rep.ok is True
    assert rep.outputs["kicad_pro"] == "mini-panel.kicad_pro"
    pro = json.loads((out_dir / "mini-panel.kicad_pro").read_text(encoding="utf-8"))
    assert pro["meta"]["filename"] == "mini-panel.kicad_pro"
    assert [p["pattern"] for p in pro["net_settings"]["netclass_patterns"]] == [f"T{i}_GND" for i in range(1, 7)]
    assert rep.count == 6
    assert rep.board_mm == [20.0, 15.0]
    assert rep.panel_mm == [60.0, 40.0]
    assert rep.tooling_holes == 4 and rep.fiducials == 3
    assert any("100 x 100 mm" in n for n in rep.notes)

    panel_pcb = out_dir / rep.outputs["kicad_pcb"]
    bf = read_board(panel_pcb)
    # 6 * 2 resistors + 4 tooling holes + 3 fiducials = 19 footprints
    assert len(bf.parts) == 19
    assert {f"R1_{i}" for i in range(1, 7)} <= set(bf.parts)
    assert {f"R2_{i}" for i in range(1, 7)} <= set(bf.parts)
    assert {"#TOOL1", "#TOOL2", "#TOOL3", "#TOOL4", "#FID1", "#FID2", "#FID3"} <= set(bf.parts)

    # Every tile gets isolated net names
    for i in range(1, 7):
        assert bf.parts[f"R1_{i}"].pads["1"] == f"T{i}_GND"
        assert bf.parts[f"R1_{i}"].pads["2"] == f"T{i}_SIG"

    # V-CUT score lines on Eco1.User + preserved 6 interior circular cutouts + 1 clean outer rect (4 lines)
    root = parse(panel_pcb.read_text(encoding="utf-8"))
    eco_lines = [n for n in find_all(root, "gr_line") if str(find(n, "layer")[1]) == "Eco1.User"]
    edge_lines = [n for n in find_all(root, "gr_line") if str(find(n, "layer")[1]) == "Edge.Cuts"]
    edge_circles = [n for n in find_all(root, "gr_circle") if str(find(n, "layer")[1]) == "Edge.Cuts"]
    assert len(eco_lines) == 5   # 3 horizontal (top rail, mid, bottom rail) + 2 vertical
    assert len(edge_lines) == 4  # single outer panel perimeter
    assert len(edge_circles) == 6  # interior circle cutout copied to each of the 6 tiles

    # Panel BOM merges all 6 tiles, excluding tooling holes & fiducials
    bom_rows = list(csv.DictReader((out_dir / rep.outputs["bom"]).open(encoding="utf-8")))
    assert len(bom_rows) == 2
    by_lcsc = {r["LCSC Part #"]: r["Designator"].split(",") for r in bom_rows}
    assert len(by_lcsc["C25804"]) == 6 and len(by_lcsc["C21190"]) == 6

    # Panel CPL has all 12 placements in panel coordinates (origin = bottom-left of panel, +y up)
    cpl_rows = list(csv.DictReader((out_dir / rep.outputs["cpl"]).open(encoding="utf-8")))
    assert len(cpl_rows) == 12
    by_ref = {r["Designator"]: (float(r["Mid X"][:-2]), float(r["Mid Y"][:-2])) for r in cpl_rows}
    # R1_1 is at (x=5, y=5+5=10 from top -> 40-10 = 30 from bottom); R1_2 shifted +20 in X; R1_4 shifted -15 in Y
    assert by_ref["R1_1"] == pytest.approx((5.0, 30.0), abs=1e-3)
    assert by_ref["R1_2"] == pytest.approx((25.0, 30.0), abs=1e-3)
    assert by_ref["R1_4"] == pytest.approx((5.0, 15.0), abs=1e-3)


def test_kicad9_numbered_nets_and_mousebites(tmp_path):
    src = tmp_path / "k9.kicad_pcb"
    src.write_text(KICAD9_BOARD, encoding="utf-8")
    out_dir = tmp_path / "mb_out"

    rep = panelize(src, PanelOptions(rows=2, cols=2, style="mousebites", spacing=2.0, rails=5.0,
                                     out_dir=out_dir, export_fab=False, render=False))
    assert rep.ok is True
    assert rep.panel_mm == [42.0, 42.0]  # 2*20+2, 2*15+2+10

    root = parse((out_dir / rep.outputs["kicad_pcb"]).read_text(encoding="utf-8"))
    top_nets = [n for n in find_all(root, "net") if len(n) >= 3]
    # net 0 + 4 tiles * 2 nets = 9 top-level net declarations
    assert len(top_nets) == 9
    mb_fps = [fp for fp in find_all(root, "footprint") if "MouseBite" in str(fp[1])]
    assert len(mb_fps) >= 8

    # Mousebites rejects too-narrow spacing
    with pytest.raises(ValueError, match="spacing >= 1.6"):
        panelize(src, PanelOptions(rows=2, cols=2, style="mousebites", spacing=1.0,
                                   export_fab=False, render=False))


def test_panel_cli_and_mcp(tmp_path, capsys):
    src = tmp_path / "mini.kicad_pcb"
    src.write_text(KICAD10_BOARD, encoding="utf-8")
    out_dir = tmp_path / "cli_panel"

    rc = cli.main(["panel", str(src), "--rows", "2", "--cols", "2", "--rails", "0",
                   "--no-fab", "--no-render", "-o", str(out_dir), "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True and payload["count"] == 4 and payload["tooling_holes"] == 0

    # Invalid count returns exit code 2 + clean JSON error
    assert cli.main(["panel", str(src), "--rows", "1", "--cols", "1", "--json"]) == 2
    err = json.loads(capsys.readouterr().out)
    assert err["ok"] is False and err["errors"]

    # MCP pcbsmith_panel
    mcp_res = json.loads(call_tool("pcbsmith_panel", {
        "target": str(src), "rows": 2, "cols": 2, "fab": False, "render": False,
        "out_dir": str(tmp_path / "mcp_panel"),
    })[0]["text"])
    assert mcp_res["ok"] is True and mcp_res["count"] == 4 and mcp_res["fiducials"] == 3

    mcp_bad = json.loads(call_tool("pcbsmith_panel", {"target": str(tmp_path / "nope.kicad_pcb")})[0]["text"])
    assert mcp_bad["ok"] is False and mcp_bad["errors"]


@pytest.mark.kicad
def test_panel_end_to_end_kicad_drc_and_gerbers(kicad_lib, have_backend, tiny, tmp_out):
    """Build a real tiny board, panelize it 2x2 V-cut with rails, and verify KiCad DRC = 0 errors."""
    from pcbsmith.pipeline import BuildOptions, build

    bdir = tmp_out / "single"
    brep = build(tiny, BuildOptions(out_dir=bdir, render=False, step=False, review=False))
    assert brep.ok, brep.to_json()

    pdir = tmp_out / "panel"
    prep = panelize(bdir, PanelOptions(rows=2, cols=2, style="vcut", rails=5.0, out_dir=pdir,
                                       export_fab=True, render=True, render_quality="basic"))
    assert prep.ok, json.dumps(prep.to_dict(), indent=2)
    assert prep.drc["errors"] == 0 and prep.drc["unconnected"] == 0
    names = zipfile.ZipFile(pdir / prep.outputs["gerbers_zip"]).namelist()
    assert any(n.endswith(".gtl") for n in names)
    assert any(n.endswith(".drl") for n in names)
    assert any("eco1" in n.lower() for n in names), names
    assert (pdir / prep.outputs["render_top"]).stat().st_size > 5_000
