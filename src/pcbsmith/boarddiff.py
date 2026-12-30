"""What changed between two revisions of a board -- for whoever reviews rev B after signing off rev A.

Both boards are read back from KiCad (a pcbsmith build folder or any .kicad_pcb), so the comparison
covers edits made in KiCad as well as a rebuilt spec: parts added, removed or changed (value,
footprint, LCSC number, assembled or not), parts moved, rotated or flipped, the connections that
changed net by net, the board outline and the routing. With build folders the review and DRC counts
from both reports are compared too.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

from .kicadboard import BoardFile, BoardPart, read_board
from .refab import locate_board

__all__ = ["BoardDiff", "diff_boards"]

MOVE_MM = 0.05            # smaller moves are rounding, not edits


@dataclass
class BoardDiff:
    old: str
    new: str
    board: list[str] = field(default_factory=list)
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    moved: list[str] = field(default_factory=list)
    nets: list[str] = field(default_factory=list)
    routing: list[str] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)

    @property
    def same(self) -> bool:
        return not (self.board or self.added or self.removed or self.changed or self.moved or self.nets
                    or self.routing)

    def to_dict(self) -> dict:
        return {"old": self.old, "new": self.new, "same": self.same, "board": self.board, "added": self.added,
                "removed": self.removed, "changed": self.changed, "moved": self.moved, "nets": self.nets,
                "routing": self.routing, "checks": self.checks}

    def render(self, limit: int = 40) -> str:
        """Markdown: one section per kind of change, long lists cut at ``limit`` lines."""
        lines = [f"# {self.new} against {self.old}", ""]
        if self.same:
            lines += ["Same parts, positions, connections, outline and routing.", ""]
        for title, rows in (("Board", self.board), ("Parts added", self.added), ("Parts removed", self.removed),
                            ("Parts changed", self.changed), ("Parts moved", self.moved),
                            ("Connections", self.nets), ("Routing", self.routing), ("Checks", self.checks)):
            if not rows:
                continue
            lines += [f"## {title}", ""] + [f"- {r}" for r in rows[:limit]]
            if len(rows) > limit:
                lines.append(f"- ... and {len(rows) - limit} more")
            lines.append("")
        return "\n".join(lines)


def _fmt(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


def _describe(p: BoardPart) -> str:
    bits = [p.value or "?", p.footprint_name]
    if p.lcsc:
        bits.append(p.lcsc)
    if p.dnp:
        bits.append("not fitted")
    return f"{p.ref} ({', '.join(bits)})"


def _part_changes(a: BoardPart, b: BoardPart) -> list[str]:
    out = []
    if a.value != b.value:
        out.append(f"value {a.value or '-'} → {b.value or '-'}")
    if a.lib_id != b.lib_id:
        out.append(f"footprint {a.footprint_name} → {b.footprint_name}")
    if a.lcsc != b.lcsc:
        out.append(f"LCSC {a.lcsc or '-'} → {b.lcsc or '-'}")
    if a.dnp != b.dnp:
        out.append("now not fitted" if b.dnp else "now fitted")
    if (a.exclude_bom or a.exclude_pos) != (b.exclude_bom or b.exclude_pos):
        out.append("left out of BOM/placement" if (b.exclude_bom or b.exclude_pos) else "back in BOM/placement")
    return out


def _moves(a: BoardPart, b: BoardPart, shift: tuple[float, float]) -> list[str]:
    out = []
    d = math.hypot(b.x - a.x - shift[0], b.y - a.y - shift[1])
    if d > MOVE_MM:
        out.append(f"moved {_fmt(d)} mm ({_fmt(a.x)}, {_fmt(a.y)} → {_fmt(b.x)}, {_fmt(b.y)})")
    turn = (b.rot - a.rot) % 360
    if min(turn, 360 - turn) > 0.5:
        out.append(f"rotated {_fmt(a.rot)}° → {_fmt(b.rot)}°")
    if a.bottom != b.bottom:
        out.append("flipped to the " + ("bottom" if b.bottom else "top"))
    return out


def _common_shift(old: BoardFile, new: BoardFile) -> tuple[float, float]:
    """The offset most parts moved by -- a board that grew to the left or top shifts everything in the
    board frame; that is not a move of each part. (0, 0) unless more than half of them agree."""
    both = [r for r in old.parts if r in new.parts]
    if not both:
        return 0.0, 0.0
    votes: dict[tuple[float, float], int] = {}
    for r in both:
        key = (round(new.parts[r].x - old.parts[r].x, 1), round(new.parts[r].y - old.parts[r].y, 1))
        votes[key] = votes.get(key, 0) + 1
    key, n = max(votes.items(), key=lambda kv: kv[1])
    return key if n > len(both) / 2 and key != (0.0, 0.0) else (0.0, 0.0)


def _connections(old: BoardFile, new: BoardFile, names: dict[tuple[str, str], str] | None = None) -> list[str]:
    names = names or {}

    def by_net(bf: BoardFile) -> dict[str, set[str]]:
        out: dict[str, set[str]] = {}
        for p in bf.parts.values():
            for pad, net in p.pads.items():
                out.setdefault(net, set()).add(f"{p.ref}.{pad}")
        return out

    def say(pin: str) -> str:
        ref, _, pad = pin.partition(".")
        name = names.get((ref, pad))
        return f"{pin} ({name})" if name else pin

    a, b = by_net(old), by_net(new)
    lines = []
    renamed: dict[str, str] = {}
    for name in sorted(set(a) - set(b)):          # same pins, other name
        match = next((n for n in sorted(set(b) - set(a)) if b[n] == a[name] and n not in renamed.values()), None)
        if match:
            renamed[name] = match
            lines.append(f"{name} renamed {match}")
    for name in sorted(set(a) | set(b), key=lambda n: (n.lower(), n)):
        if name in renamed or name in renamed.values():
            continue
        pa, pb = a.get(name, set()), b.get(name, set())
        if pa == pb:
            continue
        joined = [say(p) for p in sorted(pb - pa, key=_pin_key)]
        left = [say(p) for p in sorted(pa - pb, key=_pin_key)]
        what = " ".join(([f"+{', +'.join(joined)}"] if joined else []) + ([f"-{', -'.join(left)}"] if left else []))
        tag = " (new net)" if not pa else " (gone)" if not pb else ""
        lines.append(f"{name}{tag}: {what}")
    return lines


def _pin_key(pin: str) -> tuple:
    ref, _, pad = pin.partition(".")
    letters = "".join(ch for ch in ref if ch.isalpha())
    digits = "".join(ch for ch in ref if ch.isdigit())
    return letters, int(digits or 0), int(pad) if pad.isdigit() else 0, pad


def _ref_key(ref: str) -> tuple:
    return _pin_key(ref + ".0")


def _pin_names(path: Path) -> dict[tuple[str, str], str]:
    """(ref, pad) -> pin name, from the spec the build recorded (empty when it cannot be loaded)."""
    spec = (_report(path).get("tool") or {}).get("spec")
    if not spec or not Path(spec).is_file():
        return {}
    try:
        from .spec import load_design
        d = load_design(spec)
    except Exception:  # noqa: BLE001 -- names are a nicety; the comparison works without them
        return {}
    out = {}
    for c in d.components.values():
        for name, pads in c.part.pins.items():
            if name.isdigit():
                continue
            for pad in pads:
                out.setdefault((c.ref, pad), name)
    return out


def _report(path: Path) -> dict:
    rep = path.parent / "report.json"
    try:
        return json.loads(rep.read_text(encoding="utf-8")) if rep.is_file() else {}
    except (OSError, ValueError):
        return {}


def diff_boards(old: str | Path, new: str | Path) -> BoardDiff:
    """Compare two boards: build folders, .kicad_pro or .kicad_pcb files."""
    po, pn = locate_board(old), locate_board(new)
    a, b = read_board(po), read_board(pn)
    d = BoardDiff(str(old), str(new))

    if (round(a.width, 2), round(a.height, 2)) != (round(b.width, 2), round(b.height, 2)):
        d.board.append(f"size {_fmt(a.width)} × {_fmt(a.height)} mm → {_fmt(b.width)} × {_fmt(b.height)} mm")
    if len(a.copper_layers) != len(b.copper_layers):
        d.board.append(f"{len(a.copper_layers)} → {len(b.copper_layers)} copper layers")

    for ref in sorted(set(b.parts) - set(a.parts), key=_ref_key):
        d.added.append(_describe(b.parts[ref]))
    for ref in sorted(set(a.parts) - set(b.parts), key=_ref_key):
        d.removed.append(_describe(a.parts[ref]))
    shift = _common_shift(a, b)
    if shift != (0.0, 0.0):
        d.board.append(f"everything shifted by ({_fmt(shift[0])}, {_fmt(shift[1])}) mm in the board frame "
                       f"(the outline grew or moved); moves below are relative to that")
    for ref in sorted(set(a.parts) & set(b.parts), key=_ref_key):
        pa, pb = a.parts[ref], b.parts[ref]
        if ch := _part_changes(pa, pb):
            d.changed.append(f"{ref}: {', '.join(ch)}")
        if mv := _moves(pa, pb, shift):
            d.moved.append(f"{ref}: {', '.join(mv)}")
    names = _pin_names(po)
    names.update(_pin_names(pn))                      # the new revision's names win
    d.nets = _connections(a, b, names)

    la, lb = a.track_length(), b.track_length()
    if abs(la - lb) > 0.5 or len(a.vias) != len(b.vias) or len(a.tracks) != len(b.tracks):
        d.routing.append(f"track length {la:.0f} → {lb:.0f} mm, {len(a.tracks)} → {len(b.tracks)} segments, "
                         f"{len(a.vias)} → {len(b.vias)} vias")

    ra, rb = _report(po), _report(pn)
    if ra and rb:
        for key, label in (("errors", "DRC errors"), ("unconnected", "unconnected")):
            va, vb = (ra.get("drc") or {}).get(key), (rb.get("drc") or {}).get(key)
            if va is not None and vb is not None and va != vb:
                d.checks.append(f"{label} {va} → {vb}")
        va, vb = (ra.get("review") or {}), (rb.get("review") or {})
        if va and vb:
            if va.get("warn") != vb.get("warn"):
                d.checks.append(f"review items flagged ⚠ {va.get('warn')} → {vb.get('warn')}")
            if va.get("fingerprint") != vb.get("fingerprint") and va.get("signed_off"):
                d.checks.append(f"rev A was signed off by {va['signed_off'].get('by', '?')}: this revision needs "
                                f"its own sign-off")
    return d
