"""`ring:` -- parts on a circle (LED rings, clocks), written out as ordinary parts and nets.

    ring:
      part: ws2812b
      count: 16
      radius: 22                      # mm; centre defaults to the middle of the board
      power: {VDD: 5V, VSS: GND}      # pin -> net, for every part
      chain: [DOUT, DIN]              # each part's DOUT to the next one's DIN
      first: DIN                      # net on the first part's DIN (default RING_IN)
      last: DOUT                      # net on the last part's DOUT (optional: to chain rings)
      decouple: {value: 100nF, pin: VDD}   # a capacitor next to every part, from that pin's net to ground

gives D1..D16 every 22.5 degrees, turned along the circle, chained, with C1..C16.
"""

from __future__ import annotations

import math
from typing import Any

__all__ = ["expand_ring", "KNOWN_RING"]

KNOWN_RING = {"part", "count", "radius", "center", "start", "clockwise", "rotate", "power", "chain", "first",
              "last", "decouple", "ref", "ref_start", "cap_ref_start", "block"}


def _num(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def expand_ring(data: dict) -> tuple[dict, list[str], list[str]]:
    r = data.get("ring")
    if r is None:
        return data, [], []
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(r, dict) or not r.get("part"):
        return data, ["ring: a mapping like {part: ws2812b, count: 16, radius: 22, power: {VDD: 5V, VSS: GND}}"], []
    for k in r:
        if k not in KNOWN_RING:
            warnings.append(f"ring.{k}: unknown key ignored")
    count, radius = r.get("count"), _num(r.get("radius"))
    if not isinstance(count, int) or not 2 <= count <= 120:
        return data, ["ring.count: how many parts, 2 to 120"], warnings
    if not radius or radius <= 0:
        return data, ["ring.radius: radius of the circle in mm"], warnings
    board = data.get("board") if isinstance(data.get("board"), dict) else {}
    center = r.get("center")
    if center is None:
        size = board.get("size") or ([board["diameter"]] * 2 if board.get("diameter") else None)
        if not (isinstance(size, (list, tuple)) and len(size) == 2 and all(_num(v) for v in size)):
            return data, ["ring.center: [x, y] in mm (or give board.size / diameter, then it is the middle)"], warnings
        center = [float(size[0]) / 2, float(size[1]) / 2]
    try:
        cx, cy = float(center[0]), float(center[1])
    except (TypeError, ValueError, IndexError):
        return data, ["ring.center: [x, y] in mm"], warnings
    start = _num(r.get("start", 90)) or 0.0
    clockwise = bool(r.get("clockwise", True))
    turn = bool(r.get("rotate", True))
    prefix = str(r.get("ref", "D"))
    first_ref, cap_n = r.get("ref_start", 1), r.get("cap_ref_start", 1)
    if not (isinstance(first_ref, int) and isinstance(cap_n, int) and first_ref >= 1 and cap_n >= 1):
        return data, ["ring.ref_start / ring.cap_ref_start: the first number, e.g. 1 for D1 / C1"], warnings
    parts = dict(data.get("parts") or {})
    nets = {str(k): list(v) if isinstance(v, (list, tuple)) else v for k, v in (data.get("nets") or {}).items()}
    power = r.get("power") or {}
    if not isinstance(power, dict):
        errors.append("ring.power: pin -> net, e.g. {VDD: 5V, VSS: GND}")
        power = {}
    chain = r.get("chain")
    if chain is not None and not (isinstance(chain, (list, tuple)) and len(chain) == 2):
        errors.append("ring.chain: [output pin, input pin], e.g. [DOUT, DIN]")
        chain = None
    dec = r.get("decouple")
    ground = next((n for n in power.values() if str(n).upper() in ("GND", "VSS", "0V", "AGND", "DGND")), None)
    if dec is not None and (not isinstance(dec, dict) or not dec.get("pin") or ground is None):
        errors.append("ring.decouple: {value: 100nF, pin: VDD} and a ground net in ring.power")
        dec = None
    block = r.get("block")
    refs = []
    for i in range(count):
        a = start + (-1 if clockwise else 1) * 360.0 * i / count
        x = cx + radius * math.cos(math.radians(a))
        y = cy - radius * math.sin(math.radians(a))
        ref = f"{prefix}{first_ref + i}"
        if ref in parts:
            errors.append(f"ring: {ref} is already used in parts -- set ring.ref_start")
        rot = round((a - start) % 360, 3) if turn else 0.0
        parts[ref] = {"part": r["part"], "at": [round(x, 3), round(y, 3)] + ([rot] if rot else [])}
        if block:
            parts[ref]["block"] = block
        refs.append(ref)
        for pin, net in power.items():
            nets.setdefault(str(net), []).append(f"{ref}.{pin}")
        if dec:
            cref = f"C{cap_n + i}"
            if cref in parts:
                errors.append(f"ring.decouple: {cref} is already used in parts -- set ring.cap_ref_start")
            parts[cref] = {"part": "capacitor", "value": str(dec.get("value", "100nF")), "near": f"{ref}.{dec['pin']}"}
            supply = power.get(dec["pin"])
            if supply is None:
                errors.append(f"ring.decouple.pin {dec['pin']!r} is not in ring.power")
            else:
                nets.setdefault(str(supply), []).append(f"{cref}.1")
                nets.setdefault(str(ground), []).append(f"{cref}.2")
    if chain:
        out_pin, in_pin = chain
        nets.setdefault(str(r.get("first", "RING_IN")), []).append(f"{refs[0]}.{in_pin}")
        for i in range(count - 1):
            nets[f"RING_{i + 1}"] = [f"{refs[i]}.{out_pin}", f"{refs[i + 1]}.{in_pin}"]
        if r.get("last"):                       # the last part's output, if it goes somewhere
            nets.setdefault(str(r["last"]), []).append(f"{refs[-1]}.{out_pin}")
    out = {k: v for k, v in data.items() if k != "ring"}
    out["parts"], out["nets"] = parts, nets
    return out, errors, warnings


TP_SIZES = (1.0, 1.5, 2.0, 2.5)


def expand_test_points(data: dict) -> tuple[dict, list[str], list[str]]:
    """`test_points: [3V3, VBUS, SDA]` (or `{nets: [...], side: bottom, size: 1.5}`) -> a bare test pad
    TP1.. on each net: for probes during bring-up and pogo pins in a production test fixture. Pads on
    the back (`side: bottom`) suit a bed of nails and cost no assembly."""
    raw = data.get("test_points")
    if raw is None:
        return data, [], []
    errors: list[str] = []
    warnings: list[str] = []
    opts: dict = {}
    if isinstance(raw, dict):
        opts, nets_ = raw, raw.get("nets")
    else:
        nets_ = raw
    if isinstance(nets_, str):
        nets_ = [nets_]
    if not isinstance(nets_, list) or not nets_:
        return data, ["test_points: give the nets to probe, e.g. [3V3, VBUS, SDA] or {nets: [...], side: bottom}"], []
    side = str(opts.get("side", "top"))
    if side not in ("top", "bottom"):
        errors.append(f"test_points.side: {side!r} -- top or bottom")
        side = "top"
    try:
        size = float(opts.get("size", 1.5))
    except (TypeError, ValueError):
        size = -1.0
    if size not in TP_SIZES:
        errors.append(f"test_points.size: {opts.get('size')!r} -- pad diameter, one of {', '.join(f'{s:g}' for s in TP_SIZES)} mm")
        size = 1.5
    data = dict(data)
    parts = dict(data.get("parts") or {})
    nets = {k: list(v) if isinstance(v, list) else v for k, v in (data.get("nets") or {}).items()}
    n = 1
    for name in nets_:
        name = str(name)
        if name not in nets or not isinstance(nets[name], list):
            errors.append(f"test_points: {name!r} is not a net of this design")
            continue
        while f"TP{n}" in parts:
            n += 1
        ref = f"TP{n}"
        parts[ref] = {"part": "testpoint", "value": name,
                      "footprint": f"TestPoint:TestPoint_Pad_D{size:.1f}mm", **({"side": "bottom"} if side == "bottom" else {})}
        nets[name].append(f"{ref}.1")
        n += 1
    data["parts"], data["nets"] = parts, nets
    return data, errors, warnings

