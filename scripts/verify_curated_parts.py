"""Maintainer check: every curated LCSC number still exists at JLCPCB, with the right library type and a
package that matches its footprint.

    python scripts/verify_curated_parts.py        # exits 1 when something needs attention
"""

import sys

from pcbsmith.lcsc import check_stock
from pcbsmith.parts import PartLibrary


def curated_lines():
    lib = PartLibrary()
    for key, e in sorted(lib.entries.items()):
        if e.get("lcsc"):
            yield str(e["lcsc"]), [key], str(e.get("value", key)), e.get("jlc"), e.get("footprint", "")
        for pkg, data in (e.get("packages") or {}).items():
            for val, code in (data.get("values") or {}).items():
                jlc = data.get("jlc")
                if isinstance(code, dict):
                    jlc, code = code.get("jlc", jlc), code.get("lcsc")
                yield str(code), [f"{key} {val} {pkg}"], val, jlc, data.get("footprint", "")
        for color, c in (e.get("colors") or {}).items():
            yield str(c["lcsc"]), [f"{key} {color}"], color, c.get("jlc"), c.get("footprint", "")


def main() -> int:
    items = list(curated_lines())
    res = check_stock([(code, refs, val, fp) for code, refs, val, _, fp in items], quantity=1)
    declared = {code: jlc for code, _, _, jlc, _ in items}
    bad = list(res["problems"])
    for row in res["lines"]:
        lib = row.get("jlc_library")
        if lib and declared.get(row["lcsc"]) and lib != declared[row["lcsc"]]:
            bad.append(f"{row['lcsc']} ({', '.join(row['refs'])}): library says {declared[row['lcsc']]}, JLCPCB says {lib}")
    for b in bad:
        print("✗", b)
    print(f"checked {len(items)} curated part numbers, {len(bad)} problem(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
