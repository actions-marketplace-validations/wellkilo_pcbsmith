"""The playground's grid router: complete routes that keep their clearances."""

import json

from pcbsmith.kicadlib import KiCadLibrary
from pcbsmith.placement import add_mounting_holes, place
from pcbsmith.routecheck import clearance_violations
from pcbsmith.spec import load_design


def _routed(kicad_lib, name):
    from pathlib import Path

    from pcbsmith.quickroute import quick_route
    d = load_design(Path(__file__).resolve().parents[1] / "examples" / f"{name}.yaml", kicad=kicad_lib)
    add_mounting_holes(d, kicad_lib)
    place(d)
    return d, quick_route(d, budget_s=30)


def test_quick_route_small_boards(kicad_lib: KiCadLibrary):
    for name in ("ne555-blinker", "usb-c-led", "heart-badge"):
        d, q = _routed(kicad_lib, name)
        assert q.failed == [] and q.routed == q.total > 5, (name, q.failed)
        assert "GND" in q.skipped                          # left to the copper pour
        assert clearance_violations(d, q.tracks, q.vias) == [], name
        assert q.violations == 0


def test_playground_route(kicad_lib: KiCadLibrary):
    from pathlib import Path

    from pcbsmith.playground import run
    text = (Path(__file__).resolve().parents[1] / "examples" / "usb-c-led.yaml").read_text()
    r = json.loads(run(text, True))
    assert r["ok"] and r["stats"]["routing"]["routed"] == r["stats"]["routing"]["total"]
    assert "(segment" in r["kicad_pcb"] and "<polyline" in r["svg"]
    r0 = json.loads(run(text))
    assert r0["stats"]["routing"] is None and "(segment" not in r0["kicad_pcb"]


def test_quick_route_four_layers_fans_out_planes(kicad_lib: KiCadLibrary):
    """On 4 layers the plane nets are not routed as tracks: each surface pad gets its own via."""
    d, q = _routed(kicad_lib, "esp32s3-4layer")
    assert q.failed == [] and set(q.skipped) >= {"GND"}
    # at most one pad left to the outer GND pour alone: the regulator's GND pin, the middle pin of a
    # SOT-23-5 boxed in by its own input capacitor (placed first, snug), joins the pour on the surface
    assert q.pour_joined > 10 and q.pour_left <= 1
    gnd_vias = [v for v in q.vias if v.net == "GND"]
    assert len(gnd_vias) >= 5
    assert clearance_violations(d, q.tracks, q.vias) == []
