# Methods for automating architects' and planners' drawing work (offline, Python, 4 cores)

How to read these notes
- "Cited Findings" were read on 24 Dec 2026. "(search extract)" means only the search engine's extract was seen, not the full page.
- "Own test" means a small script was run on this computer (Python 3.11, shapely 2.2.0 with GEOS 3.14.1, numpy 2.4.6). The data was invented. It proves the maths and speed, not the quality on real projects. Scripts: `C:\Users\BAPS\AppData\Local\Temp\claude\s\402642823457\scratchpad\methods_research\` (temporary folder).
- "Inferences" hold the recommended method. Formulas there without a link are standard geometry or my own derivation, not a sourced rule.
- Legal limits (setbacks, FSI, bay sizes) must be parameters of a rule file, never constants in code.

## Licences at a glance

### Takeaway
Nearly everything can be built on what is already installed. The traps are Triangle, CGAL-based packages, PyMuPDF, the AGPL straight-skeleton fork, FABDEM, and share-alike (ODbL) map data.

### Cited Findings

| Item | Licence | Use in a commercial product | Source |
|---|---|---|---|
| ezdxf 1.4.5 | MIT | yes | [PyPI](https://pypi.org/project/ezdxf/) |
| OR-Tools 9.15 (CP-SAT) | Apache 2.0, 24 MB Windows wheel | yes | [PyPI](https://pypi.org/project/ortools/) |
| HiGHS / highspy 1.16.1 (MILP) | MIT | yes | [PyPI](https://pypi.org/project/highspy/) |
| startinpy 0.12.4 (TIN) | MIT; page names no breakline support | yes | [PyPI](https://pypi.org/project/startinpy/) |
| mapbox-earcut 2.1.0 | ISC | yes | [PyPI](https://pypi.org/project/mapbox-earcut/) |
| manifold3d 4.0.0 (solid booleans) | Apache 2.0 | yes | [PyPI](https://pypi.org/project/manifold3d/) |
| pvlib 0.16.2 (sun) | BSD-3-Clause | yes | [PyPI](https://pypi.org/project/pvlib/) |
| artem-ogre CDT (C++; separate Python binding) | MPL-2.0 | yes, changes to its own files must be shared | [GitHub](https://github.com/artem-ogre/CDT) |
| IfcOpenShell 0.9.0.post1 | LGPL-3.0-or-later, about 42.5 MB wheel | yes with conditions | [PyPI](https://pypi.org/project/ifcopenshell/) |
| Bonsai, ifcsverchok | GPL-3.0-or-later | **avoid** | [IfcOpenShell README](https://raw.githubusercontent.com/IfcOpenShell/IfcOpenShell/v0.8.0/README.md) |
| polyskel | LGPL-3.0 (search extract) | with conditions | [repository metadata](https://repos.ecosyste.ms/hosts/GitHub/repositories/Botffy%2Fpolyskel) |
| ladybug-geometry-polyskel | AGPL-3.0 (search extract) | **avoid** | [libraries.io](https://libraries.io/pypi/ladybug-geometry-polyskel) |
| CGAL straight skeleton, 2D triangulation, Minkowski sums | GPL | **avoid** or buy | [CGAL package list](https://doc.cgal.org/latest/Manual/packages.html) |
| Triangle (Shewchuk) | not free for commercial products | **avoid**, also through wrappers | [author's page](https://www.cs.cmu.edu/~quake/triangle.html) |
| `triangle` on PyPI | shown as LGPL-3.0, but wraps the code above (search extract) | **avoid**: the label is misleading | [PyPI](https://pypi.python.org/pypi/triangle) |
| Open CASCADE | LGPL-2.1 with an exception (search extract) | with conditions, heavy | [source header](https://grok.dragonflybsd.org/xref/dports/cad/opencascade/opencascade-7.6.0/src/HLRAlgo/HLRAlgo.hxx?a=true) |

### Inferences
- LGPL parts are usable when they stay separate, replaceable and credited. A one-file EXE makes that harder. This is not legal advice.
- The code base already avoids PyMuPDF (AGPL) and runs LibreDWG (GPL) as a separate program. Note that ezdxf's drawing add-on offers a PyMuPDF backend ([ezdxf docs](https://ezdxf.readthedocs.io/en/stable/addons/drawing.html)); do not use that one.

### Gaps
- Licences of shapely, numpy, contourpy and networkx were not looked up again.
- The LGPL text was not read in full; a lawyer should confirm the way of shipping.

## 1. Elevations and sections from the 3D model

### Takeaway
Write an own hidden-line routine in numpy. An own test handled 1,000 blocks in 1.4 s with no wrong result in 400 checked points. No good permissive Python library for this was found.

### Cited Findings
- Open CASCADE has an exact and a faster polygon-based hidden-line algorithm — [OCCT reference](https://occt3d.com/dev/doc/refman/html/class_h_l_r_algo.html)
- The polygon version compares each edge with each triangle, and lines lying on top of each other are not removed (search extract) — [PolyAlgo reference](https://dev.opencascade.org/doc/refman/html/class_h_l_r_b_rep___poly_algo.html)
- IfcConvert (LGPL) has settings named for automatic sections, automatic elevations, hidden-line projection, storey-height lines and door arcs in SVG. The page part read gave names only — [IfcConvert docs](https://docs.ifcopenshell.org/ifcconvert/usage.html)
- ezdxf's drawing add-on shows 3D entities only from the top; it has no 3D engine — [ezdxf docs](https://ezdxf.readthedocs.io/en/stable/addons/drawing.html)
- Painter's algorithm (far to near) needs polygons split when they overlap in depth (search extract) — [Brock University notes](https://cosc.brocku.ca/Offerings/3P98/course/lectures/hiddenlines)
- Own test of the method below:

| Blocks | Edges | Triangles | Time, one core | Wrong of 400 points |
|---|---|---|---|---|
| 200 | 1,816 | 1,016 | 0.08 s | 0 |
| 1,000 | 9,116 | 5,116 | 1.4 s | 0 |
| 3,000 | 26,860 | 14,860 | 13.4 s | 0 |

### Inferences
**Hidden lines, step by step**
1. Turn the model so the view direction is the depth axis: screen = (x, z), depth = y.
2. Keep real edges only: borders, and edges where the two faces differ in direction. `building.view` already does this (dot product below 0.99).
3. Drop triangles seen edge-on. Put their screen boxes in a shapely `STRtree` and query it with all edges.
4. For each pair, clip the edge to the triangle with half-planes. For an edge from a to b and a side with inward normal n: f(t) = (a + t(b - a) - p)·n > 0. Three sides give an interval [t0, t1].
5. Clip once more with depth: keep only t where the edge lies behind the triangle's plane by more than 0.1 mm. This handles faces that cross in depth, so no sorting is needed.
6. Merge the hidden intervals for each edge. The rest is visible.
7. Join collinear pieces; remove doubles.

**Section**
1. Cut plane through the model. Every solid here is a plan polygon with a bottom and a top, so the cut is exact: intersect the polygon with the section line; each interval times (bottom, top) is a cut rectangle.
2. Union the cut rectangles by material, so slab and wall join without a line between them.
3. Cut parts get a heavy line and a hatch. Clip the solids to the far side of the plane and run the hidden-line steps for what lies behind.
4. Stairs: a stepped polygon for the cut flight, visible lines for the other flight.

**Drawing rules to offer as settings**
- Line weights in three classes: cut, outline against the sky, other edges.
- Hatch by material and paper scale; solid fill at 1:100 and smaller.
- Level marks at ground, plinth, each floor, sill, lintel, slab top and parapet. Push marks apart when their text overlaps, with a leader line.
- Two dimension strings: storey heights, and openings.
- Choose the section line through the stair and a wet room; score candidates by doors, windows and stairs crossed.

**Pitfalls**
- Stacked storeys give a false line at each floor joint. Union faces that share a plane before taking edges.
- Large hidden interiors cost most of the time. First remove inside walls and faces turned away from the viewer.
- Curves become short straight lines; keep the seams hidden by the 0.99 rule.
- Accuracy equals the model's. Heights that a plan does not show stay assumed and must be labelled.

**State of the code**: `working.py` already makes four elevations and two sections, seemingly for one plan at a time. The gain is doing it for the stacked building.

### Gaps
- No open benchmark for automatic elevation quality was found.
- Not tested on real stacked models of this project.

## 2. What may be built on a plot

### Takeaway
Setbacks, height planes and FSI are exact geometry with shapely. For parking, a strip layout tried at many angles is practical; published optimal methods need big solvers and many minutes.

### Cited Findings
**Envelope**
- A solar envelope is the largest volume that casts no shadow off-site in a chosen time window (search extract) — [Solar access](https://EN.wikipedia.com/wiki/Solar_access)
- A 2022 review lists feasibility tools of this kind: ostate, CityBldr, Parafin, Gensler Blox — [Weber et al., UC Berkeley copy](https://escholarship.org/content/qt42d0s4v3/qt42d0s4v3.pdf)

**Parking**
- A 2025 paper lays bays at 0° or 90° on a grid. Its best method solved 245 of 325 lots for two-way and 288 of 325 for one-way lanes, within 15 minutes each — [arXiv 2506.09961](https://arxiv.org/html/2506.09961v2)
- That work used the paid solver CPLEX on a 32-core machine with 256 GB. Real bay counts for the lots were not available for comparison — [same paper](https://arxiv.org/html/2506.09961v2)
- One-way lanes gave 18.6% more bays than two-way over all lots — [same paper](https://arxiv.org/html/2506.09961v2)
- A study of 177 real lots in Jena found hand-made layouts hold fewer cars than optimised ones (search extract) — [Stephan, Weidinger, Boysen 2021](https://pubsonline.informs.org/doi/pdf/10.1287/trsc.2021.1049)
- The best bay angle depends on the size of the rectangle (search extract) — [Çankaya University journal](https://dergipark.org.tr/en/download/article-file/3128197)
- Own test of the sweep below: irregular plot of 3,327 m², bays 2.5 x 5.0 m, aisle 6.0 m. Best result 155 bays, 21.5 m² each, in 5.1 s on one core. It had no entry or cross aisles, so it is an upper limit.

### Inferences
**Buildable area**
- Tag every plot edge: front, side, rear, or road.
- Buildable = plot minus the union of `edge_i.buffer(setback_i)`. The round buffer means "at least this far away" and works for non-convex plots. Do not shrink the plot by one common distance.
- Keep all resulting pieces; drop pieces narrower than a minimum width with an open/close: `shape.buffer(-w/2).buffer(w/2)`.

**Height planes**
- Rule "height may rise k metres per metre of distance, starting at H0": at height z the extra distance from that edge is d = (z - H0) / k.
- Call the same function for each storey top. The result is a stack of floor polygons, stepped as in practice.
- Solar envelope: same idea; for each protected point and sun position, height ≤ distance x tan(sun altitude) along the sun's direction.

**FSI**
- Allowed floor area = FSI x plot area, plus what the rule set lets you leave out. Storeys = min(height limit / storey height, allowed area / footprint).
- To hit the FSI exactly, search the inward offset of the footprint by bisection.
- Show the limit that bites (setback, height, FSI, coverage or parking). That is what an architect wants to know.

**Massing options**: offer five or six types (slab, L, U, court, tower on podium, row). Vary depth, angle and storeys on a coarse grid; reject illegal ones; rank by floor area, sun hours, coverage and parking. A few thousand cases fit in a minute.

**Parking**
1. Angles: every plot edge, plus each 5°.
2. In the turned frame, repeat a module: bay, aisle, bay (5 + 6 + 5 m in the test). Shift it in 0.5 m steps.
3. Keep bays fully inside and clear of columns, ramps and cores (`shapely.contains` on a prepared polygon, all bays at once).
4. Add the entry, end aisles and cross aisles; delete bays on them; check with a graph search that every aisle reaches the entry.
5. Improve locally: extra bays along the edges, some angled at 45° or 60°.
6. Add accessible bays nearest the lift, number the bays, write the area table.

**Pitfalls**: bays need extra width next to walls; dead-end aisles need a turning place; columns should sit between bays. A count without aisles to the entry misleads clients.

### Gaps
- No published source was found for the strip-and-angle sweep on irregular plots.
- Bay sizes, aisle widths and height rules by city were left to the regulations research.

## 3. Site subdivision and layouts

### Takeaway
Use a rule-based strip layout: roads first, blocks two plots deep, then cuts at right angles to the road. Use the published box-splitting method for odd-shaped blocks. Final areas are exact, but a planner must adjust the layout.

### Cited Findings
- The standard paper is Vanegas et al. 2012, with a straight-skeleton and a bounding-box method. Its file was too large to open here (search extract) — [paper](https://www.cs.purdue.edu/cgvlab/papers/aliaga/eg2012.pdf)
- Box method: take the smallest rotated box, cut across the middle of its long side, repeat until the plot is small enough — [arXiv 2210.03060](https://arxiv.org/pdf/2210.03060)
- That cut can leave plots without road access. Remedies include marking them as green space or adding a secondary street or lane — [same paper](https://arxiv.org/pdf/2210.03060)
- CityEngine offers three types: recursive box, offset strip along the block edge, and skeleton. Settings include minimum and maximum area, minimum width, irregularity, forced street access and corner plots — [CityEngine help](https://doc.arcgis.com/en/cityengine/2020.1/help/help-layers-block-parameters.htm)
- In the skeleton type every plot is meant to have street access; plots are cut at right angles to the street and small ones are merged — [CityEngine help](https://doc.arcgis.com/en/cityengine/2020.1/help/help-layers-block-parameters.htm)
- Tom Kelly's thesis covers skeleton-based parcels and is CC BY 3.0 (search extract) — [Glasgow thesis](https://theses.gla.ac.uk/4975)
- polyskel's own page says its algorithm is wrong for some polygons, though it works reasonably on real shapes — [polyskel README](https://raw.githubusercontent.com/Botffy/polyskel/master/README.md)
- Street networks: Parish and Müller 2001 grow streets like branches until they meet another street (search extract) — [Chen et al. 2008](https://web.engr.oregonstate.edu/~zhange/images/street_sig08.pdf)
- Chen et al. 2008 steer streets with a direction field that the user can edit (search extract) — [project page](https://www.sci.utah.edu/~chengu/street_sig08/street_project.htm)
- Own test of the box method with a road-front check of 8 m: 34 plots in 0.7 s, no area lost, smallest front 8.1 m. With a maximum of 300 m² the plots ranged from 149 to 342 m².

### Inferences
**Recommended layout method**
1. Site boundary minus reserved land (road widening, common plot, amenity). Percentages come from the rule file.
2. Main road from the entry along the site's long axis or an existing road direction. Streets parallel to it, spaced 2 x plot depth + road width.
3. Try many angles and shifts, as for parking. Score: saleable area, road share, number of regular plots, dead ends.
4. Round the block corners with the required radius.
5. In each block, put the back line in the middle. For a block of even depth this is the mid line; no skeleton is needed.
6. Cut plots at right angles to the front. Count n = round(front / target width); width = front / n. Cut by area where sides are not parallel: bisection on the cut position until the area is right.
7. Odd leftovers: box method with the road-front check, or give them to green space.

**Why not only the box method**: it halves, so sizes scatter between about half the maximum and the maximum. Buyers and Indian layout plans want equal plots.

**Straight skeleton without GPL**: for the back line, a midline between opposite fronts is enough. When needed, take the medial axis from a Voronoi diagram of densified edges (`shapely.voronoi_polygons`) and simplify it.

**Numbering and tables**
- Walk the blocks from the entry; number plots along each road front in snake order. Corner plots get a mark.
- Table: plot number, front, depth, all side lengths, area in m² (and sq yd as a setting), sum by block, share of roads, green and amenity.
- Round for display only. Print the check: plots + roads + reserved = site area.
- Give corner coordinates and bearings for setting out on site.

**Pitfalls**: shared edges must use the same points on both sides, or gaps of millimetres appear. Snap once (1 mm grid) and cut with `shapely.ops.split`.

### Gaps
- The details of the Vanegas paper (error against real parcels, speed) could not be read.
- No open study was found on automatic layouts for Indian plotted schemes.

## 4. Floor plans from a room list

### Takeaway
This works for first ideas, not for finished plans. A slicing tree with simulated annealing met all simple rules in 3 of 12 runs in an own test. Offer 6 to 12 editable options and never call them designs.

### Cited Findings
**How good it is**
- The 2022 review groups methods as bottom-up, top-down and by example. Top-down methods always fit the outline but cover a small, predefined design space — [Weber et al.](https://escholarship.org/content/qt42d0s4v3/qt42d0s4v3.pdf)
- The same review says growing complexity makes coherent layouts hard; large plans need clustering first — [Weber et al.](https://escholarship.org/content/qt42d0s4v3/qt42d0s4v3.pdf)
- A 2025 review says rule and optimisation methods usually need rework and human input. Learned methods still put doors in wrong places and overlap rooms — [arXiv 2504.09694](https://arxiv.org/html/2504.09694v1)
- The GPLAN authors (BITS Pilani) state that computers cannot replace architects here but can give good first layouts. Their tool did not yet handle circulation — [GPLAN, arXiv 2008.01803](https://arxiv.org/pdf/2008.01803)

**Methods**
- GPLAN builds a rectangular dual from an adjacency graph, then sets sizes by linear optimisation. The graph must be planar and triangulated; otherwise edges are dropped or added — [GPLAN](https://arxiv.org/pdf/2008.01803)
- Squarified treemaps plus a shortest corridor give quick house plans; one such paper places doors and windows at random and reports no timings — [arXiv 1211.5842](https://ar5iv.labs.arxiv.org/html/1211.5842)
- Merrell et al. 2010 used learned room programmes and random optimisation (search extract) — [paper](https://www.cs.princeton.edu/courses/archive/spring11/cos598A/pdfs/Merrell10a.pdf)
- Wu et al. 2018 use mixed-integer quadratic programming in steps, with rooms made of small rectangles (search extract) — [abstract](https://diglib.eg.org/items/4bcbcb26-b92e-4646-a486-e4f74f7208f8/full)

**Speed of exact solvers**
- With the paid CPLEX on 16 cores, a 28-room building took about five minutes to solve fully. Buildings of 122 rooms were not proven optimal in 12 hours — [arXiv 2107.05036](https://ar5iv.labs.arxiv.org/html/2107.05036)
- Assigning rooms to floors first made each case solvable, mostly in 1 to 9 s for all floors — [same paper](https://ar5iv.labs.arxiv.org/html/2107.05036)
- On small grid layouts CP-SAT beat the free MILP solver CBC clearly. The paper's own numbers do not fully agree with each other — [arXiv 2512.18034](https://arxiv.org/html/2512.18034v3)

**Own test**: 8 rooms on 9.0 x 8.2 m, seven adjacency wishes, minimum widths, outside walls. Twelve runs took 19 s on one core. Three met every rule, the first after 2.7 s. Even a "perfect" one left the second bath reachable only through bedroom 1, and no entrance, duct or structure was considered.

### Inferences
**Recommended method**
1. Input: outline (from section 2), entrance side, stair and lift position, room list with area, minimum width, need for outside wall, wet or dry, public or private.
2. Tree: leaves are rooms; inner nodes cut horizontally or vertically in proportion to area. Areas are then right by design.
3. Annealing moves: flip a cut, swap two branches, swap two rooms, exchange subtrees.
4. Cost: too narrow, too long, missing shared wall (at least 0.9 m for a door), no outside wall, wet rooms not next to each other, corridor length, wrong compass side (Vastu as an optional setting).
5. Snap walls to a module and to the column grid. Then fix sizes exactly with a small linear programme (HiGHS), keeping the order of rooms.
6. Doors and windows by rule, then run the checks for room size, light and access.
7. Run 4 processes with different starts; show only layouts that differ in their adjacency graph.

**When to choose another method**
- CP-SAT (`AddNoOverlap2D`, 0.1 to 0.3 m grid): when hard rules matter and rooms are at most about 10 per flat. Give it a time limit and take the best found. The size limit is my estimate, not measured.
- Real-plan library: find a stored plan with a similar outline and room list, then stretch it. This probably gives the most believable results, but the plans need a clear licence.
- Apartment floors: place core and corridor first, cut into flats, then fill each flat.

**Honest wording for users**: "test fits" or "first options". Areas and rule checks are reliable; the quality of living, structure, services and looks are not judged.

### Gaps
- No published timing was found for a 10-room home with a free solver. OR-Tools and HiGHS are not installed here, so they were not tried.
- The solver behind the 2018 paper and its timings were not confirmed.

## 5. Survey points to base map

### Takeaway
Reading point codes into lines, contours and volumes is well defined and fast. Breaklines decide the accuracy. They can be forced into a plain Delaunay mesh without a GPL or paid library.

### Cited Findings
**Codes**
- Civil 3D pairs a feature name with a command, for example "EP1 B" to begin line EP1 (search extract) — [Autodesk help](https://help.autodesk.com/cloudhelp/2023/ENU/Civil3D-UserGuide/files/GUID-2DC2AA57-057B-41AC-BA2E-C893FF01A300.htm)
- Its command set covers begin, continue, end, close, curve begin/end, offsets, rectangle, right turn, connect to point and circle. The actual letters can be changed by the user — [Autodesk linework code set](https://help.autodesk.com/cloudhelp/2024/ENG/Civil3D-UserGuide/files/GUID-8E383908-73D0-44E0-BC5E-39A1EDD75E3F.htm)
- A begin-curve point starts an arc through the next two points; with an end code, arcs pass through every point between — [same page](https://help.autodesk.com/cloudhelp/2024/ENG/Civil3D-UserGuide/files/GUID-8E383908-73D0-44E0-BC5E-39A1EDD75E3F.htm)

**Volumes**
- Trimble subtracts one surface from the other, splits triangles where the sign changes, and sums prisms: mean height x plan area — [Trimble help](https://help.fieldsystems.trimble.com/tbc/4113.htm)
- It rates this above cross sections and grids. Smooth ground may differ by under 1%; one rough case with sections every 15 m differed by 10% — [Trimble help](https://help.fieldsystems.trimble.com/tbc/4113.htm)
- The US highway agency uses average end areas as its standard; it tends to overstate the volume (search extract) — [FHWA](https://highways.fhwa.dot.gov/federal-lands/pddm/dpg/earthwork-design)

**Meshing**
- shapely 2.1 added a constrained triangulation, for polygon edges only — [shapely docs](https://shapely.readthedocs.io/en/stable/reference/shapely.constrained_delaunay_triangles.html)
- Own test: it keeps the z values and adds no points. It cannot take loose spot heights or open breaklines.
- Own test, breaklines by splitting (below): 3,000 points and two crossing breaklines gave 6,314 triangles with every breakline piece present, after 9 rounds in 1.9 s.
- Own test, volume formula: 5,004 random points on a known surface. Cut was 0.12% and fill 0.06% off a dense grid count, in 2.4 s including the grid.

### Inferences
**Reading the CSV**
1. Detect the column order: number, easting, northing, height, code (PNEZD or PENZD). Test both orders. Northing and easting swapped mirrors the site, so show a preview and ask.
2. Split the code into feature, line number and command, using a table the user can edit. Offer sets with ST/END, B/E and numbered lines (`WL1`).
3. Join points with the same feature and number in shot order until end or close.
4. Symbols: trees, poles, manholes as blocks. Text: number, height and code on separate layers.
5. Report: single points in a line, lines crossing themselves, jumps over a set length, heights far from neighbours, doubled numbers.

**TIN with breaklines without extra libraries**
1. Remove spot points within a few centimetres of a breakline.
2. Triangulate everything with `shapely.delaunay_triangles`.
3. Any breakline piece that is not a mesh edge is cut in half, with height interpolated along the line. Repeat until none is missing.
4. Remove triangles outside the boundary and long thin ones at the rim.

**Contours**
- In each triangle, a level L cuts an edge at t = (L - z1) / (z2 - z1). Join pieces to lines.
- Add 1e-6 m to levels that hit a point exactly.
- Smooth for display only, and check that smoothed lines do not cross. Every fifth line heavy, with its height written uphill.

**Cut and fill**
- Triangle area A, height differences d1 ≤ d2 ≤ d3 (ground minus design). All of one sign: V = A (d1 + d2 + d3) / 3.
- Only d3 positive: cut = A d3³ / (3 (d3 - d1)(d3 - d2)); fill = cut minus the net volume. Mirror the formula when only d1 is negative.
- Both surfaces need a common mesh: add the points and breaklines of both. State the swell and shrink factors separately.

**Profiles and cross sections**: intersect the line with the triangle edges, interpolate the height at each crossing, and draw with a vertical exaggeration (often 10 times; make it a setting). Add the table of chainage, ground level, design level and cut/fill.

**Accuracy**: the maths is exact to the millimetre. The error comes from shot spacing and missing breaklines.

### Gaps
- No Indian standard list of survey codes was found; offer an editable table.
- Contour interval against shot spacing was not researched.

## 6. Sun, shadow, daylight and open data

### Takeaway
The NOAA formulas are enough for shadow studies, but the azimuth line in NOAA's sheet gives the angle from south when used as printed. Google and Microsoft footprints may be used commercially. Free elevation data is too coarse for site design.

### Cited Findings
**Sun position (NOAA sheet, angles in radians unless noted)** — [NOAA](https://gml.noaa.gov/grad/solcalc/solareqns.PDF)
- g = 2π/365 x (day of year - 1 + (hour - 12)/24); use 366 in leap years
- eqtime (min) = 229.18 (0.000075 + 0.001868 cos g - 0.032077 sin g - 0.014615 cos 2g - 0.040849 sin 2g)
- decl = 0.006918 - 0.399912 cos g + 0.070257 sin g - 0.006758 cos 2g + 0.000907 sin 2g - 0.002697 cos 3g + 0.00148 sin 3g
- True solar time (min) = clock minutes + eqtime + 4 x longitude° - 60 x time zone
- Hour angle° = true solar time / 4 - 180
- cos(zenith) = sin(lat) sin(decl) + cos(lat) cos(decl) cos(hour angle)
- Sunrise uses a zenith of 90.833°, for refraction and the size of the sun
- Own test: used as printed, the azimuth formula gave 0.5° for Ahmedabad near noon on 21 December, where the sun stands in the south (180°). It also cannot tell morning from afternoon. The form below gave 179.5°, 127.6° at 9:00 and 219.1° at 15:00.

**Daylight**
- Average daylight factor = T Aw θ / (A (1 - R²)): glass transmittance, net glass area, visible sky angle in degrees, all room surfaces, mean reflectance (search extract) — [Camden report](https://camdocs.camden.gov.uk/CMWebDrawer/Record/5423174/file/document)
- A simpler Scottish formula: DF% = 52 M W / A, with a dirt factor M and glass area W — [Scottish building standards](https://www.gov.scot/publications/building-standards-2017-non-domestic/7-sustainability/annex-7c-daylight-factor-calculation)
- In UK guidance the average daylight factor is no longer used for homes; two newer methods replaced it (search extract) — [RICS](https://ww3.rics.org/uk/en/journals/built-environment-journal/bre-daylight-sunlight-guidance.html)

**Building footprints**

| Data | Licence | India | Height | Source |
|---|---|---|---|---|
| Google Open Buildings v3 | CC BY 4.0 or ODbL, your choice | yes | none | [Google](https://sites.research.google/open-buildings/) |
| Google 2.5D Temporal, 2016 to 2023 | CC BY 4.0 or ODbL | yes | mean error 1.5 m, measured only in North America, Europe and Japan; about 4 m real resolution | [Google](https://sites.research.google/gr/open-buildings/temporal/) |
| Microsoft footprints | CDLA Permissive 2.0 | yes; South Asia precision 94.8%, recall 76.7% | estimated for some | [GitHub](https://github.com/microsoft/GlobalMLBuildingFootprints) |
| Overture buildings, roads | ODbL (share-alike) | not checked | not checked | [Overture](https://docs.overturemaps.org/attribution/) |

- Conflict: Microsoft's own [licence file](https://raw.githubusercontent.com/microsoft/GlobalMLBuildingFootprints/main/LICENSE) says CDLA Permissive 2.0. [Overture](https://docs.overturemaps.org/attribution/) and the [OSM wiki](https://wiki.openstreetmap.org/wiki/Microsoft_Building_Footprints) (search extract) say ODbL. Take the data from Microsoft directly and keep a copy of the licence.

**Elevation**
- Copernicus GLO-30: free; the licence allows copying, distribution and changes, worldwide and without time limit, with a fixed credit line and liability notice. It names no ban on commercial use — [licence](https://documentation.dataspace.copernicus.eu/APIs/SentinelHub/Data/DEM/resources/license/License-COPDEM-30.pdf)
- It is a surface model with buildings and trees, 1 arc second (about 30 m), under 4 m error at 90%, heights on EGM2008 — [Copernicus](https://dataspace.copernicus.eu/explore-data/data-collections/copernicus-contributing-missions/collections-description/COP-DEM)
- **FABDEM** (buildings and trees removed) is CC BY-NC-SA: not for a commercial product (search extract) — [catalogue](https://gee-community-catalog.org/projects/fabdem/)
- India's CartoDEM 30 m is a free download (search extract) — [NRSC](https://www.nrsc.gov.in/nrscnew/Dataproducts_Thematic_cartodem.php). Its terms for resale are unclear.

### Inferences
**Azimuth without the trap** (clockwise from north, h = hour angle, φ = latitude, δ = declination)
- East = -cos δ sin h; North = sin δ cos φ - cos δ cos h sin φ; Up = cos(zenith)
- Azimuth = atan2(East, North); altitude = asin(Up). No special cases.

**Shadows**
- Length on flat ground = height / tan(altitude); direction = azimuth + 180°.
- Shadow of a prism = union of the footprint, the moved footprint, and one quad per edge. Union all buildings, then subtract the footprints.
- Turn the drawing's north to true north first. A wrong north arrow is the most likely mistake.
- Skip altitudes below about 5°: shadows become endless.
- Standard sheet: 21 March, 21 June, 21 December, every hour or two; plus a map of sun hours on a 1 m grid.
- On sloping ground, march the ray over the TIN instead.
- Sun path diagram: radius = R (90 - altitude) / 90, angle = azimuth.

**Daylight**: offer the average daylight factor as an early indicator, plus the no-sky line by tracing rays from the work plane through the windows. Real compliance needs a full simulation.

**Open data use**: footprints and heights are good for context blocks and shadows, marked "estimated". GLO-30 suits the slope of a district, never plot levels or earthworks. Offline use means the user or installer loads one region beforehand.

### Gaps
- The NOAA result was not compared with a precise ephemeris; pvlib can do that in a test.
- CartoDEM redistribution terms and the daylight rules in SP 7:2026 were not read.

## 7. Comparing revisions, and checking plan against section and elevation

### Takeaway
Align first, then match objects, then group the changes into clouds with a list in words. For own drawings, making every view from one model removes most disagreements. For foreign drawings, compare numbers and positions between sheets.

### Cited Findings
- AutoCAD's compare groups differences by closeness into change sets with revision clouds. Red is only in the compared drawing, green only in the current one, grey in both — [Autodesk](https://help.autodesk.com/cloudhelp/2022/ENU/AutoCAD-LT/files/GUID-744D8A49-D582-4C06-80B1-6B0313E92CA2.htm)
- It skips switched-off layers and does not support every object type — [Autodesk](https://help.autodesk.com/cloudhelp/2022/ENU/AutoCAD-LT/files/GUID-744D8A49-D582-4C06-80B1-6B0313E92CA2.htm)
- ARES ignores line weight, line type and colour, and does not tell lines from polylines (search extract) — [Graebert](https://onlinehelp.graebert.com/EN/ARESCMD/26/additional/hlpid_other_drawingcompare.htm)
- Research on this mostly links drawings to a 3D model by registering one to the other (search extract) — [CEUR paper](https://ceur-ws.org/Vol-2394/paper33.pdf), [TU Munich](https://cee.ed.tum.de/cms/research/research-groups/knowledge-representation-and-reasoning/deep-linkage-between-building-information-models-and-digital-drawings)

### Inferences
**Comparison, step by step**
1. Bring both to the same unit and scale. Explode blocks into plain pieces but remember the block name.
2. Align: use texts that occur once in both drawings and grid bubbles as pairs. Take the shift that most pairs agree on; allow turning only when needed. Show the shift, because a moved origin is itself a change.
3. Make lines comparable: join collinear pieces, order the end points, round to 1 mm.
4. Exact match by a hash of type, layer class and rounded coordinates. Remove these pairs.
5. Partial match: buffer one set by 2 mm and subtract. This finds shortened walls.
6. Match the rest by type, size and distance (greedy, or best assignment). A pair that is close is "moved by 150 mm" or "text changed from 900 to 1000".
7. Compare at the level of rooms, doors, windows and walls, which the software already recognises. "Bedroom 2 grew by 0.8 m²" helps more than 400 changed lines.
8. Buffer the changes by 300 to 500 mm, union them, and draw one cloud each with a number. Export as DXF layer, PDF and Excel list.

For scans: align the pictures (OpenCV features, then an affine fit), thicken lines by the expected error, and compare. Report regions only.

**Checks between views**

| Check | How |
|---|---|
| Same outside length in plan and elevation | compare overall sizes, tolerance 10 mm |
| Openings on each side | project to the wall line, get a list of intervals, compare in order; test the mirrored order too |
| Storey heights | level texts of the section against the elevation and the stair (risers x height) |
| Section line | walls crossed in plan against cut walls in the section, in order |
| Sill and lintel | elevation and section against the schedule |
| Tags | every tag in the plan is in the schedule, with equal counts, and the other way round |
| Stacking | columns, shafts and stairs over each other |
| Written against drawn | size text against measured length |

Rate each finding as "conflict", "probably" or "not checkable", with a link to the place. An empty list must say what was not checked.

### Gaps
- No published accuracy figures or test set for 2D plan-section-elevation checks were found.
- None of the steps in this section was tested here.

## 8. Dimensions, schedules, services, stairs and reinforcement

### Takeaway
Schedules, stairs and bar lists are arithmetic and can be exact. Dimension placing is rules plus a small search. Electrical and plumbing output should be a proposal for an engineer to check.

### Cited Findings
**Dimensions**
- Label placing is NP-hard; simulated annealing gave better results than the other methods compared (search extract) — [Christensen, Marks, Shieber](https://dash.harvard.edu/bitstream/1/2032678/2/AnEmpiricalStudy.pdf), [project page](https://www.eecs.harvard.edu/shieber/Projects/Carto/carto.html)
- Archicad places outside dimension lines by rule and drops lines it finds unnecessary (search extract) — [Graphisoft](https://help.graphisoft.com/AC/30/INT/Topics/070_Documentation/070_Documentation-49.html)
- Drafting advice: each element should be locatable by one string per direction, and no more (search extract) — [AIA](https://network.aia.org/blogs/william-schmalz/2020/03/05/the-lost-art-of-dimensioning)
- Patent to know: US 11,361,427 covers automatic dimensions for duct, conduit and pipe assemblies in Revit; listed as active to about 2040 — [Google Patents](https://patents.google.com/patent/US11361427)

**Stairs (India)**
- SP 7:2026 (National Building Construction Standards) replaced the National Building Code 2016 on 30 April 2026 — [Gazette](https://egazette.gov.in/WriteReadData/2026/272177.pdf). Whether it binds depends on each state (search extract) — [Studio Matrx](https://www.studiomatrx.org/studios/brief/2026-06-02)
- Its fire part gives these stair values — [SP 7:2026 Part F, Goa fire service copy](https://dfes.goa.gov.in/wp-content/uploads/2026/05/sp7_2026_nbcs-212-1480.pdf)

| Item | Value |
|---|---|
| Tread, homes / most other buildings | at least 250 / 300 mm |
| Riser, one or two family homes / other | at most 175 / 150 mm |
| Risers in a flight | 12 advised, at most 15 |
| Width, one or two family homes | 1.00 m (0.75 m for two-storey row houses) |
| Width, other homes | 1.25 m |
| Headroom under stair and landing | 2.2 m |

- State rules differ: Kerala asks for 1.20 m width, 300 mm tread and 150 mm riser — [Kerala building rules](https://lsgkerala.gov.in/htm/kmbr/kmbr_chapter6.html)

**Reinforcement (India)**
- IS 2502:1963, for its smallest bend factor (k = 2): hook allowance 9d and bend allowance 5d, each at least 75 mm, rounded to 5 mm. Factors 3, 4 and 6 give hooks of 11d, 13d and 17d — [IS 2502:1963](https://law.resource.org/pub/in/bis/S03/is.2502.1963.pdf)
- Cutting lengths are rounded up to the next 25 mm — [IS 2502:1963](https://law.resource.org/pub/in/bis/S03/is.2502.1963.pdf)
- Site practice uses other values: deduct 1d for 45°, 2d for 90°, 3d for 135°. Sources disagree on hooks (search extract) — [bend table](https://infralens.in/handbook/bar-bending-shapes)
- Development length by IS 456: Ld = φ σs / (4 τbd), with σs = 0.87 fy at full stress (search extract) — [lecture notes](https://www.slideshare.net/slideshow/bond-strength-and-developement-length/250105040). Bond stress may rise by 60% for high-strength bars — [Bentley](https://docs.bentley.com/LiveContent/web/RAM%20Concept%20Help-v16/en/GUID-4F0A7DC7-FED9-4559-95CF-B261C7DDB35D.html)

**Electrical and plumbing**
- A German research project coded the national standard's installation zones, given as distances from floor, doors and windows, as rules. Such zones differ by country (search extract) — [Krispel et al. 2017](https://viejournal.springeropen.com/counter/pdf/10.1186/s40327-017-0042-5.pdf)
- An Indian training book gives rough counts: bedroom 2 to 3 light sockets (6 A) and 1 power socket (16 A); living room 2 to 3 and 2; kitchen 1 and 2. The text was garbled, so check it first (search extract) — [NIMI](https://nimi.co.in/cits_ebooks/Electrician/Electrician_Trade_Theory_(Volume_1)/files/basic-html/page91.html)
- US plumbing code, least drain slope: 2.08% up to 2½ in, 1.04% for 3 to 6 in, 0.52% from 8 in — [Archtoolbox](https://archtoolbox.com/pipe-slope)

### Inferences
**Dimension placing**
1. Collect the points to dimension from walls, openings and grids; merge those within 1 mm.
2. Outside: three rows (openings, walls, overall). The code has this already. Inside: one row per room direction, only for what the outside rows do not give.
3. Candidates for each inside row: several offsets, both text sides. Cost: overlap with text, doors, furniture; crossing lines; distance from the wall.
4. Choose greedily, then improve by annealing for a second or two.
5. Small gaps: put the text outside with a leader. Check every chain adds up to its overall size before printing.

**Door and window schedule**: group by type, width, height, sill and material; round widths to 5 mm; order by size; number D1, W1. Draw one small elevation per type. Heights stay marked "assumed" unless a section or elevation gives them.

**Stair calculation**
- Risers n = ceil(storey height / largest riser); riser R = height / n; treads per flight = risers in the flight - 1; going length = treads x tread.
- Comfort check 2R + T of about 600 to 640 mm: common rule of thumb, not confirmed for India here; make it a setting.
- Headroom: distance from the pitch line up to the slab edge or flight above, tested at every step.
- Choose the flight type (straight, dog-leg, open well) by which fits the stair room. List what fails when none does.
- Drawing: plan with arrow and step numbers, section, table. Different riser heights in one flight are an error.

**Bar bending schedule**
- Straight bar with two hooks: L = l + 2H. One 90° bend: use the IS 2502 table of shapes. Stirrup and other shapes: one formula per shape code.
- Weight = π/4 d² x 7850 kg/m³ = d²/162 kg/m (d in mm).
- Number of bars = floor(clear length / spacing) + 1. Bars over 12 m need laps; stagger them.
- Offer both the IS 2502 and the site-practice values, and print which was used. IS 2502 dates from 1963; check whether a newer edition applies.
- This lists steel that an engineer has designed. It must not choose bar sizes.

**Electrical proposal**
- Switches: beside the door on the handle side, from the door swing that is already known.
- Sockets: free wall stretches (wall minus doors, windows, wet zones); spread by count per room and furniture type.
- Lights: centre of the largest rectangle in the room, or a grid with spacing of about 1 to 1.5 times the mounting height.
- Wiring: graph of wall and ceiling lines, shortest paths (Dijkstra) from the board, a tree per circuit. Output: legend, circuit table, load sum, lengths for the bill.

**Plumbing proposal**
- Group fixtures by wet wall; put the stack in the nearest shaft; warn when wet rooms do not lie over each other.
- Route along walls with few bends. Fall = length x slope; warn when the fall does not fit the floor sinking.

**Pitfall for both**: rules differ by country and utility. Print "proposal, to be checked by a licensed engineer" on the sheet.

### Gaps
- Indian drain slopes, trap and vent distances, the official socket table and switch heights were not confirmed.
- The lap-length rule was not confirmed in an official text.
- The linked SP 7 copy is a licensed single-user copy. Use the numbers, but do not ship its text; buy the standard.
- No paper on automatic plumbing layout was found.

## 9. IFC export

### Takeaway
An own small IFC4 writer is realistic, because the model already consists of extruded outlines. Use IfcOpenShell in the test suite to check the files; it does not have to ship with the product.

### Cited Findings
- IfcOpenShell's Python library, IfcConvert, ifcdiff, ifctester and ifcclash are LGPL-3.0-or-later; Bonsai is GPL — [README](https://raw.githubusercontent.com/IfcOpenShell/IfcOpenShell/v0.8.0/README.md)
- Version 0.9.0.post1 has Windows wheels for Python 3.10 to 3.15 — [PyPI](https://pypi.org/project/ifcopenshell/)
- The IFC documentation is CC BY-ND 4.0, and IFC and buildingSMART are registered trademarks — [buildingSMART](https://standards.buildingsmart.org/IFC/DEV/IFC4_3/HTML/)
- buildingSMART's validation service is MIT, checks syntax, schema and rules, and can run locally with Docker — [GitHub](https://github.com/buildingSMART/validate)
- OwnerHistory is needed in IFC2x3 and optional in IFC4 (search extract) — [guide](https://hujb2000.gitbooks.io/ifcspecification/content/en/implementation/IFC4_impl_guidance.html)

### Inferences
**What a small writer needs**
1. Text file (ISO 10303-21): header with `FILE_SCHEMA(('IFC4'))`, then numbered lines.
2. Project with units (metre, m², m³, radian) and one 3D context, plus true north.
3. Project > site > building > storeys, joined by `IfcRelAggregates`. Site with latitude and longitude.
4. Walls, slabs, columns, stairs, railings: local placement, plus `IfcExtrudedAreaSolid` over an `IfcArbitraryClosedProfileDef` (the `...WithVoids` type for holes).
5. Doors and windows: `IfcOpeningElement`, `IfcRelVoidsElement`, then `IfcRelFillsElement`.
6. Rooms as `IfcSpace` with name and area; storey membership by `IfcRelContainedInSpatialStructure`; quantities and property sets by `IfcRelDefinesByProperties`.
7. Materials and colours by `IfcStyledItem`.

**Fit with this code**: solids already carry an outline, bottom, top, material and group, so geometry maps one to one. I expect some hundreds of lines. That is an estimate; nothing was written.

**Pitfalls**
- Global IDs are 22 characters in IFC's own base-64 alphabet. Derive them from a stable name, so a second export keeps the same IDs.
- Outlines must be closed, must not cross themselves, and must run counter-clockwise.
- Non-Latin text (Gujarati, Hindi) needs the `\X2\...\X0\` coding.
- Walls cut in pieces at openings look right but are poor BIM. Export whole walls with real openings.
- Large map coordinates cause display errors: keep the model near zero and put the position in `IfcMapConversion`.

**Own writer or library**

| | Own writer | IfcOpenShell |
|---|---|---|
| Size | small | about 42.5 MB |
| Licence duties | none beyond trademarks | LGPL |
| Reading IFC from others | no | yes |
| Risk | errors that viewers forgive and Revit does not | low |

Recommendation: own writer for export; IfcOpenShell as an optional add-on when customers need IFC import.

### Gaps
- No export was made or opened in Revit, Archicad or a viewer.
- The licence of buildingSMART's sample files is listed only as "other" ([GitHub](https://api.github.com/repos/buildingSMART/Sample-Test-Files)); do not ship them.

## 10. Order of work

### Takeaway
Start with what is exact and close to the present code; leave plan generation for last.

### Cited Findings
- No outside source; this ranking rests on the sections above.

### Inferences

| Order | Tool | Reliability | New library | Tested here |
|---|---|---|---|---|
| 1 | Elevations and sections of the stacked building | high | none | hidden lines, yes |
| 2 | Plot feasibility: setbacks, height, FSI | high, if the rules are right | none | no |
| 3 | Survey CSV to base map, contours, volumes | high | none | mesh and volume, yes |
| 4 | Sun path and shadow sheets | high | none | sun position, yes |
| 5 | Stair calculation, schedules, IFC export | high | none | no |
| 6 | Revision comparison and cross-view checks | medium to high | none | no |
| 7 | Plot layout with roads and tables | medium | none | plot cutting, yes |
| 8 | Parking layout | medium | none | bays only, yes |
| 9 | Electrical and plumbing proposals, bar schedule | medium, needs an engineer | none | no |
| 10 | Floor plans from a room list | low to medium, first ideas only | OR-Tools or HiGHS, optional | tree search, yes |

### Gaps
- Effort per tool was not estimated.
- What offices would pay for was not part of this research.
