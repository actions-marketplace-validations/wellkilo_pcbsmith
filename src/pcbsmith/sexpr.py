"""Minimal S-expression reader/writer for KiCad and Specctra (DSN/SES) files.

Atoms are plain ``str``. Quoted strings are ``QStr`` (a ``str`` subclass), so
round-tripping keeps the symbol/string distinction that KiCad's parser relies on:
``(pad "1" smd rect)`` must keep ``smd`` and ``rect`` as bare symbols.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Union

__all__ = ["QStr", "SExpr", "parse", "parse_many", "dumps", "find", "find_all", "value", "fmt_num"]


class QStr(str):
    """A string that is written back with double quotes."""

    __slots__ = ()


SExpr = Union[str, list]


def _tokenize(text: str, quote_char: str = '"') -> Iterator[str | QStr]:
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n":
            i += 1
        elif c == "(" or c == ")":
            yield c
            i += 1
        elif c == quote_char:
            i += 1
            buf = []
            while i < n:
                c = text[i]
                if c == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    buf.append({"n": "\n", "t": "\t", "r": "\r"}.get(nxt, nxt))
                    i += 2
                    continue
                if c == quote_char:
                    i += 1
                    break
                buf.append(c)
                i += 1
            else:
                raise ValueError("unterminated quoted string")
            yield QStr("".join(buf))
        else:
            j = i
            while j < n and text[j] not in " \t\r\n()" and text[j] != quote_char:
                j += 1
            yield text[i:j]
            i = j


def parse_many(text: str, quote_char: str = '"') -> list[SExpr]:
    """Parse every top-level expression in ``text``."""
    stack: list[list] = [[]]
    for tok in _tokenize(text, quote_char):
        if tok == "(" and not isinstance(tok, QStr):
            stack.append([])
        elif tok == ")" and not isinstance(tok, QStr):
            if len(stack) == 1:
                raise ValueError("unbalanced ')'")
            done = stack.pop()
            stack[-1].append(done)
        else:
            stack[-1].append(tok)
    if len(stack) != 1:
        raise ValueError("unbalanced '(' (missing %d closing parens)" % (len(stack) - 1))
    return stack[0]


def parse(text: str, quote_char: str = '"') -> list:
    """Parse a document that contains exactly one top-level list."""
    exprs = [e for e in parse_many(text, quote_char) if isinstance(e, list)]
    if len(exprs) != 1:
        raise ValueError("expected exactly one top-level expression, got %d" % len(exprs))
    return exprs[0]


def fmt_num(x: float, digits: int = 6) -> str:
    """Format a number the way KiCad does: no exponent, no trailing zeros."""
    if isinstance(x, bool):
        raise TypeError("bool is not a number")
    if isinstance(x, int):
        return str(x)
    s = f"{x:.{digits}f}".rstrip("0").rstrip(".")
    if s in ("-0", ""):
        s = "0"
    return s


def _atom(a, quote_char: str) -> str:
    if isinstance(a, QStr):
        esc = a.replace("\\", "\\\\").replace(quote_char, "\\" + quote_char).replace("\n", "\\n")
        return quote_char + esc + quote_char
    if isinstance(a, bool):
        return "yes" if a else "no"
    if isinstance(a, (int, float)):
        return fmt_num(a)
    s = str(a)
    if s == "" or any(c in s for c in " \t\r\n()" + quote_char):
        return _atom(QStr(s), quote_char)
    return s


def dumps(expr: SExpr, indent: str = "\t", quote_char: str = '"', _level: int = 0) -> str:
    """Serialize; lists that contain sub-lists are broken over several lines."""
    if not isinstance(expr, list):
        return _atom(expr, quote_char)
    if not expr:
        return "()"
    has_children = any(isinstance(e, list) for e in expr)
    if not has_children:
        return "(" + " ".join(_atom(e, quote_char) for e in expr) + ")"
    pad = indent * (_level + 1)
    head: list[str] = []
    rest: list[str] = []
    seen_list = False
    for e in expr:
        if isinstance(e, list):
            seen_list = True
            # keep short coordinate-like children such as (at 1 2) on the head line
            rest.append(pad + dumps(e, indent, quote_char, _level + 1))
        elif not seen_list:
            head.append(_atom(e, quote_char))
        else:
            rest.append(pad + _atom(e, quote_char))
    return "(" + " ".join(head) + "\n" + "\n".join(rest) + "\n" + indent * _level + ")"


def find(expr: list, key: str):
    """First child list whose head is ``key`` (or None)."""
    for e in expr:
        if isinstance(e, list) and e and e[0] == key:
            return e
    return None


def find_all(expr: list, key: str) -> list[list]:
    return [e for e in expr if isinstance(e, list) and e and e[0] == key]


def value(expr: list, key: str, default=None):
    """``(key v)`` -> v for the first matching child."""
    node = find(expr, key)
    if node is None or len(node) < 2:
        return default
    return node[1]
