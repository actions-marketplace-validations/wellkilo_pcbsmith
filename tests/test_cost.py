"""Parts-cost estimate of `pcbsmith stock` (JLCPCB price tiers, attrition, minimum quantities)."""

from pcbsmith import lcsc


def test_unit_price_tiers():
    tiers = [(1, 0.0014), (1000, 0.0011), (5000, 0.0009)]
    assert lcsc.unit_price(tiers, 20) == 0.0014
    assert lcsc.unit_price(tiers, 1000) == 0.0011
    assert lcsc.unit_price(tiers, 99999) == 0.0009
    assert lcsc.unit_price([], 5) is None


def test_check_stock_costs(monkeypatch):
    parts = {
        "C25804": {"lcsc": "C25804", "model": "10k", "jlc_library": "basic", "jlc_stock": 10**6,
                   "prices": [(1, 0.0014), (1000, 0.0011)], "assembly_min": 20, "attrition": 10},
        "C44854": {"lcsc": "C44854", "model": "ATMEGA32U4-AU", "jlc_library": "extended", "jlc_stock": 3,
                   "prices": [(1, 6.75), (10, 5.87)], "assembly_min": 0, "attrition": 0},
    }
    monkeypatch.setattr(lcsc, "search_jlc", lambda code, limit=10: [parts[code]] if code in parts else [])
    res = lcsc.check_stock([("C25804", ["R1", "R2"], "10k"), ("C44854", ["U1"], "ATmega32U4"),
                            ("C1", ["X1"], "?")], quantity=5)
    r10k, mcu, missing = res["lines"]
    assert r10k["buy"] == 20 and r10k["cost_usd"] == 0.03           # 10 needed + 10 attrition, min 20
    assert mcu["buy"] == 5 and mcu["cost_usd"] == 33.75 and mcu["status"] == "LOW STOCK"   # 3 in stock
    assert missing["status"] == "not found" and "cost_usd" not in missing
    assert res["parts_cost_usd"] == 33.78 and res["unpriced_lines"] == 1
    assert res["extended_parts"] == 1 and not res["ok"] and len(res["problems"]) == 2


def test_stand_ins(monkeypatch):
    """Out of stock or an extended passive: in-stock parts that can take its place -- the same model, or a
    chip resistor / MLCC of the same value and package rated at least as well."""
    cap = "{v}V 10uF {d} ±{t}% 0603 Multilayer Ceramic Capacitors MLCC - SMD/SMT ROHS"
    rows = [
        {"lcsc": "C1", "model": "A", "package": "0603", "jlc_library": "extended", "jlc_stock": 0,
         "description": cap.format(v=16, d="X5R", t=10)},
        {"lcsc": "C2", "model": "B", "package": "0603", "jlc_library": "basic", "jlc_stock": 10**6,
         "description": cap.format(v=10, d="X5R", t=10)},                     # lower voltage: no
        {"lcsc": "C3", "model": "C", "package": "0603", "jlc_library": "extended", "jlc_stock": 500,
         "description": cap.format(v=25, d="X7R", t=10)},                     # better: yes
        {"lcsc": "C4", "model": "D", "package": "0805", "jlc_library": "basic", "jlc_stock": 10**6,
         "description": cap.format(v=25, d="X7R", t=10)},                     # other package: no
        {"lcsc": "C5", "model": "E", "package": "0603", "jlc_library": "basic", "jlc_stock": 10**5,
         "description": cap.format(v=50, d="Y5V", t=20)},                     # Y5V, ±20 %: no
        {"lcsc": "C6", "model": "F", "package": "0603", "jlc_library": "basic", "jlc_stock": 10**5,
         "description": cap.format(v=16, d="X7R", t=10)},                     # yes, and basic first
        {"lcsc": "C7", "model": "G", "package": "0603", "jlc_library": "extended", "jlc_stock": 10**4,
         "description": cap.format(v=10, d="X5R", t=20)},
    ]
    by_code = {r["lcsc"]: r for r in rows}
    monkeypatch.setattr(lcsc, "search_jlc",
                        lambda kw, limit=10: [by_code[kw]] if kw in by_code else rows if kw == "10uF 0603" else [])
    alts = lcsc.alternatives(rows[0], need=10)
    assert [a["lcsc"] for a in alts] == ["C6", "C3"]
    res = lcsc.check_stock([("C1", ["C1", "C2"], "10uF"), ("C7", ["C9"], "10uF")], quantity=5)
    out, ext = res["lines"]
    assert out["status"] == "OUT OF STOCK" and [a["lcsc"] for a in out["alternatives"]] == ["C6", "C3"]
    assert "stand-ins: C6 (basic, 100,000 in stock)" in res["problems"][0]
    assert ext["status"] == "ok" and ext["alternatives"][0]["lcsc"] == "C2"          # 10 V like C7, ±10 %
    assert res["suggestions"] == ["C7 (10uF, C9) is an extended part: C2 (B) is a basic part with the same value and "
                                  "package, rated at least as well -- no loading fee"]
    reg = {"lcsc": "C9", "model": "AMS1117-3.3", "package": "SOT-223", "description": "LDO", "jlc_stock": 0}
    same = {**reg, "lcsc": "C10", "jlc_library": "basic", "jlc_stock": 9999}
    other = {**same, "lcsc": "C11", "package": "SOT-89"}
    monkeypatch.setattr(lcsc, "search_jlc", lambda kw, limit=10: [reg, same, other])
    assert [a["lcsc"] for a in lcsc.alternatives(reg, need=5)] == ["C10"]
