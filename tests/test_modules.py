"""Tests for reusable circuit modules (`modules:`): expansion, scoping, files, cycles, CLI, MCP and KiCad."""

from __future__ import annotations

import json

import pytest

from pcbsmith import cli
from pcbsmith.mcp_server import call_tool
from pcbsmith.modules import curated_modules, expand_modules, module_info
from pcbsmith.spec import POWER_NET_RE, REF_RE


def test_curated_modules_library_structure():
    mods = curated_modules()
    assert len(mods) >= 12
    for name, m in mods.items():
        assert m.get("description"), f"{name}: missing description"
        assert m.get("ports"), f"{name}: missing ports"
        assert m.get("parts"), f"{name}: missing parts"
        assert m.get("nets"), f"{name}: missing nets"
        for ref in m["parts"]:
            assert REF_RE.match(str(ref)), f"{name}: invalid ref {ref!r}"
        info = module_info(name)
        assert info["module"] == name and info["source"] == "curated" and "use:" in info["usage"]


def test_expand_builtin_module_and_ref_allocation():
    spec = {
        "name": "sensor-node",
        "parts": {
            "R1": {"part": "resistor", "value": "10k"},
            "C1": {"part": "capacitor", "value": "100nF"},
        },
        "nets": {
            "3V3": ["R1.1", "C1.1"],
            "GND": ["C1.2"],
            "SIG": ["R1.2"],
        },
        "modules": {
            "pwr": {
                "use": "usb-c-3v3",
                "edge": "bottom",
                "block": "Power",
                "nets": {"3V3": "3V3", "GND": "GND"},
            },
            "led1": {
                "use": "status-led",
                "params": {"color": "red", "resistor": "2.2k"},
                "nets": {"IN": "3V3", "GND": "GND"},
            },
            "led2": {
                "use": "status-led",
                "side": "bottom",
                "nets": {"IN": "SIG", "GND": "GND"},
            },
        },
    }
    out, errs, warns = expand_modules(spec)
    assert errs == [] and warns == []
    assert "modules" not in out

    # Every expanded reference must be REF_RE-valid and preserve parent R1/C1
    assert out["parts"]["R1"]["value"] == "10k"
    assert out["parts"]["C1"]["value"] == "100nF"
    for ref in out["parts"]:
        assert REF_RE.match(ref)

    # Edge override applied to the USB-C connector, block applied to all pwr parts
    usb_refs = [r for r, p in out["parts"].items() if p.get("part") == "usb-c-16p"]
    assert len(usb_refs) == 1
    usb_ref = usb_refs[0]
    assert out["parts"][usb_ref]["edge"] == "bottom"
    assert out["parts"][usb_ref]["block"] == "Power"

    # Internal `near:` rewritten to allocated refs
    cc_resistors = [r for r, p in out["parts"].items() if p.get("value") == "5.1k"]
    assert len(cc_resistors) == 2
    assert all(out["parts"][r]["near"] == usb_ref for r in cc_resistors)
    ldo_ref = next(r for r, p in out["parts"].items() if p.get("part") == "ams1117-3.3")
    c_in = next(r for r, p in out["parts"].items() if p.get("value") == "10uF")
    assert out["parts"][c_in]["near"] == f"{ldo_ref}.VIN"

    # Optional single-pin USB_DP / USB_DN pruned when unmapped; internal VBUS scoped & still power-net!
    assert not any("USB_DP" in k or "USB_DN" in k for k in out["nets"])
    assert "VBUS_pwr" in out["nets"] and POWER_NET_RE.match("VBUS_pwr")
    assert "CC1_pwr" in out["nets"] and "CC2_pwr" in out["nets"]

    # Two status-led instances get distinct params, distinct side override, and distinct MID nets
    assert "MID_led1" in out["nets"] and "MID_led2" in out["nets"]
    red_leds = [p for p in out["parts"].values() if p.get("part") == "led" and p.get("color") == "red"]
    green_leds = [p for p in out["parts"].values() if p.get("part") == "led" and p.get("color") == "green"]
    assert len(red_leds) == 1 and len(green_leds) == 1
    assert green_leds[0].get("side") == "bottom"


def test_local_module_file_nested_and_cycle_detection(tmp_path):
    inner = tmp_path / "inner.yaml"
    inner.write_text(
        "description: inner divider\n"
        "ports: [IN, OUT, GND]\n"
        "params: {r_top: 10k, r_bot: 10k}\n"
        "parts:\n"
        "  R1: {part: resistor, value: '{r_top}'}\n"
        "  R2: {part: resistor, value: '{r_bot}'}\n"
        "nets:\n"
        "  IN: [R1.1]\n"
        "  OUT: [R1.2, R2.1]\n"
        "  GND: [R2.2]\n",
        encoding="utf-8",
    )
    outer = tmp_path / "outer.yaml"
    outer.write_text(
        "description: outer wrapper with currents\n"
        "ports: [VIN, VDIV, GND]\n"
        "currents: {VIN: 1.5}\n"
        "voltages: {VIN: 48}\n"
        "modules:\n"
        "  div:\n"
        "    use: inner.yaml\n"
        "    params: {r_top: 22k}\n"
        "    nets: {IN: VIN, OUT: VDIV, GND: GND}\n",
        encoding="utf-8",
    )
    board = {
        "name": "nested-test",
        "modules": {
            "sense": {"use": "outer.yaml", "nets": {"VIN": "BUS_48V", "VDIV": "ADC_IN", "GND": "GND"}},
        },
    }
    out, errs, warns = expand_modules(board, base_dir=tmp_path)
    assert errs == [] and warns == []
    values = sorted(p["value"] for p in out["parts"].values())
    assert values == ["10k", "22k"]
    assert out["currents"]["BUS_48V"] == 1.5
    assert out["voltages"]["BUS_48V"] == 48
    assert len(out["nets"]["ADC_IN"]) == 2

    # Cycle detection: a.yaml -> b.yaml -> a.yaml
    a = tmp_path / "a.yaml"
    b = tmp_path / "b.yaml"
    a.write_text("ports: [GND]\nmodules:\n  x: {use: b.yaml, nets: {GND: GND}}\n", encoding="utf-8")
    b.write_text("ports: [GND]\nmodules:\n  y: {use: a.yaml, nets: {GND: GND}}\n", encoding="utf-8")
    _, errs, _ = expand_modules({"modules": {"top": {"use": "a.yaml", "nets": {"GND": "GND"}}}}, base_dir=tmp_path)
    assert any("cyclic module include" in e for e in errs)


def test_module_errors_are_clear_and_actionable():
    # Unknown module with typo suggestion
    _, errs, _ = expand_modules({"modules": {"p": {"use": "usb-c-3v", "nets": {}}}})
    assert any("did you mean:" in e and "usb-c-3v3" in e for e in errs)

    # Missing required port & unknown port
    _, errs, _ = expand_modules({"modules": {"p": {"use": "ldo-3v3", "nets": {"VIN": "5V", "BOGUS": "X"}}}})
    assert any("unknown port 'BOGUS'" in e for e in errs)
    assert any("missing required port 'VOUT'" in e for e in errs)
    assert any("missing required port 'GND'" in e for e in errs)

    # Malformed shapes never crash
    _, errs, _ = expand_modules({"modules": ["not", "a", "mapping"]})
    assert errs
    _, errs, _ = expand_modules({"modules": {"p": "usb-c-3v3"}})
    assert errs


def test_cli_and_mcp_modules_commands(capsys):
    assert cli.main(["modules", "list", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert len(rows) >= 12 and any(r["module"] == "usb-c-3v3-esd" for r in rows)

    assert cli.main(["modules", "show", "status-led", "--json"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["ports"] == ["IN", "GND"] and info["params"]["color"] == "green"

    assert cli.main(["modules", "show", "no-such-mod", "--json"]) == 2
    err = json.loads(capsys.readouterr().out)
    assert err["ok"] is False and err["errors"]

    # MCP pcbsmith_modules
    listed = json.loads(call_tool("pcbsmith_modules", {})[0]["text"])
    assert "usb-c-3v3-esd" in listed["modules"]
    shown = json.loads(call_tool("pcbsmith_modules", {"name": "i2c-pullups"})[0]["text"])
    assert shown["ports"] == ["VCC", "SDA", "SCL"] and "usage" in shown
    bad = json.loads(call_tool("pcbsmith_modules", {"name": "nope-mod"})[0]["text"])
    assert bad["ok"] is False and bad["errors"]


def test_all_curated_modules_resolve_and_place_with_kicad(kicad_lib):
    """Every bundled module resolves real KiCad footprints/pins and places cleanly."""
    from pcbsmith.checklist import build_sheet
    from pcbsmith.placement import place
    from pcbsmith.spec import load_design

    for name, defn in curated_modules().items():
        net_map = {str(p): str(p) for p in defn["ports"]}
        # Provide a tiny dummy part if a module only has 1 part (like usb-esd or header) so nets have >=2 pins if needed
        spec = {
            "name": f"mod-{name}",
            "modules": {"m1": {"use": name, "nets": net_map}},
        }
        d = load_design(spec, kicad=kicad_lib)
        assert len(d.components) == len(defn["parts"]), f"{name}: unexpected component count"
        place(d)
        sheet = build_sheet(d)
        assert sheet.items


@pytest.mark.kicad
def test_build_modular_board_end_to_end(kicad_lib, have_backend, tmp_out):
    """A full board composed entirely of `modules:` builds DRC- and ERC-clean."""
    from pcbsmith.pipeline import BuildOptions, build

    spec = {
        "name": "mod-usb-led",
        "board": {"mounting_holes": "m3"},
        "modules": {
            "pwr": {"use": "usb-c-3v3", "edge": "left", "params": {"ldo_rot": 270, "c2_rot": 0},
                    "nets": {"3V3": "3V3", "GND": "GND"}},
            "led": {"use": "status-led", "params": {"color": "green"}, "nets": {"IN": "3V3", "GND": "GND"}},
        },
    }
    rep = build(spec, BuildOptions(out_dir=tmp_out, render_quality="basic", step=False))
    assert rep.ok, rep.to_json()
    assert rep.drc["errors"] == 0 and rep.drc["unconnected"] == 0
    assert rep.erc["errors"] == rep.erc["warnings"] == rep.drc["warnings"] == 0
    assert rep.routing["unrouted"] == 0
