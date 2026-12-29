"""`matrix:` -- a key-switch matrix in a few lines.

Switches on a grid, one diode per key and the row/column nets are written out as ordinary
`parts:` and `nets:` before the spec is checked, so everything else (placement hints, the
schematic, the report) works exactly as if they had been typed in by hand:

    matrix:
      rows: 3
      cols: 3
      at: [14.95, 42]            # centre of the top-left key (mm from the board's top-left corner)
      pitch: 19.05               # 1u; or [x, y]
      row_pins: [U1.PD4, U1.PD6, U1.PD7]
      col_pins: [U1.PB4, U1.PB5, U1.PB6]

gives SW1..SW9 (`switch-mx`), D1..D9 (`diode-1n4148w`, next to their key), nets COL0..COL2,
ROW0..ROW2 and K1..K9 -- diodes in QMK's default COL2ROW direction (cathode towards the row).
"""

from __future__ import annotations

from typing import Any

__all__ = ["expand_matrix", "KNOWN_MATRIX"]

KNOWN_MATRIX = {"rows", "cols", "at", "pitch", "row_pins", "col_pins", "switch", "diode", "diodes",
                "diode_direction", "skip", "ref_start", "rot", "row_net", "col_net", "key_net", "block"}


def _num(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def expand_matrix(data: dict) -> tuple[dict, list[str], list[str]]:
    """Return (spec with the matrix written out as parts + nets, errors, warnings)."""
    m = data.get("matrix")
    if m is None:
        return data, [], []
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(m, dict):
        return data, ["matrix: must be a mapping, e.g. {rows: 3, cols: 3, at: [15, 40], "
                      "row_pins: [U1.PD4, ...], col_pins: [U1.PB4, ...]}"], []
    for k in m:
        if k not in KNOWN_MATRIX:
            warnings.append(f"matrix.{k}: unknown key ignored")
    rows, cols = m.get("rows"), m.get("cols")
    if not (isinstance(rows, int) and isinstance(cols, int) and rows > 0 and cols > 0 and rows * cols <= 200):
        return data, ["matrix.rows / matrix.cols: positive whole numbers (at most 200 keys)"], warnings
    at = m.get("at")
    if not (isinstance(at, (list, tuple)) and len(at) == 2 and None not in (_num(at[0]), _num(at[1]))):
        return data, ["matrix.at: [x, y] -- the centre of the top-left key, in mm from the board's "
                      "top-left corner"], warnings
    x0, y0 = _num(at[0]), _num(at[1])
    pitch = m.get("pitch", 19.05)
    if isinstance(pitch, (list, tuple)) and len(pitch) == 2:
        px, py = _num(pitch[0]), _num(pitch[1])
    else:
        px = py = _num(pitch)
    if not px or not py or px <= 0 or py <= 0:
        return data, ["matrix.pitch: key spacing in mm (19.05 for 1u), or [x, y]"], warnings
    pins = {}
    for key, n in (("row_pins", rows), ("col_pins", cols)):
        v = m.get(key)
        if v is None:
            pins[key] = [None] * n
            warnings.append(f"matrix.{key}: not given -- connect the {key[:3]} nets in `nets:` yourself")
        elif not isinstance(v, (list, tuple)) or len(v) != n:
            errors.append(f"matrix.{key}: a list of {n} REF.PIN entries, one per {key[:3]}")
            pins[key] = [None] * n
        else:
            pins[key] = [str(p) for p in v]
    skip = set()
    for s in m.get("skip") or []:
        if isinstance(s, (list, tuple)) and len(s) == 2 and all(isinstance(i, int) for i in s):
            skip.add((s[0], s[1]))
        else:
            errors.append(f"matrix.skip: [row, col] pairs (from 0) of grid positions without a key, got {s!r}")
    direction = str(m.get("diode_direction", "col2row")).lower()
    if direction not in ("col2row", "row2col"):
        errors.append("matrix.diode_direction: col2row (QMK's default) or row2col")
    diodes = bool(m.get("diodes", True))
    start = m.get("ref_start", 1)
    if not isinstance(start, int) or start < 1:
        errors.append("matrix.ref_start: the first key number, e.g. 1 for SW1/D1")
        start = 1
    rot = _num(m.get("rot", 0)) or 0.0
    switch, diode = str(m.get("switch", "switch-mx")), str(m.get("diode", "diode-1n4148w"))
    row_net, col_net = str(m.get("row_net", "ROW{}")), str(m.get("col_net", "COL{}"))
    key_net = str(m.get("key_net", "K{}"))
    block = str(m.get("block", "Key matrix"))           # the keys get their own block in the schematic

    parts = dict(data.get("parts") or {})
    nets = {str(k): list(v) if isinstance(v, (list, tuple)) else v for k, v in (data.get("nets") or {}).items()}
    col_members: list[list[str]] = [[] for _ in range(cols)]
    row_members: list[list[str]] = [[] for _ in range(rows)]
    k = start
    for r in range(rows):
        for c in range(cols):
            if (r, c) in skip:
                continue
            sw, d = f"SW{k}", f"D{k}"
            clash = [ref for ref in ((sw, d) if diodes else (sw,)) if ref in parts]
            if clash:
                errors.append(f"matrix: {', '.join(clash)} already used in parts -- set matrix.ref_start "
                              f"to number the keys after your other switches/diodes")
            parts[sw] = {"part": switch, "at": [round(x0 + c * px, 4), round(y0 + r * py, 4)], "block": block}
            if rot:
                parts[sw]["rot"] = rot
            col_members[c].append(f"{sw}.1")
            if diodes:
                parts[d] = {"part": diode, "near": f"{sw}.2", "block": block}
                anode_at_switch = direction == "col2row"     # COL2ROW: current flows column -> row
                nets[key_net.format(k)] = [f"{sw}.2", f"{d}.{'A' if anode_at_switch else 'K'}"]
                row_members[r].append(f"{d}.{'K' if anode_at_switch else 'A'}")
            else:
                row_members[r].append(f"{sw}.2")
            k += 1
    for name_fmt, members, pin_list in ((col_net, col_members, pins["col_pins"]),
                                        (row_net, row_members, pins["row_pins"])):
        for i, mem in enumerate(members):
            if not mem:
                continue
            name = name_fmt.format(i)
            existing = nets.get(name)
            if existing is not None and not isinstance(existing, list):
                errors.append(f"nets.{name}: must be a list (the matrix adds its keys to it)")
                continue
            extra = [pin_list[i]] if pin_list[i] and pin_list[i] not in (existing or []) else []
            nets[name] = list(existing or []) + extra + mem
    out = {k: v for k, v in data.items() if k != "matrix"}
    out["parts"], out["nets"] = parts, nets
    return out, errors, warnings
