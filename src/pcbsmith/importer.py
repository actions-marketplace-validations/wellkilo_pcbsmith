"""Turn a KiCad schematic into a pcbsmith spec: `pcbsmith import board.kicad_sch`.

KiCad exports the netlist (kicad-cli, local or Docker); every component becomes a part with its
symbol, footprint, value and LCSC number, every net a list of REF.PAD. Decoupling capacitors get a
`near:` hint to the chip pin they serve and connectors are flagged for an `edge:` -- the rest is
placement and routing, which is what pcbsmith adds to a schematic drawn by hand.
"""

from __future__ import annotations

import re
from pathlib import Path

from .sexpr import find, find_all, parse

__all__ = ["netlist_to_spec", "import_schematic", "spec_yaml"]

_GROUND = re.compile(r"^(GND|AGND|DGND|PGND|GNDA|GNDD|VSS|0V|GROUND)$", re.IGNORECASE)


def _val(node, key, default=""):
    n = find(node, key) if node else None
    return str(n[1]) if n is not None and len(n) > 1 else default


def _net_name(raw: str, nodes: list[tuple[str, str]]) -> str:
    """KiCad's "/SDA" -> "SDA", "Net-(R1-Pad2)" / "unconnected-(...)" -> "N_R1_2"."""
    name = raw.rsplit("/", 1)[-1] if raw.startswith("/") else raw
    if not name or name.startswith(("Net-(", "unconnected-(")) or not re.fullmatch(r"[A-Za-z0-9_+.~-]+", name):
        ref, pin = nodes[0]
        name = f"N_{ref}_{pin}"
    return name


def netlist_to_spec(text: str, name: str = "board") -> tuple[dict, list[str]]:
    """KiCad s-expression netlist -> (spec dict, notes for the user)."""
    tree = parse(text)
    notes: list[str] = []
    parts: dict[str, dict] = {}
    kinds: dict[str, str] = {}
    curated = _curated_by_footprint()
    for comp in find_all(find(tree, "components") or [], "comp"):
        ref = _val(comp, "ref")
        if not ref or ref.startswith("#"):
            continue
        lib = find(comp, "libsource")
        symbol = f"{_val(lib, 'lib')}:{_val(lib, 'part')}" if lib else ""
        footprint = _val(comp, "footprint")
        entry: dict = {}
        if symbol and ":" in symbol and not symbol.startswith(":"):
            entry["symbol"] = symbol
        if footprint:
            entry["footprint"] = footprint
        else:
            notes.append(f"{ref}: no footprint assigned in the schematic -- add one (footprint: Lib:Name)")
        value = _val(comp, "value")
        if value and value not in ("~",):
            entry["value"] = value
        fields = {_val(f, "name"): (str(f[2]) if len(f) > 2 else "") for f in find_all(find(comp, "fields") or [], "field")}
        lcsc = next((v for k, v in fields.items() if k.upper() in ("LCSC", "LCSC PART", "LCSC#", "JLCPCB") and v), "")
        if re.fullmatch(r"C\d+", lcsc.strip()):
            entry["lcsc"] = lcsc.strip()
        if fields.get("DNP") or _val(comp, "dnp") == "yes":
            entry["dnp"] = True
        if not footprint and entry.get("lcsc"):
            # no KiCad footprint, but an LCSC number: pcbsmith imports footprint and pins from LCSC
            entry = {"lcsc": entry["lcsc"], **({"dnp": True} if entry.get("dnp") else {})}
            notes[:] = [n for n in notes if not n.startswith(f"{ref}: no footprint")]
        norm = value.replace(" ", "").lower()
        key = next((k for k in curated.get(footprint, []) if (entry.get("lcsc") == k[1] if entry.get("lcsc") else
                                                             norm == (k[2] or "").replace(" ", "").lower())), None)
        if key:
            # a part pcbsmith knows (same footprint and LCSC number, or same value): its connector
            # orientation, LCSC number and 3-D model come along
            entry = {"part": key[0], **({"dnp": True} if entry.get("dnp") else {})}
        parts[ref] = entry
        kinds[ref] = re.sub(r"\d+$", "", ref).upper()
    nets: dict[str, list[str]] = {}
    for net in find_all(find(tree, "nets") or [], "net"):
        if _val(net, "name").startswith("unconnected-("):
            continue
        nodes = [(_val(n, "ref"), _val(n, "pin")) for n in find_all(net, "node")]
        nodes = [(r, p) for r, p in nodes if r in parts]
        if len({r for r, _ in nodes}) < 2 and not (nodes and kinds.get(nodes[0][0]) in ("J", "P", "CN", "TP")):
            continue                          # a pin connected to nothing else
        nm = _net_name(_val(net, "name"), nodes)
        while nm in nets:
            nm += "_"
        nets[nm] = [f"{r}.{p}" for r, p in nodes]
    _hints(parts, nets, kinds, notes)
    spec = {"name": name, "description": f"imported from {name}.kicad_sch", "parts": parts, "nets": nets}
    return spec, notes


def _curated_by_footprint() -> dict[str, list[tuple[str, str | None, str | None]]]:
    """footprint id -> [(curated key, LCSC, value)] for curated parts with one fixed footprint (not
    passives); the importer picks the one whose LCSC number (or value) matches."""
    from .parts import PartLibrary
    out: dict[str, list[tuple[str, str | None, str | None]]] = {}
    for key, e in PartLibrary().entries.items():
        fp = e.get("footprint")
        if fp and e.get("kind") not in ("resistor", "capacitor", "led", "mechanical"):
            out.setdefault(fp, []).append((key, e.get("lcsc"), str(e.get("value", ""))))
    return out


def _hints(parts: dict, nets: dict, kinds: dict, notes: list[str]) -> None:
    """near: for capacitors between a chip's supply pin and ground; edge: suggestions for connectors."""
    taken: set[str] = set()
    for ref, entry in parts.items():
        if kinds[ref] != "C":
            continue
        mine = [n for n, pins in nets.items() if any(p.split(".")[0] == ref for p in pins)]
        if len(mine) != 2 or not any(_GROUND.match(n) for n in mine):
            continue
        supply = next(n for n in mine if not _GROUND.match(n))
        chip_pins = [p for p in nets[supply] if kinds.get(p.split(".")[0]) in ("U", "IC") and p not in taken]
        if not chip_pins:
            chip_pins = [p for p in nets[supply] if kinds.get(p.split(".")[0]) in ("U", "IC")]
        if chip_pins:
            entry["near"] = chip_pins[0]
            taken.add(chip_pins[0])
    connectors = [r for r in parts if kinds[r] in ("J", "P", "CN", "USB")]
    if connectors:
        notes.append(f"connectors {', '.join(connectors)}: add `edge: left|right|top|bottom` so they face outwards")


def spec_yaml(spec: dict, notes: list[str], source: str) -> str:
    import yaml
    head = [f"# imported by `pcbsmith import` from {source}", "#",
            "# Next: add `edge:` to connectors, check the `near:` hints on decoupling capacitors, set",
            "# board.size if you want a fixed size, then `pcbsmith check` and `pcbsmith build`."]
    head += [f"# - {n}" for n in notes]
    body = yaml.safe_dump({k: spec[k] for k in ("name", "description")}, sort_keys=False, allow_unicode=True)
    lines = ["", "parts:"]
    for ref, e in spec["parts"].items():
        inner = ", ".join(f"{k}: {_yaml_scalar(v)}" for k, v in e.items())
        lines.append(f"  {ref}: {{{inner}}}")
    lines += ["", "nets:"]
    for n, pins in spec["nets"].items():
        lines.append(f"  {_yaml_scalar(n)}: [{', '.join(pins)}]")
    return "\n".join(head) + "\n" + body + "\n".join(lines) + "\n"


def _yaml_scalar(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    s = str(v)
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.+~-]*", s) and s.lower() not in ("yes", "no", "on", "off", "true",
                                                                              "false", "null"):
        return s
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def import_schematic(sch: Path, out: Path | None = None) -> tuple[Path, list[str]]:
    """Export the netlist of ``sch`` with kicad-cli and write a spec next to it (or to ``out``)."""
    import tempfile

    from .kicad import KiCadCli
    sch = Path(sch).resolve()
    cli = KiCadCli.detect()
    with tempfile.TemporaryDirectory(dir=sch.parent) as tmp:
        net = Path(tmp) / "netlist.net"
        cli.run(["sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(net), str(sch)], sch.parent,
                timeout=300)
        text = net.read_text(encoding="utf-8")
    spec, notes = netlist_to_spec(text, re.sub(r"[^A-Za-z0-9_.-]+", "-", sch.stem))
    out = Path(out) if out else sch.with_suffix(".yaml")
    out.write_text(spec_yaml(spec, notes, sch.name), encoding="utf-8")
    return out, notes
