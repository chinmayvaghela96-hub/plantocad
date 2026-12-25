# Rule-based and geometric recovery of walls, rooms, doors and windows from vector floor plans

Evidence tags used on every finding:
- **[F]** full paper text read
- **[W]** web page or repository read through a page-reading tool
- **[S]** only an abstract, snippet or search summary was seen; check the paper before quoting
- **[OWN TEST]** measured on this laptop for this note, on synthetic plans; not published evidence

## 1. How do the best methods find walls when layers are unreliable and clutter is heavy?

### Takeaway
The proven base is "pair parallel lines within a thickness band, then filter by connectivity and by whether the result encloses rooms". It runs in seconds, but no source found gives a wall precision/recall for it on real cluttered CAD plans. Treat line pairs as scored candidates, not as decisions.

### Cited Findings

**A. Filter chain on parallel pairs (most complete published recipe for CAD input)** — all from [Automatic Structural Scene Digitalization, arXiv 1710.01802](https://arxiv.org/pdf/1710.01802) [F]
- Input is DWG-type CAD; everything is reduced to lines and arcs. Steps and thresholds, in order:
  1. Keep lines within pi/12 of horizontal or vertical; split into H and V sets.
  2. Drop lines under 1-2 mm (the paper gives both values).
  3. Fill gaps and merge near-duplicates at 1 mm, 5 passes.
  4. Collapse window-like bundles: 3 to 6 parallel lines spaced 10-100 mm, group width under 300 mm; keep the outer pair only.
  5. Drop lines under 90 mm.
  6. Drop lines connected to nothing.
  7. Second gap fill at 90 mm and merge at 50 mm, 5 passes.
  8. Pair lines 100-400 mm apart that overlap by more than 400 mm.
  9. The overlap area of a pair is a wall.
- Recovery step: rasterise the drawing (4096 x 4096), label connected components, and call a component a wall if over 40% of it overlaps the wall mask from step 9. Unattached regions below 2000 mm x 200 mm are removed. Components filling over 50% of their bounding box are rejected, because furniture such as corner sofas also makes parallel lines.
- Speed: 2.3 s average on a mid-range Xeon server; about 5 s for a plan with over 35,000 lines.
- Accuracy: **no precision/recall is given**; the authors say no ground truth was available. The user score was 7.71 out of 10 over 2,515 samples. The conclusion also claims "90% satisfaction", which does not match that score.
- Stated failures: curved walls; nothing is extracted if the drawing unit is wrong. Leader lines are easily confused with walls, and backgrounds may hold grids or decorative patterns.
- No code or licence is given in the paper.

**B. Wall Adjacency Graph (WAG)** — Domínguez, García-Fernández, Feito, Computer-Aided Design 2012
- Graph whose nodes are line segments. Edges are of three kinds: "wall", "wall-prone" (candidate pair) and "hierarchical" (a segment split into children). Built with a fixed maximum wall thickness; segments are split where only part of them is paired; arcs are also handled — [University of Jaén repository copy](https://ruja.ujaen.es/server/api/core/bitstreams/d87a74a3-9ac9-4d15-af4b-22e849c398d0/content) [S]
- Reported to give a consistent, exhaustive wall set in under one second on real plans; a "generalised" WAG removes some limits. It is semi-automatic — [Scribd listing with abstract](https://www.scribd.com/document/567475615/paper) [S]
- A related 2014 thesis covers walls, doors and windows, staircases and closed rooms — [University of Jaén](https://ruja.ujaen.es/handle/10953/693) [S]
- A later paper says it treats walls only and does not give the relations between spaces — [Srivastava et al., ISPRS 2018](https://isprs-archives.copernicus.org/articles/XLII-4/591/2018/isprs-archives-XLII-4-591-2018.pdf) [F]

**C. Greedy pairing used in a current open-source DXF importer** — [developer article](https://dev.to/truedraftcad/parsing-autocad-ascii-dxf-floor-plans-in-pure-typescript-double-line-walls-aia-layers-zero-db4) [W]
- Pair if: angle within 3 degrees; separation 0.06-0.36 m; projected overlap at least 60% of the shorter line and at least 0.15 m.
- Match greedily, longest overlap first, then most plausible thickness. Unpaired overhang goes back into a leftovers queue instead of being cut off.
- Closed 4-vertex polygons 0.06-0.36 m thick collapse directly to a centreline (covers solid or outlined walls).
- Endpoints cluster at 6 cm; corner mismatch up to 0.45 m is averaged.
- Unitless files: scale is guessed by assuming a 3-60 m building.
- Limits: still depends on layer names. **Licence AGPL-3.0: do not copy the code into a closed product.**

**D. Hatched and filled walls**
- One plan can mix filled polygons (load-bearing) and parallel lines (ordinary walls) — [arXiv 1710.01802](https://arxiv.org/pdf/1710.01802) [F]
- Hatched walls as "a corridor of short diagonal strokes" along the line between two columns. Strokes are 1.2-30 mm long on paper, at 15-75 degrees to the axes, with midpoints within 6 mm of the line; at least max(6, span/8 mm) strokes are needed. Thickness = 2 x roughly the 90th percentile of the stroke midpoint offsets, accepted from 100 mm and capped at 600 mm. In the same work, segments lying on an already matched dimension line are removed as annotation, and isolated members with two unsupported ends are removed (kills legend and title-block lines) — [arXiv 2608.17237](https://arxiv.org/pdf/2608.17237) [F]
- That system reports 194/194 walls found with no false walls, but on 50 **synthetic structural** plans, with an AI review step included. It is not evidence for cluttered architectural plans — [arXiv 2608.17237](https://arxiv.org/pdf/2608.17237) [F]

**E. Notation-independent wall detection**
- An unsupervised detector uses general domain rules, such as walls drawn as parallel lines, with no labelled data; a later version combines it with a statistical step — [thesis summary, ELCVIA 2015](https://elcvia.cvc.uab.cat/article/download/v14-n3-de-las-heras/pdf_31/2378) [F]; [SIM toolbox paper's description](https://arxiv.org/pdf/1911.11356) [F]

**F. Older baseline**
- A classic line-thickness method (Ahmed et al.), re-implemented by others, scored 74.9% precision and 57.5% recall on wall junctions over 100 test images — [Liu et al., ICCV 2017, Table 1](https://art-programmer.github.io/floorplan-transformation/paper.pdf) [F]

### Inferences
- Best design: build all plausible pairs (WAG style, segments split by overlap), score each, and let a global step choose (section 3). Suggested score features:
  - thickness close to one of the 1-3 dominant thicknesses in this drawing (peak of a length-weighted histogram of pair gaps);
  - both ends join other wall candidates;
  - overlap length divided by thickness;
  - hatch or fill between the faces;
  - few other parallel lines continuing at the same pitch.
- The last feature is the key clutter test. Tiles, paving, stairs and hatch form long runs of equal pitch; a wall is a pair with empty or filled space on both sides. The 3-6 line window rule in method A is the same idea on a small scale.
- Do not hard-code horizontal/vertical. Find the 2-4 dominant directions from a length-weighted angle histogram mod 90 degrees, then run pairing per direction.
- Pairing cost: sort by direction and offset, then sweep. This is near n log n, so 35,000 lines is not a problem in numpy.
- Single-line walls cannot be told from furniture by local shape. Accept a single line only if it separates two labelled rooms or closes a gap between two accepted walls.
- Layer name, line weight and colour should be soft evidence: group lines by (layer, weight, colour) and measure what share of each group lands in good pairs. Promote or demote the whole group.

### Gaps
- No wall precision/recall for a purely geometric method on real, cluttered CAD plans was found.
- The WAG paper's exact split and pairing rules were not readable (site timed out).
- Nothing found measures failure caused by paving, planting or tiles specifically.

## 2. How are gaps at doors, windows and open passages closed so rooms and the shell close?

### Takeaway
Use a two-stage closure: first bridge each detected door/window symbol, then find leftover passages with a constrained Delaunay triangulation (CDT) and accept only edges in line with a wall face. In our own synthetic test that collinearity check was what made CDT reliable.

### Cited Findings

**A. Centreline graph, extend, then planar faces**
- Pair walls, make centrelines, extend them to where wall pairs cross, take doors as arcs whose radius equals the opening length, join remaining gaps under a threshold, then detect loops. Rectilinear only; no curved walls, windows or stairs; no accuracy given — [Srivastava et al., ISPRS 2018, CC BY 4.0](https://isprs-archives.copernicus.org/articles/XLII-4/591/2018/isprs-archives-XLII-4-591-2018.pdf) [F]
- A small MIT-licensed Python example does "union centrelines, then Shapely polygonize, drop faces under a minimum area", with "floor boundary minus walls" as fallback. It has **no snapping and no gap closing**, so it is only a starting point — [floorplan-parser geometry.py](https://huggingface.co/rikhoffbauer2/floorplan-parser/blob/main/floorplan/geometry.py) [W]; [licence shown on repo page](https://huggingface.co/rikhoffbauer2/floorplan-parser) [W]

**B. Loop closing on wall polygons**
- Many methods close door and window gaps by searching loops in the wall polygons, but they need near-perfect wall and symbol detection first, which works only on simple plans or with human help — [arXiv 2608.14317](https://arxiv.org/pdf/2608.14317) [F]

**C. Near-convex partition (Macé et al., DAS 2010)**
- Rooms are assumed nearly convex; gaps are filled by the cut that least leaves the room concave — [arXiv 2608.14317](https://arxiv.org/pdf/2608.14317) [F]
- Detection rate 85%; the follow-up by Ahmed et al. (DAS 2012) reached 89% on 80 plan images without splitting rooms by label. With label-based splitting it fell back to 85%, because rooms with no physical divider are subjective. Worst case: 50% recognition accuracy, 61.5% detection — [ResearchGate](https://www.researchgate.net/publication/230675743_Automatic_Room_Detection_and_Room_Labeling_from_Architectural_Floor_Plans), [DFKI copy](https://www.dfki.de/fileadmin/user_upload/import/6204_4661a339.pdf) [S]

**D. Wall graph with door and window nodes, then plane-graph regions (de las Heras et al., IJDAR 2014)**
- Walls, doors and windows are detected first, then a graph links wall ends and openings, and rooms come from its regions — [preprint](https://refbase.cvc.uab.es/files/HSL2013.pdf) [S]

**E. Triangulation and cell complexes**
- Opening centrelines are extended along their own direction, merged with wall separators and passed to a CDT to recover missing rooms (from scans, not CAD) — [arXiv 2612.24253](https://arxiv.org/pdf/2612.24253) [S]
- Extend every wall to a full line, form the arrangement, and label its faces: walls seen as weak evidence can still split rooms — [Ambrus, Claici, Wendt 2017](https://people.csail.mit.edu/sclaici/pdf/ambrusclaici2017room.pdf) [F]. Its stated failure: when door detection fails, flood fill joins rooms. Long corridors get over-split.
- Unconstrained Delaunay is unsafe on wall shapes, because walls need not be convex — [TUM thesis](https://mediatum.ub.tum.de/doc/1748704/1748704.pdf) [S]

**F. Libraries**
- `shapely.constrained_delaunay_triangles`, new in Shapely 2.1, keeps polygon edges as triangle edges and returns an empty result for non-polygon input — [Shapely docs](https://shapely.readthedocs.io/en/stable/reference/shapely.constrained_delaunay_triangles.html) [W]. Shapely is [BSD 3-Clause](https://raw.githubusercontent.com/shapely/shapely/main/LICENSE.txt) [W].
- **Avoid the `triangle` package**: the Triangle C code "may not be sold or included in commercial products without a license" — [Shewchuk's page](https://www.cs.cmu.edu/~quake/triangle.html) [W]

### Inferences

**[OWN TEST] CDT portal closing.** 60 synthetic plans, 640 rooms, 15 x 12 m, walls 0.2 m, door gaps of 0.75, 0.9 or 1.2 m, no clutter, no door symbols. A room counts as matched at IoU over 0.95.

| Rule for accepting a CDT edge as a portal | Max width | Rooms matched / 640 | Plans with exact room count / 60 |
|---|---|---|---|
| Both ends are reflex corners of free space | 1.3 m | 614 | 60 |
| same | 1.6 m | 529 | 55 |
| same | 2.5 m | 187 | 33 |
| Reflex corners **and** edge in line with a wall face at both ends | 1.3 m | **640** | 60 |
| same | 1.6 m | **639** | 59 |
| same | 2.5 m | 616 | 45 |

Slowest plan took 0.17 s. Read this as proof that the idea works on clean walls, not as real-world accuracy.

Recipe:
1. `free = frame_polygon.difference(wall_union)`; snap with `shapely.set_precision(free, 1e-4)`.
2. `shapely.constrained_delaunay_triangles(part)` for each part of `free`.
3. Keep an edge if 0.6 m <= length <= max width, both ends are reflex corners of `free`, and the edge is parallel to a wall face at both ends (|sin| < 0.05).
4. `polygonize(unary_union([free.boundary, *cuts], grid_size=1e-4))`.
5. Drop faces inside walls or under about 1.5 m2.

- **Precision trap found in the test:** without one shared precision grid, cuts and wall edges failed to meet and almost every room was lost (14 of 640 matched). With the grid it worked.
- Wide openings (over about 1.6 m) should not be closed on width alone. Close them only if the two sides carry different room names or a dashed line or beam crosses there.
- Outer shell: take the outline of the union of walls and closed openings. Alpha shape or buffer-out/buffer-in is a fallback only, since it rounds off courtyards, notches and recessed porches.
- Straight skeletons fit well for turning a merged wall polygon into centrelines, but pair midlines are simpler and exact when pairs exist. Use the skeleton only for solid-filled walls with no clear pair.
- Compute rooms from wall faces (inner size) and keep centrelines for topology; mixing them gives an area error of about half a wall thickness on each side.

### Gaps
- No published accuracy was found for CDT gap closing on CAD floor plans.
- Exact gap rules and thresholds of de las Heras 2014 and Macé 2010 could not be read (blocked or timed out).
- Nothing directly comparing alpha shapes or straight skeletons on floor plans was found.

## 3. Can rooms and walls be solved together globally, in seconds, with free solvers?

### Takeaway
Yes at house scale. Partition the plane by candidate wall lines, then choose a label for every face with an integer program. Published work solves far larger 3D versions in 7-183 s with a commercial solver; our own 2D test with free HiGHS took 0.07-3.3 s for 6-20 rooms.

### Cited Findings

**A. Junction and primitive selection (Raster-to-Vector, ICCV 2017)** — all from [Liu et al.](https://art-programmer.github.io/floorplan-transformation/paper.pdf) [F]
- Binary variables for junctions, wall/opening/icon primitives, and room type on the left and right side of each wall.
- Constraints:
  - *One type per side:* sum over types = P_wall on each side.
  - *Connectivity:* degree(j) x J(j) = number of chosen walls at j.
  - *Mutual exclusion:* at most one of any two primitives closer than 10 px.
  - *Loop:* room types must agree around each junction, which forces closed rooms using local rules only.
  - *Opening:* P_open <= sum of walls that contain it.
- Weights: +10 per junction, -5 for guessed junctions, plus room-type scores.
- About 2 s per plan with Gurobi (commercial).
- Effect of the integer program on 100 test images (precision / recall, %):

| | Wall junction | Opening | Room |
|---|---|---|---|
| Without it | 70.7 / 95.1 | 67.9 / 91.4 | 80.9 / 78.5 |
| Full program | 94.7 / 91.7 | 91.9 / 90.2 | 84.5 / 88.4 |

- Mutual exclusion gives most of the gain. The loop rule adds 2 points of room precision.
- Failures: assumes only horizontal and vertical walls; sometimes adds a wall that does not exist.
- The candidates came from a neural network, but the program itself does not care where they come from.

**B. Cell-complex labelling with an integer program (Ochmann et al. 2019)** — all from [arXiv 1907.00631](https://arxiv.org/pdf/1907.00631) [F]
- Each cell gets exactly one label (a room or outside). Rooms may not touch directly, a wall must lie between room and outside, and a wall may only end on another wall.
- Solve times: 7.4-182.8 s for 0.46-6.0 million variables, Gurobi 8.0.1, 6-core i7. These are 3D multi-storey buildings.
- Time depends mostly on how many surfaces cut the space, so short surfaces were dropped first.
- The authors prefer this to graph cuts because hard rules can be added. A user can also force "wall here" or "outside here" and re-solve.
- Failures: some rooms over-split; thick walls sometimes became two thin walls.

**C. Cell complex with graph cut / alpha expansion** — [Ambrus et al. 2017](https://people.csail.mit.edu/sclaici/pdf/ambrusclaici2017room.pdf) [F]
- Face cost: which room seed it belongs to. Edge cost: how much of the edge is covered by a real wall. Solved with alpha expansion. Seeds deliberately over-split, and a merge step follows.

**D. Segment selection by energy (2022)** — [Remote Sensing 14(18) 4675](https://www.mdpi.com/2072-4292/14/18/4675) [W]
- Energy = 0.5 x non-orthogonality + 0.2 x lack of support + 0.3 x dangling ends, solved with SCIP. Tested on 80 models of 3-10 rooms. No run times and no numeric accuracy in the text.

**E. Room-by-room shortest path (Floor-SP, ICCV 2019)** — [arXiv 1908.06702](https://arxiv.org/pdf/1908.06702v1) [F]
- Each room is a closed loop found with Dijkstra; rooms are refined one at a time, small rooms first, for two rounds, with a reward for shared walls. Handles non-right-angle walls. About 5 minutes per home, with graph building on a pixel grid as the bottleneck.

**F. Partition plus edge selection (Fang, Lafarge et al. 2021)** — [project page](http://vcc.szu.edu.cn/research/2021/FloorPlan.html) [S]
- Splits space into polygons and picks wall edges by energy minimisation instead of joining corners; claimed robust to imperfect data. No timing found.

**G. Sampling methods**
- MCMC and simulated annealing are used for predicting room layouts from partial maps ([EAAI 2020 paper](https://air.unimi.it/retrieve/12a1ff25-734a-462b-92d0-e00a1893cf73/EAAAI2020.pdf) [S]) and for generating plans ([Infinigen Indoors](https://arxiv.org/pdf/2406.11824) [S]). No belief propagation method for floor plans was found.

**H. Solver licences**
- HiGHS: [MIT](https://raw.githubusercontent.com/ERGO-Code/HiGHS/master/LICENSE.txt) [W]. OR-Tools (including CP-SAT): [Apache 2.0](https://raw.githubusercontent.com/google/or-tools/stable/LICENSE) [W]. `scipy.optimize.milp` wraps HiGHS, so no extra install is needed: [SciPy docs](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.milp.html) [S].
- **Avoid PyMaxflow** for a closed product: its setup file says [GPL](https://raw.githubusercontent.com/pmneila/PyMaxflow/master/setup.py) [W].

### Inferences

**[OWN TEST] Face labelling with HiGHS through `scipy.optimize.milp`**, i7-8665U (4 cores, 1.9 GHz), SciPy 1.18, no GPU. Synthetic 15 x 12 m plans; every wall line and clutter line extended right across the plan; 15% of true walls given weak evidence; one name seed per room.

| Rooms | False lines per axis | Faces | Variables / constraints | Solve time (3 runs) | Area labelled correctly |
|---|---|---|---|---|---|
| 6 | 3 | 72 | 665 / 2,739 | 0.07-0.10 s | 100% |
| 10 | 5 | 144-156 | ~2,000 / ~9,600 | 0.22-0.29 s | 100% |
| 14 | 8 | 288-306 | ~5,200 / ~26,000 | 0.46-0.60 s | 99.9-100% |
| 20 | 10 | 480-484 | ~11,100 / ~58,500 | 1.7-3.3 s | 100% |

All solved to proven optimum. The data was easy (right angles, exact positions, a correct seed in every room), so trust the times, not the accuracy.

Formulation used, ready to extend:
- x[f,k] = 1 if face f has label k (k = outside or a named room); sum over k of x[f,k] = 1.
- b[e] = 1 if the faces p, q on either side of edge e differ: b[e] >= x[p,k] - x[q,k], b[e] >= x[q,k] - x[p,k], b[e] <= 2 - x[p,k] - x[q,k].
- Minimise sum of length(e) x (1 - 2 x support(e)) x b[e], with support(e) in 0..1 from the wall score. Only x needs to be integer.
- Fix x[f,k] = 1 for the face holding room name k; fix the frame to outside.
- Useful additions: b[e] = 1 under each detected door or window; area limits from section 4; a small fixed cost per wall line used, to discourage jagged borders; an "unnamed" label for shafts and ducts.

- Keep faces under about 500: merge near-equal wall lines first and extend each line only to the next strong wall, not across the whole plan. For large flat blocks, solve one unit or wing at a time.
- Suggested order: exact geometry first (sections 1-2). Run the integer program only when checks fail: a named room with no closed face, two names in one face, or an area mismatch. This keeps most plans instant.
- Annealing or MCMC is not worth using here. The integer program is fast, repeatable and proves its answer.
- Min cut alone solves the two-label case (inside/outside), which is a good quick way to get the shell. With named rooms it becomes multi-label and only approximate.

### Gaps
- OR-Tools CP-SAT was not timed (not installed here).
- No published run time for HiGHS or CP-SAT on floor plan recovery was found.

## 4. How are written sizes, room labels and areas used to check or correct geometry?

### Takeaway
Dimension text gives scale very reliably by a robust vote. Using room areas and room sizes as constraints appears to be almost unpublished, so it is an opening rather than a solved problem.

### Cited Findings

**Scale by dimension consensus** — all from [arXiv 2608.17237, Algorithm 1](https://arxiv.org/pdf/2608.17237) [F]
- For each dimension text D, find a thin solid line (at least 3 mm on paper) such that: the text is within 12 mm; the angle agrees within 6 degrees; the text projects into the middle 90% of the line; **both** ends carry a terminator. A terminator is a tick 0.8-6 mm long with its midpoint within 1.2 mm of the end and more than 20 degrees off the line, or a filled arrowhead within 1.6 mm.
- Scale s_i = D_i / measured length. Drop outliers beyond max(1% of the median, 4 x MAD); average the rest; snap to a standard scale if within 1.5%.
- Confidence = share of inliers. With no usable dimension: assume 1:100, confidence 0, flag for review.
- Result: confidence 1.0 on all 50 held-out drawings and a worst scale error of 0.086%. The drawings were synthetic, so real ones will be worse.
- No code licence is stated; the drawings are promised on acceptance.

**Least-squares scale**
- Sketch2BIM fits separate x and y scales from written dimensions by least squares, pulled towards equal scale, before building walls. It treats dimensions as weak evidence — [arXiv 2510.20838](https://arxiv.org/pdf/2510.20838) [S]

**Room labels**
- Labels can split an open space that has no wall between functions, but this lowered detection from 89% to 85% because such borders are subjective — [Ahmed et al. 2012](https://www.researchgate.net/publication/230675743_Automatic_Room_Detection_and_Room_Labeling_from_Architectural_Floor_Plans) [S]
- If a closed polygon has more than one room label, split it with horizontal or vertical lines — [Liu et al.](https://art-programmer.github.io/floorplan-transformation/paper.pdf) [F]

**Units**
- A wrong unit makes a threshold-based system extract nothing — [arXiv 1710.01802](https://arxiv.org/pdf/1710.01802) [F]

### Inferences
- Solve scale **before** any wall threshold is applied, since every threshold is in millimetres.
- Checks to run on every plan:
  1. Each room name lies in exactly one closed face.
  2. Written room size (for example 12'0" x 10'6") matches the face's inner width and depth. Test both orders, and use the largest inscribed rectangle for L-shaped rooms.
  3. Written area matches face area. Try inner-face, centreline and outer measures; the one that fits most rooms tells you which rule the drawing uses.
  4. Dimension chains add up to the overall dimension. A break finds a misread number.
- Correction: treat wall lines as unknown offsets. Minimise sum of w x (moved distance)^2 + sum of robust(dimension error), with walls on the same line sharing one unknown. This is a small sparse least-squares problem (`scipy.optimize.lsq_linear` or `least_squares` with a Huber loss).
- In vector drawings the coordinates are normally more trustworthy than the text. Use text to choose between candidates and raise flags. Move geometry only when several dimensions agree against it, or for "not to scale" plans.
- In the integer program of section 3, area is linear: area_k x (1 - t) <= sum of area(f) x x[f,k] <= area_k x (1 + t). A room size becomes a hard filter on which faces a room may use.
- Good confidence score per room: closed face + one name + size agrees. Anything else goes to a person.

### Gaps
- No paper was found that uses room area or room size text as constraints on vector plan geometry.
- No published error rate for matching dimension text to lines on real architectural plans was found.

## 5. What do non-learning symbol spotting methods do for doors, windows and stairs?

### Takeaway
Do not build a general symbol matcher. On a large real CAD set, classic template methods scored only 0.10-0.14 mAP. Narrow rules tied to walls (arc for doors, line bundle in a wall for windows, equal-pitch run for stairs) are the practical choice.

### Cited Findings

**General template methods fail on mixed-source drawings**
- FloorPlanCAD (15,663 real drawings, over 100 projects): the classic SCIP descriptor scored AP50 0.231, mAP 0.135; graph matching scored AP50 0.137, mAP 0.102. The authors blame differing vendors and the lack of standard templates — [arXiv 2105.07147, Table 4](https://arxiv.org/pdf/2105.07147) [F for the numbers]
- Graph matching works on isolated symbols but fails badly when symbols sit inside a drawing, and it is sensitive to noise and broken connections — [Rezvanifar et al. 2019 review](https://link.springer.com/article/10.1186/s41074-019-0055-1) [S]
- **Data licence:** FloorPlanCAD annotations are CC BY-NC 4.0, so **not for commercial use**; the authors do not own the drawings — [dataset site](https://floorplancad.github.io/) [W]

**Geometric methods do well on clean, standard symbols**
- "Geometry-based symbol spotting in born-digital plans" (J. Electronic Imaging 2021): a proximity graph of primitives, then a statistical step for rough location. Precision 0.94, recall 0.91; an improved version 0.97 and 0.93, on the SESYD set — [ResearchGate](https://www.researchgate.net/publication/353806480_Geometry-based_symbol_spotting_in_born-digital_architectural_floor_plans) [S]
- Other classic methods on SESYD: F-scores of 75.5, 79.5, 83.2 and 85.3 for four methods; Nayef and Breuel's geometric matching reaches 98.5, but on only 12 of 16 symbols — [Rezvanifar et al., CVPRW 2020](https://arxiv.org/html/2006.00684v1) [W]
- SESYD is synthetic, with no occlusion, clutter or variation within a symbol type, so its scores overstate real performance. The same authors found the older codes "either unavailable or not functional" on real plans — [same paper](https://arxiv.org/html/2006.00684v1) [W]
- Relational indexing (Rusiñol et al. 2010) looks up each primitive of a symbol and its relations in an index, then votes for locations — [ScienceDirect](https://www.sciencedirect.com/science/article/abs/pii/S016786550900275X) [S]

**Doors**
- Rule: an arc of about 90 degrees close to a detected wall. The paper prints a radius range of 300-25,000 mm; the upper value looks like a misprint for 2,500 — [arXiv 1710.01802](https://arxiv.org/pdf/1710.01802) [F]
- Rule: keep arcs whose radius equals the opening width — [Srivastava et al. 2018](https://isprs-archives.copernicus.org/articles/XLII-4/591/2018/isprs-archives-XLII-4-591-2018.pdf) [F]

**Windows**
- Several parallel lines inside a wall, with the group's centre line within a quarter of the wall thickness of the wall's centre line — [arXiv 1710.01802](https://arxiv.org/pdf/1710.01802) [F]. The paper gives two spacings: under 20 mm in the window rule, 10-100 mm in the earlier filter.

**Openings by context**
- Openings can be classed by the wall lengths on each side: end-to-end, end-to-wall, wall-to-wall — found while searching for [Zhu et al., "A New Reconstruction Method for 3D Buildings from 2D Vector Floor Plan"](https://www.researchgate.net/publication/272591206_A_New_Reconstruction_Method_for_3D_Buildings_from_2D_Vector_Floor_Plan), in a related paper that the search did not name [S]. Zhu et al. build a "shape-opening graph" and extrude its loops [S].

**Stairs**
- Rule-based detector: group parallel lines of similar length and even spacing into flights of at least 5 treads, then reject uneven spacing, tables, text and hatching. Precision 0.95, recall 0.87 on 24 flights in 4 scanned plans, but tuned on those same plans. Misses short flights and spiral stairs. **No licence stated, so do not reuse the code** — [GitHub project](https://github.com/Mo-Jamos/Stairway-to-heaven_Gruppe-5) [W]
- Parallel lines alone cannot tell stairs from windows or other structures; a second shape check is needed — [US patent 7,653,216](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/7653216) [S]

**Other code and data**
- MapGeneralization: DXF files with labels, graph neural network method. No licence stated — [GitHub](https://github.com/Chrps/MapGeneralization) [W]

**File-reading libraries**
- ezdxf: [MIT](https://raw.githubusercontent.com/mozman/ezdxf/master/LICENSE) [W]. **PyMuPDF: AGPL or a paid licence** — [PyMuPDF docs](https://pymupdf.readthedocs.io/en/latest/about.html) [W]

### Inferences
- **Door rule set for PDF input:** arcs arrive as Bezier curves or short chords, so fit a circle first. Accept if: sweep 75-105 degrees; radius 0.55-1.3 m; one arc end meets a leaf line of length about equal to the radius; the hinge (arc centre) lies on a wall end; the other arc end lies on or near the opposite wall end. The segment from hinge to that far end is the closing line for section 2. Two mirrored arcs make a double door.
- **Reject false arcs:** toilets, basins, round tables and planting have no wall end at the arc centre.
- **Window rule set:** 1-4 lines inside a wall band, parallel to it, crossing a break in the hatch or fill or bounded by two short cross lines. Then require one side to be outside or an open court. Windows between two inner rooms should be flagged.
- **Stairs rule set:** at least 4-5 lines with pitch 0.22-0.35 m (coefficient of variation under 5%), length 0.75-2.5 m, plus one of: an UP/DN text, an arrow line crossing the treads, or a diagonal break line. Without one of these, treat as tiling or decking. Fan-shaped treads need a separate test: lines meeting at one point.
- **Repeated blocks help:** in one drawing, the same door is usually pasted many times. Hash small groups by rotation- and mirror-invariant lengths and angles. Once a few copies are confirmed by the wall rules, accept the rest of that hash. This avoids needing a template library.
- Run order: scale, text and dimensions out, equal-pitch runs out (stairs, tiles, hatch), walls, doors and windows, closing, rooms, checks, then the integer program if a check fails.

### Gaps
- No real-plan precision/recall for the door, window or stair rules above was found. The numeric limits in the rule sets under Inferences are engineering estimates, except where a source is cited; tune them on your own plans.
- Full texts of the main symbol-spotting papers were blocked, so their numbers come from search summaries.
- The CVC-FP and SESYD data licences were not confirmed. Check before any commercial use.
