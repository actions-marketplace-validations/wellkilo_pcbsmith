"""`currents:` sizes the copper (IPC-2221); `voltages:` / 48 V names space it (IPC-2221B), checked by KiCad."""

import json

import pytest

from pcbsmith.board import Track, Via, write_project, write_rules
from pcbsmith.checklist import build_sheet
from pcbsmith.dsn import write_dsn
from pcbsmith.placement import place
from pcbsmith.spec import DesignError, current_width, hv_clearance, load_design

SPEC = {
    "name": "cur",
    "board": {"size": [40, 26]},
    "parts": {
        "J1": {"part": "terminal-2p-5mm", "edge": "left"},
        "R1": {"symbol": "Device:R", "footprint": "Resistor_SMD:R_1206_3216Metric", "value": "47k"},
        "D1": {"part": "led", "color": "green"},
        "J2": {"part": "header", "count": 3, "edge": "right"},
    },
    "nets": {"VIN_48V": ["J1.1", "R1.1", "J2.1"], "GND": ["J1.2", "D1.K", "J2.2"], "LED": ["R1.2", "D1.A", "J2.3"]},
}


def test_ipc_numbers():
    assert round(current_width(1), 2) == 0.3 and round(current_width(3), 2) == 1.37
    assert [hv_clearance(v) for v in (12, 48, 120, 230, 400)] == [0.1, 0.6, 0.6, 1.25, 2.5]


def test_spec(kicad_lib):
    d = load_design({**SPEC, "currents": {"LED": 1, "VIN_48V": 2.2}}, kicad=kicad_lib)
    assert d.nets["LED"].width == 0.35 and d.nets["VIN_48V"].width == 0.9   # 0.30 / 0.88 mm, rounded up
    assert d.nets["VIN_48V"].supply                                             # a voltage in the name: a rail
    assert d.nets["VIN_48V"].voltage == 48 and d.nets["VIN_48V"].clearance == 0.6
    assert d.nets["LED"].clearance is None
    d = load_design({**SPEC, "voltages": {"LED": 120}}, kicad=kicad_lib)
    assert d.nets["LED"].clearance == 0.6
    with pytest.raises(DesignError, match="not a net"):
        load_design({**SPEC, "currents": {"VMOT": 1}}, kicad=kicad_lib)
    with pytest.raises(DesignError, match="0.01-20 A"):
        load_design({**SPEC, "currents": {"LED": 50}}, kicad=kicad_lib)
    wide = load_design({**SPEC, "currents": {"VIN_48V": 9}}, kicad=kicad_lib)
    assert wide.nets["VIN_48V"].width == 3.0 and any("2 oz" in w for w in wide.warnings)


def test_router_and_kicad_files(kicad_lib, tmp_path):
    d = load_design({**SPEC, "currents": {"LED": 1}}, kicad=kicad_lib)
    place(d)
    dsn = write_dsn(d, tmp_path / "c.dsn").read_text()
    assert "(class Sized" in dsn and "(width 350)" in dsn and "(clearance 600.1)" in dsn
    pro = json.loads(write_project(d, tmp_path / "c.kicad_pro").read_text())["net_settings"]
    assert {"netclass": "Current 0.35 mm", "pattern": "LED"} in pro["netclass_patterns"]
    assert any(c["name"] == "Current 0.35 mm" and c["track_width"] == 0.35 for c in pro["classes"])
    dru = write_rules(d, tmp_path / "c.kicad_dru").read_text()
    assert "A.NetName == 'VIN_48V' && A.Type != 'Pad'" in dru and "(min 0.6mm)" in dru


def test_review_checks_the_copper(kicad_lib):
    d = load_design({**SPEC, "currents": {"VIN_48V": 2}}, kicad=kicad_lib)
    place(d)
    j1, r1 = d.components["J1"], d.components["R1"]
    tracks = [Track("VIN_48V", "F.Cu", 0.3, [(j1.x, j1.y), (r1.x, r1.y)])]          # far too thin for 2 A
    items = {i.id: i for i in build_sheet(d, tracks, [Via("VIN_48V", r1.x, r1.y, 0.6, 0.3)]).items}
    cur = items["layout.current"]
    assert cur.status == "warn" and any("too narrow" in x for x in cur.details)
    assert any("vias side by side" in x for x in cur.details)
    assert items["layout.hv"].details == ["VIN_48V: 48 V → 0.6 mm to other copper"]
    ok = [Track("VIN_48V", "F.Cu", 0.8, [(j1.x, j1.y), (r1.x, r1.y)])]
    assert {i.id: i for i in build_sheet(d, ok, []).items}["layout.current"].status == "check"


def test_parallel_vias(kicad_lib):
    from pcbsmith.routecheck import clearance_violations, parallel_vias
    d = load_design({**SPEC, "currents": {"VIN_48V": 2}}, kicad=kicad_lib)
    place(d)
    j1, r1 = d.components["J1"], d.components["R1"]
    mid = ((j1.x + r1.x) / 2, d.board.height / 2)
    tracks = [Track("VIN_48V", "F.Cu", 0.9, [(j1.x, j1.y), mid]), Track("VIN_48V", "B.Cu", 0.9, [mid, (r1.x, r1.y)])]
    vias = [Via("VIN_48V", mid[0], mid[1], 0.6, 0.3)]
    added, notes = parallel_vias(d, tracks, vias)
    assert added == 2 and not notes and len(vias) == 3          # 2 A over ~0.9 A vias: three side by side
    assert all(t.width == d.nets["VIN_48V"].width == 0.8 for t in tracks[2:])   # links as wide as the net
    assert not clearance_violations(d, tracks, vias)
    items = {i.id: i for i in build_sheet(d, tracks, vias).items}
    assert any("3+ side by side" in x and "✓" in x for x in items["layout.current"].details)
