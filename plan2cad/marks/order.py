"""Reads a note written by hand as what it most likely is: an order made of usual words and sizes.

The reader of letters gives, for every narrow slice of the picture, how likely each sign is. Taking
the likeliest sign each time reads "115" as "iie". Here the likeliest *note* is looked for instead:
words that are usual on plans, sizes that are usual in buildings, and any other word as it stands,
at a price. For every word it is then asked how likely the next best one is on the same slices, so
that a size which might be another one is not taken over silently.
"""

import re
from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np

from ..paper import words

SIGNS = " abcdefghijklmnopqrstuvwxyz0123456789'\".-?x/&+,:()"
_AT = {c: n + 1 for n, c in enumerate(SIGNS)}  # 0 is the blank between signs
# What a hand makes of a digit, and how far the letter counts as that digit.
_LIKE = {"0": "oqd", "1": "il/", "2": "z", "3": "", "4": "", "5": "s", "6": "b", "7": "", "8": "b",
         "9": "gq"}
# The same for letters: slanted strokes, and rings that are not shut.
_ALIKE = {"l": "/1i", "i": "/1l", "t": "/", "o": "0", "s": "5", "b": "6", "g": "9", "q": "9",
          "z": "2", "u": "v", "v": "u", "c": "(", "e": "", "n": "", "'": "`"}
LOOSE = -2.2  # two words without a space between them
STRANGE = -4.0, -1.6  # a word that is not in the list: at once, and for every letter
JUNK = 3e-3
SEEN = 0.004  # a sign that is nowhere as likely as this is not there

VERBS = """delete remove omit cancel demolish move shift slide change make convert add provide give
    increase reduce decrease extend relocate flip reverse close open swap raise lower push pull
    slide rename call erase eliminate dismantle scrap drop take put fix replace widen""".split()
# Said as one, so that the second word helps to read the first.
ORDERS = ("take out", "not needed", "not required", "not wanted", "no need", "no door",
          "no window", "no wall", "change to", "call it", "this is", "knock down", "move to")
THINGS = "door window wall opening room partition".split()
WAYS = "left right up down".split()
HOW = "wide thick wider narrower deeper deep high longer smaller bigger larger thk".split()
SMALL = "new to the by of from here with and this at not required needed only for in as".split()
ROOMS = """kitchen toilet bath bathroom bedroom living dining store study office passage lobby pooja
    puja balcony utility wash guest master dressing drawing hall terrace verandah parking stair lift
    shaft duct cabin pantry reception conference meeting server waiting servant family foyer sitout
    lounge gym powder kids library laundry corridor entrance porch portico workshop godown warehouse
    shop showroom clinic ward laboratory classroom hostel cafe canteen restaurant garage atrium
    theatre auditorium gallery nursery playroom courtyard patio deck bar spa sauna locker changing
    electrical mechanical plant records printing waiting consulting consultation examination surgery
    recovery pharmacy prayer mandir temple mezzanine security janitor housekeeping maid driver
    workspace workstation manager director secretary accounts archive strong vault cellar attic loft
    den bunk linen closet dresser scullery breakfast sunroom conservatory greenhouse urinal
    washroom shower jacuzzi tuition drafting lobbies landing vestibule""".split()
OTHER = """width depth length sill lintel height level floor above below same size swing side other
    ok okay check please keep between instead sliding required centre center line align plaster
    glass steel wooden shutter ventilator slab beam column detail details section elevation plan see
    refer revised revise existing match matching discussed discuss confirm verify client approved
    approval architect engineer site drawing dimension dimensions size sizes wrong correct missing
    show shown mention mark marked type typical similar equal instead inside outside corner front
    back rear end start near next step steps riser tread railing handrail parapet plinth tile tiles
    tiling dado skirting granite marble kota vitrified counter platform sink basin geyser tap drain
    trap pipe wiring switch socket light fan point board exhaust grill grille mesh hinge handle lock
    frame flush panel ply veneer laminate paint polish finish finished false ceiling cove loft shelf
    shelves storage wardrobe cupboard bed sofa table chair desk cabinet fridge oven washing machine
    waterproof waterproofing brick block concrete rcc aac gypsum partition demolition area carpet
    built total clear opening openings gap space more less first second third ground basement margin
    setback road gate compound boundary garden tree north south east west tank pump meter panel
    urgent asap done pending later today tomorrow call ask as per all both one two three four no yes
    good fine approx about min max minimum maximum required standard""".split()
KINDS = ("verb", "thing", "size", "unit", "way", "how", "small", "room", "other", "strange")
_BASE = {"verb": 0.0, "thing": 0.0, "size": 0.0, "unit": -1.0, "way": 0.0, "how": 0.0,
         "small": -1.0, "room": -0.7, "other": -1.5, "strange": 0.0}
# How much less likely one kind of word follows another than it usually would.
_AFTER = {("size", "size"): -3.0, ("way", "way"): -3.0, ("unit", "unit"): -5.0,
          ("way", "size"): -2.0, ("verb", "verb"): -3.0, ("how", "how"): -3.0,
          ("thing", "thing"): -2.0,
          ("size", "way"): 0.7, ("size", "how"): 0.7, ("verb", "size"): 0.4, ("size", "room"): -1.5,
          ("size", "strange"): -1.5, ("strange", "size"): -0.7, ("way", "verb"): -1.0}


@dataclass
class Token:
    text: str
    kind: str
    sure: float  # against the next best word on the same slices
    second: str = ""


# Walls, bricks and tiles, and feet turned into millimetres.
USUAL = {75, 90, 110, 115, 120, 125, 160, 170, 180, 190, 220, 225, 230, 240, 375, 610, 762, 914,
         1220, 1525, 1830, 2130, 2440, 2750}


def _sizes() -> dict[str, float]:
    """Sizes as they are written on plans, and how much less likely the odd ones are."""
    out = {}
    for n in range(10, 10000):
        if n % 50 == 0 and n >= 100:
            out[str(n)] = 0.0
        elif n in USUAL:
            out[str(n)] = 0.0
        elif n % 25 == 0 or n % 10 == 0:
            out[str(n)] = -1.2
        elif n % 5 == 0:
            out[str(n)] = -2.2
        elif n >= 100 or n < 25:
            out[str(n)] = -4.0
        else:
            out[str(n)] = -3.5
    for n in range(1, 10):
        out[str(n)] = -2.5
    for feet in range(1, 41):
        out[f"{feet}'"] = -1.5
        out[f"{feet}'0\""] = -1.5
        for inch in range(1, 12):
            out[f"{feet}'{inch}\""] = -1.5
            out[f"{feet}'-{inch}\""] = -1.5
    for inch in range(2, 25):
        out[f"{inch}\""] = -1.5
    for n in range(5, 1000, 5):
        text = f"{n / 100:.2f}"
        out[text] = -2.0
        if n % 10 == 0:
            out[text[:-1]] = -2.0
    return out


class _Book:
    """All words with their kinds, laid out for the search: every sign of every word is a place."""

    def __init__(self, names: tuple[str, ...] = ()):
        words: dict[str, tuple[str, float]] = {}
        for kind, some in (("verb", [*VERBS, *ORDERS]), ("thing", THINGS), ("way", WAYS),
                           ("how", HOW),
                           ("small", SMALL), ("room", ROOMS), ("other", OTHER),
                           ("unit", ("mm", "cm", "m", "ft", "feet", "inch"))):
            for w in some:
                words.setdefault(w, (kind, _BASE[kind]))
        for w in names:
            words.setdefault(w, ("room", _BASE["room"]))
        for w in "abcdefgh":  # detail B, section A
            words.setdefault(w, ("other", -2.5))
        for w, price in _sizes().items():
            words[w] = ("size", price)
        self._lay(list(words), np.array([KINDS.index(k) for k, _ in words.values()]),
                  np.array([p for _, p in words.values()]))

    def _lay(self, words: list[str], kind: np.ndarray, price: np.ndarray) -> None:
        self.words, self.kind, self.price = words, kind, price
        self.first = np.cumsum([0] + [len(w) for w in self.words])[:-1]
        self.last = self.first + np.array([len(w) for w in self.words]) - 1
        text = "".join(self.words)
        self.digit = np.concatenate([np.full(len(w), k == KINDS.index("size"))
                                     for w, k in zip(self.words, self.kind)])
        self.sign = np.array([_AT[c] for c in text])
        self.begins = np.zeros(len(text), bool)
        self.begins[self.first] = True
        self.twice = np.zeros(len(text), bool)
        self.twice[1:] = (self.sign[1:] == self.sign[:-1]) & ~self.begins[1:]
        self.by_kind = [np.flatnonzero(self.kind == k) for k in range(len(KINDS))]

    def seen(self, e: np.ndarray) -> "_Book":
        """The words whose signs can be seen somewhere, but for one or a quarter of them."""
        lost = np.add.reduceat(e.max(0) < np.log(SEEN), self.first)
        long = self.last - self.first + 1
        keep = np.flatnonzero(lost <= np.where(long < 3, 0, np.maximum(1, long // 4)))
        if not len(keep):
            return self
        out = _Book.__new__(_Book)
        out._lay([self.words[i] for i in keep], self.kind[keep], self.price[keep])
        return out


@lru_cache(maxsize=8)
def book(names: tuple[str, ...] = ()) -> _Book:
    return _Book(names)


def _after() -> np.ndarray:
    out = np.zeros((len(KINDS), len(KINDS)))
    for (a, b), v in _AFTER.items():
        out[KINDS.index(a), KINDS.index(b)] = v
    return out


_STEP = _after()


def _emits(p: np.ndarray, b: _Book) -> np.ndarray:
    """How likely each slice shows the sign of each place of the book (logarithms)."""
    as_digit = p.copy()
    for d, some in _LIKE.items():
        for c in some:
            as_digit[:, _AT[d]] = as_digit[:, _AT[d]] + 0.4 * p[:, _AT[c]]
    as_letter = p.copy()
    for d, some in _ALIKE.items():
        for c in some:
            if c in _AT:
                as_letter[:, _AT[d]] = as_letter[:, _AT[d]] + 0.4 * p[:, _AT[c]]
    out = np.where(b.digit[None], as_digit[:, b.sign], as_letter[:, b.sign])
    return np.log(np.maximum(out, JUNK))


def decode(p: np.ndarray, names: tuple[str, ...] = ()) -> tuple[list[Token], float]:
    """The likeliest note in the slices ``p`` (slices x signs, the blank first), and how much
    likelier, for each slice, the plain letters would be."""
    b = book(names)
    n = len(p)
    if not n:
        return [], 0.0
    e = _emits(p, b)
    b = b.seen(e)
    e = _emits(p, b)
    none = np.log(np.maximum(p[:, 0], JUNK))
    gap = np.log(np.maximum(p[:, _AT[" "]], JUNK))
    letters = np.log(np.maximum(p[:, 2:], JUNK))
    free, which = letters.max(1), letters.argmax(1)
    size, low = len(b.sign), -np.inf
    on, off = np.full(size, low), np.full(size, low)
    # Where the word on each place began, for the way back.
    on_at, off_at = np.zeros(size, int), np.zeros(size, int)
    other = np.array([low, low])  # an unknown word: on a sign, between signs
    other_at = np.zeros(2, int)
    kinds = len(KINDS)
    ends = np.full((n + 1, kinds), low)  # the best way in which a word of a kind ended before t
    came: list[list] = [[None] * kinds for _ in range(n + 1)]
    spaced = np.full((n + 1, kinds), low)  # the same with a space after it
    start = np.concatenate([[0.0], np.cumsum(none)])
    entry = np.full((n + 1, kinds), low)
    entry_from = np.full((n + 1, kinds), -1)
    strange = KINDS.index("strange")
    from_ = np.zeros((n + 1, kinds), int)  # when the word before the space ended
    for t in range(n):
        # Ways into a new word at slice t.
        wait = np.maximum(ends[t] + LOOSE, spaced[t])
        many = wait[:, None] + _STEP
        entry_from[t] = many.argmax(0)
        entry[t] = many.max(0)
        fresh = start[t] > entry[t]
        entry[t] = np.where(fresh, start[t], entry[t])
        entry_from[t] = np.where(fresh, -1, entry_from[t])
        # On a sign: stay, or come from the place before, or begin.
        before_on = np.concatenate([[low], on[:-1]])
        before_off = np.concatenate([[low], off[:-1]])
        before_on = np.where(b.begins | b.twice, low, before_on)
        before_off = np.where(b.begins, low, before_off)
        begin = np.full(size, low)
        begin[b.first] = entry[t, b.kind] + b.price
        choice = np.stack([on, before_off, before_on, begin])
        at = np.stack([on_at, np.concatenate([[0], off_at[:-1]]),
                       np.concatenate([[0], on_at[:-1]]), np.full(size, t)])
        pick = choice.argmax(0)
        new_on = choice[pick, np.arange(size)] + e[t]
        new_on_at = at[pick, np.arange(size)]
        keep = on >= off
        new_off = np.where(keep, on, off) + none[t]
        new_off_at = np.where(keep, on_at, off_at)
        # The unknown word pays for every new sign.
        begun = entry[t, strange] + STRANGE[0]
        same = t > 0 and which[t] == which[t - 1]
        ways = [(other[0] + (0 if same else STRANGE[1]), other_at[0]),
                (other[1] + STRANGE[1], other_at[1]), (begun + STRANGE[1], t)]
        best = max(ways, key=lambda q: q[0])
        rest = max(((other[0], other_at[0]), (other[1], other_at[1])), key=lambda q: q[0])
        other = np.array([best[0] + free[t], rest[0] + none[t]])
        other_at = np.array([best[1], rest[1]])
        on, off, on_at, off_at = new_on, new_off, new_on_at, new_off_at
        # Words that can end here.
        done = np.maximum(on[b.last], off[b.last])
        for k in range(kinds):
            some = b.by_kind[k]
            if k == strange:
                j = int(other.argmax())
                ends[t + 1, k] = other[j]
                came[t + 1][k] = (-1, int(other_at[j]))
            elif len(some):
                w = some[done[some].argmax()]
                ends[t + 1, k] = done[w]
                at_ = on_at if on[b.last[w]] >= off[b.last[w]] else off_at
                came[t + 1][k] = (int(w), int(at_[b.last[w]]))
        stay = spaced[t] + np.maximum(gap[t], none[t])
        fresh_ = ends[t] + gap[t]
        spaced[t + 1] = np.maximum(stay, fresh_)
        from_[t + 1] = np.where(fresh_ > stay, t, from_[t])
    # The way back from the end.
    total = np.maximum(ends[n], spaced[n])
    k = int(total.argmax())
    if not np.isfinite(total[k]):
        return [], 0.0
    t = n if ends[n, k] >= spaced[n, k] else int(from_[n, k])
    found = []
    while True:
        w, begun = came[t][k]
        found.append((w, begun, t, k))
        last = int(entry_from[begun, k])
        if last < 0:
            break
        t = begun if ends[begun, last] + LOOSE >= spaced[begun, last] else int(from_[begun, last])
        k = last
    out = []
    for w, a, z, k in reversed(found):
        if w < 0:
            out.append(Token(_plain(p[a:z]), "strange", 0.5))
        else:
            sure, second = _rival(e[a:z], none[a:z], b, w)
            out.append(Token(b.words[w], KINDS[k], sure, second))
    plain = float(np.log(np.maximum(p.max(1), JUNK)).sum())
    return out, (plain - float(total.max())) / max(sum(len(q.text) for q in out), 1)


def _plain(p: np.ndarray) -> str:
    out, last = "", 0
    for c in p.argmax(1):
        if c and c != last:
            out += SIGNS[c - 1]
        last = c
    return out.strip()


def _whole(e: np.ndarray, none: np.ndarray, b: _Book, some: np.ndarray) -> np.ndarray:
    """How likely each of these words fills all of these slices."""
    take = np.concatenate([np.arange(b.first[w], b.last[w] + 1) for w in some])
    begins, twice, sign = b.begins[take], b.twice[take], e[:, take]
    low = -np.inf
    on, off = np.full(len(take), low), np.full(len(take), low)
    lead = 0.0
    for t in range(len(e)):
        prior = np.concatenate([[low], np.maximum(off[:-1], np.where(twice[1:], low, on[:-1]))])
        prior = np.where(begins, lead, prior)
        on, off = np.maximum(on, prior) + sign[t], np.maximum(on, off) + none[t]
        lead += none[t]
    last = np.cumsum(b.last[some] - b.first[some] + 1) - 1
    return np.maximum(on[last], off[last]) + b.price[some]


def _rival(e, none, b: _Book, w: int) -> tuple[float, str]:
    """How sure this word is against every other word of its kind in the same place."""
    some = b.by_kind[b.kind[w]]
    much = _whole(e, none, b, some)
    much = np.exp(much - much.max())
    mine = int(np.flatnonzero(some == w)[0])
    rest = much.copy()
    rest[mine] = 0
    return float(much[mine] / much.sum()), b.words[some[int(rest.argmax())]]


def level(p: np.ndarray) -> np.ndarray:
    """A line of writing that climbs or falls, made level: the reader loses the end of it."""
    h, w = p.shape
    dark = (255 - p.astype(np.float32)) / 255
    if w < 2.2 * h or dark.sum() < 20:
        return p
    ys, xs = np.nonzero(dark > 0.4)
    if len(xs) < 20:
        return p
    much = dark[ys, xs]
    unit = max(h / 40, 1.0)

    def sharp(turn):
        rows = np.floor((ys - np.tan(np.radians(turn)) * xs) / unit).astype(int)
        return float((np.bincount(rows - rows.min(), much) ** 2).sum())

    turns = np.arange(-12, 12.1, 1.0)
    most = [sharp(t) for t in turns]
    k = int(np.argmax(most))
    if abs(turns[k]) < 1.5 or most[k] < 1.06 * sharp(0.0):
        return p
    fall = float(np.tan(np.radians(turns[k])))
    more = int(np.ceil(abs(fall) * w / 2)) + 1
    big = cv2.copyMakeBorder(p, more, more, 0, 0, cv2.BORDER_CONSTANT, value=255)
    out = cv2.warpAffine(big, np.array([[1, 0, 0], [-fall, 1, fall * w / 2]], np.float32),
                         (w, h + 2 * more), flags=cv2.INTER_LINEAR, borderValue=255)
    rows = np.flatnonzero((out < 160).any(1))
    if not len(rows):
        return p
    edge = max(4, int(0.12 * (rows[-1] - rows[0] + 1)))
    return out[max(0, rows[0] - edge):rows[-1] + edge + 1]


def read(pieces: list[np.ndarray], names: tuple[str, ...] = ()) -> list[tuple[str, float, str]]:
    """What stands on each picture of one line, how sure it is, and what else it may say if one of
    its sizes was misread. Each one is looked at in three ways. A size or a word that says what to
    do and is not the same in all of them is not sure."""
    looks = []
    for p in map(level, pieces):
        low = int(np.clip(cv2.threshold(p, 0, 255, cv2.THRESH_OTSU)[0], 90, 200))
        looks += [p, np.where(p < low, 0, 255).astype(np.uint8),
                  cv2.resize(p, None, fx=1.2, fy=0.92, interpolation=cv2.INTER_AREA)]
    both = [decode(q, names) for q in words.chances(looks, SIGNS)]
    found, miss = [q[0] for q in both], [q[1] if q[0] else np.inf for q in both]
    out = []
    for n in range(len(pieces)):
        ways = found[3 * n:3 * n + 3]
        said = [" ".join(t.text for t in w) for w in ways]
        best = max(range(3), key=lambda i: (said.count(said[i]), -miss[3 * n + i], -i))
        tokens = ways[best]
        sure = min((t.sure for t in tokens), default=0.0)
        # Only what would change the plan counts: the sizes, the ways and what to do.
        much = [[t.text for t in w if t.kind in ("size", "way", "verb")] for w in ways]
        agree = much.count(much[best])
        if agree < 3:
            sure = min(sure, 0.72 if agree == 2 else 0.5)
        size = min((t for t in tokens if t.kind == "size" and t.second), key=lambda t: t.sure,
                   default=None)
        said_ = [t.text.title() if t.kind == "room" else t.text for t in tokens]
        other = [t.second if t is size else w for t, w in zip(tokens, said_)] if size else []
        out.append((" ".join(said_), sure, " ".join(other)))
    return out


def words_of(texts) -> tuple[str, ...]:
    """The words of the room names of a plan, for ``names``."""
    out = {w.lower() for t in texts for w in re.findall(r"[A-Za-z]{3,}", t)}
    return tuple(sorted(out))
