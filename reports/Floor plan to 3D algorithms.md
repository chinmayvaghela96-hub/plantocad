# Read exact lines first, learn second

Build a rule-based geometry engine first, add a small integer program as a repair step, and add a small line classifier only after both work. Every coordinate should come from the original drawing lines. Models may only choose labels. The core recipe is: fix the scale of each view from its written dimensions, pair parallel lines into scored wall candidates, bridge doors and windows, close the remaining gaps by triangulation, then stack floors on stairs, lifts and columns. All of it runs on a laptop CPU with free libraries whose licences allow commercial use. The main warning is that **no source found gives a wall precision or recall for any purely geometric method on real, cluttered CAD plans**, so accuracy on Indian bungalows and flats is unknown until you measure it on your own drawings. Training data is the second constraint. One large real source, Swiss Dwellings, has a clear commercial licence, and no openly licensed set of labelled Indian house drawings was found. The checks that catch a wrong model should therefore be built alongside the wall finder, not after it.

**How to read the marks.** Each finding carries the certainty its researcher gave it.

| Mark | Meaning |
|---|---|
| **[read]** | The paper, page, licence file or source code was opened |
| **[sheet]** | A real public drawing was opened and measured. It shows a convention occurs, not how common it is. Only four sheets or sets were examined |
| **[summary only]** | Only a search summary, abstract or extract was seen. Check before relying on it |
| **[own test]** | A small synthetic test run by the researchers on a laptop. It shows an idea works on clean data, not real accuracy. Rooms and solver tests are in `vector_geometry.md`; alignment, facade and roof tests are in `floors_to_3d.md` |
| **[design]** | Engineering judgement from the notes or this report, not a published result |

## Nine steps, ranked by what blocks what

The ranking is a judgement **[design]**. It puts first whatever makes later steps fail, then whatever covers the most drawings. Vector PDF and CAD are assumed to be the main input, with scans second.

| Rank | Build | Method | Strongest evidence | Main weakness |
|---|---|---|---|---|
| 1 | Sheet reader and scale | Split views, read lines, arcs and text exactly, vote on scale per view | Worst scale error 0.086% on 50 synthetic drawings [read] | Real drawings will be worse |
| 2 | Check harness and doubt list | Re-project the model onto the drawing; compare sizes and areas | A 2026 study shows overlap scores hide size errors [read] | Tolerances are starting values |
| 3 | Clutter removal and walls | Remove annotation and equal-pitch runs, then score parallel pairs | Full published recipe, 2.3 s average per plan [read] | No published accuracy |
| 4 | Doors, windows, rooms | Rules tied to walls, then constrained triangulation | 640 of 640 rooms closed [own test] | Clean synthetic plans only |
| 5 | Stacked building | Level table, typed anchors, stair solver, slab Booleans, flat roof | 100% correct shifts with stair and lift anchors [own test] | No open multi-floor benchmark |
| 6 | Global repair | Integer program over plan faces, run only when a check fails | 0.07 to 3.3 s for 6 to 20 rooms [own test] | Test data was easy |
| 7 | Line classifier | Boosted trees on line features | Design only; a related graph network is strong on real CAD [read] | No published benchmark of trees on plan lines |
| 8 | Facades, sections, pitched roofs | Opening matching, sequence alignment, mitred insets | 96% or better with four or more openings [own test] | Section matching is untested |
| 9 | Scan model | U-Net of about 4 M parameters | Trained in about 70 minutes on 2 CPU cores [read] | Its score is on its own synthetic plans |

Two results would change this order. If early tests show clutter mistaken for walls is the main error, move the line classifier (7) ahead of global repair (6). If pitched-roof UK houses arrive early, bring the roof part of step 8 into step 5.

## Scale, pairing and gap closing recover most of the plan

### Scale comes before any wall rule

Every wall threshold is in millimetres, so a wrong unit breaks everything downstream. One published system **extracts nothing when the drawing unit is wrong** ([CAD digitalization paper](https://arxiv.org/pdf/1710.01802)) [read]. The best method found matches each dimension text to a line with a terminator at both ends, computes a scale from each, drops outliers and averages the rest. It reached a worst error of 0.086% on 50 held-out drawings, all synthetic ([dimension consensus paper](https://arxiv.org/pdf/2608.17237)) [read].

Scale must be held per view, not per sheet. One approved Indian A0 sheet carried a site plan, stilt plan, five floor plans, a terrace plan, an elevation, a section and boxed details together ([Chennai approval sheet 1](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-C-0201-2024/ApprovedPlan.pdf)) [sheet]. A second marked some views not to scale despite a 1:100 title block ([Chennai approval sheet 2](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-S-0887-2023/ApprovedPlan.pdf)) [sheet]. After dimensions, fall back to the scale bar, then the stated ratio corrected for page size [design].

"Exact" has a limit for PDFs. PDF stores single-precision numbers where DWG uses double. Dashed lines arrive as loose segments, and **text in SHX fonts arrives as line shapes that need a recognition step** ([Autodesk PDF import help](https://help.autodesk.com/cloudhelp/2025/ENU/AutoCAD-LT/files/GUID-1202CC8A-364F-4E93-8E86-6F476CD83C72.htm)) [read]. Such drawings yield no dimension text until that step exists, and the notes did not research one.

### Walls are scored pairs, not decisions

The most complete published recipe drops tiny and unconnected lines, collapses window bundles, then pairs lines 100 to 400 mm apart that overlap by more than 400 mm. It averages **2.3 s per plan**, and about 5 s for over 35,000 lines, on a server processor ([CAD digitalization paper](https://arxiv.org/pdf/1710.01802)) [read]. The authors report no precision or recall, only a user score of 7.71 out of 10. Curved walls fail.

Its 100 mm lower limit does not suit Indian houses. A trade reference gives 230 mm external and 115 mm partition walls, with 75 mm for some bathroom and store partitions, and block equivalents of 200, 150 and 100 mm ([wall thickness reference](https://infralens.in/thumbrules/brick-wall-thickness-types)) [read, not an official source]. An open-source DXF importer uses 60 to 360 mm ([developer article](https://dev.to/truedraftcad/parsing-autocad-ascii-dxf-floor-plans-in-pure-typescript-double-line-walls-aia-layers-zero-db4)) [read]. **Start at 60 to 400 mm** and let each drawing's own dominant thicknesses raise or lower the score [design]. That importer is AGPL-3.0, so take the idea and not the code.

The key clutter test is pitch. Tiles, paving, stairs and hatching form long runs of equally spaced lines, while a wall is a pair with empty or filled space on both sides [design]. Section lines, boundaries and dashed overhead lines must also go before pairing. On one UK set, a section line ran lengthways through the stair, parallel and close to the party wall [sheet; source in `conventions_and_products.md`].

Layer names should be a hint only. The base layer table of India's open-source approval software has **no layer for ordinary walls or windows** ([layer table script](https://raw.githubusercontent.com/egovernments/eGov-dcr-service/master/egov/egov-commons/src/main/resources/db/migration/main/V20190802150716__common_dcr_layername_ddl.sql)) [read], and neither Chennai PDF contained any layer names [sheet]. At least one UK council asks for drawings saved in a single layer ([Dudley guidance](https://www.dudley.gov.uk/resident/planning/planning-services/submitting-a-planning-application-/guidance-on-submitting-documents/)) [read]. Colour survived in the Chennai sheets, so group lines by colour and weight per sheet, then promote or demote whole groups [design].

### Doors need two rules, because many have no arc

General symbol matching is a dead end. On 15,663 real drawings, classic template methods scored only **0.10 to 0.14 mAP** ([FloorPlanCAD paper](https://arxiv.org/pdf/2105.07147)) [read]. Narrow rules tied to walls are the practical choice.

The published door rule looks for an arc of about 90 degrees near a wall, with a radius equal to the opening width ([ISPRS 2018 paper](https://isprs-archives.copernicus.org/articles/XLII-4/591/2018/isprs-archives-XLII-4-591-2018.pdf)) [read]. That rule would miss every door on both Chennai sheets, where doors are a coloured line or gap in the wall plus a tag such as D1 or MD, with **no swing arc** [sheet]. The approval software's rules page also says arcs are unsupported ([rules page](https://digit-discuss.atlassian.net/wiki/spaces/BPA/pages/49709173/Development+Control+Rules+Digit-DCR)) [read], which may explain the habit [design]. Build the tag-and-gap rule first for Indian approval sheets and the arc rule beside it for UK and working drawings [design].

Windows are lines inside a wall band, centred within a quarter of the wall thickness ([CAD digitalization paper](https://arxiv.org/pdf/1710.01802)) [read]. A repeated door or window can be confirmed once and then accepted wherever the same shape recurs [design].

### Triangulation closes what symbols leave open

After symbols are bridged, some passages remain open. Triangulate the free space, then accept an edge as a closing line only if both ends are inward corners and the edge lines up with a wall face at both ends.

| Rule for accepting a closing line | Max width | Rooms matched of 640 | Plans with right room count of 60 |
|---|---|---|---|
| Inward corners only | 1.3 m | 614 | 60 |
| Inward corners only | 2.5 m | 187 | 33 |
| Inward corners and in line with a wall face | 1.3 m | **640** | 60 |
| Inward corners and in line with a wall face | 1.6 m | 639 | 59 |
| Inward corners and in line with a wall face | 2.5 m | 616 | 45 |

*[own test] 60 synthetic plans, no clutter, no door symbols; slowest 0.17 s. Source: `vector_geometry.md`.*

Two lessons carry over. Above about 1.6 m, never close on width alone; ask for two different room names or a dashed beam line. All geometry must also share one precision grid, because without it only 14 of 640 rooms survived [own test]. Shapely 2.1 provides the triangulation ([docs](https://shapely.readthedocs.io/en/stable/reference/shapely.constrained_delaunay_triangles.html)) under a BSD licence ([licence](https://raw.githubusercontent.com/shapely/shapely/main/LICENSE.txt)) [read].

### A small integer program repairs the hard cases

Where a room name has no closed face, or two names share one, solve the plan as a whole. Split it into faces along candidate wall lines, give each face one room label, and pay for borders that lack wall evidence. A 2017 paper shows what global rules add: wall-junction precision rose from **70.7% to 94.7%** and opening precision from 67.9% to 91.9%, for a small loss of recall ([Raster-to-Vector](https://art-programmer.github.io/floorplan-transformation/paper.pdf)) [read]. That work used a commercial solver.

The free HiGHS solver took 0.07 to 0.10 s for 6 rooms and 1.7 to 3.3 s for 20 rooms on a four-core laptop [own test]. The test had right angles, exact positions and a correct name in every room, so **trust the times and not the near-100% accuracy**. Keep faces under about 500, and solve large flat blocks one unit at a time [design]. HiGHS is MIT licensed ([licence](https://raw.githubusercontent.com/ERGO-Code/HiGHS/master/LICENSE.txt)) [read].

No paper was found that uses written room sizes or areas as constraints on vector plans. That makes them a cheap advantage: in the integer program a written area is a simple linear limit [design].

## Stairs and lifts, not outlines, stack the floors

### Typed anchors beat column counts

Columns look like good alignment points but mislead on a regular grid, because a shift of one bay fits almost as well. In 60 trials per case, columns alone on a regular 3.6 m grid gave the right shift **48% of the time, against 100% once a stair and lift were added** [own test]. The runner-up score is the safety signal: accept a shift only if the second-best scores no more than about 0.75 of the best, otherwise ask the user [design].

Published work supports the anchors but not the precision. A 2025 paper aligned floors on lift and stair centroids and linked 40 of 40 vertical connections on a six-storey campus, with a **0.39 m residual error** ([CAD-to-indoor-map paper](https://arxiv.org/html/2507.00552)) [read]. That is too loose for construction drawings, and it found stairs from text or layer tags. Matching grid labels, where present, fix the shift directly. Use outer walls only as a weak check, since upper floors step back and overhang [design].

### The stair ties plan to height

No peer-reviewed stair detector for vector plans was found. One rule-based project reported precision 0.95 and recall 0.87, but on 24 flights in four scanned plans it was also tuned on ([stair detector](https://github.com/Mo-Jamos/Stairway-to-heaven_Gruppe-5)) [read; no licence, do not reuse]. The proposed rule is a run of at least five parallel lines at 220 to 350 mm pitch, plus an UP/DN label, arrow or break line. Without one of those, treat the run as tiling [design].

The storey height then fixes the riser count: height divided by risers must be the same for every step. India's 2016 code sets a 190 mm maximum riser and 250 mm minimum tread for the residential class it lists, with **no more than 12 risers per flight** ([NBC 2016 Part 4](https://nmcnagpur.gov.in/assets/300/2025/03/mediafiles/NBC2016-Part-IV.pdf)) [read]. That gives 2.28 m per flight at most, so a single straight flight serving a normal storey is either misread or non-compliant. Warn, and do not block, because private houses often break the rule [design].

### Heights come from sections, and slabs from Booleans

On both Chennai sheets, storey heights came from the section or elevation, and no door or window schedule was found in the text [sheet]. So read level marks, fit written level against drawn position with outlier rejection, and output one row per storey. Trust heights in this order: written level, dimension chain, scaled section, scaled elevation, schedule for openings, stair estimate, default. Show assumed heights in a different colour [design]. "Typical" floor titles must expand into several storeys, as both sheets require [sheet].

Once floors align, the rest is polygon arithmetic [design]. A slab is the enclosed footprint plus balconies minus voids. An open terrace is the floor below minus this floor. A flat Indian roof is the top slab, a parapet and the stair cabin.

Pitched UK roofs can avoid the usual licence trap, since the most capable straight-skeleton libraries found are GPL or AGPL ([CGAL packages](https://doc.cgal.org/latest/Manual/packages.html), [bpypolyskel licence](https://raw.githubusercontent.com/prochitecture/bpypolyskel/master/LICENSE)) [read]. Mitred insets in Shapely gave the exact volume for a 10 × 6 m hipped roof [own test]. The mesh step that would follow was not run.

### Facades match by openings, with a symmetry trap

Matching window positions and widths between plan and elevation found the right side and direction for **96% of facades with four openings and 100% with six**, but only 79% with two [own test]. A symmetrical facade cannot be told from its mirror image this way, so use the view title or north point. No published method was found that matches a section to its plan by section marks. The notes' sequence-alignment design is untested, so keep it late.

### Overlap scores hide wrong sizes

A 2026 study reached 92.1% overlap for walls and openings, yet only 71.1% of elements had both correct size and position, and **only 62 of 200 plans were fully correct** ([EC3 2026 paper](https://ec-3.org/wp-content/uploads/2026/08/EC32026_212.pdf)) [read]. A model can look right and still be wrong for an architect.

The strongest check is to slice the finished 3D model about 1.0 to 1.2 m above each floor and lay it over the source drawing [design]. Add closed solids, written dimensions, room areas and risers times height. Hold back some dimensions for checking only, because a number used to build the model cannot also prove it. A valid IFC file shows only that the file is well formed.

## Two small models earn a place; the large ones do not

Published networks that label CAD lines directly are strong. VecFormer reaches 88.4 panoptic quality without layer information and 91.1 with it, but trained for 500 epochs on eight A100 GPUs ([VecFormer paper](https://papers.nips.cc/paper_files/paper/2025/file/4791edcba96fbd82a8962b0f790b52c9-Paper-Conference.pdf)) [read]. The benchmark it learned from has annotations under a **non-commercial licence** ([FloorPlanCAD site](https://floorplancad.github.io/)) [read]. Its code is Apache-2.0, but its weights carry the data problem. Use it as a guide to which features matter.

The case for working on lines rather than pixels is strong. On real CAD files, a graph network kept about 75% precision and 76% recall at a strict overlap of 0.95, where an image detector scored **zero** ([ICIP 2021 paper](https://vbn.aau.dk/ws/files/465415988/ICIP_2021_Generalizing_Floor_Plans_using_Graph_Neural_Networks.pdf)) [read]. Positions come from the drawing, so they cannot drift.

**Model A** is a boosted-tree classifier with one row per line. Features include length relative to wall thickness, distance to the nearest parallel, count of parallels at that gap, end connections and colour rank within the sheet. It feeds the wall scores and never moves a line. Training should take minutes on four cores [design]; no benchmark of trees on plan lines was found. A patent lists boosted trees among possible classifiers for plan elements ([US12243342B2](https://patents.google.com/patent/US12243342B2/en)) [summary only]. Have its claims reviewed before launch.

**Model B** is a small U-Net for scans. A 4.03 M-parameter network trained in about 70 minutes on two CPU cores and runs in about 0.35 s per 512-pixel image, with MIT code ([FloorPlanNet](https://github.com/thatguywhodoestecheverysatnight/FloorPlanNet)) [read]. Sizes from scans stay estimates unless a written dimension confirms them.

Synthetic training helps but does not replace real plans. One careful study, not peer reviewed, scored 71.3 wall IoU on real scans from synthetic plans alone, against 82.0 from 4,199 real plans. With a single wall style the synthetic score fell to 34.2. Going from 2,000 to 50,000 sheets changed scores by no more than 1.2 points, while **fine-tuning on only 10, 50 or 200 real plans beat training on those plans alone** ([synthetic walls study](https://github.com/AimadLakSD/synthetic-floorplan-walls)) [read]. Vary wall styles and clutter, and spend effort on real plans instead of volume.

## Clean licences exist for code, but not for Indian drawings

This is a reading of licence pages, not legal advice.

### Data

| Source | Licence | Use | Caution |
|---|---|---|---|
| [Swiss Dwellings v3](https://zenodo.org/records/7788422) [read] | CC BY 4.0 | Main training set: 45,176 apartments, multi-storey, walls to stairs | Real layouts, no original linework; mostly Swiss flats; credit required |
| [Open IFC house models](https://huggingface.co/datasets/ifc-bench/ifc-bench) [read] | Per model; several CC BY 4.0 | Exact multi-storey answers for tests | Some models in the same set are GPL v3; check each |
| [Indian approval test DXFs](https://github.com/egovernments/eGov-dcr-service/tree/master/egov/egov-edcr-extract/src/test/resources) [read] | MIT repository | Indian style tests and fine-tuning; 36 files, about 20 useful | Not opened; some may be real applications, so strip personal details |
| [Floor Plan CIS](https://zenodo.org/records/17871079) [read] | CC BY 4.0 | 500 real images with wall masks, for Model B | Images come from property listings, so the uploader's rights are uncertain |
| [ResPlan](https://raw.githubusercontent.com/m-agour/ResPlan/main/LICENSE) [read] | **Conflict**: CC BY 4.0 there, CC BY-NC-SA 4.0 on [Kaggle](https://www.kaggle.com/datasets/resplan/resplan) | 17,000 South Asian flats | Hold until the authors confirm in writing |
| [CubiCasa5K](https://github.com/CubiCasa/CubiCasa5k/blob/HEAD/LICENSE), [FloorPlanCAD](https://floorplancad.github.io/), [ArchCAD-400K](https://github.com/ArchiAI-LAB/ArchCAD/blob/HEAD/LICENSE) [read] | Non-commercial or academic only | None in a shipped model | Weights trained on them are also a risk |

Free download sites are not a way round this: those found state no licence, and free to download is not free to train on ([example](http://www.dwgnet.com/)) [summary only].

The best route to Indian data is direct. Architects who submit through the open-source approval system already hold files with layers for rooms, stairs, floors and heights [design]. **Fifty to 200 hand-corrected plans, used with the owners' written permission**, are worth more than any other single data step [design]. The permission should cover training, commercial use of the resulting model, no redistribution, removal of names and addresses, and proof of ownership. Keep a manifest of source, licence and date for every file, so a model can be retrained if one is withdrawn.

### Code

| Job | Use | Avoid in a closed product |
|---|---|---|
| Read PDF | [pypdfium2](https://pypi.org/project/pypdfium2/), BSD-3 / Apache-2.0 | [PyMuPDF](https://pymupdf.readthedocs.io/en/latest/about.html), AGPL or paid |
| Read DXF | [ezdxf](https://raw.githubusercontent.com/mozman/ezdxf/master/LICENSE), MIT | |
| 2D geometry | [Shapely](https://raw.githubusercontent.com/shapely/shapely/main/LICENSE.txt), BSD-3 | [Triangle](https://www.cs.cmu.edu/~quake/triangle.html), no commercial use without a licence |
| Optimisation | [HiGHS](https://raw.githubusercontent.com/ERGO-Code/HiGHS/master/LICENSE.txt), MIT; [OR-Tools](https://raw.githubusercontent.com/google/or-tools/stable/LICENSE), Apache-2.0 | [PyMaxflow](https://raw.githubusercontent.com/pmneila/PyMaxflow/master/setup.py), GPL |
| Solids | [Manifold](https://raw.githubusercontent.com/elalish/manifold/master/LICENSE), Apache-2.0; [trimesh](https://pypi.org/project/trimesh/), MIT | [CGAL](https://doc.cgal.org/latest/Manual/packages.html) skeleton and mesh packages, GPL; [PyMeshLab](https://pypi.org/project/pymeshlab/), GPL-3 |
| IFC export and checks | [IfcOpenShell](https://pypi.org/project/ifcopenshell/), LGPL-3.0-or-later, kept as a separate unmodified module | |
| Learning | [LightGBM](https://github.com/microsoft/LightGBM), MIT; [ONNX Runtime](https://github.com/microsoft/onnxruntime), MIT | [Ultralytics YOLO](https://github.com/ultralytics/ultralytics), AGPL-3.0 |

*All licences in this table were [read]. Bundled parts inside the packages were not audited.*

### What is still unknown

Four gaps matter most. The Indian evidence is two approval sheets from one city; no working drawings with schedules, furniture and electrical layers were sampled. The notes name a DXF reader but no offline DWG reader, so that route needs its own licence check. SHX text recognition was not researched. Most numeric limits are starting values that need tuning on real plans.

## Conclusion

The research changes where the difficulty sits. Finding parallel lines is the easy part. The hard parts are deciding which lines on a crowded sheet are not walls, and knowing when the answer is wrong. Existing commercial importers ask users to crop title blocks, supply one floor per image and confirm the scale ([one vendor's import notes](https://www.homestyler.com/forum/view/2092564746527305729?lang=en_US)) [read]. The sections, levels, dimensions and other floors they ask users to remove are the evidence that can fix scale, height and stacking.

The first milestone should therefore be a measurement and not a feature: steps 1 to 4 run on a few dozen real Indian and UK plans, scored by the share of walls and openings with correct size and position. No published figure exists to compare it with. That number will show whether the line classifier or the integer program deserves the next effort, and the corrections made along the way become the training data that nobody currently offers.
