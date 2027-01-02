# plan2cad

The drawing work of an architect's or road designer's office, from first sketch to 3D model:

* **Floor plan** (`/plan`): a PDF, DWG, DXF, scan or phone photo becomes a clean, layered,
  true-size CAD drawing with sizes, tags, room areas and schedules, a set of sheets to print, a 3D
  model for SketchUp (DAE) and Revit (IFC), and an Excel sheet of quantities.
  In the same page the plan can be **edited** by mouse, by typed sentences or from a **marked
  print**, checked for mistakes, changed to answer an **objection letter**, or laid out anew.
* **Lane marking** (`/marking`): a road drawing that shows only kerbs gets its lane lines, arrows,
  stop lines and box marking as DWG, DXF or PDF, with quantities.
* **Junction** (`/roads`): pick a junction on the map, test it with traffic, let the tool search for
  a better design, and take the drawing, the 3D model, a client report and quantities.
* **What may be built** (`/plot`): margins, floors, area, parking and cost of extra FSI for a plot.
* **Worth of a plot** (`/worth`): which use pays best, what is left for the land, and what happens when
  prices fall. With your own prices.
* **Plot layout** (`/layout`): land cut into numbered plots with streets and a common plot.
* **Parking layout** (`/parking`): the most cars on open ground, stilts or a basement, with the ramp.
* **Land use map** (`/landuse`): every piece of land coloured by its use, from an address or plots.
* **Survey map** (`/survey`): a list of measured points becomes contours, cut and fill and 3D ground.
* **Road design** (`/highway`): a survey and a line become a road with curves by IRC, long section, cross
  sections, setting out table, earthwork and a 3D model.
* **Street design** (`/street`): footpaths, cycle tracks, trees and lanes for a given width.
* **Compare drawings** (`/compare`): every change between two versions, in clouds and as a list.
* **Studies**, each one page with a drawing, checks, tables and a file to take away:
  * City: people (`/people`), the schools, beds and water they need (`/needs`), town planning scheme
    (`/scheme`), map files (`/gis`), noise of a road (`/noise`), accidents (`/accidents`).
  * Money: what the walls, finishes, doors and windows of a floor cost by the official rate books of
    Gujarat or your own rates. The sum stands in the bar, follows every change, and a typed change
    says what it costs before it is made. Foundations, frame, steel and pipes are not in it yet.
  * Money: what the streets of a plan cost, with layers by the Indian road codes, quantities and
    official rates (`/streets`).
  * Walking and buses (`/walk`): the real way along the streets to schools, shops, parks and stops, what
    lies within 300, 500 and 800 m on foot, and the level of public transport (London's method).
  * Green within a walk (`/green`): which houses have a park near along the streets, the park area for each
    person, and the places where new parks would reach most people.
  * Buses and trains (`/transit`): how far people get from a place in 15 to 60 minutes, how full the vehicles are and
    who gains from a new line. Lines come from the open map, which lacks most buses of Indian towns, or a GTFS file.
  * Traffic of a town (`/demand`): the busiest hour on the main roads from where people live and work, for today or a
    later year, with a road made wider or closed. It can be fitted to counts. Without counts it is an estimate.
  * Growth of a town (`/growth`): learns from free satellite maps how a town grew from 2000 to 2010, tests itself on
    2010 to 2020 and shows where new building is likely.
  * Traffic: signal timings and green waves (`/signals`), swept paths (`/swept`), shared parking
    (`/spaces`), storm water (`/storm`).
  * Building: water and tanks (`/water`), heat through walls and windows by Eco-Niwas Samhita 2018
    (`/energy`), the cooling of every room with its air conditioner and pipe (`/cooling`), solar panels (`/solar`), days and money (`/schedule`), is the set complete (`/complete`).
  * Structure (`/structure`): a first concrete frame for a plan, with columns, beams, slabs, footings and their
    steel, by IS 456, IS 1893:2016 and IS 13920:2016. A structural engineer must check and sign it.
  * Rooms: daylight (`/daylight`), wind (`/air`), vastu (`/vastu`).

What is finished, what is partial and what is missing stands in `docs/FEATURES.md`, every fault that was
found in `docs/ISSUES.md`.

No AI service or API key is used. Uploaded files are not stored.

## Run

```powershell
.venv\Scripts\python -m uvicorn plan2cad.server:app --port 8010
```

Then open http://localhost:8010.

## Setup file for other people

```powershell
.venv\Scripts\python installer/build.py
```

makes `dist/plan2cad-setup.exe` with Python, the libraries, SUMO and LibreDWG inside. It installs for one
user, without an administrator password, and opens in a window of its own on `127.0.0.1` only (port 8710 to
8719). `installer/check.py` uses every tool of the installed program once. `installer/guide.html` is the
page to send with it. A newer setup replaces the older version. The uninstaller removes by name only what
the setup wrote; the window's own data stays in `%LOCALAPPDATA%\plan2cad`.

The file is not signed, so Windows warns on the first start. To sign it, buy a code signing certificate
in your name and give its thumbprint: `$env:SIGN = "<thumbprint>"` before the build. LibreDWG is GPL-3.0 and SUMO is EPL-2.0: both
run as separate programs, and the setup puts their licences and the source of LibreDWG in `licences`.

## Licence keys

Off until the owner turns it on, so the program is free to use. Before the first sale, once:

```powershell
.venv\Scripts\python installer/licence.py start
```

This makes `plan2cad-owner\secret-key.pem` in the user's own folder, outside the project, and turns the
check on. Copy that file to a pen drive: without it no more keys can be made. Then build the setup again.
A customer has 30 days free and then needs a key, made with:

```powershell
.venv\Scripts\python installer/licence.py make "Name of the office" --until 2027-12-31
```

Without `--until` the key has no end. With `--computer` and the code from the customer's first page it works
on that computer only. Keys are checked on the computer itself, without the internet, so a key that was
given out cannot be taken back before its last day. The check stops honest copying, not a determined
programmer: the program is Python and can be changed.

## Use

Drop any file on `/` and the right tool opens. Two versions of a drawing open the compare tool.
DWG files need [LibreDWG](https://www.gnu.org/software/libredwg/) (GPL-3.0) in `tools/libredwg/`. It is
run as a separate program and is not part of this code.

## How accuracy is protected

* Lines are read from the PDF's own coordinates, never from a picture of it. Scans are different, see
  below.
* The scale comes from the sizes written on the plan. At least three must agree on one scale;
  otherwise the user is asked for a known size. A printed scale note alone is used but marked as
  not proven. With several scales on a sheet the one in the floor plan's title counts, or the one
  that belongs to the paper size ("1:50 at A1, 1:100 at A3"). "1:100 @ A3" on a page of A1 is
  corrected. A scale bar counts as well; when bar and note agree the scale is proven.
* A size written in two systems ("5.05 [16'-7"]") counts only when both say the same.
* On coloured presentation plans, where walls are filled shapes without size lines, the scale comes
  from the room sizes written inside the rooms ("BED ROOM 12'-0" x 16'-0""). They must fit the
  empty space between the wall faces and agree with each other.
* Some CAD programs plot letters as tiny lines. When a page has no text at all, the letters are read
  like on a scan and the page says so. They are used only where they match the measured lines.
* A set opens at its first page with a floor plan, not at the cover.
* On a sheet with many drawings each is read by itself. The titles below them tell floor plans from
  sections, elevations and site plans.
* Every written size is compared with its line, and room sizes with the rooms the walls form.
  Differences, unexplained wall gaps and doubtful doors are listed for the user to check.
* A DXF that is uploaded keeps its geometry untouched; only layers are changed. When it names no
  unit, or one that makes the building an impossible size, the unit is guessed and the page says so.

## Scans and photos

Two small networks of our own (1 million weights each, running on the processor; their answers are
averaged) find walls, doors, windows and
door swings. Text is read by RapidOCR. The written sizes then decide the scale and move the walls to
exact positions; walls without a written size are measured on the picture and can be some
centimetres off, and the page says how many there are. When fewer than half of the written sizes
agree, the page asks for one known size.

Faint pencil sheets are made darker first, normal ones are left as they are (`paper/clean.py`). A
building turned on the sheet, or with slanting or round walls, is traced in each of its own directions
(`paper/trace.py`); a round wall becomes short straight ones.

Weak spots: dark or stained old drawings, very small plans on a large
sheet, plans without written sizes. Furniture is not traced.

## Marking

Added automatically in millimetres or feet and inches, each on its own layer:

* `A-MARK-DIMS`: up to three rows of outside sizes on each side (openings, walls, overall) and the
  inside size of rooms that have none written. They are real CAD dimensions, so they stay editable.
  The parts of a row always add up to its overall size.
* `A-MARK-TAGS`: door and window tags. Tags already on the drawing are kept and reused.
* `A-MARK-ROOM`: carpet area of every closed room.
* `A-MARK-SCHD`: door and window schedule. Widths are measured openings between walls. Heights and
  sills are standard values, because a floor plan does not show them.

## Whole buildings

* The floors of a set, or of one sheet with several plans, are found by their titles ("GROUND FLOOR
  PLAN", "LEVEL 02"). "TYPICAL 1ST TO 4TH FLOOR" is built four times; stilt floors and basements go
  below. Plans that touch each other on the sheet are taken apart. Floors can also be added one file at a time, renamed, moved and repeated.
* They are stacked by walls that stand over each other, lift shafts and small rooms such as toilets.
  When the match is not certain the page says so and the floor can be moved by hand.
* The page shows the building in 3D, floor by floor, and gives it as one DAE with a group per floor.
* The same model comes as IFC2x3 for Revit and ArchiCAD: walls with openings, doors, windows, slabs,
  stairs, railings and rooms on their storeys (`ifc.py`). It was checked with IfcOpenShell, not in Revit.
* Stairs are built from their drawn lines: every step at its place, landings up to the wall, and the
  slab above open over them. Two flights drawn as one with a handrail between them are split. The
  words UP and DN or an arrow give the direction; with only the word STAIR the page asks to check it.
  A stair with too few or too many steps for the storey height is reported and left out.
  The far face of a wall is not counted as a step, a row goes on past one cut line, and a turn drawn with two
  corner lines only has its steps (194 practice floors: 382 staircases found before, 385 now, none lost).
* Flights may be slanted, get narrower, or turn round a lift in three parts. A stair without any
  word is built only when its steps, width and landing are all believable, and marked as a guess.
* Where a neighbour owns the other half of a wall, only its inner face is drawn. It gets the usual
  thickness on the outside. Walls round the plot are made 1.5 m high.
* When the walls are filled solid, only the filled shapes are walls. Beams above or sizes drawn on
  the same layer are not. Columns thicker than a wall are built as drawn.
* Two thin lines from a wall to the frame of a door are a partition, also when they are drawn with
  the furniture.
* A dashed outline over the building is built as a roof slab; this can be switched off.
* Balconies, terraces, decks, open spaces ("BELOW LOUNGE", "VOID") and lift shafts are found by name.
  The size written next to the name says which lines are meant.
* Railings stand at open edges, as thick as drawn; a wide band is a low wall. Plain roofs get none
  unless the plan shows one.
* Room sizes written on the plan are measured again in the finished model, and the page tells how
  many agree within 20 mm and lists the others to look at. They are measured as on site, straight across from
  wall to wall (`measure.py`), so a room with a bay counts too. In an open room one end may be where another
  wall ends. A size written with one decimal (1.3x0.9) may be 50 mm off. Sizes of things that are no rooms,
  such as tanks, manholes and gates, are not counted.
* **Check against the drawing**: each finished storey is laid back over the lines it came from. The
  page gives a share for each floor (written sizes, floors under named rooms, wall faces on drawn
  lines, double lines that were missed, doors and windows in walls) and lists the doubtful places;
  a click shows the place. It finds mistakes of the reading, not mistakes of the drawing.
* Assumed, because plans do not show it: the same height for every storey, a slab of 10 cm, a flat
  roof, railings of 1 m (can be changed) and of 5 cm where none is drawn.
* Winding stairs: the lines that fan out round the inner corner are steps too (`winding.py`), between two
  flights, before the first or after the last, and all round one point in a spiral stair, which needs a
  word like UP or STAIR beside it. A flight cut by a break line stays one flight.
* Pipe shafts and ducts are closed by walls (`shafts.py`): as thick as drawn where the second face is on the
  plan in another pen, else 100 mm, with a note that says how many sides that was.
* The edge of a balcony of a written size is its railing (`balconies.py`), also when it is drawn in the pen
  of the walls: up to 12 cm wide, or 26 cm where the plan says handrail or parapet. With such a word a thin
  edge just outside the written size is a railing too, if open air is behind it and no door is in it.
* A written size is a clear size (`written.py`). Where all four sides of a room are drawn at that distance,
  no wall reaches into it, and a room that is always closed (toilet, bedroom, classroom, lift, shaft)
  gets the walls whose two faces are drawn, with the doors and windows marked in them. Nothing is added
  across an opening or behind a single line.
* Not modelled: steps outside the house, sloping roofs and pergolas.

## Sheets and quantities

The PDF and DXF sheets hold the plan, elevations, sections, schedule and an area statement in the
order of Form 6A of the Gujarat CGDCR 2017. Heights are standard values. Lines the tool cannot know
(plot area, deductions, permitted FSI) are left to fill in. This is no proof that a design meets the
rules. The Excel files hold measured amounts and formulas; the rates are empty for you to fill in.

## Lane marking

Lanes, edges, arrows, stop lines and boxes are worked out from the kerbs alone. Kerbs do not show
which streets are one-way, so click a road to change it. The kerb layer and unit are recognised or
can be chosen.

On a PDF sheet that is plotted from CAD with the road painted in colour, the painted surface is the
road, and no kerb layer is needed. Strips that show one long road in pieces are joined where they
overlap. The CAD file is in metres and keeps the names and colours of the sheet's layers. Zebras the
designer drew are used. Landscape sheets cannot be converted yet.

A sheet of sections, a street or a lake cut open, is found by its ground line. The size comes from
the written widths, or from at least three written levels, never from the printed scale. If neither
fits the drawing, the sheet is refused. In CAD it is in metres and the height is the true level.
Widths, totals, levels, slopes or a scale that do not match the drawing are listed. If a sheet writes
only levels, lengths use the same scale, and the page says so. A street can become a 30 m 3D piece.

## Plots, layouts, streets and surveys

The code is in `plan2cad/site/`. Building rules (`rules.py`) hold Gujarat's CGDCR 2017 as amended up
to November 2026, Maharashtra's UDCPR (to 30 January 2025, city and smaller town) and Delhi's plotted
houses, each with its table or clause. The Gujarat changes come from the state's own list at
townplanning.gujarat.gov.in, checked in December 2026, with the rules for hotels and head offices
(September 2024) and industrial parks (September 2025). `tests/test_rules.py` compares them with the
printed tables. Not covered: gaming areas (rules of September 2024), Maharashtra's congested areas and
its changes after January 2025 (tourism hotels, sport, slums, Navi Mumbai parking). Check the current
local text before use.
"My own numbers" is for every other place. Street widths follow IRC 86, IRC 103 and IRC SP 118.

Contours and volumes come from straight triangles between the measured points. Levels that stand out
are left out and shown, and so are parts of the land without any points. Volumes are for making the
whole land flat at one level.

`/scheme` makes a town planning scheme from village plots: roads, gardens, public plots and one final
plot per owner with the same share of land, plus Form F. The maths of Form F gives 123 of 124 rows of
a printed scheme (Surat 26) exactly and one within a rupee. Land values are the user's to enter.

## Road design

`/highway` takes a survey and the line of a road: corner points, a CAD line, or survey points coded CL.
A measured line is turned into straights and bends by least squares. `site/curves.py` holds the rules of
IRC 73 (2023), IRC 86 (2018) and IRC SP 23: radii, slope in bends, transitions, extra width, gradients
and the length of level curves for the sight a driver needs to stop. The level is searched for the least
earthwork within those rules. The first and last level stay those of the ground, so the road joins what
is there. `tests/test_highway.py` checks the printed tables, volumes worked out by hand, and drives every
kind of road to see that nothing 15 cm high is hidden within the stopping distance.
Not done: road layers by traffic and soil, drains, culverts, junctions, walls.

## Parking layouts

`/parking` takes the outline of a level with its columns and cores (DWG, DXF, PDF) or typed sizes. It
tries every place for the lanes in the main directions and keeps the layout with the most cars that can
all reach the gate, 1 to 6 seconds a level. Sizes follow section 21.2 of the CGDCR: spaces of 2.5 x 5.5 m,
lanes of 5.5 m, two wide spaces for every 25 cars, loading for shops, ramps of 1:7. `tests/test_parking.py`
checks each layout by geometry alone: nothing overlaps, every car has a lane to the gate. Car spaces stand
at right angles or along the lane, never slanted. The tool does not check the way of a turning car in a ramp.

## Land use maps

`/landuse` colours the land around an address by its use. Schools, parks and other sites come first, then
each building with its yard, then the wider areas of the map. What the map does not know stays white and
gets a number: click it, or write the use into the Excel list and add the list again. With a drawing of the
plots, the list (Plot, Use) or the words inside the plots give the use. The shares are compared with table
5.2 of the national URDPFI guidelines. The map is OpenStreetMap; streets are drawn with their usual width.

## Site analysis

`/site` makes five sheets from an address: surroundings with the nearest places and the distances of the
CGDCR (river, lake, power line, railway, monument), shadows on the shortest day with the hours of sun on
the plot, sun path and sun on each wall, wind roses with heat and rain, and height lines. The neighbours
within 200 m come as blocks for SketchUp. No key is needed: the map is OpenStreetMap (ODbL, name it on
every sheet), sun, wind and rain are NASA POWER, heights are the open terrain tiles, airports are
OurAirports (public domain). Only the place searched for leaves the computer. Heights from space are
several metres wrong and show only the shape of the land. `site/sample.json.gz` is one stored place for
the example and the tests, and is OpenStreetMap data under ODbL.

## Rule check

`/rules` checks a floor plan against Gujarat's CGDCR (floor height, light and air of every room, stairs,
front door, way to the stair, and with the plot size also margins, FSI, height and floors) and returns
a corrected plan: windows wider or added, ventilators, partition walls moved, a new stair, fewer floors.
Room sizes come from NBC 2016 Part 3 as advice, because the CGDCR gives none. A correction counts only
if the new plan passes the same check again. What cannot be put right without a new design is said.
Heights of windows are typed, since a plan does not show them.

## Approval drawings

`/approval` makes the set for a building permission in Gujarat from the floor plans and the plot:

- Site plan with margins, building line, gate, cars, drain, water, tank and percolation.
- Key plan at 1:8000 from OpenStreetMap, if the place is typed.
- Every floor and the terrace, four elevations and two sections, one through the stair, at 1:100.
- Landscape plan with trees, boundary wall and gate.
- Form 6A, on a sheet and in Excel, with "to fill in" where only the land papers know.

`site/permit.py` follows Schedule 4a (list of drawings), Schedule 5 (colours) and Form 6A of CGDCR 2017.
Floors are laid on each other by their corners and stairs. The building goes to a place inside its margins
where the cars fit and windows keep a metre from the neighbour, or where you type it. The plot can be a
drawing of any shape, with one or more roads. Stilts are possible. Papers and facts still missing are listed.

**The file for the online portal.** Gujarat checks drawings with AutoDCR, which finds each thing by its
layer: closed outlines for plot, floors, rooms, doors, with a name inside, in metres. `site/portal.py`
writes such a DXF (with a DWG copy, a list of areas and a note in one ZIP). The names come from the guides
of four authorities with the same system (Rajasthan, Hyderabad, Navi Mumbai, Pune); Gujarat's own is not
online. Give a drawing made with the authority's PreDCR program as the template and its names are used
instead; what it lacks is reported. It has not been tried on the real portal. Drains, water, trees and tank are a proposal for the engineer. Plinth, slab, parapet and window heights are assumed and
written on the sheet.

## Drawing check

`/audit` looks a floor plan over by rules (`site/audit.py`): written sizes against their lines, rows of
sizes against the whole, written room sizes and areas against the walls, names used twice, rooms without
a door, doors that hit each other, door marks with two widths, open corners, crooked walls, unequal
steps, misspelt and overlapping words, and in a DXF or DWG also units, layer 0, typed-over sizes and
double lines. A finding is a mistake only when the drawing contradicts itself and the sizes around it are
right; everything else is a question. Up to four floors of one file are compared with each other.

## Updating a set of drawings

`/update` takes the old and the new version of a base drawing (DWG or DXF: a floor plan, a road, a layout)
and up to twelve other CAD drawings made on it. `update.py` compares the versions object by object, finds
the old objects in every drawing (shifted, on other layers, in a block, several copies side by side) and
exchanges them. Symbols on a moved wall go with it, wires keep both ends, sizes are taken again. What
cannot be decided is asked. From a floor plan the working drawings, detail sheets, quantities and the 3D
model are drawn again too. Everything comes as one ZIP with marked PDFs. PDFs cannot be updated.

## Detail sheets

`/details` reads the rooms of a floor plan and draws a sheet for every toilet, kitchen and stair, and
one electrical layout. Fittings on the plan are kept; empty rooms get a proposal that keeps doors and
the floor before each fitting free. Heights and depths follow IS 2064:1993, room sizes NBC 2016 Part 3,
stairs CGDCR Table 13.2. Floor slope, depth of the sunken slab, loads and breakers are usual values, and
the switch heights come from a copy of the CPWD specification, not the original. Each sheet says so.

## Changing a plan

*Edit* on `/plan` opens the editor (`edit/`). Every way of changing a plan ends in the same few checked
steps, so what follows holds for all of them:

* Each wall, door, window and text keeps its number. Walls that meet move together, doors stay in their
  wall, sizes, areas and schedules follow. A change that would overlap something, or break a wall the user
  locked, is refused with the reason, and nothing is changed.
* A change is shown before it is made, with what it does to areas, light and air by rule, quantities and,
  if the user typed rates, cost. No rates, no cost.
* Undo, redo, named versions and a save by itself after every step. The uploaded file is never touched.
* Places the software is not sure of are marked and can be confirmed or corrected.

**By sentence.** "Make the kitchen 300 wider and move its door to the left wall." Rules only, no AI service.
If more than one thing fits, it asks. On 280 sentences about real plans it did 230 and did none wrongly;
the other 50 it asked about or refused. In a closing run on 120 sentences written by another AI model
and never seen before, 116 were right, 3 were asked or missed and 1 was done wrongly without a word.

**Marked prints** (`marks/`). A photo, a scan or a PDF with comments of the open plan. The picture is laid on
the plan, the pen is told from the print, and circles, arrows, crosses, lines and words become changes that
the user looks at first. When the plan came from a PDF, the photo is compared with that very page, so
coloured prints work too. If the place is not certain, the user clicks a few corners. Unclear words and
marks that fit two things are questions. The report (Word, PDF, Excel) shows each mark with its picture,
what was read and what was done.

**Objection letters** (`site/letter.py`). A letter, PDF or scan of the authority is split into its points; each
gets a subject, the figures in it, the rule it cites and the place on the plan. The rules are those of
`/rules`, with their version. A correction counts only if the changed plan passes the check again. The answer
sheet and the list for handing in again say which points are done, which need a paper and which only a
person can answer. The software does not promise an approval.

**Other layouts** (`options/`). For a flat, the rooms are laid out anew within the same outer walls, with front
door, shafts and locked rooms kept. For a plot, several building shapes; for land, several ways to divide it.
The user orders what matters: usable area, light, air, privacy, way through, cost, reach by wheelchair. A layout
without a way to every room is not shown; rules that a layout does not keep are listed with it, beside
those of the plan today.

## Junctions

`/roads` takes a junction from OpenStreetMap, lets the user correct its sizes and traffic, compares
up to three layouts in a traffic simulation and draws the chosen one in CAD, in metres.

* Needs [SUMO](https://eclipse.dev/sumo/) (EPL-2.0), installed separately and run as a program.
* The map rarely holds lane counts or widths. Such values are marked as guesses until corrected.
* A road of an option may get a new street: the width is typed and the street tool (IRC 86) gives
  the lanes, median and sides, which are then drawn, simulated and counted. `/street` leads here.
* `live.py` reads the speeds of this moment from TomTom with a key of your own, from
  `PLAN2CAD_TOMTOM_KEY` or a file `tomtom.key` beside this README (never in git or the setup). The page
  never sees the key, and offers the speeds only if there is one. It gives speeds, not vehicle
  numbers. Nothing else here needs a key.
* The traffic shown first is invented. Real use needs a count on site, by hand or from a video.
* **Count from a video** (`count.py`, `static/count.js`): the user draws a line across each road on the
  first picture. Every vehicle is found five times a second, followed, and counted when it crosses a
  line; the line where it leaves gives its turn. A picture of all that passed a line, with a mark on
  each counted vehicle, lets the user check the result. All on this computer, about 2 to 4 minutes of
  work per minute of video on a 2019 laptop. Under 15 minutes of video the page warns.
  - A short line means a road far away: that part of the picture is looked at a second time from nearer,
    the far roads by turns. On 1080p pictures shrunk to a third, a closer look at every part finds 88%
    of the vehicles instead of 74%, and as much of what it marks is right.
  - Tested on **one** real clip only: 134 seconds of a crowded junction in Cuttack. The near road: 74
    counted, 76 by hand. Matched one by one, 68 of the 76 were found, so the total is right partly
    because misses and extras cancel out. A packed far road in shade: 26 of 37 found, 24 without the
    closer look. There the vehicles hide each other, so film such a road from higher up or nearer.
  - The settings were chosen while looking at that same clip, so expect somewhat worse elsewhere. Night,
    rain and a full hour are untested.
  - The finder is DAMO-YOLO-T of [UVH-26](https://huggingface.co/iisc-aim/UVH-26) (Indian Institute of
    Science; model Apache-2.0, pictures CC BY 4.0). On 150 of its own validation pictures it finds
    90% of the vehicles and 85% of what it marks is right.
  - Films from a drone that looks straight down have a finder of their own, trained here on the Songdo Vision
    pictures (Korea, CC BY 4.0) and UIT-Drone (Vietnam, CC BY 4.0). The page finds out by itself which kind of
    film it is, or you say so. On 60 Indian drone pictures never used in training or for a choice
    (DRASHTI-HaOBB, 2,644 vehicles, this count run once, 2 January 2027) it found 71.3% of the vehicles in a
    single picture with 83.8% of its marks right, as the page is set. The version before found 56.9% at 86.5%.
    Set looser it finds 86.3% at 57.5%. Cars 96%, buses 71% (only 21), two-wheelers 67%, auto-rickshaws 52%,
    trucks 40%, so count the last three with care. The kind was right for 88.5% of those found.
    In a film a vehicle is seen many times, so a count should miss fewer, but no whole drone film with a hand
    count has been tested yet. People are not counted from straight above: tried, and it does not work yet.
    Which kind of film it is was told right for 22 of 25 Indian drone pictures and for all of 79 street photos;
    in doubt it takes the roadside, and the page always lets you say it yourself.
* Drivers keep left. Following gaps are set so that a 7 m approach passes about 740 PCU per hour of
  green per metre, near the published 720. Nothing is calibrated against a real junction, so results
  only compare options. An option is called better only if it wins in all three random
  runs. An option that jams completely is run once.
* Beside flyovers and wide divided roads the map reading can miss one direction; the page says so.
* **From a video to a new design.** After the count the user gives two known lengths, and the film is laid on
  the map. Kinds of vehicles, turns, queues and people on foot come from the film; the simulation is then
  fitted until its queues and standing times are those of the film. Numbers from the film and numbers from the
  simulation are kept apart in every table. People far away are small: only about four in ten are found, so
  their number is written "at least". They are found with D-FINE-S (Peng et al., Apache-2.0, trained on COCO).
* A junction can be changed by sentences as well. Of 100 sentences never used before, 97% were
  understood at the first run and none was done wrongly without a word.
* The best-design search changes control, signal timing, lanes, free left turns and corner size, one
  step at a time, and keeps what cuts delay. It lists what is wrong today, what changes and which
  roads get slower. If two designs are close, the one that needs less land wins.
* Traffic can be raised by a yearly growth to test the design for a later year.
* Roads that split at a very sharp angle, such as slip roads, are not laid out; the nearest proper
  junction is taken and the page says so.
* The drawing is a concept, not a survey. Map data (c) OpenStreetMap contributors, ODbL. Map pictures
  come from the public OpenStreetMap server, which is for light use only.

## Check it

```powershell
.venv\Scripts\python -m pytest
.venv\Scripts\python tests\score.py 10
```

`tests/test_count.py` checks the video count on made-up paths and a drawn film.
`tests/test_roads.py` checks road widths, corner radii, stop lines, CAD sizes and that simulated
vehicles stay on the drawn road.

`tests/score.py` converts random plans with known answers and reports the errors. These plans are
made by our own generator, so they do not show how well real drawings convert. `tests/test_marking.py`
checks every size, area and count against houses whose rooms are known, and
`tests/test_real_habits.py` covers habits found on published real plans.

`tests/test_paper.py` and `python -m tests.score_paper COUNT START` do the same for photos and scans.

## Training the paper model

Needs the `train` extras. Everything lands in `training/sheets/`, which is not kept in git.

```powershell
.venv\Scripts\python -m training.scans
.venv\Scripts\python -m training.train run --minutes 200 --steps 10000
.venv\Scripts\python -m training.contest saved.fourth.pt saved.fifth.pt --blend
.venv\Scripts\python -m training.train export --nets saved.mean45.pt
```

`training.contest` scores saved nets, alone and averaged, on drawings that none of them has seen.
The net in the app has the mean weights of the fourth and fifth training: 0.672 mean overlap, the
one before had 0.632. On real old scans the two are about equal by eye. `--nets` with more files
averages their answers instead; without it the last save is written.

`--real` trains on layouts of real flats only (sheets from 100,000 and 250,000 on) and leaves the
invented houses out. `--threads 2` keeps the computer usable meanwhile.

`--fresh` starts again from the last weights with a new learning rate. Practice sheets are drawn from
our own plans and from [Modified Swiss Dwellings](https://zenodo.org/records/17294451) (van Engelenburg
et al., CC BY 4.0); a part are scans of the Historic American Buildings Survey (public domain).
Sheets from 400,000 on are homes of [ResPlan](https://github.com/m-agour/ResPlan) (The ResPlan Authors,
data CC BY 4.0), drawn the way Indian approval plans are drawn (`training/official.py`). `--plans` adds
crops of real approval plans that the Chennai Metropolitan Development Authority publishes. They come
without a licence text. The model keeps weights only, no plan, and the plans are not in this repository.
A quarter of the projects is held aside and never trained on.
The other half of those scans is never trained on. Lane marking uses rules only, checked against
road data of the Singapore Land Transport Authority (Open Data Licence).

## Tested on files never used before

Counted at the first run on files that were locked away while the tool was built (December 2026).
Results were judged by scale, by comparison with the source file and by eye, not by a survey.

| Files | Result |
| --- | --- |
| 13 CAD plans | 13 open and export; 12 give rooms, 10 of them with doors and windows |
| 10 of them printed to PDF and read back | 10 scales right (4 were given one size); 76 to 100% of the walls, 8 plans over 90% |
| 8 Indian approval sheets | 7 read, all 7 scales proven from up to 588 sizes; 1 refused, since mended |
| 5 British and Australian PDFs, 7 pages | 7 scales right |
| 25 more Indian approval sheets and layouts, picked at random | 25 open, 25 scales right, 24 of them proven from the sizes. Seven looked at closely: floors, names and sizes right; doors and windows drawn as ticks with a tag were missing on three and two parking floors were cut short, since mended. Four layouts are recognised as land, not as a floor plan |
| 1 Indian and 3 British files from other sites | 1 plan read, its scale only assumed; 3 with no plan on the first page |
| 1 real land survey of 1,559 points | road of 432 m designed, all sheets made |
| 1 presentation with small pictures of plans | no scale; asks for a size |
| 15 real scans | 12 read, 6 of them with the mended version; 3 stopped with an error, since mended |
| 16 invented photos and scans | 16 sizes within 1 mm; 86 of 87 doors, 107 of 107 windows |
| 33 more drawings from India, Britain and Australia: towers, hospitals, a school, houses; 48 pages | All 48 open. At the first run many floors were cut short: a hospital wing lost, British first floors missed, hospital sheets with neither scale nor sizes had to ask for one. Since mended: 43 pages have a scale and a plan, 1 is a land layout, and 4 (three of them pictures) still ask for a size |
| 27 buildings made of them in 3D | All 27 built, 127 floors, from a semi-detached house to a tower of 16 floors, 49.6 m high, and an estate of 156 x 187 m. An independent IFC reader opened all 27 files, and the volume of every wall was compared with exact arithmetic: 1 of about 80,000 walls had a door or window that was not cut properly. On 7 plans it is not certain that the floor stands exactly over the one below, and the page says so |
| 5,774 room sizes written on those plans | 87% agree with the 3D within 20 mm (72% before pipe shafts, railings and closed rooms were mended on these same plans). Many of the others are not drawn at that size anywhere: on four hospital sheets that holds for most of them |
| 16 more approval plans, picked at random by number, whose drawings were never looked at; 21 pages, 43 floors, 800 sizes | 86% agree within 20 mm (685), 75% with the version before (598). 31 of the 87 sizes gained come from a better check (rooms with a corner cut off, sizes written beside a narrow shaft), 56 from a better model. 15 pages got better, none worse. Measured twice: a rule for handrails came after the first time and cost 2 sizes; nothing was tuned to win them back |
| 17 junctions | 16 laid out, 1 refused for too sharp an angle |
| 28 more plans with 2,015 written sizes | 94.1% agree within 20 mm (1,897), 84.4% with the version before |
| 300 real flats from Switzerland (Swiss Dwellings), once, 4 seconds each | 97.7% got at least one layout that passes every check, half of them five or more |
| 23 flats on real plans | 8 were refused because no front door was found; of the other 15, 10 got a layout (31 layouts in all), 5 got none; 8 to 13 seconds each |
| 19 invented objection letters of a kind not used before | 96.9% of the points split right, 74% given the right subject, 84% of the figures right, 2 figures wrong |
| 192 marks drawn by hand-like pens on 6 sheets, then photographed askew by a simulated phone; once | Simple plans: 69% right, 3% asked with the right answer offered, 15% left to the user, 6% wrong but flagged, 4% missed, 1% wrong without a word. Busy coloured approval sheets: 45% right, 7% asked, 16% left to the user, 10% wrong but flagged, 14% missed, 5% wrong without a word. 3 marks were invented by the software |
| 96 marks by pens and real handwriting samples kept aside, on 6 unseen floor plans, photographed askew by a simulated phone; once, 1 January 2027 | 61% right, 2% right but refused by the plan, 16% asked with the right answer offered, 2% asked without it, 9% left to the user, 4% missed, 2% wrong but flagged, 2% wrong without a word (2 marks). 1 mark was invented. Sizes written beside doors and windows are the weak spot: 3 of 17 went right straight away |
| Mistakes planted in plans, for the drawing check | real plans: 25 of 25 found for short walls, open corners, misspelt words, names used twice, room sizes, a missing window and a missing door; a wrong size only 266 of 404 (66%). On the same plans left alone, about 23 of 4,000 sizes are questioned |
| 393 wrong sizes (50 to 500 mm) planted in 53 sheets of 40 approval plans never used before, for the drawing check; once, 1 January 2027 | 90.1% called wrong for sure, 6.6% shown as worth a look, 1.0% caught by another finding, 2.3% missed. The version before, on 24 other unseen plans: 69.8% for sure, 8.3% worth a look. On the same sheets left alone there are 58 sure findings, about one a sheet; some are real slips of the draftsman, some false alarms. One page could not be read at all because of a fault that is mended since, and of six large files only the first pages were read |

## Limits

* Thanks for data and models: [Swiss Dwellings](https://zenodo.org/records/7788422) v3.0.0 (Archilyse, CC BY
  4.0) for the layout tests, D-FINE (Apache-2.0) for people in films, UVH-26 for vehicles, Songdo Vision (CC BY 4.0)
  and [UIT-Drone](https://zenodo.org/records/14862652) (University of Information Technology, Ho Chi Minh City, CC
  BY 4.0) for vehicles seen from a drone. Maps: OpenStreetMap contributors (ODbL) and Natural Earth. Ground cover: ESA
  WorldCover (CC BY 4.0). Built land and people: Global Human Settlement Layer R2023A, European Commission, Joint
  Research Centre (CC BY 4.0). Sun and air: NASA POWER. IFC samples for tests: buildingSMART (CC BY 4.0). Fonts: SIL
  Open Font License.
* Heat through walls and windows is the outside of homes only. It is no cooling load and no bill.

* Walls thicker than 40 cm, and rooms open to each other, are often left without a room area.
* Old, angled or curved buildings come out in part. Faint pencil sheets lose walls.
* Sheets take about half a minute, very heavy ones up to 3 minutes, scans 10 to 50 seconds. Most buildings are built in 3D in under a minute, a large estate in about 10.
* Winding stairs were tested on two real houses and on drawn examples, spiral stairs on examples only: no real plan with one was found. A stair in a scan or photo is not read.
* Pipes drawn like walls can become walls, and bays of a parking floor can too. Stairs split over two floors are not built.
* Not a survey. `/structure` is a first design and never a permit: no wind, rafts, piles or joined footings, every floor alike, no lift shafts or shear walls. Approval drawings are a draft: a registered professional must check and sign them.
* Files were checked with other CAD readers, not yet opened in AutoCAD, SketchUp or Google Earth.
* Traffic results compare designs. They can be fitted to a film, but no real junction with a count on site
  has been compared yet.
* The editor has no step for stairs with unequal treads and cannot redraw a stair.
* Objection letters were tested on invented letters only. Real ones, without names, are needed. Scans in
  Gujarati are not read. Everything read from a letter can be corrected by hand.
* Marked prints were tested with drawn marks and real handwriting samples put on real sheets, not yet on
  prints that an architect marked.
* Other layouts need a flat with one closed outline and a front door that was found.
* A count from a video misses vehicles that are far away or hidden behind others.
