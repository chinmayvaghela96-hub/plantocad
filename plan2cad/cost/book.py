"""Rate books: what a unit of work costs, by whom that was said and when.

An official schedule of rates comes with the program, as printed: item number, page and year stay
with every rate. The rates of the office, typed or read from Excel, stand over it. A rate that
nobody gave stays empty; it is never made up.
"""

import datetime as dt
import io
import json
import math
import re
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path

from openpyxl import load_workbook

from ..model import DrawingError

HERE = Path(__file__).parent
BOOKS = {"ahmedabad-2023-24": "Ahmedabad City, building works 2023-24",
         "mahesana-2024-25": "Mahesana, buildings, roads and bridges 2024-25",
         "ahmedabad-roads-2024-25": "Ahmedabad District, roads and bridges 2024-25"}


@dataclass(frozen=True)
class Rate:
    code: str
    text: str
    unit: str
    rate: float
    source: str  # "Ahmedabad City 2023-24, page 70" or "Own rate, 26 Dec 2026"
    own: bool = False
    part: str = ""  # the chapter
    doubt: str = ""  # what is unclear in the printed book


@dataclass(frozen=True)
class Book:
    id: str
    name: str
    year: str
    city: str
    tax: str
    publisher: str
    url: str
    rates: dict[str, Rate] = field(hash=False)

    def get(self, code: str) -> Rate:
        if code not in self.rates:
            raise DrawingError(f"The rate book “{self.name}” has no item {code}. Choose another.")
        return self.rates[code]

    def find(self, words: str = "", most: int = 50) -> tuple[list[Rate], int]:
        """Items that hold every word in their number, name or chapter, and how many there are.
        Numbers stand for themselves: “115” does not find 1150."""
        words = re.sub(r"(?<=\d)\s*x\s*(?=\d)", " x ", words.lower())
        asked = [w for w in re.findall(r"\d+(?:\.\d+)?(?=mm\b|cm\b|m\b|[^\w.]|$)|\w+", words)
                 if w not in ("x", "mm", "cm", "m")][:12]
        out = []
        for r in self.rates.values():
            text = f"{r.code} {r.text} {r.part}".lower()
            if all(re.search(rf"(?<![\w.]){re.escape(w)}" + (
                    r"(?!\.?\d)" if w[-1].isdigit() and len(w) < 5 else ""), text)
                    for w in asked):
                out.append(r)
        return out[:most], len(out)

    def age(self, today: dt.date | None = None) -> int:
        """Whole years since the year of the book has ended."""
        end = int(self.year[:4]) + 1
        today = today or dt.date.today()
        return max(0, today.year - end - (today.month < 4))

    def with_own(self, own: dict[str, float], said: str = "") -> "Book":
        """Rates of the office by item number, over those of the book."""
        rates = dict(self.rates)
        for code, value in own.items():
            if code not in rates:
                raise DrawingError(f"There is no item {code} in this rate book.")
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not (
                    math.isfinite(value) and 0 <= value < 1e8):
                raise DrawingError(f"The rate of “{rates[code].text}” is no valid number.")
            rates[code] = replace(rates[code], rate=float(value), own=True,
                                  source=f"Own rate{', ' + said if said else ''}")
        return replace(self, rates=rates)


@cache
def load(name: str = "ahmedabad-2023-24") -> Book:
    if name not in BOOKS:
        raise DrawingError("There is no such rate book.")
    data = json.loads((HERE / f"{name}.json").read_text(encoding="utf-8"))
    rates = {code: Rate(code, r["text"], r["unit"], r["rate"],
                        f"{data['name']}, item {code}, page {r['page']}",
                        part=r.get("part", ""), doubt=r.get("doubt", ""))
             for code, r in data["items"].items()}
    return Book(data["id"], data["name"], data["year"], data["city"], data["tax"],
                data["publisher"], data["url"], rates)


def read_own(content: bytes, book: Book) -> tuple[dict[str, float], list[str]]:
    """Own rates from Excel: a column with the item numbers and one with the rates."""
    try:
        page = load_workbook(io.BytesIO(content), read_only=True, data_only=True).worksheets[0]
        rows = [[c for c in row] for _, row in zip(range(5000), page.iter_rows(values_only=True))]
    except Exception as exc:  # openpyxl raises many kinds for a damaged file
        raise DrawingError("This Excel file could not be read.") from exc
    head = next(((n, [str(c or "").strip().lower() for c in row]) for n, row in enumerate(rows)
                 if {"item no.", "rate"} <= {str(c or "").strip().lower() for c in row}), None)
    if head is None:
        raise DrawingError("The list needs the columns “Item no.” and “Rate”.")
    n, names = head
    code_at, rate_at = names.index("item no."), names.index("rate")
    own, notes = {}, []
    for row in rows[n + 1:]:
        code = str(row[code_at] or "").strip().upper() if len(row) > code_at else ""
        value = row[rate_at] if len(row) > rate_at else None
        if not code or value in (None, ""):
            continue
        if code not in book.rates:
            notes.append(f"Item {code} is not used by this program and was left out.")
        elif isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            notes.append(f"The rate of item {code} is no number and was left out.")
        else:
            own[code] = float(value)
    if not own:
        raise DrawingError("No rate for a known item was found in this list.")
    return own, notes
