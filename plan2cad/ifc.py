"""The 3D model as a building model (IFC), for Revit, ArchiCAD and other BIM programs.

Written as IFC2x3, which all of them open. Walls are real walls with their openings, and doors,
windows, slabs, stairs, railings and rooms are what they are, on their storeys. The shapes are
those of the 3D model to the millimetre: nothing is measured again here.
"""

import heapq
import math
import re
import uuid
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely import STRtree, affinity
from shapely.geometry import Polygon, box

from . import cad_export as cad
from . import safe
from .model import DrawingError

_CODE = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"
_SPACE = uuid.UUID("7b8e4c3a-5d0f-4c56-9a43-1f2d9c0be3a1")
_LEAST = 5e-4  # square metres, smaller is no piece
THIN = 0.001  # metres, the slack between two faces of one wall


@dataclass
class Storey:
    """One floor in metres, with everything on it, measured from its own floor level."""

    name: str
    level: float
    solids: list
    strips: list[Polygon] = field(default_factory=list)  # the straight walls of the plan
    rooms: list[tuple[str, Polygon]] = field(default_factory=list)
    tall: float = 3.0


def _guid(*of) -> str:
    n, out = uuid.uuid5(_SPACE, "/".join(map(str, of))).int, ""
    for _ in range(22):
        n, k = divmod(n, 64)
        out = _CODE[k] + out
    return out


def _text(s: str) -> str:
    out = ""
    for c in str(s):
        if c in "'\\":
            out += c * 2
        elif 32 <= ord(c) < 127:
            out += c
        elif ord(c) < 65536:
            out += f"\\X2\\{ord(c):04X}\\X0\\"
        else:
            out += f"\\X4\\{ord(c):08X}\\X0\\"
    return f"'{out}'"


def _num(v: float) -> str:
    if not math.isfinite(v):
        raise DrawingError("Check the model for missing or invalid measurements before IFC export.")
    text = f"{float(v):.6f}".rstrip("0")
    return "0." if text in ("-0.", "0.") else text


def _parts(shape) -> list[Polygon]:
    return [g for g in shapely.get_parts(shape) if g.geom_type == "Polygon" and g.area >= _LEAST]


class _File:
    def __init__(self, title: str) -> None:
        self.rows: list[str] = []
        self.title = title
        self.ids: set[str] = set()
        self.known: dict[str, str] = {}
        person = self.add("IFCPERSON($,$,'',$,$,$,$,$)")
        maker = self.add("IFCORGANIZATION($,'plan2cad',$,$,$)")
        both = self.add(f"IFCPERSONANDORGANIZATION({person},{maker},$)")
        app = self.add(f"IFCAPPLICATION({maker},'1.0','plan2cad','plan2cad')")
        self.owner = self.add(f"IFCOWNERHISTORY({both},{app},$,.ADDED.,$,$,$,0)")
        self.up = self.once("IFCDIRECTION((0.,0.,1.))")
        frame = self.axis((0, 0, 0))
        self.context = self.add(
            f"IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-05,{frame},$)")
        self.body = self.add("IFCGEOMETRICREPRESENTATIONSUBCONTEXT('Body','Model',*,*,*,*,"
                             f"{self.context},$,.MODEL_VIEW.,$)")
        self.line = self.add("IFCGEOMETRICREPRESENTATIONSUBCONTEXT('Axis','Model',*,*,*,*,"
                             f"{self.context},$,.GRAPH_VIEW.,$)")
        units = [self.add(f"IFCSIUNIT(*,.{k}.,$,.{u}.)") for k, u in (
            ("LENGTHUNIT", "METRE"), ("AREAUNIT", "SQUARE_METRE"), ("VOLUMEUNIT", "CUBIC_METRE"),
            ("PLANEANGLEUNIT", "RADIAN"))]
        unit = self.add(f"IFCUNITASSIGNMENT(({','.join(units)}))")
        self.project = self.root("IFCPROJECT", ("project",), title,
                                 f"$,$,$,({self.context}),{unit}")
        self.style: dict[str, str] = {}
        self.floors: dict[tuple, list] = {}  # the walls of floors that were cut already
        self.stuff: dict[str, list[str]] = defaultdict(list)

    def add(self, row: str) -> str:
        self.rows.append(row)
        return f"#{len(self.rows)}"

    def once(self, row: str) -> str:
        if row not in self.known:
            self.known[row] = self.add(row)
        return self.known[row]

    def guid(self, kind: str, *of) -> str:
        # Two storeys or parts may have the same display name.
        key = _guid(self.title, kind, *of)
        n = 1
        while key in self.ids:
            n += 1
            key = _guid(self.title, kind, *of, n)
        self.ids.add(key)
        return key

    def root(self, kind: str, of: tuple, name: str, rest: str) -> str:
        return self.add(f"{kind}('{self.guid(kind, *of)}',{self.owner},{_text(name)},$,"
                        f"{rest})")

    # -- places and shapes -- #

    def point(self, p) -> str:
        return self.once(f"IFCCARTESIANPOINT(({','.join(_num(v) for v in p)}))")

    def axis(self, at, along=None) -> str:
        if along is None:
            return self.once(f"IFCAXIS2PLACEMENT3D({self.point(at)},$,$)")
        way = self.once(f"IFCDIRECTION(({_num(along[0])},{_num(along[1])},0.))")
        return self.once(f"IFCAXIS2PLACEMENT3D({self.point(at)},{self.up},{way})")

    def place(self, inside: str, at=(0, 0, 0), along=None) -> str:
        return self.add(f"IFCLOCALPLACEMENT({inside},{self.axis(at, along)})")

    def ring(self, coords) -> str:
        points = [self.point(p[:2]) for p in list(coords)[:-1]]
        return self.add(f"IFCPOLYLINE(({','.join([*points, points[0]])}))")

    def prism(self, shape: Polygon, low: float, high: float) -> str:
        shape = shapely.geometry.polygon.orient(shape)
        outer, holes = self.ring(shape.exterior.coords), [self.ring(r.coords)
                                                          for r in shape.interiors]
        profile = self.add(
            f"IFCARBITRARYPROFILEDEFWITHVOIDS(.AREA.,$,{outer},({','.join(holes)}))" if holes else
            f"IFCARBITRARYCLOSEDPROFILEDEF(.AREA.,$,{outer})")
        return self.add(f"IFCEXTRUDEDAREASOLID({profile},{self.axis((0, 0, low))},{self.up},"
                        f"{_num(high - low)})")

    def box(self, long: float, wide: float, low: float, high: float) -> str:
        """A rectangle from the origin along x, its middle line on the axis."""
        at = self.once(f"IFCAXIS2PLACEMENT2D({self.point((long / 2, 0))},$)")
        profile = self.add(f"IFCRECTANGLEPROFILEDEF(.AREA.,$,{at},{_num(long)},{_num(wide)})")
        return self.add(f"IFCEXTRUDEDAREASOLID({profile},{self.axis((0, 0, low))},{self.up},"
                        f"{_num(high - low)})")

    def shell(self, points, faces) -> str:
        """Any closed shape, by its faces."""
        rows = []
        for face in faces:
            loop = self.add(f"IFCPOLYLOOP(({','.join(self.point(points[i]) for i in face)}))")
            bound = self.add(f"IFCFACEOUTERBOUND({loop},.T.)")
            rows.append(self.add(f"IFCFACE(({bound}))"))
        shell = self.add(f"IFCCLOSEDSHELL(({','.join(rows)}))")
        return self.add(f"IFCFACETEDBREP({shell})")

    def solid(self, s, tint: str) -> tuple[str, str]:
        """The shape of one part of the model and its kind."""
        if s.tilt or s.upright or s.mesh:
            made, kind = self.shell(*cad._mesh(s)), "Brep"
        else:
            made, kind = self.prism(s.polygon, s.bottom, s.top), "SweptSolid"
        self.paint(made, tint)
        return made, kind

    def paint(self, item: str, tint: str) -> None:
        if tint not in self.style:
            r, g, b, a = cad._MATERIALS[tint]
            color = self.add(f"IFCCOLOURRGB($,{_num(r)},{_num(g)},{_num(b)})")
            shade = self.add(f"IFCSURFACESTYLERENDERING({color},{_num(1 - a)},$,$,$,$,$,$,"
                             ".NOTDEFINED.)")
            look = self.add(f"IFCSURFACESTYLE('{tint}',.BOTH.,({shade}))")
            self.style[tint] = self.add(f"IFCPRESENTATIONSTYLEASSIGNMENT(({look}))")
        self.add(f"IFCSTYLEDITEM({item},({self.style[tint]}),$)")

    def shape(self, items: list[str], kind: str, axis: str = "") -> str:
        rows = [self.add(f"IFCSHAPEREPRESENTATION({self.body},'Body','{kind}',"
                         f"({','.join(items)}))")]
        if axis:
            rows.insert(0, self.add(f"IFCSHAPEREPRESENTATION({self.line},'Axis','Curve2D',"
                                    f"({axis}))"))
        return self.add(f"IFCPRODUCTDEFINITIONSHAPE($,$,({','.join(rows)}))")

    def values(self, of: str, name: str, **values) -> None:
        rows = []
        for key, v in values.items():
            kind = "IFCBOOLEAN" if isinstance(v, bool) else "IFCAREAMEASURE" if "Area" in key \
                else "IFCPOSITIVELENGTHMEASURE"
            real = (".T." if v else ".F.") if isinstance(v, bool) else _num(v)
            rows.append(self.add(f"IFCPROPERTYSINGLEVALUE('{key}',$,{kind}({real}),$)"))
        own = self.root("IFCPROPERTYSET", (of, name), name, ",".join([f"({','.join(rows)})"]))
        self.root("IFCRELDEFINESBYPROPERTIES", (of, name), "", f"({of}),{own}")

    def text(self) -> str:
        head = ("ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('ViewDefinition [CoordinationView_V2.0]"
                f"'),'2;1');\nFILE_NAME({_text(self.title + '.ifc')},'2000-01-01T00:00:00',(''),"
                "(''),'plan2cad','plan2cad','');\nFILE_SCHEMA(('IFC2X3'));\nENDSEC;\nDATA;\n")
        rows = "\n".join(f"#{n}={row};" for n, row in enumerate(self.rows, 1))
        return f"{head}{rows}\nENDSEC;\nEND-ISO-10303-21;\n"


# --------------------------------------------------------------------------- #
# Walls: straight ones as the plan has them, the rest by its outline
# --------------------------------------------------------------------------- #


def _straight(shape: Polygon):
    """Start, direction, length and thickness of a wall that is a rectangle, or None."""
    corners = shape.simplify(0.0005)
    if shape.interiors or len(corners.exterior.coords) != 5:
        return None
    p = np.array(shapely.geometry.polygon.orient(corners).exterior.coords)[:4]
    sides = np.roll(p, -1, axis=0) - p
    size = np.hypot(*sides.T)
    way = sides / size[:, None]
    # Real walls are not always quite square: more than half a millimetre off is kept as drawn.
    if max(abs(way[0] @ way[1]) * size.min(), abs(size[0] - size[2]), abs(size[1] - size[3])
           ) > 0.0005:
        return None
    k = int(np.argmax(size[:2]))
    start = (p[k] + p[k - 1]) / 2
    return start, way[k], float(size[k]), float(size[1 - k])


def _flat(shape):
    """Only the areas of a cut, without the lines and points where shapes just touch."""
    if shape.geom_type in ("Polygon", "MultiPolygon"):
        return shape
    return shapely.MultiPolygon([g for g in shapely.get_parts(shape) if g.geom_type == "Polygon"])


def _held(holes: list[Polygon], walls: list[Polygon]) -> list[list[int]]:
    """For every opening the places of the walls that all of it lies in."""
    out: list[list[int]] = [[] for _ in holes]
    if holes and walls:
        fat = shapely.buffer(np.array(walls, dtype=object), THIN)
        own = np.array(holes, dtype=object)
        n, m = STRtree(fat).query(own, predicate="intersects")
        inside = shapely.area(shapely.difference(own[n], fat[m])) < 1e-6
        for a, b in sorted(zip(n[inside].tolist(), m[inside].tolist())):
            out[a].append(b)
    return out


def pieces(whole, strips: list[Polygon], keep: list[Polygon]) -> list[Polygon]:
    """The walls of a floor, cut into straight ones that do not overlap.

    The longest runs through at every joint. What is no straight wall stays as it is drawn, and
    an opening of ``keep`` is never cut in two.
    """
    bands = {}
    for strip in strips:
        if strip.area < _LEAST:  # both faces on one line
            continue
        p = np.array(shapely.minimum_rotated_rectangle(strip).exterior.coords)[:4]
        sides = np.roll(p, -1, axis=0) - p
        k = int(np.argmax(np.hypot(*sides[:2].T)))
        way = sides[k] / np.hypot(*sides[k])
        way = way if (way[0], way[1]) > (1e-9, 0) or abs(way[0]) <= 1e-9 < way[1] else -way
        off = p @ np.array([-way[1], way[0]])
        turn = round(math.atan2(way[1], way[0]), 5)
        bands[turn, round(off.min(), 3), round(off.max(), 3)] = way, off.min(), off.max()
    lines = list(bands.values())
    turned: dict[tuple, object] = {}  # the walls as seen along each direction
    own = []  # for every line the walls on it that are left, with x along the line
    for (cos, sin), low, high in lines:
        if (cos, sin) not in turned:
            turned[cos, sin] = affinity.affine_transform(whole, (cos, sin, -sin, cos, 0, 0))
        x0, _, x1, _ = turned[cos, sin].bounds
        clip = shapely.clip_by_rect(turned[cos, sin], x0 - 1, low - THIN, x1 + 1, high + THIN)
        own.append(_flat(clip if clip.is_valid else shapely.make_valid(clip)))

    def back(n: int, x0: float, x1: float, more: float = 0.0) -> Polygon:
        (cos, sin), low, high = lines[n]
        return affinity.affine_transform(box(x0, low - more, x1, high + more),
                                         (cos, -sin, sin, cos, 0, 0))

    def longest(n: int) -> tuple[float, float]:
        """The longest stretch that the walls fill from face to face."""
        if own[n].is_empty:
            return 0.0, 0.0
        _, low, high = lines[n]
        x0, _, x1, _ = own[n].bounds
        miss = box(x0, low, x1, high).difference(own[n])
        # Without its slivers, which can run on from a real gap along the face of the wall.
        miss = shapely.get_parts(miss.buffer(-THIN / 2, join_style="mitre"))
        gaps = sorted((g.bounds[0] - THIN / 2, g.bounds[2] + THIN / 2) for g in miss
                      if not g.is_empty)
        best, at = (0.0, 0.0), x0
        for a, b in [*gaps, (x1, x1)]:
            if a - at > best[1] - best[0]:
                best = at, a
            at = max(at, b)
        return best

    found = [longest(n) for n in range(len(lines))]
    heap = [(a - b, n) for n, (a, b) in enumerate(found)]
    heapq.heapify(heap)
    tree = STRtree([back(n, *(g.bounds[::2] if not g.is_empty else (0, 0)), THIN)
                    for n, g in enumerate(own)])
    out: list[Polygon] = []
    cuts: list[list] = [[] for _ in lines]  # what was cut since a line was looked at
    while heap:
        long, n = heapq.heappop(heap)
        if cuts[n]:
            cos, sin = lines[n][0]
            gone = affinity.affine_transform(safe.union_all(cuts[n], 1e-6),
                                             (cos, sin, -sin, cos, 0, 0))
            cuts[n] = []
            if own[n].intersects(gone):
                own[n] = _flat(safe.difference(own[n], gone, 1e-7))
                found[n] = longest(n)
        a, b = found[n]
        if b - a < 0.1:
            continue
        if long != a - b:  # shorter by now than when it was put here
            heapq.heappush(heap, (a - b, n))
            continue
        shape = back(n, a, b)
        out.append(shape)
        for m in tree.query(shape, predicate="intersects").tolist():
            cuts[m].append(shape)
        heapq.heappush(heap, (long, n))
    left = safe.difference(whole, safe.union_all(out, 1e-6), 1e-6) if out else whole
    rest = [g for g in _parts(left) if not g.buffer(-THIN).is_empty]
    # What is left at an opening must hold all of it.
    held = _held(keep, [*out, *rest])
    walls = np.array([*out, *rest], dtype=object)
    loose = np.arange(len(walls)) >= len(out)  # these are no straight walls
    grown: list[Polygon] = []
    for n, k in enumerate(keep):
        if held[n] or any(p.intersects(k) and k.difference(p.buffer(THIN)).area < 1e-6
                          for p in grown):
            continue
        shapely.prepare(k)
        touched = np.flatnonzero(shapely.intersects(k, walls))
        touched = touched[shapely.area(shapely.intersection(k, walls[touched])) > 1e-6]
        more = _parts(safe.union_all([k, *walls[touched]], grid_size=1e-6))
        grown += more
        walls = np.array([*np.delete(walls, touched), *more], dtype=object)
        loose = np.r_[np.delete(loose, touched), np.ones(len(more), dtype=bool)]
    out, rest = walls[~loose].tolist(), walls[loose].tolist()
    return out + [p for g in rest for p in _whole(g)]


def _whole(p: Polygon) -> list[Polygon]:
    """The piece without the strips of a few millimetres that tie its parts together."""
    thin = 2.5 * THIN
    solid = p.buffer(-thin, join_style="mitre").buffer(thin, join_style="mitre")
    parts = [p]
    if solid.symmetric_difference(p).area >= 1e-7:
        parts = _parts(shapely.set_precision(solid, 1e-6))
    return [_steady(s) for g in parts for s in (_smooth(g) if _jogs(g) or _slit(g) else [g])]


def _slit(p: Polygon) -> bool:
    """A cut goes into the piece that is thinner than a hair, however long its sides are."""
    thin = THIN / 4
    closed = p.buffer(thin, join_style="mitre").buffer(-thin, join_style="mitre")
    return closed.difference(p).area >= 1e-7


def _steady(p: Polygon, step: float = 0.005) -> Polygon:
    """Steps of a few millimetres go: a wall that widens by so little spoils its openings."""
    def ring(r) -> np.ndarray:
        q = shapely.get_coordinates(r)[:-1]
        n = 0
        while n < len(q) and len(q) > 4:
            a, b, c = q[n - 1], q[n], q[(n + 1) % len(q)]
            along = c - a
            far = np.hypot(*along)
            short = min(np.hypot(*(b - a)), np.hypot(*(c - b))) < step
            if short and far and abs(along[0] * (b - a)[1] - along[1] * (b - a)[0]) < step * far:
                q, n = np.delete(q, n, axis=0), 0
            else:
                n += 1
        return q

    if not _jogs(p, step):
        return p
    made = Polygon(ring(p.exterior), [ring(r) for r in p.interiors])
    small = made.is_valid and made.symmetric_difference(p).area < 0.02 * p.area
    return made if small else p


def _smooth(p: Polygon) -> list[Polygon]:
    """Cuts and spikes as thin as a hair are closed and taken off, then the steps go."""
    s = p.buffer(THIN, join_style="mitre").buffer(-2 * THIN, join_style="mitre")
    s = s.buffer(THIN, join_style="mitre").simplify(THIN)
    return _parts(s) if s.symmetric_difference(p).area < 0.02 * p.area else [p.simplify(THIN)]


def _jogs(p: Polygon, step: float = THIN) -> bool:
    """The outline has steps of less than a millimetre, which spoil a cut for a door."""
    return any(np.hypot(*np.diff(shapely.get_coordinates(ring), axis=0).T).min() < step
               for ring in (p.exterior, *p.interiors))


@dataclass
class _Hole:
    kind: str
    name: str
    shape: Polygon  # through the wall
    low: float
    high: float
    panel: object


def _holes(solids: list) -> tuple[list[_Hole], set[int]]:
    """Doors and windows with the wall parts over and under them."""
    named = {}
    for s in solids:
        found = re.search(r"(Door|Window) \d+(?= (?:lintel|sill)|$)", s.name)
        if found and s.material in ("wall", "door", "glass"):
            named.setdefault(found[0], []).append(s)
    holes, used = [], set()
    for name, parts in named.items():
        panel = next((p for p in parts if p.material != "wall"), None)
        frame = [p for p in parts if p.material == "wall"]
        if panel is None or not frame:
            continue
        holes.append(_Hole(name.split()[0].lower(), name, frame[0].polygon, panel.bottom,
                           panel.top, panel))
        used |= {id(p) for p in parts}
    return holes, used


def _walls(f: _File, s: Storey, place: str, into: list[str]) -> None:
    holes, used = _holes(s.solids)
    walls = [w for w in s.solids if w.material == "wall" and id(w) not in used]
    levels = defaultdict(list)
    for w in walls:
        levels[round(w.bottom, 4), round(w.top, 4)].append(w.polygon)
    full = max(levels, key=lambda k: sum(p.area for p in levels[k]), default=None)
    count = 0
    for (low, high), shapes in levels.items():
        mine = holes if (low, high) == full else []
        whole = safe.union_all([*shapes, *(h.shape for h in mine)], grid_size=1e-6)
        keep = [h.shape for h in mine]
        key = whole.wkb, *(p.wkb for p in (*s.strips, None, *keep) if p is not None), len(keep)
        if key not in f.floors:  # the same floor again and again in a tower
            made = pieces(whole, s.strips, keep)
            edge = shapely.union_all(
                [Polygon(g.exterior) for g in shapely.get_parts(whole)]).boundary
            shapely.prepare(edge)
            inside: list[list[int]] = [[] for _ in made]
            for n, walls_of in enumerate(_held(keep, made)):
                for m in walls_of:
                    inside[m].append(n)
            made = [_clean(p) if own and not _straight(p) else p for p, own in zip(made, inside)]
            f.floors[key] = [(p, _straight(p), _outer(p, edge), own)
                            for p, own in zip(made, inside)]
        for p, line, outer, own in f.floors[key]:
            count += 1
            name = f"Wall {count}"
            if line:
                start, way, long, wide = line
                at = f.place(place, (*start, low), way)
                item = f.box(long, wide, 0, high - low)
                axis = f.add(f"IFCPOLYLINE(({f.point((0, 0))},{f.point((long, 0))}))")
                body = f.shape([item], "SweptSolid", axis)
                kind = "IFCWALLSTANDARDCASE"
            else:
                start, way = np.zeros(2), np.array([1.0, 0.0])
                at = f.place(place, (0, 0, low))
                item = f.prism(p, 0, high - low)
                body, kind = f.shape([item], "SweptSolid"), "IFCWALL"
            f.paint(item, "wall")
            wall = f.root(kind, (s.name, name), name, f"$,{at},{body},$")
            into.append(wall)
            if line:
                f.stuff[f"{round(wide, 3):.3f}"].append(wall)
            f.values(wall, "Pset_WallCommon", IsExternal=outer)
            for h, cut in zip((mine[n] for n in own), _cuts(p, [mine[n].shape for n in own])):
                _opening(f, s, h, cut, wall, at, start, way, low, into)


def _outer(p: Polygon, edge) -> bool:
    """A good part of the wall lies on the outer edge of the floor."""
    return bool(edge.intersection(p.buffer(0.005)).length > 0.2 * p.length)


def _cuts(wall: Polygon, shapes: list[Polygon], more: float = 0.01) -> list[Polygon]:
    """Openings that every program can cut: plain rectangles that reach out of the wall.

    A cut that ends at the face of the wall, or whose side all but touches a corner of the wall or
    of another cut, fails in some programs. Such a side moves on by 2 mm.
    """
    def box(at) -> Polygon:
        return Polygon([a * u + b * v for a, b in
                        ((at[0], at[2]), (at[1], at[2]), (at[1], at[3]), (at[0], at[3]))])

    corners, out = shapely.get_coordinates(wall), []
    for n, shape in enumerate(shapes):
        steps = np.diff(shapely.get_coordinates(shapely.minimum_rotated_rectangle(shape)),
                        axis=0)[:2]
        lengths = np.hypot(*steps.T) if len(steps) == 2 else np.zeros(1)
        if lengths.min() < 1e-6:
            out.append(shape)
            continue
        q, far, tries = np.array(shape.exterior.coords), more + 0.001 * (n % 5), []
        for t in (0, 1):  # across the wall is the way where little of it follows
            v = steps[t] / lengths[t]
            u = np.array([v[1], -v[0]])
            at = [(q @ u).min(), (q @ u).max(), (q @ v).min(), (q @ v).max()]
            into = [box([*at[:2], *part]).intersection(wall).area / (far * (at[1] - at[0]))
                    for part in ((at[2] - far, at[2]), (at[3], at[3] + far))]
            tries.append((round(sum(into), 6), t, u, v, at, into))
        _, _, u, v, at, into = min(tries, key=lambda x: x[:2])
        if shape.area < 0.9 * box(at).area:
            out.append(shape)
            continue
        at[2] -= far * (into[0] < 0.3)  # not where the wall goes on
        at[3] += far * (into[1] < 0.3)
        x, y = corners @ u, corners @ v
        for k in range(4):
            along, over = (x, y) if k < 2 else (y, x)
            for _ in range(4):
                low, high = at[2:] if k < 2 else at[:2]
                if not (abs(along - at[k]) < 0.0015)[(over > low - 0.003)
                                                     & (over < high + 0.003)].any():
                    break
                at[k] += 0.002 if k % 2 else -0.002
        out.append(box(at))
        corners = np.concatenate([corners, shapely.get_coordinates(out[-1])])
    return out


def _clean(p: Polygon, gap: float = 0.003) -> Polygon:
    """A wall with openings, without gaps, strips and steps of a few millimetres."""
    how = {"join_style": "mitre"}
    s = p.buffer(gap, **how).buffer(-2 * gap, **how).buffer(gap, **how)
    if s.is_empty or s.geom_type != "Polygon":
        return p
    s = s.simplify(gap)  # which keeps the first corner, even on a straight side
    s = Polygon(np.roll(np.array(s.exterior.coords)[:-1], -1, axis=0), s.interiors).simplify(gap)
    fits = s.is_valid and s.geom_type == "Polygon"
    return s if fits and s.symmetric_difference(p).area < 0.03 * p.area else p


def _opening(f: _File, s: Storey, h: _Hole, shape: Polygon, wall: str, at: str, start, way,
             low, into) -> None:
    def local(shape):  # as the wall sees it
        q = np.array(shape.exterior.coords) - start
        side = np.array([-way[1], way[0]])
        return Polygon(np.column_stack([q @ way, q @ side]))

    hole, panel = local(shape), local(h.panel.polygon)
    x0 = hole.bounds[0]
    here = f.place(at, (x0, 0, h.low - low))
    cut = f.prism(affinity.translate(hole, -x0, 0), 0, h.high - h.low)
    void = f.root("IFCOPENINGELEMENT", (s.name, h.name), f"{h.name} opening",
                  f"$,{here},{f.shape([cut], 'SweptSolid')},$")
    f.root("IFCRELVOIDSELEMENT", (s.name, h.name), "", f"{wall},{void}")
    inside = f.place(here)
    leaf = f.prism(affinity.translate(panel, -x0, 0), 0, h.high - h.low)
    f.paint(leaf, "door" if h.kind == "door" else "glass")
    sides = shapely.minimum_rotated_rectangle(h.shape).exterior.coords
    wide = max(np.hypot(*np.subtract(sides[k + 1], sides[k])) for k in (0, 1))
    item = f.root("IFCDOOR" if h.kind == "door" else "IFCWINDOW", (s.name, h.name), h.name,
                  f"$,{inside},{f.shape([leaf], 'SweptSolid')},$,{_num(h.high - h.low)},"
                  f"{_num(wide)}")
    f.root("IFCRELFILLSELEMENT", (s.name, h.name), "", f"{void},{item}")
    into.append(item)


# --------------------------------------------------------------------------- #
# The building
# --------------------------------------------------------------------------- #


def write(storeys: list[Storey], title: str = "Building") -> str:
    f = _File(title)
    ground = f.place("$")
    site = f.root("IFCSITE", ("site",), "Site", f"$,{ground},$,$,.ELEMENT.,$,$,$,$,$")
    base = f.place(ground)
    house = f.root("IFCBUILDING", ("building",), title, f"$,{base},$,$,.ELEMENT.,$,$,$")
    f.root("IFCRELAGGREGATES", ("site",), "", f"{f.project},({site})")
    f.root("IFCRELAGGREGATES", ("building",), "", f"{site},({house})")
    floors = []
    for s in storeys:
        place = f.place(base, (0, 0, s.level))
        level = f.root("IFCBUILDINGSTOREY", (s.name,), s.name,
                       f"$,{place},$,$,.ELEMENT.,{_num(s.level)}")
        floors.append(level)
        inside: list[str] = []
        _walls(f, s, place, inside)
        _slabs(f, s, place, inside)
        _groups(f, s, place, inside)
        if inside:
            f.root("IFCRELCONTAINEDINSPATIALSTRUCTURE", (s.name,), "",
                   f"({','.join(inside)}),{level}")
        rooms = [_room(f, s, n, name, shape, place) for n, (name, shape) in enumerate(s.rooms, 1)]
        if rooms:
            f.root("IFCRELAGGREGATES", ("rooms", s.name), "", f"{level},({','.join(rooms)})")
    f.root("IFCRELAGGREGATES", ("storeys",), "", f"{house},({','.join(floors)})")
    brick = f.add("IFCMATERIAL('Wall')")
    for wide, walls in f.stuff.items():
        layer = f.add(f"IFCMATERIALLAYER({brick},{_num(float(wide))},$)")
        mm = round(float(wide) * 1000)
        kinds = f.add(f"IFCMATERIALLAYERSET(({layer}),'Wall {mm} mm')")
        use = f.add(f"IFCMATERIALLAYERSETUSAGE({kinds},.AXIS2.,.POSITIVE.,"
                    f"{_num(-float(wide) / 2)})")
        f.root("IFCRELASSOCIATESMATERIAL", ("wall", wide), "", f"({','.join(walls)}),{use}")
        kind = f.root("IFCWALLTYPE", ("wall", wide), f"Wall {mm} mm", "$,$,$,$,$,.STANDARD.")
        f.root("IFCRELDEFINESBYTYPE", ("wall", wide), "", f"({','.join(walls)}),{kind}")
    return f.text()


def _slabs(f: _File, s: Storey, place: str, into: list[str]) -> None:
    for n, p in enumerate((p for p in s.solids if p.material == "floor"), 1):
        name = p.name.rsplit(", ", 1)[-1]
        at = f.place(place, (0, 0, p.bottom))
        item = f.prism(p.polygon, 0, p.top - p.bottom)
        f.paint(item, "floor")
        kind = ".ROOF." if p.group == "Roof" else ".FLOOR."
        slab = f.root("IFCSLAB", (s.name, n), name, f"$,{at},{f.shape([item], 'SweptSolid')},$,"
                      f"{kind}")
        into.append(slab)


def _groups(f: _File, s: Storey, place: str, into: list[str]) -> None:
    """Stairs as one thing each, all other parts by themselves."""
    used = _holes(s.solids)[1]
    stairs, rails = defaultdict(list), defaultdict(list)
    for p in s.solids:
        own = p.name.rsplit(", ", 1)[-1]
        found = re.search(r"Stair \d+", p.name)
        if p.material == "stair" or found and p.material != "rail":
            stairs[found[0] if found else "Stair"].append(p)
        elif p.material == "rail":
            rails[found[0] if found else "Railing"].append(p)
        elif p.material in ("door", "glass") and id(p) not in used:
            item, kind = f.solid(p, p.material)
            at = f.place(place)
            into.append(f.root("IFCDOOR" if p.material == "door" else "IFCWINDOW", (s.name, own),
                               own, f"$,{at},{f.shape([item], kind)},$,{_num(p.top - p.bottom)},$"))
    for name, parts in stairs.items():
        at = f.place(place)
        stair = f.root("IFCSTAIR", (s.name, name), name, f"$,{at},$,$,.NOTDEFINED.")
        flights = []
        for kind, items in _by_kind(f, parts, "stair"):
            here = f.place(at)
            flights.append(f.root("IFCSTAIRFLIGHT", (s.name, name, kind), name,
                                  f"$,{here},{f.shape(items, kind)},$,$,$,$,$"))
        f.root("IFCRELAGGREGATES", ("stair", s.name, name), "", f"{stair},({','.join(flights)})")
        into.append(stair)
    for name, parts in rails.items():
        for kind, items in _by_kind(f, parts, "rail"):
            here = f.place(place)
            into.append(f.root("IFCRAILING", (s.name, name, kind), name.replace("Stair", "Railing"),
                               f"$,{here},{f.shape(items, kind)},$,.NOTDEFINED."))


def _by_kind(f: _File, parts: list, tint: str) -> list[tuple[str, list[str]]]:
    out = defaultdict(list)
    for p in parts:
        item, kind = f.solid(p, tint)
        out[kind].append(item)
    return list(out.items())


def _room(f: _File, s: Storey, n: int, name: str, shape: Polygon, place: str) -> str:
    at = f.place(place)
    item = f.prism(shape, 0, s.tall)
    room = f.add(f"IFCSPACE('{f.guid('IFCSPACE', s.name, n)}',{f.owner},'{n}',$,$,{at},"
                 f"{f.shape([item], 'SweptSolid')},{_text(name)},.ELEMENT.,.INTERNAL.,$)")
    f.values(room, "Pset_SpaceCommon", NetPlannedArea=shape.area)
    return room
