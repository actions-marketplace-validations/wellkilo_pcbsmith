"""Closed-form trace impedance estimates for outer-layer (microstrip) traces.

Single-ended: Hammerstad & Jensen (1980), including the strip-thickness correction; accurate to
~1-2 % for 0.1 < w/h < 10 against field solvers. Edge-coupled (differential) pairs use the
IPC-2141 coupling factor ``Zdiff = 2 * Z0 * (1 - 0.48 * exp(-0.96 * s / h))``, good to ~5-10 %
for the 0.5 < s/h < 2 range that board houses use for USB / LVDS.

These are *estimates* for choosing track geometry. For guaranteed impedance, order JLCPCB's
impedance control with the same stackup (pcbsmith uses JLC04161H-7628 for 4-layer and
JLC06161H-2116 for 6-layer boards).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

__all__ = ["Microstrip", "microstrip_z0", "diff_z", "solve_width", "outer_microstrip"]

ETA0 = 376.730313668


@dataclass
class Microstrip:
    h: float          # dielectric height to the reference plane (mm)
    er: float         # relative permittivity of that dielectric
    t: float = 0.035  # copper thickness (mm)


def _z01(u: float) -> float:
    f = 6 + (2 * math.pi - 6) * math.exp(-((30.666 / u) ** 0.7528))
    return ETA0 / (2 * math.pi) * math.log(f / u + math.sqrt(1 + (2 / u) ** 2))


def _eeff(u: float, er: float) -> float:
    a = 1 + math.log((u ** 4 + (u / 52) ** 2) / (u ** 4 + 0.432)) / 49 + math.log(1 + (u / 18.1) ** 3) / 18.7
    b = 0.564 * ((er - 0.9) / (er + 3)) ** 0.053
    return (er + 1) / 2 + (er - 1) / 2 * (1 + 10 / u) ** (-a * b)


def microstrip_z0(w: float, m: Microstrip) -> float:
    """Characteristic impedance (ohm) of a w-mm wide outer-layer trace."""
    u = w / m.h
    if m.t > 0:
        tn = m.t / m.h
        coth = 1 / math.tanh(math.sqrt(6.517 * u))
        du1 = tn / math.pi * math.log(1 + 4 * math.e / (tn * coth ** 2))
        dur = 0.5 * (1 + 1 / math.cosh(math.sqrt(max(m.er - 1, 0.0)))) * du1
        u1, ur = u + du1, u + dur
    else:
        u1 = ur = u
    eeff = _eeff(ur, m.er) * (_z01(u1) / _z01(ur)) ** 2
    return _z01(ur) / math.sqrt(eeff)


def diff_z(w: float, s: float, m: Microstrip) -> float:
    """Differential impedance (ohm) of an edge-coupled outer-layer pair: width w, gap s (mm)."""
    return 2 * microstrip_z0(w, m) * (1 - 0.48 * math.exp(-0.96 * s / m.h))


def solve_width(target: float, m: Microstrip, gap: float | None = None,
                lo: float = 0.05, hi: float = 5.0) -> float:
    """Track width giving ``target`` ohm (differential when ``gap`` is given). Impedance falls
    monotonically with width, so a bisection is enough."""
    def z(w: float) -> float:
        return diff_z(w, gap, m) if gap is not None else microstrip_z0(w, m)
    if z(hi) > target or z(lo) < target:
        raise ValueError(f"{target} ohm is out of reach for this stackup")
    for _ in range(60):
        mid = (lo + hi) / 2
        if z(mid) > target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def outer_microstrip(layers: int, thickness: float = 1.6) -> Microstrip:
    """Outer-layer microstrip of the stackup pcbsmith writes: JLC04161H-7628 for 4 layers (7628
    prepreg, 0.2104 mm, er 4.4), JLC06161H-2116 for 6 layers (2116 + 2313, 0.2234 mm, er 4.137),
    plain 2-layer FR-4 otherwise (reference plane on the far side)."""
    if layers == 4:
        return Microstrip(h=0.2104, er=4.4, t=0.035)
    if layers == 6:
        return Microstrip(h=0.2234, er=4.137, t=0.035)
    return Microstrip(h=max(thickness - 0.07, 0.2), er=4.5, t=0.035)
