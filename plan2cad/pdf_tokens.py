"""A quick reader for the drawing commands of a PDF page.

pdfminer reads them letter by letter, which takes a minute on a coloured plan with
150,000 shapes. This reads the same commands with one pattern. Whatever it does not know
for certain (pictures inside the commands, damaged text) it leaves to pdfminer.
"""

import re

from pdfminer.psparser import LIT

_TOKEN = re.compile(
    rb"[\x00\t\n\x0c\r ]+"
    rb"|(?P<real>[+-]?(?:\d+\.\d*|\.\d+)(?=[\x00\t\n\x0c\r \[\]()<>/%A-Za-z]|$))"
    rb"|(?P<whole>[+-]?\d+(?=[\x00\t\n\x0c\r \[\]()<>/%A-Za-z]|$))"
    rb"|(?P<word>[A-Za-z'\"][A-Za-z0-9'\"*]*)"
    rb"|/(?P<name>[^\x00\t\n\x0c\r \[\]()<>{}/%#]*)(?=[\x00\t\n\x0c\r \[\]()<>/%]|$)"
    rb"|\((?P<text>(?:[^()\\\r]|\\[^\r])*)\)"
    rb"|<(?P<hex>[0-9A-Fa-f\s]*)>"
    rb"|(?P<mark><<|>>|\[|\])"
    rb"|%[^\r\n]*"
)

_ESCAPE = re.compile(rb"\\([0-7]{1,3}|[^\r])", re.S)
_LETTERS = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f", b"\n": b""}


def _escaped(found) -> bytes:
    """The letter meant by a backslash; before any other letter it means nothing."""
    code = found[1]
    if code.isdigit() and code < b"8":
        return bytes([int(code, 8) & 255])
    return _LETTERS.get(code, code)


class Word(str):
    """A drawing command, as opposed to its values."""

    __slots__ = ()


def _pairs(values: list) -> dict | None:
    if len(values) % 2:
        return None
    return {key.name: value for key, value in zip(values[::2], values[1::2])}


def tokens(data: bytes) -> list | None:
    """Every value and command in order, or None when pdfminer has to read this page."""
    out: list = []
    open_: list[tuple[bytes, list]] = []
    at, end, match = 0, len(data), _TOKEN.match
    known: dict[bytes, Word] = {}
    names: dict[bytes, object] = {}
    while at < end:
        found = match(data, at)
        if not found:
            return None
        at = found.end()
        kind = found.lastgroup
        if kind is None:
            continue
        raw = found[kind]
        if kind == "real":
            out.append(float(raw))
        elif kind == "whole":
            out.append(int(raw))
        elif kind == "word":
            word = known.get(raw)
            if word is None:
                word = known[raw] = Word(raw.decode("ascii"))
            if word in ("BI", "ID", "true", "false", "null") or open_:
                return None
            out.append(word)
        elif kind == "name":
            name = names.get(raw)
            if name is None:
                try:
                    name = names[raw] = LIT(raw.decode("utf-8"))
                except UnicodeDecodeError:
                    return None
            out.append(name)
        elif kind == "text":
            out.append(_ESCAPE.sub(_escaped, raw) if b"\\" in raw else raw)
        elif kind == "hex":
            digits = b"".join(raw.split())
            out.append(bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode("ascii")))
        elif raw in (b"[", b"<<"):
            open_.append((raw, out))
            out = []
        else:
            if not open_ or open_[-1][0] != (b"[" if raw == b"]" else b"<<"):
                return None
            inside, (_, out) = out, open_.pop()
            if raw == b">>":
                try:
                    inside = _pairs(inside)
                except AttributeError:
                    inside = None
                if inside is None:
                    return None
            out.append(inside)
    return None if open_ else out
