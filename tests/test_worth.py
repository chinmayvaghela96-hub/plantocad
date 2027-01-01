"""What is left for the land, by hand and by the laws of money."""

from dataclasses import replace

import pytest
from shapely.geometry import box

from plan2cad.model import DrawingError
from plan2cad.site import plot, rules, worth

from .test_server import client

PLOT = box(0, 0, 30, 40)
WISH = plot.Wish(place="own", use="flats", road=12, fsi=1.5, height=15, front=3, rear=3, side=3)
FLAT = worth.uses("Flats, 60000, 25000, 70", ("flats", "shops", "house"))
SIMPLE = worth.Terms(months=12, start=0, sold=0, fees=0, selling=0, profit=0, rate=0)


def test_by_hand_without_interest():
    """FSI 1.5 on 1200 sq m: 1800 built, 1260 carpet. 7.56 crore of sales, 4.5 crore of building."""
    got = worth.solve(PLOT, WISH, FLAT, SIMPLE).cases[0]
    assert got.built == pytest.approx(1800)
    assert got.sales == pytest.approx(7.56e7) and got.build == pytest.approx(4.5e7)
    assert got.left == pytest.approx(3.06e7)
    assert got.even == pytest.approx(25000 / 0.7)


def test_by_hand_with_everything():
    """One month of building after 11 months: all sales and costs fall on month 12 at 10%. Sales
    7.56 crore less 3% and 15%, building 4.5 crore and 8% of fees."""
    t = worth.Terms(months=1, start=11, sold=0.5, fees=0.08, selling=0.03, profit=0.15, rate=0.10)
    got = worth.solve(PLOT, WISH, FLAT, t).cases[0]
    assert got.left == pytest.approx((7.56e7 * 0.82 - 4.5e7 * 1.08) / 1.10)
    assert got.selling == pytest.approx(7.56e7 * 0.03) and got.profit == pytest.approx(1.134e7)


def test_two_halves_of_a_year():
    """Two months of building: half the cost after one month, half after two."""
    t = replace(SIMPLE, months=2, rate=0.12)
    got = worth.solve(PLOT, WISH, FLAT, t).cases[0]
    assert got.left == pytest.approx(7.56e7 / 1.12 ** (2 / 12)
                                     - 2.25e7 / 1.12 ** (1 / 12) - 2.25e7 / 1.12 ** (2 / 12))


def test_at_the_even_price_nothing_is_left():
    t = worth.Terms()
    even = worth.solve(PLOT, WISH, FLAT, t).cases[0].even
    again = worth.solve(PLOT, WISH, (replace(FLAT[0], price=even),), t).cases[0]
    assert abs(again.left) < 1


def test_paid_fsi_of_gujarat():
    """R1 on a road of 18 m: free to 1.8, paid to 2.7. 30% of the land rate for what is paid."""
    wish = plot.Wish(place="auda", zone="R1", use="flats", road=18, price=40000)
    plot_ = box(0, 0, 40, 50)
    got = worth.solve(plot_, wish, FLAT, SIMPLE)
    free, paid = (next(c for c in got.cases if c.paid is p) for p in (False, True))
    assert free.bought == 0 and free.built <= 1.8 * 2000 + 1e-6 < paid.built
    assert paid.bought == pytest.approx(0.3 * 40000 * (paid.built - 3600))
    r = plot.solve(plot_, replace(wish, paid=True))
    assert paid.built == pytest.approx(r["pick"].built)


def test_dearer_is_better_and_the_best_is_first():
    wish = replace(WISH, place="auda", zone="R1", road=18)
    both = worth.uses("Flats, 60000, 25000, 70\nShops, 90000, 30000, 60", rules.PLACES["auda"].uses)
    got = worth.solve(box(0, 0, 40, 50), wish, both, worth.Terms())
    left = [c.left for c in got.cases]
    assert left == sorted(left, reverse=True) and {c.use.use for c in got.cases} == {
        "flats", "shops"}
    more = worth.solve(box(0, 0, 40, 50), wish, (replace(both[0], price=70000),), worth.Terms())
    flats = next(c for c in got.cases if c.use.use == "flats" and c.paid)
    assert next(c for c in more.cases if c.paid).left > flats.left


def test_a_loss_is_said_and_fewer_floors_are_best():
    bad = worth.uses("Flats, 30000, 30000, 70", ("flats",))
    made = worth.solve(PLOT, WISH, bad, worth.Terms())
    sheets = worth.draw(made)
    assert made.cases[0].left < 0
    assert any(c["ok"] is False and "No use pays" in c["text"] for c in sheets[0].checks)
    assert any("1 floor leave" in c["text"] or "1 floor " in c["text"] for c in sheets[1].checks)


def test_the_asked_price():
    sheet = worth.draw(worth.solve(PLOT, WISH, FLAT, replace(SIMPLE, land=3.5e7)))[0]
    assert any(c["ok"] is False and "44.0 lakh" in c["why"] for c in sheet.checks)
    sheet = worth.draw(worth.solve(PLOT, WISH, FLAT, replace(SIMPLE, land=3.0e7)))[0]
    assert any(c["ok"] and "6.0 lakh" in c["why"] for c in sheet.checks)


@pytest.mark.parametrize("text", ["Flats, 60000, 25000", "Castle, 1, 1, 70", "", "Flats, x, 1, 70",
                                  "Flats, 0, 25000, 70", "Flats, 60000, 25000, 130",
                                  "Flats, 1, 1, 70\nFlats, 2, 2, 70"])
def test_uses_that_cannot_be_read(text):
    with pytest.raises(DrawingError):
        worth.uses(text, ("flats", "shops", "house"))


def test_numbers_as_written_in_india():
    got = worth.uses("Flats, 1,20,000, 28,500, 65", ("flats",))[0]
    assert (got.price, got.cost, got.carpet) == (120000, 28500, 0.65)


@pytest.mark.parametrize("bad", [dict(months=0), dict(rate=float("nan")), dict(sold=1.2),
                                 dict(selling=0.5, profit=0.5), dict(land=-1)])
def test_terms_that_make_no_sense(bad):
    with pytest.raises(DrawingError):
        worth.solve(PLOT, WISH, FLAT, replace(SIMPLE, **bad))


def test_the_page_and_its_files():
    form = {"width": 40, "depth": 50, "road": 18, "place": "auda", "zone": "R1", "price": 40000,
            "uses": "Flats, 65000, 28000, 65\nShops, 110000, 32000, 55"}
    got = client.post("/api/worth", data=form)
    assert got.status_code == 200, got.text
    made = got.json()
    assert made["sheets"] == ["Worth of the plot", "Floor by floor"]
    assert made["facts"]["worth.land"] > 0
    assert client.post("/api/worth", data=form | {"uses": "Castle, 1, 2, 3"}).status_code == 422
    for kind in ("pdf", "dxf", "xlsx"):
        assert client.post("/api/worth/export", data=form | {"kind": kind}).is_success
    assert client.get("/worth").status_code == 200
