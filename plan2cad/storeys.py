"""Which storey a plan shows, from the titles on the sheet."""

import re

import numpy as np

from .model import Item
from .scale import SIDE_TITLE

MOST_PAGES = 60
_WORDS = ("ground first second third fourth fifth sixth seventh eighth ninth tenth eleventh "
          "twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth "
          "twentieth").split()
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50}
# Sheets that repeat a floor to show something else than its walls.
_OTHER_SHEET = re.compile(
    r"electric|plumb|\btank|ceiling|fram|slab|beam|column|foundation|footing|demoli|drain|light|hvac|"
    r"\bac\b|struct|partial|enlarged|floor(?:ing)? (?:finish|pattern)|centre ?line|center ?line",
    re.I)
_FLOOR = re.compile(r"\b(?:floors?|level|lvl|storey|story|basement|stilt|cellar|penthouse|"
                    r"mezzanine|loft|attic|[lu]?[gf]\.?\s?f)\b", re.I)
_PLAN = re.compile(r"\b(?:plans?|layout)\b", re.I)
_AREA = re.compile(r"\W*\b[\d,.]+\s*(?:s\.?\s?ft|sft|sq\.?\s?\w+|m2|m\u00b2)\b.*", re.I)
_STOREY = re.compile(
    rf"\b(?:(?:lower |upper )?ground|(?:(?:{'|'.join(_TENS)})[ -])?(?:{'|'.join(_WORDS[1:])})|"
    r"\d{1,2}\s*(?:st|nd|rd|th)|loft|attic|"
    r"basement|stilt|mezzanine|penthouse|cellar)(?:\s+parking)?\s+(?:floor|level|storey|story)\b",
    re.I)
_PART = re.compile(
    r"\b(?:block|wing|tower|type|unit|part|phase|east|west side|north|south)\b", re.I)
_RATIO = re.compile(r"[@(\s]*\b1\s*:\s*\d+\b.*")
_NUMBER = r"\d{1,2}(?:\s*(?:st|nd|rd|th))?"
_LIST = rf"\b{_NUMBER}(?:\s*(?:,|&|and|to|-|\u2013)+\s*{_NUMBER})+"
_SEVERAL = re.compile(rf"({_LIST})\s*(?:floors?|levels?|storeys?)?\b", re.I)
# A title in the middle of a long line: "DN DN FIRST FLOOR PLAN W1 W1 W2".
_BURIED = re.compile(r"(?:\b(?:proposed|existing)\s+)?(?:typical\W{0,4})?"
                     rf"(?:{_LIST}\s*floors?|{_STOREY.pattern})"
                     r"\s*(?:\(part\)\s*)?plan\b(?:\s*\(part\))?", re.I)


def _in_figures(text: str) -> str:
    """'twenty first floor' -> '21st floor'."""
    return re.sub(rf"\b({'|'.join(_TENS)})[\s-]({'|'.join(_WORDS[1:10])})\b", lambda m: (
        f"{_TENS[m[1]] + _WORDS.index(m[2])}th"), text)


def levels_of(text: str) -> list[int]:
    """Every storey of a plan drawn once for several: 'TYPICAL - 1, 2 & 3 FLOOR PLAN'."""
    text = _in_figures(" ".join(text.lower().split()))
    for n, word in enumerate(_WORDS):
        text = re.sub(rf"\b{word}\b", str(n), text)
    found = _SEVERAL.search(text)
    if not found or not re.search(r"\b(?:floors?|levels?|storeys?|typical)\b", text):
        return []
    parts = re.findall(r"\d+|to|-|\u2013", found[1])
    levels: list[int] = []
    for before, part in zip(["", *parts], parts):
        if part.isdigit():
            upto = int(part)
            if levels and not before.isdigit() and before:
                levels += range(levels[-1] + 1, upto)
            levels.append(upto)
    if levels != sorted(set(levels)) or levels[-1] > 60:
        return []
    row = levels[-1] - levels[0] == len(levels) - 1
    return levels if row or "typical" in text else []  # "34/1, 4th Floor" is an address


def level_of(text: str) -> float | None:
    """Which storey a title names: 0 is the ground floor, 1 the first, -1 the basement."""
    text = _in_figures(" ".join(text.lower().split()))
    if several := levels_of(text):
        return float(several[0])
    if not _FLOOR.search(text) or re.search(r"\bterrace floor|\bfloor (?:roof|slab)|"
                                            r"\bfloors? to floor", text):
        return None
    number = re.search(r"\b(\d{1,2})\s*(?:st|nd|rd|th)\b|\b(?:floor|level|lvl|storey|story)"
                       r"\s*[-:#]?\s*0*(\d{1,2})\b", text)
    if re.search(r"\b(?:basement|cellar)\b", text):
        deep = number or re.search(r"\b(?:basement|cellar)\s*[-:#]?\s*0*(\d)\b", text)
        return -float(next(g for g in deep.groups() if g)) if deep else -1.0
    if re.search(r"\bstilt\b", text):
        return -0.5
    if "mezzanine" in text:
        return 0.5
    if "penthouse" in text:
        return 90.0
    if re.search(r"\b(?:loft|attic)\b", text):
        return 80.0
    if re.search(r"\blower ground\b|\blgf\b", text):
        return -0.7
    if re.search(r"\bupper ground\b|\bugf\b", text):
        return 0.3
    for n, word in enumerate(_WORDS):
        if re.search(rf"\b{word}\b", text):
            return float(n)
    if number:
        return float(next(g for g in number.groups() if g))
    if re.search(r"\bg\.?\s?f\b|\b(?:lower|main|entry) (?:floor|level)\b", text):
        return 0.0
    if re.search(r"\bf\.?\s?f\b|\b(?:upper|typical) (?:floor|level)\b", text):
        return 1.0
    return None


def tidy_name(text: str) -> str:
    """'PROPOSED GROUND FLOOR PLAN' -> 'Ground floor'."""
    if len(several := levels_of(text)) > 1:
        whole = several[-1] - several[0] == len(several) - 1 and len(several) > 2
        return (f"Floors {several[0]} to {several[-1]}" if whole else
                "Floors " + ", ".join(map(str, several[:-1])) + f" and {several[-1]}")
    text = _RATIO.sub("", _AREA.sub("", text)) or text
    text = re.sub(r"^\W*\d+\s*(?:plan\s*[:.-]|[:.)])", " ", text, flags=re.I)
    if re.search(r"\bsite cum\b", text, re.I):
        text = re.sub(r"\bsite cum\b", " ", text, flags=re.I)
    name = re.sub(r"\bas (?=proposed|existing)|(?<=plan)\s+(?:up|dn)\b", " ", text, flags=re.I)
    name = re.sub(r"\b(?:proposed|existing|plan|layout|furniture|of|the|scale.*)\b", " ", name,
                  flags=re.I)
    name = re.sub(r"[^\w\s&(),+/-]|_", " ", name)
    name = " ".join(name.split()).strip(" -,/&(+")
    name = re.sub(r"^part\)\W*|(?<=\(part\))[^/]*$", "", name, flags=re.I)
    core = _STOREY.search(name)
    if core and not _PART.search(name[:core.start()]):
        name = name[core.start():]  # "Balcony", from the room beside it
    if core and not _PART.search(name):
        name = core[0]  # not the client or the road beside it
    short = re.sub(r"\bga\b|[\W\d_]", "", name, flags=re.I)
    if (len(name) <= 4 or len(short) == 2) and level_of(text) in (0, 1):  # G.F., 02 - FF GA
        name = _WORDS[int(level_of(text))] + " floor"
    return (name[:1].upper() + name[1:].lower())[:40] or "Floor"


def _is_title(text: str) -> bool:
    # "SITE CUM STILT FLOOR PLAN" is the lowest storey with the plot round it.
    own = re.sub(r"\bsite cum\b", "", text, flags=re.I)
    return (len(text) <= 60 and level_of(text) is not None and not SIDE_TITLE.search(own)
            and not _OTHER_SHEET.search(text) and not re.match(r"\s*\d+\s*[.)]\s", text))


def _titles(text: str) -> dict[float, str]:
    """The storeys that the lines of one page name, each with its title."""
    found: dict[float, str] = {}
    for line in text.splitlines():
        # Titles side by side come as one line.
        parts = [p for p in re.split(r"(?<=plan)\s+(?:1\s*:\s*\d+\s*)?", line, flags=re.I) if p]
        if sum(level_of(p) is not None for p in parts) < 2:
            parts = [line]
        if not any(_PLAN.search(p) and _is_title(p.strip()) for p in parts):
            parts = [m[0] for m in _BURIED.finditer(line)]
        for part in parts:
            if _PLAN.search(part) and _is_title(part.strip()):
                level = level_of(part)
                if level not in found or _AREA.search(found[level]):
                    found[level] = part.strip()
    plain = {level: t for level, t in found.items() if not _AREA.search(t)}
    return plain or found  # "First floor plan: 1500 sq ft" may stand in a list of areas


def floor_pages(content: bytes) -> list[dict]:
    """The page of every storey in a PDF set, lowest first."""
    import pypdfium2
    from pypdfium2 import raw

    found: dict[float, dict] = {}
    try:
        document = pypdfium2.PdfDocument(content)
        for number in range(min(len(document), MOST_PAGES)):
            sheet = document[number]
            titles = _titles(sheet.get_textpage().get_text_range())
            drawn = raw.FPDFPage_CountObjects(sheet.raw)
            if len(titles) > 3 and drawn < 1500:  # a list of all sheets
                continue
            for level, title in titles.items():
                # A page that names one storey shows it; others may only mention it in a table.
                # What will be built counts before what stands there today.
                # A whole floor on one page is better than its halves on two.
                rank = (bool(re.search(r"\bexisting\b", title, re.I)),
                        bool(re.search(r"\(\s*part\b", title, re.I)), len(titles))
                if level not in found or rank < found[level]["rank"]:
                    found[level] = {"page": number + 1, "name": tidy_name(title), "level": level,
                                    "times": max(1, len(levels_of(title))), "of": len(titles),
                                    "rank": rank}
    except Exception:  # the reader itself says what is wrong with a damaged file
        return []
    whole = {level + n for level, f in found.items() if f["times"] > 1 and not f["rank"][1]
             for n in range(1, f["times"])}
    found = {level: f for level, f in found.items() if level not in whole or not f["rank"][1]}
    for floor in found.values():
        del floor["rank"]
    return [found[level] for level in sorted(found)]


def own_levels(floors: list[dict]) -> list[list[int]]:
    """Which storeys every plan stands for, by its name: a floor of its own beats a typical one."""
    single = {level_of(f["name"]) for f in floors if f["times"] == 1}
    return [[n for n in levels_of(f"typical {f['name']}") if n not in single]
            if f["times"] > 1 else [] for f in floors]


def stacked(floors: list[dict]) -> list[tuple[int, str]]:
    """(plan, name) of every storey from the bottom up, for plans with a name and times.

    Floors 1, 3 and 5 stand between floors 2 and 4.
    """
    order = []
    for n, (floor, own) in enumerate(zip(floors, own_levels(floors))):
        first = level_of(floor["name"])
        levels = own if floor["times"] > 1 else [] if first is None else [first]
        if len(levels) != floor["times"]:
            order = []
            break
        order += [(level, n, f"{_ordinal(level)} floor" if floor["times"] > 1 else floor["name"])
                  for level in levels]
    if order and len({level for level, *_ in order}) == len(order) and [
            n for _, n, _ in sorted(order) if floors[n]["times"] == 1] == [
            n for n, f in enumerate(floors) if f["times"] == 1]:  # as the person ordered them
        return [(n, name) for _, n, name in sorted(order)]
    return [(n, f["name"] if f["times"] == 1 else f"{f['name']} {turn + 1}")
            for n, f in enumerate(floors) for turn in range(f["times"])]


def _ordinal(level: float) -> str:
    n = int(level)
    if n < len(_WORDS):
        return _WORDS[n].capitalize()
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def complete(floors: list[dict], areas: list[dict], page: int) -> list[dict]:
    """The storeys of the file together with the plans that were found on this page."""
    here: dict[float, dict] = {}
    for n, area in enumerate(areas):  # best first
        if area["level"] is not None and area["level"] not in here:
            here[area["level"]] = {"page": page, "name": area["name"], "level": area["level"],
                                   "times": area["times"], "area": n}
    nameless = any(area["level"] is None for area in areas) or not areas
    others = [f for f in floors if f["page"] != page or (f["level"] not in here and nameless)]
    taken = {f["level"] for f in others}
    every = others + [f for level, f in here.items() if level not in taken]
    # "Floors 1 to 13" on one page and a second floor on another: that is another building.
    inside = {(f["page"], n) for f in every if f["times"] > 2
              for n in levels_of(f"typical {f['name']}")[1:-1]}
    every = [f for f in every if f["times"] > 1 or not any(
        n == f["level"] and page != f["page"] for page, n in inside)]
    if sum(f["times"] for f in every) < 2:
        return []
    for floor, own in zip(every, own_levels(every)):  # "1st to 4th floor" beside a 4th floor
        if floor["times"] > 1:
            floor["times"] = max(1, len(own))
    return sorted(every, key=lambda f: f["level"])


def _on_one_side(areas: list[dict], titles: list) -> list[tuple[float, int, int]]:
    """Plans in rows above each other: every title stands under its plan, or every one above it.

    A title between two plans is near to both, so the sheet as a whole has to decide. A plan
    may have no title, as a section between the plans has none that names a storey.
    """
    best: list[tuple[float, int, int]] = []
    if len(areas) < 2:
        return best
    for side in (1, 3):
        every = []
        for n, area in enumerate(areas):
            x0, y0, x1, y1 = area["box"]
            tall, edge = y1 - y0, area["box"][side]
            for m, (_, at) in enumerate(titles):
                off = (at[1] - edge) * (1 if side == 3 else -1)
                beside = max(x0 - at[0], 0, at[0] - x1)  # wider on paper than its walls
                if beside <= 0.25 * (x1 - x0) and -0.05 * tall <= off <= 0.6 * tall:
                    every.append((abs(off) + 2 * beside, n, m))
        pairs: list[tuple[float, int, int]] = []
        for off, n, m in sorted(every):
            if all(n != p[1] and m != p[2] for p in pairs):
                pairs.append((off, n, m))
        if (-len(pairs), sum(p[0] for p in pairs)) < (-len(best), sum(p[0] for p in best)):
            best = pairs
    # One title alone, or titles for less than half of the plans, prove no habit.
    return best if len(best) >= 2 and 2 * len(best) >= len(areas) else []


def name_areas(items: list[Item], areas: list[dict]) -> None:
    """Give every plan on a sheet the name of its storey, when a title says it."""
    titles = [(i.text.strip(), i.text_center()) for i in items
              if i.kind == "text" and _is_title(i.text.strip())]
    titles = [t for t in titles if not _AREA.search(t[0])] or titles
    # A bare "FIRST FLOOR" may stand in a table of areas; a real title beats it.
    # "Proposed floor plans" in the title block names no storey.
    titles = [t for t in titles if level_of(t[0]) is not None] or titles
    titles = [t for t in titles if _PLAN.search(t[0])] or titles
    for area in areas:
        area["name"], area["level"], area["times"] = "", None, 1

    # The title stands under the whole drawing, which may be wider than its walls.
    sheets = [area.pop("sheet", area["box"]) for area in areas]

    def away(n, at):
        x0, y0, x1, y1 = sheets[n]
        return float(np.hypot(max(x0 - at[0], 0, at[0] - x1), max(y0 - at[1], 0, at[1] - y1)))

    # A plan drawn inside a wider site plan has its title far from its own walls.
    pairs = _on_one_side(areas, titles) + sorted(
        (away(n, at), n, m) for n, area in enumerate(areas)
        for m, (_, at) in enumerate(titles)
        if len(areas) == 1 or away(n, at) <= 0.6 * max(
            area["box"][2] - area["box"][0], area["box"][3] - area["box"][1])
    )
    used = set()
    for _, n, m in pairs:
        if areas[n]["level"] is None and m not in used:
            used.add(m)
            title = titles[m][0]
            areas[n].update(name=tidy_name(title), level=level_of(title),
                            times=max(1, len(levels_of(title))))
