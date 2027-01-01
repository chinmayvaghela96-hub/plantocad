"""Set the simulation from what a video shows of the junction, and test it on other minutes.

One number is fitted: how close drivers follow each other, which decides how fast a queue drains.
The first half of the video sets it, and the second half, which the fit has never seen, tells
whether the simulation then waits and queues like the road does. Too little traffic or too short
a video gives no fit, and that is said.
"""

import math
import statistics

import numpy as np

from . import design, traffic

GAPS = (0.7, 0.8, 0.9, 1.0, 1.12, 1.26, 1.42, 1.6)
SEEDS = 2
GEH = 5.0  # the usual border for two flows that agree
FREE = 60.0  # metres of road that must be in the picture to see how fast people drive freely


def geh(a: float, b: float) -> float:
    """How far two hourly flows are apart, as traffic engineers measure it."""
    return math.sqrt(2 * (a - b) ** 2 / (a + b)) if a + b else 0.0


def signal_today(option: dict, seen: dict | None, arms: list[int], roads: int) -> dict | None:
    """The signal of today as seen in the video: every road's green lasts until the next begins."""
    if option["control"] != "signal" or not seen or seen.get("together"):
        return None
    known = sorted((r["start"], arm) for r, arm in zip(seen["roads"], arms) if r)
    if len(known) != roads or roads < 2:
        return None
    lost, greens = traffic.YELLOW + traffic.ALL_RED, {}
    spare = {}
    for n, (start, arm) in enumerate(known):
        after = known[n + 1][0] if n + 1 < len(known) else seen["cycle"]
        greens[arm] = round(after - start - lost, 1)
        shown = next(r["green"] for r, a in zip(seen["roads"], arms) if r and a == arm)
        spare[arm] = greens[arm] - shown
    # People walk while all traffic stands. That time lies in the longest stretch without
    # vehicles; without one as long, the signal has no such time.
    walk = float(option.get("walk") or 0)
    if walk:
        arm = max(spare, key=spare.get)
        if spare[arm] >= walk and greens[arm] - walk - traffic.ALL_RED >= 5:
            greens[arm] = round(greens[arm] - walk - traffic.ALL_RED, 1)
        else:
            walk = 0
    if min(greens.values()) < 5:
        return None
    return {**option, "walk": walk, "phases": "each",
            "greens": [greens[arm] for arm in sorted(greens)], "cycle": round(seen["cycle"])}


def _counts(counts: list[dict], arms: list[int], seen: list[dict], minutes: float) -> list[dict]:
    """The traffic of these minutes as an hour; roads that were not filmed keep their numbers."""
    out = [dict(c) for c in counts]
    for arm, road in zip(arms, seen):
        out[arm] |= {k: v * 60 / minutes for k, v in road["kinds"].items()}
    return out


def _pairs(arms: list[int], seen: list[dict], result: dict) -> list[dict]:
    """Seen beside simulated, for every road and figure that the video could show."""
    found = {a["arm"]: a for a in result["arms"]}
    out = []
    for arm, road in zip(arms, seen):
        sim = found.get(arm)
        if sim is None or road["vehicles"] < 10:
            continue
        apart = geh(road["hour"], sim["through"])
        out.append({"arm": arm, "what": "flow", "seen": road["hour"], "simulated": sim["through"],
                    "off": round(apart, 1), "good": apart < GEH, "share": apart / GEH})
        room = max(0.7, 0.15 * road["rush"])
        gap = sim["rush"] - road["rush"]
        out.append({"arm": arm, "what": "rush", "seen": road["rush"], "simulated": sim["rush"],
                    "off": round(abs(gap), 1), "good": abs(gap) <= room, "share": abs(gap) / room})
        if sim["stopped"] is not None and road["stopped"] is not None:
            gap = sim["stopped"] - road["stopped"]
            # Some stand hidden all the time, so what is seen is a tenth or so too short.
            room = max(5.0, (0.35 if gap > 0 else 0.2) * road["stopped"])
            out.append({"arm": arm, "what": "stopped", "seen": road["stopped"],
                        "simulated": sim["stopped"], "off": round(abs(gap), 1),
                        "good": abs(gap) <= room, "share": abs(gap) / room})
        if road["queue"] is not None and not road["beyond"] and road["view"] > 25:
            room = max(8.0, 0.25 * road["queue"])
            gap = sim["queue"] - road["queue"]
            out.append({"arm": arm, "what": "queue", "seen": road["queue"],
                        "simulated": sim["queue"], "off": round(abs(gap)),
                        "good": abs(gap) <= room, "share": abs(gap) / room})
    return out


def _error(pairs: list[dict]) -> float:
    """One wild figure must not decide alone, so each counts for no more than three borders."""
    return statistics.fmean(min(p["share"], 3.0) ** 2 for p in pairs) if pairs else math.inf


def fit(place: dict, today: dict, counts: list[dict], seen: dict, arms: list[int],
        progress=None) -> dict:
    """``seen`` comes from ``observe.whole``; ``arms`` says on which road each line lies."""
    tell = progress or (lambda part: None)
    notes: list[str] = []
    halves = seen.get("halves")
    # Only the first half may set anything, or the second would be no test.
    first = (seen.get("signal_first") if halves else None) or seen.get("signal")
    late = bool(halves and seen.get("signal") and not seen.get("signal_first"))
    own = signal_today(today, first, arms, sum(a["lanes_in"] > 0 for a in place["arms"]))
    if own and late:
        notes.append("The signal times come from the whole video: half of it is too short to show "
                     "them. The test on the second half is that much weaker.")
    if own and today.get("walk") and not own["walk"]:
        notes.append("The video shows no time in which all traffic stands for people to walk, so "
                     "the signal of today is simulated without it.")
    option = own or today
    if today["control"] == "signal" and not own:
        notes.append(
            "The video shows no signal cycle that repeats for every road, so the green times are "
            "those of the page. Check them." if not seen.get("signal") else
            f"The signal repeats every {seen['signal']['cycle']:.0f} seconds, but some roads "
            "drive together, so the green times are those of the page. Check them.")
    plan = design.layout(place["arms"], option)
    minutes = seen["seconds"] / 60
    use, long = (halves[0], minutes / 2) if halves else (seen["roads"], minutes)
    views = [None] * len(place["arms"])
    for arm, road in zip(arms, seen["roads"]):
        views[arm] = road["view"]
    fast = [r["speed"] / 3.6 for r in use if r["speed"] and (r["view"] or 0) >= FREE]
    speed = float(np.clip(statistics.median(fast), 6, 22)) if fast else traffic.SPEED

    mine = _counts(counts, arms, use, long)
    jobs = [(plan, mine, option, {"gap": g, "speed": speed}) for g in GAPS]
    results = traffic.simulate(jobs, SEEDS, lambda p: tell(0.8 * p), film=False, views=views)
    every = [_pairs(arms, use, r) for r in results]
    errors = np.array([_error(p) for p in every])
    base = {"speed": round(speed, 1), "minutes": round(minutes, 1), "signal": own is not None,
            "option": option, "notes": notes, "tested": False, "good": False}
    if not every[0]:
        notes.append("Too few vehicles were seen to set the simulation. It drives as usual.")
        return base | {"gap": 1.0, "fitted": False, "pairs": [], "range": None}
    order = np.argsort(errors, kind="stable")
    best = int(order[0])
    near = [GAPS[n] for n in range(len(GAPS)) if errors[n] <= errors[best] + 0.15]
    spread = float(errors.max() - errors.min())
    fitted = spread > 0.2 and len(near) < len(GAPS) - 1
    gap = 1.0
    if fitted:
        gap = GAPS[best]
        if 0 < best < len(GAPS) - 1:  # the lowest point of the curve through its neighbours
            x, y = np.log(GAPS[best - 1:best + 2]), errors[best - 1:best + 2]
            a, b, _ = np.polyfit(x, y, 2)
            if a > 0:
                gap = float(np.exp(np.clip(-b / 2 / a, x[0], x[2])))
        else:
            notes.append("The best fit lies at the end of what was tried. Check the count, the "
                         "signal times and the road sizes.")
    else:
        notes.append("The queues in the video are too short to tell how drivers follow each "
                     "other. The simulation drives as usual.")
    driver = {"gap": round(gap, 2), "speed": speed}
    other, span = (halves[1], minutes / 2) if halves else (use, long)
    final = traffic.simulate([(plan, _counts(counts, arms, other, span), option)], 3,
                             lambda p: tell(0.8 + 0.2 * p), film=False, driver=driver,
                             views=views)[0]
    pairs = _pairs(arms, other, final)
    if not halves:
        notes.append("The video is shorter than 10 minutes, so all of it was needed for the fit "
                     "and nothing was left to test it on.")
    if any(r["beyond"] for r in seen["roads"]):
        names = ", ".join(chr(65 + a) for a, r in zip(arms, seen["roads"]) if r["beyond"])
        notes.append(f"The queue on road {names} ran out of the picture. More vehicles may want "
                     "to come through there than were counted.")
    # Most figures within their border, and none more than twice as far off.
    good = (bool(pairs) and sum(p["good"] for p in pairs) >= 0.8 * len(pairs)
            and all(p["share"] <= 2 for p in pairs))
    return base | {"gap": driver["gap"], "fitted": fitted, "pairs": [
        {k: v for k, v in p.items() if k != "share"} for p in pairs],
        "range": [near[0], near[-1]] if fitted else None,
        "tested": bool(halves), "good": good}
