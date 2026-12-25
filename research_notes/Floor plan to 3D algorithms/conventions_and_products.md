# Drawing conventions (India, UK) and existing floor-plan-to-3D products

Checked 24 December 2026. How to read the evidence tags:
- **[read]** = I opened the page, file or source code.
- **[snippet]** = I saw only a search extract; the page was blocked, truncated or not opened. Treat as weaker.
- **[sheet]** = I opened a real public drawing and looked at it or measured it. It shows that a convention occurs, not how common it is. Only four sheets/sets were examined (two Indian, two UK).

## Checklist: what an automatic reader must handle

### Takeaway
The hard part is not finding parallel lines. It is (1) splitting one sheet into many views with different scales, (2) deciding which lines are walls when section marks, boundaries, dimensions and overhead dashed items look similar, and (3) getting heights, which are mostly not on the plan. Sources for each item are in the sections below; this list is a synthesis.

### Cited Findings
**Sheet level**
- [ ] Split the sheet into views and read each title. One approved Indian A0 sheet held site plan, stilt plan, five floor plans, terrace plan, elevation, section, key plan, four boxed details and area tables — [CMDA approved plan, sheet 1](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-C-0201-2024/ApprovedPlan.pdf) [sheet]
- [ ] Keep a scale per view, not per sheet. A UK A1 sheet states "1:1250, 1:500, 1:100 and 1:50 @ A1" in one title block — [Gloucester loft application](https://www.gloucester.gov.uk/media/wuijair1/31-harleys-field-2200048ful.pdf) [sheet]
- [ ] Skip NTS views even when the title block says 1:100. Sheet 2 has "SCALE 1:100" plus a key plan marked N.T.S and a gate detail marked "NOT TO SCALE" — [CMDA approved plan, sheet 2](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-S-0887-2023/ApprovedPlan.pdf) [sheet]
- [ ] Expand "typical" floors. Titles read "TYPICAL - 2& 3 FLOOR PLAN" and "TYPICAL - 1& 2 FLOOR PLAN": one drawing, two storeys — [sheet 1](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-C-0201-2024/ApprovedPlan.pdf), [sheet 2](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-S-0887-2023/ApprovedPlan.pdf) [sheet]
- [ ] Separate "as existing" from "as proposed"; councils advise placing them side by side at the same scale — [West of England drawing standards, Jan 2023](https://www.bathnes.gov.uk/sites/default/files/Best%20Practice%20Guide%20-%20Drawing%20Standards%20-%2018%20January%202023.pdf) [read]

**Plan level**
- [ ] Walls as paired lines of 230/115 mm (brick) or 200/150/100 mm (AAC block), with or without hatch or fill
- [ ] Columns as solid fills that interrupt the wall lines
- [ ] Doors with a swing arc, and doors with **no arc**: only a line in the wall plus a tag
- [ ] Openings tagged D, MD, LD, W, KW, FW, V, O, with size held in a schedule that may be missing
- [ ] Stairs: tread lines, UP/DN arrow, flights around a lift well, winders
- [ ] Lift well, OTS/duct, stair head room (mumty), lift machine room, overhead tank
- [ ] Balcony, open terrace, "low terrace @ 1st floor lvl" (void at this level, roof of a lower one)
- [ ] Chajja/sunshade outlines outside the wall: thin overhangs, not walls
- [ ] Dashed lines: work out what each means before use
- [ ] Section lines, grid lines, boundary lines and dimension lines must be removed before wall pairing
- [ ] Room text such as "3.05x7.89" is a label, not proof of a rectangle

### Inferences
- The best cross-check inside one sheet is redundancy: written dimension vs drawn length, room size label vs room polygon, storey height in section vs floor count, area table vs polygon area.
- Items marked without a link above are supported in the sections below.

### Gaps
- No source gives how often each convention occurs. A labelled sample of real drawings would be needed.

## Indian residential working and submission drawings

### Takeaway
Real approved sheets are crowded, colour-coded vector PDFs in metres to two decimals. The open-source approval system prescribes layers for *areas and measurements* (built-up area, stair flights, chajja, lift, parking) but its base layer table has **no wall layer and no window layer**, so approval layers alone will not give a 3D model. Layer names do not reliably survive into the approved PDF.

### Cited Findings
**Walls**
- 230 mm load-bearing/external, 115 mm partitions, 75 mm for some bathroom/store partitions; AAC equivalents 200, 150 and 100 mm; figures are measured without plaster — [Infralens, undated trade reference](https://infralens.in/thumbrules/brick-wall-thickness-types) [read]. Not an official source.
- Measured on sheet 1: outer wall about 0.22 m and inner about 0.11 m at 1:100, which fits 230/115 mm. Overall 9.08 m width measured 1:100 to within about 0.1%. Pixel measurement, so wall values are ±0.02 m — [CMDA sheet 1](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-C-0201-2024/ApprovedPlan.pdf) [sheet]
- On that sheet walls are unfilled double lines, purple outside and lighter violet inside; columns are solid blue; balcony and open-terrace parapets are orange double lines — [same sheet](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-C-0201-2024/ApprovedPlan.pdf) [sheet]
- IS 962:1989 says dimensions on wall-bearing buildings relate to rough unfinished wall faces, and on framed buildings to column centres — [IS 962:1989, cl. 10.2.4-10.2.5](https://law.resource.org/pub/in/bis/S03/is.962.1989.pdf) [read, poor scan]

**Doors and windows**
- On both CMDA sheets doors are drawn as a coloured line/gap in the wall with a tag and **no swing arc**; windows are parallel lines in the wall with a tag — [sheet 1](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-C-0201-2024/ApprovedPlan.pdf), [sheet 2](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-S-0887-2023/ApprovedPlan.pdf) [sheet]
- Tags seen: D1, D2, MD, LD (at the lift), W1-W4, FW, KW/KW1, V, V1, V2, O. No door/window schedule was found in the text of either sheet, so sill and lintel heights were not available from the plan — [same two sheets](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-S-0887-2023/ApprovedPlan.pdf) [sheet]
- Working drawings key each opening mark to a schedule with width, height, sill and lintel level — [Studio Matrx, 2026](https://www.studiomatrx.org/students/architectural-detailing/doors-and-windows) [snippet]
- Typical sill heights quoted for homes: 2-2.5 ft living/bed, 3.5-4 ft kitchen, 5 ft bathroom — [Houseyog](https://www.houseyog.com/blog/standard-door-window-sizes-india-schedule/) [snippet]. Rule of thumb, not code.
- IS 962 shows windows defined in elevation and doors/sliding windows on plan; the apex of crossing lines marks the hinged side — [IS 962:1989, cl. 11.3](https://law.resource.org/pub/in/bis/S03/is.962.1989.pdf) [read]

**Stairs, lift, stilt, balcony, terrace, chajja**
- Sheet 1 has a stair wrapping round a lift well, tread lines and UP/DN arrows, with handrail notes printed over the treads — [sheet 1](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-C-0201-2024/ApprovedPlan.pdf) [sheet]
- Stilt floor is a separate plan with columns, car bays (dashed diagonals), driveway and sumps, and almost no walls — [both CMDA sheets](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-S-0887-2023/ApprovedPlan.pdf) [sheet]
- Sheet 2 labels "Sunshade" 18 times: thin outlines outside the walls around windows — [sheet 2](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-S-0887-2023/ApprovedPlan.pdf) [sheet]
- Terrace plans carry a square grid for solar panels that looks like paving or walls — [both sheets](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-C-0201-2024/ApprovedPlan.pdf) [sheet]
- Heights come from section/elevation: 3.05 m storeys with 0.13 m slab on sheet 1; 3.60 m storeys, 1.20 m parapet on sheet 2 — [sheet 1](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-C-0201-2024/ApprovedPlan.pdf), [sheet 2](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-S-0887-2023/ApprovedPlan.pdf) [sheet]

**Dimensions and labels**
- Metres, two decimals, no unit. Values are often feet in disguise: 3.05 = 10 ft, 2.13 = 7 ft, 1.22 = 4 ft. Sheet 2 also contains literal feet-inch text (4'0") and mm sizes (600x600mm, 300X300mm) — [sheets 1](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-C-0201-2024/ApprovedPlan.pdf) and [2](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-S-0887-2023/ApprovedPlan.pdf) [sheet]
- Room labels give name + size. For L-shaped rooms the size does not match one rectangle: "LIV./DIN. 5.60x10.55" sits in a clearly non-rectangular space — [sheet 1](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-C-0201-2024/ApprovedPlan.pdf) [sheet]
- Spelling varies inside one sheet: BEDROOM, BED ROOM, Bed Room; TOILET, Toilet; LIV./DIN. — [sheet 1](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-C-0201-2024/ApprovedPlan.pdf) [sheet]
- Site plans can carry two competing values for one side, "as on site" and "as per" record — [sheet 1](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-C-0201-2024/ApprovedPlan.pdf) [sheet]
- IS 962: millimetres normally, unit omitted if a note states it; dimension ends are short 45° strokes (open 90° arrowheads for running dimensions); figures read from the bottom or right — [IS 962:1989, cl. 10.2](https://law.resource.org/pub/in/bis/S03/is.962.1989.pdf) [read]. The CMDA sheets use metres and arrowheads instead [sheet].

**National code**
- Building plans, elevations and sections at 1:100; site plan at least 1:500 up to one hectare; plans must show covered area, framing member sizes, room sizes, stairs, ramps, lift wells and use of each part — [NBC 2005 Part 2, cl. 12.2.3, 12.2.5](https://law.resource.org/pub/in/bis/S03/is.sp.7.1.2005.pdf) [read]
- Colouring table: work to be demolished = yellow hatched; proposed work = red; drainage = red dotted; water supply = thin black dotted; plot line = thick black; existing work = black outline on white plans — [NBC 2005 Part 2, Table 2](https://law.resource.org/pub/in/bis/S03/is.sp.7.1.2005.pdf) [read; table text is scrambled by OCR, check the image before coding]
- These are from the 2005 edition. NBC 2016 is current, and a draft revision was out for comment to 26 April 2025 — [BIS](https://bis.gov.in/others/national-building-code/) [snippet]. I did not read the 2016 text.
- Local rules differ on colour: one authority shows existing work green, another yellow — [NOIDA regulations](https://future.indiankanoon.org/doc/152495704/), [Kolkata rules](https://future.indiankanoon.org/doc/124768828/) [snippet; link-to-authority mapping not confirmed]

**Approval systems: DIGIT eDCR (open source; Assam's drawing procedure follows its template layers, [snippet](https://eservices.assam.gov.in/resources/homePage/18/obps/SOP-CAD_Drawings.pdf))**
- Naming is `BLK_<n>_FLR_<n>_<ITEM>`, or `BLK_<n>_<ITEM>`, or no prefix at plan level — [DIGIT-DCR rules page](https://digit-discuss.atlassian.net/wiki/spaces/BPA/pages/49709173/Development+Control+Rules+Digit-DCR) [read, partial]
- Layers from the published database script — [eGov-dcr-service layer table, 2 Aug 2019](https://raw.githubusercontent.com/egovernments/eGov-dcr-service/master/egov/egov-commons/src/main/resources/db/migration/main/V20190802150716__common_dcr_layername_ddl.sql) [read]:

| Item | Layer |
|---|---|
| Built-up area / deduction | `BLK_%s_FLR_%s_BLT_UP_AREA`, `..._BLT_UP_AREA_DEDUCT` |
| Existing deduction | `BLK_%s_FLR_%s_BLT_UP_AREA_DEDUCT_EXISTING` |
| Regular room, AC room, kitchen | `..._REGULAR_ROOM`, `..._AC_ROOM`, `..._KITCHEN` |
| Bath, WC, combined | `..._BATH`, `..._WC`, `..._WC_BATH` |
| Stair / flight / landing | `..._STAIR_%s`, `..._STAIR_%s_FLIGHT_%s`, `..._STAIR_%s_LANDING_%s` |
| Fire, spiral stair | `..._FIRESTAIR_%s`, `..._SPIRAL_FIRE_STAIR_%s` |
| Lift | `..._LIFT_%s` |
| Chajja | `..._CHAJJA` |
| Balcony (projected) | `BLK_%s_PROJECTED_BALCONY` |
| Stair cover (mumty), parapet, roof tank | `BLK_%s_MUMTY_HT`, `BLK_%s_PARAPET_HT`, `BLK_%s_ROOF_WATER_TANK_HT` |
| Stilt, parking | `STILT`, `COVERED_PARKING`, `OPEN_PARKING`, `PARKING_SLOT` |
| Plot, footprint, setbacks | `PLOT_BOUNDARY`, `BLDG_FOOT_PRINT`, `FRONT_SETBACK`, `REAR_SETBACK`, `SIDE_SETBACK1/2` |
| Door (exit width only) | `BLK_%s_FLR_%s_EXIT_WIDTH_DOOR` |

- That base table has no layer for ordinary walls or windows — [same script](https://raw.githubusercontent.com/egovernments/eGov-dcr-service/master/egov/egov-commons/src/main/resources/db/migration/main/V20190802150716__common_dcr_layername_ddl.sql) [read]. Later scripts add others, e.g. compound wall and ventilation; I did not read every later script.
- Later rename: rooms are numbered, `BLK_%s_FLR_%s_REGULAR_ROOM_%s` — [Aug 2020 script](https://raw.githubusercontent.com/egovernments/eGov-dcr-service/master/egov/egov-commons/src/main/resources/db/migration/main/V20200809133315__commons_dcr_room_ventilation_layerrename.sql) [read]
- Colour carries meaning, as AutoCAD index numbers: occupancy residential 25, apartment/flat 2, special residential 3, professional office 24, hostel 19 — [Mar 2019 script](https://raw.githubusercontent.com/egovernments/eGov-dcr-service/master/egov/egov-commons/src/main/resources/db/migration/main/V20190317143155__common_occupancies_update_colorcode_dml.sql) [read]. Conflict: the [rules page](https://digit-discuss.atlassian.net/wiki/spaces/BPA/pages/49709173/Development+Control+Rules+Digit-DCR) says residential 1, and in another place 2. Treat colours as per-state settings.
- Stair rules in code: flight length dimension colour 1, width colour 2; number of rises = count of LINE entities on the flight layer; outlines are closed polylines; floor height is text `FLR_HT_M=` on the stair layer — [GeneralStairExtract.java](https://raw.githubusercontent.com/egovernments/eGov-dcr-service/master/egov/egov-edcr-extract/src/main/java/org/egov/edcr/feature/GeneralStairExtract.java) [read]
- Feet and inches are supported as a drawing preference; metres are the default path. In strict mode it compares the dimension text with the drawn dimension line and raises an error that the dimension "is edited" — [Util.java](https://raw.githubusercontent.com/egovernments/eGov-dcr-service/master/egov/egov-edcr-extract/src/main/java/org/egov/edcr/utility/Util.java) [read]. Good precedent for a text-vs-geometry check.
- Lines, dimensions, polylines and circles are supported; arcs are not — [rules page](https://digit-discuss.atlassian.net/wiki/spaces/BPA/pages/49709173/Development+Control+Rules+Digit-DCR) [read]

**Approval systems: AutoDCR / PreDCR (commercial)**
- Different names, with a leading underscore: `_Plot`, `_MainRoad`, `_InternalRoad`, `_PropWork`, `_Bldg`, `_Floor`, `_CarpetArea`, `_ArchProj` (chajja, canopy, porch, loft, flower bed), `_Exwork` — [layer table copy](https://www.scribd.com/document/711388520/Layer-Table-Copy) [snippet, third-party upload]
- Rooms go as polygons inside carpet area with doors and windows overlapping them; balcony and terrace are closed polylines with text inside on the same layer; room names must not be abbreviated — [layer table copy](https://www.scribd.com/document/711388520/Layer-Table-Copy), [PreDCR manual](https://www.scribd.com/document/426332462/PreDCR-HelpManual-AreaTable) [snippet]
- Only LWPOLYLINE, TEXT and MTEXT count as building items — [PreDCR manual](https://www.scribd.com/document/631694993/PreDCR-HelpManual-pdf) [snippet]
- Punjab's Smart DCR uses `FLOOR01`, `FLOOR-BF1`; other layers are ignored — [Punjab manual](https://www.scribd.com/document/432988048/PUNJAB-USERMANUAL-1-1-pdf) [snippet]

### Inferences
- Support at least three layer dialects as optional hints: `BLK_n_FLR_n_*`, `_Name`, and `FLOORnn`. Never require them: both CMDA PDFs contained no PDF layer names when I inspected them (0 optional-content groups).
- Colour grouping still helps in those PDFs, because walls, columns, dimensions and stairs keep distinct colours. Learn the grouping per sheet rather than fixing a palette.
- The arc-free door is the biggest India-specific trap for a detector trained on door swings. Use the tag plus the change of line colour or gap in the wall.
- Snapping to feet-derived sizes (0.305 m multiples) can help repair rounded labels, but should stay a tie-breaker.

### Gaps
- Full official AutoDCR/PreDCR layer and colour tables: manual links returned 404 or only a preview. Need a copy from an authority or a practising architect.
- Assam, West Bengal and UP portals timed out or returned errors.
- Working drawings (with centre lines, schedules, furniture, electrical) were not sampled; both Indian samples are approval sheets from one city.
- How dual metre/feet dimension strings are usually laid out: seen only in passing; no solid source.

## UK planning drawings

### Takeaway
UK sheets are cleaner but rely on dashed overhead lines, mixed scales and missing neighbours. Councils demand true scale, a scale bar and paper size, so UK sheets usually give a good scale source.

### Cited Findings
- Floor plans and elevations 1:50 or 1:100; site layout 1:200 or 1:500; location plan 1:1000, 1:1250 or 1:2500; roof plans 1:50 or 1:100 with ridges, valleys, dormers, rooflights, chimneys — [West of England standards, Jan 2023](https://www.bathnes.gov.uk/sites/default/files/Best%20Practice%20Guide%20-%20Drawing%20Standards%20-%2018%20January%202023.pdf) [read]
- "Not to scale"/"Do not scale" disclaimers are refused, except on perspectives; a scale bar and/or measured dimensions are expected; each floor and room use must be labelled; anything to be demolished identified — [same guide](https://www.bathnes.gov.uk/sites/default/files/Best%20Practice%20Guide%20-%20Drawing%20Standards%20-%2018%20January%202023.pdf) [read]
- Site edged red, other owned land edged blue — [same guide](https://www.bathnes.gov.uk/sites/default/files/Best%20Practice%20Guide%20-%20Drawing%20Standards%20-%2018%20January%202023.pdf) [read]
- Existing and proposed can be separate drawings, **or new work may simply be shaded** on one plan; door and window positions must match between plans and elevations — [North Northamptonshire](https://www.northnorthants.gov.uk/planning-and-building-control/make-planning-application/plan-and-drawing-requirements) [read]
- A scale bar and at least one key dimension in each direction; paper size stated, e.g. 1:50 @ A3; drawings saved in a single layer — [Dudley](https://www.dudley.gov.uk/resident/planning/planning-services/submitting-a-planning-application-/guidance-on-submitting-documents/) [read]. So layer names may be stripped by rule.
- Not every council requires a bar; Maidstone calls it optional — [Maidstone](https://maidstone.gov.uk/home/primary-services/planning-and-building/planning/planning-application-guide) [snippet]

**What real sheets show**
- Terraced house, A1: external and party walls thin double lines with light diagonal hatch; internal partitions unhatched; door swings as quarter arcs; stairs with UP/DOWN arrows — [Gloucester set](https://www.gloucester.gov.uk/media/wuijair1/31-harleys-field-2200048ful.pdf) [sheet]
- On that set, long red lines run along both side walls through plans and elevations, and a red bracketed section line runs *lengthways through the stair*, parallel to the party wall and close to it. Both could be paired with wall lines by mistake — [Gloucester set](https://www.gloucester.gov.uk/media/wuijair1/31-harleys-field-2200048ful.pdf) [sheet; the red side lines are unlabelled, boundary/party line is my reading]
- Its "as existing loft" plan is mostly dashed pairs: the roof trusses, not walls — [Gloucester set](https://www.gloucester.gov.uk/media/wuijair1/31-harleys-field-2200048ful.pdf) [sheet]
- One elevation is not drawn, only noted "opposite elevation identical but handed" — [Gloucester set](https://www.gloucester.gov.uk/media/wuijair1/31-harleys-field-2200048ful.pdf) [sheet]
- Loft plan, A3 1:100: neighbours appear only as roof-tile hatching with "house not surveyed"; dashed boxes with crosses mark rooflights and skylights *above*; coloured dashed lines mark 1.5 m, 1.8 m and 2.0 m headroom; a 1.0 m dwarf wall closes the eaves; bifold doors drawn as zigzags; only one overall dimension (3961) — [Camden loft plan, Feb 2022](https://camdocs.camden.gov.uk/CMWebDrawer/Record/9563376/file/document) [sheet]
- The same Camden PDF did keep usable layer names, including `WALL-EX`, `DOORS`, `WINDOW`, `Hatch`, `Boundary` — [Camden loft plan](https://camdocs.camden.gov.uk/CMWebDrawer/Record/9563376/file/document) [sheet]
- Dashed lines are not one thing: on another council's plan they mark fire-resisting structure round the stair — [Ribble Valley plan](https://webportal.ribblevalley.gov.uk/planx_downloads/26_0162_Proposed_Plans.pdf) [snippet]
- Older files are scans: a 2014 Camden record is a 1-bit fax-compressed page image — [Camden record](https://camdocs.camden.gov.uk/CMWebDrawer/Record/3324313/file/document) [read, file structure]
- BS EN ISO 7519:2024 is the current UK edition for general arrangement drawings; ISO 7519:2025 (3rd edition) followed — [BSI](https://knowledge.bsigroup.com/products/technical-product-documentation-tpd-construction-documentation-general-principles-of-presentation-for-general-arrangement-and-assembly-drawings-1), [ISO preview](https://webstore.ansi.org/preview-pages/ISO/preview_ISO+7519-2025.pdf) [snippet; content is paywalled]

### Inferences
- Headroom lines are valuable: three lines at known heights fix the roof slope without a section.
- For terraces and semis, treat a side wall with no neighbour geometry as a shared wall, and do not build windows or eaves on it.
- Dashed geometry should be a separate class (overhead / hidden / roof / headroom / fire / section), resolved by nearby text, never sent to the wall finder by default.

### Gaps
- Bay windows: no source or sample found. The checklist should include them (short angled or curved wall segments with windows, often with their own roof), but this is general knowledge, not a finding.
- Party-wall drawing rules: no standard found, only the samples above.

## How current products work, and what they do well and badly

### Takeaway
Two families exist: trace-over-a-picture tools and automatic recognisers. None of the vendor pages I read publishes a wall/door accuracy figure. Almost all ask for a known length, one floor per image, clean line drawings and manual correction, and heights are typed in as defaults.

### Cited Findings
| Product | Input | What it finds | Stated limits and manual work |
|---|---|---|---|
| [RoomSketcher AI Convert](https://www.roomsketcher.com/features/ai-convert/) [read, 2026] | JPG, PNG, PDF | Walls, doors, windows | "Trained on more than 50,000" plans, under 5 s, no accuracy rate. No hand-drawn plans; furniture not converted; trace poor-quality plans by hand. First conversion free, then 5 credits |
| [RoomSketcher help](https://help.roomsketcher.com/hc/en-us/articles/35537884534429-Why-Didn-t-My-AI-Convert-Work) [snippet] | same | same | Needs one known measurement; blur and crooked scans cause failures; rotation is manual |
| [Homestyler import](https://www.homestyler.com/forum/view/2092564746527305729?lang=en_US) [read] | JPG/PNG/WEBP ≤5 MB; DWG/DXF/PDF ≤10 MB; PDF ≤10 pages | Walls (Auto Generate, Beta) | One floor per image; crop out title blocks; automatic scale must be confirmed; results may not match and are fixed by hand |
| [Planner 5D](https://planner5d.com/ai-list/convert-floor-plan) [read] | JPG, PNG, PDF | Not stated | 10 minutes to 24 hours; paid plans only; no accuracy claim |
| [WiseBIM AI for Revit](https://aecmag.com/news/ai-generates-revit-models-from-2d-plans) [read, May 2024, updated May 2025] | DWG, DXF, PDF, JPEG, TIFF, PNG | Walls, doors, windows, slabs | Scale must be set first; wall height, sill, lintel and slab thickness are user defaults. Seconds for 100 m², about 2 min for 3,000 m² (company figures) |
| [Plans2BIM](https://www.graphisoft.com/es-co/partner-solutions/plans2bim/) [snippet] | Plans | Walls, windows, doors, spaces, slabs | User sets scale, then checks in a built-in editor; exports IFC, DXF |
| [AIHouse](https://www.aihouse.com/tr/help-center/3d-home-design/3674) [snippet] | Image | Residential plans only | Plan should fill over 70% of the image; accuracy "low" on commercial or larger plans |
| [Cedreo](https://cedreo.com/floor-plans/) [snippet] | PDF, PNG, JPEG, DWG, DXF | Nothing automatic found | Tracing over the import |
| [SketchUp](https://forums.sketchup.com/t/how-can-i-transfer-pdf-floor-plan-into-sketchup/87044.md) [read, 2019-2023] | PDF on Mac only, per users | Nothing automatic | Windows users screenshot the PDF or convert to DXF with Inkscape, then scale and trace |
| [AutoCAD PDF import](https://help.autodesk.com/cloudhelp/2025/ENU/AutoCAD-LT/files/GUID-1202CC8A-364F-4E93-8E86-6F476CD83C72.htm) [read, 2025] | Vector PDF | Lines, fills, text; no building objects | See below |

**Vector PDF import, the useful technical detail** — all from [Autodesk help 2025](https://help.autodesk.com/cloudhelp/2025/ENU/AutoCAD-LT/files/GUID-1202CC8A-364F-4E93-8E86-6F476CD83C72.htm) [read]
- PDF uses single precision, DWG double; low export DPI makes errors worse.
- Dimensions, leaders, hatches and tables arrive as many loose objects.
- TrueType text stays text; SHX-font text arrives as line geometry and needs a recognition step.
- Dashed lines arrive as separate short segments, optionally merged back.
- Bézier curves become arcs/circles only within a tolerance.
- Raster-only PDFs are not vectorised.

**Where they do well**
- Clean, computer-drawn, single-floor, black-on-white residential plans — [RoomSketcher](https://www.roomsketcher.com/features/ai-convert/) [read], [Homestyler](https://www.homestyler.com/article/floorplanner/mastering-ai-floor-plan-conversion) [read]
- Speed, and a simple editor for fixing the result — [RoomSketcher](https://www.roomsketcher.com/features/ai-convert/) [read]

**Where they do badly (vendors' own words)**
- Layered or complex vector PDFs, wall gaps that merge or drop rooms, dimension lines and furniture taken as structure, several floors in one file stacked on each other — [Homestyler](https://www.homestyler.com/article/floorplanner/mastering-ai-floor-plan-conversion) [read]
- Electrical symbols read as room dividers; a kitchen guessed at 80 cm wide without a scale; three plans on one page stacked — [Homestyler PDF checks](https://www.homestyler.com/article/essential-checks-for-uploading-pdf-floor-plans) [read; vendor anecdotes]

### Inferences
- The open space is exactly what they ask users to remove: multi-view sheets, title blocks, dimensions, several floors. A tool that uses the section, levels and written dimensions instead of discarding them would differ from everything reviewed here.
- Products take PDF but mostly advise PNG/JPG. That suggests they work on pictures and lose exact vector geometry. Not confirmed by any vendor.
- Publishing a measured accuracy with a "check this" list would itself stand out.

### Gaps
- No independent benchmark of commercial tools found. A 2025 paper only tested general language models on one small plan and gave no accuracy numbers — [arXiv 2509.00543](https://arxiv.org/html/2509.00543v1) [read].
- Not covered for lack of accessible pages: CubiCasa, magicplan, Floorplanner, Archilogic, Togal, Kreo.

## What users complain about most

### Takeaway
Scale is the clearest repeated complaint, followed by wall reference (centre line vs face), broken linework and slow clean-up. Evidence is thin: a few forum threads and vendor articles, not a counted survey.

### Cited Findings
- **Scale after conversion.** A plan converted from PDF to DXF read a 24 m line as about 240 mm; after a second conversion, 24,000 mm read as 23,039 mm. Fixed by trial-and-error scaling — [SketchUp forum, May 2023](https://forums.sketchup.com/t/setting-scale-on-a-floorplan-converted-from-pdf-to-dfx/229317) [read]
- **Dimensions off by half a wall.** Walls stored on centre lines, so room sizes change with thickness; a 1 m square with 50 cm walls became 0.25 m². Also trouble with thin walls and junctions of different thickness — [Sweet Home 3D forum, Mar 2017](https://www.sweethome3d.com/support/forum/printthread_thread,7551) [read]
- **PDF not accepted or low-resolution.** Repeated 2019-2023 — [SketchUp forum](https://forums.sketchup.com/t/how-can-i-transfer-pdf-floor-plan-into-sketchup/87044.md) [read]
- **Clean-up is the real work.** A developer-forum reply says creating walls and doors by program is easy, cleaning the source plan is hard — [Autodesk Revit API forum](https://forums.autodesk.com/t5/revit-api-forum/automate-drawing-basic-elements-based-on-floor-plan/m-p/13065615) [snippet]
- **Broken lines, messy blocks, wrong scale** after automatic conversion — [freelancer listing](https://fiverr.com/abdulkhader360/clean-scale-and-convert-your-pdf-to-professional-autocad-dwg) [snippet; a seller's claim, and I am not certain which listing in the results said it]
- **Lofts and sloped walls.** A Planner 5D reviewer said a loft with triangular end walls took a lot of trickery for a half-baked result — [Software Advice](https://www.softwareadvice.com/architecture/planner-5d-profile/reviews/) [snippet]
- **Trust.** Modellers on a CAD forum doubted full automation, comparing it to self-driving cars — [McNeel forum, Dec 2024](https://discourse.mcneel.com/t/pdf-plans-to-bim/196907) [read]

### Inferences
- Store wall **faces**, not only centre lines, and report room sizes face to face, since that is what labels state.
- Users forgive a flagged doubt more than a silent error; show uncertain walls and openings for one-click fixing. This is a design judgement, not a finding.

### Gaps
- Capterra and G2 pages refused access (403), so no review counts by theme.
- No Reddit threads surfaced.
- A search extract also listed doors read as wall gaps, windows ignored and curved walls straightened as common errors, but I could not tie it to a page, so it is unsourced.

## Wrong scale statements, and how professionals verify scale

### Takeaway
The written scale is only valid at the original paper size. Professionals check page size, scale bar and at least two known dimensions, and trust written dimensions over measured ones.

### Cited Findings
**Why it goes wrong**
- Half-size or resized prints: the note is right for the original sheet but every length is off by the resize factor — [Vizedraw slides, 29 Oct 2026](https://speakerdeck.com/vizedraw12/drawing-scale-calibration-from-pdf-points-to-real-world-lengths) [read; vendor deck]
- "Fit to page" or "shrink oversized pages" on printing — [WPS guide](https://www.wps.com/office-quick-solution/pdf-troubleshooting/how-to-print-autocad-pdf-drawings-to-exact-scale/) [snippet]
- Mixed scales on one sheet, "NTS" or "AS NOTED", scale-like text in general notes, slightly stretched scans, a rare PDF UserUnit setting, or a ratio carried over from an old revision — [Vizedraw slides](https://speakerdeck.com/vizedraw12/drawing-scale-calibration-from-pdf-points-to-real-world-lengths) [read]
- A user with a drawing marked 1:100 found Acrobat measuring a known size too small; cause never confirmed — [Adobe forum, Sep 2021](https://community.adobe.com/t5/acrobat-discussions/scale-correct-but-measurement-wrong/m-p/12378827) [read]
- Inaccurate or missing scale bars are a listed reason for invalid UK applications — [Swale](https://swale.gov.uk/planning-and-regeneration/planning-application-guide) [snippet]

**How it is checked**
- Compare page size with the expected sheet; a factor near 2 means a half-size print — [Vizedraw slides](https://speakerdeck.com/vizedraw12/drawing-scale-calibration-from-pdf-points-to-real-world-lengths) [read]
- Calibrate on the longest known dimension, then confirm on a second one; sanity-check with a door — [same slides](https://speakerdeck.com/vizedraw12/drawing-scale-calibration-from-pdf-points-to-real-world-lengths) [read]
- At 1:100 one PDF point (1/72 inch) is 0.3528 mm on paper, so 35.28 mm real — [same slides](https://speakerdeck.com/vizedraw12/drawing-scale-calibration-from-pdf-points-to-real-world-lengths) [read; the last step is my arithmetic]
- Scale bars let people measure from enlarged or reduced copies — [North Northamptonshire](https://www.northnorthants.gov.uk/planning-and-building-control/make-planning-application/plan-and-drawing-requirements) [read]
- Written dimensions win: "only figured dimensions to be taken" appears on a real sheet — [Camden loft plan](https://camdocs.camden.gov.uk/CMWebDrawer/Record/9563376/file/document) [sheet]
- Some drawings state the test: "THIS BAR SHOULD SCALE 5M @ 1:50" — [Gloucester set](https://www.gloucester.gov.uk/media/wuijair1/31-harleys-field-2200048ful.pdf) [sheet]

**My checks on real PDFs** (rendered pixels, about ±1%)

| Sheet | Stated | Measured |
|---|---|---|
| [CMDA sheet 1](https://cmdachennai.gov.in/pdfs/OnlinePPAApprovalDetails/PP-NHRB-C-0201-2024/ApprovedPlan.pdf), A0 | 1:100 | about 1:100 from the 4.54 + 4.54 m dimensions |
| [Camden loft](https://camdocs.camden.gov.uk/CMWebDrawer/Record/9563376/file/document), A3 | 1:100 @ A3 | about 1:100 from the 3961 mm dimension; 5 m bar is about 50 mm |
| [Gloucester](https://www.gloucester.gov.uk/media/wuijair1/31-harleys-field-2200048ful.pdf), A1 | 1:50 @ A1 | 5 m bar is about 100 mm, so correct |

### Inferences
- Suggested order for an automatic reader, per view: (1) fit a scale from many dimension texts against their drawn lines, using a robust vote; (2) scale bar; (3) stated ratio corrected by page size vs "@ A3"; (4) standard door width or 230 mm wall as a last-resort sanity check. Report which source won and flag disagreement over about 2% (threshold is my suggestion).
- Fit X and Y separately for scans, since they can stretch.
- If a few dimensions disagree with an otherwise consistent fit, suspect edited dimension text rather than wrong scale. The approval software above tests for the same thing.

### Gaps
- No figures found on how often stated scales are wrong. All three sheets I could test were correct, too few to conclude anything.
