"""Read the writing on a sheet, on this computer (RapidOCR, no internet and no key)."""

import math
import re
import threading
import unicodedata
from dataclasses import dataclass, field
from functools import cache

import cv2
import numpy as np

TILE, OVERLAP = 1536, 192


@dataclass
class Word:
    text: str
    sure: float
    middle: tuple  # pixels, y down
    wide: float
    high: float
    upright: bool = False  # runs up the sheet
    others: list = field(default_factory=list)


@cache
def _engine():
    import logging

    from rapidocr import RapidOCR

    logging.getLogger("RapidOCR").setLevel(logging.ERROR)
    engine = RapidOCR(params={"Global.log_level": "error",
                              "EngineConfig.onnxruntime.intra_op_num_threads": 4})
    engine._load_det_model()
    engine._load_rec_model()
    return engine


_busy = threading.Lock()


def find(gray: np.ndarray) -> list[np.ndarray]:
    """Corner points (4 x 2) of every piece of writing."""
    h, w = gray.shape
    found = []
    for y in _starts(h):
        for x in _starts(w):
            part = gray[y:y + TILE, x:x + TILE]
            if part.std() < 2:
                continue
            padded = cv2.copyMakeBorder(part, 0, -part.shape[0] % 32, 0, -part.shape[1] % 32,
                                        cv2.BORDER_REPLICATE)
            out = _engine().text_det(cv2.cvtColor(padded, cv2.COLOR_GRAY2BGR))
            if out.boxes is None:
                continue
            for quad in out.boxes:
                quad = np.asarray(quad, float)
                low, high = quad.min(0), quad.max(0)
                # Cut off by the tile; the next tile holds it whole.
                if (x and low[0] < 3) or (y and low[1] < 3) or (
                    x + TILE < w and high[0] > TILE - 3) or (y + TILE < h and high[1] > TILE - 3):
                    continue
                found.append(quad + (x, y))
    return _once(found)


def find_quickly(gray: np.ndarray) -> list[np.ndarray]:
    """``find`` on a half-size copy, a quarter of the work, unless the letters are too small."""
    with _busy:
        half = cv2.resize(gray, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        places = find(half)
        heights = [min(cv2.minAreaRect(q.astype(np.float32))[1]) for q in places]
        if len(places) < 5 or np.percentile(heights, 20) < 11:
            return find(gray)
    return [q * 2 for q in places]


def _starts(size: int) -> list[int]:
    if size <= TILE * 1.15:
        return [0]
    count = int(np.ceil((size - OVERLAP) / (TILE - OVERLAP)))
    return np.linspace(0, size - TILE, count).astype(int).tolist()


def _once(quads: list[np.ndarray]) -> list[np.ndarray]:
    keep = []
    for quad in sorted(quads, key=lambda q: -np.ptp(q[:, 0]) * np.ptp(q[:, 1])):
        a = (*quad.min(0), *quad.max(0))
        for other in keep:
            b = (*other.min(0), *other.max(0))
            both = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(
                0, min(a[3], b[3]) - max(a[1], b[1]))
            if both > 0.6 * (a[2] - a[0]) * (a[3] - a[1]):
                break
        else:
            keep.append(quad)
    return keep


def _piece(gray, quad, extra=0.12) -> tuple[np.ndarray, tuple, float, float, bool]:
    """One word cut out and laid level; upright writing is turned to read left to right."""
    middle, (a, b), turn = cv2.minAreaRect(quad.astype(np.float32))
    if abs(turn) > 45:
        a, b, turn = b, a, turn - math.copysign(90, turn)
    upright = b > 1.5 * a
    m = cv2.getRotationMatrix2D(middle, turn if abs(turn) < 12 else 0, 1)
    pad = extra * min(a, b) + 1
    x0, x1 = middle[0] - a / 2 - pad, middle[0] + a / 2 + pad
    y0, y1 = middle[1] - b / 2 - pad, middle[1] + b / 2 + pad
    m[:, 2] -= (x0, y0)
    size = max(4, round(x1 - x0)), max(4, round(y1 - y0))
    part = cv2.warpAffine(gray, m, size, flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    if upright:
        part = cv2.rotate(part, cv2.ROTATE_90_CLOCKWISE)
        a, b = b, a
    return part, middle, a, b, upright


def recognise(pieces: list[np.ndarray]) -> list[tuple[str, float]]:
    if not pieces:
        return []
    from rapidocr.ch_ppocr_rec import TextRecInput

    out = _engine().text_rec(TextRecInput(img=[cv2.cvtColor(p, cv2.COLOR_GRAY2BGR)
                                               for p in pieces]))
    if out.txts is None:
        return [("", 0.0)] * len(pieces)
    return [(t, float(s)) for t, s in zip(out.txts, out.scores)]


@cache
def _classes(signs: str) -> np.ndarray:
    """Which of ``signs`` each sign of the reader is, 1 for the first; 0 the blank, -1 none."""
    out = []
    for n, c in enumerate(_engine().text_rec.postprocess_op.character):
        plain = "".join(x for x in unicodedata.normalize("NFKD", c) if not unicodedata.combining(x))
        plain = plain.translate(_SAME).lower()
        out.append(0 if n == 0 else signs.index(plain) + 1 if len(plain) == 1 and plain in signs
                   else -1)
    return np.array(out)


def chances(pieces: list[np.ndarray], signs: str) -> list[np.ndarray]:
    """How likely every narrow slice of each picture shows each of these signs: slices x (1 +
    signs), the blank between signs first. Large and small letters are one."""
    if not pieces:
        return []
    read = _engine().text_rec
    kind = _classes(signs)
    order = np.argsort([p.shape[1] / p.shape[0] for p in pieces])
    out: list = [None] * len(pieces)
    _, high, least = read.rec_image_shape
    for k in range(0, len(order), 6):
        some = order[k:k + 6]
        most = max(least / high, *(pieces[i].shape[1] / pieces[i].shape[0] for i in some))
        batch = np.stack([read.resize_norm_img(cv2.cvtColor(pieces[i], cv2.COLOR_GRAY2BGR), most)
                          for i in some]).astype(np.float32)
        found = read.session(batch)
        for i, p in zip(some, found):
            own = pieces[i].shape[1] / pieces[i].shape[0] / (batch.shape[3] / high)
            p = p[:max(1, min(len(p), math.ceil(own * len(p)) + 1))]
            q = np.zeros((len(p), len(signs) + 1), np.float32)
            for c in range(len(signs) + 1):
                q[:, c] = p[:, kind == c].sum(1)
            out[i] = q
    return out


def turn_of(gray: np.ndarray, places: list[np.ndarray]) -> int:
    """Quarter turns (clockwise) needed before the writing at ``places`` reads the right way."""
    with _busy:
        quads = sorted(places, key=lambda q: -max(np.ptp(q[:, 0]), np.ptp(q[:, 1])))
        level = [q for q in quads if np.ptp(q[:, 0]) > 1.8 * np.ptp(q[:, 1])][:12]
        tall = [q for q in quads if np.ptp(q[:, 1]) > 1.8 * np.ptp(q[:, 0])][:12]
        if len(level) + len(tall) < 3:
            return 0
        scores = np.zeros(4)
        pieces, turns = [], []
        for quad in level:
            part = _piece(gray, quad)[0]
            pieces += [part, cv2.rotate(part, cv2.ROTATE_180)]
            turns += [0, 2]
        for quad in tall:  # already turned clockwise once by _piece
            part = _piece(gray, quad)[0]
            pieces += [part, cv2.rotate(part, cv2.ROTATE_180)]
            turns += [1, 3]
        for turn, (text, sure) in zip(turns, recognise(pieces)):
            scores[turn] += max(0.0, sure - 0.4) * min(len(text), 12)
        # Sizes on the left of a plan read upwards, so tall writing alone proves little.
        scores[1] *= 0.6
        scores[3] *= 0.6
        best = int(np.argmax(scores))
        return best if scores[best] > 1.3 * scores[0] + 1 else 0


def read(gray: np.ndarray, places: list[np.ndarray] | None = None) -> list[Word]:
    """``places``: where the writing is, when ``find`` was already run on this picture."""
    with _busy:
        cut = [_piece(gray, quad) for quad in (find(gray) if places is None else places)]
        pieces, home = [], []
        for n, (part, _, _, _, upright) in enumerate(cut):
            pieces.append(part)
            home.append(n)
            if upright:  # some offices write these downwards
                pieces.append(cv2.rotate(part, cv2.ROTATE_180))
                home.append(n)
        best: dict[int, tuple] = {}
        for n, (text, sure) in zip(home, recognise(pieces)):
            if n not in best or sure > best[n][1] + 0.05:
                best[n] = (text, sure)
    words = []
    for n, (_, middle, wide, high, upright) in enumerate(cut):
        text, sure = best[n]
        text = tidy_text(text)
        if text and sure > 0.5:
            words.append(Word(text, sure, middle, wide, high, upright))
    return words


_SAME = str.maketrans({"’": "'", "′": "'", "‘": "'", "`": "'", "´": "'", "“": '"', "”": '"',
                       "″": '"', "×": "x", "–": "-", "—": "-", "，": ",", "。": ".", "：": ":",
                       "（": "(", "）": ")", "＂": '"', "＇": "'", "Ｘ": "X", "－": "-"})


def tidy_text(text: str) -> str:
    text = text.translate(_SAME).replace("''", '"')
    return re.sub(r"\s+", " ", text).strip()


# --------------------------------------------------------------------------- #
# Written sizes
# --------------------------------------------------------------------------- #

_LOOKALIKE = str.maketrans({"O": "0", "o": "0", "D": "0", "Q": "0", "l": "1", "I": "1", "|": "1",
                            "i": "1", "S": "5", "s": "5", "B": "8", "Z": "2", "z": "2", "g": "9"})


def uses_feet(texts: list[str]) -> bool:
    """Whether the sizes on this sheet are clearly in feet and inches."""
    marked = sum(bool(re.search(r"\d\s*['\"*°]\s*-?\s*\d", t)) for t in texts)
    return marked >= 2


def sizes(text: str, in_feet: bool = False) -> list[tuple[str, float]]:
    """Every length this writing may stand for, as (clean text, mm), likeliest first.

    ``in_feet``: the rest of the sheet uses feet, so a bare 160 is 16'-0" with its marks lost.

    Marks for feet and inches are small and easily lost on paper, so 126" may be 12'-6".
    Which reading is right is decided later, by measuring.
    """
    raw = text.strip(" .,;:-_~()[]")
    if not raw or sum(c.isdigit() for c in raw) < 0.3 * len(raw.replace(" ", "")):
        return []
    out: list[tuple[str, float]] = []

    def feet(ft, inch, top=0, bottom=1):
        ft, inch, top, bottom = int(ft), int(inch or 0), int(top or 0), int(bottom or 1)
        if ft > 300 or inch > 11 or (top and bottom not in (2, 4, 8, 16)) or top >= bottom > 1:
            return
        part = f" {top}/{bottom}" if top else ""
        value = (ft * 12 + inch + (top / bottom if top else 0)) * 25.4
        if value > 100:
            out.append((f"{ft}'-{inch}{part}\"", value))

    plain = raw.translate(_LOOKALIKE).replace(" ", "")
    spaced = raw.translate(_LOOKALIKE)
    m = re.fullmatch(r"(\d{1,3})\s*['\"*°]\s*[-.~]?\s*(\d{1,2})?(?:[ -]+(\d)/(\d{1,2}))?"
                     r"\s*['\"*°]{0,2}", spaced)
    if m and (m[2] or '"' not in spaced):
        feet(*m.groups())
        if m[2] and len(m[2]) == 2:  # 10'-01 is 10'-0" with the mark read as a 1
            feet(m[1], m[2][0])
        return out
    m = re.fullmatch(r"(\d{1,3})\s*[-.~]\s*(\d{1,2})\s*['\"*°]{1,2}", spaced)
    if m:
        feet(m[1], m[2])
        return out
    m = re.fullmatch(r"(\d{2,5})['\"*°]{1,2}", plain)
    if m:
        digits = m[1]
        if len(digits) == 2 and '"' in plain:
            out.append((f'{digits}"', int(digits) * 25.4))
        for cut in (1, 2):
            if cut < len(digits):
                feet(digits[:-cut], digits[-cut:])
        if len(digits) > 3:  # both marks read as a 1: 12'-6" as 1216"
            for cut in (1, 2):
                if digits[-cut - 1] == "1" and len(digits) > cut + 1:
                    feet(digits[:-cut - 1], digits[-cut:])
        return out
    m = re.fullmatch(r"(\d{1,3})[.,](\d{1,3})(mt?s?|M)?", plain)
    if m:
        value = float(f"{m[1]}.{m[2]}")
        if 0.3 <= value <= 200:
            out.append((f"{m[1]}.{m[2]}" + ("m" if m[3] else ""), value * 1000))
        if len(m[2]) == 3 and int(m[1]) and not m[3]:  # 3,450 mm
            out.append((m[1] + m[2], float(m[1] + m[2])))
        return out
    m = re.fullmatch(r"\d{2,4}", plain.rstrip("'\"*°"))
    if in_feet and m:
        digits = m[0]
        for cut in (1, 2):
            if cut < len(digits):
                feet(digits[:-cut], digits[-cut:])
        return out
    m = re.fullmatch(r"(\d{3,5})(mm)?", plain)
    if m and int(m[1]) >= 100:
        out.append((m[1] + (m[2] or ""), float(m[1])))
        if not m[2] and len(m[1]) == 3:
            out.append((m[1] + "cm", float(m[1]) * 10))
        return out
    m = re.fullmatch(r"(\d{1,2})[- ](\d{1,2})", raw)
    if m:
        feet(m[1], m[2])
    return out


def pair(text: str, in_feet: bool = False) -> tuple[list, list] | None:
    """Both sizes of a room label such as 12'-0" X 10'-6"."""
    parts = re.split(r"\s*[xX*]\s*", text.strip(" ()[]"))
    if len(parts) != 2:
        return None
    a, b = sizes(parts[0], in_feet), sizes(parts[1], in_feet)
    return (a, b) if a and b else None
