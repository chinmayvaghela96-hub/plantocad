# ruff: noqa: E501  (sentence patterns read better on one line)
"""Typed sentences about a floor plan as exact instructions.

``parse(text, rooms)`` gives a list of dicts such as {"do": "width", "what": "door", "where":
{"rooms": ["Kitchen"]}, "width": 900}. It works on words alone and never sees the drawing;
``mean.py`` finds what is meant on the plan. What is not certain becomes {"do": "ask", "why": ...}
and nothing is made of it. Lengths are in millimetres.
"""

import math
import re
from dataclasses import dataclass, field

from ..site.rooms import kind_of
from . import unclear

SIDES = ("left", "right", "top", "bottom")
OTHER = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}
TOWARDS = {"left": "left", "right": "right", "top": "up", "bottom": "down"}
AXIS = {"left": "wide", "right": "wide", "top": "deep", "bottom": "deep"}

# What people write for one thing. The first word stands for all of them from then on.
WORDS = {
    "DEL":
        "delete|remove|get rid of|getting rid of|knock down|knock out|demolish|take out|take away|"
        "take down|tear down|tear out|pull down|break down|break out|erase|scrap|omit|"
        "do away with|eliminate|ditch|kill|cancel|close up|close off|block up|block off|brick up|"
        "brick in|fill in|seal|seal off|seal up|del|rmv|hack|hack off|hack out|bin|strike out|"
        "strike off|down with|no need for|no need of|dont need|dont want|do not need|do not want|"
        "strip out|blank off|rip out|axe|rub out|lose the",
    "ADD":
        "add|put in|put|insert|place|create|provide|install|build|draw|introduce|fit|include|"
        "punch|cut in|cut a|cut an|cut out a|give me|make a|make an|make a new|new|carve|"
        "carve out|erect|construct|squeeze in|squeeze|tuck|bring in|run|open up a|knock a|"
        "knock through a|frame in|frame|form|set aside|set out a|box out|box off",
    "WANT": "need|needs|want|wants|like|prefer|allow|require|requires|could use",
    "MOVE":
        "move|shift|push|pull|slide|drag|relocate|nudge|bring|offset|displace|set back|scoot|bump|"
        "moving|shifting|moved|shifted|mv|budge|reposition|send|step",
    "MOVE UP": "raise|lift",
    "DROP": "drop",
    "LOSE": "lose|loses",
    "GAIN": "gain|gains",
    "GO": "go|goes|come|comes|has to go|needs to go|must go|should go|to go|going",
    "LOCK":
        "lock|relock|freeze|dont touch|do not touch|dont change|do not change|dont move|"
        "do not move|keep fixed|hold|keep|protect|fix in place|lock in place|no more moves for|"
        "pin|lock down|leave alone|must not move|must not change|cannot move|cant move|"
        "should not move|should not change",
    "UNLOCK":
        "unlock|allow edits again|allow edits|allow changes|take the lock off|"
        "remove the lock from|remove the lock on|open for edits|unfreeze|release|unpin|free up|"
        "free|unprotect|let go|unfasten|loosen",
    "NAME":
        "rename|relabel|call|name|label|retitle|renamed|change the name of|change name of|becomes|"
        "is now|should read|should say|should be called|to be called",
    "UNDO":
        "undo|revert|go back|step back|back out|back up|roll back|roll it back|roll that back|"
        "undo it|rollback|undid|undone|take that back|take it back|ctrl z|reverse that|"
        "reverse the last",
    "REDO": "redo|do it again|reapply|do that again|ctrl y|repeat that",
    "AGAIN":
        "put back|bring back|restore|put it back|bring it back|bring that back|put that back|"
        "reinstate",
    "FLIP":
        "flip|swing|reverse|mirror|rehang|rehand|re hang|re hand|hang|invert|turn round|"
        "turn around|swap round|swap around|switch over|swings|open|opens",
    "HINGE": "hinge|hinges|hinged|handing|hand|jamb|other end|opposite end|other edge",
    "ACROSS":
        "other side|opposite side|other way|opposite way|opposite direction|other direction|"
        "other room|opposite room|other space|opposite space|which side|which way",
    "TURN":
        "turn|become|convert|in place of|instead of|change|replace|swap|switch|transform|"
        "substitute|exchange",
    "SPLIT":
        "split|divide|subdivide|partition off|cut in two|cut in half|separate|bisect|dividing|"
        "separating|break up|halve|cut into two|slice",
    "JOIN":
        "merge|knock through|into one|one space|one room|single room|single space|join|combine|"
        "unite|knock together|make one room of|connect|open up|unify|throw together|amalgamate|"
        "fuse",
    "GROW WIDE": "widen|wider|broaden|broader|widened",
    "GROW DEEP": "deepen|deeper|taller",
    "GROW LONG": "lengthen|longer|elongate|lengthened",
    "GROW THICK": "thicker|thicken|fatter",
    "SHRINK THICK": "thinner|slimmer",
    "SHRINK WIDE": "narrow|narrower|narrowed",
    "SHRINK DEEP": "shallower",
    "SHRINK LONG": "shorten|shorter|shortened",
    "GROW": "enlarge|extend|expand|increase|grow|stretch|bigger|larger|extended|enlarged|upsize",
    "SHRINK":
        "shrink|reduce|decrease|contract|trim|smaller|tighten|cut back|cut down|cut|squeeze down|"
        "compress|reduced|tighter|shave|downsize|less|minus",
    "MORE": "more|extra|another|additional",
    "MAKE":
        "make|set|resize|should be|must be|to be|has to be|needs to be|shall be|let|get|bring to|"
        "ought to be|making|size",
    "GIVE": "give|take|steal|borrow|grab|lend|pinch|claim",
    "WALL":
        "wall|walls|partition|partitions|partition wall|partition walls|divider|brickwork|"
        "blockwork|masonry",
    "DOOR": "door|doors|doorway|doorways|dr|entrance door|doorset|door opening",
    "WINDOW": "window|windows|win|wdw|ventilator|ventilators|glazing|window opening|vent",
    "OPENING": "opening|openings",
    "OUTER": "outer|external|exterior|outside|perimeter|envelope|facade|periphery",
    "INNER": "inner|internal|interior|non external|non outer",
    "THICK": "thick|thickness|thk|thin",
    "WIDE": "wide|width|widthwise|widths|broad|breadth|across|clear width",
    "DEEP": "deep|depth|depthwise|clear depth|high|height|tall|front to back|back to front",
    "LONG":
        "long|length|lengthwise|lengthways|clear length|longer dimension|longer side|longest side|"
        "long side|longer way|longer direction|long way",
    "ALL": "all|every|each|any|throughout|everywhere",
    "BOTH": "both|the two",
    "LEFT":
        "left|west|western|leftwards|leftward|westward|westwards|lhs|left hand|lefthand|left most|"
        "leftmost|lh",
    "RIGHT":
        "right|east|eastern|rightwards|rightward|eastward|eastwards|rhs|right hand|righthand|"
        "right most|rightmost|rh",
    "TOP": "top|north|northern|upper|northward|northwards|topmost",
    "BOTTOM": "bottom|south|southern|lower|southward|southwards|base",
    "UP": "up|upward|upwards",
    "DOWN": "down|downward|downwards",
    "OUT": "out|outward|outwards",
    "INTO": "into|towards|toward|onto|in to|inside|in the direction of",
    "BETWEEN":
        "between|btw|b w|shared by|common to|separates|divides|that divides|that separates|"
        "which separates|which divides",
    "UPRIGHT":
        "upright|vertical|vertically|side by side|left and right|north south|n s|s n|"
        "north to south|south to north|top to bottom|bottom to top|up down",
    "FLAT":
        "flat|horizontal|horizontally|top and bottom|east west|east to west|west to east|e w|w e|"
        "left to right|right to left|crosswise|side to side",
    "MIDDLE": "middle|centre|center|half|halves|midway|equal|equally|two parts",
    "CORNER": "corner",
    "SAME": "it|its|that|them|this one|that one|those|these|they|same|the same one|one|their",
    "ALL SAME": "ones",
    "THIS": "this|selected|chosen|highlighted",
}
_PHRASES = sorted(((p, k) for k, v in WORDS.items() for p in v.split("|")),
                  key=lambda x: (-x[0].count(" "), -len(x[0])))
_CANON = {p: k for p, k in _PHRASES if " " not in p}
_LONG = re.compile(r"\b(" + "|".join(re.escape(p) for p, _ in _PHRASES if " " in p) + r")\b")
_OF_LONG = {p: k for p, k in _PHRASES if " " in p}
_PLAIN = set("""
sorry actually wait correction oops rather mean remaining page head foot face tight light night fight sight weight might toe bed beds a an and the of in
on at by to from for with is are be as so please can could would you i we us my our just also
then now next after before too up off room rooms side end edge mm cm m ft feet inch inches metre
metres meter meters about around only more much than not no or if but where which what why how
who when there here was were has had will may over under near beside last first second third
fourth other way ways closed close shut old quick thanks thank ok okay hey hi bro sir pls plz
kindly lets go want like bit little name text plan drawing sheet floor part parts plus gone
bang extra frames say reading reads single double stay clear entire whole stays adjust adjusting accommodate
suit fit using via accordingly brings brick work nobody anybody
""".split())
# Words of their own that look like a slip of a word above: "small" is no "shall", "main" no "gain".
_REAL = set("""
bare bark bather beast bedside best bike binge blast bold bone bones boom bore bother bought bound
branding breath bright brisk broom budget built care case cents chance chances chick clan clean cleft
clip clove code codes coin cores cost cover dart deal dinner dock drawn dread drip duck enter event fade
falls farm feast feeds feel file filed fired flour flower fold food fool found frill garbage gather gift
glow gold gown grain grains groom grown guild hard headroom heard heat hedge hike hire hobby hood host
jingle joint keel landing landings lather leading leads lean ledge lick lighter line main mart meant meat
mile mines moan modes mold moth mother mouth movers mower pain pains painting palace park parks plain
plant plate poor post pound quest race rafter rain rains rent rents rest ring rings roads rock role roof
roofs scared score seat shade shaded shaft shank shape shaped sheep sheer shell shore shoulder
skill slider slip small sock sold song sound spare stain stains standing stare steam steel steep stem
stole stone stop storey story stuck suite swift tail talk tank tanks tape team tents thing thinks
thorough though three told tone tones torn tough tower town truck valve valves very waist walk walks
wasting wedge while wine wings winner wipe worn zest zone zones zoom
""".split())
VERBS = ("DEL", "ADD", "WANT", "MOVE", "DROP", "LOSE", "GAIN", "GO", "LOCK", "UNLOCK", "NAME", "UNDO", "REDO", "FLIP", "TURN", "SPLIT",
         "JOIN", "GROW", "SHRINK", "MAKE", "GIVE")
# Things on a drawing that sentences cannot change here.
_OTHER = re.compile(r"\b(?:finish(?:es)?|flooring|tiles?|tiling|marble|granite|kota|paint(?:ed|ing)?|colou?rs?|fans?|"
                    r"lights?|lighting|lamps?|sockets?|switch(?:es|board)|wiring|furniture|sofas?|wardrobes?|chairs?|"
                    r"tables?|desks?|sinks?|basins?|taps?|pipes?|plumbing|north arrow|arrows?|title block|hatch(?:ing)?|"
                    r"layers?|fonts?|ceilings?|beams?|columns?|railings?|curtains?|plants?|trees?|"
                    r"cement|steel|bricks?|vendors?|suppliers?|contractors?|invoices?|glass)\b")
WHAT = {"WALL": "wall", "DOOR": "door", "WINDOW": "window"}
_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
            "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
         "eighty": 80, "ninety": 90}
_ORDER = {"first": "1", "second": "2", "third": "3", "fourth": "4", "1st": "1", "2nd": "2",
          "3rd": "3", "4th": "4"}
_UNIT = {"mm": 1, "millimetre": 1, "millimeter": 1, "mil": 1, "cm": 10, "centimetre": 10,
         "centimeter": 10, "m": 1000, "mt": 1000, "mtr": 1000, "metre": 1000, "meter": 1000,
         "ft": 304.8, "foot": 304.8, "feet": 304.8, "'": 304.8, "in": 25.4, "inch": 25.4,
         "inche": 25.4, '"': 25.4}
_N = r"\d+(?:\.\d+)?|\.\d+"
_FEET = re.compile(rf"(?P<f>{_N}) ?(?:'|(?:ft|feet|foot)(?=\b|\d))[ -]*(?:(?P<i>{_N})"
                   r"(?: (?P<a>\d)/(?P<b>\d+))? ?(?:\"|in\b|inch(?:es)?\b)|(?P<j>\d{1,2})(?![\d'.x]))?")
_ONE = re.compile(rf"(?P<n>{_N}) ?(?P<u>mm|millimet(?:re|er)s?|cms?|centimet(?:re|er)s?|mtrs?|mts?|"
                  r"met(?:re|er)s?|m|inch(?:es)?|"
                  r"in(?! (?:the|it|its|that|this|a|an|each|both|every|all|new|from|between|width|"
                  r"depth|length|<r))"
                  r"(?=[ .,;:]|$)|\")(?![a-z0-9])")
_BARE = re.compile(r"(?<![\w.<])\d+(?:\.\d+)?(?!\w|\.\d|>)")
_L = r"<l(\d+)>"
# A part of a sentence that tells why, and words that would make it tell where or what not.
_REASON = re.compile(r"\b(?:is|are|was|were|has|have|had|wont|will|isnt|arent|hits?|fouls?|sits?|fits?|bears?|hates?|"
                     r"likes?|says?|said|wants?|wanted|asked|ordered|needs?|needed|go(?=(?: go)* (?:there|here|in|today|tomorrow|"
                     r"now|soon|on))|as per|because|since|[a-z]{3,}ing)\b")
_PLACED = re.compile(r"\b(?:align\w*|flush|cent\w+|opposite|level|symm\w+|equal\w*|match\w*|fac(?:e|es|ed|ing)|square|line|"
                     r"parallel|near\w*|beside|next|against|touch\w*|close\w*|along|behind|clear\w*|not|no|dont|except\w*|"
                     r"exclud\w*|includ\w*|leav\w*|keep\w*|start\w*|end\w*|stay\w*|only|just|but|if|unless|until|when|same|"
                     r"remain\w*|exist\w*|follow\w*|meet\w*|shar\w*|which|who|whose|everything|anything|nothing|something|"
                     r"other|others|rest|sorry|actually|wait|mean|meaning|undo\w*|redo\w*|swing\w*|open\w*)\b")
_AREA = re.compile(rf"(?:{_N}) ?(?:sq\.? ?(?:m|ft|mt|met\w+|feet)\b|m2\b|m²|sqm\b|sqft\b)")

# Other words for a kind of room, used only when no name of the plan has them.
ALIKE = {
    "toilet": "toilet|bath|bathroom|washroom|wc|loo|lavatory|restroom|powder room|shower room",
    "bed": "bed room|bedroom|bed|br|b r|bdrm", "kitchen": "kitchen|kitchenette",
    "living": "living room|living|hall|lounge|sitting room|drawing room|drawing hall",
    "stair": "stair|stairs|staircase|stairwell", "passage": "passage|corridor|hallway|lobby|foyer",
    "work": "office|cabin", "store": "store|store room|storage|storeroom",
    "outside": "balcony|terrace|verandah|veranda"}


LIKE = {"pooja": "puja prayer mandir", "puja": "pooja prayer mandir", "mandir": "pooja puja prayer",
        "gents": "mens men male", "ladies": "womens women female", "kids": "children childrens",
        "verandah": "veranda", "lounge": "loungue"}


_DIGITS = str.maketrans("૦૧૨૩૪૫૬૭૮૯०१२३४५६७८९", "01234567890123456789")


def fractions(text: str) -> str:
    """Keep a printed fraction together with the whole number before it."""
    text = re.sub(r"(\d)\s+(?=[¼½¾])", r"\1", text)
    return text.replace("¼", ".25").replace("½", ".5").replace("¾", ".75")


def _words(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9\u0900-\u097f\u0a80-\u0aff]+", " ",
                           text.lower().translate(_DIGITS)).split())


def apart(a: str, b: str, most: int = 2) -> int:
    """Letters wrong, missing, too many or swapped, at most ``most`` + 1."""
    if abs(len(a) - len(b)) > most:
        return most + 1
    rows = [list(range(len(b) + 1))]
    for i, x in enumerate(a, 1):
        row = [i]
        for j, y in enumerate(b, 1):
            best = min(rows[-1][j] + 1, row[-1] + 1, rows[-1][j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                best = min(best, rows[-2][j - 2] + 1)
            row.append(best)
        rows.append(row)
    return min(rows[-1][-1], most + 1)


def _near(word: str, known) -> str:
    """The one known word that this is a slip of, or nothing."""
    if len(word) < 4 or word in known:
        return ""
    most = 1 if len(word) < 8 else 2
    found = [(apart(word, k, most), k) for k in known if len(k) > 3]
    found = sorted(f for f in found if f[0] <= most)
    return found[0][1] if found and (len(found) == 1 or found[1][0] > found[0][0]) else ""


class Names:
    """The rooms of a plan as people call them."""

    def __init__(self, rooms: list[str]):
        self.rooms = list(dict.fromkeys(rooms))
        self.calls: dict[str, set[int]] = {}
        self.kinds: dict[str, list[int]] = {}
        for n, name in enumerate(self.rooms):
            plain = re.sub(r"\brm\b", "room", _words(name))  # as in the sentence
            kind = kind_of(name)
            self.kinds.setdefault(kind, []).append(n)
            number = (re.search(r"\d+$", plain) or [""])[0]
            stem = plain[:len(plain) - len(number)].strip()
            if not stem:
                continue
            stems = {stem, stem.replace(" ", "")}
            if stem.endswith(" room"):
                stems.add(stem[:-5])
            elif " " not in stem:
                stems.add(f"{stem} room")
            if "bed room" in stem or stem.endswith("bedroom") or stem.endswith("bed"):
                base = re.sub(r" ?bed ?(room)?$", "", stem)
                stems |= {f"{base} {b}".strip() for b in ("bed", "bedroom", "bed room", "br",
                                                         "bdrm")}
                if base == "master":
                    stems |= {"mbr", "m bed", "master"}
            elif kind == "bed" and stem.endswith(" room"):
                stems |= {f"{stem[:-5]} {b}" for b in ("bedroom", "bed", "bed room")}
            first = stem.split(" ")[0] if " " in stem else ""
            for own, others in LIKE.items():
                if own in stem.split():
                    stems |= {stem.replace(own, o) for o in others.split()}
                    stems |= {o for o in others.split() if first in ("", own)}
            if first and kind in ALIKE:  # "ladies loo"
                stems |= {f"{first} {a}" for a in ALIKE[kind].split("|")}
            if first and len(first) > 3 and not number:
                stems.add(first)
            for s in stems:
                for call in ({f"{s} {number}", f"{s}{number}", s} if number else {s}):
                    self.calls.setdefault(call, set()).add(n)
        for kind, names in ALIKE.items():
            # "bath" for a toilet, but only where the plan does not call something else so
            mine = self.kinds.get(kind, [])
            for name in names.split("|"):
                own = [n for n in mine if any(apart(name, w) <= 1 for w in _words(
                    self.rooms[n]).split())] if len(name) > 5 else []
                if own and name not in self.calls:  # "veranda" is the Verandah, not any balcony
                    self.calls[name] = set(own)
                for n in mine:
                    number = (re.search(r"\d+$", _words(self.rooms[n])) or [""])[0]
                    for call in ({f"{name} {number}", f"{name}{number}"} if number else set()):
                        if call not in self.calls or self.calls[call] & set(mine):
                            self.calls.setdefault(call, set()).add(n)
                if mine and name not in self.calls:
                    self.calls[name] = set(mine)
        self.long = sorted(self.calls, key=lambda c: (-len(c.split()), -len(c)))
        self.vocab = {w for c in self.calls for w in c.split() if len(w) > 3}

    def short(self, text: str, known) -> str:
        """ "mtg room", "srv": the letters of one room's name, some left out. """
        own = {w for name in self.rooms for w in _words(name).split() if len(w) > 3}

        def full(m):
            word = m[0]
            if word in known or word in _UNIT:
                return word
            thin = not re.search("[aeiou]", word[1:])
            fits = {w for w in own if w.startswith(word) or thin and w[0] == word[0]
                    and self._within(word, w)}
            return fits.pop() if len(fits) == 1 else word

        return re.sub(r"(?<![\w<])[a-z]{3,5}(?![\w>])", full, text)

    @staticmethod
    def _within(short: str, word: str) -> bool:
        letters = iter(word)
        return all(c in letters for c in short)

    def tag(self, text: str, found: list) -> str:
        """Every room in the text becomes <rN>; ``found`` holds (rooms, plural, word) for each."""
        plural = {self._many(c): c for c in self.long if self._many(c)}
        every = sorted([*self.long, *plural], key=lambda c: (-len(c.split()), -len(c)))
        if not every:
            return text
        pattern = re.compile(r"(?<![\w<])(" + "|".join(re.escape(c) for c in every)
                             + r")(?![\w>])(?! (?:plan|floor|building|layout|level)\b)")

        def mark(m):
            call = m[1]
            many = call in plural and call not in self.calls
            found.append((sorted(self.calls[plural[call] if many else call]), many, call))
            return f"<r{len(found) - 1}>"

        return pattern.sub(mark, text)

    @staticmethod
    def _many(call: str) -> str:
        if call.endswith("s") or call[-1].isdigit() or len(call) < 3:
            return ""
        return call[:-1] + "ies" if call.endswith("y") and call[-2:-1] not in "aeiou" else (
            call + "es" if call.endswith("ch") else call + "s")


@dataclass
class _Line:
    """One instruction, its words made plain."""

    text: str
    lengths: list = field(default_factory=list)
    rooms: list = field(default_factory=list)  # (numbers of the rooms, more than one, word)
    quotes: list = field(default_factory=list)
    joined: bool = False  # by "and" or a comma to the one before

    def has(self, *words: str) -> bool:
        return any(re.search(rf"\b{w}\b", self.text) for w in words)

    def mm(self, n) -> int:
        return self.lengths[int(n)]

    def but(self, text: str) -> "_Line":
        return _Line(" ".join(text.split()), self.lengths, self.rooms, self.quotes, self.joined)


_SIDE = r"(LEFT|RIGHT|TOP|BOTTOM)"
_THE = r"(?:the |SAME |a )*"
# "600 from the left", "750 up from the bottom corner", "at 2100 from the top"
_FROM = re.compile(rf"(?:at )?{_L} (?:(?:gap|distance|space|away|in|up|down|clear|UP|DOWN|IN|OUT|OFF|off|along|{_SIDE[1:-1]}) )*"
                   rf"(?:from|off|below|under|above|(?:to the )?(?:LEFT|RIGHT) of|short of|inside) "
                   rf"{_THE}(?:far )?{_SIDE}(?: hand)?(?: side| end| WALL| CORNER| edge| face)*"
                   r"(?: of (?:the |SAME )*WALL)?")
_CORNER = re.compile(rf"{_SIDE}(?: hand)?(?: and| of| ,)? {_SIDE}(?: hand)?(?: CORNER| end)?"
                     rf"|CORNER (?:at |on |in )?{_THE}{_SIDE}(?: and| ,)? {_SIDE}")


class _Parser:
    def __init__(self, rooms: list[str], feet: bool, chosen: bool):
        self.names, self.feet, self.chosen = Names(rooms), feet, chosen
        self.last: dict = {}  # what "it" is: {"what", "where"} or {"room"}
        self.verb = self.typed = self.before = ""
        self.done: list[dict] = []
        self.after = ""  # the instruction that comes next
        self.wall: dict = {}  # the wall that the last change of a room has moved
        self.skipped: list[str] = []
        self.doubts: list[str] = []  # what the user has to confirm
        self.known = set(_CANON) | _PLAIN | self.names.vocab | set(_NUMBERS) | set(_TENS) | {
            w for p in _OF_LONG for w in p.split()}

    # ---- words -------------------------------------------------------------

    @staticmethod
    def plain(text: str, quotes: list) -> str:
        text = fractions(text)
        for a, b in (("’", "'"), ("‘", "'"), ("′", "'"), ("″", '"'), ("”", '"'), ("“", '"'),
                     ("''", '"'), ("×", " x "), ("–", "-"), ("—", " , "),
                     ("&", " and "), ("→", " to "), ("->", " to "), ("<", " "), (">", " "), ("w/", " with ")):
            text = text.replace(a, b)

        text = re.sub(r"\+ ?(?=\d)", " extra ", text).replace("+", " and ")

        def quote(m):
            quotes.append(" ".join(m[2].split()))
            return f"{m[1]} <q{len(quotes) - 1}> "

        # A name in quotes; not the marks of feet and inches.
        text = re.sub(r"""(^|[\s(:,])["']([^\W\d][^"']{0,38}[\w.)])["'](?![\w])""", quote, text)
        text = unclear.state(unclear.smooth(text.lower()))
        text = re.sub(r"\b(?:repeat|restore|redo|bring back)\b[^.;,]*\bundone\b", "redo", text)
        text = re.sub(r"\b(don|can|won|shouldn|mustn|doesn|isn)'?t\b", r"\1t", text)
        text = re.sub(r"\blet's\b", "lets", text)
        text = re.sub(r"\bi'(?:d|ll|m|ve)\b", "i", text)
        text = re.sub(r"\brm\b\.?", "room", text)
        text = re.sub(r"\bfix (.{2,60}?) in place\b", r"lock \1", text)
        text = re.sub(r"\bfix (.{2,60}?) in (?:its |their )?positions?\b", r"lock \1", text)
        text = re.sub(r"\bin place\b(?! of)", " ", text)
        text = re.sub(r"\btake ((?:the |my |that |this |these )?(?:last |latest )?(?:\w+ )?(?:change|edit|"
                      r"step|move)s?) back\b", r"undo \1", text)
        text = re.sub(r"\btake ((?:the |that |this |its |whole |entire )*[^\d,.;]{2,50}?) out\b"
                      r"(?! (?:by |\d|to ))", r"remove \1", text)
        text = re.sub(r"\bundone\b(?=.*\bagain\b)", "redo", text)
        text = re.sub(r"\binside (?=walls?\b|partitions?\b)", "inner ", text)
        text = re.sub(r"\bpartition (?=walls?\b(?! between))(?=.*\ball\b)", "inner ", text)
        text = re.sub(r"\b(?:so (?:that )?)?(?:i|we) (?:\w+ )?(?:to )?(?:be able to|can|could) (?:move|edit|change|shift|"
                      r"adjust|touch)\b[^.,;]*(?=[.,;]|$)", lambda m: "unlock" if "again" in m[0] and not re.search(
                          r"\bunlock|\block", text) else m[0] if not re.search(r"\bunlock|\block", text) else " ", text)
        text = re.sub(r"\bone (?:half|part|room) (?:above|below|over|under) the other\b", "top and bottom", text)
        text = re.sub(r"\bleave (.{2,60}?) alone\b", r"lock \1", text)
        text = re.sub(r"\bleave (?=(?:the |that |this |its |[a-z]+ )?(?:walls?|partitions?|doors?|windows?)\b)",
                      "lock ", text)
        if re.search(r"\bagain\b|\blocked\b", text) and not re.search(r"\bunlock", text):
            text = re.sub(r"\blet (?:me|us) (?:be able to )?(?:move|edit|change|shift|adjust) ([^\d.,;]{2,40}?)"
                          r"(?: again)?(?= *(?:[.,;]|$))", r"unlock \1", text)
        # "can we have a pantry in the corner", but not "can we have a wider door"
        text = re.sub(r"\b(?:can|could|may|shall) (?:i|we|you) (?:please )?have "
                      r"(?=an? (?!\w+er\b|bit\b|little\b|more\b|look\b|word\b))", "add ", text)
        text = re.sub(r"\b(add|make|create|have|put|build|insert|fit) (?:me |us )?a (?:very )?"
                      r"(?:little|tiny|small|cute|nice|proper|simple) "
                      r"(?=(?:[a-z]+ ){1,3}(?:in|at|on|to|called|named)\b)", r"\1 a ", text)
        text = re.sub(r"\b(top|bottom|left|right|head|foot|north|south|east|west) of (?:the )?"
                      r"(?:drawing|sheet|page|plan)\b(?! ?room)", r"\1", text)
        text = re.sub(r"\bpop (?=an? )", "add ", text)
        text = re.sub(r"\bamt\b\.?", "amount", text)
        text = re.sub(r"\b(?:quite |such |bit of |is |s )*an? (?:tight |real |bit of a |right )*squeeze\b", " ", text)
        text = re.sub(r"\b(?:let me|i want to|i need to|i have to) (?:edit|change|work on|touch)\b(?! .*\bto\b)",
                      " ", text)
        text = re.sub(r"\bput (?:that|the|my|this) (?:last )?(?:change|edit|step) back\b", "redo", text)
        text = re.sub(r"\(? ?(?:all )?in mm ?\)?|\(mm\)", " ", text)
        text = re.sub(r"[()\[\]]", " ", text)
        text = re.sub(r"\b(?:on|in|across) (?:the|this) (?:plan|drawing|sheet|page|layout|floor|floor plan)"
                      r"\b(?! room)", " ", text)
        text = re.sub(r"\b(n|s)(e|w)\b(?= (?:corner|of|end))", lambda m: {"n": "top", "s": "bottom"}[
            m[1]] + {"e": " right", "w": " left"}[m[2]], text)
        text = re.sub(r"\b(wall|partition) (?:dividing|separating)\b", r"\1 between", text)
        text = re.sub(r"\b(?:dividing|separating|common|shared|party) (?=walls?\b|partitions?\b)", "", text)
        text = re.sub(r"\bdont let (.{2,60}?) (?:move|change|shift)\b", r"lock \1", text)
        text = re.sub(r"(?<=[a-z])'s?(?= |$)", "", text)
        text = re.sub(r"(\d),(\d{3})\b", r"\1\2", text)
        text = re.sub(r"\b(?:no\.?|number|nr\.?|num\.?) ?(?=\d{1,2}\b(?! ?(?:x|mm|cm|m|ft)\b))", "", text)
        text = re.sub(r"(?<=[a-z])[-_/#](?=[a-z\d])", " ", text)
        text = re.sub(r"(?<!\S)#(?=\d)", "", text)
        text = re.sub(r"\b(" + "|".join(_ORDER) + r") (bed ?room|toilet|bath(?:room)?|cabin)\b",
                      lambda m: f"{m[2]} {_ORDER[m[1]]}", text)
        return " ".join(text.split())

    def measure(self, text: str, lengths: list) -> str:
        def keep(mm: float) -> str:
            if not math.isfinite(mm):
                raise _Ask("This length is too large. Check the number and unit.")
            lengths.append(round(mm))
            return f" <l{len(lengths) - 1}> "

        # A dash between feet and inches is a separator. Never discard a minus sign.
        text = re.sub(r"(\d *(?:'|ft|feet|foot)) *- *(?=\d)", r"\1 ", text)
        if re.search(r"\d[eE][+-]?\d|\bpoint (?:one|two|three|four|five|six|seven|eight|nine|zero)\b", text):
            raise _Ask("Write the length in decimal form with its unit.")
        if re.search(r"[-−] *(?=\.?\d)", text):
            raise _Ask("Give a positive length and say which way to move.")
        text = re.sub(r"(\d),(\d{1,2})(?= *(?:(?:wide|deep|long|thick|by)\b|x *\d))", r"\1.\2", text)

        def fraction(m):
            a, b = int(m[2]), int(m[3])
            if not b or a >= b:
                raise _Ask("Check the fraction and write the length as a decimal.")
            return str(float(m[1] or 0) + a / b)

        text = re.sub(r"(?<![\d.])(?:(\d+) )?(\d+)/(\d+)(?= *(?:[\"']|mm|cm|m|ft|feet|foot|in))",
                      fraction, text)
        name = r"(mm|cm|m|metre|meter|foot|feet|ft|inch|inches)"
        if re.search(r"\b(?:hundred|thousand|quarters?)\b.*\b(?:mm|cm|m|met(?:re|er)s?|feet|foot|ft|inch(?:es)?)\b", text):
            raise _Ask("Write the full length in digits with its unit.")
        before_unit = r"(?= (?:and a half )?(?:mm|cm|m|met(?:re|er)s?|feet|foot|ft|inch(?:es)?)\b)"
        text = re.sub(r"\b(" + "|".join(_TENS) + r")(?: (one|two|three|four|five|six|seven|eight|nine))?"
                      + before_unit, lambda m: str(_TENS[m[1]] + _NUMBERS.get(m[2], 0)), text)
        text = re.sub(rf"\b(?:a|an|one) {name}(?: and a half)\b",
                      lambda m: keep(self.unit(m[1]) * 1.5), text)
        text = re.sub(r"\b(" + "|".join(_NUMBERS) + r")" + before_unit,
                      lambda m: str(_NUMBERS[m[1]]), text)
        text = re.sub(r"\b(\d+) and a half\b", r"\1.5", text)
        text = re.sub(rf"\b(?:a )?half (?:a |an )?{name}\b",
                      lambda m: keep(self.unit(m[1]) / 2), text)
        text = re.sub(rf"\b(?:a|an) {name}\b(?! ?\d)", lambda m: keep(self.unit(m[1])), text)
        # "3 x 4 m": the unit counts for both
        unit = r"(mm|cm|mtrs?|met(?:re|er)s?|m|ft|feet|')"
        text = re.sub(rf"(?<![\d.])({_N}) ?(?:x|by|\*) ?({_N}) ?{unit}(?![a-z0-9])", r"\1 \3 x \2 \3",
                      text)
        # "from 900 to 1000": only what it becomes counts
        text = re.sub(rf"\bfrom {_N} ?(?:mm|cm|m|ft|')? (?=to \d)", "", text)

        def feet(m):
            if m["b"] and not int(m["b"]):
                raise _Ask("Check the fraction and write the length as a decimal.")
            inches = float(m["i"] or m["j"] or 0) + (int(m["a"]) / int(m["b"]) if m["a"] else 0)
            return keep(float(m["f"]) * 304.8 + inches * 25.4)

        text = _FEET.sub(feet, text)
        text = _ONE.sub(lambda m: keep(float(m["n"]) * self.unit(m["u"])), text)
        whole = text

        def bare(m):
            value, before, after = float(m[0]), whole[:m.start()].rstrip(), whole[m.end():]
            if value >= 50:
                return keep(value)
            size = re.search(r"(?:^|\W)(?:x|by)$", before) and re.search(r"[\d>] (?:x|by)$", before) \
                or re.match(r" ?(?:x|by) ?[\d<]", after)
            if "." in m[0] or size or re.match(r" (?:wide|deep|long|width|length)\b", after):
                return keep(value * (304.8 if self.feet else 1000))
            return m[0]

        return " ".join(_BARE.sub(bare, text).split())

    @staticmethod
    def unit(name: str) -> float:
        name = name.strip(".")
        return _UNIT.get(name) or _UNIT[name[:-1]] if name != "inches" else 25.4

    def tidy(self, text: str) -> str:
        """Slips of the pen in words that are known."""
        out = []
        for word in re.split(r"(<[lrq]\d+>|[a-z]+)", text):
            if word.isalpha() and word not in self.known and word not in _REAL and not any(
                    word.endswith(e) and word[:-len(e)] in self.known
                    for e in ("s", "ed", "ing", "es", "d")) and self._canon(word) == word:
                word = _near(word, self.known) or word
            out.append(word)
        return "".join(out)

    def lines(self, text: str) -> list[_Line]:
        lengths: list = []
        rooms: list = []
        quotes: list = []
        for name in sorted(self.names.rooms, key=len, reverse=True):
            if re.search(r"[^\w ]", name):  # "Living / Dining", "Bedroom - 3": as on the drawing
                text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", f" {_words(name)} ", text, flags=re.I)
        text = self.plain(text, quotes).translate(_DIGITS)
        numbered = "|".join(sorted({re.escape(c) for c in self.names.calls if not c[-1].isdigit()
                                    and any(f"{c} {k}" in self.names.calls for k in range(1, 30))},
                                   key=len, reverse=True))
        text = re.sub(r"\b([a-z]{4,}) ?wards?\b", lambda m: f"towards {m[1]}" if m[1] in
                      self.names.calls else m[0], text)
        text = self.names.short(self.tidy(text), self.known)
        for _ in range(3 if numbered else 0):  # "bed room 1 and 2"
            text = re.sub(rf"\b({numbered})s? (\d+) ?(,|and|to|/) ?(\d{{1,2}})(?! ?(?:x|by|mm|cm|m|ft|"
                          r"feet|'|\"|\d|\.\d|in|inch))\b", r"\1 \2 \3 \1 \4", text)
            text = re.sub(rf"\b({numbered}) (one|two|three|four) (?=(?:door|window|wall)\b)",
                          lambda m: f"{m[1]} {_NUMBERS[m[2]]} ", text)
            text = re.sub(rf"\b({numbered}) (one|two|three|four)\b(?! (?:MORE|x|by|mm|cm|m|ft|feet|door|"
                          r"window|wall|and a half))", lambda m: f"{m[1]} {_NUMBERS[m[2]]}", text)
        text = self.names.tag(text, rooms)
        for m in re.finditer(r"<r(\d+)> (\d{1,2})(?= (?:doors?|windows?|walls?)\b|$)", text):
            _, _, call = rooms[int(m[1])]
            if numbered and re.fullmatch(numbered, call):
                raise _Ask(f"Which room is meant? There is no {call} {m[2]} on the plan.")
        text = re.sub(r"\bwhere (?:the )?(<r\d+>) (?:meets|joins|touches) (?:the )?(<r\d+>)",
                      r"between \1 and \2", text)
        text = self.renamed(text, rooms, quotes)
        text = self.measure(text, lengths)
        # "... 5 x 8 and the other one the same size"
        text = re.sub(rf"({_L} ?(?:x|by) ?{_L})([^<]*<r\d+>[^<]*?)\b(?:(?:to|be|is|exactly|the|very|also) )*"
                      r"same size\b", r"\1\4 MAKE \1", text)
        # "that much", "half that width": the length said before
        for m in re.finditer(r"(\bhalf (?:of )?)?\b(?:(?:that|the same|this|same) (?:much|amount|distance|"
                             r"width|depth|thickness|size)\b|(?<=by )(?:the )?same\b(?! \w+ as))", text):
            before, after = text[:m.start()], text[m.end():]
            known = re.findall(_L, before)
            if not known or re.search(r"(?:^|\b(?:it|them)|[.;!?]) *$", before) or re.match(
                    rf"[^.;]*{_L}", after):
                continue
            lengths.append(round(lengths[int(known[-1])] / (2 if m[1] else 1)))
            text = f"{before}<l{len(lengths) - 1}>{after}"
            break
        text = _LONG.sub(lambda m: _OF_LONG[m[1]], text)
        text = re.sub(r"(?<![<\w])[a-z]+(?![\w>])", lambda m: self._canon(m[0]), text)
        text = re.sub(r"\b(DOOR|WINDOW)\b([^.;,]*?) NAME (?:a |an |the )?(?=(?:DOOR|WINDOW)\b)",
                      r"TURN \1\2 INTO a ", text)
        text = re.sub(r"\b(?:TURN|MAKE) (SAME) NAME\b", r"NAME \1", text)
        text = re.sub(r"\bDROP\b(?=[^.;]*<l)", "MOVE DOWN", text)
        text = re.sub(r"\bLOSE (?=(?:(?:the|a|that|THIS|ALL|SAME|LEFT|RIGHT|TOP|BOTTOM|<r\d+>) )*"
                      r"(?:WALL|DOOR|WINDOW)\b)", "DEL ", text)
        text = re.sub(r"\bLOSE\b(?=[^.;]*<l)", "SHRINK", text)
        text = re.sub(r"\bGAIN\b(?=[^.;]*from (?:the )?<r)", "GIVE", text)
        for old, new in (("DROP", "DEL"), ("LOSE", "DEL"), ("GAIN", "GROW")):
            text = re.sub(rf"\b{old}\b", new, text)
        text = re.sub(r"\b(DOOR|WINDOW) GO (?=in\b|INTO\b|on\b)", r"ADD a \1 ", text)
        text = re.sub(r"\bGO\b(?=[^.;]*<l)", "MOVE", text)
        text = re.sub(r"(WALL|DOOR|WINDOW)((?: [a-z]+)*) GO\b(?! \w)", r"\1\2 DEL", text)
        text = re.sub(r"\bGO\b", "go", text)
        text = re.sub(r"\bno (?:MORE |ADD )?(DOOR|WINDOW|WALL)\b(?: at ALL)?", r"DEL \1", text)
        text = re.sub(r",? (?:and )?not (?:the |in )*<r\d+>(?: DOOR| WINDOW| WALL)?", " ", text)
        text = re.sub(r"\b(WIDE|DEEP|LONG) (?:to |be |is |SAME |MAKE )*(DOWN|UP)(?= by| <l)", lambda m: f"{m[1]} "
                      + ("SHRINK" if m[2] == "DOWN" else "GROW"), text)
        text = re.sub(r"\b(WINDOW|DOOR) (?:to|INTO) (?:a )?(?=(?:WINDOW|DOOR)\b)", r"\1 TURN INTO a ", text)
        # "900, sorry, 950" and "450 from the right. No, 600 from the right"
        size = r"<l\d+>(?: (?:x|by) <l\d+>)?"
        for _ in range(3):
            text = re.sub(rf"({size})([^<]*?)[\s,.;]*\b(?:(?:sorry|actually|wait|no|i mean|correction|oops|"
                          rf"rather)\b[\s,.]*)+(?:(?:MAKE|NAME|TURN|SAME|to|by|that)\b ?)*({size})"
                          r"(?: from (?:the )?(?:LEFT|RIGHT|TOP|BOTTOM)(?: end| side)?)?(?= *(?:$|[.,;]|and\b))",
                          r"\3\2", text)
        text = re.sub(r"(<q\d+>) (?=NAME\b)", r"\1 . ", text)
        text = re.sub(r"\b(?:knock|chop|lop) (<l\d+>) (?:off|OUT of|from) ((?:the |SAME )*(?:<r\d+> )?(?:DOOR |WINDOW )?"
                      r"(?:WIDE|DEEP|LONG))\b", r"SHRINK \2 by \1", text)
        text = re.sub(r"\bMAKE (?:the )?(SAME|THIS) (?:INTO )?a (DOOR|WINDOW)\b(?! (?:<|\w))", r"TURN \1 INTO a \2", text)
        text = re.sub(r"(<l\d+>) (?:below|under|DOWN from) (?=(?:the )?TOP\b)", r"\1 from ", text)
        text = re.sub(r"(<l\d+>) (?:above|over|UP from) (?=(?:the )?BOTTOM\b)", r"\1 from ", text)
        # "window to door. The one on the bottom wall of the kitchen"
        which = rf"((?:along|on|at|in) {_THE}{_SIDE}(?: side)?(?: WALL)?(?: (?:of|in) {_THE}<r\d+>)?)"
        text = re.sub(rf"\b(WALL|DOOR|WINDOW)\b([^.;]*)[.;] ?(?:the |that )SAME {which} *(?=$|[.;])",
                      r"\1 \3 \2", text)
        # "split it upright. A 125 thick wall, 3.6 m from the right"
        text = re.sub(rf"\b(SPLIT\b[^.;<]*<r\d+>[^.;<]*|ADD WALL [^.;]*(?:FLAT|UPRIGHT)[^.;]*)[.;] ?(?:(?:MAKE|SAME|MOVE|"
                      rf"ADD|WALL|a|the|is|to|be|should|{_SIDE}|,) ?)*(?=<l\d+>)(?![^.;]*(?:<r|DOOR|WINDOW))", r"\1 , ", text)
        return self._parts(text, lengths, rooms, quotes)

    def renamed(self, text: str, rooms: list, quotes: list) -> str:
        """ "call <r0> Dry Store" becomes "rename <r0> <q0>", the name as it was typed."""
        word = r"(?:[a-z][a-z']*|\d{1,2}|<r\d+>)"
        name = rf"({word}(?: {word}){{0,5}}?)"
        stop = (r"(?= *(?:$|[.,;:?!]|(?:please|pls|plz|instead|henceforth|now|from now on|thanks|thx|"
                r"rather|too|also|as well)\b(?= *(?:$|[.,;:?!]))|and (?:<r\d+> [a-z]|(?:the|it|its|then|also|" + "|".join(sorted(
                    w for w, k in _CANON.items() if k.split()[0] in VERBS and k != "SAME")) + r")\b)))")
        room = r"(?:the )?(?:remaining |rest of the |old |current |existing )?<r(\d+)>(?: (?:room|label|name|text|title))*"
        call = r"(?:rename|relabel|retitle|call|name|label|title|change the (?:name|label) (?:of|on|for))"
        be = (r"(?:(?:should|shall|must|to|is|will|needs to|has to|is to|can|now|just|instead|be) )*"
              r"(?:say|read|reads|called|named|labelled|labeled|known as|become|becomes|renamed(?: to| as)?|"
              r"relabelled(?: to| as)?)")

        def give(number, called, all_):
            plain = re.sub(r"<r(\d+)>", lambda m: rooms[int(m[1])][2], called).strip()
            first = plain.split(" ")[0]
            if not plain or re.search(r"\b(?:door|window|wall|opening|partition)s?\b", plain) or (
                    _CANON.get(first, "") in ("GROW", "SHRINK", "MAKE", "WIDE", "DEEP", "LONG")
                    or first in ("to", "be", "too", "very") or re.search(r"\d ?(?:mm|cm|m|ft)\b", plain)):
                return all_
            quotes.append(self.as_typed(plain))
            return f" rename <r{number}> <q{len(quotes) - 1}> "

        for pattern, a, b in (
                (rf"\b{call} {room}(?: as| to| into)?(?: be)? (?!as\b|to\b){name}{stop}", 1, 2),
                (rf"\b(?:change|turn|switch) {room} (?:to|into) (?:a |an |the )?{name}{stop}", 1, 2),
                (rf"{room} {be} (?:as )?{name}{stop}", 1, 2),
                (rf"(?<=<q\d> )and {room} (?:to |as |into )?{name}{stop}", 1, 2),
                (rf"\b(?:put|use|give|write) {name} (?:as|for) (?:the )?(?:name|label|title) "
                 rf"(?:for|of|to|on|in) {room}", 2, 1)):
            for _ in range(4):
                new = re.sub(pattern, lambda m, a=a, b=b: give(m[a], m[b], m[0]), text)
                new = " ".join(new.split())
                if new == text:
                    break
                text = new
        return text

    def as_typed(self, plain: str) -> str:
        """These words as they stand in the typed text, with their capitals."""
        want = re.sub(r"\W", "", re.sub(r"\band\b", "", plain))
        words = self.typed.split()
        low = [re.sub(r"[^\w ]+", "", re.sub(r"['’]s?\W*$", "", w.lower())) for w in words]
        low = ["" if w == "and" else w for w in low]
        tidy = [self.tidy(w) for w in low]
        for i in range(len(words)):
            for k in range(i + 1, min(len(words), i + 8) + 1):
                got = " ".join(words[i:k])
                if want in ("".join(low[i:k]), "".join(tidy[i:k])):
                    return got.strip(" .,;:!?'\"")
        return plain

    @staticmethod
    def _canon(word: str) -> str:
        if word in _CANON:
            return _CANON[word]
        for end in ("s", "ed", "d", "ing"):
            if word.endswith(end) and word[:-len(end)] in _CANON and word not in _PLAIN:
                return _CANON[word[:-len(end)]]
        if word.endswith("ing") and len(word) > 6 and word[-4] == word[-5]:  # trimming
            return _CANON.get(word[:-4], word)
        return _CANON.get(word[:-3] + "e", word) if word.endswith("ing") else word

    def _parts(self, text: str, *found) -> list[_Line]:
        """One line for every instruction."""
        out: list[_Line] = []
        # "..., move the east wall to suit" only says which side
        text = re.sub(rf"(?:,|\band\b|\bby\b) *(?:(?:MOVE|MAKE|adjust\w*|use|using|only|just)\b ?)+"
                      rf"{_THE}{_SIDE} WALL(?: only| to suit| to fit| to accommodate| accordingly|"
                      r" to (?:get|do|achieve|reach|MAKE) (?:SAME|THIS|it|this|that|so)|"
                      r" for (?:SAME|THIS))*"
                      r"(?= ?(?:$|[.;,]))", r" on the \1 side", text)
        text = re.sub(rf"\b(?:using|via|through|with) {_THE}{_SIDE} WALL(?: only)?(?= ?(?:$|[.;,]|and\b))",
                      r" on the \1 side", text)
        for piece in re.split(r"[;\n!?:]+|\.(?!\d)|\b(?:and )?then\b|\bafter that\b|\balso\b|\bplus\b"
                              r"|\bnext\b(?! to)", text):
            words = re.split(r"(,(?: and\b)?|\band\b)", piece)
            now, joined = words[0], False
            for join, part in zip(words[1::2], words[2::2], strict=True):
                if self._starts(now, part):
                    out.append(_Line(now, *found, joined))
                    now, joined = part, True
                else:
                    now += f" {join} {part}"
            out.append(_Line(now, *found, joined))
        out = [o.but(o.text.strip(" ,-()")) for o in out if re.search(r"\w", o.text)]
        if len(out) > 1 or "," in text:
            out = [o for o in (self._told(o) for o in out) if re.search(r"\w", o.text)] or out
        return self._tied(out)

    @staticmethod
    def _told(line: _Line) -> _Line:
        """A line without the parts that only give a reason: "..., the beam bears on that one"."""
        def reason(part: str) -> bool:
            return bool(_REASON.search(part)) and not re.search(r"<[lrq]\d|\d", part) and not _PLACED.search(part) \
                and not set(re.findall(r"\b[A-Z]{2,}\b", part)) - {"SAME", "THIS", "WANT", "GO", "BOTH", "ALL"}

        return line.but(" , ".join(p for p in line.text.split(",") if not reason(p)))

    @staticmethod
    def _starts(before: str, part: str) -> bool:
        """Whether a new instruction begins here."""
        if not re.search(r"\w", before):
            return False
        if re.search(r"\bBETWEEN\b(?!.*\b(?:and|,)\b)", before) and re.match(
                r"\s*(?:the )?<r\d+>", part) and before.count("<r") % 2:
            return False
        if _FROM.search(part) and not re.search("GROW|SHRINK", part) and not re.search(r"<[lr]|WALL|DOOR|WINDOW", _FROM.sub(" ", part)):
            return False  # "set it out 600 from the left"
        lead = r"\s*(?:(?:please|the|to|lets|can|you|just|SAME|ok|now|pls|plz|are|is|i|we)\b ?)*"
        if re.match(lead + "(?:" + "|".join(VERBS) + r")\b", part) and not re.match(
                r"\s*(?:GROW|SHRINK)[A-Z ]*$", part):
            return True
        if re.match(rf"\s*(?:MORE|a|the other) (?:<l\d+> (?:WIDE )?)?(?:SAME )?.*{_SIDE[1:-1]}|"
                    r"\s*MORE (?:SAME )?.*<r", part) and re.search("WALL|DOOR|WINDOW", before):
            return True
        if "<q" in before and re.search(r"<r\d+>.*<q", part):
            return True
        if re.search("CORNER", part) and re.search(_L, before) and re.search(_L, part) and not (
                re.search("CORNER|<r", before)):
            return False  # "a closet 1 m wide and 80 cm deep in the top left corner of the lounge"
        if re.search(_L, before) and re.search(_L, part) and re.search(
                r"(?:MORE|GROW|SHRINK).*(?:WIDE|DEEP|LONG)", part) and re.search("WIDE|DEEP|LONG", before):
            return True  # "300 more in width and 200 more in depth"
        if re.search(r"NAME|TURN", before) and re.match(r"\s*(?:the )?<r\d+> (?:to|as|INTO|with)\b", part):
            return True
        # Where on the wall something is does not make it a thing of its own.
        rest = re.sub(r"\b(?:along|in|on|of) SAME WALL", " ", _FROM.sub(" ", part))
        noun = re.search(rf"<r\d+>|WALL|DOOR|WINDOW|{_SIDE} SAME", rest)
        if noun and re.search(_L, rest) and re.search(_L, before):
            return True
        # "delete the kitchen door and the toilet window": the same verb again
        new, old = (set(re.findall("WALL|DOOR|WINDOW", t)) for t in (rest, before))
        return bool(new and old and (new - old or re.search(rf"<r|{_SIDE}", rest)))

    @staticmethod
    def _busy(line: _Line) -> bool:
        """Whether a line says what to do."""
        return bool(re.search(_L, line.text) or any(line.has(v) for v in VERBS)
                    or line.has("UPRIGHT", "FLAT"))

    def _tied(self, lines: list[_Line]) -> list[_Line]:
        """Lines that only make sense with the one before or after them, put together."""
        out: list[_Line] = []
        side = re.compile(rf"^(?:(?:MOVE|MAKE|GIVE|adjust\w*|use|using|only|by|and|just|via|SAME|"
                          rf"ALL|the|to|it|is|OUT|off|do|from|on|at|with|please)\b ?)*{_SIDE}(?: WALL| side|"
                          r" end| only| to| suit| fit| accordingly| SAME| THIS| for| of| accommodate| that|"
                          r" should| MOVE| has| is)*$")
        topics: list[_Line] = []
        for n in range(len(lines) - 1, 0, -1):  # "a store in the top left corner. 1.2 x 1.5 m"
            if re.match(r"(?:size |MAKE |of )*<l", lines[n].text) and not re.search(
                    "<r|WALL|DOOR|WINDOW", lines[n].text) and lines[n - 1].has("CORNER") and (
                    "<l" not in lines[n - 1].text):
                lines[n - 1] = lines[n - 1].but(f"{lines[n - 1].text} , {lines[n].text}")
                del lines[n]
        for line in lines:
            same = re.match(r"^(?:and |the |for )*(<r\d+>)(?: DOOR| WINDOW| WALL)?s?,? (?:the |is |also )*"
                            r"(?:SAME|same|too|also|likewise|as well|ditto)$", line.text)
            if same and out and out[-1].text.count("<r") == 1:
                line = line.but(re.sub(r"<r\d+>", same[1], out[-1].text))  # "cabin 2 door same"
            if out and len(out) > 1 and re.match(
                    rf"^(?:MAKE |the |are |should |be |of |them )*BOTH\b[^<]*{_L}[^<]*$", line.text) and all(
                    re.search("WALL|DOOR|WINDOW|MORE", o.text) and not re.search(_L, o.text)
                    for o in out[-2:]):  # "..., another one on the right. Both 60 cm wide."
                size = re.sub(r"\b(?:BOTH|MAKE|of|them|the|are|should|be)\b", " ", line.text)
                out[-2:] = [o.but(f"{o.text} , {size}") for o in out[-2:]]
                continue
            if out and out[-1].has("WALL", "SPLIT") and re.fullmatch(
                    r"(?:(?:ADD|MOVE|MAKE|from|the|and|SAME|to|should|go|it) )*(?:UPRIGHT|FLAT)", line.text):
                out[-1] = out[-1].but(f"{out[-1].text} {line.text.split()[-1]}")
                continue  # "a partition down the middle, running north to south"
            if out and out[-1].has("ADD") and re.match(r"(?:in|on|at|along|from|near)\b", line.text) and not (
                    re.search(r"DOOR|WINDOW|<q", line.text) or any(line.has(v) for v in VERBS)) and (
                    self._fits(out[-1], line)):
                out[-1] = out[-1].but(f"{out[-1].text} , {line.text}")
                continue  # "a new door for the pooja, in the south wall 30 cm from its west end"
            m = side.match(line.text)
            if m and out and not topics and not re.search(_L, line.text):
                out[-1] = out[-1].but(f"{out[-1].text} on the {m[1]} side")
                continue
            line = line.but(re.sub(
                rf"\bby (?:MOVE|adjust\w*|using) {_THE}{_SIDE} WALL(?: only)?", r"on the \1 side",
                line.text))
            if not self._busy(line) and re.search("<r|WALL|DOOR|WINDOW", line.text) and (
                    line is not lines[-1]) and not (out and not topics and line.joined):
                topics.append(line)  # only says what comes next is about
                continue
            if topics and re.search("<r", " ".join(t.text for t in topics)):
                nouns = re.search("WALL|DOOR|WINDOW", topics[-1].text)
                if not re.search("<r", line.text) or line.has("SAME") and nouns:
                    # "Cabin 1 and 2, unlock the windows in both", "Lounge: a partition 90 thick"
                    text = re.sub(r"\b(?:in |of )?BOTH\b", " ", line.text) if len(topics) > 1 or \
                        topics[0].text.count("<r") > 1 else line.text
                    out += [line.but(f"{t.text} , {text}") for t in topics]
                    topics = []
                    continue
                if line.joined and nouns and re.search("WALL|DOOR|WINDOW", line.text):
                    # "Bath 1 door and guest room door are both to be locked"
                    verb = next((v for v in VERBS if line.has(v)), "")
                    sizes = " ".join(m[0] for m in re.finditer(_L, line.text))
                    out += [t.but(f"{verb} {t.text} {sizes}") for t in topics]
                    line = line.but(line.text.replace("BOTH", ""))
                    topics = []
            out += [*topics, line]
            topics = []
        return out + topics

    @staticmethod
    def _fits(one: _Line, two: _Line) -> bool:
        """Whether two lines name the same rooms, or only one of them names any."""
        a, b = ([tuple(x.rooms[int(n)][0]) for n in re.findall(r"<r(\d+)>", x.text)] for x in (one, two))
        return (not a or not b or set(b) <= set(a)) and not (_FROM.search(one.text) and _FROM.search(two.text))

    # ---- what is meant -----------------------------------------------------

    def where(self, line: _Line, skip=()) -> dict:
        """The part of the plan that a wall or an opening is on. Empty when it is not said."""
        text = line.text
        out: dict = {}
        many = line.has("ALL", "BOTH")
        rooms, kinds = [], []
        for m in re.finditer(r"<r(\d+)>", text):
            if int(m[1]) in skip:
                continue
            found, plural, _ = line.rooms[int(m[1])]
            if len(found) == 1:
                rooms.append(self.names.rooms[found[0]])
            else:
                kinds.append((found, plural or many))
        if kinds:
            found, every = kinds[0]
            if len(found) == 2 and line.has("BETWEEN"):  # "the wall between the bed rooms"
                return {"rooms": [self.names.rooms[n] for n in found]}
            if not every:
                raise _Ask("Which one: " + ", ".join(self.names.rooms[n] for n in found) + "?")
            kind = next((k for k, v in self.names.kinds.items() if v == found and k != "other"), "")
            out = {"kind": kind} if kind else {"rooms": [self.names.rooms[n] for n in found]}
            out["all"] = True
        if rooms:
            out["rooms"] = list(dict.fromkeys(rooms + out.pop("rooms", [])))
            out.pop("kind", None)
        side = self.side(line)
        if line.has("BETWEEN") and len(rooms) == 1 and not kinds and not line.has("OUTER"):
            raise _Ask("Between which two rooms?")
        if side and (out.get("rooms") or out.get("kind")) and not line.has("BETWEEN"):
            out["side"] = side
        if line.has("OUTER"):
            out["outer"] = True
        elif line.has("INNER"):
            out["inner"] = True
        elif not out and line.has("ALL"):
            out = {"all": True}
        if out.get("rooms") and (re.search(r"\bALL (?:[\w<>]+ ){0,4}(?:WALL|DOOR|WINDOW)", text)
                                 or line.has("BOTH") and len(out["rooms"]) == 1
                                 or "ALL SAME" in text):
            out["all"] = True
        if not out and (line.has("THIS") or self.chosen and not self.last):
            out = {"chosen": True}
        return out

    @staticmethod
    def side(line: _Line) -> str:
        """The side of a room that is named, not a direction to move to."""
        text = _FROM.sub(" ", line.text)
        for p in (rf"{_SIDE} (?:side |end |hand )?(?:<l\d+> )?(?:THICK )?(?:OUTER |INNER )?"
                  r"(?:WALL|DOOR|WINDOW)",
                  rf"\b(?:on|at|along|in|from|off) {_THE}{_SIDE}(?! CORNER)",
                  rf"(?:WALL|DOOR|WINDOW) (?:on |at |to |in )?{_THE}{_SIDE} (?:side|of|WALL|end)",
                  rf"{_SIDE} (?:side|end|face|edge|SAME)", rf"{_SIDE} of {_THE}<r",
                  rf"<r\d+> {_THE}{_SIDE} (?:WALL|side)", rf"facing {_SIDE}",
                  rf"WALL (?:[a-z]+ ){{0,4}}{_SIDE} of"):
            if m := re.search(p, text):
                return m[1].lower()
        return ""

    def going(self, line: _Line, what: str, where: dict) -> str:
        """Where to: a direction, or the room on that side."""
        text = _FROM.sub(" ", line.text)
        if m := re.search(rf"(?:INTO|to|in|UP to) {_THE}<r(\d+)>(?! (?:\w+ )?(?:WALL|DOOR|WINDOW))",
                          text):
            found = line.rooms[int(m[1])][0]
            if len(found) == 1 and what == "wall" and (m[0].startswith("INTO") or line.has(
                    "MOVE") and m[0].startswith("to")):
                return self.names.rooms[found[0]]
        if m := re.search(r"\bMOVE (?:SAME )?(?:by )?<l\d+> (?:to (?:the )?)?(LEFT|RIGHT|UP|DOWN|TOP|BOTTOM)\b"
                          r"(?! (?:WALL|side|end|hand|of|SAME))", text):
            return {"TOP": "up", "BOTTOM": "down"}.get(m[1], m[1].lower())
        plain = re.sub(rf"{_SIDE} (?:side |end |hand )?(?:OUTER |INNER )?(?:WALL|DOOR|WINDOW)|"
                       rf"(?:on|at) {_THE}{_SIDE}(?: side| end)?|{_SIDE} (?:side |end )?of", " ", text)
        if m := re.search(rf"\b(?:to|MOVE) {_THE}{_SIDE}\b|\b(LEFT|RIGHT|UP|DOWN|TOP|BOTTOM)\b", plain):
            word = m[1] or m[2]
            return {"TOP": "up", "BOTTOM": "down"}.get(word, word.lower())
        side = where.get("side")
        if side and re.search(r"\bOUT\b", text):
            return TOWARDS[side]
        if side and re.search(r"\b(?:in|inwards?|INTO|INNER)\b(?! the)", text):
            return TOWARDS[OTHER[side]]
        return ""

    def amount(self, line: _Line, every=False) -> tuple[int | None, bool]:
        """The length that says how much, and whether it is a difference ("by 300"). ``every``:
        also one with "from the top" behind it, where a size and not a place is meant."""
        text = line.text if every else _FROM.sub(" ", line.text)
        for m in re.finditer(_L, text):
            before = text[:m.start()].rstrip()
            by = bool(re.search(r"\b(?:by|MORE|MOVE|OUT|LEFT|RIGHT|UP|DOWN|GIVE)$", before)
                      or re.match(r"\s*(?:MORE|SHRINK|off|OUT|GROW)\b", text[m.end():]))
            return line.mm(m[1]), by
        return None, False

    def start(self, line: _Line) -> dict | None:
        """ "600 from the left" """
        m = _FROM.search(line.text)
        return {"side": m[2].lower(), "mm": line.mm(m[1])} if m else None

    def one(self, line: _Line) -> list[dict]:
        text = line.text
        if re.search(r"\beither\b.*\bor\b|\b(?:WIDE|DEEP|LONG|LEFT|RIGHT|TOP|BOTTOM) or (?:the |in )?"
                     r"(?:WIDE|DEEP|LONG|LEFT|RIGHT|TOP|BOTTOM)\b", text):
            raise _Ask("Which of the two should it be?")
        if line.has("AGAIN") or line.has("REDO"):
            if not re.search("<[rl]", text) and (line.has("REDO", "UNDO") or not re.search(
                    "WALL|DOOR|WINDOW", text)):
                return [{"do": "redo"}]
        if line.has("UNDO") and not re.search("<[rl]", text):
            n = re.search(r"\b(\d|" + "|".join(_NUMBERS) + r"|BOTH)\b", text)
            n = 1 if not n else 2 if n[1] == "BOTH" else int(_NUMBERS.get(n[1], n[1]))
            return [{"do": "undo"}] * min(n, 20)
        line = self.axes(line)
        text = line.text
        nouns = re.findall(r"\b(WALL|DOOR|WINDOW)\b", text)
        rooms = re.findall(r"<r(\d+)>", text)
        lengths = re.findall(_L, text)
        verbs = [v for v in re.findall(r"\b[A-Z]+\b", text) if v in VERBS]
        if "DOOR" not in nouns and self.last.get("what") != "door" and "FLIP" in verbs[1:]:
            verbs.remove("FLIP")
        if line.has("HINGE") and "DOOR" in nouns and not lengths and verbs and verbs[0] in (
                "ADD", "MOVE", "MAKE", "GIVE", "TURN"):
            verbs = ["FLIP"]  # "put the hinges on the other jamb"
        if "<q" in text and rooms and not lengths and not nouns and not line.has("CORNER"):
            return self._name(line, "", False)
        if re.match(r"\W*(?:please |can you )*(?:print|plot|export|save|count|how|what|when|who|where|why|"
                    r"show|zoom|calculate|email|is|are|does|do)\b", text) and not nouns:
            return [{"do": "unknown"}]
        if self.done and "where" in self.done[-1] and re.fullmatch(
                r"(?:(?:and|the|ALL) )*(?:WALL|DOOR|WINDOW)(?: (?:too|as well|ALL|also))+", text):
            return self.again(line)
        if not lengths and not line.has("HINGE") and _OTHER.search(text) or not nouns and not (
                lengths and rooms and verbs) and re.search(
                r"\b(?:print|spell|export|email|plot|desk|table|sofa|chair|pdf|dwg|share|mail|whatsapp)s?\b"
                r"(?! room| area| shop)", text):
            return [{"do": "unknown"}]
        if not verbs and re.match(r"(?:and |then )*(?:a|an|MORE) (?:<l\d+> )?(?:WIDE )?(?:DOOR|WINDOW)\b",
                                  text):
            verbs = ["ADD"]
        if self.done and not lengths and re.fullmatch(
                r"MAKE (?:the )?(?:existing|old|current|present) (?:SAME|WALL|DOOR|WINDOW)(?: only)?", text):
            return []  # "resize the existing one"
        if re.fullmatch(r"(?:SAME|THIS|the|is|just|i|mean|only|for|in|ALL|,| )*(?:THICK|WIDE|DEEP|LONG)"
                        r"(?: (?:only|not .*|though))?", text):
            return []  # "that's the thickness"
        if not verbs and line.has("HINGE", "ACROSS") and line.has("DOOR"):
            verbs = ["FLIP"]
        if not verbs and not (lengths and (nouns or rooms or self.last)) and not (
                self.verb and (nouns or rooms)):
            return [{"do": "unknown"}] if not (nouns or rooms) else []
        if self.done and rooms and re.search(r"\bdo (?:the )?SAME\b|\bSAME (?:for|goes|applies|with)\b|"
                                              r"likewise|ditto",
                                              text):
            return self.again(line)
        if self.done and rooms and not (verbs or lengths or nouns) and re.search(r"\bsame\b", self.words):
            return self.again(line)  # "cabin 2 same please"
        if not verbs:
            verb = self.verb if not lengths and self.verb else "MAKE"
            turned = re.search(r"\b(?:to|MOVE) (?:the )?(?:LEFT|RIGHT|TOP|BOTTOM)\b|\b(?:UP|DOWN)\b",
                               _FROM.sub(" ", text))
            if self.verb == "ADD" and line.has("MORE", "SAME") and (
                    nouns or self.last.get("what") in ("door", "window")):
                verb = "ADD"
            elif nouns and "WALL" not in nouns and turned and not line.has("WIDE"):
                verb = "MOVE"
        else:
            verb = verbs[0]
            if verb == "WANT" and len(verbs) > 1 and re.search(
                    rf"<r\d+>.*\bWANT (?:to |be |SAME )*{verbs[1]}\b", text):
                verb = verbs[1]  # "the balcony door needs shifting"
            elif verb == "MAKE" and len(verbs) > 1 or verb == "ADD" and len(verbs) > 1 and re.search(
                    rf"\bADD (?:to |be )*{verbs[1]}\b", text) and verbs[1] != "ADD":
                verb = verbs[1]  # "to be locked", "make it open", "needs moving"
            elif verb in ("GIVE", "ADD") and "GROW" in verbs[1:] and not nouns:
                verb = "GROW"
        plain = _FROM.sub(" ", text)
        if verb == "WANT":
            verb = self.wanted(line, nouns, bool(lengths))
        article = re.search(r"\b(?:a|an|ADD|MORE)\b (?:<l\d+> )?(?:(?:WIDE|THICK|[a-z]+) ){0,2}"
                            r"(WALL|DOOR|WINDOW)\b", text)
        if nouns and nouns[0] == "WALL" and rooms and line.has("UPRIGHT", "FLAT") and verb in (
                "MAKE", "ADD", "SPLIT", "MOVE"):
            verb = "SPLIT"
        elif re.search(r"\b(?:a|ADD) (?:DOOR|WINDOW) (?:(?:of|OUT of|from) (?:the )?SAME|instead)", text):
            verb = "TURN"
        elif lengths and line.has("THICK") and ("WALL" in nouns or line.has("SAME")) and (
                verb in ("MOVE", "GROW", "SHRINK", "GIVE", "MAKE") or re.search(
                    "(?:GROW|SHRINK) THICK", text)):
            verb = "MAKE"
        elif verb == "MOVE" and line.has("WIDE", "DEEP", "LONG") and re.search(rf"\bto {_L}", plain):
            verb = "MAKE"  # "bring the width down to 900"
        elif nouns and nouns[0] == "WALL" and self.side(line) and re.search(
                rf"\b(?:OUT|in|inwards?) (?:by )?{_L}|{_L} (?:OUT|inwards?)\b", plain) and verb in (
                "MAKE", "GIVE") and not line.has("THICK", "WIDE", "DEEP"):
            verb = "MOVE"
        elif article and verb in ("MAKE", "GIVE", "MOVE") and not line.has("TURN", "SAME", "INTO"):
            verb = "ADD"
        elif nouns and lengths and not article and verb in ("MAKE", "GIVE", "ADD", "DEL", "GROW") \
                and not line.has("WIDE", "THICK", "MORE", "GROW", "SHRINK", "TURN") and re.search(
                    rf"\b(?:to|MOVE) (?:the )?{_SIDE}\b(?! (?:WALL|side|end))|\b(?:UP|DOWN)\b(?! to)|"
                    rf"{_L} (?:further |more )?{_SIDE}\b(?! (?:WALL|side|end|of))|"
                    rf"(?:LEFT|RIGHT) (?:by )?{_L}|{_L} INTO {_THE}<r|INTO {_THE}<r\d+> by", plain):
            verb = "MOVE"  # "the top wall 350 down the page"
        self.verb = verb
        if not nouns and not rooms and line.has("INNER", "OUTER") and self.last.get("what") == "wall":
            nouns = ["WALL"]  # "and the internal ones 115"
        if verb == "MOVE" and nouns == ["WALL"] and not rooms and line.has("SAME") and (
                self.last.get("what") in ("door", "window")) and re.search(
                    rf"\b(?:on|along|in|of|UP|DOWN|LEFT|RIGHT|from) {_THE}(?:{_SIDE} )?WALL\b", text):
            # "move it 200 down the left wall": the door goes along the wall, the wall stays
            nouns = [self.last["what"].upper()]
        what = WHAT[nouns[0]] if nouns else ""
        same = not nouns and (not rooms or line.has("SAME"))
        if verb not in ("DEL", "MOVE", "LOCK", "UNLOCK") and (got := self.new_room(line)):
            return got
        if verb == "DEL" and not nouns and not rooms and re.search(r"\b(?:TURN|edit|step|move|action)\b",
                                                                   text):
            return [{"do": "undo"}]  # "cancel that last change"
        if verb in ("DEL", "LOCK", "UNLOCK", "FLIP") and not nouns and self.last.get("what") and (
                rooms and line.has("SAME")):
            what, same = self.last["what"], False  # "lock the balcony ones"
        if verb == "ADD" and self.last.get("what") in ("door", "window") and re.search(
                r"MORE (?:SAME )?(?!<l\d+> (?:MORE|to|WIDE to|of))|(?:WIDE|<l\d+>|ADD) SAME", text) and not (
                {"DOOR", "WINDOW"} & set(nouns)):
            return self._add(line, self.last["what"], False)  # "and another in the kitchen"
        if not what and self.last.get("what") == "wall" and re.search(rf"{_SIDE} SAME", text):
            what = "wall"  # "and the bottom one 100"
        if "WALL" in nouns and len(set(nouns)) > 1 and verb != "TURN":  # "the window in the left wall"
            what = next(WHAT[n] for n in nouns if n != "WALL")
        for name in (f"_{verb.lower()}", "_make"):
            if (rule := getattr(self, name, None)) and (got := rule(line, what, same)) is not None:
                return got
        return [{"do": "ask", "why": "What should be changed, and to what size?"}]

    @staticmethod
    def axes(line: _Line) -> _Line:
        """ "1.8 m left to right" is a width when no wall is spoken of."""
        if line.has("WALL", "SPLIT") or not re.search(_L, line.text):
            return line
        return line.but(re.sub(r"\bFLAT\b", "WIDE", re.sub(r"\bUPRIGHT\b", "DEEP", line.text)))

    @staticmethod
    def wanted(line: _Line, nouns: list, sized: bool) -> str:
        """What "need" and "want" ask for."""
        text = line.text
        if re.search(r"\bWANT (?:SAME )?(?:a |an )(?:GROW|SHRINK)", text) and not sized:
            return "GROW"
        if line.has("HINGE", "ACROSS") and line.has("DOOR"):
            return "FLIP"
        if re.search(r"(?:\ba|\ban|ADD|MORE) (?:<l\d+> )?(?:(?:WIDE|DEEP|[a-z]+) ){0,2}(?:WALL|DOOR|WINDOW)",
                     text) and "THICK" not in text:
            return "ADD"
        if not sized:
            return "ADD"
        return "GROW" if line.has("MORE") and not line.has("SHRINK") else "MAKE"

    def again(self, line: _Line) -> list[dict]:
        """ "do the same for the pantry door" """
        old = self.done[-1]
        if "room" in old:
            return [old | {"room": r} for r in self.room(line, False)]
        if "where" not in old:
            raise _Ask("What should be done there?")
        what = next((w for k, w in WHAT.items() if line.has(k)), old.get("what", "wall"))
        where = self.where(line) or old["where"]
        self.last = {"what": what, "where": where}
        order = old | {"what": what} if "what" in old else old
        return [o if "what" in old else {k: v for k, v in o.items() if k != "what"}
                for o in self._each(line, order | {"what": what}, where)]

    def target(self, line: _Line, what: str, same: bool) -> tuple[str, dict]:
        """What is changed and where; of the instruction before when this one does not say."""
        if same and self.last.get("what") and (not what or what == self.last["what"]) and not (
                re.search(rf"{_SIDE} SAME", line.text) or line.has("INNER", "OUTER")):
            where = self.last["where"]
            if line.has("ALL") and where.keys() & {"rooms", "kind"}:
                where = where | {"all": True}  # "remove them all"
            return self.last["what"], where
        if what in ("door", "window") and re.search("SAME WALL", line.text) and "<r" not in line.text and (
                self.last.get("where", {}).get("rooms")):
            self.last = {"what": what, "where": self.last["where"]}
            return what, self.last["where"]
        where = self.where(line)
        if re.search(r"\bopposite (?:WALL|side)", line.text) and "side" in self.last.get("where", {}):
            old = self.last["where"]
            where = {k: v for k, v in (where or old).items() if k != "side"} | {"side": OTHER[old["side"]]}
            self.last = {"what": what, "where": where}
            return what, where
        if what == "wall" and line.has("SAME") and self.wall and not where.get("rooms"):
            where = self.wall  # the wall that an instruction on a room has just moved
        if not where.get("rooms") and not where.get("kind") and what and not (
                where.keys() & {"outer", "inner", "chosen"}):
            home = [self.last["room"]] if self.last.get("room") else \
                self.last.get("where", {}).get("rooms", [])
            side = self.side(line)
            if self.last.get("what") == what and not side:
                home = []
            if len(home) == 2 and not where and not side and self.last.get("what") != what:
                where = {"rooms": home}  # "... and take out the door in it"
            elif self.last.get("what") == "wall" and what != "wall" and not side and (
                    "side" in self.last.get("where", {}) or "new" in self.last.get("where", {})):
                where = dict(self.last["where"])
            elif len(home) == 1 and (line.has("SAME") or side or not where):
                where = where | {"rooms": home} | ({"side": side} if side else {})
        if what and not where and self.last.get("what") == what:
            where = self.last["where"]
        if what and where:
            self.last = {"what": what, "where": where}
        return what, where

    def room(self, line: _Line, same: bool) -> list[str]:
        """The rooms that are changed themselves."""
        out = []
        for m in re.finditer(r"<r(\d+)>", line.text):
            found, plural, _ = line.rooms[int(m[1])]
            if len(found) > 1 and not plural and not line.has("ALL", "BOTH"):
                raise _Ask("Which one: " + ", ".join(self.names.rooms[n] for n in found) + "?")
            out += [self.names.rooms[n] for n in found]
        out = list(dict.fromkeys(out))
        if not out and self.last.get("room"):
            out = [self.last["room"]]
        if not out and same and len(self.last.get("where", {}).get("rooms", [])) == 1:
            out = self.last["where"]["rooms"]
        if out:
            self.last = {"room": out[-1]}
        return out

    # ---- one rule for every verb --------------------------------------------

    def _del(self, line, what, same):
        what, where = self.target(line, what, same)
        if not what and line.has("OPENING"):
            what, where = "door", self.where(line)
        if not what:
            if len(where.get("rooms", [])) == 2 and line.has("BETWEEN") and not line.has("SAME"):
                what = "wall"
            else:
                raise _Ask("What should be deleted: a wall, a door or a window?")
        return self._each(line, {"do": "delete", "what": what}, where)

    def _join(self, line, what, same):
        if what in ("door", "window"):
            return None
        rooms = self.room(line, same)
        if len(rooms) != 2:
            raise _Ask("Which two rooms should become one?")
        where = {"rooms": rooms}
        self.last = {"what": "wall", "where": where}
        return [{"do": "delete", "what": "wall", "where": where}]

    def _each(self, line, order: dict, where: dict) -> list[dict]:
        """One instruction for every place. A wall on one side only when the side is said."""
        what = order["what"]
        if not where:
            raise _Ask(f"Which {what}? Say the room, or click the {what} first.")
        if what == "wall" and len(where.get("rooms", [])) == 1 and not where.get("side") \
                and not where.get("all"):
            if line.has("OUTER"):
                where = where | {"outer": True}
            else:
                raise _Ask("Which wall of this room: left, right, top or bottom?")
        rooms = where.get("rooms", [])
        row = re.search(r"<r\d+>(?: (?:DOOR|WINDOW|WALL))?(?: ?,| and)+ (?:the )?<r\d+>", line.text)
        if len(rooms) > 2 or len(rooms) == 2 and not line.has("BETWEEN") and what != "wall" and row:
            return [order | {"where": where | {"rooms": [r]}} for r in rooms]
        return [order | {"where": where}]

    def _move(self, line, what, same):
        if not what and line.has("GROW", "SHRINK"):
            return None
        if not what and self.last.get("what"):
            same = True
        what, where = self.target(line, what, same)
        if not what:
            raise _Ask("What should be moved: a wall, a door or a window?")
        to = self.going(line, what, where)
        rooms = where.get("rooms", [])
        times = sum(self.names.rooms[line.rooms[int(n)][0][0]] == to
                    for n in re.findall(r"<r(\d+)>", line.text))
        if to in rooms and not line.has("BETWEEN") and not same and times < 2:  # that room only says the way
            rooms = [r for r in rooms if r != to]
            where = {k: v for k, v in where.items() if k != "rooms"} | ({"rooms": rooms} if rooms
                                                                        else {})
            self.last["where"] = where
            if not rooms:
                raise _Ask("Which wall should be moved? Say between which rooms it is.")
        by, _ = self.amount(line)
        if by is None:
            raise _Ask(f"How far should the {what} be moved?")
        if not to:
            raise _Ask("Which way: left, right, up or down?")
        order = {"do": "move" if what == "wall" else "shift", "what": what, "by": by, "to": to}
        out = self._each(line, order, where)
        if what == "wall":
            for o in out:
                del o["what"]
        return out

    def _add(self, line, what, same):
        if not what and line.has("OPENING"):
            what = "door"
        if (what or line.has("SAME") and "<r" not in line.text and self.last.get("what")) in (
                "door", "window") and re.search(rf"{_L} (?:MORE )?to (?:\w+ )*WIDE", line.text):
            return self._grow(line, what, same, more=True)  # "add 150 to the width"
        if line.has("DOOR", "WINDOW") and line.has("MORE") and re.search(_L, line.text) and not (
                re.search(r"\b(?:a|an|MORE) (?:<l\d+> )?(?:WIDE )?(?:DOOR|WINDOW)", line.text)):
            return self._grow(line, what, same, more=True)
        axis = self._axis(line)
        if not what or line.has("MORE") and line.has("WIDE") and re.search(rf"MORE {_L}|{_L} MORE",
                                                                           line.text):
            if not re.search(_L, line.text):
                if same and self.last.get("what") in ("door", "window") and line.has("MORE", "SAME"):
                    what = self.last["what"]
                else:
                    return None
            elif not what and line.has("MORE", "SAME") and self.last.get("what") in (
                    "door", "window") and self.side(line):
                what = self.last["what"]  # "and a 900 wide one to its east wall"
            elif line.has("MORE") or re.search(rf"{_L} (?:MORE )?(?:to|on|of) {_THE}(?:<r|WIDE|DEEP|LONG)",
                                               line.text):
                return self._grow(line, what, same)
            elif axis or self._size_of(line):
                return self._make(line, what, same)
            else:
                return None
        if what == "wall":
            return self._split(line, what, same)
        start = self.start(line)
        plain = line.but(_FROM.sub(" ", line.text))
        where = self.where(plain)
        rooms = where.get("rooms")
        if re.search("SAME WALL", plain.text) and self.last.get("where", self.wall) or not rooms \
                and line.has("SAME") and self.last.get("what") == "wall" and self.last.get("where"):
            where = dict(self.last.get("where") or self.wall)  # "a door in that wall"
        elif not rooms and not where.get("kind") and not where.get("chosen"):
            home = [self.last["room"]] if self.last.get("room") else \
                self.last.get("where", {}).get("rooms", [])
            if len(home) == 2 and re.search(r"\bBETWEEN (?:SAME|BOTH|THIS)\b", line.text):
                pass  # "add a door between them"
            elif len(home) != 1:
                raise _Ask(f"In which room should the new {what} be?")
            side = self.side(plain)
            where = {"rooms": home} | ({"side": side} if side else {})
        if where.get("kind"):
            raise _Ask(f"Say one room for each new {what}.")
        where.pop("all", None)
        order = {"do": "add", "what": what}
        width, _ = self.amount(line)
        if width:
            order["width"] = width
        if start:
            order["from"] = start
        self.last = {"what": what, "where": where}
        rooms = where.get("rooms", [])
        if len(rooms) > 1 and what == "window" and not line.has("BETWEEN"):
            return [order | {"where": where | {"rooms": [r]}} for r in rooms]
        return [order | {"where": where}]

    def new_room(self, line) -> list[dict] | None:
        """ "a store of 1.5 x 2 in the top left corner of the kitchen" """
        corner = _CORNER.search(line.text)
        size = re.search(rf"{_L} ?(?:(?:WIDE|DEEP|LONG) ?(?:x|by|and|,)*|(?:x|by|and|,)+) ?{_L}(?: (WIDE|DEEP))?",
                         line.text)
        text = line.text.replace(corner[0], " ", 1) if corner else line.text
        if re.search("WALL|DOOR|WINDOW", text):
            return None
        sides = {g for g in corner.groups() if g} if corner else set()
        if len({AXIS[s.lower()] for s in sides}) != 2:
            if size and line.has("CORNER") and line.has("ADD", "GIVE"):
                raise _Ask("In which corner: top left, top right, bottom left or bottom right?")
            return None
        rooms = list(re.finditer(r"<r(\d+)>", text))
        home = next((m for m in rooms if re.search(rf"(?:of|in|INTO|INNER|from) {_THE}$",
                                                   text[:m.start()])), None)
        if home is None and corner:  # "work area top right corner: ..."
            home = next((m for m in rooms if m.end() <= corner.start() + 1), None)
        if home is None and self.last.get("room"):
            into = self.last["room"]
        elif home is not None and len(line.rooms[int(home[1])][0]) == 1:
            into = self.names.rooms[line.rooms[int(home[1])][0][0]]
        else:
            raise _Ask("In which room should it be?")
        if quote := re.search(r"<q(\d+)>", text):
            name = line.quotes[int(quote[1])]
        else:  # the words that are left when all that is understood is taken away
            if home is not None:
                text = f"{text[:home.start()]} | {text[home.end():]}"
            text = re.sub(r"<l\d+>|<q\d+>|\b[A-Z]+\b|[^\w<> |]", " | ", text)
            text = re.sub(r"<r(\d+)>", lambda m: line.rooms[int(m[1])][2], text)
            skip = (_PLAIN - {"room"}) | {"me", "tucked", "space", "area", "measuring", "x", "d", "ll",
                                         "extra", "small", "tiny", "one", "there", "first", "form"}
            text = " ".join(w if w not in skip else "|" for w in text.split())
            parts = [p.strip() for p in text.split("|") if p.strip() not in ("", "room")]
            name = parts[0] if parts else ""
        if not name or not size:
            raise _Ask("For a new room say its name, its size and the corner, such as: a store of "
                       "1.5 x 2 m in the top left corner of the kitchen.")
        pair = line.mm(size[1]), line.mm(size[2])
        if size[3] == "WIDE":
            pair = pair[::-1]
        name = self.as_typed(name)
        name = name[:1].upper() + name[1:]
        self.last = {"room": name if re.search(r"\b(?:DOOR|WINDOW)\b", self.after) else into}
        return [{"do": "room", "name": name, "in": into,
                 "corner": " ".join(p.lower() for p in ("TOP", "BOTTOM", "LEFT", "RIGHT")
                                    if p in sides), "wide": pair[0], "deep": pair[1]}]

    def _split(self, line, what, same):
        start = self.start(line)
        rooms = self.room(line, same)
        if not rooms:
            raise _Ask("In which room should the new wall be?")
        if len(rooms) > 1:
            raise _Ask("A new wall can go across one room at a time. Which one?")
        old = self.done[-1] if self.done else {}
        if old.get("do") == "split" and old["room"] == rooms[0] and "thick" not in old and not start and not (
                line.has("UPRIGHT", "FLAT", "MORE", "SPLIT") or re.search("<r", line.text)):
            old["thick"], _ = self.amount(line)  # "... use a 125 mm wall"
            if old["thick"]:
                return []
            del old["thick"]
        order: dict = {"do": "split", "room": rooms[0]}
        if start:
            order["wall"] = "upright" if AXIS[start["side"]] == "wide" else "flat"
            order["from"] = start
        elif line.has("UPRIGHT") or line.has("LEFT") and line.has("RIGHT"):
            order["wall"] = "upright"
        elif line.has("FLAT") or line.has("TOP") and line.has("BOTTOM"):
            order["wall"] = "flat"
        thick, _ = self.amount(line)
        if thick and thick <= 600:
            order["thick"] = thick
        elif thick:
            raise _Ask("From which side is this distance: left, right, top or bottom?")
        self.last = {"what": "wall", "where": {"new": True}, "room": rooms[0]}
        old = self.done[-1] if self.done else {}
        if old.get("do") == "split" and old["room"] == order["room"] and (
                line.has("SAME") or "wall" not in old and "wall" in order and "WALL" not in
                _FROM.sub(" ", line.text)):
            old.update(order)  # says more about the same wall
            return []
        return [order]

    def _lock(self, line, what, same):
        if not what and re.search(_L, line.text):
            return None  # "keep the kitchen 3 m wide"
        if line.has("HINGE") and self.before == "swing" or what == "wall" and self.before in (
                "delete", "kind") and "<r" not in line.text and not line.has("ALL", "SAME"):
            return []  # "keep the same hinge" and "keep the wall" say nothing new
        what, where = self.target(line, what, same)
        if not what:
            raise _Ask("What should be locked: walls, doors or windows, and where?")
        order = {"do": "unlock" if self.verb == "UNLOCK" else "lock", "what": what}
        if what == "wall" and len(where.get("rooms", [])) == 1 and not where.get("side"):
            where = where | {"all": True}
        return self._each(line, order, where)

    _unlock = _lock

    def _name(self, line, what, same):
        if what or re.search(_L, line.text):
            return None
        if "<q" not in line.text and self._axis(line):
            raise _Ask("To what size?")
        rooms = re.findall(r"<r(\d+)>", line.text)
        quote = re.search(r"<q(\d+)>", line.text)
        if rooms and not (line.has("SAME") and self.last.get("room") and not quote
                          and len(rooms) == 1 and re.search(r"NAME SAME", line.text)):
            found = line.rooms[int(rooms[0])][0]
            if len(found) > 1:
                raise _Ask("Which one: " + ", ".join(self.names.rooms[n] for n in found) + "?")
            room = self.names.rooms[found[0]]
            rest = line.text.split(f"<r{rooms[0]}>", 1)[1]
        elif home := self.last.get("room") or self._home():
            room = home
            rest = re.split(r"\bSAME\b|\bNAME\b", line.text)[-1]
            rest = re.sub(r"^\s*(?:the |that |this )?room\b(?= \S)", " ", rest)
        else:
            raise _Ask("Which room should get another name?")
        if quote:
            name = line.quotes[int(quote[1])]
        else:
            name = self._typed(re.sub(r"<r(\d+)>", lambda m: line.rooms[int(m[1])][2], rest))
        if not name:
            raise _Ask(f"What should {room} be called?")
        self.last = {"room": room}
        return [{"do": "rename", "room": room, "name": name[:1].upper() + name[1:]}]

    def _home(self) -> str:
        """The room of the walls, doors or windows of the last change, if it is one room."""
        rooms = self.last.get("where", {}).get("rooms", [])
        return rooms[0] if len(rooms) == 1 else ""

    def _typed(self, rest: str) -> str:
        """The new name as it was typed."""
        lead = (r"(?:room|name|make|to|as|turn|into|with|for|is|now|the|be|by|just|instead|should|read|"
                r"text|it|say|called|call|a|an|new)")
        words = self.typed.split()
        def bare(text):
            return re.sub(r"[^a-z0-9]", "", re.sub(r"\band\b", "", text.lower()))

        letters = bare(re.sub(r"\b[A-Z]+\b", "", rest))
        spots = [(i, k) for i in range(len(words)) for k in range(i + 1, min(len(words), i + 8) + 1)]
        best = ""
        if letters:
            # Plain words were exchanged for signs, so look for a run of typed words that ends as
            # the rest ends and begins after the words that only lead to the name.
            for i, k in sorted(spots, key=lambda s: s[0] - s[1]):
                got = " ".join(words[i:k])
                if bare(got) == letters:
                    best = got
                    break
        if not best and (m := re.search(r"\b(?:to|as|called?|into|with|by|it)\s+(?:the |a )?([^,.;?!]+)",
                                        self.typed[self._after(rest):], re.I)):
            best = m[1]
            if said := re.search(r"\b(?:name|label|title)\b.*?\b(?:to|as)\s+(?:the |a )?(.+)$", best,
                                 re.I):
                best = said[1]
        best = re.sub(r"(?:^(?:and|&)\s+)|(?:\s+(?:and|&)$)", "", best.strip(" .,;:!?"), flags=re.I)
        best = re.sub(rf"^(?:{lead}\s+)+", "", best.strip(" .,;:!?'\""), flags=re.I)
        best = re.sub(r"\s+(?:please|pls|plz|instead|now|thanks|too|also|as well|(?:on|in) the (?:plan|drawing|sheet))$",
                      "", best, flags=re.I)
        return best.strip(" '\"")

    def _after(self, rest: str) -> int:
        """Where in the typed text this line is, by its first plain word."""
        word = re.search(r"\b[a-z]{3,}\b", rest)
        at = self.typed.lower().find(word[0]) if word else -1
        back = self.typed.lower().rfind(" to ", 0, at) if at > 0 else -1
        return max(0, back if back >= 0 else at - 12)

    def _flip(self, line, what, same):
        if what == "wall" or what == "window":
            return None
        if not line.has("DOOR") and self.last.get("what") != "door" and "<r" not in line.text:
            raise _Ask("Which door?")
        _, where = self.target(line, "door", same)
        if not where:
            raise _Ask("Which door? Say the room, or click the door first.")
        # "to swing into the bedroom": that room says the way, not the door
        into = re.search(rf"(?:DOOR|SAME|FLIP)\b.*?\b(?:INTO|to|in) {_THE}<r(\d+)>(?! DOOR)", line.text)
        if into and len(where.get("rooms", [])) == 2 and not line.has("BETWEEN"):
            name = self.names.rooms[line.rooms[int(into[1])][0][0]]
            where = where | {"rooms": [r for r in where["rooms"] if r != name]}
            self.last = {"what": "door", "where": where}
        text = re.sub(rf"(?:LOCK |with |on |but )*{_THE}SAME (?:HINGE)(?: side| end| HINGE)*|"
                      r"LOCK (?:the )?HINGE.*", " ", line.text)
        hinge = "HINGE" in text
        side = re.search(r"INTO|ACROSS|OUT\b|inward|\bin\b(?! the| <r)|FLIP (?:the )?FLIP", text)
        if not hinge and not side:
            raise _Ask("Should the hinge go to the other end, or should the door open to the other "
                       "side?")
        order = {"do": "swing", "what": "door", "how": "hinge" if hinge else "side"}
        if not hinge and into and len(line.rooms[int(into[1])][0]) == 1:
            order["into"] = self.names.rooms[line.rooms[int(into[1])][0][0]]
        elif not hinge and not into and (m := re.search(r"\b(OUT|in|inwards?)\b", text)) \
                and "ACROSS" not in text and len(where.get("rooms", [])) == 1:
            order["into"] = "out" if m[1] == "OUT" else "in"
        return self._each(line, order, where)

    def _turn(self, line, what, same):
        if m := re.search(r"\b(?:INTO|to|with|for|by|as)\b (?:a |an |ADD )*(DOOR|WINDOW)\b", line.text) \
                or re.search(r"(?:DOOR|WINDOW|OPENING|SAME)\b.*\b(?:TURN|MAKE|ADD|a|an) (?:a |an |ADD )*"
                             r"(DOOR|WINDOW)\b", line.text):
            into = WHAT[m[1]]
            old = "window" if into == "door" else "door"
            rest = line.but(line.text[:m.start(1)] + " " + line.text[m.end():])
            if WHAT.get(m[1]) == what and not rest.has("DOOR", "WINDOW", "OPENING", "SAME"):
                return None
            _, where = self.target(rest, old, same or "<r" not in line.text)
            out = self._each(rest, {"do": "kind", "what": old, "into": into}, where)
            self.last = {"what": into, "where": where}
            width, _ = self.amount(line)
            if width:
                out += [{"do": "width", "what": into, "where": o["where"], "width": width}
                        for o in out]
            return out
        if not what and not re.search(_L, line.text) and re.search("<r", line.text):
            return self._name(line, what, same)
        if line.has("FLIP", "HINGE", "ACROSS") and (what == "door" or self.last.get("what") == "door"):
            return self._flip(line, what, same)
        return None

    def _give(self, line, what, same):
        """ "take 300 from the store and give it to the kitchen" """
        far = near = None
        if m := re.search(rf"{_L}.*?(?:from|off|OUT of|OUT) {_THE}<r(\d+)>.*?(?:to|for|INTO|GIVE|GROW)"
                          rf" {_THE}(?:to |INTO )?{_THE}<r(\d+)>", line.text):
            by, far, near = line.mm(m[1]), m[2], m[3]
        elif m := re.search(rf"<r(\d+)> (?:an? |MORE )*{_L} (?:MORE )?(?:from|off|OUT of) {_THE}<r(\d+)>",
                            line.text):
            by, far, near = line.mm(m[2]), m[3], m[1]
        if far is not None:
            a, b = (self.names.rooms[line.rooms[int(n)][0][0]] for n in (far, near))
            where = {"rooms": [a, b]}
            self.last = {"what": "wall", "where": where}
            return [{"do": "move", "where": where, "by": by, "to": a}]
        if re.search(rf"{_L} (?:off|from|OUT of|OUT)", line.text):
            return self._shrink(line, what, same)
        if re.search(r"\b(?:ADD|a|an)\b (?:<l\d+> (?:WIDE )?)?(?:DOOR|WINDOW)\b", line.text):
            return self._add(line, what, same)
        return self._grow(line, what, same) if line.has("MORE", "GROW") else None

    def _size_of(self, line) -> tuple[int, int] | None:
        m = re.search(rf"{_L} ?(WIDE |DEEP |LONG )?(?:x|by) ?{_L}", line.text)
        if not m:
            return None
        pair = line.mm(m[1]), line.mm(m[3])
        if (m[2] or "").strip() == "DEEP" or re.search(r"DEEP ?(?:x|by) ?WIDE", line.text):
            return pair[::-1]
        return pair

    def _pair(self, line) -> dict | None:
        """The two sizes of a room. "1.2 wide by 5 long": long is the longer way, however it lies."""
        if not (pair := self._size_of(line)):
            return None
        words = re.search(rf"{_L} (?:clear )?WIDE ?(?:x|by|and|,)* ?{_L} (?:clear )?LONG|"
                          rf"{_L} (?:clear )?LONG ?(?:x|by|and|,)* ?{_L} (?:clear )?WIDE", line.text)
        if words and pair[0] != pair[1]:
            return {"wide": min(pair), "long": max(pair)} if (pair[0] < pair[1]) == bool(words[1]) else {
                "wide": pair[0], "deep": pair[1]}
        return {"wide": pair[0], "deep": pair[1]}

    @staticmethod
    def _axis(line) -> str:
        found = re.findall(r"\b(LONG|WIDE|DEEP)\b", line.text)
        return "" if not found else "long" if "LONG" in found else found[0].lower()

    def _grow(self, line, what, same, less=False, more=False):
        text = line.text
        if line.has("THICK"):
            return self._make(line, what, same)
        by, is_by = self.amount(line, True)
        is_by = is_by or more
        rooms_said = "<r" in text
        if what in ("door", "window") or not what and not (rooms_said and not line.has("SAME")) \
                and self.last.get("what") in ("door", "window"):
            what, where = self.target(line, what, not what)
            if by is None:
                raise _Ask(f"How wide should the {what} be?")
            order = {"do": "width", "what": what}
            if re.search(rf"\b(?:to|MAKE) (?:be )?{_L}", text) and not is_by:
                order["width"] = by
            elif is_by or line.has("MORE", "SHRINK", "GROW") and re.search(
                    rf"(?:by|SHRINK|MORE) {_L}", text):
                order["by"] = -by if less else by
            else:
                order["width"] = by
            return self._each(line, order, where)
        if what == "wall" and not (rooms_said and self.side(line)):
            raise _Ask("Say how far the wall should be moved and which way.")
        rooms = self.room(line, same)
        if not rooms:
            raise _Ask("Which room?")
        if pair := self._pair(line):
            return [{"do": "size", "room": r} | pair for r in rooms]
        axis, side, to_room = self._axis(line), self.side(line), ""
        if m := re.search(rf"INTO {_THE}<r(\d+)>", text):
            to_room = self.names.rooms[line.rooms[int(m[1])][0][0]]
            rooms = [r for r in rooms if r != to_room]
            if not rooms:
                raise _Ask("Which room should grow into it?")
        plain = _FROM.sub(" ", text)
        if not side and (m := re.search(r"\b(LEFT|RIGHT|TOP|BOTTOM|UP|DOWN)\b", plain)):
            side = {"UP": "top", "DOWN": "bottom"}.get(m[1], m[1].lower())
        side = side or (self.start(line) or {}).get("side", "")
        if by is None:
            old = self.done[-1] if self.done else {}
            if old.get("do") == "grow" and old["room"] in rooms and not side:
                return []  # "extend it that much"
            if old.get("do") in ("grow", "size") and old["room"] in rooms and side:
                old["side"] = side  # "... extend to the right"
                self.wall = {"rooms": [old["room"]], "side": side}
                return []
            raise _Ask("By how much?")
        if re.search(rf"\bto (?:be |a )?(?:\w+ of )?{_L}", text) and not is_by:
            axis = axis or (AXIS[side] if side else "")
            if not axis:
                raise _Ask("Is this the width (left to right) or the depth (up and down)?")
            order = {"do": "size", axis: by} | ({"side": side} if side else {})
            return [order | {"room": r} for r in rooms]
        if to_room and len(rooms) == 1 and not side:
            where = {"rooms": [rooms[0], to_room]}
            self.last = {"what": "wall", "where": where}
            return [{"do": "move", "where": where, "by": by, "to": to_room}]
        if side and not axis:
            axis = AXIS[side]
        if not axis:
            raise _Ask("Which way: wider (left to right) or deeper (up and down)?")
        order = {"do": "grow", "axis": axis, "by": -by if less else by}
        if side:
            order["side"] = side
            self.wall = {"rooms": rooms[-1:], "side": side}
        return [order | {"room": r} for r in rooms]

    def _shrink(self, line, what, same):
        return self._grow(line, what, same, less=True)

    def _make(self, line, what, same):
        text = line.text
        mm, is_by = self.amount(line)
        if line.has("GROW", "SHRINK", "MORE") and not line.has("THICK"):
            if mm is not None and not is_by and self._axis(line) and re.search(
                    rf"{_L} (?:GROW|SHRINK)|\b(?:MORE|minus|SHRINK) {_L}", text):
                is_by = True
            return self._grow(line, what, same, less=line.has("SHRINK") and not line.has("GROW"))
        rooms_said = "<r" in text
        axis = self._axis(line)
        if what == "wall" and rooms_said and axis and not line.has("THICK", "BETWEEN"):
            what = ""  # "the kitchen 3 m wide, only the left wall"
        if line.has("THICK") or what == "wall":
            what, where = self.target(line, "wall", same or not rooms_said and line.has("SAME"))
            if mm is None:
                raise _Ask("How thick should the wall be?")
            if where.get("new") and self.done and self.done[-1]["do"] == "split" and mm <= 600:
                self.done[-1]["thick"] = mm
                return []
            if mm > 1000:
                raise _Ask("What should be done with this wall: moved, or made this thick?")
            if is_by or line.has("GROW", "SHRINK") and not re.search(
                    rf"(?:to|,) {_L}|{_L} (?:finished|total|in ALL|overall)", text):
                raise _Ask("How thick should the wall be in all?")
            out = self._each(line, {"do": "thick", "what": "wall", "thick": mm}, where)
            for o in out:
                del o["what"]
            return out
        if what in ("door", "window") or not what and not rooms_said and self.last.get("what") in (
                "door", "window"):
            if mm is None and line.has("HINGE", "ACROSS", "INTO", "OUT"):
                return self._flip(line, what, same)
            what, where = self.target(line, what, same)
            if mm is None:
                raise _Ask(f"How wide should the {what} be?")
            pair = self._size_of(line)
            return self._each(line, {"do": "width", "what": what,
                                     "width": pair[0] if pair else mm}, where)
        rooms = self.room(line, same)
        if not rooms:
            raise _Ask("What should have this size?")
        if pair := self._pair(line):
            return [{"do": "size", "room": r} | pair for r in rooms]
        order: dict = {"do": "size"}
        for m in re.finditer(rf"(?:{_L} (?:in |of |clear )*(WIDE|DEEP|LONG))|(?:(WIDE|DEEP|LONG) "
                             rf"(?:(?:[A-Za-z]+|<r\d+>) ){{0,6}}?{_L})|(?:{_L} (?:along|in|for|on|as) "
                             rf"{_THE}(WIDE|DEEP|LONG))", text):
            word, n = (m[2], m[1]) if m[2] else (m[3], m[4]) if m[3] else (m[6], m[5])
            order.setdefault(word.lower(), line.mm(n))
        if len(order) == 1 and axis and len(re.findall("<l", text)) == 1:
            order[axis] = mm
        if len(order) == 1:
            if mm is None and (line.has("MAKE", "INTO") or "<q" in text):
                return self._name(line, what, same)
            raise _Ask("Is this the width (left to right) or the depth (up and down)?" if mm else
                       "What size should it have?")
        if side := self.side(line):
            order["side"] = side
            self.wall = {"rooms": rooms[-1:], "side": side}
        return [order | {"room": r} for r in rooms]

    # ---- nothing may be left out ---------------------------------------------

    def unused(self, line: _Line, orders: list[dict]) -> str:
        """Something in the sentence that the instructions do not hold."""
        told = repr(orders)
        numbers = {abs(int(n)) for n in re.findall(r"-?\d+", told)}
        for m in re.finditer(_L, line.text):
            if line.mm(m[1]) not in numbers:
                return f"{line.mm(m[1])} mm"
        for m in re.finditer(r"<r(\d+)>", line.text):
            found, _, word = line.rooms[int(m[1])]
            if not any(self.names.rooms[n] in told for n in found) and "'kind'" not in told \
                    and word not in told.lower():
                return word
        return ""

    @staticmethod
    def _alike(a: dict, b: dict) -> bool:
        return a["do"] == b["do"] and all(a.get(k) == b.get(k) for k in ("room", "where", "what"))

    def run(self, text: str) -> list[dict]:
        self.typed = " ".join(text.split())
        self.words = self.typed.lower()
        out = self.done
        soft: list[dict] = []
        prior = now = ""
        try:
            lines = self.lines(text)
        except _Ask as why:
            return [{"do": "ask", "why": str(why)}]
        for n, line in enumerate(lines):
            self.after = lines[n + 1].text if n + 1 < len(lines) else ""
            prior, now = now, line.text
            if not re.search(r"<[rlq]|[A-Z]{2}", line.text) and out:
                continue  # "thanks"
            try:
                got = self.one(line)
                if got and got[0]["do"] not in ("ask", "unknown", "undo", "redo") and (
                        rest := self.unused(line, got)):
                    got = [{"do": "ask", "why": f"What is meant with “{rest}” is not clear. Please "
                            "say it in another way."}]
            except _Ask as why:
                got = [{"do": "ask", "why": str(why)}]
            if not got:  # only says what the next instruction is about
                try:
                    self.target(line, next((w for k, w in WHAT.items() if line.has(k)), ""), False)
                    if not self.last:
                        self.room(line, False)
                except _Ask:
                    pass
                left = self.unused(line, out) if line is lines[-1] else ""
                if not left:
                    continue
                got = [{"do": "ask", "why": f"What should be done with “{left}”?"}]
            if got[0]["do"] == "unknown" and len(lines) > 1:
                self.skipped.append(line.text)
                continue
            if got[0]["do"] in ("undo", "redo") and out and out[-1] == got[0] and (
                    line.joined or not re.search(f"{got[0]['do'].upper()}|AGAIN", line.text)) and not re.search(
                    r"\b(?:before|too|also|another|MORE|as well|twice|second)\b", line.text):
                continue
            if got[0]["do"] == "ask" and out and out[-1]["do"] == "ask":
                continue
            if got[0]["do"] == "ask" and "<l" not in line.text and not re.match(
                    r"(?:please |can |you |and |the |for |in |<r\d+> |, )*(?:" + "|".join(VERBS) + r")\b",
                    line.text):
                soft.append(got[0])  # "the kitchen feels small." may only lead up to the next one
            if out and re.search(r"\b(?:sorry|actually|wait|i mean|rather|correction)\b",
                                 f"{prior} {line.text}") and (
                    self._alike(out[-1], got[0])):
                out.pop()
            if out and len(got) == 1 and "where" in got[0] and out[-1] == got[0] | {
                    "where": {k: v for k, v in got[0]["where"].items() if k != "all"}}:
                out.pop()  # "no windows at all there, remove them all"
            out += [g for g in got if not out or g != out[-1] or g["do"] in ("undo", "redo")]
            self.before = out[-1]["do"]
        if any(o["do"] not in ("ask", "unknown") for o in out):
            out = [o for o in out if not any(o is q for q in soft)]
        out = self.settled(out)
        why, self.doubts = unclear.check(
            self.typed, [k.text for k in lines], out, self.names.rooms, self.known,
            lambda w: kind_of(w) not in ("room", "shaft"))
        return [{"do": "ask", "why": why}] if why else out or [{"do": "unknown"}]

    def settled(self, out: list[dict]) -> list[dict]:
        """The instructions together: a remark that the next one ends, and a place said late."""
        out = [o for n, o in enumerate(out) if not (
            o["do"] == "lock" and n + 1 < len(out) and out[n + 1] == o | {"do": "unlock"}
            and re.search(r"\b(?:is|are|was|were|got|been|still|currently)\b[\w ]*\blocked\b", self.words))]
        late = re.search(r"\b(?:i mean|meaning|that is|the one)\b[^.;]*$", self.words)
        if late and len(out) == 1 and "side" not in (at := out[0].get("where") or {}) and at.get("rooms"):
            told = " ".join(self._canon(w) for w in re.findall("[a-z]+", late[0]))  # "I mean the one on the left"
            sides = set(re.findall(rf"\b{_SIDE}\b", told))
            if len(sides) == 1 and out[0].get("what") in ("door", "window") and out[0]["do"] != "add":
                at["side"] = sides.pop().lower()
        for a, b in zip(out[-2::-1], out[:0:-1]):  # "unlock the door, then move it up on the east wall"
            one, two = a.get("where") or {}, b.get("where") or {}
            if a.get("what") == b.get("what") and "side" in two and "side" not in one and (
                    one.get("rooms") and one == {k: v for k, v in two.items() if k != "side"}) and (
                    re.search(r"\b(?:it|that|this)\b", self.words)) and a["do"] != "add":
                a["where"] = dict(two)
        return out


class _Ask(Exception):
    """Something needed is not said."""


def parse(text: str, rooms: list[str], feet: bool = False, chosen: bool = False) -> list[dict]:
    """``feet``: a bare "10 x 12" is in feet. ``chosen``: an element is picked on the page."""
    return read(text, rooms, feet, chosen)[0]


def read(text: str, rooms: list[str], feet: bool = False, chosen: bool = False
         ) -> tuple[list[dict], list[str]]:
    """The instructions, and what in the sentence has to be confirmed by the user."""
    parser = _Parser(rooms, feet, chosen)
    return parser.run(text), parser.doubts
