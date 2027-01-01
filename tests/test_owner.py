"""Which stretch a size belongs to, told from all that is drawn around it."""

import numpy as np
import pytest

from plan2cad.model import DIMS, Item
from plan2cad.site import audit, owner

MM = 25.4 / 72 * 50  # one unit of paper on a sheet drawn 1:50


def drawing(sizes, way="tick", step=420.0):
    """Every size on its own line in the middle, drawn the way one office does: ticks with
    extension lines and the number above, or open or filled arrows with the number in the line."""
    items, given = [], []

    def line(*pts, **more):
        items.append(Item(len(items) + 1, "poly", [tuple(map(float, p)) for p in pts],
                          layer=DIMS, **more))

    for k, (mm, text) in enumerate(sizes):
        y, x0 = 60.0 * k, step * (k % 3)
        x1, mid = x0 + mm / MM, x0 + mm / MM / 2
        if way == "tick":
            line((x0 - 4, y), (x1 + 4, y))
            for x in (x0, x1):
                line((x - 2.5, y - 2.5), (x + 2.5, y + 2.5))
                line((x, y - 14), (x, y + 3))
            at = y + 2.0
        else:
            line((x0, y), (mid - 13, y))
            line((mid + 13, y), (x1, y))
            for x, d in ((x0, 1), (x1, -1)):
                tip = [(x + d * 6, y + 1.2), (x, y), (x + d * 6, y - 1.2)]
                line(*tip, filled=way == "full", closed=way == "full")
            at = y - 3.5
        items.append(Item(len(items) + 1, "text", [(mid - 9, at)], text=text, h=7, w=18,
                          layer=DIMS))
        given.append((items[-1].id, float(text) * 1000))
    return items, given


SIZES = [(2400 + 130 * k, f"{2.4 + 0.13 * k:.2f}") for k in range(18)]


@pytest.mark.parametrize("way", ["tick", "full", "open"])
def test_right_sizes_fit_and_wrong_ones_do_not(way):
    wrong = [(3500, "3.60"), (2900, "2.60"), (4100, "4.04")]
    items, given = drawing([*SIZES, *wrong], way)
    seen = owner.judge(items, given, MM)
    for number, _ in given[:-3]:
        assert seen[number].fits > 0.9
    for (number, _), (mm, _) in zip(given[-3:], wrong):
        v = seen[number]
        assert v.fits < 0.05 and v.other > 0.9 and v.size == pytest.approx(mm, abs=12)
        assert np.ptp([p[0] for p in v.line]) * MM == pytest.approx(mm, abs=12)


def test_a_number_never_speaks_for_itself():
    """What is written changes nothing about which stretch is the likely one."""
    items, given = drawing([*SIZES, (3500, "3.50")])
    right = owner.judge(items, given, MM)[given[-1][0]]
    wrong = owner.judge(items, [*given[:-1], (given[-1][0], 3650.0)], MM)[given[-1][0]]
    assert right.fits > 0.9 and wrong.other == pytest.approx(right.fits, abs=0.08)


def test_the_chances_are_shares():
    items, given = drawing(SIZES)
    numbers = owner.gather(items, given, MM)
    for x in owner.features(numbers, MM):
        p = owner.chances(x)
        assert p.min() >= 0 and p.sum() == pytest.approx(1) and len(p) == len(x) + 1
        assert np.isfinite(x).all()


def sheet(items, given, good):
    dims = [{"id": n, "text": next(i.text for i in items if i.id == n), "written": value,
             "ok": ok, "measured": value, "off": 0.0, "middle": [0.0, value],
             "line": [(0.0, 0.0), (value / MM, 0.0)]} for (n, value), ok in zip(given, good)]
    return audit.Sheet("sheet", items, {"dimensions": dims, "units": "m"},
                       lambda p: np.array(p, float) * MM / 1000, MM / 1000, None, [], []), dims


def test_a_wrong_size_that_seemed_to_fit_is_found():
    items, given = drawing([*SIZES, (3500, "3.60")])
    s, dims = sheet(items, given, [True] * 19)  # a line beside was as long as it says
    told, doubt = audit._by_habit(s, dims, False)
    assert given[-1][0] in told and not doubt
    assert not dims[-1]["ok"] and dims[-1]["measured"] == pytest.approx(3500, abs=12)
    assert all(d["ok"] for d in dims[:-1])


def test_a_size_far_from_every_length_is_not_lost():
    items, given = drawing([*SIZES, (3500, "9.40")])
    s, dims = sheet(items, given[:-1], [True] * 18)
    audit._by_habit(s, dims, False)
    assert dims[-1]["text"] == "9.40" and not dims[-1]["ok"]
    assert dims[-1]["measured"] == pytest.approx(3500, abs=12)


def test_a_detail_at_another_scale_is_no_mistake():
    items, given = drawing([*SIZES, (3000, "9.00"), (3300, "9.90")])  # drawn three times smaller
    s, dims = sheet(items, given[:-2], [True] * 18)
    audit._by_habit(s, dims, False)
    assert len(dims) == 18


def test_a_stretch_as_long_as_written_is_never_called_wrong_for_sure(monkeypatch):
    """On paper a wrong size is rare. A stretch beside that fits exactly is hardly an accident, so
    the size is only worth a look."""
    items, given = drawing([*SIZES, (3500, "3.60")])
    real = owner.judge

    def judge(*a, **k):
        out = real(*a, **k)
        v = out[given[-1][0]]
        v.fits, v.other, v.own = 0.01, 0.95, 3601.0
        return out

    monkeypatch.setattr(owner, "judge", judge)
    s, dims = sheet(items, given, [True] * 19)
    told, doubt = audit._by_habit(s, dims, False)
    assert dims[-1]["ok"] and doubt == [dims[-1]]


def far_detail(scale):
    """A plan whose sizes fit, and far away from it a small detail of three sizes."""
    items, given = drawing(SIZES)
    more, sizes = drawing([(900 * scale, "0.90"), (1200 * scale, "1.20"), (1500 * scale, "1.50")])
    for i in more:
        i.id += 1000
        i.pts = [(x + 2000, y) for x, y in i.pts]
    dims = [{"id": n, "text": str(v / 1000), "written": v, "ok": True,
             "line": [(420.0 * (k % 3) + x, 60.0 * k) for x in (0, 40)]}
            for k, (n, v) in enumerate(given)]
    dims += [{"id": n + 1000, "text": str(v / 1000), "written": v, "ok": scale == 1,
              "line": [(2000.0 + 420 * k + x, 60.0 * k) for x in (0, 40)]}
             for k, (n, v) in enumerate(sizes)]
    items.append(Item(4999, "poly", [(-90, -400), (3200, -400), (3200, 1900), (-90, 1900)],
                      closed=True))  # the frame of the sheet goes round both
    # Every drawing has an outline that holds its parts together, and lines through it.
    for n, (x0, x1, y1) in enumerate([(-10, 1200, 1060), (1990, 3000, 130)]):
        items.append(Item(5000 + n, "poly", [(x0, -10), (x1, -10), (x1, y1), (x0, y1)],
                          closed=True, layer=DIMS))
        for k in range(int(y1 // 20)):
            items.append(Item(5100 + 100 * n + k, "poly", [(x0, 20.0 * k), (x1, 20.0 * k)],
                              layer=DIMS))
    return audit.Sheet("sheet", [*items, *more], {"dimensions": dims, "units": "m"},
                       lambda p: np.array(p, float) * MM / 1000, MM / 1000, None, [], []), dims


def test_a_detail_apart_is_known_by_its_own_sizes():
    s, dims = far_detail(1.5)
    parts = audit._parts(s, dims)
    plan, detail = parts[dims[0]["id"]], parts[dims[-1]["id"]]
    assert plan[0] != detail[0] and plan[1] == 1.0 and detail[1] == 0.0
    s, dims = far_detail(1)
    assert audit._parts(s, dims)[dims[-1]["id"]][1] == 1.0


def test_two_centimetres_are_no_mistake():
    items, given = drawing([*SIZES, (3517, "3.50")])
    s, dims = sheet(items, given, [True] * 19)
    audit._by_habit(s, dims, False)
    assert dims[-1]["ok"]


def test_a_sheet_with_few_sizes_says_nothing():
    items, given = drawing([*SIZES[:8], (3500, "3.60")])
    s, dims = sheet(items, given, [True] * 9)
    assert audit._by_habit(s, dims, False) == (set(), [])


def test_nothing_to_judge():
    assert owner.judge([], [], MM) == {}
    items, _ = drawing(SIZES[:1])
    assert owner.judge([i for i in items if i.kind == "text"], [(items[-1].id, 2400.0)], MM) == {}
