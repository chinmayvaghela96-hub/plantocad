"""Independent checks of sky integrals, room geometry, flux balance and drawing."""

import math
from dataclasses import replace
from time import perf_counter

import numpy as np
import pytest
import shapely
from shapely import affinity
from shapely.geometry import Polygon, box

from plan2cad.light import day
from plan2cad.light.day import (
    Box,
    Changes,
    Glass,
    Reflectance,
    Shade,
    Window,
    Wish,
    components,
    solve,
)
from plan2cad.model import DrawingError
from plan2cad.site.rooms import Opening, Room

ROOM = Polygon([(0, 0), (6, 0), (6, 5), (0, 5)])
CLEAR = Glass(1, 0, 1)
W = Window(0, 1, 5, 0.8, 2.8, CLEAR)
BASE = Wish(ROOM, 3, 0.8, 2, 10000, (W,))


def corner(width, height, distance, sky):
    """Closed solution for one quadrant, integrated in azimuth rather than by edges.

    A = atan(width/distance). At angle u the top has tan(elevation) = h cos(u)/d.
    Integrating the Moon-Spencer law vertically gives sin²/2 + 2 sin³/3.
    Substitute tan(u) in the square term and k sin(u) in the cube term.
    """
    angle = math.atan(width / distance)
    r = math.hypot(height, distance)
    c = distance / r
    s = height / r * math.sin(angle)
    square = angle - c * math.atan(width / r)
    if sky == "uniform":
        return 100 * square / (2 * math.pi)
    cube = math.asin(s) - c**2 * s / math.sqrt(1 - s**2)
    return 100 * (1.5 * square + 2 * cube) / (7 * math.pi)


@pytest.mark.parametrize("sky", ["overcast", "uniform"])
def test_closed_window(sky):
    rng = np.random.default_rng(240)
    xy = rng.uniform([0.01, 0.01], [5.99, 4.99], (100, 2))
    wish = replace(BASE, windows=(replace(W, sill=1.2),), sky=sky)
    expected = [sum(sign * (corner(span, 2, d, sky) - corner(span, 0.4, d, sky))
                    for span, sign in [(5 - x, 1), (1 - x, -1)]) for x, d in xy]
    assert components(wish, xy).sky == pytest.approx(expected, abs=2e-11)
    # At the centre of the bottom edge a window fills half the sky in the limit.
    assert components(replace(BASE, sky=sky), [(3, 1e-7)]).sky[0] == pytest.approx(50, abs=1e-5)


def test_random_rays():
    """Cosine-weighted hemisphere via a uniform disk. Count hits on actual surfaces."""
    rng = np.random.default_rng(571)
    r = np.sqrt(rng.random(240000))
    az = rng.random(len(r)) * math.tau
    x, y, z = r * np.cos(az), r * np.sin(az), np.sqrt(1 - r**2)
    weights = 1 + 2 * z
    # Strip at y=-1..-2, and a horizontal balcony with finite side edges.
    wish = replace(BASE, boxes=(Box(2, -2, 4, -1, 3.1),), shades=(Shade(0, 1, 3, 1, 2.9),))
    points = rng.uniform([0.3, 0.3], [5.7, 4.7], (6, 2))
    got = components(wish, points)
    plain = components(BASE, points)
    for i, (px, py) in enumerate(points):
        t = py / y
        window = (y > 0) & (abs(px + t * x - 3) < 2) & (t * z < 2)
        assert plain.sky[i] == pytest.approx(100 * weights[window].sum() / weights.sum(), abs=0.23)
        left, right = (2 - px) / x, (4 - px) / x
        enter = np.maximum(np.minimum(left, right), (py + 1) / y)
        leave = np.minimum(np.maximum(left, right), (py + 2) / y)
        blocked = (enter < leave) & (enter * z < 2.3)
        slab = (abs(px + 2.1 * x / z - 2) < 1) & (abs(2.1 * y / z - py - 0.5) < 0.5)
        through = window & ~slab
        assert got.sky[i] == pytest.approx(
            100 * weights[through & ~blocked].sum() / weights.sum(), abs=0.23)
        assert got.external[i] == pytest.approx(
            10 * weights[through & blocked].sum() / weights.sum(), abs=0.023)


def test_no_window_and_optical_losses():
    f = solve(replace(BASE, windows=()))
    assert f.average == f.least == f.uniformity == f.share == f.depth == f.bre_average == 0
    assert not f.lux.any() and f.best is None
    assert day.draw(f).tables
    point = [(3, 2)]
    dark = replace(BASE, windows=(replace(W, glass=Glass(0.5, 0.2, 0.5)),))
    assert components(dark, point).total == pytest.approx(components(BASE, point).total / 5)


def test_symmetry_and_rotation():
    xy = np.array([(1, 2), (5, 2), (2.5, 1), (3.5, 1)])
    wish = replace(BASE, shades=[Shade(0, 0, 6, 1, 3)])
    got = components(wish, xy)
    assert got.sky[::2] == pytest.approx(got.sky[1::2])
    room = affinity.rotate(ROOM, 37, origin=(0, 0))
    turned = affinity.rotate(shapely.multipoints(xy), 37, origin=(0, 0))
    assert components(replace(wish, room=room), shapely.get_coordinates(turned)).total == (
        pytest.approx(got.total))


def test_taller_never_brighter_and_union_counted_once():
    previous = solve(BASE).components
    for h in (1, 2, 3, 5, 10, 40):
        block = Box(1, -2, 4, -1, h)
        w = replace(BASE, boxes=(block,), changes=None)
        got = solve(w).components
        assert np.all(got.sky <= previous.sky + 1e-10)
        assert np.all(got.total <= previous.total + 1e-10)
        assert solve(replace(w, boxes=(block, block))).components.total == pytest.approx(got.total)
        previous = got


def test_return_wall_hides_whole_or_part():
    room = Polygon([(0, 0), (6, 0), (6, 2), (2, 2), (2, 6), (0, 6)])
    wish = replace(BASE, room=room, windows=[replace(W, a=3)])
    assert components(wish, [(1, 5)]).sky[0] == 0
    # From (1,3) the ray through (2,2) reaches the window at x=4.
    actual = components(wish, [(1, 3)]).sky[0]
    assert actual > 0
    assert actual == pytest.approx(components(
        replace(BASE, windows=[replace(W, a=3, b=4)]), [(1, 3)]).sky[0])
    f = solve(wish)
    assert shapely.area(f.cells).sum() == pytest.approx(20)
    assert day.draw(f).art


def test_flux_by_hand_and_grid():
    # 6 x 5 x 3, total surface 126, all surfaces reflect half. Uniform sky delivers
    # half the horizontal reference on a vertical pane. Ground reflects 20%, so
    # 8 m² admits 4 + 0.8 reference units. After one bounce 2.4 remain, then
    # 1.2, 0.6 ... giving 4.8 / 126 across the surfaces. BRE theta = 90 degrees.
    r = Reflectance(0.5, 0.5, 0.5, 0.5, 0.2)
    wish = replace(BASE, sky="uniform", reflectance=r, step=0.7)
    f = solve(wish)
    assert f.components.internal == pytest.approx(480 / 126)
    assert f.bre_average == pytest.approx(720 / 94.5)
    assert f.average == pytest.approx(f.components.total.mean())
    assert f.least == f.components.total.min()
    assert f.uniformity == pytest.approx(f.least / f.average)
    assert f.share == pytest.approx(1)
    assert f.lux == pytest.approx(100 * f.components.total)
    assert solve(replace(wish, target=100)).depth == 0


def test_plan_and_comparison():
    o = Opening("window", box(1, -0.2, 5, 0), 4)
    door = Opening("door", box(-0.2, 1, 0, 2), 1)
    room = Room("Study", "work", ROOM, [o, door])
    wish = replace(BASE, room=room, windows=None, changes=Changes(second=Window(2, 1, 5, 0.8, 2.8)))
    f = solve(wish)
    assert f.windows == (Window(0, 1, 5, 0.9, 2.1),)
    assert solve(replace(BASE, windows=[o])).average == pytest.approx(f.average)
    assert len(f.changes) == 4
    assert f.best.name == "Second window"
    for c in f.changes:
        windows = (*f.windows, c.window) if c == f.best else (c.window,)
        revised = solve(replace(wish, windows=windows, changes=None))
        assert revised.average - f.average == pytest.approx(c.gain)


def test_section_and_exports():
    # Head 2 m above plane, obstruction top 4 m above plane and 2 m away.
    # Similar triangles put the no-sky boundary 2 m into the room.
    wish = replace(BASE, boxes=[Box(-1, -3, 7, -2, 4.8)], target=3)
    drawing = day.draw(solve(wish))
    layers = {a["layer"] for a in drawing.art}
    assert {"DAYLIGHT", "GLASS", "NO-SKY", "SKY", "TARGET", "CONTOUR"} <= layers
    limit = next(a for a in drawing.art if a["layer"] == "NO-SKY-LINE")
    assert limit["points"][0][0] == pytest.approx(2)
    assert "BLOCK" in layers
    assert drawing.to_pdf().startswith(b"%PDF")
    assert drawing.to_xlsx().startswith(b"PK")
    assert b"NO-SKY-LINE" in drawing.to_dxf()
    assert len(drawing.tables[-1]["rows"]) == 120


@pytest.mark.parametrize("values", [
    dict(height=math.inf), dict(height=0), dict(room=Polygon()), dict(plane=3),
    dict(step=0), dict(step=0.001), dict(step=math.nan), dict(target=-1),
    dict(outdoor_lux=10**400), dict(outdoor_lux="light"), dict(sky="sunny"),
    dict(windows=[W, W]), dict(windows=[replace(W, a=-1)]), dict(windows=[replace(W, side=4)]),
    dict(windows=[replace(W, head=0.5)]), dict(windows=[replace(W, glass=Glass(frame=1.1))]),
    dict(shades=[Shade(0, 0, 6, 0, 3)]), dict(boxes=[Box(0, 0, 3, 2, 4)]),
    dict(boxes=[Box(1, -2, 2, -1, math.nan)]), dict(changes=Changes(second=W)),
    dict(reflectance=Reflectance(1, 1, 1, 1)), dict(room=Polygon([(0, 0), (1, 1), (1, 0), (0, 1)])),
])
def test_bad_input(values):
    with pytest.raises(DrawingError):
        solve(replace(BASE, **values))


@pytest.mark.parametrize("points", [[], [(math.nan, 1)], [(7, 3)], [(0, 2)], [1], None])
def test_bad_points(points):
    with pytest.raises(DrawingError):
        components(BASE, points)


def test_timed_flat():
    wish = replace(BASE, boxes=[Box(2, -3, 5, -2, 6)], shades=[Shade(0, 1, 5, 1, 3)],
                   windows=[replace(W, head=2.4)], changes=Changes(second=Window(1, 1, 3, 1, 2.4)))
    start = perf_counter()
    f = solve(wish)
    first = perf_counter()
    assert len(f.changes) == 4
    for _ in range(5):
        solve(wish)
    end = perf_counter()
    day.draw(f)
    print(f"One room {first-start:.3f}s, six rooms {end-start:.3f}s, "
          f"one drawing {perf_counter()-end:.3f}s")



def test_sloping_boundary_and_weighted_share():
    shape = Polygon([(0, 0), (4, 0), (0, 4)])
    wish = replace(BASE, room=shape, windows=[replace(W, a=0, b=4)], step=2, changes=None)
    f = solve(wish)
    # A square of area 4 and two right triangles of area 2 each.
    assert shapely.area(f.cells) == pytest.approx([4, 2, 2])
    a, b, c = f.components.total
    assert f.average == pytest.approx((2 * a + b + c) / 4)
    target = (min(a, b) + c) / 2
    assert solve(replace(wish, target=target)).share == pytest.approx(0.75)


def test_floating_box_removes_a_hole():
    # From the eye at (3,2,0.8) the front of the screen at y=-2 projects
    # to half its actual size on the glass. Take the thin-screen limit.
    screen = Box(2, -2.00000001, 4, -2, 3.8, 1.8)
    wish = replace(BASE, boxes=[screen])
    result = components(wish, [(3, 2)])
    cut = 2 * (corner(0.5, 1.5, 2, "overcast") - corner(0.5, 0.5, 2, "overcast"))
    assert result.sky[0] == pytest.approx(2 * corner(2, 2, 2, "overcast") - cut, abs=1e-7)
    assert result.external[0] == pytest.approx(cut / 10, abs=1e-7)


def test_shade_and_obstruction_in_section():
    # A slab edge (-1,3) and roof (-3,5) line up at x=1 on a 1 m plane.
    wish = replace(BASE, plane=1, shades=[Shade(0, 0, 6, 1, 3)], boxes=[Box(0, -4, 6, -3, 5)])
    drawing = day.draw(solve(wish))
    mark = next(a for a in drawing.art if a["layer"] == "NO-SKY-LINE")
    assert mark["points"][0][0] == pytest.approx(1)
    blocked = replace(BASE, shades=[Shade(0, 0, 6, 1, 2.9)], changes=Changes(higher=0.2))
    assert not any("Higher" in c.name for c in solve(blocked).changes)
    with pytest.raises(DrawingError):
        solve(replace(blocked, windows=[replace(W, head=3)]))


def test_plan_constructor_and_multiple_windows():
    from plan2cad.site.rooms import typed

    room = typed("living", 5, 4).rooms[0]
    f = solve(replace(BASE, room=room, windows=None))
    assert len(f.windows) == 1 and f.average > 0
    # Splitting the same window along a vertical mullion of zero width preserves flux.
    pair = [replace(W, b=3), replace(W, a=3)]
    split = solve(replace(BASE, windows=pair))
    assert split.components.total == pytest.approx(solve(BASE).components.total)



def test_fully_screened_and_dark_surfaces():
    black = Reflectance(0, 0, 0, 0, 0, 0)
    wish = replace(BASE, reflectance=black, boxes=[Box(-1, -2, 7, 0, 4)])
    f = solve(wish)
    assert f.average == f.bre_average == 0
    assert not f.components.external.any()
    assert not f.components.sky.any()
    assert f.best is None


def test_reject_excessive_combined_work():
    # Each dimension alone would fit. Reject before constructing shadow polygons.
    windows = [Window(0, i / 4, i / 4 + 0.1, 1, 2) for i in range(20)]
    with pytest.raises(DrawingError, match="coarser"):
        solve(replace(BASE, windows=windows, step=0.06))

