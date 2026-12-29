"""Bottom-side parts, 4-layer boards, differential pairs and impedance estimates."""

import math

import pytest

from pcbsmith import sexpr
from pcbsmith.board import BoardWriter, Track, Via, write_project
from pcbsmith.diffpair import match_pairs, net_length
from pcbsmith.dsn import write_dsn
from pcbsmith.fab import jlc_rotation
from pcbsmith.geometry import local_box, to_board
from pcbsmith.impedance import Microstrip, diff_z, microstrip_z0, outer_microstrip, solve_width
from pcbsmith.parts import PartLibrary
from pcbsmith.placement import pad_positions, place
from pcbsmith.spec import DesignError, load_design

from .conftest import tiny_spec

# ---------------------------------------------------------------------- geometry / impedance

def test_bottom_transform_mirrors_local_y():
    # KiCad flips a footprint left/right: local y is negated, then the orientation is applied
    assert to_board(1.0, 2.0, 10.0, 20.0, 0.0) == (11.0, 22.0)
    assert to_board(1.0, 2.0, 10.0, 20.0, 0.0, bottom=True) == (11.0, 18.0)
    x, y = to_board(1.0, 0.0, 0.0, 0.0, 90.0, bottom=True)
    assert (round(x, 6), round(y, 6)) == (0.0, -1.0)
    assert local_box((-1, -2, 3, 4), 0.0, bottom=True) == (-1, -4, 3, 2)


def test_impedance_estimates():
    # 50 ohm on 1.6 mm FR-4 is the classic ~3 mm wide trace
    assert 2.8 < solve_width(50, Microstrip(h=1.6, er=4.5, t=0.035)) < 3.2
    # w = h on er 4.4 (no thickness): ~71 ohm (Wheeler / Hammerstad)
    assert 69 < microstrip_z0(1.0, Microstrip(1.0, 4.4, 0.0)) < 73
    m = outer_microstrip(4)
    w = solve_width(90, m, gap=0.15)
    assert 0.2 < w < 0.35 and abs(diff_z(w, 0.15, m) - 90) < 0.1
    with pytest.raises(ValueError):
        solve_width(5, m)


# ---------------------------------------------------------------------- bottom side

def _bottom_spec():
    spec = tiny_spec()
    spec["parts"]["R1"]["side"] = "bottom"
    spec["parts"]["D1"].update({"side": "bottom", "rot": 30})
    return spec


def test_bottom_side_board_file(kicad_lib):
    d = load_design(_bottom_spec(), kicad=kicad_lib)
    place(d)
    r1 = d.components["R1"]
    assert r1.bottom and not r1.both_sides
    # pad positions are mirrored copies of the library ones
    lib_pad = next(p for p in r1.footprint.pads if p.number == "1")
    (px, py), = pad_positions(r1)["1"]
    assert (round(px, 6), round(py, 6)) == tuple(round(v, 6) for v in to_board(lib_pad.x, lib_pad.y, r1.x, r1.y,
                                                                             r1.rot, True))
    tree = BoardWriter(d).board_node()
    fps = {str(sexpr.value(fp, "property", "")) for fp in sexpr.find_all(tree, "footprint")}
    assert fps  # parsed
    node = next(fp for fp in sexpr.find_all(tree, "footprint")
                if any(isinstance(e, list) and e[:3] == ["property", "Reference", "R1"] for e in fp))
    assert str(sexpr.find(node, "layer")[1]) == "B.Cu"
    pads = sexpr.find_all(node, "pad")
    assert all("B.Cu" in [str(v) for v in sexpr.find(p, "layers")[1:]] for p in pads)
    ref = next(e for e in node if isinstance(e, list) and e[:2] == ["property", "Reference"])
    assert str(sexpr.find(ref, "layer")[1]) == "B.SilkS"
    assert "mirror" in [str(v) for v in sexpr.find(sexpr.find(ref, "effects"), "justify")[1:]]
    silk = [g for g in node if isinstance(g, list) and g and g[0] == "fp_line" and "SilkS" in str(sexpr.find(g, "layer")[1])]
    assert silk and all(str(sexpr.find(g, "layer")[1]) == "B.SilkS" for g in silk)
    # JLCPCB CPL: bottom layer and mirrored rotation
    d1 = d.components["D1"]
    assert d1.rot == 30 and jlc_rotation(d1) == 150


def test_bottom_parts_may_sit_under_top_parts(kicad_lib):
    spec = {"board": {"size": [14, 10]},
            "parts": {"U1": {"part": "ams1117-3.3", "at": [7, 5]},
                      "C1": {"part": "capacitor", "value": "100nF", "near": "U1.VOUT", "side": "bottom"}},
            "nets": {"VOUT": ["U1.VOUT", "C1.1"], "GND": ["U1.GND", "C1.2"]}}
    d = load_design(spec, kicad=kicad_lib)
    place(d)
    c1, u1 = d.components["C1"], d.components["U1"]
    # right under the regulator: closer than the two courtyards would allow on one side
    assert math.hypot(c1.x - u1.x, c1.y - u1.y) < 3.0


def test_footprint_zones_are_placed_in_board_coordinates(kicad_lib):
    spec = {"board": {"size": [60, 40]},
            "parts": {"U1": {"part": "esp32-c3-wroom-02", "at": [30, 22], "rot": 90}},
            "nets": {}}
    d = load_design(spec, kicad=kicad_lib)
    place(d)
    tree = BoardWriter(d).board_node()
    fp = sexpr.find(tree, "footprint")
    zone = sexpr.find(fp, "zone")
    pts = [(float(xy[1]), float(xy[2])) for xy in sexpr.find_all(sexpr.find(sexpr.find(zone, "polygon"), "pts"), "xy")]
    # every point is near the module (board origin is at 100,100 in KiCad coordinates), not at 0,0
    assert all(abs(x - 130) < 20 and abs(y - 122) < 20 for x, y in pts)
    assert [str(v) for v in sexpr.find(zone, "layers")[1:]] == ["F.Cu", "B.Cu"]


# ---------------------------------------------------------------------- 4 layers

def _four_layer_spec():
    spec = tiny_spec()
    spec["board"]["layers"] = 4
    spec["parts"]["C1"] = {"part": "capacitor", "value": "100nF"}
    spec["nets"]["VIN"].append("C1.1")
    spec["nets"]["GND"].append("C1.2")
    spec["power_nets"] = ["VIN"]
    return spec


def test_four_layer_board_and_dsn(kicad_lib, tmp_path):
    d = load_design(_four_layer_spec(), kicad=kicad_lib)
    assert d.copper_layers == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert d.plane_nets() == {"In1.Cu": "GND", "In2.Cu": "VIN"} and d.solid_planes() == {"In1.Cu"}
    place(d)
    tree = BoardWriter(d).board_node()
    layers = {str(e[1]): str(e[2]) for e in sexpr.find(tree, "layers")[1:]}
    assert layers["In1.Cu"] == "power" and layers["In2.Cu"] == "mixed"
    assert sexpr.find(sexpr.find(tree, "setup"), "stackup") is not None
    zones = {tuple(str(v) for v in sexpr.find(z, "layers")[1:]): str(sexpr.find(z, "net")[1])
             for z in sexpr.find_all(tree, "zone")}
    assert zones[("F.Cu", "In1.Cu", "B.Cu")] == "GND" and zones[("In2.Cu",)] == "VIN"
    dsn = write_dsn(d, tmp_path / "t.dsn").read_text()
    assert "(type power)" in dsn and "(plane GND" in dsn and "Via[0-3]" in dsn
    assert "(plane VIN" not in dsn          # In2 stays a routing layer by default


def test_four_layer_spec_errors(kicad_lib):
    spec = _four_layer_spec()
    spec["board"]["layers"] = 8
    spec["board"]["planes"] = ["GND", "NOPE"]
    with pytest.raises(DesignError) as ei:
        load_design(spec, kicad=kicad_lib)
    text = "\n".join(ei.value.errors)
    assert "board.layers" in text and "NOPE" in text


def test_two_named_planes_make_in2_solid(kicad_lib):
    spec = _four_layer_spec()
    spec["board"]["planes"] = ["GND", "VIN"]
    d = load_design(spec, kicad=kicad_lib)
    assert d.solid_planes() == {"In1.Cu", "In2.Cu"}


# ---------------------------------------------------------------------- differential pairs

def _usb_spec(layers=2, pairs=None):
    spec = {"board": {"size": [30, 20], "layers": layers},
            "parts": {"J1": {"part": "usb-c-16p", "edge": "left"}, "U1": {"part": "ch340c"},
                      "C1": {"part": "capacitor", "value": "100nF"}},
            "nets": {"USB_DP": ["J1.DP", "U1.UD+"], "USB_DN": ["J1.DN", "U1.UD-"],
                     "VBUS": ["J1.VBUS", "U1.VCC", "C1.1"], "GND": ["J1.GND", "U1.GND", "C1.2"]}}
    if pairs is not None:
        spec["diff_pairs"] = pairs
    return spec


def test_diff_pairs_detected_and_sized(kicad_lib):
    d = load_design(_usb_spec(), kicad=kicad_lib)
    (dp,) = d.diff_pairs
    assert (dp.name, dp.p, dp.n, dp.auto, dp.controlled) == ("USB", "USB_DP", "USB_DN", True, False)
    assert d.nets["USB_DP"].klass == "Diff"
    d4 = load_design(_usb_spec(4, {"USB": {"nets": ["USB_DP", "USB_DN"], "max_skew": 0.2}}), kicad=kicad_lib)
    (dp4,) = d4.diff_pairs
    assert dp4.controlled and not dp4.auto and dp4.max_skew == 0.2
    assert dp4.est_impedance is not None and dp4.est_impedance >= 85
    assert not load_design(_usb_spec(pairs=[]), kicad=kicad_lib).diff_pairs
    with pytest.raises(DesignError):
        load_design(_usb_spec(pairs=[["USB_DP", "NOPE"]]), kicad=kicad_lib)


def test_length_matching_adds_a_serpentine(kicad_lib):
    d = load_design(_usb_spec(), kicad=kicad_lib)
    d.board.width, d.board.height = 60.0, 40.0
    for c in d.components.values():          # park the parts out of the way
        c.x, c.y, c.placed = 50.0, 30.0, False
    tracks = [Track("USB_DP", "F.Cu", 0.25, [(5.0, 10.0), (35.0, 10.0)]),
              Track("USB_DN", "F.Cu", 0.25, [(5.0, 10.6), (33.0, 10.6)])]
    res, = match_pairs(d, tracks, [])
    assert res.skew_before == pytest.approx(2.0) and res.meanders >= 1
    assert res.skew < 0.05 and res.ok
    # bumps go away from the partner (DP is above DN, so DN bumps downwards)
    assert max(p[1] for p in tracks[1].points) > 10.6 and min(p[1] for p in tracks[1].points) >= 10.6 - 1e-9
    assert net_length(tracks, [], "USB_DN") == pytest.approx(30.0, abs=0.05)


def test_skew_rules_file(kicad_lib, tmp_path):
    d = load_design(_usb_spec(pairs={"USB": {"nets": ["USB_DP", "USB_DN"], "max_skew": 0.25}}), kicad=kicad_lib)
    place(d)
    from pcbsmith.board import write_rules
    p = write_rules(d, tmp_path / "x.kicad_dru")
    text = p.read_text()
    assert "(constraint skew (max 0.25mm))" in text and "USB_DP" in text
    write_project(d, tmp_path / "x.kicad_pro")
    assert '"Diff"' in (tmp_path / "x.kicad_pro").read_text()
    assert write_rules(d, tmp_path / "x.kicad_dru", []) is None and not (tmp_path / "x.kicad_dru").exists()


def test_vias_count_towards_length():
    tracks = [Track("A", "F.Cu", 0.2, [(0, 0), (3, 4)])]
    assert net_length(tracks, [Via("A", 1, 1, 0.6, 0.3)], "A", via_len=1.6) == pytest.approx(6.6)


def test_parts_library_has_side_aware_resolution():
    # sanity: the curated library still loads (guards against YAML edits in this feature)
    assert "esp32-s3-wroom-1" in PartLibrary().entries


def test_kicad_skew_violations_become_length_offsets():
    from pcbsmith.diffpair import kicad_offsets
    from pcbsmith.kicad import DrcItem

    class _D:  # minimal design stand-in: only the board thickness is used
        class board:
            thickness = 1.6

    tracks = [Track("USB_DP", "F.Cu", 0.2, [(0, 0), (10, 0)]), Track("USB_DN", "F.Cu", 0.2, [(0, 1), (10.3, 1)])]
    v = DrcItem(type="skew_out_of_range", severity="error",
                description="Skew between tracks out of range (rule 'diff pair USB: skew' max skew 0.1500 mm; "
                            "actual -0.2738 mm; target net length 10.5000 mm (from USB_DN); actual 9.9000 mm)",
                items=[{"description": "Track [USB_DP] on F.Cu, length 0.7850 mm"}])
    off = kicad_offsets(_D, tracks, [], [v])
    assert off["USB_DN"] == pytest.approx(0.2) and off["USB_DP"] == pytest.approx(-0.1)


# ---------------------------------------------------------------------- 6 layers, HDI vias

def test_six_layer_board(kicad_lib, tmp_path):
    spec = _four_layer_spec()
    spec["board"]["layers"] = 6
    d = load_design(spec, kicad=kicad_lib)
    assert d.copper_layers == ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"]
    assert d.solid_planes() == {"In1.Cu", "In4.Cu"}
    assert d.plane_nets() == {"In1.Cu": "GND", "In2.Cu": "GND", "In3.Cu": "VIN", "In4.Cu": "GND"}
    place(d)
    tree = BoardWriter(d).board_node()
    layers = {str(e[1]): (int(e[0]), str(e[2])) for e in sexpr.find(tree, "layers")[1:]}
    assert layers["In4.Cu"] == (10, "power") and layers["In3.Cu"] == (8, "mixed")
    st = sexpr.find(sexpr.find(tree, "setup"), "stackup")
    assert any(isinstance(e, list) and str(e[1]) == "dielectric 5" for e in st)
    dsn = write_dsn(d, tmp_path / "t.dsn").read_text()
    assert "(plane GND" in dsn and "Via[0-5]" in dsn and dsn.count("(type power)") == 2


def test_hdi_vias_round_trip(kicad_lib, tmp_path):
    from pcbsmith.board import write_rules
    from pcbsmith.dsn import read_ses, via_spans
    spec = _four_layer_spec()
    spec["board"]["layers"] = 6
    spec["rules"] = {"hdi": True}
    d = load_design(spec, kicad=kicad_lib)
    assert via_spans(d) == [(0, 5, (0.6, 0.3)), (0, 1, (0.25, 0.1)), (4, 5, (0.25, 0.1)), (1, 4, (0.45, 0.2))]
    place(d)
    dsn = write_dsn(d, tmp_path / "t.dsn").read_text()
    assert "Via[0-1]_250:100_um" in dsn and "Via[1-4]_450:200_um" in dsn
    ses = tmp_path / "t.ses"
    ses.write_text("""(session t (routes (resolution um 10) (parser (string_quote ")) (network_out
      (net GND (via "Via[0-1]_250:100_um" 30000 -20000) (via "Via[1-4]_450:200_um" 40000 -20000)
                (via "Via[0-5]_600:300_um" 50000 -20000)))))""")
    vias = read_ses(ses, d).vias
    assert [(v.layers, v.diameter, v.kind(d.copper_layers)) for v in vias] == [
        (("F.Cu", "In1.Cu"), 0.25, "micro"), (("In1.Cu", "In4.Cu"), 0.45, "buried"), (("F.Cu", "B.Cu"), 0.6, "through")]
    tree = BoardWriter(d, vias=vias).board_node()
    heads = [e[1] if len(e) > 1 and isinstance(e[1], str) else "through" for e in sexpr.find_all(tree, "via")]
    assert heads == ["micro", "buried", "through"]
    rules = write_rules(d, tmp_path / "t.kicad_dru", []).read_text()
    assert "Via_Type == 'Micro'" in rules and "(constraint hole_size (min 0.1mm))" in rules
    with pytest.raises(DesignError):
        load_design({**tiny_spec(), "rules": {"hdi": True}}, kicad=kicad_lib)


# ---------------------------------------------------------------------- coupled pair routing

def test_coupled_pair_routing(kicad_lib):
    from pcbsmith.diffpair import _pt_seg
    from pcbsmith.pairroute import route_pairs
    spec = {"board": {"size": [40, 24], "layers": 4},
            "parts": {"J1": {"part": "usb-c-16p", "edge": "left"}, "U1": {"part": "ch340c", "at": [28, 12]},
                      "C1": {"part": "capacitor", "value": "100nF", "at": [28, 20]}},
            "nets": {"USB_DP": ["J1.DP", "U1.UD+"], "USB_DN": ["J1.DN", "U1.UD-"],
                     "VBUS": ["J1.VBUS", "U1.VCC", "C1.1"], "GND": ["J1.GND", "U1.GND", "C1.2"]}}
    d = load_design(spec, kicad=kicad_lib)
    (dp,) = d.diff_pairs
    assert dp.coupled                                  # default on 4-layer boards
    place(d)
    (res,) = route_pairs(d)
    assert res.joints == 1, res.skipped
    dp_tracks = [t for t in res.tracks if t.net == "USB_DP"]
    dn_tracks = [t for t in res.tracks if t.net == "USB_DN"]
    assert dp_tracks and dn_tracks and res.coupled_length > 2
    # side by side: (almost) every DP corner has the DN track within a pitch or two
    pitch = dp.width + dp.gap
    far = [p for t in dp_tracks for p in t.points[1:-1]
           if min(_pt_seg(p, a, b) for u in dn_tracks for a, b in zip(u.points, u.points[1:])) > pitch * 2.5]
    assert len(far) <= 2
    d2 = load_design({**spec, "board": {"size": [40, 24]}}, kicad=kicad_lib)
    assert not d2.diff_pairs[0].coupled               # 2 layers: length matching only, unless asked


# ---------------------------------------------------------------------- preview + playground

def test_preview_svg_and_playground(kicad_lib):
    import json
    import xml.etree.ElementTree as ET

    from pcbsmith.playground import run
    from pcbsmith.preview import board_svg
    d = load_design(_bottom_spec(), kicad=kicad_lib)
    place(d)
    svg = board_svg(d)
    root = ET.fromstring(svg)                         # well-formed
    assert root.tag.endswith("svg") and "R1" in svg and "#5b9bd5" in svg   # back-side pads drawn blue
    import yaml
    r = json.loads(run(yaml.safe_dump(tiny_spec())))
    assert r["ok"] and r["stats"]["parts"] == 3 and r["kicad_pcb"].startswith("(kicad_pcb")
    bad = json.loads(run("parts:\n  U1: {part: ams1117}\nnets: {}\n"))
    assert not bad["ok"] and any("ams1117" in e for e in bad["errors"])
    online = json.loads(run("parts:\n  U1: {lcsc: C2040}\nnets: {}\n"))
    assert not online["ok"] and "CLI" in online["errors"][0]
