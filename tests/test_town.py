"""The traffic of a town: figures of the survey and the standard, and a small town made by hand."""

import io
import threading
from dataclasses import replace

import ezdxf
import numpy as np
import pytest
import shapely

from plan2cad.model import DrawingError
from plan2cad.roads import town
from plan2cad.urban import region
from tests.test_redraw import client


def _town(reach=2000.0, step=500.0, lat=26.0, lon=70.0, people=480.0):
    """A square grid of roads. Homes in the west, offices in the east, a river between them with
    two bridges."""
    lines = np.arange(-reach, reach + 1, step)
    streets, spots = [], {}

    def node(x, y):
        return spots.setdefault((x, y), len(spots) + 1)

    for a in lines:
        for b, c in zip(lines, lines[1:]):
            streets.append(region.Street(np.array([(a, b), (a, c)]), "secondary", f"N{a:.0f}",
                                         nodes=[node(a, b), node(a, c)]))
            if (b, c) != (0.0, step) or a in (-step, step):  # the river runs here
                streets.append(region.Street(
                    np.array([(b, a), (c, a)]), "primary" if a == step else "secondary",
                    f"E{a:.0f}", lanes=4, known=True, nodes=[node(b, a), node(c, a)]))
    size = int(2 * reach / region.CELL)
    people, trade = np.full((size, size), people), np.full((size, size), 0.02)
    people[:, size // 2:] /= 6
    trade[:, size // 2:] = 0.3
    empty = shapely.Polygon()
    place = region.Region(lat, lon, reach, streets, empty, empty)
    return region.Survey(place, {y: trade for y in region.HISTORY},
                         {y: people for y in region.HISTORY}, trade, np.zeros((size, size)))


WISH = town.Wish(1000.0, 2027, 0.0, speed=25.0)


@pytest.fixture(scope="module")
def solved():
    return town.solve(_town(), WISH)


def test_capacities_are_those_of_the_standard():
    """IRC:106, table 2, one direction, at capacity and not at level C."""
    assert town.capacity("primary", 2, False) == pytest.approx(1200 / 2 / 0.7)
    assert town.capacity("primary", 4, False) == pytest.approx(2400 / 2 / 0.7)
    assert town.capacity("trunk", 2, True) == pytest.approx(3600 / 2 / 0.7)  # 4 lanes divided
    assert town.capacity("trunk", 4, True) == pytest.approx(7200 / 2 / 0.7)
    assert town.capacity("tertiary", 2, False) == pytest.approx(900 / 2 / 0.7)
    assert town.capacity("primary", 3, False) == pytest.approx(1800 / 2 / 0.7)  # between 2 and 4
    assert town.capacity("primary", 1, False) < town.capacity("primary", 2, False)


def test_trips_are_those_of_the_survey():
    rate, mean, share, goods = town.habits(5.7e6, 2007)
    assert rate == pytest.approx(1.4) and mean == pytest.approx(7.3) and goods == 4
    assert sum(share.values()) == pytest.approx(1)
    assert share["Bus"] == pytest.approx(0.22, abs=0.01)
    assert share["Walk"] + share["Cycle"] == pytest.approx(0.36, abs=0.01)
    assert town.habits(3e6, 2021)[0] > town.habits(3e6, 2007)[0]
    small, big = town.habits(4e5, 2007), town.habits(1e7, 2007)
    assert small[1] < big[1] and small[2]["Bus"] < big[2]["Bus"]


def test_a_surveyed_town_starts_from_its_own_figures():
    assert town.surveyed(23.05, 72.55) == "Ahmedabad" and town.surveyed(26.0, 70.0) == ""
    rate, mean, share, _ = town.habits(6e6, 2007, "Ahmedabad")
    assert rate == pytest.approx(1.41) and mean == pytest.approx(6.2)
    assert share["Two-wheeler"] == pytest.approx(0.25, abs=0.005)
    assert share["Bus"] == pytest.approx(0.16, abs=0.005)
    for name, c in town.CITIES.items():
        assert abs(sum(c[4]) - 100) <= 3, name  # the survey rounds
        assert town.surveyed(c[0], c[1]) == name


def test_car_units_follow_the_share():
    got = town._units({"Cycle": 5, "Two-wheeler": 60, "Bus": 2, "Car": 25.5, "Auto": 7.5,
                       "Goods": 0})
    assert got["Cycle"] == 0.4 and got["Two-wheeler"] == 0.75 and got["Bus"] == 2.2
    assert got["Auto"] == pytest.approx(1.6)


def test_the_hour_has_the_speed_that_was_asked(solved):
    assert solved.now.speed == pytest.approx(25, rel=0.08) and solved.now.met
    assert solved.trips == pytest.approx(solved.trips.T)  # as many go as come
    assert solved.trips.sum() == pytest.approx(
        sum(solved.vehicles[m] * solved.units[m] for m in solved.vehicles), rel=1e-6)
    far = town._far(town._network(solved.pieces, solved.spots, solved.zones), solved.zones)
    assert (solved.trips * far).sum() / solved.trips.sum() / 1000 == pytest.approx(
        solved.mean, rel=1e-3)
    at = np.array([z.at for z in solved.zones])
    air = np.hypot(*(at[:, None] - at[None]).transpose(2, 0, 1))
    off = ~np.eye(len(at), dtype=bool)
    assert (far[off] >= 0.999 * air[off]).all()  # no way is shorter than the straight line


def test_every_person_is_in_one_zone(solved):
    s = _town()
    assert sum(z.people for z in solved.zones) == pytest.approx(s.people[2020].sum(), rel=0.01)
    assert sum(z.trade for z in solved.zones) == pytest.approx(s.trade.sum() * 1e4, rel=0.01)
    assert any(z.inside for z in solved.zones) and not all(z.inside for z in solved.zones)


def test_all_cross_the_river_on_the_bridges(solved):
    over = [n for n, p in enumerate(solved.pieces)
            if {round(float(p.points[0][0])), round(float(p.points[-1][0]))} == {0, 500}]
    assert len(over) == 2
    at = np.array([z.at for z in solved.zones])
    west = at[:, 0] < 0
    must = solved.trips[np.ix_(west, at[:, 0] > 500)].sum() * solved.level
    assert solved.now.flow[over].sum() > must > 0


def test_closing_a_bridge_costs_and_widening_it_saves(solved):
    closed = town.altered(solved, ((250.0, 500.0, "closed"),))
    wider = town.altered(solved, ((250.0, 500.0, "wider"),))
    assert closed.then.whole > closed.now.whole == solved.now.whole > wider.then.whole
    n = next(iter(closed.changed))
    assert closed.then.flow[n].sum() < 0.02 * solved.now.flow[n].sum()
    assert len(wider.changed) > len(closed.changed) == 1  # the whole stretch of that name
    assert solved.changed == {} and solved.then is None  # the first answer stays as it was
    with pytest.raises(DrawingError):
        town.altered(solved, ((9e4, 9e4, "wider"),))
    with pytest.raises(DrawingError):
        town.altered(solved, ((0.0, 500.0, "gone"),))


def test_a_later_year_is_slower():
    later = town.solve(_town(), replace(WISH, year=2040, growth=2.0))
    first = town.solve(_town(), replace(WISH, growth=2.0))
    assert later.people == pytest.approx(first.people * 1.02 ** 13)
    assert later.now.speed < 0.95 * first.now.speed
    assert later.level == pytest.approx(first.level, rel=1e-6)


def test_counts_set_the_level_and_every_third_is_a_test():
    """The counts come from the same town with faster roads, so with fewer cars."""
    real = town.solve(_town(), replace(WISH, speed=32.0))
    busy = [int(n) for n in np.argsort(-real.now.flow.sum(1))[:24:4]]
    counts = tuple((*map(float, real.pieces[n].points.mean(0)), float(real.now.flow[n].sum()))
                   for n in busy)
    got = town.solve(_town(), replace(WISH, counts=counts))
    assert got.factor * got.level == pytest.approx(real.level, rel=0.15)
    assert [held for *_, held in got.checks] == [False, False, True] * 2
    off = sorted(town.geh(a, c[2]) for a, c in zip(town.after(got), counts))
    assert off[4] < 5 and off[5] < 8
    sheet = town.draw(got)
    assert any("2 of 2 held back" in c["text"] and c["ok"] for c in sheet.checks)
    with pytest.raises(DrawingError, match="no main road"):
        town.solve(_town(), replace(WISH, counts=((250.0, 250.0, 500.0),)))


def test_the_list_of_counts():
    text = "Latitude,Longitude,PCU\n26.0,70.01,1200\n\n25.99;70.0;800\n"
    got = town.counts(text.encode("utf-8-sig"), 26.0, 70.0)
    assert got[0][0] == pytest.approx(1000, rel=0.02) and got[0][1:] == (0, 1200)
    assert got[1][1] == pytest.approx(-1110, rel=0.01)
    for bad in ("a,b\nc,d\n", "26,70,-5", "26,70,100\n26,70", "26,70,nan", "\xff\xfe"):
        with pytest.raises(DrawingError):
            town.counts(bad.encode("latin-1"), 26.0, 70.0)


def test_geh_by_hand():
    assert town.geh(1100, 1000) == pytest.approx(3.086, abs=1e-3)
    assert town.geh(0, 0) == 0


@pytest.mark.parametrize("wrong", [{"year": 2010}, {"year": 2060}, {"growth": 30.0},
                                   {"speed": 2.0}, {"peak": 0.5}, {"people": -1.0},
                                   {"speed": 59.0}])
def test_wrong_wishes_are_refused(wrong):
    with pytest.raises(DrawingError):
        town.solve(_town(), replace(WISH, **wrong))


def test_an_empty_town_cannot_be_as_slow_as_a_full_one():
    got = town.solve(_town(people=40.0), WISH)
    assert got.level == town.MORE
    sheet = town.draw(got)
    assert any("faster than 25 km/h" in c["text"] for c in sheet.checks)
    assert not any("is set so that" in n for n in sheet.notes)


def test_nobody_lives_here():
    s = _town()
    s.people[2020][:] = 0
    s.trade[:] = 0
    with pytest.raises(DrawingError, match="Hardly anybody"):
        town.solve(s, WISH)


def test_the_tool_and_its_files(monkeypatch):
    monkeypatch.setattr(region, "survey", lambda lat, lon, reach: _town(reach))
    data = {"lat": 26.0, "lon": 70.0, "reach": 2, "speed": 25}
    r = client.post("/api/demand", data=data)
    assert r.status_code == 200, r.text
    assert any("No counts were given" in c["text"] for c in r.json()["checks"])
    changed = {**data, "spots": "250,500,wider"}
    r = client.post("/api/demand", data=changed)
    assert any("time on the way" in c["text"] for c in r.json()["checks"]), r.text
    for kind in ("pdf", "dxf", "xlsx"):
        r = client.post("/api/demand/export", data={**changed, "kind": kind})
        assert r.status_code == 200 and len(r.content) > 3000, kind
        if kind == "dxf":
            doc = ezdxf.read(io.StringIO(r.content.decode("utf-8")))
            assert not doc.audit().errors and len(doc.modelspace()) > 50
    for bad in ({"spots": "1,2"}, {"spots": "90000,90000,wider"}, {"spots": "0,0,gone"}):
        assert client.post("/api/demand", data={**data, **bad}).status_code == 422


def test_other_tools_go_on_while_a_town_is_worked_out(monkeypatch):
    busy, free = threading.Event(), threading.Event()

    monkeypatch.setattr(region, "survey", lambda lat, lon, reach: _town(reach))
    real = town.solve
    monkeypatch.setattr(town, "solve", lambda s, w: (busy.set(), free.wait(60), real(s, w))[2])
    got = []
    worker = threading.Thread(target=lambda: got.append(client.post("/api/demand", data={
        "lat": 26.0, "lon": 70.0, "reach": 2, "speed": 27})))
    worker.start()
    try:
        assert busy.wait(60)
        r = client.post("/api/parking", data={"width": 48, "depth": 33})
        assert r.status_code == 200 and not got  # answered while the town is still on the way
    finally:
        free.set()
        worker.join(120)
    assert got[0].status_code == 200
