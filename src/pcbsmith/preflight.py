"""`pcbsmith preflight BUILD_DIR`: the last look before clicking "order".

One list, go / check / stop, from what the build and the person reviewing it left behind: is the board
still the one that was built and signed off, did DRC/ERC and routing pass, are the fab files there, is
every part in stock with a package that matches its footprint (live, JLCPCB), is the version pinned,
does the scope check or a two-sided assembly need a word. Nothing is changed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

__all__ = ["Check", "Preflight", "preflight"]


@dataclass
class Check:
    status: str          # go | check | stop
    title: str
    detail: str = ""


@dataclass
class Preflight:
    name: str
    checks: list[Check] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(c.status == "stop" for c in self.checks)

    def add(self, status: str, title: str, detail: str = "") -> None:
        self.checks.append(Check(status, title, detail))

    def to_dict(self) -> dict:
        return {"name": self.name, "ok": self.ok,
                "checks": [{"status": c.status, "title": c.title, "detail": c.detail} for c in self.checks]}

    def render(self) -> str:
        mark = {"go": "✓", "check": "!", "stop": "✗"}
        lines = [f"Pre-flight for {self.name}:"]
        for c in self.checks:
            lines.append(f"  {mark[c.status]} {c.title}" + (f" -- {c.detail}" if c.detail else ""))
        stops = sum(c.status == "stop" for c in self.checks)
        if stops:
            lines.append(f"Not ready: {stops} thing(s) to fix first.")
        elif any(c.status == "check" for c in self.checks):
            lines.append("Review the marked checks before ordering.")
        else:
            lines.append("Ready to order a prototype batch.")
        return "\n".join(lines)


def preflight(build_dir: str | Path, quantity: int = 5, live: bool = True) -> Preflight:
    from .checklist import board_fingerprints
    from .fabs import FABS
    from .signoff import verify

    build_dir = Path(build_dir)
    rp = build_dir / "report.json"
    if not rp.is_file():
        raise FileNotFoundError(f"{build_dir} has no report.json -- point at the folder `pcbsmith build` wrote")
    rep = json.loads(rp.read_text(encoding="utf-8"))
    name = rep.get("name") or build_dir.name
    out = rep.get("outputs") or {}
    pf = Preflight(name)

    # the board as it is now: the one that was built (and reviewed)?
    review = rep.get("review") or {}
    files = [build_dir / out[k] for k in ("kicad_pcb", "kicad_sch") if out.get(k)]
    now = board_fingerprints(files) if all(f.is_file() for f in files) and files else set()
    if not now or not out.get("kicad_pcb") or not out.get("kicad_sch"):
        pf.add("stop", "Design files", "the PCB and schematic are both required for production review")
    elif review.get("fingerprint") and review["fingerprint"] not in now:
        pf.add("stop", "Board changed since the build",
               f"run `pcbsmith fab {build_dir}` so the fab files and the review match it")
    so = verify(build_dir)
    if so.ok:
        rec = so.record
        pf.add("go", "Signed off", f"by {rec.get('signed_by', '?')} on {rec.get('signed_at', '?')}")
    else:
        pf.add("stop", "Not signed off", (so.problems[0] if so.problems else "") +
               f" -- tick the review, then `pcbsmith signoff {build_dir} --by NAME`")

    drc, erc, routing = rep.get("drc") or {}, rep.get("erc") or {}, rep.get("routing") or {}
    for title, result, counts in (("DRC", drc, ("errors", "unconnected")),
                                  ("Routing", routing, ("unrouted",)),
                                  ("ERC", erc, ("errors",))):
        if any(type(result.get(k)) is not int for k in counts):
            pf.add("stop", title, "incomplete result -- rerun the full build before ordering")
        elif result.get("ok", True) is not True or any(result[k] for k in counts):
            pf.add("stop", title, "failed check -- " + ", ".join(f"{k}: {result[k]}" for k in counts))
        elif result.get("warnings"):
            pf.add("check", title, f"{result['warnings']} warning(s) to read")
        elif title != "Routing":
            pf.add("go", f"{title} clean")
    if rep.get("ok") is False and pf.ok:
        pf.add("stop", "Build", "the build failed -- inspect report.json")

    missing = [k for k in ("gerbers_zip", "bom") if not (out.get(k) and (build_dir / out[k]).is_file())]
    fab = (rep.get("board") or {}).get("fab", "jlcpcb")
    if FABS.get(fab, FABS["jlcpcb"]).assembly and not (out.get("cpl") and (build_dir / out["cpl"]).is_file()):
        missing.append("cpl")
    if missing:
        pf.add("stop", "Fab files", f"missing {', '.join(missing)} -- build again")
    else:
        pf.add("go", "Fab files", ", ".join(out[k] for k in ("gerbers_zip", "bom", "cpl") if out.get(k)))

    scope = rep.get("scope") or {}
    if scope.get("fit") and scope["fit"] != "standard":
        pf.add("check", "Scope", scope.get("summary", scope["fit"]))

    design = None
    spec = (rep.get("tool") or {}).get("spec")
    if not spec or not Path(spec).is_file():
        pf.add("check", "Spec not found", (f"{spec} is not there" if spec else "the build did not record its spec") +
               " -- parts in stock, packages, the version pin and two-sided assembly are not checked")
    else:
        try:
            from .spec import load_design
            design = load_design(spec)
        except Exception as e:  # noqa: BLE001 -- the spec may have moved on; say so and go on
            pf.add("check", "Spec", f"{spec} no longer loads ({str(e)[:100]})")
    if design is not None:
        from .spec import load_spec_dict
        data, _ = load_spec_dict(spec)
        if data.get("pcbsmith") is None:
            pf.add("check", "Version not pinned", f"add `pcbsmith: \"{_minor(rep)}\"` to {Path(spec).name} so a later "
                                                  f"pcbsmith cannot re-route this board")
        else:
            pf.add("go", "Version pinned", f"pcbsmith: {data['pcbsmith']}")

    if fab == "jlcpcb" and design is not None:
        from .fab import TWO_SIDED_NOTE, assembly_lines, bottom_assembly
        if under := bottom_assembly(design):
            pf.add("check", "Two-sided assembly", f"{', '.join(under)} {TWO_SIDED_NOTE}")
        if live:
            from .lcsc import check_stock
            lines = [(ln.lcsc, ln.refs, ln.value, ln.footprint) for ln in assembly_lines(design)[0]]
            try:
                res = check_stock(lines, quantity=quantity)
            except Exception as e:  # noqa: BLE001 -- offline
                pf.add("check", "Stock", f"could not reach JLCPCB ({str(e)[:80]})")
            else:
                if res["problems"]:
                    pf.add("stop", "Parts", "; ".join(res["problems"][:4]) +
                           (f" (+{len(res['problems']) - 4} more)" if len(res["problems"]) > 4 else ""))
                else:
                    pf.add("go", f"Parts in stock for {quantity} boards",
                           f"~${res['parts_cost_usd']:.2f} parts, {res['extended_parts']} extended type(s); "
                           f"packages match the footprints")
                for s in res.get("suggestions", [])[:3]:
                    pf.add("check", "Cheaper part", s)
        else:
            pf.add("check", "Stock", f"not checked (offline) -- run `pcbsmith stock {spec} -q {quantity}`")
    return pf


def _minor(rep: dict) -> str:
    v = str((rep.get("tool") or {}).get("pcbsmith", "0.0"))
    return ".".join(v.split(".")[:2])
