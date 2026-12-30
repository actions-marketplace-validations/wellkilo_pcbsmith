"""Small procedural 3-D models (VRML) for parts whose KiCad library model is often missing.

KiCad's packaged 3-D library (and the Docker images) ship without keyboard switches and rotary
encoders, so a macropad renders as bare footprints. These stand-ins are a few boxes and cylinders:
enough to show what the board is. Geometry is written in the footprint's frame (KiCad 3-D axes:
x right, y up = -footprint y, z up from the board), in VRML units of 2.54 mm as KiCad expects.
"""

from __future__ import annotations

import math
from pathlib import Path

__all__ = ["MODELS", "model_path", "write_models", "step_boxes"]

_UNIT = 2.54                    # KiCad reads VRML in 0.1 inch


class _Mesh:
    def __init__(self, color, specular=0.25, shininess=0.3):
        self.color, self.specular, self.shininess = color, specular, shininess
        self.verts: list[tuple[float, float, float]] = []
        self.faces: list[list[int]] = []

    def box(self, x0, y0, z0, x1, y1, z1) -> _Mesh:
        b = len(self.verts)
        self.verts += [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
                       (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
        for f in ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (3, 0, 4, 7), (1, 2, 6, 5)):
            self.faces.append([b + i for i in f])
        return self

    def cylinder(self, cx, cy, z0, z1, r, n=40) -> _Mesh:
        b = len(self.verts)
        for z in (z0, z1):
            for i in range(n):
                a = 2 * math.pi * i / n
                self.verts.append((cx + r * math.cos(a), cy + r * math.sin(a), z))
        for i in range(n):
            j = (i + 1) % n
            self.faces.append([b + i, b + j, b + n + j, b + n + i])
        self.faces.append([b + n + i for i in range(n)])              # top, counter-clockwise from +z
        self.faces.append([b + i for i in reversed(range(n))])         # bottom
        return self

    def stadium_tube(self, y0, y1, half_w, h, z0=0.0, n=14, cap_front=True) -> _Mesh:
        """A USB-C-style shell: rounded-end cross-section in the x-z plane, extruded from y0 to y1
        (y0 = the front, its face left open when cap_front is False)."""
        r = h / 2
        ring = []
        for side, a0 in ((1, -math.pi / 2), (-1, math.pi / 2)):        # right end, then left end
            cx = side * (half_w - r)
            for i in range(n + 1):
                a = a0 + math.pi * i / n
                ring.append((cx + r * math.cos(a), z0 + r + r * math.sin(a)))
        m = len(ring)
        b = len(self.verts)
        self.verts += [(x, y0, z) for x, z in ring] + [(x, y1, z) for x, z in ring]
        for i in range(m):
            j = (i + 1) % m
            self.faces.append([b + i, b + m + i, b + m + j, b + j])
        if cap_front:
            self.faces.append([b + i for i in range(m)])
        self.faces.append([b + m + i for i in reversed(range(m))])
        return self

    def vrml(self) -> str:
        pts = ", ".join(f"{x / _UNIT:.4f} {y / _UNIT:.4f} {z / _UNIT:.4f}" for x, y, z in self.verts)
        idx = ", ".join(", ".join(str(i) for i in f) + ", -1" for f in self.faces)
        r, g, b = self.color
        s = self.specular
        return (f"Shape {{\n  appearance Appearance {{ material Material {{ diffuseColor {r} {g} {b} "
                f"specularColor {s} {s} {s} shininess {self.shininess} }} }}\n"
                f"  geometry IndexedFaceSet {{ creaseAngle 0.6\n    coord Coordinate {{ point [ {pts} ] }}\n"
                f"    coordIndex [ {idx} ] }}\n}}\n")


def _mx_switch() -> list[_Mesh]:
    """Cherry MX-style switch on KiCad's SW_Cherry_MX_1.00u_PCB (origin = pin 1, centre at (-2.54, 5.08))."""
    cx, cy = -2.54, -5.08
    housing = _Mesh((0.10, 0.10, 0.11), specular=0.2)
    housing.box(cx - 7.0, cy - 7.0, 0.0, cx + 7.0, cy + 7.0, 5.0)                    # bottom housing
    housing.box(cx - 7.3, cy - 7.3, 5.0, cx + 7.3, cy + 7.3, 9.6)                    # top housing
    housing.box(cx - 6.0, cy - 6.0, 9.6, cx + 6.0, cy + 6.0, 11.4)
    stem = _Mesh((0.82, 0.10, 0.12), specular=0.35, shininess=0.5)
    stem.box(cx - 2.8, cy - 2.4, 11.4, cx + 2.8, cy + 2.4, 12.2)                     # stem base
    stem.box(cx - 2.0, cy - 0.65, 12.2, cx + 2.0, cy + 0.65, 15.0)                   # the cross
    stem.box(cx - 0.65, cy - 2.0, 12.2, cx + 0.65, cy + 2.0, 15.0)
    return [housing, stem]


def _ec11_knob() -> list[_Mesh]:
    """Alps EC11 encoder with an aluminium knob on KiCad's RotaryEncoder_Alps_EC11E-Switch_Vertical_H20mm
    (origin = pin A, shaft at (7.5, 2.5))."""
    cx, cy = 7.5, -2.5
    base = _Mesh((0.08, 0.08, 0.09)).box(cx - 6.0, cy - 6.0, 0.0, cx + 6.0, cy + 6.0, 2.6)
    frame = _Mesh((0.62, 0.64, 0.67), specular=0.6, shininess=0.6)
    frame.box(cx - 6.0, cy - 6.0, 2.6, cx + 6.0, cy + 6.0, 6.6)
    frame.cylinder(cx, cy, 6.6, 11.0, 3.5)                                            # threaded bushing
    knob = _Mesh((0.50, 0.51, 0.53), specular=0.45, shininess=0.55)
    knob.cylinder(cx, cy, 11.5, 24.0, 7.0, n=56)
    mark = _Mesh((0.06, 0.06, 0.07)).box(cx - 0.45, cy + 3.0, 24.0, cx + 0.45, cy + 6.2, 24.15)  # pointer line
    return [base, frame, knob, mark]


def _usb_c() -> list[_Mesh]:
    """USB-C receptacle shell on KiCad's USB_C_Receptacle_HRO_TYPE-C-31-M-12 (body centred on the
    origin, 8.94 x 7.3 mm, opening towards +y in footprint coordinates = -y here)."""
    shell = _Mesh((0.70, 0.71, 0.73), specular=0.6, shininess=0.6)
    shell.stadium_tube(-3.65, 3.65, 4.47, 3.26)
    mouth = _Mesh((0.03, 0.03, 0.035), specular=0.05)
    mouth.stadium_tube(-3.67, -2.2, 4.12, 2.56, z0=0.35)                    # the dark opening
    tongue = _Mesh((0.10, 0.10, 0.11)).box(-3.3, -3.4, 1.33, 3.3, -1.0, 1.93)
    return [shell, mouth, tongue]


def _tactile_5mm() -> list[_Mesh]:
    """5.1 x 5.1 mm SMD tactile switch (XKB TS-1187A) on its KiCad footprint (centred)."""
    base = _Mesh((0.06, 0.06, 0.07)).box(-2.55, -2.55, 0.0, 2.55, 2.55, 0.9)
    cover = _Mesh((0.72, 0.73, 0.75), specular=0.6, shininess=0.6).box(-2.55, -2.55, 0.9, 2.55, 2.55, 1.12)
    for sx in (-1, 1):
        for sy in (-1, 1):
            x0, x1 = sorted((sx * 2.55, sx * 3.3))
            cover.box(x0, sy * 1.88 - 0.35, 0.0, x1, sy * 1.88 + 0.35, 0.22)             # gull-wing leads
    knob = _Mesh((0.10, 0.10, 0.11)).cylinder(0.0, 0.0, 1.12, 1.5, 1.45, n=32)
    return [base, cover, knob]


MODELS = {"mx-switch": _mx_switch, "ec11-knob": _ec11_knob, "usb-c-receptacle": _usb_c,
          "tactile-5mm": _tactile_5mm}


def model_path(name: str) -> str:
    """Path a footprint uses for a pcbsmith model (written next to the board by write_models)."""
    return f"${{KIPRJMOD}}/3dmodels/pcbsmith-{name}.wrl"


def step_boxes(meshes: list[_Mesh], name: str) -> str:
    """A STEP (AP214) file with each mesh's bounding box as a faceted solid, in mm. KiCad cannot put
    VRML into a STEP export; with ``--subst-models`` it takes this file (same name, .step) instead --
    boxes are what an enclosure needs to clear."""
    ents: list[str] = []

    def add(e: str) -> int:
        ents.append(e)
        return len(ents)

    ctx_app = add("APPLICATION_CONTEXT('automotive design')")
    add(f"APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2000,#{ctx_app})")
    pctx = add(f"PRODUCT_CONTEXT('',#{ctx_app},'mechanical')")
    prod = add(f"PRODUCT('{name}','{name}','pcbsmith stand-in',(#{pctx}))")
    add(f"PRODUCT_RELATED_PRODUCT_CATEGORY('part','',(#{prod}))")
    form = add(f"PRODUCT_DEFINITION_FORMATION('','',#{prod})")
    dctx = add(f"PRODUCT_DEFINITION_CONTEXT('part definition',#{ctx_app},'design')")
    pdef = add(f"PRODUCT_DEFINITION('design','',#{form},#{dctx})")
    pds = add(f"PRODUCT_DEFINITION_SHAPE('','',#{pdef})")
    mm = add("(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.))")
    rad = add("(NAMED_UNIT(*)PLANE_ANGLE_UNIT()SI_UNIT($,.RADIAN.))")
    sr = add("(NAMED_UNIT(*)SI_UNIT($,.STERADIAN.)SOLID_ANGLE_UNIT())")
    unc = add(f"UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-05),#{mm},'distance_accuracy_value','')")
    gctx = add(f"(GEOMETRIC_REPRESENTATION_CONTEXT(3)GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#{unc}))"
               f"GLOBAL_UNIT_ASSIGNED_CONTEXT((#{mm},#{rad},#{sr}))REPRESENTATION_CONTEXT('',''))")
    o = add("CARTESIAN_POINT('',(0.,0.,0.))")
    zdir, xdir = add("DIRECTION('',(0.,0.,1.))"), add("DIRECTION('',(1.,0.,0.))")
    origin = add(f"AXIS2_PLACEMENT_3D('',#{o},#{zdir},#{xdir})")
    breps = []
    for m in meshes:
        if not m.verts:
            continue
        xs, ys, zs = zip(*m.verts)
        x0, x1, y0, y1, z0, z1 = min(xs), max(xs), min(ys), max(ys), min(zs), max(zs)
        c = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1),
             (x0, y1, z1)]
        pts = [add(f"CARTESIAN_POINT('',({x:.4f},{y:.4f},{z:.4f}))") for x, y, z in c]
        faces = []
        # (corner indices counter-clockwise seen from outside, outward normal, a reference direction)
        for idx, nrm, ref in (((0, 3, 2, 1), (0, 0, -1), (1, 0, 0)), ((4, 5, 6, 7), (0, 0, 1), (1, 0, 0)),
                              ((0, 1, 5, 4), (0, -1, 0), (1, 0, 0)), ((2, 3, 7, 6), (0, 1, 0), (1, 0, 0)),
                              ((3, 0, 4, 7), (-1, 0, 0), (0, 1, 0)), ((1, 2, 6, 5), (1, 0, 0), (0, 1, 0))):
            loop = add("POLY_LOOP('',(" + ",".join(f"#{pts[i]}" for i in idx) + "))")
            bound = add(f"FACE_OUTER_BOUND('',#{loop},.T.)")
            n = add("DIRECTION('',(" + ",".join(f"{v:.1f}" for v in nrm) + "))")
            r = add("DIRECTION('',(" + ",".join(f"{v:.1f}" for v in ref) + "))")
            ax = add(f"AXIS2_PLACEMENT_3D('',#{pts[idx[0]]},#{n},#{r})")
            plane = add(f"PLANE('',#{ax})")
            faces.append(add(f"FACE_SURFACE('',(#{bound}),#{plane},.T.)"))
        shell = add("CLOSED_SHELL('',(" + ",".join(f"#{f}" for f in faces) + "))")
        breps.append(add(f"FACETED_BREP('',#{shell})"))
    rep = add(f"FACETED_BREP_SHAPE_REPRESENTATION('{name}',(#{origin}," + ",".join(f"#{b}" for b in breps)
              + f"),#{gctx})")
    add(f"SHAPE_DEFINITION_REPRESENTATION(#{pds},#{rep})")
    data = "\n".join(f"#{i}={e};" for i, e in enumerate(ents, 1))
    return ("ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('pcbsmith stand-in model (bounding boxes)'),'2;1');\n"
            f"FILE_NAME('{name}.step','2026-01-01T00:00:00',('pcbsmith'),(''),'pcbsmith','pcbsmith','');\n"
            "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));\nENDSEC;\nDATA;\n"
            f"{data}\nENDSEC;\nEND-ISO-10303-21;\n")


def write_models(names, dest: Path) -> list[Path]:
    """Write the named models into ``dest/3dmodels`` (names of KiCad library models, "lib:...", are skipped):
    the VRML for renders and a box STEP next to it for STEP exports."""
    out = []
    for name in sorted(set(names)):
        if name not in MODELS:
            continue
        (dest / "3dmodels").mkdir(parents=True, exist_ok=True)
        path = dest / "3dmodels" / f"pcbsmith-{name}.wrl"
        meshes = MODELS[name]()
        path.write_text("#VRML V2.0 utf8\n# pcbsmith stand-in model\n" + "".join(m.vrml() for m in meshes),
                        encoding="utf-8")
        path.with_suffix(".step").write_text(step_boxes(meshes, f"pcbsmith-{name}"), encoding="utf-8")
        out.append(path)
    return out
