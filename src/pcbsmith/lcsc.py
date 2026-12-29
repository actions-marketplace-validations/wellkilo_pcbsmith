"""Live part lookups against the public JLCPCB / LCSC part search endpoints."""

from __future__ import annotations

import json
import re
import urllib.request

__all__ = ["lookup", "search_jlc"]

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
        })
    return out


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


def check_stock(lines: list[tuple[str, list[str], str]], quantity: int = 5) -> dict:
    """Live JLCPCB availability for (lcsc, refs, value) lines; ``quantity`` = boards to assemble."""
    import concurrent.futures as cf

    def one(line):
        code, refs, value = line
        try:
            hits = [h for h in search_jlc(code, 5) if h["lcsc"] == code]
            return line, (hits[0] if hits else None), None
        except Exception as e:  # network
            return line, None, str(e)[:120]

    rows, problems = [], []
    with cf.ThreadPoolExecutor(4) as ex:
        results = list(ex.map(one, lines))
    for (code, refs, value), hit, err in results:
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
            if stock < need:
                row["status"] = "OUT OF STOCK" if stock == 0 else "LOW STOCK"
                problems.append(f"{code} ({value}, {', '.join(refs)}): only {stock} in stock, need {need}")
            else:
                row["status"] = "ok"
        rows.append(row)
    extended = sum(1 for r in rows if r.get("jlc_library") == "extended")
    return {"ok": not problems, "lines": rows, "problems": problems, "extended_parts": extended,
            "extended_fee_estimate_usd": round(extended * 3.0, 2),
            "note": "JLCPCB charges a one-time loading fee per extended part type (about $3); basic parts are free."}
