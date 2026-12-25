# Stacking 2D floor plans into a correct 3D / BIM model

Reading guide:
- **Cited Findings** come from a source I opened, unless marked *(search summary only)*. That mark means the page itself was blocked (403/429/bot check) and I saw only a search engine's summary. Treat those as leads.
- **Inferences** are engineering design, not published results. Items marked **[own test]** are small synthetic tests run on this laptop with numpy, scipy and shapely (seed 0, one run). They show an idea is workable. They do not show accuracy on real drawings.
- Units are mm unless stated. H = floor-to-floor height, N = riser count, R = riser, T = tread (going), t = slab thickness.

Recommended build order: (1) typed-anchor floor alignment, (2) level datum table, (3) stair solver tied to H, (4) slabs and voids by polygon Boolean, (5) facade and section matching, (6) roof, (7) checks as a gate. Every step should return a score, the runner-up's score and the evidence used. If two answers score alike, ask the user.

## How are floors aligned to each other automatically (stairs, lift shafts, outer walls, columns, grid lines, section marks), and how is an alignment scored and verified?

### Takeaway
Use stairs, lifts and columns as typed anchors, vote for a rigid transform, and accept it only if it clearly beats the second-best one. Columns alone fail on a regular grid, because a shift of one bay scores almost the same. A stair or lift anchor removes that ambiguity.

### Cited Findings
- A 2025 CAD-to-indoor-map paper finds regions tagged "elevator" or "stairs", takes the centroid offset between matching anchors on adjacent floors, and applies a rigid translation to the upper floor. It then links floors where the shaft bounding boxes overlap. No rotation and no numeric overlap threshold are given — [arXiv 2507.00552, Sec. III-D](https://arxiv.org/html/2507.00552)
- Same paper, results: a 6-storey campus with 20 vertical shafts gave 40/40 correct vertical links, with 0.39 m residual alignment error. It averaged 35 s per floor on an Intel i7 desktop — [arXiv 2507.00552, Sec. IV](https://arxiv.org/html/2507.00552)
- Same paper: floors are assumed to share a CAD origin, and registration only corrects leftover misalignment. Stairs are found from text or layer tags (e.g. layer A-STAIR), not from geometry — [arXiv 2507.00552](https://arxiv.org/html/2507.00552)
- An open-source CAD tool accepts a floor alignment only with "a unique translation supported by at least three non-collinear columns and 60 percent of the smaller column set". It needs distinct level labels, a common orientation and matching units. It compares stair and shaft footprints after the shift — [cad-platform README](https://raw.githubusercontent.com/Sajjad4297/cad-platform/main/README.md). No licence is shown, so reuse the idea and not the code — [repo page](https://github.com/Sajjad4297/cad-platform)
- *(search summary only)* A paper on fast 3D models from 2D plans says each floor is drawn in its own local coordinate system. It anchors on load-bearing pillars, lift spaces and stairs because these line up vertically — [Univ. of West Bohemia repository](https://naos-be.zcu.cz/server/api/core/bitstreams/c6ab7b3b-5188-4ff7-9a4f-8c2d46decf2b/content)
- *(search summary only)* The classic reference is Dosch & Masini, ICDAR 1999, pp. 487–490: features are taken from the symbols on each floor, and the building is made by stacking the floor models — [HAL record](https://hal-univ-tlse3.archives-ouvertes.fr/INRIA/inria-00098758), [bibliographic entry](https://bibtex.github.io/ICDAR-1999-DoschM.html)
- Robust matching by pairwise consistency: the largest set of matches that agree with each other is taken as the inlier set (maximum clique) — [TEASER, arXiv 2001.07715](https://arxiv.org/pdf/2001.07715). CLIPPER does this without an initial guess and reports 100% precision and 98% recall with 90% outliers on point clouds *(search summary only)* — [arXiv 2402.07284](https://arxiv.org/pdf/2402.07284)
- Both libraries are MIT licensed — [CLIPPER licence](https://raw.githubusercontent.com/mit-acl/clipper/main/LICENSE), [TEASER++ licence](https://raw.githubusercontent.com/MIT-SPARK/TEASER-plusplus/master/LICENSE)
- Permissive building blocks: SciPy (BSD) — [PyPI](https://pypi.org/project/scipy/); Shapely (BSD-3) — [PyPI](https://pypi.org/project/shapely/); NetworkX (BSD-3) — [PyPI](https://pypi.org/project/networkx/); OR-Tools (Apache-2.0) — [PyPI](https://pypi.org/project/ortools/)

### Inferences
**Algorithm A: typed-anchor voting (recommended).**
1. Normalise each plan to mm using its own scale. Do not solve for scale here. If the stair or lift sizes differ by more than about 2% between floors, the scale is wrong: stop and fix it.
2. Extract typed anchors: `stair` (centroid and oriented box), `lift` or `shaft`, `column` (centroid and size), `grid` (label and line), `ext_corner`. Starting weights: grid label match 8, stair or lift 5, column 1, exterior corner 0.5.
3. For each of 4 rotations (and mirror, for mirrored units only), compute all same-type difference vectors `D = a_i − b_j`.
4. Put D in a `cKDTree`. The densest point within `tol` is the candidate shift.
5. For each separated peak, match one-to-one by nearest distance, refit with the median, and repeat 3 times.
6. Return the ranked list, not only the winner.

```python
D = np.concatenate([(A[k][:,None] - P[k][None]).reshape(-1,2) for k in types])
votes = cKDTree(D).query_ball_point(D, tol, return_length=True)  # densest = best shift
```

**[own test]** 60 random trials per row; 15 mm noise, 25% of columns missing, 5 false columns, random 90° rotation and shift:

| Column grid | Stair + lift anchor | Correct | Median runner-up / best score | Time |
|---|---|---|---|---|
| Regular 3.6 m | no | 48% | 1.00 | ~100 ms |
| Regular 3.6 m | yes | 100% | 0.60 | ~95 ms |
| Irregular | no | 100% | 0.59 | ~60 ms |
| Irregular | yes | 100% | 0.45 | ~75 ms |

A high inlier count therefore proves nothing on a regular grid. **The runner-up ratio is the safety signal.** Suggested gate: accept if ratio ≤ 0.75, otherwise ask the user.

**Grid lines.** If two or more grid labels appear on both floors, one X and one Y pair fixes the shift directly. Use the anchors only to verify. This is the strongest evidence.

**Section marks.** The same section line (A–A) should cross every floor at the same place. Use it as a check, since marks are often moved for drawing clarity.

**Outer walls.** Use only as a weak check. Upper floors step back and cantilever, so maximising outline overlap (IoU) can pull a correct alignment off.

**Fine rotation.** Take each plan's main wall direction from a length-weighted angle histogram modulo 90° and de-rotate first. Then only 4 rotations remain.

**Many floors.** Align every pair of nearby floors, not only neighbours, then solve all shifts together by least squares. For floors a→b→c the loop error `|t_ab + t_bc − t_ac|` should stay under about 20 mm. A larger value exposes one bad pair.

**Verification after alignment** (thresholds are starting values to tune):

| Check | Pass |
|---|---|
| Runner-up / best score | ≤ 0.75 |
| Inlier residual (median) | ≤ 25 mm for vector PDF, ≤ 75 mm for scans |
| Stair footprint IoU between served floors | ≥ 0.8 |
| Lift shaft IoU, every floor served | ≥ 0.95 |
| Upper columns or bearing walls with support below | ≥ 90%; list the rest as transfer or floating |
| Plumbing shafts continuous | report only |

### Gaps
- No open benchmark of multi-floor plan alignment was found. The 0.39 m figure is one campus, and too loose for construction drawings.
- Dosch & Masini full text was behind a bot check and the West Bohemia paper returned 429, so their matching rules are not confirmed.
- I found no source on aligning by section marks. That part is my own design.

## How are stairs detected and modelled from plans (straight, L, U, winders, spiral; break lines; UP/DN arrows; step count against storey height)?

### Takeaway
I found no published stair-specific detector for vector plans. A rule method works from the geometry: evenly spaced parallel lines are flights, fans of lines are winders or spirals, and the storey height then fixes the true riser count.

### Cited Findings
**Detection**
- One open-source rule: at least five regularly spaced parallel lines, backed by a stair layer, another flight or a framed core. The author warns that the line count "does not establish a riser count", and that curved stairs, unlabelled single flights and partly drawn cores can be missed — [cad-platform](https://github.com/Sajjad4297/cad-platform)
- *(search summary only)* A paper on floor topology from DXF plans lists stair flights as future work — [Univ. of Jaén](https://ruja.ujaen.es/server/api/core/bitstreams/d87a74a3-9ac9-4d15-af4b-22e849c398d0/content)

**Drawing conventions** (one drafting guide; offices vary)
- The walk line runs up the middle of the flight, and its arrow points up the stair — [Gridsnap guide](https://gridsnap.app/guides/stair-symbols/)
- UP/DN is read from the floor being viewed: the lower plan shows the flight up to the break line (UP), the upper plan shows the rest (DN) — [Gridsnap guide](https://gridsnap.app/guides/stair-symbols/)
- The break line is a diagonal double slash. Treads beyond it are thin and dashed — [Gridsnap guide](https://gridsnap.app/guides/stair-symbols/)
- Treads are one fewer than risers in a flight: 17 risers for 3000 mm gives 16 treads — [Gridsnap guide](https://gridsnap.app/guides/stair-symbols/)
- Winders fan around the turn. Spiral treads radiate from a centre post — [Gridsnap guide](https://gridsnap.app/guides/stair-symbols/)

**India's code limits**

| Item | Value | Source |
|---|---|---|
| Min tread, residential | 250 mm (300 mm for most others) | [NBC 2016 Part 4, cl. 4.4.2.4.3.1](https://nmcnagpur.gov.in/assets/300/2025/03/mediafiles/NBC2016-Part-IV.pdf) |
| Max riser, residential (A-2) | 190 mm (150 mm for others) | [same](https://nmcnagpur.gov.in/assets/300/2025/03/mediafiles/NBC2016-Part-IV.pdf) |
| Max risers per flight | 12 | [same](https://nmcnagpur.gov.in/assets/300/2025/03/mediafiles/NBC2016-Part-IV.pdf) |
| Min width, residential A-2 | 1.00 m (0.75 m for 2-storey row housing) | [same, cl. 4.4.2.4.3.2](https://nmcnagpur.gov.in/assets/300/2025/03/mediafiles/NBC2016-Part-IV.pdf) |
| Min width, A-1, A-3, A-4 | 1.25 m | [same](https://nmcnagpur.gov.in/assets/300/2025/03/mediafiles/NBC2016-Part-IV.pdf) |
| Min headroom under stair or landing | 2.2 m | [same](https://nmcnagpur.gov.in/assets/300/2025/03/mediafiles/NBC2016-Part-IV.pdf) |
| Curved stair (exit access only) | tread ≥ 280 mm at 350 mm from narrow end; least radius ≥ 2 × width | [same, cl. 4.4.2.4.3.3](https://nmcnagpur.gov.in/assets/300/2025/03/mediafiles/NBC2016-Part-IV.pdf) |
| Spiral stair | ≥ 1.5 m diameter; building ≤ 9 m high | [same, cl. 4.4.2.4.3.4](https://nmcnagpur.gov.in/assets/300/2025/03/mediafiles/NBC2016-Part-IV.pdf) |

- State rules can be stricter: Kerala's rules use a 30 cm tread and 15 cm riser *(search summary only)* — [Kerala municipal building rules](https://lsgkerala.gov.in/htm/kmbr/kmbr_chapter6.html)

**IFC output**
- `IfcStairTypeEnum` covers the needed shapes, including STRAIGHT_RUN, QUARTER_TURN (L), HALF_TURN (U / dog-leg), QUARTER_WINDING, HALF_WINDING, SPIRAL and CURVED_RUN — [buildingSMART IFC 4.3](https://standards.buildingsmart.org/IFC/DEV/IFC4_3/HTML/lexical/IfcStairTypeEnum.html)
- `IfcStairFlight` holds riser count, riser height and tread length, and is grouped under `IfcStair`. The count is `NumberOfRiser` in IFC2x3 but `NumberOfRisers` in IFC 4.3 *(search summary only)* — [IFC2x3](https://iaiweb.lbl.gov/Resources/IFC_Releases/R2x3_final/ifcsharedbldgelements/lexical/ifcstairflight.htm), [IFC 4.3](https://ifc43-docs.standards.buildingsmart.org/IFC/RELEASE/IFC4x3/HTML/lexical/IfcStairFlight.htm)

### Inferences
**Algorithm B: flight detection.**
1. Merge collinear pieces. Keep segments 600–3000 mm long.
2. Bucket by angle (1° bins). In each bucket sort by perpendicular offset.
3. Grow runs of lines where the gap is 220–350 mm, the gap varies by ≤ 5%, and the along-line overlap is ≥ 80%. Need ≥ 4 gaps (≥ 3 if a UP/DN label or arrow is near).
4. Reject lookalikes: hatches (gap < 150 mm), tiles (lines crossing at 90° with similar spacing), parking bays (gap > 2000 mm), louvres, wardrobes, roof battens.
5. Add score for: side walls or stringers, arrow along the run normal, text matching `UP|DN|DOWN`, break line, same footprint on the next floor.

**Break line.** Look for 1–2 parallel oblique lines (30–60° to the treads) crossing the run, often with a zigzag. Join the solid and dashed parts into one flight before counting. On a middle floor one footprint carries two half-flights: UP of this storey and DN of the storey below.

**Classification by flight graph.** Nodes are flights and edges are shared landings.

| Pattern | Type |
|---|---|
| 1 run | straight |
| 2 runs, directions 90° apart, square landing | L (QUARTER_TURN) |
| 2 anti-parallel runs side by side, landing at one end | U / dog-leg (HALF_TURN) |
| 3 runs, 90° + 90° | open well (TWO_QUARTER_TURN) |
| Run + lines meeting near one inner corner | winder |
| ≥ 6 lines through one point, equal angles, circular outline | spiral |

For fans, intersect all line pairs, take the median point, and keep lines passing within 50 mm of it. Then test for equal angle steps.

**Algorithm C: riser solver.** The plan gives T and a line count; the section or level marks give H.
1. Each flight f has g_f goings. Its risers are normally g_f + 1. With k flights, `N0 = Σ(g_f + 1)`.
2. Drafting habits shift the count: the first or last line may be missing, or a landing edge drawn twice. Search `N ∈ [N0−2, N0+2]`.
3. Choose N minimising `|N−N0|` plus penalties for R outside 150–190, and for `2R+T` outside about 600–640 (a common comfort rule, not in the NBC text I read).
4. R = H/N exactly, the same for every step.
5. If no N fits, H, the scale or the flight count is wrong. Report it; do not bend the stair.

Used backwards, this **estimates H when no section exists**: `H ∈ [150·N, 190·N]`. For N = 18 that is 2.70–3.42 m, so it is only a sanity range.

**Useful consequence of the code limits.** 12 risers × 190 mm = 2.28 m. A residential storey higher than that needs at least two flights, so a single straight flight with 16+ risers is either non-compliant or misread. Private houses often break this rule in practice, so warn and do not fail.

**Solid model.** Extrude the side profile (sawtooth top, sloping soffit, waist about 150 mm) across the flight width. Landings are plates. Winders are wedge prisms stacked by R. For a spiral, step i is a wedge from angle iα to (i+1)α. Union the parts, then check watertightness.

**Slab hole and headroom.** The hole in the upper slab must cover every step whose height is above `H − t − 2200`. For H = 3000 and t = 150 that is every step above 650 mm. This gives an automatic check on the void drawn in the plan.

### Gaps
- No peer-reviewed stair detector for vector plans, and so no published accuracy. Thresholds above are starting values that need tuning on labelled drawings.
- The UP/DN and break-line rules rest on one drafting guide. Some offices label by travel direction instead. Use the arrow and next floor to confirm.
- I read NBC 2016 Part 4 only. Any later amendment or state bye-law overrides these figures.

## How are balconies, terraces, voids, slabs, railings and roofs (including sloping roofs by straight skeleton) derived from plans?

### Takeaway
Nearly all of it is polygon Boolean work between aligned floors: what is above, what is below, and what is enclosed. For hipped roofs, the ready-made skeleton libraries are mostly GPL, AGPL or LGPL, but mitred polygon insets in Shapely (BSD) give the same roof and avoid the licence problem.

### Cited Findings
**Heights and rules**
- Parapets and handrails at terrace, balcony and verandah edges: 1.0–1.2 m above finished floor — [NBC 2005 Part 3, cl. 12.11](https://law.resource.org/pub/in/bis/S03/is.sp.7.1.2005.pdf)
- Handrails on external stairs: 1.0–1.2 m high, with baluster gaps ≤ 150 mm — [NBC 2016 Part 4, cl. 4.4.2.4.3.4](https://nmcnagpur.gov.in/assets/300/2025/03/mediafiles/NBC2016-Part-IV.pdf)
- Plinth: at least 450 mm above surrounding ground — [NBC 2005 Part 3, cl. 12.1.1](https://law.resource.org/pub/in/bis/S03/is.sp.7.1.2005.pdf)
- The open-source tool uses 180 mm slabs, a 150 mm thick parapet and 3 m storeys as stated defaults, and labels them approximate — [cad-platform README](https://raw.githubusercontent.com/Sajjad4297/cad-platform/main/README.md)

**Roof libraries**

| Library | What it does | Licence | Closed-source commercial use |
|---|---|---|---|
| CGAL Straight Skeleton | Holes, weights (different slopes), `extrude_skeleton()` gives a closed 2-manifold mesh — [docs](https://doc.cgal.org/latest/Straight_skeleton_2/index.html) | GPL — [package list](https://doc.cgal.org/latest/Manual/packages.html) | Not without a paid licence |
| bpypolyskel | Hipped roof faces, holes; ran on 99.99% of about 320,000 OpenStreetMap hipped roofs — [repo](https://github.com/prochitecture/bpypolyskel) | GPL-3 — [licence](https://raw.githubusercontent.com/prochitecture/bpypolyskel/master/LICENSE) | No |
| ladybug-geometry-polyskel | polyskel derivative — [repo](https://github.com/ladybug-tools/ladybug-geometry-polyskel/) | AGPL-3 — [repo](https://github.com/ladybug-tools/ladybug-geometry-polyskel/) | No |
| shapely-polyskel | polyskel on Shapely; called incorrect for some polygons *(search summary only)* — [PyPI](https://pypi.org/project/shapely-polyskel/) | LGPL-3 — [PyPI](https://pypi.org/project/shapely-polyskel/) | Yes, with LGPL duties |
| polyskel (original) | Felkel & Obdržálek 1998 method — [repo](https://www.github.com/Botffy/polyskel) | LGPL-3 — [licence](https://raw.githubusercontent.com/Botffy/polyskel/master/LICENSE) | Yes, with LGPL duties |
| grassfire | Kinetic triangulation method; still version 0.0 — [PyPI](https://pypi.org/project/grassfire/) | MIT — [PyPI](https://pypi.org/project/grassfire/) | Yes, but looks immature |

**Solids**
- Manifold: mesh Booleans with "guaranteed manifold output" — [README](https://raw.githubusercontent.com/elalish/manifold/master/README.md). Apache-2.0 — [licence](https://raw.githubusercontent.com/elalish/manifold/master/LICENSE)
- CadQuery and build123d (exact solid modelling) are both Apache-2.0 — [CadQuery](https://pypi.org/project/cadquery/), [build123d](https://pypi.org/project/build123d/)

### Inferences
**Algorithm D: slab logic on aligned floors.** For floor i, let `E_i` = enclosed footprint (outer face of outer walls, filled), `B_i` = balcony polygons, `V_i` = voids.

| Element | Rule |
|---|---|
| Floor slab i | `E_i ∪ B_i − V_i` |
| Open terrace on floor i | `E_{i−1} − E_i − B_i`: roof of the floor below, now open to sky |
| Overhang or cantilever | `E_i − E_{i−1}`: flag if deeper than about 2 m |
| Balcony | outside `E_i`, touches it, has a door or opening to a room, edged by thin lines |
| Void or double height | label (`VOID`, `OPEN TO BELOW`, `DBL HT`, `CUTOUT`), crossed diagonals, or stair/lift/duct footprint |
| Railing path | boundary of (slab − walls), minus stair arrival edges |
| Parapet path | boundary of each open-to-sky slab, minus edges against taller walls |
| Roof or canopy over | dashed outline on the plan is something *above* the cut: assign to the level above |

- Clean each result with `buffer(+50).buffer(−50)` and drop slivers narrower than about 100 mm. Wall thickness changes between floors create these.
- An X inside a rectangle may be a void, a shaft, a lift car or a column. Decide by size, label and whether it repeats on other floors.
- Two dashed-line meanings must be separated: treads beyond the break line (inside a stair) and roof or beam outlines above (outside a stair).

**Algorithm E: roofs.**
- *Flat (common in India):* slab at top level + parapet + stair cabin (mumty). The mumty is the last stair footprint with walls on the terrace plan.
- *Hipped, one slope:* roof height at a point = `tan(pitch) × inset distance`. The inset polygon is `P.buffer(-d, join_style='mitre', mitre_limit=20)`. Faces come from stacking insets, with exact ridge points found where the inset changes shape.
- **[own test]** For rectangle, L, T and U outlines, the mitre inset matched the exact square-offset to within 3×10⁻¹⁴ m². The integrated volume for a 10 × 6 m rectangle at 45° was 72.000 m³ against 72.0 m³ exact. For one irregular 7-sided polygon with inward corners, one big inset and 100 small insets gave the same area to 4 decimals.
- *Exact mesh for right-angled outlines, permissive licences only:* split the outside area into rectangles. Turn each into a frustum that grows outward by d as height rises by d·tan(pitch). Subtract them all from the footprint prism using Manifold. What remains is the hipped roof, watertight by construction. (The formula follows from the tested inset. The Manifold step was not run, as it is not installed here.)
- *Gable:* take a hipped roof and tilt the short end faces to vertical, i.e. move the ridge end out to the wall.
- *Drawn ridge, hip and valley lines (best evidence):* split the outline into faces with `shapely.ops.polygonize`. Each face is a plane with one eave edge at known height. Solve all face planes by least squares so shared edges meet. This handles unequal pitches, and residuals expose misread lines.
- Slope text such as `1:3` or `30°`, arrows and section heights set the pitch. A ridge level in a section gives `tan = (ridge − eave) / inset distance`.

### Gaps
- No source with measured accuracy for automatic balcony, terrace or void detection from plans was found.
- A roof-from-roof-graph optimisation paper looked relevant but was too large to open — [arXiv 2109.07683](https://arxiv.org/pdf/2109.07683)
- Parapet and plinth figures are from the 2005 edition. I could not open Part 3 of 2016.
- Very sharp corners exceed any mitre limit. Such outlines need their own test.

## How are heights read from sections and elevations and joined to plans? Which methods match a section or elevation to its plan by section marks or by matching widths of openings?

### Takeaway
Published work links plans to elevations in two ways: matching floor-level text to level symbols, and one-to-one matching of openings with the Hungarian algorithm. Sections are much less studied. For offline use, match opening positions and widths along each facade and use level marks for height.

### Cited Findings
- *(search summary only)* A 2020 method classifies layers, reads elevation views, and links plan to elevation by matching the plan's floor-level text with the elevation's level symbol, to build one 3D coordinate system. Sections are left as future work — [Yin et al., Automation in Construction 113](https://www.sciencedirect.com/science/article/abs/pii/S0926580519303735); authors and year confirmed at [Crossref](https://api.crossref.org/works/10.1016/j.autcon.2020.103082)
- Multiview2BIM (2026) works in these steps: find outermost openings per floor and side; cluster elevation openings into floors with DBSCAN; match plan to elevation openings on the same floor and side with a cost matrix and the Hungarian algorithm — [repo](https://github.com/hyunjun97/Multiview2BIM)
- Its reported results are 0.93 F1 for cross-view matching but only 0.693 volume overlap (vIoU) for the final BIM *(search summary only)* — [TUM publication page](https://portal.fis.tum.de/en/publications/automated-bim-generation-from-inconsistent-multi-view-raster-arch/)
- **It cannot be used here:** the code is PolyForm Noncommercial, it depends on AGPL YOLO11, it calls a cloud AI API for scale, and trained weights are not supplied. It also needs N/S/E/W in the elevation file names — [repo](https://github.com/hyunjun97/Multiview2BIM)
- The open-source CAD tool tests both direct and mirrored projections of elevations against aligned plans. Ordinary windows must agree within 45 cm in position and 43 cm in width. Two agreeing sections can supply floor depth and parapet height — [cad-platform README](https://raw.githubusercontent.com/Sajjad4297/cad-platform/main/README.md)
- A 2026 benchmark (25 buildings) treats section-to-cut-line, elevation side and window-to-room as separate matching tasks. It proposes no algorithm. The best large AI model scored 82.4% on categorical questions, against 87.3–93.3% for three trained people. Exact point and line location was much weaker — [CrossProjection, arXiv 2608.00473](https://arxiv.org/html/2608.00473v1)
- Height limits usable as sanity checks (2005 edition): habitable rooms ≥ 2.75 m floor to slab soffit; ≥ 2.4 m under beams; bathrooms ≥ 2.1 m — [NBC 2005 Part 3, cl. 12.2 and 12.4](https://law.resource.org/pub/in/bis/S03/is.sp.7.1.2005.pdf)

### Inferences
**Algorithm F: level table from a section or elevation.**
1. Find level marks: a small triangle or circle on a long thin horizontal line, plus text such as `+3.150`, `LVL +10'-6"`, `FFL`, `SSL`, `PLINTH LVL`, `TERRACE LVL`.
2. Fit `written level = a·y + b` with RANSAC over all marks. The slope `a` must match the sheet scale. This rejects misread text.
3. Cross-check against vertical dimension chains: the parts must add up to the total.
4. Find slabs as pairs of long horizontal lines 100–200 mm apart. This gives t. Tell finished level (FFL) from structural level (SSL), often 40–75 mm apart.
5. Output one row per storey: name, FFL, SSL, t, H, source sheet, confidence.
6. Match storey names to plan titles with synonyms (GF, ground, stilt, first, typical 2nd–5th, terrace). "Typical" plans expand to several storeys.

**Algorithm G: elevation to facade.**
1. For each side of the aligned building, project outer openings to 1D: list of (centre, width), per storey.
2. In the elevation, cluster openings by sill height into storeys and make the same lists.
3. For each side × {direct, flipped}, vote for the offset using pairs of similar width. Then match one-to-one: Hungarian (`scipy.optimize.linear_sum_assignment`), or an in-order dynamic program, which cannot cross matches.
4. Cost = `|Δcentre|/150 + |Δwidth|/100 + type mismatch`, with a fixed cost for an unmatched opening.
5. Sum over **all storeys with one shared offset**. This is far stronger than matching storeys one by one.
6. Accept only if the best side beats the second. Then copy sill, head and height to the plan openings.

**[own test]** Four random facades, 30 mm noise, 15% of openings missing for n > 2, 150 mm tolerance; correct means the right side and the right flip, uniquely:

| Openings on facade | 2 | 3 | 4 | 5 | 6 |
|---|---|---|---|---|---|
| Correct | 79% | 82% | 96% | 99% | 100% |

It took under 3 ms per elevation. With 3 or fewer openings, use other evidence. **Symmetric facades cannot be told from their mirror image** by openings. There, use titles (`NORTH ELEVATION`), the north arrow, building width, or stair and balcony positions.

**Algorithm H: section to plan.**
1. On plans, find the cut line: a long chain-dash line, or two short thick end strokes, with the same letter at both ends (A–A′, 1–1) and arrows giving the viewing side.
2. Cut the aligned plan along that line. List crossings in order: wall (thickness), opening (width), room (clear span), stair.
3. In the section, cut each storey about 1.0–1.2 m above floor level and list the same tokens.
4. Align the two sequences by dynamic programming (as in DNA alignment) for direct and flipped directions. Score on wall thickness and span lengths.
5. **No mark found?** Try cut lines at every distinct X and Y band between plan vertices, and rank by the same score. A plan has only tens of such bands, so this is cheap.
6. Jogged section lines: cut each segment and join the token lists.

**Order of trust for heights:** written level > dimension chain > scaled measurement in section > scaled in elevation > door/window schedule for openings > riser solver range > default. Save the source with each height, and show assumed heights in a different colour in the 3D view.

### Gaps
- No published method that matches a section to its plan by section marks was found; the benchmark above frames the task without solving it. Algorithm H is my design and is untested.
- The two key journal papers are paywalled (403), so cost terms and thresholds for the Hungarian match were not seen.
- No accuracy figures were found for level-mark reading on Indian drawings or in feet-inches.

## Which checks prove a finished model is right (watertight solids, areas against written areas, code rules such as riser and tread limits, IFC validation), and which free tools do them, with licences?

### Takeaway
No single check proves a model right. A valid IFC file only means the file is well formed. Use layers: solid checks, IFC checks, agreement with the written numbers, code rules, then re-projecting the model onto the source drawing. That last one is the strongest test.

### Cited Findings
**Why visual overlap is not enough**
- A 2026 study had 92.1% IoU for walls and openings, yet only 82.4% of IFC elements had correct dimensions and 71.1% had both correct size and position (1 mm wall tolerance, 20 mm for openings). Only 62 of 200 plans were fully correct — [Liang et al., EC3 2026](https://ec-3.org/wp-content/uploads/2026/08/EC32026_212.pdf)

**Tools**

| Tool | Checks | Licence |
|---|---|---|
| trimesh | `is_watertight`: every edge is in two faces. `is_volume`: watertight, consistent winding, outward normals. `volume` is meaningless if not watertight — [docs](https://trimesh.org/trimesh.base.html) | MIT — [PyPI](https://pypi.org/project/trimesh/) |
| manifold3d | Refuses non-manifold input with an error status; output is manifold — [README](https://raw.githubusercontent.com/elalish/manifold/master/README.md) | Apache-2.0 — [PyPI](https://pypi.org/project/manifold3d/) |
| Shapely | 2D validity, areas, overlaps | BSD-3 — [PyPI](https://pypi.org/project/shapely/) |
| ifcopenshell.validate | Attributes, types, cardinality, where-rules; `--rules` adds EXPRESS rules, `--json` for machine output — [docs](https://docs.ifcopenshell.org/ifcopenshell-python/validation.html) | LGPL-3.0-or-later — [PyPI](https://pypi.org/project/ifcopenshell/) |
| ifcopenshell.simple_spf | File syntax — [docs](https://docs.ifcopenshell.org/ifcopenshell-python/validation.html) | same package |
| IfcTester | Your own requirements written as IDS; reports to console, HTML, JSON, BCF *(search summary only)* — [PyPI](https://pypi.org/project/ifctester/0.7.10) | LGPL-3+ — [PyPI](https://pypi.org/project/ifctester/) |
| ifcclash | Clash detection package | LGPL-3+ — [PyPI](https://pypi.org/project/ifcclash/) |
| buildingSMART validation service | Syntax, schema and Gherkin rules; runs locally with Docker (PostgreSQL, Redis, Django) — [repo](https://github.com/buildingSMART/validate) | MIT — [repo](https://github.com/buildingSMART/validate) |
| ifc-gherkin-rules | The official rule set on its own | MIT — [licence](https://raw.githubusercontent.com/buildingSMART/ifc-gherkin-rules/main/LICENSE) |

**Licences to avoid in a closed commercial product**
- PyMeshLab is GPL-3 — [PyPI](https://pypi.org/project/pymeshlab/)
- CGAL Polygon Mesh Processing is GPL — [CGAL](https://doc.cgal.org/latest/Manual/packages.html)
- PyMuPDF is AGPL or paid — [PyPI](https://pypi.org/project/PyMuPDF/). pypdfium2 is BSD-3 / Apache-2.0 — [PyPI](https://pypi.org/project/pypdfium2/)
- For DXF, ezdxf is MIT — [PyPI](https://pypi.org/project/ezdxf/)

**Code facts for rule checks**
- Stair, headroom, parapet and room-height limits are listed in the sections above, from [NBC 2016 Part 4](https://nmcnagpur.gov.in/assets/300/2025/03/mediafiles/NBC2016-Part-IV.pdf) and [NBC 2005 Part 3](https://law.resource.org/pub/in/bis/S03/is.sp.7.1.2005.pdf)
- Bathroom ≥ 1.8 m² and ≥ 1.2 m wide; WC ≥ 1.1 m² and ≥ 0.9 m wide; combined ≥ 2.8 m² — [NBC 2005 Part 3, cl. 12.4.2](https://law.resource.org/pub/in/bis/S03/is.sp.7.1.2005.pdf)
- If a stair property conflicts with the shape in an IFC file, the value from the shape wins *(search summary only)* — [buildingSMART Pset_StairFlightCommon](https://ifc43-docs.standards.buildingsmart.org/IFC/RELEASE/IFC4x3/HTML/lexical/Pset_StairFlightCommon.htm)

### Inferences
**Check pipeline.** `FAIL` blocks export. `WARN` goes to the user.

| # | Check | Rule (starting values) | Level |
|---|---|---|---|
| 1 | Each solid is closed | `mesh.is_volume` and volume > 0 | FAIL |
| 2 | Volume agrees | mesh volume = footprint × height within 0.1% | FAIL |
| 3 | No double solids | pairwise intersection volume < 1 litre, except joined walls | WARN |
| 4 | File is valid | simple_spf + validate `--rules` clean | FAIL |
| 5 | Written dimensions | each drawn dimension vs model distance ≤ 10 mm (vector), ≤ 25 mm (scan) | FAIL if > 5% miss |
| 6 | Room areas | model vs written area ≤ 2%; room sizes such as 12'×14' ≤ 25 mm | WARN |
| 7 | Floor area | rooms + walls + shafts = footprint within 0.5% | FAIL |
| 8 | Level sums | Σ storey heights = terrace level − ground level | FAIL |
| 9 | Stair closes | N × R = H within 1 mm; top step meets the upper slab | FAIL |
| 10 | Stair code | tread, riser, 12 per flight, width, headroom | WARN |
| 11 | Support | columns and bearing walls continue down | WARN |
| 12 | Access | every room reaches the entrance through doors; every floor reaches a stair | WARN |
| 13 | Railings | every open edge with a drop has a guard 1.0–1.2 m | WARN |
| 14 | Re-projection | see below | FAIL if low |

**Re-projection (check 14).** Slice the 3D model 1.0–1.2 m above each floor and overlay it on the original vector plan. Slice at each section line and compare with the section. Project each facade and compare with the elevation. Report:
- *recall:* share of drawn wall length with a model edge within 20 mm
- *precision:* share of model edge length with a drawn line within 20 mm
- a coloured overlay for the user to look at

It tests the finished output against the source, so it catches errors from any earlier step. Its limit: it cannot catch a wrong reading that is consistent in every view, or heights when no section exists.

**Areas need care.** Written areas may be carpet, built-up or super built-up. Compute carpet (inside wall faces) and built-up (outer faces) and see which one matches across *all* rooms. A constant ratio points to a scale error. One odd room points to a missed wall.

**Independent evidence.** A number used to build the model cannot also check it. Hold back some dimensions, e.g. overall dimensions, and use them only for checking.

**Licence practice (not legal advice).** Keep LGPL packages such as IfcOpenShell as separate, replaceable modules, unmodified, with notices. Avoid GPL and AGPL inside a closed product. Pick one stack: pypdfium2, ezdxf, Shapely, SciPy, manifold3d, trimesh, CadQuery or build123d, IfcOpenShell. All of these are pip packages that need no GPU or cloud service.

**Local validation.** The Docker service is heavy for a laptop. Use `ifcopenshell.validate --rules` on every export, and the Gherkin rules in development.

### Gaps
- No free, ready-made checker for India's NBC on IFC files was found. The rules must be coded, for example in Python or partly in IDS.
- Whether the buildingSMART service works fully offline after setup is not stated in its README.
- The tolerances in the table are engineering starting values, not from a standard.
- Licences were read from PyPI metadata or licence files on 24 Dec 2026. Bundled parts (such as the geometry kernel inside IfcOpenShell and CadQuery wheels) were not audited.
- NBC 2016 Part 3 was not opened. One secondary summary agrees on 190 mm riser and 250 mm tread *(search summary only)* — [infralens](https://infralens.in/code/NBC-2016-Part-1-2016)
