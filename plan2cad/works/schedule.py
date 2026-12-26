"""Construction programmes in whole working days. Dates shown include the last day.

Internally [start, end) counts working slots. Each link says that its second event
is at least lag slots after its first. A finish is the boundary AFTER the last slot.
"""

import csv
import heapq
import io
import json
import math
import random
import re
import xml.etree.ElementTree as ET
from bisect import bisect_left, bisect_right
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from graphlib import CycleError, TopologicalSorter
from typing import TYPE_CHECKING
from uuid import NAMESPACE_URL, uuid5

from ..model import DrawingError
from ..site.drawing import SOFT, Drawing

if TYPE_CHECKING:
    from ..cost.estimate import Line

MAX_DAYS = 20000
MAX_TASKS = 1000
MAX_FILE = 4_000_000
KINDS = ("FF", "FS", "SF", "SS")  # MSPDI PredecessorLink.Type


@dataclass(frozen=True)
class Link:
    predecessor: str
    kind: str = "FS"
    lag: int = 0


@dataclass(frozen=True)
class Activity:
    id: str
    duration: int
    name: str = ""
    links: tuple[Link, ...] = ()
    resources: dict[str, int] = field(default_factory=dict)
    not_before: date | None = None
    not_after: date | None = None
    earthwork: bool = False
    three: tuple[int, int, int] | None = None  # low, mode (= duration), high


@dataclass(frozen=True)
class Calendar:
    weekdays: tuple[int, ...] = (0, 1, 2, 3, 4, 5)  # Monday to Saturday, assumed
    holidays: frozenset[date] = frozenset()
    monsoon: frozenset[date] = frozenset()
    wet_output: float | None = None  # fraction of a normal earthwork day


@dataclass(frozen=True)
class Project:
    start: date
    activities: tuple[Activity, ...]
    calendar: Calendar = Calendar()
    limits: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Timing:
    start: date
    finish: date
    early_start: date
    early_finish: date
    late_start: date
    late_finish: date
    total_float: int
    free_float: int
    delay: int  # start shift from the unrestricted programme


@dataclass
class Programme:
    project: Project
    tasks: dict[str, Timing]
    days: tuple[date, ...]
    baseline_finish: date
    extension: int
    levelled: bool
    near_days: int
    critical: tuple[str, ...]
    near_critical: tuple[str, ...]

    @property
    def finish(self) -> date:
        return self.days[-1]


@dataclass(frozen=True)
class Risk:
    p50: date
    p80: date
    criticality: dict[str, float]
    runs: int
    seed: int
    levelled: bool


def _integer(value: int, low: int, high: int, label: str) -> None:
    if type(value) is not int or not low <= value <= high:
        raise DrawingError(f"Enter a whole number from {low} to {high} for {label}.")


def _number(value: float, low: float, high: float, label: str) -> None:
    if type(value) not in (float, int) or not low <= value <= high:
        raise DrawingError(f"Enter a number from {low} to {high} for {label}.")


def _name(value: str) -> None:
    if (not isinstance(value, str) or not 1 <= len(value) <= 120 or not value.isprintable()
            or value != value.strip() or value[0] in "=+@-"):
        raise DrawingError("Give each code and name 1 to 120 plain characters starting with text.")


def _date(day: date) -> None:
    if type(day) is not date or day == date.max:
        raise DrawingError("Enter a calendar date before 31 December 9999.")


def _resources(values: dict[str, int]) -> None:
    if not isinstance(values, dict) or len(values) > 40:
        raise DrawingError("Give the quantities of up to 40 named resources.")
    for key, n in values.items():
        _name(key)
        _integer(n, 1, 1000000, key)


def _validate(p: Project) -> dict[str, Activity]:
    if not isinstance(p, Project) or not isinstance(p.calendar, Calendar):
        raise DrawingError("Supply a project with its working calendar.")
    _date(p.start)
    c = p.calendar
    if not isinstance(c.weekdays, (list, tuple)) or not 1 <= len(c.weekdays) <= 7:
        raise DrawingError("Choose at least one working weekday.")
    for weekday in c.weekdays:
        _integer(weekday, 0, 6, "weekday, Monday being zero")
    if len(set(c.weekdays)) != len(c.weekdays):
        raise DrawingError("List each working weekday once.")
    for dates in (c.holidays, c.monsoon):
        if not isinstance(dates, (set, frozenset)) or len(dates) > MAX_DAYS:
            raise DrawingError("Give up to 20000 distinct dates for each calendar exception list.")
        for day in dates:
            _date(day)
    if c.wet_output is not None or c.monsoon:
        _number(c.wet_output, 0.000001, 1, "earthwork output on wet days")
        if c.wet_output == 1:
            raise DrawingError("Set wet earthwork output below one normal day.")
    _resources(p.limits)
    if not isinstance(p.activities, (list, tuple)) or not 1 <= len(p.activities) <= MAX_TASKS:
        raise DrawingError("Supply between 1 and 1000 activities.")
    tasks = {}
    edges = 0
    for a in p.activities:
        if not isinstance(a, Activity) or type(a.earthwork) is not bool:
            raise DrawingError("Give each activity a code, duration and boolean earthwork flag.")
        _name(a.id)
        if a.name != "":
            _name(a.name)
        if a.id in tasks:
            raise DrawingError(f"Use the activity code {a.id} only once.")
        tasks[a.id] = a
        _integer(a.duration, 1, MAX_DAYS, a.id)
        if a.three is not None:
            if not isinstance(a.three, (tuple, list)) or len(a.three) != 3:
                raise DrawingError(f"Give low, most likely and high durations for {a.id}.")
            for n in a.three:
                _integer(n, 1, MAX_DAYS, a.id)
            lo, mode, hi = a.three
            if not lo <= mode == a.duration <= hi:
                raise DrawingError(f"Put {a.id}'s duration between its low and high as the mode.")
        _resources(a.resources)
        for key, count in a.resources.items():
            if count > p.limits.get(key, 0):
                raise DrawingError(f"Supply a limit of at least {count} for {key} on {a.id}.")
        for day in (a.not_before, a.not_after):
            if day is not None:
                _date(day)
        if not isinstance(a.links, (list, tuple)) or len(a.links) > 1000:
            raise DrawingError(f"Give a list of up to 1000 links for {a.id}.")
        edges += len(a.links)
        if edges > 10000:
            raise DrawingError("Reduce the project to 10000 links or fewer.")
    for a in tasks.values():
        for link in a.links:
            if not isinstance(link, Link) or link.kind not in KINDS:
                raise DrawingError(f"Use FS, SS, FF or SF for links to {a.id}.")
            _name(link.predecessor)
            if link.predecessor not in tasks:
                raise DrawingError(f"Add the missing predecessor {link.predecessor} of {a.id}.")
            _integer(link.lag, -MAX_DAYS, MAX_DAYS, "link lag")
    return tasks


class _Days:
    """Lazy working calendar. Cumulative output is exact in units of 1/scale day."""

    def __init__(self, p: Project):
        self.calendar = p.calendar
        self.next = p.start.toordinal()
        self.dates: list[date] = []
        self.output = [0]
        self.wet, self.scale = Decimal(str(p.calendar.wet_output or 1)).as_integer_ratio()

    def ensure(self, end: int) -> None:
        while len(self.dates) < end:
            if end > MAX_DAYS or self.next >= date.max.toordinal():
                raise DrawingError("Shorten the programme to 20000 working days within year 9999.")
            day = date.fromordinal(self.next)
            self.next += 1
            c = self.calendar
            if day.weekday() in c.weekdays and day not in c.holidays:
                self.dates.append(day)
                self.output.append(self.output[-1] + (self.wet if day in c.monsoon else self.scale))

    def release(self, day: date | None) -> int:
        if day is None:
            return 0
        while not self.dates or self.dates[-1] < day:
            self.ensure(len(self.dates) + 1)
        return bisect_left(self.dates, day)

    def finish(self, start: int, work: int, wet: bool) -> int:
        self.ensure(start + work)
        if not wet:
            return start + work
        target = self.output[start] + work * self.scale
        while self.output[-1] < target:
            self.ensure(len(self.dates) + 1)
        return bisect_left(self.output, target)

    def earliest(self, end: int, work: int, wet: bool) -> int:
        # To finish on or after end, the preceding boundary must have too little work.
        if end <= work:
            return 0
        if not wet:
            return end - work
        self.ensure(end - 1)
        return bisect_right(self.output, self.output[end - 1] - work * self.scale)

    def latest(self, end: int, work: int, wet: bool) -> int:
        if end < work or not wet:
            return end - work
        return bisect_right(self.output, self.output[end] - work * self.scale) - 1


_Span = tuple[int, int]


class _Network:
    def __init__(self, p: Project):
        self.tasks = _validate(p)
        self.days = _Days(p)
        self.limits = p.limits
        self.follow = {i: [] for i in self.tasks}
        sorter = TopologicalSorter()
        for i, a in self.tasks.items():
            sorter.add(i, *(link.predecessor for link in a.links))
            for link in a.links:
                self.follow[link.predecessor].append((i, link))
        try:
            self.order = tuple(sorter.static_order())
        except CycleError as exc:
            raise DrawingError("Break the loop " + " -> ".join(exc.args[1]) + ".") from exc
        self.release = {i: self.days.release(a.not_before) for i, a in self.tasks.items()}

    def forward(self, i: str, spans: dict[str, _Span], work: int) -> _Span:
        a = self.tasks[i]
        start = self.release[i]
        end = 0
        for link in a.links:
            bound = spans[link.predecessor][link.kind[0] == "F"] + link.lag
            if link.kind[1] == "F":
                end = max(end, bound)
            else:
                start = max(start, bound)
        start = max(start, self.days.earliest(end, work, a.earthwork))
        return start, self.days.finish(start, work, a.earthwork)

    def check(self, i: str, end: int) -> None:
        due = self.tasks[i].not_after
        if due and self.days.dates[end - 1] > due:
            raise DrawingError(f"Revise the plan for {i} to finish by {due}.")

    def backward(self, i: str, spans: dict[str, _Span], work: int, length: int) -> _Span:
        a = self.tasks[i]
        start = end = length
        if a.not_after:
            end = min(end, bisect_right(self.days.dates, a.not_after))
        for child, link in self.follow[i]:
            bound = spans[child][link.kind[1] == "F"] - link.lag
            if link.kind[0] == "F":
                end = min(end, bound)
            else:
                start = min(start, bound)
        start = min(start, self.days.latest(end, work, a.earthwork))
        return start, self.days.finish(start, work, a.earthwork)

    def cpm(self, work: dict[str, int]) -> tuple[dict[str, _Span], dict[str, _Span], int]:
        early, late = {}, {}
        length = 0
        for i in self.order:
            early[i] = self.forward(i, early, work[i])
            length = max(length, early[i][1])
            self.check(i, early[i][1])
        for i in reversed(self.order):
            late[i] = self.backward(i, late, work[i], length)
        return early, late, length

    def level(self, work: dict[str, int], floats: dict[str, int]) -> dict[str, _Span]:
        """Serial placement. Among eligible jobs choose least total float, then code."""
        used: dict[str, dict[int, int]] = {key: {} for key in self.limits}
        pending = {i: len(a.links) for i, a in self.tasks.items()}
        ready = [(floats[i], i) for i in pending if not pending[i]]
        heapq.heapify(ready)
        spans = {}
        while ready:
            _, i = heapq.heappop(ready)
            a = self.tasks[i]
            start, end = self.forward(i, spans, work[i])
            if a.resources:
                while True:
                    self.check(i, end)
                    conflict = next((t for t in range(end - 1, start - 1, -1)
                                     if any(used[k].get(t, 0) + n > self.limits[k]
                                            for k, n in a.resources.items())), None)
                    if conflict is None:
                        break
                    start = conflict + 1
                    end = self.days.finish(start, work[i], a.earthwork)
                for key, n in a.resources.items():
                    for t in range(start, end):
                        used[key][t] = used[key].get(t, 0) + n
            self.check(i, end)
            spans[i] = start, end
            for child, _ in self.follow[i]:
                pending[child] -= 1
                if not pending[child]:
                    heapq.heappush(ready, (floats[child], child))
        return spans


def solve(project: Project, *, level: bool = False, near_days: int = 2) -> Programme:
    """CPM dates and float always describe precedence and constraints before levelling."""
    _integer(near_days, 0, MAX_DAYS, "near-critical days")
    if type(level) is not bool:
        raise DrawingError("Choose true or false for resource levelling.")
    net = _Network(project)
    work = {i: a.duration for i, a in net.tasks.items()}
    early, late, length = net.cpm(work)
    floats = {i: late[i][0] - early[i][0] for i in early}
    actual = net.level(work, floats) if level else early
    days = net.days.dates
    end = max(span[1] for span in actual.values())
    tasks = {}
    for i, (s, f) in early.items():
        ls, lf = late[i]
        start, finish = actual[i]
        free = net.backward(i, early, work[i], length)[0] - s
        tasks[i] = Timing(days[start], days[finish - 1], days[s], days[f - 1], days[ls],
                          days[lf - 1], floats[i], free, start - s)
    return Programme(project, tasks, tuple(days[:end]), days[length - 1], end - length, level,
                     near_days, tuple(i for i in early if not floats[i]),
                     tuple(i for i in early if 0 < floats[i] <= near_days))


def simulate(project: Project, runs: int = 500, seed: int = 0, *, level: bool = False,
             progress: Callable[[int, int], bool] | None = None) -> Risk:
    """Independent triangular draws rounded to nearest day. Infeasible trials stop the run."""
    _integer(runs, 1, 10000, "number of trials")
    _integer(seed, 0, 2**63 - 1, "random seed")
    if type(level) is not bool:
        raise DrawingError("Choose true or false for resource levelling.")
    net = _Network(project)
    if runs * sum(1 + len(a.links) for a in net.tasks.values()) > 1000000:
        raise DrawingError("Use fewer trials for this many activities and links.")
    rng = random.Random(seed)
    count = dict.fromkeys(net.tasks, 0)
    ends = []
    for trial in range(runs):
        if progress is not None and progress(trial, runs) is False:
            raise DrawingError("Simulation stopped before all trials finished.")
        work = {}
        for i, a in net.tasks.items():
            if a.three:
                lo, mode, hi = a.three
                work[i] = round(rng.triangular(lo, hi, mode))
            else:
                work[i] = a.duration
        early, late, length = net.cpm(work)
        floats = {i: late[i][0] - early[i][0] for i in early}
        for i, value in floats.items():
            count[i] += value == 0
        if level:
            length = max(span[1] for span in net.level(work, floats).values())
        ends.append(net.days.dates[length - 1])
    if progress is not None:
        progress(runs, runs)
    ends.sort()
    return Risk(ends[(runs - 1) // 2], ends[(4 * runs - 1) // 5],
                {i: n / runs for i, n in count.items()}, runs, seed, level)


@dataclass(frozen=True)
class Production:
    stage: str
    output: float  # quantity in the line's unit per crew per working day
    crew: str
    crews: int = 1


STAGES = ("excavation", "foundation", "frame", "masonry", "services", "plaster", "finishing")


def building(lines: list["Line"], production: list[Production], floors: int, *,
             curing_days: int, prop_days: int) -> tuple[Activity, ...]:
    """Conservative FS starter. Engineer supplies full working-day holds after concrete.

    Check curing against IS 456:2000 cl. 13.5.1 and formwork/props against cl. 11.3
    and 11.3.1. No strength, exposure, cement type, span or safe stripping time inferred.
    """
    _integer(floors, 1, 200, "number of floors")
    _integer(curing_days, 1, MAX_DAYS, "curing hold")
    _integer(prop_days, 1, MAX_DAYS, "prop hold")
    if (not isinstance(lines, (tuple, list)) or not isinstance(production, (tuple, list))
            or not 1 <= len(lines) == len(production) <= MAX_TASKS):
        raise DrawingError("Give one crew output and stage for each measured line.")
    groups = {stage: [] for stage in STAGES}
    for j, (line, rule) in enumerate(zip(lines, production), 1):
        if not isinstance(rule, Production) or rule.stage not in STAGES:
            raise DrawingError("Choose a building stage from excavation through finishing.")
        _name(rule.crew)
        _integer(rule.crews, 1, 1000000, "crews")
        _number(rule.output, 1e-9, 1e12, "output per crew per day")
        _number(getattr(line, "amount", None), 1e-9, 1e12, "measured quantity")
        _name(getattr(line, "text", None))
        groups[rule.stage].append((j, line, rule))
    result = []

    def add(code: str, days: int, name: str, needs: dict[str, int], wet: bool = False) -> None:
        _integer(days, 1, MAX_DAYS, code)
        if len(result) >= MAX_TASKS:
            raise DrawingError("Reduce the number of floors or lines to fit 1000 activities.")
        links = (Link(result[-1].id),) if result else ()
        result.append(Activity(code, days, name, links, needs, earthwork=wet))

    for floor in range(floors + 1):
        for stage in (STAGES[:2] if floor == 0 else STAGES[2:]):
            for j, line, rule in groups[stage]:
                capacity = Decimal(str(rule.output)) * rule.crews * (floors if floor else 1)
                days = math.ceil(Decimal(str(line.amount)) / capacity)
                add(f"L{floor}-{j}", days, line.text, {rule.crew: rule.crews},
                    stage == "excavation")
            if groups[stage] and stage in ("foundation", "frame"):
                hold = curing_days if not floor else max(curing_days, prop_days)
                name = "Curing hold" if not floor else "Curing and prop hold"
                add(f"L{floor}-hold", hold, name, {})
    return tuple(result)


def _iso(day: date | None) -> str:
    return day.isoformat() if day else ""


def _day(value: str) -> date | None:
    return date.fromisoformat(value) if value else None


def _settings(p: Project) -> dict:
    c = p.calendar
    return {"start": _iso(p.start), "weekdays": c.weekdays,
            "holidays": sorted(map(_iso, c.holidays)), "monsoon": sorted(map(_iso, c.monsoon)),
            "wet_output": c.wet_output, "limits": p.limits}


def _project(settings: dict, tasks: list[Activity]) -> Project:
    c = Calendar(tuple(settings["weekdays"]), frozenset(map(_day, settings["holidays"])),
                 frozenset(map(_day, settings["monsoon"])), settings["wet_output"])
    p = Project(_day(settings["start"]), tuple(tasks), c, settings["limits"])
    _Network(p)
    return p


def _pack(data: str) -> bytes:
    result = data.encode("utf-8")
    if len(result) > MAX_FILE:
        raise DrawingError("Reduce the exchange file to four million bytes or less.")
    return result


def _unpack(data: bytes) -> str:
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_FILE:
        raise DrawingError("Supply a non-empty schedule file of at most four million bytes.")
    return data.decode("utf-8-sig")


_HEADER = ("ID", "Name", "Days", "Links", "Resources", "NotBefore", "NotAfter", "Earthwork",
           "Three", "Project")
_BAD_FILE = (ValueError, TypeError, KeyError, IndexError, OverflowError, AttributeError,
             RecursionError, csv.Error, ET.ParseError)


def write_csv(project: Project) -> bytes:
    """UTF-8 with JSON for collections and project settings on the first activity."""
    _Network(project)
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(_HEADER)
    settings = json.dumps(_settings(project))
    for a in project.activities:
        edges = json.dumps([asdict(k) for k in a.links], ensure_ascii=False)
        if max(len(edges), len(settings)) > csv.field_size_limit():
            raise DrawingError("Use fewer calendar exceptions or links per CSV row.")
        writer.writerow((a.id, a.name, a.duration, edges, json.dumps(a.resources),
                         _iso(a.not_before), _iso(a.not_after), int(a.earthwork),
                         json.dumps(a.three), settings))
        settings = ""
    return _pack(stream.getvalue())


def read_csv(data: bytes) -> Project:
    try:
        rows = csv.reader(io.StringIO(_unpack(data), newline=""), strict=True)
        if tuple(next(rows, ())) != _HEADER:
            raise DrawingError("Use the column headings of a Plan2CAD schedule CSV.")
        tasks = []
        settings = None
        for code, name, days, links, needs, after, by, wet, three, meta in rows:
            if len(tasks) >= MAX_TASKS or wet not in ("0", "1") or (tasks and meta):
                raise DrawingError("Check the activity count, earthwork and project columns.")
            if not tasks:
                settings = json.loads(meta)
            raw_links = json.loads(links)
            if not isinstance(raw_links, list) or len(raw_links) > MAX_TASKS:
                raise DrawingError("Give a list of up to 1000 links in each CSV row.")
            edges = tuple(Link(**link) for link in raw_links)
            triple = json.loads(three)
            tasks.append(Activity(code, int(days), name, edges, json.loads(needs), _day(after),
                                  _day(by), wet == "1", None if triple is None else tuple(triple)))
        return _project(settings, tasks)
    except _BAD_FILE as exc:
        raise DrawingError("Check the dates, numbers and lists in the schedule CSV.") from exc


_NS = "http://schemas.microsoft.com/project"
_PREFIX = "Plan2CAD/1 "
# Exchange convention only: one project day is 08:00 to 16:00, eight hours.
_HOURS = 8


def _put(parent: ET.Element, key: str, value: object) -> None:
    ET.SubElement(parent, key).text = str(value)


def _calendar_xml(root: ET.Element, c: Calendar) -> None:
    cal = ET.SubElement(ET.SubElement(root, "Calendars"), "Calendar")
    _put(cal, "UID", 1)
    _put(cal, "Name", "Site")
    _put(cal, "IsBaseCalendar", 1)
    _put(cal, "BaseCalendarUID", -1)
    week = ET.SubElement(cal, "WeekDays")
    for n in range(1, 8):  # MSPDI Sunday = 1
        item = ET.SubElement(week, "WeekDay")
        _put(item, "DayType", n)
        working = (n + 5) % 7 in c.weekdays
        _put(item, "DayWorking", int(working))
        if working:
            shift = ET.SubElement(ET.SubElement(item, "WorkingTimes"), "WorkingTime")
            _put(shift, "FromTime", "08:00:00")
            _put(shift, "ToTime", "16:00:00")
    for holiday in sorted(c.holidays):
        item = ET.SubElement(week, "WeekDay")
        _put(item, "DayType", 0)
        _put(item, "DayWorking", 0)
        period = ET.SubElement(item, "TimePeriod")
        _put(period, "FromDate", f"{holiday}T00:00:00")
        _put(period, "ToDate", f"{holiday}T23:59:59")


def write_xml(project: Project) -> bytes:
    """MSPDI baseline. Native dates and durations show wet-day effects for this start."""
    plan = solve(project)
    root = ET.Element("Project", xmlns=_NS)
    _put(root, "SaveVersion", 14)
    _put(root, "Name", "Construction programme")
    _put(root, "ScheduleFromStart", 1)
    _put(root, "StartDate", f"{project.start}T08:00:00")
    _put(root, "FinishDate", f"{plan.finish}T16:00:00")
    _put(root, "CalendarUID", 1)
    _put(root, "DefaultStartTime", "08:00:00")
    _put(root, "DefaultFinishTime", "16:00:00")
    _put(root, "MinutesPerDay", _HOURS * 60)
    _put(root, "MinutesPerWeek", _HOURS * 60 * len(project.calendar.weekdays))
    _calendar_xml(root, project.calendar)
    tasks = ET.SubElement(root, "Tasks")
    ids = {a.id: j for j, a in enumerate(project.activities, 1)}
    for a in project.activities:
        task = ET.SubElement(tasks, "Task")
        t = plan.tasks[a.id]
        span = bisect_right(plan.days, t.finish) - bisect_left(plan.days, t.start)
        _put(task, "UID", ids[a.id])
        _put(task, "ID", ids[a.id])
        _put(task, "Name", a.name or a.id)
        _put(task, "Type", 1)  # fixed duration
        _put(task, "Start", f"{t.start}T08:00:00")
        _put(task, "Finish", f"{t.finish}T16:00:00")
        _put(task, "Duration", f"PT{span * _HOURS}H0M0S")
        _put(task, "DurationFormat", 7)
        extra = {"id": a.id, "unnamed": not a.name, "resources": a.resources, "three": a.three,
                 "earthwork": a.earthwork, "work": a.duration, "span": span}
        if ids[a.id] == 1:
            extra["project"] = _settings(project)
        if a.not_before or a.not_after:
            _put(task, "ConstraintType", 4 if a.not_before else 7)
            _put(task, "ConstraintDate", f"{a.not_before}T08:00:00" if a.not_before
                 else f"{a.not_after}T16:00:00")
        if a.not_after:
            _put(task, "Deadline", f"{a.not_after}T16:00:00")
        _put(task, "Notes", _PREFIX + json.dumps(extra))
        for link in a.links:
            edge = ET.SubElement(task, "PredecessorLink")
            _put(edge, "PredecessorUID", ids[link.predecessor])
            _put(edge, "Type", KINDS.index(link.kind))
            _put(edge, "LinkLag", link.lag * _HOURS * 600)  # tenths of a minute
            _put(edge, "LagFormat", 7)
    xml = ET.tostring(root, encoding="unicode", xml_declaration=True)
    if xml.count("<") > 160000:
        raise DrawingError("Use fewer calendar exceptions or links in the XML file.")
    return _pack(xml)


def _xml_date(value: str) -> date:
    return datetime.fromisoformat(value).date()


def _plain_settings(root: ET.Element) -> dict:
    """Read a single base week and single-day exclusions in a flat external file."""
    settings = _settings(Project(_xml_date(root.findtext("StartDate")), ()))
    calendars = root.findall("./Calendars/Calendar")
    if not calendars:
        return settings
    if (len(calendars) != 1 or root.find(".//Exception") is not None
            or root.find(".//WorkWeek") is not None):
        raise DrawingError("Use a single base calendar with holidays in WeekDays.")
    week = []
    seen = set()
    for item in calendars[0].findall("./WeekDays/WeekDay"):
        kind = int(item.findtext("DayType"))
        working = int(item.findtext("DayWorking"))
        if kind not in range(8) or working not in (0, 1) or (kind and kind in seen):
            raise DrawingError("Give each weekday once with a working flag of zero or one.")
        seen.add(kind)
        if kind == 0:
            start = _xml_date(item.findtext("./TimePeriod/FromDate"))
            if working or start != _xml_date(item.findtext("./TimePeriod/ToDate")):
                raise DrawingError("List non-working holidays one day at a time.")
            settings["holidays"].append(_iso(start))
        elif 1 <= kind <= 7 and working:
            week.append((kind + 5) % 7)
    if not set(range(1, 8)).issubset(seen):
        raise DrawingError("Supply all seven weekdays in the base calendar.")
    settings["weekdays"] = sorted(week)
    return settings


def read_xml(data: bytes) -> Project:
    """Read flat MSPDI tasks with whole working days and whole-day lags."""
    try:
        text = _unpack(data)
        if "\x00" in text or "<!" in text or text.count("<") > 160000:
            raise DrawingError("Use simple UTF-8 Project XML without declarations or entities.")
        root = ET.fromstring(text)
        if root.tag != "{" + _NS + "}Project":
            raise DrawingError("Select a Microsoft Project XML schedule.")
        for item in root.iter():
            item.tag = item.tag.removeprefix("{" + _NS + "}")
        if root.find(".//Assignment") is not None or root.findtext("ScheduleFromStart", "1") != "1":
            raise DrawingError("Use a forward schedule without external resource assignments.")
        native = _plain_settings(root)
        minutes = int(root.findtext("MinutesPerDay", str(_HOURS * 60)))
        _integer(minutes, 1, 1440, "minutes per day")
        rows = root.findall("./Tasks/Task")
        if len(rows) > MAX_TASKS + 1:
            raise DrawingError("Reduce the XML file to 1000 activities.")
        settings = None
        ids, records = {}, []
        for row in rows:
            uid = row.findtext("UID")
            if uid == "0" and row.findtext("Summary") == "1":
                continue
            if not uid or uid in ids or row.findtext("Summary") == "1":
                raise DrawingError("Use distinct task UIDs and omit summary activities.")
            notes = row.findtext("Notes", "")
            meta = json.loads(notes[len(_PREFIX):]) if notes.startswith(_PREFIX) else {}
            if "project" in meta:
                if settings is not None:
                    raise DrawingError("Keep project settings on just one task.")
                settings = meta["project"]
                if (settings["start"] != native["start"]
                        or sorted(settings["weekdays"]) != native["weekdays"]
                        or sorted(settings["holidays"]) != sorted(native["holidays"])):
                    raise DrawingError("Reconcile the XML calendar with the project notes.")
            ids[uid] = meta.get("id", uid)
            records.append((row, ids[uid], meta))
        tasks = []
        for row, code, meta in records:
            duration = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:0S)?", row.findtext("Duration"))
            if not duration:
                raise DrawingError("Use whole working days in the XML durations.")
            h, m = duration.groups(default="0")
            span, remainder = divmod(int(h) * 60 + int(m), minutes)
            if remainder or span != meta.get("span", span):
                raise DrawingError("Check the whole-day durations and any changed task notes.")
            links = []
            for edge in row.findall("PredecessorLink"):
                lag, part = divmod(int(edge.findtext("LinkLag", "0")), minutes * 10)
                kind = int(edge.findtext("Type", "1"))
                if part or kind not in range(4) or edge.findtext("LagFormat", "7") != "7":
                    raise DrawingError("Use FS, SS, FF or SF links with lag in whole days.")
                links.append(Link(ids[edge.findtext("PredecessorUID")], KINDS[kind], lag))
            release = due = None
            constraint = row.findtext("ConstraintType", "0")
            if constraint == "4":
                release = _xml_date(row.findtext("ConstraintDate"))
            elif constraint == "7":
                due = _xml_date(row.findtext("ConstraintDate"))
            elif constraint != "0":
                raise DrawingError("Use only start-no-earlier or finish-no-later constraints.")
            if row.findtext("Deadline"):
                deadline = _xml_date(row.findtext("Deadline"))
                due = min(deadline, due) if due else deadline
            name = "" if meta.get("unnamed") else row.findtext("Name", "")
            triple = meta.get("three")
            tasks.append(Activity(code, meta.get("work", span), name, tuple(links),
                                  meta.get("resources", {}), release, due,
                                  meta.get("earthwork", False),
                                  None if triple is None else tuple(triple)))
        return _project(settings or native, tasks)
    except _BAD_FILE as exc:
        raise DrawingError("Check the tasks, dates and links in the Project XML file.") from exc



def _fold(line: str) -> str:
    parts = []
    size = 0
    for char in line:
        width = len(char.encode("utf-8"))
        if size + width > 75:
            parts.append("\r\n ")
            size = 1
        parts.append(char)
        size += width
    return "".join(parts)


def write_ical(plan: Programme, project_id: str) -> bytes:
    """RFC 5545 all-day events, with stable UIDs scoped to the caller's project code."""
    _name(project_id)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Plan2CAD//Schedule//EN"]
    for a in plan.project.activities:
        t = plan.tasks[a.id]
        uid = uuid5(NAMESPACE_URL, project_id + "\n" + a.id)
        summary = (a.name or a.id).replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;")
        end = t.finish + timedelta(days=1)
        lines.extend(["BEGIN:VEVENT", f"UID:{uid}@plan2cad", f"DTSTAMP:{stamp}",
                      "DTSTART;VALUE=DATE:" + t.start.isoformat().replace("-", ""),
                      "DTEND;VALUE=DATE:" + end.isoformat().replace("-", ""),
                      "SUMMARY:" + summary, "END:VEVENT"])
    lines.append("END:VCALENDAR")
    return _pack("".join(_fold(line) + "\r\n" for line in lines))


def draw(plan: Programme, risk: Risk | None = None) -> Drawing:
    """Bar sheets with event-to-event links and a separate full dates table."""
    tasks = {a.id: a for a in plan.project.activities}
    if risk and (risk.criticality.keys() != tasks.keys() or risk.levelled != plan.levelled):
        raise DrawingError("Use simulation results for the same activities and levelling choice.")
    ids = list(plan.tasks)
    start = plan.days[0]
    length = (plan.finish - start).days + 1
    colors = {"CRITICAL": 1, "NEAR": 30, "WORK": 5, "LINK": 8, "GRID": 9}
    bars = {i: (180 * (t.start - start).days / length,
                180 * ((t.finish - start).days + 1) / length) for i, t in plan.tasks.items()}
    sheets = []
    for offset in range(0, len(ids), 24):
        group = ids[offset:offset + 24]
        rows = {i: (len(group) - j) * 9 for j, i in enumerate(group)}
        top = 9 * len(group) + 5
        d = Drawing((-64, 0, 192, top + 12), "Construction programme", graph=True, colors=colors)
        sheets.append(d)
        for day in sorted({round((length - 1) * n / 5) for n in range(6)}):
            x = day * 180 / length
            d.line([(x, 4), (x, top)], "GRID", "#dfe3e8", 0.12)
            d.text((x, top + 5), str(start + timedelta(days=day)), "TEXT", 2, color=SOFT)
        for i, y in rows.items():
            a = tasks[i]
            for link in a.links:
                p = link.predecessor
                x = bars[p][link.kind[0] == "F"]
                target = bars[i][link.kind[1] == "F"]
                if p in rows:
                    mid = y + 4.5
                    d.line([(x, rows[p]), (x, mid), (target, mid), (target, y + 1.6)],
                           "LINK", SOFT, 0.23)
                    d.line([(target - 0.8, y + 2.7), (target, y + 1.5),
                            (target + 0.8, y + 2.7)], "LINK", SOFT, 0.23)
                else:
                    d.text((target, y + 3.5), f"From {p[:12]}", "LINK", 1.7, color=SOFT)
        for i, y in rows.items():
            layer, color = "WORK", "#246792"
            if i in plan.critical:
                layer, color = "CRITICAL", "#b3261e"
            elif i in plan.near_critical:
                layer, color = "NEAR", "#a56100"
            left, right = bars[i]
            d.line([(left, y), (right, y)], layer, color, 2.7)
            title = f"{i}  {tasks[i].name}".strip()
            d.text((-3, y), title if len(title) <= 29 else title[:26] + "...", "TEXT",
                   2, align="right", color=color)
        d.table("Finish", None, [["Before levelling", str(plan.baseline_finish)],
                                 ["As drawn", str(plan.finish)],
                                 ["Added working days", plan.extension]])
        d.notes.append(f"Red is critical, amber has up to {plan.near_days} working days of float. "
                       "Float and criticality are before resource levelling. "
                       "A construction engineer must check sequencing and concrete holds.")
        if plan.levelled:
            d.check(not plan.extension, f"Levelling adds {plan.extension} working days",
                    "Least total float first, then activity code. Check alternatives.")
        elif plan.project.limits:
            d.check(None, "Resource limits have not been applied", "Run with levelling enabled.")
    d = sheets[0]
    d.pages = sheets[1:]
    if risk:
        d.table("Finish uncertainty", None, [["P50", str(risk.p50)], ["P80", str(risk.p80)],
                                              ["Trials", risk.runs], ["Seed", risk.seed]])
        d.notes.append("Independent triangular durations, rounded to whole working days.")
    rows = []
    for i, t in plan.tasks.items():
        links = ", ".join(f"{k.predecessor} {k.kind} {k.lag:+d}" for k in tasks[i].links)
        rows.append([i, tasks[i].name, links, str(t.start), str(t.finish), str(t.early_start),
                     str(t.early_finish), str(t.late_start), str(t.late_finish), t.total_float,
                     t.free_float, t.delay, f"{risk.criticality[i]:.1%}" if risk else "-"])
    d.table("Programme and baseline float in working days",
            ["ID", "Activity", "Links", "Start", "Finish", "ES", "EF", "LS", "LF", "Total",
             "Free", "Shift", "Critical share"], rows)
    d.tables[-1]["wide"] = True
    return d

