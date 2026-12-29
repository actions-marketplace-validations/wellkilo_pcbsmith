import shutil
from pathlib import Path

import pytest

from pcbsmith.kicadlib import KiCadLibrary, find_kicad_share

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


@pytest.fixture(scope="session")
def kicad_lib():
    share = find_kicad_share()
    if share is None:
        pytest.skip("KiCad libraries not available (run `pcbsmith setup`)")
    return KiCadLibrary(share)


@pytest.fixture(scope="session")
def have_backend():
    from pcbsmith.kicad import KiCadCli, KiCadNotFound
    from pcbsmith.router import Freerouting, RouterNotFound
    try:
        KiCadCli.detect()
        Freerouting.locate(download=False)
    except (KiCadNotFound, RouterNotFound) as e:
        pytest.skip(f"backend not available: {e}")
    return True


def tiny_spec():
    return {
        "name": "tiny",
        "board": {"size": [20, 15]},
        "parts": {
            "R1": {"part": "resistor", "value": "1k"},
            "D1": {"part": "led", "color": "red"},
            "J1": {"part": "header", "count": 2, "edge": "left"},
        },
        "nets": {"VIN": ["J1.1", "R1.1"], "LED": ["R1.2", "D1.A"], "GND": ["D1.K", "J1.2"]},
    }


@pytest.fixture
def tiny():
    return tiny_spec()


@pytest.fixture
def tmp_out(tmp_path):
    yield tmp_path
    shutil.rmtree(tmp_path, ignore_errors=True)
