"""Length groups: a parallel bus matched in length with serpentines, re-checked by KiCad's skew rule."""

import pytest

from pcbsmith.board import Track, write_rules
from pcbsmith.diffpair import match_groups, net_length
from pcbsmith.geometry import to_board
from pcbsmith.placement import place
from pcbsmith.routecheck import clearance_violations
from pcbsmith.spec import DesignError, load_design

SPEC = {
    "name": "bus",
    "board": {"size": [60, 30]},
    "parts": {"J1": {"part": "header", "count": 4, "at": [5, 10]}, "J2": {"part": "header", "count": 4, "at": [55, 10]}},
    "length_groups": {"BUS": {"nets": "D*", "max_skew": 1}},
    "nets": {f"D{i}": [f"J1.{i + 1}", f"J2.{i + 1}"] for i in range(4)},
}


def _pad(d, ref, num):
    c = d.components[ref]
    p = next(p for p in c.footprint.pads if p.number == num)
    return to_board(p.x, p.y, c.x, c.y, c.rot, c.bottom)


def test_bus_is_matched(kicad_lib, tmp_path):
    d = load_design(SPEC, kicad=kicad_lib)
    assert [g.nets for g in d.length_groups] == [["D0", "D1", "D2", "D3"]]
    place(d)
    tracks = []
    for i in range(4):                       # straight across, except D0: a 12 mm detour above the bus
        (ax, ay), (bx, by) = _pad(d, "J1", str(i + 1)), _pad(d, "J2", str(i + 1))
        mid = [(20, ay), (20, ay - 6), (30, ay - 6), (30, ay)] if i == 0 else []
        tracks.append(Track(f"D{i}", "F.Cu", 0.25, [(ax, ay)] + mid + [(bx, by)]))
    before = {t.net: net_length(tracks, [], t.net) for t in tracks}
    assert max(before.values()) - min(before.values()) > 10
    assert clearance_violations(d, tracks, []) == []

    res = match_groups(d, tracks, [])
    g = res[0]
    assert g.ok and g.skew <= 1 and g.meanders > 0, g
    assert clearance_violations(d, tracks, []) == []
    rules = write_rules(d, tmp_path / "bus.kicad_dru", [])
    assert "length group BUS" in rules.read_text() and "skew (max 1mm)" in rules.read_text()


def test_length_group_errors(kicad_lib):
    for groups, msg in (({"X": {"nets": ["D0"]}}, "at least two"), ({"X": {"nets": ["NOPE", "D0"]}}, "no net"),
                        ({"X": {"nets": "D*", "max_skew": 0}}, "max_skew"),
                        ({"X": ["D0", "D1"], "Y": ["D1", "D2"]}, "already in length group")):
        with pytest.raises(DesignError, match=msg):
            load_design({**SPEC, "length_groups": groups}, kicad=kicad_lib)
