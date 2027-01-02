"""The probe's electrical contract and readout. Simulated readings never go into the build."""

import csv
import io
import runpy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pcbsmith.playground import run
from pcbsmith.spec import load_design

from .conftest import EXAMPLES, ROOT

record = runpy.run_path(str(ROOT / "scripts" / "read_probe.py"))["record"]


def test_probe_wiring(kicad_lib):
    import json

    path = EXAMPLES / "bme280-probe.yaml"
    design = load_design(path, kicad=kicad_lib)
    assert [design.net_of("J1", str(i)) for i in range(1, 5)] == ["3V3", "GND", "SDA", "SCL"]
    assert [design.net_of("U1", str(i)) for i in range(1, 9)] == [
        "GND", "3V3", "SDA", "SCL", "GND", "3V3", "GND", "3V3"]
    preview = json.loads(run(path.read_text(encoding="utf-8"), route=True))
    assert preview["ok"], preview
    route = preview["stats"]["routing"]
    assert route["routed"] == route["total"] > 0
    for net in ("3V3", "GND", "SDA", "SCL"):
        assert f'(gr_text "{net}"' in preview["kicad_pcb"]


def test_read_probe():
    bus, sensor, output = Mock(), Mock(), io.StringIO()
    bus.read_byte_data.return_value = 0x60
    sensor.sample.return_value = SimpleNamespace(temperature=21, humidity=42, pressure=1000)
    record(bus, sensor, output, 1)
    bus.read_byte_data.assert_called_once_with(0x76, 0xD0)
    sensor.sample.assert_called_once_with(bus, 0x76, sensor.load_calibration_params.return_value)
    assert list(csv.reader(output.getvalue().splitlines()))[1][1:] == ["0x60", "21.00", "42.00", "1000.00"]


def test_reject_wrong_sensor_and_bad_reading():
    bus, sensor = Mock(), Mock()
    bus.read_byte_data.return_value = 0x58
    with pytest.raises(ValueError, match="expected a BME280"):
        record(bus, sensor, io.StringIO(), 1)
    sensor.sample.assert_not_called()
    bus.read_byte_data.return_value = 0x60
    sensor.sample.return_value = SimpleNamespace(temperature=float("nan"), humidity=42, pressure=1000)
    with pytest.raises(ValueError, match="invalid sample"):
        record(bus, sensor, io.StringIO(), 1)


@pytest.mark.kicad
def test_probe_kicad(kicad_lib, have_backend, tmp_out):
    from pcbsmith.pipeline import BuildOptions, build
    from pcbsmith.preflight import preflight

    result = build(EXAMPLES / "bme280-probe.yaml", BuildOptions(out_dir=tmp_out, render=False, step=False))
    assert result.ok, result.to_json()
    assert result.drc["warnings"] == 0 and result.drc["unconnected"] == 0
    assert result.erc["errors"] == 0 and result.routing["unrouted"] == 0
    assert not preflight(tmp_out, live=False).ok  # no human sign-off
