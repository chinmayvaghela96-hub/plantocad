"""The answer to an objection letter: a Word letter to edit and sign, and the figures as PDF."""

import io
import re
import zipfile
from dataclasses import dataclass, field
from xml.sax.saxutils import escape

from shapely.geometry import Point

from ..model import DrawingError
from . import comply
from .drawing import Drawing
from .letter import Objection
from .objections import HAND, KEPT, STATES, TOLD, WRONG, Case, Reply

MARKS = {"changed": "Drawing corrected", "explained": "Explained", "attached": "Paper attached",
         "": "No answer yet"}
NO_PROMISE = (
    "Prepared with plan2cad from the drawing as it was read and from figures typed by the"
    " user. The "
    "architect or engineer who signs has to check every line. It is no approval, and the office "
    "decides.")
MOST_TEXT = 4000


@dataclass
class Answer:
    """What the user decided for one objection."""

    mark: str = ""
    words: str = ""
    first: list[str] = field(default_factory=list)  # measured before anything was changed

    def __post_init__(self) -> None:
        if self.mark not in MARKS:
            raise DrawingError("This answer is not known.")
        self.words = str(self.words)[:MOST_TEXT].strip()
        self.first = [str(t)[:500] for t in self.first][:30]


@dataclass
class Head:
    """Who writes to whom. Everything may stay empty."""

    to: str = ""
    ref: str = ""
    letter_date: str = ""
    subject: str = ""
    by: str = ""
    licence: str = ""
    date: str = ""


def numbered(objections: list[Objection]) -> list[str]:
    return [o.number or str(n + 1) for n, o in enumerate(objections)]


def missing(objections: list[Objection], replies: list[list[Reply]], answers: list[Answer]
            ) -> list[str]:
    """Why this cannot go to the office yet."""
    out = []
    for no, rs, a in zip(numbered(objections), replies, answers):
        if not a.mark:
            out.append(f"Objection {no} has no answer yet")
        elif a.mark == "changed" and any(r.state == WRONG for r in rs):
            out.append(f"Objection {no} is marked as corrected, but the plan still measures wrong")
        elif a.mark == "explained" and not a.words:
            out.append(f"Objection {no} is to be explained, but no reason is written")
        elif a.mark == "attached" and not a.words:
            out.append(f"Objection {no}: write which paper is attached")
    return out


def said(replies: list[Reply], answer: Answer, changes: list[str]) -> str:
    """The reply to one objection, only from what was measured, done or typed."""
    out = []
    if answer.mark == "changed":
        out.append("The drawing is corrected.")
        if changes:
            out.append("Changed: " + "; ".join(re.sub("^make ", "", c) for c in changes) + ".")
    if answer.words:
        out.append(answer.words if answer.words.endswith((".", "!", "?")) else answer.words + ".")
    if answer.mark in ("changed", "explained"):
        for r in replies:
            if r.state == KEPT:
                out.append(f"Measured on the drawing: {'; '.join(r.found)}.")
                if r.clause and r.agrees is not False:
                    out.append(f"Rule: {r.rule}, {r.clause}.")
    if not answer.mark:
        out.append("[No answer yet]")
    elif answer.mark == "changed" and any(r.state == WRONG for r in replies):
        out.append("[Check: the plan still measures wrong]")
    return " ".join(out)


def todo(objections: list[Objection], replies: list[list[Reply]], answers: list[Answer]
         ) -> list[tuple[str, str]]:
    """What has to be in the envelope or checked before it goes back."""
    out = []
    for no, rs, a in zip(numbered(objections), replies, answers):
        if a.mark == "attached":
            out.append((no, a.words or "Paper to attach"))
        elif a.mark == "changed":
            out.append((no, "Corrected sheet printed again, with its new date"))
            if not any(r.state in (KEPT, WRONG) for r in rs):
                out.append((no, "Measure this on the corrected drawing. It was not measured here"))
        for r in rs:
            if r.state == HAND and a.mark != "attached":
                out.append((no, r.todo[0]))
            elif r.state in (WRONG, TOLD) and a.mark != "explained" or not a.mark:
                out += [(no, t) for t in r.todo if not t.startswith("Windows are counted")]
    out.append(("", "Drawings and forms signed by the owner and the registered persons"))
    out.append(("", "The same change made on every other sheet: sections, elevations, area table"))
    return list(dict.fromkeys(out))


# --------------------------------------------------------------------------- #
# The measurements
# --------------------------------------------------------------------------- #


def evidence(case: Case, objections: list[Objection], replies: list[list[Reply]],
             answers: list[Answer], changes: dict[str, list[str]]) -> Drawing:
    """The plan with the numbers of the objections, and a row for each."""
    if case.plan is not None and case.plan.rooms:
        d = comply._sheet(case.plan, "Objections on the plan")
    else:
        d = Drawing((0, 0, 1, 1), "Objections", graph=True)
    nos = numbered(objections)
    colors = {WRONG: comply.BAD, KEPT: comply.GOOD}
    used: list[tuple[float, float]] = []
    if case.plan is not None and case.plan.rooms:
        for no, rs in zip(nos, replies):
            for r in rs:
                if r.at is None:
                    continue
                x, y = case.sheet.from_edit(r.at)
                if r.rooms:
                    y -= d.mm(6)  # below the name and the area
                step = d.mm(5.2)
                while any(abs(x - u) < step and abs(y - v) < step * 0.9 for u, v in used):
                    x += step
                used.append((x, y))
                wide = d.mm(1.6 + 0.9 * len(no))
                d.area(Point(x, y).buffer(max(wide, d.mm(2.2))), "OBJECTIONS",
                       colors.get(r.state, comply.ASK), "#ffffff", 0.18)
                d.text((x, y), no, "OBJECTIONS", 2.0, color="#ffffff", bold=True)
    count = {s: sum(r.state == s for rs in replies for r in rs) for s in STATES}
    d.table("Objections", None, [["In the letter", len(objections)],
                                 *([STATES[s], n] for s, n in count.items() if n)])
    d.table("Answers", None, [[MARKS[m], sum(a.mark == m for a in answers)] for m in MARKS])
    rows = []
    for no, o, rs, a in zip(nos, objections, replies, answers):
        rows.append([
            no, _latin(o.text, rs), "; ".join(dict.fromkeys(STATES[r.state] for r in rs)),
            " / ".join(a.first) if a.mark == "changed" else "",
            " / ".join(t for r in rs for t in r.found),
            " / ".join(f"{r.rule}{', ' + r.clause if r.clause else ''}" for r in rs if r.rule),
            _latin(said(rs, a, changes.get(no, [])), rs)])
    d.table("Objection by objection", ["No.", "The letter", "Result", "Measured before", "Measured "
                                       "now", "Rule kept in the software", "Answer"], rows)
    d.tables[-1]["wide"] = True
    d.table("Before it goes back", ["No.", "What"], [
        [no, _latin(t, [])] for no, t in todo(objections, replies, answers)])
    d.tables[-1]["wide"] = True
    d.notes += [*missing(objections, replies, answers), NO_PROMISE]
    return d


def _latin(text: str, replies: list[Reply]) -> str:
    """This PDF has no Gujarati letters, so it says where they are."""
    try:
        text.encode("cp1252")
        return text
    except UnicodeEncodeError:
        what = ", ".join(r.title for r in replies)
        return f"{what + '. ' if what else ''}The words are in Gujarati: see the Word letter"


# --------------------------------------------------------------------------- #
# The Word letter
# --------------------------------------------------------------------------- #

_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats'
    '.org/package/2006/content-types"><Default Extension="rels" ContentType="application/'
    'vnd.openxml'
    'formats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
    'officedocument.wordprocessingml.document.main+xml"/></Types>')
_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.open'
    'xmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.open'
    'xmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
    '</Relationships>')


def _run(text: str, bold=False, size=11, color="") -> str:
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]|[\ud800-\udfff]", "", text)
    look = ('<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Nirmala UI"/>'
            + ("<w:b/><w:bCs/>" if bold else "") + (f'<w:color w:val="{color}"/>' if color else "")
            + f'<w:sz w:val="{size * 2}"/><w:szCs w:val="{size * 2}"/>')
    parts = escape(text).split("\n")
    body = "<w:br/>".join(f'<w:t xml:space="preserve">{p}</w:t>' for p in parts)
    return f"<w:r><w:rPr>{look}</w:rPr>{body}</w:r>"


def _par(*runs: str, after=120) -> str:
    return f'<w:p><w:pPr><w:spacing w:after="{after}"/></w:pPr>{"".join(runs)}</w:p>'


def _table(widths: list[int], rows: list[list[str]]) -> str:
    edge = "".join(f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="808080"/>' for s in (
        "top", "left", "bottom", "right", "insideH", "insideV"))
    out = [f'<w:tbl><w:tblPr><w:tblW w:w="{sum(widths)}" w:type="dxa"/><w:tblBorders>{edge}'
           '</w:tblBorders><w:tblLayout w:type="fixed"/></w:tblPr><w:tblGrid>'
           + "".join(f'<w:gridCol w:w="{w}"/>' for w in widths) + "</w:tblGrid>"]
    for n, row in enumerate(rows):
        cells = "".join(
            f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>'
            + ('<w:shd w:val="clear" w:color="auto" w:fill="E8ECF2"/>' if n == 0 else "")
            + f"</w:tcPr>{_par(_run(text, n == 0, 10), after=40)}</w:tc>"
            for w, text in zip(widths, row))
        head = "<w:trPr><w:tblHeader/></w:trPr>" if n == 0 else \
            "<w:trPr><w:cantSplit/></w:trPr>"
        out.append(f"<w:tr>{head}{cells}</w:tr>")
    return "".join(out) + "</w:tbl>"


def word(head: Head, objections: list[Objection], replies: list[list[Reply]],
         answers: list[Answer], changes: dict[str, list[str]]) -> bytes:
    """A letter to the office that answers one objection after the other."""
    nos, open_ = numbered(objections), missing(objections, replies, answers)
    out = []
    if open_:
        out.append(_par(_run("DRAFT, NOT READY TO SEND: ", True, 11, "B3261E"),
                        _run("; ".join(open_) + ".", False, 11, "B3261E")))
    out.append(_par(_run(f"Date: {head.date or '____________'}")))
    out.append(_par(_run(f"To\n{head.to or '____________________________'}")))
    out.append(_par(_run("Subject: ", True), _run(head.subject or "Reply to the objections on the "
                                                  "application for development permission")))
    out.append(_par(_run("Reference: ", True), _run(
        "Your letter" + (f" no. {head.ref}" if head.ref else " no. ____________")
        + (f" dated {head.letter_date}" if head.letter_date else " dated ____________"))))
    out.append(_par(_run("Sir or Madam,")))
    out.append(_par(_run(
        "The objections in the letter above are answered one by one in this table.")))
    rows = [["No.", "Objection", "Reply"]]
    rows += [[no, o.text, said(rs, a, changes.get(no, []))]
             for no, o, rs, a in zip(nos, objections, replies, answers)]
    out.append(_table([700, 4000, 4900], rows))
    out.append(_par(_run(""), after=60))
    papers = [(no, a.words) for no, a in zip(nos, answers) if a.mark == "attached" and a.words]
    if papers:
        out.append(_par(_run("Attached papers", True)))
        out.append(_table([700, 8900], [["No.", "Paper"], *([no, t] for no, t in papers)]))
        out.append(_par(_run(""), after=60))
    out.append(_par(_run("We request you to examine the corrected drawings and papers.")))
    out.append(_par(_run("Yours faithfully,"), after=900))
    out.append(_par(_run(head.by or "____________________________"), _run(
        f"\nLicence no. {head.licence}" if head.licence else "\nLicence no. ____________")))
    out.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
    out.append(_par(_run("Checklist before it goes back (not part of the letter)", True, 13)))
    out.append(_table([700, 7900, 1000], [["No.", "What", "Done"], *(
        [no, t, "☐"] for no, t in todo(objections, replies, answers))]))
    out.append(_par(_run(""), after=60))
    out.append(_par(_run(NO_PROMISE, False, 9, "606060")))
    body = "".join(out)
    page = ('<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" '
            'w:bottom="1134" w:left="1134" w:header="567" w:footer="567" w:gutter="0"/></w:sectPr>')
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as pack:
        pack.writestr("[Content_Types].xml", _TYPES)
        pack.writestr("_rels/.rels", _RELS)
        pack.writestr("word/document.xml", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                      f"<w:document {_W}><w:body>{body}{page}</w:body></w:document>")
    return stream.getvalue()
