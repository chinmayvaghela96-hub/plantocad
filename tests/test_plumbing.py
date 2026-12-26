"""Pipes of a floor: the figures of SP 35:1987, and what must hold on every plan."""

import random
from pathlib import Path

import numpy as np
import pytest
import shapely
from fastapi.testclient import TestClient
from shapely.geometry import Point

from plan2cad.model import DrawingError
from plan2cad.server import app
from plan2cad.site import details, fitout, plumbing, rooms
from plan2cad.site.plumbing import DRAIN, STACKS, bore, branch, drain, flow, solve, stack

EXAMPLES = Path("plan2cad/static/examples")


def test_the_flows_of_the_handbook():
    assert flow(26) == pytest.approx(68, abs=0.7)  # D-1: 26 units, 68 litres a minute
    assert flow(104) == pytest.approx(165.4, rel=0.002)  # E-1: 104 units, 5.84 rates
    assert flow(3000) == pytest.approx(1635.1, rel=0.002)  # Table 32, last row
    assert flow(1) == pytest.approx(28.316) and flow(20) == flow(2)
    steps = [flow(u) for u in range(1, 3001)]
    assert steps == sorted(steps)
    with pytest.raises(DrawingError):
        flow(3001)


def test_sizes_at_the_edges_of_the_tables():
    assert (branch(3), branch(4), branch(20), branch(21)) == (40, 50, 75, 100)
    # Up to three storeys the total counts, above that also the units of one storey.
    assert stack(80, 3, 100) == 100 and stack(81, 3, 100) == 125
    assert stack(90, 5, 100) == 100 and stack(91, 5, 100) == 125  # 90 from one storey
    assert stack(60, 9, 100) == 125  # 540 in all, more than 500
    assert drain(180) == (100, 100) and drain(181) == (100, 50) and drain(217) == (150, 100)
    # 0.785 litres a second fill a pipe of 22.4 mm at 2 m/s.
    assert bore(47.1) == 25 and bore(18) == 15
    for bad in (lambda: stack(2000, 9, 100), lambda: drain(1e6), lambda: bore(1e6)):
        with pytest.raises(DrawingError):
            bad()


def holds(plan, floors):
    wets, stacks, open_ = solve(plan, floors)
    inside = [r.shape.buffer(-0.02) for r in plan.rooms if r.kind != "shaft"]
    for s in stacks:
        assert not any(r.contains(s.at) for r in inside), "a stack stands in a room"
        assert s.soil + s.waste == sum(DRAIN[f.kind] for w in s.rooms for f in w.fits)
        limit = next(x for x in STACKS if x[0] == (s.soil_size or s.waste_size))
        assert (s.soil or s.waste) * floors <= limit[2 if floors <= 3 else 3]
    for w in wets:
        assert (w.stack is None) == (w.room.name in open_ and not w.pipes)
        if w.stack is None:
            continue
        for p in w.pipes:
            if p.kind == "water":
                continue
            start, end = Point(p.path.coords[0]), Point(p.path.coords[-1])
            fit = next((f for f in w.fits if plumbing.NAMES[f.kind] == p.what), None)
            assert (fit.shape if fit else w.room.shape).buffer(0.01).contains(start)
            goal = w.trap if p.what == "Wash basin" else w.stack.at
            assert end.distance(goal) < 1e-6
            down = {"soil": w.stack.soil_size, "waste": w.stack.waste_size}[p.kind]
            assert p.size <= down, "a pipe gets thinner on its way down"
        water = [p.path for p in w.pipes if p.kind == "water"]
        for f in w.fits:  # every fitting has water at its back
            back = Point(plumbing._middle(w.room, f)[0])
            assert water and shapely.union_all(water).distance(back) < 0.05
    return wets, stacks, open_


@pytest.mark.parametrize("name", ["flat.pdf", "house.pdf"])
def test_the_examples(name):
    plan = rooms.read((EXAMPLES / name).read_bytes(), name)
    wets, stacks, open_ = holds(plan, 5)
    assert wets and stacks and not open_
    if name == "flat.pdf":  # one toilet lies behind the other
        assert [w.through.name for w in wets if w.through] == ["Toilet 2"]
        assert next(s for s in stacks if len(s.rooms) == 2).waste == 6


def test_rooms_of_many_sizes():
    rng = random.Random(11)
    for n in range(24):
        kind = ("toilet", "kitchen")[n % 2]
        plan = rooms.typed(kind, round(rng.uniform(1.3, 4), 2), round(rng.uniform(1.6, 4.5), 2))
        holds(plan, rng.randint(1, 14))


def test_a_deep_pipe_is_told():
    plan = rooms.typed("toilet", 2.0, 2.6)
    flat = plumbing.sheet(plan, details.compose, details.Pane, 1, 0.05)
    assert any(c["ok"] is False and "deeper floor" in c["text"] for c in flat.checks)
    fine = plumbing.sheet(plan, details.compose, details.Pane, 1, 0.3)
    assert not any(c["ok"] is False for c in fine.checks)


def test_on_the_page():
    client = TestClient(app)
    with open(EXAMPLES / "flat.pdf", "rb") as f:
        content = f.read()
    form = {"floors": 5, "sheet": 1}
    first = client.post("/api/details", files={"file": ("flat.pdf", content)}, data=form).json()
    n = first["sheets"].index("Water and drainage layout") + 1
    page = client.post("/api/details", files={"file": ("flat.pdf", content)},
                       data=form | {"sheet": n}).json()
    table = next(t for t in page["tables"] if t["title"] == "Stacks, 5 floors")
    assert [r[0] for r in table["rows"]] == ["S1", "S2"]
    assert client.post("/api/details", data={"floors": 0}).status_code == 422


@pytest.mark.parametrize("turn", [0, 17, 45, 133])
def test_drawn_fittings_are_measured_along_their_wall(turn):
    """The same toilet, turned: the plan shows a closet and a basin at the same wall."""
    outline = shapely.box(0, 0, 2.4, 1.6)
    marks = [shapely.box(0.3, 0.02, 0.69, 0.7), shapely.box(1.3, 0.02, 1.8, 0.44)]
    middle = (0, 0)
    room = rooms.Room("Toilet", "toilet", shapely.affinity.rotate(outline, turn, origin=middle))
    room.lines = [shapely.affinity.rotate(m.exterior, turn, origin=middle) for m in marks]
    found = {f.kind: f for f in fitout.drawn(room)}
    assert set(found) == {"wc", "basin"}
    assert found["wc"].b - found["wc"].a == pytest.approx(0.39, abs=0.002)
    assert found["basin"].b - found["basin"].a == pytest.approx(0.5, abs=0.002)
    for fit, mark in zip((found["wc"], found["basin"]), marks):
        same = shapely.affinity.rotate(mark, turn, origin=middle)
        assert fit.shape.symmetric_difference(same).area < 0.003


def test_the_quick_test_for_overlap_says_what_cutting_says():
    rng = random.Random(4)

    def some(count, turns):
        return np.array([shapely.affinity.rotate(shapely.box(x, y, x + rng.uniform(0.3, 1.2),
                                                             y + rng.uniform(0.3, 1.2)), t)
                         for x, y, t in ((rng.uniform(0, 3), rng.uniform(0, 3), rng.choice(turns))
                                         for _ in range(count))])
    for turns in ([0], [0, 90], [0.01, 0], [38, 128], [0, 11, 45]):
        a, b = some(70, turns), some(70, turns)
        cut = shapely.area(shapely.intersection(a[:, None], b[None])) < 1e-4
        assert (fitout._clear(a[:, None], b[None]) == cut).all()
