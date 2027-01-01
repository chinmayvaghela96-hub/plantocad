"""Typed changes to a junction: "make it a roundabout with a 12 m island", "add a lane on road B".

Fixed rules, no model and no internet. A sentence is understood whole or not at all: a word with
a meaning that was not used, a size without a road, or a road that is not there leads to a
question or a refusal, never to a guess.
"""

import copy
import math
import re

LETTERS = "ABCDEF"
NUMBER = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "a": 1, "an": 1, "another": 1,
          "single": 1, "double": 2}
SIDES = {"n": "north", "s": "south", "e": "east", "w": "west"}
LIMIT = {"lane_width": (2.5, 5), "median": (0, 15), "footpath": (0, 10), "island": (2, 40),
         "corner": (3, 30), "cycle": (40, 240), "ring_lanes": (1, 3), "walk": (5, 90),
         "lanes_in": (0, 5), "lanes_out": (0, 5), "extra": (0, 2), "street": (6, 50),
         "green": (5, 180)}
CALLED = {"lane_width": "Lanes", "median": "Median", "footpath": "Footpath",
          "island": "Island radius", "corner": "Corner radius", "cycle": "Signal cycle",
          "ring_lanes": "Lanes around the island", "walk": "Time for people to walk",
          "lanes_in": "Lanes coming in", "lanes_out": "Lanes going out", "extra": "Extra lanes",
          "street": "Street width", "green": "Green"}
UNIT = {"m": 1.0, "metre": 1.0, "meter": 1.0, "metres": 1.0, "meters": 1.0, "mtr": 1.0,
        "cm": 0.01, "mm": 0.001, "ft": 0.3048, "feet": 0.3048, "foot": 0.3048, "'": 0.3048}
# Words that carry no meaning of their own here.
EMPTY = set("""the to of on in at for with it its is be make made set change turn into please and
    then also now so that as a an this road roads side sides all every each both junction crossing
    from by have has give get put let us we want need should must can you i would like just only
    there here new them they their wide width long radius size about around up down out use using
    give provide keep instead place your my me some more than each arm arms leg legs approach
    approaches one two three gets getting do bro ok okay kindly should will total
    convert retain leave fix allow permit go run existing required requires require exclusive only
    present current currently proposed propose design per off separate separately dedicated full
    which them those these after before start enough extend permitted allowed permanent plus
    traffic vehicles vehicle cars movement movements same time times count number no's nos value
    increase reduce while both either way ways side's towards toward away going coming be being
    prefer preferably nice good better best people's client says said he she they per let's lets
    where near line central centre center circulating lane's wise other rest remaining
    location place across along whole entire complete completely new revised revise adjust adopt
    assign introduce insert include implement apply operate operated operation run running release
    releasing released available exact exactly bring take try switch open opened needs needed
    having has had specify specified maintain maintained reserve reserved receive receives check
    test look see show put puts consider considering assume assuming select choose pick opt prefer
    replace replaced transform upgrade improve modify amend amended update updated change changed
    ensure plan planned planning model intersection intersections node section sections end ends
    entrance mouth part position direction directions corridor any some such itself own thing
    overall altogether general generally simply simple basically actually really quickly quick
    first second finally later next again already still yet currently presently today existing
    during throughout meanwhile thereafter hence thus therefore because since if when whenever
    maybe perhaps possibly could would might may shall must hope think believe feel suggest
    suggested recommend recommended request requested requirement asked ask propose proposal
    proposals option options scheme layout solution version case idea draft drawing geometry
    arrangement configuration provision provided provides giving given gives setting sets making
    makes made turning turned become becomes becoming remain remains stay stays between among
    amongst within upon onto over under above below against about around through via until till
    am pm hi hello hey dear sir madam team thanks thank regards pls plz plse asap kindly u ur r
    n pl lead leads leading head heads heading vehicular width widths wide sized sizing measure
    measuring measured value values figure figures dimension dimensions share shared split
    distribute distributed allocate allocated divide divided alone specifically particular
    respectively standard proper suitable adequate sequence individual carriageway carry configure
    fit fitted construct constructed length regular ordinary normal usual count well
    too facility facilities continuous clear what how controlled assess
    restrict duration""".split())
# Words that mean something in this trade: a slip of one letter in them is put right.
KNOWN = """roundabout signal island radius diameter median footpath corner cycle opposite together
    lanes incoming outgoing people phase remove reduce increase widen narrow equal green width
    approach approaches junction provide convert retain pedestrian pedestrians metres seconds
    extra additional separate walking street kerb rotary uncontrolled north south east west
    second metre meter meters roads""".split()
HELP = ["make it a signal", "make it a roundabout with a 12 m island",
        "add a lane on road B", "free left on road A and C", "footpath 2.5 m on all roads",
        "give people 20 seconds to walk", "signal cycle 90 seconds"]


class _Ask(Exception):
    """Something is missing: the question, and what can be answered."""

    def __init__(self, text: str, choices: list[str]) -> None:
        super().__init__(text)
        self.choices = choices


class _No(Exception):
    pass


def _near(a: str, b: str) -> bool:
    """Whether two words differ by one slip: a letter wrong, missing, too many or swapped."""
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        off = [n for n in range(len(a)) if a[n] != b[n]]
        return len(off) == 1 or (len(off) == 2 and off[1] == off[0] + 1
                                 and a[off[0]] == b[off[1]] and a[off[1]] == b[off[0]])
    a, b = sorted((a, b), key=len)
    return any(b[:n] + b[n + 1:] == a for n in range(len(b)))


def _spelt(word: str, names: set[str]) -> str:
    if len(word) < 5 or word in KNOWN or word in EMPTY or word in names:
        return word
    close = [k for k in KNOWN if _near(word, k) and k[0] == word[0]]
    return close[0] if len(close) == 1 else word


HINDI = {
    "aur": "and", "dono": "both", "teen": "3", "char": "4", "chaar": "4", "paanch": "5",
    "hata": "remove", "hatao": "remove", "hatana": "remove", "nikalo": "remove", "band": "closed",
    "badhao": "increase", "badha": "increase", "badhana": "increase", "ghatao": "reduce",
    "ghata": "reduce", "kam": "reduce", "chauda": "wide", "chaudi": "wide", "bina": "without",
    "samne": "opposite", "saath": "together", "sath": "together", "aane": "incoming",
    "jaane": "outgoing", "jane": "outgoing", "nikalne": "outgoing", "sabhi": "all", "sab": "all",
    "barabar": "equal", "paidal": "people", "raasta": "road", "rasta": "road", "alag": "separate",
    "poora": "", "pura": "", "ek": "one", "lagao": "add", "jodo": "add", "banao": "make",
    "gaadiyan": "traffic", "gadiya": "traffic", "gaadi": "traffic", "roko": "stopped",
    "rokne": "stopped"}
GLUE = set("""ka ke ki ko pe par mein me se liye hai hain ho hoga karo kar karna rakho rakhna rakh
    chahiye dena de diya chalu wala wale wali kisi sirf woh jo yeh isko usko paas taraf tak bhi na
    ji bhai abhi thoda""".split())


def _hindi(text: str) -> str:
    """The common words of Hindi in Latin letters, when a sentence is clearly written that way."""
    words = re.findall(r"[a-z]+", text.lower())
    if sum(w in GLUE - {"me", "par", "de", "ho"} or w in HINDI for w in words) < 2:
        return text
    text = re.sub(r"\b[Ee]k (?:baar|time) (?:mein|me|par|pe) (?:sirf )?ek (?:road|arm|side)?",
                  " one road at a time ", text)
    text = re.sub(r"\b[Dd]o (?=(?:extra |incoming |outgoing |additional )*lanes?\b)", "2 ", text)
    text = re.sub(r"\bA (?=(?:ka|ke|ki|ko|pe|par|mein|me|se|side)\b)", "road A ", text)
    text = re.sub(r"\b(ek saath|ek sath)\b", "together", text, flags=re.I)
    return re.sub(r"\b[A-Za-z]{2,}\b", lambda m: " " if m[0].lower() in GLUE else HINDI.get(
        m[0].lower(), m[0]), text)


def _plain(name: str) -> str:
    return " ".join(re.sub(r"[^\w\s-]", " ", name.lower()).split())


def _norm(text: str, names: set[str] = frozenset()) -> str:
    # A road is written as "road §b" from here on. A capital letter by itself is a road; a small
    # "a" only where no article can stand.
    text = _hindi(text.strip())
    # "1,200" is a thousand and more, as it is written here; "3,5" is three and a half.
    text = re.sub(r"(?<![\d.,])([1-9]\d{0,2}),(\d{3})(?![\d.,])", r"\1\2", text)
    text = re.sub(r"(?<=\d),(?=\d)", ".", text)
    text = re.sub(r"(?<![\w.])\.(?=\d)", "0.", text)
    text = re.sub(r"(\d+)\s*(?:['’′]|ft|feet|foot)\s*-?\s*(\d+(?:\.\d+)?)"
                  r'\s*(?:"|″|inch(?:es)?\b|in\b)',
                  lambda m: f"{float(m[1]) + float(m[2]) / 12:.9f} ft"
                  if float(m[2]) < 12 else "invalid inches", text, flags=re.I)
    text = re.sub(r"(?<=[\w,&:;] )A\b", "§a", text)
    text = re.sub(r"^A(?=\s*(?:[,&:-]|(?:and|to|should|must|needs?|has|gets?|out|in|side|arm|"
                  r"approach|leg|footpath|median|divider|lane)[a-z]*\b|'s))", "§a", text)
    text = re.sub(r"(?<!\d )(?<!['’\d§])\b([b-f])\b", r"§\1", text, flags=re.I)
    text = re.sub(r"\b(road|arm|leg) a\b", r"\1 §a", text, flags=re.I)
    text = re.sub(r"\b(on|for|at|from|of|to|and|roads|arms|legs|approach(?:es)?) a(?=\s*(?:[,.:=&]|"
                  r"(?:and|both|pl[sz]\w*|please|to|with|by|from|has|gets?|needs?|should|is|in|"
                  r"on|side|arm|as)\b|$))", r"\1 §a", text, flags=re.I)
    text = re.sub(r"(?<!road )§", "road §", text, flags=re.I)
    text = re.sub(r"\b(roads?|arms?|legs?|approach(?:es)?)\s+road (?=§)", r"\1 ", text,
                  flags=re.I)
    text = " " + text.lower().replace("’", "'").replace("″", '"') + " "
    text = re.sub(r"'(?:s|d|ll|ve|re|m)\b|[?!()\"]", " ", text)
    text = re.sub(r"\bnos?\.", " ", text)
    for short, side in (("nw", "north-west"), ("ne", "north-east"), ("sw", "south-west"),
                        ("se", "south-east")):
        text = re.sub(rf"\b{short[0]}\.?{short[1]}\b\.?", side, text)
    text = re.sub(r"\b(?:replace|change|convert|swap|switch|turn|shift|move) (?:from )?(?:the |a |"
                  r"this |existing |present |current |traffic )*(?:signals?|lights|roundabout|"
                  r"rotary) (?:with|by|to|into|for) ", "make ", text)
    text = re.sub(r"\b(?:unsignali[sz]ed|signal[- ]free)\b", "uncontrolled", text)
    text = re.sub(r"\bup by\b", "increase by", text)
    text = re.sub(r"\bdown by\b", "reduce by", text)
    text = re.sub(r"\b(?:zero|nil|0)(?= (?:\w+ ){0,2}lanes?\b)", "no", text)
    if re.search(r"\blanes?\b.*\b(?:at|to|as|be|is|=) (?:zero|nil|0)\b", text):
        text = "no " + re.sub(r"\b(?:at|to|as|be|is|=) (?:zero|nil|0)\b", " ", text)
    text = re.sub(r"\b(green|red) (?:lights?|signals?)\b", r"\1", text)
    text = re.sub(r"\b(?:the )?(?:same|identical) (?:(?:amount|length|share) of )?(?:green "
                  r"(?:times?|"
                  r"durations?)|green|time|duration)\b", "equal green", text)
    text = re.sub(r"\b(?:traffic|vehicles?|cars) (?:coming|going|driving|arriving)(?: in)? from\b",
                  "from", text)
    text = re.sub(r"\b(?:turn(?:ing)?|go(?:ing)?) left (?:without (?:waiting|stopping)|freely|"
                  r"on red|at any ?time|any ?time)"
                  r"(?: (?:for|at) (?:the |a )?(?:green|red|signals?))?\b",
                  "free left", text)
    text = re.sub(r"\b(?:complete|full|whole|entire) (?:signal )?round\b", "cycle", text)
    text = re.sub(r"\b(from) (?:\d+(?:\.\d+)?|one|two|three|four|five)(?: ?(?:m|metres?|ft|feet|s|"
                  r"seconds?|lanes?))? to\b", "to", text)
    text = re.sub(r"\b(?:departure|departing|leaving)\b", "outgoing", text)
    text = re.sub(r"\bentering\b|\bapproach(?= lanes?\b)", "incoming", text)
    text = re.sub(r"\bflare\b", "add extra", text)
    if re.search(r"\blanes?\b", text):
        text = re.sub(r"\b(?:near|at|before) (?:the )?(?:traffic )?(?:signals?|lights?)\b", " ",
                      text)
    text = re.sub(r"\b(?:do(?:ing)? away with|get(?:ting)? rid of)\b", "remove", text)
    text = re.sub(r"\bleav(?:e|ing) out\b", "remove", text)
    text = re.sub(r"\bgo(?:ing)? (?:for|with|ahead with)\b", "use", text)
    text = re.sub(r"[a-z]+", lambda m: _spelt(m[0], names), text)
    text = _numbers(text)
    text = re.sub(r"\b(?:(?:at|near|before|by|upto|up to|close to) )?"
                  r"(?:the |its )?stop\s*-?\s*lines?\b", " extra ", text)
    text = re.sub(r"\b(?:going |leading |heading |driving )?away from (?:the )?(?:junction|"
                  r"crossing|centre|center|intersection|it)\b", "outgoing", text)
    text = re.sub(r"\b(?:coming |going |leading |heading |driving )?out of (?:the )?(?:junction|"
                  r"crossing|intersection)\b", "outgoing", text)
    text = re.sub(r"\b(?:coming |going |leading |heading |driving )?(?:into|towards?|in to) (?:the "
                  r")?(?:junction|crossing|centre|center|intersection|it)\b", "incoming", text)
    some = r"(\d+|a|one|two|three|four|five|lanes?)"
    text = re.sub(rf"\b{some} in\b(?=\s*(?:[,.;+&/]|and\b|{some} out\b|on\b|$))", r"\1 incoming",
                  text)
    text = re.sub(rf"\b{some} out\b(?!\s+of\b)", r"\1 outgoing", text)
    text = re.sub(r"\bfree (?:of|from)\b", "no", text)
    text = re.sub(r"\b(?:opposing|facing)\b", "opposite", text)
    text = re.sub(r"\bradii\b", "radius", text)
    text = re.sub(r"\b(?:all[- ]stop|all[- ]red|scramble|all[- ](?:traffic|vehicle)s?[- ]stop)\b",
                  " people walk ", text)
    text = re.sub(r"\bfree[- ]left\b", "free left", text)
    text = re.sub(r"\b(\w+)-(lanes?|m|s|ft)\b", r"\1 \2", text)
    text = re.sub(r"\b(dr|st|rd|mr|mrs|shri|smt|no|approx)\.", r"\1 ", text)
    text = re.sub(r"\b(?:a)?round (?:the |its )?(?:central |centre |center )?(?:island|roundabout|"
                  r"circle|ring|rotary|it)\b", "ring", text)
    text = re.sub(r"\bcirculat(?:ing|ory)\b", "ring", text)
    if re.search(r"\b(pedestrian|people|walk)", text):  # how people get their time to walk
        text = re.sub(r"\b(?:interval|stage|period|slot|window|break)\b", "phase", text)
        text = re.sub(r"[,\s]*(?:\b(?:with|and|while|when|where|by|for which))?\s*\b(?:(?:stopping|"
                      r"halting|holding) (?:all |the )*(?:traffic|vehicles?|cars)|(?:all |the )*"
                      r"(?:(?:vehicular|vehicle|traffic) )?(?:traffic|vehicles?|cars|"
                      r"roads|movements?) (?:to be |to |"
                      r"is |are |"
                      r"being |on |held (?:at |on )?)?(?:"
                      r"stopped|stops?|halt(?:ed)?|held|stand(?:s|ing)?|red|wait(?:s|ing)?))\b",
                      " ", text)
    text = re.sub(r"\bround\s+about\b|\brotary\b|\btraffic circle\b|\bchowk circle\b",
                  "roundabout", text)
    text = re.sub(r"\bfoot\s*-?\s*paths?\b|\bside\s*walks?\b|\bpavements?\b", "footpath", text)
    text = re.sub(r"\btraffic\s+(?=signal|light)", "", text)
    text = re.sub(r"\b(?:signals|signalised|signalized|traffic lights?|lights)\b", "signal", text)
    text = re.sub(r"\bmetres?\b|\bmeters?\b|\bmtrs?\b", "m", text)
    text = re.sub(r"\bseconds?\b|\bsecs?\b", "s", text)
    text = re.sub(r"(\d)[\s-]*(m|cm|mm|ft|feet|foot|s)\b", r"\1 \2", text)
    text = re.sub(r"(\d)\s*'(?!\d)", r"\1 ft ", text)
    text = re.sub(r"\b(?:dividers?|medians|central verge)\b", "median", text)
    text = re.sub(r"\b(?:incoming|entry|entering|inbound|coming in)\b", "incoming", text)
    text = re.sub(r"\b(?:outgoing|exit|leaving|outbound|going out)\b", "outgoing", text)
    text = re.sub(r"\b(?:free left turns?|free lefts|slip lanes?|left slip)\b", "free left", text)
    text = re.sub(r"\b(?:pedestrians?|walkers)\b", "people", text)
    text = re.sub(r"\s+", " ", text)
    topic = r"(?:footpath|median|lane width|corner radius|cycle|island)(?: \w+){0,2}"
    number = r"\d+(?:\.\d+)? (?:m|cm|mm|ft|feet|foot|s)"
    text = re.sub(rf"\b({topic} {number}) (?={topic} {number}\b)", r"\1, ", text)
    # "add 0.5 m to the median", "0.5 m wider" and "take 0.5 m off" are changes, not sizes.
    size = r"(\d+(?:\.\d+)? (?:m|cm|mm|ft|feet|foot))"
    text = re.sub(rf"\b(?:another|an extra|an additional|extra|additional) {size}\b",
                  r"increase by \1", text)
    text = re.sub(rf"\badd {size} (?:to|on|onto|in) ", r"increase by \1 ", text)
    text = re.sub(rf"\b(?:take|cut|remove|shave|trim) {size} (?:off|from|out of|of) ",
                  r"reduce by \1 ", text)
    text = re.sub(rf"{size} (wider|bigger|larger|longer|more|extra)\b(?! lane)",
                  r"by \1 wider", text)
    return re.sub(rf"{size} (narrower|smaller|less|shorter)\b", r"by \1 narrower", text)


ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
        "fifteen sixteen seventeen eighteen nineteen").split()
TENS = dict(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(),
                range(20, 100, 10)))


def _numbers(text: str) -> str:
    """Numbers in words before a unit become digits, and minutes become seconds."""
    unit = (r"(?=[\s-]*(?:m|metres?|meters?|mtrs?|cm|mm|ft|feet|foot|s|secs?|seconds?|mins?|"
            r"minutes?)\b)")
    ten = "|".join(TENS)
    one = "|".join(ONES)

    def whole(m: re.Match) -> str:
        if m[1]:
            return str(TENS[m[1]] + (ONES.index(m[2]) if m[2] else 0))
        return str(ONES.index(m[3]))

    text = re.sub(rf"\b(?:({ten})(?:[\s-]({one}))?|({one})){unit}", whole, text)
    text = re.sub(rf"\bone and a half{unit}", "1.5", text)
    text = re.sub(r"\b(?:a|one|1) minute and a half\b", "1.5 minutes", text)
    text = re.sub(rf"\b(?:half an?|half){unit}", "0.5", text)
    text = re.sub(rf"\ban?{unit}(?=[\s-]*(?:metre|meter|foot|minute)\b)", "1", text)
    return re.sub(r"(\d+(?:\.\d+)?)[\s-]*(?:mins?|minutes?)\b",
                  lambda m: f"{float(m[1]) * 60:g} s", text)


POLITE = set("""please pls plz plse kindly thanks thank you ok okay bro sir madam hi hello hey dear
    regards team and then also now so that is all it
    check test try look see layout junction option design scheme can could would
    we i how what if let lets this the a an with looks like do does just""".split())


def _meant(text: str) -> list[str]:
    """The words of a text that mean something."""
    def plain(w: str) -> bool:
        return w in EMPTY or any(w.endswith(e) and (w[:-len(e)] in EMPTY or w[:-len(e)] + "e" in
                                                    EMPTY) for e in ("s", "ed", "ing", "d", "es")
                               ) or (w.startswith("re") and w[2:] in EMPTY)
    return [w for w in re.findall(r"[a-z]+|\d+(?:\.\d+)?", text) if not plain(w)]


ONE_OF = (r"\b(?:one|two|three|any|some|either|another|\d)(?: one)? of (?:the |these |its |our )?"
          r"(?:\w+ )?(?:roads|arms|sides|legs|approaches)\b")


class _Reader:
    def __init__(self, place: dict, option: dict, chosen: int | None, today: bool) -> None:
        self.arms = place["arms"]
        self.place, self.option = copy.deepcopy(place), copy.deepcopy(option)
        self.option["arms"] = self.option.get("arms") or [
            {"extra": 0, "free_left": False} for _ in self.arms]
        self.chosen, self.today = chosen, today
        self.said: list[str] = []
        self.last: list[int] | None = None
        self.open = False  # roads were named, and nothing was said about them yet
        self.later: list[int] | None = None  # roads that the rest of the sentence names

    # ---- roads ----

    def roads(self, text: str) -> tuple[list[int] | None, str]:
        """The roads that are named, and the text without them."""
        found: list[int] = []
        for arm in sorted(self.arms, key=lambda x: -len(x["name"])):
            full = _plain(arm["name"])
            same = [k for k, a in enumerate(self.arms) if _plain(a["name"]) == full]
            name = next((n for n in _short(full, [_plain(a["name"]) for a in self.arms])
                         if f" {n} " in re.sub(r"[,;:]", " ", text)), None)
            if name:
                side = [k for k in same if re.search(
                    rf"\b{self.arms[k]['side'].lower().replace('-', '[- ]?')}\b", text)]
                kinds = r"(?:roads?|arms?|legs?|sides?|ends?|approach(?:es)?|directions?)\b"
                both = (rf"\b(?:(?:both|each)(?: of)?(?: the)?(?: two)?(?: {kinds})?|"
                        rf"(?:all|the two|two)(?: the)? {kinds})")
                if len(same) > 1 and len(side) != 1 and not re.search(both, text):
                    raise _Ask(f"{arm['name']} comes in from {len(same)} sides. Which one?",
                               [self.name(k) for k in same])
                found += side if len(same) > 1 and len(side) == 1 else same
                text = text.replace(name, " ")
                if len(same) > 1 and len(side) != 1:
                    text = re.sub(both, " ", text)
                if len(same) > 1 and len(side) == 1:
                    text = re.sub(
                        rf"\b{self.arms[side[0]]['side'].lower().replace('-', '[- ]?')}\b", " ",
                        text)
        # "road a", "roads a, b and d", "arm c"; the letter "a" alone is an article.
        letter = r"§[a-f]"
        many = (r"\b(?:roads?|arms?|legs?|approach(?:es)?)\s+"
                rf"({letter}(?:\s*(?:,|and|&)\s*(?:road\s+)?{letter})*)")
        for m in re.finditer(many, text):
            found += [LETTERS.index(c.upper()) for c in re.findall(r"§([a-f])", m[1])]
        text = re.sub(many, " ", text)
        if re.search(ONE_OF, text):
            raise _Ask("On which road?", [self.name(n) for n in range(len(self.arms))])
        every = (r"\b(?:all|every|each|both)(?: of)?(?: the| our| its)?(?: \w+)?? (?:roads?|arms?|"
                 r"sides?|legs?|approach(?:es)?|them|directions?)\b|\beverywhere\b|"
                 r"\ball (?:four|three|five)\b|\bthroughout\b")
        if re.search(every, text):
            found += range(len(self.arms))
            text = re.sub(every, " ", text)
        side = r"\b(north|south|east|west)(?:\s*-?\s*(east|west))?(?:ern)?\b"
        for m in re.finditer(side, text):
            way = "-".join(filter(None, m.groups()))
            if m[1] in ("east", "west") and m[2]:
                raise _No(f"There is no road from the {way}.")
            mine = [n for n, a in enumerate(self.arms) if a["side"].lower() == way]
            if not mine:
                near = [n for n, a in enumerate(self.arms) if way in a["side"].lower()]
                if not near:
                    raise _No(f"No road here comes from the {way}.")
                raise _Ask(f"No road comes in exactly from the {way}. Which one do you mean?",
                           [self.name(n) for n in near])
            found += mine
        text = re.sub(side, " ", text)
        wrong = [n for n in found if n >= len(self.arms)]
        if wrong:
            raise _No(f"There is no road {LETTERS[wrong[0]]} here. The roads are "
                      f"{', '.join(LETTERS[:len(self.arms)])}.")
        return sorted(set(found)) or None, text

    def name(self, n: int) -> str:
        return f"{LETTERS[n]}: {self.arms[n]['name']} ({self.arms[n]['side']})"

    def need(self, roads: list[int] | None) -> list[int]:
        if roads is None:
            roads = self.last or self.later or (
                [self.chosen] if self.chosen is not None else None)
        if roads is None:
            raise _Ask("On which road?",
                       [*(self.name(n) for n in range(len(self.arms))), "All roads"])
        self.last = roads
        return roads

    # ---- one instruction ----

    def one(self, text: str) -> bool:
        """Do one instruction; whether there was one."""
        if re.search(r"\b(?:more|less|fewer|greater|bigger|smaller) than\b|\bat (?:least|most)\b|"
                     r"\b(?:minimum|maximum|min|max)\b", text):
            raise _Ask("Which number exactly?", [])
        roads, rest = self.roads(text)
        if roads and self.open and self.last != roads:
            raise _No("Say what to do with " + ", ".join(
                f"road {LETTERS[n]}" for n in self.last) + ".")
        used: list[str] = []

        def has(pattern: str) -> re.Match | None:
            nonlocal rest
            m = re.search(pattern, rest)
            if m:
                used.append(m[0])
                rest = rest[:m.start()] + " " + rest[m.end():]
            return m

        def size(units: str = r"m|cm|mm|ft|feet|foot") -> float | None:
            m = has(rf"\b(\d+(?:\.\d+)?)\s*(?:({units})\b)?")
            return None if not m else float(m[1]) * UNIT.get(m[2] or "m", 1.0)

        def much() -> int | None:
            m = has(r"\b(\d+|one|two|three|four|five|a|an|another|single|double)\b"
                    r"(?=\s+(?:(?:more|extra|additional|new|incoming|outgoing|ring)\s+)*lane)")
            return None if not m else int(NUMBER.get(m[1], 0) or m[1])

        gone = (r"\b(remove|delete|no|without|drop|cancel|take away|take out|closed?|skip|omit|"
                r"discontinue|withdraw|disable|scrap|eliminate|get rid of|rid of|do away with|"
                r"ban|stop|"
                r"abolish|disallow|removed|deleted|dismantle|not (?:needed|required|allowed)|"
                r"off)\b")
        if re.search(r"\bfree left\b", rest):  # "don't give free left" can mean one thing only
            gone = gone[:-3] + r"|don't|do not|not|never)\b"
        afoot = bool(re.search(r"\bpeople\b|\bon foot\b", rest))
        if afoot:  # here it is the traffic that stops
            rest = re.sub(r"\b(stop|stopped|stopping|stops|halt|halted|halting|hold|holding|"
                          r"standing|stand|stands)\b", " ", rest)
        off = bool(re.search(gone, rest))
        rest = re.sub(gone, " ", rest)
        if re.search(r"\b(not|don't|never)\b", rest):
            raise _No("Say what you want instead of what you do not want.")
        by = bool(re.search(r"\bby\b", rest))
        wider = bool(has(r"\b(widen|wider|increase|bigger|larger|raise|enlarge|extend|broaden|"
                         r"longer|expand)\b"))
        less = bool(has(r"\b(narrow|narrower|reduce|decrease|smaller|lower|shrink|cut|less|"
                        r"shorter|shorten|tighten|tighter)\b"))
        done = False

        if has(r"\bfree left\b"):
            for n in self.need(roads):
                self._change(n, "free_left", not off)
            self.tell(roads, "Left turns " + ("wait for the signal" if off else
                                              "drive without waiting"))
            done = True
        elif (re.search(r"\b(people|walk|walking|cross on foot)\b", rest)
              and re.search(r"\b(time|phase|walk|cross|crossing|green|signal|\d+ s|only|"
                            r"interval|stage)\b", rest)
              and "footpath" not in rest):
            seconds = has(r"\b(\d+(?:\.\d+)?)\s*(?:s\b)?")
            for word in (r"\bpeople\b", r"\bwalking\b", r"\bwalk\b", r"\bcross(?:ing)?\b",
                         r"\btime\b", r"\bpeople\b", r"\bwalk\b", r"\bsafely\b", r"\bphase\b",
                         r"\bphase\b", r"\bsignal\b", r"\bgreen\b", r"\bon foot\b", r"\bfoot\b",
                         r"\bexclusively\b", r"\binterval\b", r"\bstage\b",
                         r"\bs\b", r"\badd\b", r"\bover\b", r"\ball[- ]red\b"):
                has(word)
            if off:
                self.option["walk"] = 0
                self.said.append("No separate time for people to walk")
            else:
                self.signal("Time to walk needs a signal, and this option has none.")
                self._option("walk", float(seconds[1]) if seconds else 20.0, " s")
            done = True
        elif re.search(r"\bopposite\b", rest):
            has(r"\bopposite\b")
            has(r"\btogether\b|\bat the same time\b|\bsame time\b|\bsimultaneously\b|\bin pairs\b")
            has(r"\bphases?\b|\bphasing\b")
            has(r"\bgreen\b")
            has(r"\bsignal\b")
            self.signal("Green order needs a signal, and this option has none.")
            self.option.update(phases="opposite", greens=None)
            self.said.append("Opposite roads get green together")
            done = True
        elif has(r"\b(?:own (?:green )?(?:phase|turn|green)|separate greens?|"
                 r"individual (?:road|approach|arm|leg) phas(?:es?|ing)|one road at a time|"
                 r"one by one|"
                 r"one after (?:another|the other)|(?:one|each|every|single)"
                 r"(?: (?:road|approach|arm|leg|side))?"
                   r"(?: (?:gets?|receives?|has|have|to|be|green|released|signal|runs?|goes|"
                   r"go|moves?))* (?:at a time|"
                   r"separately|"
                   r"individually|in turn|by itself|alone|by one|after the other)|"
                   r"each (?:road|approach|arm|leg) (?:has|gets) its own (?:phase|green)|"
                   r"(?:road|approach|arm|leg)[- ]by[- ](?:road|approach|arm|leg)|"
                   r"split phas(?:es|ing)|turn by turn|separate phases?|separately|"
                   r"individually|in turn|"
                   r"one after the other)\b"):
            has(r"\bphases?\b|\bphasing\b")
            has(r"\broads?\b")
            has(r"\bgreen\b")
            has(r"\bsignal\b")
            self.signal("Green order needs a signal, and this option has none.")
            self.option.update(phases="each", greens=None)
            self.said.append("One road at a time gets green")
            done = True
        elif has(r"\bcycle\b(?:\s+(?:time|length))?"):
            has(r"\bsignal\b")
            value = has(r"\b(\d+(?:\.\d+)?)\s*(?:s\b)?")
            self.signal("A cycle needs a signal, and this option has none.")
            if not value:
                raise _Ask("How many seconds should the cycle last?", [])
            seconds = float(value[1])
            if by and (wider or less):
                seconds = self.option.get("cycle", 120) + (seconds if wider else -seconds)
            self.option.update(timing="equal", greens=None)
            self._option("cycle", seconds, " s")
            done = True
        elif has(r"\bequal(?:ly)?\b(?:\s+green)?(?:\s+times?)?|\bsame green\b(?:\s+times?)?"):
            has(r"\bgreen\b(?:\s+(?:times?|phases?))?")
            has(r"\bsignal\b")
            self.signal("Green times need a signal, and this option has none.")
            self.option.update(timing="equal", greens=None)
            self.said.append("Every road gets the same green")
            done = True
        elif has(r"\bcorners?\b|\bkerb radius\b"):
            value = size()
            has(r"\bradius\b")
            if value is None:
                raise _Ask("How many metres should the corner radius be?", [])
            if by and (wider or less):
                value = self.option["corner"] + (value if wider else -value)
            self._option("corner", value, " m")
            done = True
        elif re.search(r"\b(roundabout|island|ring(?! road)|circle)\b", rest) and not (
                off and "roundabout" in rest):
            done = self._ring(rest, has, size, much, by, wider, less)
        elif re.search(r"\bstreet\b", rest) and (value := size()):
            has(r"\bstreet\b")
            for n in self.need(roads):
                self._limit("street", value, " m")
                self.option["arms"][n]["street"] = {"wide": value}
            self.tell(roads, f"New street {value:g} m wide")
            done = True
        elif has(r"\bmedian\b"):
            done = self._sizes("median", roads, 0.0 if off else size(), by, wider, less)
        elif has(r"\bfootpath\b"):
            done = self._sizes("footpath", roads, 0.0 if off else size(), by, wider, less)
        elif re.search(r"\blanes?\b", rest):
            done = self._lanes(rest, roads, has, size, much, off, by, wider, less)
        elif re.search(r"\bsignal\b", rest):
            has(r"\bsignal\b")
            has(r"\buncontrolled\b|\bcontrol\b")
            has(r"\buncontrolled\b")
            has(r"\badd\b|\binstall\b")
            self.option["control"] = "none" if off else "signal"
            self.said.append("No control" if off else "Control: signal")
            if not off and roads is not None and len(roads) < len(self.arms):
                raise _No("A signal always stands at every road of the junction.")
            done = True
        elif re.search(r"\broundabout\b", rest) and off:
            has(r"\broundabout\b")
            if self.option["control"] != "roundabout":
                if not self.said:
                    raise _No("There is no roundabout here.")
                return True
            raise _Ask("What should come in place of the roundabout?",
                       ["Signal", "No control"])
        elif has(r"\b(?:uncontrolled|control)\b"):
            self.option["control"] = "none"
            self.said.append("No control")
            done = True
        if done:
            has(r"\badd\b|\binstall\b|\bcreate\b|\bbuild\b")
            left = _meant(rest)
            if left and TOPIC.search(rest) and len(rest.split()) < len(text.split()):
                self.last = roads or self.last  # a second thing in the same breath
                return self.one(" " + rest.strip() + " ")
            if left:
                raise _No(f"I do not know what to do with \"{' '.join(left)}\", so nothing was "
                          "changed.")
        elif roads and not _meant(rest):
            self.last, self.open = roads, True  # "on road D, widen the footpath by 1 m"
            return True
        elif [w for w in re.findall(r"[a-z]+|\d+(?:\.\d+)?", text) if w not in POLITE]:
            raise _No("I did not understand that. " + "Try: " + "; ".join(HELP[:4]) + ".")
        self.open = self.open and not done
        return done

    def _ring(self, rest, has, size, much, by, wider, less) -> bool:
        was = self.option["control"] == "roundabout"
        named = has(r"\broundabout\b|\bcircle\b")
        many = None
        if re.search(r"\blanes?\b", rest):
            many = much()
            has(r"\blanes?\b")
            has(r"\bring\b")
        island = has(r"\bisland\b")
        wide = has(r"\bdiameter\b|\bdia\b|\bacross\b")
        value = size() if island or re.search(r"\d", rest) else None
        has(r"\bradius\b")
        has(r"\bcentral\b|\bcentre\b|\bcenter\b|\bmini\b")
        if not named and not was:
            raise _No("An island belongs to a roundabout. Say \"make it a roundabout\" first.")
        if named and not was:
            self.option["control"] = "roundabout"
            self.said.append("Control: roundabout")
        if value is not None:
            if wide:
                value /= 2
            if by and (wider or less):
                value = self.option["island"] + (value if wider else -value)
            self._option("island", value, " m")
        elif island and not many:
            raise _Ask("How many metres should the radius of the island be?", [])
        if many:
            self._option("ring_lanes", many, "")
        if was and value is None and not many:
            self.said.append("Control: roundabout, as it is")
        return True

    def _sizes(self, key: str, roads, value, by, wider, less) -> bool:
        if value is None:
            raise _Ask(f"How many metres wide should the {key} be?", [])
        mine = self.need(roads)
        for n in mine:
            now = self.sized(n, key)
            new = now + (value if wider else -value) if by and (wider or less) else value
            if key == "median" and 0 < new < 0.3:
                raise _No("A median needs at least 0.3 m.")
            self._limit(key, new, " m")
            if (wider and new < now - 1e-6) or (less and new > now + 1e-6):
                raise _Ask(f"The {key} on road {LETTERS[n]} is {now:g} m now, so "
                           f"{new:g} m is {'narrower' if wider else 'wider'}. Which do you mean?",
                           [f"{new:g} m", "Leave it"])
            self.resize(n, key, round(new, 3))
        self.tell(mine, f"{CALLED[key]} "
                        + (f"{'+' if wider else '-'}{value:g} m" if by and (wider or less)
                           else "removed" if not value else f"{round(value, 2):g} m"))
        return True

    def _lanes(self, rest, roads, has, size, much, off, by, wider, less) -> bool:
        rest_width = has(r"\blane widths?\b")
        m = has(r"\b(\d+(?:\.\d+)?)\s*(m|cm|mm|ft|feet|foot)\b")
        if m or rest_width or wider and not re.search(
                r"\b(one|two|\d|a|incoming|outgoing)\b", rest):
            has(r"\blanes?\b")
            has(r"\bwide\b")
            value = float(m[1]) * UNIT[m[2]] if m else size()
            if value is None:
                raise _Ask("How many metres wide should the lanes be?", [])
            return self._sizes("lane_width", roads, value, by, wider, less)
        many = much()
        extra = has(r"\bextra\b|\badditional\b|\bmore\b")
        while has(r"\bextra\b|\badditional\b|\bmore\b"):
            pass
        add = has(r"\badd\b|\banother\b") or extra or wider and by
        way = has(r"\bincoming\b|\boutgoing\b")
        has(r"\blanes?\b")
        if many is None and (m := has(r"\bto (\d|one|two|three|four|five)\b|\b(\d|two|three|four|"
                                      r"five)\b(?!\s*(?:m|s|ft)\b)")):
            word = m[1] or m[2]
            many = int(NUMBER.get(word, 0) or word)
        has(r"\blanes?\b")
        has(r"\bway\b")
        mine = self.need(roads)
        reduce = less
        if less and way and many is not None and not by:
            less = False  # "reduce the outgoing lanes to two"
        if way and way[0] == "outgoing" and extra:
            raise _No("An extra lane can only be added to the traffic coming in.")
        if (off or less) and way and not extra:
            raise _Ask("How many lanes should stay?", ["1", "2", "3"])
        if off or less:
            for n in mine:
                if not self.option["arms"][n].get("extra"):
                    if self.option["arms"][n].get("extra") == 0 and not reduce:
                        continue  # it stays without one
                    raise _No(f"Road {LETTERS[n]} has no extra lane to remove. To make the road "
                              f"itself narrower, say \"{max(1, self.arms[n]['lanes_in'] - 1)} "
                              f"incoming lanes on road {LETTERS[n]}\".")
                self._change(n, "extra", 0)
            self.tell(mine, "No extra lane")
            return True
        if add and not (way and way[0] == "outgoing"):
            for n in mine:
                if not self.arms[n]["lanes_in"]:
                    raise _No(f"Nobody drives in on road {LETTERS[n]}: it is one way.")
                new = self.option["arms"][n].get("extra", 0) + (many or 1)
                self._limit("extra", new, "")
                self._change(n, "extra", new)
            self.tell(mine, f"{many or 1} more lane{'s' if (many or 1) > 1 else ''} coming in")
            return True
        if many is None:
            raise _Ask("How many lanes?", ["1", "2", "3"])
        if not way:
            raise _Ask(f"{many} lanes coming in, or going out?",
                       ["Coming in", "Going out", "Both ways"])
        key = "lanes_in" if way[0] == "incoming" else "lanes_out"
        for n in mine:
            new = self.sized(n, key) + many if add else many
            self._limit(key, new, "")
            self.resize(n, key, new)
        self.tell(mine, f"{CALLED[key]}: " + (f"{many} more" if add else str(many)))
        return True

    # ---- helpers ----

    def sized(self, n: int, key: str) -> float:
        """A size of a road in this design."""
        if not self.today and self.option["arms"][n].get(key) is not None:
            return self.option["arms"][n][key]
        return self.place["arms"][n][key]

    def resize(self, n: int, key: str, value: float) -> None:
        """Today's road is corrected for all designs; a design changes only itself."""
        if not self.today:
            if self.option["arms"][n].get("street"):
                raise _No(f"Road {LETTERS[n]} becomes a new street here, and its width decides the "
                          "lanes and footpaths. Take the street away first.")
            self.option["arms"][n][key] = value
            return
        arm = self.place["arms"][n]
        arm[key] = value
        guess = "lanes" if key in ("lanes_in", "lanes_out") else key.replace("_", " ")
        if key not in ("lanes_in", "lanes_out"):  # both have to be known
            arm["assumed"] = [a for a in arm.get("assumed", []) if a != guess]

    def signal(self, text: str) -> None:
        if self.option["control"] != "signal":
            raise _No(text + " Say \"make it a signal\" first.")

    def _limit(self, key: str, value: float, unit: str) -> None:
        low, high = LIMIT[key]
        if not low <= value <= high or not math.isfinite(value):
            raise _No(f"{CALLED[key]}: {value:g}{unit} is not possible here. It can be from "
                      f"{low:g} to {high:g}{unit}.")

    def _option(self, key: str, value: float, unit: str) -> None:
        self._limit(key, value, unit)
        self.option[key] = value
        more = f" ({2 * value:g} m across)" if key == "island" else ""
        self.said.append(f"{CALLED[key]}: {round(value, 2):g}{unit}{more}")

    def _change(self, n: int, key: str, value) -> None:
        self.option["arms"][n][key] = value

    def tell(self, roads: list[int] | None, text: str) -> None:
        mine = roads if roads is not None else self.last
        where = "all roads" if mine is None or len(mine) == len(self.arms) else (
            f"road{'s' * (len(mine) > 1)} " + ", ".join(LETTERS[n] for n in mine))
        self.said.append(f"{text} on {where}")


def _cut(text: str, place: dict) -> list[str]:
    """One part for every instruction. "and" also joins roads: "road A and C" stays together."""
    names = {n.split()[0] for a in place["arms"] for n in _short(_plain(a["name"]), [])}
    road = "|".join([r"(?:(?:roads?|arms?|legs?|approach) )?§[a-f]\b", "north", "south",
                     "east", "west", "both roads", "all roads",
                     *(re.escape(n) + r"\b" for n in sorted(names))])
    more = (r"(?: side| arm| approach)?\s+(?:to(?! \d)|gets?|needs?|should|must|has|have|with|just|"
            r"only|one|two|three|four|an?|median|footpath|lanes?|free left|incoming|outgoing|"
            r"extra)\b")
    # A number or a "ring" can start a name as well as an instruction: "120 feet ring road".
    joins = rf"(?!\s*(?:the |on |from )?(?:{road})(?!{more}))"
    parts = re.split(rf"\s*(?:[;.](?!\d)|,?\s+(?:and then|then|also|plus)\b|"
                     rf",(?:\s*and\b)?{joins}|\s+(?:and|but|with|while|&)\b{joins})\s*", text)
    out: list[str] = []
    for part in parts:
        if part.strip(" ,."):
            if out and "§" in part and "§" in out[-1] and not re.search(r"\d", out[-1]) and (
                    not TOPIC.search(out[-1])):
                out[-1] += " and " + part  # "road A and road C footpath 3 m"
            else:
                out.append(part)
    return out


def understand(text: str, place: dict, option: dict, answers: list[int] = (),
               chosen: int | None = None, today: bool = False) -> dict:
    """``today``: the option is the road as it is, so its sizes are those of the place.
    ``answers``: which choice was taken for every question so far, counted from 0.

    Gives the changed ``place`` and ``option`` with ``said``, or ``ask`` with choices, or
    ``refused``. Never a part of what was asked."""
    names = {w for a in place["arms"] for w in re.findall(r"[a-z]+", a["name"].lower())}
    reply = {"place": None, "option": None, "said": [], "ask": None, "refused": None}
    if re.search(r"(?<![\w'’′])[−-][.,]?\d", text):
        return reply | {"refused": "Give positive sizes and say how much to reduce them by."}
    whole = _norm(text, names)
    left, extra = list(answers), []
    while True:
        reader = _Reader(place, option, chosen, today)
        try:
            parts = _cut(whole + "".join(extra), place)
            merged: list[str] = []
            parts = _carried(parts)
            for part in parts:  # "a roundabout with a 12 m island" is one instruction
                ring = merged and "roundabout" in merged[-1] and re.search(
                    r"\bisland\b|\bring\b(?! road)|\bradius\b|\bdiameter\b", part)
                if ring and "corner" not in part:
                    merged[-1] += " " + part
                else:
                    merged.append(part)
            did = []
            for n, part in enumerate(merged):
                reader.later = None
                for next_ in merged[n + 1:]:  # "free left and a lane on road B"
                    if not re.match(r"\s*(?:(?:an?|the|one|two|three|extra|incoming|outgoing|"
                                    r"\d+(?:\.\d+)?(?: m| ft)?)\s+)*"
                                    + "(?:" + TOPIC.pattern + r"|extra\b)", next_):
                        break
                    if named := reader.roads(" " + next_.strip(" ,.") + " ")[0]:
                        reader.later = named
                        break
                reader.part = part
                did.append(reader.one(" " + part.strip(" ,.") + " "))
            asked = {s for s in reader.said if s.startswith(("Control:", "No control"))}
            if len(asked) > 1:
                raise _No("A junction has either a signal or a roundabout, not both.")
            if reader.open:
                raise _No("Say what to do with " + ", ".join(
                    f"road {LETTERS[n]}" for n in reader.last) + ".")
            if not any(did):
                raise _No("Say what to change. For example: " + "; ".join(HELP) + ".")
        except _Ask as ask:
            if left and ask.choices:
                pick = left.pop(0)
                if 0 <= pick < len(ask.choices):
                    words = ask.choices[pick]
                    if words == "Leave it":
                        return reply | {"refused": "Nothing was changed."}
                    if words == "All roads":
                        extra.append(" on all roads")
                    elif m := re.match(r"([A-F]): ", words):
                        chosen = LETTERS.index(m[1])
                        whole = _without_name(whole, place, chosen)
                    elif words in ("Signal", "No control"):
                        whole = " make it a signal " if words == "Signal" else " no control "
                    elif words in ("Coming in", "Going out"):
                        extra.append(" incoming" if words == "Coming in" else " outgoing")
                    elif words == "Both ways":
                        # Only the part that was asked about; all others are done once.
                        part = reader.part.strip(" ,.")
                        if whole.count(part) != 1:
                            return reply | {"refused": "Say the lanes coming in and the lanes "
                                            "going out as two sentences."}
                        whole = whole.replace(part, f"{part} incoming ; {part} outgoing")
                    elif words.isdigit():
                        extra.append(f" {words} lanes")
                    else:
                        whole = re.sub(r"\b(widen|wider|increase|narrow|narrower|reduce|decrease)"
                                       r"\b", "set", whole)
                    continue
            return reply | {"ask": {"text": str(ask), "choices": ask.choices}}
        except _No as no:
            return reply | {"refused": str(no)}
        return reply | {"place": reader.place, "option": reader.option, "said": reader.said}


TOPIC = re.compile(r"\b(free left|footpath|median|corners?|cycle|island|roundabout|signal|people|"
                   r"street|opposite|equal|lanes?|uncontrolled|control)\b")
VERB = re.compile(r"\b(widen|increase|narrow|reduce|decrease)\b")


def _carried(parts: list[str]) -> list[str]:
    """Give a later part what it leaves out: "widen the median by 0.5 m and the footpath by
    0.25 m", "3 lanes coming in and 4 going out", "a lane on road B and two on road D"."""
    for n, part in enumerate(parts[:-1]):  # "3 incoming and 3 outgoing lanes"
        if (re.search(r"\b(?:\d|one|two|three|four|five) (?:incoming|outgoing)\s*$", part)
                and re.search(r"\blanes?\b", parts[n + 1])):
            parts[n] = part + " lanes"
    out: list[str] = []
    topic = verb = None
    how: list[str] = []
    for part in parts:
        new = part
        found, does = TOPIC.search(part), VERB.search(part)
        turns = re.search(r"\b(at a time|separately|individually|in turn|together)\b", part)
        if not found and topic and not turns and re.search(
                r"\d|\b(it|one|two|three|same|incoming|outgoing|allow|keep|close|closed)\b", part):
            new = re.sub(r"\b(it|same)\b", " ", part) + " " + topic
            if topic == "lanes":
                new = re.sub(r"\b(\d+|one|two|three|four|five)\b(?!\s*(?:m|s|ft)\b)", r"\1 lanes",
                             part, count=1)
        mine = re.findall(r"\b(?:extra|additional|more|add|another|incoming|outgoing)\b", new)
        if new != part and topic == "lanes":  # "two extra lanes on road A and one on road C"
            if not mine:
                new += " " + " ".join(
                    "extra" if h in ("add", "another", "more") else h for h in how)
        elif mine or found:
            how = mine
        if verb and not does and re.search(r"\bby \d", new):
            new = f"{verb} {new}"
        if found:
            topic = "lanes" if found[1].startswith("lane") else found[1]
        verb = does[1] if does else verb if new != part else None
        out.append(new)
    return out


def _short(name: str, others: list[str]) -> list[str]:
    """The ways in which people say the name of a road: in full, without its first words, or by
    a word that only this name has."""
    words = name.split()
    out = [name] + [" ".join(words[n:]) for n in range(1, len(words) - 1)]
    for word in words:
        if len(word) > 4 and word not in PLAIN and all(
                word not in o.split() for o in others if o != name):
            out.append(word)
    return [n for n in out if len(n) > 3 and (" " in n or n == name)] + [
        n for n in out if " " not in n and n != name]


PLAIN = set("""road street marg lane avenue highway circle chowk feet foot main cross ring north
    south east west left right signal island median corner""".split())


def _without_name(text: str, place: dict, number: int) -> str:
    """The sentence without the name of the road that was chosen among several."""
    text = re.sub(ONE_OF, f"road §{LETTERS[number].lower()}", text)
    for name in _short(_plain(place["arms"][number]["name"]), []):
        text = text.replace(f" {name} ", " ")
    return text
