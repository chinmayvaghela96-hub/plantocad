"""Concrete frames against a published design, a second way of reckoning, and the codes' rules."""

import math
from pathlib import Path

import numpy as np
import pytest
import shapely
from fastapi.testclient import TestClient
from shapely.geometry import box

from plan2cad.server import app
from plan2cad.site import rooms
from plan2cad.structure import concrete as rc
from plan2cad.structure import design, frame, layout, sheet

EXAMPLES = Path(rooms.__file__).parents[1] / "static" / "examples"
client = TestClient(app)


@pytest.fixture(scope="module")
def flat():
    return rooms.read((EXAMPLES / "flat.pdf").read_bytes(), "flat.pdf")


@pytest.fixture(scope="module")
def small():
    return design.design(design.grid((4, 4, 3.5), (4, 4.5)), design.Wish())


@pytest.fixture(scope="module")
def tall():
    return design.design(design.grid((5, 5, 5), (5, 5, 5)), design.Wish(floors=8, zone="IV"))


# -- IITK-GSDMA-EQ26: six storeys in Vadodara, designed by H. J. Shah and S. K. Jain -- #

def _book():
    a = 7.5
    joints = np.array([(c * a, r * a) for r in range(4) for c in range(4)], float)
    beams = [(r * 4 + c, r * 4 + c + 1, 0, c, r) for r in range(4) for c in range(3)]
    beams += [(r * 4 + c, r * 4 + c + 4, 1, c, r) for c in range(4) for r in range(3)]
    floors, parts = [], frame.PARTS
    for n, high in enumerate((1.1, 4.1, 5, 5, 5, 5, 5)):
        dead, live = [], []
        for _, _, axis, c, r in beams:
            edge = (r if axis == 0 else c) in (0, 3)
            wall = {0: (17.2, 3.5), 6: (4.9, 0)}.get(n, (21.6, 0))[0 if edge else 1]
            d, v = np.full(parts, (4.5 + wall) * a / parts), np.zeros(parts)
            if n:
                u, w, p, q = (6.9, 1.9, 61.1, 14.3) if n == 6 else (4.4, 5, 42.2, 37.5)
                near = [(c, k) for k in (r - 1, r)] if axis == 0 else [(k, r) for k in (c - 1, c)]
                for pc, pr in near:
                    if not (0 <= pc < 3 and 0 <= pr < 3):
                        continue
                    if ((pc + pr) % 2 == 0) == (axis == 0):  # floor beams lie along this one
                        d += u * a / parts
                        v += w * a / parts
                    else:  # or rest on its thirds
                        for k in (parts // 3, 2 * parts // 3):
                            d[k - 1:k + 1] += p / 2
                            v[k - 1:k + 1] += q / 2
            dead.append(d)
            live.append(v)
        size = 0.6 if n == 0 else 0.5
        inner = (27386 / 25000) ** 0.25 if n < 3 else 1  # M30 in the middle, by its stiffness
        cols = [frame.Column(k, *[size * (inner if k in (5, 6, 9, 10) else 1)] * 2)
                for k in range(16)]
        floors.append(frame.Floor(
            high, [frame.Beam(i, j, 0.3, 0.6) for i, j, *_ in beams], cols, joints,
            {"D": dead, "L": live}, {"D": np.full(16, size * size * 25 * high), "L": np.zeros(16)}))
    return floors


@pytest.fixture(scope="module")
def book():
    kept, frame.CRACKED = frame.CRACKED, (1.0, 1.0)  # as in the code of 2002
    try:
        f = frame.Frame(_book(), 25e6, np.full((7, 2), 11.25))
        push = np.array([0, 16, 62, 138, 244, 380, 480.0])
        whole = np.zeros((21, 2))
        whole[0::3] = push[:, None]
        whole[2::3] = push[:, None] * 1.125 * np.array([1, -1])
        return f.down("D"), f.down("L"), f.sideways(whole)
    finally:
        frame.CRACKED = kept


def test_published_building_under_its_own_weight(book):
    (beams, columns), (live, live_columns), _ = book
    # Table 7, beams B2001 and B2002. kN.
    assert beams[1][0, 0, [0, 3]] == pytest.approx([109.04, 119.71], rel=0.005)
    assert beams[1][0, 1, 0] == pytest.approx(140.07, rel=0.001)
    assert live[1][0, 0, [0, 3]] == pytest.approx([17.19, 20.31], rel=0.005)
    assert live[1][0, 1, 0] == pytest.approx(37.5, rel=0.001)
    # Table 6, kN m.
    assert beams[1][0, 0, [1, 4]] == pytest.approx([117.95, -157.95], rel=0.02)
    assert beams[1][0, 1, 1] == pytest.approx(188.96, rel=0.005)
    assert live[1][0, 0, [1, 4]] == pytest.approx([18.18, -29.85], rel=0.01)
    assert live[1][0, 1, 1] == pytest.approx(58.81, rel=0.005)
    # Column C202, tables 24 and 26: combinations 10 and 12 halved, and the first.
    assert columns[1][0, 1, 2] == pytest.approx((3155 + 3027) / 3, rel=0.02)
    assert live_columns[1][0, 1, 2] == pytest.approx(607, rel=0.005)
    assert columns[2][0, 1, 2] == pytest.approx((2643 + 2547) / 3, rel=0.005)


def test_published_building_in_an_earthquake(book):
    _, _, (_, beams, columns) = book
    # Tables 24 and 26: what +EX and -EX differ by, for both ways of turning. kN m.
    assert np.abs(columns[1][:, 1, 10]) == pytest.approx(
        [(242 + 279) / 3, (199 + 236) / 3], rel=0.015)
    assert np.abs(columns[2][:, 1, 4]) == pytest.approx(
        [(389 + 437) / 3, (321 + 368) / 3], rel=0.03)
    # The beams of its table 6 do not balance its own columns at C2, 413 against 449 kN m.
    # Here they do.
    for k in range(2):
        beam = beams[1][k, 0, 4] + beams[1][k, 1, 1]
        column = columns[1][k, 1, 10] + columns[2][k, 1, 4]
        assert abs(beam) == pytest.approx(abs(column), rel=0.01)
    assert np.abs(columns[1][0, :, 0].sum()) == pytest.approx(1320, rel=1e-6)


@pytest.mark.parametrize(("m", "d", "pull", "press"), [
    (477, 532, 2969, 1133), (253, 540, 1555, 0), (254, 532, 1596, 0), (241, 540, 1458, 0),
    (221, 540, 1312, 0), (130, 560, 706, 0), (165, 540, 940, 0), (258, 532, 1628, 0),
    (181, 540, 1053, 0), (497, 532, 3085, 1248), (249, 532, 1548, 0), (167, 540, 956, 0),
    (218, 540, 1296, 0), (202, 560, 1126, 0)])
def test_published_steel_of_beams(m, d, pull, press):
    got = rc.flexure(m * 1e6, 300, d, 25, 415, 0.1 * d)
    assert got[0] == pytest.approx(pull, rel=0.022)
    assert got[1] == pytest.approx(press, rel=0.01)


def test_published_strength_of_beams_and_share_of_the_weight():
    assert rc.holds(3437, 1884, 300, 532, 25, 415, 60) / 1e6 == pytest.approx(568, rel=0.01)
    assert rc.holds(1884, 3437, 300, 532, 25, 415, 60) / 1e6 == pytest.approx(321, rel=0.02)
    w = design.Wish(zone="III", soil="medium", importance=1.5, infill=False)
    assert design.period(30.2, 22.5, False) == pytest.approx(0.97, abs=0.01)
    assert design.share(0.97, w) == pytest.approx(0.0336, abs=1e-4)
    assert rc.squash(500, 500, 6968, 25, 415) / 1000 == pytest.approx(4902, rel=1e-3)


# -- columns by thin strips, written apart from the module -- #

def _strips(load, side, rows, fck=25, fy=415):
    def concrete(e):
        e = np.clip(e, 0, None)
        return np.where(e < 0.002, 0.446 * fck * (e / 0.001 - (e / 0.002) ** 2), 0.446 * fck)

    f = fy / 1.15
    at = [0, *(k * f / 2e5 + d for k, d in ((.8, 0), (.85, 1e-4), (.9, 3e-4), (.95, 7e-4),
                                           (.975, 1e-3), (1, 2e-3)))]
    give = [0, *(k * f for k in (.8, .85, .9, .95, .975, 1))]
    y = (np.arange(1000) + 0.5) * side / 1000
    out = []
    for deep in np.linspace(0.05 * side, 4 * side, 2500):
        if deep <= side:
            slope = 0.0035 / deep
        else:
            slope = 0.002 / (deep - 3 * side / 7)
        s = concrete(slope * (deep - y)) * side * side / 1000
        c, m = s.sum(), (s * (side / 2 - y)).sum()
        for z, a in rows:
            e = slope * (deep - z)
            q = (math.copysign(1, e) * np.interp(abs(e), at, give) - float(concrete(e))) * a
            c, m = c + q, m + q * (side / 2 - z)
        out.append((c, m))
    out = np.array(sorted(out))
    return np.interp(load, out[:, 0], out[:, 1])


@pytest.mark.parametrize("load", [1189e3, 1605e3, 2547e3, 3339e3, 4002e3])
def test_columns_by_a_second_way(load):
    cage = rc.Cage(500, 500, 5, 5, 25)
    assert float(rc.bends(load, 500, 500, cage.over_h, 25, 415)) == pytest.approx(
        _strips(load, 500, cage.over_h), rel=0.005)


@pytest.mark.parametrize(("steel", "long", "short", "whole"), [
    (2880, 194.4, 119.52, 2472), (3053, 205.2, 122.4, 2496)])
def test_example_of_the_handbook(steel, long, short, whole):
    """SP 16, page 105: 40 x 60 cm, 1600 kN, M15, steel on four sides, its two tries. Read off
    charts to half a step, 0.005 of 0.085."""
    def ring(deep, edge):
        return tuple((float(y), (6 if n in (0, 5) else 2) * steel / 20)
                     for n, y in enumerate(np.linspace(edge, deep - edge, 6)))
    assert float(rc.bends(1600e3, 400, 600, ring(600, 60), 15, 415)) / 1e6 == pytest.approx(
        long, rel=0.06)
    assert float(rc.bends(1600e3, 600, 400, ring(400, 60), 15, 415)) / 1e6 == pytest.approx(
        short, rel=0.06)
    # 39.6 of IS 456 itself gives 10.40 and 10.62 N/sq mm where the book read 10.3 and 10.4.
    assert rc.squash(400, 600, steel, 15, 415) / 1000 == pytest.approx(whole, rel=0.022)


# -- whole buildings -- #

@pytest.mark.parametrize("which", ["small", "tall"])
def test_what_must_balance(which, request):
    d = request.getfixturevalue(which)
    work = design._Work(d.layout, d.wish)
    work.beams, work.columns = [list(b) for b in d.beams], [
        [list(x) for x in own] for own in _bands(d)]
    work._forces()
    feet = work.cases_c[0]
    assert feet[0, :, 2].sum() == pytest.approx(d.dead, rel=1e-6)
    assert d.quake.base == pytest.approx(d.quake.static, rel=1e-6)
    w = d.wish
    total = (w.floors - 1) * w.high + w.high
    for axis, long in enumerate(np.ptp(d.layout.joints, axis=0)):
        part = max(design.share(design.period(total, long, True), w), design.LEAST[w.zone])
        assert d.quake.static[axis] == pytest.approx(part * d.quake.weight.sum(), rel=1e-6)
        assert d.quake.push[:, axis].sum() == pytest.approx(d.quake.base[axis], rel=1e-9)
        assert d.quake.mass[:3 * (w.floors + 1), axis].sum() > 0.9


def _bands(d):
    work = design._Work(d.layout, d.wish)
    return [[d.columns[work.bands.index(b)][c] for b in range(work.bands[-1] + 1)]
            for c in range(len(d.layout.columns))]


@pytest.mark.parametrize("which", ["small", "tall"])
def test_ductile_rules(which, request):
    d = request.getfixturevalue(which)
    w = d.wish
    assert d.drift.max() <= 0.004
    for n, row in enumerate(d.beam_steel):
        for r, s in enumerate(row):
            wide, deep = (1000 * v for v in d.beams[n][d.runs[r][0]])
            assert wide >= 200 and wide / deep > 0.3
            for b in (*s.top, *s.bottom):
                assert b.count >= 2 and b.dia >= 12
                least = 0.24 * math.sqrt(w.fck) / w.fy
                assert least <= b.area / (wide * (deep - b.inside)) * 1.0001 and \
                    b.area <= 0.025 * wide * deep
                row_of = math.ceil(b.count / b.layers)
                assert (row_of * b.dia + (row_of - 1) * 25) <= wide - 2 * 35 + 1e-6
            for i in (0, 2):  # half as much below as above, 6.2.3
                assert s.bottom[i].area >= 0.5 * s.top[i].area - 1e-6
            assert min(x.area for x in (*s.top, *s.bottom)) >= max(
                x.area for x in s.top) / 4 - 1e-6
            assert len({b.dia for b in s.top}) == len({b.dia for b in s.bottom}) == 1
            inner = deep - max(b.inside for b in (*s.top, *s.bottom))
            thin = min(b.dia for b in (*s.top, *s.bottom))
            assert s.close <= min(inner / 4, 8 * thin, 100) + 1e-6 and s.wide <= inner / 2 + 1e-6
    for n, row in enumerate(d.column_steel):
        for c, s in enumerate(row):
            b, h = (1000 * v for v in d.columns[n][c])
            assert min(b, h) >= 300 and min(b, h) / max(b, h) >= 0.449
            assert 0.008 <= s.cage.area / (b * h) <= 0.04 and s.used <= 1
            assert s.close <= min(min(b, h) / 4, 6 * s.cage.dia, 100) + 1e-6
            assert s.wide <= min(b, h) / 2 and s.zone >= max(b, h, 450)
            for size, count, legs in zip((b, h), s.cage.along, s.legs):
                at = design.tied(size, count, legs, s.link, s.cage.dia)
                gap = max(q - p for p, q in zip(at, at[1:]))
                assert len(at) == legs and gap <= 300
                core = (b - 80) * (h - 80)
                need = s.close * gap * w.fck / w.fy * max(0.18 * (b * h / core - 1), 0.05)
                assert rc.area(s.link) >= need - 1e-6  # 7.6.1 c


@pytest.mark.parametrize("which", ["small", "tall"])
def test_columns_are_stronger_than_beams(which, request):
    d = request.getfixturevalue(which)
    w, meets = d.wish, design._joined(d.layout)
    for c, j in enumerate(d.layout.columns):
        for n in range(len(d.beams) - 1):
            b, h = (1000 * v for v in d.columns[n][c])
            for axis in (0, 1):
                for way in (1, -1):
                    beams = 0.0
                    for k, end, to in meets[j]:
                        if abs(to[axis]) > 0.9:
                            s = d.beam_steel[n][k]
                            beams += (s.hog if to[axis] * way > 0 else s.sag)[end]
                    got = 0.0
                    for m in (n, n + 1):
                        cage = d.column_steel[m][c].cage
                        rows = cage.over_b if axis == 0 else cage.over_h
                        bb, hh = (1000 * v for v in d.columns[m][c])
                        size = (hh, bb) if axis == 0 else (bb, hh)
                        got += float(rc.bends(0, *size, rows, w.fck, w.fy)) / 1e6
                    assert got >= 1.4 * beams * 0.999, (j, n, axis)


def test_bars_go_on_over_a_column(small):
    for meet in design._joined(small.layout):
        for k, e, to in meet:
            for q, f, other in meet:
                if k < q and to @ other < -0.99:
                    for row in small.beam_steel:
                        assert row[k].top[2 * e] == row[q].top[2 * f]
                        assert row[k].bottom[2 * e] == row[q].bottom[2 * f]


def test_footings_keep_to_the_soil(small):
    for f in small.footings:
        assert f.pressure <= small.wish.bearing
        assert f.load / f.side**2 <= small.wish.bearing
    weak = design.design(small.layout, design.Wish(bearing=40))
    assert sum(f.side for f in weak.footings) > 1.5 * sum(f.side for f in small.footings)


def test_harder_wishes_need_more():
    at = design.grid((4, 4), (4, 4))
    def steel(**more):
        return sum(v[1] for v in sheet.amounts(design.design(at, design.Wish(**more))).values())
    base = steel()
    assert steel(zone="V") > base and steel(floors=6) > base * 1.2
    with pytest.raises(design.TooMuch):
        design.design(design.grid((12, 12), (12, 12)), design.Wish())


# -- from a plan -- #

def test_frame_of_a_plan(flat):
    found = layout.of_plan(flat)
    assert layout.ok(found) == "" and not found.others
    floor = shapely.union_all([box(p.x0, p.y0, p.x1, p.y1) for p in found.panels])
    assert sum((p.x1 - p.x0) * (p.y1 - p.y0) for p in found.panels) == pytest.approx(floor.area)
    inside = shapely.union_all([r.shape for r in flat.rooms if r.kind not in ("shaft", "outside")])
    assert inside.difference(floor.buffer(0.15)).area < 0.02 * inside.area
    assert all(max(p.sides) <= layout.SPAN + 0.1 for p in found.panels)
    for a, b in found.beams:
        d = np.abs(found.joints[b] - found.joints[a])
        assert d.min() < 1e-9 < d.max()
    lines = shapely.union_all([shapely.LineString(found.joints[[a, b]]) for a, b in found.beams])
    for p in found.panels:  # a beam on all four sides
        assert box(p.x0, p.y0, p.x1, p.y1).exterior.difference(lines.buffer(0.01)).length < 0.01


def test_two_buildings_on_a_sheet():
    plan, less = rooms.typed("bedroom", 5, 5), rooms.typed("bedroom", 4, 4)
    far = shapely.affinity.translate
    two = rooms.Plan(
        [*plan.rooms, *(rooms.Room(r.name, r.kind, far(r.shape, 30)) for r in less.rooms)],
        plan.walls, shapely.union_all([plan.filled, far(less.filled, 30)]), [], [])
    first, second = layout.of_plan(two), layout.of_plan(two, which=1)
    assert first.others == second.others == 1
    assert first.joints[:, 0].max() < 15 < second.joints[:, 0].min()
    with pytest.raises(layout.NoFrame, match="2 buildings"):
        layout.of_plan(two, which=2)


def test_a_short_beam_between_close_columns():
    """Two columns 0.8 m apart: the beam becomes a loose link, and the design says so."""
    got = design.design(design.grid((4, 0.8, 4), (4, 4)), design.Wish())
    assert got.links and any("loose link" in t for t in got.left)
    assert all(got.layout.beams[k] for k in got.links)


def test_sheets(flat):
    made = sheet.draw(design.design(layout.of_plan(flat), design.Wish()), flat)
    assert [s.name for s in made] == ["Beams and columns", "Footings", "Column steel",
                                     "Beam steel"]
    assert any("engineer must check" in c["text"] for c in made[0].checks)
    words = {a["text"] for a in made[0].art if a["kind"] == "text"}
    marks = {r[0] for t in made[0].tables if t["title"] in ("Columns", "Beams") for r in t["rows"]}
    assert marks <= {w.split()[0] for w in words}
    total = made[0].tables[0]["rows"][-1]
    assert 25 < total[2] / (4 * 95) < 60  # kg of steel for a sq m of floor
    facts = made[0].more["facts"]
    assert facts["structure.steel"] == total[2] and made[0].solids
    made[0].pages = made[1:]
    assert made[0].file("pdf", "", "")[:4] == b"%PDF"


def test_the_tool():
    got = client.post("/api/structure", data={"floors": 2, "across": "4, 3.5", "along": "4"})
    assert got.status_code == 200, got.text
    made = got.json()
    assert len(made["sheets"]) == 4 and made["facts"]["structure.columns"] == 6 and made["view"]
    flat = {"file": ("flat.pdf", (EXAMPLES / "flat.pdf").read_bytes())}
    for kind in ("pdf", "dxf", "xlsx", "dae"):
        out = client.post("/api/structure/export", files=flat, data={"kind": kind})
        assert out.status_code == 200 and len(out.content) > 3000, kind
    for wrong in ({"zone": "VI"}, {"across": "4, x"}, {"across": "40"}, {"fck": 20},
                  {"across": "9 9 9", "along": "9 9 9", "floors": 15, "zone": "V"}):
        out = client.post("/api/structure", data=wrong)
        assert out.status_code == 422 and len(out.json()["detail"]) > 15, wrong
    out = client.post("/api/structure", files=flat, data={"part": 9})
    assert out.status_code == 422 and "1 building" in out.json()["detail"]
