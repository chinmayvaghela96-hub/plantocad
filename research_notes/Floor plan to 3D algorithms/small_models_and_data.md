# Small offline models for floor plan understanding, and data that may legally train them

Checked 24 December 2026. Priority was changed mid-task to **real** floor plans, so the data section comes first after the recommendation and synthetic data is kept short. No dataset, drawing or model file was downloaded; licence pages, repository file lists, source text, dataset cards and papers were read.

How to read the evidence marks:
- **[page]** = the licence or figure was read on the primary page, licence file or API record.
- **[extract]** = seen only in a search result extract of that page (the page itself refused automated reading). Confirm by hand before relying on it.
- None of this is legal advice.

## Which one or two models should be trained, and on what?

### Takeaway
Train (A) a gradient-boosted tree classifier on each vector line, and (B) a small U-Net of about 4 M parameters on rendered or scanned pages. Train on Swiss Dwellings (CC BY 4.0) first, then fine-tune and test on real drawings. The weak point is real **drawings** with clear rights: there are few, so 50 to 200 hand-corrected plans used with the owners' written permission are worth more than any other single step.

### Cited Findings
- A 4.03 M-parameter segmentation network (walls, rooms, doors, windows) was trained in about 70 minutes on a 2-core CPU from 3,000 generated plans. It runs in about 0.35 s per 512 px image on 2 vCPU, and the INT8 file is 4.2 MB. Code is MIT — [FloorPlanNet](https://github.com/thatguywhodoestecheverysatnight/FloorPlanNet) [page]. Its 0.938 mIoU is measured on its own synthetic plans, not on real ones.
- A graph attention network on raw DXF primitives, using only five simple node features (degree, max/min edge angle, max/min edge length), classified door against non-door nodes at 97.3% accuracy. GraphSAGE reached 94.5% and GCN 94.9% — [Simonsen et al., ICIP 2021](https://vbn.aau.dk/ws/files/465415988/ICIP_2021_Generalizing_Floor_Plans_using_Graph_Neural_Networks.pdf) [page]. Doors are 21,874 of 189,850 nodes, so always answering "not door" would already score about 88%.
- Fine-tuning a synthetic-trained wall model on only 10, 50 or 200 real plans beat training on the same real plans alone — [synthetic-floorplan-walls](https://github.com/AimadLakSD/synthetic-floorplan-walls) [page].
- Permissive tooling: LightGBM MIT ([repo](https://github.com/microsoft/LightGBM)), XGBoost Apache-2.0 ([repo](https://github.com/dmlc/xgboost)), scikit-learn BSD-3 ([repo](https://github.com/scikit-learn/scikit-learn)), PyTorch Geometric MIT ([repo](https://github.com/pyg-team/pytorch_geometric)), segmentation_models.pytorch MIT ([repo](https://github.com/qubvel-org/segmentation_models.pytorch)), ONNX Runtime MIT ([repo](https://github.com/microsoft/onnxruntime)) [page, GitHub licence field].
- **AGPL-3.0, avoid in a closed product:** [Ultralytics YOLO](https://github.com/ultralytics/ultralytics) [page, GitHub licence field].

### Inferences
**Model A: boosted trees on line features (primary, for DXF and vector PDF).**
- One row per line, arc or polyline segment. Suggested features: length divided by median wall thickness; angle to the page's main axis; stroke width, colour and dash pattern as *ranks within the sheet*; distance to and overlap with the nearest parallel line; count of parallels at that same gap; end-point degree; whether ends meet an arc of about 90 degrees; hatch density between the pair; nearby text type; closed-loop membership; position inside or outside the building outline.
- Add a second pass in which neighbours' first-pass probabilities become features. This gives most of what a graph network gives, without a GPU.
- Classes: wall face, door leaf or swing, window, stair tread, column, railing, dimension or leader, hatch, furniture, grid line, other.
- Training on a few million rows on 4 cores should take minutes, not hours. This is engineering judgement, not a cited figure. If trees plateau, try a small GAT or GraphSAGE (under 1 M parameters).
- Never use raw layer names as a feature at first. Published models lose heavily when layers are missing (see the vector section). Use layer names to make labels.

**Model B: small U-Net with a MobileNet-class encoder, about 4 M parameters (for scans, and as extra input to A).**
- 512 to 768 px crops, wall about 6 to 12 px thick after scaling, cross-entropy plus Dice loss, exported to ONNX INT8. One night on 4 cores looks feasible given the 70-minute, 2-core result above.
- Feed its class probabilities, sampled along each vector line, into Model A.

**Training mix (real layouts first):**

| Order | Source | Use | Status |
|---|---|---|---|
| 1 | Swiss Dwellings v3 | Bulk training, both models | Clear: CC BY 4.0 |
| 2 | IFC houses (Duplex, FZK-Haus, Munich house, Sixty5, Schependomlaan) | Cut plans at several heights; exact answers; several storeys | Mostly clear, see table |
| 3 | eGov DCR sample DXFs (Indian) | Fine-tuning and testing on Indian drafting style | MIT repository; privacy check needed |
| 4 | Floor Plan CIS | Real scans with hatched walls and clutter, Model B | CC BY 4.0; listing images, moderate provenance risk |
| 5 | ResPlan | South Asian layouts | **Hold** until the authors confirm the licence in writing |
| 6 | HABS drawings, Your Home PDFs | Unlabelled real sheets to label by hand | Public domain / CC BY |
| 7 | Plans used with the owners' written permission | Final fine-tune and the only test set that matters | Needs a signed permission |

- Swiss Dwellings, ResPlan and IFC models give real *buildings* but not original *linework*. The drawing style must still be rendered on top, so vary it widely (see the synthetic section).
- Keep whole buildings, not single floors, on one side of the train/test split.

### Gaps
- No published benchmark of boosted trees on floor plan lines was found. The nearest hit is a patent, [US12243342B2](https://patents.google.com/patent/US12243342B2/en), that lists random forests and gradient-boosted trees among possible classifiers for floor plan elements [extract]. Its claims were not reviewed; have it checked before a commercial launch.
- No published CPU timing on a 4-core laptop was found for any CAD-primitive network.

## Which real house and flat plans may be used to train a commercial model?

### Takeaway
Swiss Dwellings is the only large, real, labelled, multi-storey source with an unambiguous commercial licence. For South Asia there are two leads: 36 Indian plan-approval DXF files in an MIT-licensed government-software repository, and ResPlan (17,000 South Asian flats), whose licence is contradictory between its two official pages.

### Cited Findings

**South Asian sources**

| Source | Exact licence and where stated | Plans | Format | Labels | Several storeys | Size | Extra terms and risks |
|---|---|---|---|---|---|---|---|
| **eGov DCR service** (Indian building-plan approval software) | **MIT**, © 2019 eGovernments Foundation — [LICENSE](https://github.com/egovernments/eGov-dcr-service/blob/master/LICENSE) [page] | 36 DXF, of which 24 exceed 300 KB; at least two pairs have identical sizes and are probably duplicates — [file list](https://github.com/egovernments/eGov-dcr-service/tree/master/egov/egov-edcr-extract/src/test/resources) [page] | **DXF** | **Named layers** per block and floor (below) | Yes by design: names carry block and floor numbers | 44.4 MB for all 36 | Test files. Some file names look like personal names, so they may be real applications: strip title blocks and check |
| **ResPlan** | **Conflict.** [GitHub LICENSE](https://raw.githubusercontent.com/m-agour/ResPlan/main/LICENSE): data CC BY 4.0, code MIT [page]. [Kaggle page](https://www.kaggle.com/datasets/resplan/resplan): **CC BY-NC-SA 4.0** [page, API record] | 17,000 flats | Python pickle of polygons and graphs | Walls, doors, windows, balconies, rooms, stair category (17 classes) | No, single-floor units — [paper](https://arxiv.org/html/2508.14006) [page] | 301 MB (Kaggle record) | Derived from unnamed property-listing sites. Licence covers only "the contributions the authors hold rights in". Takedown policy. No furniture. The repository says coordinates are in metres, but [Archibase](https://archibase.dev/) says they are not, so check scale |
| **FloorPlan (5, 10, 20 Marla plots)** | CC BY 4.0 — [Kaggle](https://www.kaggle.com/datasets/mazharrehan/floorplan) [page, API record] | 308 images | PNG, colour-coded | Colours mark room types and structure; JSON room counts | No, ground floor only | 16.9 MB | Marla is a Pakistani and Indian plot unit; country and origin of the plans are not stated. Stylised, not working drawings |
| **PAHA archive** (Indian architects' drawings) | **CC BY-NC-SA 4.0, not usable** — [item page](https://paha.site/ark:/71826/media_9397) [page] | Total not stated | Scans | None | Not checked | 19 MB for one item | Real 1969 bungalow drawings. Ask the rights holder for a separate commercial licence |
| **PMAY-G model houses, Meghalaya** | **No licence found** — [example PDF](https://megcnrd.gov.in/new_pmay-g_modelhouse/New_PMAY-G_Model-1.pdf) [extract] | At least 6 | PDF | None | Not stated | Not stated | Copyright of the state unless stated otherwise; write and ask |
| **Nepal reconstruction house catalogue, vol. I and II** | **No licence found** — [vol. I](https://reliefweb.int/report/nepal/design-catalogue-reconstruction-earthquake-resistant-houses-volume-i), [vol. II](https://moud.gov.np/content/153/design-catalogue-volume-ii/) [extract] | 17 in vol. II | PDF with plan, elevations, section | None | Not checked | about 13 MB (vol. I) | Good match for style, permission needed |
| ***Modern Ideal Homes for India*, 1939** | Tagged public domain by the uploader — [Internet Archive](https://archive.org/details/in.ernet.dli.2015.135501) [extract] | About 320 pages | Scan | None | Not checked | Not stated | **Tag looks doubtful.** The search result put the author's death at about 1969. Indian copyright lasts 60 years after death, so check first |

Layer names in the eGov DCR source code (the text after each arrow is the pattern the software expects) — [repository](https://github.com/egovernments/eGov-dcr-service) [page]:
- Rooms and wet areas: `BLK_%s_FLR_%s_AC_ROOM`, `..._KITCHEN`, `..._BATH`, `..._WC`
- Stairs: `BLK_%s_FLR_%s_FIRESTAIR_%s_FLIGHT_%s`, `..._LANDING_%s`, plus `OPEN_STAIR`
- Outlines and heights: `BLK_%s_FLR_%s_BLT_UP_AREA`, `BLDG_FOOT_PRINT`, `BLK_%s_FLR_%s_HT_ROOM`, `PLINTH_HEIGHT`, `HT_OF_BLDG`
- Doors: only `BLK_%s_FLR_%s_EXIT_WIDTH_DOOR` was found. No layer for ordinary walls, doors or windows was found in the files searched.
- The same repository ships a layer template, `eDcr_Phase02_layers.dxf` (3.0 MB).
- Meghalaya's approval portal uses the same naming family and is reported to offer sample DXFs — [portal](https://obps.meghalaya.gov.in/edcr/) [extract]. Its page shows a "sample dxf" item, but no licence was found.

**Large, clearly licensed real sources elsewhere**

| Source | Exact licence and where stated | Plans | Format | Labels | Several storeys | Size | Extra terms and risks |
|---|---|---|---|---|---|---|---|
| **Swiss Dwellings v3.0.0** | **CC BY 4.0** — [Zenodo 7788422](https://zenodo.org/records/7788422) [page] | about 3,100 buildings, 45,176 apartments, about 370,000 rooms | CSV, WKT polygons in metres, with elevation and height | Walls, railings, columns, windows, doors, fixtures. Staircases included as public parts | **Yes**, `building_id` and `floor_id` | 932 MB | Credit Archilyse AG. Mostly flats, Swiss |
| **Modified Swiss Dwellings** | CC BY 4.0 on [4TU](https://data.4tu.nl/datasets/e1d89cb5-6872-48fc-be63-aadd687ee6f9) [page, citation file]; **CC BY-SA 4.0** on [Kaggle](https://www.kaggle.com/datasets/caspervanengelenburg/modified-swiss-dwellings) [page] | 5,372 floor plans | Images, graphs, dataframe | As above, but stairs and baths removed ([MSD paper](https://arxiv.org/html/2407.10121v1), extract) | Split by building | 17.4 GB on Kaggle | Prefer the original; it keeps stairs and avoids the licence conflict |
| **Floor Plan CIS** | **CC BY 4.0** — [Zenodo 17871079](https://zenodo.org/records/17871079) [page] | 500 | JPG/PNG | **Wall masks**, openings subtracted | No | 23.2 MB | Images come from property listings, so the uploader's right to license them is uncertain. Has hatched and curved walls, dimensions, furniture |
| **HABS measured drawings** (USA) | Public domain at the Library of Congress — [National Park Service](https://www.nps.gov/subjects/heritagedocumentation/copyright-guidance.htm) [page]; "no known restrictions" on US Government images, copied material may be restricted — [Library of Congress](https://www.loc.gov/pictures/collection/hh/) [extract] | about 55,000 drawing sheets for HABS, HAER and HALS together, not all houses ([extract](https://www.loc.gov/pictures/collection/hh/digitizing.html)) | High-resolution scans | None | **Yes**, normally every floor plus sections | Not found | Hand drafting, imperial units. Best public source of real multi-storey sheet sets |
| **Hong Kong 3D Indoor Map** | Commercial use allowed with credit and an **indemnity to the Government** — [CSDI terms](https://portal.csdi.gov.hk/csdi-webpage/doc/TNC) [page] | 7,124 layouts ([Archibase count](https://archibase.dev/)) | GeoJSON, SHP | Floors, units, points of interest | Yes | Not found | Offices, malls, stations; not houses. Low value here |
| **Your Home, Design For Place** (Australian Government) | CC BY 4.0 — [copyright page](https://www.yourhome.gov.au/copyright) [extract; page refused automated reading] | 5 base designs, several climate versions | PDF technical drawings; no DWG found — [designs](https://yourhome.gov.au/house-designs) [extract] | None | Yes, one design is double-storey | Not found | Real architects' drawings of houses. Check whether the PDFs are vector |
| **MLSTRUCT-FP** (large multi-unit plans) | Code **MIT** — [repo](https://github.com/MLSTRUCT/MLStructFP) [page]. No separate data licence seen | 954 | PNG 6,500 to 9,500 px plus JSON | **Wall polygons**, slabs | Separate floors | Not stated | Access by request form; ask for written commercial permission |
| **RUB** (university buildings, concert hall) | **No licence in the repository** — [repo](https://github.com/Chrps/MapGeneralization) [page] | 74 plans, 81 DXF files | **DXF**, labelled graphs | Door nodes | Yes | about 1.2 to 1.6 MB per file | Real CAD, not houses. Ask the authors |

**Open BIM/IFC models (plans and exact answers can both be derived)**

| Model | Licence and where stated | What it is | Notes |
|---|---|---|---|
| **Duplex Apartment** | CC BY 4.0 — [IFC-Bench card](https://huggingface.co/datasets/ifc-bench/ifc-bench) [page] | Two-storey twin house, architecture and services | Credit buildingSMART International |
| **City house Munich** | CC BY 4.0 — [IFC-Bench card](https://huggingface.co/datasets/ifc-bench/ifc-bench) [page] | Residential house | Upstream source given as "N/A" |
| **Sixty5** | CC BY 4.0 — same card [page] | Real residential complex, 105 apartments, seven disciplines | Large |
| **FZK-Haus, Smiley West** | "KIT unrestricted use" — same card [page]; another audit says CC BY 4.0 — [audit](https://github.com/ara3d/bim-open-toolkit/blob/main/tickets/TKT-144-sample-model-redistribution.md) [page] | House; residential building | Both readings allow commercial use with credit |
| **Schependomlaan** | CC BY 4.0, but an old README says "for scientific and academic purposes" — [audit](https://github.com/ara3d/bim-open-toolkit/blob/main/tickets/TKT-144-sample-model-redistribution.md) [page] | Real 10-apartment building | Conflict; the audit says the owner confirmed CC BY on 2026-10-03 |
| **Esplan, Estonia** | CC BY 4.0 — [sample list](https://github.com/sikkatu/samples_dxf_dwg_ifc) [page] | Apartment building, 11.5 MB | Upstream not checked |
| **BIM Whale BasicHouse** | MIT — [repo](https://github.com/andrewisen/bim-whale-ifc-samples) [page] | Demonstration house, 52.7 MB | Dummy project, not a real building |
| **GNI BIM dataset** | CC BY 4.0 — [Zenodo 19722011](https://zenodo.org/records/19722011) [page] | 224 student models, 726 MB | Not houses in general and not built; 208 are one course exercise |
| `4351`, `ettenheim_gis`, `hitos`, `samuel_macalister_sample_house` | **GPL v3, avoid** — [IFC-Bench card](https://huggingface.co/datasets/ifc-bench/ifc-bench) [page] | Includes one house | Copyleft |

IFC-Bench holds 50 IFC models from 22 projects in total; each model keeps its own licence.

**Checked and rejected for a commercial model**

| Source | Reason |
|---|---|
| **CubiCasa5K** | CC BY-NC 4.0 — [LICENSE](https://github.com/CubiCasa/CubiCasa5k/blob/HEAD/LICENSE) [page]. Weights trained on it are also a risk, for example the "MIT" [floorplan-to-3d-walls](https://huggingface.co/Yytsi/floorplan-to-3d-walls) |
| **FloorPlanCAD** | Annotations CC BY-NC 4.0; authors do not own the drawings — [home page](https://floorplancad.github.io/) [page]. Hugging Face copies labelled [CC BY-SA 4.0](https://huggingface.co/datasets/Voxel51/FloorPlanCAD) contradict this; trust the home page |
| **ArchCAD-400K** | "ACADEMIC USE ONLY. Commercial use is strictly prohibited" — [LICENSE](https://github.com/ArchiAI-LAB/ArchCAD/blob/HEAD/LICENSE) [page]; CC BY-NC 4.0 and gated on [Hugging Face](https://huggingface.co/datasets/jackluoluo/ArchCAD) |
| **RPLAN, LIFULL, 3D-FRONT, Structured3D** | Research or academic only — [Albo list](https://github.com/Albo-research/datasets) [page, secondary source] |
| **Canada CMHC Housing Design Catalogue** (DWG and IFC houses) | Technically ideal, legally closed: licence is "solely for the purpose of planning, design and/or construction" at a site in Canada, and is revocable — [User Guide, section 4](https://assets.cmhc-schl.gc.ca/sites/housing%20catalog/resources/housing-design-catalogue-user-guide-en.pdf?rev=655ae86b-b4a5-4635-8d8f-506e79abd731) [page] |
| **NSW Housing Pattern Book** | Patterns are all rights reserved; DWG only in a paid package — [terms](https://www.planning.nsw.gov.au/sites/default/files/2025-07/nsw-housing-pattern-book-terms-and-conditions.pdf) [extract] |
| **ROBIN** | GPL-3.0 — [repo](https://github.com/gesstalt/ROBIN) [page] |
| **WAFFLE** | Licence text only points to Wikimedia Commons' general licensing page — [repo](https://github.com/TAU-VAILab/WAFFLE) [page]. Each image has its own terms |
| **AI Architectures house plans** (503, DXF) | AI-generated layouts, use limited to "ideas, study and research" — [Kaggle](https://www.kaggle.com/datasets/aiarchitectures/house-plans-dxf-json-csv) [page] |
| **ResBIM** | Synthetic, not real — [repo](https://github.com/RogerLiang0725/ResBIM) [page] |
| **Free DWG download sites** | No licence stated on the ones found, for example [dwgnet.com](http://www.dwgnet.com/) [extract]. Free to download is not free to train on |

**Worth a written request**
- **County of San Diego** standard house plans come with a CAD file per plan at no cost, but no copyright terms were found — [page](https://www.sandiegocounty.gov/content/sdc/pds/bldg/adu_plans.html) [extract].
- **OpenADU** says its CAD and PDF sets are under an "open license" but never names it or the designer — [page](https://openadu.org/plans/free-adu-plans.html) [page].
- **Victoria, Australia, Future Homes** reportedly uses a Creative Commons Attribution licence, but buying a design also binds the buyer to separate terms — [FAQ](https://www.planning.vic.gov.au/__data/assets/pdf_file/0033/691458/Future-Homes-FAQs.pdf) [extract; page refused automated reading].
- **Wikimedia Commons** has about 495 house floor plans in total, each with its own licence, and no India, Pakistan or Sri Lanka subcategory — [category](https://commons.wikimedia.org/wiki/Category:Floor_plans_of_houses) [page]. CC0, public domain and CC BY files are usable one by one.

### Inferences
- **ResPlan should not enter a shipped model yet.** One official page grants commercial use and the other forbids it, and the layouts came from listing sites that are not named. Ask the authors to correct the Kaggle licence and save their reply. Without that, use it only for private experiments that are not shipped.
- **The eGov DXFs are the best match to Indian drafting style, but there are only about 20 useful ones.** Use them for testing and fine-tuning. Their layers label rooms, stairs, built-up area and heights; walls, doors and windows probably need hand labels.
- **Indian approval drawings suggest a data route.** Any architect who submits plans in this system already has files with layers for rooms, stairs, floors and heights. Collecting such files with written permission gives real, multi-storey, part-labelled Indian data that nobody else has.
- **A practical permission text** should cover: use for training, commercial use of the resulting model, no redistribution of the drawing, removal of names and addresses, and confirmation that the person giving permission owns the drawing.
- CC BY material needs credit. Keep a `DATA_CREDITS` file listing source, author, licence, link and changes, and ship it with the product.
- Keep a manifest with one line per training file (source, licence, date checked, copy of the licence). A model can then be retrained cleanly if one source is withdrawn.

### Gaps
- No openly licensed set of real Indian bungalow or villa drawings with labelled walls, doors and windows was found. It probably does not exist in public.
- No Indian government house-plan collection with a stated open-data licence was found. India's open-data licence covers datasets published under it, and none of the plan PDFs found carried it.
- The eGov DXFs were not opened, so their real content, units and drawing quality are unknown.
- Pages not readable automatically: Your Home, Library of Congress, Victoria Future Homes. Open them by hand.
- Pakistan, Bangladesh and Sri Lanka: nothing usable was found.

## Which architectures classify vector primitives directly, and at what cost?

### Takeaway
Accuracy on the main benchmark has reached 88 to 91 PQ, but those networks have 30 M or more parameters, were trained on eight A100 GPUs and learned from non-commercial data. They are design references, not something to train on a laptop.

### Cited Findings
PQ (panoptic quality) on FloorPlanCAD:

| Method | PQ without layer info | PQ with layer info | Parameters | Reported time | Code licence |
|---|---|---|---|---|---|
| PanCADNet | 59.5 | – | >42 M | >1.2 s | – |
| CADTransformer (2022) | 68.9 | – | >65 M | >1.2 s | [MIT](https://github.com/VITA-Group/CADTransformer) |
| GAT-CADNet (2022) | 73.7 | – | not reported | not reported | – |
| SymPoint (2024) | 83.3 | – | 35 M | 66 ms | [not a recognised licence](https://github.com/nicehuster/SymPoint) |
| SymPoint-V2 | 83.2 | 90.1 | not reported | 95 ms | – |
| CADSpotting | – | 88.9 | not reported | not reported | – |
| DPSS (2025) | 86.2 | 89.5 | not reported | 121 ms | [academic only](https://github.com/ArchiAI-LAB/ArchCAD) |
| **VecFormer (NeurIPS 2025)** | **88.4** | **91.1** | not reported | not reported | [Apache-2.0](https://github.com/WesKwong/VecFormer) |

- PQ values — [VecFormer paper, table 1a](https://papers.nips.cc/paper_files/paper/2025/file/4791edcba96fbd82a8962b0f790b52c9-Paper-Conference.pdf) [page]. Parameters and times for PanCADNet, CADTransformer and SymPoint — [SymPoint, table 3](https://arxiv.org/html/2401.10556v1) [page]. SymPoint-V2 and DPSS times — [ArchCAD paper, table 7](https://arxiv.org/html/2503.22346) [page], which times CADTransformer at 159 ms, not over 1.2 s, so times are not comparable across papers.
- PanCADNet is 59.5 in the VecFormer paper but 55.3 in the SymPoint paper.
- VecFormer describes each line by its centre, length and direction. Line-level F1 is 93.8, against 86.8 for SymPoint and 85.0 for GAT-CADNet. It was trained for 500 epochs on 8 A100 GPUs — [paper](https://papers.nips.cc/paper_files/paper/2025/file/4791edcba96fbd82a8962b0f790b52c9-Paper-Conference.pdf) [page].
- **Losing layer information hurts most on walls and similar "stuff" classes:** SymPoint-V2 falls by 31.5 points and DPSS by 15 — same paper [page].
- Better geometry features cut training a lot: PolarSym reached 87.15 PQ in 50 epochs, against 85.42 for its re-run SymPoint-V2 baseline — [PolarSym](https://arxiv.org/pdf/2608.11793) [page].
- On harder, mostly non-residential drawings scores drop: DPSS 70.6, SymPoint-V2 60.5 PQ on ArchCAD-400K — [ArchCAD paper](https://arxiv.org/html/2503.22346) [page].
- Graph network against detector on real CAD, boxes with IoU over 0.5: graph attention 96.7% precision and 97.6% recall, Faster R-CNN 84.2% and 65.6%. At a strict IoU over 0.95 the graph method keeps 75.2% and 75.9%, and the detector scores 0 — [Simonsen et al.](https://vbn.aau.dk/ws/files/465415988/ICIP_2021_Generalizing_Floor_Plans_using_Graph_Neural_Networks.pdf) [page].

### Inferences
- The strict-IoU result is the strongest argument for working on vectors: position comes from the drawing, so it cannot drift.
- Features worth copying into Model A: line length, centre and direction (VecFormer), relative distance and direction to neighbours (PolarSym), and treating layer as optional.
- VecFormer's code is reusable under Apache-2.0, but any weights trained on FloorPlanCAD carry the non-commercial problem.

### Gaps
- None of these papers reports CPU time or a small version of the model. GPU type for the timings is mostly not stated.

## Which small raster models work, and what do they add?

### Takeaway
A network of about 4 M parameters is enough to train and run on a CPU. Bigger encoders bring a few points. Stairs are the least covered class.

### Cited Findings

| Model | Size | Result | Speed | Rights |
|---|---|---|---|---|
| FloorPlanNet browser model | 4.03 M, 4.2 MB INT8 | Synthetic test only: wall 0.969, door 0.851, window 0.880 IoU | 0.35 s per 512 px on 2 vCPU | Code MIT, weights licence not stated — [repo](https://github.com/thatguywhodoestecheverysatnight/FloorPlanNet) [page] |
| Residual U-Net, walls | 28.9 M | Real scans: 71.3 wall IoU on CubiCasa5K when trained on synthetic only, 82.0 when trained on 4,199 real plans | Runs on CPU, no time given; trained 8 h on a T4 GPU | Apache-2.0, weights included — [repo](https://github.com/AimadLakSD/synthetic-floorplan-walls) [page] |
| D-FINE-M detector: wall, door, window, railing | 19.9 M, 80 MB | Swiss Dwellings AP@0.5: wall 0.813, door 0.928, window 0.987, railing 0.831 | "A few seconds on CPU" for a 2048 px page | Apache-2.0; data CC BY 4.0 plus Korean AI-Hub terms — [model card](https://huggingface.co/digitalpresso/floorplan-dfine-str) [page] |
| MitUNet (mit_b4), walls on Floor Plan CIS | not reported | 87.91 mIoU, against 87.25 for UNet++ with ResNet-50 | not reported | Code MIT — [paper](https://arxiv.org/pdf/2512.02413), [repo](https://github.com/aliasstudio/mitunet) [page] |
| U-Net with MobileNetV2 | not reported | Card lists 0.72 mIoU, wall 0.85 on CubiCasa5K | not reported | Data is non-commercial — [Kaggle card](https://www.kaggle.com/datasets/davidofearth/cubicasa5k) [extract, unverified] |

### Inferences
- The D-FINE model is a ready-made comparison, and possibly a stopgap: it is Apache-2.0 and was trained partly on Swiss Dwellings. Read the AI-Hub terms before shipping it. Its card says the plans it learned from differ from hatched or CAD-coloured sheets.
- Doors and windows are small, so page scale matters more than network size. That model's card asks for doors about 60 to 70 px long.
- Pretrained encoders usually start from ImageNet weights, which have their own debated terms. FloorPlanNet and the residual U-Net show that training from scratch is possible.

### Gaps
- No paper was found that reports accuracy, parameters and laptop CPU time together for a MobileNet U-Net on real plans.
- No reliable small-model score for stairs was found.

## How well does synthetic training transfer to real plans?

### Takeaway
It gives a useful start but does not replace real plans. Varied wall styles and lookalike clutter matter most; more sheets and scan noise matter little.

### Cited Findings
All from one careful but non-peer-reviewed study, [synthetic-floorplan-walls](https://github.com/AimadLakSD/synthetic-floorplan-walls) [page]; wall IoU:

| Training | CubiCasa5K | WAFFLE | Floor Plan CIS | MLSTRUCT-FP |
|---|---|---|---|---|
| Synthetic only | 71.3 | 68.0 | 70.2 | 46.2 |
| 4,199 real plans | 82.0 | 57.9 | 70.9 | 51.8 |
| Synthetic, one wall style | 34.2 | 66.2 | 50.1 | **2.4** |
| Synthetic, no lookalike clutter | 50.0 | 61.2 | 51.5 | 28.7 |
| Synthetic, no scan damage | 70.3 | 68.8 | 66.8 | 47.1 |

- 2,000, 10,000 and 50,000 sheets score within 1.2 points of each other. On CubiCasa5K, 50,000 synthetic sheets were worth only about 19 real plans.

### Inferences
- When rendering Swiss Dwellings or IFC plans, vary: solid, hollow, hatched and dashed walls; line weights; door and window symbols; tile and stair hatches; dimension styles; furniture; grid bubbles; text over walls. A few thousand sheets are enough.

### Gaps
- No study of synthetic transfer for *vector* line classification, or for Indian drafting style, was found.

## How are learned guesses combined with exact geometry so measurements stay exact?

### Takeaway
Let the model choose labels only. Every coordinate must come from the original lines, and every scale from written dimensions.

### Cited Findings
- Vector methods label existing primitives instead of predicting coordinates. VecFormer adds a fusion step that cleans conflicts between line labels and symbol groups, worth 1.9 PQ — [paper](https://papers.nips.cc/paper_files/paper/2025/file/4791edcba96fbd82a8962b0f790b52c9-Paper-Conference.pdf) [page].
- Raster methods recover vectors afterwards. FloorPlanNet thins the mask to a graph, simplifies it, snaps it to axes, merges across gaps, attaches openings to the nearest wall, and scales every tolerance by the median wall thickness — [repo](https://github.com/thatguywhodoestecheverysatnight/FloorPlanNet) [page].
- One raster-to-vector pipeline projects door and window segments onto the nearest wall line of the same direction — [Automatic Reconstruction of Semantic 3D Models from 2D Floor Plans](https://arxiv.org/pdf/2306.01642) [extract].

### Inferences
Suggested order of work:
1. Read lines, arcs and text exactly, as 64-bit numbers.
2. Classify each line (Model A, helped by Model B).
3. Pair wall faces by geometry: parallel, overlapping, at a gap that repeats across the sheet. Thickness is the measured gap, never a predicted one.
4. Choose the best consistent set of walls and openings with a small optimisation: model probability is the score, and geometry gives hard rules (an opening must lie in a wall, rooms must close, stairs must connect floors).
5. Check against written dimensions. Fit one scale per view and flag any dimension that disagrees; do not move lines to fit it.
6. Report confidence for each element and send low-confidence ones to the user. Their corrections become new training rows, if they agree.
7. For scans, call sizes estimates unless a written dimension confirms them.

### Gaps
- No paper was found that measures final dimensional error in millimetres for such a hybrid.
