"""Spec loading, part resolution, placement and file generation (needs KiCad libraries)."""

from pathlib import Path

import pytest

from pcbsmith import sexpr
from pcbsmith.board import BoardWriter, write_project
from pcbsmith.dsn import read_ses, write_dsn
from pcbsmith.geometry import overlaps, translate_box
from pcbsmith.parts import PartLibrary
from pcbsmith.placement import _court, _courts, add_mounting_holes, place
from pcbsmith.spec import DesignError, load_design

from .conftest import EXAMPLES, tiny_spec


def test_curated_library_is_consistent(kicad_lib):
    """Every curated part must resolve against the real KiCad libraries."""
    lib = PartLibrary()
    for key, e in lib.entries.items():
        entry = {"part": key}
        if e.get("kind") == "resistor":
            entry["value"] = "10k"
        elif e.get("kind") == "capacitor":
            entry["value"] = "100nF"
        if e.get("footprint_pattern"):
            entry["count"] = 3
        rp = lib.resolve("X1", entry, kicad_lib)
        assert kicad_lib.has_footprint(rp.footprint_id), key
        assert not rp.warnings, (key, rp.warnings)
        for req in rp.required:
            assert req in rp.pins, (key, req)
        if e.get("lcsc"):
            assert str(e["lcsc"]).startswith("C")


def test_resolve_values(kicad_lib):
    lib = PartLibrary()
    r = lib.resolve("R1", {"part": "resistor", "value": "4k7"}, kicad_lib)
    assert (r.value, r.lcsc, r.jlc) == ("4.7k", "C23162", "basic")
    c = lib.resolve("C1", {"part": "capacitor", "value": "22u"}, kicad_lib)
    assert c.footprint_id.endswith("C_0805_2012Metric") and c.lcsc == "C45783"
    odd = lib.resolve("R2", {"part": "resistor", "value": "4.99k"}, kicad_lib)
    assert odd.lcsc is None and odd.warnings


def test_symbol_pins_and_ambiguity(kicad_lib):
    lib = PartLibrary()
    op = lib.resolve("U1", {"part": "lm358"}, kicad_lib)
    assert op.pins["+A"] == ["3"] and op.pins["-B"] == ["6"] and "+" in op.ambiguous
    esp = lib.resolve("U2", {"part": "esp32-c3-wroom-02"}, kicad_lib)
    assert esp.pins["RXD"] == ["11"] and esp.pins["GND"] == ["9", "19"]


def test_spec_errors_are_collected(kicad_lib):
    bad = {"parts": {"U1": {"part": "ams1117"}, "U2": {"part": "lm358"}, "R1": {"part": "resistor", "value": "1k"},
                     "bad ref": {"part": "resistor", "value": "1k"}},
           "nets": {"Y": ["U2.+", "R1.2"], "Z": ["Q9.1", "R1.1"], "W": ["R1"]}}
    with pytest.raises(DesignError) as ei:
        load_design(bad, kicad=kicad_lib)
    msg = "\n".join(ei.value.errors)
    assert "did you mean" in msg and "U2.+A" in msg and "unknown part 'Q9'" in msg
    assert "reference must be letters" in msg and "is not REF.PIN" in msg


@pytest.mark.parametrize("patch, expect", [
    ({"parts": "R1"}, "parts: a mapping"),
    ({"nets": ["GND"]}, "nets: a mapping"),
    ({"nets": {"GND": 5}}, "nets.GND: expected a list"),
    ({"board": "0603"}, "board: a mapping"),
    ({"power_nets": 3.3}, "power_nets: a list"),
    ({"parts": {"J1": {"part": "header", "count": "near"}}}, "whole numbers"),
    ({"ring": {"part": "ws2812b", "count": 8, "radius": 10, "ref_start": "x"}}, "ring.ref_start"),
    ({"ring": {"part": "ws2812b", "count": 8, "radius": 10}, "board": {"size": [None, 30]}}, "ring.center"),
])
def test_malformed_specs_give_errors(kicad_lib, patch, expect):
    """Wrong shapes anywhere in a spec are errors that say what to write -- never a traceback (found by
    mutating the examples)."""
    spec = {**tiny_spec(), **patch}
    with pytest.raises(DesignError) as ei:
        load_design(spec, kicad=kicad_lib)
    assert any(expect in e for e in ei.value.errors), ei.value.errors


def test_net_as_one_string(kicad_lib):
    spec = tiny_spec()
    spec["nets"] = {k: " ".join(v) for k, v in spec["nets"].items()}
    spec["test_points"] = ["VIN"]
    d = load_design(spec, kicad=kicad_lib)
    assert ("TP1", "1") in d.nets["VIN"].pins and len(d.nets["LED"].pins) == 2


def test_pad_in_two_nets(kicad_lib):
    spec = tiny_spec()
    spec["nets"]["OOPS"] = ["R1.1", "D1.A"]
    with pytest.raises(DesignError) as ei:
        load_design(spec, kicad=kicad_lib)
    assert any("two nets" in e for e in ei.value.errors)


def test_power_classes(kicad_lib):
    d = load_design(tiny_spec(), kicad=kicad_lib)
    assert d.nets["GND"].klass == "Power" and d.nets["LED"].klass == "Default" and d.nets["GND"].is_ground


@pytest.mark.parametrize("example", ["usb-c-led.yaml", "esp32c3-weather.yaml", "esp32s3-4layer.yaml"])
def test_examples_place_without_overlap(kicad_lib, example):
    d = load_design(EXAMPLES / example, kicad=kicad_lib)
    add_mounting_holes(d, kicad_lib)
    place(d)
    boxes = {c.ref: translate_box(_court(c, c.rot), c.x, c.y) for c in d.components.values()}
    rects = {c.ref: [translate_box(r, c.x, c.y) for r in _courts(c, c.rot)] for c in d.components.values()}
    refs = sorted(boxes)
    comps = d.components
    for i, a in enumerate(refs):
        for b in refs[i + 1:]:
            ca, cb = comps[a], comps[b]
            if ca.bottom != cb.bottom and not (ca.both_sides or cb.both_sides):
                continue          # opposite sides of the board
            assert not any(overlaps(ra, rb) for ra in rects[a] for rb in rects[b]), (a, b)
    for c in d.components.values():
        if not c.hint.edge:
            bx = boxes[c.ref]
            assert bx[0] >= 0 and bx[1] >= 0 and bx[2] <= d.board.width and bx[3] <= d.board.height, c.ref


def test_edge_connector_faces_outwards(kicad_lib):
    d = load_design(EXAMPLES / "usb-c-led.yaml", kicad=kicad_lib)
    add_mounting_holes(d, kicad_lib)
    place(d)
    j1 = d.components["J1"]
    assert j1.rot == 270 and j1.x < 6  # mouth (+y in footprint) now points to -x, the left edge


def test_board_and_dsn_files(kicad_lib, tmp_out: Path):
    d = load_design(tiny_spec(), kicad=kicad_lib)
    place(d)
    pcb = BoardWriter(d, kicad_major=10).write(tmp_out / "tiny.kicad_pcb")
    tree = sexpr.parse(pcb.read_text())
    assert tree[0] == "kicad_pcb" and sexpr.value(tree, "version") == "20260206"
    fps = sexpr.find_all(tree, "footprint")
    assert sorted(str(f[1]) for f in fps) == sorted(c.footprint.lib_id for c in d.components.values())
    nets = {str(p_net[1]) for f in fps for p in sexpr.find_all(f, "pad") for p_net in [sexpr.find(p, "net")] if p_net}
    assert nets == {"VIN", "LED", "GND"}
    v9 = sexpr.parse(BoardWriter(d, kicad_major=9).write(tmp_out / "tiny9.kicad_pcb").read_text())
    assert sexpr.value(v9, "version") == "20241229" and sexpr.find(v9, "net")[1:] == ["0", ""]
    write_project(d, tmp_out / "tiny.kicad_pro")
    dsn = write_dsn(d, tmp_out / "tiny.dsn").read_text()
    assert "(network" in dsn and "(pins J1-1 R1-1)" in dsn and '(string_quote ")' in dsn


def test_read_ses(kicad_lib, tmp_out: Path):
    d = load_design(tiny_spec(), kicad=kicad_lib)
    ses = tmp_out / "t.ses"
    ses.write_text('''(session t.ses
  (routes
    (resolution um 10)
    (parser (host_cad "x") (host_version "1"))
    (network_out
      (net LED
        (wire (path F.Cu 2500 10000 -20000 30000 -20000))
        (via "Via[0-1]_600:300_um" 30000 -20000)
      )
    )
  )
)''')
    res = read_ses(ses, d)
    assert len(res.tracks) == 1 and res.tracks[0].points == [(1.0, 2.0), (3.0, 2.0)]
    assert res.tracks[0].width == 0.25 and len(res.vias) == 1 and res.vias[0].x == 3.0


def test_per_value_jlc_override(kicad_lib):
    r = PartLibrary().resolve("R1", {"part": "resistor", "value": "27"}, kicad_lib)
    assert (r.lcsc, r.jlc) == ("C25190", "extended")


def test_fine_pitch_classes(kicad_lib):
    rp = load_design(EXAMPLES / "rp2040-minimal.yaml", kicad=kicad_lib)
    assert rp.nets["QSPI_SCLK"].klass == "Fine" and rp.nets["3V3"].klass == "Fine"
    assert rp.nets["VBUS"].klass == "Power" and rp.nets["GND"].klass == "Power"
    usb = load_design(EXAMPLES / "usb-c-led.yaml", kicad=kicad_lib)
    assert usb.nets["VBUS"].klass == "Power" and usb.nets["CC1"].klass == "Default"


def test_schematic_generation(kicad_lib, tmp_out: Path):
    from pcbsmith.schematic import write_schematic
    d = load_design(EXAMPLES / "esp32c3-weather.yaml", kicad=kicad_lib)
    add_mounting_holes(d, kicad_lib)
    stats = write_schematic(d, kicad_lib, tmp_out / "w.kicad_sch")
    tree = sexpr.parse((tmp_out / "w.kicad_sch").read_text())
    assert tree[0] == "kicad_sch"
    insts = sexpr.find_all(tree, "symbol")
    assert len(insts) == stats["symbols"] + stats["power_flags"] + stats["power_symbols"]
    labels = {str(e[1]) for e in sexpr.find_all(tree, "global_label")}
    assert {"SDA", "SCL", "USB_DP"} <= labels
    power_values = {str(sexpr.find(i, "property")[2]) for i in insts if str(sexpr.find(i, "lib_id")[1]).startswith("power:")}
    power_values |= {str(p[2]) for i in insts if str(sexpr.find(i, "lib_id")[1]) in ("power:GND", "power:VCC")
                     for p in sexpr.find_all(i, "property") if str(p[1]) == "Value"}
    assert {"3V3", "GND", "VBUS"} <= power_values
    assert stats["blocks"] >= 4 and len(sexpr.find_all(tree, "rectangle")) == stats["blocks"]
    names = {str(e[1]) for e in sexpr.find(tree, "lib_symbols")[1:]}
    assert "Connector:USB_C_Receptacle_USB2.0_16P" in names and "Device:R" in names
    assert stats["box_symbols"] == 0
