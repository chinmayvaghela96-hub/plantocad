"""Is a set of drawings complete? What Schedule 4a of the Gujarat rules wants to see is looked for
in the words of every sheet.

A title that no sheet has is told as not found. Something that may as well be drawn
without words, like the arrow for north, is only told as "no words for it": a person has to look.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from .. import dwg, dxf_reader, pages
from ..model import DrawingError
from .drawing import INK, Drawing, wrap

MOST_PAGES = 60
PAPER = {"A0": (841, 1189), "A1": (594, 841), "A2": (420, 594), "A3": (297, 420),
         "A4": (210, 297), "A5": (148, 210)}  # Schedule 5
ORDER = ("ground", "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth",
         "ninth", "tenth", "eleventh", "twelfth", "thirteenth", "fourteenth", "fifteenth",
         "sixteenth", "seventeenth", "eighteenth", "nineteenth", "twentieth")
_NUMBER = {w: n for n, w in enumerate(ORDER)} | {"gr": 0, "gf": 0, "g": 0, "ninteenth": 19,
                                                "nineth": 9, "forth": 4, "twelveth": 12}
_NTH = r"\d{1,2}\s*(?:st|nd|rd|th)?"
_LEVEL = "|".join(sorted(_NUMBER, key=len, reverse=True))


@dataclass(frozen=True)
class Word:
    text: str
    x: float
    y: float
    high: float
    wide: float = 0


@dataclass
class Sheet:
    file: str
    page: int
    words: list[Word]
    size: tuple[float, float] | None = None  # mm of the paper
    seen: bool = False  # the words were read from a picture

    @property
    def name(self) -> str:
        return f"{self.file}, page {self.page}" if self.page else self.file


@dataclass(frozen=True)
class Title:
    kind: str
    text: str
    sheet: int
    scale: float | None  # None: none was read, 0: not to scale
    floors: tuple[str, ...] = ()


@dataclass(frozen=True)
class Line:
    """One thing the rules want. ``ok``: shown, missing, or None for a person to look."""

    part: str
    want: str
    clause: str
    ok: bool | None
    where: str


@dataclass
class Report:
    sheets: list[Sheet]
    titles: list[Title]
    lines: list[Line]
    notes: list[str] = field(default_factory=list)


# -- reading -- #

def _pdf(content: bytes, name: str, stop: Callable) -> list[Sheet]:
    out = []
    try:
        with pages.opened(content) as doc:
            if len(doc) > MOST_PAGES:
                raise DrawingError(f"{name} has {len(doc)} pages. Give up to {MOST_PAGES}.")
            for n, page in enumerate(doc, 1):
                stop()
                size = tuple(v * 25.4 / 72 for v in page.get_size())
                words = _typed(page)
                seen = sum(len(w.text) for w in words) < 40
                if seen:
                    words = _picture(page) or words
                out.append(Sheet(name, n if len(doc) > 1 else 0, words, size, seen))
    except pages.BROKEN as exc:
        raise DrawingError(f"{name} could not be opened. It may be damaged or locked.") from exc
    return out


def _typed(page) -> list[Word]:
    import pypdfium2.raw as raw

    words = _runs(raw, page.get_textpage())
    # AutoCAD draws its own letters as lines and keeps the words in comments.
    for n in range(min(raw.FPDFPage_GetAnnotCount(page), 60_000)):
        note = raw.FPDFPage_GetAnnot(page, n)
        try:
            box = raw.FS_RECTF()
            if _value(raw, note, b"T") == "AutoCAD SHX Text" and raw.FPDFAnnot_GetRect(note, box):
                if row := " ".join(_value(raw, note, b"Contents").split()):
                    wide, high = abs(box.right - box.left), abs(box.top - box.bottom)
                    words.append(Word(row, min(box.left, box.right), min(box.top, box.bottom),
                                      min(wide, high), max(wide, high)))
        finally:
            raw.FPDFPage_CloseAnnot(note)
    return words


def _runs(raw, text) -> list[Word]:
    """Letters that follow each other without a gap, as one piece. Every letter is asked once."""
    from ctypes import byref, c_double

    left, right, low, top = (c_double() for _ in range(4))
    out, now, box, last, was = [], [], None, None, 0.0

    def close():
        row = " ".join("".join(now).replace("\ufffe", "-").split())
        if row and box:
            wide, high = box[2] - box[0], box[3] - box[1]
            out.append(Word(row, box[0], box[1], min(wide, high) if len(row) > 1 else high,
                            max(wide, high)))
    for n in range(text.count_chars()):
        letter = chr(raw.FPDFText_GetUnicode(text, n))
        if letter in "\r\n":
            close()
            now, box, last = [], None, None
            continue
        if letter == " " or not raw.FPDFText_GetCharBox(
                text, n, byref(left), byref(right), byref(low), byref(top)):
            now.append(letter)
            continue
        b = left.value, low.value, right.value, top.value
        size = raw.FPDFText_GetFontSize(text, n)
        if last is not None:
            big = max(b[2] - b[0], b[3] - b[1], last[2] - last[0], last[3] - last[1])
            far = max(b[0] - last[2], last[0] - b[2], b[1] - last[3], last[1] - b[3])
            if far > 1.6 * big or size != was:
                close()
                now, box = [], None
        now.append(letter)
        box = b if box is None else (min(box[0], b[0]), min(box[1], b[1]), max(box[2], b[2]),
                                     max(box[3], b[3]))
        last, was = b, size
    close()
    return out


def _value(raw, note, key: bytes) -> str:
    import ctypes

    long = raw.FPDFAnnot_GetStringValue(note, key, None, 0)
    room = ctypes.create_string_buffer(long)
    raw.FPDFAnnot_GetStringValue(note, key, ctypes.cast(room, ctypes.POINTER(
        raw.FPDF_WCHAR)), long)
    return room.raw[:max(long - 2, 0)].decode("utf-16-le", "replace")


def _picture(page) -> list[Word]:
    import numpy as np

    from ..paper import words

    scale = min(200 / 72, 5000 / max(page.get_size()))
    got = np.asarray(page.render(scale=scale, grayscale=True).to_numpy())
    gray = got[:, :, 0].copy() if got.ndim == 3 else got.copy()
    return [Word(w.text, w.middle[0] - w.wide / 2, gray.shape[0] - w.middle[1], w.high, w.wide)
            for w in words.read(gray)]


def _cad(content: bytes, name: str) -> list[Sheet]:
    """The model and every layout with words of its own."""
    doc = dxf_reader.load(dwg.to_dxf(content) if name.lower().endswith("dwg") else content)
    out = []
    for space in [doc.modelspace(), *(doc.layout(n) for n in doc.layout_names_in_taborder()
                                      if n != "Model")]:
        items = dxf_reader.read_doc(doc, space=space, bare=True)["items"]
        words = [Word(" ".join(i.text.split()), *i.pts[0][:2], i.h, i.w)
                 for i in items if i.kind == "text" and i.text.strip()]
        if words:
            own = "" if space.is_modelspace else f", {space.dxf.name}"
            out.append(Sheet(name + own, 0, words))
    return out


def read(files: Sequence[tuple[bytes, str]], stop: Callable = lambda: None) -> list[Sheet]:
    out = []
    for content, name in files:
        ending = name.rpartition(".")[2].lower()
        if ending == "pdf":
            out += _pdf(content, name, stop)
        elif ending in ("dwg", "dxf"):
            out += _cad(content, name)
        else:
            raise DrawingError("Open the sheets as PDF, DWG or DXF.")
        if len(out) > MOST_PAGES:
            raise DrawingError(f"Give up to {MOST_PAGES} sheets at once.")
    return out


# -- titles -- #

_BEFORE = (r"^\W*(?:\(?[a-z0-9]{1,2}[).:]\s*)?(?:(?:the|proposed|existing|typical|part|combined|"
           r"revised|as|detailed?|block|tower|wing|type|building|name|title|drawing|sheet|of)\b"
           r"[\s:.\-]*(?:no\b\.?\s*)?(?:[a-z0-9]{1,2}\b[\s:.\-]+)?)*")
_AFTER = r"(?P<after>.{0,45})$"
_INCH = r"(?:[\"\u201d]|''|in\b|inch)"
_SCALE = re.compile(r"\b1\s*[:/]\s*(\d{1,5}(?:,\d{3})?)\b(?!\s*(?:[:/.]|" + _INCH + "))", re.I)
_INCHES = re.compile(r"\b\d{1,2}(?:\s*/\s*\d{1,2})?\s*" + _INCH + r"(?:es)?\s*=.*", re.I)
_NOT = re.compile(r"\bn\.?\s?t\.?\s?s\b|not\s+to\s+scale|no\s+scale", re.I)
KINDS = {
    "key": r"(?:key|vicinity)\s*(?:plan|map)",
    "location": r"(?:site\s*)?location\s*(?:plan|map)",
    "site": r"(?:site(?:\s*(?:cum|&|and)\s*[a-z ]{3,30}?)?|(?:master\s*)?lay\s*-?out|block|plot)\s*"
            r"(?:floor\s*)?plan",
    "landscape": r"land\s*scap(?:e|ing)\s*(?:lay\s*-?out|plan|details?)",
    "elevation": r"(?:(?:front|rear|back|(?:left|right|road|street|east|west|north|south|"
                 r"[a-z]+\s*-?\s*(?:east|west))(?:\s*(?:hand|east|west))?|side)[\s\-]*(?:side\s*)?"
                 r"|\d\s*|[a-z]\s*-?\s*)*elevations?",
    "section": r"(?:[a-z\s]{0,14}\b)?(?:cross\s*|longitudinal\s*|long\s*|vertical\s*)?sections?\b"
               r"(?:\s*(?:on|at|thro?u?g?h?|along|elevation))*\s*(?:line)?",
    "area": r"(?:built[\s\-]*up\s*|floor\s*|form\s*no\.?\s*6\s*a?\W*)?area\s*(?:statement|"
            r"calculations?|table|chart|schedule|details?|analysis)",
    "openings": r"(?:schedule\s*of\s*(?:openings?|joiner\w*|doors?.{0,15})|(?:doors?|windows?|"
                r"joiner\w*|openings?).{0,22}schedule)",
    "gate": r"(?:plan\s*of\s*)?(?:compound|boundary)\s*wall.{0,24}|"
            r"(?:details?\s*of\s*)?(?:entrance\s*)?gates?\s*"
            r"\W*(?:details?.{0,12}|elevation.{0,45}|plan)",
}
_TITLES = {k: re.compile(_BEFORE + f"(?P<main>{v})" + r"(?![a-z])" + _AFTER, re.I)
           for k, v in KINDS.items()}
# A drawing of a detail: neither a section of the building nor its elevation.
_SMALL = re.compile(r"\b(walls?|gates?|columns?|footings?|foundations?|piles?|sumps?|wells?|pits?|"
                    r"tanks?|drains?|septic|ramps?|solar|rail\w*|slabs?|beams?|manholes?|m\.?h|"
                    r"trench|recharge|toilets?|door|window|kerb|road|lift|stp|percolation|"
                    r"internal|typical)\b", re.I)
_TALK = re.compile(r"\b(shall|should|must|will|refer|see|per|provided?|submitted|approved|"
                   r"above|below|in|is|are|seen|with|for|from|and all|show\w*|only)\b", re.I)


_BLOCK = re.compile(r"\b(?:block|tower|wing|type|unit|no)\b[\s:.\-]*[a-z0-9]{1,2}\b")


def _floors(text: str) -> tuple[str, ...]:
    """"TYPICAL 2nd, 3rd & 4th FLOOR PLAN" shows floors 2, 3 and 4; "FIRST TO THIRD" 1, 2, 3."""
    t = _BLOCK.sub(" ", _SCALE.sub(" ", text.lower().replace("%%u", " ")))
    out = [k for k in ("basement", "stilt", "podium", "mezzanine", "terrace", "roof")
           if re.search(rf"\b{k}", t)]
    if "cellar" in t:
        out.append("basement")
    found = [(m.start(), m.end(), _NUMBER[m[1]] if m[1] else int(m[2])) for m in re.finditer(
        rf"\b(?:({_LEVEL})|(\d{{1,2}})\s*(?:st|nd|rd|th)?)\b", t)]
    said = set()
    for n, (_, b, v) in enumerate(found):
        said.add(v)
        if n + 1 < len(found) and re.fullmatch(r"[\s.]*(?:floors?)?\s*(?:to|-|–)\s*",
                                               t[b:found[n + 1][0]]):
            said |= set(range(v, found[n + 1][2] + 1))
    return tuple(out + [str(v) for v in sorted(said) if v <= 60])


def _floor_plan(text: str) -> bool:
    t = re.sub(r"\(.*?\)|%%u", " ", text, flags=re.I)
    return bool(
        re.search(r"(?i)\bplans?\b", t) and len(t.split()) < 14 and re.search(
            r"(?i)\b(?:floors?|terrace|basement|stilt|cellar|podium|mezzanine|roof)\b", t)
        and not _SMALL.search(re.sub(r"(?i)\btypical\b", "", t)) and not _TALK.search(t)
        and not re.search(
            r"(?i)\b(?:key|showing|construction|furniture|slab|beam|landscap\w*)\b", t))


def _joined(words: list[Word]) -> list[Word]:
    """Titles in two or three lines, "STILT", "FLOOR", "PLAN", as one."""
    out = list(words)
    for w in words:
        if not re.fullmatch(r"(?i)\W*(?:floor )?(?:part )?plan\W*(?:\(.*\))?", w.text):
            continue
        above, now = [], w
        for _ in range(3):
            up = [v for v in words if 0.5 * w.high < v.y - now.y < 2.2 * w.high
                  and abs(v.high - w.high) < 0.25 * w.high
                  and abs(v.x + v.wide / 2 - w.x - w.wide / 2) < max(v.wide, w.wide)]
            if not up:
                break
            now = min(up, key=lambda v: v.y - now.y)
            above.insert(0, now.text)
        if above:
            out.append(Word(" ".join([*above, w.text]), w.x, w.y, w.high, w.wide))
    return out


def _next(title: Word, words: list[Word]) -> str:
    """The line in brackets just below a title: "(1st, 2nd & 3rd)"."""
    near = [w for w in words if 0 < title.y - w.y < 3 * title.high and "(" in w.text
            and abs(w.x + w.wide / 2 - title.x - title.wide / 2) < title.wide]
    return max(near, key=lambda w: w.y).text if near else ""


def titles(sheets: Sequence[Sheet]) -> list[Title]:
    out = []
    for n, sheet in enumerate(sheets):
        high = sorted(w.high for w in sheet.words)
        usual = high[len(high) // 2] if high else 0
        scales = [(w, s) for w in sheet.words if (s := _scale(w.text)) is not None]
        for w in _joined(sheet.words):
            if len(w.text) > 90:
                continue
            small = w.high < 0.8 * usual  # then only a title that is nothing else
            if not small and _floor_plan(w.text):
                floors = _floors(w.text) or _floors(_next(w, sheet.words))
                own = _scale(w.text) or _under(w, scales)
                out.append(Title("floor", w.text, n, own, floors))
                if re.search(r"(?i)\bsite\b", w.text):
                    out.append(Title("site", w.text, n, own))
                continue
            for kind, how in _TITLES.items():
                m = how.match(w.text)
                if not m:
                    continue
                rest = _NOT.sub("", _SCALE.sub("", _INCHES.sub("", m["after"])))
                rest = re.sub(r"\(.*?\)|(?i:automatic draft).*", "", rest)
                rest = re.sub(r"(?i)\(?\s*scale\b|[^\w]", " ", rest)
                if small and (rest.strip() or kind not in ("key", "location", "site", "area")):
                    continue
                if _TALK.search(rest) or len(rest.split()) > (4 if kind != "section" else 7):
                    continue
                if kind in ("section", "elevation", "site") and _SMALL.search(w.text):
                    continue
                if kind == "elevation" and re.match(
                        r"(?i)\W*(?:seen\s+)?(?:in|top|\w+ (?:in|of))\b", w.text):
                    continue
                if kind == "section" and not re.search(
                        r"(?i)\bsections?\b\W*(?:(?:on|at|thro\w*|along|line|elevation)\W*)*"
                        r"(?:[a-z0-9]\d?'?\W*){0,4}$|cross|longitud|vertical", re.sub(
                            r"\s*\(.*|\s+scale.*", "", _SCALE.sub("", w.text), flags=re.I)):
                    continue
                own = _scale(w.text)
                if own is None and kind != "area":
                    own = _under(w, scales)
                out.append(Title(kind, w.text, n, own))
                break
    return out


def _scale(text: str) -> float | None:
    if m := _SCALE.search(text):
        v = float(m[1].replace(",", ""))
        return v if v >= 5 else None
    return 0 if _NOT.search(text) else None


def _under(title: Word, scales: list[tuple[Word, float]]) -> float | None:
    """The scale written close below a title, or beside it, and closer to no other."""
    near = []
    for w, s in scales:
        down, middle = title.y - w.y, abs(title.x + title.wide / 2 - w.x - w.wide / 2)
        if -0.6 * title.high <= down <= 3.2 * title.high and middle < 0.75 * title.wide + w.wide:
            near.append((abs(down) + 0.3 * middle, s))
    return min(near)[1] if near else None


# -- what has to be there -- #

BUILDING, SITE = "On the building plans", "On the site plan"
# What to find, the words that show it, the clause, and if it is only there at times.
WANTED = (
    (SITE, "Street with its name", r"\b(?:road|street|marg|salai|avenue|highway|lane)\b",
     "C.2 b", 0),
    (SITE, "Width of the street",
     r"\d(?:\.\d+)?\s*(?:m|mt|mtr|mts|mtrs|meter|metre|')?s?\b\.?\s*(?:wide|width)|"
     r"(?:road|street)\s*(?:width)?\s*[-:=(]*\s*\d+(?:\.\d+)?\s*m", "C.2 j", 0),
    (SITE, "North", r"^\W*(?:n|north)\W*$|\bnorth\s*(?:point|arrow)", "C.2 c", 0),
    (SITE, "Level of the plot against the street",
     r"\b(?:r\.?l\.?|lvl|levels?|f\.?g\.?l|g\.?l|e\.?g\.?l|crown)\b|"
     r"[+±]\s*\d+\.\d+", "C.2 d", 0),
    (SITE, "Number of the plot",
     r"\b(?:plot|f\.?\s?p|o\.?p|survey|r?\.?\s?s\.?\s?no|t\.?s\.?\s?no|"
     r"c\.?t\.?s|door)\b.{0,14}?\d",
     "C.2 e", 0),
    (SITE, "Trees", r"\btrees?\b|\bplantation\b", "C.2 g", 0),
    (SITE, "Way in from the street", r"\b(?:gate|entrance|entry|access|drive\s?way|in\s*/\s*out)\b",
     "C.2 k", 0),
    (SITE, "Margins and open space", r"\bmargins?\b|set\s?-?back|open space|\bo\.?t\.?s\b",
     "C.2 l", 0),
    (SITE, "Areas of the plot and of every floor",
     r"\b(?:plot|site|building[\s\-]unit)\s*area|area\s*of\s*(?:the\s*)?(?:plot|site)|"
     r"built[\s\-]?up|\bb\.?u\.?a\b|\bf\.?s\.?i\b", "C.2 n", 0),
    (SITE, "Common plot", r"common\s*plot|\bc\.?o\.?p\b|\bo\.?s\.?r\b", "C.2 p", 1),
    (SITE, "Parking", r"\bparking\b|\bcar\s*park|\becs\b", "C.2 p", 0),
    (SITE, "Rainwater harvesting",
     r"rain\s*water|percolat|recharge|\br\.?w\.?h\b|harvesting", "C.2 r", 0),
    (SITE, "Drains", r"\bdrain|\bsewer|man\s?hole|\bm\.?h\b|septic|soak|\bi\.?c\b|gully",
     "C.2 t", 0),
    (SITE, "Water supply",
     r"water\s*(?:supply|line|meter|main|tank|sump)|\bsump\b|\b[uo]\.?\s?[gh]\.?\s?(?:w\.?)?t\b|"
     r"overhead tank|under\s?ground.{0,8}tank", "C.2 u", 0),
    (BUILDING, "Sizes of the rooms", r"\d(?:\.\d+)?\s*[mM]?['\"]?\s*[xX×*]\s*\d", "C.4 a", 0),
    (BUILDING, "Stairs", r"stair|\b(?:riser|tread)s?\b", "C.4 a", 0),
    (BUILDING, "Lift", r"\blifts?\b|elevator", "C.4 a", 1),
    (BUILDING, "Use of the rooms",
     r"\b(?:bed|living|hall|kitchen|office|shop|dining|room)\b|bed\s?room", "C.4 c", 0),
    (BUILDING, "Toilets, bathrooms and sinks", r"\btoilets?\b|\bw\.?c\b|\bbath", "C.4 d", 0),
    (BUILDING, "Water tank", r"\btanks?\b|\bo\.?h\.?(?:w\.?)?t\b|\bsump\b", "C.4 d", 0),
    (BUILDING, "Footings with their size",
     r"foot(?:ing|er)s?\b|foundation|\bp\.?\s?c\.?\s?c\b|\bpiles?\b|\braft\b", "C.4 e", 0),
    (BUILDING, "Slabs, beams and columns with material",
     r"\bslabs?\b|\bbeams?\b|\bcolumns?\b|\br\.?\s?c\.?\s?c\b", "C.4 e", 0),
    (BUILDING, "Parapet with its height", r"parapet", "C.4 e", 0),
    (BUILDING, "Levels of the floors",
     r"\b(?:r\.?l\.?|lvl|levels?|f\.?f\.?l|f\.?g\.?l|g\.?l)\b|[+±]\s*\d+\.\d+", "C.4 f", 0),
    (BUILDING, "North", r"^\W*(?:n|north)\W*$|\bnorth\s*(?:point|arrow)", "C.4 l", 0),
    ("In the set", "General specification", r"\bspecifications?\b", "C.6", 0),
    ("In the set", "Owner's signature field", r"\bowners?\b|\bdeveloper\b|\bapplicant\b", "A.2", 0),
    ("In the set", "Architect or engineer with registration number",
     r"\barchitects?\b|engineer|licen[cs]ed|\bc\.?a\s*/", "A.2", 0),
    ("In the set", "Structural engineer", r"struct\w*\.?\s*engineer|structural", "A.3", 0),
)
DRAWINGS = (("key", "Key plan", "C.1"), ("site", "Site plan", "C.2"),
            ("floor", "Floor plans", "C.4 a"), ("section", "Sections", "C.4 e"),
            ("elevation", "Elevations", "C.4 g"), ("gate", "Boundary wall and gate", "C.2A"),
            ("landscape", "Landscape plan", "C.3"), ("area", "Area statement, Form 6A", "B.11"))
_WALL = re.compile(
    r"(?i)(?:compound|boundary|dwarf)\s*wall|gate\s*detail|walls?\s*(?:and|&)\s*gate")
_FORM = re.compile(r"(?i)\bform\s*(?:no\.?)?\s*6\s*-?\s*a\b.{0,5}(?:area|land|floors)")
SCALES = {"key": 8000, "floor": 100, "section": 100, "elevation": 100}


def _claimed(sheets: Sequence[Sheet]) -> tuple[int, str]:
    """Floors above the ground as the name of the work says: "STILT + 5 FLOORS", "G+3"."""
    votes: dict[tuple[bool, int], list[str]] = {}
    for sheet in sheets:
        for w in sheet.words:
            for m in re.finditer(r"(?i)(?:\b(?:[gsb]|gf|ground|stilt|floor|parking|part|pt)\b"
                                 r"[\s().]*)\+\s*(\d{1,2})\b(?!\s*[.,:]\d)\s*"
                                 r"(?:st|nd|rd|th|no)?s?\.?\s*"
                                 r"(floors?|storeys?|upper)?", w.text):
                if m[2] or re.search(r"(?i)\b[gsb]\s*\+\s*\d", w.text):
                    votes.setdefault((bool(m[2]), int(m[1])), []).append(m[0].strip())
    if not votes:
        return 0, ""
    # "G+2" alone may be the house next door; "STILT + 5 FLOORS" is the work itself.
    best = max(votes, key=lambda v: (v[0], len(votes[v]), v[1]))
    # "STILT + 2 FLOORS + 3RD FLOOR (PART)" has three.
    more = max((int(m[1]) for s in sheets for w in s.words for m in re.finditer(
        r"(?i)\+\s*(\d{1,2})\s*(?:st|nd|rd|th)\s*floor", w.text)), default=0)
    if best[1] > 60:
        return 0, ""
    return (more, f"{votes[best][0]} + ... floor {more}") if best[1] < more <= best[1] + 4 else (
        best[1], votes[best][0])


def _name(floor: str) -> str:
    return f"{ORDER[int(floor)]} floor" if floor.isdigit() and int(floor) < len(ORDER) else (
        f"floor {floor}" if floor.isdigit() else floor)


def check(sheets: Sequence[Sheet], hectares: float = 0) -> Report:
    if not any(s.words for s in sheets):
        raise DrawingError("No words could be read on these sheets, so nothing can be checked.")
    found = titles(sheets)
    lines, notes = [], []

    def place(ns) -> str:
        names = list(dict.fromkeys(sheets[n].name for n in ns))
        return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
    for kind, want, clause in DRAWINGS:
        got = [t for t in found if t.kind == kind or kind == "key" and t.kind == "location"]
        if got:
            say = list(dict.fromkeys(t.text.strip() for t in got))
            lines.append(Line("Drawings", want, clause, True, f"{place(t.sheet for t in got)}: "
                              + "; ".join(say[:5]) + ("; ..." if len(say) > 5 else "")))
        elif (how := {"gate": _WALL, "area": _FORM}.get(kind)) and (hits := [
                (n, w.text) for n, s in enumerate(sheets) for w in s.words if how.search(w.text)]):
            lines.append(Line("Drawings", want, clause, True,
                              f"{place(n for n, _ in hits)}: “{hits[0][1][:70]}”"))
        else:
            lines.append(Line("Drawings", want, clause, False,
                              "No drawing has this title. If it is there, write its title"))
    # Every floor.
    shown = {f for t in found if t.kind == "floor" for f in t.floors}
    typical = any(t.kind == "floor" and not t.floors for t in found)
    high, words = _claimed(sheets)
    numbers = sorted(int(f) for f in shown if f.isdigit())
    top = max([high, *numbers], default=0)
    if shown:
        low = {"0"} if not shown & {"stilt", "0", "podium"} else set()
        gone = sorted(({str(n) for n in range(1, top + 1)} | low) - shown, key=int)
        if "terrace" not in shown and "roof" not in shown:
            gone.append("terrace or roof")
        why = f"The work is called “{words}”. " if high else ""
        lines.append(Line(
            "Drawings", "A plan of every floor", "C.4 a, j",
            not gone or (None if typical else False),
            why + ("No plan names: " + ", ".join(map(_name, gone)) + (
                ". One plan is called typical without saying for which floors" if typical else "")
                if gone else "Plans for " + ", ".join(
                    _name(f) for f in sorted(shown, key=lambda f: (f.isdigit(), f.zfill(2)))))))
        above = [n for n in numbers if high and n > high]
        if above:
            lines.append(Line("Drawings", "As many floors as the name of the work says", "", None,
                              f"The work is called “{words}”, but there is a plan of the "
                              + ", ".join(_name(str(n)) for n in above)))
    sides = {t.text.strip().upper() for t in found if t.kind == "elevation"}
    if sides:
        lines.append(Line("Drawings", "All elevations", "C.4 g", True if len(sides) >= 4 else None,
                          f"{len(sides)} with a name of its own: " + "; ".join(sorted(sides)[:5])))
    if any(t.kind == "section" for t in found):
        lines.append(Line("Drawings", "One section goes through the stair", "C.4 e", None,
                          "Cannot be told from the words. Look at the sections"))
    lines += _scales(sheets, found, 500 if hectares < 10 else 1000)
    # What has to be on them.
    for part, want, how, clause, at_times in WANTED:
        hits = [(n, w.text) for n, s in enumerate(sheets) for w in s.words if re.search(
            how, w.text, re.I)]
        if hits:
            quote = min((t for _, t in hits), key=lambda t: (len(t) > 60, -len(t)))
            lines.append(Line(part, want, clause, True,
                              f"{place(n for n, _ in hits)}: “{quote[:70]}”"))
        elif not at_times:
            lines.append(Line(part, want, clause, None, "No words for it on any sheet"))
    # Paper.
    odd = [s for s in sheets if s.size and not any(
        abs(min(s.size) - a) <= 6 and abs(max(s.size) - b) <= 6 for a, b in PAPER.values())]
    if any(s.size for s in sheets):
        lines.append(Line("Paper", "Sizes A0 to A5", "Schedule 5", None if odd else True, (
            f"{odd[0].name} is {max(odd[0].size):.0f} x {min(odd[0].size):.0f} mm" if odd else
            ", ".join(f"{v} x {k}" for k, v in Counter(next(k for k, (a, b) in PAPER.items() if abs(
                min(s.size) - a) <= 6 and abs(max(s.size) - b) <= 6) for s in sheets
                if s.size).items()))))
    lines += _differ(sheets, place)
    blank = [s.name for s in sheets if len(s.words) < 3]
    if blank:
        notes.append("No words could be read on " + ", ".join(blank[:4]) + ".")
    if any(s.seen for s in sheets):
        notes.append("Some sheets are pictures. Their words were read by the computer and can have "
                     "mistakes.")
    return Report(list(sheets), found, lines, notes)


def _scales(sheets: Sequence[Sheet], found: list[Title], site: int) -> list[Line]:
    """The scale at a title, or the only one that a sheet names. Mixes of mortar and slopes of
    ramps, 1:5 and 1:12, are no scales of a building."""
    of = []
    for s in sheets:
        named = {v for w in s.words if (v := _scale(w.text)) and v >= 20}
        of.append(named.pop() if len(named) == 1 else None)
    out, open_ = [], []
    for kind, most in (*SCALES.items(), ("site", site)):
        got = [t for t in found if t.kind == kind]
        if not got:
            continue
        name = next(w for k, w, _ in DRAWINGS if k == kind)
        want = f"{name} at 1:{most} or larger"
        known = [(t, t.scale if t.scale is not None or kind == "key" else of[t.sheet]) for t in got]
        small = [(t, v) for t, v in known if v is not None and (v == 0 or v > most)]
        if kind in ("section", "elevation"):  # details have titles like these
            small = [] if len(small) < len(known) else small
        if small:
            t, v = small[0]
            out.append(Line("Scales", want, "C", False, f"{sheets[t.sheet].name}: {t.text.strip()} "
                            + ("says it is not to scale" if v == 0 else f"is at 1:{v:g}")))
        elif any(v for _, v in known) if kind in ("section", "elevation") else all(
                v is not None for _, v in known):
            out.append(Line("Scales", want, "C", True, ", ".join(dict.fromkeys(
                f"1:{v:g}" + ("" if t.scale else ", the scale of the sheet") for t, v in known
                if v))))
        else:
            open_.append(name.lower())
    if open_:
        out.append(Line("Scales", "A scale at every drawing", "C", None,
                        "None could be told for: " + ", ".join(open_)))
    return out


_AREA = re.compile(r"(?i)\b(?:plot|site)\s*area\b(?!\s*(?:coverage|for|under|of road))|"
                   r"\barea\s*of\s*(?:the\s*)?(?:plot|site)\b")


_SIZE = re.compile(r"(?i)[^0-9]{0,40}?(\d[\d,]*\.?\d*)\s*(?:sq\.?\s*m|m2|m²)")


def _differ(sheets: Sequence[Sheet], place) -> list[Line]:
    """The area of the plot, wherever it is written with its number in one line."""
    said: dict[float, set[int]] = {}
    for n, s in enumerate(sheets):
        for w in s.words:
            m = _AREA.search(w.text)
            got = m and _SIZE.match(w.text[m.end():])
            if got and (v := float(got[1].replace(",", ""))) > 10:
                said.setdefault(v, set()).add(n)
    if len(said) < 2:
        return []
    return [Line("In the set", "One area of the plot everywhere", "Schedule 5, 1 i", None,
                 "Different numbers: " + "; ".join(f"{v:g} sq m on {place(ns)}" for v, ns in
                                                   sorted(said.items())[:5]))]


def draw(r: Report) -> Drawing:
    """A list to print, with a sign for every line."""
    gone = [x for x in r.lines if x.ok is False]
    look = [x for x in r.lines if x.ok is None]
    good = sum(x.ok is True for x in r.lines)
    wide, gap = 205.0, 12.0  # of a column, in millimetres on paper
    blocks: list[tuple[float, object, list[str], list[str]]] = []
    part = ""
    for x in r.lines:
        if x.part != part:
            part = x.part
            blocks.append((11.0, part, [], []))
        want, where = wrap(x.want, 2.6, 66), wrap(x.where, 2.4, wide - 92)
        blocks.append((2.4 + 4.1 * max(len(want), len(where)), x, want, where))
    # Two columns, the first one as short as it can be without the second one being longer.
    total, cut, left = sum(b[0] for b in blocks), len(blocks), 0.0
    for n, b in enumerate(blocks):
        left += b[0]
        if left >= total / 2:
            cut = n if isinstance(b[1], str) else n + 1  # no title alone at the foot
            break
    columns = blocks[:cut], blocks[cut:]
    tall = max(sum(b[0] for b in c) for c in columns) + 16
    k = 0.1  # metres for a millimetre at 1:100
    out = Drawing((0, 0, k * (2 * wide + gap), k * tall), "What the set shows", scale=100,
                  paper="A2", colors={"LIST": 7, "FOUND": 3, "MISSING": 1})

    def put(x, y, text, size, color=INK, layer="LIST", bold=False):
        out.text((k * x, k * y), text, layer, size, color=color, align="left", bold=bold)

    put(2, tall - 5, f"{good} of {len(r.lines)} things of Schedule 4a and 5 were found, "
        f"{len(gone)} were not, {len(look)} to look at", 4, bold=True)
    for side, column in enumerate(columns):
        at, y = side * (wide + gap), tall - 14.0
        for high, x, want, where in column:
            if isinstance(x, str):
                put(at + 2, y - 6, x, 3.2, bold=True)
                out.line([(k * (at + 2), k * (y - 9.5)), (k * (at + wide - 2), k * (y - 9.5))],
                         "LIST", "#9aa5b1", 0.18)
            else:
                color, word, layer = {True: ("#2f7d4f", "Shown", "FOUND"), False: (
                    "#b3322b", "Not found", "MISSING"), None: ("#9a6a12", "Look", "LIST")}[x.ok]
                put(at + 2, y - 3, word, 2.6, color, layer, True)
                for n, t in enumerate(want):
                    put(at + 22, y - 3 - 4.1 * n, t, 2.6)
                for n, t in enumerate(where):
                    put(at + 90, y - 3 - 4.1 * n, t, 2.4, "#4a5560")
            y -= high
    for x in gone:
        out.check(False, f"Not found: {x.want}" if x.part != "Scales" else x.want, x.where)
    for x in look:
        out.check(None, x.want, x.where)
    if not gone:
        out.check(True, f"Nothing is missing of {len(r.lines)} things",
                  f"{len(look)} for you to look at" if look else "")
    out.table("One by one", ["Part", "Wanted", "Clause", "Result", "Where"], [
        [x.part, x.want, x.clause, {True: "Shown", False: "Not found", None: "Look"}[x.ok], x.where]
        for x in r.lines])
    out.tables[-1]["wide"] = True
    out.table("The sheets", ["Sheet", "Paper, mm", "Drawings on it"], [
        [s.name, f"{max(s.size):.0f} x {min(s.size):.0f}" if s.size else "–", "; ".join(
            dict.fromkeys(t.text.strip() for t in r.titles if t.sheet == n))[:400] or "–"]
        for n, s in enumerate(r.sheets)])
    out.tables[-1]["wide"] = True
    out.notes += [
        *r.notes, "Shown means that words for it stand on a sheet, not that the drawing is right. "
        "Rules on sizes are in Rule check.",
        "Wanted things: Schedule 4a and 5 of the CGDCR 2017 of Gujarat. An authority can ask for "
        "more, and other states have lists of their own.",
        "Letters that are drawn as lines and not as text cannot be read.",
        "Papers like the title deed, forms and NOCs are not looked for."]
    return out
