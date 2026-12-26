"""An objection letter as a list of objections, each with what it asks for in figures.

Read by rules, on this computer. What a letter says is kept word for word; a part whose subject is
not recognised is shown as such and never dropped. English, and Gujarati that is typed (not
scanned), as offices in Gujarat write both.
"""

import io
import re
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from xml.etree import ElementTree

from .. import pages
from ..model import DrawingError

MOST_PAGES, MOST_WORDS, MOST = 30, 200_000, 150
DOUBT = 0.8  # below this the reader of scans is not sure of a line

# What an objection can be about. ``how``: on the plan it can be measured there, on the plot it
# follows from the plot and the rules, in the drawing something is missing or wrong on the sheet,
# and a paper has to be handed in.
PLAN, PLOT, SHEET, PAPER = "plan", "plot", "sheet", "paper"
TOPICS: dict[str, tuple[str, str, str]] = {
    # key: (title, how, words)
    "stair": (
        "Stair",
        PLAN,
        r"stair ?(?:case|way|s)?|flight|treads?|(?<!wet )(?<!dry )risers?|dadar|સીડી|દાદર",
    ),
    "vent": (
        "Ventilation of toilets",
        PLAN,
        r"(?:bath|latrine|toilet|w\.?c\.?|urinal)s?\b[^.;]*\bopen(?:s|ing)? (?:in)?to|"
        r"airing|exhaust|"
        r"(?:toilet|bath ?room|bath|w\.?c\.?|urinal)s?\b~\b(?:ventilat\w*|openable|window|"
        r"duct|shaft|o\.?t\.?s\.?)|(?:ventilat\w*|openable|window|duct|shaft|o\.?t\.?s\.?)\b"
        r"~\b(?:toilet|bath ?room|bath|w\.?c\.?|urinal)s?\b|ventilation shaft|ventilators?|"
        r"(?:શૌચાલય|ટોયલેટ|બાથરૂમ|સંડાસ)~(?:હવા|બારી|વેન્ટ|ventilat\w*)",
    ),
    "light": (
        "Light and air of rooms",
        PLAN,
        r"(?:dormer|skylight)|for light|daylight|borrowed light|window|"
        r"light(?:ing)? and (?:air|ventilation)|natural light|day ?light|ventilat\w*|"
        r"window (?:area|opening|size)s?|openings?|aeration|windows?|"
        r"હવા ?ઉજાસ|વેન્ટિલેશન|બારી\w*|પ્રકાશ",
    ),
    "room": (
        "Size of a room",
        PLAN,
        r"(?:clear )?(?:room|class ?room) width|(?:room|bedroom|kitchen) (?:area|size)|"
        r"sleeping room|"
        r"(?:habitable|bed|living|drawing|dining|store|study|pooja|servant)[ -]?(?:room|hall)?s?"
        r"\b~\b(?:area|size|width|small|sq)|"
        r"(?:room|kitchen|toilet|bath|hall)s?\b~\b(?:area|size|width|carpet|small|sq)|"
        r"(?:size|area|width) of (?:the )?(?:\w+ ){0,3}\w*(?:room|kitchen|toilet|bath|hall|w\.?c)|"
        r"(?:રૂમ|ઓરડા|રસોડા|રસોડું)\w*~(?:ક્ષેત્રફળ|માપ|પહોળાઈ|સાઈઝ)",
    ),
    "headroom": (
        "Clear height",
        PLOT,
        r"soffit~(?:clear\w*|height)|(?:clear )?head ?(?:space|way)|clear height|"
        r"(?:clear|floor|ceiling|room|storey|plinth|parapet|head) ?(?:to \w+ |floor to \w+ )?"
        r"(?:height|room)|height of (?:the )?(?:room|floor|plinth|parapet|stilt|basement|"
        r"cabin)|નીચે\s(?:\S+\s)?(?:ઊંચાઈ|ઉંચાઈ)|plinth|parapet|ઓરડાની ઊંચાઈ|પ્લીન્થ",
    ),
    "entry": (
        "Width of a door",
        PLAN,
        r"clear door|door (?:opening|leaf|width)|પ્રવેશદ્વાર\S*|"
        r"(?:accessible )?(?:main |entrance |front |entry |exit |toilet |bath )?doors?\b~"
        r"\b(?:width|wide|"
        r"size|clear)|(?:width|size|opening) of (?:the )?(?:\w+ ){0,3}doors?|doors?|(?:mai"
        r"n|front) entrance|"
        r"દરવાજા\w*",
    ),
    "passage": (
        "Width of a passage",
        PLAN,
        r"passages?|corridors?|lobby|lobbies|common circulation|પેસેજ|કોરિડોર|લોબી",
    ),
    "margin": (
        "Margin to the plot line",
        PLOT,
        r"ખુલ્લી જગ્યા|open strip|clear strip|"
        r"clear strip|(?:plot|boundary|compound) line|strip of (?:land|\d)|margins?|set[ -"
        r"]?backs?|marginal|open space (?:on|at|to|along)|(?:front|rear|side) "
        r"open(?: space)?|road ?side open|building line|માર્જિન(?!માં)|માર્જીન\w*|ખુલ્લી જગ્યા",
    ),
    "projection": (
        "Balcony or projection in a margin",
        PLOT,
        r"projections?|projecting|chh?ajj?as?|overhangs?|cantilever\w*|weather shed|canopy|"
        r"balcon(?:y|ies)|પ્રોજેક્શન|છજ્જા|છજ્જું|બાલ્કની",
    ),
    "height": (
        "Height of the building",
        PLOT,
        r"(?:building|total|overall|permissible|maximum|proposed) height|height of (?:the )?"
        r"(?:proposed )?(?:building|structure)|height\b~\b(?:road|exceed\w*|permissible)|"
        r"number of (?:floors|storeys)|(?:extra|additional) floor|heights?|(?:બાંધકામ|મકાન|બિલ્ડીંગ|"
        r"બિલ્ડિંગ)ની ઊંચાઈ|ઊંચાઈ|ઉંચાઈ",
    ),
    "fsi": (
        "FSI",
        PLOT,
        r"મળવાપાત્ર|"
        r"f\.? ?s\.? ?i\b\.?|floor space index|f\.?a\.?r\b\.?|floor area ratio|built[ -]?up area|"
        r"chargeable|એફ\.? ?એસ\.? ?આઈ\.?|બિલ્ટ ?અપ",
    ),
    "coverage": (
        "Ground covered",
        PLOT,
        r"foot ?print|(?:built[ -]?up )?area (?:\w+ ){0,3}?(?:at|on|of) (?:the )?ground(?!"
        r" floor (?:plan|room))|ground (?:floor )?(?:built[ -]?up )?area|ground cover\w*|p"
        r"lot cover\w*|site cover\w*|coverage",
    ),
    "parking": (
        "Parking",
        PLOT,
        r"parkings?|car ?parks?|cars?\b|parking bays?|car spaces?|two[ -]?wheelers?|ramps?"
        r" (?:to|for|of) (?:the )?(?:basement|"
        r"parking|cellar)|driveway|પાર્કિંગ|પાર્કીંગ",
    ),
    "common": ("Common plot", PLOT, r"common (?:plot|open)|c\.? ?o\.? ?p\b\.?|કોમન ?પ્લોટ"),
    "road": (
        "Road and use",
        PLOT,
        r"street (?:width|line)|turning (?:head|circle|radius)|road ends|carriage ?way|"
        r"(?:width of (?:the )?)?(?:abutting |approach |existing |public |access )?road (?:width|"
        r"widening|line)|width of (?:the )?(?:\w+ )?road|approach road|access road|zon(?:e|ing)\b|"
        r"land use|use (?:is |are )?(?:not|cannot) (?:be )?(?:permi|admiss|allow|accept)"
        r"\w*|(?:retail|"
        r"commercial|residential|industrial|workshop|shop|proposed) use\b|road\b~\b(?:metr"
        r"es?|mt|m) wide|ઝોન|રસ્ત(?!\S*\s*તરફ)\S*|રોડ(?:ની)?\s*પહોળ\S*",
    ),
    "ramp": (
        "Access for people with disabilities",
        PLOT,
        r"ramps?|disab\w*|handicap\w*|physically challenged|wheel ?chairs?|barrier[ -]free|"
        r"accessib\w*|differently[ -]abled|divyang\w*|દિવ્યાંગ|રેમ્પ|રેમ્પ",
    ),
    "lift": ("Lift", PLOT, r"lifts?|elevators?|લિફ્ટ|લીફ્ટ"),
    "fire": (
        "Fire safety",
        PAPER,
        r"hose ?reels?|escape route|evacuat\w*|fire ?rated|assembly (?:space|point|area)|"
        r"extinguishers?|hydrants?|appliance|"
        r"fire\b[ -]?(?:n\.?o\.?c\.?|safety|escape|officer|department|dept|tender|fighting|tank|"
        r"exit|lift|opinion|prevention|brigade|consultant|service)?s?|refuge|sprinklers?|"
        r"ફાયર|અગ્નિ\w*",
    ),
    "water": (
        "Rain water",
        PLOT,
        r"run ?-?off|roof water|soak ?away|"
        r"storm ?water|water harvest|rain[ -]?water|percolat\w*|recharg\w*|harvest\w*|વરસા"
        r"દી|પરકોલેશન|રીચાર્જ",
    ),
    "tank": (
        "Water tank, septic tank and drains",
        PLOT,
        r"chambers?|drain is|drain lines?|"
        r"(?:water|septic|underground|over ?head|soak)[ -]?(?:\w+ )?(?:tank|pit)s?|soak ?"
        r"(?:pit|well)s?|"
        r"drain(?:age|s)?|sewer\w*|manholes?|પાણીની ટાંકી|ખાળ ?કૂવો|ગટર|ડ્રેનેજ",
    ),
    "solar": ("Solar energy", PLOT, r"solar|photo ?voltaic|p\.?v\.? panels?|સોલાર|સોલર"),
    "tree": ("Trees", PLOT, r"trees?|plantation|green (?:cover|area)|વૃક્ષ\w*|ઝાડ"),
    "line": (
        "Electric line",
        PLOT,
        r"(?:high|low|extra)[ -]tension|h\.? ?t\.? line|electric(?:al|ity)? (?:line|pole|company|"
        r"wire)s?|overhead (?:line|wire)s?|transformer|substation|sub-station|વીજ\w*",
    ),
    "telecom": (
        "Telecom room",
        PLOT,
        r"telecom~|telecom\w*|in[ -]building solution|optical fib\w*",
    ),
    "size": (
        "Written sizes",
        SHEET,
        r"metric|dimensioning|internal sizes?|"
        r"dimensions?|(?:sizes?|measurements?) (?:are |is )?(?:not |also not )(?:shown|given|"
        r"written|mentioned|marked)|figured|dimensioned|માપ\s(?:\S+\s){0,3}(?:દર્શાવ|લખ|બતાવ)\S*",
    ),
    "name": (
        "Names of rooms",
        SHEET,
        r"name (?:the|each|every|all)|(?:જગ્યા|રૂમ)\S* (?:\S+ )?ઉપયોગ|"
        r"(?:user?|purpose|function) of (?:the |each |every )?(?:\w+ )?(?:room|space|area|"
        r"portion)s?|ઉપયોગ|નામ લખ|(?:room|space|use of (?:each |the )?(?:room|space)|unit)"
        r"s?\b~\b(?:name|label|"
        r"named|labelled|nomenclature|not mentioned|specified)|(?:name|label|nomenclature|use) of "
        r"(?:the |each |every |all )?(?:room|space|floor)s?",
    ),
    "north": (
        "North arrow",
        SHEET,
        r"(?<!on )(?<!on the )(?<!towards )north(?!ern)(?![ -](?:side|road|zone|boundary|e"
        r"ast|west|margin|"
        r"plot))|orientation of (?:the )?(?:plan|plot)|ઉત્તર દિશા",
    ),
    "scale": (
        "Scale of the drawing",
        SHEET,
        r"\b1 ?: ?(?:50|100|200|250|500|1000)\b|"
        r"(?:drawing |to )?scales?|સ્કેલ",
    ),
    "view": (
        "Section or elevation",
        SHEET,
        r"cut (?:a |the )?section|cutting plane|section (?:mark|line)s?|દેખાવ|આડછેદ|"
        r"આગળનું દૃશ્ય|"
        r"longitudinal section|section (?:is|are|of|taken|drawing|sheet)|sections?(?=\s+["
        r"\u0a80-\u0aff])|(?:cross |longitudinal |typical )?sections? (?:[a-z][ -]*[a-z]?"
        r"'? |through|drawing|and|"
        r"is|are|not|plan|line)|sectional|elevations?|terrace plan|foundation plan|સેક્શન|એલિવેશન",
    ),
    "site": (
        "Site or key plan",
        SHEET,
        r"(?:site|key|index|location|lay ?out|block|service|landscape|parking) plans?|સાઈટ"
        r" ?પ્લાન|કી ?પ્લાન|"
        r"લેઆઉટ ?પ્લાન",
    ),
    "table": (
        "Area table",
        SHEET,
        r"(?:floor ?wise|area) (?:statement|table|break ?up)|પત્રક|"
        r"area (?:statement|table|chart|abstract|break-?up|calculation|details|schedule|di"
        r"agram)s?|schedule of (?:doors?|"
        r"openings?|windows?|areas?)|(?:door|window|opening)s? (?:and window )?schedule|ca"
        r"rpet area "
        r"(?:statement|table)|એરિયા (?:ટેબલ|પત્રક)|ક્ષેત્રફળ પત્રક",
    ),
    "match": (
        "Drawings do not agree",
        SHEET,
        r"મેળ (?:બેસાડ|ખાત)\S*|"
        r"differ(?:s|ent)?\b|not (?:the )?same|reconcile|સરખ|mis-?match\w*|does not (?:mat"
        r"ch|tally|agree|correspond)|do not (?:match|tally|agree|"
        r"correspond)|not (?:matching|tallying|tallied)|discrepanc\w*|contradict\w*|"
        r"inconsisten\w*|મેળ ખાત\S*|મળત\S*\sનથી|તફાવત",
    ),
    "colour": (
        "Colours and layers",
        SHEET,
        r"wash\b|hatch\w*|distinguish\w*|legend|"
        r"રંગ\S*|colou?r(?:s|ed|ing| code| scheme)?|layers?|line ?type|title block|file format|"
        r"auto ?dcr|legible|readable|blurred",
    ),
    "owner": (
        "Ownership papers",
        PAPER,
        r"property (?:extract|papers?)|(?:present|lawful|registered) (?:holder|owner)|"
        r"co-?owners?|સહમાલિક\S*|7 ?/ ?12\b|ઉતારો|"
        r"property cards?|patta|khata|sale (?:deed|document|agreement)|allotment|transfer "
        r"order|lease|possession (?:letter|receipt)|conveyance|owner ?ship|7 ?/ ?12|8[ -]?"
        r"a\b|property card|sale deed|title (?:clear\w*|deed|report|"
        r"certificate)|index[ -]?(?:2|ii)|village form|power of attorney|co-?owner|legal heir|"
        r"revenue record|૭ ?/ ?૧૨|માલિકી|દસ્તાવેજ|પ્રોપર્ટી કાર્ડ|મિલકત",
    ),
    "zoning": (
        "Land and planning certificates",
        PAPER,
        r"હુકમ|બિન ?ખેતી|zone (?:part )?plan|(?:planning|land|zone) use certificate|"
        r"amalgamation order|"
        r"zoning (?:extract|plan|map)|(?:change|conversion) of (?:land )?use|land use cert"
        r"ificate|conversion order|village map|part plan|layout (?:order|approval)|n\.? ?a"
        r"\.? (?:order|permission)|non[ -]agri\w*|zoning certificate|part plan|"
        r"f[ -]?form|form[ -]?f\b|t\.? ?p\.? (?:remarks?|scheme|opinion|certificate)|"
        r"measurement sheet|d\.?i\.?l\.?r|(?:approved|sanctioned) lay ?out|sub-? ?division|"
        r"amalgamation|બિન ?ખેતી|એફ ?ફોર્મ|ઝોનીંગ|ઝોનિંગ",
    ),
    "noc": (
        "No objection certificate",
        PAPER,
        r"clearance of (?:the )?(?:\w+ )?officer|no[ -]objection|clearance letter|"
        r"no objection from|clearance certificate|clearance (?:from|of) (?:the )?(?!\d)\w+|n\.?"
        r" ?o\.? ?c\b\.?|no[ -]objection certificate|airport|aviation|environment\w* (?:clear"
        r"\w*|impact)|pollution|heritage|archaeolog\w*|railway|defen[cs]e|society permission|"
        r"consent (?:letter|of)|એન\.? ?ઓ\.? ?સી\.?|ના ?વાંધા",
    ),
    "structure": (
        "Structural papers",
        PAPER,
        r"crane|girder|load calculations?|checked calculations?|"
        r"load(?:ing)? (?:carrying|bearing)|(?:truss|roof|beam|column|foundation|structura"
        r"l) (?:\w+ )?(?:calculations?|design)|stability (?:undertaking|report)|foundation"
        r" design|structur\w*~(?:stability|certificate|design|report|drawing|engineer)|soil (?:"
        r"test|report|investigation)\w*|geo-?technical|earth ?quake|seismic|stability "
        r"certificate|સ્ટ્રક્ચર\w*|જમીન ચકાસણી",
    ),
    "sign": (
        "Signatures and licences",
        PAPER,
        r"renewed copy|expired|unsigned|"
        r"(?<!north )(?<!exit )sign(?:ed|ature|atures|s)?\b|seal|stamp(?:ed)?\b(?! duty)|licen[cs]e"
        r"\w*|registration|"
        r"registered (?:architect|engineer|developer|person)|undertakings?|affidavits?|indemnity|"
        r"notari[sz]ed|appointment letter|સહી|સિક્કા|લાયસન્સ|બાંહેધરી|સોગંદનામ\w*",
    ),
    "fee": (
        "Fees",
        PAPER,
        r"cess|ફી ?ભર|fees?\b|charges?\b|payment|paid|challan|deposit|development charge|t"
        r"ax (?:bill|receipt|"
        r"dues)|dues|ફી\b|ચાર્જ\w*|વેરા\w*|ભરપાઈ",
    ),
}
_ON = r"(?:[^.;]|\.(?=\d))*"  # the rest of a sentence, over the point of a number
_WORDS = {
    k: re.compile(rf"(?<![a-z])(?:{t[2].replace('~', _ON)})(?![a-z])", re.I)
    for k, t in TOPICS.items()
}
# Where two fit the same words, the narrow one is meant.
_OVER = {
    "telecom": ("room", "light", "size"),
    "vent": ("light", "room"),
    "parking": ("ramp", "road"),
    "headroom": ("height", "room"),
    "stair": ("light",),
    "projection": ("margin",),
    "margin": ("road", "height"),
    "table": ("fsi", "light", "entry", "room"),
    "fire": ("noc", "lift", "stair"),
    "site": ("parking", "tree"),
    "zoning": ("road", "noc"),
    "ramp": ("lift",),
    "height": ("road",),
    "name": ("room", "road"),
    "structure": ("sign", "match"),
    "entry": ("light", "passage"),
    "passage": ("room", "light"),
    "fsi": ("height",),
    "road": ("height",),
    "line": ("noc", "margin"),
    "lift": ("size",),
    "tank": ("site",),
    "common": ("site",),
    "owner": ("sign",),
    "coverage": ("fsi",),
}


@dataclass
class Asked:
    """One thing that is asked for: a subject, and the figures that belong to it."""

    topic: str
    words: str
    need: float | None = None  # metres, square metres, a number or a part of one
    have: float | None = None
    unit: str = ""  # m, sq m, %, or "" for a plain number
    most: bool = False  # the figure is the most that is allowed, not the least
    rooms: list[str] = field(default_factory=list)
    side: str = ""
    floor: str = ""
    axis: str = ""  # wide or long
    guess: bool = False  # nothing says whether the figure is asked for or shown


@dataclass
class Objection:
    number: str
    text: str  # as it stands in the letter
    asks: list[Asked] = field(default_factory=list)
    clauses: list[str] = field(default_factory=list)
    doubtful: bool = False  # a scan that was hard to read

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Letter:
    objections: list[Objection]
    before: str = ""  # what stands above the first objection
    after: str = ""
    read: str = "text"  # or scan
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "objections": [o.to_dict() for o in self.objections],
            "before": self.before,
            "after": self.after,
            "read": self.read,
            "notes": self.notes,
        }


# --------------------------------------------------------------------------- #
# From a file to lines
# --------------------------------------------------------------------------- #


def lines_of(
    content: bytes, name: str, stop: Callable = lambda: None
) -> tuple[list[tuple[str, float]], str]:
    """Every line with how sure its reading is, and how it was read."""
    if content[:5] == b"%PDF-" or b"%PDF-" in content[:1024]:
        return _pdf(content, stop)
    if content[:2] == b"PK":
        return [(t, 1.0) for t in _word(content)], "text"
    if name.lower().endswith((".txt", ".text", ".md", ".eml")):
        for code in ("utf-8-sig", "utf-16", "cp1252"):
            try:
                if code == "utf-16" and content[:2] not in (b"\xff\xfe", b"\xfe\xff"):
                    continue
                return [(t, 1.0) for t in content.decode(code).splitlines()], "text"
            except UnicodeError:
                continue
        raise DrawingError("This text file could not be read.")
    from ..paper import sheet

    return _seen(sheet.open_picture(content)), "scan"


def _pdf(content: bytes, stop: Callable) -> tuple[list[tuple[str, float]], str]:
    out, read, found = [], "text", []
    try:
        with pages.opened(content) as doc:
            if len(doc) > MOST_PAGES:
                raise DrawingError(
                    f"This PDF has {len(doc)} pages. Give the letter alone, up to "
                    f"{MOST_PAGES} pages."
                )
            for page in doc:
                words = page.get_textpage()
                if len(re.sub(r"\s", "", words.get_text_range())) > 40:
                    found.append(_typed(words))
                else:
                    found.append(_gray(page, min(200 / 72, 3200 / max(page.get_size()))))
    except pages.BROKEN as exc:
        raise DrawingError(
            "This PDF could not be opened. It may be damaged or locked with a password."
        ) from exc
    for page in found:
        if isinstance(page, list):
            out += [(t, 1.0) for t in page]
        else:
            stop()
            read = "scan"
            out += _seen(page)
        out.append(("", 1.0))
    return out, read


def _gray(page, scale: float):
    import numpy as np

    picture = np.asarray(page.render(scale=scale, grayscale=True).to_numpy())
    return picture[:, :, 0].copy() if picture.ndim == 3 else picture.copy()


def _typed(page) -> list[str]:
    """The lines of a PDF page as they stand on the paper, so that a row of a table is one line."""
    whole = page.get_text_range().replace("\r\n", "\n").replace("\ufffe", "-")
    pieces = []
    for n in range(min(page.count_rects(), 5000)):
        a, low, b, top = page.get_rect(n)
        text = page.get_text_bounded(a, low, b, top).replace("\ufffe", "-")
        if text := " ".join(text.split()):
            pieces.append((text, 1.0, a, b, -(low + top) / 2, top - low))
    letters = [len(re.sub(r"\s", "", t)) for t in (whole, "".join(p[0] for p in pieces))]
    if not pieces or abs(letters[0] - letters[1]) > 0.02 * letters[0] + 2:
        return whole.splitlines()  # text in odd places: better in the order of the file
    return [t for t, _ in _lines(pieces)]


def _seen(gray) -> list[tuple[str, float]]:
    """The writing of a picture as lines from top to bottom."""
    from ..paper import words

    return _lines(
        [
            (
                w.text,
                w.sure,
                w.middle[0] - w.wide / 2,
                w.middle[0] + w.wide / 2,
                w.middle[1],
                w.high,
            )
            for w in words.read(gray)
            if not w.upright
        ]
    )


def _lines(pieces: list[tuple]) -> list[tuple[str, float]]:
    """Pieces of writing (text, sure, left, right, middle, high) joined to lines. The columns of a
    table are kept apart by a bar, and an empty line stands for a gap."""
    if not pieces:
        return []
    high = sorted(p[5] for p in pieces)[len(pieces) // 2]
    rows: list[list] = []
    for p in sorted(pieces, key=lambda p: p[2]):
        # A page lies a little askew, so the piece just before says best where the line runs.
        near = [r for r in rows if abs(r[-1][4] - p[4]) < 0.55 * high and r[-1][3] < p[2] + high]
        if near:
            min(near, key=lambda r: abs(r[-1][4] - p[4])).append(p)
        else:
            rows.append([p])
    rows.sort(key=lambda r: sum(p[4] for p in r) / len(r))
    out, last = [], None
    for row in rows:
        y = sum(p[4] for p in row) / len(row)
        if last is not None and y - last > 2.6 * high:
            out.append(("", 1.0))
        last = y
        text = row[0][0]
        for a, b in zip(row, row[1:]):
            gap = b[2] - a[3]
            text += (" | " if gap > 1.2 * high else " " if gap > 0.08 * high else "") + b[0]
        out.append((text, min(p[1] for p in row)))
    return out


def _word(content: bytes) -> list[str]:
    """The paragraphs of a Word file."""
    tag = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as pack:
            info = pack.getinfo("word/document.xml")
            if info.file_size > 30_000_000:
                raise DrawingError("This Word file is too large for a letter.")
            data = pack.read(info)
        if b"<!DOCTYPE" in data[:2000] or b"<!ENTITY" in data:
            raise ValueError("not plain")
        root = ElementTree.fromstring(data)
    except (
        KeyError,
        ValueError,
        LookupError,
        NotImplementedError,
        RuntimeError,
        EOFError,
        zlib.error,
        zipfile.BadZipFile,
        ElementTree.ParseError,
    ) as exc:
        raise DrawingError(
            "This file is no Word document. Use a PDF, a photo, Word or text."
        ) from exc
    count: dict[str, int] = {}

    def said(p) -> str:
        text = "".join(
            t.text or ""
            if t.tag == tag + "t"
            else " "
            if t.tag in (tag + "tab", tag + "br")
            else ""
            for t in p.iter()
        )
        number = p.find(f"{tag}pPr/{tag}numPr")
        if number is not None and text.strip():  # Word keeps the numbers of a list apart
            ids = [number.find(tag + n) for n in ("numId", "ilvl")]
            key, level = (i.get(tag + "val") if i is not None else "0" for i in ids)
            if level == "0":
                count[key] = count.get(key, 0) + 1
                text = f"{count[key]}. {text}"
            else:
                text = f"- {text}"
        return text

    out = []

    def go(node) -> None:
        for part in node:
            if part.tag == tag + "p":
                out.append(said(part))
            elif part.tag == tag + "tr":
                cells = [[said(p) for p in c.iter(tag + "p")] for c in part.iter(tag + "tc")]
                cells = [[t for t in c if t.strip()] for c in cells]
                full = [c for c in cells if c]
                # A table with one column is a frame round the letter, any other a list in rows.
                out.extend(full[0] if len(full) == 1 else [" | ".join(" ".join(c) for c in full)])
            else:
                go(part)

    go(root)
    return out


# --------------------------------------------------------------------------- #
# From lines to objections
# --------------------------------------------------------------------------- #

_DIGITS = str.maketrans("૦૧૨૩૪૫૬૭૮૯", "0123456789")
_LEAD = (
    r"(?:sr\.? ?no\.?|no\.?|point|query|objection|remark|item|obs(?:ervation)?\.?|વાંધા ?નં\.?)"
    r"\s*(?:no\.?\s*)?"
)
# The ways in which a list is numbered. Which one a letter uses shows when its numbers count on.
_STYLES = {
    "point": re.compile(rf"^(?:{_LEAD})?(\d{{1,2}})\s*[.:/-]+\s*(?=\D)", re.I),
    "bracket": re.compile(rf"^(?:{_LEAD})?[(\[]?\s*(\d{{1,2}})\s*[)\]][.:-]?\s*", re.I),
    "word": re.compile(rf"^{_LEAD}(\d{{1,2}})\s+", re.I),
    "bare": re.compile(r"^(\d{1,2})(?:[ |]+(?=[A-Z\u0a80-\u0aff])|(?=[A-Z][A-Za-z]{2}))"),
    "letter": re.compile(r"^\(?([a-z])\s*[.)]+\s*"),
    "capital": re.compile(r"^\(?([A-Z])\s*[.)]+\s*"),
    "roman": re.compile(r"^\(?([ivx]{1,5})\s*[.)]+\s*"),
    "Roman": re.compile(r"^\(?([IVXl]{1,5})\s*[.)]+\s*"),
    "consonant": re.compile(r"^\(?([કખગઘચછજઝટઠડઢતથદ])\s*[.)]+\s*"),
    "vowel": re.compile(r"^\(?([અબકડઇફ])\s*[.)]+\s*"),
}
_PAIR = re.compile(  # 3a) 3(a) 3.1 A-1
    r"^\(?(\d{1,2}|[A-Z])\s*[-.]?\s*\(?([a-z]|[\u0a85-\u0ab9]|\d{1,2})\s*(?:[.):]+\s*|\s+(?=\S))"
)
_DOT = re.compile(r"^[•▪●○◦➢✓\uf0b7*—–-]\s*(?=[^\s-])")
_RULE = re.compile(r"^[-=_*.~ |]{4,}$")
_PAGE = re.compile(
    r"\bpage\s*(?:no\.?\s*)?\d+(?:\s*(?:of|/)\s*\d+)?|પાન ?નં|^\d+ ?/ ?\d+$|contd\.?\)?$", re.I
)
_END = re.compile(
    r"^(?:you are (?:therefore |hereby |requested|advised|directed|informed)|(?:hence|ther"
    r"efore|thus|"
    r"accordingly|so|in view of)\b|kindly (?:comply|submit the (?:revised|compliance)|re-?"
    r"submit|do the "
    r"needful)|please (?:comply|re-?submit|reply|submit (?:the )?(?:revised|compliance))|t"
    r"he above|above "
    r"(?:mentioned )?(?:points|objections|queries|remarks)|all (?:the )?above|yours |thanking|"
    r"with regards|regards|sd/?-?|n\.?b\.?\b|note ?:|if (?:the )?(?:compliance|reply|you fail)|"
    r"failing which|(?:upload |the )?compliance|comply |time (?:allowed|limit)|return (?:t"
    r"he )?corrected|"
    r"the file (?:will|shall)|(?:digitally|e-?) ?-?signed|checked by|countersigned|true (?"
    r":copy|extract)|"
    r"(?:assistant|deputy|dy\.?|asst\.?|junior|chief|city|town) (?:town |city |municipal |"
    r"development )*(?:planner|engineer|officer|commissioner|inspector)|copy to|encl|date ?:|"
    r"place ?:|આપનો|ઉપરોક્ત|ઉપર મુજબ|દિન \d|સહી ?/)",
    re.I,
)
_TERM = re.compile(
    r"\b(?:\d+|thirty|fifteen|seven|sixty) ?(?:\(\w+\) )?days\b|\d+ ?દિવસ|દિન ?\d", re.I
)
_HEAD = re.compile(
    r"^\s*(?:sr\.? ?(?:no|[A-Z])|s[.l]*\.? ?no|subject|sub\.? ?:|ref|to,?$|dear|sir|respected|"
    r"objections? ?:?$|remarks? ?:?$|quer(?:y|ies) ?:?$|description|વિષય|સંદર્ભ)",
    re.I,
)


def _value(style: str, text: str) -> int:
    if style in ("consonant", "vowel"):
        return {"consonant": "કખગઘચછજઝટઠડઢતથદ", "vowel": "અબકડઇફ"}[style].index(text) + 1
    if style in ("roman", "Roman"):
        n = [{"i": 1, "v": 5, "x": 10}[c] for c in text.replace("l", "i").lower()]
        return sum(-v if v < max(n[k + 1 :], default=0) else v for k, v in enumerate(n))
    return int(text) if text.isdigit() else ord(text.lower()) - 96


def split(lines: list[tuple[str, float]]) -> Letter:
    """The objections one by one. Numbers and dots at the start of a line part them."""
    rows = _without_pages(
        [
            (
                re.sub(
                    r"[ \t\u00a0]*\t[ \t\u00a0]*|[ \u00a0]{2,}", " | ", t.translate(_DIGITS).strip()
                ),
                s,
            )
            for t, s in lines
        ]
    )
    marks = _marks(rows)
    out = Letter([])
    before, after, now, ended, gap = [], [], None, False, False
    for (text, sure), mark in zip(rows, marks):
        if not text:
            gap = True
            continue
        if mark:
            ended = False
            now = Objection(mark[0], mark[1], doubtful=sure < DOUBT)
            out.objections.append(now)
        elif now is None:
            before.append(text)
        elif (
            ended
            or _END.match(text)
            or _TERM.search(text)
            and re.search(r"[.;:)]$", now.text)
            or gap
            and re.search(r"[.;:)]$", now.text)
        ):
            ended = True
            after.append(text)
        elif not _HEAD.match(text) or _topics(text):
            now.text += ("" if now.text.endswith("-") else " ") + text
            now.doubtful |= sure < DOUBT
        gap = False
    if not out.objections:
        out.objections, before, after = _loose(rows)
    out.objections = [o for n, o in enumerate(out.objections) if not _title(n, out.objections)]
    out.before, out.after = "\n".join(before), "\n".join(after)
    return out


def _title(n: int, every: list[Objection]) -> bool:
    """ "3. Correct the following:" with parts below it says nothing by itself."""
    o = every[n]
    parts = n + 1 < len(every) and re.match(
        re.escape(o.number) + r"[^0-9]", every[n + 1].number.lstrip("( ")
    )
    return (
        bool(parts)
        and not _figures(o.text)
        and (
            o.text.rstrip().endswith((":", ":-", "-"))
            or len(o.text) < 90
            and not (
                re.match(rf"(?:please |kindly )?{_VERB}\b", o.text, re.I)
                and _topics(o.text)
                and not re.search(r"follow|below|under|details|documents|papers", o.text, re.I)
            )
            and (
                not o.text.rstrip().endswith(".")
                or bool(re.search(r"follow|below|under", o.text, re.I))
            )
        )
    )


def _numbered(text: str) -> bool:
    return bool(re.match(rf"(?:{_LEAD})?[(\[]?\d{{1,2}}\s*[.:)\]]+\s*(?=[^\s\d])", text, re.I))


def _without_pages(rows: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """Leaves out page numbers, ruled lines and the head of the office on every new page."""
    bare = [re.sub(r"[\W\d]+", "", t.split(" | ")[0]).lower() for t, _ in rows]
    first = next((b for b, (t, _) in zip(bare, rows) if len(b) > 8 and not _numbered(t)), "")
    seen, out = False, []
    for (text, sure), b in zip(rows, bare):
        again = first and b.startswith(first) and not _numbered(text)
        page = _PAGE.search(text) and len(text) < 120 and not _numbered(text)
        if _RULE.match(text) or page and not _topics(_PAGE.sub("", text)) or again and seen:
            continue
        seen |= bool(again)
        out.append((text, sure))
    return out


def _label(text: str) -> str:
    text = text.strip(" .:-")
    return text if text.count("(") == text.count(")") else text.strip("()")


def _marks(rows: list[tuple[str, float]]) -> list[tuple[str, str] | None]:
    """(number, text behind it) for every line where an objection begins."""
    texts = [t for t, _ in rows]
    runs = {}
    for style, how in _STYLES.items():
        want, run = 1, {}
        for k, t in enumerate(texts):
            m = how.match(t)
            if not m or len(t) - m.end() < 3:
                continue
            v = _value(style, m[1])
            if (
                v == want
                or v == want + 1
                and want > 1
                and (style != "bare" or len(t) > 12)
                or v == 1
                and want > 2
                and style != "bare"
                and _topics(t)
            ):
                run[k] = (m[1], t[m.end() :].strip(" |"))
                want = v + 1
        runs[style] = run
    pairs: dict[int, tuple] = {}
    last: dict[str, int] = {}
    for k, t in enumerate(texts):
        m = _PAIR.match(t)
        if (
            m
            and len(t) - m.end() > 3
            and not re.match(rf"(?:{_UNIT})(?![a-z])", t[m.end() :], re.I)
        ):
            v = (
                int(m[2])
                if m[2].isdigit()
                else last.get(m[1], 0) + 1
                if m[2] > "\u0a80"
                else ord(m[2]) - 96
            )
            if v == last.get(m[1], 0) + 1:
                last[m[1]] = v
                pairs[k] = (m[1], _label(t[: m.end()]), t[m.end() :].strip(" |"))
    dots = {
        k: t[m.end() :].strip()
        for k, t in enumerate(texts)
        if (m := _DOT.match(t)) and len(t) - m.end() > 5
    }
    order = list(_STYLES)
    best = max(order, key=lambda s: (len(runs[s]), -order.index(s)))
    top = runs[best]
    if best == "bare" and len(top) < 3:
        top = max((runs[s] for s in order if s != "bare"), key=len)
    if len(top) == 1 and not _topics(next(iter(top.values()))[1]):
        top = {}
    out: list[tuple[str, str] | None] = [None] * len(rows)
    whole = {k: p for k, p in pairs.items() if not p[0].isdigit() or not top}
    if len(whole) > max(len(top), 1):  # A-1, A-2, B-1: the letters alone are titles
        for k, (_, number, text) in whole.items():
            out[k] = number, text
        for k in runs["capital"]:
            if out[k] is None:
                texts[k] = ""
                rows[k] = "", 1.0
        return out
    if len(dots) > len(top):
        for n, (k, text) in enumerate(dots.items()):
            out[k] = str(n + 1), text
        return out
    for k, (number, text) in top.items():
        out[k] = number, text
    keys = [*top, len(rows)]
    for k, end in zip(keys, keys[1:]):  # the parts of each
        number, here = top[k][0], range(k + 1, end)
        parts = {
            j: (pairs[j][1], pairs[j][2]) for j in here if j in pairs and pairs[j][0] == number
        }
        for style in ("letter", "roman", "point", "bracket"):
            if parts or style == best:
                continue
            want = 1
            for j in here:
                m = _STYLES[style].match(texts[j])
                if m and _value(style, m[1]) == want and len(texts[j]) - m.end() > 3:
                    parts[j] = f"{number}({m[1]})", texts[j][m.end() :].strip(" |")
                    want += 1
            if len(parts) < 2:
                parts = {}
        if not parts and sum(j in dots for j in here) > 1:
            parts = {
                j: (f"{number}.{n + 1}", dots[j])
                for n, j in enumerate(j for j in here if j in dots)
            }
        for j, part in parts.items():
            out[j] = part
    return out


def _loose(rows: list[tuple[str, float]]) -> tuple[list[Objection], list[str], list[str]]:
    """A letter without a list: every sentence with a subject is an objection."""
    text = " ".join(t if t else "\n" for t, _ in rows)
    sure = min((s for _, s in rows), default=1.0)
    out, before, after = [], [], []
    for part in re.split(
        r"(?<=[a-z)\u0a80-\u0aff]{2})[.;।]\s+(?=[A-Z\u0a80-\u0aff])|\s*\n\s*", text
    ):
        part = part.strip()
        if not part:
            continue
        if (
            _topics(part)
            and not _HEAD.match(part)
            and not (_END.match(part) and not _figures(part))
        ):
            out.append(Objection(str(len(out) + 1), part, doubtful=sure < DOUBT))
        else:
            (after if out else before).append(part)
    return out, before, after


# --------------------------------------------------------------------------- #
# What one objection asks for
# --------------------------------------------------------------------------- #

_UNIT = (
    r"sq\.? ?(?:m(?:et(?:er|re)s?|trs?|ts?)?|ft|feet)\b\.?|sq[mf]t?\b|m2\b|m²|sm\b|"
    r"mm\b|cms?\b|m(?:et(?:er|re)s?|trs?|ts?|t)?\b\.?|ft\b\.?|feet\b|foot\b|inch(?:es)?\b|%|"
    r"per ?cent\b|nos?\b\.?|cars?\b|મિ\.? ?મી\.?|ચો\.? ?ફૂ?ુ?ટ|ફૂ?ુ?ટ|સે\.? ?મી\.?|ચો\.? ?"
    r"મી\.?|મી\.?|મીટર|ટકા"
)
_FIGURE = re.compile(
    rf"(?<![\w./])(\d{{1,3}}(?:,\d{{2,3}})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*({_UNIT})?", re.I
)
_FEET = re.compile(
    r"(?<![\w./])(\d{1,3}(?:\.\d+)?)\s*(?:(?:ft\.?|feet|foot|['\u2019\u2032])[\s-]*(\d{1,2}(?:\.\d+)?)"
    r"\s*(?:inch(?:es)?\b|in\b\.?|[\"\u201d\u2033]|''|'(?!\w))|['\u2019\u2032](?![\w'\u2019]))",
    re.I,
)
_CLAUSE = re.compile(
    r"(?:(?:c?gdcr|d\.?c\.?r\.?|nbc|udcpr|regulations?|reg\.?|clauses?|cl\.?|tables?|rules?|sections?|"
    r"sec\.?|bye-?laws?|para|નિયમ|કલમ|કોષ્ટક)(?:[\s:,(-]|nos?\b\.?|201[67]\b|part[ -]?[ivx\d]+\b"
    r"|of\b)*)+"
    r"(\d{1,2}(?!\d)(?:\.\d{1,3}){0,4}(?:[ -]?[a-z]\b)?(?:\([a-z0-9]{1,4}\))*|[ivx]{1,4}\b)",
    re.I,
)
# What the drawing shows, and what is asked for, by the words before and behind a figure.
_NEED = re.compile(
    r"\b(?:to give|afford|insisted|maintain|enlarged|"
    r"requir\w*|reqd|minimum|min|at ?least|not (?:be )?less than|less than|shall|shou"
    r"ld|must|has to|"
    r"to be|needs?|needed|necessary|permissible|permitted|admissible|allow\w*|maximum|max|limit\w*|"
    r"restrict\w*|more than|exceed\w*|beyond|up ?to|within|as per|provide|make|keep|reserv"
    r"e|adopt|bring|"
    r"reduce|increase|raise|widen|enlarge|deepen|(?:down|\w+ed) to)\b|"
    r"જરૂરી|ઓછામાં ઓછ\w*|લઘુત્તમ|મહત્તમ|વધુમાં વધુ|વધારીને|ઘટાડીને|સામે|કુલ",
    re.I,
)
_HAVE = re.compile(
    r"\b(?:shown|shows|showing|show|provided|prov|proposed|given|gives?|kept|found|available|measur\w*|existing|"
    r"actual\w*|only|has been|have been|is|are|has|have|works? out|worked out|comes? to|achieved|"
    r"consumed|covered|covers|drawn|left|now|marked|figured|projects?|projecting|indicated|effective|"
    r"hardly|barely|pinch\w*|entered|gets|now supplied|counted|accounted|accomm?odat\w*|pr"
    r"oposal|reads?|extends?|extending|present|from|sta"
    r"nds? at)\b|દર્શાવ\w*|સૂચિત|બતાવ\w*|રાખેલ|મળ\w*",
    re.I,
)
_MOST = re.compile(
    r"\b(?:permissible|permitted|admissible|allow\w*|maximum|max|limit\w*|restrict\w*|more than|"
    r"exceed\w*|beyond|up ?to|excess\w*|reduce\w*|bring down|brought down|within|curtail"
    r"\w*|lower)\b|"
    r"મહત્તમ|વધુમાં વધુ|ઘટાડ\w*",
    re.I,
)
_LEAST = re.compile(r"\b(?:not (?:be )?less than|minimum|min|at ?least)\b|ઓછામાં ઓછ", re.I)
_ABOVE = re.compile(
    r"\b(?:shall|should|must|ha(?:s|ve) to|needs? to|required to|to|is to|are to)(?: always)? "
    r"(?:(?:be|have|measure)(?: kept| made| provided)? )?(?:more than|greater than|over|above|"
    r"in excess of|exceed)\b", re.I)
_AFTER = re.compile(  # what a word right behind a figure makes of it
    r"[ ,(|]*(?:clear |wide |deep |high |long |each |in all |(?:nos?|cars?"
    r"|numbers?)\.? |square |lifts? |trees? |bays? )*"
    r"(?:is |are |was |were |being )?(?:(?P<need>required|reqd|needed|necessary|permissibl"
    r"e|permitted|"
    r"admissible|allowed|minimum|maximum|min|max|or more|(?:shall|should|must|has|have) (?:to )?be "
    r"(?:kept|provided|left|made)|to be (?:kept|provided|left|made|planted|shown))|(?P<have>"
    r"(?:has been |have been |now |only |as |already |presently )*(?:shown|provided|proposed|given|"
    r"available|found|kept|achieved|left|only|marked|consumed|covered|existing|measured|drawn|"
    r"accounted|counted|indicated|obtained|now)))\b",
    re.I,
)
_BEHIND = re.compile(  # Gujarati puts the word at the end
    r"[^\d]{0,45}?(?:(?P<have>બતાવ(?:ેલ|્ય)|દર્શાવ(?:ેલ|્ય)|રાખેલ|મળે છે|મળ(?:ેલ|્ય)|નીકળે છે|આવે છે|"
    r"સૂચિત|થાય છે|(?:ને|ના)\s+બદલે|છે(?![\u0a80-\u0aff]))|(?P<need>કરવ|રાખવ|જોઈએ|જોઇએ|હોવ|આપવ|જર"
    r"ૂરી|છોડવ|દર્શાવવ|બતાવવ))"
)
_GIVEN = re.compile(  # a condition, not a figure of the objection
    r"\b(?:for|on|upon|with|in case of|considering|having|facing|of) (?:a |an |the )?(?:\w+ ){0,2}?"
    r"(?:buildings?|roads?|plots?|heights?|floors?|structures?|flats?)\b(?: (?!(?:is"
    r"|are|was|were|shown|given|kept)\b)\w+){0,4}?[ ]"
    r"\d[\d.,]*\s*(?:m|mt|mtr|mtrs|metres?|meters?|sq\.? ?m\w*|ft|feet)\b\.?(?: (?:wide|hi"
    r"gh|height|"
    r"road|plot|in height|in width))?(?= the| \w+ (?:margin|width|height|parking)|,| and| margin|"
    r" set|$)|\b\d[\d.]* ?(?:m|mt|mtr|metres?|ft|feet)\b\.? (?:wide )?(?:roads?|high buildings?|"
    r"high structures?)\b|\d[\d.]* ?મી\.? ?(?:પહોળા )?(?:રોડ|રસ્તા)",
    re.I,
)
_SIDES = (
    ("front", r"front|road ?side|આગળ\w*"),
    ("rear", r"rear|back ?side|back margin|પાછળ\w*"),
    ("left", r"left"),
    ("right", r"right"),
    ("side", r"sides?|બાજુ\w*"),
    ("north", r"north\w*"),
    ("south", r"south\w*"),
    ("east", r"east\w*"),
    ("west", r"west\w*"),
)
_ROOM = re.compile(
    r"\b((?:master |guest |kids'? |children'?s? |parents'? |common |attached |main |servant'?s? |"
    r"first |second )?(?:bed ?rooms?|living(?: room)?|drawing(?: room)?|dining(?: room)?|kitchens?|"
    r"toilets?|bath ?rooms?|baths?|w\.?c\.?|study(?: room)?|store(?: room)?|pooja(?: room)?|"
    r"puja(?: room)?|servant(?:'?s)? room|office|cabins?|shops?|halls?|lobby|foyer|utility|wash|"
    r"balcony|passage|corridor|habitable rooms?|rooms?)(?:[ -](?:no\.? ?)?(?:\d{1,2}|[a-e])\b)?)",
    re.I,
)
_FLOOR = re.compile(
    r"\b(ground|first|second|third|fourth|fifth|sixth|seventh|typical|terrace|stilt|basement|cellar|"
    r"\d{1,2}(?:st|nd|rd|th))(?:[ -]floor|\b(?<=basement)|\b(?<=terrace)|\b(?<=stilt)|\b(?"
    r"<=cellar))|"
    r"\b[gG]\.?[fF]\b",
    re.I,
)


def _plain(text: str) -> str:
    """W.C. and N.O.C. without their points, at the same length."""
    return re.sub(
        r"\b(?:[A-Z]\.){2,}(?:[A-Z]\b)?", lambda m: m[0].replace(".", "").ljust(len(m[0])), text
    )


def _topics(text: str) -> dict[str, list[tuple[int, int]]]:
    """Which subjects a text speaks of, and where."""
    text = _CLAUSE.sub(lambda m: " " * len(m[0]), text)
    out = {k: [m.span() for m in p.finditer(text)] for k, p in _WORDS.items()}
    out = {k: v for k, v in out.items() if v}
    for strong, weak in _OVER.items():
        for k in weak if strong in out else ():
            if k not in out:
                continue
            left = [s for s in out[k] if not any(a < s[1] and s[0] < b for a, b in out[strong])]
            if left:
                out[k] = left
            else:
                del out[k]
    return out


_COUNT = "one two three four five six seven eight nine ten eleven twelve".split()


def _figures(text: str) -> list[dict]:
    """Every size in the text, in metres, square metres, parts of a hundred or as a number."""
    plain = _CLAUSE.sub(lambda m: "§" * len(m[0]), text)
    # Survey and plot numbers, dates and years are no sizes.
    plain = re.sub(
        r"\b(?:survey|s\.? ?no|plot|f\.? ?p\.?|t\.? ?p\.?(?: ?s(?:cheme)?)?|block|c\.? ?s\.?|"
        r"case|file|letter|sheet|drawing|dwg|page|flat|unit|wing|form|index|zone|"
        r"d[ -]?\d{0,2}|r[ -]?\d)\.? ?(?:no|nos|number)?\.? ?[:#-]? ?\d[\d/ ,&-]*|"
        r"\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b|\b(?:19|20)\d{2}\b(?! ?(?:sq|mm))|7 ?/ ?12\b",
        lambda m: "§" * len(m[0]),
        plain,
        flags=re.I,
    )
    plain = re.sub(
        rf"\b({'|'.join(_COUNT)})(?= (?:more )?(?:trees?|lifts?|cars?|car parks?|elevators?)\b)",
        lambda m: str(_COUNT.index(m[1].lower()) + 1).ljust(len(m[0])),
        plain,
        flags=re.I,
    )
    # The 2 of "bed room 2" is its name.
    plain = _ROOM.sub(lambda m: re.sub(r"\d", "§", m[0]), plain)
    out, scale = [], {}
    for m in _FEET.finditer(plain):  # 3 ft 6 in, 10'-6"
        value = float(m[1]) * 0.3048 + float(m[2] or 0) * 0.0254
        out.append({"value": value, "unit": "m", "from": m.start(), "to": m.end()})
        scale[m.start()] = 0.3048
    plain = _FEET.sub(lambda m: "§" * len(m[0]), plain)
    for m in _FIGURE.finditer(plain):
        value, unit = float(m[1].replace(",", "")), (m[2] or "").lower().replace(" ", "")
        unit = unit.replace(".", "")
        if re.match(
            r"\s*(?:st|nd|rd|th|days?|weeks?|months?|copies|sets?|floors?|storeys?|દિવસ)\b",
            plain[m.end(1) :],
            re.I,
        ):
            continue
        if unit.startswith("ચોફ"):
            value, unit = value * 0.09290304, "sq m"
        elif unit in ("m2", "m²", "sm", "ચોમી") or unit.startswith("sq"):
            value, unit = (value * 0.09290304 if "f" in unit else value), "sq m"
        elif unit in ("mm", "મિમી"):
            value, unit = value / 1000, "m"
        elif unit.startswith(("cm", "સેમી")):
            value, unit = value / 100, "m"
        elif unit.startswith(("ft", "fe", "fo", "ફ")):
            value, unit = value * 0.3048, "m"
        elif unit.startswith("inch"):
            value, unit = value * 0.0254, "m"
        elif unit in ("%", "percent", "ટકા"):
            unit = "%"
        elif unit.startswith(("m", "મી")):
            unit = "m"
        else:
            unit = ""
        scale[m.start()] = value / (float(m[1].replace(",", "")) or 1.0)
        if value < 1e7 and (value or not unit):
            out.append({"value": value, "unit": unit, "from": m.start(), "to": m.end()})
    out.sort(key=lambda f: f["from"])
    for a, b in zip(out, out[1:]):  # "from 1.10 to 1.50 m"
        if not a["unit"] and re.fullmatch(r"\s*to\s*", plain[a["to"] : b["from"]]):
            a["value"] *= scale.get(b["from"], 1.0)
            a["unit"] = b["unit"]
    return out


_ORDER = re.compile(
    r"\W*(?:please |kindly |and |also )*(?:show|plant|earmark|indicate|mark|"
    r"accommodate|give|put)\b",
    re.I,
)


def _roles(text: str, found: list[dict]) -> None:
    """Which figure is asked for and which is shown on the drawing."""
    for n, f in enumerate(found):
        start = found[n - 1]["to"] if n else 0
        end = found[n + 1]["from"] if n + 1 < len(found) else len(text)
        lead, tail = text[start : f["from"]], text[f["to"] : end]
        need = max((m.end() for m in _NEED.finditer(lead)), default=-1)
        shown = [m for m in _HAVE.finditer(lead)]
        if need >= 0:  # "the permissible height is 15 m": the "is" says nothing
            shown = [m for m in shown if m[0].lower() not in ("is", "are", "has", "have", "now")]
        have = max((m.end() for m in shown), default=-1)
        after, behind = _AFTER.match(tail), _BEHIND.match(tail)
        if (
            after
            and after["need"]
            and n + 1 < len(found)
            and re.fullmatch(r"[\w :.=-]{0,30}", tail[after.end() :])
            and (
                have >= 0 or need >= 0 or " be " in after[0] or not tail[after.end() :].strip(" :=")
            )
        ):
            after = None  # "68 %, permissible 60 %": the word belongs to the next figure
        if n == 0 and _ORDER.match(lead):  # "Show 36 bays", but "the plans show 28"
            need = len(lead)
        role = "need" if need >= have and need >= 0 else "have" if have >= 0 else ""
        before = found[n - 1].get("role") if n and found[n - 1]["unit"] == f["unit"] else None
        turn = re.search(
            r"(instead of|in place of|rather than|in lieu of)|(as against|against)", lead, re.I
        )
        if turn and turn[1]:  # "4.5 m instead of the 3 m now left"
            role, first = "have", "need"
            if (
                before == "have"
                and not after
                or after
                and after["need"]
                or re.search(
                    r"\b(?:required|permissible|permitted|minimum|maximum|allowed)\b", lead, re.I
                )
            ):
                role, first = first, role
            if n and found[n - 1]["unit"] == f["unit"]:
                found[n - 1]["role"] = first
        elif turn:
            role = {"need": "have", "have": "need"}.get(before) or "need"
        if re.search(r"\bfrom\s*(?:the )?$", lead, re.I) and re.match(r"[^.;]{0,20}\bto\b", tail):
            role = "have"
        elif n and re.fullmatch(r"\s*to (?:a |an |the )?(?:\w+ )?(?:of )?", lead, re.I):
            role = "need"
        elif after and not (
            after["have"]
            and need > have
            and (
                after["have"].strip().lower() == "only"
                or re.search(r"\b(?:shall|should|must)\b[^.;]*$", lead, re.I)
            )
        ):
            role = "need" if after["need"] else "have"
        elif behind and re.search(r"[\u0a80-\u0aff]", tail[:12]):
            role = "need" if behind["need"] else "have"
            if re.search(r"ઓછામાં ઓછ\S*|વધારીને|ઘટાડીને|વધુમાં વધુ", lead):
                role = "need"
        words = lead + (after[0] if after else "")
        if (
            n + 1 == len(found) == 2
            and before is not None
            and "" in (before, role)
            and before != role
        ):
            other = {"need": "have", "have": "need"}  # one is asked for, so the other is shown
            role = role or other[before]
            found[0]["role"] = before or other[role]
        words = _ABOVE.sub(" minimum ", words)  # "shall be more than 900" asks for at least 900
        f |= {
            "role": role,
            "most": bool(_MOST.search(words) or re.match(r"[^\d]{0,20}વધવ", tail))
            and not _LEAST.search(words),
        }


_VERB = (
    r"(?:submit|provide|show|put|file|plant|reserve|earmark|include|enclose|attach|furnish|mark|give|indicate|make|widen|reduce|increase|obtain|"
    r"pay|deposit|upload|produce|remit|specify|mention|write|keep|get|state|add|raise|"
    r"limit|restrict|plot|draw|correct|revise)"
)
_JOIN = re.compile(
    r",? (?:and|&|while|whereas|also|as well as)(?: also| the| to)? |, (?!and\b)|"
    r" (?:અને|તથા|તેમજ) ",
    re.I,
)


def _parts(text: str) -> list[str]:
    """A sentence at a time, and at an "and" when something else begins behind it."""
    out = []
    for part in re.split(
        r"(?<=[\w%)\]\u0a80-\u0aff])(?<!\b[A-Z])(?<!\bNo)(?<!મી)(?<!ચો)(?<!સે)(?<!નં)(?<!તા)[.;।](?:\s+|$)(?=[A-Z\u0a80-\u0aff(]|$)|;\s+|\s\|\s",
        text,
    ):
        part = part.strip()
        if not part:
            continue
        start = 0
        for m in _JOIN.finditer(part):
            left, right = part[start : m.start()], part[m.end() :]
            new = _JOIN.split(right)[0]
            a, b = _main(left), _main(new)
            one, two = _measures(left), _measures(new)
            apart = a == b and one and two and not one & two and _figures(left) and _figures(new)
            sides = [{s for s, p in _SIDES if re.search(rf"\b(?:{p})\b", t, re.I)}
                     for t in (left, new)]
            if all(sides) and not sides[0] & sides[1] and _figures(left) and _figures(new) and (
                    a in ("margin", "projection") and b in ("", a)):
                apart = True  # "4.5 m front setback and 3 m rear setback"
            if not b and two and not one & two and a and _figures(left) and _figures(new):
                apart = True  # "stair width 1 m and riser 150 mm"
            if not apart and (not b or a == b or not a and not _figures(left)):
                continue
            if apart:
                out.append(left)
                start = m.end()
                continue
            sheets = bool(a) and {TOPICS[a][1], TOPICS[b][1]} <= {PAPER, SHEET}
            both = re.compile(
                r"\b(?:is|are|not|be|has|have|"
                + _VERB[3:-1]
                + r")\b|(?:વી|વું|વો|વા)(?![\u0a80-\u0aff])",
                re.I,
            )
            if (
                re.match(_VERB + r"\b", new, re.I)
                or _figures(left)
                and _figures(right)
                or sheets
                or (both.search(left) and both.search(new))
            ):
                out.append(left)
                start = m.end()
        out.append(part[start:])
    return out


def _main(text: str) -> str:
    """What a piece of a sentence is about, or nothing."""
    topics = _topics(text)
    if not topics:
        return ""
    figures = _figures(text)
    return min(topics, key=lambda k: (_weight(k, topics[k], figures, text), topics[k][0][0]))


_MEASURES = {
    "riser": r"risers?",
    "tread": r"treads?|going",
    "width": r"width|wide\w*|narrow\w*",
    "area": r"area",
    "height": r"height|high",
    "length": r"length|depth|deep",
}


def _measures(text: str) -> set[str]:
    return {k for k, p in _MEASURES.items() if re.search(rf"\b(?:{p})\b", text, re.I)}


def _fill(a: Asked, new: Asked) -> bool:
    """Takes over what was missing. False when it says something else about the same subject."""
    if (new.need is not None or new.have is not None) and (a.need, a.have) != (None, None):
        one, two = _measures(a.words), _measures(new.words)
        if one and two and not one & two:
            return False
        rooms = [{r.lower().rstrip("s") for r in x.rooms} for x in (a, new)]
        if all(rooms) and not rooms[0] & rooms[1]:
            return False
        if any(
            getattr(a, k) and getattr(new, k) and getattr(a, k) != getattr(new, k)
            for k in ("side", "floor", "axis")
        ):
            return False
    if (
        (new.need is not None or new.have is not None)
        and (a.need, a.have) != (None, None)
        and a.unit != new.unit
    ):
        return False
    if a.guess and new.need is not None and not new.guess and new.have is None:
        a.have, a.need, a.guess = a.need, None, False
    elif new.guess and a.need is not None and a.have is None and not a.guess:
        new.have, new.need, new.guess = new.need, None, False
    if any(getattr(a, k) is not None and getattr(new, k) is not None for k in ("need", "have")):
        return False
    if new.need is not None:
        a.need, a.most, a.guess = new.need, new.most, new.guess
    if new.have is not None:
        a.have = new.have
    if new.need is not None or new.have is not None:
        a.unit = new.unit
    a.rooms = a.rooms or new.rooms
    a.side, a.floor, a.axis = a.side or new.side, a.floor or new.floor, a.axis or new.axis
    a.words += ". " + new.words
    return True


def understand(o: Objection) -> Objection:
    """Fills in what the objection asks for."""
    text = o.text
    if m := _LAST.search(text):  # the clause in the last column of a table
        o.clauses.append(m[1])
        text = text[: m.start()]
    o.clauses += [" ".join(m[0].split()) for m in _CLAUSE.finditer(text)]
    o.clauses = list(dict.fromkeys(o.clauses))
    text = _plain(re.sub(r"(?:\s*\|)+\s*", " | ", text))
    asks: list[Asked] = []
    # The first cell of a row in a table names the subject for the remark beside it.
    title = text.split(" | ")[0] if " | " in text else ""
    whole = re.match(rf"{_VERB}\b", title, re.I) and title.rstrip().endswith(".")
    row = _main(title) if title and not whole and not _figures(title) else ""
    for part in _parts(text):
        clear = _GIVEN.sub(lambda m: " " * len(m[0]), part)
        if len(re.sub(r"\W", "", clear)) < 4 and asks:
            continue  # "For a road of 18 m": only the condition for what follows
        topic = _main(clear)
        clear = clear if topic else part
        topic = topic or _main(part)
        if (
            row
            and topic
            and (TOPICS[topic][1] in (PLAN, PLOT) or TOPICS[topic][1] == TOPICS[row][1])
        ):
            topic = row
        figures = _figures(clear)
        _roles(clear, figures)
        last = asks[-1] if asks else None
        # "It should be 3.0 m." after "The side margin is not enough."
        if not topic and (last is None or not figures):
            continue
        if last and last.topic == topic == "fire" and _WORDS["noc"].search(part):
            topic = "noc"
        now = Asked(topic or last.topic, part)
        _where(now, part)
        _give(now, figures)
        measured = (now.need, now.have) != (None, None)
        if not topic and not measured:
            continue
        same = next((a for a in reversed(asks) if a.topic == now.topic), None)
        if same is not None and _fill(same, now):
            continue
        if last and topic and topic != last.topic and _echo(last, topic, part):
            again = Asked(last.topic, part)
            _where(again, part)
            _give(again, figures)
            if not measured or (again.need, again.have) != (None, None) and _fill(last, again):
                last.words += "" if measured else ". " + part
                continue
        if topic == "match" and last and not row and (last.need, last.have) == (None, None):
            asks.pop()  # "The lift stops at the first floor in the section. Reconcile."
        asks.append(now)
    o.asks = asks
    return o


def _echo(last: Asked, topic: str, text: str) -> bool:
    """A sentence that only goes on about the subject before it, though with another word in it."""
    if last.topic == "entry" and topic == "light":
        return not re.search(r"window|ventilat", text, re.I)
    if last.topic == "vent":
        return topic in ("light", "room")
    if topic == "colour" and re.search(r"legible|readable", text, re.I):
        return True
    if re.match(r"(?:please |kindly )?" + _VERB + r"\b", text, re.I):
        return False
    return (
        topic in ("light", "room", "table", "size", "sign", "colour", "road", "view")
        and not re.search(r"\b(?:submit|attach|furnish|also)\b|\bnot\b", text, re.I)
        and TOPICS[last.topic][1] != PAPER
    )


_LAST = re.compile(
    r"(?:\s*\||(?<=\.)(?=\s+\d+\.\d))\s*((?:Sch\w*\.? |Table |Reg\.? |Cl\.? )?(?:\d{1,2}(?"
    r":\.\d{1,3})*|[IVX]+)"
    r"(?:\([a-z0-9]+\))*)\s*$",
    re.I,
)


def _weight(key: str, spans: list, figures: list[dict], text: str) -> float:
    """The subject of a sentence stands early, and a missing thing is named as missing."""
    how = TOPICS[key][1]
    value = spans[0][0] / 60
    units = {f["unit"] for f in figures}
    if how == PAPER:
        value += (
            0.0
            if re.search(
                r"submit\w*|attach\w*|enclos\w*|obtain\w*|produce|furnish|upload\w*|"
                r"certificate|copy|signed|paid|noc|n\.o\.c|repay|remit|suppl|send|રજૂ|સામેલ|જોડ|ભર",
                text,
                re.I,
            )
            else 1.0
        )
        value -= (
            1.0 if re.search(r"submit\w*|attach\w*|obtain\w*|furnish|upload\w*", text, re.I) else 0
        )
    elif how == SHEET:
        value += (
            0.0
            if re.search(
                r"not (?:shown|given|marked|provided|mentioned|drawn|clear|written|"
                r"indicated|tall\w*|match\w*)|show|mark|mention|indicate|missing|"
                r"does not|do not|mis-?match|state|give|write|specify|label|tally|correct|"
                r"દર્શાવ|નથી|બતાવ|લખ|મૂક",
                text,
                re.I,
            )
            else 1.5
        )
        value += 0.5 if units & {"m", "sq m", "%"} and key != "match" else 0
        value -= 1.5 if key in ("size", "match", "table") else 0
    else:
        value -= 0.5 if units & {"m", "sq m", "%"} or key in ("fsi", "parking") and figures else 0
    if key == "colour":
        value += 1.0
    if key == "headroom" and re.search(
        r"head ?room|clear height|height (?:below|under)|નીચે", text, re.I
    ):
        value -= 1.5  # "clear height below the beam over the stair"
    if key == "ramp" and not re.search(
        r"ramp|disab|handicap|wheel|barrier|abled|divyang|દિવ્ય|રેમ્પ", text, re.I
    ):
        value += 1.5  # "door to the accessible toilet"
    if key == "room" and re.search(r"window|ventilat|opening|door|બારી|ઉજાસ|દરવાજ", text, re.I):
        value += 1.5
    if key == "view" and re.search(r"submit|furnish|attach|upload|missing|wanting|રજૂ", text, re.I):
        value -= 1.5
    if key == "road" and re.search(r"margin|height|floor|fsi|માર્જિન|ઊંચાઈ", text, re.I):
        value += 1.5
    return value


def _where(a: Asked, text: str) -> None:
    a.rooms = list(dict.fromkeys(" ".join(m[1].split()) for m in _ROOM.finditer(text)))
    a.side = (
        next((s for s, p in _SIDES if re.search(rf"\b(?:{p})\b", text, re.I)), "")
        if a.topic in ("margin", "projection", "road", "light", "vent", "entry")
        else ""
    )
    m = _FLOOR.search(text)
    a.floor = m[0].strip().lower() if m else ""
    a.axis = (
        "wide"
        if re.search(r"\bwid(?:th|e|er)\b|narrow|પહોળાઈ", text, re.I)
        else "long"
        if re.search(r"\b(?:length|depth)\b|લંબાઈ", text, re.I)
        else ""
    )


def _give(a: Asked, figures: list[dict]) -> None:
    """The figures that fit the subject: a margin is a length and FSI a plain number."""
    want = {
        "fsi": ("", "sq m"),
        "coverage": ("%", "sq m"),
        "parking": ("sq m", "", "%"),
        "common": ("sq m", "%"),
        "light": ("sq m", "%", "m"),
        "vent": ("sq m", "m"),
        "room": ("sq m", "m"),
        "table": ("sq m", "m"),
        "water": ("",),
        "tree": ("",),
        "match": ("sq m", "m", ""),
        "size": ("m",),
        "lift": ("", "m"),
        "solar": ("sq m", "%", ""),
        "telecom": ("sq m", "m"),
        "passage": ("m",),
        "ramp": ("m",),
        "name": (),
        "view": (),
        "sign": (),
        "fee": (),
        "noc": (),
        "owner": (),
        "zoning": (),
        "structure": (),
        "north": (),
        "scale": (),
        "site": (),
    }.get(a.topic, ("m",))
    if a.topic == "room" and a.axis:
        want = ("m", "sq m")
    for unit in want:
        mine = [f for f in figures if f["unit"] == unit]
        need = [f for f in mine if f["role"] == "need"]
        have = [f for f in mine if f["role"] == "have"]
        if not need and not have:
            if len(mine) == 1 and unit:
                need, a.guess = mine, True
            else:
                continue
        if not need and len(have) > 1:
            continue
        if need:
            a.need, a.most = need[0]["value"], need[0]["most"]
        if have:
            a.have = have[0]["value"]
        a.unit = unit
        return


def read(content: bytes, name: str, stop: Callable = lambda: None) -> Letter:
    """The objections of a file: PDF, picture, Word or text."""
    lines, how = lines_of(content, name, stop)
    return of_text("\n".join(t for t, _ in lines), how, [s for _, s in lines])


def of_text(text: str, how: str = "text", sure: list[float] | None = None) -> Letter:
    if len(text) > MOST_WORDS:
        raise DrawingError("This is too long for a letter. Give the objections alone.")
    rows = text.split("\n")
    out = split(list(zip(rows, sure if sure and len(sure) == len(rows) else [1.0] * len(rows))))
    out.read = how
    if not out.objections:
        raise DrawingError(
            "No writing was found in this letter."
            if not text.strip()
            else "No objection was found in this letter. Paste its text, one objection on "
            "each line, with a number in front."
        )
    if len(out.objections) > MOST:
        raise DrawingError(
            f"This letter seems to have {len(out.objections)} objections. Give up to "
            f"{MOST} at a time."
        )
    for o in out.objections:
        understand(o)
    lost = sum(not o.asks for o in out.objections)
    if lost:
        out.notes.append(
            f"{lost} of {len(out.objections)} objections were not understood. Choose "
            "what they are about."
        )
    numbers = [int(o.number) for o in out.objections if o.number.isdigit()]
    for a, b in zip(numbers, numbers[1:]):
        if b == a + 2:
            out.notes.append(
                f"Number {a + 1} was not found in the letter. It may stand inside number {a}."
            )
            next(
                o for o in out.objections if o.number.isdigit() and int(o.number) == a
            ).doubtful = True
    if how == "scan":
        out.notes.append(
            "The letter was read from a picture. Compare every objection with the paper."
        )
        if lost > 0.6 * len(out.objections):
            out.notes.append(
                "Most of it makes no sense. A scan in Gujarati cannot be read: type or "
                "paste its text."
            )
    elif lost > 0.6 * len(out.objections) and not re.search(r"[\u0a80-\u0aff]", text):
        out.notes.append(
            "Most of it makes no sense. Older Gujarati fonts come out as wrong letters: "
            "type or paste the text in Unicode."
        )
    return out
