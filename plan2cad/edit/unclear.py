"""What in a typed sentence was not used, or can change its meaning.

The reader in ``say.py`` looks for instructions and could pass over a word that turns them round:
"all doors except ...", "do not ...", "10 % wider". Here the sentence is read a second time, only for
what is *not* in the instructions. ``check`` gives a reason not to build them at all, or doubts that
the user has to confirm. In doubt it doubts: a needless question costs a second, a wrong wall a day.
"""
# ruff: noqa: E501  (sentence patterns read better on one line)

import re

_NUM = r"\d[\d.,'/\"-]*"
_CHANGE = (r"(?:delet|remov|demolish|mak|widen|narrow|add|put|break|extend|enlarg|reduc|resiz|renam|flip|"
           r"swing|split|unlock|lock|join|build|open|clos|fill|increas|decreas|shorten|lengthen|thicken|"
           r"knock|take|tak|cut|creat|insert|plac|convert|turn|combin|merg|expand|grow|shrink)\w*")
_POLITE = re.compile(r"\bif (?:you (?:would|can|could|dont mind|please|like|want)|thats ok(?:ay)?|ok(?:ay)?)\b")

# Reasons to build nothing.
_STOPS = (
    (re.compile(r"\b(?:except(?:ing)?|excluding|exclude|apart from|other than|besides|all but|"
                r"everything but|bar the|leaving out)\b"),
     "“{}” makes an exception, and exceptions are not understood here. Name what should be changed."),
    (re.compile(rf"\b(?:dont|do not|never|shouldnt|should not|mustnt|must not|not to|no need to|"
                rf"no reason to|dont (?:need|want|have) to|do not (?:need|want|have) to|instead of|"
                rf"avoid|stop|without|rather than|cant|cannot) (?:be |you |ever |just |yet )?{_CHANGE}\b"),
     "“{}” says what should not be done. Say only what should be changed."),
    (re.compile(rf"\b(?:should|must|can|need)(?:nt| not|s not to)? not? ?be (?:{_NUM}|less|more|wider|"
                r"smaller|bigger|narrower|under|over|below|above)|\bnot (?:be )?(?:less|more|wider|smaller|"
                rf"bigger|narrower|under|over|below|above|{_NUM})\b"),
     "“{}” says what it should not be. Say the size that you want."),
    (re.compile(rf"\bat (?:least|most)\b|\b(?:minimum|maximum|min|max)\b\.? (?:of )?{_NUM}|"
                rf"{_NUM}\s*(?:mm|cm|m|ft)? (?:minimum|maximum|min|max)\b|\b(?:less|more|smaller|bigger|"
                r"larger|wider) than\b"),
     "“{}” is a limit and no size. Say the exact size."),
    (re.compile(rf"{_NUM}\s*(?:%|percent\b|per cent\b)"),
     "Shares such as “{}” are not understood. Say the length."),
    (re.compile(rf"{_NUM}\s*(?:°|degrees?\b|deg\b)"), "Nothing can be turned by “{}” here."),
    (re.compile(rf"{_NUM}\s*(?:sq\b|sqm\b|sqft\b|m2\b|m²|square\b)"),
     "An area such as “{}” does not say which walls move. Say the width or the depth."),
    (re.compile(r"\b(?:unless|provided|assuming|depending|depends|subject to|in case|otherwise|"
                r"whichever|whatever fits)\b"),
     "“{}” makes this depend on something. Decide that first, then say only the change."),
    (re.compile(r"\bor\b(?! so\b)|\beither\b"), "“{}” leaves two ways open. Which of the two should it be?"),
    (re.compile(r"\b(?:mirror|rotate|swap (?:the )?(?:rooms|positions)|trade places|change places)\b"),
     "“{}” is not possible here."),
)
_HEIGHT = re.compile(r"\b(?:height|heights|high|higher|taller|tall|sill|lintel|headroom|level)\b")

# Undo knows no other change than the last one.
_BACK = re.compile(r"\bnot (?:the )?(?:last|latest|this|that)\b|\bnot sure\b|\bwhether\b|\bor\b(?! so\b)|"
                   r"\b(?:that|this) (?:one )?(?:change|edit|move)\b.*\bnot\b|\bonly the\b|\bbut (?:keep|not|leave)\b")

# Reasons to have it confirmed.
_DOUBTS = (
    (re.compile(r"\b(?:maybe|perhaps|possibl[ey]|probably|might|may|not sure|unsure|thinking|think|"
                r"consider\w*|wonder\w*|ideally|guess|suppose|undecided|not certain|not decided|tbd|tbc|"
                r"to be confirmed|to be decided|let me know|what do you think|your call|try)\b"),
     "“{}”: is this decided?"),
    (re.compile(r"\b(?:roughly|about|around|approx\w*|nearly|almost|some|ish|or so|circa|ca)\b\.? ?(?="
                rf"(?:the |a )?{_NUM})|{_NUM}\s*(?:mm|cm|m|ft)? ?(?:ish|or so)\b"),
     "“{}”: the size will be made exactly."),
    (re.compile(r"\bif\b|\bwhen(?:ever)?\b|\buntil\b|\btill\b|\bin future\b|\blater\b|\btomorrow\b|"
                r"\bnext week\b"), "“{}”: the change is made now, whatever the condition."),
    (re.compile(r"^\W*(?:should|would it|is|are|was|does|do|did|what|why|how|which|who|when|will)\b"),
     "This reads like a question."),
    (re.compile(rf"\b(?:is|are|was|were) (?:now |currently |already |still |only |just |at present )*(?:{_NUM}|"
                r"locked|unlocked)|\b(?:currently|already|at present|at the moment|as built|existing size|"
                r"used to be|measures|measured)\b"),
     "“{}” may only say how it is now."),
    (re.compile(r"\b(?:but not|and not|not (?:the|in|on|for|at|its|that|this|his|her))\b"),
     "“{}”: check that nothing is changed that should stay."),
    (re.compile(r"\b(?:only|just) (?:one|half|part|some|a part|a few|two|three)\b|\b(?:some|few|most|"
                r"several|any two|part) of\b|\b(?:a couple|a few)\b"),
     "“{}”: only some are meant. Check which."),
    (re.compile(r"\b(?:to stay|stays|staying|to remain|remains?|retain\w*|untouched|unchanged|as is|as it is|"
                r"as they are|(?:not|nothing|no \w+) allowed|(?:completely |fully )?blank|leave (?:[\w*]+ ){1,5}(?:un)?locked)\b"),
     "“{}”: check that nothing is changed that should stay."),
    (re.compile(rf"\b(?:that|this) {_NUM}\s*(?:mm|cm|m|ft)? (?:wide )?(?:door|window|wall|opening|partition)\b|"
                r"\b(?:looks?|feels?|seems?) (?:a bit |a little |too |quite |very |rather )*(?:mean|tight|narrow|"
                r"small|big|wide|large|short|odd|wrong|off|fine|ok|good)\b"),
     "“{}” may only be a remark."),
    (re.compile(r"\b(?:first|second|third|last|other|another|next|previous|nearest|smaller|bigger|larger|"
                r"wider|longer|biggest|smallest|widest|longest|main|middle|corner|centre|center) (?!one of)"
                r"(?:one|door|window|wall|partition|opening|ones|doors|windows|walls)\b"),
     "“{}”: check that it is the right one."),
)

# Words that say nothing about the change. A word that is not here, not in the reader's own
# vocabulary and not a room is told to the user.
_FILL = set("""
a able about access accordingly across actual actually adjust adjusted adjusting afterwards again agreed ahead all
along already also although always am an and annoying any anymore anything anyway appreciate architect are area areas
around as asap ask asked asking at awkward back basically basin be because become bed been being bit bother both brief
bro btw btwn builder building but by call called can cant carpenter carefully cheers clash clashes clashing clear
cleaner cleanly client clients colleague comfortable completely confirm confirmed consultant contractor corrected
correction could cramped current dear decided direction discussed discussion do doc does doing done dont drawing each
easier edge edit edited editing edits end ends engineer entire enough entirely etc even every exact exactly existing
extra far feel feeling feels file final finally find fine finish finished first fits fix floor for fouling foul found from
front fully further furniture get gets getting give given giving go goes going good got great guess guy guys hand
handy hard has have having he hello help helps her here hey hi him his hits hitting hmm house how however i id idea im in
indeed inspector instead into is issue it its itself job just keep kind kindly know landlord last lately later layout
least leaves left lets level like line little ll look looking looks lot lovely make makes making man many mate matter
me mean means measured meet meeting mention mentioned might mind mine minute mistake moment more morning move much must
my myself nearly need needed needs net new nice nicely no nope not note noted notes now ny obviously of off office oh
ok okay old on once one ones oops open opp opposite order ordering other our out over overall owner page parallel part
people per perfect person phone pinch place plan planner plans please pls plz point pointless position positions
possible present problem properly proposal put question quick quickly quite rather re read reading ready real really
reason recall redundant remember request requested required requirement respective revised revision right room rooms
round running sake same say saying says see seem seems separate set setting shall she sheet should show side sides
simply since sir site size sized sizes skinny slightly small so some something sorry sort space spec specific
standard start starting stay stays step still structural studio stupid such suggested sun super sure swap take
taken takes talk tell than thank thanks that thats the their them then there these they thing things think this those
though thoughts through throughout thx tight tiny to today told too total totally touch two u unnecessary unit up
update updated upon ur us use used useful useless usual usually variation very wait want wanted wants was way we well
were what when where whereas which while who whole why will wise wish with within won work works would wrong yeah yep yes
yesterday yet you your yours mm cm metre metres meter meters inch inches ft feet foot
 anyone anybody someone somebody everyone everybody nobody henceforth desk sorted gap portions sections interconnecting individual big halfway wherever straight below above against stud duct
""".split())


def _bare(typed: str, rooms: list[str]) -> str:
    """The sentence without names in quotes and names of rooms, which mean nothing else."""
    text = typed.lower()
    for a, b in (("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"')):
        text = text.replace(a, b)
    text = re.sub(r"(^|[\s(:,])([\"'])[^\W\d][^\"']{0,38}[\w.)]\2(?!\w)", r"\1 ", text)
    for name in sorted(rooms, key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(name.lower())}(?!\w)", " * ", text)
    return " ".join(re.sub(r"\b(\w+n)'t\b", r"\1t", text).replace("'s ", " ").split())


def _too(o: dict) -> str:
    """A size that nothing in a building has: most likely another unit was meant."""
    def out(v, low, high):
        return v is not None and not low <= abs(v) <= high

    do = o["do"]
    least = 450 if o.get("what") == "door" else 200
    if do in ("width", "add") and out(o.get("width"), least, 12_000) or do == "width" and out(
            o.get("by"), 5, 5_000):
        v = o.get("width", o.get("by"))
        return f"{v:,} mm is no usual width for a {o['what']}"
    if do == "thick" and out(o["thick"], 40, 1_000) or do == "split" and out(o.get("thick"), 40, 1_000):
        return f"{o['thick']:,} mm is no usual thickness for a wall"
    for k in ("wide", "deep", "long"):
        if do in ("size", "room") and out(o.get(k), 500, 60_000):
            return f"{o[k]:,} mm is no usual size for a room"
    if do in ("grow", "move", "shift") and out(o.get("by"), 5, 20_000):
        return f"{abs(o['by']):,} mm is no usual amount"
    return ""


def _kept(token: str, told: str, orders: list[dict]) -> bool:
    """Whether a word such as LEFT or ALL left its mark in the instructions."""
    if token in ("LEFT", "RIGHT"):
        return token.lower() in told or any(o["do"] in ("split", "swing") for o in orders)
    if token in ("UP", "DOWN") and "'from'" in told or token == "DOWN" and any(
            o["do"] in ("width", "thick", "size") for o in orders):
        return True  # "2.4 m up from the bottom", "down to 900"
    if token in ("TOP", "UP"):
        return "top" in told or "'up'" in told or any(o["do"] in ("split", "grow", "thick", "delete") for o in orders)
    if token in ("BOTTOM", "DOWN"):
        return "bottom" in told or "'down'" in told or any(o["do"] in ("split", "grow") for o in orders)
    if token in ("INNER", "OUTER"):
        return token.lower() in told or any(o["do"] in ("swing", "move", "grow") for o in orders)
    return True


_SIDE = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}
_WAY = {"LEFT": "left", "RIGHT": "right", "TOP": "top", "UP": "top", "BOTTOM": "bottom", "DOWN": "bottom"}
# What an instruction sets. Two of the same cannot both hold for one thing.
_SETS = {"width": "size", "thick": "size", "move": "place", "shift": "place", "lock": "lock",
         "unlock": "lock", "rename": "name", "size": "size", "kind": "kind"}


def _target(o: dict) -> tuple | None:
    """What an instruction is about: the kind, the rooms in any order, and which one of them."""
    at = o.get("where") or {}
    if o["do"] in ("size", "rename", "grow"):
        return "room", frozenset([o.get("room")]), None
    if not at.get("rooms"):
        return None
    return (o.get("what", "wall"), frozenset(at["rooms"]),
            repr(sorted((k, v) for k, v in at.items() if k != "rooms")))


def _against(real: list[dict]) -> str:
    """Two instructions that cannot both be meant, for example two widths for one door."""
    for n, a in enumerate(real):
        for b in real[n + 1:]:
            one, two = _target(a), _target(b)
            if one is None or one != two:
                continue
            what = "room" if one[0] == "room" else one[0]
            if a["do"] == "delete" and b["do"] != "add":
                return f"The same {what} is taken out and changed. Which of the two is meant?"
            if b["do"] == "delete" and a["do"] not in ("unlock", "add"):
                return f"The same {what} is changed and taken out. Which of the two is meant?"
            if a["do"] == b["do"] and _SETS.get(a["do"]) in ("size", "place", "name") and a != b and (
                    a["do"] != "size" or any(a.get(k) != b.get(k) for k in ("wide", "deep", "long")
                                             if a.get(k) and b.get(k))):
                if a["do"] in ("move", "shift") and a.get("to") == b.get("to"):
                    continue  # "200 left and another 100 left"
                return f"Two different things are said about the same {what}. Which one is meant?"
    return ""


def _twice(real: list[dict]) -> bool:
    """Whether two moves may be about one wall, named in two ways."""
    moves = [o for o in real if o["do"] == "move" and (o.get("where") or {}).get("rooms")]
    return any(a.get("to") == b.get("to") and a.get("by") == b.get("by")
               and set(a["where"]["rooms"]) & set(b["where"]["rooms"])
               and len(a["where"]["rooms"]) != len(b["where"]["rooms"])
               for n, a in enumerate(moves) for b in moves[n + 1:])


def check(typed: str, texts: list[str], orders: list[dict], rooms: list[str], known: set,
          room_word) -> tuple[str, list[str]]:
    """(why nothing may be built, what the user has to confirm). ``texts``: the lines in the words
    of the reader; ``room_word``: tells whether a word is a kind of room."""
    real = [o for o in orders if o["do"] not in ("ask", "unknown", "undo", "redo")]
    text = _POLITE.sub(" ", _bare(typed, rooms))
    if not real:
        back = any(o["do"] in ("undo", "redo") for o in orders)
        if back and (m := _BACK.search(text)):
            return f"“{m[0].strip()}”: only the last change can be taken back, one after the other. " \
                   "Use Undo, or History to go to an earlier state.", []
        return "", []
    told = repr(real).lower()
    for pattern, why in _STOPS:
        if m := pattern.search(text):
            return why.format(m[0].strip()), []
    if (m := _HEIGHT.search(text)) and re.search(r"\d", text):
        return f"A floor plan holds no heights, so “{m[0]}” cannot be changed here.", []
    if re.search(r"\b(?:but|and) not\b|\bnot (?:the|in|for|on)\b", text) and "'all'" in told:
        return "Exceptions are not understood here. Name what should be changed.", []
    for o in real:
        if why := _too(o):
            return f"{why}. Is the unit right?", []
        if o["do"] == "width" and re.search(rf"\bover (?:by )?{_NUM}", text) and not re.search(
                r"\b(?:wide|width|wider)\b", text):
            return "“Over” does not say which way. To the left, right, up or down?", []
        side, to = o.get("where", {}).get("side"), o.get("to")
        if o["do"] == "move" and side and to in ("left", "right", "up", "down") and (
                side in ("left", "right")) != (to in ("left", "right")):
            return (f"The {side} wall can only move {'left or right' if side in ('left', 'right') else 'up or down'}"
                    f", not {to}. Which wall is meant?"), []
    if why := _against(real):
        return why, []
    names = {r.lower() for r in rooms}
    swapped = [o for o in real if o["do"] == "rename" and o["name"].lower() in names]
    if swapped and re.search(r"\b(?:swap|exchange|interchange|switch)\w*\b", text):
        return "Rooms cannot change places here. Rename them, or move their walls.", []

    doubts = []
    adding = any(o["do"] == "add" for o in real)
    for pattern, why in _DOUBTS:
        if (m := pattern.search(text)) and not (adding and re.match(r"another|second|third|other", m[0])):
            doubts.append(why.format(m[0].strip()))
    if swapped:
        doubts.append(f"There is already a room called “{swapped[0]['name']}”.")
    line = " ".join(texts)
    for o in real:
        if o["do"] in ("size", "room") and max(o.get(k) or 0 for k in ("wide", "deep", "long")) > 25_000:
            doubts.append("More than 25 m for a room: is the unit right?")
        if o["do"] == "grow" and len(real) == 1 and (side := o.get("side")) in _SIDE and any(
                _WAY[t] == _SIDE[side] for t in re.findall(r"\b(LEFT|RIGHT|TOP|UP|BOTTOM|DOWN)\b", line)):
            doubts.append(f"The {side} wall moves, although “{_SIDE[side]}” is said too.")
    if _twice(real):
        doubts.append("Both may be about the same wall. It would move twice.")
    for loose in ("foyer", "lobby", "hall", "vestibule"):  # near to the passage, but not the same
        if re.search(rf"\b{loose}\b", text) and not any(loose in r for r in names):
            used = next((r for o in real for r in (o.get("where") or {}).get("rooms", [o.get("room")])
                         if r and re.search(r"passage|corridor|living|drawing", r.lower())), "")
            if used:
                doubts.append(f"There is no “{loose}” on this plan. {used} is taken for it.")
    left = [w for w in dict.fromkeys(re.findall(r"(?<![<\w])[a-z]{3,}(?![\w>])", line))
            if w not in told]
    strange = [w for w in left if room_word(w) and w not in _FILL]
    if strange:
        return f"There is no “{strange[0]}” with that name on this plan. Which room is meant?", []
    if new := [w for w in left if w not in _FILL and w not in known and not any(
            re.search(rf"\b{w}\b", d) for d in doubts)]:
        doubts.append("Not used: " + ", ".join(f"“{w}”" for w in new[:4]) + ".")
    for token in dict.fromkeys(re.findall(r"\b(LEFT|RIGHT|TOP|BOTTOM|UP|DOWN|INNER|OUTER)\b", line)):
        if not _kept(token, told, real):
            doubts.append(f"Not used: “{token.lower()}”.")
    if _which(text, real):
        doubts.append("“It” can be more than one thing here. Check that the right one is changed.")
    return "", doubts


def _which(text: str, real: list[dict]) -> bool:
    """Whether "it" comes after two things of which either can be meant."""
    if not (m := re.search(r"\b(?:it|its|that one|this one)\b", text)) or len(real) < 2:
        return False
    before = text[:m.start()]
    last = real[-1]
    if any(o["do"] == "kind" for o in real) and len({repr(o.get("where")) for o in real}) == 1:
        return False  # the window that has become a door
    earlier = [t for o in real[:-1] if (t := _target(o))]
    if len(set(earlier)) >= 2:
        return True  # "unlock the doors of A and B, then widen it"
    # One instruction for two places at once: "the window in A and the one in B. Remove it"
    return (len((last.get("where") or {}).get("rooms", [])) == 2 and " and " in before
            and re.search(r"\bthe one\b|\bboth\b", before) is not None)
