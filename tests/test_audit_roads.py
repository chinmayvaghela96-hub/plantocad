"""Independent checks for the road accuracy audit."""

import io
import math
from types import SimpleNamespace

import numpy as np
import pytest
from openpyxl import load_workbook
from shapely.geometry import LineString, Point, box

from plan2cad import boq, marking
from plan2cad.model import DrawingError
from plan2cad.roads import design, job, lanes, sections, sections_out
from plan2cad.site import curves, highway, street
from plan2cad.site.drawing import Drawing

TOWN = curves.Rules(curves.KINDS["main"], "plain", 60)


def test_transitions_must_fit_the_turn():
    # R=150, Ls=65. The two spirals alone turn 65/150 radians, more than atan(0.1).
    with pytest.raises(DrawingError):
        curves.plan([(0, 0), (400, 0), (800, 40)], TOWN, {0: 150})


@pytest.mark.parametrize("way", [[], [(1, 2)], [(0, 0), (0, 0)], [(0, 0), (math.nan, 1)],
                                 [(0, 0), (1, math.inf)], [(0, 0), ("bad", 1)]])
@pytest.mark.parametrize("method", [curves.plan, curves.follow])
def test_bad_alignment(method, way):
    with pytest.raises(DrawingError):
        method(way, TOWN)


def test_two_coordinate_columns_are_never_point_numbers():
    p, _ = highway.read_line("૧ १०\n૨ २०".encode(), "a.txt")
    assert p.tolist() == [[1, 10], [2, 20]]


@pytest.mark.parametrize("row", ["10,20,-1", "10,20,bad", "10,20,nan", "10,inf,30"])
def test_bad_corner_is_not_dropped_or_designed_automatically(row):
    with pytest.raises(DrawingError):
        highway.read_line(f"X,Y,R\n0,0,\n{row}\n100,100,".encode(), "a.csv")


def test_stations_cover_whole_length():
    road = SimpleNamespace(line=curves.plan([(0, 0), (40.0004, 0)], TOWN)[0],
                           levels=SimpleNamespace(bends=[]), every=200)
    assert list(highway.stations(road)) == [0, 40.0004]


def test_no_integer_truncation_of_bank():
    line, _ = curves.plan([(0, 0), (400, 0), (400, 400)], TOWN, {0: 150})
    a, b, d, e = line.curves[0].points
    left, right, _ = curves.falls(line, np.array([(b + d) / 2]), 0)
    assert [left[0], right[0]] == pytest.approx([-0.04, 0.04])


@pytest.mark.parametrize("r", [-1, float("nan"), math.inf, "bad", 13])
def test_impossible_radius(r):
    # Even the lowest tabulated speed on a plain town road requires 20 m here.
    with pytest.raises(DrawingError):
        curves.plan([(0, 0), (400, 0), (400, 400)], TOWN, {0: r})


def test_decimal_comma():
    coords, _ = highway.read_line(b"X;Y\n1,5;10,5\n2,5;20,5", "a.csv")
    assert coords.tolist() == [[1.5, 10.5], [2.5, 20.5]]


def _road(gradient=0.2, lift=0):
    x, y = np.meshgrid(np.arange(-10, 111, 5), np.arange(-40, 41, 5))
    xyz = np.c_[x.ravel(), y.ravel(), 100 + gradient * y.ravel()]
    points = highway.survey.Points(xyz, ["GL"] * len(xyz), [""] * len(xyz))
    return highway.design(points, highway.Wish(kind="village", lift=lift),
                          (np.array([(0, 0), (100, 0)]), np.zeros(2)))


def test_hillside_cut_and_fill():
    # Higher on the left, lower on the right. Both colours must appear in each view.
    road = _road()
    page = Drawing((-20, -40, 120, 40))
    highway._plan(highway._Map(page, road), 0, 100, 10)
    assert {a["layer"] for a in page.art} >= {"CUT", "FILL"}


def test_hillside_section_shading():
    road = _road()
    section = road.sections[2]
    page = Drawing((0, 0, 30, 30))
    highway._cross(page, road, section, 15, 1, 10, 0.1)
    for layer, area in [("CUT", section.cut), ("FILL", section.fill)]:
        shown = sum(highway.Polygon(a["points"][0]).area for a in page.art if a["layer"] == layer)
        assert shown == pytest.approx(area, abs=0.002)


def test_toe_beyond_sample_window_is_not_an_intersection():
    road = _road(0)
    road.levels.level[:] = 112  # A 2:1 slope needs nearly 24 m beyond the shoulder.
    road.sections.clear()
    highway._sections(road)
    x = road.sections[0]
    assert not x.known or x.toes[0][1] == pytest.approx(100)


def test_two_banks_do_not_add_on_the_common_straight():
    c = curves.Curve(np.zeros(2), 1, 150, 60, 0.04, 65)
    d = curves.Curve(np.zeros(2), 1, 150, 60, 0.04, 65, start=c.points[-1] + 2)
    # Both ramps remove adverse camber here. Neither has entered the next spiral.
    _, right, _ = curves.falls(curves.Line([c, d], [], 500), np.array([d.start]), 0.025)
    assert right[0] == pytest.approx(0)


@pytest.mark.parametrize("label,value", [
    ("RL 123.456 mm", 0.123456), ("−૧૨,૫૦ m LVL", -12.5), ("१२३४५ mm LVL", 12.345),
    ("RL 7.1234", 7.1234), ("RL -2.5 ft", -0.762), ("RL 3′ 6″", 1.0668),
])
def test_level_units_and_signs(label, value):
    assert sections.value_of(label) == pytest.approx(value)


@pytest.mark.parametrize("label,metres", [
    ("3,50 m", 3.5), ("12,500 mm", 12.5), ("2,500", 2.5), ("३.५ m", 3.5),
    ("10'-6\"", 3.2004), ("10′ 6½″", 3.2131),
])
def test_width_units(label, metres):
    assert sections._width(label) == pytest.approx(metres)


def test_slope_keeps_all_digits():
    made = sections.Section("", 1, (0, 0), np.array([[0, 0], [8, 1]]))
    sections._slopes(made, [SimpleNamespace(text="१२,५%", text_center=lambda: (4, 0))])
    assert made.slopes[0].written == made.slopes[0].drawn == 12.5


def test_level_datum_independent_of_sheet_origin():
    made = sections.Section("", 1, (0, 1e6), np.array([[0, 0], [5, 1]]))
    # A 0.1% discrepancy between width and height scales must not multiply a map origin.
    fit = {"unit": 1.001, "zero": 100 - 1e6 * 1.001}
    mark = dict(places=[1e6], value=100, text=1e6, h=1, name="", side=1, box=())
    sections._levels(made, [mark], fit, None)
    assert made.datum == pytest.approx(100)


def test_section_extension_beyond_written_strips():
    ground = np.array([[0., 0], [1, 0], [3, 1], [4, 1]])
    made = sections.Section("", 1, (0, 0), ground.copy(), strips=[sections.Strip("", 1, 3, 2)])
    sections._exact(made)
    np.testing.assert_allclose(made.ground, made.at(ground))


def test_reversing_ground_does_not_move_kerb_to_other_strip():
    ground = np.array([[0., 0], [2, 0], [2, 0.2], [4, 0.2]])
    made = sections.Section("", 1, (0, 0), ground[::-1], bottom=-1)
    assert sections_out.body(made, sections.Strip("", 0, 2)).area == pytest.approx(2)


def test_water_area_and_volume_use_unrounded_geometry():
    # 2 m base, height 0.04 m, so the triangular section holds 40 m³ over 1 km.
    ground = np.array([[0., 0.04], [1, 0], [2, 0.04]])
    made = sections.Section("Pond", 1, (0, 0), ground, water=[(0, 2, 0.04)])
    sheet = load_workbook(io.BytesIO(sections_out.to_xlsx([made]))).active
    assert sheet["C8"].value == pytest.approx(0.04)
    assert "C8" in sheet["C9"].value


def test_dry_section_is_finite():
    made = sections.Section("", 1, (0, 0), np.array([[0., 1], [2, 1]]))
    lake = sections_out._lake(made, (0, 2, 0.5))
    assert lake["deep"] == lake["area"] == lake["wide"] == 0


def test_zero_scale():
    title = SimpleNamespace(kind="text", text="Scale 1:0", h=1, text_center=lambda: (0, 0))
    assert sections.scale_remark([SimpleNamespace(unit=1)], [title])


def _arm(x, y, incoming=2, outgoing=2):
    arm = design.ArmPlan("Road", "", [(0, 0), (x, y)], incoming, outgoing, 3.5, 0, 2)
    arm.line = design.Axis(arm.path)
    arm.stop, arm.mouth = 20, 15
    return arm


def test_no_straight_arrows_when_only_exit_is_right():
    # Southbound turning west. There is no continuing road.
    plan = design.Layout([_arm(0, 100), _arm(-100, 0)], "signal", 9, 0, 0)
    assert design.lane_turns(plan, 0) == [{"right"}, {"right"}]


def test_added_lane_ends_at_drawing_limit():
    arm = _arm(65, 0)
    arm.extra = 1
    plan = design.Layout([arm], "signal", 9, 0, 0)
    assert max(x for line in design.markings(plan)["lanes"] for x, y in line) <= 65


def test_triangular_building_and_boundary_touch():
    plan = SimpleNamespace(road=box(0, 0, 10, 10), footpaths=box(0, -1, 10, 0))
    triangle = [(1, 1), (5, 1), (1, 4)]
    touch = [(10, 0), (12, 0), (12, 2), (10, 2)]
    assert design.conflicts(plan, [triangle, touch]) == [{"area": 6, "outline": triangle}]


@pytest.mark.parametrize("path", [[], [(0, 0)], [(1, 2), (1, 2)], [(0, 0), (math.nan, 1)]])
def test_invalid_axis(path):
    with pytest.raises(DrawingError):
        design.Axis(path)


def test_axis_extends_through_junction():
    line = design.Axis([(0, 0), (100, 0)])
    assert line.point(-5, 2) == pytest.approx((-5, 2))


def test_changes_cannot_silently_drop_an_arm():
    arms = [vars(_arm(x, y)) for x, y in [(100, 0), (0, -100), (-100, 0)]]
    with pytest.raises(DrawingError):
        design.layout(arms, {"control": "signal", "arms": [{}, {}]})


@pytest.mark.parametrize("width", [math.nan, math.inf, "wide"])
def test_invalid_street_width(width):
    with pytest.raises(DrawingError):
        street.solve(street.Wish(width))


def test_paint_stays_in_street_plan():
    # 31 m gives a 21.7 m sample. A dash starting at 19 m must end by 21.7 m.
    out = Drawing((0, 0, 31, 22))
    street._plan(out, street.solve(street.Wish(31))[0], 0, 21.7)
    assert max(y for a in out.art if a["kind"] == "line" and a["layer"] == "MARKING"
               for x, y in a["points"]) <= 21.7


def test_angle_mean_wraps_at_diagonal():
    runs = [SimpleNamespace(start=0, end=10, direction=(1, y)) for y in (0.999, 1.001)]
    assert abs(marking._main_angle(runs)) == pytest.approx(45, abs=0.001)


def test_free_standing_wall_is_not_floor():
    walls = box(-1, -1, 11, 11).difference(box(0, 0, 10, 10)).union(box(2, 2, 3, 4))
    plan = SimpleNamespace(filled=walls, gaps=[], openings=[])
    room, = marking._rooms(plan)[0]
    assert room.area == pytest.approx(98)


@pytest.mark.parametrize("tag,kind", [("SW1", "window"), ("MD1", "door")])
def test_tag_type_uses_whole_prefix(tag, kind):
    opening = SimpleNamespace(footprint=box(0, 0, 1, 0.2), width=1, kind=kind)
    item = SimpleNamespace(text=tag, layer=marking.TEXT)
    tagged = marking._numbered(SimpleNamespace(openings=[opening]), [(item, Point(0, 0))])
    assert tagged[0][1] == tag


def test_conflicting_tags_do_not_merge_door_and_window():
    opening = SimpleNamespace(width=1)
    rows, doubts = marking._schedule([(opening, "A", k) for k in ("door", "window")], "mm")
    assert doubts and {r["kind"] for r in rows} == {"door", "window"}


def _kerbs():
    return [LineString([(0, y), (100, y)]) for y in (0, 7)]


def test_lane_summary_measures_paint():
    made = lanes.mark(_kerbs(), ways=[(50, 3, "one-way")])
    # Starts at 1, 5.5, ..., 95.5. 22 dashes of 1.5 m, no paint in the gaps.
    assert len(made.lanes) == 22
    assert job.summary(SimpleNamespace(marking=made))["lane_m"] == 33


def test_cached_jobs_have_separate_old_layers():
    a = [np.asarray(k.coords) for k in _kerbs()]
    source = job.Source({"KERB": a, "OTHER": [p + [0, 40] for p in a]}, "pdf",
                        marks={"ARROWS": [(50, 3)] * 21})
    first = job.run(source, ["KERB"], unit=1)
    second = job.run(source, ["OTHER"], unit=1)
    assert first.source.old == ["ARROWS"] and not second.source.old


@pytest.mark.parametrize("interval", [0, -1, math.inf, math.nan, "few"])
def test_invalid_arrow_interval(interval):
    with pytest.raises(DrawingError):
        lanes.mark(_kerbs(), arrows=interval)


def test_reversing_chainage_preserves_openings():
    s = lanes.Strip(*_kerbs(), [(1, 3)], [(6, 8)], 7, 2)
    before = s.area
    lanes._flip(s)
    assert s.left_open == [(92, 94)] and s.right_open == [(97, 99)]
    assert before.equals(s.area)


@pytest.mark.parametrize("how, seen", [("freeze", {"VISIBLE"}), ("off", {"VISIBLE", "KERB"})])
def test_hidden_block_is_not_a_kerb(how, seen):
    # As in AutoCAD: frozen, the block is gone; only off, what lies on other layers stays.
    doc = job.ezdxf.new()
    getattr(doc.layers.add("HIDDEN"), how)()
    block = doc.blocks.new("SIDE")
    block.add_line((0, 0), (100, 0), dxfattribs={"layer": "KERB"})
    doc.modelspace().add_blockref("SIDE", (0, 5), dxfattribs={"layer": "HIDDEN"})
    doc.modelspace().add_line((0, 0), (50, 0), dxfattribs={"layer": "VISIBLE"})
    out = io.StringIO()
    doc.write(out)
    assert set(job.read(out.getvalue().encode(), "a.dxf").lines) == seen


def test_explicit_crossing_layer_prevents_guesses():
    pair = [LineString([(x, 0), (x, 7)]) for x in (40, 44)]
    unrelated = [LineString([(10, 20), (10, 30)])]
    assert not lanes.mark(_kerbs(), others=pair, crossings=unrelated).bars


def test_dead_end_does_not_pick_first_of_two_directions():
    # An eastbound approach meets both directions of a north-south road.
    s = lanes.Strip(*_kerbs()[::-1], [], [], 7, 1)
    a = LineString([(100, -60), (100, 60)])
    b = LineString([(104, -60), (104, 60)])
    c = LineString([(108, -60), (108, 60)])
    others = [lanes.Strip(a, b, [], [], 4, 1), lanes.Strip(c.reverse(), b.reverse(), [], [], 4, 1)]
    road = box(0, 0, 100, 7).union(box(100, -60, 108, 60))
    assert lanes._dead_end(s, others, road) == lanes._dead_end(s, others[::-1], road) == "both"


def test_drawing_scale_is_not_the_tail_of_a_ratio(monkeypatch):
    def item(text):
        return SimpleNamespace(kind="text", text=text, src="", filled=False, h=1)
    line = SimpleNamespace(kind="poly", src="", filled=False, closed=False, pen="",
                           outline_points=lambda: [(0, 0), (1, 0)])
    data = dict(items=[line, item("Scale 11:100")], is_scan=False, pages=1, page=1,
                size=(200, 200), clips=[])
    monkeypatch.setattr(job.pdf_reader, "read_pdf", lambda *a, **kw: data)
    assert not job.read(b"", "a.pdf").scales


def test_full_circle_arc_keeps_circumference():
    doc = job.ezdxf.new()
    arc = doc.modelspace().add_arc((0, 0), 10, 0, 360)
    # Straight chords of five degrees understate arc length by less than 0.04%.
    assert job._length(job._points(arc)) == pytest.approx(20 * math.pi, rel=0.0004)


def test_nonfinite_vertical_profile():
    at = np.array([0., 50, 100])
    z = np.array([0., math.nan, 1.])
    with pytest.raises(DrawingError):
        curves.climb(at, z, z, (0, 1), lambda s: 60, TOWN)


def test_reversed_stations_are_not_negative_volume():
    road = SimpleNamespace(sections=[SimpleNamespace(s=x, cut=2, fill=3) for x in (10, 0)])
    with pytest.raises(DrawingError):
        highway.volumes(road)


def test_invalid_speed_is_explained():
    with pytest.raises(DrawingError):
        TOWN.stop(100)


def test_bad_sight_radius():
    with pytest.raises(DrawingError):
        curves.setback(2, 10, 20, 2)


def test_paved_area_is_independent_of_section_interval():
    # Quarter circle with no spiral, widening 0.6 m on the arc only.
    rules = curves.Rules(curves.KINDS["local"], "plain", 30)
    line, _ = curves.plan([(0, 0), (300, 0), (300, 300)], rules, {0: 200})
    road = _road(0)
    road.rules, road.line, road.every = rules, line, 200
    at = highway.stations(road)
    road.sections = [highway.Section(s, np.array([0]), np.array([0]), *pair)
                     for s, pair in zip(at, highway.template(road, at))]
    out = Drawing((0, 0, 400, 400))
    highway._tables(out, road)
    area = 200 * 7 + math.pi * 100 * 7.6
    assert dict(out.tables[0]["rows"])["Paved area"] == f"{area:,.0f} sq m"


def test_short_flat_road_is_not_too_steep():
    s = np.arange(0., 41, 2)
    with pytest.raises(DrawingError, match="drain|minimum"):
        curves.climb(s, s * 0, s * 0, (0, 0), lambda x: 60, TOWN)


def test_at_text_carry_and_angle():
    assert highway.at_text(1999.999) == "2+000"
    assert highway._angle(math.radians(-89.999)) == "90°00'"


def test_no_unqualified_safety_or_drainage_claim():
    road = _road(0)
    road.rules = TOWN
    road.levels, _ = curves._levels([0, 50, 100], [100, 101, 100], lambda s: 60, TOWN)
    assert road.levels.slope(50) == pytest.approx(0)
    page = Drawing((0, 0, 100, 40))
    highway._judge(page, road)
    assert not any("Water runs" in c["text"] or "sees far enough" in c["text"]
                   for c in page.checks)


def test_supplied_shallow_bend_keeps_its_radius():
    # A half degree arc at 1000 m has a tangent just over 4 m, with no spiral here.
    way = [(0, 0), (100, 0), (200, 100 * math.tan(math.radians(0.5)))]
    line, _ = curves.plan(way, TOWN, {0: 1000})
    assert line.curves[0].radius == 1000


def test_table_speed_between_entries_is_not_reduced_on_a_wide_curve():
    rules = curves.Rules(curves.KINDS["main"], "plain", 65)
    assert rules.speed_for(1000) == 65


def test_invalid_vertical_stations():
    with pytest.raises(DrawingError):
        curves.climb(np.array([0.]), np.array([0.]), np.array([0.]), (0, 0), lambda s: 60, TOWN)


def test_survey_decimal_comma_without_header():
    p, _ = highway.read_line(b"10,5;20,5\n30,5;40,5", "a.csv")
    np.testing.assert_allclose(p, [[10.5, 20.5], [30.5, 40.5]])


def test_spirals_by_small_steps():
    rng = np.random.default_rng(802)
    for i in range(24):
        r = rng.uniform(150, 1000)
        turn = rng.uniform(0.5, 2.5) * (-1 if i % 2 else 1)
        heading = rng.uniform(-math.pi, math.pi)
        origin = np.full(2, 1e6 if i % 3 else 0.)
        u = np.array([math.cos(heading), math.sin(heading)])
        v = np.array([math.cos(heading + turn), math.sin(heading + turn)])
        way = [origin - 5000 * u, origin, origin + 5000 * v]
        line, _ = curves.plan(way, TOWN, {0: r})
        c, = line.curves
        # Integrate curvature, then direction vectors. Solve the two tangent legs by projection.
        length = abs(turn) * r + c.ease
        step = length / 20000
        s = (np.arange(20000) + 0.5) * step
        share = np.minimum(1, np.minimum(s, length - s) / c.ease) if c.ease else np.ones_like(s)
        da = share * math.copysign(step / r, turn)
        angles = heading + np.cumsum(da) - da / 2
        path = np.cumsum(np.c_[np.cos(angles), np.sin(angles)] * step, axis=0)
        tangent = np.linalg.lstsq((u + v)[:, None], path[-1], rcond=None)[0][0]
        assert c.tangent == pytest.approx(tangent, abs=0.0001)
        at = 5000 - tangent + np.arange(1, 11) * length / 10
        p, _, _ = line.at(at)
        np.testing.assert_allclose(p, origin - tangent * u + path[1999::2000], rtol=0, atol=0.0002)
        np.testing.assert_allclose(line.beside([0], 3)[0] - way[0], [-3*u[1], 3*u[0]], atol=1e-8)


def test_vertical_curves_by_integrating_gradients():
    rng = np.random.default_rng(851)
    for _ in range(40):
        x = np.arange(0, 601, 1.)
        z = rng.uniform(-10, 10, 3) + rng.choice([0., 1e6])
        levels, miss = curves._levels([0, 300, 600], z, lambda s: 60, TOWN)
        assert not miss
        b, = levels.bends
        grades = np.diff(z) / 300
        # Mean of the endpoint slopes integrates a linear gradient exactly on each interval.
        at = np.linspace(0, 600, 1201)
        if b.length:
            g = np.interp(at, [300 - b.length / 2, 300 + b.length / 2], grades)
            expected = z[0] + np.cumsum((g[:-1] + g[1:]) / 4)
            np.testing.assert_allclose(levels(at[1:]), expected, atol=1e-8, rtol=0)
            np.testing.assert_allclose(levels.slope(at), g, atol=1e-9)
        else:
            np.testing.assert_allclose(levels(x), np.interp(x, [0, 300, 600], z))


def test_setback_by_chord_and_tangents():
    rng = np.random.default_rng(100)
    for _ in range(80):
        r, length, stop = rng.uniform(100, 3000), rng.uniform(10, 300), rng.uniform(20, 250)
        off = rng.uniform(0, 7)
        # Follow the inside lane by equal short steps from the midpoint towards one eye.
        ds = stop / 20000
        angles = np.minimum((np.arange(10000) + 0.5) * ds, length / 2) / (r - off)
        inward = np.sin(angles).sum() * ds
        assert curves.setback(r, length, stop, off) == pytest.approx(off + inward, abs=1e-6)


def test_random_cut_fill_and_volumes():
    rng = np.random.default_rng(151)
    road = _road(0)
    road.sections.clear()
    off = np.arange(-20., 20.25, 0.25)
    for s in np.r_[0., np.sort(rng.uniform(0, 100, 10)), 100.]:
        z = 100 + rng.uniform(-1, 1) + off * rng.uniform(-0.2, 0.2) + 0.2 * np.sin(off)
        pair, = highway.template(road, np.array([s]))
        sec = highway.Section(s, off, z, *pair)
        sec.toes = tuple(highway._toe(sec, p, sign, road.wish) for p, sign in zip(pair, (1, -1)))
        sec.cut, sec.fill = highway._areas(sec, road)
        road.sections.append(sec)
        # Midpoint quadrature over the two halves with independent vertical depths.
        total = np.zeros(2)
        for sign, (toe, height) in zip((1, -1), sec.toes):
            assert height == pytest.approx(np.interp(toe, off, z))
            for a, b, depth in [(0, 1.875, 0.5), (1.875, 3.875, 0.2), (3.875, abs(toe), 0)]:
                dx = (b - a) / 5000
                t = a + (np.arange(5000) + 0.5) * dx
                top = np.interp(t, [0, 1.875, 3.875, abs(toe)], [100, 99.953125, 99.883125, height])
                gap = np.interp(sign * t, off, z) - top + depth
                total += dx * np.array([gap.clip(min=0).sum(), (-gap).clip(min=0).sum()])
        np.testing.assert_allclose([sec.cut, sec.fill], total, atol=1e-6)
    for k, attr in enumerate(("cut", "fill")):
        # Linear interpolation has the same mean as uniformly spaced midpoint samples.
        sample = (np.arange(100000) + 0.5) / 1000
        area = np.interp(sample, [x.s for x in road.sections],
                         [getattr(x, attr) for x in road.sections])
        assert highway.volumes(road)[:, k].sum() == pytest.approx(area.sum() / 1000, abs=0.0001)


def test_random_street_balance_and_fall():
    for width in np.random.default_rng(22).uniform(3, 150, 80):
        parts, _ = street.solve(street.Wish(width))
        ground = street._ground(parts)
        assert ground[-1][-1, 0] == pytest.approx(width, abs=0.001)
        for p, q in zip(ground, ground[::-1]):
            np.testing.assert_allclose(p[:, 1], q[::-1, 1], atol=1e-8)
        for part, p in zip(parts, ground):
            if part.name in ("Carriageway", "Shared street"):
                assert abs(np.diff(p[:, 1]) / np.diff(p[:, 0])) == pytest.approx(0.02)


def test_turned_and_mirrored_lengths():
    rng = np.random.default_rng(549)
    for i in range(14):
        a = rng.uniform(-math.pi, math.pi)
        u = np.array([math.cos(a), math.sin(a)])
        v = np.array([-u[1], u[0]]) * (-1 if i % 2 else 1)
        start = np.full(2, 1e6 if i % 3 else 0.)
        length = rng.uniform(70, 300)
        edges = [LineString([start + d*v, start + d*v + length*u]) for d in (-3.5, 3.5)]
        surface, _ = lanes.road_area(edges)
        assert surface.area == pytest.approx(7 * length, rel=0.0003)
        assert job._length(np.array(edges[0].coords)) == pytest.approx(length)


def test_bulge_both_directions():
    for b in (1, -1, 0.5, -0.5, 2, -2):
        doc = job.ezdxf.new()
        pts = [(1e6, 1e6, b), (1e6 + 20, 1e6, 0)]
        poly = doc.modelspace().add_lwpolyline(pts, format="xyb")
        path = job._points(poly)
        # Sagitta is bulge times half chord. The centre is equidistant from all three points.
        h = 10 * b
        y = (100 - h*h) / (2*h)
        r = math.hypot(10, y)
        np.testing.assert_allclose(np.linalg.norm(path - [1e6 + 10, 1e6 + y], axis=1), r)
        assert np.sign(path[len(path)//2, 1] - 1e6) == -np.sign(b)


def test_diagonal_kerbs_close_perpendicular_to_road():
    kerbs = [LineString([(0, 0), (100, 100)]), LineString([(-5, 5), (95, 105)])]
    # Parallelogram determinant |100 * 5 - 100 * (-5)|.
    assert lanes.road_area(kerbs)[0].area == pytest.approx(1000)


@pytest.mark.parametrize("change", [
    dict(kind="missing"), dict(cut=0), dict(fill=-1), dict(speed=999), dict(side=math.nan),
    dict(camber=0), dict(crust=-1), dict(wide=math.inf), dict(every=-1), dict(lift="high"),
])
def test_highway_rejects_bad_options(change):
    base = _road(0)
    with pytest.raises(DrawingError):
        highway.design(base.points, highway.Wish(**({"kind": "village"} | change)),
                       (np.array([[0., 0], [100, 0]]), np.zeros(2)))


@pytest.mark.parametrize("bad", [dict(lanes=-2), dict(use="missing"), dict(parking="unknown")])
def test_street_choices(bad):
    with pytest.raises(DrawingError):
        street.solve(street.Wish(**bad))


def test_decimal_comma_unicode_and_grouped_values():
    p, _ = highway.read_line("૧૦,૫;२०,५\n૩૦,૫;४०,५".encode(), "a.csv")
    np.testing.assert_allclose(p, [[10.5, 20.5], [30.5, 40.5]])


def test_grouped_coordinate_with_decimal():
    p, _ = highway.read_line(b"X;Y\n1,200.25;2,300.50\n1,300.5;2,400.75", "a.csv")
    np.testing.assert_allclose(p, [[1200.25, 2300.5], [1300.5, 2400.75]])


def test_same_sign_or_reversed_for_small_angles():
    # At a left bend the low edge must remain low throughout the circular portion,
    # even when a right bend starts two metres beyond it.
    a = curves.Curve(np.zeros(2), 1, 150, 60, 0.04, 65)
    b = curves.Curve(np.zeros(2), -1, 150, 60, 0.04, 65, start=a.points[-1] + 2)
    stations = np.array([a.points[2], b.points[1]])
    left, right, _ = curves.falls(curves.Line([a, b], [], 500), stations, 0.025)
    np.testing.assert_allclose(left, [-0.04, 0.04])
    np.testing.assert_allclose(left, -right)


def test_conflicting_pdf_scales_need_a_choice():
    source = job.Source({}, "pdf", scales=[100, 500])
    assert job._unit(source, []) == (0.0, False)


def test_extra_lane_invalid_change_count():
    with pytest.raises(DrawingError):
        design.layout([], {"control": "signal"})


def test_closed_or_crossing_alignment_is_explained():
    with pytest.raises(DrawingError):
        curves.follow([(0, 0), (300, 300), (0, 300), (300, 0)], TOWN)


def test_zero_width_standing_water():
    made = sections.Section("", 1, (0, 0), np.array([[0, 0], [10, 0]]))
    with pytest.raises(DrawingError):
        made.wet((1, 1, 2))


def test_no_unearned_precision_in_strip_agreement():
    # The drawn figure is 10 mm narrower than its corrected 2 m value.
    made = sections.Section("", 1, (0, 0), np.array([[0., 0], [1.99, 0]]),
                            bottom=-1, strips=[sections.Strip("Side", 0, 1.99, 2)])
    sections._exact(made)
    assert sections_out.outline([made])[0]["strips"][0]["off_mm"] == 10


def test_crossed_outline_keeps_both_lobes():
    plan = SimpleNamespace(road=box(0, 0, 10, 10), footpaths=box(0, -1, 10, 0))
    bow = [(1, 1), (5, 5), (1, 5), (5, 1)]
    # Two disjoint interiors, each a triangle of base 4 and height 2.
    assert design.conflicts(plan, [bow])[0]["area"] == 8


def test_tiny_fixed_turn_does_not_lose_precision():
    # Two long tangents and an explicitly specified, near-straight circular arc.
    path = [(0, 0), (10000, 0), (20000, 0.0001)]
    line, _ = curves.plan(path, TOWN, {0: 1e8})
    assert line.curves[0].round == pytest.approx(1, abs=1e-6)
    assert np.isfinite(line.at(line.length)[0]).all()


def test_extreme_street_width():
    with pytest.raises(DrawingError):
        street.solve(street.Wish(1e300))


def test_extreme_highway_width():
    base = _road(0)
    with pytest.raises(DrawingError):
        highway.design(base.points, highway.Wish(kind="village", wide=1e300),
                       (np.array([[0., 0], [100, 0]]), np.zeros(2)))


def test_city_length_and_bearing():
    way = np.array([[1e6, 1e6], [1e6 - 15000, 1e6 + 20000]])
    line, _ = curves.plan(way, TOWN)
    assert line.length == 25000
    p, direction, k = line.at([0, 12500, 25000])
    np.testing.assert_allclose(p[1], way.mean(0))
    np.testing.assert_allclose(k, 0)
    np.testing.assert_allclose(np.sin(direction), 0.8)
    np.testing.assert_allclose(np.cos(direction), -0.6)


def test_random_junction_tapers_and_stop_lines():
    rng = np.random.default_rng(65)
    for _ in range(15):
        a = rng.uniform(-math.pi, math.pi)
        p = _arm(200 * math.cos(a), 200 * math.sin(a))
        p.extra = 1
        p.median = rng.uniform(0.5, 3)
        expected = [10.5, 10.5, 8.75, 7, 7]
        for d, width in zip((20, 80, 95, 110, 150), expected):
            assert p.outer_in(d) - p.median / 2 == pytest.approx(width)
            assert p.line.along(p.line.point(d, width)) == pytest.approx(d)
        plan = design.Layout([p], "signal", 9, 0, 0)
        paint = design.markings(plan)
        assert math.dist(*paint["stops"][0]) == pytest.approx(10.5)
        for bar in paint["zebra"]:
            assert highway.Polygon(bar).area == pytest.approx(1.5)


def test_vertical_length_by_discrete_search():
    # Independent 5 m search. For the coefficients already in the program, integrate
    # the grade change over the visible part, with the remainder on the tangents.
    rng = np.random.default_rng(714)
    for _ in range(60):
        change = rng.uniform(0.009, 0.12)
        summit = rng.choice([True, False])
        # 60 km/h row in the existing table, 80 m stopping distance and 40 m minimum.
        limit = 4.4 if summit else 1.5 + 0.035 * 80
        for length in range(40, 501, 5):
            x = np.arange(0.125, 40, 0.25)
            g = np.minimum(x / length, 0.5) * change
            if g.sum() * 0.25 * 8 <= limit:
                break
        assert curves.bend_length(change, summit, 80, 60) == length


def test_street_kilometre_quantities():
    # Two carriageways of two lanes, one broken separator per carriageway at half duty.
    wish = street.Wish(30, lanes=2)
    made = street.draw(wish)
    rows = dict(made.tables[-1]["rows"])
    assert sum(v for k, v in rows.items() if k.endswith("sq m")) == pytest.approx(30000, abs=3)
    assert next(v for k, v in rows.items() if "m of paint" in k) == 1000


def test_metric_and_imperial_round_trip():
    from plan2cad.scale import parse_length

    rng = np.random.default_rng(522)
    for length in rng.uniform(100, 50000, 100):
        text = marking.format_length(length, "ft")
        assert parse_length(text) == pytest.approx(length, abs=25.4 / 16)
        assert float(marking.format_length(length, "mm")) == pytest.approx(length, abs=0.5)
    assert marking._area_text(0.3048**2, "ft") == "1.0 sq ft"


def test_paint_on_the_ramps_is_in_the_quantities():
    made = lanes.Marking(road=box(0, 0, 10, 10), humps=[box(0, 0, 0.45, 0.5)])
    rows = dict(boq.of_marking(SimpleNamespace(marking=made))["parts"])["Road marking paint"]
    assert [r.amount for r in rows] == pytest.approx([0.225])
