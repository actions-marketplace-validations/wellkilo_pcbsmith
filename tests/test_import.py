"""`pcbsmith import`: a KiCad netlist becomes a spec with the same parts and connectivity."""

from pathlib import Path

import yaml

from pcbsmith.importer import netlist_to_spec, spec_yaml
from pcbsmith.spec import load_design

DATA = Path(__file__).parent / "data"
EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def _connectivity(design):
    """Set of frozensets of (ref, pad) per net -- names aside, the same circuit."""
    return {frozenset(net.pins) for net in design.nets.values() if len({r for r, _ in net.pins}) > 1}


def test_netlist_round_trip(kicad_lib):
    # the netlist KiCad exported from the schematic pcbsmith generated for this example
    spec, notes = netlist_to_spec((DATA / "esp32c3-weather.net").read_text(), "esp32c3-weather")
    text = spec_yaml(spec, notes, "esp32c3-weather.kicad_sch")
    imported = load_design(yaml.safe_load(text), kicad=kicad_lib)
    original = load_design(EXAMPLES / "esp32c3-weather.yaml", kicad=kicad_lib)
    assert set(original.components) <= set(imported.components)            # + the H1-H4 mounting holes
    assert _connectivity(original) == _connectivity(imported)
    assert imported.components["C3"].part.lcsc == "C14663"
    assert spec["parts"]["C1"]["near"].startswith("U1.")                     # decoupling hint
    assert any("J1" in n and "edge" in n for n in notes)
    assert "SDA" in imported.nets and not any(n.startswith("unconnected") for n in imported.nets)


def test_curated_mapping_needs_a_match():
    net = """(export (components
      (comp (ref "U1") (value "LM1117-5.0") (footprint "Package_TO_SOT_SMD:SOT-223-3_TabPin2")
        (libsource (lib "Regulator_Linear") (part "LM1117-5.0")))
      (comp (ref "U2") (value "AMS1117-3.3") (footprint "Package_TO_SOT_SMD:SOT-223-3_TabPin2")
        (libsource (lib "Regulator_Linear") (part "AMS1117-3.3")))
      (comp (ref "C1") (value "10uF") (footprint "Capacitor_SMD:C_0805_2012Metric") (libsource (lib "Device") (part "C"))))
     (nets
      (net (code "1") (name "GND") (node (ref "U1") (pin "1")) (node (ref "U2") (pin "1")) (node (ref "C1") (pin "2")))
      (net (code "2") (name "/VIN") (node (ref "U1") (pin "3")) (node (ref "U2") (pin "3")) (node (ref "C1") (pin "1")))))"""
    spec, notes = netlist_to_spec(net, "reg")
    assert spec["parts"]["U2"] == {"part": "ams1117-3.3"}                    # same footprint and value
    assert spec["parts"]["U1"]["symbol"] == "Regulator_Linear:LM1117-5.0"    # same footprint only: kept as is
    assert spec["parts"]["C1"]["near"] in ("U1.3", "U2.3")
    assert set(spec["nets"]) == {"GND", "VIN"}


def test_lcsc_only_parts_import_by_number():
    net = """(export (components
      (comp (ref "U1") (value "CH340C") (fields (field (name "LCSC") "C84681")) (libsource (lib "x") (part "CH340C")))
      (comp (ref "C1") (value "100nF") (footprint "Capacitor_SMD:C_0603_1608Metric") (libsource (lib "Device") (part "C"))))
     (nets (net (code "1") (name "GND") (node (ref "U1") (pin "1")) (node (ref "C1") (pin "2")))
           (net (code "2") (name "VCC") (node (ref "U1") (pin "16")) (node (ref "C1") (pin "1")))))"""
    spec, notes = netlist_to_spec(net, "x")
    assert spec["parts"]["U1"] == {"lcsc": "C84681"} and not any("U1" in n for n in notes)
