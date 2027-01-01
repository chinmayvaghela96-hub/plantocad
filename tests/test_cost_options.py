"""Other materials: the cheapest mix is really the cheapest, and the limits hold."""

import itertools
import json

import pytest

from plan2cad.cost import book as books
from plan2cad.cost import estimate, materials, options
from plan2cad.cost.estimate import CHOICES, Choice
from plan2cad.energy.envelope import u_value
from plan2cad.model import DrawingError
from tests.test_cost import client, flat, made, read, sent, to_pdf  # noqa: F401

ALL = tuple(CHOICES)


def price(made, book, **choice):  # noqa: F811
    return estimate.of_floor(made, book, Choice(**choice), 18.0).total


@pytest.mark.parametrize("name", ["ahmedabad-2023-24", "mahesana-2024-25"])
def test_the_best_mix_is_the_best_of_every_mix_there_is(made, name):  # noqa: F811
    book = books.load(name)
    every = {mix: price(made, book, **dict(zip(CHOICES, mix)))
             for mix in itertools.product(*CHOICES.values())}
    assert len(every) == 5 * 5 * 4 * 2
    for frame in (False, True):
        for start in (Choice(), Choice("aac", "large", "lime", "ready"), Choice("block")):
            for cool in (False, True):
                got = options.find(made, book, start, 18.0, True, ALL, frame, cool)
                limit = options.wall(start.brick)[0]
                fits = {m: p for m, p in every.items() if m[0] == start.brick or (
                    (frame or m[0] != "aac") and (not cool or options.wall(m[0])[0] <= limit))}
                assert got.best.total == pytest.approx(min(fits.values()), abs=0.1)
                assert got.saved >= 0


def test_each_difference_is_that_of_the_whole_floor(made):  # noqa: F811
    book = books.load()
    got = options.find(made, book, Choice(), 18.0)
    assert len(got.options) == 16 and {o.more for o in got.options if o.name in (
        "clay", "vitrified", "emulsion", "site")} == {0}
    for o in got.options:
        assert o.more == pytest.approx(
            price(made, book, **{o.group: o.name}) - price(made, book), abs=0.02)
    # By hand from the printed rates: fly ash against clay, by volume and by face.
    w, more = made["walls"], next(o.more for o in got.options if o.name == "flyash")
    hand = w["thick_m3"] * (4742.10 - 3981.21) + w["thin_m2"] * (660.00 - 583.49)
    assert more == pytest.approx(hand * 1.18, abs=0.5)
    aac = next(o.more for o in got.options if o.name == "aac")
    hand = (w["thick_m3"] + w["thin_m3"]) * 4483.73 - w["thick_m3"] * (
        3981.21 + 272.25) - w["thin_m2"] * (583.49 + 52.80)
    assert aac == pytest.approx(hand * 1.18, abs=0.5)
    assert w["thin_m3"] == pytest.approx(w["thin_m2"] * 0.115, rel=0.02)


def test_what_may_not_change_does_not(made):  # noqa: F811
    book = books.load()
    start = Choice("flyash", "large", "emulsion", "ready")
    got = options.find(made, book, start, 18.0, free=("plaster",))
    assert got.choice == Choice("flyash", "large", "emulsion", "site")
    assert got.changed == ["plaster"] and got.saved > 0
    none = options.find(made, book, start, 18.0, free=())
    assert none.choice == start and none.saved == 0 and none.best is none.now
    with pytest.raises(DrawingError):
        options.find(made, book, start, 18.0, free=("roof",))


def test_an_own_rate_changes_the_answer(made):  # noqa: F811
    book = books.load()
    assert options.find(made, book, Choice(), 18.0).choice.brick != "flyash"
    cheap = book.with_own({"06002CA": 2500.0, "06008B3A": 400.0}, "1 Jan 2027")
    assert options.find(made, cheap, Choice(), 18.0).choice.brick == "flyash"


def test_heat_and_weight_of_the_walls():
    """Eco-Niwas Samhita gives 0.78 for aerated blocks of 200 mm with plaster on both sides."""
    k = options.STUFF["aac"][0]
    assert u_value(((0.015, 0.721), (0.2, k), (0.015, 0.721))) == pytest.approx(0.78, abs=0.01)
    # By hand: 1 / (0.13 + 0.04 + 0.035 / 0.721 + 0.23 / 0.98)
    u, weight = options.wall("clay")
    assert u == pytest.approx(1 / 0.45324, abs=0.001)
    assert weight == pytest.approx(441.6 + 61.67, abs=0.1)
    order = sorted(options.STUFF, key=lambda n: options.wall(n)[0])
    assert order[0] == "aac" and order[-1] == "block"


@pytest.mark.parametrize("brick", CHOICES["brick"])
def test_the_list_to_buy_follows_the_material(made, brick):  # noqa: F811
    found = estimate.of_floor(made, books.load(), Choice(brick=brick))
    got = materials.of(found, made["floors"])
    names = [n.name for n in got["needs"]]
    w = made["walls"]
    if brick in ("block", "aac"):
        assert not any(n.startswith("Bricks") for n in names)
        assert bool(got["notes"]) == (brick == "aac")
    else:
        count = next(n.net for n in got["needs"] if n.name.startswith("Bricks"))
        a, b = (0.20 * 0.10 * 0.10, 0.20 * 0.10) if brick == "modular" else (
            0.24 * 0.12 * 0.08, 0.24 * 0.08)
        assert count == pytest.approx(w["thick_m3"] / a + w["thin_m2"] / b, rel=1e-6)
        assert ("Bricks 190 x 90 x 90 mm" in names) == (brick == "modular")


def test_ceilings_take_their_extra_in_every_paint(made):  # noqa: F811
    """The extra for a ceiling was left out for distemper."""
    for paint, (_, extra) in estimate.PAINT.items():
        found = estimate.of_floor(made, books.load(), Choice(paint=paint))
        line = next(x for x in found.lines if x.text.startswith("Paint on ceilings"))
        assert [r.code for r in line.rates][1] == extra and "eiling" in line.rates[1].text


def test_the_page_gets_them_and_refuses_nonsense(client):  # noqa: F811
    plan = read(to_pdf(flat())[0], "flat.pdf")

    def ask(**wish):
        return client.post("/api/cost/floor", files=sent(plan), data={"wish": json.dumps(wish)})
    got = ask(free=list(ALL), frame=True).json()
    ways = got["ways"]
    assert ways["now"] == got["total"] and ways["saved"] > 0
    used = ask(**ways["choice"]).json()
    assert used["total"] == pytest.approx(ways["best"], abs=0.01)
    assert ask(**ways["choice"], free=list(ALL), frame=True).json()["ways"]["saved"] == 0
    for wrong in ("brick", [5], ["roof"], {"a": 1}):
        assert ask(free=wrong).status_code == 422
