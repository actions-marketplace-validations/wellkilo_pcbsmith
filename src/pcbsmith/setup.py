"""Environment checks (`pcbsmith doctor`) and one-shot setup (`pcbsmith setup`)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from .kicad import DEFAULT_IMAGE, KiCadCli, KiCadNotFound, _docker_info
from .kicadlib import cache_dir, find_kicad_share
from .router import Freerouting, RouterNotFound

__all__ = ["doctor", "setup", "extract_libraries"]


def doctor() -> dict[str, dict]:
    out: dict[str, dict] = {}
    out["python"] = {"ok": sys.version_info >= (3, 10), "detail": sys.version.split()[0]}
    share = find_kicad_share()
    out["kicad libraries"] = {"ok": share is not None, "detail": str(share) if share else "not found",
                              "fix": "pcbsmith setup  (or install KiCad 9/10)"}
    try:
        cli = KiCadCli.detect()
        out["kicad-cli"] = {"ok": True, "detail": cli.describe()}
    except KiCadNotFound as e:
        out["kicad-cli"] = {"ok": False, "detail": str(e), "fix": "install KiCad 10 or Docker"}
    try:
        fr = Freerouting.locate(download=False)
        out["freerouting"] = {"ok": True, "detail": str(fr.exe)}
    except RouterNotFound as e:
        out["freerouting"] = {"ok": False, "detail": str(e), "fix": "pcbsmith setup"}
    exe, rootless = _docker_info()
    out["docker"] = {"ok": True, "detail": (f"{exe} ({'rootless' if rootless else 'rootful'})" if exe else
                                            "not installed (only needed when KiCad is not installed)")}
    scad = shutil.which("openscad")
    out["openscad"] = {"ok": True, "detail": scad or (f"its Docker image ({'pulled on first use' if exe else 'needs Docker'})"
                                                      f" -- only for `pcbsmith case --stl`")}
    return out


def extract_libraries(image: str = DEFAULT_IMAGE, log: Callable[[str], None] = print) -> Path:
    exe, rootless = _docker_info()
    if not exe:
        raise RuntimeError("Docker/Podman not found; install KiCad or Docker first")
    tag = image.rsplit(":", 1)[-1].replace("-full", "")
    dest = cache_dir() / "kicad" / tag
    if (dest / "footprints").is_dir() and (dest / "symbols").is_dir():
        return dest
    dest.mkdir(parents=True, exist_ok=True)
    log(f"extracting KiCad footprints and symbols from {image} (first run pulls ~1.5 GB)")
    user = "0:0" if rootless else (f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else "0:0")
    cmd = [exe, "run", "--rm", "--user", user, "-v", f"{dest.resolve()}:/out", image, "sh", "-c",
           "cp -r /usr/share/kicad/footprints /usr/share/kicad/symbols /out/"]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"library extraction failed: {proc.stderr[-1000:]}")
    return dest


def setup(log: Callable[[str], None] = print) -> dict[str, str]:
    info: dict[str, str] = {}
    share = find_kicad_share()
    if share is None:
        share = extract_libraries(os.environ.get("PCBSMITH_KICAD_IMAGE", DEFAULT_IMAGE), log=log)
    info["kicad libraries"] = str(share)
    try:
        cli = KiCadCli.detect()
        if cli.mode == "docker":
            log(f"checking {cli.image}")
            subprocess.run([cli.exe, "pull", "-q", cli.image], capture_output=True, text=True)
        info["kicad-cli"] = cli.describe()
    except KiCadNotFound as e:
        info["kicad-cli"] = f"missing: {e}"
    log("ensuring Freerouting CLI")
    try:
        info["freerouting"] = str(Freerouting.locate(download=True).exe)
    except Exception as e:  # keep going: everything else is still useful
        info["freerouting"] = f"missing ({type(e).__name__}: {e}); retry `pcbsmith setup` with network access"
    log("indexing KiCad symbols for search")
    from .kicadlib import KiCadLibrary
    info["symbols indexed"] = str(len(KiCadLibrary(share).symbol_index()))
    return info
