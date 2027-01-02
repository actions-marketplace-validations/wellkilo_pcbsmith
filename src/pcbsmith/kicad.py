"""Run ``kicad-cli`` locally or through the official KiCad Docker image.

Resolution order:
  1. ``PCBSMITH_KICAD_CLI`` (path to a kicad-cli binary)
  2. ``kicad-cli`` on PATH or in a standard install location
  3. Docker / Podman with ``PCBSMITH_KICAD_IMAGE`` (default ``kicad/kicad:10.0.9-full``)
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

__all__ = ["KiCadCli", "KiCadNotFound", "DrcReport", "DrcItem", "DEFAULT_IMAGE"]

DEFAULT_IMAGE = "kicad/kicad:10.0.9-full"
_STD_CLI = [
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli",
    r"C:\Program Files\KiCad\10.0\bin\kicad-cli.exe",
    r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe",
    "/usr/bin/kicad-cli", "/usr/local/bin/kicad-cli",
]


class KiCadNotFound(RuntimeError):
    pass


@dataclass
class DrcItem:
    type: str
    severity: str
    description: str
    items: list[dict] = field(default_factory=list)

    def short(self) -> str:
        where = "; ".join(i.get("description", "") for i in self.items[:2])
        return f"[{self.severity}] {self.type}: {self.description}" + (f" ({where})" if where else "")


@dataclass
class DrcReport:
    violations: list[DrcItem]
    unconnected: list[DrcItem]
    raw: dict

    @property
    def errors(self) -> list[DrcItem]:
        return [v for v in self.violations if v.severity == "error"]

    @property
    def warnings(self) -> list[DrcItem]:
        return [v for v in self.violations if v.severity == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors and not self.unconnected

    def summary(self) -> dict:
        by_type: dict[str, int] = {}
        for v in self.violations:
            by_type[f"{v.severity}:{v.type}"] = by_type.get(f"{v.severity}:{v.type}", 0) + 1
        return {"errors": len(self.errors), "warnings": len(self.warnings), "unconnected": len(self.unconnected),
                "by_type": by_type}


def _parse_drc(data: dict) -> DrcReport:
    def items(lst):
        out = []
        for v in lst or []:
            out.append(DrcItem(type=v.get("type", ""), severity=v.get("severity", ""),
                               description=v.get("description", ""), items=v.get("items", [])))
        return out
    if not isinstance(data.get("violations"), list) or not isinstance(data.get("unconnected_items"), list):
        raise RuntimeError("incomplete KiCad DRC report")
    return DrcReport(violations=items(data["violations"]) + items(data.get("schematic_parity")),
                     unconnected=items(data["unconnected_items"]), raw=data)


@lru_cache(maxsize=1)
def _docker_info() -> tuple[str | None, bool]:
    for exe in ("docker", "podman"):
        path = shutil.which(exe)
        if not path:
            continue
        try:
            out = subprocess.run([path, "info", "--format", "{{json .SecurityOptions}}"], capture_output=True,
                                 text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if out.returncode == 0:
            rootless = "rootless" in out.stdout or exe == "podman"
            return path, rootless
    return None, False


class KiCadCli:
    def __init__(self, mode: str, exe: str, image: str | None = None, rootless: bool = False):
        self.mode = mode          # "local" | "docker"
        self.exe = exe
        self.image = image
        self.rootless = rootless
        self._version: str | None = None

    # ------------------------------------------------------------------ discovery
    @classmethod
    def detect(cls, prefer: str | None = None) -> KiCadCli:
        prefer = prefer or os.environ.get("PCBSMITH_KICAD_MODE")
        if prefer != "docker":
            env = os.environ.get("PCBSMITH_KICAD_CLI")
            cands = [env] if env else []
            on_path = shutil.which("kicad-cli")
            if on_path:
                cands.append(on_path)
            cands += _STD_CLI
            for c in cands:
                if c and Path(c).is_file() and os.access(c, os.X_OK):
                    cli = cls("local", c)
                    try:
                        major = cli.major()
                    except Exception:
                        continue
                    if major >= 9:
                        return cli
        if prefer != "local":
            exe, rootless = _docker_info()
            if exe:
                return cls("docker", exe, os.environ.get("PCBSMITH_KICAD_IMAGE", DEFAULT_IMAGE), rootless)
        raise KiCadNotFound(
            "kicad-cli (KiCad 9 or 10) not found. Install KiCad from https://www.kicad.org/download/ "
            "or install Docker so pcbsmith can use the official KiCad image.")

    def describe(self) -> str:
        return f"kicad-cli {self.version()} ({self.mode}{': ' + self.image if self.image else ''})"

    def image_digest(self) -> str | None:
        """The Docker image's content digest (repo@sha256:...): pins KiCad exactly, unlike a tag."""
        if self.mode != "docker" or not self.image:
            return None
        try:
            out = subprocess.run([self.exe, "image", "inspect", "--format", "{{index .RepoDigests 0}}", self.image],
                                 capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return (out.stdout.strip() or None) if out.returncode == 0 else None

    # ------------------------------------------------------------------ running
    def _cmd(self, args: list[str], workdir: Path, windows: bool | None = None) -> list[str]:
        if self.mode == "local":
            return [self.exe] + args
        workdir = workdir.resolve()
        user = "0:0" if self.rootless else f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else "0:0"
        inside = str(workdir)
        if os.name == "nt" if windows is None else windows:
            # a Windows path (C:\...) is no path inside the Linux container: mount the folder at /work
            # and rewrite the arguments that point into it
            host, inside = str(workdir), "/work"
            args = [inside + a[len(host):].replace("\\", "/") if isinstance(a, str) and a.lower().startswith(host.lower())
                    else a for a in args]
        return [self.exe, "run", "--rm", "-i", "--network", "none", "--user", user, "-e", "HOME=/tmp",
                "-v", f"{workdir}:{inside}", "-w", inside, self.image, "kicad-cli"] + args

    # options that older kicad-cli builds (e.g. KiCad 9.0.x) may not know; dropped and retried if rejected
    OPTIONAL_FLAGS = ("--check-zones", "--refill-zones", "--save-board", "--schematic-parity",
                      "--subtract-soldermask", "--exclude-drawing-sheet")

    def run(self, args: list[str], workdir: str | Path, timeout: int = 600, check: bool = True) -> subprocess.CompletedProcess:
        workdir = Path(workdir)
        cmd = self._cmd(args, workdir)
        proc = subprocess.run(cmd, cwd=str(workdir), capture_output=True, text=True, timeout=timeout)
        if proc.returncode != 0:
            err = (proc.stderr or "") + (proc.stdout or "")
            bad = [f for f in self.OPTIONAL_FLAGS if f in args and f in err and
                   re.search(r"(unknown|unrecognized|invalid) (argument|option)", err, re.I)]
            if bad:
                args = [a for a in args if a not in bad]
                proc = subprocess.run(self._cmd(args, workdir), cwd=str(workdir), capture_output=True, text=True,
                                      timeout=timeout)
        if check and proc.returncode != 0:
            raise RuntimeError(f"kicad-cli {' '.join(args[:3])} failed ({proc.returncode}):\n"
                               f"{(proc.stderr or proc.stdout)[-2000:]}")
        return proc

    def version(self) -> str:
        if self._version is None:
            if self.mode == "docker":
                m = re.search(r":(\d+\.\d+(\.\d+)?)", self.image or "")
                if m and not os.environ.get("PCBSMITH_KICAD_PROBE"):
                    self._version = m.group(1)
                    return self._version
            proc = self.run(["version"], Path.cwd(), timeout=300)
            self._version = proc.stdout.strip().splitlines()[-1].strip()
        return self._version

    def major(self) -> int:
        try:
            return int(self.version().split(".")[0])
        except ValueError:
            return 10

    # ------------------------------------------------------------------ commands
    def no_connect_nets(self, sch: Path) -> dict[tuple[str, str], str]:
        """Use KiCad's own escaped pad names. Only isolated, explicitly NC pins qualify."""
        from tempfile import TemporaryDirectory

        from .sexpr import find, find_all, parse, value
        sch = Path(sch).resolve()
        with TemporaryDirectory(dir=sch.parent) as tmp:
            out = Path(tmp) / "pins.net"
            self.run(["sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(out), str(sch)],
                     sch.parent)
            tree = parse(out.read_text(encoding="utf-8"))
        result = {}
        for net in find_all(find(tree, "nets") or [], "net"):
            name = str(value(net, "name", ""))
            pins = find_all(net, "node")
            if len(pins) != 1 or not name.startswith("unconnected-("):
                continue
            pin = pins[0]
            if "no_connect" in str(value(pin, "pintype", "")).split("+"):
                result[str(value(pin, "ref")), str(value(pin, "pin"))] = name
        return result

    def erc(self, sch: Path) -> DrcReport:
        sch = Path(sch).resolve()
        out = sch.with_name(sch.stem + "-erc.json")
        out.unlink(missing_ok=True)  # never accept a previous run's report
        self.run(["sch", "erc", "--format", "json", "--severity-all", "--units", "mm", "-o", str(out), str(sch)],
                 sch.parent)
        if not out.is_file():
            raise RuntimeError("kicad-cli did not produce an ERC report")
        data = json.loads(out.read_text(encoding="utf-8"))
        items = []
        if not data.get("sheets") or any(not isinstance(s.get("violations"), list) for s in data["sheets"]):
            raise RuntimeError("incomplete KiCad ERC report")
        for sheet in data["sheets"]:
            for v in sheet.get("violations", []):
                items.append(DrcItem(type=v.get("type", ""), severity=v.get("severity", ""),
                                     description=v.get("description", ""), items=v.get("items", [])))
        return DrcReport(violations=items, unconnected=[], raw=data)

    def sch_export(self, sch: Path, out: Path, fmt: str = "pdf") -> Path:
        sch = Path(sch).resolve()
        out = out.resolve()
        args = ["sch", "export", fmt, "-o", str(out if fmt == "pdf" else out.parent), str(sch)]
        self.run(args, sch.parent)
        return out

    def drc(self, board: Path, refill_zones: bool = True, save_board: bool = False,
            schematic_parity: bool = False) -> DrcReport:
        board = Path(board).resolve()
        out = board.with_name(board.stem + "-drc.json")
        args = ["pcb", "drc", "--format", "json", "--severity-all", "--units", "mm", "-o", str(out)]
        if schematic_parity:
            args.append("--schematic-parity")
        if refill_zones:
            args.append("--refill-zones")
            if save_board:
                args.append("--save-board")
        args.append(str(board))
        out.unlink(missing_ok=True)
        self.run(args, board.parent)
        if not out.is_file():
            raise RuntimeError("kicad-cli did not produce a DRC report")
        return _parse_drc(json.loads(out.read_text(encoding="utf-8")))

    def gerbers(self, board: Path, outdir: Path, copper: list[str] | None = None,
                extra_layers: list[str] | None = None) -> list[Path]:
        board = Path(board).resolve()
        outdir.mkdir(parents=True, exist_ok=True)
        layer_list = list(copper or ["F.Cu", "B.Cu"]) + [
            "F.Paste", "B.Paste", "F.SilkS", "B.SilkS", "F.Mask", "B.Mask", "Edge.Cuts",
        ]
        for extra in (extra_layers or []):
            if extra not in layer_list:
                layer_list.append(extra)
        layers = ",".join(layer_list)
        self.run(["pcb", "export", "gerbers", "--output", str(outdir) + os.sep, "--layers", layers,
                  "--subtract-soldermask", "--use-drill-file-origin", "--check-zones", str(board)], board.parent)
        self.run(["pcb", "export", "drill", "--output", str(outdir) + os.sep, "--format", "excellon",
                  "--drill-origin", "plot", "--excellon-units", "mm", "--excellon-zeros-format", "decimal",
                  "--excellon-oval-format", "alternate", "--excellon-separate-th",
                  str(board)], board.parent)
        return sorted(p for p in outdir.iterdir() if p.is_file())

    def render(self, board: Path, out_png: Path, side: str = "top", width: int = 1600, height: int = 1200,
               quality: str = "high", rotate: str | None = None, zoom: float | None = None,
               background: str = "opaque") -> Path:
        board = Path(board).resolve()
        out_png = out_png.resolve()
        args = ["pcb", "render", "-o", str(out_png), "--side", side, "-w", str(width), "-h", str(height),
                "--quality", quality, "--background", background]
        if self.major() >= 10:
            args.append("--use-board-stackup-colors")       # the solder mask colour pcbsmith writes
        if rotate:
            args += ["--rotate", rotate]
        if zoom:
            args += ["--zoom", str(zoom)]
        args.append(str(board))
        self.run(args, board.parent, timeout=900)
        return out_png

    def assembly_pdf(self, board: Path, out_pdf: Path, bottom: bool = False) -> Path:
        """Assembly drawing: outline, silkscreen and fabrication layers (pads sketched, references) of
        one side, scaled to the page -- for soldering the hand-placed parts and checking orientation."""
        board = Path(board).resolve()
        out_pdf = out_pdf.resolve()
        side = "B" if bottom else "F"
        args = ["pcb", "export", "pdf", "--mode-single", "-o", str(out_pdf),
                "-l", f"{side}.Fab,{side}.SilkS,Edge.Cuts", "--sketch-pads-on-fab-layers", "--black-and-white",
                "--scale", "0"]
        if bottom:
            args.append("--mirror")
        self.run(args + [str(board)], board.parent)
        return out_pdf

    def svg(self, board: Path, out_svg: Path, layers: str = "F.Cu,B.Cu,F.SilkS,Edge.Cuts") -> Path:
        board = Path(board).resolve()
        out_svg = out_svg.resolve()
        self.run(["pcb", "export", "svg", "-o", str(out_svg), "--layers", layers, "--mode-single",
                  "--fit-page-to-board", "--exclude-drawing-sheet", str(board)], board.parent)
        return out_svg

    def glb(self, board: Path, out_glb: Path) -> Path:
        """Binary glTF of the assembled board (copper, mask, silkscreen, 3-D models) for web viewers."""
        board = Path(board).resolve()
        out_glb = out_glb.resolve()
        self.run(["pcb", "export", "glb", "-o", str(out_glb), "--force", "--subst-models", "--include-tracks",
                  "--include-pads", "--include-zones", "--include-silkscreen", "--include-soldermask",
                  "--grid-origin", str(board)], board.parent, timeout=900)
        return out_glb

    def step(self, board: Path, out_step: Path) -> tuple[Path, list[str]]:
        """STEP of the assembled board (VRML models replaced by the STEP files next to them). KiCad
        writes the file even when some models cannot go in (and exits non-zero): returns the path and
        those complaints."""
        board = Path(board).resolve()
        out_step = out_step.resolve()
        out_step.unlink(missing_ok=True)
        proc = self.run(["pcb", "export", "step", "-o", str(out_step), "--subst-models", "--force",
                         "--no-dnp", str(board)], board.parent, timeout=900, check=False)
        if not out_step.is_file():
            raise RuntimeError(f"kicad-cli pcb export step failed ({proc.returncode}):\n"
                               f"{(proc.stderr or proc.stdout)[-1500:]}")
        problems = [ln.strip() for ln in (proc.stderr + proc.stdout).splitlines()
                    if ln.strip() and re.search(r"(cannot|could not|failed|error)", ln, re.I)]
        return out_step, list(dict.fromkeys(problems))
