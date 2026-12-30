"""Board houses pcbsmith designs for: `board: {fab: jlcpcb | pcbway | oshpark | aisler}`.

Each profile holds the *standard-service* limits (no extra charge) of that fab, a little rounded
up: they set the router's narrowest track, the default via, the minimum hole and annular ring
pcbsmith enlarges library pads to, the rules KiCad's DRC checks, the solder mask and finish of the
renders, the BOM/CPL format and the ordering steps in the report. Capabilities change: check the
fab's page (``sources``) before ordering anything at the edge of them.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

__all__ = ["Fab", "FABS", "get_fab"]


@dataclass(frozen=True)
class Fab:
    key: str
    name: str
    url: str
    min_track: float               # mm, narrowest track (also the neck-down floor at fine-pitch pads)
    min_clearance: float           # copper to copper
    min_via_drill: float
    min_via_diameter: float
    min_via_ring: float            # via annular ring
    min_pth_drill: float           # plated component holes (smaller library drills are enlarged)
    min_pth_ring: float            # annular ring of plated component holes
    edge_clearance: float          # copper to board edge
    hole_to_hole: float
    hole_clearance: float          # copper to a hole of another net / a non-plated hole
    min_text_height: float
    min_text_thickness: float
    max_layers: int
    hdi: bool                      # blind / buried / laser vias as pcbsmith writes them
    colors: tuple[str, ...]        # solder mask colours offered (pcbsmith's names)
    default_color: str
    finish: str | None             # KiCad copper_finish; None: HASL on 2 layers, ENIG on more
    assembly: bool                 # assembly service that takes a BOM + placement file
    order: tuple[str, ...]         # ordering steps for the report ({zip}, {bom}, {cpl}, {layers}, {color})
    sources: tuple[str, ...] = ()


_ALL_COLORS = ("green", "black", "blue", "red", "purple", "yellow", "white")

FABS: dict[str, Fab] = {
    "jlcpcb": Fab(
        key="jlcpcb", name="JLCPCB", url="https://jlcpcb.com",
        min_track=0.127, min_clearance=0.127, min_via_drill=0.3, min_via_diameter=0.5, min_via_ring=0.1,
        min_pth_drill=0.3, min_pth_ring=0.13, edge_clearance=0.3, hole_to_hole=0.5, hole_clearance=0.25,
        min_text_height=0.6, min_text_thickness=0.08, max_layers=6, hdi=True,
        colors=_ALL_COLORS, default_color="green", finish=None, assembly=True,
        order=("Upload `{zip}` at https://jlcpcb.com ({layers} layers, 1.6 mm{stackup}, {color} solder mask).",
               "For assembly enable *PCB Assembly*, then upload `{bom}` and `{cpl}`."),
        sources=("https://jlcpcb.com/capabilities/pcb-capabilities",)),
    "pcbway": Fab(
        key="pcbway", name="PCBWay", url="https://www.pcbway.com",
        # 4/4 mil is possible at extra cost; 6/6 mil and 0.3 mm holes are the standard price
        min_track=0.15, min_clearance=0.15, min_via_drill=0.3, min_via_diameter=0.6, min_via_ring=0.15,
        min_pth_drill=0.3, min_pth_ring=0.15, edge_clearance=0.3, hole_to_hole=0.41, hole_clearance=0.25,
        min_text_height=0.8, min_text_thickness=0.15, max_layers=6, hdi=False,
        colors=_ALL_COLORS, default_color="green", finish=None, assembly=True,
        order=("Upload `{zip}` at https://www.pcbway.com/orderonline.aspx ({layers} layers, 1.6 mm, "
               "{color} solder mask; 6/6 mil track/spacing and 0.3 mm min hole keep the standard price).",
               "For assembly order *PCB Assembly* and upload `{bom}` (BOM) and `{cpl}` (centroid file)."),
        sources=("https://www.pcbway.com/capabilities.html",)),
    "oshpark": Fab(
        key="oshpark", name="OSH Park", url="https://oshpark.com",
        min_track=0.1524, min_clearance=0.1524, min_via_drill=0.254, min_via_diameter=0.508, min_via_ring=0.127,
        min_pth_drill=0.254, min_pth_ring=0.127, edge_clearance=0.381, hole_to_hole=0.127, hole_clearance=0.25,
        min_text_height=0.6, min_text_thickness=0.127, max_layers=4, hdi=False,
        colors=("purple", "black"), default_color="purple", finish="ENIG", assembly=False,
        order=("Upload `{zip}` (or the .kicad_pcb itself) at https://oshpark.com — purple solder mask and "
               "ENIG come standard ({layers} layers; \"After Dark\" for black).",
               "OSH Park makes bare boards: `{bom}` lists the parts to buy and solder."),
        sources=("https://docs.oshpark.com/design-tools/kicad/kicad-design-rules/",
                 "https://docs.oshpark.com/services/")),
    "aisler": Fab(
        key="aisler", name="AISLER", url="https://aisler.net",
        # "Simple" 2-layer, 1.6 mm, 35 um, lead-free HASL
        min_track=0.2, min_clearance=0.15, min_via_drill=0.3, min_via_diameter=0.7, min_via_ring=0.2,
        min_pth_drill=0.5, min_pth_ring=0.3, edge_clearance=0.3, hole_to_hole=0.3, hole_clearance=0.25,
        min_text_height=0.8, min_text_thickness=0.15, max_layers=4, hdi=False,
        colors=("green",), default_color="green", finish="HAL lead-free", assembly=True,
        order=("Upload the KiCad project (`.kicad_pcb`) or `{zip}` at https://aisler.net ({layers} layers, "
               "green solder mask).",
               "For assembly upload `{bom}` and `{cpl}` with the board."),
        sources=("https://community.aisler.net/t/2-layer-1-6-mm-35-m-hasl-design-rules/3735",
                 "https://community.aisler.net/t/4-layer-35-m-enig-design-rules/3733")),
}

# multilayer services have finer limits
_MULTILAYER = {
    "jlcpcb": dict(min_via_drill=0.2, min_via_diameter=0.45),
    "oshpark": dict(min_track=0.127, min_clearance=0.127, min_via_diameter=0.4572, min_via_ring=0.1016,
                    min_pth_ring=0.1016),
    "aisler": dict(min_track=0.125, min_clearance=0.125, min_via_drill=0.25, min_via_diameter=0.45,
                   min_via_ring=0.1, min_pth_drill=0.25, min_pth_ring=0.1, finish="ENIG"),
}


def get_fab(key: str = "jlcpcb", layers: int = 2) -> Fab:
    """The profile for ``key`` (already validated), with its multilayer limits on 4/6 layers."""
    fab = FABS[key]
    if layers > 2 and key in _MULTILAYER:
        fab = replace(fab, **_MULTILAYER[key])
    return fab
