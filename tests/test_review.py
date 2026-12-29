"""Design review: circuit mistakes ERC cannot see."""

import copy

from pcbsmith.spec import load_design

GOOD = {
    "name": "rev",
    "parts": {
        "J1": {"part": "usb-c-16p", "edge": "left"},
        "R1": {"part": "resistor", "value": "5.1k"}, "R2": {"part": "resistor", "value": "5.1k"},
        "U1": {"part": "ams1117-3.3"},
        "C1": {"part": "capacitor", "value": "10uF"}, "C2": {"part": "capacitor", "value": "22uF"},
        "U2": {"part": "bme280"},
        "C3": {"part": "capacitor", "value": "100nF"},
        "R3": {"part": "resistor", "value": "4.7k"}, "R4": {"part": "resistor", "value": "4.7k"},
        "D1": {"part": "led", "color": "green"}, "R5": {"part": "resistor", "value": "1k"},
        "J2": {"part": "header", "count": 4},
    },
    "nets": {
        "VBUS": ["J1.VBUS", "U1.VIN", "C1.1"],
        "GND": ["J1.GND", "R1.2", "R2.2", "U1.GND", "C1.2", "C2.2", "U2.GND", "C3.2", "D1.K", "J2.1"],
        "CC1": ["J1.CC1", "R1.1"], "CC2": ["J1.CC2", "R2.1"],
        "3V3": ["U1.VOUT", "C2.1", "U2.VDD", "U2.VDDIO", "C3.1", "R3.1", "R4.1", "R5.1", "J2.2"],
        "SDA": ["U2.SDI", "R3.2", "J2.3"], "SCL": ["U2.SCK", "R4.2", "J2.4"],
        "LED": ["R5.2", "D1.A"],
    },
}


def _review(kicad_lib, spec):
    return [w for w in load_design(spec, kicad=kicad_lib).warnings if w.startswith("review:")]


def test_clean_design_has_no_findings(kicad_lib):
    assert _review(kicad_lib, GOOD) == []


def test_review_findings(kicad_lib):
    s = copy.deepcopy(GOOD)                     # shared CC resistor
    s["nets"]["CC1"] = ["J1.CC1", "J1.CC2", "R1.1"]
    del s["nets"]["CC2"]
    s["parts"].pop("R2")
    s["nets"]["GND"].remove("R2.2")
    assert any("share net" in w for w in _review(kicad_lib, s))

    s = copy.deepcopy(GOOD)                     # CC pins left open
    s["parts"].pop("R1"), s["parts"].pop("R2")
    del s["nets"]["CC1"], s["nets"]["CC2"]
    s["nets"]["GND"] = [p for p in s["nets"]["GND"] if not p.startswith(("R1", "R2"))]
    assert any("CC1/CC2 are not connected" in w for w in _review(kicad_lib, s))

    s = copy.deepcopy(GOOD)                     # no decoupling on the sensor's supply
    s["parts"].pop("C2"), s["parts"].pop("C3")
    s["nets"]["3V3"] = [p for p in s["nets"]["3V3"] if not p.startswith(("C2", "C3"))]
    s["nets"]["GND"] = [p for p in s["nets"]["GND"] if not p.startswith(("C2", "C3"))]
    found = _review(kicad_lib, s)
    assert any("supply 3V3 feeds U1, U2" in w for w in found)

    s = copy.deepcopy(GOOD)                     # no I2C pull-ups
    s["parts"].pop("R3"), s["parts"].pop("R4")
    s["nets"]["3V3"] = [p for p in s["nets"]["3V3"] if not p.startswith(("R3", "R4"))]
    s["nets"]["SDA"], s["nets"]["SCL"] = ["U2.SDI", "J2.3"], ["U2.SCK", "J2.4"]
    found = _review(kicad_lib, s)
    assert any(w.startswith("review: SDA has no pull-up") for w in found)
    assert any(w.startswith("review: SCL has no pull-up") for w in found)

    s = copy.deepcopy(GOOD)                     # LED straight across 3V3
    s["parts"].pop("R5")
    s["nets"]["3V3"] = [p for p in s["nets"]["3V3"] if p != "R5.1"] + ["D1.A"]
    del s["nets"]["LED"]
    assert any("LED D1 sits straight across 3V3" in w for w in _review(kicad_lib, s))


def test_crystal_load_caps(kicad_lib):
    spec = {"name": "xtal", "parts": {"Y1": {"part": "crystal-12mhz"}, "U1": {"part": "rp2040"},
                                     "C1": {"part": "capacitor", "value": "15pF"}},
            "nets": {"XIN": ["U1.XIN", "Y1.X1", "C1.1"], "XOUT": ["U1.XOUT", "Y1.X2"],
                     "GND": ["Y1.GND", "C1.2", "U1.GND"]}}
    found = [w for w in load_design(spec, kicad=kicad_lib).warnings if w.startswith("review: crystal")]
    assert len(found) == 1 and "XOUT" in found[0] and "XIN" not in found[0]


def test_floating_enable_pin(kicad_lib):
    spec = {"name": "en", "parts": {"U1": {"part": "esp32-c3-wroom-02"},
                                    "C1": {"part": "capacitor", "value": "10uF"},
                                    "C2": {"part": "capacitor", "value": "100nF"}},
            "nets": {"3V3": ["U1.3V3", "C1.1", "C2.1"], "GND": ["U1.GND", "C1.2", "C2.2"]}}
    found = _review(kicad_lib, spec)
    assert any(w.startswith("review: U1.EN is not connected") for w in found)
    spec["parts"]["R1"] = {"part": "resistor", "value": "10k"}
    spec["nets"]["3V3"].append("R1.1")
    spec["nets"]["EN"] = ["U1.EN", "R1.2"]
    assert not any("U1.EN" in w for w in _review(kicad_lib, spec))


def test_unfed_rail_and_floating_ground(kicad_lib):
    s = copy.deepcopy(GOOD)                     # the regulator is missing: nothing feeds 3V3
    s["parts"].pop("U1")
    s["nets"]["VBUS"] = ["J1.VBUS", "C1.1"]
    s["nets"]["GND"].remove("U1.GND")
    s["nets"]["3V3"].remove("U1.VOUT")
    s["nets"]["3V3"].remove("J2.2")             # (a header pin on the rail could be feeding it)
    assert any("supply 3V3 feeds U2 but nothing supplies it" in w for w in _review(kicad_lib, s))

    s = copy.deepcopy(GOOD)                     # fed through a power switch: fine
    s["parts"]["SW1"] = {"part": "button-ts1187a"}
    s["nets"]["VBUS"] = ["J1.VBUS", "SW1.1"]
    s["nets"]["VIN"] = ["SW1.2", "U1.VIN", "C1.1"]
    assert not any("nothing supplies" in w for w in _review(kicad_lib, s))

    s = copy.deepcopy(GOOD)                     # ground never reaches a connector
    s["nets"]["GND"] = [p for p in s["nets"]["GND"] if not p.startswith(("J1", "J2"))]
    assert any("GND does not reach any connector" in w for w in _review(kicad_lib, s))
