"""Independent counts, probability checks and file round trips for accident screening."""

import io
import json
import math
import random
from dataclasses import replace
from datetime import date, time
from time import perf_counter
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from openpyxl import Workbook, load_workbook
from shapely import LineString

from plan2cad.model import DrawingError
from plan2cad.roads import accidents as a

HEADER = "ID,date,time,killed,grievous,minor,vehicles,kind,x,y"
ROAD = {"A": LineString([(0, 0), (1000, 0)])}


def listed(rows: list[str], header: str = HEADER) -> a.Records:
    return a.read("\n".join([header, *rows]).encode(), "local.csv")


def points(*xy: tuple[float, float]) -> a.Records:
    return listed([f"{i},2024-01-01,10:30,0,0,1,bus,turn,{x},{y}"
                   for i, (x, y) in enumerate(xy)])


def masses(found: a.Found) -> list[float]:
    return [p.density * p.line.length for p in found.pieces]


def test_headings_rows_duplicates_and_patterns():
    header = ("Kind;Vehicles involved;Time of Accident;No. of Persons Killed;Minor injuries;"
              "Grievious injuries;Crash Date;Northing (m);Easting (m)")
    one = "Side;Bus / bike;4:05 PM;1;2;3;01/01/2024;1;20"
    rows = [one, one, one.replace("PM", "WHAT"), one.replace("2024", "year"),
            one.replace(";20", ";nan"), one.replace(";1;2;", ";-1;2;"),
            one.replace(";2;", ";1.2;"), one.replace(";3;", ";inf;"), "",
            one.replace(";Bus / bike;", ";;"), one.replace(";20", ";30")]
    records = listed(rows, header)
    assert [e.row for e in records.events] == [2, 12]
    assert records.events[0].xy == (20, 1)
    assert [n for n, _ in records.omitted] == list(range(3, 12))
    assert "row 2" in records.omitted[0][1]
    assert all(reason for _, reason in records.omitted)
    found = a.solve(records)
    assert not found.pieces and not found.stretches
    assert found.patterns == {"Hour": {16: 2}, "Weekday": {"Monday": 2},
                              "Kind": {"side": 2}, "Vehicle": {"bus": 2, "bike": 2}}
    assert len(a.draw(found).art) == 4


def test_excel_calendar_and_chainage():
    book = Workbook()
    sheet = book.active
    sheet.append(["Date", "Time", "CH (km)", "Road", "Deaths", "Serious", "Slight",
                  "Vehicle type", "Type of accident"])
    sheet.append([date(2024, 2, 29), time(12, 15), 0.625, "A", 2, 3, 0, "Car", "Head on"])
    sheet.append([date(2024, 2, 28), time(0), "0+500", "B", 0, 0, 0, "Car", "Other"])
    data = io.BytesIO()
    book.save(data)
    records = a.read(data.getvalue(), "sheet.xlsx")
    assert [e.chainage for e in records.events] == [625, 500]
    assert records.events[0].clock == time(12, 15)
    found = a.solve(records, ROAD)
    assert found.events[0].xy == (625, 0)
    assert found.omitted[0][0] == 3
    assert found.period == (date(2021, 3, 1), date(2024, 2, 29))


def test_empty_bad_and_large_files():
    empty = listed([])
    found = a.solve(empty, ROAD)
    assert not found.events and not found.omitted and not found.period
    assert not any(masses(found)) and not any(p.hot for p in found.pieces)
    assert a.draw(a.solve(empty)).to_pdf().startswith(b"%PDF")
    for data, name in [(b"", "a.csv"), (b"broken", "x.xlsx"), (b"?" * 4_000_001, "a.csv"),
                       (b"\xff", "a.csv"), (b"x,y\n0,1", "a.csv"), (b"?", "file.xls"),
                       ((HEADER + ",time\n").encode(), "a.csv")]:
        with pytest.raises(DrawingError):
            a.read(data, name)
    data = io.BytesIO()
    with ZipFile(data, "w", ZIP_DEFLATED) as book:
        book.writestr("too-large.xml", b"x" * (a.MAX_EXPANDED + 1))
    with pytest.raises(DrawingError, match="smaller"):
        a.read(data.getvalue(), "a.xlsx")


def test_geographic_and_snap_limit():
    records = listed(["1,2020-04-15,12:00,1,0,0,car,turn,73.001,0",
                      "2,2020-04-16,12:00,1,0,0,car,turn,73.001,92"],
                     HEADER.replace("x,y", "Longitde,Latitude"))
    found = a.solve(records, {"R": LineString([(73, 0), (73.01, 0)])})
    assert found.events[0].chainage == pytest.approx(111.2, abs=0.1)
    assert len(found.omitted) == 1
    found = a.solve(points((40, 30), (200, -30.01), (1003, 4)), ROAD)
    assert [(e.chainage, e.distance) for e in found.events] == [(40, 30), (1000, 5)]
    assert found.omitted[0][0] == 3
    assert sum(masses(found)) == pytest.approx(2)


def test_hand_counted_t_junction_and_a_crash_at_the_node():
    lines = {"through": LineString([(-100, 0), (100, 0)]),
             "spur": LineString([(0, 0), (0, 100)])}
    wish = a.Wish(bandwidth=100)
    # At the junction the unit mass goes three ways, even at an interior line crossing.
    found = a.solve(points((0, 0)), lines, wish=wish)
    assert masses(found) == pytest.approx([1 / 3] * 3)
    assert sum(p.count for p in found.pieces) == 1
    # Half travels left, rightward triangle has 1/8 remaining at the junction.
    # The two other arms therefore each get 1/16.
    found = a.solve(points((-50, 0)), lines, wish=wish)
    assert masses(found) == pytest.approx([7 / 8, 1 / 16, 1 / 16])
    assert all(p.z is None and not p.hot for p in found.pieces)


def test_dead_ends_crossings_loops_and_disconnected_roads():
    lines = {"a": LineString([(0, 0), (100, 0), (100, 100)]),
             "b": LineString([(100, 100), (0, 100), (0, 0)]),
             "c": LineString([(50, -50), (50, 150)]),
             "d": LineString([(900, 0), (901, 0)])}
    events = points((0, 0), (22, 0), (50, 45), (50, 150), (90, 100))
    for h in (1, 40, 150, 410):
        f = a.solve(events, lines, wish=a.Wish(bandwidth=h, piece=33))
        assert sum(masses(f)) == pytest.approx(5)
        assert min(masses(f)) >= 0 and f.pieces[-1].density == 0
    assert masses(a.solve(points((900, 0)), lines))[-1] == pytest.approx(1)


def test_morth_inputs_and_closed_windows_across_piece_boundaries():
    header = HEADER.replace("x,y", "Chainage")
    rows = [f"{i},2021-03-01,09:00,0,2,0,car,other,{x}"
            for i, x in enumerate([99, 100, 250, 440, 599, 599.01])]
    rows += ["6,2021-02-28,09:00,20,0,0,bus,other,100",
             "7,2024-03-01,09:00,20,0,0,bus,other,100",
             "8,2024-02-29,09:00,10,1,0,bus,other,1+100"]
    records = listed(rows, header)
    w = a.Wish(end=date(2024, 2, 29), killed=5, grievous=2, minor=0)
    f = a.solve(records, wish=w)
    assert [n for n, _ in f.omitted] == [8, 9]
    assert [(s.start, s.end, s.serious, s.deaths, s.score) for s in f.stretches] == [
        (1100, 1600, 1, 10, 53), (99, 599, 5, 0, 25), (100, 600, 5, 0, 25)]
    assert all(s.flagged for s in f.stretches)
    changed = replace(w, serious_crashes=6, deaths=11)
    assert not any(s.flagged for s in a.solve(records, wish=changed).stretches)
    f = a.solve(records, ROAD, wish=w)
    assert f.omitted[-1][0] == 10 and len(f.events) == 6
    assert sum(p.score for p in f.pieces) == 30


def test_sliding_stretches_against_all_integer_starts():
    rng = random.Random(88)
    for _ in range(25):
        xs = [rng.randrange(1001) for _ in range(24)]
        width = rng.randint(1, 999)
        groups = {frozenset(i for i, x in enumerate(xs) if start <= x <= start + width)
                  for start in range(1001 - width)}
        maximal = {g for g in groups if not any(g < h for h in groups)}
        f = a.solve(points(*[(x, 0) for x in xs]), ROAD, wish=a.Wish(stretch=width))
        got = [frozenset(i for i, x in enumerate(xs) if s.start <= x <= s.end)
               for s in f.stretches]
        assert set(got) == maximal and len(got) == len(maximal)
        assert [len(g) for g in got] == [s.count for s in f.stretches]


def test_gi_star_includes_self_and_adjusts_for_all_tests():
    # Ten pieces, 8 events in the first, zeros elsewhere. Mean 0.8, SD 2.4.
    # For the first pair, all eight fall in the first fifth with probability (1/5)^8.
    f = a.solve(points(*[(20, 0)] * 8), ROAD)
    first = f.pieces[0]
    assert first.z == pytest.approx(2)
    assert first.adjusted_p == pytest.approx(10 / 390625)
    assert [s.hot for s in f.pieces] == [True, True] + [False] * 8
    assert not any(p.hot for p in a.solve(points((20, 0)), ROAD).pieces)


def test_uniform_crashes_family_error():
    rng = random.Random(713)
    trials, alpha = 250, 0.05
    false = 0
    for _ in range(trials):
        events = points(*[(1000 * rng.random(), 0) for _ in range(35)])
        found = a.solve(events, ROAD, wish=a.Wish(alpha=alpha))
        false += any(s.hot for s in found.pieces)
    print(f"Uniform trials with any hot piece: {false}/{trials}")
    assert false / trials <= alpha


def test_eb_and_different_traffic():
    # Equal exposure, mean 2, sample variance 8. Excess 6 / mean squared = 1.5.
    # Posterior mean gets a quarter of its weight from the common mean.
    fit = a.fit_nb([0, 4], [1, 1])
    assert fit.dispersion == pytest.approx(1.5)
    assert fit.expected == pytest.approx([2, 2])
    assert fit.estimates == pytest.approx([0.5, 3.5])
    fit = a.fit_nb([1, 2, 3], [10, 20, 30])
    assert fit.rate == pytest.approx(0.1) and not fit.dispersion
    assert fit.estimates == pytest.approx([1, 2, 3])
    roads = {"A": LineString([(0, 0), (100, 0)]), "B": LineString([(0, 50), (100, 50)])}
    f = a.solve(points((0, 0), (1, 50), (2, 50)), roads, {"A": 100, "B": 200})
    assert [s.eb for s in f.pieces] == pytest.approx([1, 2])
    assert any("regression to the mean" in s for s in f.notes)
    assert a.solve(points((0, 0)), ROAD).fit is None


def test_before_and_after_exact_interval():
    # A single baseline event, no after events. Upper limit solves 1/(1+r)=.025.
    zero = a.before_after(1, 0)
    assert zero.ratio == zero.low == 0
    assert zero.high == pytest.approx(39)
    reverse = a.before_after(0, 1)
    assert reverse.low == pytest.approx(1 / 39)
    assert reverse.high is reverse.ratio is None
    change = a.before_after(20, 20, 100, 200)
    assert change.ratio == 0.5
    assert change.low < 0.5 < change.high
    assert change.low * change.high == pytest.approx(0.25)
    with pytest.raises(DrawingError):
        a.before_after(0, 0)


def test_wrong_parameters_and_roads():
    for w in [a.Wish(bandwidth=math.nan), a.Wish(snap=-1), a.Wish(piece=0),
              a.Wish(years=0), a.Wish(minor=-1), a.Wish(grievous=math.inf),
              a.Wish(piece=0.01), a.Wish(alpha=0), a.Wish(deaths=1.1)]:
        with pytest.raises(DrawingError):
            a.solve(points((5, 0)), ROAD, wish=w)
    for roads in [{"r": LineString()}, {"r": LineString([(1, 1), (1, 1)])},
                  {**ROAD, "overlap": ROAD["A"]}, {"r": "bad"}]:
        with pytest.raises(DrawingError):
            a.solve(points((1, 0)), roads)
    for traffic in [{}, {"A": 0}, {"A": math.nan}, {"B": 100}]:
        with pytest.raises(DrawingError):
            a.solve(points((1, 0)), ROAD, traffic)
    for value in [0, -1, math.nan, math.inf, 10**1000]:
        with pytest.raises(DrawingError):
            a.before_after(1, 1, value)
        with pytest.raises(DrawingError):
            a.fit_nb([1, 1], [1, value])


def test_drawing_and_report():
    records = points((1, 0), (5, 0), (20, 0), (1, 100))
    f = a.solve(records, ROAD, {"A": 2000})
    d = a.draw(f, a.before_after(10, 2))
    assert len([s for s in d.art if s["layer"].startswith("DENSITY-")]) == 10
    assert "traffic engineer" in " ".join(d.notes).lower()
    json.dumps(d.outline(), allow_nan=False)
    assert d.to_pdf().startswith(b"%PDF")
    assert b"DENSITY-" in d.to_dxf()
    book = load_workbook(io.BytesIO(d.to_xlsx()), data_only=True)
    assert book["Ranked road pieces"]["E4"].value == 3
    assert book["Rows left out"]["A4"].value == 5
    assert book["Before and after"]["B6"].value == 0.2


def test_ordinary_case():
    rng = random.Random(169)
    roads = {"A": LineString([(0, 0), (10_000, 0)])}
    xy = [(rng.random() * 10_000, rng.uniform(-10, 10)) for _ in range(500)]
    start = perf_counter()
    found = a.solve(points(*xy), roads, {"A": 10000})
    drawing = a.draw(found)
    print(f"500 crashes on 10 km, read, solve and draw: {perf_counter() - start:.3f} s")
    assert len(found.pieces) == 100 and len(drawing.tables) >= 6
    assert sum(masses(found)) == pytest.approx(500)


def test_no_id_duplicates_and_one_bad_position_does_not_lose_other_rows():
    header = HEADER.replace("ID,", "").replace("x,y", "Longitude,Latitude")
    one = "2023-05-03,09:00,0,0,0,car,other,73,20"
    rows = [one.replace("73", "10"), one, one, one.replace("09:00", "09:01")]
    records = listed(rows, header)
    f = a.solve(records, {"R": LineString([(73, 20), (73.01, 20)])})
    assert [n for n, _ in f.omitted] == [2, 4]
    assert [e.row for e in f.events] == [3, 5]
    assert len(records.events) == 3 and len(records.omitted) == 1
    assert f.events[0].xy == (0, 0)


def test_route_names_and_chainage_checks():
    header = HEADER.replace("x,y", "Road,Chainage")
    rows = [f"{i},2024-02-02,10:00,0,1,2,bike,turn,{road},{at}"
            for i, (road, at) in enumerate([("A", 1000), ("B", 0), ("", 500), ("A", -1)])]
    records = listed(rows, header)
    lines = {**ROAD, "B": LineString([(1000, 0), (1200, 0)])}
    f = a.solve(records, lines)
    assert [n for n, _ in f.omitted] == [4, 5]
    assert sorted((s.road, s.start, s.end) for s in f.stretches) == [
        ("A", 500, 1000), ("B", 0, 200)]
    assert sum(masses(f)) == pytest.approx(2)
    assert len([s for s in f.pieces if s.count == 1]) == 2


def test_in_memory_bad_numbers_are_named():
    e = points((0, 0)).events[0]
    records = a.Records([replace(e, row=1, xy=(math.nan, 3)), replace(e, row=2, minor=-1),
                         replace(e, row=3, xy=None, chainage=math.inf)])
    f = a.solve(records, ROAD)
    assert not f.events and [n for n, _ in f.omitted] == [1, 2, 3]


def test_unequal_lengths_and_a_hot_neighbourhood():
    # Three isolated pieces, the first occupies 10 percent of measured length.
    # P(three or more out of four) = 4 * .001 * .9 + .0001 = .0037.
    lines = {"A": LineString([(0, 0), (10, 0)]), "B": LineString([(0, 2), (30, 2)]),
             "C": LineString([(0, 4), (60, 4)])}
    f = a.solve(points((1, 0), (2, 0), (3, 0), (4, 4)), lines)
    assert f.pieces[0].adjusted_p == pytest.approx(0.0111)
    assert [s.hot for s in f.pieces] == [True, False, False]

