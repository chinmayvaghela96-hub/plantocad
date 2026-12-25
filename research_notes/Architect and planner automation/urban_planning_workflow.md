# How urban planning and urban design firms work (India first), step by step

Research date: 24 Dec 2026. Reading rules used in these notes:
- A line with a link is sourced. A line or table cell marked **(guess)** is my judgement, not a source.
- "Rep" = how repetitive the step is (H/M/L). **Every Rep rating is a guess**, based on how the source describes the step. No source measured drafting hours.
- GTPUDA, Ballaney and firm web pages were read through a page-summarising tool, not word by word; check clause wording before coding legal rules.
- "Snippet only" = I saw the fact in a search result summary and could not open the document itself.

Short names for the main sources:
- **SP118** = [IRC:SP:118-2018, Manual for Planning and Development of Urban Roads and Streets](https://law.resource.org/pub/in/bis/irc/irc.gov.in.sp.118.2018.pdf)
- **IRC86** = [IRC:86-2018, Geometric Design Standards for Urban Roads](https://law.resource.org/pub/in/bis/irc/irc.gov.in.086.2018.pdf)
- **IRC103** = [IRC:103-2012, Guidelines for Pedestrian Facilities](https://law.resource.org/pub/in/bis/irc/irc.gov.in.103.2012.pdf)
- **IRC103-draft** = [IRC:103 (Draft revision), NITI for States copy](https://www.nitiforstates.gov.in/public-assets/Policy/policy_files/GNANAO000329.pdf)
- **SP41** = [IRC:SP:41-1994, At-Grade Intersections](https://law.resource.org/pub/in/bis/irc/irc.gov.in.sp.041.1994.pdf)
- **MoHUA-LAPTPS** = [MoHUA Pilot on LAP and TPS, July 2018](https://tpmanipur.mn.gov.in/media/filer_public/7a/6d/7a6da661-c1b2-4a03-a174-98b426fa9337/guidelines-of-amrut-sub-scheme-laptps.pdf)
- **GTPUDA** = [Gujarat Town Planning and Urban Development Act 1976, Casemine text](https://www.casemine.com/act/in/5a9ccc8b4a9326534781232e)
- **F-form-26** = [Form F, Draft TPS Surat No. 26 (Abhava)](https://www.suratmunicipal.gov.in/Content/Documents/Departments/Draftschemes/TP26%20ABHAVA/f-form.pdf)
- **Ballaney** = [Ballaney and Patel on the DP-TPS mechanism, web copy](https://www.lawyersnjurists.com/article/using-the-development-plan-town-planning-scheme-mechanism-to-appropriate-land-and-build-urban-infrastructure-part-2/)
- **ITDP-ToR** = [ITDP Terms of Reference for Empanelment of Urban Designers](https://itdp.in/wp-content/uploads/2014/08/Terms-of-Reference-for-Empanelment-of-Urban-Designers.pdf)
- **CSCL-Impl** = [Complete Streets Implementation Manual, Chennai/ITDP, Feb 2020](https://cscl.co.in/sites/default/files/2020-02/Complete_Street_Implementation%20Guidelines.pdf)
- **CGDCR** = [Gujarat CGDCR 2017 Part II, Planning Regulations](https://ahmedabadcity.gov.in/Uploads/FormsFonts/Town%20Development%20Department%20(B.P.S.P.)/Final_Notification_CGDCR_2017_PART_II_PLANNING_REGULATION_min.pdf). I read a text copy already on this machine ("as modified up to October 2019", with a Nov 2020 footnote), not this link. Table numbers are given so each value can be checked against the current version.
- **Namchi-RFP** = [RFP, GIS Based Master Plan, Namchi, Feb 2025](https://sikkim.gov.in/uploads//tenders/RFP_GIS_BASED_MASTER_PLAN_NAMCHI_PLANNING_AREA_48_20250210.pdf)

---

## 1. What project types do these firms do, and what are the steps, inputs, outputs and time for each?

### Takeaway
Almost every project runs the same spine: survey → layered base map → existing-condition maps → concept → area/plot tables → sections → review rounds → working drawings → quantities. The three types with the clearest rule-based work for an offline tool are complete streets (IRC:SP:118 defines each step), Gujarat town planning schemes (Form F is pure arithmetic on plot areas), and plotted layouts (CGDCR tables).

### Cited Findings

#### 1A. Complete street design
Process per SP118 Fig. 21: identify stretch → existing situation analysis → concept plan → street tender → construction. — [SP118](https://law.resource.org/pub/in/bis/irc/irc.gov.in.sp.118.2018.pdf)

| # | Step | Input | Output | Time (sourced) | Rep (guess) | Tools |
|---|---|---|---|---|---|---|
| S1 | Study area | Street stretch | Study zone: 1 km radius, or 500 m for a local street, snapped to plot boundaries (SP118) | 7 days for inception report (ITDP-ToR) | M | GIS |
| S2 | Topographic and tree survey | DGPS, total station, LiDAR or UAV (SP118) | Features across full right of way every 15 m; levels every 30 m in plain terrain; bench mark every 300 m; street plus 50 m down each side road (SP118) | 21 days for all surveys and analysis (ITDP-ToR) | H | Survey instruments, AutoCAD |
| S3 | Base map | Survey points | AutoCAD map with **each element in a separate layer** (SP118) | included above | H | AutoCAD |
| S4 | Tree layer | Survey | Trees in two classes: girth ≥30 cm and <30 cm, measured at 1 m height (SP118) | included above | H | AutoCAD |
| S5 | Utilities | Agency records, trial pits | Poles, manholes, drains with invert levels, underground lines (SP118). Trial pits every 50-70 m if no map exists (CSCL-Impl) | – | M | AutoCAD |
| S6 | Land use survey | Site visit | Use of ground and first floors, footprints, heights, in GIS or AutoCAD (SP118) | included above | M | GIS |
| S7 | Movement, parking, vending, traffic counts | Site counts | 16-hour pedestrian/cycle and vehicle counts; parking survey 3 h morning + 3 h evening within 500 m (SP118) | included above | M (tabulating: H) | Excel, GIS |
| S8 | Analysis plans | S3-S7 | Six analysis types: walking/cycling, accessibility, parking, traffic, activities, road safety inspection (SP118 Table 5) | – | M | GIS, AutoCAD |
| S9 | Choose standard section | Right of way width | Section from the template set, then adapted to each stretch (SP118 5.4.1) | 30 days for concept designs (ITDP-ToR) | H | AutoCAD |
| S10 | Line drawing | Centreline + section | **Traffic lanes offset to create kerb lines**, footpath checked against IRC:103, **dimensions every 2 m**, then parking, trees, bus stops placed (SP118 5.4.2) | included above | H | AutoCAD |
| S11 | Cross-sections | S3 + S10 | **Section every 50 m** (SP118; also ITDP-ToR at both concept and working drawing stage) | included | H | AutoCAD |
| S12 | 3D views | S10 | At least three 3D renderings/photomontages (ITDP-ToR) | included | M | SketchUp (guess) |
| S13 | Review and revision | Comments | Revised concept | 15 days (ITDP-ToR) | M | – |
| S14 | Site trial | Concept | Chalk/cone layout tested before detailed drawings (SP118). Run 1-2 weeks (CSCL-Impl) | 1-2 weeks | L | Setting-out drawing |
| S15 | Working drawings | Approved concept | Street plan, sections, **demolition list**, **utility relocation plan**, materials, detail per element (ITDP-ToR, SP118) | Draft 15 days, final 21 days (ITDP-ToR) | H | AutoCAD |
| S16 | Bill of quantities and tender | S15 | Item-wise BOQ, estimate, bid documents (ITDP-ToR) | 15 days for contractor ToR (ITDP-ToR) | H | Excel |
| S17 | Site support | GFC drawings | "As constructed" drawings (CSCL-Impl) | Construction about 8 weeks per km (CSCL-Impl) | M | AutoCAD |

- ITDP model payment split: 5% mobilisation, 10% inception and surveys, 20% concept, 20% revised concept and draft working drawings, 30% final working drawings, 10% site monitoring, 5% after completion. — [ITDP-ToR](https://itdp.in/wp-content/uploads/2014/08/Terms-of-Reference-for-Empanelment-of-Urban-Designers.pdf)
- ITDP asks firms to quote cost per km by right of way band: 20 m (probably "up to 20 m", the symbol is lost in the PDF text), 21-36 m, 36-60 m. — [ITDP-ToR](https://itdp.in/wp-content/uploads/2014/08/Terms-of-Reference-for-Empanelment-of-Urban-Designers.pdf)
- General alignment drawings and BOQ are enough to start tendering; good-for-construction drawings follow while the contractor is being hired. — [CSCL-Impl](https://cscl.co.in/sites/default/files/2020-02/Complete_Street_Implementation%20Guidelines.pdf)
- WRI India follows the same order: baseline data, geometric correction, tactical trial with paint and cones, then permanent work after feedback. — [WRI India](https://wri-india.org/initiatives/making-streets-safer-design)

#### 1B. Town planning scheme (TPS), Gujarat

| # | Step | Input | Output | Time (sourced) | Rep (guess) |
|---|---|---|---|---|---|
| T1 | Declare intention, fix boundary | DP, admin and physical boundaries | Boundary plan; published and sent to State within 21 days (GTPUDA s.41) | 21 days | L |
| T2 | Collect land records | Revenue maps, ownership, tenure | Owner list with areas (Ballaney; MoHUA-LAPTPS) | – | H |
| T3 | Survey | Total station/drone at 1:250-1:500 (MoHUA-LAPTPS) | Detailed survey drawing at 1:500 | – | H |
| T4 | Base map | Survey + cadastral map | Combined map; revenue officers approve it (Ballaney) | – | H |
| T5 | Reconcile areas | Drawn area vs record area | Differences settled in favour of the record area, with exceptions for unrecorded acquisition or subdivision (Ballaney) | – | H |
| T6 | Original plot (OP) plan | T5 | Plots marked and numbered; touching plots of one owner merged into one OP (Ballaney) | – | H |
| T7 | Road layout | DP roads first, then local roads | Road network with share of land used (Ballaney) | – | M |
| T8 | Public plots | Norms | Schools, parks, health, EWS housing, land bank (Ballaney) | – | M |
| T9 | Deduction | Total land for roads and public plots | **Same percentage cut from every OP** gives final plot (FP) area (Ballaney) | – | H |
| T10 | Reconstitution | FP areas | FP layout, each near its original location where possible (Ballaney); final layout at 1:500 (MoHUA-LAPTPS) | – | H, and hard |
| T11 | Form F | OP, FP, values | Redistribution and Valuation Statement (F-form-26) | – | H |
| T12 | Infrastructure and cost | Layout | Roads, lighting, water, sewer, drains; cost estimate (Ballaney) | – | M |
| T13 | Owners' meeting, revision | Draft | Modified draft (Ballaney) | Objections within 1 month (GTPUDA s.47) | H (redo T9-T11) |
| T14 | State sanction | Draft | Sanctioned draft; land for public purposes vests (GTPUDA s.48A) | Submit in 3 months, State decides in 3 months (s.48) | L |
| T15 | Town Planning Officer | Hearings | Preliminary scheme (physical) and final scheme (money) (s.51, 52) | TPO appointed in 1 month; 12 months to split scheme; State 2 months for preliminary, 3 months for final (s.50, 51, 65) | H (redo T9-T11) |

- The draft scheme must be made within **nine months** of the declaration; extensions total at most three months. — [GTPUDA s.42](https://www.casemine.com/act/in/5a9ccc8b4a9326534781232e)
- Draft scheme contents under s.44 include area, ownership and tenure of each original plot, land allotted or reserved, plot boundary changes, net cost, and filling or levelling of low-lying land. — [GTPUDA s.44](https://www.casemine.com/act/in/5a9ccc8b4a9326534781232e)
- Land allotment under s.40(3)(jj): roads 15%, parks and open space 5%, social infrastructure 5%, sale by the authority 15%. The first three may be varied by nature of development, with written reasons. — [Indian Kanoon judgment quoting the Act](https://indiankanoon.org/doc/89327053/)
- Form F columns: serial no., owner, tenure, survey no., OP number, OP area, OP value (without/with structures), FP number, FP area, FP undeveloped value, FP developed value, contribution or compensation (s.80), increment (s.78), contribution at 50% of increment (s.79), other additions/deductions, net demand. — [F-form-26](https://www.suratmunicipal.gov.in/Content/Documents/Departments/Draftschemes/TP26%20ABHAVA/f-form.pdf)
- Worked row from that form: OP 2,327 sq m worth Rs 1,97,795 → FP 1,513 sq m worth Rs 1,28,605 undeveloped and Rs 21,81,746 developed; compensation −69,190; increment 20,53,141; 50% = 10,26,571; net demand 9,57,381. — [F-form-26](https://www.suratmunicipal.gov.in/Content/Documents/Departments/Draftschemes/TP26%20ABHAVA/f-form.pdf). I checked the arithmetic: it closes exactly, and the plot cut is 35%.
- Contributions cannot exceed half the total increment; the authority bears any excess cost. — [GTPUDA s.79](https://www.casemine.com/act/in/5a9ccc8b4a9326534781232e)
- MoHUA indicative cost for a 100 ha TPS: Rs 31.5 lakh, of which survey Rs 2.5 lakh, base map Rs 2 lakh, cadastral maps Rs 1 lakh, manpower Rs 17.33 lakh for 10 months (one part-time senior planner, two assistant planners, two junior staff). — [MoHUA-LAPTPS Annexure II](https://tpmanipur.mn.gov.in/media/filer_public/7a/6d/7a6da661-c1b2-4a03-a174-98b426fa9337/guidelines-of-amrut-sub-scheme-laptps.pdf)
- A 2025 Botad (Gujarat) tender bundled topographic survey (total station, DGPS, drone) and a draft TPS: 12 months, Rs 10-15 lakh. — [TenderDekho listing](https://tenderdekho.com/tender-detail/government-tender-topographical-survey-town-planning-botad-nagar-td-198829) (aggregator, not the original tender)
- A Gujarat draft-TPS consultancy tender of Oct-Nov 2025 gave 9 months and required "approved GIS and CAD tools". — [TenderDekho listing](https://tenderdekho.com/tender-detail/government-tender-consultancy-town-planning-gujarat-td-238441) (aggregator)

#### 1C. Local area plan (LAP) and transit oriented development (TOD)
- Steps: delineate area → owner list → 1:250/1:500 survey of infrastructure, land use, trees, street and plot-wise building data → review of existing plans → layout, proposed land use, changed development rules → project list → value capture → consultation → approval. — [MoHUA-LAPTPS](https://tpmanipur.mn.gov.in/media/filer_public/7a/6d/7a6da661-c1b2-4a03-a174-98b426fa9337/guidelines-of-amrut-sub-scheme-laptps.pdf)
- Time: 2 months preliminary, 10 months draft, 2 months final in the LAP method table. The deliverables table in the same document says the draft is due within 8 months, so the document is not consistent. — [MoHUA-LAPTPS](https://tpmanipur.mn.gov.in/media/filer_public/7a/6d/7a6da661-c1b2-4a03-a174-98b426fa9337/guidelines-of-amrut-sub-scheme-laptps.pdf)
- Typical area 50-500 ha; maps "desirable" on a GIS platform. — [MoHUA-LAPTPS](https://tpmanipur.mn.gov.in/media/filer_public/7a/6d/7a6da661-c1b2-4a03-a174-98b426fa9337/guidelines-of-amrut-sub-scheme-laptps.pdf)
- HCP helped AUDA prepare the Ahmedabad CBD LAP on Ashram Road, with urban form and form-based rules **for each plot**. — [CEPT portfolio](https://portfolio.cept.ac.in/2023/S/fp/drp/up4051-drp000671-spring-2023)
- That LAP cut the average block perimeter from 743 m to 416 m by adding new streets. — [SP118](https://law.resource.org/pub/in/bis/irc/irc.gov.in.sp.118.2018.pdf)
- INI's Eastern CBD work in Ahmedabad raised road area from 6.75% to 24.72% of the project area, with a six-level road hierarchy and FSI from 1.8 to 5.4. — [INI Design Studio](https://inidesignstudio.com/?p=8416)
- In Gujarat, transit oriented zones need an authority-prepared, government-approved LAP; the sanctioned LAP overrides the general rules. — [CGDCR 8.3.1](https://ahmedabadcity.gov.in/Uploads/FormsFonts/Town%20Development%20Department%20(B.P.S.P.)/Final_Notification_CGDCR_2017_PART_II_PLANNING_REGULATION_min.pdf)

#### 1D. Development plan / GIS master plan
Stages from the Namchi RFP (2025), with days and payment share: — [Namchi-RFP](https://sikkim.gov.in/uploads//tenders/RFP_GIS_BASED_MASTER_PLAN_NAMCHI_PLANNING_AREA_48_20250210.pdf)

| Stage | Days | Payment | Output |
|---|---|---|---|
| Inception | 15 | 15% | Report, workshop |
| Database and ground check of base map | 120 | 35% | Layered GIS base map with attributes |
| Existing situation, gaps, vision, strategy | 45 | 10% | Thematic maps, preliminary land use plan |
| Draft master plan | 60 | 20% | Report, full map set, shapefiles, KML |
| Final master plan | 45 | 10% | Same, corrected |
| Handholding | 1 year | 10% | Urban planner and GIS expert on call |

- The required set includes over 20 separate thematic maps (regional setting, sprawl, density, contour, base and existing land use, social and physical infrastructure, traffic, water, sewer, drainage, solid waste, power, housing, open space, environment). — [Namchi-RFP](https://sikkim.gov.in/uploads//tenders/RFP_GIS_BASED_MASTER_PLAN_NAMCHI_PLANNING_AREA_48_20250210.pdf)
- AMRUT 2.0 layer groups with class/sub-class counts: base layers 5/50, urban land use/land cover 28/249, building footprints 22/164, utilities 5/37, cadastral, hypsography 3/4 (terrain model, contours, control points), boundaries 4/23, hazard areas. — [HARSAC AMRUT 2.0 poster, 2026](https://hsac.org.in/harsac/Upload/AMRUT%202.0%201_20260219153806485.pdf)

#### 1E. Site layout, subdivision, plotted development
- Internal road width depends on road length, use and layout type (Table 6.47), common plot on site area (Table 6.50), plot frontage on plot size (Table 6.49), corner radius on road width (Table 6.48). Values are in section 3. — [CGDCR](https://ahmedabadcity.gov.in/Uploads/FormsFonts/Town%20Development%20Department%20(B.P.S.P.)/Final_Notification_CGDCR_2017_PART_II_PLANNING_REGULATION_min.pdf)
- In non-TP areas where no scheme is declared, land in the D1 and D2 use categories must contribute 40% for infrastructure, with listed exceptions (6.17.4). — [CGDCR](https://ahmedabadcity.gov.in/Uploads/FormsFonts/Town%20Development%20Department%20(B.P.S.P.)/Final_Notification_CGDCR_2017_PART_II_PLANNING_REGULATION_min.pdf)
- Municipal forms ask for a separate area statement for subdivision/amalgamation (Form 6B), including common plot and internal road area. — [Vapi Form 6B](https://vapimunicipal.com/public/frontend/uploads/downloads/FORM_6B_AREA_STATEMENT_FOR_SUB_DIVISION_AND_AMALGAMATION.pdf) (snippet only)

#### 1F. Lake, riverfront, park
- Sabarmati Riverfront: feasibility by EPC in 1998, HCP as main architect; channel narrowed evenly to 263 m; 202.79 ha reclaimed in phase 1. — [Wikipedia](https://en.wikipedia.org/wiki/Sabarmati_Riverfront) (secondary source, snippet only)
- Mumbai's Powai Lake consultant tender (2022) is mainly about sewage interception, but shows the usual stages: inception 15 days, survey report 15 days, draft DPR 2 months, final DPR 1 month, tender documents with measurement sheet and BOQ 1 month. — [BMC tender](https://portal.mcgm.gov.in/irj/go/km/docs/documents/Tenders/ETH/ETH_7000020463_300722.pdf)
- Its survey report must give lake dimensions, catchment, drain alignments, manhole positions, ground and invert levels, plus a drone survey 1 km around the lake. — [BMC tender](https://portal.mcgm.gov.in/irj/go/km/docs/documents/Tenders/ETH/ETH_7000020463_300722.pdf)

#### 1G. International firms
- Gehl method: count people crossing a line (10 minutes per location) and map standing/sitting activity on a plan, usually every hour or two from 10 am to 10 pm, before and after a change. — [CIVITAS on stationary activity mapping](https://civitas.eu/tool-inventory/stationary-activity-mapping) and [Condensed Gehl method](https://land8.com/wp-content/uploads/ning-data/discussions/1001-2000/1377-CondensedPLS.pdf) (snippet only)
- Arup's masterplanning runs: understand context, identify drivers, engage and design, test and balance, deliver; it cites a digital twin for testing growth scenarios in Adelaide. — [Arup](https://www.arup.com/services/planning/masterplanning)

### Inferences
- MoHUA's 10-month TPS staffing is about four full-time planners/juniors to one-third of a senior planner. Most of the budget is therefore drafting, tabulating and checking, which is what software can cut.
- In a TPS, T9-T11 are redone after the owners' meeting and after each TPO hearing. A tool that recalculates deduction, plot table and Form F from the drawing saves work several times per project, not once.
- SP118's own method (pick section, offset lanes from the centreline, check footpath, place parking/trees/stops, dimension every 2 m, section every 50 m) is already an algorithm. It can be coded almost directly.
- One km of street needs about 20 sections at 50 m spacing, drawn at concept stage and again at working drawing stage.

### Gaps
- The best Gujarat step-by-step sources could not be opened (each over the 10 MB fetch limit): [TPS Manual](https://crdf.org.in/resources/admin_uploads/resources/TPS%20Manual.pdf), [LAP Manual](https://crdf.org.in/resources/admin_uploads/resources/LAP%20Manual.pdf), [DP Manual](https://crdf.org.in/resources/admin_uploads/resources/DP%20Manual.pdf), and [AUDA planning practices](https://auda.org.in/uploads/Urban-Planning-and-Development-Practices-of-AUDA.pdf). **Someone should download and read these before building the TPS module.**
- URDPFI 2014 land use percentages and plan scales not verified (MoHUA site refused the fetch).
- No landscape-type lake or park consultant ToR was readable, so lake/park steps are thin.
- Nothing usable found on Oasis Designs, Urban Lab or Sasaki workflows. HCP's own site returned no text. INI's site lists services but no steps.
- Actual elapsed time of Gujarat schemes (as opposed to legal limits) not found.

---

## 2. What is done by hand today and is repetitive?

### Takeaway
No source measures drafting hours, but the documents show where the same item is redrawn or retyped many times: base map layering, sections every 50 m, plot and area tables, Form F, and themed map sheets. Commercial tools cover survey-to-linework well; plot reconstitution and Indian forms are much less served.

### Cited Findings
- SP118 requires a base map in AutoCAD with every element on its own layer, from readings every 15 m. — [SP118](https://law.resource.org/pub/in/bis/irc/irc.gov.in.sp.118.2018.pdf)
- Civil 3D can draw linework automatically from survey points **if** the surveyor adds codes in the field; description keys assign symbols such as manholes and poles. — [Autodesk best practices](https://help.autodesk.com/cloudhelp/2022/ENU/Civil3D-BestPractices/files/GUID-5980E5A4-C9D7-46C7-9B60-F7439B7FF75F.htm) (snippet only)
- TPS area reconciliation is a plot-by-plot comparison of drawn area and record area. — [Ballaney](https://www.lawyersnjurists.com/article/using-the-development-plan-town-planning-scheme-mechanism-to-appropriate-land-and-build-urban-infrastructure-part-2/)
- MoHUA lists "area calculation for deduction of land from each plot" and a "list of land owners, deductions made, final plots allotted" as separate work items. — [MoHUA-LAPTPS](https://tpmanipur.mn.gov.in/media/filer_public/7a/6d/7a6da661-c1b2-4a03-a174-98b426fa9337/guidelines-of-amrut-sub-scheme-laptps.pdf)
- Existing TPS software: TownMAP GIS by PAM Consultants, made for Gujarat's Town Planning and Valuation Department, generates reconstitution alternatives, computes scheme cost and tracks legal deadlines. — [Geospatial World](https://geospatialworld.net/article/townmap-gis-customised-gis-software-for-total-town-planning) (vendor claims, snippet only)
- Surat's GIS (2015) has a town planning module that can produce redistribution and valuation statements. — [Scribd, Surat GIS](https://www.scribd.com/document/607375453/Surat-GIS-0) (snippet only)
- A 2017 CEPT student project automated road layout, plot development and siting of schools, gardens and EWS housing for TPS. — [CEPT portfolio](https://portfolio.cept.ac.in/ft/gis-for-governance-5670-spring-2017/town-planning-schemes-through-geo-spatial-techniques-spring-2017-pt200316)
- Public Gujarat F forms are published as PDF, one per scheme. — [AUDA TP Scheme page](https://auda.org.in/TPScheme.aspx)

### Inferences
All of this table is **(guess)**: my ranking for an offline Python tool with geometry and rules only.

| Rank | Automate | Used in | Why | Difficulty |
|---|---|---|---|---|
| 1 | Survey points (CSV) → layered base map, tree/pole/manhole symbols, tree schedule | All types | First step of every project; heavy hand work | Medium. Uncoded points need a code-mapping screen |
| 2 | Closed polylines → plot numbers, plot table, area statement, land budget, live in CAD and Excel | TPS, layout, LAP, DP | Same table in every project; easy to check | Easy |
| 3 | Street section generator: right of way + class → section, kerb lines, IRC check, sections every 50 m with real ground levels | Streets, TPS, LAP | SP118 already describes the algorithm; fits what the tool has | Medium |
| 4 | Form F: OP/FP areas + rates → full statement and money columns | Gujarat TPS | Exact arithmetic, checked above | Easy once 2 exists |
| 5 | Contours, long sections, cut and fill from points | Streets, lakes, layouts, parks | Standard geometry | Medium |
| 6 | CGDCR layout checker and plotted-layout generator | Developers, architects | Rules are plain tables; large private market | Checker easy, generator medium |
| 7 | BOQ from layers (paving area, kerb length, tree count, marking length) | Streets, parks | Comes free from clean layers | Easy |
| 8 | OP area reconciliation report (drawn vs record, % difference, flag) | Gujarat TPS | Simple but slow by hand | Easy |
| 9 | Themed map sheets from one GIS file (20+ maps, same border and legend) | DP, LAP | Repeats per theme | Easy-medium |
| 10 | Reconstitution helper: propose FP shapes at target area near original location | Gujarat TPS | Highest value, least served | Hard. Make it assisted, not automatic |
| 11 | Utility relocation and demolition lists by overlaying proposal on survey | Streets | Overlay test; explicitly required | Easy once 1 and 3 exist |

- Items 1 and 2 should come first because nearly everything else reads from them.

### Gaps
- No measured hours per task were found. Interviews with two or three Ahmedabad firms would give better numbers than any web source.
- TownMAP's current status, price and users are unknown (page refused the fetch).
- No source describes which firms use AutoCAD vs ZWCAD/BricsCAD, or SketchUp vs Lumion.

---

## 3. Which Indian street and layout standards have widths a rule engine can check?

### Takeaway
IRC:86-2018, IRC:103-2012, SP:118 and CGDCR give enough numbers for a first rule engine. The codes disagree on corner radius, headroom, ramp slope and footpath width, so each rule must store its code and edition, and the user must be able to choose.

### Cited Findings

#### Road class
| Class | Right of way, plain (m) | Design speed, plain (km/h) | Grid for new areas |
|---|---|---|---|
| Expressway | 45-75 (IRC86); 45-60 (SP118) | 80 | – |
| Arterial | 45-60 | 60 | 1000 × 1000 m |
| Sub-arterial | 30-45 | 60 | 500 × 500 m |
| Collector | 15-30 | 40 | 250 × 250 m |
| Local | 10-15 | 30 | 125 × 125 m |

Source: [IRC86 Tables 3.1, 4.1](https://law.resource.org/pub/in/bis/irc/irc.gov.in.086.2018.pdf); [SP118 Table 1](https://law.resource.org/pub/in/bis/irc/irc.gov.in.sp.118.2018.pdf)

- Lanes per direction: arterial max 3; sub-arterial max 2; collector max 2 (one if under 24 m). Local lane 3 m; local streets under 12 m may be shared. No on-street parking on arterials. — [SP118 Tables 1-2](https://law.resource.org/pub/in/bis/irc/irc.gov.in.sp.118.2018.pdf)
- Ready templates for 60, 45, 30, 24, 18, 15 and 12 m right of way (60A/B, 45A/B, 30 m, 24A/B, 18A, 15A, 12A/B/C). — [SP118 Annexure 3](https://law.resource.org/pub/in/bis/irc/irc.gov.in.sp.118.2018.pdf)

#### Street elements
| Element | Value | Source |
|---|---|---|
| Lane | 3.5 m; 3.0 m allowed for residential access | IRC86 5.4 |
| Carriageway with kerbs | 1 lane 3.5; 2 lanes 7.0; 4 lanes 14.0; 6 lanes 21.0 m | IRC86 Table 5.5 |
| Minimum urban road without kerb | 5.5 m | IRC86 |
| Footpath clear width | Residential 1.8; commercial 2.5; high-intensity commercial 4.0 m | IRC86 Table 5.1; IRC103 |
| – shopping frontage / bus stop | 3.5-4.5 m / 3.0 m | IRC103 Table 1 |
| – exception, right of way under 10 m | 1.5 m | IRC103 |
| – draft revision | Walking zone min 2.0 m, 2.5 m near schools, hospitals, markets | IRC103-draft |
| Frontage (dead) zone | 0.5 m beside walls | IRC103; draft also 0.5 m |
| Furniture (multi-functional) zone | 1-2 m min (IRC86); 1.8 m min (IRC103); 1.5 m (draft) | as shown |
| Clear height | 2.2 m (IRC86, IRC103); 2.4 m (draft) | as shown |
| Footpath height | Max 150 mm | IRC86, IRC103 |
| Footpath cross fall | 2.5-3% (IRC86 5.1); max 1:50 (IRC103) | conflict |
| Cycle track | 2.0 m one-way, 3.0 m two-way; raised 100-150 mm; 0.5 m buffer | IRC86 5.2 |
| Median | Min 1.2 m, desirable 5 m; kerb max 150 mm; width change taper 1:15-1:20 | IRC86 5.6 |
| Median lane for right turn | 4.0 m, 7.5 m recommended | IRC86 |
| Zebra | 2-4 m wide | IRC86, IRC103 |
| Raised crossing | Min 3 m wide; vehicle ramp 1:8 (IRC86); 1:10 (IRC103) | conflict |
| Mid-block crossing spacing | 80-250 m residential, 80-150 m commercial (IRC103); 50-200 m (IRC86) | as shown |
| Zebra near another crossing | Not within 150 m | IRC103 |
| Kerb ramp | Max 1:12, min 1.2 m wide (IRC103); not steeper than 1:15 (draft) | as shown |
| Property entrance ramp | 1:6 in furniture zone (IRC86); 1:8 (draft) | conflict |
| Tree pit | Min 1 × 1 m; canopy clear 3 m | IRC86 |
| Bollard gap | 1.2 m; height min 1.0 m | IRC86, IRC103 |
| Light poles | Footpath 4.5-6 m high at 12-16 m; road ≤9 m: 8-10 m at 25-27 m; road >9 m: 10-12 m at 30-33 m | IRC86 Table 5.6 |
| Camber, asphalt/concrete | 1.7-2% light rain, 2-2.5% heavy rain | IRC86 Table 6.1 |
| Stopping sight distance | 20/30/45/60/80/105/120 m at 20/30/40/50/60/70/80 km/h | IRC86 Table 7.1 |
| Slip roads | Avoid (IRC86); avoid where right of way up to 30 m (IRC103) | as shown |

Links: [IRC86](https://law.resource.org/pub/in/bis/irc/irc.gov.in.086.2018.pdf), [IRC103](https://law.resource.org/pub/in/bis/irc/irc.gov.in.103.2012.pdf), [IRC103-draft](https://www.nitiforstates.gov.in/public-assets/Policy/policy_files/GNANAO000329.pdf)

#### Corner radius: four sources, four answers
| Source | Value |
|---|---|
| [IRC86 5.1.3](https://law.resource.org/pub/in/bis/irc/irc.gov.in.086.2018.pdf) | Max 9 m arterial/major collector; max 4 m minor collector/local |
| [IRC103](https://law.resource.org/pub/in/bis/irc/irc.gov.in.103.2012.pdf) | Max 12 m; may reduce to 6 m in residential areas |
| [SP41](https://law.resource.org/pub/in/bis/irc/irc.gov.in.sp.041.1994.pdf) | 4.5-7.3 m for cars; 9-15 m for trucks and buses |
| [CGDCR Table 6.48](https://ahmedabadcity.gov.in/Uploads/FormsFonts/Town%20Development%20Department%20(B.P.S.P.)/Final_Notification_CGDCR_2017_PART_II_PLANNING_REGULATION_min.pdf) | Road ≤6 m: 3.0; 6-9 m: 4.5; 9-18 m: half the wider road, max 7.5; >18 m: 9.0 m |

- SP41 also gives: corner island at least 4.5 sq m in urban areas, sides at least 3.5 m; island set back 0.3-0.6 m from the vehicle path; junction lanes normally 3 m, 2.8 m if tight; approach 5.5-7.5 m wide marked as two lanes, 7.5-9 m as three. — [SP41](https://law.resource.org/pub/in/bis/irc/irc.gov.in.sp.041.1994.pdf)

#### Other guides
- UTTIPEC checklist: walking zone 1.8 × 2.4 m high; multi-utility zone min 1.5 m; two-way cycle track min 2.5 m. — [UTTIPEC checklist](https://uttipec.org.in/PDF/Street%20Design%20CHECKLIST.pdf) (snippet only)
- ITDP Healthy Streets checklist (feet): residential walking zone min 7', frontage 2', utility zone 2'; commercial walking zone 13', utility zone 7'; trees per ~1 km: 200 (<100' right of way), 300 (100-150'), 500 (150-200'); bus stop 80' from crossing; no parking within 165' of a major junction. — [ITDP checklist, 2024](https://india.itdp.org/wp-content/uploads/2024/08/Healthy-Streets-Design-Checklist-Feets_Inches.pdf)
- Tender SURE example, St Marks Road: uniform 3 m lanes with 500 mm shy distance each side; other roads had footpaths of 2.0-5.5 m; utilities run under the footpath with inspection chambers. — [Jana USP](https://janauspdev.janausp.org/?p=9513) and [BBMP Kalasipalya sheet](https://site.bbmp.gov.in/departmentwebsites/Eng/pdf/roles/Salient%20Features%20Roads%20around%20Kalasipalya.pdf) (snippet only, project examples, not the standard)

#### Gujarat layout rules (CGDCR 2017 Part II)
Internal road width in m (Table 6.47), residential / non-residential:

| Road length | Layout (first conversion) | Sub-plotting |
|---|---|---|
| Up to 15 m | 6.0 / 6.0 | 3.0 / 4.5 |
| Up to 45 m | 6.0 / 6.0 | 4.5 / 6.0 |
| 45-75 m | 6.0 / 7.5 | 6.0 / 7.5 |
| 75-150 m | 7.5 / 9.0 | 7.5 / 9.0 |
| 150-450 m | 9.0 / 12.0 | 9.0 / 12.0 |
| Over 450 m | 12.0 / 18.0 | 12.0 / 18.0 |

- Common plot (Table 6.50): 10% of site from 2,000 sq m; industrial none up to 5,000, 8% to 20,000, then 1,600 sq m + 5% of the excess; religious, educational, institutional and assembly 20%. Each piece at least 200 sq m, no side under 10 m, corner angles 60° or more.
- Minimum road frontage (Table 6.49): plot 60 sq m → 3 m; 60-100 → 4 m; 100-200 → 5 m; 200-500 → 7 m; over 500 → 10.5 m. Minimum plot 18 sq m with no side under 3 m.
- Dead end: turning circle 13.5 m diameter or a 12 × 6 m "T"; may be waived on a 7.5 m road up to 110 m long.

Source for all four: [CGDCR](https://ahmedabadcity.gov.in/Uploads/FormsFonts/Town%20Development%20Department%20(B.P.S.P.)/Final_Notification_CGDCR_2017_PART_II_PLANNING_REGULATION_min.pdf)

### Inferences
- Store each rule as data: element, condition, min, max, unit, code, edition, clause. Show "passes IRC:86, fails IRC:103 draft" rather than one yes/no.
- When a right of way is too narrow, the tool should say which element breaks first. That trade-off is the real design decision.

### Gaps
- **IRC:103 may have a 2022 edition.** One aggregator says so ([supremetoday.ai](https://supremetoday.ai/search/guidelines-for-pedestrian-facilities)); I found only the 2012 text and an undated draft. Confirm on the IRC site before hard-coding footpath values.
- The IRC copies read here are from law.resource.org. Check for later amendments.
- ITDP's own Complete Streets Design Workbook, Tender SURE Volume 1 and the full UTTIPEC guideline could not be opened (file size, certificate or access errors).
- IRC:35 marking values were not covered, as the tool already does markings.
- CGDCR has been amended since the copy read here (for example the [27 May 2021 notification](https://suratmunicipal.gov.in/Content/Documents/Departments/Towndevelopment/CGDCR2017VM/CGDCR_V_TB_Dated27_05_2021.pdf)). Check the layout tables against the current text.

---

## 4. What formats do authorities ask for?

### Takeaway
Master plans ask for shapefile plus KML plus source files; street work asks for layered AutoCAD plus GIS survey data; subdivision and building permission ask for DWG plus a fixed area statement form. I found no published DWG layer list for Gujarat.

### Cited Findings
| Work | Format asked for | Source |
|---|---|---|
| GIS master plan | All data as **GIS shapefiles and KML**; Word, Excel, InDesign/Illustrator source files; 10-25 colour hard copies | [Namchi-RFP](https://sikkim.gov.in/uploads//tenders/RFP_GIS_BASED_MASTER_PLAN_NAMCHI_PLANNING_AREA_48_20250210.pdf) |
| GIS master plan layers | Named layer groups with fixed classes (section 1D) | [HARSAC poster](https://hsac.org.in/harsac/Upload/AMRUT%202.0%201_20260219153806485.pdf) |
| Street survey | Base map in **AutoCAD, one layer per element**; land use and parking data in GIS or AutoCAD | [SP118](https://law.resource.org/pub/in/bis/irc/irc.gov.in.sp.118.2018.pdf) |
| Street design | Plans in hard copy and electronic; survey data mapped in GIS | [ITDP-ToR](https://itdp.in/wp-content/uploads/2014/08/Terms-of-Reference-for-Empanelment-of-Urban-Designers.pdf) |
| TPS/LAP | Preliminary drawings 1:500/1:1000; survey and final layout 1:500; GIS "desirable" | [MoHUA-LAPTPS](https://tpmanipur.mn.gov.in/media/filer_public/7a/6d/7a6da661-c1b2-4a03-a174-98b426fa9337/guidelines-of-amrut-sub-scheme-laptps.pdf) |
| TPS statement | Form F layout (Rules 21 and 35) | [F-form-26](https://www.suratmunicipal.gov.in/Content/Documents/Departments/Draftschemes/TP26%20ABHAVA/f-form.pdf) |
| GIDC plot subdivision | Sketch of proposed subdivision as **.dwg** | [GIDC](https://gidc.gujarat.gov.in/pdf/Application/Sub-division_v02.pdf) |
| AMC building permission | AutoCAD drawing in .dwg | [AMC procedure](https://ahmedabadcity.gov.in/Uploads/FormsFonts/Town%20Development%20Department%20(B.P.S.P.)/BPSP_PROCEDURE.pdf) (snippet only) |
| Other states' online scrutiny | Fixed PreDCR layers in one DWG; plot layout objects drawn inside the plot polyline | [Kerala PreDCR manual](https://tmc.lsgkerala.gov.in/ml/system/files/2020-05/PreDCR_HelpManual_Kerala_0.pdf) (snippet only) |

- Sources differ on GIS master plan scale: 1:4000 in the geodatabase description, 1:5000 or better in the revision note. — [MP Town Planning](https://mptownplan.gov.in/otherfiles/FORMULATION%20OF%20GIS%20BASED%20MASTER%20PLANS.pdf) (snippet only)

### Inferences
- Export targets that cover every case found: DWG/DXF with a selectable layer map, shapefile, KML, XLSX, PDF at 1:500 and 1:1000.
- Layer names should be a user-editable mapping table, since each authority's list differs and Gujarat's was not found.
- Shapefile and KML need real-world coordinates, so the base map must keep its coordinate system from the survey onwards.

### Gaps
- Gujarat's online scrutiny layer names not found. A sample approved DWG from a local architect would settle this fastest.
- No source confirmed a KML requirement for Gujarat TPS or Gujarat RERA projects.
- Gujarat consultant tenders (original documents) for TPS were not readable, so exact digital submission terms are unverified.
