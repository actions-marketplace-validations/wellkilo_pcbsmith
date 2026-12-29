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
