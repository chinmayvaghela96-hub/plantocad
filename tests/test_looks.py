"""The checks that need the plan as a model, and the fixes they offer."""

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from plan2cad import convert, server
from plan2cad.edit import change, lines, things
from plan2cad.edit.reread import reread
from plan2cad.model import DIMS, WALL, WINDOW, Item, item_from_dict
from plan2cad.site import audit, looks, spans
from tests.plans import flat, house, to_pdf

UNIT = 100 * 25.4 / 72  # mm of one point at 1:100


@pytest.fixture(scope="module")
def read():
    return convert.read(to_pdf(house(7000))[0], "p.pdf")


def drawn(found, items):
    """The same plan with other lines, checked like a new file."""
    return audit.look({**found, "items": [replace(i, made=False).to_dict() for i in items]})


def items_of(found):
    return [item_from_dict(i) for i in found["items"]]


def edited(sheet, items, ops):
    if ops[0]["op"] in things.KINDS:
        page = things.apply({i.id: i for i in items}, ops, sheet.model)
        gone, new = page.gone, list(page.new.values())
    else:
        edit = change.apply(sheet.model, ops)
        page = lines.redraw(items, sheet.model, edit.model, edit.before, edit.after)
        gone, new = page.gone, page.items
    return [i for i in items if i.id not in set(gone)] + list(new)


def test_the_read_plan_is_left_as_it_was(read):
    before = [dict(d) for d in read["dimensions"]]
    audit.look(read)
    assert read["dimensions"] == before


def test_a_file_read_twice_gives_the_same_and_no_shared_parts():
    content = to_pdf(house(7002))[0]
    one = convert.read(content, "p.pdf")
    count = len(one["items"])
    one["items"].clear()
    one["areas"][0]["name"] = "changed"
    two = convert.read(content, "other name.pdf")
    assert len(two["items"]) == count and two["areas"][0]["name"] != "changed"


# --- sizes: which line a number belongs to ----------------------------------------------------- #


def arrow(x, y, way, n):
    return Item(n, "poly", [(x, y), (x - way * 6, y + 1), (x - way * 6, y - 1)],
                closed=True, filled=True, layer=DIMS)


def chain(sizes, y=0.0, n=1, step=260.0, outside=None):
    """Numbers in the middle of their own line with arrows at both ends."""
    items, dims = [], []
    for k, (mm, text) in enumerate(sizes):
        x0, x1 = k * step, k * step + mm / UNIT
        mid = (x0 + x1) / 2
        items += [Item(n, "poly", [(x0, y), (mid - 12, y)], layer=DIMS),
                  Item(n + 1, "poly", [(mid + 12, y), (x1, y)], layer=DIMS),
                  arrow(x0, y, -1, n + 2), arrow(x1, y, 1, n + 3),
                  Item(n + 4, "text", [(mid - 9, y - 3.5)], text=text, h=7, w=18,
                       layer=DIMS)]
        if outside == k:
            items.append(arrow(x1 - 14, y, 1, n + 5))
            items[-1].pts = [(x1 - 14, y), (x1 - 20, y + 1), (x1 - 20, y - 1)]
        dims.append({"id": n + 4, "text": text, "written": float(text) * 1000,
                     "ok": abs(float(text) * 1000 - mm) < 12})
        n += 10
    return items, dims


SIZES = [(3000 + 130 * k, f"{3 + 0.13 * k:.2f}") for k in range(12)]


def test_the_own_stretch_is_found_without_the_number():
    items, dims = chain([*SIZES, (4100, "3.90")])
    found = {s.text.text: s for s in spans.find(items, dims, UNIT)}
    assert len(found) == 13
    assert found["3.90"].size * UNIT == pytest.approx(4100, abs=2)
    assert found["3.90"].sure and not found["3.90"].other


def test_a_wrong_number_that_fits_a_line_beside_is_still_seen():
    items, dims = chain([*SIZES, (4100, "3.90")])
    x = 12 * 260 + 4100 / UNIT / 2
    # A wall line without marks, as long as the wrong number says.
    items.append(Item(999, "poly", [(x - 1950 / UNIT, 9), (x + 1950 / UNIT, 9)], layer=WALL))
    dims[-1]["ok"] = True
    s = [p for p in spans.find(items, dims, UNIT) if p.text.text == "3.90"]
    assert s and s[0].size * UNIT == pytest.approx(4100, abs=2) and not s[0].other


def test_a_small_size_squeezed_in_beside_is_no_mistake():
    items, dims = chain([*SIZES, (4100, "3.61")], outside=12)
    assert "3.61" not in {s.text.text for s in spans.find(items, dims, UNIT)}


def test_too_few_numbers_show_no_way():
    items, dims = chain(SIZES[:5])
    assert spans.find(items, dims, UNIT) == []


def test_arrows_that_touch_are_two():
    # Tip to the left at 0, and a second one to the right that starts in it.

    tips = spans._tips(np.array([(0, 0), (1, .2), (1, .05), (1.8, .2), (1.8, -.2), (1, -.05),
                                 (1, -.2)], float))
    assert sorted(w for _, w in tips) == [-1, -1]
    assert min(t for t, _ in tips) == pytest.approx(0, abs=0.01)


# --- walls ------------------------------------------------------------------------------------- #


def rows(gap):
    """Two walls that meet a third one, the second ``gap`` too short."""
    def line(n, *pts):
        return Item(n, "poly", [(x * 1000.0, y * 1000.0) for x, y in pts], layer=WALL)
    end = 2 - gap
    items = [line(1, (0, 2), (5, 2)), line(2, (0, 2.2), (5, 2.2)), line(3, (1, 0), (1, 2)),
             line(4, (1.1, 0), (1.1, 2)), line(5, (3, 0), (3, end)), line(6, (3.1, 0), (3.1, end)),
             line(7, (3, end), (3.1, end)), line(8, (0, 2), (0, 2.2)), line(9, (5, 2), (5, 2.2))]
    return SimpleNamespace(items=items, at=lambda p: (p[0] / 1000, p[1] / 1000))


@pytest.mark.parametrize("gap", [0.02, 0.05, 0.12, 0.3])
def test_the_free_end_of_a_wall(gap):
    (e,) = looks.short_ends(rows(gap))
    assert e.gap == pytest.approx(gap) and set(e.items) == {5, 6, 7}


def test_an_opening_is_no_short_wall():
    s = rows(0.3)
    s.items.append(Item(20, "poly", [(3000.0, 1850.0), (3100.0, 1850.0)], layer=WINDOW))
    assert looks.short_ends(s) == [] and looks.short_ends(rows(0.9)) == []


def test_a_wall_that_stops_short_is_found_and_made_longer(read):
    items, clean = items_of(read), audit.look(read)
    assert not [f for f in clean.findings if "short of the next" in f.text]
    seen = 0
    for w in clean.model.of("wall"):
        if w.long < 1:
            continue
        ops = [{"op": "end", "id": w.id, "end": "a", "to": (np.array(w.a) + w.way * 0.2).tolist()}]
        short = edited(clean, items, ops)
        s = drawn(read, short)
        hit = [f for f in s.findings if "short of the next" in f.text]
        if not hit:  # it still lies in another wall
            continue
        assert len(hit) == 1 and hit[0].ops[0]["op"] == "stretch"
        after = drawn(read, edited(s, short, hit[0].ops))
        assert not [f for f in after.findings if "short of the next" in f.text]
        seen += 1
    assert seen >= 2


def test_a_stretch_needs_a_clear_place(read):
    s, items = audit.look(read), items_of(read)
    wall = next(i for i in items if i.layer == WALL and i.kind == "poly")
    with pytest.raises(change.Refused):
        edited(s, items, [{"op": "stretch", "items": [wall.id], "near": [], "by": [0.1, 0]}])


# --- doors ------------------------------------------------------------------------------------- #


def test_a_room_without_a_door_gets_one_from_the_passage(read):
    s, items = audit.look(read), items_of(read)
    for d in [e for e in s.model.elements.values() if e.kind == "door"]:
        try:
            now = edited(s, items, [{"op": "delete", "id": d.id}])
        except change.Refused:
            continue
        t = drawn(read, now)
        shut = [f for f in t.findings if "has no door" in f.text and f.ops]
        if shut:
            assert shut[0].ops[0]["op"] == "add_opening" and "door" in shut[0].fix
            last = drawn(read, edited(t, now, shut[0].ops))
            assert not [f for f in last.findings if f.text == shut[0].text]
            return
    raise AssertionError("no room lost its door")


def test_a_wrong_size_can_be_written_right(read):
    items = items_of(read)
    old = next(d for d in read["dimensions"] if d["ok"] and d["text"].isdigit()
               and 2000 < d["written"] < 5000)
    wrong = [replace(i, text=str(int(old["written"]) + 100)) if i.id == old["id"] else i
             for i in items]
    from plan2cad import scale
    found = {**read, "dimensions": scale.check_dimensions(
        scale.match_dimensions(wrong, 1), read["scale"]["mm_per_unit"])[0]}
    s = drawn(found, wrong)
    (f,) = [f for f in s.findings if f.kind == "size" and f.ops]
    assert f.ops == [{"op": "write", "item": old["id"], "text": old["text"]}]


# --- the check inside the editor ------------------------------------------------------------- #


client = TestClient(server.app)
ABOUT = json.dumps({"units": "mm", "type": "pdf", "proven": True})


def begun(read, items):
    data = {"items": [i.to_dict() for i in items], "mm_per_unit": read["scale"]["mm_per_unit"]}
    r = client.post("/api/edit/start", files={"drawing": ("d.json", json.dumps(data))})
    assert r.status_code == 200, r.text
    return r.json()


def checked(state, version=0, about=ABOUT, **more):
    return client.post("/api/edit/audit", data={"token": state["token"], "version": version,
                                                "about": about, **more})


def test_the_check_in_the_editor_finds_and_its_fix_works(read):
    items = items_of(read)
    old = next(d for d in read["dimensions"] if d["ok"] and d["text"].isdigit()
               and 2000 < d["written"] < 5000)
    name = next(i for i in items if i.text.upper() == "KITCHEN")
    wrong = [replace(i, text=str(int(old["written"]) + 100)) if i.id == old["id"] else
             replace(i, text="KITCHAN") if i.id == name.id else i for i in items]
    state, version = begun(read, wrong), 0
    found = checked(state).json()["findings"]
    assert {f["level"] for f in found} >= {"high", "low"} and all(f["at"] for f in found)
    for _ in range(8):
        now = checked(state, version).json()
        todo = [f for f in now["findings"] if f["ops"]]
        if not todo:
            break
        r = client.post("/api/edit/apply", data={"token": state["token"], "version": version,
                                                 "change": json.dumps(todo[0]["ops"])}).json()
        assert r["ok"], r
        version = r["version"]
    assert now["findings"] == [] and version >= 2 and len(now["passed"]) > 3


def test_the_check_with_building_rules(read):
    state = begun(read, items_of(read))
    without = checked(state).json()
    r = checked(state, place="auda", use="house", tall=3)
    assert r.status_code == 200
    kinds = {f["kind"] for f in r.json()["findings"]}
    assert kinds <= {"Building rules"} and not without["findings"]
    assert any("rules of" in p for p in r.json()["passed"])


def test_the_check_refuses_what_it_does_not_know(read):
    state = begun(read, items_of(read))
    assert checked(state, place="atlantis").status_code == 422
    assert checked(state, place="own").status_code == 422
    assert checked(state, about="{}").status_code == 422
    assert checked(state, about='{"units":"mm","type":"pdf","proven":true,"box":[1]}'
                   ).status_code == 422
    assert checked(state, version=3).status_code == 409
    assert checked({"token": "gone"}).status_code == 410


def test_the_tool_page_takes_building_rules():
    content = to_pdf(flat(wrong=True))[0]
    names = client.get("/api/audit/choices").json()["place"]
    assert names[0][0] == "none" and len(names) > 3

    def ask(**more):
        return client.post("/api/audit", files={"file": ("p.pdf", content)}, data=more)
    plain, ruled = ask(place="none"), ask(place="auda", use="house")
    assert plain.status_code == ruled.status_code == 200
    assert "Building rules" in ruled.text and "Building rules" not in plain.text
    assert ask(place="nowhere").status_code == 422


def test_a_closed_corner_closes_the_room_and_undo_is_exact():
    """The walls are read again where a single line of them was changed, and only there."""
    content = (Path(__file__).parent.parent / "plan2cad/static/examples/flat-mistakes.pdf"
               ).read_bytes()
    found = convert.read(content, "p.pdf")
    items = items_of(found)
    state = begun(found, items)
    listed = checked(state).json()["findings"]
    assert any("no closed room" in f["text"] for f in listed)
    (corner,) = [f for f in listed if "corner is open" in f["text"]]
    change_ = json.dumps(corner["ops"])
    tried = client.post("/api/edit/try", data={"token": state["token"], "version": 0,
                                               "change": change_}).json()
    got = client.post("/api/edit/apply", data={"token": state["token"], "version": 0,
                                               "change": change_}).json()
    assert got["ok"] and tried["step"] == got["step"]
    before = {e["id"]: e for e in state["model"]["elements"]}
    touched = {e["id"] for e in got["step"]["set"]} | set(got["step"]["gone"])
    assert touched and len(touched) < len(before) / 2
    listed = checked(state, 1).json()["findings"]
    assert not any("no closed room" in f["text"] or "corner" in f["text"] for f in listed)
    rooms = client.post("/api/edit/look", data={"token": state["token"], "version": 1}).json()
    assert any("LIVING ROOM" in r["names"] for r in rooms["rooms"])
    back = client.post("/api/edit/restore", data={"token": state["token"], "version": 1,
                                                  "step": json.dumps(got["undo"])})
    assert back.status_code == 200
    from plan2cad.edit import api
    plan = api._OPEN[state["token"]]
    assert {i: e.to_dict() for i, e in plan.model.elements.items()} == before
    assert {i.id: i for i in items} == plan.items


def test_a_line_of_no_wall_reads_nothing_again(read):
    s, items = audit.look(read), items_of(read)
    word = next(i for i in items if i.kind == "text")
    assert reread(s.model, items, [word]) is s.model


def test_locks_and_names_far_away_stay(read):
    s, items = audit.look(read), items_of(read)
    far = max(s.model.of("wall"), key=lambda w: w.b[0] + w.b[1])
    s.model.elements[far.id] = replace(far, locked=True)
    line = min((i for i in items if i.layer == WALL and i.kind == "poly" and len(i.pts) == 2),
               key=lambda i: sum(map(sum, i.pts)))
    new = replace(line, id=9999, pts=[line.pts[0], tuple(np.add(line.pts[0], np.subtract(
        line.pts[1], line.pts[0]) * 0.8))])
    m = reread(s.model, [*(i for i in items if i.id != line.id), new], [line, new])
    assert m.elements[far.id].locked and set(m.elements) & set(s.model.elements)
    assert all(m.elements[i] == e for i, e in s.model.elements.items()
               if i in m.elements and m.elements[i].state == "read")
