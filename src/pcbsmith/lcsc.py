"""Live part lookups against the public JLCPCB / LCSC part search endpoints."""

from __future__ import annotations

import json
import re
import urllib.request

__all__ = ["alternatives", "check_stock", "lookup", "package_mismatch", "search_jlc", "unit_price"]

_JLC = "https://jlcpcb.com/api/overseas-pcb-order/v1/shoppingCart/smtGood/selectSmtComponentList"
_LCSC = "https://wmsc.lcsc.com/ftps/wm/product/detail?productCode={code}"
_UA = {"User-Agent": "pcbsmith (+https://github.com/wellkilo/pcbsmith)", "Accept": "application/json"}


def _post(url: str, body: dict, timeout: int = 20) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={**_UA, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _get(url: str, timeout: int = 20) -> dict:
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def search_jlc(keyword: str, limit: int = 10) -> list[dict]:
    data = _post(_JLC, {"keyword": keyword, "currentPage": 1, "pageSize": max(1, min(limit, 50))})
    rows = (((data.get("data") or {}).get("componentPageInfo") or {}).get("list")) or []
    out = []
    for x in rows[:limit]:
        out.append({
            "lcsc": x.get("componentCode"), "model": x.get("componentModelEn"),
            "package": x.get("componentSpecificationEn"),
            "jlc_library": {"base": "basic", "expand": "extended"}.get(x.get("componentLibraryType"),
                                                                     x.get("componentLibraryType")),
            "jlc_stock": x.get("stockCount"), "description": (x.get("describe") or "").strip(),
            "prices": [(p.get("startNumber"), p.get("productPrice")) for p in x.get("componentPrices") or []
                       if p.get("productPrice") is not None],
            "assembly_min": x.get("leastPatchNumber") or 0, "attrition": x.get("lossNumber") or 0,
        })
    return out


def unit_price(prices: list[tuple[int, float]], qty: int) -> float | None:
    """Price per piece at ``qty`` from JLCPCB's tiers [(from quantity, USD), ...]."""
    tiers = sorted((int(n or 1), float(p)) for n, p in prices)
    best = None
    for start, price in tiers:
        if qty >= start:
            best = price
    return best if best is not None else (tiers[0][1] if tiers else None)


def lookup(code: str) -> dict:
    code = code.strip().upper()
    if not re.fullmatch(r"C\d+", code):
        raise ValueError(f"LCSC part numbers look like C25804, got {code!r}")
    info: dict = {"lcsc": code}
    try:
        hits = [h for h in search_jlc(code, 5) if h["lcsc"] == code]
        if hits:
            info.update(hits[0])
    except Exception as e:  # network / API changes
        info["jlc_error"] = str(e)[:200]
    try:
        r = (_get(_LCSC.format(code=code)).get("result")) or {}
        if r:
            info.setdefault("model", r.get("productModel"))
            info.setdefault("package", r.get("encapStandard"))
            info["manufacturer"] = r.get("brandNameEn")
            info["lcsc_stock"] = r.get("stockNumber")
            info.setdefault("description", r.get("productIntroEn"))
            if r.get("pdfUrl"):
                info["datasheet"] = r.get("pdfUrl")
    except Exception as e:
        info["lcsc_error"] = str(e)[:200]
    if "model" not in info or info.get("model") is None:
        raise LookupError(f"{code} not found at JLCPCB/LCSC")
    return info


_R_VALUE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?[kKmM]?)Ω")
_C_VALUE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?[pnuµ]F)\b")
_VOLTS = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)V\b")
_TOL = re.compile(r"±(\d+(?:\.\d+)?)%")
_WATTS = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)(m?)W\b")
_DIELECTRIC = re.compile(r"\b(C0G|NP0|X5R|X6S|X7R|X7S|X8R|Y5V|Z5U)\b", re.I)
# a capacitor dielectric and the ones that can stand in for it (as stable or better)
_BETTER = {"X5R": {"X5R", "X6S", "X7R", "X7S", "X8R"}, "X6S": {"X6S", "X7R", "X7S", "X8R"},
           "X7R": {"X7R", "X8R"}, "X7S": {"X7S", "X7R", "X8R"}, "Y5V": {"Y5V", "Z5U", "X5R", "X7R"},
           "Z5U": {"Z5U", "Y5V", "X5R", "X7R"}, "C0G": {"C0G", "NP0"}, "NP0": {"C0G", "NP0"}}


def _first(rx: re.Pattern, text: str):
    m = rx.search(text)
    return m.groups() if m else None


def _num(groups) -> float | None:
    if not groups:
        return None
    v = float(groups[0])
    return v / 1000 if len(groups) > 1 and groups[1] == "m" else v


def _passive(hit: dict) -> tuple[str, str] | None:
    """("resistor" | "capacitor", value as JLCPCB writes it) for a chip resistor / MLCC, else None."""
    text = (hit.get("description") or "").replace("µ", "u")
    if "Resistor" in text and (v := _first(_R_VALUE, text)):
        return "resistor", v[0]
    if ("Capacitor" in text or "MLCC" in text) and "Ceramic" in text and (v := _first(_C_VALUE, text)):
        return "capacitor", v[0]
    return None


def _stands_in(orig: dict, alt: dict) -> bool:
    """Is ``alt`` a drop-in for ``orig``: the same model in the same package, or a chip resistor / MLCC of
    the same value and package rated at least as well (voltage, tolerance, power, dielectric)?"""
    if (alt.get("package") or "").strip().lower() != (orig.get("package") or "").strip().lower():
        return False
    if (alt.get("model") or "").strip().lower() == (orig.get("model") or "").strip().lower():
        return True
    kind = _passive(orig)
    if kind is None or _passive(alt) != kind:
        return False
    a, b = (orig.get("description") or ""), (alt.get("description") or "")
    for rx, worse in ((_VOLTS, lambda o, n: n < o), (_TOL, lambda o, n: n > o), (_WATTS, lambda o, n: n < o)):
        o, n = _num(_first(rx, a)), _num(_first(rx, b))
        if o is not None and (n is None or worse(o, n)):
            return False
    if kind[0] == "capacitor" and (d := _first(_DIELECTRIC, a)):
        n = _first(_DIELECTRIC, b)
        return bool(n) and n[0].upper() in _BETTER.get(d[0].upper(), {d[0].upper()})
    return True


def alternatives(hit: dict, need: int = 1, basic_only: bool = False, limit: int = 3) -> list[dict]:
    """In-stock stand-ins for a JLCPCB part (``hit`` from search_jlc): the same model from another listing,
    or for chip resistors and MLCCs the same value and package rated at least as well -- basic parts first,
    then by stock. Suggestions for a person or an agent to confirm, not swapped automatically."""
    kind = _passive(hit)
    keyword = f"{kind[1]} {hit.get('package', '')}".strip() if kind else (hit.get("model") or "")
    if not keyword:
        return []
    try:
        rows = search_jlc(keyword, 30)
    except Exception:  # network
        return []
    out = [r for r in rows if r.get("lcsc") != hit.get("lcsc") and (r.get("jlc_stock") or 0) >= need
           and (not basic_only or r.get("jlc_library") == "basic") and _stands_in(hit, r)]
    out.sort(key=lambda r: (r.get("jlc_library") != "basic", -(r.get("jlc_stock") or 0)))
    return [{"lcsc": r["lcsc"], "model": r.get("model"), "package": r.get("package"),
             "jlc_library": r.get("jlc_library"), "jlc_stock": r.get("jlc_stock"),
             "description": (r.get("description") or "")[:120]} for r in out[:limit]]


_CHIP_CODE = re.compile(r"(?<!\d)(0201|0402|0603|0805|1206|1210|1812|2010|2512)(?!\d)")
_FAMILY = (r"SOT-?23|SOT-?25|SOT-?26|SC-?70|SC-?88|SOT-?363|SOT-?563|SOP|SOIC|TSSOP|HTSSOP|SSOP|MSOP|QSOP|ESOP|"
           r"HSOP|DIP|PDIP|QFN|VQFN|WQFN|UQFN|LQFN|DFN|WSON|VSON|SON|LQFP|TQFP|QFP|LGA|BGA|TFBGA|UFBGA|WLCSP")
_PINS = re.compile(rf"(?<![A-Z])({_FAMILY})-(\d+)", re.I)
_SIZE = re.compile(r"(\d+(?:\.\d+)?)\s*[xX×]\s*(\d+(?:\.\d+)?)")


def _pins_of(text: str) -> int | None:
    m = _PINS.search(text)
    if m:
        fam = m.group(1).upper().replace("-", "")
        n = int(m.group(2))
        if fam in ("SOT23",) and n == 23:          # "SOT-23" itself, no count
            return None
        return n
    return None


def package_mismatch(package: str | None, footprint: str) -> str | None:
    """A clear disagreement between the package LCSC lists for a part and the footprint on the board:
    chip size codes (0603 vs 0805), pin counts (SOP-16 vs SOIC-8) or body sizes (7x7 vs 8x8). None
    when they agree or there is not enough to compare -- only what is written on both sides counts."""
    if not package or not footprint:
        return None
    pkg = package.upper()
    fp = footprint.split(":")[-1].upper()
    a, b = _CHIP_CODE.findall(pkg), _CHIP_CODE.findall(fp)
    if a and b and a[0] != b[0] and not _PINS.search(pkg):
        return f"chip size {a[0]} vs {b[0]}"
    pa = _pins_of(pkg.replace("SOT-23-3L", "SOT-23-3"))
    pb = _pins_of(fp)
    if pa is None and re.match(r"SOT-?23\b(?!-)", pkg):
        pa = 3
    if pb is None and re.match(r"SOT-?23(?![-\d])", fp):
        pb = 3
    if pa and pb and pa != pb:
        return f"{pa} vs {pb} pins"
    sa, sb = _SIZE.search(pkg), _SIZE.search(fp.split("_P")[0])
    if sa and sb and _PINS.search(pkg) and _PINS.search(fp):
        da = sorted(float(v) for v in sa.groups())
        db = sorted(float(v) for v in sb.groups())
        if any(abs(x - y) > 0.25 for x, y in zip(da, db)):
            return f"body {sa.group(0)} vs {sb.group(0)} mm"
    return None


def _say_alt(alts: list[dict]) -> str:
    return ", ".join(f"{a['lcsc']} ({a['jlc_library']}, {a['jlc_stock']:,} in stock)" for a in alts)


def check_stock(lines: list[tuple[str, list[str], str]], quantity: int = 5) -> dict:
    """Live JLCPCB availability for (lcsc, refs, value) lines; ``quantity`` = boards to assemble."""
    import concurrent.futures as cf

    lines = [tuple(ln) + ("",) * (4 - len(ln)) for ln in lines]      # (lcsc, refs, value, footprint)

    def one(line):
        code, refs, value, _fp = line
        try:
            hits = [h for h in search_jlc(code, 5) if h["lcsc"] == code]
            return line, (hits[0] if hits else None), None
        except Exception as e:  # network
            return line, None, str(e)[:120]

    rows, problems, suggestions = [], [], []
    with cf.ThreadPoolExecutor(4) as ex:
        results = list(ex.map(one, lines))

    def alts(item):
        (code, refs, value, _fp), hit, err = item
        if err or hit is None:
            return []
        need = len(refs) * quantity
        if (hit.get("jlc_stock") or 0) < need:
            return alternatives(hit, need)
        if hit.get("jlc_library") == "extended" and _passive(hit):
            return alternatives(hit, need, basic_only=True, limit=1)
        return []
    with cf.ThreadPoolExecutor(4) as ex:
        stand_ins = list(ex.map(alts, results))
    for ((code, refs, value, footprint), hit, err), alt in zip(results, stand_ins):
        need = len(refs) * quantity
        row = {"lcsc": code, "refs": refs, "value": value, "needed": need}
        if err:
            row["status"] = "lookup failed"
            problems.append(f"{code}: lookup failed ({err})")
        elif hit is None:
            row["status"] = "not found"
            problems.append(f"{code} ({value}, {', '.join(refs)}): not found at JLCPCB")
        else:
            stock = hit.get("jlc_stock") or 0
            row.update({"model": hit.get("model"), "package": hit.get("package"),
                        "jlc_library": hit.get("jlc_library"), "jlc_stock": stock})
            # JLCPCB buys the parts it places: what the boards need plus attrition, at least its minimum
            buy = max(need + int(hit.get("attrition") or 0), int(hit.get("assembly_min") or 0), 1)
            price = unit_price(hit.get("prices") or [], buy)
            if price is not None:
                row.update({"buy": buy, "unit_usd": round(price, 4), "cost_usd": round(buy * price, 2)})
            if alt:
                row["alternatives"] = alt
            if (bad := package_mismatch(hit.get("package"), footprint)):
                row["package_mismatch"] = bad
                problems.append(f"{code} ({value}, {', '.join(refs)}): LCSC lists it as {hit.get('package')}, the "
                                f"footprint is {footprint.split(':')[-1]} ({bad}) -- a wrong part number or a wrong "
                                f"footprint")
            if stock < need:
                row["status"] = "OUT OF STOCK" if stock == 0 else "LOW STOCK"
                problems.append(f"{code} ({value}, {', '.join(refs)}): only {stock} in stock, need {need}"
                                + (f" -- stand-ins: {_say_alt(alt)}" if alt else ""))
            else:
                row["status"] = "ok"
                if alt:
                    suggestions.append(f"{code} ({value}, {', '.join(refs)}) is an extended part: {alt[0]['lcsc']} "
                                       f"({alt[0]['model']}) is a basic part with the same value and package, rated "
                                       f"at least as well -- no loading fee")
        rows.append(row)
    extended = sum(1 for r in rows if r.get("jlc_library") == "extended")
    priced = [r for r in rows if "cost_usd" in r]
    return {"ok": not problems, "lines": rows, "problems": problems, "suggestions": suggestions,
            "extended_parts": extended,
            "quantity": quantity, "parts_cost_usd": round(sum(r["cost_usd"] for r in priced), 2),
            "unpriced_lines": len(rows) - len(priced),
            "extended_fee_estimate_usd": round(extended * 3.0, 2),
            "note": "Parts at today's JLCPCB prices, incl. attrition and minimum quantities. JLCPCB charges a "
                    "one-time loading fee per extended part type (about $3; basic parts are free). Board, setup "
                    "and assembly fees are not included."}
