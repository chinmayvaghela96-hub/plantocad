# The 67 features

Made by `docs/features.py` from `docs/features.json`, the working list of both developers.

| Status | Features |
| --- | --- |
| Missing | 16 |
| Partial | 11 |
| Works, with limits | 39 |
| Works, tested | 1 |
| Waits for somebody outside | 0 |

“Works, tested” needs code, tests and a comparison with reference figures. “Works, with limits” names the limits. Stage: the order of work, 1 comes first; 0 was there before.

## Architecture and building design

| | Feature | Status | Before | Owner | Stage | Needs | What is there, proof and limits |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | Generative floor plans | Partial | Partial | Claude | 5 | 44, 54 | options/: other layouts inside the outer walls of a flat that is there. Missing: from an empty plot and a written brief. |
| 2 | Electrical layout and load | Works, with limits | Partial | Claude | 2 |  | Demand gives the figures of the worked example in SP 30:2011 (lights 6.6 A of 10 A, sockets 28 A of 40 A). Wire currents, factors and resistances were read by eye from IS 3961 (Part 5):1968 and IS 8130:1984. Limits: SP 30:2011, not its later revision. One home on a board, up to 125 A. No short-circuit current, no earthing design, no wires grouped in one conduit, no electric cooking. For review by: A licensed electrical engineer. |
| 3 | Plumbing and drainage | Works, with limits | Partial | Claude | 2 |  | Gives both flows that the handbook SP 35:1987 works out (26 units: 68 litres a minute; 104 units: 165). On random rooms every pipe starts at its fitting, ends at its stack and never gets thinner. Limits: SP 35:1987 is the edition read. No pressure at the taps, no hot water, no vents of long branches, no route of the building drain outside. Speed in the pipes and filling are assumptions. For review by: A licensed plumber or public health engineer. |
| 4 | HVAC design and routing | Works, with limits | Missing | Claude | 3 | 38 | ASHRAE Standard 140: peak cooling of all seven cases tried lies between the published programs, at the same day and hour for the two that were compared; conduction, leakage and moisture by hand; 610 rooms of 52 real plans, half of them between about 125 and 146 W for a sq m; 17 machines on one very large plan found no place and are named Limits: Split machines only: no ducts, chillers or VRF. People, lamps, hours of use and how much a machine loses in the heat are assumed and shown. Neighbouring buildings, curtains and heights are not read. The drain is not drawn and the pipe is not sized: the maker does that For review by: Air conditioning (HVAC) engineer. |
| 5 | Coordinated MEP drawings | Missing | Missing | Claude | 3 | 2, 3, 4, 7 | Nothing. |
| 6 | Vastu check and correction | Works, with limits | Missing | Claude | 2 |  | Directions by hand, best exchange equal to trying all of them, size and light kept Limits: No walls are moved. The 32 door places of the old text are not judged. One home at a time where doors cannot be read. Sources disagree; a consultant may want other rules. For review by: Architect; Vastu consultant if the client wants one. |
| 7 | Structural design integration | Missing | Missing | Claude | 3 |  | Columns are read, not designed. Missing: grid, loads, first sizes by IS 456. Always for a structural engineer. |
| 8 | Interior design | Partial | Partial | Claude | 5 |  | site/fitout.py: toilets and kitchens. Missing: living, bedrooms, dining. |
| 9 | Furniture and making drawings | Missing | Missing | Astra | 4 | 8 | Nothing. |
| 10 | Photorealistic rendering | Missing | Missing | Claude | 6 |  | WebGL model with plain light only. |

## Urban design and town planning

| | Feature | Status | Before | Owner | Stage | Needs | What is there, proof and limits |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 11 | Masterplan generation | Partial | Partial | Claude | 5 | 13, 15, 18, 19 | Cut land into plots and TP scheme. Missing: land use, roads and amenities together. |
| 12 | Zoning optimisation | Missing | Missing | Claude | 5 | 13, 14 | Nothing. |
| 13 | Population and density forecast | Works, with limits | Missing | Astra | 1 |  | Hand examples to rounding; arithmetic, geometric, logistic and cohort balances against laws and second methods Limits: Births, deaths and moves are typed, not modelled; cohort and regional ratio are not on the page yet. No density norm of URDPFI is built in, it could not be verified. For review by: Town planner. |
| 14 | Land use scenarios | Partial | Partial | Claude | 4 | 13, 15, 19 | Land use map with hectares. Missing: scenarios side by side. |
| 15 | Public amenity demand | Works, with limits | Missing | Claude | 2 | 13 | Units and land of ten services for 150,000 people worked out by hand from the printed tables Limits: Norms of 2014 that rest on NBC 2005 and the Delhi plan of 2021; later or state norms have to be typed. Numbers only, no places: how far people walk is feature 16. For review by: Town planner. |
| 16 | Walkability | Works, with limits | Partial | Claude | 3 | 62 | Hand-worked streets; every walk on the built-in map equal to a second program; 35 routes in Surat, Vadodara and Pune against a public walking router: median difference 0.3%, 27 of 35 within 3%. The larger ones go along highways, which that router never uses Limits: Footpath width, lighting and safety are not on the map. Small shops and schools are often missing there. Needs internet for a new place For review by: Transport planner. |
| 17 | Public transport access | Works, with limits | Partial | Claude | 3 | 62 | Index by hand for several mixes, all edges of the levels Limits: How often buses come must be typed. The levels were made for London. No reach by bus yet For review by: Transport planner. |
| 18 | Green space optimisation | Works, with limits | Partial | Claude | 4 | 13, 16 | A street worked by hand; the chosen sets equal trying all combinations in 48 random cases Limits: People are estimated from floor area if not typed. Open land is only what the map knows; who owns it is not known. Quality of a park, trees and shade are not judged For review by: Town planner, landscape architect. |
| 19 | Infrastructure demand | Works, with limits | Missing | Claude | 2 | 13, 43 | A town of a million people worked out by hand; an arithmetic slip in the printed bed example found and not repeated Limits: Amounts for the whole town. No pipes or lines are laid out, industry and bulk users are extra, power is the national aim of 2005. For review by: Town planner, public health and electrical engineers. |
| 20 | Parametric 3D city model | Partial | Partial | Claude | 4 | 54 | Neighbours in 3D from the map. Missing: built from rules, changed by numbers. |
| 21 | Urban growth simulation | Works, with limits | Missing | Astra | 4 | 13, 62 | Ten Indian towns, five of them never used while it was made: on 2010 to 2020 the new building was placed better than by growth along the edge in all ten (overlap 0.31 to 0.40 against 0.16 to 0.29) Limits: Six or seven of ten new squares still lie elsewhere than in reality. Town planning schemes, ownership, prices and new roads are not known. The speed of 2000 to 2010 was too high for most towns For review by: Town planner. Needs from outside: Internet for a new town (free satellite maps, OpenStreetMap, heights). Ahmedabad is built in. |
| 22 | Development potential | Works, with limits | Partial | Claude | 3 | 44 | Three cases worked by hand with and without interest; the break-even price gives zero; paid FSI as in the plot tool Limits: Prices and costs must be typed. No mixed use in one building, no taxes, no rise of prices For review by: Registered valuer, architect. |

## Transportation and traffic engineering

| | Feature | Status | Before | Owner | Stage | Needs | What is there, proof and limits |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 23 | Junction redesign from footage | Works, tested | Works, tested | Claude | 0 |  | Video count, simulation, many designs, report. Being improved: small and far vehicles. |
| 24 | Signal optimisation | Works, with limits | Partial | Claude | 3 |  | Greens against a search of every split; offsets against every pair of offsets with cars that drive; delay against simulated vehicles (7 to 25 % on the careful side) Limits: Fixed times from counts. Right turns through gaps and mixed traffic without lanes are not modelled. Not yet compared with a signal on the street. For review by: Traffic engineer. |
| 25 | City traffic demand forecast | Works, with limits | Missing | Astra | 3 | 13, 62 | Assignment against published and hand worked networks (42 tests); capacities and car units against IRC:106; trip figures against the tables of the survey Limits: Never compared with counts of a real town. Without counts the level rests on the mean speed of such towns, so single roads can be far off. No through traffic, no signals, lanes of most roads are assumed For review by: Traffic engineer. Needs from outside: Internet for a new town (free satellite maps, OpenStreetMap). Ahmedabad is built in. |
| 26 | Pedestrian movement simulation | Partial | Partial | Claude | 4 |  | How long people wait to cross. Missing: people moving, crowding, level of service. |
| 27 | Public transport network simulation | Works, with limits | Missing | Astra | 4 | 25 | The earliest arrivals of two real timetables (Kochi metro and Turku, 29,663 pairs of place and time) agree to the second with a second method. Times put in for stops without one: median 7 s, 95% within 38 s of the real ones, on 49,713 halts of Turku Limits: The open map lacks most buses of Indian towns. Where it says nothing, speeds and gaps are assumed. Riders come from the survey of the ministry, never compared with ticket counts. No fares, no delays, lines are drawn straight between stops For review by: Transport planner. Needs from outside: Internet for a new town (OpenStreetMap, free satellite maps). Ahmedabad is built in, a timetable file works offline but needs the people of the town. |
| 28 | Road safety and hotspots | Works, with limits | Missing | Astra | 2 | 62 | Density, Gi* and the negative binomial fit against independent sums in the tests; every sliding stretch against all whole-metre starts Limits: Shown on invented data only: no real Indian accident list was free to use. It shows where, not why. For review by: Traffic engineer. |
| 29 | Swept path | Works, with limits | Missing | Astra | 1 |  | Swept ring of a steady turn against Pythagoras within 5 cm for three vehicles; mirror and limit cases Limits: Sizes of the vehicles are examples, not IRC design vehicles. Slow speed, flat ground, no slip. Trailers only in the method, not on the page. For review by: Traffic engineer, fire officer. |
| 30 | Road alignment optimisation | Partial | Partial | Claude | 4 |  | Levels are optimised on a given line. Missing: the line itself. |
| 31 | Multi-modal planning | Missing | Missing | Astra | 4 | 25, 27 | Nothing. |
| 32 | Parking demand | Works, with limits | Partial | Claude | 2 | 13 | Hourly sums, busiest hour, spaces and land of worked cases checked by hand; space sizes and equivalents from the printed guidelines Limits: No Indian hourly profile was found, so the hours of a count must be typed; an hour left out counts as full. For review by: Traffic engineer. |

## Environment and sustainability

| | Feature | Status | Before | Owner | Stage | Needs | What is there, proof and limits |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 33 | Room daylight | Works, with limits | Missing | Astra | 2 |  | Closed forms and a slow second integration, see tests Limits: Window heights are typed, neighbours of a plan are not seen, reflections by the split flux method. No Indian norm is judged. Not compared with measured rooms. For review by: Lighting engineer. |
| 34 | Natural ventilation | Works, with limits | Partial | Claude | 2 | 35 | Eleven wall pressures and three airflow results printed in FSEC-CR-163-86 reproduced; 11% below to 1% above what was measured in that house Limits: Steady wind, box-shaped building up to three floors, no warm air rising, shafts count as shut, window heights are assumed. Measured data of one house only. For review by: Building services engineer. |
| 35 | Wind and airflow | Partial | Partial | Claude | 5 |  | Wind rose. Missing: flow between buildings. A screening tool, no certified CFD. |
| 36 | Urban heat island | Missing | Missing | Claude | 4 | 18 | Nothing. |
| 37 | Noise mapping | Works, with limits | Missing | Astra | 2 | 62 | Line source, doubling of traffic and screens against closed forms Limits: German RLS-90 emission: no horns, two-wheelers or autos of their own. Buildings as upright rectangles, flat ground. No Indian field data yet, so use a measured level. For review by: Acoustical engineer. |
| 38 | Building energy | Works, with limits | Missing | Claude | 3 | 33 | Both worked examples of the code itself: RETV 9.46, U value 1.73, openable windows 22.45% and 16.1%, each shading factor; runs on 67 real plans and names every window it could not place Limits: Envelope only: no hourly cooling load and no electricity bill. The edition of 2024 was not available. Side fins and neighbours are not read from a plan, heights are typed. Homes only, no offices. For review by: Energy auditor (BEE) or architect. |
| 39 | Embodied carbon | Missing | Missing | Claude | 2 | 44 | Nothing. |
| 40 | Flood risk | Missing | Missing | Astra | 3 | 41 | Contours and falls exist. Missing: flow paths, depth. Official flood lines need the authority. |
| 41 | Stormwater | Works, with limits | Partial | Astra | 2 |  | Rational method and storage by hand, Manning against closed forms, water balance Limits: Runoff shares and soil are typed assumptions. No rain table of Indian stations is built in. No backwater from the outfall. For review by: Drainage engineer. |
| 42 | Solar potential | Works, with limits | Partial | Astra | 2 |  | Sun and split of light against published formulas; 1,709 kWh/kWp for Ahmedabad is inside the 1,500-1,850 expected Limits: One typical day a month; sun from satellites (NASA POWER, coarse grid). No prices or subsidy rates built in. Not compared with a real plant. For review by: Electrical and structural engineer. |
| 43 | Water demand | Works, with limits | Missing | Claude | 1 |  | Gives every figure of the worked example of the official handbook SP 35:1987 (D-6). The balance agrees with a tank filled minute by minute in 40 random cases. Limits: IS 1172:1993 and SP 35:1987 are the editions read; newer codes may ask for other figures. Fire water has to be typed. No gardens, pools or cooling towers. People in a home and the share of sewage are assumptions the user can change. The number of homes comes from the project, not yet from the open plan. For review by: A public health engineer checks the demand, a structural engineer designs the tanks. |

## Construction and cost

| | Feature | Status | Before | Owner | Stage | Needs | What is there, proof and limits |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 44 | Market-rate BOQ | Works, with limits | Partial | Claude | 1 |  | All 2,578 rates of three official books stand behind their item number in the printed text; the page and the formulas of the Excel give the same total Limits: The newest Ahmedabad book for buildings is of 2023-24; Mahesana 2024-25 can be chosen, and own rates stand over both. A market price of today has to be typed. No foundations, columns, slabs, steel, wiring or plumbing. The typed rates of the change-impact panel are still separate. For review by: A quantity surveyor or engineer has to check it before a tender. |
| 45 | Live cost | Works, with limits | Partial | Claude | 2 | 44 | Preview, bar and cost panel give the same rupee for 6 mixes of materials, books and heights; one change worked out by hand Limits: Walls, finishes, doors and windows: no foundations, columns, slabs, steel, wiring or plumbing yet. About 1 s after a change on one real approval plan. The bar is not shown below 760 px For review by: Quantity surveyor. |
| 46 | Material cost optimisation | Works, with limits | Missing | Claude | 3 | 44, 51 | The answer equals the cheapest of all 200 mixes worked out one by one, for two rate books and 12 sets of limits; differences agree with hand calculations from the printed rates; U of the worked example of Eco-Niwas Samhita reproduced Limits: Walls, plaster, floors and paint only: no concrete, steel, doors, windows or pipes. Savings in the frame from lighter walls are not counted. Labour time and upkeep are told in words, not in money For review by: Structural engineer before the material of a wall changes. |
| 47 | Budget-based design | Missing | Missing | Claude | 5 | 1, 44 | Nothing. |
| 48 | Infrastructure cost | Works, with limits | Missing | Claude | 3 | 19, 44 | Axles of the worked example of IRC 37:2012 (131 million) reproduced; one street worked out by hand; every width, paving and ground priced with two books Limits: IRC 37 of 2012, not 2018. Blocks of 60 mm only, concrete up to 150 trucks a day, one manhole size, trenches up to 1.5 m. No lamps, trees, water or power lines, no bridges. No real tender compared yet For review by: Highway engineer and quantity surveyor. Needs from outside: Price of bitumen (in no rate book), soil test, truck count. |
| 49 | Construction schedule | Works, with limits | Missing | Astra | 2 | 44 | Hand networks and a slow second method Limits: The list of works comes from the user; durations are not yet derived from the cost estimate. Levelling gives a good plan, not the best one. Not opened in MS Project itself. For review by: Site or project engineer. |
| 50 | Phasing and cash flow | Works, with limits | Missing | Astra | 3 | 49 | Sums balance to the paisa, hand cases Limits: Bills equal cost: no margin, tax or interest. No phases of several buildings yet. For review by: Accountant or contract administrator. |
| 51 | Material wastage | Works, with limits | Missing | Claude | 2 | 44 | Cement is the official consumption for each item of the rate book. Mortar share of a wall from cement (0.24) agrees with that from the brick size (0.23). Tile counts equal counts done by hand. Limits: No paint, stone slabs, timber, steel or concrete. Site losses are usual allowances, not measured. For review by: A quantity surveyor. |

## Regulation and approval

| | Feature | Status | Before | Owner | Stage | Needs | What is there, proof and limits |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 52 | Municipal rejection resolution | Works, with limits | Works, with limits | Claude | 4 | 56, 57 | Reads a letter, measures each objection, writes the answer. Tested on written examples, no real letters yet. |
| 53 | Pre-submission auditor | Works, with limits | Works, with limits | Claude | 4 | 56 | Once on 40 unseen plans: of 393 planted wrong sizes 90.1% called wrong, 6.6% shown to look at, 2.3% missed; other kinds 25 of 25. |
| 54 | Multi-state rules | Partial | Partial | Claude | 3 |  | Gujarat in full; Delhi and Maharashtra room checks. Missing: one engine, more states, NBC editions. |
| 55 | Rule updates | Missing | Missing | Claude | 4 | 54 | Nothing. Watching the official pages needs internet. Needs from outside: internet. |
| 56 | Drawing completeness | Works, with limits | Partial | Claude | 2 |  | 36 approved sets never used before: plans of all floors found in every set; 4 of 5 claims of a missing key plan were wrong and led to a fix, after which 2 are left, one of them a title drawn as lines. 9 British sets then read for the first time: every claim of a missing section or elevation was looked up word by word in 4 of them and was true Limits: Reads titles and words, not the drawing itself. Letters drawn as lines are not read. The real sets were from Chennai, none from Gujarat was at hand. Only the list of Gujarat. For review by: Architect or engineer on record. |
| 57 | Rule impact of a change | Works, with limits | Works, with limits | Claude | 2 | 54 | Rules before and after a change on one floor. |
| 58 | Municipal portal | Partial | Partial | Claude | 6 | 56 | PreDCR file with the layer names. Sending it needs an interface of the authority, none is open to us. Needs from outside: authority. |
| 59 | Submission tracking | Missing | Missing | Claude | 3 | 64 | Nothing. |

## Collaboration and exchange

| | Feature | Status | Before | Owner | Stage | Needs | What is there, proof and limits |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 60 | Two-way Revit | Partial | Partial | Claude | 5 | 61 | IFC out, not tested in Revit. Missing: IFC back in with changes, Revit add-in. Needs from outside: Revit licence for testing. |
| 61 | IFC import | Works, with limits | Missing | Astra | 1 |  | On a Revit house that was kept back from the developer, the width and length of all 47 walls are those the file states. In another house the 7 gross room areas agree. A model made by this program opens again with the same doors on both floors. Limits: IFC only, no .rvt. A few curved shapes of curtain walls are left out and counted. Room areas are gross; the net areas a file states can be smaller. The storeys are not stacked into a 3D building by themselves yet |
| 62 | GIS files: SHP, GeoJSON, GeoPackage | Works, with limits | Missing | Astra | 1 |  | Countries, places, rivers and towns of Natural Earth (11,878 shapes) were read and saved in the three formats without a difference. Limits: QGIS and ArcGIS were not at hand to open the saved files. No raster maps |
| 63 | Georeferenced CAD and GIS | Works, with limits | Partial | Astra | 2 | 62 | Projection both ways against published UTM points; known points are found again on turned and scaled drawings. Limits: Longitude/latitude and UTM on WGS 84 only. Old Indian grids (Everest) are not converted For review by: A surveyor has to check the known points. |
| 64 | Shared projects | Missing | Missing | Claude | 3 |  | Nothing. On an office network; outside it needs a server. Needs from outside: server for use outside the office. |
| 65 | Comments and markups | Missing | Missing | Claude | 3 | 64 | Nothing. |
| 66 | Roles and permissions | Missing | Missing | Claude | 3 | 64 | Nothing. |
| 67 | Real-time editing together | Missing | Missing | Claude | 6 | 64, 66 | Nothing. Needs from outside: server for use outside the office. |
