"""Hand calculations and independent checks of rooftop solar potential."""

import io
import math
import random
from dataclasses import replace
from functools import lru_cache
from time import perf_counter

import ezdxf
import pypdfium2 as pdfium
import pytest
from openpyxl import load_workbook
from shapely import union_all
from shapely.geometry import Polygon, box

from plan2cad.model import DrawingError
from plan2cad.project.core import Project
from plan2cad.project.facts import BOOK
from plan2cad.sun import solar
from plan2cad.sun.solar import Box, Losses, Panel, Prices, Sun, Wish

PANEL = Panel(1, 2, 400, 0, 180)
OPEN = Sun(45, 180)
FREE = Losses(0, 0, 0, 0, 0)
PRICES = Prices(120000, 8, 3, 20000, 5, 60, 20)
CASE = Wish(box(0, 0, 14, 10), replace(PANEL, tilt=20), 23, 355, 9, 0.5,
            [4.0]*12, [30]*12, 45, -0.4, 0.2, boxes=[Box(4, 2, 6, 4, 3)],
            walkways=[box(8, 0, 9, 10)], horizon=[(0, 5), (180, 15)], prices=PRICES)


def test_geometric_sun():
    # At noon the zenith distance is latitude minus declination. Obliquity about 23.44°.
    for day, dec in ((172, 23.44), (80, 0), (355, -23.44)):
        s = solar.position(30, day, 12)
        assert s.elevation == pytest.approx(60+dec, abs=0.1)
        assert s.azimuth == pytest.approx(180)
        assert solar.day_length(0, day) == pytest.approx(12)
    # At 45 N in June cos(sunset angle) = -tan(23.44°) = -0.434, or 115.7° from noon.
    assert solar.day_length(45, 172) == pytest.approx(15.43, abs=0.02)
    assert solar.day_length(80, 172) == 24
    assert solar.day_length(-80, 172) == 0
    assert solar.position(0, 80, 9).azimuth == pytest.approx(90, abs=0.2)


def test_clear_sky():
    assert solar.air_mass(90) == pytest.approx(1, abs=0.001)
    assert solar.air_mass(30) == pytest.approx(2, abs=0.01)
    assert solar.air_mass(-1) is None
    c = solar.clear_sky(0, 80, 12, 0)
    # Near zenith at sea level a=0.128, b=0.757, k=0.387. Transmitted fraction about
    # 0.642 of 1372 W/m², diffuse about 0.082, horizontal about 994 W/m².
    assert c.dni == pytest.approx(881, abs=4)
    assert c.dhi == pytest.approx(113, abs=2)
    assert c.ghi == pytest.approx(994, abs=5)
    night = solar.clear_sky(0, 80, 22, 0)
    assert night.ghi == night.dhi == night.dni == 0


def test_conservation_and_east_west_symmetry():
    for day in solar.DATES:
        for amount in (0, 1, 5):
            hours = solar.hourly(23, day, amount)
            assert len(hours) == 24
            assert sum(h.global_h for h in hours) == pytest.approx(amount)
            assert sum(h.duration for h in hours) == pytest.approx(solar.day_length(23, day))
            for h, other in zip(hours, reversed(hours)):
                assert 0 <= h.diffuse_h <= h.global_h
                assert solar.tilted(h, 0, 75, 0.8).total == pytest.approx(h.global_h)
                south = solar.tilted(h, 25, 180, 0.2)
                assert south.total == pytest.approx(solar.tilted(other, 25, 180, 0.2).total)
    assert sum(h.global_h for h in solar.hourly(80, 355, 0)) == 0


def test_split_and_tilt_by_hand():
    # At equator sunset hour angle is 90 degrees. Monthly Erbs at Kt=.5 gives .429125.
    hours = solar.hourly(0, 80, 5.24)
    assert sum(h.diffuse_h for h in hours)/5.24 == pytest.approx(0.429125, abs=0.003)
    # Vertical panel, sun normal in plan at 45°. Rb=1, half of sky circumsolar.
    # Beam .4, diffuse .2*(.5+.25)=.15, ground .6*.2/2=.06.
    h = solar.Hour(12, OPEN, 1, 0.6, 0.2, 0.8)
    assert solar.tilted(h, 90, 180, 0.2).total == pytest.approx(0.61)
    assert solar.tilted(h, 90, 180, 0.2, 1, 0).total == pytest.approx(0.06)


def test_box_and_horizon():
    # One metre high, 2 m wide, due south at 45 degrees. Shadow covers 2 of 8 m².
    roof = box(0, 0, 4, 2)
    b = Box(1, -1, 3, 0, 1)
    assert solar.shadow_share(roof, OPEN, [b, b]) == pytest.approx(0.25)
    assert solar.shadow_share(roof, Sun(45, 0), [b]) == 0
    assert solar.shadow_share(roof, Sun(25, 0), horizon=[(350, 10), (10, 50)]) == 1
    field = solar.layout(roof, PANEL, OPEN, 0, boxes=[b])
    shade = solar.shading(field, [OPEN, Sun(45, 0)])
    assert shade.shares == (0.25, 0)
    assert 0 < shade.sky_view < 1
    field = solar.layout(roof, PANEL, OPEN, 0)
    # Horizontal isotropic sky above 30 degrees transmits cos²(30°).
    assert solar.shading(field, [], [(0, 30)]).sky_view == pytest.approx(0.75)
    assert solar.shading(field, [OPEN], [(0, 90)]) == solar.Shade(0, (1,))


def test_spacing_and_low_sun():
    # At 45° tilt and 45° sun, projected depth and gap are both sqrt(2) m.
    field = solar.layout(box(0, 0, 4, 5), replace(PANEL, tilt=45), OPEN, 0,
                         orientation="portrait")
    assert len(field.panels) == 8
    assert field.rows[1].y == pytest.approx(2*math.sqrt(2))
    # At tan(elevation)=1/3, lower half of the second row is shaded.
    shade = solar.shading(field, [OPEN, Sun(math.degrees(math.atan(1/3)), 180)])
    assert shade.shares == (0, 0.25)
    assert 0 < shade.sky_view < 1


def brute(roof, width, height, modes):
    """Try every integer row and every module start, even skipping a space that fits."""
    @lru_cache(None)
    def search(y):
        if y >= height:
            return 0
        best = search(y+1)
        for w, d in modes:
            scores = [0]*(width+1)
            for x in range(w, width+1):
                scores[x] = scores[x-1]
                if roof.covers(box(x-w, y, x, y+d)):
                    scores[x] = max(scores[x], scores[x-w]+1)
            best = max(best, scores[-1]+search(y+d))
        return best
    return search(0)


def test_most_panels_against_exhaustive_search():
    rng = random.Random(42)
    for _ in range(24):
        width, height = rng.randint(5, 10), rng.randint(5, 10)
        x, y = rng.randint(1, width-3), rng.randint(1, height-3)
        roof = box(0, 0, width, height).difference(box(x, y, x+2, y+2))
        for orientation, modes in (("portrait", [(1, 2)]), ("landscape", [(2, 1)]),
                                   ("auto", [(1, 2), (2, 1)])):
            f = solar.layout(roof, PANEL, OPEN, 0, orientation=orientation)
            assert len(f.panels) == brute(roof, width, height, modes)
            assert all(roof.covers(p) for p in f.panels)


def test_rotation_and_access():
    # Roof after setbacks 8 x 6, with a 2 m path through its middle.
    f = solar.layout(box(0, 0, 10, 8), replace(PANEL, azimuth=90), OPEN, 1,
                     [box(4, 0, 6, 8)])
    assert len(f.panels) == 18
    assert all(f.usable.covers(p) for p in f.panels)
    triangle = Polygon([(0, 0), (10, 0), (0, 10)])
    f = solar.layout(triangle, PANEL, OPEN, 0, orientation="portrait")
    assert len(f.panels) == 8+6+4+2


def test_payback_and_discounting():
    assert solar.irr([-100, 60, 60]) == pytest.approx(0.130662386)
    assert solar.irr([-100, 0, 121]) == pytest.approx(0.1)
    assert solar.irr([-100, 90]) == pytest.approx(-0.1)
    # 60 units at Rs 8 and 40 at Rs 3 = 600 per year. Two years at zero discount.
    p = replace(PRICES, cost=2000, subsidy=1000, years=2, interest=0)
    m = solar.finance(100, p)
    assert (m.saving, m.npv, m.lcoe) == (600, 200, 5)
    assert m.payback == pytest.approx(5/3)
    assert m.irr == pytest.approx(0.130662386)
    assert solar.finance(0, p).irr is None
    assert solar.finance(0, p).lcoe is None


def test_energy_and_temperature():
    w = Wish(box(0, 0, 5, 4), PANEL, 23, 355, 9, 0, [4]*12, [20]*12, 45, 0, 0, FREE)
    f = solar.solve(w)
    # Ten 400 W modules x four peak sun hours = 16 kWh each day.
    assert f.kwp == 4 and f.kwh == pytest.approx(5840)
    assert f.months[1].kwh == pytest.approx(448)
    assert f.money is None
    hot = solar.solve(replace(w, temperature_coefficient=-0.4, air=[35]*12))
    assert hot.kwh < f.kwh
    assert hot.months[0].hours[12].cell > 35
    assert hot.months[0].hours[0].cell == 35
    loss = solar.solve(replace(w, losses=replace(FREE, dirt=10, wiring=20)))
    assert loss.kwh == pytest.approx(4204.8)


def test_measured_case():
    start = perf_counter()
    f = solar.solve(CASE)
    print(f"Study {len(f.layout.panels)} panels {f.kwh:.2f} kWh in {perf_counter()-start:.4f} s")
    assert f.money and f.money.saving == pytest.approx(f.kwh*6)
    project = Project("1", "Roof")
    project.change(BOOK, solar.project_values(f))
    assert project.get("solar.kwh") == pytest.approx(f.kwh, rel=1e-5)
    project.change(BOOK, {"solar.watts": 200})
    assert project.get("solar.kwp") == pytest.approx(f.kwp/2)
    assert project.get("solar.kwh") == pytest.approx(f.kwh/2, rel=1e-5)


def test_drawings_and_exports():
    study = solar.solve(CASE)
    before = perf_counter()
    d = solar.draw(study)
    print(f"Three drawings in {perf_counter()-before:.4f} s")
    assert not d.graph
    assert sum(a["kind"] == "area" and a["layer"] == "PV" for a in d.art) == 36
    bars, path = d.pages
    assert sum(a["kind"] == "area" for a in bars.art) == 12
    assert any(a["layer"] == "HORIZON" for a in path.art)
    assert any("assumed" in str(t["head"]) for t in bars.tables)
    with pdfium.PdfDocument(d.to_pdf()) as pdf:
        assert len(pdf) == 3
    doc = ezdxf.read(io.StringIO(d.to_dxf().decode()))
    assert doc.units == ezdxf.units.M
    panels = doc.modelspace().query('LWPOLYLINE[layer=="PV"]')
    assert len([p for p in panels if p.closed]) == 36
    for p in panels:
        if p.closed:
            # A 1 by 2 metre panel at 20 degrees projects to 1.8794 square metres.
            assert Polygon(p.get_points("xy")).area == pytest.approx(1.8794, abs=0.0003)
    book = load_workbook(io.BytesIO(d.to_xlsx()))
    monthly = next(s for s in book if s.title.startswith("Daily light"))
    assert [c.value for c in monthly["A"][3:15]] == list(solar.MONTHS)
    assert sum(c.value for c in monthly["E"][3:15]) == pytest.approx(study.kwh)
    money = next(s for s in book if s.title.startswith("Value over"))
    values = {k: v for k, v in money.values}
    assert values["Net present value, Rs"] == pytest.approx(study.money.npv)


@pytest.mark.parametrize("changes", [
    {"lat": float("nan")}, {"lat": 91}, {"lat": True}, {"spacing_day": 0},
    {"spacing_hour": 0}, {"spacing_day": 1.5}, {"setback": -0.01}, {"setback": 8},
    {"radiation": []}, {"radiation": [float("inf")]*12}, {"radiation": [18]*12},
    {"air": [23]*11}, {"air": ["warm"]*12}, {"noct": None}, {"temperature_coefficient": 1},
    {"albedo": -0.01}, {"panel": replace(PANEL, width=0)}, {"panel": replace(PANEL, tilt=90)},
    {"panel": replace(PANEL, watts=-1)}, {"orientation": "angled"}, {"samples": 0},
    {"losses": Losses(inverter=101)}, {"horizon": [(0, 5), (360, 4)]}, {"horizon": [12]},
    {"horizon": [(90, 91)]}, {"boxes": [Box(2, 3, 2, 4, 5)]}, {"boxes": [Box(2, 3, 3, 4, -1)]},
    {"roof": Polygon()}, {"roof": box(0, 0, 1e6, 1e6)}, {"roof": None},
    {"roof": Polygon([(0, 0), (4, 3), (0, 3), (4, 0)])}, {"walkways": [Polygon()]},
    {"prices": replace(PRICES, cost=0)}, {"prices": replace(PRICES, subsidy=200000)},
    {"prices": replace(PRICES, years=1.5)}, {"prices": replace(PRICES, tariff=-1)},
    {"prices": replace(PRICES, interest=float("nan"))},
])
def test_bad_input(changes):
    with pytest.raises(DrawingError):
        solar.solve(replace(CASE, **changes))


@pytest.mark.parametrize("flows", [[], [0, 1], [-1, 0], [-2, 5, -2], [-1, float("inf")]])
def test_no_unique_conventional_irr(flows):
    with pytest.raises(DrawingError):
        solar.irr(flows)


def test_declination_check_and_polar_limits():
    heights = [solar.position(30, day, 12).elevation for day in (172, 80, 355)]
    print("Noon at 30 N", heights)
    assert solar.clear_sky(0, 80, 6, 0).dni == 0
    for lat, day in ((80, 172), (-80, 355)):
        hours = solar.hourly(lat, day, 4)
        assert sum(h.global_h for h in hours) == pytest.approx(4)
        assert all(h.duration == 1 and h.beam_h >= 0 for h in hours)
    with pytest.raises(DrawingError):
        solar.hourly(80, 355, 1)


def test_one_hour_noct_and_discounted_values():
    # Force 0.8 kWh/m² in the 12 to 13 hour on a horizontal field.
    noon = solar.hourly(0, 17, 1)[12]
    w = Wish(box(0, 0, 1, 2), PANEL, 0, 17, 12, 0, [0.8/noon.global_h]+[0]*11,
             [20]*12, 45, -0.4, 0.2, FREE)
    hour = solar.solve(w).months[0].hours[12]
    assert hour.cell == pytest.approx(45)
    # A 20 degree rise above STC costs 8%, leaving .2944 kWh.
    assert hour.kwh == pytest.approx(0.2944)
    # 110 kWh at Rs 1/kWh after one year at 10% discounts to Rs 100.
    p = Prices(80, 1, 0, 0, 10, 100, 1)
    m = solar.finance(110, p)
    assert m.npv == pytest.approx(20)
    assert m.lcoe == pytest.approx(0.8)
    assert m.irr == pytest.approx(0.375)


def test_diagonal_box_rays_against_projected_area():
    field = box(0, 0, 4, 4)
    obstacles = [Box(0, -2, 2, -1, 2), Box(4, 1, 5, 3, 3)]
    plan = solar.layout(field, replace(PANEL, azimuth=90), OPEN, 0, boxes=obstacles)
    rng = random.Random(22)
    directions = [Sun(rng.uniform(15, 70), rng.uniform(0, 230)) for _ in range(20)]
    measured = solar.shading(plan, directions, samples=16)
    for s, share in zip(directions, measured.shares):
        assert share == pytest.approx(solar.shadow_share(field, s, obstacles), abs=0.02)
    flat = solar.layout(field, PANEL, OPEN, 0)
    assert solar.shading(flat, [], [(0, 45)]).sky_view == pytest.approx(0.5)


def test_irregular_boundaries_and_heights():
    # Widening from 0 to 5 m over a height of 5 m, the first useful bottom is at
    # y = 1, between vertex events. Two rows hold 1 and 3 panels respectively.
    roof = Polygon([(0, 0), (0, 5), (5, 5)])
    plan = solar.layout(roof, PANEL, OPEN, 0, orientation="portrait")
    assert len(plan.panels) == 4
    assert all(roof.covers(p) for p in plan.panels)
    # The top half of a tilted panel is higher than the box. At 45° the ray rises
    # another metre per metre travelled. With a 1 m high box the first 0.5 m is dark.
    module = Panel(1, math.sqrt(2), 400, 45, 180)
    plan = solar.layout(box(0, 0, 1, 1), module, OPEN, 0, boxes=[Box(0, -1, 1, 0, 1)])
    assert solar.shading(plan, [OPEN]).shares == (0.5,)


def test_survey_coordinates_and_oblique_rows():
    x, y = 252000, 2546000
    roof = box(x, y, x+17, y+12).difference(box(x+5, y+2, x+7, y+6))
    walkway = box(x+10, y, x+11, y+12)
    for az in (145, 210, 270):
        p = Panel(1.13, 2.25, 540, 22, az)
        before = perf_counter()
        layout = solar.layout(roof, p, Sun(42, az), 0.65, [walkway])
        print(f"Layout at {az} degrees in {perf_counter()-before:.4f} s")
        assert all(layout.usable.buffer(1e-7).covers(panel) for panel in layout.panels)
        for i, panel in enumerate(layout.panels):
            assert all(panel.intersection(q).area < 1e-7 for q in layout.panels[:i])
        assert solar.shading(layout, [layout.design], samples=2).shares == (0,)


def test_fully_obscured_roof():
    study = solar.solve(replace(CASE, horizon=[(0, 90)], albedo=0))
    assert study.kwh == 0 and study.sky_view == 0
    assert study.money.payback is None
    assert study.money.npv == -100000
    assert solar.draw(study).to_pdf().startswith(b"%PDF")


def test_sky_between_sample_bearings():
    field = solar.layout(box(0, 0, 1, 2), PANEL, OPEN, 0)
    # A triangular skyline covers 10 degrees of azimuth. Its elevation varies linearly
    # from 0 to 90 and back. The mean of sin² over that range is exactly one half.
    for centre in (0, 5, 48.5):
        profile = [((centre-5) % 360, 0), (centre, 90), (centre+5, 0)]
        shade = solar.shading(field, [Sun(40, centre)], profile)
        assert shade.sky_view == pytest.approx(1-5/360, abs=1e-5)
        assert shade.shares == (1,)
    # Repeated peaks at the old patch centres must not hide the entire hemisphere.
    profile = [(a, 90 if a % 10 else 0) for a in range(0, 360, 5)]
    assert solar.shading(field, [], profile).sky_view == pytest.approx(0.5)


def test_oblique_row_shade_against_overlapping_projections():
    module = replace(PANEL, azimuth=155, tilt=35)
    plan = solar.layout(box(0, 0, 8, 9), module, Sun(55, 155), 0,
                        [box(2, 1, 3, 8)])
    rng = random.Random(47)
    directions = [Sun(rng.uniform(6, 45), rng.uniform(90, 220)) for _ in range(12)]
    shade = solar.shading(plan, directions, samples=24)
    # All modules are parallel. Project along the rays onto the roof. The area scale
    # is common, and only one module per ray receives direct light, even at triple overlaps.
    a = math.radians(module.azimuth)
    for s, share in zip(directions, shade.shares):
        az = math.radians(s.azimuth)
        projections = []
        for panel in plan.panels:
            corners = list(panel.exterior.coords)[:4]
            front = max(x*math.sin(a)+y*math.cos(a) for x, y in corners)
            points = []
            for x, y in corners:
                inset = front - x*math.sin(a) - y*math.cos(a)
                rise = inset*math.tan(math.radians(module.tilt))
                length = rise/math.tan(math.radians(s.elevation))
                points.append((x-length*math.sin(az), y-length*math.cos(az)))
            projections.append(Polygon(points))
        # Snap coincident edges after rotating and projecting adjacent panels.
        lit = union_all(projections, grid_size=1e-8).area / sum(p.area for p in projections)
        assert share == pytest.approx(1-lit, abs=0.02)


@pytest.mark.parametrize("changes", [
    {"hour": 24}, {"hour": 0.5}, {"duration": 0}, {"duration": float("nan")},
    {"diffuse_h": 0.7}, {"extra_h": 0}, {"sun": Sun(-1, 180)},
])
def test_invalid_radiation_hour(changes):
    h = solar.Hour(12, OPEN, 1, 0.6, 0.2, 0.8)
    with pytest.raises(DrawingError):
        solar.tilted(replace(h, **changes), 30, 180, 0.2)
