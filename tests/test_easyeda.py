"""LCSC/EasyEDA import: footprint conversion, symbol pins, resolution (offline, synthetic data)."""

import json

import pytest

from pcbsmith import easyeda
from pcbsmith.kicadlib import parse_footprint
from pcbsmith.sexpr import find, find_all, parse

# A tiny hand-made EasyEDA component: origin (4000, 3000), units of 10 mil.
FOOTPRINT = {
    "head": {"x": 4000, "y": 3000, "c_para": {"package": "TEST-4"}},
    "shape": [
        # SMD rect pads 1/2 at x = -/+ 10 units (2.54 mm), 4 x 6 units
        "PAD~RECT~3990~3000~4~6~1~~1~0~3988 2997 3992 2997 3992 3003 3988 3003~0~g1~0~~Y~0",
        "PAD~RECT~4010~3000~4~6~1~~2~0~4008 2997 4012 2997 4012 3003 4008 3003~0~g2~0~~Y~0",
        # polygon pad 3 (triangle)
        "PAD~POLYGON~4000~2990~4~4~1~~3~0~3998 2992 4002 2992 4000 2988~0~g3~0~~Y~0",
        # through-hole oval shield pad with a slot: hole radius 1.5 units, slot length 5 units
        "PAD~OVAL~4000~3015~5~8~11~~SH~1.5~~0~g4~5~~Y~0",
        # mechanical hole, radius 2 units
        "HOLE~4020~3010~2~g5~0",
        # silkscreen line, circle and arc
        "TRACK~0.6~3~~3985 2990 4015 2990~g6~0",
        "CIRCLE~3985~3008~1~0.6~3~g7~0",
        "ARC~0.6~3~~M 3990 3010 A 5 5 0 0 1 4000 3010~~g8~0",
        # component body outline (used for the courtyard)
        "TRACK~0.4~99~~3984 2986 4016 2986 4016 3019 3984 3019 3984 2986~g9~0",
        'SVGNODE~{"layerid":"19","attrs":{"uuid":"abc123","c_etype":"outline3D","c_origin":"4001,3002",'
        '"z":"-2","c_rotation":"0,0,90","title":"TEST-4"}}',
    ],
}
SYMBOL = {
    "head": {"x": 0, "y": 0, "c_para": {"pre": "U?", "name": "TESTCHIP", "Manufacturer Part": "TC-1",
                                         "Manufacturer": "Acme"}},
    "shape": [
        "P~show~4~1~0~0~180~p1~0^^0~0^^M 0 0 h -10~#000^^1~5~0~0~VCC~start~~~#00f^^1~-5~0~0~1~end~~~#00f",
        "P~show~3~2~0~10~180~p2~0^^0~10^^M 0 10 h -10~#000^^1~5~10~0~IO~start~~~#00f^^1~-5~10~0~2~end~~~#00f",
        "P~show~4~3~0~20~180~p3~0^^0~20^^M 0 20 h -10~#000^^1~5~20~0~GND~start~~~#00f^^1~-5~20~0~3~end~~~#00f",
        "P~show~0~SH~0~30~180~p4~0^^0~30^^M 0 30 h -10~#000^^1~5~30~0~SHIELD~start~~~#00f^^1~-5~30~0~SH~end~~~#00f",
    ],
}
RESULT = {"title": "TC-1", "description": "test chip", "dataStr": SYMBOL,
          "packageDetail": {"title": "TEST-4", "dataStr": FOOTPRINT}}


def test_convert_footprint_geometry():
    text, info = easyeda.convert_footprint(FOOTPRINT, "C999", "test")
    fp = parse_footprint(text, lib="LCSC")
    assert fp.pad_numbers() == ["1", "2", "3", "SH"]
    p1 = next(p for p in fp.pads if p.number == "1")
    assert (p1.x, p1.y, p1.w, p1.h) == (-2.54, 0.0, round(4 * 0.254, 4), round(6 * 0.254, 4))
    assert p1.kind == "smd" and "F.Cu" in p1.layers
    poly = next(p for p in fp.pads if p.number == "3")
    assert poly.shape == "custom"
    sh = next(p for p in fp.pads if p.number == "SH")
    assert sh.kind == "thru_hole" and sh.drill == (round(3 * 0.254, 4), round(5 * 0.254, 4))  # vertical slot
    hole = next(p for p in fp.pads if p.kind == "np_thru_hole")
    assert hole.drill == (round(4 * 0.254, 4),) * 2
    # courtyard covers the body outline (+0.25 mm)
    assert fp.courtyard[0] <= -16 * 0.254 - 0.24 and fp.courtyard[3] >= 19 * 0.254 + 0.24
    tree = parse(text)
    layers = {str(find(g, "layer")[1]) for g in tree if isinstance(g, list) and str(g[0]).startswith("fp_")}
    assert {"F.SilkS", "F.Fab", "F.CrtYd"} <= layers
    assert find_all(tree, "fp_arc") and find_all(tree, "fp_circle")
    model = find(tree, "model")
    assert str(model[1]) == "${KIPRJMOD}/3dmodels/C999.step"
    assert info["model"]["offset"] == [0.254, -0.508, -0.508] and info["model"]["rotate"][2] == 270
    assert not info["smd"]


def test_symbol_pins_and_map():
    pins = easyeda.parse_symbol_pins(RESULT)
    assert [(p.number, p.name, p.etype) for p in pins] == [
        ("1", "VCC", "power_in"), ("2", "IO", "bidirectional"), ("3", "GND", "power_in"), ("SH", "SHIELD", "unspecified")]


def test_import_and_resolve(tmp_path, monkeypatch, kicad_lib):
    monkeypatch.setenv("PCBSMITH_CACHE", str(tmp_path))
    monkeypatch.setattr(easyeda, "fetch_component", lambda code: json.loads(json.dumps(RESULT)))
    monkeypatch.setattr(easyeda, "_get", lambda url, timeout=40: b"not a step file")
    import pcbsmith.lcsc as lcsc
    monkeypatch.setattr(lcsc, "search_jlc", lambda code, limit=5: [{"lcsc": code, "jlc_library": "basic"}])
    imp = easyeda.import_lcsc("c999")
    assert imp.footprint == "LCSC:C999" and imp.value == "TC-1" and imp.jlc == "basic" and not imp.model
    assert imp.pins["VCC"] == ["1"] and imp.pins["SHIELD"] == ["SH"]
    assert easyeda.load_imported("C999").pins == imp.pins           # cached

    from pcbsmith.spec import load_design
    d = load_design({"parts": {"U1": {"lcsc": "C999"}, "R1": {"part": "resistor", "value": "10k"}},
                     "nets": {"VCC": ["U1.VCC", "R1.1"], "IO": ["U1.IO", "R1.2"]}}, kicad=kicad_lib)
    u1 = d.components["U1"]
    assert u1.footprint.lib_id == "LCSC:C999" and u1.part.lcsc == "C999" and u1.part.jlc == "basic"
    assert d.net_of("U1", "1") == "VCC"


def test_bad_numbers():
    with pytest.raises(easyeda.ImportError_):
        easyeda.import_lcsc("2040")
