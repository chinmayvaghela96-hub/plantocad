"""Find a better junction: say what is wrong today, try many designs, keep the best.

Nothing is guessed by a model. Every design is laid out to scale and driven through by the same
simulated traffic, so each number shown was measured.
"""

import copy

import shapely

from ..model import DrawingError
from . import access, design, streets, traffic

KEEP = 8  # signal designs that are simulated, the most promising by calculation
GROWTH = (1.05, 1.1, 1.15, 1.2, 1.3, 1.4, 1.5, 1.75, 2.0)  # more traffic that is tried
NEAR = 1.10  # a cheaper design wins when its delay is within a tenth of the best
LETTER = "ABCDEF"


def _pcu(count: dict) -> float:
    return sum(traffic.PCU[k] * float(count.get(k, 0)) for k in traffic.KINDS)


def _ready(place: dict, option: dict, before) -> dict | None:
    """The layout of one design with what it costs, or nothing if it cannot be laid out."""
    try:
        plan = design.layout(place["arms"], option)
    except DrawingError:
        return None
    hit = design.conflicts(plan, place["buildings"])
    old = {str(c["outline"]) for c in design.conflicts(before, place["buildings"])}
    ground = shapely.union_all([before.road, before.footpaths])
    return {
        "option": option, "plan": plan,
        "houses": sum(str(c["outline"]) not in old for c in hit),
        "land": max(0.0, shapely.union_all([plan.road, plan.footpaths]).difference(ground).area),
        "paving": max(0.0, plan.road.difference(before.road).area),
    }


def designs(place: dict, today: dict, counts: list[dict]) -> list[dict]:
    """Designs worth simulating for this traffic, all of which fit the ground."""
    arms = place["arms"]
    before = design.layout(arms, today)
    weight = {i: _pcu(counts[i]) / max(1, a["lanes_in"]) for i, a in enumerate(arms)
              if a["lanes_in"] and _pcu(counts[i])}
    order = sorted(weight, key=weight.get, reverse=True)
    wider = [[], order[:1], order[:2], order]
    base = {**copy.deepcopy(today), "greens": None, "timing": "auto"}

    def change(extra, free):
        return [{"extra": int(i in extra), "free_left": bool(free and i in weight)}
                for i in range(len(arms))]

    signals, seen = [], set()
    for extra in wider:
        for free in (False, True):
            for phases in ("opposite", "each"):
                key = tuple(sorted(extra)), free, phases
                if key in seen:
                    continue
                seen.add(key)
                made = _ready(place, {**base, "control": "signal", "phases": phases,
                                      "arms": change(extra, free)}, before)
                if made:
                    made["load"] = traffic.program(made["plan"], counts, made["option"]).load
                    signals.append(made)
    enough = [s for s in signals if s["load"] < 0.92]
    signals = sorted(enough, key=lambda s: (s["houses"], s["land"], s["load"])) if len(
        enough) >= KEEP else sorted(signals, key=lambda s: (s["houses"], s["load"]))
    out = signals[:KEEP]
    island = float(today.get("island") or 8)
    for radius, ring, extra in ((island, 2, []), (max(island, 12), 2, order[:2]),
                                (max(island, 15), 3, order)):
        out.append(_ready(place, {**base, "control": "roundabout", "island": radius,
                                  "ring_lanes": ring, "arms": change(extra, False)}, before))
    if sum(map(_pcu, counts)) < 900:
        out.append(_ready(place, {**base, "control": "none", "arms": change([], False)}, before))
    out = [d for d in out if d and not _same(d["option"], today)]
    clear = [d for d in out if not d["houses"]]
    return clear or out


def _same(option: dict, today: dict) -> bool:
    """Whether a design is only today's junction under another name. Green times are a change."""
    keys = ["control"] + (["island", "ring_lanes"] if option["control"] == "roundabout" else [])
    if option["control"] == "signal" or any(option.get(k) != today.get(k) for k in keys):
        return False
    return len(option["arms"]) == len(today["arms"]) and all(
        a.get("extra", 0) == b.get("extra", 0)
        and bool(a.get("free_left")) == bool(b.get("free_left"))
        and all(a.get(k) == b.get(k) for k in (
            "lanes_in", "lanes_out", "lane_width", "median", "footpath", "street"))
        for a, b in zip(option["arms"], today["arms"]))


def flaws(place: dict, today: dict, plan, counts: list[dict], result: dict,
          people: list[int | None] | None = None) -> list[str]:
    """What the simulation and the numbers show to be wrong with the junction as it is.
    ``people``: how many an hour walk over every road, where that is known."""
    out = []
    if result["overloaded"]:
        out.append(f"The junction is too full: {result['wanted']} vehicles an hour arrive and "
                   f"{result['through']} get through.")
    for arm in sorted(result["arms"], key=lambda a: -a["delay"]):
        name = f"Road {LETTER[arm['arm']]} ({arm['name']})"
        if arm["beyond"] or arm["queue"] > 90:
            length = f"more than {arm['queue'] // 10 * 10}" if arm["beyond"] else arm["queue"]
            wait = "over 5 minutes" if arm["delay"] > 300 else f"{arm['delay']:.0f} seconds"
            out.append(f"{name}: the queue is {length} m long and drivers lose {wait}.")
        elif arm["delay"] > 55:
            out.append(f"{name}: drivers lose {arm['delay']:.0f} seconds each.")
    moves, demand = design.movements(plan), traffic.flows(plan, counts)
    for i, ways in moves.items():
        turns = design.lane_turns(plan, i)
        right = sum(sum(demand[i, j].values()) for j, kind in ways if kind == "right")
        alone = any(t == {"right"} for t in turns)
        if right >= 120 and not alone and len(ways) > 1:
            out.append(f"Road {LETTER[i]}: {right:.0f} vehicles an hour turn right from a lane "
                       "shared with other traffic, so they hold it up.")
    need = {i: _pcu(counts[i]) / a["lanes_in"] for i, a in enumerate(place["arms"])
            if a["lanes_in"] and _pcu(counts[i])}
    if (today["control"] == "signal" and today.get("timing") == "equal"
            and not today.get("greens") and today.get("phases", "each") == "each"
            and len(need) > 1):
        most, least = max(need, key=need.get), min(need, key=need.get)
        if need[most] > 1.4 * need[least]:
            out.append(f"Every road gets the same green, but a lane of road {LETTER[most]} carries "
                       f"{need[most] / need[least]:.1f} times the traffic of road {LETTER[least]}.")
    whole = sum(map(_pcu, counts))
    if today["control"] == "none" and whole > 1200:
        out.append(f"{whole:.0f} car units an hour cross here without any control.")
    if today["control"] == "roundabout" and result["overloaded"]:
        out.append(f"{whole:.0f} car units an hour are too much for this roundabout: vehicles "
                   "going round block those that want to enter.")
    for row in result.get("walking", []):
        i, many = row["arm"], (people or [])[row["arm"]:row["arm"] + 1]
        who = f"{many[0]} people an hour walk" if many and many[0] else "people walk"
        if result["signal"] and row["wait"] is None:
            out.append(f"Road {LETTER[i]}: {who} over {row['stretch']:g} m of road at a time, and "
                       f"the signal never leaves the {row['need']} seconds that takes.")
        elif not result["signal"] and many and (many[0] or 0) >= access.MANY:
            out.append(f"Road {LETTER[i]}: {who} over {row['stretch']:g} m of road at a time "
                       "without a signal that holds the traffic.")
    for i, arm in enumerate(place["arms"]):
        if arm["lanes_in"] and arm["lane_width"] < 3:
            out.append(f"Road {LETTER[i]}: lanes of {arm['lane_width']:g} m are narrow for buses.")
    return out


def changes(place: dict, today: dict, new: dict) -> list[str]:
    """How a design differs from today, in words."""
    a, b, out = today, new["option"], []
    names = {"signal": "signal", "roundabout": "roundabout", "none": "junction without control"}
    if a["control"] != b["control"]:
        out.append(f"A {names[b['control']]} in place of the {names[a['control']]}.")
    elif b["control"] == "signal":
        out.append("Green times set for this traffic.")
    if b["control"] == "roundabout":
        out.append(f"Island of {b['island']:g} m radius with {b['ring_lanes']} lanes around it.")
    if b["control"] == "signal":
        out.append("Opposite roads get green together where they can, right turns after them."
                   if b["phases"] == "opposite" else "One road at a time gets green.")
        if b.get("walk"):
            out.append(f"In every cycle all traffic stands for {b['walk']:g} seconds for people to "
                       "walk. Check that this is enough at each crossing.")
    out += [f"Road {LETTER[i]} becomes a street {streets.words(c, arm)}."
            for i, (c, arm) in enumerate(zip(b["arms"], place["arms"])) if c.get("street")]
    for key, text in (("lanes_in", "lanes coming in"), ("lanes_out", "lanes going out"),
                      ("lane_width", "m wide lanes"), ("median", "m wide median"),
                      ("footpath", "m wide footpaths")):
        for i, (c, arm) in enumerate(zip(b["arms"], place["arms"])):
            if not c.get("street") and c.get(key) is not None and c[key] != arm[key]:
                out.append(f"Road {LETTER[i]}: {c[key]:g} {text} in place of {arm[key]:g}."
                           if c[key] or key != "median" else f"Road {LETTER[i]}: no median.")
    for key, text in (("extra", "More lanes coming in at the stop line on road "),
                      ("free_left", "Left turns that only give way, without a red, on road ")):
        roads = [LETTER[i] + (f" ({c[key]})" if key == "extra" and c[key] > 1 else "")
                 for i, c in enumerate(b["arms"]) if c[key]]
        if roads:
            out.append(text + ", ".join(roads) + ".")
    out.append(f"About {new['land']:.0f} m² of land outside today's road and footpath."
               if new["land"] >= 0.5 else "Fits inside today's road and footpath.")
    if new["houses"]:
        out.append(f"It would touch {new['houses']} more building"
                   f"{'s' if new['houses'] > 1 else ''} on the map.")
    return out


def losers(place: dict, before: dict, after: dict) -> list[str]:
    """Roads where people wait clearly longer than today; the client has to know."""
    old = {a["arm"]: a["delay"] for a in before["arms"]}
    return [f"Drivers on road {LETTER[a['arm']]} ({a['name']}) lose more time than today: "
            f"{a['delay']:.0f} instead of {old[a['arm']]:.0f} seconds."
            for a in after["arms"]
            if a["arm"] in old and a["delay"] > old[a["arm"]] + 10]


def _rank(result: dict) -> tuple:
    """Stuck junctions behind all others, those that let more through first."""
    late = result["overloaded"]
    return late, -result["through"] if late else 0, result["delay"]


def _choose(tried: list[dict]) -> dict:
    """The least delay, but take the design that needs less land if it is nearly as good."""
    best = min(tried, key=lambda d: _rank(d["result"]))
    if best["result"]["overloaded"]:
        return best
    limit = max(best["result"]["delay"] * NEAR, best["result"]["delay"] + 2)
    close = [d for d in tried if not d["result"]["overloaded"] and d["result"]["delay"] <= limit]
    return min(close, key=lambda d: (d["houses"], round(d["land"] / 50), d["result"]["delay"]))


def _tuned(design_: dict, counts: list[dict]) -> list[dict]:
    """The same signal with a shorter and a longer cycle, and more green where people wait."""
    result, option = design_["result"], design_["option"]
    if option["control"] != "signal":
        return []
    greens = result["signal"]["greens"]
    waits = {a["arm"]: a["delay"] for a in result["arms"]}
    usual = sum(waits.values()) / max(1, len(waits))
    pull = [max(waits.get(m["arm"], usual) for m in g) / max(usual, 1)
            for g in result["signal"]["groups"]]
    sets = [[g * f for g in greens] for f in (0.75, 1.3)]
    sets.append([g * min(1.35, max(0.75, p ** 0.5)) for g, p in zip(greens, pull)])
    out, seen = [], {tuple(greens)}
    for s in sets:
        s = [float(max(traffic.MIN_GREEN, min(90, round(g)))) for g in s]
        if tuple(s) not in seen:
            seen.add(tuple(s))
            out.append({**design_, "option": {**option, "greens": s}})
    return out


def _name(option: dict, today: dict) -> str:
    kind = {"signal": "signal", "roundabout": "roundabout", "none": "no control"}[
        option["control"]]
    wide = sum(bool(c["extra"]) for c in option["arms"])
    new = kind.capitalize() if option["control"] == today["control"] else f"New {kind}"
    return (new + (f", {wide} wider road{'s' if wide > 1 else ''}" if wide else "")
            + (", time to walk" if option.get("walk") else ""))


def reserves(jobs: list[tuple], results: list[dict], driver: dict | None, tell) -> None:
    """How much more traffic every design copes with, in the same simulation. Written into the
    results as a share: 0.2 is a fifth more, 0 is none, and nothing where it is too full now."""
    low = [-1] * len(jobs)  # the last step of ``GROWTH`` that still worked
    high = [len(GROWTH)] * len(jobs)
    open_ = [n for n, r in enumerate(results) if not r["overloaded"]]
    rounds = 0
    while busy := [n for n in open_ if high[n] - low[n] > 1]:
        middle = {n: (low[n] + high[n]) // 2 for n in busy}
        more = [(jobs[n][0], [{**c, **{k: c[k] * GROWTH[middle[n]] for k in traffic.KINDS}}
                              for c in jobs[n][1]], jobs[n][2]) for n in busy]
        for n, r in zip(busy, traffic.simulate(more, 1, film=False, driver=driver)):
            if r["overloaded"]:
                high[n] = middle[n]
            else:
                low[n] = middle[n]
        rounds += 1
        tell(min(1.0, rounds / 4))
    for n, r in enumerate(results):
        r["reserve"] = None if n not in open_ else (
            round(GROWTH[low[n]] - 1, 2) if low[n] >= 0 else 0.0)


def find(place: dict, today: dict, counts: list[dict], progress=None,
         driver: dict | None = None, people: list[int | None] | None = None) -> dict:
    """Search in three rounds: many designs once, the best one tuned, the finalists thoroughly.
    ``driver`` is what ``fit.py`` found in a video of the junction."""
    tell = progress or (lambda part: None)
    now = design.layout(place["arms"], today)
    tried = designs(place, today, counts)

    def test(group: list[dict], start: float, end: float) -> None:
        jobs = [(d["plan"], counts, d["option"]) for d in group]
        found = traffic.simulate(jobs, 1, lambda p: tell(start + (end - start) * p), film=False,
                                 driver=driver)
        for d, result in zip(group, found):
            d["result"] = result

    test(tried, 0.0, 0.5)
    best = _choose(tried)
    tuned = _tuned(best, counts)
    if tuned:
        test(tuned, 0.5, 0.6)
        best = min([best, *tuned], key=lambda d: _rank(d["result"]))
    other = [d for d in tried if d["option"]["control"] != best["option"]["control"]
             or d["land"] < 0.6 * best["land"]]
    final = [best] + ([_choose(other)] if other else [])
    # The best signal once more, with a time in which people walk and nobody drives.
    signals = [d for d in [best, *tried] if d["option"]["control"] == "signal"]
    if signals:
        base = best if best["option"]["control"] == "signal" else _choose(signals)
        afoot = {**base, "option": {**base["option"], "greens": None, "timing": "auto",
                                    "walk": access.walk_time(base["plan"])}}
        test([afoot], 0.6, 0.63)
        if not afoot["result"]["overloaded"] or best["result"]["overloaded"]:
            final.append(afoot)
    options = [{**copy.deepcopy(today), "name": today.get("name") or "Today"}]
    for d in final:
        d["option"] = {**d["option"], "name": _name(d["option"], today)}
        options.append(d["option"])
    if len(options) > 2 and options[1]["name"] == options[2]["name"]:
        options[2]["name"] += ", less land"
    jobs = [(now, counts, today), *((d["plan"], counts, d["option"]) for d in final)]
    results = traffic.simulate(jobs, 3, lambda p: tell(0.63 + 0.25 * p), driver=driver)
    reserves(jobs, results, driver, lambda p: tell(0.88 + 0.12 * p))
    return {
        "options": options, "results": results, "verdict": traffic.verdict(results),
        "flaws": flaws(place, today, now, counts, results[0], people),
        "changes": [[], *(changes(place, today, d) + losers(place, results[0], r)
                         for d, r in zip(final, results[1:]))],
        "tried": len(tried) + len(tuned),
    }
