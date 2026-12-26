"""Construction programme checks against hand calculations and independent searches."""

import random
import time
from dataclasses import replace
from datetime import date, timedelta

import pytest

from plan2cad.cost.estimate import Line
from plan2cad.model import DrawingError
from plan2cad.works import cash, schedule
from plan2cad.works.cash import Cost, Terms
from plan2cad.works.schedule import (
    Activity,
    Calendar,
    Link,
    Production,
    Project,
    building,
    read_csv,
    read_xml,
    simulate,
    solve,
    write_csv,
    write_ical,
    write_xml,
)

START = date(2026, 1, 5)  # Monday
DAILY = Calendar(tuple(range(7)))


def day(n):
    return START + timedelta(days=n)


HAND = Project(START, (
    Activity("A", 3),
    Activity("B", 4, links=(Link("A"),)),
    Activity("C", 2, links=(Link("A"),)),
    Activity("D", 2, links=(Link("B"), Link("C"))),
    Activity("E", 1, links=(Link("A", "SS", 1),)),
    Activity("F", 2, links=(Link("B", "FF", 1),)),
    Activity("G", 2, links=(Link("D", "SF", 3),)),
), DAILY)


def test_hand_network():
    # Boundaries from Monday, finish exclusive. A 0..3 forks to B 3..7 and C 3..5.
    # D waits for both, 7..9. E starts one after A starts, 1..2.
    # F finishes one after B, 6..8. G finishes three after D starts, 8..10.
    # Back from 10: G pins D start to 7, B must start by 3 and C by 5.
    # B pins A to 0. E can start at 9, F at 8. C may slip two before delaying D.
    plan = solve(HAND)
    assert plan.finish == day(9)
    assert set(plan.critical) == set("ABDG")
    assert set(plan.near_critical) == set("CF")
    for key, early, late, free in zip("ABCDEFG", [0, 3, 3, 7, 1, 6, 8],
                                       [0, 3, 5, 7, 9, 8, 8], [0, 0, 2, 0, 8, 2, 0]):
        t = plan.tasks[key]
        assert (t.start, t.late_start) == (day(early), day(late))
        assert (t.total_float, t.free_float) == (late - early, free)
        assert (t.total_float == 0) == (key in plan.critical)


def test_free_float_is_local_and_deadline_is_inclusive():
    p = Project(START, (Activity("A", 1), Activity("B", 2, links=(Link("A"),),
                                                  not_after=day(4)), Activity("C", 9)))
    plan = solve(p)
    assert plan.tasks["A"].total_float == 2 and plan.tasks["A"].free_float == 0
    assert plan.tasks["B"].late_finish == day(4)
    assert plan.finish == day(9)
    with pytest.raises(DrawingError, match="B"):
        solve(replace(p, activities=(Activity("B", 3, not_after=day(1)),)))


def test_random_networks_against_all_paths():
    rng = random.Random(710)
    for _ in range(80):
        tasks = []
        paths = {}
        for k in range(9):
            code = str(k)
            duration = rng.randint(1, 6)
            links = []
            paths[code] = [(0, (code,))]
            for pred in tasks:
                if rng.random() < 0.42:
                    kind = rng.choice(["SS", "FF", "FS", "SF"])
                    lag = rng.randint(-2, 4)
                    links.append(Link(pred.id, kind, lag))
                    # Enumerate every path, with a possible start at each vertex.
                    shift = {"SS": 0, "FF": pred.duration - duration, "FS": pred.duration,
                             "SF": -duration}[kind] + lag
                    for span, path in paths[pred.id]:
                        paths[code].append((span + shift, (*path, code)))
            tasks.append(Activity(code, duration, links=tuple(links)))
        all_paths = [(span + a.duration, path) for a in tasks for span, path in paths[a.id]]
        longest = max(length for length, _ in all_paths)
        plan = solve(Project(START, tuple(reversed(tasks)), DAILY))
        assert plan.finish == day(longest - 1)
        for i, t in plan.tasks.items():
            through = max(length for length, path in all_paths if i in path)
            assert t.total_float == longest - through
            assert t.start == day(max(span for span, _ in paths[i]))


def test_calendar_and_rain_by_daily_enumeration():
    # Friday holiday, Sunday off, then Monday. Three half days + two dry days
    # are needed for 3 normal days of excavation, one more day for the successor.
    cal = Calendar(holidays=frozenset({day(4)}), monsoon=frozenset({day(2), day(3), day(5)}),
                   wet_output=0.5)
    p = Project(START, (Activity("dig", 3, earthwork=True, not_before=day(2)),
                        Activity("pour", 1, links=(Link("dig"),))), cal)
    plan = solve(p)
    assert plan.tasks["dig"].finish == day(8)
    assert plan.finish == day(9)
    assert solve(Project(day(4), (Activity("x", 1),), cal)).finish == day(5)
    rng = random.Random(16)
    for _ in range(60):
        wet = frozenset(day(i) for i in range(15) if rng.random() < 0.6)
        cal = replace(DAILY, monsoon=wet, wet_output=0.5)
        target = rng.randint(3, 13)
        p = Project(START, (Activity("A", target),
                            Activity("B", 3, links=(Link("A", "FF"),), earthwork=True),
                            Activity("C", 18)), cal)
        feasible = []
        for s in range(18):
            remaining = 6
            for f in range(s, 18):
                remaining -= 1 if day(f) in wet else 2
                if remaining <= 0:
                    if f >= target - 1:
                        feasible.append((day(s), day(f)))
                    break
        t = solve(p).tasks["B"]
        assert (t.start, t.finish) == feasible[0]
        assert (t.late_start, t.late_finish) == feasible[-1]


def test_loop_is_named_without_downstream_tasks():
    with pytest.raises(DrawingError, match="A -> B -> A|B -> A -> B") as err:
        solve(Project(START, (Activity("A", 1, links=(Link("B"),)),
                              Activity("B", 1, links=(Link("A"),)),
                              Activity("tail", 1, links=(Link("B"),)))))
    assert "tail" not in str(err.value)


def test_serial_level_and_limits():
    tasks = (Activity("A", 2, resources={"crew": 1}), Activity("B", 4, resources={"crew": 1}))
    p = Project(START, tasks, limits={"crew": 1})
    plan = solve(p, level=True)
    assert plan.tasks["B"].start == START
    assert plan.tasks["A"].delay == 4
    assert (plan.extension, plan.baseline_finish, plan.finish) == (2, day(3), day(5))
    # A tight deadline on A gives it zero float, winning the tie by code.
    tight = replace(tasks[0], not_after=day(1))
    assert solve(replace(p, activities=(tight, tasks[1])), level=True).tasks["A"].start == START
    with pytest.raises(DrawingError, match="B"):
        solve(replace(p, activities=(tight, replace(tasks[1], not_after=day(3)))), level=True)
    rng = random.Random(2)
    tasks = tuple(Activity(str(i), rng.randint(1, 9),
                           links=(Link(str(i - 5), "FS", -1),) if i >= 5 else (),
                           resources={"crew": rng.randint(1, 3), "truck": rng.randint(1, 2)},
                           earthwork=True) for i in range(70))
    cal = Calendar(monsoon=frozenset(day(i) for i in range(100)), wet_output=0.4)
    p = Project(START, tasks, cal, {"crew": 5, "truck": 3})
    plan = solve(p, level=True)
    for d in plan.days:
        active = [a for a in tasks if plan.tasks[a.id].start <= d <= plan.tasks[a.id].finish]
        for k, cap in p.limits.items():
            assert sum(a.resources[k] for a in active) <= cap
    for a in tasks[5:]:
        assert plan.tasks[a.id].start >= plan.tasks[a.links[0].predecessor].finish


def test_triangular_finish_and_share():
    # Symmetric triangle from 1 to 9: median 5. Upper tail at 6.5 is 2.5^2 / 32,
    # so rounded P80 is near 6 or 7. A fixed parallel 5-day job ties at 5.
    a = Activity("A", 5, three=(1, 5, 9))
    p = Project(START, (a, Activity("B", 5)), DAILY)
    risk = simulate(p, runs=3000, seed=42)
    assert risk == simulate(p, runs=3000, seed=42)
    assert risk.p50 == day(4) and risk.p80 in (day(5), day(6))
    for fraction in risk.criticality.values():
        assert 0.57 < fraction < 0.66
    assert simulate(HAND, runs=1).p80 == day(9)


def test_quantities_and_engineer_holds():
    lines = [Line("", "Excavate", "m3", 31), Line("", "Foundation", "m3", 50),
             Line("", "Frame", "m3", 100), Line("", "Paint", "m2", 60)]
    rules = [Production("excavation", 10, "earth", 2), Production("foundation", 25, "concrete"),
             Production("frame", 12, "concrete"), Production("finishing", 30, "paint")]
    activities = building(lines, rules, 2, curing_days=9, prop_days=15)
    # 31/20 rounds up to 2. Each floor gets 50/12 -> 5 frame days and 30/30 -> 1.
    assert [a.duration for a in activities] == [2, 2, 9, 5, 15, 1, 5, 15, 1]
    assert activities[0].earthwork
    assert solve(Project(START, activities, DAILY, {"earth": 2, "concrete": 1, "paint": 1}),
                 level=True).finish == day(54)
    with pytest.raises(DrawingError):
        building(lines, rules[:-1], 2, curing_days=9, prop_days=15)



def test_bills_by_hand_and_loaded_costs():
    plan = solve(Project(START, (Activity("A", 3),)))
    # 600 front-loaded gives 300, 200, 100. Receive 120 up front. Day 2 bill
    # 500 less 100 recovery and 50 retention pays 350 on day 3. Peak 500-120.
    flow = cash.solve(plan, {"A": Cost(600, "front")}, Terms(20, 10, 2, 1, 4))
    assert [p.spent for p in flow.curve[:3]] == [300, 200, 100]
    assert flow.peak_need == 380 and flow.peak_date == day(1)
    assert flow.bills[0] == cash.Bill(day(1), day(2), 500, 100, 50, 350)
    assert flow.bills[1] == cash.Bill(day(2), day(3), 100, 20, 10, 70)
    assert flow.retention == 60 and flow.release == day(7)
    assert flow.curve[-1].balance == 0
    for loading, expected in [("end", [100, 200, 300]), ("even", [200, 200, 200])]:
        flow = cash.solve(plan, {"A": Cost(600, loading)}, Terms(0, 0, 1, 0, 0))
        assert [p.spent for p in flow.curve] == expected
        assert flow.peak_need == 0


def test_money_conserved_including_paise():
    rng = random.Random(677)
    plan = solve(HAND)
    for n in range(80):
        values = {i: rng.randint(1, 100000 if n % 2 else 3) for i in plan.tasks}
        costs = {i: Cost(v / 100, rng.choice(["even", "front", "end"])) for i, v in values.items()}
        advance = rng.randint(0, 100)
        f = cash.solve(plan, costs, Terms(advance, rng.randint(0, 100 - advance), 2, n, 7))
        assert all(b.net >= 0 for b in f.bills)
        assert sum(round(p.spent * 100) for p in f.curve) == sum(values.values())
        assert sum(round(p.received * 100) for p in f.curve) == sum(values.values())
        assert sum(b.recovered for b in f.bills) == pytest.approx(f.advance)
        assert sum(b.retained for b in f.bills) == pytest.approx(f.retention)
        assert f.curve[-1].balance == 0


def test_exchange_all_link_types_and_calendar():
    a = Activity("a1", 2, "Dig, <wet> & dry", resources={"crew": 2}, earthwork=True,
                 not_before=day(1), not_after=day(10), three=(1, 2, 4))
    b = Activity("b", 3, links=(Link("a1", "FS", -1),))
    p = Project(START, (b, a), Calendar(holidays={day(2)}, monsoon={day(1)}, wet_output=0.6),
                {"crew": 2})
    for project in (p, HAND):
        assert read_csv(write_csv(project)) == project
        assert read_xml(write_xml(project)) == project
    xml = write_xml(p)
    assert b"<LinkLag>-4800</LinkLag>" in xml and b"<Duration>PT24H0M0S</Duration>" in xml
    assert b"<DayWorking>0</DayWorking>" in xml
    with pytest.raises(DrawingError):
        read_xml(xml.replace(b"-4800", b"-1"))


def test_external_flat_xml_and_ical():
    xml = b"""<Project xmlns="http://schemas.microsoft.com/project">
      <StartDate>2026-01-05T08:00:00</StartDate><MinutesPerDay>420</MinutesPerDay>
      <Tasks><Task><UID>5</UID><Name>Dig</Name><Duration>PT14H</Duration></Task>
      <Task><UID>6</UID><Name>Build</Name><Duration>PT7H</Duration>
      <PredecessorLink><PredecessorUID>5</PredecessorUID><Type>1</Type>
      <LinkLag>4200</LinkLag></PredecessorLink></Task></Tasks></Project>"""
    p = read_xml(xml)
    assert solve(p).finish == day(3)
    p = Project(START, (Activity("A", 1, "Work, site; " + "é" * 70),))
    content = write_ical(solve(p), "Site A")
    assert b"DTEND;VALUE=DATE:20260106" in content
    assert br"Work\, site\;" in content
    assert max(map(len, content.split(b"\r\n"))) <= 75
    for line in content.split(b"\r\n"):
        line.decode()


@pytest.mark.parametrize("data", [b"", b"\xff", b"<Project>", b"<!DOCTYPE xml>", b"x" * 4000001])
def test_bad_files(data):
    for read in (read_csv, read_xml):
        with pytest.raises(DrawingError):
            read(data)


@pytest.mark.parametrize("a", [Activity("", 1), Activity("a", 0), Activity("a", -1),
                               Activity("a", float("nan")), Activity("a", 10**100),
                               Activity("a", 1, links=(Link("missing"),)),
                               Activity("a", 1, resources={"crew": 1}),
                               Activity("a", 2, three=(1, 3, 5))])
def test_bad_activity(a):
    with pytest.raises(DrawingError):
        solve(Project(START, (a,)))


def test_invalid_project_and_costs():
    for p in (Project(START, ()), replace(HAND, calendar=Calendar(())),
              replace(HAND, calendar=Calendar(monsoon={START})),
              replace(HAND, calendar=Calendar(wet_output=float("inf"))),
              Project(START, HAND.activities * 2)):
        with pytest.raises(DrawingError):
            solve(p)
    plan = solve(Project(START, (Activity("A", 1),)))
    for value in [0, -1, float("inf"), float("nan"), 0.001, 10**50]:
        with pytest.raises(DrawingError):
            cash.solve(plan, {"A": Cost(value)}, Terms(0, 0, 1, 0, 0))
    with pytest.raises(DrawingError):
        cash.solve(plan, {"A": Cost(5)}, Terms(80, 30, 1, 1, 1))


def test_drawings_and_timing():
    plan = solve(HAND)
    bars = schedule.draw(plan, simulate(HAND, runs=20))
    assert {"CRITICAL", "LINK", "NEAR"} <= {a["layer"] for a in bars.art}
    flow = cash.solve(plan, {i: Cost(100) for i in plan.tasks}, Terms(10, 5, 7, 3, 6))
    curve = cash.draw(flow)
    assert {"SPENT", "RECEIVED"} <= {a["layer"] for a in curve.art}
    for d in (bars, curve):
        assert d.tables and d.to_pdf().startswith(b"%PDF") and d.to_xlsx().startswith(b"PK")
    p = Project(START, tuple(Activity(str(i), 3, three=(1, 3, 5), resources={"crew": 1},
                                     links=(Link(str(i - 4)),) if i >= 4 else ())
                             for i in range(100)), limits={"crew": 3})
    start = time.perf_counter()
    plan = solve(p, level=True)
    flow = cash.solve(plan, {i: Cost(1234.56) for i in plan.tasks}, Terms(10, 5, 14, 7, 10))
    assert len(schedule.draw(plan).pages) == 4
    cash.draw(flow)
    middle = time.perf_counter()
    simulate(p, runs=500)
    print(f"100 activities: level, cash and draw {middle - start:.4f}s, "
          f"500 CPM trials {time.perf_counter() - middle:.4f}s")



def test_progress_and_levelled_trials():
    p = Project(START, (Activity("A", 2, resources={"crane": 1}),
                        Activity("B", 2, resources={"crane": 1})), limits={"crane": 1})
    seen = []

    def report(done, total):
        seen.append((done, total))
        return True

    risk = simulate(p, runs=3, level=True, progress=report)
    assert seen == [(0, 3), (1, 3), (2, 3), (3, 3)]
    assert risk.p50 == risk.p80 == day(3)
    with pytest.raises(DrawingError, match="stopped"):
        simulate(p, progress=lambda done, total: done < 2)


def test_levelled_cash_excludes_weekend_and_idle_days():
    p = Project(day(5), (Activity("A", 1, resources={"crane": 1}),
                         Activity("B", 2, resources={"crane": 1})), limits={"crane": 1})
    flow = cash.solve(solve(p, level=True), {"A": Cost(100), "B": Cost(60)},
                      Terms(0, 0, 7, 1, 0))
    assert [(pt.day, pt.spent) for pt in flow.curve if pt.spent] == [
        (day(5), 30), (day(7), 30), (day(8), 100)]
    assert flow.peak_need == 160
    assert flow.bills[0].paid == day(9)


def test_foreign_or_changed_xml_is_not_silently_repaired():
    xml = write_xml(HAND)
    for changed in [xml.replace(b"<DayWorking>1", b"<DayWorking>0", 1),
                    xml.replace(b"<Duration>PT24H", b"<Duration>PT25H", 1),
                    xml.replace(b"</Project>", b"<Assignments><Assignment/></Assignments>"
                                                 b"</Project>"),
                    xml.replace(b"<PredecessorUID>1", b"<PredecessorUID>99", 1)]:
        with pytest.raises(DrawingError):
            read_xml(changed)


def test_levelled_timing_and_exchange():
    p = Project(START, tuple(Activity(str(i), 3, three=(1, 3, 5), resources={"crew": 1},
                                     links=(Link(str(i - 4)),) if i >= 4 else ())
                             for i in range(100)), limits={"crew": 3})
    start = time.perf_counter()
    assert read_xml(write_xml(p)) == read_csv(write_csv(p)) == p
    middle = time.perf_counter()
    simulate(p, runs=100, level=True)
    print(f"100 activities: XML and CSV round trips {middle - start:.4f}s, "
          f"100 levelled trials {time.perf_counter() - middle:.4f}s")

