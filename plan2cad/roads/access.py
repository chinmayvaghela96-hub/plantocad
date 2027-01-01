"""How people on foot get over a junction: how far, how long they wait, and whether there is a
time in the signal at which nobody drives over the crossing.

Measured on the layout and the signal, for one walking speed that is slower than most people walk.
"""

import math

from .design import ALL_RED, SETBACK, YELLOW, Layout, movements

WALK = 1.0  # metres a second
REFUGE = 1.2  # a median this wide lets people wait half way
START = 3.0  # seconds until everybody at the kerb has set off
MANY = 50  # people an hour from which a road without a time to cross is named as a fault


def stretch(plan: Layout, number: int) -> tuple[float, float]:
    """Kerb to kerb at the crossing, and the longest part of it without a place to wait."""
    arm = plan.arms[number]
    near = arm.mouth + SETBACK
    coming, going = arm.outer_in(near), arm.outer_out(near)
    if arm.median >= REFUGE:
        half = arm.median / 2
        return coming + going, max(coming, going) - half
    return coming + going, coming + going


def walk_time(plan: Layout) -> float:
    """Seconds that a green for all people on foot needs at this junction."""
    longest = max(stretch(plan, n)[1] for n in range(len(plan.arms)))
    return float(math.ceil(START + longest / WALK))


def slips(plan: Layout, number: int) -> bool:
    """Does a left turn without a red drive over this crossing, out of the road or into it?"""
    return any(plan.arms[i].free_left and kind == "left" and number in (i, j)
               for i, ways in movements(plan).items() for j, kind in ways)


def _phases(plan: Layout, signal, number: int) -> list[tuple[float, str]]:
    """The cycle as somebody at this crossing sees it: free, turning traffic only, or blocked.
    ``signal`` is a ``traffic.Program``."""
    moves, out = movements(plan), []
    lost = YELLOW + ALL_RED
    slip = slips(plan, number)
    for group, green in zip(signal.groups, signal.greens):
        state = "free"
        for arm, kind in group:
            if kind == "left" and plan.arms[arm].free_left:
                continue  # below, as it drives in every phase
            over = arm == number or any(j == number and k == kind for j, k in moves[arm])
            if over:
                straight = arm == number or kind == "straight"
                state = "blocked" if straight or state == "blocked" else "turning"
        if state == "free" and slip:
            state = "turning"
        out.append((green + lost, state))
    if signal.walk:
        out.append((signal.walk + ALL_RED, "free"))
    return out


def _wait(phases: list[tuple[float, str]], good: tuple, need: float) -> float | None:
    """Average wait for a time in the signal that is long enough to walk over."""
    cycle = sum(p[0] for p in phases)
    if all(state in good for _, state in phases):
        return 0.0
    first = next(n for n, (_, state) in enumerate(phases) if state not in good)
    windows, run, gap, before = [], 0.0, 0.0, []
    for seconds, state in phases[first:] + phases[:first]:
        if state in good:
            run += seconds
            continue
        if run:
            windows.append(run)
            before.append(gap)
            run = gap = 0.0
        gap += seconds
    if run:
        windows.append(run)
        before.append(gap)
    # Only the start of a window is of use: who sets off later is still on the road at its end.
    use = [max(0.0, w - need) for w in windows]
    if not any(use):
        return None
    waits, wait = 0.0, 0.0
    order = [n for n, u in enumerate(use) if u]
    for k, n in enumerate(order):
        after = order[(k + 1) % len(order)]
        # From the last useful second of this window to the start of the next useful one.
        steps, wait = n, windows[n] - use[n]
        while True:
            steps = (steps + 1) % len(windows)
            wait += before[steps]
            if steps == after:
                break
            wait += windows[steps]
        waits += wait * wait / 2
    return waits / cycle


def walking(plan: Layout, signal) -> list[dict]:
    """The crossing of every road, for the page and the reports."""
    out = []
    for n, arm in enumerate(plan.arms):
        whole, longest = stretch(plan, n)
        need = START + longest / WALK
        row = {"arm": n, "width": round(whole, 1), "stretch": round(longest, 1),
               "need": round(need), "refuge": arm.median >= REFUGE, "wait": None, "free": False,
               "footpath": round(arm.footpath, 1),
               "slip": slips(plan, n)}
        if signal:
            phases = _phases(plan, signal, n)
            free = _wait(phases, ("free",), need)
            wait = free if free is not None else _wait(phases, ("free", "turning"), need)
            row |= {"wait": None if wait is None else round(wait), "free": free is not None}
        out.append(row)
    return out


def words(row: dict, control: str) -> str:
    """One crossing in a sentence."""
    text = f"{row['width']:g} m from kerb to kerb"
    if row["refuge"]:
        text += f" with a place to wait half way, {row['stretch']:g} m at a time"
    if control != "signal":
        return text + "; no signal holds the traffic, so people need a gap in it"
    if row["wait"] is None:
        return text + f"; the signal never leaves the {row['need']} s needed to walk over"
    return text + (f"; about {row['wait']} s of waiting, then "
                   + ("nobody drives over it" if row["free"] else
                      "only turning vehicles, which must give way"))
