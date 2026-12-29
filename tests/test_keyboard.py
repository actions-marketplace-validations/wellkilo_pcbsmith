"""Key switches on a grid (`anchor: center`), edge connectors next to fixed parts, `parts show Lib:Name`."""

import json

from pcbsmith.cli import main
from pcbsmith.geometry import to_board
from pcbsmith.placement import place
from pcbsmith.spec import load_design


def _court_centre(c):
    x0, y0, x1, y1 = c.footprint.courtyard
    return to_board((x0 + x1) / 2, (y0 + y1) / 2, c.x, c.y, c.rot, c.bottom)


def test_key_switch_at_is_its_centre(kicad_lib):
    spec = {
        "name": "keys", "board": {"size": [60, 30]},
        "parts": {
            "SW1": {"part": "switch-mx", "at": [12, 15]},
            "SW2": {"part": "switch-mx", "at": [31.05, 15, 90]},
            "D1": {"part": "diode-1n4148w", "near": "SW1.2"},
            "D2": {"part": "diode-1n4148w", "near": "SW2.2"},
            "J1": {"part": "header", "count": 3, "edge": "right"},
        },
        "nets": {"COL": ["SW1.1", "SW2.1", "J1.1"], "K1": ["SW1.2", "D1.A"], "K2": ["SW2.2", "D2.A"],
                 "ROW": ["D1.K", "D2.K", "J1.2"]},
    }
    d = load_design(spec, kicad=kicad_lib)
    place(d)
    for ref, want in (("SW1", (12, 15)), ("SW2", (31.05, 15))):
        c = d.components[ref]
        cx, cy = _court_centre(c)
        assert abs(cx - want[0]) < 1e-6 and abs(cy - want[1]) < 1e-6, (ref, cx, cy)
    # the KiCad footprint's origin is pin 1, not the key centre
    assert (d.components["SW1"].x, d.components["SW1"].y) != (12, 15)
    assert d.components["SW1"].part.dnp          # hand-soldered, not in the assembly files


def test_edge_connector_not_dragged_by_ground(kicad_lib):
    # the only placed neighbour when J1 goes down is the encoder's GND pin at the far right:
    # that must not pull the connector into the corner
    spec = {
        "name": "edge", "board": {"size": [60, 40]},
        "parts": {
            "J1": {"part": "usb-c-16p", "edge": "top"},
            "SW1": {"part": "encoder-ec11", "at": [48, 26]},
            "R1": {"part": "resistor", "value": "5.1k"},
            "R2": {"part": "resistor", "value": "5.1k"},
            "C1": {"part": "capacitor", "value": "10uF"},
        },
        "nets": {"GND": ["J1.GND", "SW1.C", "R1.2", "R2.2", "C1.2"], "CC1": ["J1.CC1", "R1.1"],
                 "CC2": ["J1.CC2", "R2.1"], "VBUS": ["J1.VBUS", "C1.1"]},
    }
    d = load_design(spec, kicad=kicad_lib)
    place(d)
    j1 = d.components["J1"]
    assert abs(_court_centre(j1)[0] - 30) < 3, j1.x


def test_parts_show_any_kicad_symbol(kicad_lib, capsys):
    assert main(["parts", "show", "MCU_Microchip_ATmega:ATmega32U4-A", "--json"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["footprint"] == "Package_QFP:TQFP-44_10x10mm_P0.8mm"
    assert info["pins"]["UCAP"] == ["6"] and set(info["pins"]["GND"]) == {"15", "23", "35", "43"}
    # a symbol without a default footprint still lists its pins and says what is missing
    assert main(["parts", "show", "Device:RotaryEncoder_Switch", "--json"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["footprint"] is None and {"A", "B", "C", "S1", "S2"} <= set(info["pins"])
    assert main(["parts", "show", "Nope:Nothing"]) == 2


def test_stand_in_models(kicad_lib, tmp_path):
    import re

    from pcbsmith.board import BoardWriter
    from pcbsmith.models import MODELS, write_models
    from pcbsmith.parts import PartLibrary
    from pcbsmith.sexpr import dumps

    for key, e in PartLibrary().entries.items():
        if e.get("model"):
            assert e["model"].startswith("lib:") or e["model"] in MODELS, key
    paths = write_models(list(MODELS) + ["lib:Whatever.step"], tmp_path)
    assert len(paths) == len(MODELS)
    for p in paths:
        text = p.read_text()
        assert text.startswith("#VRML V2.0 utf8")
        for pts, idx in re.findall(r"point \[ ([^\]]*) \].*?coordIndex \[ ([^\]]*) \]", text, re.S):
            n = len(pts.split(","))
            assert max(int(i) for i in idx.split(",")) < n

    spec = {
        "name": "models", "board": {"size": [40, 30]},
        "parts": {"J1": {"part": "usb-c-16p", "edge": "left"}, "U1": {"part": "tp4056"},
                  "SW1": {"part": "button-ts1187a"}},
        "nets": {"VBUS": ["J1.VBUS", "U1.VCC"], "GND": ["J1.GND", "U1.GND", "SW1.2"], "X": ["SW1.1", "U1.CE"]},
    }
    d = load_design(spec, kicad=kicad_lib)
    place(d)
    pcb = dumps(BoardWriter(d).board_node())
    assert "${KIPRJMOD}/3dmodels/pcbsmith-usb-c-receptacle.wrl" in pcb
    assert "${KIPRJMOD}/3dmodels/pcbsmith-tactile-5mm.wrl" in pcb
    assert "3DMODEL_DIR}/Package_SO.3dshapes/SOIC-8_3.9x4.9mm_P1.27mm.step" in pcb
    assert "USB_C_Receptacle_HRO_TYPE-C-31-M-12.step" not in pcb
    # every board carries a coloured stackup (the renders use it)
    assert '(color "#0D5C34E6")' in pcb and '(copper_finish "HAL SnPb")' in pcb


def test_auto_size_keeps_fixed_parts_on_the_board(kicad_lib):
    from pcbsmith.geometry import contains
    from pcbsmith.placement import _court
    keys = {f"SW{i + 1}": {"part": "switch-mx", "at": [12 + 19.05 * (i % 3), 40 + 19.05 * (i // 3)]} for i in range(6)}
    spec = {"name": "auto", "parts": {**keys, "J1": {"part": "header", "count": 6, "edge": "top"}},
            "nets": {f"K{i + 1}": [f"SW{i + 1}.1", f"J1.{i + 1}"] for i in range(6)}}
    d = load_design(spec, kicad=kicad_lib)
    place(d)
    board = (0.0, 0.0, d.board.width, d.board.height)
    for ref in keys:
        c = d.components[ref]
        x0, y0, x1, y1 = _court(c, c.rot)
        assert contains(board, (c.x + x0, c.y + y0, c.x + x1, c.y + y1)), (ref, d.board.width, d.board.height)


def test_clearance_check_catches_close_vias(kicad_lib):
    from pcbsmith.board import Track, Via
    from pcbsmith.routecheck import clearance_violations

    from .conftest import tiny_spec
    d = load_design(tiny_spec(), kicad=kicad_lib)
    via = Via("VIN", 5.0, 5.0, 0.6, 0.3)
    # track edge 0.15 mm from the via edge: below the 0.2 mm default clearance
    close = Track("LED", "B.Cu", 0.25, [(0.0, 5.0 + 0.3 + 0.15 + 0.125), (10.0, 5.0 + 0.3 + 0.15 + 0.125)])
    far = Track("LED", "F.Cu", 0.25, [(0.0, 5.0 - 0.3 - 0.25 - 0.125), (10.0, 5.0 - 0.3 - 0.25 - 0.125)])
    same = Track("VIN", "F.Cu", 0.25, [(5.0, 5.0), (5.0, 9.0)])
    bad = clearance_violations(d, [close, far, same], [via])
    assert len(bad) == 1 and "B.Cu" in bad[0] and "0.150 mm < 0.200 mm" in bad[0]
    # crossing tracks of two nets on one layer
    x1 = Track("LED", "F.Cu", 0.25, [(0.0, 0.0), (4.0, 4.0)])
    x2 = Track("GND", "F.Cu", 0.25, [(0.0, 4.0), (4.0, 0.0)])
    assert len(clearance_violations(d, [x1, x2], [])) == 1


def test_matrix_expansion():
    from pcbsmith.keyboard import expand_matrix
    spec = {"parts": {"U1": {"part": "atmega32u4-au"}, "SW1": {"part": "button-ts1187a"}},
            "nets": {"ROW0": ["J9.1"]},
            "matrix": {"rows": 2, "cols": 3, "at": [10, 20], "pitch": [19, 18], "skip": [[1, 2]],
                       "row_pins": ["U1.PD4", "U1.PD6"], "col_pins": ["U1.PB4", "U1.PB5", "U1.PB6"],
                       "ref_start": 2, "diode_direction": "row2col"}}
    out, errors, warnings = expand_matrix(spec)
    assert not errors and not warnings and "matrix" not in out
    keys = sorted(r for r in out["parts"] if r.startswith("SW") and r != "SW1")
    assert keys == ["SW2", "SW3", "SW4", "SW5", "SW6"]                    # 2x3 minus the skipped key
    assert out["parts"]["SW4"]["at"] == [48, 20] and out["parts"]["SW6"]["at"] == [29, 38]
    assert out["parts"]["D5"] == {"part": "diode-1n4148w", "near": "SW5.2", "block": "Key matrix"}
    assert out["nets"]["ROW0"] == ["J9.1", "U1.PD4", "D2.A", "D3.A", "D4.A"]   # merged, row2col: anode to row
    assert out["nets"]["K2"] == ["SW2.2", "D2.K"]
    assert out["nets"]["COL2"] == ["U1.PB6", "SW4.1"]
    # clashes and bad input are reported, not silently overwritten
    _, errors, _ = expand_matrix({"parts": {"SW1": {}}, "matrix": {"rows": 1, "cols": 2, "at": [5, 5]}})
    assert any("SW1" in e and "ref_start" in e for e in errors)
    _, errors, _ = expand_matrix({"matrix": {"rows": 0, "cols": 2, "at": [5, 5]}})
    assert errors and "rows" in errors[0]
    _, errors, _ = expand_matrix({"matrix": {"rows": 1, "cols": 2, "at": [5, 5], "col_pins": ["U1.PB4"]}})
    assert any("col_pins" in e for e in errors)


def test_matrix_spec_loads(kicad_lib):
    spec = {"name": "pad", "board": {"size": [60, 45]},
            "parts": {"J1": {"part": "header", "count": 5, "edge": "top"}},
            "matrix": {"rows": 2, "cols": 2, "at": [20, 18], "row_pins": ["J1.1", "J1.2"],
                       "col_pins": ["J1.3", "J1.4"]},
            "nets": {"GND": ["J1.5"]}}
    d = load_design(spec, kicad=kicad_lib)
    place(d)
    assert {"SW1", "SW4", "D1", "D4"} <= set(d.components)
    assert sorted(d.nets["ROW1"].pins) == [("D3", "1"), ("D4", "1"), ("J1", "2")]   # 1N4148W pad 1 = K


def test_init_example(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--example", "usb-c-led"]) == 0
    assert (tmp_path / "usb-c-led.yaml").read_text().startswith("# USB-C powered")
    assert main(["init", "--example", "usb-c-led"]) == 2               # no silent overwrite
    assert main(["init", "--example", "macropad-32u4", "pad.yaml"]) == 0 and (tmp_path / "pad.yaml").is_file()
    capsys.readouterr()
    assert main(["init", "--example"]) == 0 and "ortho-4x12" in capsys.readouterr().out
    assert main(["init", "--example", "nope"]) == 2


def test_connector_pin_labels(kicad_lib):
    from pcbsmith.board import BoardWriter
    from pcbsmith.sexpr import dumps
    from pcbsmith.silk import layout_pin_labels, pin_label_box

    spec = {"name": "lbl", "parts": {
                "J1": {"part": "header", "count": 4, "edge": "right"},
                "U1": {"part": "ams1117-3.3"},
                "C1": {"part": "capacitor", "value": "10uF", "near": "U1.VIN"},
                "C2": {"part": "capacitor", "value": "22uF", "near": "U1.VOUT"}},
            "nets": {"VIN": ["J1.1", "U1.VIN", "C1.1"], "3V3": ["J1.2", "U1.VOUT", "C2.1"],
                     "GND": ["J1.3", "U1.GND", "C1.2", "C2.2"], "SDA": ["J1.4"]}}
    d = load_design(spec, kicad=kicad_lib)
    place(d)
    labels = layout_pin_labels(d)
    assert [lab.text for lab in labels] == ["VIN", "3V3", "GND", "SDA"]   # named, even if only on J1
    j1 = d.components["J1"]
    for lab in labels:                    # inside the board, left of the header (the board side)
        b = pin_label_box(lab)
        assert 0 < b[0] and b[2] < j1.x and 0 < b[1] and b[3] < d.board.height
    pcb = dumps(BoardWriter(d).board_node())
    assert '(gr_text "VIN"' in pcb and '(gr_text "GND"' in pcb
    spec["board"] = {"pin_labels": False}
    d = load_design(spec, kicad=kicad_lib)
    place(d)
    assert layout_pin_labels(d) == [] and "gr_text" not in dumps(BoardWriter(d).board_node())


def test_round_board(kicad_lib):
    import math

    from pcbsmith.board import BoardWriter
    from pcbsmith.dsn import write_dsn
    from pcbsmith.placement import _court
    from pcbsmith.sexpr import dumps

    leds = {f"D{k + 1}": {"part": "ws2812b", "at": [20 + 13 * math.cos(math.radians(90 - 60 * k)),
                                                    20 - 13 * math.sin(math.radians(90 - 60 * k)), (-60 * k) % 360]}
            for k in range(6)}
    spec = {"name": "ring", "board": {"shape": "round", "diameter": 40},
            "parts": {**leds, "J1": {"part": "header", "count": 3, "edge": "bottom"},
                      "C1": {"part": "capacitor", "value": "10uF"}},
            "nets": {"5V": ["J1.1", "C1.1"] + [f"D{k + 1}.VDD" for k in range(6)],
                     "GND": ["J1.2", "C1.2"] + [f"D{k + 1}.VSS" for k in range(6)],
                     "DIN": ["J1.3", "D1.DIN"], **{f"L{k}": [f"D{k}.DOUT", f"D{k + 1}.DIN"] for k in range(1, 6)}}}
    d = load_design(spec, kicad=kicad_lib)
    assert d.board.shape == "round" and d.board.width == d.board.height == 40
    place(d)
    for ref in ("J1", "C1"):                  # inside the circle, not just inside the square
        c = d.components[ref]
        x0, y0, x1, y1 = _court(c, c.rot)
        for x in (c.x + x0, c.x + x1):
            for y in (c.y + y0, c.y + y1):
                assert math.hypot(x - 20, y - 20) <= 20.0, (ref, x, y)
    pcb = dumps(BoardWriter(d).board_node())
    assert "gr_circle" in pcb and "gr_rect" not in pcb
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as tmp:
        dsn = write_dsn(d, Path(tmp) / "ring.dsn").read_text()
    assert dsn.count("(boundary") == 1 and len(dsn.split("(boundary")[1].split(")")[0].split()) > 100
    import pytest

    from pcbsmith.spec import DesignError
    with pytest.raises(DesignError, match="diameter"):
        load_design({**spec, "board": {"shape": "round", "size": [40, 30]}}, kicad=kicad_lib)


def test_board_text(kicad_lib):
    from pcbsmith.board import BoardWriter
    from pcbsmith.sexpr import dumps
    spec = {"name": "txt", "board": {"size": [40, 30], "text": "HELLO rev1"},
            "parts": {"R1": {"part": "resistor", "value": "1k"}, "D1": {"part": "led"},
                      "J1": {"part": "header", "count": 2, "edge": "left"}},
            "nets": {"VIN": ["J1.1", "R1.1"], "LED": ["R1.2", "D1.A"], "GND": ["D1.K", "J1.2"]}}
    d = load_design(spec, kicad=kicad_lib)
    place(d)
    w = BoardWriter(d)
    assert w.board_text is not None and w.board_text.text == "HELLO rev1" and w.board_text.size == 1.5
    assert '(gr_text "HELLO rev1"' in dumps(w.board_node())
    import pytest

    from pcbsmith.spec import DesignError
    with pytest.raises(DesignError, match="board.text"):
        load_design({**spec, "board": {"text": "x" * 60}}, kicad=kicad_lib)


def test_polygon_board(kicad_lib):
    from pcbsmith.board import BoardWriter
    from pcbsmith.geometry import box_in_polygon
    from pcbsmith.placement import _court
    from pcbsmith.preview import board_svg
    from pcbsmith.sexpr import dumps

    house = [[0, 15], [20, 0], [40, 15], [40, 40], [0, 40]]
    spec = {"name": "house", "board": {"outline": house},
            "parts": {"J1": {"part": "header", "count": 3, "edge": "left"}, "U1": {"part": "ams1117-3.3"},
                      "C1": {"part": "capacitor", "value": "10uF", "near": "U1.VIN"},
                      "C2": {"part": "capacitor", "value": "22uF", "near": "U1.VOUT"}},
            "nets": {"VIN": ["J1.1", "U1.VIN", "C1.1"], "GND": ["J1.2", "U1.GND", "C1.2", "C2.2"],
                     "3V3": ["J1.3", "U1.VOUT", "C2.1"]}}
    d = load_design(spec, kicad=kicad_lib)
    assert d.board.shape == "polygon" and (d.board.width, d.board.height) == (40, 40)
    place(d)
    poly = [tuple(p) for p in house]
    for c in d.components.values():
        x0, y0, x1, y1 = _court(c, c.rot)
        assert box_in_polygon((c.x + x0, c.y + y0, c.x + x1, c.y + y1), poly, 0.2), c.ref
    pcb = dumps(BoardWriter(d).board_node())
    assert "gr_poly" in pcb and pcb.count('(layer "Edge.Cuts")') == 1
    assert "<polygon" in board_svg(d)
    import pytest

    from pcbsmith.spec import DesignError
    with pytest.raises(DesignError, match="outline"):
        load_design({**spec, "board": {"outline": [[0, 0], [10, 0]]}}, kicad=kicad_lib)


def test_ring_expansion():
    import math

    from pcbsmith.patterns import expand_ring
    spec = {"board": {"shape": "round", "size": [50, 50]},
            "parts": {"J1": {"part": "header", "count": 3}},
            "ring": {"part": "ws2812b", "count": 4, "radius": 10, "power": {"VDD": "5V", "VSS": "GND"},
                     "chain": ["DOUT", "DIN"], "first": "DIN", "decouple": {"value": "100nF", "pin": "VDD"}},
            "nets": {"5V": ["J1.1"], "GND": ["J1.2"], "DIN": ["J1.3"]}}
    out, errors, warnings = expand_ring(spec)
    assert not errors and not warnings and "ring" not in out
    assert out["parts"]["D1"]["at"] == [25.0, 15.0]                       # the top, unrotated
    x, y, rot = out["parts"]["D2"]["at"]                                   # then clockwise: the right
    assert math.isclose(x, 35.0) and math.isclose(y, 25.0, abs_tol=1e-6) and rot == 270.0
    assert out["parts"]["C3"] == {"part": "capacitor", "value": "100nF", "near": "D3.VDD"}
    assert out["nets"]["DIN"] == ["J1.3", "D1.DIN"] and out["nets"]["RING_3"] == ["D3.DOUT", "D4.DIN"]
    assert "D4.DOUT" not in sum(out["nets"].values(), [])                  # no `last:`: left open
    assert out["nets"]["GND"][-2:] == ["D4.VSS", "C4.2"]
    _, errors, _ = expand_ring({"ring": {"part": "ws2812b", "count": 3, "radius": 5}})
    assert errors and "center" in errors[0]                               # no board size to centre on
