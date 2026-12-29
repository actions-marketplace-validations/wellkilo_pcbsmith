"""Unit tests that need no KiCad installation."""

import pytest

from pcbsmith import sexpr
from pcbsmith.geometry import overlaps, rotate, rotate_box
from pcbsmith.kicadlib import normalize_pin_name, parse_footprint
from pcbsmith.units import ValueError_, canonical_value, parse_capacitance, parse_resistance

FOOTPRINT = """(footprint "R_0603_1608Metric"
	(version 20260206)
	(generator "kicad-footprint-generator")
	(layer "F.Cu")
	(property "Reference" "REF**" (at 0 -1.43 0) (layer "F.SilkS"))
	(attr smd)
	(fp_rect (start -1.48 -0.73) (end 1.48 0.73) (stroke (width 0.05) (type solid)) (fill no) (layer "F.CrtYd"))
	(pad "1" smd roundrect (at -0.825 0) (size 0.8 0.95) (layers "F.Cu" "F.Mask" "F.Paste") (roundrect_rratio 0.25))
	(pad "2" smd roundrect (at 0.825 0) (size 0.8 0.95) (layers "F.Cu" "F.Mask" "F.Paste") (roundrect_rratio 0.25))
	(pad "" np_thru_hole circle (at 0 2) (size 1 1) (drill 1) (layers "*.Cu" "*.Mask"))
)"""


def test_sexpr_roundtrip_keeps_symbols_and_strings():
    tree = sexpr.parse('(pad "1" smd rect (at 1.5 -2) (layers "F.Cu" "F.Mask") (net "A \\"q\\""))')
    assert tree[0] == "pad" and isinstance(tree[1], sexpr.QStr) and not isinstance(tree[2], sexpr.QStr)
    assert sexpr.find(tree, "net")[1] == 'A "q"'
    again = sexpr.parse(sexpr.dumps(tree))
    assert again == tree
    assert isinstance(again[1], sexpr.QStr) and not isinstance(again[3], sexpr.QStr)


def test_sexpr_errors():
    with pytest.raises(ValueError):
        sexpr.parse("(a (b)")
    with pytest.raises(ValueError):
        sexpr.parse("(a))")


def test_fmt_num():
    assert sexpr.fmt_num(1.0) == "1" and sexpr.fmt_num(-0.0000001) == "0" and sexpr.fmt_num(2.54) == "2.54"


@pytest.mark.parametrize("text,ohms", [("10k", 1e4), ("4k7", 4700), ("4.7K", 4700), ("100", 100), ("2R2", 2.2),
                                       ("1M", 1e6), ("5.1kΩ", 5100), ("0", 0), (330, 330)])
def test_parse_resistance(text, ohms):
    assert parse_resistance(text) == pytest.approx(ohms)


@pytest.mark.parametrize("text,farads", [("100n", 1e-7), ("100nF", 1e-7), ("0.1u", 1e-7), ("0.1uF", 1e-7),
                                         ("4u7", 4.7e-6), ("22p", 22e-12), ("10µF", 1e-5)])
def test_parse_capacitance(text, farads):
    assert parse_capacitance(text) == pytest.approx(farads)


def test_canonical_values():
    assert canonical_value("resistor", "4k7") == "4.7k"
    assert canonical_value("resistor", "10000") == "10k"
    assert canonical_value("capacitor", "0.1u") == "100nF"
    assert canonical_value("capacitor", "1000p") == "1nF"
    assert canonical_value("capacitor", "10u") == "10uF"
    with pytest.raises(ValueError_):
        canonical_value("resistor", "ten k")


def test_rotation_convention():
    # KiCad: +y down, positive angle = counter-clockwise on screen -> "right" turns into "up"
    x, y = rotate(1, 0, 90)
    assert (round(x, 9), round(y, 9)) == (0, -1)
    assert rotate_box((-1, -2, 1, 2), 90) == (-2, -1, 2, 1)
    assert overlaps((0, 0, 2, 2), (1, 1, 3, 3)) and not overlaps((0, 0, 1, 1), (1, 0, 2, 1))


def test_parse_footprint():
    fp = parse_footprint(FOOTPRINT, lib="Resistor_SMD")
    assert fp.lib_id == "Resistor_SMD:R_0603_1608Metric"
    assert fp.pad_numbers() == ["1", "2"]
    assert fp.courtyard == (-1.48, -0.73, 1.48, 0.73)
    assert fp.is_smd
    npth = [p for p in fp.pads if p.kind == "np_thru_hole"][0]
    assert not npth.is_copper and npth.drill == (1.0, 1.0)


def test_pin_name_normalization():
    assert normalize_pin_name("~{RESET}") == "RESET"
    assert normalize_pin_name("V_{IN}") == "VIN"
    assert normalize_pin_name("D+") == "D+"


def test_parse_unrouted_uses_final_state():
    from pcbsmith.router import parse_unrouted
    log = ("Auto-routing pass #1 was completed in 0.07 seconds with score 900 (3 unrouted and 0 violations).\n"
           "Auto-routing stage completed: started with 16 unrouted nets, completed in 0.14 seconds, "
           "final score: 1000.00 (0 unrouted and 0 violations), using 0.00 total CPU seconds\n")
    assert parse_unrouted(log) == 0          # not 16 ("started with 16 unrouted nets")
    assert parse_unrouted("nothing here") is None


def test_check_stock_offline(monkeypatch):
    from pcbsmith import lcsc
    fake = {"C1": {"lcsc": "C1", "model": "A", "package": "0603", "jlc_library": "basic", "jlc_stock": 100},
            "C2": {"lcsc": "C2", "model": "B", "package": "0603", "jlc_library": "extended", "jlc_stock": 3}}
    monkeypatch.setattr(lcsc, "search_jlc", lambda code, limit=5: [fake[code]] if code in fake else [])
    res = lcsc.check_stock([("C1", ["R1", "R2"], "1k"), ("C2", ["U1"], "chip"), ("C9", ["X1"], "gone")], quantity=5)
    status = {r["lcsc"]: r["status"] for r in res["lines"]}
    assert status == {"C1": "ok", "C2": "LOW STOCK", "C9": "not found"}
    assert res["extended_parts"] == 1 and not res["ok"] and len(res["problems"]) == 2
