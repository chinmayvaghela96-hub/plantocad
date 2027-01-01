"""Traffic simulation of one junction option with SUMO (Eclipse, EPL-2.0), run as a program.

Results compare options for the entered traffic. The driving behaviour is a general setting for
mixed Indian traffic, unless ``fit.py`` has set it from what a video of the junction shows.
"""

import math
import os
import shutil
import statistics
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

import numpy as np

from ..model import DrawingError
from . import access
from .design import (
    ALL_RED,
    EXTRA_LENGTH,
    RING_WIDTH,
    TAPER,
    YELLOW,
    Layout,
    lane_turns,
    movements,
)

WARMUP = 240  # seconds to fill the roads before anything is counted
COUNTED = 900
CLEAR = 420  # time for the last counted vehicles to leave
MIN_GREEN = 15
FAR = 40.0  # metres of straight road added beyond the drawing
SPEED = 13.9  # 50 km/h
FILM = 120  # seconds recorded for the moving picture
LOOK = 5  # seconds between looks at the queues
RUSH = 10  # seconds in one look at how fast a road empties
# How drivers behave: ``gap`` stretches the time they keep to the one in front, and ``speed`` is
# what they drive on a free road, in metres a second.
USUAL = {"gap": 1.0, "speed": SPEED}

KINDS = ("two_wheeler", "auto", "car", "bus", "truck")
# Assumed car equivalents for timing, option screening and movement diagrams.
PCU = {"two_wheeler": 0.5, "auto": 0.9, "car": 1.0, "bus": 2.5, "truck": 2.5}
SATURATION = 525  # assumed PCU per metre of lane width per hour of green
SIZE = {"two_wheeler": (1.9, 0.7), "auto": (2.7, 1.35), "car": (4.0, 1.7), "bus": (10.5, 2.5),
        "truck": (7.5, 2.4)}
# Following gaps (tau) are set so that a 7 m approach full of mixed traffic passes about 740 PCU an
# hour of green per metre of width, close to the 720 published for Indian signals (1140 - 60 w).
TAU = {"two_wheeler": 1.0, "auto": 1.25, "car": 1.4, "bus": 1.7, "truck": 1.7}
_TYPES = {
    "two_wheeler": 'vClass="motorcycle" accel="2.0" decel="4.5" minGap="0.8" '
                   'minGapLat="0.25" latAlignment="arbitrary" maxSpeedLat="1.5"',
    "auto": 'vClass="passenger" accel="1.4" decel="4.0" minGap="1.0" '
            'minGapLat="0.3" latAlignment="arbitrary" maxSpeed="12.5"',
    "car": 'vClass="passenger" accel="2.0" decel="4.5" minGap="1.5" '
           'minGapLat="0.4" latAlignment="center"',
    "bus": 'vClass="bus" accel="1.0" decel="3.5" minGap="2.0" minGapLat="0.5" '
           'latAlignment="center" maxSpeed="12.5"',
    "truck": 'vClass="truck" accel="1.0" decel="3.5" minGap="2.0" minGapLat="0.5" '
             'latAlignment="center" maxSpeed="12.5"',
}


@dataclass
class Program:
    """A signal cycle: which movements go together and for how long."""

    groups: list[list[tuple[int, str]]]  # (arm, movement) with green at the same time
    greens: list[float]
    load: float = 0.0  # share of the time that is needed as green; 1 is full
    walk: float = 0.0  # seconds in every cycle in which all traffic stands and people walk

    @property
    def cycle(self) -> float:
        return (sum(self.greens) + len(self.greens) * (YELLOW + ALL_RED)
                + (self.walk + ALL_RED if self.walk else 0))


def tool(name: str) -> str:
    home = os.environ.get("SUMO_HOME")
    path = shutil.which(name, path=str(Path(home) / "bin")) if home else None
    path = path or shutil.which(name)
    if not path:
        raise DrawingError("The traffic simulator SUMO is not installed on this computer.")
    return path


def _number(value, low: float, high: float, name: str) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError, OverflowError):
        n = math.nan
    if not low <= n <= high:
        raise DrawingError(f"Give {name} between {low:g} and {high:g}.")
    return n


def flows(plan: Layout, counts: list[dict]) -> dict[tuple[int, int], dict[str, float]]:
    """Vehicles an hour of every kind from arm to arm. Shares follow the turns that exist."""
    out = {}
    if len(counts) != len(plan.arms) or not all(isinstance(c, dict) for c in counts):
        raise DrawingError("Give the traffic for every road.")
    routes = movements(plan)
    for i, count in enumerate(counts):
        # The API accepts 6000 per kind. The reserve test tries up to twice that.
        vehicles = {k: _number(count.get(k, 0), 0, 12000, "vehicles per hour") for k in KINDS}
        moves = routes.get(i, [])
        if not moves and any(vehicles.values()):
            raise DrawingError(f"Give road {chr(65 + i)} an entry and a way out for its traffic.")
        share = {k: _number(count.get(k, 0), 0, 100, "each turn percentage")
                 for k in ("left", "straight", "right")}
        number = defaultdict(int)
        for _, kind in moves:
            number[kind] += 1
        whole = sum(share[k] for k in number)
        for j, kind in moves:
            part = share[kind] / number[kind] / whole if whole else 1 / len(moves)
            out[i, j] = {v: n * part for v, n in vehicles.items()}
    return out


def program(plan: Layout, counts: list[dict], option: dict) -> Program:
    """Signal groups and greens: typed in, equal, or timed for the traffic (Webster)."""
    moves = movements(plan)
    demand = flows(plan, counts)
    arms = list(moves)
    if not arms or not all(moves.values()):
        raise DrawingError("Provide an incoming road and an exit for each approach.")
    if option.get("phases", "each") not in ("each", "opposite") or option.get(
            "timing", "equal") not in ("auto", "equal"):
        raise DrawingError("Choose a listed signal phase pattern and timing method.")
    groups: list[list[tuple[int, str]]] = []
    if option.get("phases", "each") == "each":
        groups = [[(i, kind) for _, kind in dict.fromkeys(moves[i])] for i in arms]
    else:  # opposite arms go together, then their right turns
        left = list(arms)
        while left:
            i = left.pop(0)
            facing = next((j for j, kind in moves[i] if kind == "straight" and j in left), None)
            if facing is None:
                groups.append([(i, kind) for _, kind in moves[i]])
                continue
            # If an approach forks into two 'straight' roads, pairing it can give
            # crossing streams protected green at once. Keep these approaches separate.
            if ([j for j, k in moves[i] if k == "straight"] != [facing]
                    or [j for j, k in moves[facing] if k == "straight"] != [i]):
                groups.append([(i, kind) for _, kind in moves[i]])
                continue
            left.remove(facing)
            for kinds in (("left", "straight"), ("right",)):
                group = [(a, k) for a in (i, facing) for _, k in moves[a] if k in kinds]
                if group:
                    groups.append(group)
    groups = [list(dict.fromkeys(g)) for g in groups]

    walk = _number(option.get("walk", 0), 0, 90, "walking time in seconds")
    typed = option.get("greens")
    if typed is not None:
        if not isinstance(typed, (list, tuple)) or len(typed) != len(groups):
            raise DrawingError(f"Give one green time for each of the {len(groups)} phases.")
        return Program(groups, [_number(g, 5, 180, "green seconds") for g in typed], walk=walk)
    lost = len(groups) * (YELLOW + ALL_RED) + (walk + ALL_RED if walk else 0)
    if option.get("timing", "equal") == "equal":
        cycle = _number(option.get("cycle", 120), 40, 240, "cycle seconds")
        minimum = len(groups) * (MIN_GREEN + YELLOW + ALL_RED)
        if cycle < minimum:
            raise DrawingError(f"Allow at least {minimum:g} seconds for these vehicle phases.")
        # Adding a walking interval can extend a previously feasible vehicle cycle.
        green = max(MIN_GREEN, (cycle - lost) / len(groups))
        return Program(groups, [green] * len(groups), walk=walk)

    if lost + len(groups) * MIN_GREEN > 180:
        raise DrawingError("The walking time and minimum greens need more than 180 seconds.")
    # Webster: the busiest lane of each group decides its share of the cycle.
    needs = []
    for group in groups:
        worst = 0.0
        for i in {a for a, _ in group}:
            turns = lane_turns(plan, i)
            mine = {k for a, k in group if a == i}
            # Only a dedicated slip can bypass a queue in the through lane.
            if plan.arms[i].free_left and {"left"} in turns:
                mine.discard("left")
            # Any set of turns must fit in the lanes open to it, also when it shares them.
            for size in range(1, len(mine) + 1):
                for some in map(set, combinations(sorted(mine), size)):
                    cars = sum(
                        PCU[v] * n for j, kind in moves[i] if kind in some
                        for v, n in demand[i, j].items()
                    )
                    lanes = sum(1 for t in turns if t & some)
                    if lanes:
                        worst = max(worst, cars / (lanes * SATURATION * plan.arms[i].lane_width))
        needs.append(max(worst, 0.01))
    total = sum(needs)
    cycle = (1.5 * lost + 5) / (1 - total) if total < 0.9 else 180
    cycle = min(180.0, max(60.0, cycle))
    greens = [max(MIN_GREEN, (cycle - lost) * n / total) for n in needs]
    # Enforcing the minimum can push a saturated cycle past the ceiling. Allocate
    # the remaining seconds in proportion to demand after fixing the shortest greens.
    if sum(map(round, greens)) + lost > 180:
        remaining = math.floor(180 - lost)
        weight = total
        for i in sorted(range(len(needs)), key=needs.__getitem__):
            greens[i] = max(MIN_GREEN, round(remaining * needs[i] / weight))
            remaining -= greens[i]
            weight -= needs[i]
    return Program(groups, [float(round(g)) for g in greens], total, walk)


# --------------------------------------------------------------------------- #
# Writing the road network
# --------------------------------------------------------------------------- #


def _shape(points) -> str:
    return " ".join(f"{x:.3f},{y:.3f}" for x, y in points)


def _left_path(plan: Layout, i: int, j: int, lane: int, to: int) -> str:
    """Path of a left turn that keeps the same distance from the rounded kerb all the way."""
    a, b = plan.arms[i], plan.arms[j]
    inside = a.outer_in(a.stop) - (lane + 0.5) * a.lane_width
    outside = b.outer_out(b.stop) - (to + 0.5) * b.lane_width
    start, end = a.line.point(a.stop, -inside), b.line.point(b.stop, outside)
    (ux, uy), (vx, vy) = a.line.direction(a.stop), b.line.direction(b.stop)
    ux, uy = -ux, -uy  # driving in
    cross = ux * vy - uy * vx
    turned = math.atan2(cross, ux * vx + uy * vy)
    if not 0.3 < turned < 2.6:
        return ""
    # The corner where both lanes would meet if they ran straight on.
    dx, dy = end[0] - start[0], end[1] - start[1]
    before = (dx * vy - dy * vx) / cross
    after = (ux * dy - uy * dx) / cross
    radius = plan.corner + (lane + 0.5) * a.lane_width
    cut = min(radius * math.tan(turned / 2), before - 0.1, after - 0.1)
    if cut < 1:
        return ""
    radius = cut / math.tan(turned / 2)
    x, y = start[0] + ux * (before - cut), start[1] + uy * (before - cut)
    cx, cy = x - uy * radius, y + ux * radius
    first = math.atan2(y - cy, x - cx)
    arc = [(cx + radius * math.cos(first + turned * n / 12),
            cy + radius * math.sin(first + turned * n / 12)) for n in range(13)]
    return f' shape="{_shape([start, *arc, end])}"'


def _network(plan: Layout, signal: Program | None, folder: Path, speed: float = SPEED) -> None:
    nodes, edges, links = [], [], []
    moves = movements(plan)
    ring = plan.control == "roundabout"
    middle = plan.island + RING_WIDTH * plan.ring_lanes / 2
    spots = {}
    if ring:
        for i, arm in enumerate(plan.arms):
            low = 0.0
            while math.hypot(*arm.line.point(low)) < middle:
                low += 0.05
            x, y = arm.line.point(low)
            spots[i] = math.atan2(y, x)
            nodes.append(f'<node id="J{i}" x="{x:.3f}" y="{y:.3f}" type="priority"/>')
    else:
        kind = "traffic_light" if signal else "priority"
        nodes.append(f'<node id="J0" x="0" y="0" type="{kind}"/>')

    for i, arm in enumerate(plan.arms):
        line, w, half = arm.line, arm.lane_width, arm.median / 2
        end = line.drawn + FAR
        hub = f"J{i}" if ring else "J0"
        near = max(arm.mouth - 3, plan.ring + 1) if ring else arm.stop
        x, y = line.point(end)
        nodes.append(f'<node id="E{i}" x="{x:.3f}" y="{y:.3f}" type="dead_end"/>')
        # Without a signal the smaller road gives way, as the simulator needs a rule.
        rank = {"motorway": 4, "trunk": 4, "primary": 4, "secondary": 3, "tertiary": 2}
        first = 1 if ring or signal else rank.get(arm.kind, 1)
        lane = f'speed="{speed:.2f}" width="{w}" spreadType="center"'
        if arm.lanes_in:
            back = arm.stop + EXTRA_LENGTH + TAPER / 2 if arm.extra else near

            def run(start, stop, lanes, line=line, half=half, w=w):
                return _shape([line.point(d, -half - lanes * w / 2)
                               for d in reversed(line.stations(start, stop))])

            target = f"F{i}" if arm.extra else hub
            edges.append(f'<edge id="i{i}" from="E{i}" to="{target}" numLanes="{arm.lanes_in}" '
                         f'priority="{first}" {lane} shape="{run(back, end, arm.lanes_in)}"/>')
            if arm.extra:
                x, y = line.point(back, -half - arm.lanes_in * w / 2)
                total = arm.lanes_in + arm.extra
                nodes.append(f'<node id="F{i}" x="{x:.3f}" y="{y:.3f}" type="priority"/>')
                edges.append(f'<edge id="i{i}n" from="F{i}" to="{hub}" numLanes="{total}" '
                             f'priority="{first}" {lane} shape="{run(near, back, total)}"/>')
                for n in range(total):
                    links.append(f'<connection from="i{i}" to="i{i}n" '
                                 f'fromLane="{max(0, n - arm.extra)}" toLane="{n}"/>')
        if arm.lanes_out:
            shape = _shape([line.point(d, half + arm.lanes_out * w / 2)
                            for d in line.stations(near, line.drawn + 60)])
            x, y = line.point(line.drawn + 60, half + arm.lanes_out * w / 2)
            nodes.append(f'<node id="X{i}" x="{x:.3f}" y="{y:.3f}" type="dead_end"/>')
            edges.append(f'<edge id="o{i}" from="{hub}" to="X{i}" numLanes="{arm.lanes_out}" '
                         f'priority="{first}" {lane} shape="{shape}"/>')

    names, logic = [], []
    if ring:
        order = sorted(spots, key=spots.get, reverse=True)
        before_arm = dict(zip(order, order[-1:] + order[:-1]))
        for i, j in zip(order, order[1:] + order[:1]):  # clockwise, as traffic keeps left
            sweep = (spots[i] - spots[j]) % (2 * math.pi)
            steps = max(3, round(sweep / 0.15))
            arc = [(middle * math.cos(spots[i] - sweep * n / steps),
                    middle * math.sin(spots[i] - sweep * n / steps)) for n in range(steps + 1)]
            names.append(f"r{i}")
            edges.append(f'<edge id="r{i}" from="J{i}" to="J{j}" numLanes="{plan.ring_lanes}" '
                         f'priority="5" speed="7" width="{RING_WIDTH}" spreadType="center" '
                         f'shape="{_shape(arc)}"/>')
        nodes_ = " ".join(f"J{i}" for i in order)
        edges.append(f'<roundabout nodes="{nodes_}" edges="{" ".join(names)}"/>')
        for i, arm in enumerate(plan.arms):
            entry = arm.lanes_in + arm.extra
            source = f"i{i}n" if arm.extra else f"i{i}"
            for n in range(entry):
                links.append(f'<connection from="{source}" to="r{i}" fromLane="{n}" '
                             f'toLane="{min(n, plan.ring_lanes - 1)}"/>')
            before = f"r{before_arm[i]}"
            for n in range(plan.ring_lanes):
                links.append(f'<connection from="{before}" to="r{i}" fromLane="{n}" '
                             f'toLane="{n}"/>')
            for n in range(min(plan.ring_lanes, arm.lanes_out)):
                links.append(f'<connection from="{before}" to="o{i}" fromLane="{n}" '
                             f'toLane="{n}"/>')
    else:
        index, owner, slips = 0, [], set()
        for i, targets in moves.items():
            arm = plan.arms[i]
            source = f"i{i}n" if arm.extra else f"i{i}"
            turns = lane_turns(plan, i)
            for j, kind in targets:
                lanes = [n for n, t in enumerate(turns) if kind in t]
                room = plan.arms[j].lanes_out
                for order, n in enumerate(lanes):
                    # Left turns end in the kerb lanes, right turns in the median lanes.
                    to = order if kind != "right" else room - len(lanes) + order
                    if kind == "straight":
                        # Side by side lanes stay side by side, lined up at the median.
                        shift = min(max(lanes[0] - (len(turns) - room), 0),
                                    max(room - len(lanes), 0))
                        to = shift + order
                    to = min(max(to, 0), room - 1)
                    free = signal and kind == "left" and arm.free_left
                    if free and signal.walk:
                        slips.add(index)
                        free = False  # this turn must also stop for the pedestrian phase
                    tag = "" if not signal or free else f' tl="J0" linkIndex="{index}"'
                    if free:
                        tag = ' uncontrolled="true"'
                    path = _left_path(plan, i, j, n, to) if kind == "left" else ""
                    links.append(f'<connection from="{source}" to="o{j}" fromLane="{n}" '
                                 f'toLane="{to}"{tag}{path}/>')
                    if signal and not free:
                        owner.append((i, kind))
                        index += 1
        if signal:
            logic.append('<tlLogic id="J0" type="static" programID="0" offset="0">')
            for phase, (group, green) in enumerate(zip(signal.groups, signal.greens)):
                on = set(group)
                for seconds, letter in ((green, "G"), (YELLOW, "y"), (ALL_RED, "r")):
                    state = [letter if o in on else "r" for o in owner]
                    for n in slips:  # permissive until the clearance before walking
                        state[n] = ("g" if phase < len(signal.groups) - 1 or letter == "G"
                                    else letter)
                    state = "".join(state)
                    logic.append(f'<phase duration="{seconds}" state="{state}"/>')
            if signal.walk:
                logic.append(f'<phase duration="{signal.walk + ALL_RED}" '
                             f'state="{"r" * len(owner)}"/>')
            logic.append("</tlLogic>")
            logic += [c for c in links if ' tl="J0"' in c]

    for name, tag, rows in (("n.nod.xml", "nodes", nodes), ("e.edg.xml", "edges", edges),
                            ("c.con.xml", "connections", links), ("t.tll.xml", "tlLogics", logic)):
        (folder / name).write_text(f"<{tag}>\n" + "\n".join(rows) + f"\n</{tag}>\n", "utf-8")
    command = [tool("netconvert"), "-n", "n.nod.xml", "-e", "e.edg.xml", "-x", "c.con.xml",
               "-o", "net.xml", "--lefthand", "true", "--no-turnarounds", "true",
               "--offset.disable-normalization", "true", "--no-warnings", "true",
               "--junctions.corner-detail", "0", "--junctions.internal-link-detail", "12",
               "--geometry.remove", "false", "--default.junctions.radius", "2",
               "--roundabouts.guess", "false", "--check-lane-foes.all", "false"]
    if signal:
        command += ["-i", "t.tll.xml"]
    _run(command, folder, 60)


def _run(command: list[str], folder: Path, limit: int) -> None:
    hide = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        done = subprocess.run(command, cwd=folder, capture_output=True, text=True, timeout=limit,
                              creationflags=hide, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        raise DrawingError("The simulation took too long. Try less traffic.") from exc
    if done.returncode:
        reason = next((x for x in done.stderr.splitlines() if x.startswith("Error")), "")
        raise DrawingError(f"The simulation could not run this layout. {reason}".strip())


# --------------------------------------------------------------------------- #
# Running
# --------------------------------------------------------------------------- #


def _demand(plan: Layout, counts: list[dict], folder: Path, gap: float = 1.0) -> None:
    rows = [
        f'<vType id="{k}" length="{SIZE[k][0]}" width="{SIZE[k][1]}" {extra} '
        f'tau="{TAU[k] * gap:.3f}" '
        'speedFactor="normc(0.95,0.1,0.7,1.15)" sigma="0.5" jmTimegapMinor="0.8" '
        'jmIgnoreKeepClearTime="8" impatience="0.3" lcAssertive="1.5" lcKeepRight="0"/>'
        for k, extra in _TYPES.items()
    ]
    for (i, j), kinds in flows(plan, counts).items():
        for kind, number in kinds.items():
            if number > 0:
                rows.append(
                    f'<flow id="{i}-{j}-{kind}" type="{kind}" from="i{i}" to="o{j}" begin="0" '
                    f'end="{WARMUP + COUNTED}" period="exp({number / 3600:.12g})" '
                    'departLane="best" departSpeed="max" departPosLat="random"/>')
    (folder / "demand.rou.xml").write_text("<routes>\n" + "\n".join(rows) + "\n</routes>", "utf-8")


def _lengths(folder: Path) -> dict[str, float]:
    """Length of every incoming road piece."""
    return {
        lane.get("id").rpartition("_")[0]: float(lane.get("length"))
        for _, lane in ET.iterparse(folder / "net.xml")
        if lane.tag == "lane" and lane.get("id", "").startswith("i")
    }


def rush(slots: list[float]) -> float:
    """Vehicles over the line in the busiest fifth of all ten-second looks: how fast a queue
    drains, whatever else the road does."""
    top = sorted(slots, reverse=True)[:max(1, round(len(slots) / 5))]
    return statistics.fmean(top) if slots else 0.0


def _lines(folder: Path) -> str:
    """Counters across every road at its stop line."""
    lanes = [lane.get("id") for _, lane in ET.iterparse(folder / "net.xml")
             if lane.tag == "lane" and lane.get("id", "").startswith("i")]
    last = {i.rpartition("_")[0] for i in lanes}
    return "".join(
        f'<e1Detector id="{i}" lane="{i}" pos="-0.5" period="{RUSH}" file="lines.xml"/>'
        for i in lanes
        if i.rpartition("_")[0].endswith("n") or i.rpartition("_")[0] + "n" not in last)


def _once(source: Path, seed: int, film: bool, views: list | None = None) -> dict:
    """One run: either the counted period, or a short film of its first minutes."""
    with tempfile.TemporaryDirectory(prefix="roads-", ignore_cleanup_errors=True) as name:
        folder = Path(name)
        for part in ("net.xml", "demand.rou.xml"):
            shutil.copy(source / part, folder)
        end = WARMUP + (FILM if film else COUNTED + CLEAR)
        command = [
            tool("sumo"), "-n", "net.xml", "-r", "demand.rou.xml",
            "--seed", str(seed), "--end", str(end), "--step-length", "0.5",
            "--lateral-resolution", "0.8", "--time-to-teleport", "300",
            # Drivers squeeze past someone who blocks the junction, after ten seconds.
            "--ignore-junction-blocker", "10",
            "--collision.action", "none", "--no-step-log", "true", "--no-warnings", "true",
            "--fcd-output", "seen.xml", "--device.fcd.begin", str(WARMUP),
            "--device.fcd.period", "1" if film else str(LOOK), "--fcd-output.attributes",
            "x,y,angle,type" if film else "lane,pos,speed",
        ]
        if not film:
            (folder / "add.xml").write_text(f"<additional>{_lines(folder)}</additional>", "utf-8")
            command += ["-a", "add.xml", "--tripinfo-output", "trips.xml",
                        "--statistic-output", "stat.xml",
                        "--tripinfo-output.write-unfinished", "true",
                        "--tripinfo-output.write-undeparted", "true"]
        _run(command, folder, 400)
        return _film(folder) if film else _measure(folder, views)


def _measure(folder: Path, views: list | None = None) -> dict:
    delays, through, stuck = defaultdict(list), defaultdict(int), 0
    for _, trip in ET.iterparse(folder / "trips.xml"):
        if trip.tag != "tripinfo":
            continue
        wait = max(0.0, float(trip.get("departDelay")))
        left = float(trip.get("depart"))
        wanted = left - wait if left >= 0 else WARMUP + COUNTED + CLEAR - wait
        arrival = float(trip.get("arrival"))
        arm = int(trip.get("id").split("-")[0])
        if WARMUP <= arrival < WARMUP + COUNTED:
            through[arm] += 1
        if WARMUP <= wanted < WARMUP + COUNTED:
            delays[arm].append(wait + max(0.0, float(trip.get("timeLoss"))))
            stuck += arrival < 0
        trip.clear()
    root = ET.parse(folder / "stat.xml").getroot()
    safety = root.find("safety")
    queues, standing = _queues(folder, views)
    return {"delays": delays, "through": through, "stuck": stuck, "queues": queues,
            "standing": standing, "rush": _rushes(folder),
            "crashes": 0 if safety is None else int(safety.get("collisions", 0)),
            "teleports": int(root.find("teleports").get("total", 0))}


def _rushes(folder: Path) -> dict[int, float]:
    """``rush`` of every road."""
    slots: dict[int, dict[float, float]] = defaultdict(lambda: defaultdict(float))
    for _, e in ET.iterparse(folder / "lines.xml"):
        if e.tag == "interval":
            begin = float(e.get("begin"))
            if WARMUP <= begin < WARMUP + COUNTED:
                arm = int(e.get("id").rpartition("_")[0].strip("in"))
                slots[arm][begin] += float(e.get("nVehContrib"))
            e.clear()
    return {arm: rush(list(v.values())) for arm, v in slots.items()}


def _queues(folder: Path, views: list | None = None) -> tuple[dict, dict]:
    """Distance from the stop line to the last vehicle of the standing queue, every few seconds,
    and how many stand. ``views`` cuts every road where a camera would stop seeing it.

    SUMO's own queue detector misreads two-wheelers standing side by side, so positions are used.
    """
    length = _lengths(folder)
    queues, number = defaultdict(list), defaultdict(list)
    standing: dict[int, list[float]] = defaultdict(list)
    for _, e in ET.iterparse(folder / "seen.xml"):
        if e.tag == "vehicle":
            edge = e.get("lane").rpartition("_")[0]
            if edge in length and float(e.get("speed")) < 1.4:
                rest = length[edge] - float(e.get("pos"))
                if not edge.endswith("n"):
                    rest += length.get(edge + "n", 0)
                standing[int(edge.strip("in"))].append(rest)
        elif e.tag == "timestep":
            if WARMUP <= float(e.get("time")) < WARMUP + COUNTED:
                for arm in {int(edge.strip("in")) for edge in length}:
                    tail = 0.0
                    far = views[arm] if views and views[arm] is not None else math.inf
                    seen = sorted(rest for rest in standing[arm] if rest <= far)
                    number[arm].append(len(seen))
                    for rest in seen:
                        if rest - tail > 18:
                            break  # free road: whoever stands further back is another matter
                        tail = rest
                    queues[arm].append(tail)
            standing.clear()
            e.clear()
    return queues, number


def _film(folder: Path) -> dict:
    """Positions once a second near the junction, small enough to send to the page."""
    kinds, index, frames, frame = list(KINDS), {}, [], []
    for event, e in ET.iterparse(folder / "seen.xml", events=("start", "end")):
        if event == "end" and e.tag == "vehicle":
            x, y = float(e.get("x")), float(e.get("y"))
            if math.hypot(x, y) < 230:
                n = index.setdefault(e.get("id"), len(index))
                frame += [n, kinds.index(e.get("type")), round(x, 1), round(y, 1),
                          round(float(e.get("angle")))]
        elif event == "end" and e.tag == "timestep":
            frames.append(frame)
            frame = []
            e.clear()
            if len(frames) >= FILM:
                break
    return {"kinds": kinds, "sizes": [SIZE[k] for k in kinds], "frames": frames, "start": WARMUP}


def simulate(jobs: list[tuple[Layout, list[dict], dict]], seeds: int = 3,
             progress=None, film: bool = True, driver: dict | None = None,
             views: list | None = None) -> list[dict]:
    """Run every option with the same random arrivals and sum up what drivers would feel.

    A job may bring its own ``driver`` as a fourth part."""
    driver = {**USUAL, **(driver or {})}
    with tempfile.TemporaryDirectory(prefix="roads-", ignore_cleanup_errors=True) as name:
        folders, programs = [], []
        for n, (plan, counts, option, *own) in enumerate(jobs):
            ways = {**driver, **(own[0] if own else {})}
            folder = Path(name) / str(n)
            folder.mkdir()
            signal = program(plan, counts, option) if plan.control == "signal" else None
            _network(plan, signal, folder, ways["speed"])
            _demand(plan, counts, folder, ways["gap"])
            folders.append(folder)
            programs.append(signal)
        workers = max(1, min(6, (os.cpu_count() or 2) - 1))
        with ThreadPoolExecutor(workers) as pool:
            films = [pool.submit(_once, folder, 11, True) for folder in folders if film]
            first = {pool.submit(_once, folder, 11, False, views): n
                     for n, folder in enumerate(folders)}
            waiting, runs = {*films, *first}, [[run] for run in first]
            total, ready = len(folders) * (seeds + film), 0
            while waiting:
                finished, waiting = wait(waiting, return_when=FIRST_COMPLETED)
                for run in finished:
                    result = run.result()  # stop at the first failure
                    ready += 1
                    if run not in first:
                        continue
                    # Once hopelessly jammed, more runs would only confirm it, very slowly.
                    if result["stuck"] > 0.25 * sum(map(len, result["delays"].values())):
                        ready += seeds - 1
                        continue
                    n = first[run]
                    more = [pool.submit(_once, folders[n], 11 + k, False, views)
                            for k in range(1, seeds)]
                    runs[n] += more
                    waiting |= {*more}
                if progress:
                    progress(ready / total)
            done = [[run.result() for run in group] for group in runs]
    seen = [f.result() for f in films] or [None] * len(jobs)
    return [
        _summary(plan, signal, results) | {"film": moving,
                                           "walking": access.walking(plan, signal)}
        for (plan, *_), signal, results, moving in zip(jobs, programs, done, seen)
    ]


def _summary(plan: Layout, signal: Program | None, runs: list[dict]) -> dict:
    def mean(values):
        values = list(values)
        return statistics.fmean(values) if values else 0.0

    per_run = [mean(d for arm in r["delays"].values() for d in arm) for r in runs]
    wanted = mean(sum(len(d) for d in r["delays"].values()) for r in runs)
    arms = []
    for i, arm in enumerate(plan.arms):
        if not arm.lanes_in:
            continue
        # Exceeded only one twentieth of the time.
        queue = mean(
            float(np.percentile(r["queues"][i], 95)) if r["queues"][i] else 0
            for r in runs)
        arms.append({
            "arm": i, "name": arm.name, "side": arm.side,
            "delay": round(mean(d for r in runs for d in r["delays"][i]), 1),
            "queue": round(queue),
            "beyond": queue > 0.93 * (arm.line.drawn + FAR - arm.stop),  # past the drawn road
            "through": round(mean(r["through"][i] for r in runs) * 3600 / COUNTED),
            "rush": round(mean(r["rush"].get(i, 0) for r in runs), 2),
            "standing": round(mean(mean(r["standing"][i]) for r in runs), 2),
            # As in the field: the time all stood there, shared among those that got through.
            # Where nobody got through there is no wait of a driver to speak of.
            "stopped": None if not all(r["through"][i] for r in runs) else round(
                mean(mean(r["standing"][i]) * COUNTED / r["through"][i] for r in runs), 1),
        })
    stuck = mean(r["stuck"] for r in runs)
    # Fewer vehicles leave than arrive, so queues keep growing.
    behind = mean(sum(len(d) for d in r["delays"].values()) - sum(r["through"].values())
                  for r in runs)
    return {
        "delay": round(mean(per_run), 1),
        "spread": round(max(per_run) - min(per_run), 1),
        "runs": [round(v, 1) for v in per_run],
        "through": round(mean(sum(r["through"].values()) for r in runs) * 3600 / COUNTED),
        "wanted": round(wanted * 3600 / COUNTED),
        "queue": max((a["queue"] for a in arms), default=0),
        "arms": arms,
        "overloaded": stuck > 0.03 * wanted or behind > max(0.1 * wanted, 40),
        "problems": {"overlaps": sum(r["crashes"] for r in runs),
                     "jumps": sum(r["teleports"] for r in runs)},
        "signal": None if not signal else {
            "cycle": round(signal.cycle, 6), "greens": signal.greens, "walk": signal.walk,
            "groups": [[{"arm": a, "turn": k} for a, k in g] for g in signal.groups]},
    }


def verdict(results: list[dict]) -> dict:
    """The option with the least delay, and whether the lead is larger than chance."""
    order = sorted(range(len(results)), key=lambda n: (results[n]["overloaded"],
                                                       results[n]["delay"]))
    best = order[0]
    if results[best]["overloaded"]:
        return {"best": None, "clear": False}
    if len(order) == 1:
        return {"best": best, "clear": False}
    mine = results[best]
    clear = all(
        results[n]["overloaded"]
        or (0 < len(mine["runs"]) == len(results[n]["runs"])
            and all(a < b for a, b in zip(mine["runs"], results[n]["runs"]))
            and results[n]["delay"] - mine["delay"] > max(3.0, 0.1 * results[n]["delay"]))
        for n in order[1:]
    )
    return {"best": best, "clear": clear}
