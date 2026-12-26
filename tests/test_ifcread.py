"""IFC examples in metres unless a different project unit is specified."""

import math
import random
from collections import Counter

import pytest
import shapely

from plan2cad import building, convert, ifc, ifcread
from plan2cad.model import DOOR, TEXT, WALL, WINDOW, DrawingError, item_from_dict
from tests.plans import bungalow, house, to_pdf


def sample(rows="", item=20, kind="IFCCOLUMN", unit="#2", schema="IFC4"):
    return f"""ISO-10303-21;
HEADER; FILE_SCHEMA(('{schema}')); ENDSEC;
DATA;
#1=IFCPROJECT('pid',$,'Plans',$,$,$,$,(#9),#3);
#2=IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.);
#3=IFCUNITASSIGNMENT(({unit}));
#4=IFCCARTESIANPOINT((0.,0.,0.));
#5=IFCDIRECTION((0.,0.,1.));
#6=IFCAXIS2PLACEMENT3D(#4,$,$);
#7=IFCLOCALPLACEMENT($,#6);
#8=IFCDIRECTION((1.,0.));
#9=IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-5,#6,#8);
#10=IFCSITE('site',$,'Hill',$,$,#7,$,$,.ELEMENT.,(23,30,0),(-70,-15,0,0),$,$,$);
#11=IFCBUILDING('b',$,'House',$,$,#7,$,$,.ELEMENT.,$,$,$);
#12=IFCBUILDINGSTOREY('f',$,'Level 0',$,$,#7,$,$,.ELEMENT.,0.);
#13=IFCRELAGGREGATES('r',$,$,$,#11,(#12));
#14=IFCRELCONTAINEDINSPATIALSTRUCTURE('c',$,$,$,(#15),#12);
#15={kind}('element',$,'Pier',$,$,#7,#16,$);
#16=IFCPRODUCTDEFINITIONSHAPE($,$,(#17));
#17=IFCSHAPEREPRESENTATION(#9,'Body','SolidModel',(#{item}));
#18=IFCCARTESIANPOINT((0.,0.));
#19=IFCAXIS2PLACEMENT2D(#18,$);
{rows}
ENDSEC; END-ISO-10303-21;
""".encode()


def prism(profile, rows="", **kw):
    return sample(
        f"""#20=IFCEXTRUDEDAREASOLID(#21,#6,#5,3.);
#21={profile};
{rows}""",
        **kw,
    )


RECT = "IFCRECTANGLEPROFILEDEF(.AREA.,$,#19,4.,2.)"


def column(data):
    return ifcread.read(data).storeys[0].columns[0]


@pytest.mark.parametrize(
    "profile,area",
    [
        (RECT, 8),
        ("IFCRECTANGLEHOLLOWPROFILEDEF(.AREA.,$,#19,4.,2.,.25,$,$)", 8 - 3.5 * 1.5),
        ("IFCCIRCLEPROFILEDEF(.AREA.,$,#19,2.)", math.pi * 4),
        ("IFCISHAPEPROFILEDEF(.AREA.,$,#19,4.,6.,.5,1.,$,$,$)", 8 + 4 * 0.5),
        ("IFCLSHAPEPROFILEDEF(.AREA.,$,#19,6.,4.,1.,$,$,$)", 6 + 3),
        ("IFCTSHAPEPROFILEDEF(.AREA.,$,#19,6.,4.,.5,1.,$,$,$,$,$)", 4 + 5 * 0.5),
        ("IFCUSHAPEPROFILEDEF(.AREA.,$,#19,6.,4.,.5,1.,$,$,$)", 8 + 4 * 0.5),
        ("IFCCSHAPEPROFILEDEF(.AREA.,$,#19,6.,4.,.5,1.,$)", 6 * 0.5 + 7 * 0.5 + 2 * 0.5 * 0.5),
    ],
)
def test_sections(profile, area):
    solid = column(prism(profile))
    assert solid.area == pytest.approx(area, rel=0.0001)
    assert solid.volume == pytest.approx(3 * area, rel=0.0001)
    assert solid.section(3).is_empty


def test_comments_escapes_multiline_and_context():
    data = (
        prism(RECT, schema="IFC4X3_ADD2")
        .replace(b"'Pier'", rb"'A''B; /*x*/ \X\E9 \X2\03A9\X0\ \S\D \X4\0001F600\X0\ \\'")
        .replace(b"#20=", b"/* ; #15=XX(); */\n#20 /* a */=\n")
    )
    b = ifcread.read(data)
    assert b.storeys[0].columns[0].name == "A'B; /*x*/ é Ω Ä 😀 \\"
    assert b.project.name == "Plans" and b.global_id == "b" and b.site.global_id == "site"
    assert (b.site.latitude, b.site.longitude) == (23.5, -70.25)
    assert b.site.north == (1, 0) and b.storeys[0].building == "b"


@pytest.mark.parametrize(
    "size,units",
    [
        (0.001, "#22=IFCSIUNIT(*,.LENGTHUNIT.,.MILLI.,.METRE.);"),
        (
            0.3048,
            """#22=IFCCONVERSIONBASEDUNIT($,.LENGTHUNIT.,'ft',#23);
#23=IFCMEASUREWITHUNIT(IFCLENGTHMEASURE(0.3048),#2);""",
        ),
        (
            0.0254,
            """#22=IFCCONVERSIONBASEDUNIT($,.LENGTHUNIT.,'in',#23);
#23=IFCMEASUREWITHUNIT(IFCREAL(25.4),#24);
#24=IFCSIUNIT(*,.LENGTHUNIT.,.MILLI.,.METRE.);""",
        ),
    ],
)
def test_units(size, units):
    b = ifcread.read(prism(RECT, units, unit="#22", schema="IFC2X3"))
    assert b.unit == pytest.approx(size)
    assert b.storeys[0].columns[0].volume == pytest.approx(24 * size**3)


def test_two_rotations_mapping_origin_and_nonuniform_scales():
    data = prism(
        RECT,
        """#22=IFCCARTESIANPOINT((1.,0.,0.));
#23=IFCAXIS2PLACEMENT3D(#22,$,$);
#24=IFCSHAPEREPRESENTATION(#9,'Body','SweptSolid',(#20));
#25=IFCREPRESENTATIONMAP(#23,#24);
#26=IFCCARTESIANPOINT((10.,20.,3.));
#27=IFCDIRECTION((0.,1.,0.));
#28=IFCCARTESIANTRANSFORMATIONOPERATOR3DNONUNIFORM(#27,$,#26,2.,$,1.,3.);
#29=IFCMAPPEDITEM(#25,#28);
#30=IFCAXIS2PLACEMENT3D(#26,#5,#27);
#31=IFCLOCALPLACEMENT(#7,#30);""",
        item=29,
    ).replace(b"'Pier',$,$,#7", b"'Pier',$,$,#31")
    c = column(data)
    # (0,0) -> (10,18) -> (-8,30), extent 8 by 2, height 9.
    assert c.footprint.bounds == pytest.approx((-12, 29, -4, 31))
    assert (c.bottom, c.height, c.volume) == pytest.approx((6, 9, 144))


def test_semicircle_and_chord():
    data = prism(
        "IFCARBITRARYCLOSEDPROFILEDEF(.AREA.,$,#30)",
        """
#22=IFCCIRCLE(#19,2.);
#23=IFCTRIMMEDCURVE(#22,(IFCPARAMETERVALUE(0.)),(IFCPARAMETERVALUE(3.141592653589793)),
.T.,.PARAMETER.);
#24=IFCCARTESIANPOINT((2.,0.)); #25=IFCCARTESIANPOINT((-2.,0.));
#26=IFCPOLYLINE((#24,#25));
#27=IFCCOMPOSITECURVESEGMENT(.CONTINUOUS.,.T.,#23);
#28=IFCCOMPOSITECURVESEGMENT(.CONTINUOUS.,.F.,#26);
#30=IFCCOMPOSITECURVE((#27,#28),.F.);""",
    )
    solid = column(data)
    assert solid.volume == pytest.approx(6 * math.pi, rel=0.0001)
    assert solid.footprint.bounds == pytest.approx((-2, 0, 2, 2), abs=0.0001)


def test_arbitrary_with_triangular_void():
    data = prism(
        "IFCARBITRARYPROFILEDEFWITHVOIDS(.AREA.,$,#23,(#25))",
        """
#22=IFCCARTESIANPOINTLIST2D(((0.,0.),(5.,0.),(5.,3.),(0.,3.),(0.,0.)));
#23=IFCINDEXEDPOLYCURVE(#22,$,.F.);
#24=IFCCARTESIANPOINTLIST2D(((1.,1.),(3.,1.),(1.,2.)));
#25=IFCINDEXEDPOLYCURVE(#24,(IFCLINEINDEX((1,2,3,1))),.F.);""",
    )
    c = column(data)
    assert c.area == 14 and c.volume == 42
    assert len(c.section(1).interiors) == 1


@pytest.mark.parametrize("shape", ["tri", "poly", "brep", "surface"])
def test_pyramid(shape):
    xyz = "((0,0,0),(4,0,0),(4,4,0),(0,4,0),(2,2,3))"
    rows = f"#21=IFCCARTESIANPOINTLIST3D({xyz});"
    faces = [(1, 4, 3, 2), (1, 2, 5), (2, 3, 5), (3, 4, 5), (4, 1, 5)]
    if shape == "tri":
        rows += (
            "#20=IFCTRIANGULATEDFACESET(#21,$,.T.,((1,4,3),(1,3,2),(2,3,5),(1,2,5),"
            "(3,4,5),(4,1,5)),$);"
        )
    elif shape == "poly":
        for i, face in enumerate(faces):
            rows += f"#{30 + i}=IFCINDEXEDPOLYGONALFACE({face});"
        rows += "#20=IFCPOLYGONALFACESET(#21,.T.,(#30,#31,#32,#33,#34),$);"
    else:
        for i, p in enumerate(((0, 0, 0), (4, 0, 0), (4, 4, 0), (0, 4, 0), (2, 2, 3)), 1):
            rows += f"#{50 + i}=IFCCARTESIANPOINT({p});"
        for i, face in enumerate(faces):
            refs = ",".join(f"#{50 + j}" for j in face)
            rows += f"#{30 + i}=IFCPOLYLOOP(({refs}));#{35 + i}=IFCFACEOUTERBOUND(#{30 + i},.T.);"
            rows += f"#{40 + i}=IFCFACE((#{35 + i}));"
        rows += "#45=IFCCLOSEDSHELL((#40,#41,#42,#43,#44));"
        rows += (
            "#20=IFCFACETEDBREP(#45);"
            if shape == "brep"
            else "#20=IFCFACEBASEDSURFACEMODEL((#45));"
        )
    p = column(sample(rows))
    assert p.area == 16
    assert p.section(1.5).area == pytest.approx(4)
    assert p.volume == pytest.approx(16)  # base x height / 3


@pytest.mark.parametrize("bounded", [True, False])
def test_clip_roof(bounded):
    rows = """#22=IFCCARTESIANPOINT((0.,0.,1.));
#23=IFCAXIS2PLACEMENT3D(#22,#5,$); #24=IFCPLANE(#23);
#25=IFCCARTESIANPOINTLIST2D(((0,-2),(3,-2),(3,2),(0,2),(0,-2)));
#26=IFCINDEXEDPOLYCURVE(#25,$,.F.);
#28=IFCBOOLEANCLIPPINGRESULT(.DIFFERENCE.,#20,#27);"""
    rows += (
        "#27=IFCPOLYGONALBOUNDEDHALFSPACE(#24,.F.,#6,#26);"
        if bounded
        else "#27=IFCHALFSPACESOLID(#24,.F.);"
    )
    c = column(prism(RECT, rows, item=28))
    assert c.section(0.5).area == 8
    assert c.section(2).area == (4 if bounded else 0)
    assert c.volume == pytest.approx(16 if bounded else 8)


def test_sloping_cut():
    data = prism(
        RECT,
        """#22=IFCDIRECTION((-1.,0.,1.));
#23=IFCAXIS2PLACEMENT3D(#4,#22,$); #24=IFCPLANE(#23);
#25=IFCHALFSPACESOLID(#24,.F.);
#26=IFCBOOLEANCLIPPINGRESULT(.DIFFERENCE.,#20,#25);""",
        item=26,
    )
    c = column(data)  # 0 < z < x, width 2
    assert c.volume == pytest.approx(4)
    assert c.section(0.5).area == pytest.approx(3)


def test_unknown_does_not_become_a_box():
    b = ifcread.read(sample("#20=IFCREVOLVEDAREASOLID($,$,$,1.);"))
    assert b.unsupported == {"IFCREVOLVEDAREASOLID": 1}
    assert not ifcread.plan(b.storeys[0])


def test_bad_files():
    data = prism(RECT)
    rng = random.Random(231)
    for _ in range(80):
        i = rng.randrange(len(data))
        with pytest.raises(DrawingError):
            ifcread.read(data[:i] + b"\x00" + data[i + 1 :])
    for invalid in (
        b"",
        b"xyz",
        data[:-80],
        data.replace(b"#7=IFCLOCALPLACEMENT($", b"#7=IFCLOCALPLACEMENT(#7"),
        data.replace(b"#5,3.", b"#5," + b"(" * 500 + b"1" + b")" * 500),
        data.replace(b"#14=", b"#12="),
    ):
        with pytest.raises(DrawingError):
            ifcread.read(invalid)
    for at in (0, -1, math.inf, math.nan):
        with pytest.raises(DrawingError):
            ifcread.plan(ifcread.read(data).storeys[0], at)


def test_door_cut_and_swing():
    data = prism(
        RECT,
        """
#22=IFCRECTANGLEPROFILEDEF(.AREA.,$,#19,1.,2.2);
#23=IFCEXTRUDEDAREASOLID(#22,#6,#5,2.);
#24=IFCSHAPEREPRESENTATION(#9,'Body','SweptSolid',(#23));
#25=IFCPRODUCTDEFINITIONSHAPE($,$,(#24));
#26=IFCOPENINGELEMENT('hole',$,'Hole',$,$,#7,#25,$);
#27=IFCDOOR('door',$,'Door',$,$,#7,$,$,2.,1.,.DOOR.,.SINGLE_SWING_RIGHT.,$);
#28=IFCRELVOIDSELEMENT('void',$,$,$,#15,#26);
#29=IFCRELFILLSELEMENT('fill',$,$,$,#26,#27);""",
        kind="IFCWALL",
    )
    floor = ifcread.read(data).storeys[0]
    wall, door = floor.walls[0], floor.doors[0]
    assert wall.volume == pytest.approx(24 - 2 * 2)
    assert wall.section(1).area == 6 and wall.section(2.5).area == 8
    assert door.host == wall.global_id and wall.openings[0].global_id == "hole"
    assert door.operation == "SINGLE_SWING_RIGHT" and door.sill == 0
    assert not any(i.layer == DOOR for i in ifcread.plan(floor, 2.5))
    (arc,) = [i for i in ifcread.plan(floor) if i.kind == "arc"]
    assert arc.r == 1000 and arc.sure
    assert arc.c == pytest.approx((500.0, 1000.0))
    assert (arc.a0, arc.a1) == (90, 180)
    assert door.opening_id == "hole" and wall.openings[0].filled_by == "door"
    door.operation = ""
    assert not any(i.kind == "arc" for i in ifcread.plan(floor, assume_left=False))


@pytest.mark.parametrize("plans", [[house(7, furniture=False)], [bungalow(), bungalow(True)]])
def test_writer_to_cut_to_dxf(monkeypatch, plans):
    # Save the metres and shapes at the writer boundary, before STEP rounding.
    original, write = [], ifc.write

    def capture(storeys, *args, **kwargs):
        original.extend(storeys)
        return write(storeys, *args, **kwargs)

    monkeypatch.setattr(ifc, "write", capture)
    floors = []
    for i, truth in enumerate(plans):
        got = convert.read(to_pdf(truth)[0], "house.pdf", 0)
        floors.append(
            dict(
                name="First" if i else "Ground",
                items=[item_from_dict(v) for v in got["items"]],
                mm_per_unit=got["scale"]["mm_per_unit"],
            )
        )
    b = ifcread.read(building.build(floors)["ifc"].encode())
    assert len(original) == len(b.storeys)
    if len(plans) == 2:
        assert b.storeys[0].stairs[0].parts and b.storeys[2].slabs
        assert b.skipped == {"IFCRAILING": 3}
        assert not b.unsupported
    for floor, src in zip(b.storeys[: len(plans)], original):
        assert floor.elevation == pytest.approx(src.level)
        walls = shapely.union_all(
            [s.polygon for s in src.solids if s.material == "wall" and s.bottom <= 1.2 < s.top]
        )
        net = shapely.union_all([w.section(src.level + 1.2) for w in floor.walls])
        assert net.symmetric_difference(walls).area < 0.001 * walls.area
        assert net.hausdorff_distance(walls) < 0.001
        for w in floor.walls:
            if w.kind == "IFCWALLSTANDARDCASE":
                assert len(w.axis) == 2 and w.layers[0].name == "Wall"
                assert w.thickness == pytest.approx(w.layers[0].thickness, abs=0.001)
        panels = {s.name: s for s in src.solids if s.material in ("door", "glass")}
        assert len(floor.openings) == len(floor.windows) + len(floor.doors) == len(panels)
        for e in floor.windows + floor.doors:
            panel = panels[e.name]
            assert e.host in {w.global_id for w in floor.walls}
            assert e.footprint.hausdorff_distance(panel.polygon) < 0.001
            assert e.sill == pytest.approx(panel.bottom, abs=0.001)
            assert e.height == pytest.approx(panel.top - panel.bottom, abs=0.001)
            assert e.width == pytest.approx(
                max(
                    math.dist(a, b)
                    for a, b in zip(
                        panel.polygon.exterior.coords, panel.polygon.exterior.coords[1:]
                    )
                ),
                abs=0.001,
            )
        for space, (name, p) in zip(floor.spaces, src.rooms, strict=True):
            assert space.long_name == name
            assert space.area == pytest.approx(p.area, rel=0.001)
        items = ifcread.plan(floor)
        assert {WALL, WINDOW, DOOR, TEXT} <= {i.layer for i in items}
        assert sum(i.kind == "arc" for i in items) == len(floor.doors)
        result = convert.read(convert.build_dxf(items, 1.0), "cut.dxf")
        assert result["scale"]["mm_per_unit"] == 1
        layout, _, _ = convert.layout([item_from_dict(d) for d in result["items"]], 1.0)
        assert Counter(o.kind for o in layout.openings) == {
            "window": len(floor.windows),
            "door": len(floor.doors),
        }
        assert layout.filled.area == pytest.approx(
            shapely.union_all([w.footprint for w in floor.walls]).area, rel=0.001
        )


def test_random_translated_tilting_prisms():
    rng = random.Random(73)
    for _ in range(15):
        dx, dy = rng.uniform(-2, 2), rng.uniform(-2, 2)
        data = prism(RECT, f"#22=IFCDIRECTION(({dx},{dy},1.));")
        c = column(data.replace(b"#21,#6,#5,3.", b"#21,#6,#22,3."))
        # At every horizontal slice the base is simply translated.
        z = rng.uniform(0.05, 0.95) * c.height
        expected = shapely.box(dx * z - 2, dy * z - 1, dx * z + 2, dy * z + 1)
        assert c.section(z).symmetric_difference(expected).area < 1e-7
        assert c.volume == pytest.approx(8 * c.height)


def test_cycles_in_maps_and_spatial_structure():
    mapped = sample("""#20=IFCMAPPEDITEM(#21,#22);
#21=IFCREPRESENTATIONMAP(#6,#17);
#22=IFCCARTESIANTRANSFORMATIONOPERATOR3D($,$,#4,$,$);""")
    assert "cycles" in column(mapped).issue
    with pytest.raises(DrawingError):
        ifcread.read(prism(RECT).replace(b"(#15),#12", b"(#15),#15"))


def test_indexed_arc_and_negative_direction():
    data = prism(
        "IFCARBITRARYCLOSEDPROFILEDEF(.AREA.,$,#23)",
        """
#22=IFCCARTESIANPOINTLIST2D(((1.,0.),(0.,1.),(-1.,0.)));
#23=IFCINDEXEDPOLYCURVE(#22,(IFCARCINDEX((1,2,3)),IFCLINEINDEX((3,1))),.F.);""",
    )
    c = column(data.replace(b"((0.,0.,1.))", b"((0.,0.,-1.))"))
    assert c.bottom == -3 and c.height == 3
    assert c.section(-1).area == pytest.approx(math.pi / 2, rel=0.0001)


def test_an_unsupported_piece_prevents_a_partial_plan():
    data = prism(RECT, "#22=IFCSPHERE(#6,1.);").replace(
        b"'SolidModel',(#20)", b"'SolidModel',(#20,#22)"
    )
    b = ifcread.read(data)
    assert b.unsupported == {"IFCSPHERE": 1}
    assert not ifcread.plan(b.storeys[0])


def test_2d_profile_placement_and_materials_by_type():
    data = prism(
        RECT,
        """
#22=IFCCARTESIANPOINT((3.,5.)); #23=IFCDIRECTION((0.,1.));
#24=IFCAXIS2PLACEMENT2D(#22,#23);
#25=IFCMATERIAL('A'); #26=IFCMATERIAL('B');
#27=IFCMATERIALLAYER(#25,1.5,$); #28=IFCMATERIALLAYER(#26,.5,$);
#29=IFCMATERIALLAYERSET((#27,#28),'layers');
#30=IFCWALLTYPE('type',$,'Wall',$,$,$,$,$,$,.STANDARD.);
#31=IFCRELASSOCIATESMATERIAL('m',$,$,$,(#30),#29);
#32=IFCRELDEFINESBYTYPE('t',$,$,$,(#15),#30);""",
        kind="IFCWALL",
    )
    w = ifcread.read(data.replace(b"#19,4.", b"#24,4.")).storeys[0].walls[0]
    assert w.footprint.bounds == (2, 3, 4, 7)
    assert w.thickness == 2
    assert [(a.name, a.thickness) for a in w.layers] == [("A", 1.5), ("B", 0.5)]


def test_mixed_random_damage_is_readable_or_drawing_error():
    data = prism(RECT)
    rng = random.Random(613)
    for _ in range(150):
        i = rng.randrange(len(data))
        try:
            model = ifcread.read(data[:i] + bytes([rng.randrange(1, 256)]) + data[i + 1 :])
            ifcread.plan(model.storeys[0])
        except DrawingError:
            pass


def test_file_limit_precedes_indexing(monkeypatch):
    data = prism(RECT)
    monkeypatch.setattr(ifcread, "_LIMIT", len(data) - 1)
    with pytest.raises(DrawingError, match="160 MB"):
        ifcread.read(data)


@pytest.mark.parametrize("bad", ["1.E900", "0.", "-1.", "NAN", "INF", "#999"])
def test_bad_shape_stays_local(bad):
    rows = f"""
#22=IFCEXTRUDEDAREASOLID(#21,#6,#5,{bad});
#23=IFCSHAPEREPRESENTATION(#9,'Body','SweptSolid',(#22));
#24=IFCPRODUCTDEFINITIONSHAPE($,$,(#23));
#25=IFCWALL('w',$,'bad',$,$,#7,#24,$);
#26=IFCDOOR('d',$,'door',$,$,#7,#999,$);
#27=IFCRELCONTAINEDINSPATIALSTRUCTURE('r',$,$,$,(#25,#26),#12);"""
    b = ifcread.read(prism(RECT, rows))
    floor = b.storeys[0]
    assert floor.columns[0].volume == 24
    assert not floor.walls[0].area and floor.walls[0].issue
    assert floor.doors[0].volume is None and floor.doors[0].issue
    assert b.unsupported.total() == 2
    assert any("1 wall" in s and "1 door" in s for s in b.notes)
    assert [item.layer for item in ifcread.plan(floor)] == [ifcread.COLUMN]


@pytest.mark.parametrize(
    "curve",
    [
        "IFCPOLYLINE((#18,#24,#25))",
        "IFCINDEXEDPOLYCURVE(#22,$,.F.)",
        "IFCINDEXEDPOLYCURVE(#22,(IFCLINEINDEX((1,2)),IFCLINEINDEX((2,3))),.F.)",
        "IFCINDEXEDPOLYCURVE(#22,(IFCLINEINDEX((1,2,3,1))),.F.)",
    ],
)
def test_closed_profile_with_and_without_repeat(curve):
    data = prism(
        "IFCARBITRARYCLOSEDPROFILEDEF(.AREA.,$,#23)",
        f"""
#22=IFCCARTESIANPOINTLIST2D(((0.,0.),(4.,0.),(0.,3.)));
#23={curve}; #24=IFCCARTESIANPOINT((4.,0.)); #25=IFCCARTESIANPOINT((0.,3.));""",
    )
    assert column(data).volume == 18


def test_context_precision_applies_to_joins_and_closure_in_file_units():
    data = prism(
        "IFCARBITRARYCLOSEDPROFILEDEF(.AREA.,$,#23)",
        """
#22=IFCCARTESIANPOINTLIST2D(((0.,0.),(4000.,0.),(4000.,.005),(0.,3000.),(.005,0.)));
#23=IFCINDEXEDPOLYCURVE(#22,(IFCLINEINDEX((1,2)),IFCLINEINDEX((3,4,5))),.F.);
#24=IFCGEOMETRICREPRESENTATIONSUBCONTEXT('Body','Model',*,*,*,*,#9,$,.MODEL_VIEW.,$);""",
    )
    data = data.replace(b"#9,'Body'", b"#24,'Body'").replace(b"$,.METRE.", b".MILLI.,.METRE.")
    assert column(data).issue
    assert column(data.replace(b"1.E-5", b"0.01")).area == pytest.approx(6)


def test_vertical_face_with_roundoff_still_contributes_to_section():
    # Four side faces of a 10 x 2 box. One has a minute twist in plan projection.
    rows = """
#21=IFCCARTESIANPOINTLIST3D(((0,0,0),(10,0,0),(10,2,0),(0,2,0),
 (0,-1.E-12,3),(10,2.E-12,3),(10,2,3),(0,2,3)));
#22=IFCINDEXEDPOLYGONALFACE((1,2,6,5)); #23=IFCINDEXEDPOLYGONALFACE((2,3,7,6));
#24=IFCINDEXEDPOLYGONALFACE((3,4,8,7)); #25=IFCINDEXEDPOLYGONALFACE((4,1,5,8));
#26=IFCINDEXEDPOLYGONALFACE((1,4,3,2)); #27=IFCINDEXEDPOLYGONALFACE((5,6,7,8));
#20=IFCPOLYGONALFACESET(#21,.T.,(#22,#23,#24,#25,#26,#27),$);"""
    c = column(sample(rows))
    assert c.area == pytest.approx(20)
    assert c.section(1.2).area == 20 and c.volume == pytest.approx(60)
    assert column(sample(rows.replace("E-12", "E-1"))).issue


@pytest.mark.parametrize("root,name", [(10, "Site"), (11, "Building")])
def test_no_storeys(root, name):
    data = prism(RECT, kind="IFCWALL").decode()
    data = "\n".join(s for s in data.splitlines() if not s.startswith(("#12=", "#13=")))
    b = ifcread.read(data.replace("(#15),#12", f"(#15),#{root}").encode())
    (floor,) = b.storeys
    assert (floor.elevation, floor.name) == (0, name)
    assert floor.walls[0].volume == 24 and any(name in n for n in b.notes)


def test_parent_chains_and_auxiliary_representations():
    rows = """
#22=IFCROOF('roof',$,'R',$,$,#7,$,$,$);
#23=IFCELEMENTASSEMBLY('assembly',$,'A',$,$,#7,$,$,$,$);
#24=IFCBEAM('beam',$,'B',$,$,#7,#16,$);
#25=IFCRELAGGREGATES('r1',$,$,$,#22,(#23)); #26=IFCRELAGGREGATES('r2',$,$,$,#23,(#24));
#27=IFCSTAIR('stair',$,'S',$,$,#7,$,$,$);
#28=IFCSTAIRFLIGHT('flight',$,'F',$,$,#7,#16,$);
#29=IFCRELAGGREGATES('r3',$,$,$,#27,(#28));
#30=IFCRELCONTAINEDINSPATIALSTRUCTURE('r4',$,$,$,(#22),#11);
#31=IFCRELCONTAINEDINSPATIALSTRUCTURE('r5',$,$,$,(#27),#12);
#32=IFCSHAPEREPRESENTATION(#9,'FootPrint','Curve2D',(#35));
#33=IFCSHAPEREPRESENTATION(#9,'Plan','Curve2D',(#35));
#35=IFCGEOMETRICCURVESET((#18));"""
    b = ifcread.read(prism(RECT, rows).replace(b"(#17)", b"(#32,#17,#33)"))
    floor = b.storeys[0]
    assert not b.unsupported and b.skipped == {"IFCROOF": 1, "IFCELEMENTASSEMBLY": 1}
    assert floor.beams[0].volume == 24
    assert floor.stairs[0].parts[0].global_id == "flight"
    assert any(i.layer == ifcread.STAIR for i in ifcread.plan(floor))


@pytest.mark.parametrize(
    "op,volume,cut", [("DIFFERENCE", 20, 6), ("INTERSECTION", 4, 2), ("UNION", 28, 10)]
)
def test_solid_booleans(op, volume, cut):
    # Second box is 1 x 4 x 2. Only the middle 1 x 2 x 2 overlaps.
    rows = f"""
#22=IFCRECTANGLEPROFILEDEF(.AREA.,$,#19,1.,4.);
#23=IFCEXTRUDEDAREASOLID(#22,#6,#5,2.);
#24=IFCBOOLEANRESULT(.{op}.,#20,#23);"""
    w = ifcread.read(prism(RECT, rows, item=24, kind="IFCWALL")).storeys[0].walls[0]
    assert w.volume == pytest.approx(volume)
    assert w.section(1).area == cut and w.section(2).area == (0 if op == "INTERSECTION" else 8)


def test_inclined_prism_boundary():
    # Position.Z is (1,0,1). The mask removes x >= z above z = 0.5.
    rows = """
#22=IFCCARTESIANPOINT((0,0,.5)); #23=IFCAXIS2PLACEMENT3D(#22,$,$);
#24=IFCPLANE(#23); #25=IFCDIRECTION((1,0,1)); #26=IFCAXIS2PLACEMENT3D(#4,#25,$);
#27=IFCCARTESIANPOINTLIST2D(((0,-2),(4,-2),(4,2),(0,2),(0,-2)));
#28=IFCINDEXEDPOLYCURVE(#27,$,.F.);
#29=IFCPOLYGONALBOUNDEDHALFSPACE(#24,.F.,#26,#28);
#30=IFCBOOLEANCLIPPINGRESULT(.DIFFERENCE.,#20,#29);"""
    c = column(prism(RECT, rows, item=30))
    assert c.section(0.25).area == pytest.approx(8)
    assert c.section(1).area == pytest.approx(6)
    assert c.section(2.5).area == pytest.approx(8)
    assert c.volume == pytest.approx(24 - 1.5**2)


def test_bounded_cut_after_sloping_cut():
    # First retain z <= 2+x/2. Over x >= 0, replace that roof by z <= 1.
    rows = """
#22=IFCCARTESIANPOINT((0,0,2)); #23=IFCDIRECTION((-1,0,2));
#24=IFCAXIS2PLACEMENT3D(#22,#23,$); #25=IFCPLANE(#24);
#26=IFCHALFSPACESOLID(#25,.F.); #27=IFCBOOLEANCLIPPINGRESULT(.DIFFERENCE.,#20,#26);
#28=IFCCARTESIANPOINT((0,0,1)); #29=IFCAXIS2PLACEMENT3D(#28,$,$); #30=IFCPLANE(#29);
#31=IFCCARTESIANPOINTLIST2D(((0,-2),(4,-2),(4,2),(0,2),(0,-2)));
#32=IFCINDEXEDPOLYCURVE(#31,$,.F.);
#33=IFCPOLYGONALBOUNDEDHALFSPACE(#30,.F.,#6,#32);
#34=IFCBOOLEANCLIPPINGRESULT(.DIFFERENCE.,#27,#33);"""
    c = column(prism(RECT, rows, item=34))
    assert c.section(1.5).area == pytest.approx(2)
    assert c.volume == pytest.approx(4 * 1.5 + 4)


@pytest.mark.parametrize("high", [True, False])
@pytest.mark.parametrize("opening", [True, False])
def test_only_provably_high_failed_cuts_can_keep_a_wall(high, opening):
    z = 2 if high else 1.2
    rows = f"""
#22=IFCCARTESIANPOINT((0,0,{z})); #23=IFCAXIS2PLACEMENT3D(#22,$,$);
#24=IFCPLANE(#23); #25=IFCPOLYGONALBOUNDEDHALFSPACE(#24,.F.,#6,#999);
#26=IFCBOOLEANCLIPPINGRESULT(.DIFFERENCE.,#20,#25);"""
    if opening:
        rows += """
#27=IFCEXTRUDEDAREASOLID(#999,#23,#5,1.);
#28=IFCSHAPEREPRESENTATION(#9,'Body','SweptSolid',(#27));
#29=IFCPRODUCTDEFINITIONSHAPE($,$,(#28));
#30=IFCOPENINGELEMENT('hole',$,'Hole',$,$,#7,#29,$);
#31=IFCRELVOIDSELEMENT('v',$,$,$,#15,#30);"""
    b = ifcread.read(prism(RECT, rows, item=20 if opening else 26, kind="IFCWALL"))
    floor = b.storeys[0]
    w = floor.walls[0]
    assert w.issue and w.volume is None and w.section(2.5).is_empty
    assert bool(ifcread.plan(floor)) == high
    if high:
        assert w.uncut_above == 2 and w.section(1.2).area == 8
        assert any("above" in n for n in b.notes)
    else:
        assert w.area == 0 and any("1 wall" in n for n in b.notes)
    assert b.unsupported.total() == int(opening) + int(not high)


def test_curtain_wall_parts_and_skipped_products():
    rows = """
#22=IFCPLATE('panel',$,'Glass',$,$,#7,#16,$);
#23=IFCMEMBER('post',$,'Frame',$,$,#7,#16,$);
#24=IFCRELAGGREGATES('a',$,$,$,#15,(#22,#23));
#25=IFCMEMBER('other',$,'Other',$,$,#7,#16,$);
#26=IFCFURNITURE('chair',$,'Seat',$,$,#7,#16,$);
#27=IFCRELCONTAINEDINSPATIALSTRUCTURE('b',$,$,$,(#25,#26),#12);"""
    data = prism(RECT, rows, kind="IFCCURTAINWALL").replace(
        b"'Pier',$,$,#7,#16", b"'Pier',$,$,#7,$"
    )
    b = ifcread.read(data)
    assert b.skipped == {"IFCMEMBER": 1, "IFCFURNITURE": 1} and not b.unsupported
    floor = b.storeys[0]
    assert {p.global_id for p in floor.curtain_walls[0].parts} == {"panel", "post"}
    assert Counter((i.layer, i.closed) for i in ifcread.plan(floor)) == {
        (WINDOW, True): 2,
        (WINDOW, False): 1,
    }
    assert not ifcread.plan(floor, 3)


def test_boolean_with_horizontal_extrusion_through_wall():
    # Local Y is vertical and local Z runs through the thickness of the wall.
    rows = """
#22=IFCCARTESIANPOINT((0,2,1)); #23=IFCDIRECTION((0,-1,0));
#24=IFCAXIS2PLACEMENT3D(#22,#23,$); #25=IFCRECTANGLEPROFILEDEF(.AREA.,$,#19,1.,2.);
#26=IFCEXTRUDEDAREASOLID(#25,#24,#5,4.); #27=IFCBOOLEANRESULT(.DIFFERENCE.,#20,#26);"""
    b = ifcread.read(prism(RECT, rows, item=27, kind="IFCWALL"))
    w = b.storeys[0].walls[0]
    assert not b.unsupported
    assert w.section(1.2).area == pytest.approx(6)
    assert w.section(2.4).area == pytest.approx(8)
    assert w.volume == pytest.approx(20)


def test_wall_cut_plane_above_origin_can_still_cross_the_plan():
    # z = 2 + x reaches the wall bottom at x = -2.
    rows = """
#22=IFCCARTESIANPOINT((0,0,2)); #23=IFCDIRECTION((-1,0,1));
#24=IFCAXIS2PLACEMENT3D(#22,#23,$); #25=IFCPLANE(#24);
#26=IFCPOLYGONALBOUNDEDHALFSPACE(#25,.F.,#6,#999);
#27=IFCBOOLEANCLIPPINGRESULT(.DIFFERENCE.,#20,#26);"""
    b = ifcread.read(prism(RECT, rows, item=27, kind="IFCWALL"))
    assert b.unsupported and not ifcread.plan(b.storeys[0])
    assert not b.storeys[0].walls[0].area


def test_ifc4_zero_thickness_layer_and_broken_axis():
    rows = """
#22=IFCMATERIAL('Membrane'); #23=IFCMATERIALLAYER(#22,0.,$);
#24=IFCMATERIALLAYERSET((#23),'layers');
#25=IFCRELASSOCIATESMATERIAL('m',$,$,$,(#15),#24);
#26=IFCSHAPEREPRESENTATION(#9,'Axis','Curve2D',(#999));"""
    b = ifcread.read(prism(RECT, rows, kind="IFCWALL").replace(b"(#17)", b"(#26,#17)"))
    w = b.storeys[0].walls[0]
    assert w.area == 8 and w.layers[0].thickness == 0
    assert not b.unsupported and not b.skipped and any("axes" in n for n in b.notes)


def test_unresolved_opening_needs_more_than_a_high_placement():
    rows = """
#22=IFCCARTESIANPOINT((0,0,3)); #23=IFCAXIS2PLACEMENT3D(#22,$,$);
#24=IFCLOCALPLACEMENT(#7,#23); #25=IFCOPENINGELEMENT('o',$,'Void',$,$,#24,$,$);
#26=IFCRELVOIDSELEMENT('v',$,$,$,#15,#25);"""
    b = ifcread.read(prism(RECT, rows, kind="IFCWALL"))
    assert b.unsupported.total() == 2
    assert not b.storeys[0].walls[0].area and not ifcread.plan(b.storeys[0])


def test_geometry_budget_is_not_a_product_warning():
    with pytest.raises(DrawingError, match="smaller"):
        ifcread.read(prism("IFCCIRCLEPROFILEDEF(.AREA.,$,#19,2.)"), chord=1e-14)
