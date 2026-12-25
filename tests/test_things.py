"""Words, lines and sizes changed on their own, with the same undo as walls."""

import io
import json

import ezdxf
import pytest

from plan2cad import scale
from plan2cad.edit import things
from plan2cad.edit.change import Refused
from plan2cad.model import DIMS, Item, item_from_dict
from tests.test_redraw import client, opened, plan  # noqa: F401


def here():
    items, m = opened()
    return {i.id: i for i in items}, m


def of(items, text):
    return next(i for i in items.values() if i.text == text)


def test_a_word_is_written_anew():
    items, m = here()
    old = next(i for i in items.values() if i.kind == "text")
    page = things.apply(items, [{"op": "write", "item": old.id, "text": "  STUDY   ROOM "}], m)
    (new,) = page.new.values()
    assert page.gone == [old.id] and new.text == "STUDY ROOM" and new.made
    assert new.pts == old.pts and new.h == old.h and old.id in items


def test_a_new_size_fits_and_is_read_again():
    items, m = here()
    for a, b, want in (((0, 0), (8.4, 0), 8400), ((8.4, 4.4), (8.4, 0), 4400)):
        page = things.apply(items, [{"op": "size", "a": a, "b": b, "off": -1.2}], m)
        fresh = list(page.new.values())
        text = next(i for i in fresh if i.kind == "text")
        assert abs((scale.parse_length(text.text) or 0) - want) < 1
        every = [*items.values(), *fresh]
        match = [d for d in scale.match_dimensions(every) if d.text.id == text.id]
        found, _ = scale.check_dimensions(match, 1000 / m.per)
        assert found and found[0]["ok"], found


def test_lines_go_and_move_and_join():
    items, m = here()
    line = next(i for i in items.values() if i.layer == DIMS and i.kind == "poly")
    page = things.apply(items, [{"op": "carry", "items": [line.id], "by": [0.5, 0]}], m)
    (new,) = page.new.values()
    assert new.pts[0][0] - line.pts[0][0] == pytest.approx(0.5 * m.per)
    page = things.apply(items, [{"op": "join", "item": line.id, "end": 0, "to": [1, 2]}], m)
    (new,) = page.new.values()
    assert new.pts[0] == pytest.approx(m.to_drawing((1, 2))) and new.pts[1:] == line.pts[1:]
    page = things.apply(items, [{"op": "erase", "items": [line.id]}], m)
    assert page.gone == [line.id] and not page.new


@pytest.mark.parametrize("change", [
    {"op": "write", "item": 1, "text": "A"}, {"op": "write", "item": 99999, "text": "A"},
    {"op": "erase", "items": []}, {"op": "erase", "items": ["x"]}, {"op": "label", "text": ""},
    {"op": "size", "a": [0, 0], "b": [0, 0]}, {"op": "size", "a": [0, 0]}, {"op": "what"},
    {"op": "label", "text": "x" * 300, "at": [0, 0]}, {"op": "join", "item": 1, "end": 5},
    {"op": "carry", "items": [1], "by": [float("nan"), 0]}])
def test_what_makes_no_sense_is_refused(change):
    items, m = here()
    with pytest.raises(Refused):
        things.apply(items, [change], m)


def test_walls_and_words_in_one_step_and_back(plan):  # noqa: F811
    data, state = plan
    items = {i["id"]: i for i in data["items"]}
    word = next(i for i in data["items"] if i["kind"] == "text" and "ROOM" in i["text"])
    wall = max((e for e in state["model"]["elements"] if e["kind"] == "wall"),
               key=lambda e: e["a"][0] + e["b"][0])
    asked = [{"op": "write", "item": word["id"], "text": "STUDY"},
             {"op": "thick", "id": wall["id"], "thick": 0.3}]
    form = {"token": state["token"], "version": 0, "change": json.dumps(asked)}
    seen = client.post("/api/edit/try", data=form).json()
    assert [i["text"] for i in seen["things"]["set"]] == ["STUDY"]
    got = client.post("/api/edit/apply", data=form | {"force": "true"}).json()
    assert got["ok"] and any(i["text"] == "STUDY" for i in got["drawn"]["set"])
    now = {n: i for n, i in items.items() if n not in got["drawn"]["gone"]}
    now |= {i["id"]: i for i in got["drawn"]["set"]}
    back = got["undo"]["items"]
    for n in back["gone"]:
        del now[n]
    now |= {i["id"]: i for i in back["set"]}
    assert {n: item_from_dict(i) for n, i in now.items()} == {
        n: item_from_dict(i) for n, i in items.items()}


def test_a_new_word_reaches_the_cad_file():
    from plan2cad import convert

    items, m = here()
    page = things.apply(items, [{"op": "label", "text": "STORE", "at": [2, 2]}], m)
    out = convert.build_dxf([*items.values(), *page.new.values()], 1000 / m.per)
    doc = ezdxf.read(io.StringIO(out.decode("utf-8") if isinstance(out, bytes) else out))
    assert any(e.dxf.text == "STORE" for e in doc.modelspace().query("TEXT"))
    assert isinstance(next(iter(page.new.values())), Item)
