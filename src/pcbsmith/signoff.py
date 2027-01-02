"""``pcbsmith signoff``: a person accepts a reviewed board.

The build writes ``<name>-review.md``, a checklist with the board's fingerprint. Signing off checks
that every item is ticked and that the board on disk is still the one that was reviewed, then writes
``<name>-signoff.json`` (who, when, which board, hashes of the files to order). ``--verify`` checks an
existing sign-off against the board and the exported files. It is meant for a human: an
agent should never tick the checklist or sign off for you.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from .checklist import board_fingerprint, board_fingerprints, parse_ticks
from .version import __version__

__all__ = ["SignoffResult", "sign", "verify", "read_signoff", "signoff_line"]

_ORDER_FILES = ("kicad_pcb", "kicad_sch", "gerbers_zip", "bom", "cpl", "step")


@dataclass
class SignoffResult:
    ok: bool
    name: str = ""
    fingerprint: str = ""
    problems: list[str] = field(default_factory=list)
    record: dict = field(default_factory=dict)
    path: str = ""

    def to_dict(self) -> dict:
        return {"ok": self.ok, "name": self.name, "fingerprint": self.fingerprint, "problems": self.problems,
                "record": self.record, "path": self.path}


def _report(build_dir: Path) -> dict:
    rp = build_dir / "report.json"
    if not rp.is_file():
        raise FileNotFoundError(f"{build_dir} has no report.json -- point at the folder `pcbsmith build` wrote "
                                f"(build/<name>)")
    return json.loads(rp.read_text(encoding="utf-8"))


def _board_files(build_dir: Path, rep: dict) -> list[Path]:
    out = rep.get("outputs") or {}
    return [build_dir / out[k] for k in ("kicad_pcb", "kicad_sch") if out.get(k)]


def read_signoff(build_dir: Path, name: str) -> dict | None:
    p = Path(build_dir) / f"{name}-signoff.json"
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def signoff_line(rec: dict) -> str:
    return (f"**Signed off by {rec.get('signed_by')}** on {rec.get('signed_at')} for board fingerprint "
            f"`{rec.get('fingerprint')}` (`{rec.get('name')}-signoff.json`).")


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def order_file_problems(build_dir: Path, outputs: dict, record: dict) -> list[str]:
    """Compare the exact exports. Board and schematic use their stable KiCad fingerprint."""
    files = record.get("files")
    if files is None:
        files = {}  # Old board-only approvals can still verify the board, never new exports.
    if not isinstance(files, dict):
        return ["invalid sign-off file list"]
    problems = []
    for name in sorted(files.keys() - {outputs.get(k) for k in _ORDER_FILES}):
        problems.append(f"{name} is no longer in the build outputs")
    for key in _ORDER_FILES:
        if key in ("kicad_pcb", "kicad_sch") or not outputs.get(key):
            continue
        name = outputs[key]
        if name not in files:
            problems.append(f"{name} was not signed off")
            continue
        try:
            digest = _sha(build_dir / name)
        except OSError:
            problems.append(f"{name} is missing or unreadable")
        else:
            if digest != files[name]:
                problems.append(f"{name} changed since sign-off")
    return problems


def sign(build_dir: str | Path, by: str, review: str | Path | None = None) -> SignoffResult:
    build_dir = Path(build_dir)
    rep = _report(build_dir)
    name = rep.get("name") or build_dir.name
    by = (by or "").strip()
    res = SignoffResult(ok=False, name=name)
    if not by:
        res.problems.append("say who signs off: --by \"Your Name\"")
        return res
    current = board_fingerprint(_board_files(build_dir, rep))
    res.fingerprint = current
    md_path = Path(review) if review else build_dir / f"{name}-review.md"
    if not md_path.is_file():
        res.problems.append(f"no checklist at {md_path} -- build the board first (it writes {name}-review.md)")
        return res
    text = md_path.read_text(encoding="utf-8")
    fp, ticks = parse_ticks(text)
    if fp not in board_fingerprints(_board_files(build_dir, rep)):
        res.problems.append(f"the checklist is for board fingerprint {fp} but the board in {build_dir} is {current}: "
                            f"it changed since the review (rebuilt or edited) -- review the new board")
    open_items = [key for key, ticked in ticks.items() if not ticked]
    expected = (rep.get("review") or {}).get("items")
    if expected is not None and expected != len(ticks):
        res.problems.append(f"expected {expected} checklist items, found {len(ticks)}")
    if not ticks:
        res.problems.append(f"{md_path.name} has no checklist items")
    elif open_items:
        res.problems.append(f"{len(open_items)} of {len(ticks)} items not ticked: " + "; ".join(open_items[:12])
                            + (" ..." if len(open_items) > 12 else ""))
    if res.problems:
        return res
    outputs = rep.get("outputs") or {}
    files = {}
    for k in _ORDER_FILES:
        p = build_dir / outputs[k] if outputs.get(k) else None
        if p:
            try:
                files[outputs[k]] = _sha(p)
            except OSError:
                res.problems.append(f"{outputs[k]} is missing or unreadable")
    if res.problems:
        return res
    rec = {"name": name, "fingerprint": current, "signed_by": by,
           "signed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "pcbsmith": __version__,
           "built_with": (rep.get("tool") or {}).get("pcbsmith"), "items": sorted(k for k, v in ticks.items() if v),
           "files": files}
    out = build_dir / f"{name}-signoff.json"
    out.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    signed = re.sub(r"_Not signed off yet\._|\*\*Signed off by .*", signoff_line(rec), text, count=1)
    (build_dir / f"{name}-review.md").write_text(signed, encoding="utf-8")
    res.ok, res.record, res.path = True, rec, str(out)
    return res


def verify(build_dir: str | Path) -> SignoffResult:
    """Is there a sign-off for the board as it is now?"""
    build_dir = Path(build_dir)
    rep = _report(build_dir)
    name = rep.get("name") or build_dir.name
    current = board_fingerprint(_board_files(build_dir, rep))
    res = SignoffResult(ok=False, name=name, fingerprint=current)
    rec = read_signoff(build_dir, name)
    if rec is None:
        res.problems.append(f"no {name}-signoff.json: the board was not signed off")
        return res
    res.record = rec
    if rec.get("fingerprint") not in board_fingerprints(_board_files(build_dir, rep)):
        res.problems.append(f"signed off for board fingerprint {rec.get('fingerprint')}, but the board is now {current}")
        return res
    res.problems.extend(order_file_problems(build_dir, rep.get("outputs") or {}, rec))
    if res.problems:
        return res
    res.ok, res.path = True, str(build_dir / f"{name}-signoff.json")
    return res
