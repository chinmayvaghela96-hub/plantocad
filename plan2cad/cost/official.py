"""Reads an official schedule of rates of the Gujarat pattern from its PDF.

Every item there is a code, a long description over several lines and at last its unit and rate:

    06002BA 6.13 Brick work using common burnt clay building bricks
    ... in Cement Mortar 1:6 (1- Cement : 6 -fine sand)(B)
    Conventional
    cu.m 3981.21

Nothing is guessed. A line with a rate that belongs to no item, and an item without a rate, are
told, so that a book of another pattern is noticed and not half read.
"""

import re
from dataclasses import dataclass, field

import pypdfium2 as pdfium

from ..model import DrawingError

MOST_PAGES = 1000

# The first two digits are the chapter. Excel ate the zero in front of some: 4006 is 04006.
_CODE = re.compile(r"^(\d{1,2})(B?)(\d{3})([A-Z]{0,2}\d{0,2}[A-Z]{0,2})(?:\s+(\S.*))?$")
_CHAPTER = re.compile(r"^\s*CHAPTER\s*[-:.]*\s*(\d{1,2})\b\s*[-:.]*\s*(.*)$", re.I)
_RATE = re.compile(r"^(.*?)[\s\ufffe]*(?<![\d.,])(\d{1,3}(?:,?\d{2,3})*\.\d{2})\s*$")
_PLAIN = re.compile(r"^(.*?)\s+(\d+(?:\.\d)?)$")
_BARE = re.compile(r"\d{1,3}(?:,?\d{2,3})*(?:\.\d{1,2})?")
_TEN = re.compile(r"(100?0?) (\D+)")
_FLOOR = re.compile(r"\bper floor per \S.*$", re.I)
_NBO = re.compile(r"^(?:0|\d{1,2}(?:\.\d{1,3})*[A-Z]?(?:\s?\([A-Za-z]\d?\))?)\s+")
_HEAD = re.compile(
    r"^(Item Code\b.*|per NBO|Description Unit.*|20\d\d-\d\d|for 20\d\d-\d\d)$")
_UNITS = (
    ("cu m", r"cu\.?\s*m\.?t?\.?"), ("sq m", r"sq\.?\s*m(?:t|tr)?\.?|smt\.?"),
    ("m", r"rmt\.?|r\.\s?m\.?t?\.?|met(?:er|re)"), ("each", r"each\.?|nos?\.?|piece"),
    ("kg", r"kg\.?"), ("tonne", r"m\.?t\.?"), ("quintal", r"q"), ("litre", r"litre"),
    ("cu dm", r"cu\.?\s*dm\.?"), ("day", r"day"), ("hour", r"hour"), ("lump sum", r"l\.?s\.?"),
    ("tonne capacity", r"tonne capacity"), ("km", r"km\.?"), ("hectare", r"hectare"),
)
KNOWN = {name for name, _ in _UNITS}


@dataclass(frozen=True)
class Line:
    code: str
    text: str
    unit: str  # "cu m", or as printed where it is a unit of its own ("per floor per cu.m")
    rate: float
    page: int
    chapter: int


@dataclass
class Read:
    lines: list[Line]
    chapters: dict[int, str]
    problems: list[str] = field(default_factory=list)  # what was not understood, page by page
    doubtful: list[str] = field(default_factory=list)  # codes whose unit or rate needs a look


def unit_of(text: str) -> str:
    plain = " ".join(text.split()).strip(" -")
    return next((name for name, find in _UNITS if re.fullmatch(find, plain, re.I)), plain)


def _tail(text: str) -> tuple[str, str]:
    """A unit may stand on the last line of the description: "M.S. frame sqm"."""
    text = " ".join(text.replace("\ufffe", " ").split())
    if m := _FLOOR.search(text):
        return text[:m.start()], "per floor and " + unit_of(m[0].split(" ", 3)[3])
    if (m := _TEN.fullmatch(text)) and unit_of(m[2]) in KNOWN:  # "10 Cu.Dm." is a unit of ten
        return "", f"{m[1]} {unit_of(m[2])}"
    words = text.split(" ")
    for n in (2, 1):
        if len(words) > n and unit_of(" ".join(words[-n:])) in KNOWN:
            return " ".join(words[:-n]), unit_of(" ".join(words[-n:]))
    return "", unit_of(" ".join(words))


def pages_of(content: bytes) -> list[str]:
    try:
        document = pdfium.PdfDocument(content)
    except pdfium.PdfiumError as exc:
        raise DrawingError("This PDF cannot be opened.") from exc
    try:
        out = []
        for n in range(min(len(document), MOST_PAGES)):
            page = document[n]
            words = page.get_textpage()
            out.append(words.get_text_range())
            words.close()
            page.close()
        return out
    finally:
        document.close()


def read(pages: list[str], first: int = 1) -> Read:
    """The finished works: from the page of the first chapter with such items to the last one.

    ``first`` is the number of the first page given. Chapters of basic rates, mortars and labour
    have other tables; their codes do not begin with the number of a chapter of works.
    """
    texts = [[line.strip() for line in page.splitlines() if line.strip()] for page in pages]
    chapter_of, chapters = {}, {}
    for n, lines in enumerate(texts):  # the chapter's name stands at the foot of its pages
        for line in lines[-4:]:
            if m := _CHAPTER.match(line):
                chapter_of[n] = int(m[1])
                chapters.setdefault(int(m[1]), " ".join(m[2].split()))
    out, problems, doubtful, seen = [], [], [], set()
    for n, lines in enumerate(texts):
        head = " ".join(lines[:12])
        if not re.search(r"\bItem Code\b", head):
            continue
        while lines and re.fullmatch(r"\d{1,3}|.*\bPage \d+ of \d+", lines[-1]):
            lines.pop()
        number, item, items = first + n, None, []
        for line in lines:
            got = _CODE.match(line)
            if got and _starts(got, chapter_of.get(n), items or out):
                item = _Item(got[1].zfill(2) + got[2] + got[3] + got[4])
                items.append(item)
                line = got[5] or ""
            elif _HEAD.match(line) or _CHAPTER.match(line):
                continue
            if item:
                item.add(line)
            elif _RATE.match(line):
                problems.append(f"Page {number}: “{line[:60]}” belongs to no item")
        for item in items:
            if item.more or item.code in seen:
                problems.append(f"Page {number}: {item.code} "
                                f"{'has two rates' if item.more else 'is there twice'}")
                continue
            if item.rate is None:
                problems.append(f"Page {number}: {item.code} has no rate")
                continue
            seen.add(item.code)
            text = " ".join(" ".join(item.said).replace("\ufffe", "").split())
            if "NBO" in head:  # a second number, of the National Buildings Organisation
                text = _NBO.sub("", text)
            out.append(Line(item.code, text, item.unit, item.rate, number, int(item.code[:2])))
            if not item.sure:
                doubtful.append(item.code)
    return Read(out, chapters, problems, doubtful)


class _Item:
    """One item while its lines come in. A line that is only a unit and a rate ends it."""

    def __init__(self, code: str):
        self.code, self.said, self.unit = code, [], ""
        self.rate: float | None = None
        self.sure, self.more, self._before = False, False, []

    def _take(self, said: list[str], unit: str, rate: float, sure: bool) -> None:
        self.said, self.unit, self.rate, self.sure = said, unit, rate, sure

    def add(self, line: str) -> None:
        every = self._before
        self._before = [*every, line]
        money, plain = _RATE.match(line), _PLAIN.match(line)
        rate = float((money or plain)[2].replace(",", "")) if money or plain else None
        if self.sure:  # the item has ended: another rate is that of an item without its code
            self.more |= rate is not None and unit_of((money or plain)[1]) in KNOWN
            return
        if _BARE.fullmatch(line) and every:  # the unit is on the lines before
            for many in range(min(4, len(every)), 0, -1):
                whole = " ".join(every[-many:])
                if unit_of(whole) in KNOWN or _FLOOR.fullmatch(whole):
                    self._take(every[:-many], _tail(whole)[1], float(line.replace(",", "")),
                               "." in line)
                    return
        if rate is None:
            if self.rate is None:
                self.said.append(line)
            return
        words = (money or plain)[1].strip()
        if not words:
            self.said.append(line)
            return
        alone = unit_of(words)
        if every and unit_of(f"{every[-1]} {words}") in KNOWN:  # "Tonne", "Capacity 228.58"
            self._take(every[:-1], unit_of(f"{every[-1]} {words}"), rate, bool(money))
        elif every and re.fullmatch(r"100?0?", every[-1]) and alone in KNOWN:  # "10", "Cu.Dm. 604"
            self._take(every[:-1], f"{every[-1]} {alone}", rate, False)
        elif alone in KNOWN or _FLOOR.fullmatch(words) or money and (
                ten := _TEN.fullmatch(words)) and unit_of(ten[2]) in KNOWN:
            self._take(every, _tail(words)[1], rate, True)
        elif re.search(r"(\d[\d.]*|[x:-])$|\b(than|size|of|depth|with)$", words):
            if self.rate is None:
                self.said.append(line)
        else:
            before, unit = _tail(words)
            # "of sheets. Rmt 20.67" ends the item; "as in item No. 13" may not.
            self._take([*every, before], unit, rate, bool(money) and unit in KNOWN)


def _starts(got: re.Match, chapter: int | None, before: list) -> bool:
    """A size at the start of a line ("1220 mm wide") is no code."""
    if got[1] == "0" or (len(got[1]) == 1 and got[4]) or (len(got[1]) == 1 and not got[5]):
        return False
    number = int(got[1])
    if chapter is not None:
        return number == chapter
    last = int(before[-1].code[:2]) if before else number
    return last <= number <= last + 2
