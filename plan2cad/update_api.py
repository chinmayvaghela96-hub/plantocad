"""The update page: a base drawing changed, and the whole set follows."""

import hashlib
import io
import threading
import zipfile
from collections import OrderedDict
from dataclasses import dataclass, field

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response

from . import boq, compare, convert, update, working
from .model import DrawingError, item_from_dict
from .site import details, rooms
from .site.drawing import Drawing

MAX_BYTES = 50 * 1024 * 1024
MOST = 12  # drawings at once
router = APIRouter(prefix="/api/update")
_LOCK = threading.Lock()
_DONE: OrderedDict[str, "Set"] = OrderedDict()


@dataclass
class Plan:
    """What the office draws and counts from one version of a floor plan."""

    sheets: dict[str, list] = field(default_factory=dict)  # title, strokes to compare
    made: dict | None = None
    scale: float = 1.0
    items: list = field(default_factory=list)
    box: list | None = None
    house: rooms.Plan | None = None
    amounts: dict | None = None
    details: list[Drawing] = field(default_factory=list)


@dataclass
class Set:
    names: tuple[str, str]
    base: update.Base
    others: list[update.Updated]
    old: Plan | None
    new: Plan | None


def _plan(content: bytes, name: str) -> Plan | None:
    """None if the drawing is no floor plan, such as a road or a layout."""
    try:
        found = convert.read(content, name, 0)
        out = Plan(scale=found["scale"]["mm_per_unit"] or 0)
        if not out.scale:
            return None
        out.house = rooms.of(found)
        if len(out.house.rooms) < 2:
            return None
        out.items = [item_from_dict(i) for i in found["items"]]
        out.box = found["areas"][0]["box"] if found["areas"] else None
        out.made = working.make(out.items, out.scale, out.box, units=found["units"])
        for s in out.made["sheets"]:
            out.sheets[f"{s.number} {s.title.capitalize()}"] = [
                (p.scale, p.view.strokes) for p in s.places] + [s.extra.strokes]
    except DrawingError:
        return None
    try:
        out.amounts = boq.of_plan(out.items, out.scale, out.box)
    except DrawingError:
        pass
    try:
        out.details = details.make(out.house, details.Wish())
        for d in out.details:
            out.sheets[d.name] = [d.outline()["art"], d.outline()["tables"]]
    except DrawingError:
        pass
    return out


def _run(files: list[tuple[bytes, str]], others: list[tuple[bytes, str]]) -> Set:
    key = hashlib.sha256()
    for content, name in (*files, (b"", "|"), *others):
        key.update(name.encode() + b"\0" + hashlib.sha256(content).digest())
    key = key.hexdigest()
    if key not in _DONE:
        base = update.changed(*(update.open_file(*f) for f in files))
        done = []
        for content, name in others:
            try:
                done.append(update.update(base, content, name))
            except DrawingError as exc:
                done.append(update.Updated(name, note=str(exc)))
        old, new = (_plan(*f) for f in files)
        _DONE[key] = Set((files[0][1], files[1][1]), base, done, old, new)
        while len(_DONE) > 2:
            _DONE.popitem(last=False)
    return _DONE[key]


def _result(o: update.Updated) -> str:
    if not o.content:
        return "Nothing to change" if o.fits else "Look at it"
    return "Updated, please look" if o.ask else "Updated"


def _tables(s: Set) -> Drawing:
    """The list that goes with the set."""
    d = Drawing((0, 0, 1, 1), "What changed")
    if s.others:
        d.table("Drawings of the set",
                ["Drawing", "Result", "Out", "In", "Moved along", "To look at"],
                [[o.name, _result(o), o.removed, o.added, len(o.moved), len(o.ask)]
                 for o in s.others])
    if s.old and s.new:
        rows = [[t, "New" if t not in s.old.sheets else
                 "Unchanged" if s.old.sheets[t] == s.new.sheets[t] else "Changed"]
                for t in s.new.sheets]
        rows += [[t, "No longer needed"] for t in s.old.sheets if t not in s.new.sheets]
        d.table("Sheets drawn from the plan", ["Sheet", "Result"], rows)
        a, b = ({r.name: r.shape.area for r in p.house.rooms} for p in (s.old, s.new))
        rows = [[n, round(a.get(n, 0), 2), round(b.get(n, 0), 2),
                 round(b.get(n, 0) - a.get(n, 0), 2)] for n in dict.fromkeys((*a, *b))
                if abs(a.get(n, 0) - b.get(n, 0)) >= 0.02]
        if rows:
            d.table("Rooms, sq m", ["Room", "Before", "Now", "Difference"], rows, 2)
        if s.old.amounts and s.new.amounts:
            a, b = ({(part, r.text): r for part, lines in p.amounts["parts"] for r in lines}
                    for p in (s.old, s.new))
            rows = []
            for key in dict.fromkeys((*a, *b)):
                x, y = (q[key].amount if key in q else 0 for q in (a, b))
                if abs(x - y) >= 0.01:
                    rows.append([key[1], (b.get(key) or a[key]).unit, round(x, 2), round(y, 2),
                                 round(y - x, 2)])
            if rows:
                d.table("Quantities", ["Item", "Unit", "Before", "Now", "Difference"], rows, 2)
                d.tables[-1]["wide"] = True
    return d


def _page(s: Set, sheet: int) -> dict:
    shown = [o for o in s.others if o.made]
    n = min(sheet, len(shown) + 1)
    made = s.base.made if n == 1 else shown[n - 2].made
    out = compare.outline(made) | {"sheet": n, "sheets": ["The base", *(o.name for o in shown)]}
    if n == 1:
        changes = len(made.changes)
        out["checks"] = [{"ok": True, "why": "", "text": f"{changes} place"
                          f"{'s' if changes != 1 else ''} changed in the base"}]
        for o in s.others:
            if o.content:
                copies = f", in {o.fits} copies of the plan" if o.fits > 1 else ""
                parts = [f"{o.removed} objects out, {o.added} in{copies}"]
                if o.moved:
                    parts.append(f"{len(o.moved)} moved along")
                text = f"{o.name}: {', '.join(parts)}"
                out["checks"].append({"ok": None if o.ask else True, "text": text, "why":
                                      f"{len(o.ask)} to look at" if o.ask else ""})
            else:
                out["checks"].append({"ok": True if o.fits else None, "why": o.note,
                                      "text": f"{o.name}: not changed"})
        if s.new and s.new.made:
            old = s.old.sheets if s.old else {}
            fresh = [t for t, v in s.new.sheets.items() if old.get(t) != v]
            out["checks"].append({"ok": True, "text": f"{len(fresh)} of {len(s.new.sheets)} sheets "
                                  "drawn from the plan change", "why": "All of them are in the "
                                  "download, with the 3D model and the quantities"})
        else:
            out["notes"].append("The base is not a floor plan with rooms, so no elevations, "
                                "sections or quantities were made from it.")
        out["tables"] = _tables(s).outline()["tables"]
    else:
        o = shown[n - 2]
        out["checks"] = [{"ok": True, "why": "", "text": f"{o.removed} objects out, {o.added} in"}]
        if o.moved:
            names = ", ".join(dict.fromkeys(o.moved))
            out["checks"].append({"ok": True, "text": f"{len(o.moved)} moved along with a wall",
                                  "why": names[:200]})
        grow = 6 * made.size
        out["spots"] = [{"title": f"{i}. Look here", "text": t, "box": [
            b[0] - grow, b[1] - grow, b[2] + grow, b[3] + grow]}
            for i, (t, b) in enumerate(o.ask, 1)] + [
                v | {"title": v["title"].partition(". ")[2] or v["title"]} for v in out["spots"]]
        out["checks"] += [{"ok": None, "text": f"{i}. {t}", "why": ""}
                          for i, (t, _) in enumerate(o.ask, 1)]
        for i, (_, b) in enumerate(o.ask, 1):
            wide = max(b[2] - b[0], b[3] - b[1], 2 * made.size)
            mid = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            ring = [mid[0] - wide, mid[1] - wide, mid[0] + wide, mid[1] + wide]
            out["art"] += [
                {"kind": "line", "closed": True, "color": "#b36b00", "width": 1.8, "group": "ask",
                 "points": [(ring[0], ring[1]), (ring[2], ring[1]), (ring[2], ring[3]),
                            (ring[0], ring[3])]},
                {"kind": "text", "text": str(i), "at": [ring[2], ring[3]], "px": 12, "bold": True,
                 "halo": True, "color": "#b36b00", "group": "ask"}]
    return out


def _safe(name: str, used: set[str]) -> str:
    """A name for the ZIP: no folders, none twice."""
    name = "".join(c for c in name.replace("\\", "/").rpartition("/")[2]
                   if c.isprintable() and c not in '<>:"|?*').strip(". ") or "drawing.dxf"
    stem, dot, end = name.rpartition(".")
    tried, n = name, 2
    while tried.lower() in used:
        tried, n = f"{stem} ({n}){dot}{end}", n + 1
    used.add(tried.lower())
    return tried


def _pack(s: Set, title: str, date: str) -> bytes:
    stream, used = io.BytesIO(), set()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("What changed.xlsx", _tables(s).file("xlsx", title))
        z.writestr("Marked changes/Base.pdf", compare.to_pdf(s.base.made, title or "Base", date))
        for o in s.others:
            if o.content:
                name = _safe(o.name, used)
                z.writestr(f"Updated drawings/{name}", o.content)
                z.writestr(f"Marked changes/{name.rpartition('.')[0]}.pdf",
                           compare.to_pdf(o.made, o.name, date))
        new = s.new
        if new and new.made:
            z.writestr("From the new plan/Working drawings.pdf", working.to_pdf(new.made))
            z.writestr("From the new plan/Working drawings.dxf",
                       working.to_dxf(new.made, new.scale))
            if new.details:
                first = new.details[0]
                first.pages = new.details[1:]
                try:
                    for kind in ("pdf", "dxf"):
                        z.writestr(f"From the new plan/Detail sheets.{kind}",
                                   first.file(kind, title, date))
                finally:
                    first.pages = []
            if new.amounts:
                z.writestr("From the new plan/Quantities.xlsx", boq.to_xlsx(new.amounts, title))
            try:
                model = convert.build_model(new.items, new.scale, 3.0, new.box)
                z.writestr("From the new plan/3D model for SketchUp.dae", model.dae)
            except DrawingError:
                pass
    return stream.getvalue()


def _files(uploads: list[UploadFile]) -> list[tuple[bytes, str]]:
    out = []
    for u in uploads:
        content = u.file.read(MAX_BYTES + 1)
        if len(content) > MAX_BYTES:
            raise HTTPException(413, "A file is larger than 50 MB.")
        out.append((content, u.filename or "drawing.dxf"))
    return out


@router.post("")
@router.post("/export")
def run(
    old: UploadFile = File(...), new: UploadFile = File(...),
    others: list[UploadFile] = File([]), sheet: int = Form(1, ge=1, le=20),
    kind: str = Form(""), title: str = Form("", max_length=80),
    date: str = Form("", max_length=20),
):
    if len(others) > MOST:
        raise HTTPException(422, f"Open {MOST} other drawings at most, then the next ones.")
    with _LOCK:
        try:
            made = _run(_files([old, new]), _files(others))
            if not kind:
                return _page(made, sheet)
            if kind != "zip":
                raise HTTPException(422, "This kind of file is not made here.")
            return Response(_pack(made, title.strip(), date.strip()), media_type="application/zip")
        except DrawingError as exc:
            raise HTTPException(422, str(exc)) from exc
