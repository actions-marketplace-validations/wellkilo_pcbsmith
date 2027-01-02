"""Fast unit tests for the MCP server (JSON-RPC 2.0), CLI JSON flags, and build overrides (no KiCad needed)."""

from __future__ import annotations

import io
import json

import pytest

from pcbsmith import cli, mcp_server
from pcbsmith.mcp_server import TOOLS, _spec_source, call_tool, serve
from pcbsmith.pipeline import BuildOptions, _spec_hash

MINIMAL_PCB_A = """(kicad_pcb (version 20241229) (generator "pcbsmith")
  (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
  (net 0 "")
  (net 1 "GND")
  (gr_rect (start 0 0) (end 20 15) (layer "Edge.Cuts") (stroke (width 0.1)))
  (footprint "Resistor_SMD:R_0603_1608Metric" (layer "F.Cu") (at 5 5 0)
    (property "Reference" "R1" (at 0 0 0) (layer "F.SilkS"))
    (property "Value" "10k" (at 0 0 0) (layer "F.Fab"))
    (property "LCSC" "C25804" (at 0 0 0) (layer "F.Fab"))
    (pad "1" smd rect (at -0.8 0) (size 0.8 0.95) (layers "F.Cu" "F.Mask") (net 1 "GND"))
  )
  (footprint "Resistor_SMD:R_0603_1608Metric" (layer "F.Cu") (at 15 10 0)
    (property "Reference" "R2" (at 0 0 0) (layer "F.SilkS"))
    (property "Value" "1k" (at 0 0 0) (layer "F.Fab"))
    (property "LCSC" "C21190" (at 0 0 0) (layer "F.Fab"))
    (pad "1" smd rect (at -0.8 0) (size 0.8 0.95) (layers "F.Cu" "F.Mask") (net 1 "GND"))
  )
)
"""

MINIMAL_PCB_B = MINIMAL_PCB_A.replace('(property "Value" "10k"', '(property "Value" "4.7k"').replace(
    "(at 5 5 0)", "(at 8 5 0)"
)


def _rpc(*messages) -> list[dict]:
    stdin = io.StringIO("\n".join(m if isinstance(m, str) else json.dumps(m) for m in messages) + "\n")
    stdout = io.StringIO()
    assert serve(stdin, stdout) == 0
    return [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]


def test_tool_schemas_well_formed():
    names = [t["name"] for t in TOOLS]
    assert len(names) == len(set(names)) == 17
    expected = {
        "pcbsmith_spec_reference",
        "pcbsmith_example",
        "pcbsmith_modules",
        "pcbsmith_search_parts",
        "pcbsmith_part_info",
        "pcbsmith_lcsc_lookup",
        "pcbsmith_import_part",
        "pcbsmith_import_schematic",
        "pcbsmith_check",
        "pcbsmith_build",
        "pcbsmith_stock",
        "pcbsmith_fab",
        "pcbsmith_panel",
        "pcbsmith_jig",
        "pcbsmith_preflight",
        "pcbsmith_case",
        "pcbsmith_diff",
    }
    assert set(names) == expected
    by_name = {t["name"]: t for t in TOOLS}
    for t in TOOLS:
        assert t["description"].strip()
        schema = t["inputSchema"]
        assert schema["type"] == "object"
        props = schema.get("properties", {})
        for req in schema.get("required", []):
            assert req in props, f"{t['name']}: required key {req!r} missing from properties"
    build_props = by_name["pcbsmith_build"]["inputSchema"]["properties"]
    assert {"layers", "fab", "case"} <= set(build_props)
    preflight_props = by_name["pcbsmith_preflight"]["inputSchema"]["properties"]
    assert "offline" in preflight_props


def test_jsonrpc_protocol_and_error_recovery():
    replies = _rpc(
        "not valid json",
        "123",
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "ping"},
        {"jsonrpc": "2.0", "id": 3, "method": "unknown/method"},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "no_such_tool", "arguments": {}}},
        [
            {"jsonrpc": "2.0", "id": 5, "method": "ping"},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/list"},
        ],
    )
    assert replies[0]["error"]["code"] == -32700
    assert replies[1]["error"]["code"] == -32600
    assert replies[2]["id"] == 1 and replies[2]["result"]["serverInfo"]["name"] == "pcbsmith"
    assert replies[3] == {"jsonrpc": "2.0", "id": 2, "result": {}}
    assert replies[4]["id"] == 3 and replies[4]["error"]["code"] == -32601
    assert replies[5]["id"] == 4 and replies[5]["result"]["isError"] is True
    assert isinstance(replies[6], list) and [r["id"] for r in replies[6]] == [5, 6]
    assert len(replies[6][1]["result"]["tools"]) == 17


def test_stdout_isolation_during_tool_call(monkeypatch):
    def noisy(name: str, args: dict):
        print("accidental debug output to stdout")
        return [{"type": "text", "text": "clean"}]

    monkeypatch.setattr(mcp_server, "call_tool", noisy)
    replies = _rpc({"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "pcbsmith_example"}})
    assert len(replies) == 1
    assert replies[0]["result"]["isError"] is False
    assert replies[0]["result"]["content"][0]["text"] == "clean"


def test_spec_reference_and_examples():
    ref = call_tool("pcbsmith_spec_reference", {})
    assert len(ref) == 1 and "parts:" in ref[0]["text"] and "nets:" in ref[0]["text"]

    listing = json.loads(call_tool("pcbsmith_example", {})[0]["text"])
    assert len(listing["examples"]) >= 18 and "esp32c3-weather" in listing["examples"]

    ex = call_tool("pcbsmith_example", {"name": "usb-c-led"})[0]["text"]
    assert "usb-c-16p" in ex

    missing = json.loads(call_tool("pcbsmith_example", {"name": "does-not-exist"})[0]["text"])
    assert "error" in missing


def test_spec_source_helper(tmp_path):
    p = tmp_path / "demo.yaml"
    p.write_text("name: demo\nparts: {}\nnets: {}\n", encoding="utf-8")
    assert _spec_source(str(p)) == p
    assert _spec_source("name: inline\nparts: {}\nnets: {}\n")["name"] == "inline"
    with pytest.raises(ValueError):
        _spec_source("- just\n- a list\n")


def test_tool_error_paths_and_offline_preflight_and_diff(tmp_path):
    missing_dir = str(tmp_path / "nope")
    for tool, args in (
        ("pcbsmith_preflight", {"build_dir": missing_dir, "offline": True}),
        ("pcbsmith_case", {"build_dir": missing_dir}),
        ("pcbsmith_jig", {"build_dir": missing_dir}),
        ("pcbsmith_fab", {"target": missing_dir}),
        ("pcbsmith_diff", {"old": missing_dir, "new": missing_dir}),
    ):
        payload = json.loads(call_tool(tool, args)[0]["text"])
        assert payload["ok"] is False and payload["errors"]

    # Synthetic build dir for offline preflight
    bdir = tmp_path / "demo_build"
    bdir.mkdir()
    (bdir / "demo-gerbers.zip").write_bytes(b"PK")
    (bdir / "demo-bom.csv").write_text("Comment,Designator,Footprint,LCSC Part #\n", encoding="utf-8")
    (bdir / "demo-cpl.csv").write_text("Designator,Mid X,Mid Y,Layer,Rotation\n", encoding="utf-8")
    (bdir / "report.json").write_text(json.dumps({
        "name": "demo",
        "board": {"fab": "jlcpcb"},
        "drc": {"errors": 0, "unconnected": 0},
        "erc": {"errors": 0, "warnings": 0},
        "routing": {"unrouted": 0},
        "outputs": {"gerbers_zip": "demo-gerbers.zip", "bom": "demo-bom.csv", "cpl": "demo-cpl.csv"},
    }), encoding="utf-8")
    pf = json.loads(call_tool("pcbsmith_preflight", {"build_dir": str(bdir), "offline": True})[0]["text"])
    assert pf["name"] == "demo" and pf["ok"] is False  # not signed off yet
    assert any(c["title"] == "DRC clean" and c["status"] == "go" for c in pf["checks"])
    assert any(c["title"] == "Not signed off" and c["status"] == "stop" for c in pf["checks"])

    # Diff two minimal .kicad_pcb files without KiCad
    pa, pb = tmp_path / "rev_a.kicad_pcb", tmp_path / "rev_b.kicad_pcb"
    pa.write_text(MINIMAL_PCB_A, encoding="utf-8")
    pb.write_text(MINIMAL_PCB_B, encoding="utf-8")
    diff = json.loads(call_tool("pcbsmith_diff", {"old": str(pa), "new": str(pb)})[0]["text"])
    assert diff["same"] is False and diff["changed"] and diff["moved"]


def test_load_design_board_overrides_preserve_source(kicad_lib, tmp_path):
    from pcbsmith.spec import load_design
    p = tmp_path / "mini.yaml"
    p.write_text(
        "name: mini\nboard: {layers: 2}\nparts:\n  R1: {part: resistor, value: 1k}\n  D1: {part: led}\n"
        "nets:\n  A: [R1.2, D1.A]\n",
        encoding="utf-8",
    )
    d = load_design(p, kicad=kicad_lib, board_overrides={"layers": 4, "fab": "oshpark"})
    assert d.source == p
    assert d.board.layers == 4
    assert d.board.fab == "oshpark"


def test_cli_json_on_jig_and_import_errors(tmp_path, capsys):
    rc_jig = cli.main(["jig", str(tmp_path / "missing"), "--json"])
    assert rc_jig == 2
    out_jig = json.loads(capsys.readouterr().out)
    assert out_jig["ok"] is False and out_jig["errors"]

    rc_imp = cli.main(["import", str(tmp_path / "missing.kicad_sch"), "--json"])
    assert rc_imp == 2
    out_imp = json.loads(capsys.readouterr().out)
    assert out_imp["ok"] is False and out_imp["errors"]


def test_build_options_and_spec_hash_overrides(tmp_path):
    spec = tmp_path / "b.yaml"
    spec.write_text("name: b\nboard: {layers: 2}\nparts: {}\nnets: {}\n", encoding="utf-8")
    h2 = _spec_hash(spec)
    h4 = _spec_hash(spec, {"layers": 4})
    assert h2 and h4 and h2 != h4
    opts = BuildOptions(layers=4, board_fab="oshpark", case=True)
    assert opts.layers == 4 and opts.board_fab == "oshpark" and opts.case is True


def test_plugin_version_and_docs_match_mcp_tools():
    from pcbsmith import __version__

    from .conftest import ROOT

    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert plugin["version"] == __version__
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    readme_zh = (ROOT / "README.zh-CN.md").read_text(encoding="utf-8")
    skill = (ROOT / "skills" / "pcbsmith" / "SKILL.md").read_text(encoding="utf-8")
    for tool in TOOLS:
        name = tool["name"]
        assert name in readme, f"{name} missing from README.md"
        assert name in readme_zh, f"{name} missing from README.zh-CN.md"
        assert name in skill, f"{name} missing from skills/pcbsmith/SKILL.md"
