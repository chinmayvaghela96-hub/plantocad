"""Independent boundary and geometry checks for the building rules audit."""

import math
import random
from types import SimpleNamespace

import pytest
import shapely
from shapely import affinity
from shapely.geometry import Polygon, box

from plan2cad.model import DrawingError
from plan2cad.site import comply, land, landuse, looks, parking, permit, plot, rooms, rules
from plan2cad.site.drawing import Drawing

CITY = rules.PLACES["maharashtra"]
AUDA = rules.PLACES["auda"]


def rectangle(w, h, kind="room", name="Room"):
    room = rooms.Room(name, kind, box(0, 0, w, h))
    return rooms.Plan([room], Polygon(), Polygon(), [], [])


def test_line_between_ratings_uses_the_next_clearance():
    # Table 20.1 interpretation in test_site. 11.1 is strictly between 11 and 22.
    assert rules.line_distance(11.1) == rules.line_distance(22)


def test_partial_parking_units():
    # One car through 300, then a second for the first fraction above 300.
    assert rules.parking(AUDA, "house", 500, 400, 300.0005)["cars"] == 2


def test_shop_parking_units():
    # 400.0001 x 3/4 = 300.000075, four started hundreds at two each.
    assert rules.parking(CITY, "shops", 500, 400.0001, 0)["cars"] == 8


def test_parking_whole_flats():
    # 321.6 x 3/4 = 241.2 = four flats at 60.3. Four plus 5% needs five scooters.
    assert rules.parking(CITY, "flats", 500, 321.6, 0, 60.3)["scooters"] == 5


def test_stair_height_excludes_nonexistent_stilt():
    # A 22 m house has no parking floor. The 24 m threshold is not crossed.
    assert "Two stairs" not in rules.stairs(CITY, "house", 22)


def test_unknown_zone_does_not_buy_r1_fsi():
    with pytest.raises(DrawingError):
        rules.fsi(AUDA, "R99", 12, 150)


def test_zero_front_is_not_a_side_margin():
    lot = land.typed(10, 10)
    wish = plot.Wish(place="own", front=0, side=2, rear=1)
    # 6 x 9 after removing the two side strips and the rear strip.
    assert plot.solve(lot, wish)["pick"].ground.area == pytest.approx(54)


def test_two_road_widths_in_model():
    d = plot.draw(land.typed(20, 25), plot.Wish(road=18, road2=6, roads=(1, 2)))
    assert [s.polygon.area for s in d.solids if s.name == "Road"] == pytest.approx([360, 150])


def test_first_floor_cannot_exceed_entire_building():
    r = plot.solve(land.typed(20, 20), plot.Wish(zone="R3", use="house"))
    # The entire 0.3 FSI budget is 120 sq m, so at most 120 can be on the ground.
    assert r["pick"].plate == pytest.approx(120)
    assert plot._parking(r)["cars"] == 1


def test_slab_uses_actual_area_limit():
    assert plot._sized(box(0, 0, 10, 10), 99.95).area == pytest.approx(99.95)


def test_no_room_for_first_floor():
    with pytest.raises(DrawingError):
        plot.draw(land.typed(20, 25), plot.Wish(place="own", height=3, floor=3))


def test_delhi_height_includes_stilt():
    r = plot.solve(land.typed(20, 20), plot.Wish(place="delhi", use="house"))
    assert plot._height(r["pick"], r["wish"]) == pytest.approx(0.45 + 3 + 4 * 3)


def test_rotated_area_on_boundary():
    # Rotation and translation preserve a 300 sq m plot and its single side margin.
    lot = affinity.translate(affinity.rotate(land.typed(15, 20), 27), 1e6, 1e6)
    assert plot.solve(lot, plot.Wish(use="house"))["pick"].ground.area == pytest.approx(202.5)


@pytest.mark.parametrize("options", [
    {"floor": 0}, {"road": float("nan")}, {"roads": (5,)}, {"roads": (1, 1)},
    {"most": -1}, {"place": "own", "cover": float("inf")}, {"floor": "3"},
])
def test_bad_plot_input(options):
    with pytest.raises(DrawingError):
        plot.solve(land.typed(15, 20), plot.Wish(**options))


@pytest.mark.parametrize("shape", [Polygon(), Polygon([(0, 0), (10, 10), (0, 10), (10, 0)])])
def test_bad_land(shape):
    with pytest.raises(DrawingError):
        plot.solve(shape, plot.Wish())


def test_minimum_wc_area_survives_advice():
    plan = rectangle(0.8, 1, "toilet", "WC")
    for advice in (True, False):
        issues = comply.check(plan, comply.Wish(advice=advice))[0]
        assert any(i.key == "size" and i.law and "0.9 sq m" in i.text for i in issues)


def test_unidentified_wall_is_not_open_air():
    p = rectangle(3, 3, "bed", "Bed")
    p.filled = box(-1, -1, 4, 4).difference(p.rooms[0].shape)
    p.rooms[0].openings = p.openings = [rooms.Opening("window", box(0.5, -0.2, 2, 0), 1.5)]
    # One metre of solid wall. A recess 20 cm deep does not reach the outdoors.
    issues, _, rows = comply.check(p, comply.Wish(place="delhi"))
    keys = [i.key for i in issues if i.room == "Bed" and i.key != "size"]
    assert keys == ["open"] and not rows[0][3]


def test_coverage_binds_even_when_margins_do_not():
    # Delhi up to 100 sq m. 99 sq m fits the zero margins but exceeds 90% coverage.
    site = comply.stand(rectangle(9.9, 10), comply.Wish(place="delhi", wide=10, deep=10))
    assert not site["ok"] and any(i.key == "cover" for i in site["issues"])


def test_maharashtra_stilt_counted_once():
    # Six 3 m floors plus plinth plus parking = 21.45 m, below 24 m from the ground.
    wish = comply.Wish(place="maharashtra", use="flats", floors=6, wide=30, deep=30)
    site = comply.stand(rectangle(10, 10), wish)
    assert site["floors"] == 6 and not site["issues"]


def test_shop_floor_triggers_special_margins():
    wish = comply.Wish(place="maharashtra", use="shops", road=12, wide=30, deep=40, floors=1)
    site = comply.stand(rectangle(20, 25), wish)
    assert site["choice"].margin.front == 6 and not site["ok"]


def test_no_silent_reduction_for_margins():
    # Four floors fit at a 3 m side margin. Six need 4 m on this 800 sq m plot.
    wish = comply.Wish(use="flats", road=12, wide=20, deep=40, floors=6)
    site = comply.stand(rectangle(13, 10), wish)
    assert site["floors"] == 5 and any(i.key == "margin" and i.done for i in site["issues"])


def test_permit_keeps_requested_height_for_margins():
    wish = permit.Wish(use="flats", road=12, wide=20, deep=40, floors=6)
    job = permit.plan_job([rectangle(13, 10)], wish)
    assert job.site["choice"].margin.side == 4


def test_open_area_outside_counted_part():
    plan = rectangle(5, 5)
    plan.rooms.append(rooms.Room("Duct", "shaft", box(10, 10, 12, 12)))
    assert permit.built(plan) == pytest.approx(25)


def test_unrounded_permit_totals():
    # 10 x 5.0004 repeated three times totals 150.012, reported as 150.01.
    job = permit.plan_job([rectangle(10, 5.0004)], permit.Wish(wide=20, deep=20, floors=3))
    g = permit._ground(job)
    assert g.needs["fsi"] == pytest.approx(150.012)
    areas = dict.fromkeys(("open", "paved", "green", "loose"), 0)
    total = permit._form(job, g, areas, 0)[1]["rows"][-1]
    assert total[3:5] == [150.01, 150.01]


def test_stilt_lane_must_clear_core():
    zone = box(0, 0, 10, 8.5).difference(box(3, 5.5, 7, 8.5))
    cars, lanes = permit._bays(zone)
    assert all(zone.covers(lane) for lane in lanes)
    assert not any(c.bounds[0] >= 3 and c.bounds[2] <= 7 for c in cars)


def test_parking_at_survey_coordinates():
    far = affinity.translate(land.typed(16.5, 25), 1e6, 1e6)
    r = parking.solve(far, [], parking.Wish())
    # Two rows of ten, four replaced by a wide pair.
    assert parking._count(r["spaces"], "car", "wide") == 18


def test_dead_end_requires_an_intersection():
    # The north-south lane at x=50 does not meet the entire 30 m dead end.
    lanes = [parking.Lane("h", 0, 5, 0, 30), parking.Lane("v", 50, 55, 0, 10)]
    assert parking._dead_end(SimpleNamespace(lanes=lanes)) == 30


def test_overlapping_obstacles_only_occupy_land_once():
    d = Drawing((0, 0, 20, 20))
    core = box(1, 1, 4, 4)
    r = dict(spaces=[], wish=parking.Wish(), loading=0, outline=box(0, 0, 20, 20),
             solids=[core, box(2, 2, 3, 3)], drive=Polygon(), area=0, ramp=None)
    parking._tables(d, r)
    assert dict(d.tables[1]["rows"])["Columns and cores"] == 9


@pytest.mark.parametrize("no", ["૧૨", "१२"])
def test_survey_digit_variants(no):
    p = landuse.Piece(box(0, 0, 5, 5), "", no="12")
    ground = landuse.Ground([p], p.shape)
    rows = landuse.listed(f"Plot,Use\n{no},Shop\n".encode(), "uses.csv")
    assert landuse.fill(ground, rows)["used"] == 1 and p.use == "commercial"


def test_ambiguous_plot_number():
    pieces = [landuse.Piece(box(i, 0, i + 1, 1), "", no="1") for i in range(2)]
    ground = landuse.Ground(pieces, box(0, 0, 2, 1))
    assert not landuse.fill(ground, [{"no": "1", "use": "Shop"}])["used"]


def test_empty_landuse():
    with pytest.raises(DrawingError):
        landuse.draw(landuse.Ground([], box(0, 0, 5, 5)), landuse.Wish())


def test_decimal_flat_counts():
    # 40 whole homes, 42 scooters including visitors. Exact decimal tenths.
    for tenths in range(301, 1000):
        built = tenths * 4 / 0.75
        assert rules.parking(CITY, "flats", 5000, built, 0, tenths / 10)["scooters"] == 42


def test_transformed_house_thresholds():
    for angle in range(1, 90, 7):
        lot = affinity.translate(affinity.rotate(land.typed(15, 20), angle), 1e6, 1e6)
        c = plot.solve(lot, plot.Wish(use="house"))["pick"]
        assert c.ground.area == pytest.approx(202.5), angle


def test_all_sides_front_roads():
    lot = land.typed(10, 12)
    # No non-road side exists. Apply the road margin to all four sides.
    c = plot.solve(lot, plot.Wish(use="house", roads=(1, 2, 3, 4)))["pick"]
    assert c.ground.area == pytest.approx(4 * 6)


def test_common_land_shortfall():
    lot = Polygon([(0, 0), (30, 0), (19.8, 30), (0, 30)])
    # The plot widens away from its rear. A 10 m cut capped at 19.8 m gives only 198.
    spots = plot._common(lot, land.sides(lot), {0, 1, 3}, 201)
    assert all(p.area >= 201 - 1e-7 for p in spots)


def test_height_bands_compare_at_reachable_height():
    # One 12.45 m building has 2.49 m sides and rear, independent of the 15 m band cap.
    wish = plot.Wish(place="maharashtra", most=4, road=15)
    c = plot.solve(land.typed(20, 25), wish)["pick"]
    assert c.built == pytest.approx((20 - 4.98) * (25 - 3 - 2.49) * 4)


def test_sky_required_at_stair():
    # 0.997 x 1.2 = 1.1964, below the 1.2 limit.
    p = rectangle(3, 4, "stair", "Stair")
    p.rooms[0].openings = p.openings = [rooms.Opening("window", box(1, -0.2, 1.997, 0), 0.997)]
    assert "stairlight" in [i.key for i in comply.check(p, comply.Wish())[0]]


def test_equal_names_do_not_share_corrections():
    p = rectangle(3, 4, "bed", "Bed")
    p.rooms.append(rooms.Room("Bed", "bed", box(5, 0, 9, 4)))
    fixed, _, _, _ = comply.mend(p, comply.Wish())
    assert all(r.openings for r in fixed.rooms)


def test_empty_plan_and_bad_floors():
    with pytest.raises(DrawingError):
        comply.stand(rectangle(5, 5), comply.Wish(floors=0, wide=15, deep=20))


def test_typed_site_beyond_plot():
    # Moving a plan beyond the rear edge cannot give it a valid positive rear margin.
    wish = permit.Wish(front=30, left=2, wide=20, deep=20)
    with pytest.raises(DrawingError):
        permit.plan_job([rectangle(5, 5)], wish)


def test_outside_area_marked_in_form():
    job = permit.plan_job([rectangle(5, 5)], permit.Wish(wide=20, deep=20, front=2, left=4))
    g = permit._ground(job)
    areas = dict.fromkeys(("open", "paved", "green", "loose"), 0)
    rows = permit._form(job, g, areas, 0)[0]["rows"]
    # 0.5 m of a 5 m wide building lies in the front margin.
    assert next(r[3] for r in rows if r[0] == "16") == 2.5


def test_partial_shaft_match_does_not_pass_whole_floor():
    def floor(n):
        plan = rectangle(10, 10)
        plan.filled = box(0, 0, 10, 10)
        plan.rooms += [rooms.Room("Lift", "shaft", box(1, 1, 2, 2)),
                       rooms.Room("Duct", "shaft", box(5 + n, 5, 6 + n, 6))]
        return SimpleNamespace(plan=plan, found={"level": n, "units": "mm"}, findings=[],
                               skipped=[], passed=[], name="Floor")

    a, b = floor(0), floor(1)
    looks.over_each_other([a, b])
    assert b.findings and not b.passed


def test_duplicate_identical_shafts():
    def floor(n):
        plan = rectangle(10, 10)
        plan.filled = box(0, 0, 10, 10)
        plan.rooms += [rooms.Room("Lift", "shaft", box(1, 1, 2, 2)),
                       rooms.Room("Lift", "shaft", box(5 + n, 5, 6 + n, 6))]
        return SimpleNamespace(plan=plan, found={"level": n, "units": "mm"}, findings=[],
                               skipped=[], passed=[], name="Floor")

    a, b = floor(0), floor(1)
    looks.over_each_other([a, b])
    assert b.findings


def test_minimum_parking_dimensions():
    with pytest.raises(DrawingError):
        parking.solve(land.typed(10, 15), [], parking.Wish(wide=0))


def test_small_water_body_stays_on_map():
    from tests.test_landuse import ring, town

    place = town(({"natural": "water"}, ring(0, 0, 4, 4)))
    g = landuse.around_place(place, landuse.Wish(50))
    assert landuse.shares(g.pieces)["water"] == pytest.approx(16, abs=0.01)


def test_survey_coordinates_do_not_move_to_other_plot():
    pieces = [landuse.Piece(box(i, 0, i + 2, 2), "", no=str(i)) for i in (0, 10)]
    g = landuse.Ground(pieces, box(0, 0, 12, 2))
    landuse.fill(g, [{"no": "0", "x": "1,1", "y": "1", "use": "Shop"}])
    assert pieces[0].use == "commercial" and not pieces[1].use



def test_decimal_flat_roundoff():
    # Four flats of 30.3 need 161.6 built. Compare exact decimal multiples of 0.3.
    for tenths in range(303, 900, 3):
        flat = tenths / 10
        built = tenths * 16 // 3 / 10
        assert rules.parking(CITY, "flats", 500, built, 0, flat)["scooters"] == 5, flat


@pytest.mark.parametrize("path", ["/api/rules", "/api/approval"])
def test_cache_uses_the_whole_plan(monkeypatch, path):
    from fastapi.testclient import TestClient

    from plan2cad.server import app
    from plan2cad.site import api

    monkeypatch.setattr(api, "_READ", api._READ.copy())

    def read(content, name, page=1):  # the same walls, other rooms
        p = rooms.typed("bed", 4, 5)
        p.rooms[0].name, p.rooms[0].kind = ("AuditFirst", "bed") if content == b"first" else (
            "AuditSecond", "toilet")
        return p

    monkeypatch.setattr(rooms, "read", read)
    client = TestClient(app)

    def posted(what):
        return client.post(path, files={"file": ("p.pdf", what)}).json()

    before, after = posted(b"first"), posted(b"second")
    api._READ.clear()
    fresh = posted(b"second")
    assert fresh != before
    assert after == fresh




@pytest.mark.parametrize("options", [
    {"roads": (0,)}, {"roads": (5,)}, {"long": math.inf}, {"lane": "5"},
    {"built": math.nan}, {"bikes": -1}, {"rise": 0},
])
def test_parking_input_limits(options):
    with pytest.raises(DrawingError):
        parking.solve(land.typed(11, 20), [], parking.Wish(**options))


def test_loading_above_a_thousand():
    # 1000 plus half a square millimetre starts a second unit.
    r = parking.solve(land.typed(16.5, 25), [], parking.Wish(use="shops", built=1000.0000005))
    assert r["loading"] + r["short"]["loading"] == 2


def test_split_plot_keeps_both_pieces(monkeypatch):
    parcel = SimpleNamespace(shape=box(0, 0, 20, 10), no="7", words=["Shop"])
    town = SimpleNamespace(plots=[parcel], roads=box(8, 0, 12, 10), notes=[])
    monkeypatch.setattr(landuse.scheme, "read", lambda *_: town)
    g = landuse.plots(b"", "town.dxf")
    # Two strips of eight by ten, with a four metre road between.
    assert landuse.shares(g.pieces)["commercial"] == pytest.approx(160)


def test_survey_number_collision():
    a = landuse.Piece(box(0, 0, 1, 1), "", no="૧")
    b = landuse.Piece(box(2, 0, 3, 1), "")
    landuse.number([a, b])
    assert int(b.no) != 1


def test_leading_zero_plot_id():
    p = landuse.Piece(box(0, 0, 2, 2), "", no="007")
    g = landuse.Ground([p], p.shape)
    d = landuse.draw(g, landuse.Wish())
    assert d.tables[-1]["rows"][0][0] == "007"


def test_survey_point_with_two_matches():
    pieces = [landuse.Piece(box(i, 0, i + 2, 2), "", no=str(i)) for i in (0, 1)]
    g = landuse.Ground(pieces, box(0, 0, 3, 2))
    assert not landuse.fill(g, [{"no": "9", "use": "Shop", "x": "1.5", "y": "1"}])["used"]


def test_audit_best_band_says_what_it_leaves():
    # 14 x 20 x 5 = 1400. A sixth floor could carry the last 4 of 2.7 x 520. Nobody builds it.
    r = plot.solve(land.typed(20, 26), plot.Wish())
    assert (r["pick"].built, r["pick"].floors) == (pytest.approx(1400), 5)
    assert r["more"] == pytest.approx(4) and max(c.built for c in r["choices"]) == 1404
    said = " ".join(c["text"] for c in plot.draw(land.typed(20, 26), plot.Wish()).checks)
    assert "would add only 4.0 sq m" in said


def test_audit_frontage_is_not_rounded_up():
    # The plot exceeds 100 sq m, so the minimum is 5 m. It is 4 mm short.
    d = plot.draw(land.typed(4.996, 23), plot.Wish(use="house"))
    check = next(c for c in d.checks if "wide at the road" in c["text"])
    assert check["ok"] is False


def test_audit_transformed_parking_threshold():
    # A 10 x 10 house after 1.5 m on one side, 3 m in front, 2 m behind.
    lot = affinity.translate(affinity.rotate(land.typed(11.5, 15), 31), 1e6, 1e6)
    result = plot.solve(lot, plot.Wish(use="house"))
    assert plot._parking(result)["cars"] == 0


def test_audit_r3_does_not_override_narrow_road():
    # Both checks must hold. Being near transit cannot establish 9 m of road width.
    assert rules.use_check(AUDA, "flats", 8, "R3")[0] is False


@pytest.mark.parametrize("kv", [0, -1, math.nan, math.inf, 1201, "11"])
def test_audit_no_invented_line_clearance(kv):
    # The last rating in table 20.1 here is 1200 kV.
    with pytest.raises(DrawingError):
        rules.line_distance(kv)


def test_audit_own_height_below_plinth():
    # No whole floor fits. A negative floor count or area is impossible.
    r = plot.solve(land.typed(20, 20), plot.Wish(place="own", height=0.2))
    assert (r["pick"].floors, r["pick"].built) == (0, 0)


def test_audit_extreme_floor():
    with pytest.raises(DrawingError):
        plot.solve(land.typed(20, 20), plot.Wish(place="maharashtra", floor=1e-310))


def test_audit_no_missing_top_slab():
    # 10 x 10 of cover on 20 x 20. FSI 0.2505 gives 100.2 in two slabs.
    d = plot.draw(land.typed(20, 20), plot.Wish(place="own", cover=25, fsi=0.2505))
    slabs = [s.polygon.area for s in d.solids if s.name.startswith("Slab")]
    assert sum(slabs) == pytest.approx(100.2)


def test_audit_road_on_every_side_has_no_back():
    # Only the two road strips and the two side strips remain on a through plot.
    w = plot.Wish(place="own", front=2, rear=4, side=1, roads=(1, 3))
    assert plot.solve(land.typed(12, 14), w)["pick"].ground.area == pytest.approx(100)


def test_audit_transformed_rectangles_by_hand():
    rng = random.Random(301)
    for i in range(30):
        w, h = rng.uniform(11, 90), rng.uniform(14, 90)
        x = 1e6 if i % 2 else 0
        lot = affinity.translate(affinity.rotate(land.typed(w, h), rng.uniform(0, 360)), x, x)
        if i % 3 == 0:
            lot = shapely.reverse(lot)
        c = plot.solve(lot, plot.Wish(place="own", front=2, rear=4, side=1))["pick"]
        assert c.ground.area == pytest.approx((w - 2) * (h - 6), abs=1e-6)



def test_check_small_light_deficit():
    # 3.5 x 3.6 / 7 = 1.80, window area is only 1.497 x 1.2 = 1.7964.
    p = rectangle(3.5, 3.6, "bed", "Bed")
    p.rooms[0].openings = p.openings = [rooms.Opening("window", box(1, -0.2, 2.497, 0), 1.497)]
    assert "light" in {i.key for i in comply.check(p, comply.Wish())[0]}


def test_check_lift_is_not_sky():
    p = rectangle(3, 4, "bed", "Bed")
    p.rooms.append(rooms.Room("Lift", "shaft", box(0, -2, 3, 0)))
    p.rooms[0].openings = p.openings = [rooms.Opening("window", box(0.5, -0.2, 2, 0), 1.5)]
    assert "window" in {i.key for i in comply.check(p, comply.Wish())[0]}


def test_check_entry_below_minimum():
    p = rectangle(4, 4, "living", "Hall")
    p.rooms[0].openings = p.openings = [rooms.Opening("door", box(1, -0.2, 1.896, 0), 0.896)]
    assert "entry" in {i.key for i in comply.check(p, comply.Wish(use="flats"))[0]}


@pytest.mark.parametrize("width, going, tall", [
    (0.996, 0.25, 3), (1, 0.246, 3), (1, 0.25, 3.006), (1, 0.25, 3),
])
def test_check_stair_limits(width, going, tall):
    # 15 risers at exactly 200 mm for 3 m. 3.006 m needs 200.4 mm.
    p = rectangle(2, 5, "stair", "Stair")
    lines = [((0, i * going), (width, i * going)) for i in range(15)]
    p.stairs = [comply.fittings.Stair([comply.fittings.Flight(lines)], [], "up")]
    keys = {i.key for i in comply.check(p, comply.Wish(tall=tall))[0]}
    assert ("stair0" in keys) == ((width, going, tall) != (1, 0.25, 3))


def test_check_wc_on_boundary_far_from_origin():
    p = rectangle(0.9, 1, "toilet", "WC")
    p.rooms[0].shape = affinity.translate(affinity.rotate(p.rooms[0].shape, 30), 1e6, 1e6)
    assert not any(i.key == "size" and i.law for i in comply.check(p, comply.Wish())[0])


@pytest.mark.parametrize("opts", [
    {"tall": math.nan}, {"glass": 0}, {"tall": "3"}, {"place": "other"}, {"floors": 0},
])
def test_check_invalid_wish(opts):
    with pytest.raises(DrawingError):
        comply.check(rectangle(4, 4), comply.Wish(**opts))


def test_check_empty_plan():
    with pytest.raises(DrawingError):
        comply.check(rooms.Plan([], Polygon(), Polygon(), [], []), comply.Wish())


def test_check_site_does_not_ignore_detached_room():
    p = rectangle(4, 4)
    p.rooms.append(rooms.Room("Bed", "bed", box(30, 0, 33, 3)))
    site = comply.stand(p, comply.Wish(wide=15, deep=20))
    assert not site["ok"] and site["issues"]


def test_check_negative_width_does_not_mirror_site():
    with pytest.raises(DrawingError):
        comply.stand(rectangle(4, 4), comply.Wish(wide=-15, deep=20))


def test_check_named_rooms_get_separate_edits(monkeypatch):
    p = rectangle(3, 4, "bed", "Bed")
    p.rooms.append(rooms.Room("Bed", "bed", box(5, 0, 9, 4)))
    sheet = SimpleNamespace(plan=p, found={"scale": {"proven": True}}, findings=[], passed=[],
                            model=True)
    monkeypatch.setattr(looks, "_opening_ops", lambda s, old, o: [{"x": o.shape.centroid.x}])
    looks.by_rules(sheet, looks.Rules())
    windows = [f for f in sheet.findings if "no window" in f.text]
    assert len(windows) == 2
    for f in windows:
        # The new opening is in the wall just outside its room.
        left, _, right, _ = f.at.buffer(0.2).bounds
        assert f.ops and all(left <= op["x"] <= right for op in f.ops)


def test_check_empty_shaft_names():
    sheets = []
    for n in range(2):
        p = rectangle(10, 10)
        p.filled = box(0, 0, 10, 10)
        p.rooms.append(rooms.Room("", "shaft", box(1, 1, 2, 2)))
        sheets.append(SimpleNamespace(plan=p, found={"level": n}, findings=[], passed=[],
                                      skipped=[], name="Floor"))
    looks.over_each_other(sheets)
    assert not sheets[1].passed



def test_check_wc_after_turns():
    for angle in range(0, 90, 7):
        p = rectangle(0.9, 1, "toilet", "WC")
        p.rooms[0].shape = affinity.translate(affinity.rotate(p.rooms[0].shape, angle), 1e6, 1e6)
        assert not any(i.key == "size" and i.law for i in comply.check(p, comply.Wish())[0]), angle


def test_check_invalid_room_and_stair():
    p = rectangle(0, 4)
    with pytest.raises(DrawingError):
        comply.check(p, comply.Wish())


def test_check_empty_flight():
    p = rectangle(4, 4)
    p.stairs = [comply.fittings.Stair([], [], "up")]
    with pytest.raises(DrawingError):
        comply.check(p, comply.Wish())


def test_check_dimension_advice():
    # Kitchen is 10 mm narrower than 1.8 m but has more than 5 square metres.
    p = rectangle(1.79, 4, "kitchen", "Kitchen")
    assert any(i.key == "size" for i in comply.check(p, comply.Wish())[0])



def approval_checks(job, g):
    out = [Drawing((0, 0, 10, 10), name) for name in ("Site", "Floor plans", "Sections")]
    permit._checks(job, g, {"paved": 0, "open": 10}, out, False)
    return out[0].checks


def test_approval_fsi_excess():
    # 60.1 sq m on 200 in R3 exceeds the 60 sq m budget by 0.1.
    w = permit.Wish(wide=10, deep=20, zone="R3", floors=1)
    job = permit.plan_job([rectangle(5, 12.02)], w)
    checks = approval_checks(job, permit._ground(job))
    assert any(c["ok"] is False and c["text"].startswith("FSI") for c in checks)


def test_approval_short_margin():
    w = permit.Wish(wide=15, deep=20, front=2.496, left=3, floors=1)
    job = permit.plan_job([rectangle(5, 5)], w)
    checks = approval_checks(job, permit._ground(job))
    assert any(c["ok"] is False and c["text"].startswith("Road side margin") for c in checks)


def test_approval_upper_floor_beyond_site():
    w = permit.Wish(wide=15, deep=20, floors=2)
    job = permit.plan_job([rectangle(4, 5), rectangle(16, 5)], w)
    checks = approval_checks(job, permit._ground(job))
    assert any(c["ok"] is False and "first floor" in c["text"].lower() for c in checks)


def test_approval_window_in_elevation():
    p = rooms.typed("bed", 4, 5)
    s = permit.Storey(p, "Ground", 0.45, 0)
    b = permit._solid(s, permit.Wish(glass=1.5))
    assert [end - start for _, k, start, end in b.openings if k == "window"] == pytest.approx([1.5])


def test_approval_opening_schedule_width():
    # A drawn 880 mm door cannot be ordered as a 900 mm door without a change.
    assert permit._size(rooms.Opening("door", box(0, 0, 0.88, 0.2), 0.88)) == ("door", 0.88)


@pytest.mark.parametrize("opts", [
    {"floors": 0}, {"face": "roof"}, {"roads": (5,)}, {"lot": Polygon()},
    {"front": math.inf}, {"left": "1"}, {"place": "delhi"},
])
def test_approval_invalid_choices(opts):
    with pytest.raises(DrawingError):
        permit.plan_job([rectangle(5, 5)], permit.Wish(**({"lot": land.typed(12, 20)} | opts)))


def test_approval_typed_plot_rotated():
    # Side 2 is 20 m long. It must be the horizontal street on the sheet.
    job = permit.plan_job([rectangle(4, 4)], permit.Wish(wide=12, deep=20, roads=(2,)))
    assert job.lot.bounds == pytest.approx((0, 0, 20, 12))


def test_approval_missing_plan_keeps_floor_order():
    with pytest.raises(DrawingError):
        permit.plan_job([rooms.Plan([], Polygon(), Polygon(), [], []), rectangle(4, 4)],
                        permit.Wish(wide=12, deep=20))


def test_approval_stilt_parking_in_check():
    # One required car can stand under a 12 by 12 house. Count it in both outputs.
    w = permit.Wish(wide=20, deep=25, floors=1, stilt=True)
    job = permit.plan_job([rectangle(12, 12)], w)
    g = permit._ground(job)
    g.cars.clear()
    assert permit._parking_plan(job, 100)[1] >= 1
    assert any(c["ok"] and "car space" in c["text"] for c in approval_checks(job, g))



def test_bay_ramp_cannot_displace_a_core():
    # The core is over 8 sq m, not a movable column. A 1 mm clash is still a clash.
    core = box(5.999, 1, 8, 5)
    ramps = parking.ramps(land.typed(30, 30), [core], parking.Wish("inside"))
    assert ramps and all(r.shape.intersection(core).area < 1e-9 for r in ramps)


def test_bay_ramp_boundary_rotations():
    # 25 x 30 is exactly 750, even in a survey grid.
    for angle in range(0, 90, 11):
        lot = affinity.translate(affinity.rotate(land.typed(25, 30), angle), 1e6, 1e6)
        ramps = parking.ramps(lot, [], parking.Wish("inside"))
        assert ramps and {r.wide for r in ramps} == {3}, angle


@pytest.mark.parametrize("every", [-1, math.nan, math.inf, "3", 0.4])
def test_bay_bad_column_grid(every):
    # At 400 mm spacing 450 mm columns overlap.
    with pytest.raises(DrawingError):
        parking.typed_columns(land.typed(10, 10), parking.Wish(every=every))


def test_bay_broken_obstacle():
    crossing = Polygon([(0, 0), (4, 4), (0, 4), (4, 0)])
    with pytest.raises(DrawingError):
        parking.solve(land.typed(11, 20), [crossing], parking.Wish())


def test_bay_partial_parking_level_counts():
    r = parking.solve(land.typed(11, 20), [], parking.Wish())
    # One level plus 0.0001 square metres, at 20% plus 10% visitors.
    r["wish"].built = (r["area"] + 0.0001) / 0.22
    d = Drawing((0, 0, 11, 20))
    parking._judge(d, r)
    assert any("2 levels" in c["text"] for c in d.checks)


def test_bay_directions_are_sampled():
    lot = Polygon([(0, 0), (21, 0), (30, 8), (30, 25), (11, 29), (0, 25)])
    # More than two distinct wall axes. The search uses two and their perpendiculars.
    assert len(parking._turns(lot)) == 4
    assert "every direction" not in " ".join(parking.draw(lot, [], parking.Wish()).notes)


def test_survey_narrow_plot_round_trip():
    p = landuse.Piece(box(1.01, 0, 1.03, 200), "", no="7")
    g = landuse.Ground([p], box(0, 0, 10, 200))
    row = landuse.draw(g, landuse.Wish()).tables[-1]["rows"][0]
    result = landuse.fill(g, [dict(no="7", x=str(row[4]), y=str(row[5]), use="Shop")])
    assert result["used"] == 1


@pytest.mark.parametrize("x", ["nan", "inf", "wrong", "5' 4\"", "5′4″"])
def test_survey_bad_coordinates_are_not_silently_ignored(x):
    p = landuse.Piece(box(0, 0, 3, 3), "", no="7")
    g = landuse.Ground([p], p.shape)
    result = landuse.fill(g, [dict(no="7", x=x, y="1", use="Shop")])
    assert result["lost"] == ["7"] and not p.use


def test_survey_missing_half_coordinate():
    p = landuse.Piece(box(0, 0, 3, 3), "", no="7")
    g = landuse.Ground([p], p.shape)
    result = landuse.fill(g, [dict(no="7", x="999", use="Shop")])
    assert result["lost"] == ["7"] and not p.use


def test_survey_ambiguous_decimal_comma():
    # 1,100 could be 1.1 or 1100. The ID resolves it in favour of the first plot.
    a = landuse.Piece(box(0, 0, 2, 2), "", no="1")
    b = landuse.Piece(box(1099, 0, 1101, 2), "", no="2")
    g = landuse.Ground([a, b], box(0, 0, 1101, 2))
    landuse.fill(g, [dict(no="1", x="1,100", y="1", use="Shop")])
    assert a.use == "commercial" and not b.use


def test_survey_excel_limit():
    import io
    import zipfile

    from openpyxl import Workbook

    # Same archive entry budget as the other list reader in site/lists.py.
    stream = io.BytesIO()
    book = Workbook()
    book.active.append(["Plot", "Use"])
    book.active.append([1, "Shop"])
    book.save(stream)
    with zipfile.ZipFile(stream, "a") as archive:
        for i in range(301):
            archive.writestr(str(i), "")
    with pytest.raises(DrawingError):
        landuse.listed(stream.getvalue(), "lots.xlsx")


def test_survey_invalid_size_and_use():
    p = landuse.Piece(box(0, 0, 3, 3), "other", no="7")
    with pytest.raises(DrawingError):
        landuse.draw(landuse.Ground([p], p.shape), landuse.Wish())


def test_survey_overlapping_uses():
    # Two identical 1 ha lots cannot make two hectares of land.
    a = landuse.Piece(box(0, 0, 100, 100), "industrial")
    b = landuse.Piece(a.shape, "commercial")
    with pytest.raises(DrawingError):
        landuse.draw(landuse.Ground([a, b], a.shape), landuse.Wish())



def test_random_parking_by_integer_units():
    # Work in hundredths of a square metre and units of half a car.
    rng = random.Random(160)
    for _ in range(500):
        home = rng.randrange(1500, 25000)
        built = rng.randrange(100, 20_000_000)
        count = max(1, (built * 3) // (4 * home))
        halves = 4 if home >= 15000 else 2 if home >= 8000 else int(home > 3000)
        p = rules.parking(CITY, "flats", 1000, built / 100, 0, home / 100)
        assert (p["cars"], p["scooters"]) == ((count * halves * 21 + 39) // 40,
                                             (count * 21 + 19) // 20)
        shops = rules.parking(CITY, "shops", 1000, built / 100, 0)
        units = (3 * built + 39999) // 40000
        assert (shops["cars"], shops["scooters"]) == (2 * units, 6 * units)
        p = rules.parking(AUDA, "house", 1000, built / 100, built / 100)
        assert p["cars"] == (0 if built <= 10000 else max(1, (built - 20001) // 10000 + 1))


def test_random_area_parking_and_common_land():
    rng = random.Random(42)
    for a in [750, 751, 2000, 2001, 5000, 5001, 20000, 20001,
              *(rng.randrange(50, 5000000) for _ in range(100))]:
        for use, rate in [("flats", 22), ("shops", 36 if a <= 750 else 48 if a <= 2000 else 60),
                          ("factory", 10), ("park", 10), ("hotel", 50), ("office", 50)]:
            built = rng.randrange(1, 1000000)
            assert rules.parking(AUDA, use, a, built, 0)["area"] == pytest.approx(
                rate * built / 100)
        reserve = 0 if a <= 5000 else (8 * min(a, 20000) + 5 * max(0, a - 20000)) / 100
        assert rules.common_plot(AUDA, a, 20, "factory")[0] == pytest.approx(reserve)
        assert rules.common_plot(AUDA, a, 26)[0] == pytest.approx(max(200, a / 10))
        assert rules.common_plot(CITY, a, 26)[0] == pytest.approx(0 if a < 4000 else a / 10)


def test_random_room_areas_by_unit_cells():
    # The plan is a full rectangle. Count the centres of its 1 m squares after deductions.
    rng = random.Random(61)
    for i in range(12):
        p = rectangle(16, 12)
        for name, kind in [("Lift", "shaft"), ("Stair", "stair"), ("Duct", "shaft"),
                           ("Court", "outside")]:
            x, y = rng.randrange(14), rng.randrange(10)
            p.rooms.append(rooms.Room(name, kind, box(x, y, x + 3, y + 3)))
        cells = [shapely.Point(x + 0.5, y + 0.5) for x in range(16) for y in range(12)]
        net, built = [sum(not any(r.shape.contains(c) for r in p.rooms[k:]) for c in cells)
                      for k in (1, 3)]
        moved = permit._moved(p, lambda g, i=i: affinity.translate(
            affinity.rotate(g, 17 * i, origin=(0, 0)), 1e6, 1e6))
        assert permit.built(moved) == pytest.approx(built)
        assert permit.counted(moved) == pytest.approx(net)


def test_random_plot_budget_by_storeys():
    # Independent search over legal numbers of storeys, with FSI and cover in hundredths.
    rng = random.Random(404)
    for _ in range(40):
        w, h = rng.randint(10, 2000), rng.randint(10, 2000)
        cover, fsi = rng.randint(20, 100), rng.randint(5, 480)
        limit = rng.randint(5, 100)
        wish = plot.Wish(place="own", cover=cover, fsi=fsi / 100, height=limit)
        c = plot.solve(land.typed(w, h), wish)["pick"]
        capacity = min(100 * (w - 6) * (h - 6), cover * w * h)
        legal = [min(n * capacity, fsi * w * h) for n in range(35) if 45 + 300 * n <= 100 * limit]
        assert c.built == pytest.approx(max(legal) / 100)
        assert c.floors == legal.index(max(legal))


def test_random_free_intervals_by_unit_cells():
    rng = random.Random(127)
    for _ in range(200):
        cuts = [sorted(rng.sample(range(-10, 50), 2)) for _ in range(rng.randint(0, 10))]
        got = parking._free(cuts, 0, 40)
        assert all(0 <= a < b <= 40 for a, b in got)
        assert [x for a, b in got for x in range(a, b)] == [
            x for x in range(40) if not any(lo <= x < hi for lo, hi in cuts)]


def test_random_transformed_site_with_hole():
    # Equal side setbacks leave the inner land exclusion intact.
    lot = Polygon([(0, 0), (30, 0), (30, 25), (0, 25)], [box(9, 8, 13, 12).exterior.coords])
    for angle in range(0, 90, 17):
        q = affinity.translate(affinity.rotate(lot, angle), 1e6, 1e6)
        g = plot.solve(q, plot.Wish(place="own"))["pick"].ground
        assert g.difference(q).area < 1e-7
        assert g.area == pytest.approx(24 * 19 - 16)



@pytest.mark.parametrize("args", [
    (CITY, "flats", 500, 700, 125, 0), (CITY, "flats", 500, 700, 125, "60"),
    (CITY, "shops", 500, math.nan, 0), (AUDA, "house", 500, 200, -1),
    (AUDA, "flats", 500, -5, 0), (AUDA, "shops", math.inf, 20, 0),
])
def test_direct_parking_invalid_quantities(args):
    with pytest.raises(DrawingError):
        rules.parking(*args)


@pytest.mark.parametrize("road, area", [(math.nan, 500), ("12", 500), (0, 500), (45, -1)])
def test_direct_fsi_invalid_inputs(road, area):
    with pytest.raises(DrawingError):
        rules.fsi(AUDA, "R1", road, area)


def test_direct_no_automatic_approval_for_incomplete_stair():
    p = rectangle(4, 6, "stair", "Stair")
    lines = [((0, i * 0.26), (1.2, i * 0.26)) for i in range(10)]
    p.stairs = [comply.fittings.Stair([comply.fittings.Flight(lines)], [], "up")]
    job = permit.plan_job([p], permit.Wish(wide=15, deep=20, floors=2, use="flats"))
    out = [Drawing((0, 0, 10, 10), name) for name in ("Site", "Floor plans", "Sections")]
    permit._checks(job, permit._ground(job), {"paved": 0, "open": 20}, out, False)
    assert any("10 steps" in c["text"] for c in out[1].checks)
    assert not any(c["ok"] is True and "stairs" in c["text"] for c in out[1].checks)


def test_direct_common_plot_placement_must_be_checked():
    w = permit.Wish(wide=50, deep=40, floors=1)
    job = permit.plan_job([rectangle(4, 4)], w)
    x, y = job.site["choice"].common.centroid.coords[0]
    # The small footprint fits well within the common plot, clear of external margins.
    job = permit.plan_job([rectangle(4, 4)], permit.Wish(wide=50, deep=40, floors=1,
                                                        left=x - 2, front=y - 2))
    assert job.site["choice"].common.covers(job.foot)
    checks = approval_checks(job, permit._ground(job))
    assert any(c["ok"] is False and "common plot" in c["text"].lower() for c in checks)


def test_direct_real_parking_area_deficit():
    w = permit.Wish(wide=20, deep=20, floors=1, use="flats")
    job = permit.plan_job([rectangle(5, 5)], w)
    g = permit._ground(job)
    # 25 x 22% = 5.5 square metres, while the supplied rectangle gives only 5.49.
    g.cars, g.drive = [box(0, 0, 1, 5.49)], []
    checks = approval_checks(job, g)
    assert any(c["ok"] is False and "Parking of" in c["text"] for c in checks)


def test_direct_missing_typed_dimension():
    with pytest.raises(DrawingError):
        comply.make(rooms.typed("bed", 4, 5), comply.Wish(wide=12))


def test_direct_rules_allow_exact_reachable_height():
    # 0.45 + 3 x 3.85 = 12.00 m. Compare to a height 0.1 mm above the limit.
    assert comply.stair_rule(comply.Wish(floors=3, tall=3.85)) == (1.0, 0.25, 0.2)
    assert comply.stair_rule(comply.Wish(floors=3, tall=3.8501)) == (1.2, 0.25, 0.18)


def test_direct_transformed_ground_keeps_road_distances():
    rng = random.Random(42)
    for i in range(20):
        h = rng.uniform(22, 40)
        lot = Polygon([(0, 0), (40, 0), (34, h), (19, h), (19, 12), (0, 12)])
        lot = affinity.scale(lot, -1 if i % 2 else 1, 1)
        lot = affinity.translate(affinity.rotate(lot, rng.uniform(-180, 180)), 1e6, 1e6)
        result = plot.solve(lot, plot.Wish(place="own", roads=(1, 2)))
        c = result["pick"]
        assert c.ground.difference(lot).area < 1e-7
        for side, required in zip(result["sides"], c.wide):
            assert shapely.LineString(side).distance(c.ground) >= required - 1e-6


def test_direct_area_budget_over_long_plots():
    # Cutting 9 m from each end and 3 m each side on a 30,000 m by 50 m parcel.
    lot = land.typed(30000, 50)
    wish = plot.Wish(place="own", roads=(2, 4), front=9)
    assert plot.solve(lot, wish)["pick"].ground.area == pytest.approx(29982 * 44)



def test_more_rule_intervals():
    # Count thresholds already crossed instead of scanning for the first matching row.
    rng = random.Random(99)
    for value in [6, 9, 12, 15, 18, 24, 30, 36, 45, 60, 75, 100, 150, 200, 250, 450, 500, 750,
                  *(rng.uniform(1, 1200) for _ in range(300))]:
        n = sum(value > x for x in (45, 75, 150, 450))
        assert rules.inner_road(value) == (6, 6, 7.5, 9, 12)[n]
        assert rules.inner_road(value, False) == (6, 7.5, 9, 12, 18)[n]
        n = sum(value > x for x in (60, 100, 200, 500))
        assert rules.frontage(value) == (3, 4, 5, 7, 10.5)[n]
        n = sum(value >= x for x in (9, 12, 18, 30))
        assert rules.most_height(AUDA, "flats", value)[0] == (10, 16.5, 30, 45, 70)[n]
        assert rules.most_height(AUDA, "factory", value)[0] == (10, 16.5, 16.5, 16.5, 16.5)[n]
        delhi = rules.PLACES["delhi"]
        n = sum(value > x for x in (100, 250, 750))
        assert rules.fsi(delhi, "", 12, value)[:2] == ((3.5, 3, 2.25, 2)[n],) * 2
        assert rules.coverage(delhi, value)[0] == (0.9, 0.75, 0.75, 0.5)[n]
        assert rules.line_distance(value) == min(v for k, v in rules.VOLTS if k >= value)


def test_more_road_radius_and_telecom():
    # Check joins and plateaux, including full and part rooms.
    radii = [rules.corner(v) for v in (6, 7, 9, 10, 14, 15, 18, 19)]
    assert radii == [3, 4.5, 4.5, 5, 7, 7.5, 7.5, 9]
    for n in (1, 2, 3, 10, 99):
        for delta in (-0.01, 0, 0.01):
            text = rules.telecom(AUDA, "flats", 930 * n + delta, 16)[0]
            assert int(text.split()[0]) == n + (delta > 0)


def test_more_premium_and_tdr():
    # Large enough to reach the 2.25 cap. First 1.10 is free, next 0.50 premium, 0.65 TDR.
    wish = plot.Wish(place="maharashtra", road=12, price=10000)
    d = plot.draw(land.typed(30, 40), wish)
    cost = dict(next(t["rows"] for t in d.tables if t["title"] == "Cost of paid FSI"))
    assert cost["Rs"] == 2100000  # 600 sq m at 3500 rupees per sq m.
    assert cost["To buy as TDR at the market price, sq m"] == 780


def test_more_random_stilt_and_floor_totals():
    rng = random.Random(916)
    for count in range(1, 9):
        tall = rng.randint(290, 380)
        w = permit.Wish(floors=count, stilt=count % 2 == 0, tall=tall / 100)
        floors, _ = permit._stack([rectangle(5, 6)], w)
        expected = list(range(45, 45 + tall * count, tall))
        assert [s.base * 100 for s in floors] == pytest.approx(
            [z + (300 if w.stilt else 0) for z in expected])
        assert permit._height(permit.Job(w, floors, {}, box(0, 0, 5, 6), (0, 0))) == pytest.approx(
            (expected[-1] + tall) / 100)


def test_more_landuse_by_unit_cells():
    # Two hectares of housing, one hectare each of mixed use and road.
    pieces = [landuse.Piece(box(i * 100, 0, i * 100 + 100, 100), use)
              for i, use in enumerate(["residential", "residential", "mixed", "transport"])]
    d = landuse.draw(landuse.Ground(pieces, box(0, 0, 400, 100)), landuse.Wish())
    assert d.tables[0]["rows"][-1] == ["All", 4, 4, 100]
    here = {row[0]: row[1] for row in d.tables[1]["rows"]}
    assert here["Residential"] == 62.5
    assert here["Commercial"] == 12.5


@pytest.mark.parametrize("name, data", [("a.xlsx", b"bad"), ("b.xlsm", b"PK"), ("c.csv", b"")])
def test_more_damaged_surveys(name, data):
    with pytest.raises(DrawingError):
        landuse.listed(data, name)



def test_report_different_rear_and_side():
    # The 300 sq m AUDA house has 2 m at the back and 1.5 m at one side.
    d = plot.draw(land.typed(15, 20), plot.Wish(use="house"))
    table = next(t for t in d.tables if t["title"] == "Compare building heights")
    assert all("2 m" in row[1] and "1.5 m" in row[1] for row in table["rows"])


def test_report_multiple_street_margins():
    # Each road has its own margin, 6 m for 18 m and 3 m for the narrow street.
    w = plot.Wish(road=18, road2=6, roads=(1, 2))
    r = plot.solve(land.typed(20, 25), w)
    assert r["pick"].wide[:2] == [6, 3]
    d = plot.draw(land.typed(20, 25), w)
    assert any("6 m" in c["text"] and "3 m" in c["text"] and "roads" in c["text"]
               for c in d.checks)


def test_report_scooters_on_site_sheet():
    # One 80 sq m plate at the assumed 75% is one 60 sq m flat.
    # Visitors bring the requirement to 2 scooters and 1 car.
    w = comply.Wish(place="maharashtra", use="flats", floors=1, wide=20, deep=20)
    d = comply._site(comply.stand(rectangle(8, 10), w), w)
    assert any("2 scooters" in c["text"] and "1 car" in c["text"] for c in d.checks)


def test_report_custom_fsi_is_finite():
    d = plot.draw(land.typed(20, 20), plot.Wish(place="own", fsi=99))
    assert not any("no upper limit" in c["text"] for c in d.checks)


def test_report_assumptions_for_parking():
    d = plot.draw(land.typed(20, 20), plot.Wish(most=1))
    # Total area cannot establish access, turning room or a viable layout.
    check = next(c for c in d.checks if "Parking " in c["text"])
    assert check["ok"] is None and "85%" in check["text"]


def test_report_fsi_at_exact_capacity():
    # The last 0.03 sq m of FSI are not free even though the excess is under 0.001 FSI.
    w = permit.Wish(wide=10, deep=20, floors=6, road=12)
    job = permit.plan_job([rectangle(5, 12.001)], w)
    checks = approval_checks(job, permit._ground(job))
    assert any("0.03 sq m of FSI must be bought" in c["text"] for c in checks)


def test_sizes_at_the_limit_that_a_print_stores_a_little_short():
    """A door of 900, a width of 1000 and treads of 250, as a PDF rounds them."""
    p = rectangle(4, 4, "living", "Hall")
    p.rooms[0].openings = p.openings = [rooms.Opening("door", box(1, -0.2, 1.8994, 0), 0.8994)]
    assert "entry" not in {i.key for i in comply.check(p, comply.Wish(use="flats"))[0]}
    p = rectangle(2, 5, "stair", "Stair")
    lines = [((0, i * 0.2494), (0.9993, i * 0.2494)) for i in range(15)]
    p.stairs = [comply.fittings.Stair([comply.fittings.Flight(lines)], [], "up")]
    assert "stair0" not in {i.key for i in comply.check(p, comply.Wish(tall=3))[0]}


def test_a_window_to_something_unread_is_neither_passed_nor_failed():
    """A toilet beside a duct without a name."""
    for wide, want in ((0.6, "open"), (0.2, "vent")):
        p = rectangle(2, 2, "toilet", "Toilet")
        duct = box(0.5, -0.8, 1.5, -0.2)
        p.filled = box(-1, -1, 3, 3).difference(p.rooms[0].shape).difference(duct)
        p.rooms[0].openings = p.openings = [
            rooms.Opening("window", box(0.5, -0.2, 0.5 + wide, 0), wide)]
        issues = [i for i in comply.check(p, comply.Wish())[0] if i.key in ("open", "vent")]
        assert [(i.key, i.law) for i in issues] == [(want, want == "vent")]
