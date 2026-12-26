"""Load, wires and board: the figures of the Indian codes, and what must hold on every plan."""

import random
from pathlib import Path

import pytest

from plan2cad.model import DrawingError
from plan2cad.site import board, details, rooms, wiring
from plan2cad.site.board import breaker, carries, demand, largest, lost, solve, wire

EXAMPLES = Path("plan2cad/static/examples")


def test_the_example_of_the_code():
    # SP 30:2011, after Table 2: 10 A of lights count 6.6 A, socket circuits of 20 A and 20 A more
    # count 28 A. The largest circuit counts whole.
    got = demand(10, [20, 20], [], 0)
    assert got["Lights and fans"] == (10, pytest.approx(6.6))
    assert got["Power sockets"] == (40, pytest.approx(28))
    assert largest([5, 20, 10]) == pytest.approx(26) and largest([]) == 0
    assert demand(0, [], [], 18)["Water heaters"] == (18, 18)


def test_wires_and_breakers():
    assert carries(4, air=40) == pytest.approx(24 * 1.23)
    assert carries(4, 3) < carries(4) < carries(6)
    # 2.5 sq mm: 2 x 7.41 ohm/km x 1.2 x 20 m x 16 A is 5.69 V of 230 V
    assert lost(2.5, 16, 20) == pytest.approx(5.69 / 230 * 100, rel=1e-3)
    assert (breaker(6), breaker(6.1), breaker(63.5)) == (6, 10, 80)
    assert wire(20, 10, 10) == 2.5 and wire(20, 10, 10, 4) == 4
    assert wire(20, 18, 60) > wire(20, 18, 10)  # a long way needs a thicker wire
    for bad in (lambda: breaker(126), lambda: wire(20, 20, 2000)):
        with pytest.raises(DrawingError):
            bad()


def holds(plan):
    wired, supply = wiring.wire(plan)
    lines = wiring.circuits(wired)
    b = solve(wired, supply, lines, wiring.WATTS)
    spots = [s for w in wired for s in w.spots]
    assert b.connected == sum(wiring.WATTS[s.kind] for s in spots)
    assert sum(w.points for w in b.ways) == len(spots)
    assert b.phases == (1 if b.connected <= 6000 else 3)
    for w in b.ways:
        assert w.amps <= w.breaker <= carries(w.wire)  # load, breaker, wire: in this order
        assert w.loss <= board.DROP_FINAL and w.wire >= (1.5 if w.name[0] == "L" else 2.5)
    assert max(b.each.values()) <= b.main <= carries(b.feed, b.phases)
    whole, once = (sum(v[i] for v in b.parts.values()) for i in (0, 1))
    assert once <= whole and whole == pytest.approx(sum(w.amps for w in b.ways))
    assert sum(b.each.values()) >= once - 1e-6  # less can be left out on each phase alone
    if b.phases == 3 and len(b.ways) > 5:
        on = [sum(w.watts for w in b.ways if w.phase == p) for p in "RYB"]
        assert max(on) - min(on) <= 0.15 * sum(on) + 2000
    return b


@pytest.mark.parametrize("name", ["flat.pdf", "house.pdf"])
def test_the_examples(name):
    b = holds(rooms.read((EXAMPLES / name).read_bytes(), name))
    d = board.sheet(b)
    ways = next(t for t in d.tables if t["title"] == "Ways of the board")["rows"]
    assert len(ways) == len(b.ways) and not any(c["ok"] is False for c in d.checks)
    assert d.to_pdf("Board")[:4] == b"%PDF" and len(d.to_dxf()) > 1000


def test_rooms_of_many_sizes():
    rng = random.Random(5)
    for n in range(30):
        kind = ("toilet", "kitchen")[n % 2]
        holds(rooms.typed(kind, round(rng.uniform(1.3, 6), 2), round(rng.uniform(1.6, 9), 2)))


def test_many_homes_on_one_plan():
    """Too much for one board: the layout still comes, and says so."""
    plan = rooms.read((EXAMPLES / "flat.pdf").read_bytes(), "flat.pdf")
    plan.rooms = plan.rooms * 6
    sheets = wiring.sheet(plan, details.compose, details.Pane)
    assert [d.name for d in sheets] == ["Electrical layout"]
    assert any(c["ok"] is False and "No distribution board" in c["text"] for c in sheets[0].checks)


def test_nothing_to_wire():
    with pytest.raises(DrawingError):
        solve([], None, [], wiring.WATTS)
