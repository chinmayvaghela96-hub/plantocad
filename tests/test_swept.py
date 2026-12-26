"""Independent geometry, limiting cases and replay tests for feature 29."""

import math
import random
from cmath import rect
from dataclasses import replace

import numpy as np
import pytest
import shapely as sh
from shapely.affinity import scale

from plan2cad.model import DrawingError
from plan2cad.roads import swept as sw

CAR = sw.presets()["car"]
TRACTOR = sw.Unit(5, 2, 1, 3, 0, 1.6, 45)
TRAILER = sw.Unit(4, 2, 0, 3, 0, 1.6)
TRAIN = sw.Vehicle((TRACTOR, TRAILER, TRAILER))
START = sw.Pose(0, 0, 0)


def test_named_examples_and_inner_wheel_radius():
    examples = sw.presets()
    assert set(examples) == {"car", "fire", "refuse"}
    for v in examples.values():
        assert "assumed, change it" in v.source
        assert "confirm with the vehicle's data sheet" in v.source
    # At 45 degrees, inside rear wheel radius equals 3 m wheelbase.
    assert TRACTOR.radius == pytest.approx(3.8)
    assert replace(TRACTOR, lock=None, min_radius=3.8).angle == pytest.approx(45)


def test_steady_circle_chain():
    # Three right triangles with the common turn centre and successive pins
    # as vertices. Each 3 m drawbar takes 9 off the squared radius.
    sweep = sw.turn(TRAIN, 330, 10)
    end = sweep.stations[-1]
    for p, offset, square in zip(end.axles, end.offtracking, [91, 82, 73]):
        radius = math.sqrt(square)
        assert abs(abs(p.point - 10j) - radius) < 0.005
        assert abs(offset - (10 - radius)) < 0.005
    assert sweep.body.is_valid and sweep.wheels.is_valid
    assert all(r.width > 0 for r in sweep.stations)


def test_tractrix_closed_solution_and_reverse():
    # Straight pull: tan(theta/2) = tan(theta0/2) exp(-s/L) by separation.
    v = sw.Vehicle((TRACTOR,))
    forward = sw.drive(v, [(0, 0), (6, 0)], heading=60)
    back = sw.drive(
        v, [(6, 0), (0, 0)], heading=forward.stations[-1].axles[0].heading, reverse=True
    )
    for r in forward.stations + back.stations:
        s = r.reference[0]
        angle = 2 * math.atan(math.exp(-s / 3) / math.sqrt(3))
        assert abs(r.axles[0].point - (s - rect(3, angle))) < 0.0001
    assert forward.body.symmetric_difference(back.body).area < 1e-4
    assert forward.over_lock[0] == 0
    assert forward.over_lock[-1] < 3


def test_mirror_and_speed():
    a = sw.turn(CAR, 105, 8)
    b = sw.turn(CAR, -105, 8, speed=2)
    for r, s in zip(a.stations, b.stations, strict=True):
        assert r.steering == pytest.approx(-s.steering)
        assert 2 * r.rate == pytest.approx(-s.rate)
        assert r.width == pytest.approx(s.width)
    for x, y in ((a.body, b.body), (a.wheels, b.wheels)):
        assert scale(x, yfact=-1, origin=(0, 0)).symmetric_difference(y).area < 1e-6


def test_straight_geometry_and_checks():
    sweep = sw.drive(CAR, [(0, 0), (10, 0)], reference="rear")
    assert sweep.body.bounds == pytest.approx((-0.9, -0.9, 13.6, 0.9))
    assert sweep.body.area == pytest.approx(14.5 * 1.8)
    assert sweep.wheels.bounds == pytest.approx((-0.1, -0.875, 12.8, 0.875))
    assert all(abs(r.width - 1.8) < 1e-8 and max(r.offtracking) < 1e-8 for r in sweep.stations)
    obstacles = {
        "Kerb": sh.LineString([(0, 0.9), (6, 0.9)]),
        "Column": sh.Point(4, 0.5),
        "Wall": sh.box(4, 1.1, 9, 2),
        "Parked car": sh.box(6, -2, 8, -0.7),
    }
    report = sw.check(sweep.body, obstacles, 0.3)
    assert report.minimum == 0
    assert len(report.violations) == 4
    kerb, column, wall, car = report.contacts
    assert kerb.hit and kerb.depth == 0
    assert column.depth == pytest.approx(0.4)
    assert column.on_obstacle == (4, 0.5)
    assert not wall.hit and wall.shortfall == pytest.approx(0.1)
    assert car.depth == pytest.approx(0.2, abs=0.001)
    assert car.overlap.area == pytest.approx(0.4)
    assert sw.check(sweep.body, []).minimum is None
    out = sw.draw(sweep, obstacles, 0.3)
    assert out.to_pdf().startswith(b"%PDF")
    assert {"VEHICLE", "BODY", "TYRES", "CONFLICT"} <= {a["layer"] for a in out.art}
    assert False in [c["ok"] for c in out.checks]


def test_gear_changes_clothoid_and_jackknife():
    route = sw.Route(START, (sw.Segment(4, 0, 0.2), sw.Segment(2, 0.2), sw.Segment(-3)))
    rows = sw.drive(CAR, route, reference="rear").stations
    # Area under the curvature graph is 0.4 + 0.4 radians.
    assert rows[-1].axles[0].heading == pytest.approx(math.degrees(0.8))
    assert rows[-1].distance == pytest.approx(9)
    assert sum(r.rate is None for r in rows) == 1
    assert rows[-1].reverse
    pull = sw.drive(TRAIN, [(0, 0), (-9, 0)], reference="rear", reverse=True, trailers=[15, 15])
    # Straight reverse, pin at axle. 90 degrees when exp(s/L) tan(7.5 deg) = 1.
    first = next(s for s, i in pull.jackknife if i == 1)
    assert first == pytest.approx(-3 * math.log(math.tan(math.radians(7.5))), abs=0.12)
    assert not sw.drive(TRAIN, [(0, 0), (-9, 0)], reverse=True).jackknife


def _slow_pull(vehicle, legs, initial):
    # Independent midpoint construction. Reflect each drawbar about the
    # bearing to the half-step pin. The rear chord then follows the bisector.
    axes = [rect(1, math.radians(a)) for a in initial]
    point = 0j
    turn = 0.0
    track = [(0, 0)]
    samples = []
    for leg in legs:
        count = math.ceil(abs(leg.length) / 0.12) * 20
        h = leg.length / count
        for j in range(count):
            k = leg.curvature + (leg.last - leg.curvature) * (j + 0.5) / count
            shift = rect(h, turn + h * k / 2)
            turn += h * k
            point += shift
            track.append((point.real, point.imag))
            pin = point
            axles = []
            for i, u in enumerate(vehicle.units):
                old = axes[i]
                mid = old * u.wheelbase + shift / 2
                axes[i] = (mid / abs(mid)) ** 2 * old.conjugate()
                rear = pin - u.wheelbase * axes[i]
                axles.append(rear)
                pin = rear + u.hitch * axes[i]
                shift += (u.hitch - u.wheelbase) * (axes[i] - old)
            if (j + 1) % 20 == 0:
                samples.append(axles)
    return samples, sh.LineString(track)


def test_random_tractors_against_twenty_times_finer_pull():
    rng = random.Random(29)
    worst = 0
    for _ in range(10):
        vehicle = sw.Vehicle((replace(TRACTOR, hitch=rng.uniform(-1, 0.4)), TRAILER))
        legs = tuple(
            sw.Segment(
                rng.uniform(1, 4) * direction, rng.uniform(-0.12, 0.12), rng.uniform(-0.12, 0.12)
            )
            for direction in (1, 1, -1, 1)
        )
        initial = (rng.uniform(-10, 10), rng.uniform(-12, 12))
        sweep = sw.drive(vehicle, sw.Route(START, legs), heading=initial[0], trailers=initial[1:])
        slow, track = _slow_pull(vehicle, legs, initial)
        moving = [
            s for prev, s in zip(sweep.stations, sweep.stations[1:]) if s.distance > prev.distance
        ]
        for r, expected in zip(moving, slow, strict=True):
            for axle, offset, z in zip(r.axles, r.offtracking, expected):
                worst = max(worst, abs(axle.point - z))
                # Away from the ends, compare with the finite high-resolution trace.
                if z.real > 0.5 and z.real < track.bounds[2] - 0.5:
                    worst = max(worst, abs(offset - track.distance(sh.Point(z.real, z.imag))))
    assert worst < 0.005
    print("Maximum random error in metres", worst)


def _brute_dubins(goal):
    # Exhaust a one-degree grid of first and last forward turns at unit radius.
    # Walk from both ends. The remaining gap has to be a straight or one arc.
    angles = np.radians(np.arange(360))
    first = angles[:, None]
    last = angles[None, :]
    best = math.inf
    for a in (-1, 1):
        for b in (-1, 1):
            t = first * a
            f = math.radians(goal.heading) - last * b
            start = np.sin(first) + 1j * a * (1 - np.cos(first))
            end = goal.point - np.exp(1j * f) * (np.sin(last) + 1j * b * (1 - np.cos(last)))
            gap = (end - start) * np.exp(-1j * t)
            straight = (
                (abs(gap.imag) < 1e-8)
                & (gap.real >= -1e-8)
                & (abs(np.exp(1j * (f - t)) - 1) < 1e-8)
            )
            lengths = np.where(straight, first + last + gap.real, np.inf)
            best = min(best, lengths.min())
            if a == b:
                middle = ((t - f) * a) % (2 * math.pi)
                error = gap - (np.sin(middle) - 1j * a * (1 - np.cos(middle)))
                lengths = np.where(abs(error) < 1e-8, first + last + middle, np.inf)
                best = min(best, lengths.min())
    return best


@pytest.mark.parametrize(
    "goal", [sw.Pose(5, 0, 0), sw.Pose(0, 0, 180), sw.Pose(1, 4, 90), sw.Pose(2, 5, 0)]
)
def test_dubins_against_exhaustive_search(goal):
    route = sw.dubins(START, goal, 1)
    assert route.length == pytest.approx(_brute_dubins(goal), abs=1e-6)
    assert all(s.length > 0 for s in route.segments)


def test_reeds_shepp_gear_and_heading_bound():
    back = sw.reeds_shepp(START, sw.Pose(-4, 0, 0), 5)
    assert back.length == pytest.approx(4)
    assert back.segments[0].length < 0
    pivot = sw.reeds_shepp(START, sw.Pose(0, 0, 180), 5)
    # Reversing can attain the lower bound |heading change| / max curvature.
    assert pivot.length == pytest.approx(5 * math.pi)
    assert {s.length > 0 for s in pivot.segments} == {False, True}
    rng = random.Random(41)
    for _ in range(25):
        q = sw.Pose(rng.uniform(-20, 20), rng.uniform(-20, 20), rng.uniform(-180, 180))
        r = sw.reeds_shepp(START, q, 5)
        assert r.length == pytest.approx(sw.reeds_shepp(q, START, 5).length)
        assert r.length <= sw.dubins(START, q, 5).length + 1e-7
        # Independently compose arc chords, using inscribed-angle geometry.
        point, t = 0j, 0
        for s in r.segments:
            half = s.length * s.curvature / 2
            chord = 2 * math.sin(half) / s.curvature if half else s.length
            point += rect(chord, t + half)
            t += 2 * half
        assert abs(point - q.point) < 1e-6
        assert rect(1, t) == pytest.approx(rect(1, math.radians(q.heading)))


def test_search_corridor_and_replay():
    goal = sw.Pose(16, 0, 0)
    obstacles = [sh.box(7, -1, 8, 1), sh.box(-3, -6, 22, -5), sh.box(-3, 5, 22, 6)]
    visited = []
    plan = sw.path(START, goal, CAR, obstacles, seconds=8, progress=visited.append)
    assert plan.found and plan.method == "Hybrid A*" and visited[-1] == plan.expanded
    sweep = sw.drive(CAR, plan.route, reference="rear")
    assert not sweep.over_lock and not sw.check(sweep.body, obstacles).violations
    end = sweep.stations[-1].axles[0]
    assert abs(end.point - goal.point) < 1e-6 and abs(end.heading) < 1e-6
    assert sw.path(START, goal, CAR, seconds=0).method == "not found"
    assert not sw.path(START, goal, CAR, cancel=lambda: True).found
    assert not sw.path(START, goal, CAR, [sh.Point(16, 0)]).found
    assert not sw.path(START, goal, TRAIN, [sh.Point(-5, 0)]).found
    direct = sw.path(START, sw.Pose(-3, 0, 0), CAR)
    assert direct.method == "Reeds-Shepp" and direct.route.length == pytest.approx(3)


@pytest.mark.parametrize("bad", [0, -1, math.nan, math.inf, 1e100, "wide", None])
def test_bad_dimensions_or_steps(bad):
    with pytest.raises(DrawingError):
        replace(TRACTOR, wheelbase=bad)
    with pytest.raises(DrawingError):
        sw.drive(CAR, [(0, 0), (3, 0)], step=bad)
    with pytest.raises(DrawingError):
        sw.turn(CAR, 90, bad)


@pytest.mark.parametrize(
    "action",
    [
        lambda: sw.Vehicle(()),
        lambda: sw.Vehicle((TRAILER,)),
        lambda: sw.drive(CAR, []),
        lambda: sw.drive(CAR, [(0, 0), (0, 0)]),
        lambda: sw.drive(CAR, [(0, 0), (2, math.nan)]),
        lambda: sw.drive(CAR, [(0, 0), (10000, 0)]),
        lambda: sw.drive(CAR, [(0, 0), (1, 0), (2, 1)], reference="rear"),
        lambda: sw.drive(CAR, [(0, 0), (1, 0)], cancel=lambda: True),
        lambda: sw.check(sh.box(0, 0, 1, 1), [sh.Polygon()]),
        lambda: sw.check(sh.box(0, 0, 1, 1), [sh.Polygon([(0, 0), (1, 1), (0, 1), (1, 0)])]),
        lambda: sw.check(sh.box(0, 0, 1, 1), [], -1),
        lambda: sw.path(START, START, CAR, grid=math.inf),
    ],
)
def test_invalid_input(action):
    with pytest.raises(DrawingError):
        action()


def test_stationary_and_reverse_trailer_plan():
    stationary = sw.path(START, START, CAR)
    assert stationary.found and stationary.route.length == 0
    still = sw.drive(CAR, stationary.route, reference="rear")
    assert still.body.area == pytest.approx(4.5 * 1.8)
    assert still.stations[0].width == pytest.approx(1.8)
    assert len(still.wheels.geoms) == 4
    reverse = sw.path(START, sw.Pose(-4, 0, 0), TRAIN)
    assert reverse.found
    read = []
    result = sw.drive(TRAIN, reverse.route, reference="rear", progress=read.append)
    assert not result.jackknife and read[-1] == 1
    assert result.stations[-1].axles[-1].x == pytest.approx(-10)
    sheet = sw.draw(result)
    assert sheet.to_xlsx().startswith(b"PK")
    assert b"ENTITIES" in sheet.to_dxf()


def test_real_corner_and_tight_rear_turn():
    corner = sw.drive(CAR, [(0, 0), (3, 0), (3, 4)])
    (jump,) = [r for r in corner.stations if r.rate is None]
    assert jump.distance == pytest.approx(3)
    assert jump.steering > 90 and corner.over_lock[0] == jump.distance
    turned = sw.turn(sw.Vehicle((TRACTOR,)), 90, 3.8, reference="rear")
    assert turned.stations[-1].reference == pytest.approx((3.8, 3.8))
    assert turned.peak_steering == pytest.approx(45)
    assert not turned.over_lock
    tighter = sw.turn(sw.Vehicle((TRACTOR,)), 45, 3.7, reference="rear")
    assert len(tighter.over_lock) == len(tighter.stations)
