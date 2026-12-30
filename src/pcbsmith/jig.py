"""``pcbsmith jig``: the spec of a pogo-pin test fixture for a board with test pads.

A board built with ``test_points:`` has bare pads at known positions (``<name>-testpoints.csv``). Its
fixture is another board of the same outline with a spring probe under each pad, alignment holes
where the board's mounting holes are (pins or screws hold the board in place) and a header that
brings every probed net out to the tester. This writes that spec -- a normal pcbsmith spec, to
extend (an MCU, a relay, measuring circuits) and build like any other.

Pads on the back are probed from below (a bed of nails: the fixture lies under the board, same
coordinates). Pads on the front need a fixture that presses from above: it is the same board turned
over, so its positions are mirrored.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import yaml

__all__ = ["PROBES", "jig_spec"]

# probe -> (THT pad footprint, the spring probes it takes)
PROBES = {
    "p75": ("TestPoint:TestPoint_THTPad_D2.5mm_Drill1.2mm", "P75-series spring probes (1.02 mm), soldered in"),
    "p100": ("TestPoint:TestPoint_THTPad_D3.0mm_Drill1.5mm", "P100-series spring probes (1.36 mm), soldered in"),
}


def jig_spec(build_dir: str | Path, probe: str = "p75") -> tuple[str, list[str]]:
    """(the fixture's spec as YAML text, notes) for the board pcbsmith built in ``build_dir``."""
    build_dir = Path(build_dir)
    rep_path = build_dir / "report.json"
    if not rep_path.is_file():
        raise FileNotFoundError(f"{build_dir} has no report.json -- give the folder `pcbsmith build` wrote")
    rep = json.loads(rep_path.read_text(encoding="utf-8"))
    name = rep.get("name") or build_dir.name
    tp_csv = build_dir / ((rep.get("outputs") or {}).get("testpoints") or f"{name}-testpoints.csv")
    if not tp_csv.is_file():
        raise FileNotFoundError(f"{name} has no test pads: add `test_points: {{nets: [...], side: bottom}}` to its "
                                f"spec and build it again")
    if probe not in PROBES:
        raise ValueError(f"probe {probe!r}: one of {', '.join(PROBES)}")
    footprint, probe_note = PROBES[probe]
    b = rep.get("board") or {}
    W, H = float(b.get("width_mm") or 0), float(b.get("height_mm") or 0)
    rows = list(csv.DictReader(open(tp_csv, encoding="utf-8")))
    sides = {r["Side"] for r in rows}
    notes = []
    if len(sides) > 1:
        notes.append("test pads on both sides: this fixture probes the back ones only; a second fixture (pressing "
                     "from above) would take the front ones")
        rows = [r for r in rows if r["Side"] == "Bottom"]
    from_above = rows and rows[0]["Side"] == "Top"
    if from_above:
        notes.append("the test pads are on the front: this fixture presses from above, so it is the board turned "
                     "over -- its positions are mirrored left to right")

    def pos(x: float, y_up: float) -> list[float]:
        x_top, y_top = x, H - y_up                    # the testpoints file: from the bottom-left corner, +y up
        return [round(W - x_top if from_above else x_top, 3), round(y_top, 3)]

    parts: dict = {}
    nets: dict[str, list[str]] = {}
    order: list[str] = []
    for i, r in enumerate(rows, 1):
        ref = f"PG{i}"
        net = r["Net"]
        parts[ref] = {"footprint": footprint, "value": net, "at": pos(float(r["X (mm)"]), float(r["Y (mm)"]))}
        nets.setdefault(net, []).append(f"{ref}.1")
        if net not in order:
            order.append(net)
    # alignment: the board's mounting holes, at the same places (mirrored when pressing from above)
    placement = (rep.get("parts") or {}).get("placement") or {}
    holes = [(ref, p) for ref, p in sorted(placement.items()) if ref.startswith("H") and ref[1:].isdigit()]
    for ref, p in holes:
        x, y = p["x"], p["y"]
        parts[ref] = {"part": "mounting-hole-m3", "at": [round(W - x if from_above else x, 3), round(y, 3)]}
    if not holes:
        notes.append("the board has no mounting holes: add `mounting_holes: m3` to its spec, so pins in the fixture "
                     "can hold it in place")
    parts["J1"] = {"part": "header", "count": max(2, len(order)), "edge": "bottom"}
    for pin, net in enumerate(order, 1):
        nets[net].append(f"J1.{pin}")
    spec = {
        "name": f"{name}-jig",
        "description": f"Pogo-pin test fixture for {name}: {len(rows)} probes ({probe_note}), "
                       f"{'pressing from above' if from_above else 'a bed of nails under the board'}, "
                       f"{len(holes)} alignment holes, every probed net on J1.",
        "board": {"size": [round(W, 3), round(H, 3)], "text": f"{name} JIG"[:40]},
        "parts": parts,
        "nets": nets,
    }
    head = (f"# Test fixture for {name}, written by `pcbsmith jig` from {tp_csv.name}.\n"
            f"# Probe positions and alignment holes must not move: they line up with the board under test.\n"
            f"# Add the tester's circuit (MCU, relays, a USB-UART...) and build it like any spec.\n")
    return head + _dump(spec), notes


def _flow(v) -> str:
    return yaml.safe_dump(v, default_flow_style=True, width=10_000, allow_unicode=True, sort_keys=False).strip()


def _dump(spec: dict) -> str:
    """pcbsmith's compact spec style: one line per part and per net."""
    out = [f"name: {spec['name']}", f"description: {_flow(spec['description'])}", "",
           f"board: {_flow(spec['board'])}", "", "parts:"]
    out += [f"  {ref}: {_flow(p)}" for ref, p in spec["parts"].items()]
    out += ["", "nets:"]
    width = max(len(n) for n in spec["nets"]) + 1
    out += [f"  {(n + ':').ljust(width)} {_flow(pins)}" for n, pins in spec["nets"].items()]
    return "\n".join(out) + "\n"
