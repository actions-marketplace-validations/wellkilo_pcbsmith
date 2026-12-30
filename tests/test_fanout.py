"""BGA fan-out: dog-bone vias in the quadrant pattern, sized to the pitch and the fab."""

import math

from pcbsmith.fanout import fan_out, is_bga
from pcbsmith.placement import place
from pcbsmith.spec import load_design


def _cpld(kicad_lib, layers=4):
    spec = {"name": "bga", "board": {"layers": layers},
            "parts": {"U1": {"symbol": "CPLD_Altera:EPM240F100"},
                      "J1": {"part": "header", "count": 4, "edge": "left"},
                      "C1": {"part": "capacitor", "value": "100nF", "near": "U1.E7", "side": "bottom"}},
            "nets": {"3V3": ["U1.VCCINT", "U1.VCCIO1", "U1.VCCIO2", "J1.1", "C1.1"],
                     "GND": ["U1.GNDIO", "U1.GNDINT", "J1.2", "C1.2"],
                     "TCK": ["U1.TCK", "J1.3"], "A": ["U1.IO2_A1", "J1.4"]}}
    d = load_design(spec, kicad=kicad_lib)
    place(d)
    return d


def test_bga_fanout(kicad_lib):
    d = _cpld(kicad_lib)
    assert is_bga(d.components["U1"]) and not is_bga(d.components["J1"])
    (f,) = fan_out(d)
    assert f.note == "" and f.pitch == 1.0 and f.via == (0.6, 0.3)
    nets = sorted(v.net for v in f.vias)
    assert nets.count("TCK") == 1 and "A" not in nets            # the outer-ring ball (A1) escapes on top
    assert nets.count("GND") == 8 and nets.count("3V3") == 8     # every inner power ball gets its own via
    pos = [(round(v.x, 3), round(v.y, 3)) for v in f.vias]
    assert len(set(pos)) == len(pos)                              # no two balls share a gap
    for t in f.tracks:                                            # each dog-bone: ball -> via, half a diagonal
        (ax, ay), (bx, by) = t.points
        assert abs(math.hypot(bx - ax, by - ay) - math.sqrt(2) / 2) < 1e-3
    # the back side under the balls stays free for the vias: the decoupling cap sits beside them
    c1, u1 = d.components["C1"], d.components["U1"]
    assert c1.bottom and max(abs(c1.x - u1.x), abs(c1.y - u1.y)) > 5.0


def test_bga_too_fine_for_the_fab(kicad_lib):
    spec = {"name": "fine", "board": {"layers": 2, "fab": "aisler"},
            "parts": {"U1": {"symbol": "CPLD_Altera:EPM240F100"}, "J1": {"part": "header", "count": 2, "edge": "left"}},
            "nets": {"TCK": ["U1.TCK", "J1.1"], "TDI": ["U1.TDI", "J1.2"]}}
    d = load_design(spec, kicad=kicad_lib)
    place(d)
    (f,) = fan_out(d)
    assert f.vias == [] and "too fine for AISLER" in f.note
