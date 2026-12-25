# How small and medium architecture firms in India work, first meeting to finished building

Researched 24 Dec 2026. How to read the marks:
- **[P]** primary source, text read directly (regulation, Council, government manual). **[S]** secondary source: blog, vendor page, listing. Studio Matrx, SiteSetu, HelpTheEngineer and the drafting vendors are all [S].
- **[GUESS]** my own judgement, no source. All "repetitive" ratings are guesses, because no time-and-motion study of Indian offices was found.
- "Snippet only" means the page itself was not opened.

## The work step by step (stages, inputs, outputs, who, time, repetition, what goes wrong)

### Takeaway
The same plan is redrawn in at least four forms: concept, municipal submission, working/GFC (good for construction) and as-built. Areas, doors, levels and quantities are re-derived each time. The most rule-bound and repeated parts are the submission set (area statement, setbacks, FSI, parking, layers), the schedules, the wet-area and stair details, and carrying a change through every sheet.

### Cited Findings

Step table. Durations are from [S] sources and are for a house (G+1 or similar) unless stated.

| # | Step | Inputs | Outputs | Who | Time | Repetitive? [GUESS] | What goes wrong / is redone |
|---|---|---|---|---|---|---|---|
| 1 | Brief, site evaluation | Client needs, title papers, site plan with boundaries, contours, services, soil report (client must supply these) | Design brief, site evaluation report | Architect; surveyor | 1-2 weeks | Medium | Survey levels ignored; site area differs from record |
| 2 | Concept (CoA Stage 1) | Brief, site plan, local rules | Site plan, line plans, area statement, FSI check, rough cost on area basis | Architect | 2-4 weeks | Medium: areas, FSI and cost are recounted per option | Many options, each needs a new area count |
| 3 | Preliminary / design development (Stage 2) | Chosen concept | Plans, sections, elevations, preliminary estimate, views | Architect, draftsman; structure and services input | 3-4 weeks | High | Client changes; plan moves, section does not |
| 4 | Submission set (Stage 3) | Approved plan, ownership papers, zoning, rules | Sanction drawing, area statement, forms, certificates, fee calculation | Draftsman draws; architect/engineer on record signs; structural engineer certifies; liaison follows up | Approval 1-4 weeks online, about 3 months manual | Very high, rule-bound | Wrong setbacks, wrong FSI, incomplete drawings, missing signatures, old land papers |
| 5 | Working drawings (Stage 4) | Sanctioned plan, structural and services inputs | Architectural, structural and services sheets, schedules, details | Draftsman mostly; architect checks; structural and MEP consultants | 4-6 weeks | Very high | Missing dimensions, sheets that disagree, clashes |
| 6 | Specification, BOQ, tender (Stage 4) | Working drawings, rate book | Measurement sheet, abstract, specification, tender papers | Quantity surveyor, engineer or architect | 2-3 weeks | Very high | Double counts, wrong deductions, quantities from an old revision |
| 7 | Contractor appointment (Stage 5) | Tenders | Comparison statement, recommendation | Architect, client | 2-4 weeks | High: rate comparison | Offers not on the same items |
| 8 | GFC issue (Stage 6a) | Coordinated set | Signed, stamped, numbered sheets with revisions | Architect; draftsman | 4-8 weeks (one interior firm's figure for its GFC stage) | High | Old revision used on site |
| 9 | Construction (Stage 6b) | GFC set, shop drawings, site queries | Site reports, answers, revised sheets, bill certification, stage notices | Architect, site engineer, contractor | 9-14 months (foundation to finishes) | Medium-high | On-site changes not drawn back |
| 10 | Completion (Stage 7) | Site mark-ups, sanctioned set | As-built set, completion plans, occupancy / building-use application | Draftsman, architect, engineer, liaison | 1-2 months | High: old plan redrawn again | Built form differs from sanction |

Sources for the table:
- Services, stages and client's duties: [CoA Conditions of Engagement](https://coa.gov.in/index1.php?lang=1&level=2&sublinkid=294&lid=81) [P].
- Durations of briefing 1-2 weeks, concept 2-4, design development 3-4, working drawings 4-6, BOQ and specification 2-3, contractor 2-4 weeks, foundation-to-finishing phases of 3-5 + 3-4 + 3-5 months, occupancy 1-2 months, plan submission 1-4 weeks online or about 3 months manual — [Studio Matrx, building a house](https://www.studiomatrx.org/guides/building-house-india) [S].
- GFC 4-8 weeks — [Spatial Genesis](https://spatialgenesis.in/insights/gfc-drawings-explained.html) [S, interior firm's marketing page].
- Submission errors — [KRATY, ODPS guide](https://kraty.in/odps20-e-nagar-online-development-permission-system/) [S, liaison firm].

Other cited facts on the sequence:
- CPWD's own order for government buildings: client requirement; site and soil data; preliminary plans; client approval; preliminary estimate; architectural drawings and client review; submission to local body; preliminary structural sizes; services drawings; detailed working drawings; detailed estimates; tender papers; structural drawings; tender; award — [CPWD Works Manual, sec. 2.7](https://cpwd.gov.in/newsitem/latestnewspdf/Final-WorksManual.pdf) [P, older edition; the 2022 edition exists but its PDF was too large to open].
- The architect sends advance copies of drawings to all disciplines, collects comments, and only then finalises the working drawings, which must be detailed enough to relate to the schedule of items "without any ambiguity" — [same manual, 2.7.1.1](https://cpwd.gov.in/newsitem/latestnewspdf/Final-WorksManual.pdf) [P].
- The CoA responsibility matrix gives the architect primary responsibility for area tabulation/FSI, code analysis and plans, sections and elevations. Area tabulation/FSI appears separately in the concept, schematic and detail-design phases, so it is done at least three times — [CoA Manual Vol. 3](https://coa.org.in/api/media/file/COA%20Vol_3_R23.pdf) [P].
- During construction in Gujarat the architect/engineer on record must notify and certify progress at lower basement slab, plinth, ground floor, middle storey (above 15 m) and last storey — [Gujarat Common GDCR 2016, Schedule 13](https://www.auda.org.in/uploads/Assets/rdp/commongdcr08012016052529533.pdf) [P].
- The building-use application needs certified completion plans and as-built drawings, undertakings from architect, structural engineer and clerk of works, fire clearance where applicable, and a lift certificate above 15 m — [same, Schedule 14](https://www.auda.org.in/uploads/Assets/rdp/commongdcr08012016052529533.pdf) [P].

### Inferences
- What each step adds to the tool: steps 2-4 need a plot, a rule set and an area engine. Steps 5-6 need sheet generators fed from one model. Steps 8-10 need revision compare and an issue register.
- Suggested order of automation (value x repetition x fit for offline geometry and rules) **[GUESS]**:
  1. Submission pack: plot + plan in, setback/FSI/coverage/parking/height check out, filled area statement, colour-coded sheet.
  2. AutoDCR-ready DWG: put geometry on the city's layers, close polylines, add names, run the same checks before upload.
  3. One change, all sheets: regenerate plan, sections, elevations, schedules and BOQ from one model, and report what changed.
  4. Working-set generators: centre line plan, brickwork plan, toilet, kitchen, stair, flooring, ceiling, electrical and plumbing sheets.
  5. Measurement sheet in CPWD form with IS 1200 deductions and DSR item codes.
  6. Set checker for any architect's DWG set: does plan match section, schedule and elevation.
  7. Drawing register, revision clouds, transmittals, tender comparison sheet, stage notices.

### Gaps
- No measured data on hours per task in Indian firms. Durations are guide figures, not surveys.
- Durations for apartments or commercial jobs were not found, except one drawing service's 15-30 working days for a larger working set against 10-15 for a normal one (snippet only, not opened).

## Stages and fee split in the Council of Architecture conditions, with deliverables

### Takeaway
Two official schedules are in use: the older 7-stage Conditions of Engagement and the finer 2022 Manual. About 65% (older) to 75% (2022) of the fee falls due before construction starts. Client-requested redrawing of approved work is chargeable, at 50% of that stage's fee.

### Cited Findings
**Conditions of Engagement, comprehensive services** — [CoA](https://coa.gov.in/index1.php?lang=1&level=2&sublinkid=294&lid=81) [P]

| Stage | Trigger and deliverable | Cumulative fee | This stage |
|---|---|---|---|
| Retainer | On appointment: Rs 20,000 or 5%, whichever is higher, adjusted at the end | - | - |
| 1 Concept | Brief, site report, concept designs, rough cost on area basis | 10% | 10% |
| 2 Preliminary | Modified design, preliminary drawings and estimate | 20% | 10% |
| 3a Approval | Client-approved drawings submitted to authority | 30% | 10% |
| 3b Approval | Statutory approval received | 35% | 5% |
| 4 Working drawings, tender | Working drawings, specification, bill of quantities, tender documents | 45% | 10% |
| 5 Contractor | Tenders invited and analysed | 55% | 10% |
| 6a Start on site | Working details needed to start | 65% | 10% |
| 6b Construction | At 20/40/60/80% of work | 70/75/80/85% | 5% each |
| 6c | Virtual completion | 90% | 5% |
| 7 Completion | Completion report, certificates help, 2 sets of as-built drawings | 100% | 10% |

- Up to 6 sets of drawings are free. Client-requested revisions to approved drawings or tenders are paid at 50% of the fee for the stage(s) concerned. No on-site change to approved drawings without the architect's consent. Day-to-day supervision belongs to a construction manager paid by the client — [CoA](https://coa.gov.in/index1.php?lang=1&level=2&sublinkid=294&lid=81) [P].
- **2022 Manual schedule**: agreement 10%, concept 10, schematic 5+5, statutory approval 5, detail design 4+3+3, construction documents 5+5+5+5, tender 10, construction 20, close-out 5. Detail design plus construction documents is 30% of the fee, the largest block — [CoA Manual Vol. 4](https://coa.org.in/api/media/file/COA%20Vol_4_R13.pdf) [P]. A shorter agreement in Vol. 3 uses slightly different splits (construction documents 20%, tender 10%) — [Vol. 3](https://coa.org.in/api/media/file/COA%20Vol_3_R23.pdf) [P].
- **Scale of charges**: individual house 7.5% of cost of works; non-housing 5%; housing 5% (site to 0.5 ha), 3.5% (to 2.5 ha), 2.5% (to 5 ha), 2% (above); interiors 7.5%; landscape 7.5%; additions/alterations 7.5%; repeat building on the same campus without site development 2.5%; documentation 10% of the fee on top; checking contractor bills 1% extra — [CoA scale](https://coa.gov.in/index1.php?lang=1&level=2&sublinkid=299&lid=86) [P].
- The scale is widely undercut, and a CPWD memo of Dec 2015 is quoted as saying it was not approved by Parliament or the Central Government (snippet only). The search summary did not say which page this came from; [Archiease](https://www.archiease.com/articles/coa-scale-of-charges-india/) was among the results [S, unconfirmed]. Conflicts with sites that call it mandatory.
- Redesign can cost up to 50% of the original fee. Listed causes: changed client brief, changed codes, changed size or scope, changed budget, authority reading a rule differently, substitutions by the contractor — [Vol. 4, 4.6.6](https://coa.org.in/api/media/file/COA%20Vol_4_R13.pdf) [P].

**Deliverables per stage (2022 Manual, Exhibit 6B)** — [Vol. 3](https://coa.org.in/api/media/file/COA%20Vol_3_R23.pdf) [P]
- Concept: site layout with levels; line plans of all floors with cores, key dimensions and grid; preliminary area summary (gross, floors, common); schematic sections with floor heights; line elevations; preliminary FSI; design basis report; thumb-rule cost; general arrangement drawings for approval.
- Schematic: floor plans with structure and services zones, roof plan, sections with beam sizes, elevations with material notes, setbacks and overhangs, revised cost, finish board.
- Detail design: dimensioned plans, area statement, sections (1:200 or larger), door and window schedule, specification, blank BOQ, toilets at 1:50, ramps, railings, facade, floor and tile patterns, kitchen, staircase and railing, canopy, waterproofing details.
- Construction documents: coordinated GFC plans, sections, site sections, compound wall, core plans about 1:50, elevations and facade details, typical-unit finishes, window profiles, parapets, door and window schedules, all with drawing number, date and revision marked.
- Close-out: architectural as-built set and structural stability certificate. Format: A1/A2/A3, 3 hard copies, PDF and AutoCAD.

### Inferences
- The 50% rule means a revision log ("what changed, when, who asked, which sheets") has direct money value to an architect.
- The 2022 Manual asks the client to sign off each stage with date and comments, so a stage sign-off sheet could be generated with each issue.

### Gaps
- What small firms really charge was not surveyed. One guide says 8-12% of cost below Rs 50 lakh and less for larger jobs — [Studio Matrx](https://www.studiomatrx.org/guides/building-house-india) [S].

## What a complete working / GFC set contains and what each sheet must show

### Takeaway
A house set runs from about 15 to over 50 sheets. Most sheets are the same plan with a different overlay, plus a fixed family of enlarged details. That makes the set well suited to generation from one model.

### Cited Findings
- Sheet count: 15-50 for a house — [Studio Matrx, working drawings](https://www.studiomatrx.org/guides/working-drawings-documentation-india) [S]; "50-100+" — [Studio Matrx, building a house](https://www.studiomatrx.org/guides/building-house-india) [S]. The same publisher disagrees with itself. One Indian drawing list holds 74 architectural drawings (site, floor, elevation, section, flooring, ceiling, fire zone, furniture, toilet, partition, staircase, door/window, demolition, signage) — [Scribd list](https://www.scribd.com/document/318498419/Architectural-Drawing-List) [S, summary only].
- The national draughtsman syllabus defines the minimum working set: centre line drawing with beam centre-to-centre dimensions; column footing detail; ground floor plan with door/window schedule and split levels; first floor with staircase; elevations at 1:50; section through staircase with floor, lintel and sill heights; enlarged stair and railing; compound wall; then kitchen, electrical, plumbing and door/window details — [DGT, Architectural Draughtsman syllabus](https://dgt.gov.in/sites/default/files/2023-12/Architectural%20Draughtsman_CTS2.0_NSQF-4.pdf) [P].

| Sheet | Usual scale | Must show | Basis |
|---|---|---|---|
| Cover / register | - | Number, title, scale and current revision of every sheet | [Studio Matrx](https://www.studiomatrx.org/guides/construction-drawings-masterclass) [S] |
| Every title block | - | Project, title, number, scale, date, drawn/checked/approved, revision table, north on plans, GFC stamp | [Studio Matrx checklist](https://www.studiomatrx.org/guides/construction-drawing-review-checklist) [S] |
| Centre line / column layout | 1:50 or 1:100 | Grid, column positions, centre-to-centre sizes, footing reference | [DGT](https://dgt.gov.in/sites/default/files/2023-12/Architectural%20Draughtsman_CTS2.0_NSQF-4.pdf) [P]; scale [GUESS] |
| Floor plan / brickwork plan | 1:50 | All wall thicknesses and lengths, strings that add up to the overall, D/W tags, levels, numbered risers, grid, north | [Studio Matrx](https://www.studiomatrx.org/guides/working-drawings-documentation-india) [S] |
| Elevations (4) | 1:50 or 1:100 | Plinth, floor, parapet and ridge levels, finishes, chajjas (sunshades) | same [S] |
| Sections (min. 2) | 1:50 | One through the staircase; floor, lintel and sill heights | same [S]; [DGT](https://dgt.gov.in/sites/default/files/2023-12/Architectural%20Draughtsman_CTS2.0_NSQF-4.pdf) [P] |
| Wall section | 1:10, 1:20 | Foundation to parapet, damp-proof course, waterproofing, coping | [Studio Matrx](https://www.studiomatrx.org/guides/working-drawings-documentation-india) [S] |
| Door/window schedule | - | Type, width x height, sill, material, hardware, glazing, quantity, location | same [S] |
| Toilet / kitchen details | 1:20 (CoA: toilets 1:50) | Plan, section and all side elevations with sizes and materials; fixtures, slopes, sunken slab | same [S]; [DGT](https://dgt.gov.in/sites/default/files/2023-12/Architectural%20Draughtsman_CTS2.0_NSQF-4.pdf) [P]; [CoA Vol. 3](https://coa.org.in/api/media/file/COA%20Vol_3_R23.pdf) [P] |
| Staircase detail | 1:20 | Plan, section, riser and tread, railing | same |
| Flooring layout | - | Tile module and pattern for all areas, including toilets | [CoA Vol. 3](https://coa.org.in/api/media/file/COA%20Vol_3_R23.pdf) [P] |
| Reflected ceiling plan | 1:50 | False ceiling, lights, fans, AC vents, sprinklers, beams | [Studio Matrx](https://www.studiomatrx.org/guides/working-drawings-documentation-india), [Spatial Genesis](https://spatialgenesis.in/insights/gfc-drawings-explained.html) [S] |
| Electrical | 1:50-1:100 | Points with symbols, switchboards, circuits, load and distribution board schedule | same [S] |
| Plumbing / drainage | 1:50-1:100 | Supply and waste in separate colours, slopes, floor traps, fixture schedule, manhole schedule with depths | [DGT](https://dgt.gov.in/sites/default/files/2023-12/Architectural%20Draughtsman_CTS2.0_NSQF-4.pdf) [P] |
| Structural | 1:50, details 1:20-1:5 | Foundation, column and beam schedules, slab steel, stair, lintel and chajja | [Studio Matrx](https://www.studiomatrx.org/guides/working-drawings-documentation-india) [S]. By the structural engineer, who signs |

**Checks a computer can run** (from [Studio Matrx's review checklist](https://www.studiomatrx.org/guides/construction-drawing-review-checklist) [S]):
- Rooms plus walls add up to the overall size. Every room, wall and opening has a size.
- Door swing does not hit a wall, another door or the switchboard.
- Tag sizes match the schedule. Electrical and plumbing counts match their schedules.
- Same room has the same size on every sheet. Grid labels are identical on every sheet.
- Wet areas stack floor to floor. Sunken slab under each toilet.
- Column at each grid junction, footing under each column, beam supported at both ends.
- No drain or duct through a beam. Finished floor level on plan agrees with section.
- All sheets carry the same latest revision.

### Inferences
- The tool already makes plan, elevation, section, schedule and area sheets. The missing regular sheets are centre line, brickwork-only, toilet/kitchen, stair detail, flooring, ceiling, electrical, plumbing and the register.
- Toilet, kitchen, stair and flooring sheets can be parametric (room size + fixture positions + standard heights). Electrical and plumbing can be drafted by rule as a first proposal that the architect edits **[GUESS]**.
- Structural sheets need an engineer's design and signature. The tool should place column/grid proposals at most, never sizes presented as designed.

### Gaps
- No complete GFC set by a named Indian firm was opened. "Shuttering" and "electrical looping" sheets are commonly named in India but no source was found describing them.

## What a municipal submission set contains, and how online scrutiny reads it

### Takeaway
The submission set is a fixed list with fixed scales, colours and an area form. AutoDCR-type systems read closed polylines on named layers with a name text inside. Layer names and colours differ by state, so rules and layers must be data files per city, not code.

### Cited Findings
**Gujarat, drawings and papers** — [Common GDCR 2016, Schedules 4a and 5, Form 6A](https://www.auda.org.in/uploads/Assets/rdp/commongdcr08012016052529533.pdf) [P; the version before CGDCR 2017, so compare before coding]
- Key plan min. 1:8000. Site plan min. 1:500 (under 10 ha) or 1:1000. Landscape plan 1:100 (plot under 500 sq m) or 1:500. Plans, elevations, sections 1:100. Plus CAD file.
- Site plan must show: plot and neighbours, streets with names, widths and levels, north, plot number, existing buildings, wells, trees, power lines, distances of the building to boundaries, building lines and margins, land lost to road, access, open spaces, common plot with sizes, parking layout with lanes and ramps, rainwater harvesting, drains with size and slope, plot area and built-up area of each floor, and exempted areas.
- Building plan must show: all floors with covered area, room sizes, stairs, ramps, lifts; built-up area of each unit on each floor; use of all parts; WC, kitchen, tanks; sections with footing, slab, room and parapet heights, at least one through the stair; levels; all elevations; projections; terrace plan; parking; north.
- Papers: ownership record, sanctioned layout, soil report (more than 3 floors or framed), zoning certificate, application form, undertakings of architect/engineer, structural engineer and clerk of works, Form 6A area statement, hazard-safety form, NOCs, fee calculation, photo ID, site photo, specification.
- Colours: plot line thick black; existing street green; future street green dotted; permitted building line thick dotted black; proposed work red; existing work blue; demolition yellow hatch; approved work yellow; unauthorised work grey; drainage red dotted; water supply thin black dotted.
- **Form 6A rows**: plot area by revenue record, TP record and site; deductions (roads, reservations, not in possession); net area; common plot, trees and percolation wells required/provided; road-side and other margins; internal road; base and chargeable FSI; FSI used; ground coverage; built-up area and units by use and by floor (basement, hollow plinth, ground, typical, others); units by 1-4 BHK; height; parking area and counts for 2- and 4-wheelers by level, required against provided; visitor parking.

**Gujarat numbers useful as a first rule file** — [CGDCR 2017 Part II, AUDA copy](https://www.auda.org.in/uploads/Assets/rdp/test02142019031627184.pdf) [P; amended since, see Gaps]
- AUDA FSI base + chargeable = maximum: R1 1.8+0.9=2.7; R2 1.2+0.6=1.8; R3 0.3; walled city and gamtal (old village area) 2.0; commercial C2 1.8+0.9=2.7; CBD 1.8+3.6=5.4; TOZ up to 4.0. Chargeable part at 40% of jantri (government land rate).
- Height by road width in D1 cities (except Gandhinagar corporation and Rajkot area): under 9 m road 10 m; 9-12 m 16.5 m; 12-18 m 30 m; 18-36 m 45 m; 36 m and above 70 m.
- Road-side margin, D1: 2.5 m up to 9 m road, 3.0 m up to 15 m, 4.5 m up to 18 m, 6.0 m up to 30 m, 7.5 m up to 45 m, 9.0 m above. The higher of road rule and height rule applies.
- Rear/side margin, dwelling 1-2: plot to 25 sq m none; to 80 1.0 m one side; to 150 1.5 m one side; to 300 rear 2.0 and one side 1.5; to 500 rear 3.0 and both sides 2.0; above 500 all 3.0 m. Other buildings: 3.0 m to 16.5 m height, 4.0 to 25 m, 6.0 to 45 m, 8.0 above.
- Parking: dwelling 1-2: 1 car for a unit above 100 and up to 300 sq m plinth, plus 1 per further 100 sq m, no visitor share; dwelling 3 (flats): 20% of FSI used, plus 10% of that for visitors; the non-residential part of mixed use: 30% of FSI used (plot to 750 sq m), 40% (to 2,000), 50% (above), visitors 20%. 50% of required parking must be for cars. The split of row 1 between dwelling types is my reading of the table layout.
- Not counted in FSI: chowks and ducts, parking, hollow plinth (max. 3.5 m clear, services up to 16.5 sq m), loft to 30%, stair with landing up to 2x stair width, lift with landing up to 2x lift width, ramps, substation, common-plot amenities to 50 sq m, refuge area.

**AutoDCR / PreDCR protocol** — [Maharashtra PreDCR manual, Pune corporation](https://autodcr.pmc.gov.in/SWC.Client/Downloads/Maharashtra_Predcr%20Help%20Manual.pdf) [P, by the vendor SoftTech; old: names AutoCAD 2000-2011]
- One DWG holds layout, all floor plans and section, in metres, drawn for 1:100.
- Only LWPOLYLINE, TEXT and MTEXT are read. Every item is a closed polyline, except rail, drain, water and electric lines, dead wall, ground level (stair treads and centre lines are open too).
- Each closed polyline has one unique name text inside, on the same layer. A child must lie fully inside its parent (plot > proposed work; building > floor > room). Room names without abbreviations.
- Names link things: proposed work `A1 (Monarch)` to building `A(Monarch)`; floor `TYPICAL 1-4 FLOOR PLAN` to its floor-in-section of the same name.
- A reference circle at one common point (lift or stair) on every floor and on the plot lets the software overlay floors.
- Margin line and net plot layers are made by the software; users must not draw on them. The elevation layer is only printed, not checked.
- Stair: closed polyline with treads, floor landing, intermediate landing and flight width as marked lines. Ground level line sets building height.
- Checks before upload: "Fix Poly" (extra vertices), "Verify Closed Poly" (closed, one text), "Verify all" (inside parent, naming), "Objection List" (required items missing).
- Main layers: _Main Plot, _Main Road (text starts with width), _Internal Road (with centre line), _Road Widening, _PropWork, _Building, _Floor, _FloorInSection/_Section, _Ground Level, _ResiFSI, _CommFSI, _IndFSI, _SpecialUseFSI, _Carpet area, _Room, _Balcony, _ArchProj, _Passage, _Staircase, _Lift well, _Ramp, _Chowk, _Void, _Ventilation Shaft, _Parking, _Recreational Ground, _Amenity, _Tank, _Substructure, _ExStructure, _Terrace, _Podium, _Refuge Area, _Column, _Door, _Window, _Compound Wall, _Electric Line, _Water/_Sewage Line, _Tree, _PrintAdditionalDetail.
- The manual contradicts itself on parking size: car 2.75 x 5.0 m in one table, 2.5 x 5.0 m in the insert command. Take sizes from the rule book.

**Same system, other state** — [Rajasthan drawing protocol v1.0](https://swcs.rajasthan.gov.in/BPAS/Certificate/Drawing_Protocol_Document_RISL.pdf) [P]
- Gives a full table of about 55 layers with colour number, required text and parent. Layers may be made by hand in any CAD program, from a template file, or with PreDCR. So no vendor plug-in is needed.
- Layer table, read from the page images. Number = AutoCAD colour index; "text" = name text required inside:
  - Plot level: `_Plot` white, PLOT; `_MainRoad` 20, "12.0 M Wide Main Road" (width first); `_IntRoad` green, "6.0m Wide Int. Road"; `_RoadWidening` 67; `_PropWork` red, "A-1 (BUILDING)"; `_OpenSpace` yellow, LANDSCAPPED AREA; `_ResvArea` 62; `_Amenity` cyan; `_CompoundWall` 252, "1.50m High Comp Wall"; `_BasementLine` 173; `_ExStructure` blue if kept, 242 if demolished; `_Electline` 241, voltage in text; `_DrainLine` 51; `_WaterLine` 131; `_RailLine` 71; `_Nala` (open drain) 65; `_Marginline` 253 and `_NetPlot` 145, no text (made by the software).
  - Building level: `_Building` 52, "A (BUILDING)", outside the plot; `_Floor` 153, "GROUND FLOOR PLAN"; `_Section` 75, SECTION; `_SectionFloor` 132, same floor name as the plan; `_GroundLevel` 63, GL; `_Elevation` 140; `_SitePlan` 50; `_LocationPlan` 211.
  - Floor level: `_ResiFSI` 190, `_CommArea` 150, `_IndFSI` 163, `_SpecialUseFSI` 213 (no text; 200 if existing area); `_CarpetArea` 191, unit number ("101", or "SPLIT 01"); `_Room` 200, room name; `_Balcony` 25, enclosed 230; `_ArchProj` 21 default, chajja 24, canopy 24, loft 26; `_Passage` 243; `_StairCase` 120, intermediate landing 161, floor landing 231, treads as open polylines; `_Lift` 171; `_Ramp` 135, length and height in text; `_Chowk` 180; `_Void` 111; `_VShaft` 11; `_Parking` 60, text Parking / CP / SC; `_RefugeArea` 146; `_Terrace` 30; `_Podium` 40; `_Tank` 133, "(O/H)TANK(1)" or "(U/G)TANK(1)"; `_Door` 114, D1, D2; `_Window` 115, W1, V1; `_SubStructure` 32 default, other colours by type; `_FSISurrenderToCorpo` 136.
  - Text only, white: `_BuildingUse`, `_BuildingSubUse`, `_SchemeName`, `_TDRArea`. Free drawing for print: `_AddPrintDetail` 223.
- Names differ from Maharashtra (`_Plot` vs `_Main Plot`, `_CarpetArea` vs `_Carpet area`, `_VShaft` vs `_Ventilation Shaft`).

**Other systems**
- Gujarat: an "ODPS Drawing Protocol Approach V2" describes AutoDCR-style layered drawings for Gujarat's system — [Scribd](https://www.scribd.com/document/411218749/ODPS-Drawing-Protocol-Approach-V2) [S, summary only]. GIDC (industrial estates) uses a different "Smart DCR": DWG, and only layers starting with FLOOR are processed (snippet only; server error on opening) — [GIDC manual](https://gidc.gujarat.gov.in/pdf/GIDC-Smart-DCR%E2%80%93User-Manual-Version-3.1.pdf).
- Gujarat flow: papers, upload, automatic pre-DCR check, department review, fee, digital permission — [KRATY](https://kraty.in/odps20-e-nagar-online-development-permission-system/) [S]. Time 15-45 days in big cities, 30-90 in smaller bodies — [1acre](https://1acre.in/guides/gujarat/building-plan-approval-gujarat) [S].
- Odisha asks for DXF only (snippet only) — [Odisha OBPAS manual](https://sujog.odisha.gov.in/Deshboard/images/Drawing%20Manual_Odisha%20OBPAS_v1.3.pdf).
- Bengaluru: Nambike Nakshe 2.0 pilot since 19 Sep 2026 approves homes of up to 4 units on plots up to 50x80 ft by software only, through an empanelled architect or engineer. Under version 1.0: 15,867 applications, 12,998 approved, 1,836 marked shortfall, 603 rejected — [Archirules](https://www.archirules.com/blog/bangalore/nambike-nakshe-2-0-building-plan-approval) [S].

**RERA carpet area** (Real Estate Act 2016, sec. 2(k)): net usable floor area; leaves out external walls, service shafts, exclusive balcony/verandah and open terrace; includes internal partition walls. The Gurugram authority counts walls and independent columns inside the flat as internal, and walls on the outer face as external — [Haryana RERA, Gurugram regulation 2021](https://haryanarera.gov.in/regulations/Sale_of_ApartmentsFloors_in_a_Real_Estate_Project_on_the_basis_of_Carpet_Area.pdf) [P]. Gujarat's 2016 GDCR used a different "carpet area": without walls, toilets, kitchen, balcony, stairs and passages — [GDCR 2.30](https://www.auda.org.in/uploads/Assets/rdp/commongdcr08012016052529533.pdf) [P].

**National code**: SP 7:2016 (NBC 2016) was listed for withdrawal on 30 Apr 2026, replaced by SP 7:2026, "National Building Construction Standards 2026" (snippet only) — [Gazette](https://egazette.gov.in/WriteReadData/2026/272177.pdf). Clause numbers in older guides may be out of date.

### Inferences
- Needed: a polygon model with roles (plot, floor, FSI, carpet, balcony, stair, lift, parking) from which any city's layer set, colours and area form can be exported.
- One floor needs at least four area numbers: built-up, FSI, RERA carpet and local-rule carpet. Keep each as a named rule with its exclusions listed.
- 1,836 of 15,867 (about 12%) shortfall in Bengaluru shows room for a pre-check, but reasons were not published.
- The tool must state "pre-check, not approval". The person on record signs and is liable.

### Gaps
- **Current Gujarat ODPS 2.0 layer list was not obtained.** An architect or engineer with an e-Nagar login can download it. This is the most important missing document for the home market.
- CGDCR Part II was read from an AUDA copy uploaded around Feb 2019. It has been varied since: notification GH/V/46 of 27 May 2021 adds a tall-building chapter (text read, original web address not recorded), and a draft amendment of 28 July 2026 is reported (snippet only). Do not hard-code numbers without the current text.
- Mumbai, Delhi and Karnataka layer rules were not read.

## Where draftsmen's time goes, and what drafting firms sell

### Takeaway
No Indian time study exists in what was found. The nearest measures are vendor hour norms (2-6 h per construction sheet, 0.5-1.5 h per mark-up round) and price lists. Indian local rates are so low (often Rs 5-20 per sq ft) that the tool must save checking and revision time, not only drawing time.

### Cited Findings
- Hours per sheet, offshore vendor's estimate: construction sheet 2-6 h; PDF/paper to CAD 0.5-2 h; mark-up round 0.5-1.5 h; millwork/shop drawing 1-4 h; small house construction set 40-80 h, sold at $200-800 — [Zedtreeo](https://zedtreeo.com/blog/hire-remote-cad-drafters) [S, estimates not quotes].
- IndiaCADworks (Indian firm, export prices): CAD conversion from $12/h, single-line floor plan from $50; red-line mark-up from $12/h, about 3 h per sheet; structural drafting from $16/h; quantity take-off from $16/h; construction documents and Revit from $18/h; one-storey 3D model about $180; render about $120 per view; point cloud to BIM from $18/h — [price page](https://www.indiacadworks.com/pricing.php) [S].
- Note the conflict: mark-up is about 3 h per sheet at one vendor and 0.5-1.5 h at the other.
- Turnaround: single sheets 24-48 h; full small set 5-7 working days; two-stage internal check; numbered revisions with clouds and register — [Digitise IT](https://digitiseit.co.in/2026/05/architectural-drafting-services-india-cad-drawing-design/) [S].
- Indian local asking prices for 2D drafting: mostly Rs 5-20 per sq ft, some Rs 55-100; by the hour Rs 250-600, outliers Rs 1,200 and 2,500 — [IndiaMART](https://m.indiamart.com/impcat/architectural-2d-drafting-services.html) [S, asking prices, scope unclear].
- Services sold: PDF/hand sketch to CAD, clean-up of old DWGs, plans/elevations/sections, details, as-builts, permit sets, construction sets, shop drawings, clash checks, point cloud to model, renders — [Digitise IT](https://digitiseit.co.in/2026/05/architectural-drafting-services-india-cad-drawing-design/), [Zedtreeo](https://zedtreeo.com/blog/hire-remote-cad-drafters) [S].
- Official effort proxy: CPWD's standard charges as share of cost of works, by project size (up to 1 lakh/2 crore/5 crore/above): preliminary sketches 0.5/0.25/0.25/0.25%; detailed working drawings 1/0.75/0.5/0.25%; preliminary estimate 0.25% throughout; detailed estimate 0.5/0.75/0.5/0.25%; structural design 1/1/0.75/0.75% — [CPWD Works Manual, Appendix 14](https://cpwd.gov.in/newsitem/latestnewspdf/Final-WorksManual.pdf) [P, older edition; columns re-ordered by me and checked against the printed totals].
- Trainee hours for a one-house CAD project in the national syllabus: floor plans with furniture, levels, schedule and area statement 30 h; front elevation 17; side elevation 17; section 17; site plan 15 — [DGT](https://dgt.gov.in/sites/default/files/2023-12/Architectural%20Draughtsman_CTS2.0_NSQF-4.pdf) [P; learner time, not office time].
- BIM (one 3D model that yields all drawings) is still thin: under 35.5% of firms in a 43-reply survey, 71% in a 2021 one; AutoCAD is the main tool of non-users (snippets only) — [study 1](https://files01.core.ac.uk/download/pdf/211305694.pdf), [study 2](https://link.springer.com/article/10.1007/s42107-021-00379-8).

### Inferences
- In the CPWD charges, detailed drawings plus detailed estimate cost 3 to 6 times as much as preliminary sketches for works up to Rs 5 crore. Production outweighs design even in an official table.
- Mark-up rounds are probably the largest hidden cost: at 0.5-3 h per sheet and 15-50 sheets, one change that touches a third of a set costs roughly 3-50 hours **[GUESS, arithmetic on vendor figures]**.
- A local customer paying Rs 10 per sq ft spends about Rs 20,000 on a 2,000 sq ft house, which caps what a per-project price can be **[GUESS]**.

### Gaps
- No Indian firm's own time sheets and no ranking of tasks by hours. A short survey of 10 Ahmedabad offices would settle it.
- Monthly wages were not verified. PayScale's average of Rs 4.4 lakh a year is for experienced draftsmen with SketchUp (snippet only).

## Estimates, BOQ and tender

### Takeaway
The format is fixed and simple: a measurement sheet (No., L, B, H) feeding an abstract (item, quantity, rate, per, amount). The hard part is IS 1200 deductions, right item codes and tracing each row to a drawing revision. All of it is rule work.

### Cited Findings
- CPWD forms: CPWD-2 details of measurements (details of work, No., L, B, H, quantity); CPWD-3 abstract of cost (item no., sub-head and items of work, quantity, rate, per, amount, total); CPWD-4 original against revised estimate with differences and reasons — [CPWD Works Manual, Appendices 7-9](https://cpwd.gov.in/newsitem/latestnewspdf/Final-WorksManual.pdf) [P, older edition].
- A detailed estimate needs report, plans, specification, measurements and abstract. Rates come from the schedule of rates, and analysed market rates for the rest. The basis of rates must be stated. Units are written in words, not symbols such as "%". The tender schedule has an Amount column after Rate — [same](https://cpwd.gov.in/newsitem/latestnewspdf/Final-WorksManual.pdf) [P].
- Office take-off sheet in Excel, 13 columns: item, description, drawing ref with revision, location/grid, No., L, B, D/H, quantity, unit, deduction Y/N, IS 1200 clause, remarks. Abstract: item, description, unit, quantity by SUMIF, number of rows, rate — [SiteSetu](https://sitesetu.app/blog/quantity-takeoff-sheet-excel-template) [S].
- Deductions as reported: brickwork and concrete, no deduction for openings up to 0.1 sq m; formwork 0.4 sq m; plaster up to 0.5 sq m none, 0.5-3 sq m one face only (same plaster both sides), above 3 sq m deduct and add jambs, soffits, sills. Units cum, sqm, kg. Rounding 0.01 m, 0.01 sqm, 0.01 cum. Paint on doors by factor (1.30 a side panelled, 1.20 flush) — [HelpTheEngineer, from SP 27:1987 and IS 1200](https://helptheengineer.com/is-1200-method-of-measurement-deduction-rules/) [S; the standard itself was not read]. Draft revisions of Parts 3 and 12 were circulated in 2025 (same source).
- Rate book: DSR 2023 (civil, Vol. I and II) is current through correction slips, slip 11 on 4 Aug 2026; E&M is DSR 2025. No civil DSR 2024 or 2025. Rates are April 2023 Delhi prices with 18% GST. Items are numbered sub-head.item.variant (2.8.1 = trench excavation, all kinds of soil). Place adjustment = (station index - 107) / 107 — [SiteSetu DSR guide](https://sitesetu.app/blog/cpwd-dsr-delhi-schedule-of-rates-guide) [S].
- Common take-off mistakes: typing a quantity without its dimensions, netting openings in the head, deducting what the code leaves in, forgetting the lintel, counting column-slab junctions twice, mixed units in one item, not noting the drawing revision — [SiteSetu](https://sitesetu.app/blog/quantity-takeoff-sheet-excel-template) [S].
- Government rule: before technical sanction, detailed architectural drawings and preliminary structural and services drawings are wanted, and complete working drawings form part of the tender where the department designs — [CPWD Works Manual](https://cpwd.gov.in/newsitem/latestnewspdf/Final-WorksManual.pdf) [P, older edition].

### Inferences
- Next step for the existing Excel output: one row per wall and opening with location, drawing revision, separate deduction rows and clause; abstract by SUMIF; optional DSR code column; a CPWD-4 style "quantity before/after revision" sheet.
- Let the user load their own rate file (DSR, state SOR or last tender). Do not ship rates copied from a third party.

### Gaps
- DSR 2023 and IS 1200 texts were not opened. Item codes for brickwork, plaster, tiles were not verified.
- Gujarat R&B schedule of rates was not researched.

## Where revisions and mistakes come from

### Takeaway
Sources agree on the kinds of error (missing dimensions, plan and section that disagree, uncoordinated services, old revisions on site, areas miscounted), but offer little hard Indian data on how often. All come from the same information being typed or drawn more than once.

### Cited Findings
- Ten usual mistakes in Indian house working drawings: incomplete dimensions; plan and section that disagree in levels or heights; structure not matched with openings and columns; services clashes at shafts and beams; vague specification; missing waterproofing and joint details; breaking setback/FAR/parking rules; poor revision control; ignored survey levels; incomplete door/window schedules — [Studio Matrx](https://www.studiomatrx.org/guides/working-drawings-documentation-india) [S].
- Building from an old revision is called the most common costly error — [Studio Matrx checklist](https://www.studiomatrx.org/guides/construction-drawing-review-checklist) [S, opinion].
- Site examples: switchboard behind the bed, no floor slope in a bathroom, beam through a wardrobe, AC drain running uphill. The firm claims 30-40% of projects without GFC hit problems — [Spatial Genesis](https://spatialgenesis.in/insights/gfc-drawings-explained.html) [S, marketing figure without method].
- Design change during construction adds 20-40% cost and delay — [Studio Matrx](https://www.studiomatrx.org/guides/building-house-india) [S, no method given].
- A CPWD site inspection form asks outright whether structural drawings are correlated with architectural drawings, and whether column and beam centre lines were checked against the grid of the architectural drawings — [CPWD Works Manual](https://cpwd.gov.in/newsitem/latestnewspdf/Final-WorksManual.pdf) [P].
- Indian rework survey (20 replies): "deviation from the drawing" and "unclear instruction to workers" are among six main causes; most respondents keep no record of rework — [IJIRSET 2016](http://www.ijirset.com/upload/2016/october/102_Rework.pdf) [S, weak: tiny sample].
- Often-quoted "79% of rework cost is from design error" is from a 1989 US study of nine industrial projects, not India — quoted in [IJRASET 2019](https://www.ijraset.com/fileserve.php?FID=24548) [S].
- Submission rejections in Gujarat, as a liaison firm sees them: wrong setbacks, wrong FSI, incomplete drawings, missing signatures, outdated land papers — [KRATY](https://kraty.in/odps20-e-nagar-online-development-permission-system/) [S].

Error -> root cause -> automatic check (my mapping, **[GUESS]**):

| Error | Root cause | Check or fix by software |
|---|---|---|
| Plan, section, elevation disagree | Three separate drawings | Generate from one model; or match openings and levels across an uploaded set |
| Areas differ between sheets, form and brochure | Recounted by hand per rule | One polygon set, named area rules, recount on every change |
| Dimension string does not add up | Text overwritten | Compare written size with geometry (tool already does this on input) |
| Schedule count wrong | Typed by hand | Count tags; list missing and extra |
| Setback or FSI wrong | Rule read wrong, plot not true | Offset plot by rule, show violations in the drawing |
| Services clash | Overlays by different people | Overlay checks: drain/duct over beam, swing over switchboard, wet over dry |
| Old sheet used | No register | Revision table, cloud on changed areas, "superseded" list, QR or hash on sheet |
| BOQ out of date | Taken from older sheet | Tie each row to revision; show before/after |

### Inferences
- A checker that accepts any firm's existing DWG/PDF set may be easier to sell than a generator, since the office need not change how it draws **[GUESS]**.

### Gaps
- No Indian study quantifies plan-section mismatches or area recount errors. Forum search returned only foreign software threads.
