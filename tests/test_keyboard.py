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
