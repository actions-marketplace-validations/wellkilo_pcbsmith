"""Fabrication regressions for the two USB-C designs and the README module variant."""

import csv
import json
import zipfile
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml

from pcbsmith.board import BoardWriter
from pcbsmith.checklist import build_sheet, render_bringup_md
from pcbsmith.fab import write_board_cpl, write_cpl
from pcbsmith.kicad import KiCadCli
from pcbsmith.kicadboard import read_board
from pcbsmith.pairroute import route_pairs
from pcbsmith.pipeline import BuildOptions, build
from pcbsmith.placement import add_mounting_holes, place
from pcbsmith.spec import DesignError, load_design

from .conftest import EXAMPLES

WEATHER = EXAMPLES / "esp32c3-weather.yaml"


def test_nc_names_only_from_explicit_singletons(tmp_path, kicad_lib):
    cli = KiCadCli("local", "fake")
    netlist = """(export (nets
      (net (name "unconnected-(J1-D+-PadA6)") (node (ref J1) (pin A6) (pintype bidirectional+no_connect)))
      (net (name "unconnected-(other)") (node (ref J1) (pin A7) (pintype bidirectional)))
      (net (name "unconnected-(shared)") (node (ref J1) (pin B6) (pintype no_connect)) (node (ref J1) (pin B7)))
      (net (name "VBUS") (node (ref J1) (pin A4) (pintype no_connect)))))"""
    cli.run = Mock(side_effect=lambda args, wd: Path(args[-2]).write_text(netlist))
    names = cli.no_connect_nets(tmp_path / "board.kicad_sch")
    assert names == {("J1", "A6"): "unconnected-(J1-D+-PadA6)"}
    d = load_design(EXAMPLES / "usb-c-led.yaml", kicad=kicad_lib)
    place(d)
    names["J1", "A5"] = "unconnected-(stale)"
    names["J1", "A7"] = "GND"
    for major in (9, 10):
        path = tmp_path / f"led{major}.kicad_pcb"
        BoardWriter(d, kicad_major=major, nc_nets=names).write(path)
        pads = read_board(path).parts["J1"].pads
        assert pads["A6"] == names["J1", "A6"] and not pads.get("A7") and pads["A5"] == "CC1"
        assert d.net_of("J1", "A6") is None


def test_c3_land_pattern_and_cpl(kicad_lib, tmp_path):
    d = load_design(WEATHER, kicad=kicad_lib)
    add_mounting_holes(d, kicad_lib)
    assert not place(d).notes
    u = d.components["U2"]
    fp = u.footprint
    assert not any(p.through for p in fp.pads)
    assert sum("F.Paste" in p.layers for p in fp.pads) == 27
    assert d.net_of("U2", "19") == "GND"
    assert any(p.number == "19" and p.is_copper for p in fp.pads)
    assert sum(p.through for p in kicad_lib.footprint(fp.lib_id).pads) == 12
    assert u.y + fp.body[1] == pytest.approx(-6)
    assert max(u.y + y for _, y in fp.keepouts[0][1]) <= 0
    assert all(pair.joints == n and not pair.skipped for pair, n in zip(route_pairs(d), (2, 1), strict=True))
    for rot, bottom, expected in [(0, False, (23, 32)), (90, True, (26.1, 28.9))]:
        u.rot, u.hint.side = rot, "bottom" if bottom else "top"
        BoardWriter(d).write(tmp_path / "board.kicad_pcb")
        bf = read_board(tmp_path / "board.kicad_pcb")
        for cpl in (write_cpl(d, tmp_path / "a.csv"),
                    write_board_cpl(bf.parts.values(), "jlcpcb", (0, 36), tmp_path / "b.csv")):
            row = next(r for r in csv.DictReader(cpl.read_text().splitlines()) if r["Designator"] == "U2")
            assert tuple(float(row[k].removesuffix("mm")) for k in ("Mid X", "Mid Y")) == pytest.approx(expected)
    spec = yaml.safe_load(WEATHER.read_text())
    spec["parts"]["J1"]["thermal_vias"] = False
    with pytest.raises(DesignError, match="no removable thermal vias"):
        load_design(spec, kicad=kicad_lib)


def test_address_strap_must_be_fitted(kicad_lib):
    spec = yaml.safe_load(WEATHER.read_text())
    for dnp in (False, True):
        spec["parts"]["R8"]["dnp"] = dnp
        doc = render_bringup_md(build_sheet(load_design(spec, kicad=kicad_lib)))
        assert ("0x76 (U3 BME280)" in doc) == (not dnp)


@pytest.mark.kicad
@pytest.mark.parametrize("name", ["esp32c3-weather", "usb-c-led"])
def test_release_example_fab(name, kicad_lib, have_backend, tmp_out):
    rep = build(EXAMPLES / f"{name}.yaml", BuildOptions(out_dir=tmp_out, render=False, step=False))
    assert rep.ok, rep.to_json()
    assert rep.drc["warnings"] == rep.erc["warnings"] == rep.routing["unrouted"] == 0
    drc = json.loads((tmp_out / f"{name}-drc.json").read_text())
    assert not drc["violations"] and not drc["unconnected_items"] and not drc.get("schematic_parity")
    assert not any(any(dp["vias"]) for dp in rep.diff_pairs)
    with zipfile.ZipFile(tmp_out / rep.outputs["gerbers_zip"]) as z:
        assert f"{name}-PTH.drl" in z.namelist() and f"{name}-NPTH.drl" in z.namelist()
        assert b"3.200" in z.read(f"{name}-NPTH.drl")
        assert z.read(f"{name}-PTH.drl").count(b"G85") == 4
        assert not any("drl_map" in f for f in z.namelist())
    # Verify a tighter silk gap and extra mechanical checks on the test output.
    pro = tmp_out / rep.outputs["kicad_pro"]
    project = json.loads(pro.read_text())
    settings = project["board"]["design_settings"]
    for rule in ("silk_overlap", "missing_courtyard", "npth_inside_courtyard", "pth_inside_courtyard",
                 "track_not_centered_on_via"):
        settings["rule_severities"][rule] = "warning"
    settings["rules"]["min_silk_clearance"] = 0.10
    pro.write_text(json.dumps(project))
    check = KiCadCli.detect().drc(tmp_out / rep.outputs["kicad_pcb"], schematic_parity=True)
    assert not check.violations and not check.unconnected
