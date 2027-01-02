"""Production review: scope check, the per-board checklist, fingerprints and sign-off."""

import copy
import json

from pcbsmith.checklist import board_fingerprint, build_sheet, parse_ticks, polarity_marks, render_review_md
from pcbsmith.models import MODELS, step_boxes
from pcbsmith.placement import add_mounting_holes, place
from pcbsmith.scope import assess, net_voltage, track_current
from pcbsmith.signoff import sign, verify
from pcbsmith.spec import load_design

from .conftest import ROOT

GOOD = {
    "name": "prod",
    "parts": {
        "J1": {"part": "usb-c-16p", "edge": "left"},
        "R1": {"part": "resistor", "value": "5.1k"}, "R2": {"part": "resistor", "value": "5.1k"},
        "U1": {"part": "ams1117-3.3"},
        "C1": {"part": "capacitor", "value": "10uF", "near": "U1.VIN"},
        "C2": {"part": "capacitor", "value": "22uF", "near": "U1.VOUT"},
        "U2": {"part": "bme280"},
        "C3": {"part": "capacitor", "value": "100nF", "near": "U2.VDD"},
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


def _placed(kicad_lib, spec):
    d = load_design(spec, kicad=kicad_lib)
    add_mounting_holes(d, kicad_lib)
    place(d)
    return d


def test_net_voltage_and_current():
    assert net_voltage("3V3") == 3.3 and net_voltage("+5V") == 5 and net_voltage("VIN_12V") == 12
    assert net_voltage("1V8") == 1.8 and net_voltage("VBUS") is None and net_voltage("GPIO5") is None
    assert 1.3 < track_current(0.5) < 1.6 and track_current(0.25, inner=True) < track_current(0.25)


def test_scope(kicad_lib):
    s = assess(load_design(GOOD, kicad=kicad_lib))
    assert s.fit == "standard" and not s.flags and "board" in s.kind

    hv = copy.deepcopy(GOOD)
    hv["nets"]["AC_L"] = ["J2.3"]
    hv["nets"]["SDA"] = ["U2.SDI", "R3.2"]
    s = assess(load_design(hv, kicad=kicad_lib))
    assert s.fit == "expert" and s.flags[0].key == "mains" and s.flags[0].level == "out"

    mid = copy.deepcopy(GOOD)
    mid["nets"]["VIN_48V"] = mid["nets"].pop("VBUS")
    s = assess(load_design(mid, kicad=kicad_lib))
    assert s.fit == "caution" and [f.key for f in s.flags] == ["high_voltage"]

    boost = copy.deepcopy(GOOD)
    boost["parts"].update({"U3": {"symbol": "Regulator_Switching:MT3608"},
                           "L1": {"symbol": "Device:L", "footprint": "Inductor_SMD:L_0805_2012Metric", "value": "22uH"}})
    boost["nets"]["VBUS"] += ["U3.IN", "U3.EN", "L1.1"]
    boost["nets"]["SWN"] = ["U3.SW", "L1.2"]
    boost["nets"]["GND"].append("U3.GND")
    s = assess(load_design(boost, kicad=kicad_lib))
    assert any(f.key == "switching" and "U3" in f.refs for f in s.flags) and s.fit == "caution"

    fast = copy.deepcopy(GOOD)
    fast["nets"]["HDMI_TMDS0_P"] = ["J2.3"]
    fast["nets"]["SDA"] = ["U2.SDI", "R3.2"]
    assert assess(load_design(fast, kicad=kicad_lib)).flags[0].key == "high_speed"


def test_checklist(kicad_lib):
    d = _placed(kicad_lib, GOOD)
    sheet = build_sheet(d)
    items = {i.id: i for i in sheet.items}
    tree = items["sch.power"].details
    assert tree[0].startswith("VBUS ← J1") and "U1 AMS1117-3.3 (1 A) → 3V3" in tree[1] and "U2 (VDD, VDDIO)" in tree[1]
    assert "CC1: R1 5.1k pull-down to GND" in items["sch.pulls"].details and items["sch.pulls"].status == "check"
    assert any(ln.startswith("U2.VDD 3V3: nearest C3 100nF") for ln in items["sch.decoupling"].details)
    assert items["scope.fit"].status == "ok" and "order.evt" in items and "layout.mechanical" in items
    assert ("D1", "K") in {(c.ref, lbl) for c, _pad, lbl in polarity_marks(d)}
    steps = dict(sheet.bringup)
    assert any("VBUS to GND" in s for s in steps["Measure before powering (multimeter, ohms)"])
    assert any(s.startswith("3V3 = 3.3 V") for s in steps["Measure the rails"])

    bad = copy.deepcopy(GOOD)                    # a 10k CC pull-down does not make a USB-C sink
    bad["parts"]["R1"]["value"] = "10k"
    items = {i.id: i for i in build_sheet(_placed(kicad_lib, bad)).items}
    assert items["sch.pulls"].status == "warn" and any("needs 5.1k" in x for x in items["sch.pulls"].details)


def test_review_markdown_ticks(kicad_lib):
    sheet = build_sheet(_placed(kicad_lib, GOOD))
    sheet.fingerprint = "00ff00ff00ff00ff"
    md = render_review_md(sheet, "x", ticks={"sch.power": True})
    fp, ticks = parse_ticks(md)
    assert fp == "00ff00ff00ff00ff" and ticks["sch.power"] is True and ticks["sch.pulls"] is False
    assert len(ticks) == len(sheet.items)


def test_fingerprint_ignores_uuids(tmp_path):
    a, b, c = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb", tmp_path / "c.kicad_pcb"
    a.write_text('(kicad_pcb (footprint "R" (at 1 2) (uuid "1111")) (zone (filled_polygon (pts (xy 0 0)))))')
    b.write_text('(kicad_pcb (footprint "R" (at 1 2) (uuid "2222")) (zone (filled_polygon (pts (xy 5 5)))))')
    c.write_text('(kicad_pcb (footprint "R" (at 1 2.5) (uuid "1111")) (zone))')
    assert board_fingerprint([a]) == board_fingerprint([b]) != board_fingerprint([c])



def test_fingerprint_ignores_the_date(tmp_path):
    """A rebuild on another day writes another title-block date: still the same board. A sign-off that
    pcbsmith 0.6 recorded (its fingerprint counted the date) is still recognised."""
    from pcbsmith.checklist import _VOLATILE, _fingerprint, board_fingerprints
    from pcbsmith.signoff import verify
    a, b = tmp_path / "a" / "x.kicad_pcb", tmp_path / "b" / "x.kicad_pcb"
    for f, day in ((a, "2026-12-30"), (b, "2027-01-04")):
        f.parent.mkdir()
        f.write_text(f'(kicad_pcb (title_block (title "x") (date "{day}") (rev "1")) (footprint "R" (at 1 2)))')
    assert board_fingerprint([a]) == board_fingerprint([b])
    old = _fingerprint([a], b"pcbsmith-board-v1", frozenset(_VOLATILE))          # what 0.6 wrote
    assert old in board_fingerprints([a]) and old not in board_fingerprints([b])
    (a.parent / "report.json").write_text(json.dumps({"name": "x", "outputs": {"kicad_pcb": a.name}}))
    (a.parent / "x-signoff.json").write_text(json.dumps({"fingerprint": old, "signed_by": "Ada"}))
    assert verify(a.parent).ok


def test_signoff(tmp_path, kicad_lib):
    sheet = build_sheet(_placed(kicad_lib, GOOD))
    board = tmp_path / "prod.kicad_pcb"
    board.write_text('(kicad_pcb (footprint "R" (at 1 2)))')
    sheet.fingerprint = board_fingerprint([board])
    (tmp_path / "report.json").write_text(json.dumps({"name": "prod", "outputs": {"kicad_pcb": board.name}}))
    md = render_review_md(sheet)
    (tmp_path / "prod-review.md").write_text(md)
    res = sign(tmp_path, "Ada")
    assert not res.ok and "not ticked" in res.problems[0]
    (tmp_path / "prod-review.md").write_text(md.replace("- [ ] **", "- [x] **"))
    assert not sign(tmp_path, "").ok                       # someone has to sign
    res = sign(tmp_path, "Ada")
    assert res.ok and res.record["signed_by"] == "Ada" and verify(tmp_path).ok
    assert "Signed off by Ada" in (tmp_path / "prod-review.md").read_text()
    board.write_text('(kicad_pcb (footprint "R" (at 1 3)))')  # the board moved on
    v = verify(tmp_path)
    assert not v.ok and "now" in v.problems[0]
    assert not sign(tmp_path, "Ada").ok                    # the checklist was for the old board


def test_step_stand_ins():
    for name, make in MODELS.items():
        meshes = make()
        text = step_boxes(meshes, name)
        assert text.startswith("ISO-10303-21;") and text.rstrip().endswith("END-ISO-10303-21;")
        assert text.count("FACETED_BREP(") == len([m for m in meshes if m.verts])


def test_action_pins_the_last_release():
    """`uses: wellkilo/pcbsmith@vX.Y.Z` must run the X.Y.Z image, not `latest`: bump it with each release."""
    import re
    from pathlib import Path

    import yaml
    root = Path(__file__).resolve().parents[1]
    action = yaml.safe_load((root / "action.yml").read_text(encoding="utf-8"))
    released = re.search(r"^## (\d+\.\d+\.\d+) — \d{4}-\d{2}-\d{2}", (root / "CHANGELOG.md").read_text(encoding="utf-8"),
                         re.M).group(1)
    assert action["inputs"]["version"]["default"] == released
    assert "latest" not in str(action["runs"])


def test_spec_version_pin(kicad_lib):
    import pytest

    from pcbsmith.spec import DesignError, check_tool_pin
    assert check_tool_pin("0.5", "0.5.2") is None and check_tool_pin(0.5, "0.5.0.dev0") is None
    assert "0.4" in check_tool_pin("0.4", "0.5.0") and check_tool_pin("0.5.1", "0.5.2")
    with pytest.raises(DesignError, match="pins pcbsmith 0.1"):
        load_design({**GOOD, "pcbsmith": "0.1"}, kicad=kicad_lib)


def test_protection(kicad_lib):
    usb = copy.deepcopy(GOOD)
    usb["parts"]["J1"] = {"part": "usb-c-16p", "edge": "left"}
    usb["parts"]["U3"] = {"part": "bme280"}
    usb["nets"]["USB_DP"] = ["J1.DP"]
    usb["nets"]["USB_DN"] = ["J1.DN"]
    usb["nets"]["USB_DP"].append("U3.SDO")            # stand-in chip pins, so the nets reach a part
    usb["nets"]["USB_DN"].append("U3.CSB")
    usb["nets"]["GND"].append("U3.GND")
    items = {i.id: i for i in build_sheet(_placed(kicad_lib, usb)).items}
    assert any("no ESD protection on USB_DN, USB_DP" in x for x in items["sch.protection"].details)
    usb["parts"]["U4"] = {"part": "usblc6-2sc6"}
    usb["nets"]["USB_DP"].append("U4.IO1")
    usb["nets"]["USB_DN"].append("U4.IO2")
    usb["nets"]["GND"].append("U4.GND")
    items = {i.id: i for i in build_sheet(_placed(kicad_lib, usb)).items}
    assert any("ESD protection on USB_DN, USB_DP ✓" in x for x in items["sch.protection"].details)
    term = copy.deepcopy(GOOD)                         # a screw terminal straight onto the LDO input
    term["parts"]["J3"] = {"part": "terminal-2p-5mm", "edge": "right"}
    term["nets"]["VBUS"].append("J3.1")
    term["nets"]["GND"].append("J3.2")
    items = {i.id: i for i in build_sheet(_placed(kicad_lib, term)).items}
    lines = items["sch.protection"].details
    assert any(x.startswith("J3 ") and "feeds VBUS directly (U1)" in x for x in lines)
    assert not any(x.startswith("J2 ") for x in lines)  # the I2C header on the LDO's 3V3 brings it out


def test_ldo_heat_and_crystal_load(kicad_lib):
    items = {i.id: i for i in build_sheet(_placed(kicad_lib, GOOD)).items}
    heat = items["sch.ldo_heat"]
    assert heat.status == "check" and "5 V → 3.3 V drops 1.7 V" in heat.details[0] and "currents:" in heat.details[0]
    hot = copy.deepcopy(GOOD)
    hot["currents"] = {"3V3": 0.8}                                    # 1.36 W in a SOT-223
    items = {i.id: i for i in build_sheet(_placed(kicad_lib, hot)).items}
    assert items["sch.ldo_heat"].status == "warn" and "1.36 W" in items["sch.ldo_heat"].details[0]

    xt = copy.deepcopy(GOOD)
    xt["parts"].update({"Y1": {"part": "crystal-12mhz"}, "C8": {"part": "capacitor", "value": "22pF"},
                        "C9": {"part": "capacitor", "value": "22pF"}})
    xt["nets"].update({"XIN": ["Y1.1", "C8.1", "U2.SDO"], "XOUT": ["Y1.3", "C9.1", "U2.CSB"]})
    xt["nets"]["GND"] += ["C8.2", "C9.2", "Y1.2", "Y1.4"]
    items = {i.id: i for i in build_sheet(_placed(kicad_lib, xt)).items}
    assert any("33 pF each would match" in x for x in items["layout.crystal.Y1"].details)
    xt["parts"]["C8"]["value"] = xt["parts"]["C9"]["value"] = "33pF"
    items = {i.id: i for i in build_sheet(_placed(kicad_lib, xt)).items}
    assert any(x.startswith("load: ~20 pF for a 20 pF crystal ✓") for x in items["layout.crystal.Y1"].details)


def test_led_currents(kicad_lib):
    items = {i.id: i for i in build_sheet(_placed(kicad_lib, GOOD)).items}
    assert items["sch.leds"].details == ["D1 KT-0805G (green, ~2.1 V): (3.3 V - 2.1 V) / 1k (R5) ≈ 1.2 mA  ✓"]
    hot = copy.deepcopy(GOOD)
    hot["parts"]["R5"]["value"] = "47"
    items = {i.id: i for i in build_sheet(_placed(kicad_lib, hot)).items}
    assert items["sch.leds"].status == "warn" and "25.5 mA" in items["sch.leds"].details[0]
    sink = copy.deepcopy(GOOD)                         # the LED's cathode on a chip pin that pulls it low
    sink["nets"]["GND"].remove("D1.K")
    sink["nets"]["LEDK"] = ["D1.K", "U2.SDO"]
    items = {i.id: i for i in build_sheet(_placed(kicad_lib, sink)).items}
    assert "≈ 1.2 mA" in items["sch.leds"].details[0]


def test_check_review(kicad_lib, capsys, tmp_path):
    import json as _json

    from pcbsmith.cli import main
    # the motor driver as it was before 0.7: both VM capacitors hinted next to VM2, so VM1's ends up 9 mm away
    text = (ROOT / "examples" / "motor-driver.yaml").read_text(encoding="utf-8")
    text = text.replace("value: 100nF, near: U1.VM1}", "value: 100nF, near: U1.VM2}")
    spec = tmp_path / "motor-driver.yaml"
    spec.write_text(text, encoding="utf-8")
    assert main(["check", str(spec), "--review", "--json"]) == 0
    rv = _json.loads(capsys.readouterr().out)["review"]
    assert rv["fit"] == "caution" and rv["counts"]["warn"] >= 1
    assert any(a["id"] == "sch.decoupling" and any("far" in x for x in a["lines"]) for a in rv["attention"])


def test_i2c_addresses(kicad_lib):
    from pcbsmith.i2c import CHIPS, address_of, chip_of
    ads = chip_of("ADS1115IDGS")
    assert address_of(ads, lambda p: "SCL") == (0x4B, "ADDR to SCL")
    ina = chip_of("INA219")
    assert address_of(ina, lambda p: {"A0": 1, "A1": "SDA"}[p])[0] == 0x49
    assert address_of(chip_of("BH1750FVI"), lambda p: 1)[0] == 0x5C and chip_of("PCF8574A").base == 0x38
    assert len({c.name for c in CHIPS}) == len(CHIPS)

    items = {i.id: i for i in build_sheet(_placed(kicad_lib, GOOD)).items}
    assert items["sch.i2c"].details == ["SDA: U2 BME280 at 0x76 (SDO to GND)"] or \
        any("0x76" in x or "0x77" in x or "unknown" in x for x in items["sch.i2c"].details)
    two = copy.deepcopy(GOOD)                         # MPU-6050 and DS3231: both 0x68
    two["parts"].update({"U3": {"symbol": "Sensor_Motion:MPU-6050"}, "U4": {"symbol": "Timer_RTC:DS3231M"}})
    two["nets"]["SDA"] += ["U3.SDA", "U4.SDA"]
    two["nets"]["SCL"] += ["U3.SCL", "U4.SCL"]
    two["nets"]["GND"] += ["U3.AD0", "U3.GND", "U4.GND"]
    two["nets"]["3V3"] += ["U3.VDD", "U4.VCC"]
    items = {i.id: i for i in build_sheet(_placed(kicad_lib, two)).items}
    i2c = items["sch.i2c"]
    assert i2c.status == "warn" and any("U3 and U4 all answer to 0x68" in x for x in i2c.details)


def test_programming_access(kicad_lib):
    """Each MCU needs a way in for its first firmware: the STM32F103 has no USB bootloader in ROM, so
    without its SWD header (or UART1) the board cannot be programmed."""
    import yaml

    from pcbsmith.checklist import _Ctx, _programming
    spec = yaml.safe_load((ROOT / "examples" / "stm32f103-usb.yaml").read_text(encoding="utf-8"))
    lines, stuck = _programming(_Ctx(load_design(spec, kicad=kicad_lib), [], []))
    assert not stuck and lines[0].startswith("U1 STM32F103C8T6: SWD at J2 ✓; USB at J1 ✓ (once a USB bootloader")
    spec["nets"]["SWDIO"] = ["U1.SWDIO"]
    spec["nets"]["SWCLK"] = ["U1.SWCLK"]
    spec["nets"]["GND"].remove("J2.4")
    spec["nets"]["3V3"].remove("J2.1")
    del spec["parts"]["J2"]
    d = load_design(spec, kicad=kicad_lib)
    lines, stuck = _programming(_Ctx(d, [], []))
    assert stuck == ["U1"] and "SWD (SWDIO, SWCLK) or UART (PA9, PA10)" in lines[0], lines
    place(d)
    item = {i.id: i for i in build_sheet(d).items}["sch.programming"]
    assert item.status == "warn"
    rp = yaml.safe_load((ROOT / "examples" / "rp2040-minimal.yaml").read_text(encoding="utf-8"))
    lines, stuck = _programming(_Ctx(load_design(rp, kicad=kicad_lib), [], []))
    assert lines == ["U1 RP2040: USB at J1 ✓; SWD at J2 ✓"]


def test_preflight(kicad_lib, tmp_path):
    """`pcbsmith preflight`: stop until signed off, go when the signed-off board is unchanged, stop again
    after an edit; the spec's version pin and two-sided assembly are noted."""
    import yaml

    from pcbsmith.board import BoardWriter
    from pcbsmith.cli import main
    from pcbsmith.preflight import preflight
    spec = copy.deepcopy(GOOD)
    spec["name"] = "pf"
    spec_path = tmp_path / "pf.yaml"
    spec_path.write_text(yaml.safe_dump(spec), encoding="utf-8")
    d = _placed(kicad_lib, spec)
    BoardWriter(d).write(tmp_path / "pf.kicad_pcb")
    (tmp_path / "pf.kicad_sch").write_text("(kicad_sch (version 20250114))", encoding="utf-8")
    for f in ("pf-gerbers.zip", "pf-bom.csv", "pf-cpl.csv"):
        (tmp_path / f).write_text("x", encoding="utf-8")
    fp = board_fingerprint([tmp_path / "pf.kicad_pcb", tmp_path / "pf.kicad_sch"])
    (tmp_path / "report.json").write_text(json.dumps({
        "name": "pf", "board": {"fab": "jlcpcb"}, "scope": {"fit": "standard"},
        "drc": {"errors": 0, "unconnected": 0}, "erc": {"errors": 0, "warnings": 0}, "routing": {"unrouted": 0},
        "review": {"fingerprint": fp}, "tool": {"pcbsmith": "0.7.0", "spec": str(spec_path)},
        "outputs": {"kicad_pcb": "pf.kicad_pcb", "kicad_sch": "pf.kicad_sch", "gerbers_zip": "pf-gerbers.zip",
                    "bom": "pf-bom.csv", "cpl": "pf-cpl.csv"}}), encoding="utf-8")
    pf = preflight(tmp_path, live=False)
    status = {c.title: c.status for c in pf.checks}
    assert not pf.ok and status["Not signed off"] == "stop" and status["DRC clean"] == "go"
    assert status["Version not pinned"] == "check" and status["Stock"] == "check"
    sheet = build_sheet(d)
    sheet.fingerprint = fp
    (tmp_path / "pf-review.md").write_text(render_review_md(sheet, ticks={i.id: True for i in sheet.items}),
                                          encoding="utf-8")
    assert sign(tmp_path, "Test reviewer").ok
    pf = preflight(tmp_path, live=False)
    assert pf.ok and "Signed off" in {c.title for c in pf.checks} and "Review the marked checks" in pf.render()
    assert main(["preflight", str(tmp_path), "--offline", "--json"]) == 0
    text = (tmp_path / "pf.kicad_pcb").read_text(encoding="utf-8")
    (tmp_path / "pf.kicad_pcb").write_text(text.replace('"10uF"', '"22uF"', 1), encoding="utf-8")
    pf = preflight(tmp_path, live=False)
    titles = {c.title: c.status for c in pf.checks}
    assert not pf.ok and titles["Board changed since the build"] == "stop" and titles["Not signed off"] == "stop"
    spec_path.unlink()                                                # the build folder moved elsewhere
    assert {c.title: c.status for c in preflight(tmp_path, live=False).checks}["Spec not found"] == "check"


def test_esp32_strapping_pins(kicad_lib):
    """GPIO8 of an ESP32-C3 must be high at reset for the download mode: an LED to 3V3 is not a pull-up."""
    import yaml

    from pcbsmith.review import review
    spec = yaml.safe_load((ROOT / "examples" / "esp32c3-weather.yaml").read_text(encoding="utf-8"))
    assert not any("strapping" in w for w in review(load_design(spec, kicad=kicad_lib)))
    del spec["parts"]["R7"]
    spec["nets"]["3V3"].remove("R7.1")
    spec["nets"]["LED_K"].remove("R7.2")
    warn = [w for w in review(load_design(spec, kicad=kicad_lib)) if "strapping" in w]
    assert len(warn) == 1 and warn[0].startswith("review: U2.IO8 is a strapping pin")
