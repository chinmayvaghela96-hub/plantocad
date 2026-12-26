"""Contractor's cash requirement in rupees. All settlement arithmetic is in paise."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from ..model import DrawingError
from ..site.drawing import SOFT, Drawing, number
from .schedule import MAX_DAYS, Programme, _integer, _number


@dataclass(frozen=True)
class Cost:
    amount: float
    loading: str = "even"  # even, front or end


@dataclass(frozen=True)
class Terms:
    advance_percent: float
    retention_percent: float
    bill_days: int  # calendar days from project start
    delay_days: int  # from each bill
    release_days: int  # from the last bill payment


@dataclass(frozen=True)
class Bill:
    issued: date
    paid: date
    gross: float
    recovered: float
    retained: float
    net: float


@dataclass(frozen=True)
class Point:
    day: date
    spent: float
    received: float
    cost_to_date: float
    paid_to_date: float
    balance: float


@dataclass
class CashFlow:
    terms: Terms
    total: float
    advance: float
    retention: float
    release: date
    bills: list[Bill]
    curve: list[Point]
    peak_need: float
    peak_date: date


def _share(total: int, part: int, whole: int) -> int:
    """Round the cumulative entitlement half up, leaving no residual at completion."""
    return (2 * total * part + whole) // (2 * whole)


def _spread(value: int, count: int, loading: str):
    # Assumed profiles: equal weights or integer steps from n to 1 (reverse for end).
    total = count if loading == "even" else count * (count + 1) // 2
    weight = last = 0
    for index in range(count):
        weight += {"even": 1, "front": count - index, "end": index + 1}[loading]
        amount = _share(value, weight, total)
        yield amount - last
        last = amount


def _later(day: date, days: int) -> date:
    if day.toordinal() + days > date.max.toordinal():
        raise DrawingError("Choose payment dates within year 9999.")
    return day + timedelta(days=days)


def solve(plan: Programme, costs: dict[str, Cost], terms: Terms) -> CashFlow:
    """Bill at cost, reclaim advance pro rata, measure the deficit after each day's receipts."""
    if not isinstance(plan, Programme) or not isinstance(terms, Terms):
        raise DrawingError("Supply a solved programme and payment terms.")
    if not isinstance(costs, dict) or costs.keys() != plan.tasks.keys():
        raise DrawingError("Enter one cost for each activity, including zero for unpaid holds.")
    for percent in (terms.advance_percent, terms.retention_percent):
        _number(percent, 0, 100, "percentage")
    advance_rate = Decimal(str(terms.advance_percent))
    retention_rate = Decimal(str(terms.retention_percent))
    if advance_rate + retention_rate > 100:
        raise DrawingError("Keep advance and retention together at or below 100 per cent.")
    _integer(terms.bill_days, 1, MAX_DAYS, "billing interval")
    _integer(terms.delay_days, 0, MAX_DAYS, "payment delay")
    _integer(terms.release_days, 0, MAX_DAYS, "retention release delay")
    out = defaultdict(int)
    for key, t in plan.tasks.items():
        cost = costs[key]
        if not isinstance(cost, Cost) or cost.loading not in ("even", "front", "end"):
            raise DrawingError(f"Choose even, front or end loading for {key}.")
        _number(cost.amount, 0, 1e12, key)
        paise = Decimal(str(cost.amount)) * 100
        if paise != int(paise):
            raise DrawingError(f"Enter the cost of {key} to the nearest paise.")
        first = bisect_left(plan.days, t.start)
        last = bisect_right(plan.days, t.finish)
        for j, amount in enumerate(_spread(int(paise), last - first, cost.loading), first):
            out[plan.days[j]] += amount
    total = sum(out.values())
    if not 0 < total <= 10**15:
        raise DrawingError("Enter positive total costs of at most ten trillion rupees.")

    # Split once at project level. Apportion retention from the unrecovered balance
    # so that even a one-paise bill cannot have two deductions against that paise.
    advance = int(Decimal(total) * advance_rate / 100 + Decimal("0.5"))
    combined = int(Decimal(total) * (advance_rate + retention_rate) / 100 + Decimal("0.5"))
    retention = combined - advance
    start = plan.project.start
    incoming = defaultdict(int)
    incoming[start] = advance
    gross_by_date = defaultdict(int)
    for day, amount in out.items():
        period = (day - start).days // terms.bill_days
        offset = min((period + 1) * terms.bill_days - 1, (plan.finish - start).days)
        gross_by_date[_later(start, offset)] += amount
    bills = []
    billed = recovered = held = 0
    for issued, gross in sorted(gross_by_date.items()):
        billed += gross
        repay = _share(advance, billed, total) - recovered
        recovered += repay
        keep = _share(retention, billed - recovered, max(1, total - advance)) - held
        held += keep
        paid = _later(issued, terms.delay_days)
        net = gross - repay - keep
        incoming[paid] += net
        bills.append(Bill(issued, paid, gross / 100, repay / 100, keep / 100, net / 100))
    release = _later(bills[-1].paid, terms.release_days)
    incoming[release] += held
    spent = received = peak = 0
    peak_date = start
    curve = []
    for day in sorted(out.keys() | incoming.keys() | gross_by_date.keys()):
        spent += out[day]
        received += incoming[day]
        if spent - received > peak:
            peak, peak_date = spent - received, day
        curve.append(Point(day, out[day] / 100, incoming[day] / 100, spent / 100,
                           received / 100, (received - spent) / 100))
    return CashFlow(terms, total / 100, advance / 100, held / 100, release, bills,
                    curve, peak / 100, peak_date)


def draw(flow: CashFlow) -> Drawing:
    d = Drawing((-39, -16, 212, 126), "Cash flow in rupees", graph=True,
                colors={"SPENT": 1, "RECEIVED": 5, "GRID": 9})
    start = flow.curve[0].day
    length = (flow.curve[-1].day - start).days + 1
    for n in range(6):
        y = n * 20
        d.line([(0, y), (200, y)], "GRID", "#dfe3e8", 0.13)
        d.text((-2, y), number(flow.total * n / 5), "TEXT", 2, align="right", color=SOFT)
    for t in sorted({round((length - 1) * n / 5) for n in range(6)}):
        x = 200 * (t + 1) / length
        d.text((x, -6), str(_later(start, t)), "TEXT", 2, color=SOFT)
    for layer, color, label, x0 in (("SPENT", "#b34223", "Cumulative cost", 0),
                                     ("RECEIVED", "#1559a0", "Cumulative receipts", 94)):
        points = [(0, 0)]
        for p in flow.curve:
            x = 200 * ((p.day - start).days + 1) / length
            value = p.cost_to_date if layer == "SPENT" else p.paid_to_date
            points.extend([(x, points[-1][1]), (x, 100 * value / flow.total)])
        d.line(points, layer, color, 0.55, dash=layer == "RECEIVED")
        d.text((x0, 114), label, "TEXT", 3, color=color, align="left")
    d.table("Funding", None, [["Total cost", number(flow.total)], ["Advance", number(flow.advance)],
                              ["Retention", number(flow.retention)], ["Release", str(flow.release)],
                              ["Peak need", number(flow.peak_need)], ["On", str(flow.peak_date)]])
    d.table("Running bills in rupees", ["Issued", "Paid", "Gross", "Recovery", "Held", "Net"],
            [[str(b.issued), str(b.paid), b.gross, b.recovered, b.retained, b.net]
             for b in flow.bills], digits=2)
    d.tables[-1]["wide"] = True
    d.notes.append("Bills equal cost. Peak need is after same-day receipts, before financing. "
                   "Check terms, taxes and actual payment dates with the contract administrator.")
    return d

