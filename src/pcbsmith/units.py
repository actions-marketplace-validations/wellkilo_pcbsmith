"""Parsing and canonical formatting of component values (10k, 4k7, 100nF, 0.1u, ...)."""

from __future__ import annotations

import re

__all__ = ["parse_resistance", "parse_capacitance", "format_resistance", "format_capacitance",
           "canonical_value", "ValueError_"]


class ValueError_(ValueError):
    pass


_SI = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "": 1.0,
       "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "R": 1.0, "r": 1.0}


def _num(s: str) -> str:
    x = float(s)
    if abs(x - round(x)) < 1e-9:
        return str(int(round(x)))
    return f"{x:.3f}".rstrip("0").rstrip(".")


def _parse_si(text: str, unit_words: tuple[str, ...], what: str) -> float:
    s = str(text).strip().replace(" ", "")
    for w in sorted(unit_words, key=len, reverse=True):
        if s.lower().endswith(w.lower()) and len(s) > len(w):
            s = s[: -len(w)]
            break
    # 4k7 / 2R2 / 4u7 style
    m = re.fullmatch(r"(\d+)([pnuµμmkKMGRr])(\d+)", s)
    if m:
        return float(f"{m.group(1)}.{m.group(3)}") * _SI[m.group(2)]
    m = re.fullmatch(r"(\d+(?:\.\d+)?|\.\d+)([pnuµμmkKMGRr]?)", s)
    if not m:
        raise ValueError_(f"cannot parse {what} value {text!r}")
    return float(m.group(1)) * _SI[m.group(2)]


def parse_resistance(text) -> float:
    if isinstance(text, (int, float)):
        return float(text)
    return _parse_si(text, ("ohms", "ohm", "Ω", "Ω"), "resistance")


def parse_capacitance(text) -> float:
    if isinstance(text, (int, float)):
        return float(text)
    return _parse_si(text, ("F", "f"), "capacitance")


def format_resistance(ohms: float) -> str:
    if ohms >= 1e6:
        return _num(ohms / 1e6) + "M"
    if ohms >= 1e3:
        return _num(ohms / 1e3) + "k"
    return _num(ohms)


def format_capacitance(farads: float) -> str:
    if farads >= 1e-6 - 1e-15:
        return _num(farads / 1e-6) + "uF"
    if farads >= 1e-9 - 1e-18:
        return _num(farads / 1e-9) + "nF"
    return _num(farads / 1e-12) + "pF"


def canonical_value(kind: str, text) -> str:
    """Canonical string used as a key in the part tables ("10k", "100nF")."""
    if kind == "resistor":
        return format_resistance(parse_resistance(text))
    if kind == "capacitor":
        return format_capacitance(parse_capacitance(text))
    return str(text)
