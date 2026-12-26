"""Independent projection checks, file layout and damaged uploads."""

import cmath
import io
import json
import math
import random
import sqlite3
import struct
import zipfile
from contextlib import closing

import numpy as np
import pytest
import shapely
from shapely.geometry import (
    GeometryCollection,
    LineString,
    MultiLineString,
    MultiPoint,
    MultiPolygon,
    Point,
    Polygon,
    box,
)

from plan2cad.gis import (
    Feature,
    Layer,
    fit,
    forward,
    from_prj,
    inverse,
    read,
    to,
    utm_zone,
    vector,
    write,
)
from plan2cad.model import DrawingError

# Independent numerical continuation of the meridian arc. In conformal coordinates
# psi + i*longitude the analytic map is fixed by its values on the central meridian.
# Invert isometric latitude by Newton, integrate the radius of curvature by quadrature.
NODES, WEIGHTS = np.polynomial.legendre.leggauss(32)


def _reference(delta, lat):
    a = 6378137
    b = a - a / 298.257223563
    e = math.sqrt(1 - (b / a) ** 2)
    phi = math.radians(lat)
    target = (
        math.asinh(math.tan(phi)) - e * math.atanh(e * math.sin(phi)) + 1j * math.radians(delta)
    )
    p = complex(phi)
    for _ in range(8):
        s = cmath.sin(p)
        diff = cmath.atanh(s) - e * cmath.atanh(e * s) - target
        p -= diff * cmath.cos(p) * (1 - e**2 * s**2) / (1 - e**2)
    angles = p * (NODES + 1) / 2
    radius = a * (1 - e**2) / (1 - (e * np.sin(angles)) ** 2) ** 1.5
    arc = (radius @ WEIGHTS) * p / 2 * 0.9996
    return np.array([500000 + arc.imag, arc.real])


def test_utm_reference():
    rng = random.Random(62)
    samples = [(d, p) for d in (-3.5, 0, 3.5) for p in (0, 8, 20, 45, 70, 84)]
    samples += [(rng.uniform(-3.5, 3.5), rng.uniform(0, 84)) for _ in range(100)]
    errors, back = [], []
    for zone in range(42, 48):
        central = 69 + 6 * (zone - 42)
        code = 32600 + zone
        assert forward(central, 0, code) == pytest.approx((500000, 0, 0, 0.9996), abs=1e-14)
        for delta, lat in samples:
            x, y, gamma, k = forward(central + delta, lat, code)
            xy = _reference(delta, lat)
            errors.append(np.linalg.norm(xy - [x, y]))
            lon2, lat2 = inverse(*xy, code)
            back.append(math.hypot(lon2 - central - delta, lat2 - lat) * 112000)
            if delta == 0:
                assert gamma == 0
                assert k == pytest.approx(0.9996, abs=1e-14)
    print("UTM maxima (m)", max(errors), max(back))
    assert max(errors) < 0.001 and max(back) < 0.001


def test_convergence_scale_and_web():
    # Tangent to the meridian and the ratio of map to ground distances.
    for delta in (-3.5, 0, 1, 3.5):
        _, _, gamma, k = forward(75 + delta, 25, 32643)
        p, q = (_reference(delta, 25 + d) for d in (-0.0001, 0.0001))
        dx, dy = q - p
        base = np.linalg.norm(_reference(0, 25.0001) - _reference(0, 24.9999)) / 0.9996
        assert gamma == pytest.approx(math.degrees(math.atan2(-dx, dy)), abs=1e-8)
        assert k == pytest.approx(math.hypot(dx, dy) / base, abs=1e-9)
    x, y, *_ = forward(90, 0, 3857)
    assert (x, y) == pytest.approx((6378137 * math.pi / 2, 0))
    assert inverse(x, y, 3857) == pytest.approx((90, 0))
    assert [utm_zone(*p) for p in [(69, 0), (72, 23), (180, 0), (4, 58), (10, 76)]] == [
        42,
        43,
        60,
        32,
        33,
    ]


def test_parameter_recognition():
    text = """PROJCRS["not zone 44",BASEGEOGCRS["x",DATUM["d",
      ELLIPSOID["e",6378137,298.257223563,LENGTHUNIT["metre",1]]]],
      CONVERSION["any",METHOD["Transverse Mercator",ID["EPSG",9807]],
      PARAMETER["Latitude of natural origin",0],PARAMETER["Longitude of natural origin",75],
      PARAMETER["Scale factor at natural origin",0.9996],
      PARAMETER["False easting",500000],PARAMETER["False northing",0]],
      LENGTHUNIT["metre",1],ID["EPSG",32644]]"""
    assert from_prj(text) == 32643
    assert from_prj(text.replace("500000", "400000")) is None
    assert from_prj(text.replace("6378137", "6378200")) is None
    assert from_prj(text.replace('metre",1', 'foot",0.3048')) is None
    assert "not converted" in from_prj('PROJCS["Kalianpur 1975 / India zone I"]')
    with pytest.raises(DrawingError):
        to(Layer("map", None, [], []), 4326)


def test_layer_projection():
    f = Feature(LineString([(75, 0), (76, 21)]), {"plot": 3}, 4, [10, 11], [30, 50])
    layer = Layer("map", 4326, ["plot"], [f, Feature(None, {})])
    projected = to(layer, 32643)
    assert projected.features[0].geometry.coords[0] == (500000, 0)
    back = to(to(projected, 3857), 4326)
    assert back.features[0].geometry.equals_exact(f.geometry, 1e-11)
    assert back.features[0].z == [10, 11] and back.features[0].m == [30, 50]
    assert back.features[1].geometry is None and layer.crs == 4326


@pytest.mark.parametrize("kind", ["shift", "similar", "affine"])
def test_fit(kind):
    source = [(0, 0), (1, 0), (0, 1), (1, 1), (2, 4), (-3, 2), (4, -1)]

    def target(x, y):
        if kind == "shift":
            return x + 6, y - 2
        if kind == "similar":  # quarter turn and double
            return 6 - 2 * y, 2 * x - 2
        return 6 + x + 3 * y, 5 * x - 2 * y - 2

    pairs = [(p, target(*p)) for p in source]
    solved = fit(pairs, kind)
    assert solved.apply(4, 7) == pytest.approx(target(4, 7))
    assert solved.rms < 1e-12 and not solved.outliers
    pairs[2] = ((0, 1), (500, -600))
    bad = fit(pairs, kind)
    assert bad.outliers == [2]
    assert bad.residuals.sum(axis=0) == pytest.approx([0, 0], abs=1e-10)
    if kind != "affine":
        assert fit(pairs[:4], kind).outliers == [2]


def test_hand_residuals_and_rank():
    # Average displacement (3,4), both errors have length 5.
    result = fit([(1, 2, 1, 2), (3, 4, 9, 12)], "shift")
    assert result.apply(0, 0) == (3, 4) and result.rms == 5
    assert result.residuals.tolist() == [[-3, -4], [3, 4]]
    for kind in ("affine", "similar", "unknown"):
        with pytest.raises(DrawingError):
            fit([(1, 1, 2, 3)] * 5, kind)


POLY = Polygon(
    [(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)], [[(2, 2), (2, 4), (4, 4), (4, 2), (2, 2)]]
)
SHAPES = [
    Point(73, 20),
    MultiPoint([(0, 0), (1, 1)]),
    LineString([(2, 0), (4, 5)]),
    MultiLineString([[(1, 1), (2, 3)], [(4, 0), (0, 8)]]),
    POLY,
    MultiPolygon([POLY, box(20, 20, 24, 24)]),
]


def _layer(g, name="sites", code=4326):
    return Layer(
        name,
        code,
        ["label", "count", "area", "flag"],
        [
            Feature(g, {"label": "गाँव café", "count": 3, "area": 1.25, "flag": True}, 1),
            Feature(None, {"label": "empty", "count": None, "area": None, "flag": None}, 2),
        ],
    )


@pytest.mark.parametrize("g", SHAPES)
@pytest.mark.parametrize("kind", ["geojson", "zip", "gpkg"])
def test_files(g, kind):
    layer = _layer(g)
    (copy,) = read(write([layer], kind), "sites." + kind)
    assert copy.crs == 4326 and copy.fields == layer.fields
    assert copy.features[0].geometry.equals(g)
    assert copy.features[1].geometry is None
    assert [f.values for f in copy.features] == [f.values for f in layer.features]
    assert [f.id for f in copy.features] == [1, 2]


def test_geojson_legacy_and_rfc():
    obj = {
        "type": "Feature",
        "id": "A",
        "geometry": {"type": "Point", "coordinates": [75, 20, 17]},
        "properties": {"a": [1, None]},
    }
    (layer,) = read(json.dumps(obj).encode(), "plot.json")
    (f,) = layer.features
    assert f.geometry == Point(75, 20) and f.z == [17] and f.id == "A" and layer.crs == 4326
    assert json.loads(write([layer], "geojson"))["features"] == [obj]
    obj["crs"] = {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::32643"}}
    assert read(json.dumps(obj).encode(), "x.geojson")[0].crs == 32643


def _unzip(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {k: archive.read(k) for k in archive.namelist()}


def _zip(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return stream.getvalue()


def test_shp_dimensions_ring_order_and_index():
    f = Feature(POLY, {"a": 1}, 1, list(range(10)), list(range(10, 20)))
    files = _unzip(write([Layer("a", 32642, ["a"], [f])], "shp"))
    shp = files["a.shp"]
    assert struct.unpack_from(">ii", files["a.shx"], 100) == (50, (len(shp) - 108) // 2)
    assert struct.unpack_from("<i", shp, 108) == (15,)
    (result,) = read(shp, "a.shp")
    (row,) = result.features
    assert row.geometry.area == 96 and not row.geometry.exterior.is_ccw
    assert row.geometry.interiors[0].is_ccw
    assert row.z == [4, 3, 2, 1, 0, 9, 8, 7, 6, 5]
    assert row.m == [v + 10 for v in row.z]
    assert result.crs is None and result.notes
    assert read(_zip(files), "a.zip")[0].crs == 32642
    files["a.shx"] = files["a.shx"][:-1] + b"\xff"
    with pytest.raises(DrawingError):
        read(_zip(files), "a.zip")


def test_shp_dbf():
    rows = [Feature(Point(i, 0), {"name": "café", "n": i}, i + 1, m=[i]) for i in range(3)]
    files = _unzip(write([Layer("b", 3857, ["name", "n"], rows)], "shapefile"))
    dbf = bytearray(files["b.dbf"].replace("é".encode(), b"\xe9 "))
    start, width = struct.unpack_from("<HH", dbf, 8)
    dbf[start + width] = ord("*")
    files["b.dbf"], files["b.cpg"] = dbf, b"ISO-8859-1"
    (result,) = read(_zip(files), "b.zip")
    assert result.crs == 3857
    assert [(f.id, f.geometry.x, f.values, f.m) for f in result.features] == [
        (1, 0, {"name": "café", "n": 0}, [0]),
        (3, 2, {"name": "café", "n": 2}, [2]),
    ]


def test_dbf_width():
    f = Feature(Point(0, 0), {"abcdefghijk": "é" * 127, "abcdefghijl": "B"})
    layer = Layer("a", 4326, [], [f])
    with pytest.warns(UserWarning, match="abcdefghij"):
        (copy,) = read(write([layer], "zip"), "A.ZIP")
    assert copy.fields == ["abcdefghij", "abcdefgh_1"]
    assert copy.features[0].values["abcdefghij"] == "é" * 127
    f.values["abcdefghijk"] += "A"
    with pytest.raises(DrawingError, match="254"):
        write([layer], "zip")


def test_geopackage_sql():
    layers = [_layer(POLY, "lots", 32644), _layer(Point(-4, 3), 'a"b', 3857)]
    data = write(layers, "gpkg")
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(data)
        assert db.execute("PRAGMA application_id").fetchone() == (0x47504B47,)
        assert db.execute("PRAGMA user_version").fetchone() == (10300,)
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert set(db.execute("SELECT srs_id FROM gpkg_spatial_ref_sys")) == {
            (-1,),
            (0,),
            (4326,),
            (3857,),
            (32644,),
        }
        assert db.execute(
            "SELECT min_x,min_y,max_x,max_y,srs_id FROM gpkg_contents WHERE table_name='lots'"
        ).fetchone() == (0, 0, 10, 10, 32644)
        assert db.execute(
            "SELECT * FROM gpkg_geometry_columns WHERE table_name='lots'"
        ).fetchone() == ("lots", "geom", "POLYGON", 32644, 0, 0)
        (blob,) = db.execute("SELECT geom FROM lots WHERE fid=1").fetchone()
        assert blob[:4] == b"GP\0\3" and struct.unpack_from("<i", blob, 4) == (32644,)
        assert struct.unpack_from("<4d", blob, 8) == (0, 10, 0, 10)
        assert shapely.from_wkb(blob[40:]).equals(POLY)
    assert [layer.name for layer in read(data, "map.gpkg")] == ["lots", 'a"b']


@pytest.mark.parametrize("env", range(5))
@pytest.mark.parametrize("version", [10200, 10300, 10400])
def test_package_envelopes(env, version):
    # Independent big-endian header. WKB order need not match the header.
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(write([_layer(Point(1, 2))], "gpkg"))
        db.execute(f"PRAGMA user_version={version}")
        env_values = [
            (),
            (1, 1, 2, 2),
            (1, 1, 2, 2, 3, 3),
            (1, 1, 2, 2, 4, 4),
            (1, 1, 2, 2, 3, 3, 4, 4),
        ][env]
        head = struct.pack(">2sBBi", b"GP", 0, env * 2, 4326)
        head += struct.pack(">" + "d" * len(env_values), *env_values)
        wkb = struct.pack("<BI4d", 1, 3001, 1, 2, 3, 4)
        db.execute("UPDATE sites SET geom=? WHERE fid=1", (head + wkb,))
        db.execute("UPDATE gpkg_geometry_columns SET z=1,m=1")
        db.commit()
        result = read(db.serialize(), "p.gpkg")[0].features[0]
        assert result.geometry == Point(1, 2) and result.z == [3] and result.m == [4]


def test_empty_and_collection():
    rows = [
        Feature(g, {})
        for g in [
            Point(),
            Polygon(),
            LineString(),
            MultiPolygon(),
            GeometryCollection([Point(1, 1), POLY]),
            None,
        ]
    ]
    data = write([Layer("all", 4326, [], rows)], "gpkg")
    (result,) = read(data, "all.gpkg")
    assert [f.geometry for f in result.features] == [f.geometry for f in rows]


@pytest.mark.parametrize("kind", ["geojson", "zip", "gpkg", "shp"])
def test_random_damage(kind):
    rng = random.Random(63)
    data = write([_layer(POLY)], "zip" if kind == "shp" else kind)
    if kind == "shp":
        data = _unzip(data)["sites.shp"]
    for _ in range(60):
        offset = rng.randrange(len(data))
        broken = data[:offset] + bytes([data[offset] ^ rng.randint(1, 255)]) + data[offset + 1 :]
        try:
            read(broken, "test." + kind)
        except DrawingError:
            pass  # A changed value may still be a legal file.
    for cut in (0, 1, len(data) // 3):
        with pytest.raises(DrawingError):
            read(data[:cut], "test." + kind)


def test_limits(monkeypatch):
    layers = [_layer(POLY, "a"), _layer(Point(1, 2), "b")]
    package = write(layers, "gpkg")
    archive = write(layers, "zip")
    monkeypatch.setattr(vector, "MAX_POINTS", 10)
    for data, ext in [(package, "gpkg"), (archive, "zip")]:
        with pytest.raises(DrawingError, match="points"):
            read(data, "x." + ext)
    monkeypatch.setattr(vector, "MAX_FEATURES", 1)
    with pytest.raises(DrawingError, match="features"):
        read(package, "x.gpkg")
    packed = _zip({"x.shp": bytes(50000)})
    monkeypatch.setattr(vector, "MAX_BYTES", 1000)
    with pytest.raises(DrawingError, match="200 MB"):
        read(packed, "x.zip")


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1e100, None])
def test_bad_numbers(bad):
    with pytest.raises(DrawingError):
        forward(bad, 23, 32643)
    with pytest.raises(DrawingError):
        inverse(500000, bad, 32643)
    with pytest.raises(DrawingError):
        fit([(1, 2, 3, bad)], "shift")


@pytest.mark.parametrize(
    "data",
    [
        b'{"type":"Point","coordinates":[1e999,0]}',
        b'{"type":"Polygon","coordinates":[[[1,2],[2,3],[3,0]]]}',
        b'{"type":"LineString","coordinates":[[1,1],[2,2,3]]}',
        b'{"type":"Point","coordinates":[NaN,2]}',
        b'{"type":"Point","coordinates":[0,0],"coordinates":[5,6]}',
    ],
)
def test_bad_geojson(data):
    with pytest.raises(DrawingError):
        read(data, "x.json")


def test_small_affine_sets():
    square = [(0, 0, 10, 20), (1, 0, 11, 20), (0, 1, 10, 21), (1, 1, 11, 21)]
    bad = (13, 8, 999, 1000)
    assert fit(square + [bad], "affine").outliers == [4]
    tied = fit(square[:3] + [bad], "affine")
    assert tied.notes and tied.outliers == [0, 1, 2, 3]
    assert not fit(square, "affine").outliers


def test_shape_z_from_byte_layout():
    # Two PointZ records without measures, with record sizes in 16-bit words.
    header = struct.pack(">7i", 9994, 0, 0, 0, 0, 0, 86)
    header += struct.pack("<ii8d", 1000, 11, 1, 2, 4, 5, 3, 6, 0, 0)
    first = struct.pack(">ii", 1, 14) + struct.pack("<i3d", 11, 1, 2, 3)
    second = struct.pack(">ii", 2, 14) + struct.pack("<i3d", 11, 4, 5, 6)
    (result,) = read(header + first + second, "z.shp")
    assert [(f.geometry, f.z, f.m) for f in result.features] == [
        (Point(1, 2), [3], None),
        (Point(4, 5), [6], None),
    ]


def test_gpkg_zm_and_empty_blobs():
    line = LineString([(1, 2), (3, 4)])
    rows = [Feature(line, {}, 8, [7, 8], [9, 10]), Feature(Point(), {}, 9), Feature(None, {}, 10)]
    data = write([Layer("dims", 32647, [], rows)], "gpkg")
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(data)
        assert db.execute("SELECT z,m FROM gpkg_geometry_columns").fetchone() == (2, 2)
        a, b, c = [blob for (blob,) in db.execute("SELECT geom FROM dims ORDER BY fid")]
        assert shapely.get_coordinates(
            shapely.from_wkb(a[40:]), include_z=True, include_m=True
        ).tolist() == [[1, 2, 7, 9], [3, 4, 8, 10]]
        assert b[3] == 17 and shapely.from_wkb(b[8:]).is_empty and c is None
    (result,) = read(data, "dims.gpkg")
    assert result.features == rows


def test_wkt1_no_authority():
    proj = """PROJCS["map",GEOGCS["base",DATUM["WGS_1984",
    SPHEROID["WGS_1984",6378137,298.257223563]],PRIMEM["Greenwich",0],
    UNIT["Degree",0.0174532925199433]],PROJECTION["Transverse_Mercator"],
    PARAMETER["False_Easting",500000],PARAMETER["False_Northing",0],
    PARAMETER["Central_Meridian",99],PARAMETER["Scale_Factor",0.9996],
    PARAMETER["Latitude_Of_Origin",0],UNIT["Meter",1]]"""
    assert from_prj(proj) == 32647
    assert from_prj(proj.replace("0.9996", "1")) is None
    assert from_prj(proj.replace("99]", "102]")) is None
    assert from_prj(proj.replace('Meter",1', 'foot",0.3048')) is None


def test_multi_layer_zip_and_no_data_measure():
    layers = [_layer(Point(1, 2), "one"), _layer(LineString([(0, 1), (2, 3)]), "two")]
    layers[1].features[0].m = [3, None]
    result = read(write(layers, "zip"), "map.zip")
    assert [layer.name for layer in result] == ["one", "two"]
    assert result[1].features[0].m == [3, None]
    with pytest.raises(DrawingError, match="measures"):
        write([layers[1]], "geojson")


def test_mislabelled_inputs():
    wrong = [(0, 90, 3857), (0, 0, 32643), (75, -1, 32643), (75, 10, 32661), (75, 10, 32743)]
    for x, y, code in wrong:
        with pytest.raises(DrawingError):
            forward(x, y, code)
    with pytest.raises(DrawingError):
        read(b'{"type":"Point","coordinates":[500000,2000000]}', "x.json")
    with pytest.raises(DrawingError):
        to(Layer("p", 4326, [], [Feature(Point(1, 2, 3), {})]), 3857)


@pytest.mark.parametrize("kind", ["shift", "similar", "affine"])
def test_noisy_fit_against_full_design_matrix(kind):
    rng = np.random.default_rng(63)
    points = rng.uniform(-500, 500, (23, 2))
    targets = points + [37, -4] + rng.normal(0, 0.02, points.shape)
    result = fit(zip(points, targets), kind)
    # Independent uncentred equations, with one row per observed coordinate.
    design = []
    for x, y in points:
        if kind == "similar":
            design.extend([[x, -y, 1, 0], [y, x, 0, 1]])
        elif kind == "affine":
            design.extend([[x, y, 1, 0, 0, 0], [0, 0, 0, x, y, 1]])
        else:
            design.extend([[1, 0], [0, 1]])
    observed = targets - points if kind == "shift" else targets
    coef = np.linalg.lstsq(design, observed.ravel(), rcond=None)[0]
    errors = observed.ravel() - design @ coef
    assert result.residuals.ravel() == pytest.approx(errors, abs=1e-10)
    assert result.rms == pytest.approx(np.linalg.norm(errors) / math.sqrt(len(points)))


def test_zip_name_safety_and_crs_checks():
    with pytest.raises(DrawingError):
        write([_layer(Point(0, 0), "../test")], "zip")
    with pytest.raises(DrawingError):
        write([_layer(Point(500000, 0))], "geojson")
    files = _unzip(write([_layer(Point(0, 0))], "zip"))
    wkt = files["sites.prj"].decode()
    assert from_prj(wkt[:-1]) is None
    assert from_prj(wkt.replace("]],PRIMEM", "],TOWGS84[1,2,3]],PRIMEM")) is None
    files.pop("sites.cpg")
    (copied,) = read(_zip(files), "map.zip")
    assert copied.notes and copied.features[0].values["label"] == "गाँव café"


def test_geojson_polygon_z_keeps_heights_with_positions():
    # Clockwise on input. RFC 7946 exterior rings are counterclockwise.
    points = [[0, 0, 5], [0, 2, 7], [2, 0, 9], [0, 0, 5]]
    data = json.dumps({"type": "Polygon", "coordinates": [points]}).encode()
    (layer,) = read(data, "p.json")
    (feature,) = layer.features
    assert not feature.geometry.has_z and feature.z == [5, 7, 9, 5]
    output = json.loads(write([layer], "geojson"))
    assert output["features"][0]["geometry"]["coordinates"] == [points[::-1]]
