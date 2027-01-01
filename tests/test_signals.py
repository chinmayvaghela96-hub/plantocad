"""Signal timings against hand calculations, a search of everything and vehicles that drive."""

import io
import itertools
import math
import random
from pathlib import Path

import ezdxf
import pypdfium2 as pdfium
import pytest
from openpyxl import Workbook

from plan2cad.model import DrawingError
from plan2cad.roads import signals
from plan2cad.roads.signals import Approach, Junction, Wish

EXAMPLES = Path(__file__).parents[1] / "plan2cad" / "static" / "examples"
FILE = (EXAMPLES / "signals.csv").read_bytes()


def junction(*flows, at=0.0, name="J", ways=(), walk=0.0, widths=None):
    """One road for each phase."""
    return Junction(name, at, [Approach(f"R{n}", n + 1, widths[n] if widths else 7, 0, walk,
                                        ways[n] if ways else "", (float(q),))
                               for n, q in enumerate(flows)])


def test_what_a_width_passes():
    # IRC:SP:41-1994, the table and 525 w
    for width, passes in ((3, 1850), (3.5, 1890), (4.5, 2250), (5.5, 2990), (7, 3675), (18, 9450)):
        assert signals.saturation(width) == pytest.approx(passes)
    assert signals.saturation(7, 2) == pytest.approx(3675 * 0.94)
    assert signals.saturation(7, -2) == pytest.approx(3675 * 1.06)
    for wrong in (2.9, 18.1, math.nan, -3):
        with pytest.raises(DrawingError):
            signals.saturation(wrong)


def test_green_for_people_as_in_the_worked_example():
    # IRC:93-1985, appendix 2: 12 m need 17 s, 6 m need 12 s
    assert signals.least_green(junction(1, 1, walk=12), 1) == 17
    assert signals.least_green(junction(1, 1, walk=6), 1) == 12
    assert signals.least_green(junction(1, 1), 1) == 10


def test_webster_by_hand():
    # y = 735/3675 + 1102.5/3675 = 0.5, L = 2 (2 + 2) = 8, (12 + 5) / 0.5 = 34
    assert signals.webster(junction(735, 1102.5), 0, Wish()) == pytest.approx(34)
    assert signals.webster(junction(2000, 2000), 0, Wish()) is None


def test_delay_against_vehicles_that_drive():
    """Random arrivals, a server that works in green only. Not the formula itself. The handbook
    is known to lie on the careful side: above what drivers lose, never below."""
    rng = random.Random(4)
    for flow, passes, green, cycle in ((400, 1800, 30, 60), (900, 3600, 25, 80),
                                       (1200, 3675, 45, 90), (700, 1800, 30, 60)):
        lost = []
        for _ in range(100):
            t, free = 0.0, 0.0
            while t < 3600:
                t += rng.expovariate(flow / 3600)
                go = max(t, free)
                if go % cycle >= green:
                    go = (go // cycle + 1) * cycle
                free = go + 3600 / passes
                lost.append(go - t)
        mean = sum(lost) / len(lost)
        assert mean <= signals.delay(flow, passes, green, cycle, 60) <= 1.3 * mean


def test_delay_stays_finite_and_grows():
    d = [signals.delay(q, 3600, 30, 60) for q in range(0, 4000, 50)]
    assert all(math.isfinite(v) for v in d) and d == sorted(d)
    assert d[0] == pytest.approx(0.5 * 60 * 0.25)


@pytest.mark.parametrize("flows", [(700, 500, 300), (1500, 200, 900), (300, 300, 300),
                                   (2500, 1500, 900)])
def test_no_other_split_costs_less(flows):
    j, w = junction(*flows, widths=(7, 7, 5.5)), Wish()
    cycle = 90
    greens, cost = signals._split(j, 0, cycle, w)
    left = cycle - 3 * 5
    assert sum(greens.values()) == left

    def lost(gs):
        return sum(q * signals.delay(q, a.passes, g + 1, cycle)
                   for q, a, g in zip(flows, j.approaches, gs))

    best = min(lost((a, b, left - a - b)) for a in range(10, left - 19)
               for b in range(10, left - a - 9))
    assert cost == pytest.approx(lost(greens.values())) and cost <= best * (1 + 1e-9)


def test_a_plan_keeps_the_rules():
    rng = random.Random(8)
    for _ in range(25):
        j = junction(*(rng.randint(50, 1500) for _ in range(rng.randint(2, 4))), walk=12)
        plan = signals.timing(j, 0, Wish())
        assert plan.cycle % 5 == 0 and plan.cycle <= 120
        assert sum(plan.greens.values()) + 5 * len(plan.greens) == plan.cycle
        assert min(plan.greens.values()) >= 17
        # A cycle that is 5 s longer or shorter is no better.
        for c in (plan.cycle - 5, plan.cycle + 5):
            if c <= 120 and (other := signals._split(j, 0, c, Wish())):
                assert signals._split(j, 0, plan.cycle, Wish())[1] <= other[1]


def seen(plans, offsets, w, way):
    """Seconds of the cycle in which a car can leave the first signal and meets no red after."""
    cycle, first, last = plans[0].cycle, plans[0].junction.at, plans[-1].junction.at
    free = []
    for t in range(cycle):
        ok = True
        for p, o in zip(plans, offsets):
            far = p.junction.at - first if way == "out" else last - p.junction.at
            here = (t + round(far * 3.6 / w.speed) - o) % cycle
            begin, green = signals._main(p, way, w)
            ok &= begin <= here < begin + green or begin <= here + cycle < begin + green
        free.append(ok)
    if all(free):
        return cycle
    longest = run = 0
    for ok in free * 2:
        run = run + 1 if ok else 0
        longest = max(longest, run)
    return longest


def road(places, mains, cycle, w, both=True):
    plans = []
    for n, (at, green) in enumerate(zip(places, mains)):
        j = Junction(f"J{n}", at, [Approach("a", 1, 7, way="out", flows=(500.0,)),
                                   Approach("b", 1 if both else 2, 7, way="in", flows=(500.0,)),
                                   Approach("c", 3, 7, flows=(300.0,))])
        rest = cycle - green - 5 * len(j.phases)
        greens = {1: green, 3: rest} if both else {1: green, 2: rest // 2, 3: rest - rest // 2}
        plans.append(signals.Plan(j, cycle, greens, {}, None, {}, {}, {}, 0.0))
    return plans


def test_signals_half_a_cycle_apart_let_everybody_through():
    # 333.3 m at 40 km/h are 30 s, half of 60: the alternate system of IRC:93-1985
    w = Wish()
    plans = road([0, 1000 / 3, 2000 / 3], [25, 25, 25], 60, w)
    got = signals.wave(plans, w)
    assert (got.out, got.back) == (25, 25) and got.offsets == [0, 30, 0]


@pytest.mark.parametrize("both", [True, False])
def test_no_offsets_give_a_wider_band(both):
    rng = random.Random(21)
    for _ in range(4):
        w = Wish(speed=rng.choice([30, 40, 50]))
        cycle = rng.choice([35, 40])
        places = [0, rng.randint(100, 500), rng.randint(600, 1100)]
        plans = road(places, [rng.randint(10, 14) for _ in places], cycle, w, both)
        got = signals.wave(plans, w)
        # What the tool says is what a car meets.
        assert got.out == seen(plans, got.offsets, w, "out")
        assert got.back == seen(plans, got.offsets, w, "in")
        best = max(min(seen(plans, (0, a, b), w, "out"), seen(plans, (0, a, b), w, "in"))
                   for a, b in itertools.product(range(cycle), repeat=2))
        assert min(got.out, got.back) == best


def test_one_way_gets_the_whole_green():
    w = Wish(favour="out")
    plans = road([0, 210, 530, 900], [30, 26, 40, 33], 90, w)
    got = signals.wave(plans, w)
    assert got.out == 26 == seen(plans, got.offsets, w, "out")
    back = signals.wave(plans, Wish(favour="in"))
    assert back.back == 26


def test_the_example():
    junctions, names = signals.read(FILE, "signals.csv")
    assert names == ["Morning", "Midday", "Evening"]
    assert [(j.name, j.at, len(j.approaches)) for j in junctions] == [
        ("Library", 0, 4), ("Market", 420, 3), ("Lake", 870, 4)]
    found = signals.solve(junctions, names)
    for p in found.periods:
        assert len({q.cycle for q in p.plans}) == 1 and p.plans[0].offset == 0
        assert p.wave.out > 0 and p.wave.back > 0
        for q in p.plans:
            for a in q.junction.approaches:
                assert q.greens[a.phase] >= math.ceil(a.walk / 1.2 + 7 if a.walk else 10)
            assert q.today is not None
        assert p.wait < sum(q.today * sum(a.flows[p._n] for a in q.junction.approaches)
                            for q in p.plans) / sum(a.flows[p._n] for q in p.plans
                                                    for a in q.junction.approaches)
        # Nothing better was passed over.
        cost = {c: d for c, d, *_ in p.others}
        good = {c: min(a, b) / c for c, d, a, b in p.others if d <= 1.1 * min(cost.values())}
        assert good[p.wave.cycle] == max(good.values())
    d = signals.draw(found)
    assert len(d.pages) == 3
    with pdfium.PdfDocument(d.to_pdf()) as pdf:
        assert len(pdf) >= 4
    assert ezdxf.read(io.StringIO(d.to_dxf().decode())).modelspace()
    assert d.to_xlsx().startswith(b"PK")


def test_too_much_traffic_is_said():
    d = signals.draw(signals.solve([junction(3000, 2500)], ["Peak"]))
    assert any(c["ok"] is False and "more traffic" in c["text"] for c in d.checks)


def test_the_same_list_from_excel():
    book = Workbook()
    for line in FILE.decode().splitlines():
        book.active.append([float(c) if c.replace(".", "").replace("-", "").isdigit() else c
                            for c in line.split(",")])
    data = io.BytesIO()
    book.save(data)
    assert signals.read(data.getvalue(), "s.xlsx") == signals.read(FILE, "s.csv")


@pytest.mark.parametrize("old, new, word", [
    ("Phase", "Colour", "headings"), ("People cross m", "Kerb m", "Kerb m"),
    (",1,7,0,8,out,40,1180", ",1,,0,8,out,40,1180", "width"),
    (",1,7,0,8,out,40,1180", ",1.5,7,0,8,out,40,1180", "number the phases"),
    (",1,7,0,8,out,40,1180", ",1,2,0,8,out,40,1180", "3 to 18"),
    (",1,7,0,8,out,40,1180", ",1,7,0,8,sideways,40,1180", "write out"),
    (",1,7,0,8,out,40,1180", ",1,7,0,8,out,40,-5", "PCU"),
    (",1,7,0,8,out,40,1180", ",1,7,0,8,out,40,many", "no number"),
    ("Market,420,Market", "Market,430,Market", "two distances"),
    (",Morning,Midday,Evening", ",Morning,Morning,Evening", "same name"),
    (",14,,30,420", ",90,,30,420", "crossing width"),
    (",1,7,0,8,out,40,1180", ",1,7,0,8,out,41,1180", "different greens"),
])
def test_wrong_lists_are_told(old, new, word):
    text = FILE.decode()
    assert old in text
    with pytest.raises(DrawingError, match=word):
        signals.solve(*signals.read(text.replace(old, new, 1).encode(), "s.csv"))


@pytest.mark.parametrize("wish", [
    Wish(cycle=33), Wish(cycle=125), Wish(speed=math.nan), Wish(amber=1), Wish(favour="x"),
    Wish(longest=30), Wish(minutes=0), Wish(red=-1), Wish(cycle=30)])
def test_wrong_wishes(wish):
    with pytest.raises(DrawingError):
        signals.solve(*signals.read(FILE, "s.csv"), wish)
