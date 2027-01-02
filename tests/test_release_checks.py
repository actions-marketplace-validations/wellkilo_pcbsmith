"""Exercise release decisions with isolated fixtures, without a KiCad installation."""

import json
from unittest.mock import Mock

import pytest

from pcbsmith.checklist import board_fingerprint
from pcbsmith.kicad import DrcItem, DrcReport, KiCadCli
from pcbsmith.pipeline import BuildOptions, build
from pcbsmith.preflight import preflight
from pcbsmith.signoff import sign, verify


@pytest.fixture
def approved(tmp_path):
    outputs = {"kicad_pcb": "board.kicad_pcb", "kicad_sch": "board.kicad_sch",
               "gerbers_zip": "gerbers.zip", "bom": "bom.csv", "cpl": "cpl.csv", "step": "board.step"}
    for k, name in outputs.items():
        (tmp_path / name).write_bytes(f"({k})".encode())
    fp = board_fingerprint([tmp_path / outputs[k] for k in ("kicad_pcb", "kicad_sch")])
    report = {"name": "board", "outputs": outputs, "review": {"fingerprint": fp},
              "drc": {"errors": 0, "unconnected": 0}, "erc": {"errors": 0}, "routing": {"unrouted": 0}}
    (tmp_path / "report.json").write_text(json.dumps(report))
    (tmp_path / "board-review.md").write_text(f"Board fingerprint: `{fp}`\n- [x] **Fixture** <!-- id:a -->\n")
    assert sign(tmp_path, "Test fixture").ok
    assert verify(tmp_path).ok and preflight(tmp_path, live=False).ok
    return report


@pytest.mark.parametrize("key", ["gerbers_zip", "bom", "cpl", "step"])
def test_export_changed_or_missing(approved, tmp_path, key):
    path = tmp_path / approved["outputs"][key]
    path.write_bytes(b"changed")
    result = verify(tmp_path)
    assert not result.ok and path.name in result.problems[0]
    assert not preflight(tmp_path, live=False).ok
    path.unlink()
    assert not verify(tmp_path).ok and not sign(tmp_path, "Test fixture").ok
    assert not preflight(tmp_path, live=False).ok


def test_unsigned_export(approved, tmp_path):
    path = tmp_path / "board-signoff.json"
    rec = json.loads(path.read_text())
    del rec["files"]["bom.csv"]
    path.write_text(json.dumps(rec))
    assert not verify(tmp_path).ok
    assert not preflight(tmp_path, live=False).ok


@pytest.mark.parametrize(("stage", "result"), [
    ("drc", {}), ("drc", {"errors": 0}), ("drc", {"errors": 0, "unconnected": 1}),
    ("erc", {}), ("erc", {"errors": 1}), ("erc", {"errors": 0, "ok": False}),
    ("routing", {}), ("routing", {"unrouted": None}), ("routing", {"ok": False, "unrouted": 0}),
])
def test_incomplete_or_failed_checks(approved, tmp_path, stage, result):
    approved[stage] = result
    (tmp_path / "report.json").write_text(json.dumps(approved))
    assert not preflight(tmp_path, live=False).ok


@pytest.mark.parametrize("outcome", ["error", "unavailable", "skipped", "clean"])
def test_build_erc_gate(monkeypatch, kicad_lib, tiny, tmp_path, outcome):
    cli = Mock(major=lambda: 10, describe=lambda: "test", image_digest=lambda: None)
    cli.drc.return_value = DrcReport([], [], {})
    if outcome == "unavailable":
        cli.erc.side_effect = RuntimeError("tool stopped")
    else:
        errors = [DrcItem("test", "error", "pin conflict")] if outcome == "error" else []
        cli.erc.return_value = DrcReport(errors, [], {})
    monkeypatch.setattr(KiCadCli, "detect", lambda mode: cli)
    report = build(tiny, BuildOptions(out_dir=tmp_path, route=False, fab=False, render=False,
                                     schematic=outcome != "skipped"))
    assert report.ok == (outcome in ("clean", "skipped"))
    assert bool(report.erc.get("ok")) == (outcome == "clean")
    if not report.ok:
        assert report.erc["errors_detail"] and "requested checks passed" not in (tmp_path / "report.md").read_text()


@pytest.mark.parametrize("method", ["erc", "drc"])
def test_stale_or_empty_kicad_reports_are_rejected(method, tmp_path):
    cli = KiCadCli("local", "fake")
    report = tmp_path / f"board-{method}.json"
    report.write_text('{"sheets":[{"violations":[]}],"violations":[],"unconnected_items":[]}')
    check = getattr(cli, method)
    cli.run = Mock()
    with pytest.raises(RuntimeError, match="did not produce"):
        check(tmp_path / "board.kicad_pcb")
    cli.run.side_effect = lambda *args, **kwargs: report.write_text("{}")
    with pytest.raises(RuntimeError, match="incomplete"):
        check(tmp_path / "board.kicad_pcb")


def test_parity_error_counts_as_drc_error():
    from pcbsmith.kicad import _parse_drc
    data = {"violations": [], "unconnected_items": [], "schematic_parity": [
        {"type": "net_conflict", "severity": "error", "description": "wrong net"}]}
    result = _parse_drc(data)
    assert not result.ok and result.summary()["errors"] == 1


def test_missing_checklist_rows(approved, tmp_path):
    approved["review"]["items"] = 2
    (tmp_path / "report.json").write_text(json.dumps(approved))
    assert not sign(tmp_path, "Test fixture").ok
