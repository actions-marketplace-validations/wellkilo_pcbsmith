"""Freerouting integration: locate (or download) the CLI and autoroute a DSN file.

The Freerouting CLI bundles its own runtime, so no Java install is needed.
Telemetry is switched off and Freerouting's user data goes to a private
directory under the pcbsmith cache.
"""

from __future__ import annotations

import hashlib
import io
import os
import platform
import re
import shutil
import stat
import subprocess
import tarfile
import threading
import time
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from .kicadlib import cache_dir

__all__ = ["Freerouting", "RouterNotFound", "RouteRun", "FREEROUTING_VERSION", "parse_unrouted"]

FREEROUTING_VERSION = "2.6.0"
_BASE = f"https://github.com/freerouting/freerouting/releases/download/v{FREEROUTING_VERSION}"


class RouterNotFound(RuntimeError):
    pass


@dataclass
class RouteRun:
    ok: bool
    seconds: float
    unrouted: int | None
    log_tail: list[str] = field(default_factory=list)


def _asset_name() -> str:
    sysname = platform.system().lower()
    machine = platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "x64"
    if sysname == "linux":
        return f"freerouting-cli-{FREEROUTING_VERSION}-linux-{arch}.tar.gz"
    if sysname == "darwin":
        return f"freerouting-cli-{FREEROUTING_VERSION}-macos-{arch}.tar.gz"
    if sysname == "windows":
        return f"freerouting-cli-{FREEROUTING_VERSION}-windows-x64.zip"
    raise RouterNotFound(f"no Freerouting CLI build for {sysname}/{machine}")


def _download(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "pcbsmith"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


_UNROUTED = re.compile(r"\((\d+) unrouted and (\d+) violations\)")


def parse_unrouted(log: str) -> int | None:
    """Final unrouted count from a Freerouting log: the last "(N unrouted and M violations)"."""
    hits = re.findall(r"\((\d+) unrouted and (\d+) violations\)", log)
    return int(hits[-1][0]) if hits else None


def _kill_tree(proc: subprocess.Popen) -> None:
    """Stop the router and anything it started (on Windows a launcher may leave its JVM running,
    holding the output pipe open)."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False)
    proc.kill()


class Freerouting:
    def __init__(self, exe: str | os.PathLike):
        self.exe = Path(exe)

    def describe(self) -> str:
        """Version and a hash of the executable, for the build record."""
        try:
            h = hashlib.sha256(self.exe.read_bytes()).hexdigest()[:16]
        except OSError:
            h = "?"
        return f"freerouting {FREEROUTING_VERSION} ({self.exe.name}, sha256 {h})"

    @classmethod
    def locate(cls, download: bool = True) -> Freerouting:
        env = os.environ.get("PCBSMITH_FREEROUTING")
        if env:
            if Path(env).is_file():
                return cls(env)
            raise RouterNotFound(f"PCBSMITH_FREEROUTING points to a missing file: {env}")
        for name in ("freerouting-cli", "freerouting"):
            p = shutil.which(name)
            if p:
                return cls(p)
        target_dir = cache_dir() / "freerouting" / FREEROUTING_VERSION
        exe = target_dir / ("freerouting-cli.exe" if platform.system() == "Windows" else "freerouting-cli")
        if exe.is_file():
            return cls(exe)
        if not download:
            raise RouterNotFound("Freerouting CLI not found; run `pcbsmith setup` to download it")
        return cls(cls.install(target_dir))

    @staticmethod
    def install(target_dir: Path) -> Path:
        asset = _asset_name()
        sums = _download(f"{_BASE}/freerouting-cli-{FREEROUTING_VERSION}-checksums.txt").decode()
        expected = None
        for line in sums.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[-1].lstrip("*") == asset:
                expected = parts[0].lower()
        if not expected:
            raise RouterNotFound(f"no checksum published for {asset}")
        blob = _download(f"{_BASE}/{asset}")
        actual = hashlib.sha256(blob).hexdigest()
        if actual != expected:
            raise RouterNotFound(f"checksum mismatch for {asset}: expected {expected}, got {actual}")
        target_dir.mkdir(parents=True, exist_ok=True)
        if asset.endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(blob)) as z:
                z.extractall(target_dir)
        else:
            with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as t:
                for m in t.getmembers():
                    if m.name.startswith("/") or ".." in Path(m.name).parts:
                        raise RouterNotFound(f"unsafe path in archive: {m.name}")
                t.extractall(target_dir)
        exe = next((p for p in target_dir.rglob("freerouting-cli*") if p.is_file() and p.suffix in ("", ".exe")), None)
        if exe is None:
            raise RouterNotFound("Freerouting archive did not contain freerouting-cli")
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return exe

    def route(self, dsn: Path, ses: Path, passes: int = 100, threads: int | None = None,
              timeout: int = 900, optimize: bool = True, patience: float | None = None) -> RouteRun:
        """Run Freerouting on ``dsn``, writing ``ses``.

        ``patience``: give up once that many seconds have passed without ever reaching 0 unrouted
        connections and without progress in the last third of that time (Freerouting 2.6 keeps
        trying alternative strategies for many minutes on a board that is simply too tight; a
        caller that can enlarge the board would rather do that)."""
        dsn, ses = Path(dsn).resolve(), Path(ses).resolve()
        if ses.exists():
            ses.unlink()
        user_dir = cache_dir() / "freerouting-userdata"
        user_dir.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        env.update({
            "FREEROUTING__USAGE_AND_DIAGNOSTIC_DATA__DISABLE_ANALYTICS": "true",
            "FREEROUTING__USAGE_AND_DIAGNOSTIC_DATA__ALLOW_TELEMETRY": "false",
            "FREEROUTING__PROFILE__ALLOW_TELEMETRY": "false",
            "FREEROUTING__LOGGING__FILE__ENABLED": "false",
            "FREEROUTING__GUI__ENABLED": "false",
            "FREEROUTING__API_SERVER__ENABLED": "false",
            "FREEROUTING__USER_DATA_PATH": str(user_dir),
        })
        threads = threads or max(1, min(8, (os.cpu_count() or 2) - 1))
        cmd = [str(self.exe), "-de", str(dsn), "-do", str(ses),
               f"--router.autorouter.max_passes={passes}", f"--router.max_threads={threads}",
               "--gui.enabled=false", "--usage_and_diagnostic_data.disable_analytics=true"]
        if not optimize:
            cmd.append("--router.optimizer.enabled=false")
        t0 = time.time()
        proc = subprocess.Popen(cmd, cwd=str(dsn.parent), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace", env=env)
        lines: list[str] = []
        state = {"best": None, "complete": False, "improved": t0}

        def reader():
            for line in proc.stdout:            # type: ignore[union-attr]
                lines.append(line.rstrip("\n"))
                m = _UNROUTED.search(line)
                if m:
                    n = int(m.group(1))
                    if state["best"] is None or n < state["best"]:
                        state["best"], state["improved"] = n, time.time()
                    state["complete"] = state["complete"] or n == 0

        th = threading.Thread(target=reader, daemon=True)
        th.start()
        why = None
        while proc.poll() is None:
            el = time.time() - t0
            if el > timeout:
                why = f"timed out after {timeout}s"
            elif (patience and el > patience and not state["complete"]
                  and time.time() - state["improved"] > patience / 3):     # ...and no recent progress
                why = f"gave up after {round(el)}s with {state['best']} connection(s) still unrouted"
            if why:
                _kill_tree(proc)
                break
            time.sleep(0.5)
        proc.wait()
        th.join(timeout=5)
        out = "\n".join(lines)
        if why:
            return RouteRun(ok=False, seconds=round(time.time() - t0, 2), unrouted=state["best"],
                            log_tail=lines[-20:] + [why])
        lines = out.splitlines()
        # Freerouting reports progress as "(N unrouted and M violations)"; the last one is the final state.
        # (Lines also contain "started with K unrouted nets", which must not be mistaken for the result.)
        unrouted = parse_unrouted(out)
        ok = ses.is_file() and ses.stat().st_size > 0
        return RouteRun(ok=ok, seconds=round(time.time() - t0, 2), unrouted=unrouted, log_tail=lines[-25:])
