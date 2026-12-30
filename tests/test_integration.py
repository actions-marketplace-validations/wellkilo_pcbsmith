"""End-to-end build through kicad-cli and Freerouting (skipped when they are unavailable)."""

import io
import json
import zipfile

import pytest

from pcbsmith.case import write_case
from pcbsmith.mcp_server import serve
from pcbsmith.pipeline import BuildOptions, build

from .conftest import tiny_spec


@pytest.mark.kicad
def test_build_tiny_board(kicad_lib, have_backend, tmp_out):
    rep = build(tiny_spec(), BuildOptions(out_dir=tmp_out, render_quality="basic", case=True))
    assert rep.ok, rep.to_json()
    assert rep.routing["unrouted"] == 0 and rep.drc["errors"] == 0 and rep.drc["unconnected"] == 0
    names = zipfile.ZipFile(tmp_out / rep.outputs["gerbers_zip"]).namelist()
    assert any(n.endswith(".gtl") for n in names) and any(n.endswith(".drl") for n in names)
    bom = (tmp_out / rep.outputs["bom"]).read_text().splitlines()
    assert bom[0] == "Comment,Designator,Footprint,LCSC Part #" and any("C21190" in ln for ln in bom)
    assert (tmp_out / rep.outputs["render_top"]).stat().st_size > 10_000
    assert (tmp_out / rep.outputs["assembly_pdf"]).read_bytes()[:5] == b"%PDF-"
    assert json.loads((tmp_out / "report.json").read_text())["ok"] is True
    case = write_case(tmp_out)                              # the enclosure, from KiCad's GLB of the board
    assert case["openings"] == [] and case["lid_slots"] == ["J1"] and case["lid_holes"] == ["D1"]
    assert rep.outputs["case_scad"] == "tiny-case.scad"
    assert "module lid()" in (tmp_out / "tiny-case.scad").read_text(encoding="utf-8")
    assert not list(tmp_out.glob("*.glb"))


def test_mcp_protocol(kicad_lib):
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "pcbsmith_check", "arguments": {"spec": "parts:\n  R1: {part: resistor, value: 1k}\n"
                                                                    "  D1: {part: led}\nnets:\n  A: [R1.2, D1.A]\n"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "nope"},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "pcbsmith_example", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
         "params": {"name": "pcbsmith_example", "arguments": {"name": "usb-c-led"}}},
    ]
    out = io.StringIO()
    serve(io.StringIO("\n".join(json.dumps(r) for r in reqs) + "\n"), out)
    replies = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [r["id"] for r in replies] == [1, 2, 3, 4, 5, 6]
    assert replies[0]["result"]["serverInfo"]["name"] == "pcbsmith"
    assert {t["name"] for t in replies[1]["result"]["tools"]} >= {"pcbsmith_build", "pcbsmith_check"}
    payload = json.loads(replies[2]["result"]["content"][0]["text"])
    assert payload["ok"] is True and payload["parts"] == 2
    assert replies[3]["error"]["code"] == -32601
    assert "macropad-32u4" in json.loads(replies[4]["result"]["content"][0]["text"])["examples"]
    assert replies[5]["result"]["content"][0]["text"].startswith("# USB-C powered")
