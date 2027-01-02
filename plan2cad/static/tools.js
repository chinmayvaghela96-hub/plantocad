"use strict";
// Every tool on this page works the same way: open or type, check, download.
const $ = (id) => document.getElementById(id);
const el = (tag, more = {}, ...inside) => { const e = Object.assign(document.createElement(tag), more); e.append(...inside); return e; };
const CAD = ".dwg,.dxf,.pdf";
const PLAN = ".dwg,.dxf,.ifc,.pdf,.jpg,.jpeg,.png";
const NAMES = { dwg: "AutoCAD (DWG)", dxf: "Other CAD (DXF)", pdf: "PDF sheet", xlsx: "Excel table", dae: "SketchUp (DAE)", portal: "For the online portal (ZIP)", zip: "The whole set (ZIP)", geojson: "GeoJSON", shp: "Shapefile (ZIP)", gpkg: "GeoPackage", xml: "MS Project (XML)", ics: "Calendar (ICS)", csv: "Schedule (CSV)" };

const USES_OF_WATER = [["", "None"], ["office", "Offices"], ["canteen", "Offices with a canteen"], ["school", "Day school"], ["boarding", "Boarding school"], ["hostel", "Hostel"], ["hotel", "Hotel"], ["restaurant", "Restaurant"], ["cinema", "Cinema, hall"], ["hospital", "Hospital with laundry"], ["nurses", "Nurses' home, medical quarters"], ["factory", "Factory without bathrooms"], ["bathing", "Factory with bathrooms"]];
const TOOLS = {
  compare: {
    name: "Compare drawings", heading: "What changed in the drawing?",
    lead: "Open the old and the new version. Every change is found, marked with a cloud and listed.",
    files: [{ id: "old", label: "Old drawing", accept: CAD }, { id: "new", label: "New drawing", accept: CAD }],
    path: ["Open the old drawing", "Open the new drawing", "Check and download the changes"],
    doing: "Laying one drawing over the other. A big drawing takes a minute or two.", check: "What changed", kinds: ["pdf", "dwg", "dxf", "xlsx"], groups: { same: "What stayed" }, swipe: true, example: { old: "old.dxf", new: "new.dxf" },
    fields: [],
  },
  update: {
    name: "Update the set", heading: "One plan changed. Update every drawing.",
    lead: "Open the old and the new base plan, and the other CAD drawings made on it. Each gets the change, and keeps its own work.",
    files: [{ id: "old", label: "Old base plan", accept: ".dwg,.dxf" }, { id: "new", label: "New base plan", accept: ".dwg,.dxf" }, { id: "others", label: "Other drawings", hint: "Electrical, furniture, services...", accept: ".dwg,.dxf", many: true, optional: true }],
    go: "Update the drawings", example: { old: "set-old.dxf", new: "set-new.dxf", others: ["set-electrical.dxf", "set-furniture.dxf"] },
    path: ["Open the old and new plan", "Add the drawings made on it", "Check and download the set"],
    doing: "Finding the plan in every drawing and exchanging what changed.", check: "What happened", kinds: ["zip"], groups: { same: "What stayed" }, swipe: true,
    fields: [],
  },
  approval: {
    name: "Approval drawings", heading: "Drawings for the building permission",
    lead: "Open the floor plans and type the plot. You get the site plan, all floors, elevations, sections and Form 6A, as the GDCR asks.",
    files: [{ id: "file", label: "Ground floor plan", accept: PLAN }, { id: "first", label: "First floor plan", hint: "if there is one", accept: PLAN, optional: true }, { id: "others", label: "More floors", hint: "from the second up", accept: PLAN, many: true, optional: true }, { id: "land_file", label: "Plot drawing", hint: "or type its size", accept: CAD, optional: true }, { id: "template", label: "Portal template", hint: "PreDCR file, for exact layer names", accept: ".dwg,.dxf", optional: true }],
    go: "Make the drawings", example: { file: "house-ground.pdf", first: "house-first.pdf" }, preset: { width: 12, depth: 20, floors: 2 }, choices: true, sides: "roads",
    path: ["Open the plan of every floor", "Set the plot, city and road", "Check and download the set"],
    doing: "Drawing every sheet and checking the rules.", set: "The project", check: "Will it pass?", kinds: ["pdf", "dwg", "dxf", "portal", "xlsx"], groups: { PROPOSED: "New building", "PLOT-LINE": "Plot line", "BUILDING-LINE": "Building line", TREES: "Trees" },
    tip: "If the road is on another side of the plot, click that side.",
    fields: [
      { id: "width", label: "Plot width at the road, m", value: 12, min: 3, when: () => !chosen.land_file }, { id: "depth", label: "Plot depth, m", value: 20, min: 3, when: () => !chosen.land_file },
      { id: "which", label: "Plot number in the file", value: 1, min: 1, step: 1, when: () => made?.shapes > 1 },
      { id: "place", label: "City", value: "auda", options: [], wide: true }, { id: "zone", label: "Zone", value: "R1", by: "place" },
      { id: "use", label: "Building", value: "house", options: [["house", "House"], ["flats", "Flats"], ["shops", "Shops and offices"]] },
      { id: "road", label: "Road width, m", value: 9, min: 1, max: 200 }, { id: "floors", label: "Floors", value: 2, min: 1, max: 60, step: 1 },
      { id: "stilt", label: "Parking below", value: "false", options: [["false", "No"], ["true", "Yes, on stilts"]] }, { id: "tall", label: "Floor to floor, m", value: 3, min: 2.2, max: 6 },
      { id: "face", label: "Road side of the plan", value: "bottom", options: [["bottom", "Bottom"], ["left", "Left"], ["right", "Right"], ["top", "Top"]] },
      { id: "look", label: "The road lies to the", value: "S", options: [["N", "North"], ["NE", "North-east"], ["E", "East"], ["SE", "South-east"], ["S", "South"], ["SW", "South-west"], ["W", "West"], ["NW", "North-west"]] },
      { id: "number", label: "Plot number, scheme, village", value: "", type: "text", wide: true, slow: true }, { id: "owner", label: "Owner", value: "", type: "text", slow: true }, { id: "by", label: "Architect or engineer", value: "", type: "text", slow: true },
      { id: "spot", label: "Place on the map, for the key plan", value: "", type: "text", hint: "23.0262, 72.5535", wide: true, slow: true },
      { id: "front", label: "Building from the road, m", value: "", hint: "best place", min: 0, more: true }, { id: "left", label: "Building from the left, m", value: "", hint: "best place", min: 0, more: true },
      { id: "glass", label: "Window height, m", value: 1.2, min: 0.3, max: 3, more: true },
      { id: "roads", value: "", hidden: true },
    ],
  },
  plot: {
    name: "What may be built", heading: "What can I build on this plot?",
    lead: "Margins, floors, area and parking by the building rules, with the shape in 3D.",
    files: [{ id: "file", label: "Open the plot (CAD or PDF)", accept: CAD, optional: true }], typed: "Type the size",
    path: ["Open the plot or type its size", "Set the city, use and road", "See and download what fits"],
    doing: "Working out what fits on the plot.", set: "The plot", check: "What may be built", kinds: ["pdf", "dwg", "dxf", "xlsx", "dae"], choices: true, sides: "roads",
    fields: [
      { id: "width", label: "Width at the road, m", value: 15, min: 2, when: noFile }, { id: "depth", label: "Depth, m", value: 20, min: 2, when: noFile },
      { id: "which", label: "Plot number in the file", value: 1, min: 1, step: 1, when: () => made?.shapes > 1 },
      { id: "place", label: "City", value: "auda", options: [] },
      { id: "zone", label: "Zone", value: "R1", options: [], by: "place", when: (v) => v.place !== "own" && v.place !== "delhi" && !v.place.startsWith("maharashtra") && !["factory", "park"].includes(v.use) },
      { id: "use", label: "Use", value: "house", options: [], by: "place" },
      { id: "flat", label: "Carpet of one flat, sq m", value: 60, min: 15, when: (v) => v.place.startsWith("maharashtra") && v.use === "flats" },
      { id: "road", label: "Road width, m", value: 12, min: 1 },
      { id: "road2", label: "Second road width, m", value: "", hint: "same", when: () => made?.roads?.length > 1 },
      { id: "front", label: "Margin at the road, m", value: 3, min: 0, when: own }, { id: "rear", label: "Margin at the back, m", value: 3, min: 0, when: own },
      { id: "side", label: "Margin at the sides, m", value: 3, min: 0, when: own }, { id: "fsi", label: "FSI allowed", value: 1.8, min: 0.05, when: own },
      { id: "height", label: "Height allowed, m", value: 15, min: 3, when: own }, { id: "cover", label: "Ground cover allowed, %", value: 100, min: 1, max: 100, when: own },
      { id: "roads", value: "", hidden: true },
      { id: "paid", label: "FSI", value: "true", options: [["true", "With paid FSI"], ["false", "Free FSI only"]], more: true, when: (v) => v.place !== "own" && v.place !== "delhi" },
      { id: "most", label: "Floors at most", value: "", hint: "no limit", min: 1, step: 1, more: true }, { id: "floor", label: "Floor height, m", value: 3, min: 2.4, max: 8, more: true },
      { id: "width2", label: "Width at the back, m", value: "", hint: "same", more: true, when: noFile }, { id: "depth2", label: "Depth on the right, m", value: "", hint: "same", more: true, when: noFile },
      { id: "price", label: "Government land rate, Rs per sq m", value: "", hint: "for the FSI cost", more: true },
      { id: "matters", label: "Other buildings by", value: "all", options: [["all", "A bit of everything"], ["area", "Most floor area"], ["light", "Daylight and air"], ["open", "Open ground"], ["low", "A low building"]] },
      { id: "shape", value: "", hidden: true },
    ],
  },
  worth: {
    name: "Worth of a plot", heading: "Which use of this plot pays best?",
    lead: "How much may be built with each use, what it sells for and costs, and what is left for the land.",
    files: [{ id: "file", label: "Open the plot (CAD or PDF)", accept: CAD, optional: true }], typed: "Type the size",
    path: ["Open the plot or type its size", "Type what each use sells for and costs", "Compare, then try worse prices"],
    doing: "Trying every use and every height.", set: "The plot and the money", check: "What it is worth", kinds: ["pdf", "dxf", "xlsx"], choices: true,
    tip: "Price: Rs for a sq m of carpet. Cost: Rs for a sq m built. These are only an example, so type your own.",
    fields: [
      { id: "uses", label: "Use, price, building cost, carpet %", type: "area", wide: true, slow: true, value: "Flats, 65000, 28000, 65\nShops, 110000, 32000, 55" },
      { id: "width", label: "Width at the road, m", value: 30, min: 2, when: noFile }, { id: "depth", label: "Depth, m", value: 40, min: 2, when: noFile },
      { id: "which", label: "Plot number in the file", value: 1, min: 1, step: 1, when: () => made?.shapes > 1 },
      { id: "place", label: "City", value: "auda", options: [] }, { id: "zone", label: "Zone", value: "R1", options: [], by: "place", when: (v) => v.place !== "own" && v.place !== "delhi" && !v.place.startsWith("maharashtra") },
      { id: "road", label: "Road width, m", value: 18, min: 1 }, { id: "price", label: "Government land rate, Rs a sq m", value: 0, min: 0, hint: "for paid FSI" },
      { id: "fsi", label: "FSI allowed", value: 1.8, min: 0.05, when: own }, { id: "height", label: "Height allowed, m", value: 15, min: 3, when: own }, { id: "margin", label: "Margins, m", value: 3, min: 0, when: own },
      { id: "land", label: "Price asked for the plot, Rs", value: 0, min: 0, hint: "0 if not known" },
      { id: "months", label: "Months of building", value: 24, min: 1, max: 120, step: 1, more: true }, { id: "start", label: "Months before building", value: 6, min: 0, max: 60, step: 1, more: true },
      { id: "sold", label: "Sales money while building, %", value: 50, min: 0, max: 100, more: true }, { id: "rate", label: "Interest a year, %", value: 12, min: 0, max: 100, more: true },
      { id: "fees", label: "Fees and unforeseen, % of cost", value: 8, min: 0, max: 100, more: true }, { id: "selling", label: "Cost of selling, % of sales", value: 3, min: 0, max: 90, more: true },
      { id: "profit", label: "Profit, % of sales", value: 15, min: 0, max: 90, more: true }, { id: "most", label: "Floors at most", value: 0, min: 0, max: 60, step: 1, hint: "0: no limit", more: true },
    ],
  },
  layout: {
    name: "Plot layout", heading: "Cut land into plots",
    lead: "Streets, numbered plots, a common plot and the area table, laid out for you.",
    files: [{ id: "file", label: "Open the land (CAD or PDF)", accept: CAD, optional: true }], typed: "Type the size",
    path: ["Open the land or type its size", "Set the plot size", "Check and download the layout"],
    doing: "Trying many ways to lay the streets. This takes a few seconds.", set: "The land", check: "The layout", kinds: ["pdf", "dwg", "dxf", "xlsx", "dae"], sides: "roads",
    groups: { DIMENSIONS: "Sizes" },
    fields: [
      { id: "width", label: "Land width at the road, m", value: 100, min: 5, when: noFile }, { id: "depth", label: "Land depth, m", value: 120, min: 5, when: noFile },
      { id: "which", label: "Land number in the file", value: 1, min: 1, step: 1, when: () => made?.shapes > 1 },
      { id: "wide", label: "Plot width, m", value: 9, min: 3 }, { id: "deep", label: "Plot depth, m", value: 15, min: 4 },
      { id: "road", label: "Road outside, m wide", value: 12, min: 1 }, { id: "common", label: "Common plot, %", value: 10, min: 0, max: 50 },
      { id: "roads", value: "", hidden: true },
      { id: "street_width", label: "Streets inside, m wide", value: "", hint: "by their length", more: true, min: 3 },
      { id: "choice", value: "", hidden: true },
      { id: "direct", label: "Plots at the road outside", value: "true", options: [["true", "May open to it"], ["false", "Only to streets inside"]], more: true },
      { id: "width2", label: "Land width at the back, m", value: "", hint: "same", more: true, when: noFile }, { id: "depth2", label: "Land depth on the right, m", value: "", hint: "same", more: true, when: noFile },
    ],
  },
  parking: {
    name: "Parking layout", heading: "Fit the most cars on a level",
    lead: "Open ground, stilts or basement. Lanes, car spaces, two-wheelers and the ramp are laid out around the columns.",
    files: [{ id: "file", label: "Open the level (CAD or PDF)", hint: "outline, columns, stairs", accept: CAD, optional: true }], typed: "Type the size",
    path: ["Open the level or type its size", "Click the side of the entrance", "Check and download the layout"],
    doing: "Trying every place for the lanes. This takes a few seconds.", set: "The level", check: "The parking", kinds: ["pdf", "dwg", "dxf", "xlsx", "dae"], sides: "roads",
    groups: { CARS: "Cars", BIKES: "Two-wheelers", DIMENSIONS: "Sizes" },
    tip: "If the entrance is on another side, click that side.",
    fields: [
      { id: "width", label: "Width at the entrance, m", value: 48, min: 5, max: 400, when: noFile }, { id: "depth", label: "Depth, m", value: 33, min: 5, max: 400, when: noFile },
      { id: "which", label: "Level number in the file", value: 1, min: 1, step: 1, when: () => made?.shapes > 1 },
      { id: "level", label: "Where", value: "ground", wide: true, options: [["ground", "Open ground or under the building"], ["inside", "Basement, ramp inside"], ["basement", "Basement, ramp outside"]] },
      { id: "every", label: "Columns every, m", value: "", hint: "none", min: 3, max: 30, when: noFile },
      { id: "use", label: "Building", value: "flats", options: [["flats", "Flats"], ["shops", "Shops or offices"], ["other", "Something else"]] },
      { id: "built", label: "Built area (FSI), sq m", value: "", hint: "for the rules", min: 1, when: (v) => v.use !== "other" },
      { id: "bikes", label: "Two-wheelers wanted", value: "", hint: "what fits", min: 1, step: 1 },
      { id: "roads", value: "", hidden: true },
      { id: "plot_area", label: "Plot area, sq m", value: "", hint: "as the level", min: 1, more: true, when: (v) => v.use === "shops" },
      { id: "column", label: "Column size, m", value: 0.45, min: 0.2, max: 1.5, more: true, when: noFile },
      { id: "rise", label: "Depth of the basement, m", value: 3.5, min: 2.6, max: 6, more: true, when: (v) => v.level !== "ground" },
      { id: "car", label: "Car space, m wide", value: 2.5, min: 2, max: 4, more: true }, { id: "long", label: "Car space, m long", value: 5.5, min: 4, max: 8, more: true },
      { id: "lane", label: "Lane, m wide", value: 5.5, min: 3.1, max: 10, more: true },
    ],
  },
  landuse: {
    name: "Land use map", heading: "See what every piece of land is used for",
    lead: "From an address or your own plots. Every use gets its colour, with the areas in hectares.",
    place: { lat: 23.0262, lon: 72.5535, name: "Panjrapole, Ahmedabad" },
    files: [{ id: "file", label: "Open the plots (CAD or PDF)", hint: "for your own survey", accept: CAD, optional: true }, { id: "list", label: "Add the survey list (Excel or CSV)", accept: ".xlsx,.csv,.txt", optional: true, later: true, hint: "Plot, Use" }],
    path: ["Search a place or open the plots", "Click what is wrong or white", "Download the map and the areas"],
    doing: "Reading the map and sorting the land. This can take up to half a minute.", set: "The area", check: "The land", kinds: ["pdf", "dwg", "dxf", "xlsx", "dae"],
    groups: { NUMBERS: "Numbers", BUILDINGS: "Buildings", "ROAD NAMES": "Street names" },
    tip: "Click a piece on the map to give it this use. Click it again to undo.",
    fields: [
      { id: "brush", label: "A click makes the piece", value: "residential", wide: true, quiet: true, options: [["residential", "Residential"], ["mixed", "Mixed, homes and shops"], ["commercial", "Commercial"], ["industrial", "Industrial"], ["public", "Public and semi-public"], ["recreation", "Recreation"], ["transport", "Transport"], ["agriculture", "Agriculture"], ["water", "Water"], ["vacant", "Vacant"]] },
      { id: "lat", hidden: true, value: "" }, { id: "lon", hidden: true, value: "" }, { id: "paint", hidden: true, value: "" },
      { id: "reach", label: "Shown from the middle", value: "500", options: [["250", "250 m"], ["500", "500 m"], ["900", "900 m"]], when: noFile },
      { id: "size", label: "Compared with a", value: "metro", options: [["small", "Small town"], ["medium", "Medium town"], ["large", "Large city"], ["metro", "Metropolitan city"]] },
      { id: "each", label: "Pieces", value: "false", options: [["false", "One for each use in a block"], ["true", "Every building on its own"]], wide: true, more: true, when: noFile },
    ],
  },
  walk: {
    name: "Walking and buses", heading: "What can people reach on foot?",
    lead: "The real walk along the streets to schools, shops, parks and stops, and how good the public transport is.",
    place: { lat: 23.0262, lon: 72.5535, name: "Panjrapole, Ahmedabad" },
    path: ["Search the place", "Click the map where the plot is", "Type the buses, if you know them"],
    doing: "Reading the map and walking every street. This can take up to half a minute.", set: "The plot", check: "What is near", kinds: ["pdf", "dwg", "dxf", "xlsx"], groups: { PLACES: "Places", ROUTES: "Shortest ways", "ROAD NAMES": "Street names", BUILDINGS: "Buildings" },
    tip: "Click the map to move the plot.",
    fields: [
      { id: "lat", hidden: true }, { id: "lon", hidden: true }, { id: "x", hidden: true, value: 0 }, { id: "y", hidden: true, value: 0 },
      { id: "services", label: "Buses and trains in the busiest hour, one a line", type: "area", wide: true, slow: true, value: "", hint: "Bus, 101, 6\nMetro, Blue line, 8, 700 m" },
      { id: "width", label: "Width at the road, m", value: 20, min: 3, max: 400 }, { id: "depth", label: "Depth, m", value: 25, min: 3, max: 400 },
      { id: "speed", label: "Metres walked in a minute", value: 80, min: 20, max: 120, wide: true, more: true },
    ],
  },
  green: {
    name: "Green within a walk", heading: "Who has a park near, and where is one missing?",
    lead: "Every house gets the colour of its walk to a park. The best places for new ones are found among the open land.",
    place: { lat: 23.0262, lon: 72.5535, name: "Panjrapole, Ahmedabad" },
    path: ["Search the place", "See which houses are far from a park", "Click open land that you have in mind"],
    doing: "Walking from every park to every house. This can take up to half a minute.", set: "The area", check: "The green", kinds: ["pdf", "dwg", "dxf", "xlsx"], groups: { PARKS: "Parks", NEW: "New places", "ROAD NAMES": "Street names" },
    tip: "Click open land to try it as a park. Click it again to take it away.",
    fields: [
      { id: "lat", hidden: true }, { id: "lon", hidden: true }, { id: "spots", hidden: true, value: "" },
      { id: "new", label: "New places", value: "3", options: [["0", "None"], ["1", "1"], ["2", "2"], ["3", "3"], ["4", "4"], ["5", "5"]] }, { id: "within", label: "A park is near within", value: "500", options: [["300", "300 m"], ["500", "500 m"], ["800", "800 m"]] },
      { id: "people", label: "People who live here, 0 if not known", value: 0, min: 0, max: 1000000, wide: true },
      { id: "reach", label: "Shown from the middle", value: "600", options: [["400", "400 m"], ["600", "600 m"], ["900", "900 m"]], more: true }, { id: "room", label: "Floor for one person, sq m", value: 30, min: 5, max: 200, more: true },
    ],
  },
  growth: {
    name: "Growth of a town", heading: "Where will the town grow?",
    lead: "It learns from satellite maps how this town grew from 2000 to 2010, tests itself on 2010 to 2020, and shows where new building is likely.",
    place: { lat: 23.03, lon: 72.58, name: "Ahmedabad" },
    path: ["Search the town", "Say until when, and how much is built", "See how well it did on the past, then the map"],
    doing: "Reading twenty years of satellite maps. A new town takes up to a minute.", set: "The growth", check: "How sure is it?", kinds: ["pdf", "dwg", "dxf", "xlsx"], groups: { EXISTING: "Built today", ROADS: "Main roads", PROTECTED: "Kept free" },
    fields: [
      { id: "lat", hidden: true }, { id: "lon", hidden: true },
      { id: "until", label: "Until", value: "2035", options: [["2025", "2025"], ["2030", "2030"], ["2035", "2035"], ["2040", "2040"], ["2045", "2045"], ["2050", "2050"]] }, { id: "reach", label: "From the middle", value: "10", options: [["5", "5 km"], ["10", "10 km"], ["15", "15 km"]] },
      { id: "way", label: "How much is built", value: "before", wide: true, options: [["before", "As much as in 2010 to 2020"], ["land", "So much land a year"], ["people", "For so many more people"]] },
      { id: "land", label: "New land a year, hectares", value: 200, min: 0, max: 100000, when: () => values.way === "land" }, { id: "more", label: "More people by then", value: 500000, min: 0, max: 100000000, when: () => values.way === "people" },
      { id: "density", label: "People on a hectare of new land", value: 150, min: 1, max: 5000, when: () => values.way === "people" }, { id: "share", label: "A square is built from, % covered", value: 20, min: 1, max: 90, more: true },
    ],
  },
  demand: {
    name: "Traffic of a town", heading: "Where does the traffic of a town go?",
    lead: "From the people of each area, where the shops and offices are and the main roads, it works out the busiest hour. Then widen or close a road and see what happens.",
    place: { lat: 23.03, lon: 72.58, name: "Ahmedabad" },
    path: ["Search the town", "Add your own traffic counts if you have them", "Click a road to widen or close it"],
    doing: "Sending everybody along the quickest road, again and again. This takes one to two minutes.", set: "The hour", check: "How sure is it?", kinds: ["pdf", "dwg", "dxf", "xlsx"], groups: { FREE: "Roads with room", BUSY: "Busy roads", DENSE: "Nearly full roads", FULL: "Overloaded roads" },
    tip: "Click a road to change it. Click it again to undo.",
    files: [{ id: "counts", label: "Add traffic counts (CSV)", accept: ".csv,.txt", optional: true, later: true, hint: "Latitude, longitude, PCU an hour both ways" }],
    fields: [
      { id: "lat", hidden: true }, { id: "lon", hidden: true }, { id: "spots", hidden: true, value: "" },
      { id: "brush", label: "A click makes the road", value: "wider", quiet: true, options: [["wider", "One lane wider each way"], ["closed", "Closed"]] }, { id: "reach", label: "From the middle", value: "3", options: [["2", "2 km"], ["3", "3 km"], ["5", "5 km"], ["7", "7 km"]] },
      { id: "year", label: "Year", value: "2027", options: [["2027", "2027"], ["2030", "2030"], ["2035", "2035"], ["2040", "2040"], ["2045", "2045"]] }, { id: "growth", label: "More people a year, %", value: 1.5, min: -5, max: 10, slow: true },
      { id: "speed", label: "Speed on main roads in the rush hour, km/h. 0 if not known", value: 0, min: 0, max: 60, wide: true, slow: true },
      { id: "people", label: "People in the whole town. 0 for those on the map", value: 0, min: 0, max: 50000000, more: true, slow: true }, { id: "peak", label: "Busiest hour, % of the day", value: 9, min: 5, max: 20, more: true, slow: true },
    ],
  },
  transit: {
    name: "Buses and trains", heading: "How far do people get by bus and train?",
    lead: "It takes the lines and stops of the town from the open map, or your timetable file. Then draw a new line with a few clicks and see who gains from it.",
    place: { lat: 23.03, lon: 72.58, name: "Ahmedabad" },
    path: ["Search the town, or open its timetable file (GTFS)", "Click where the journeys start", "Click the stops of a new line and compare"],
    doing: "Trying every line for every start and every few minutes.", set: "The journeys", check: "How sure is it?", kinds: ["pdf", "dwg", "dxf", "xlsx"], groups: { "WITHIN-15-MIN": "Within 15 minutes", "WITHIN-30-MIN": "Within 30 minutes", "WITHIN-45-MIN": "Within 45 minutes", "WITHIN-60-MIN": "Within 60 minutes", BUS: "Bus lines", RAIL: "Trains", STOPS: "Stops", START: "The start", "NEW-LINE": "New line" },
    tip: "Click to set the start, or to add a stop of a new line. Click a new stop again to take it away.",
    files: [{ id: "file", label: "Open a timetable (GTFS)", accept: ".zip", optional: true, later: true, hint: "ZIP from the bus or metro company, up to 64 MB" }],
    fields: [
      { id: "lat", hidden: true }, { id: "lon", hidden: true }, { id: "spot", hidden: true, value: "0,0" }, { id: "fresh", hidden: true, value: "" },
      { id: "brush", label: "A click on the map", value: "start", quiet: true, wide: true, options: [["start", "Sets the start of the journeys"], ["stop", "Adds a stop to the new line"], ["next", "Begins another new line"]] },
      { id: "fresh_kind", label: "The new line is a", value: "bus", options: [["bus", "Bus"], ["metro", "Metro"]] }, { id: "fresh_gap", label: "It runs every, minutes", value: 10, min: 2, max: 120, slow: true },
      { id: "start", label: "From", type: "text", value: "08:00", slow: true }, { id: "end", label: "To", type: "text", value: "09:00", slow: true },
      { id: "reach", label: "From the middle", value: "5", options: [["3", "3 km"], ["5", "5 km"], ["7", "7 km"], ["10", "10 km"]] }, { id: "walk", label: "Walk to a bus, m", value: 800, min: 200, max: 2000, slow: true },
      { id: "day", label: "Day of the timetable, like 2027-01-12", type: "text", value: "", wide: true, slow: true, hint: "Today" },
      { id: "counted", label: "People who get on in this time, all lines. 0 if not known", value: 0, min: 0, max: 5000000, wide: true, slow: true },
      { id: "gap", label: "Other buses every, minutes", value: 15, min: 2, max: 120, more: true, slow: true }, { id: "speed", label: "Speed of buses, km/h", value: 15, min: 5, max: 60, more: true, slow: true },
      { id: "room", label: "People in a bus", value: 60, min: 5, max: 400, more: true, slow: true }, { id: "train", label: "People in a train", value: 800, min: 50, max: 5000, more: true, slow: true },
      { id: "year", label: "Year", value: "2027", more: true, options: [["2027", "2027"], ["2030", "2030"], ["2035", "2035"], ["2040", "2040"], ["2045", "2045"]] }, { id: "growth", label: "More people a year, %", value: 1.5, min: -5, max: 10, more: true, slow: true },
    ],
  },
  gis: {
    name: "Map files", heading: "Open a map file, or put a drawing on the map",
    lead: "Open a Shapefile, GeoJSON or GeoPackage, or a CAD drawing. You see it, set its place on the earth, and save it for CAD or GIS.",
    files: [{ id: "file", label: "Open the file", hint: "SHP in a ZIP, GeoJSON, GPKG, DWG, DXF", accept: ".zip,.shp,.geojson,.json,.gpkg,.dwg,.dxf" }], example: { file: "plots.geojson" },
    path: ["Open the map file or drawing", "Check its place on the earth", "Save it for CAD or GIS"],
    doing: "Reading the map.", set: "The place", check: "The map", kinds: ["pdf", "dwg", "dxf", "xlsx", "geojson", "shp", "gpkg"],
    fields: [
      { id: "own", label: "The file is in", value: "auto", wide: true, options: [["auto", "What the file says"], ["local", "A grid of its own"], ["32642", "UTM zone 42N"], ["32643", "UTM zone 43N"], ["32644", "UTM zone 44N"], ["32645", "UTM zone 45N"], ["32646", "UTM zone 46N"], ["32647", "UTM zone 47N"], ["4326", "Degrees (WGS 84)"], ["3857", "Web Mercator"]] },
      { id: "to", label: "Save in", value: "auto", wide: true, options: [["auto", "Metres where possible"], ["utm", "UTM, by its place"], ["4326", "Degrees (WGS 84)"], ["3857", "Web Mercator"], ["file", "Leave it as it is"]] },
      { id: "known", label: "Points you know in both: x y = east north", type: "area", value: "", wide: true, hint: "0 0 = 253410.2 2546120.5\n85.4 0 = 253494.9 2546131.7" },
      { id: "way", label: "Fit them by", value: "auto", more: true, options: [["auto", "Turn, one size"], ["shift", "Shift only"], ["affine", "Stretch as well"]] },
      { id: "words", label: "Column written on the map", type: "text", value: "auto", more: true, slow: true },
    ],
  },
  survey: {
    name: "Survey map", heading: "Turn a site survey into a map",
    lead: "Open the point list. You get the map, contours, cut and fill, a profile and the ground in 3D.",
    files: [{ id: "file", label: "Open the survey", accept: ".csv,.txt,.xlsx,.asc,.xyz,.pnt,.dwg,.dxf" }], example: { file: "survey.csv" },
    path: ["Open the point list of the instrument", "Check the levels", "Download the map"],
    doing: "Building the ground from the points.", set: "The ground", check: "The survey", kinds: ["pdf", "dwg", "dxf", "xlsx", "dae"],
    groups: { "SPOT-LEVEL": "Levels", CONTOUR: "Contours", CUT: "Cut", FILL: "Fill" },
    fields: [
      { id: "step", label: "Contours every, m", value: "", hint: "by the site", min: 0.01 },
      { id: "level", label: "Make it flat at level", value: "", hint: "cut = fill" },
      { id: "earth", label: "Cut and fill", value: "true", options: [["true", "Show"], ["false", "Leave out"]], more: true },
      { id: "order", label: "Columns in the file", value: "auto", options: [["auto", "Find out"], ["north", "Northing first"], ["east", "Easting first"]], more: true },
    ],
  },
  highway: {
    name: "Road design", heading: "Design a road on the ground",
    lead: "Open the survey and the line of the road. Bends, levels, long section, cross sections and earthwork are made by the IRC codes.",
    files: [{ id: "file", label: "Open the survey", hint: "point list or CAD", accept: ".csv,.txt,.xlsx,.asc,.xyz,.pnt,.dwg,.dxf" }, { id: "line", label: "Line of the road", hint: "CAD line or corner points. Not needed if the survey has points coded CL", accept: ".csv,.txt,.xlsx,.dwg,.dxf", optional: true }],
    go: "Design the road", example: { file: "new-road.csv", line: "new-road-line.csv" },
    path: ["Open the survey and the line", "Choose the kind of road", "Check and download the sheets"],
    doing: "Fitting the curves and finding the level with the least earthwork.", set: "The road", check: "Is it safe?", kinds: ["pdf", "dwg", "dxf", "xlsx", "dae"],
    groups: { CONTOUR: "Contours", CUT: "Cut", FILL: "Fill", EXISTING: "Existing", CURVES: "Curves" },
    fields: [
      { id: "road", label: "Kind of road", value: "collector", wide: true, options: [["main", "Main town road, two carriageways"], ["collector", "Collector street"], ["local", "Local street"], ["highway", "Highway (national or state)"], ["district", "District road"], ["village", "Village road, one lane"]] },
      { id: "speed", label: "Design speed", value: "0", options: [["0", "By the code"], ["20", "20 km/h"], ["30", "30 km/h"], ["40", "40 km/h"], ["50", "50 km/h"], ["60", "60 km/h"], ["80", "80 km/h"], ["100", "100 km/h"]] },
      { id: "wide", label: "Carriageway, m", value: "", hint: "by the code", min: 3, max: 20 },
      { id: "side", label: "Footpath or shoulder, m", value: "", hint: "by the code", min: 0.5, max: 15 },
      { id: "lift", label: "Road above the ground, m", value: "", hint: "least earthwork", min: -5, max: 12 },
      { id: "land", label: "Land", value: "auto", options: [["auto", "By the survey"], ["plain", "Plain"], ["rolling", "Rolling"], ["hilly", "Hilly"], ["steep", "Steep"]], more: true },
      { id: "apart", label: "Median", value: "auto", options: [["auto", "By the road"], ["yes", "Yes"], ["no", "No"]], more: true },
      { id: "every", label: "Sections every, m", value: "", hint: "by the length", min: 5, max: 200, more: true },
      { id: "crust", label: "Road layers, m thick", value: 0.5, min: 0.1, max: 2, more: true },
      { id: "camber", label: "Camber, %", value: 2.5, min: 1.7, max: 4, more: true },
      { id: "fill", label: "Slope in fill, 1 in", value: 2, min: 0.5, max: 6, more: true }, { id: "cut", label: "Slope in cut, 1 in", value: 1, min: 0.1, max: 5, more: true },
      { id: "order", label: "Columns in the survey", value: "auto", options: [["auto", "Find out"], ["north", "Northing first"], ["east", "Easting first"]], more: true },
    ],
  },
  scheme: {
    name: "Town planning scheme", heading: "Make a town planning scheme",
    lead: "Open the original plots. Streets, gardens and final plots are laid out, and Form F is filled in.",
    files: [{ id: "file", label: "Open the original plots (CAD or PDF)", accept: CAD }, { id: "owners", label: "Add the owner list (Excel or CSV)", accept: ".xlsx,.csv,.txt", optional: true, later: true, hint: "Plot, Owner, Survey, Tenure, Area" }],
    example: { file: "village.dxf", owners: "owners.csv" }, preset: { before: 1200, after: 1300, built: 3600 },
    path: ["Open the map of the original plots", "Set the shares and land rates", "Check and download the scheme"],
    doing: "Laying out streets and final plots. A big scheme takes up to half a minute.", set: "The scheme", check: "The scheme", kinds: ["pdf", "dwg", "dxf", "xlsx", "dae"],
    groups: { "ORIGINAL-PLOT": "Original plots", TEXT: "Numbers" },
    fields: [
      { id: "road_share", label: "Roads, % of the land", value: 15, min: 5, max: 40 }, { id: "park", label: "Gardens, %", value: 5, min: 0, max: 30 },
      { id: "social", label: "Public buildings, %", value: 5, min: 0, max: 30 }, { id: "sale", label: "Sale by the authority, %", value: 15, min: 0, max: 30 },
      { id: "before", label: "Original plot, Rs per sq m", value: "", hint: "for Form F", min: 0 }, { id: "after", label: "Final plot, undeveloped, Rs per sq m", value: "", hint: "same", min: 0 },
      { id: "built", label: "Final plot, developed, Rs per sq m", value: "", hint: "for Form F", min: 0 },
      { id: "main", label: "Main streets, m wide", value: 18, min: 6, max: 60, more: true }, { id: "local", label: "Small streets, m wide", value: 9, min: 6, max: 60, more: true },
    ],
  },
  site: {
    name: "Site analysis", heading: "Everything about a site, from its address",
    lead: "Surroundings, shadows, sun, wind, rain and ground on five sheets, with the neighbours in 3D.",
    place: { lat: 23.0262, lon: 72.5535, name: "Panjrapole, Ahmedabad" },
    path: ["Search the place", "Click the map where the plot is", "Download the sheets"],
    doing: "Reading the map, a year of weather and the ground. This takes up to half a minute.", set: "The plot", check: "What to know", kinds: ["pdf", "dwg", "dxf", "xlsx", "dae"], groups: { PLACES: "Places", "ROAD NAMES": "Street names" },
    tip: "Click the map to move the plot.",
    fields: [
      { id: "lat", hidden: true }, { id: "lon", hidden: true }, { id: "x", hidden: true, value: 0 }, { id: "y", hidden: true, value: 0 },
      { id: "width", label: "Width at the road, m", value: 20, min: 3, max: 400 }, { id: "depth", label: "Depth, m", value: 25, min: 3, max: 400 },
      { id: "floors", label: "Floors of neighbours, if not on the map", value: 2, min: 1, max: 60, wide: true },
      { id: "turn", label: "Turned by, degrees", value: "", hint: "along the road", min: -360, max: 360, more: true },
    ],
  },
  rules: {
    name: "Rule check", heading: "Check a plan against the GDCR and correct it",
    lead: "Open the floor plan. You see what breaks the rules, and get the plan back with walls, windows and stairs put right.",
    files: [{ id: "file", label: "Open the floor plan", accept: ".dwg,.dxf,.pdf,.jpg,.jpeg,.png" }], example: { file: "flat-wrong.pdf" }, preset: { width: 16, depth: 15 }, choices: true,
    path: ["Open the floor plan", "Say where it stands", "Download the corrected plan"],
    doing: "Checking every room and correcting the plan.", set: "The building", check: "The rules", kinds: ["pdf", "dwg", "dxf", "xlsx"], groups: { CHANGED: "Changes", WRONG: "Mistakes" },
    fields: [
      { id: "place", label: "Rules of", value: "auda", options: [], wide: true }, { id: "zone", label: "Zone", value: "R1", by: "place" },
      { id: "use", label: "Building", value: "house", options: [["house", "House"], ["flats", "Flats"], ["shops", "Shops and offices"]] },
      { id: "road", label: "Road width, m", value: 9, min: 1, max: 200 }, { id: "floors", label: "Floors", value: 2, min: 1, max: 60 },
      { id: "tall", label: "Floor to floor, m", value: 3, min: 2.2, max: 6 },
      { id: "width", label: "Plot width at the road, m", value: "", hint: "if known", min: 0 }, { id: "depth", label: "Plot depth, m", value: "", hint: "if known", min: 0 },
      { id: "face", label: "Road side of the plan", value: "bottom", options: [["bottom", "Bottom"], ["left", "Left"], ["right", "Right"], ["top", "Top"]], when: (v) => v.width && v.depth },
      { id: "advice", label: "Room sizes of the national code", value: "true", options: [["true", "Check and correct"], ["false", "Leave out"]], more: true },
      { id: "glass", label: "Window height, m", value: 1.2, min: 0.3, max: 3, more: true },
    ],
  },
  audit: {
    name: "Drawing check", heading: "Find the mistakes in a plan before it goes out",
    lead: "Open the floor plan. Sizes, rooms, doors, walls, stairs and words are checked, and everything that does not fit is marked.",
    files: [{ id: "file", label: "Open the floor plan", accept: ".dwg,.dxf,.pdf,.jpg,.jpeg,.png" }], example: { file: "flat-mistakes.pdf" },
    path: ["Open the floor plan", "Go through the marks", "Download the marked plan"],
    doing: "Measuring every size, room, door and step.", set: "The plan", check: "What was found", kinds: ["pdf", "dwg", "dxf", "xlsx"], groups: { "AUDIT-MISTAKE": "Mistakes", "AUDIT-QUESTION": "Questions" }, choices: true,
    fields: [
      { id: "place", label: "Building rules", value: "none", options: [["none", "Leave out"]], wide: true },
      { id: "use", label: "Building", value: "house", options: [["house", "House"], ["flats", "Flats"], ["shops", "Shops and offices"]], when: (v) => v.place !== "none" },
      { id: "tall", label: "Floor to floor, m", value: 3, min: 2.2, max: 6, when: (v) => v.place !== "none" },
      { id: "glass", label: "Window height, m", value: 1.2, min: 0.3, max: 3, more: true, when: (v) => v.place !== "none" },
      { id: "advice", label: "Room sizes of the national code", value: "true", options: [["true", "Check"], ["false", "Leave out"]], more: true, when: (v) => v.place !== "none" },
    ],
  },
  details: {
    name: "Detail sheets", heading: "Make toilet, kitchen, stair, electrical and pipe sheets",
    lead: "Open the floor plan. Every toilet, kitchen and stair gets its own sheet, and the whole floor gets lights, sockets, circuits and pipes.",
    files: [{ id: "file", label: "Open the floor plan", accept: ".dwg,.dxf,.pdf,.jpg,.jpeg,.png", optional: true }], typed: "Type one room", example: { file: "flat.pdf" },
    path: ["Open the plan or type one room", "Look through the sheets", "Download them all"],
    doing: "Finding the rooms and trying every place for the fittings.", set: "The rooms", check: "This sheet", kinds: ["pdf", "dwg", "dxf", "xlsx"], groups: { DIMENSIONS: "Sizes" },
    fields: [
      { id: "room", label: "Room", value: "toilet", options: [["toilet", "Toilet"], ["kitchen", "Kitchen"], ["stair", "Stair"]], when: noFile, sets: { toilet: { width: 1.5, depth: 2.4 }, kitchen: { width: 2.4, depth: 3.3 }, stair: { width: 2.4, depth: 4.5 } } },
      { id: "width", label: "Width at the door, m", value: 1.5, min: 0.8, max: 12, when: noFile }, { id: "depth", label: "Depth, m", value: 2.4, min: 0.8, max: 12, when: noFile },
      { id: "fresh", label: "Fittings", value: "false", options: [["false", "Keep the ones on the plan"], ["true", "New fittings"]], when: () => !!chosen.file },
      { id: "use", label: "Stair rules for", value: "house", options: [["house", "A house"], ["flats", "Flats"], ["other", "Shops, offices, others"]] },
      { id: "tall", label: "Floor to floor, m", value: 3, min: 2.4, max: 6 }, { id: "floors", label: "Floors like this one", value: 1, min: 1, max: 60, step: 1 }, { id: "worktop", label: "Worktop height, m", value: 0.8, min: 0.6, max: 1.1, more: true },
      { id: "tile", label: "Toilet tiles up to, m", value: 2.1, min: 0, max: 4, more: true }, { id: "sunk", label: "Toilet slab lower by, m", value: 0.3, min: 0, max: 0.6, more: true },
    ],
  },
  water: {
    name: "Water and tanks", heading: "Work out the water and both tanks",
    lead: "Type the homes, or the people of another use. You get the water of a day and both tanks, drawn to scale.",
    typed: "Work out the water", path: ["Type homes or people", "Set the hours of the town water", "Check the tanks and download the sheets"],
    doing: "Working out the tanks.", set: "The building", check: "The tanks", kinds: ["pdf", "dwg", "dxf", "xlsx"],
    fields: [
      { id: "homes", label: "Homes", value: 20, min: 0, max: 1000000, step: 1 }, { id: "people", label: "People in a home", value: 5, min: 0.5, max: 50 },
      { id: "town", label: "Town", value: "large", wide: true, options: [["large", "Above 1 lakh people, with flushing"], ["middle", "20,000 to 1 lakh, with flushing"], ["small", "Up to 20,000, without flushing"], ["ews", "LIG or EWS homes in a large town"]] },
      { id: "toilets", label: "Toilets in a home", value: 2, min: 1, max: 20, step: 1 }, { id: "litres", label: "Litres a person", value: "", hint: "by the standard", min: 1, max: 1000 },
      { id: "other", label: "Also in the building", value: "", options: USES_OF_WATER }, { id: "count", label: "Its people, seats or beds", value: 100, min: 0, max: 1000000, step: 1, when: (v) => v.other },
      { id: "another", label: "And also", value: "", options: USES_OF_WATER, when: (v) => v.other }, { id: "more", label: "Its people, seats or beds", value: 100, min: 0, max: 1000000, step: 1, when: (v) => v.other && v.another },
      { id: "supply", label: "Town water, hours", type: "text", value: "6-8", slow: true }, { id: "pumping", label: "Pumping, hours", type: "text", value: "6-10, 14-18", slow: true },
      { id: "reuse", label: "Flush with treated water", value: "false", options: [["false", "No"], ["true", "Yes"]] },
      { id: "days", label: "Days of water below", value: 1, min: 0, max: 15, more: true }, { id: "fire", label: "Kept for fire, litres", value: 0, min: 0, max: 5000000, more: true },
      { id: "sewage", label: "Leaves as sewage, %", value: 80, min: 1, max: 100, more: true }, { id: "depth_below", label: "Water in lower tank, m deep", value: 2, min: 0.5, max: 6, more: true }, { id: "depth_above", label: "Water in upper tank, m deep", value: 1.2, min: 0.3, max: 5, more: true },
    ],
  },
  people: {
    name: "People", heading: "How many people will live here?",
    lead: "Give the counts of past censuses. Every method is tried on the years that are known, and the best one looks ahead.",
    files: [{ id: "file", label: "Open the census list", hint: "Year and people, Excel or CSV", accept: ".xlsx,.csv", optional: true }], typed: "Type the counts", example: { file: "census.csv" }, preset: { area: 25, family: 4.6 },
    path: ["Give the counts", "Set the area and the years", "Compare the methods and download"],
    doing: "Trying every method on the past counts.", set: "The place", check: "The forecast", kinds: ["pdf", "dxf", "xlsx"], choices: true,
    fields: [
      { id: "counts", label: "Census year and people, one a line", type: "area", wide: true, slow: true, value: "1991, 58200\n2001, 79400\n2011, 104900", when: noFile },
      { id: "years", label: "Look ahead to", type: "text", value: "2031, 2041", slow: true }, { id: "method", label: "Method", value: "auto", wide: true },
      { id: "area", label: "Area, sq km", value: 25, min: 0.001, max: 100000 }, { id: "net", label: "Of it for homes and what serves them, %", value: 60, min: 1, max: 100 },
      { id: "family", label: "People in a home", value: "", hint: "to count homes", min: 1, max: 20 }, { id: "homes", label: "Homes lived in today", value: "", hint: "if known", min: 0, step: 1, when: (v) => v.family },
      { id: "today", label: "Today, year", value: "", hint: "last census", min: 1800, max: 9999, step: 1, more: true }, { id: "most", label: "Never more people than", value: "", hint: "no limit", min: 0, step: 1, more: true },
      { id: "wards", label: "Wards: name, people, hectares, one a line", type: "area", wide: true, slow: true, value: "", hint: "West, 48200, 1100", more: true },
    ],
  },
  needs: {
    name: "Services", heading: "What do so many people need?",
    lead: "Schools, clinics, halls, parks, police and shops with their land, and the water, sewage, power and waste of a town.",
    typed: "Type the people", preset: { people: 150000, area: 1200 },
    path: ["Type the people", "Say what is there", "See what is missing and download"],
    doing: "Counting the services.", set: "The place", check: "What is needed", kinds: ["pdf", "dxf", "xlsx"], choices: true,
    fields: [
      { id: "people", label: "People to plan for", value: 150000, min: 1, max: 1e9, step: 1 }, { id: "today", label: "People today", value: "", hint: "to compare", min: 1, step: 1 },
      { id: "area", label: "Area of the plan, hectares", value: "", hint: "for the share", min: 0.01 }, { id: "group", label: "Show", value: "all" },
      { id: "have", label: "What is there: name, number, one a line", type: "area", wide: true, slow: true, value: "", hint: "Primary school, 18" },
      { id: "town", label: "Water network", value: "town", wide: true },
      { id: "own", label: "Own norms: name, people for one, hectares", type: "area", wide: true, slow: true, value: "", hint: "Primary school, 4000, 0.5", more: true },
      { id: "spare", label: "More people from around, %", value: 0, min: 0, max: 100, more: true }, { id: "started", label: "Build the last one from, % of its people", value: 50, min: 0, max: 100, more: true },
      { id: "lost", label: "Water lost in pipes, %", value: 15, min: 0, max: 60, more: true }, { id: "sewage", label: "Water that becomes sewage, %", value: 80, min: 0, max: 100, more: true },
      { id: "each", label: "Electricity a person, kWh a year", value: 1000, min: 0, max: 20000, more: true },
    ],
  },
  spaces: {
    name: "Shared parking", heading: "How many spaces do all uses need together?",
    lead: "Offices are full by day, a cinema in the evening. Type the uses and when their spaces are filled.",
    typed: "Type the uses",
    path: ["Type the uses", "Type the hours of a count", "See the busiest hour and download"],
    doing: "Adding up every hour.", set: "The uses", check: "What is enough", kinds: ["pdf", "dxf", "xlsx"], choices: true,
    fields: [
      { id: "uses", label: "Use, floor in sq m, spaces for 100 sq m", type: "area", wide: true, slow: true, value: "Offices, 5000, 2\nCinema, 2000, 3" },
      { id: "hours", label: "Weekday: use, from hour, to hour, % filled", type: "area", wide: true, slow: true, value: "Offices, 9, 18, 100\nOffices, 18, 9, 5\nCinema, 0, 12, 0\nCinema, 12, 18, 40\nCinema, 18, 24, 100" },
      { id: "weekend", label: "Weekend, the same way", type: "area", wide: true, slow: true, value: "Offices, 0, 24, 5\nCinema, 0, 10, 0\nCinema, 10, 24, 100" },
      { id: "there", label: "Spaces there", value: "", hint: "to compare", min: 0, step: 1 }, { id: "free", label: "Keep free, %", value: 10, min: 0, max: 50 },
      { id: "bikes", label: "Of it for two-wheelers, %", value: 0, min: 0, max: 100 }, { id: "where", label: "They stand", value: "open" },
    ],
  },
  complete: {
    name: "Set check", heading: "Is the set of drawings complete?",
    lead: "Open all sheets of a submission. They are held against the list of the Gujarat rules, Schedule 4a, and you see on which sheet each thing was found.",
    files: [{ id: "files", label: "Open the sheets", hint: "PDF, DWG or DXF, up to 12 files", accept: ".pdf,.dwg,.dxf", many: true }], go: "Check the set", example: { files: ["approval-set.pdf"] },
    path: ["Open all sheets", "See what was not found", "Print the list"],
    doing: "Reading every sheet.", set: "The set", check: "What was found", kinds: ["pdf", "xlsx"],
    fields: [{ id: "hectares", label: "Area of the plot, hectares", value: 0, min: 0, max: 10000, hint: "over 10: site plan 1:1000" }],
    tip: "It reads titles and words. Whether a drawing is right, a person has to see.",
  },
  air: {
    name: "Air", heading: "Does the wind go through?",
    lead: "Open a floor plan. For wind from eight sides you see how often the air of every room changes.",
    files: [{ id: "file", label: "Open the floor plan", hint: "PDF, DWG, DXF or a photo", optional: true }], typed: "Type one room", example: { file: "flat.pdf" },
    path: ["Open the plan", "Set the wind and the windows", "Check every room and download"],
    doing: "Letting the wind through.", set: "The wind", check: "The air", kinds: ["pdf", "dwg", "dxf", "xlsx"], choices: true,
    fields: [
      { id: "main", label: "Wind from", value: "SW" }, { id: "met", label: "Wind in the open, m/s", value: 2, min: 0.1, max: 30 },
      { id: "width", label: "Width of the room, m", value: 3.6, min: 1, max: 60, when: noFile }, { id: "depth", label: "Depth, m", value: 4.5, min: 1, max: 60, when: noFile },
      { id: "front", label: "Windows below, sq m", value: 1.8, min: 0.1, max: 300, when: noFile }, { id: "back", label: "Windows above, sq m", value: 0, min: 0, max: 300, when: noFile },
      { id: "north", label: "North, degrees from up", value: 0, min: -360, max: 360 }, { id: "opens", label: "Part of a window that opens, %", value: 50, min: 5, max: 100 },
      { id: "doors", label: "Doors inside", value: "true", options: [["true", "Stand open"], ["false", "Are shut"]] }, { id: "around", label: "Around it", value: "some", wide: true },
      { id: "terrain", label: "Land", value: "city", wide: true, more: true }, { id: "height", label: "Windows above the ground, m", value: 4.5, min: 0.5, max: 30, more: true }, { id: "tall", label: "Height of the rooms, m", value: 3, min: 2, max: 12, more: true },
    ],
  },
  swept: {
    name: "Swept path", heading: "Does the vehicle get round?",
    lead: "A fire engine, a refuse truck or your own vehicle at a corner, or along a line in your drawing.",
    files: [{ id: "file", label: "Open the drawing", hint: "with the way as one line on its own layer", accept: ".dwg,.dxf", optional: true }], typed: "Type a corner", example: { file: "yard.dxf" }, preset: { vehicle: "refuse" },
    path: ["Choose the vehicle", "Type the corner or open the drawing", "Check the kerbs and download"],
    doing: "Driving every possible line.", set: "The vehicle", check: "What it needs", kinds: ["pdf", "dwg", "dxf", "xlsx"],
    fields: [
      { id: "vehicle", label: "Vehicle", value: "fire", wide: true, options: [["fire", "Fire engine, 8.5 m"], ["refuse", "Refuse truck, 7.5 m"], ["car", "Car, 4.5 m"], ["own", "Own vehicle"]] },
      { id: "length", label: "Length, m", value: 8.5, min: 1, max: 30, when: own2 }, { id: "width", label: "Width, m", value: 2.5, min: 0.5, max: 5, when: own2 },
      { id: "base", label: "Between the axles, m", value: 4.5, min: 0.5, max: 20, when: own2 }, { id: "front", label: "In front of the axle, m", value: 1.5, min: 0, max: 6, when: own2 },
      { id: "track", label: "Between the wheels, m", value: 2, min: 0.3, max: 4, when: own2 }, { id: "lock", label: "Wheel turns, degrees", value: 40, min: 5, max: 70, when: own2 },
      { id: "wide_in", label: "Street it comes from, m", value: 9, min: 2, max: 60, when: noFile }, { id: "wide_out", label: "Street it goes to, m", value: 9, min: 2, max: 60, when: noFile },
      { id: "side", label: "Turns", value: "left", options: [["left", "Left"], ["right", "Right"]], when: noFile }, { id: "angle", label: "By, degrees", value: 90, min: 20, max: 135, when: noFile },
      { id: "kerb", label: "Kerb radius, m", value: 3, min: 0, max: 30, when: noFile }, { id: "crossing", label: "The streets", value: "false", options: [["false", "End here, a bend"], ["true", "Go on, a crossing"]], when: noFile },
      { id: "whole", label: "It may use", value: "false", options: [["false", "Its own half"], ["true", "The whole street"]], when: noFile },
      { id: "layer", label: "Layer of the way", type: "text", value: "path", slow: true, when: hasFile }, { id: "back", label: "It drives", value: "false", options: [["false", "Forward"], ["true", "Backward"]], when: hasFile },
      { id: "axle", label: "The line is the way of the", value: "front", options: [["front", "Front axle"], ["rear", "Rear axle"]], when: hasFile },
      { id: "clear", label: "Keep free, m", value: 0.3, min: 0, max: 5 }, { id: "ease", label: "Way to turn the wheel, m", value: 4, min: 0.5, max: 30, more: true, when: noFile },
    ],
    tip: "The sizes of the vehicles are examples. Check them with the data sheet, and the fire engine with your fire officer.",
  },
  storm: {
    name: "Storm water", heading: "Where does the rain go?",
    lead: "Type the areas of a site. You get the rain that runs off, the tank that holds it back and, from a list, every drain with its size.",
    files: [{ id: "file", label: "Add the list of drains", hint: "Excel with places and drains", accept: ".xlsx", optional: true }], typed: "Type the areas", example: { file: "drains.xlsx" },
    path: ["Type the areas and the rain", "Add the drains if there are any", "Check and download"],
    doing: "Letting it rain.", set: "The site", check: "The water", kinds: ["pdf", "dwg", "dxf", "xlsx"],
    fields: [
      { id: "roof", label: "Roofs, sq m", value: 600, min: 0 }, { id: "paved", label: "Paving, sq m", value: 500, min: 0 },
      { id: "loose", label: "Loose stone, sq m", value: 0, min: 0 }, { id: "green", label: "Green, sq m", value: 900, min: 0 },
      { id: "rain", label: "The rain", value: "daily", wide: true, options: [["daily", "Heaviest day, mm"], ["idf", "Formula of the rain station"]] },
      { id: "mm", label: "In 24 hours, mm", value: 150, min: 1, max: 2000, when: (v) => v.rain === "daily" }, { id: "years", label: "Comes once in, years", value: 5, min: 1, max: 1000 },
      { id: "a", label: "a, in a T^m / (t + b)^n", value: 1000, min: 0.001, when: idf }, { id: "m", label: "m", value: 0.2, min: 0, max: 2, when: idf }, { id: "b", label: "b, minutes", value: 10, min: 0, max: 500, when: idf }, { id: "n", label: "n", value: 0.8, min: 0.01, max: 3, when: idf },
      { id: "allowed", label: "May leave, litres a second", type: "text", value: "", hint: "as before building", slow: true }, { id: "soil", label: "Soil takes in, mm an hour", value: 25, min: 0.01, max: 5000 },
      { id: "c_roof", label: "Runs off roofs, share", value: 0.9, min: 0.01, max: 1, more: true }, { id: "c_paved", label: "Off paving", value: 0.8, min: 0.01, max: 1, more: true }, { id: "c_loose", label: "Off loose stone", value: 0.5, min: 0.01, max: 1, more: true },
      { id: "c_green", label: "Off green", value: 0.25, min: 0.01, max: 1, more: true }, { id: "c_before", label: "Before building", value: 0.3, min: 0.01, max: 1, more: true },
      { id: "tc", label: "Minutes to the drain", value: 10, min: 5, max: 600, more: true }, { id: "tc_before", label: "Minutes before building", value: 15, min: 5, max: 600, more: true },
      { id: "deep", label: "Water in the tank, m deep", value: 1.5, min: 0.2, max: 10, more: true }, { id: "pit_wide", label: "Trench, m wide", value: 2, min: 0.1, max: 100, more: true }, { id: "pit_deep", label: "Trench, m deep", value: 3, min: 0.1, max: 30, more: true },
      { id: "voids", label: "Gaps in the stone, %", value: 40, min: 1, max: 100, more: true }, { id: "hours", label: "Empty after, hours", value: 48, min: 1, max: 1000, more: true },
      { id: "slow", label: "Drains, least m/s", value: 0.6, min: 0.01, max: 5, more: true, when: hasFile }, { id: "fast", label: "Drains, most m/s", value: 3, min: 0.1, max: 20, more: true, when: hasFile },
      { id: "cover", label: "Earth over pipes, m", value: 0.9, min: 0, max: 10, more: true, when: hasFile }, { id: "rough", label: "Roughness of pipes", value: 0.013, min: 0.005, max: 0.1, more: true, when: hasFile },
    ],
  },
  vastu: {
    name: "Vastu", heading: "Do the rooms lie in the right directions?",
    lead: "Every room is held against the old texts and today's custom, with the source beside it. Rooms that could change places are shown on a second sheet.",
    files: [{ id: "file", label: "Open the floor plan", accept: PLAN }], example: { file: "flat.pdf" },
    path: ["Open the floor plan", "Set where north is", "Check the rooms and download"],
    doing: "Finding the rooms and their directions.", set: "The plan", check: "The rooms", kinds: ["pdf", "dwg", "dxf", "xlsx"],
    fields: [
      { id: "north", label: "North, degrees clockwise from the top of the drawing", value: 0, min: -360, max: 360, wide: true },
      { id: "wet", label: "The kitchen may change places", value: "false", options: [["false", "No"], ["true", "Yes"]], wide: true },
      { id: "own", label: "Your own rules, one a line", type: "area", value: "", wide: true, hint: "Kitchen: SE, NW; not NE\nPooja room: NE, E", more: true },
    ],
    tip: "Vastu is custom, not a building rule. Consultants differ, so you can type your own rules.",
  },
  daylight: {
    name: "Daylight", heading: "How much daylight does a room get?",
    lead: "From your floor plan or a typed room. You see where it is bright, where it is dark, and which window helps most.",
    files: [{ id: "file", label: "Open the floor plan", accept: PLAN, optional: true }], typed: "Type one room", example: { file: "flat.pdf" },
    path: ["Open the plan or type a room", "Set the windows", "Check every room and download"],
    doing: "Measuring the sky that every point can see.", set: "The room", check: "The light", kinds: ["pdf", "dwg", "dxf", "xlsx"],
    fields: [
      { id: "width", label: "Room, m wide", value: 4, min: 1, max: 60, when: noFile }, { id: "depth", label: "Room, m deep", value: 5, min: 1, max: 60, when: noFile },
      { id: "windows", label: "Windows in the front wall", value: 1, min: 1, max: 12, step: 1, when: noFile }, { id: "wide", label: "Width of a window, m", value: 1.8, min: 0.2, max: 30, when: noFile },
      { id: "sill", label: "Sill, m high", value: 0.9, min: 0, max: 8 }, { id: "head", label: "Top of the window, m", value: 2.1, min: 0.3, max: 12 }, { id: "tall", label: "Ceiling, m high", value: 3, min: 2, max: 12 },
      { id: "chajja", label: "Sunshade, m deep", value: 0.6, min: 0, max: 6 }, { id: "block", label: "Building opposite, m high", value: 0, min: 0, max: 500, when: noFile }, { id: "away", label: "How far away, m", value: 9, min: 0.5, max: 500, when: (v) => noFile() && +v.block },
      { id: "target", label: "Wished daylight factor, %", value: 2, min: 0, max: 50 }, { id: "lux", label: "Light outside, lux", value: 8000, min: 100, max: 100000, more: true },
      { id: "plane", label: "Table height, m", value: 0.8, min: 0, max: 3, more: true }, { id: "glass", label: "Glass lets through, %", value: 75, min: 1, max: 100, more: true },
    ],
    tip: "The wished factor is your choice. Ask for the figure of the code that applies to you.",
  },
  energy: {
    name: "Heat", heading: "How much heat do walls and windows let in?",
    lead: "Checked against Eco-Niwas Samhita 2018, India's energy code for homes. You also see which one change would help most.",
    files: [{ id: "file", label: "Open the floor plan", hint: "PDF, DWG, DXF or a photo", accept: PLAN, optional: true }], typed: "Type a plain block", example: { file: "flat.pdf" }, choices: true,
    path: ["Open the plan or type a block", "Set place, walls and glass", "See the heat of every side and download"],
    doing: "Adding up the heat of every wall and window.", set: "The building", check: "The code", kinds: ["pdf", "dwg", "dxf", "xlsx"],
    fields: [
      { id: "place", label: "Place", value: "Ahmedabad", wide: true }, { id: "lat", label: "Degrees north of the equator", value: 23, min: 0, max: 40, when: (v) => /^[a-z]/.test(v.place) },
      { id: "width", label: "Front, m", value: 15, min: 2, max: 500, when: noFile }, { id: "depth", label: "Depth, m", value: 10, min: 2, max: 500, when: noFile },
      { id: "front", label: "Glass in front, %", value: 20, min: 0, max: 95, when: noFile }, { id: "back", label: "Glass behind, %", value: 20, min: 0, max: 95, when: noFile },
      { id: "left", label: "Glass left, %", value: 10, min: 0, max: 95, when: noFile }, { id: "right", label: "Glass right, %", value: 10, min: 0, max: 95, when: noFile },
      { id: "north", label: "North, degrees from up", value: 0, min: -360, max: 360 }, { id: "floors", label: "Equal floors", value: 1, min: 1, max: 100, step: 1 },
      { id: "wall", label: "Outer walls", value: "brick230", wide: true }, { id: "u_wall", label: "U value of the walls", value: 2, min: 0.05, max: 10, when: (v) => v.wall === "own" },
      { id: "roof", label: "Roof", value: "lime", wide: true }, { id: "u_roof", label: "U value of the roof", value: 1.2, min: 0.05, max: 10, when: (v) => v.roof === "own" },
      { id: "chajja", label: "Sunshade, m deep", value: 0.6, min: 0, max: 5 }, { id: "shgc", label: "Sun through the glass (SHGC)", value: 0.8, min: 0.01, max: 1, hint: "clear glass 0.8" },
      { id: "opens", label: "Windows", value: "sliding2", options: [["sliding2", "Slide, 2 panes"], ["sliding3", "Slide, 3 panes"], ["casement", "Open like a door"]] },
      { id: "doors", label: "Balcony doors", value: "auto", options: [["auto", "Wide ones are glass"], ["glass", "All are glass"], ["solid", "All are solid"]], more: true },
      { id: "u_glass", label: "U value of the glass", value: 5.8, min: 0.2, max: 10, more: true }, { id: "light", label: "Light through the glass, %", value: 85, min: 1, max: 100, more: true }, { id: "u_door", label: "U value of the doors", value: 2.4, min: 0.05, max: 10, more: true },
      { id: "tall", label: "Floor to floor, m", value: 3, min: 2, max: 8, more: true }, { id: "sill", label: "Sill, m high", value: 0.9, min: 0, max: 5, more: true }, { id: "head", label: "Top of the window, m", value: 2.1, min: 0.3, max: 8, more: true },
    ],
    tip: "The glass is plain clear glass until you type other figures. Its maker gives the SHGC and the U value.",
  },
  structure: {
    name: "Structure", heading: "Which columns and beams does the building need?",
    lead: "Columns, beams, slabs, footings and their steel, placed along your walls and worked out for loads and earthquakes by the Indian codes. A first design for your structural engineer.",
    files: [{ id: "file", label: "Open the floor plan", hint: "PDF, DWG, DXF or a photo", accept: PLAN, optional: true }], typed: "Type the spans", example: { file: "flat.pdf" },
    path: ["Open the plan or type the spans", "Set floors, earthquake zone and soil", "Look at the sheets, download"],
    doing: "Working out every beam and column, again and again until all hold.", set: "The building", check: "What to know", kinds: ["pdf", "dwg", "dxf", "xlsx", "dae"],
    groups: { COLUMNS: "Columns", BEAMS: "Beams", SLABS: "Slabs", FOOTINGS: "Footings", PLAN: "Walls", STEEL: "Bars", LINKS: "Links", WORDS: "Words" },
    fields: [
      { id: "across", label: "Spans across, m", type: "text", value: "4, 4, 3.5", when: noFile, slow: true }, { id: "along", label: "Spans up the sheet, m", type: "text", value: "4, 4.5", when: noFile, slow: true },
      { id: "floors", label: "Floors", value: 4, min: 1, max: 15, step: 1, slow: true }, { id: "high", label: "Floor to floor, m", value: 3, min: 2.6, max: 5, slow: true },
      { id: "zone", label: "Earthquake zone", value: "III", wide: true, options: [["II", "II: Hyderabad, Bengaluru, Jaipur"], ["III", "III: Ahmedabad, Surat, Vadodara, Rajkot, Mumbai"], ["IV", "IV: Delhi, Chandigarh, Dehradun"], ["V", "V: Bhuj, Guwahati"]] },
      { id: "soil", label: "Ground", value: "medium", options: [["hard", "Rock, hard soil"], ["medium", "Medium soil"], ["soft", "Soft soil"]] }, { id: "bearing", label: "It safely carries, kN/sq m", value: 150, min: 40, max: 600, slow: true, hint: "from the soil test" },
      { id: "importance", label: "People in it", value: "1.2", wide: true, options: [["1", "A few: house, small building"], ["1.2", "Over 200: flats, offices, shops"], ["1.5", "School, hospital, hall, fire station"]] },
      { id: "fck", label: "Concrete", value: "25", options: [["25", "M25"], ["30", "M30"], ["35", "M35"], ["40", "M40"]] }, { id: "fy", label: "Steel", value: "500", options: [["415", "Fe 415"], ["500", "Fe 500"], ["550", "Fe 550"]] },
      { id: "span", label: "Widest slab, m", value: 5, min: 3, max: 7, more: true, slow: true, when: () => !noFile() }, { id: "part", label: "Building on the sheet, 1 is the largest", value: 1, min: 1, max: 50, step: 1, more: true, slow: true, when: () => !noFile() },
      { id: "live", label: "People and furniture, kN/sq m", value: 2, min: 1.5, max: 5, more: true, slow: true, when: noFile }, { id: "deep", label: "Top of footings below plinth, m", value: 1.5, min: 1, max: 4, more: true, slow: true },
      { id: "finish", label: "Floor finish, kN/sq m", value: 1, min: 0.5, max: 4, more: true, slow: true }, { id: "infill", label: "Brick walls between the columns", value: "true", options: [["true", "Yes"], ["false", "No, glass or open"]], more: true },
    ],
    tip: "Zones are those of IS 1893:2016, table and map. Check yours there.",
  },
  cooling: {
    name: "Cooling", heading: "Which air conditioner does every room need?",
    lead: "The heat of every room, hour by hour on a hot day and on a humid one. Then the size of each machine, its place and its pipe.",
    files: [{ id: "file", label: "Open the floor plan", hint: "PDF, DWG, DXF or a photo", accept: PLAN, optional: true }], typed: "Type one room", example: { file: "flat.pdf" }, choices: true,
    path: ["Open the plan or type a room", "Set city, walls and glass", "See every room and download"],
    doing: "Following the heat through every wall for seven days.", set: "The rooms", check: "What to know", kinds: ["pdf", "dwg", "dxf", "xlsx"],
    fields: [
      { id: "city", label: "City", value: "Ahmedabad", wide: true },
      { id: "use", label: "Use", value: "Bedroom", options: [["Bedroom", "Bedroom"], ["Living room", "Living room"], ["Office", "Office"]], when: noFile }, { id: "outer", label: "Walls to the open air", value: 2, min: 1, max: 4, step: 1, when: noFile },
      { id: "width", label: "Window wall, m", value: 3.5, min: 1.5, max: 100, when: noFile }, { id: "depth", label: "Depth, m", value: 4, min: 1.5, max: 100, when: noFile },
      { id: "glass", label: "Glass in that wall, %", value: 20, min: 0, max: 95, when: noFile }, { id: "north", label: "North, degrees from up", value: 0, min: -360, max: 360 },
      { id: "names", label: "Rooms to cool", type: "text", value: "", wide: true, hint: "empty: bedrooms, living rooms and offices", when: () => !noFile() },
      { id: "wall", label: "Outer walls", value: "brick230", wide: true }, { id: "roof", label: "Roof", value: "lime", wide: true },
      { id: "chajja", label: "Sunshade, m deep", value: 0.6, min: 0, max: 5 }, { id: "shgc", label: "Sun through the glass (SHGC)", value: 0.8, min: 0.01, max: 1, hint: "clear glass 0.8" },
      { id: "inside", label: "Degrees inside", value: 25, min: 18, max: 30 }, { id: "hours", label: "The machine runs", value: "used", options: [["used", "When used"], ["all", "Day and night"]] },
      { id: "spare", label: "Larger than needed by, %", value: 10, min: 0, max: 100, more: true }, { id: "people", label: "People in a room, 0: by its use", value: 0, min: 0, max: 500, more: true },
      { id: "damp", label: "Humidity inside, %", value: 55, min: 30, max: 70, more: true }, { id: "leak", label: "Air changes an hour", value: 0.5, min: 0, max: 20, more: true },
      { id: "swing", label: "Degrees between night and day, 0: usual", value: 0, min: 0, max: 25, more: true }, { id: "u_glass", label: "U value of the glass", value: 5.8, min: 0.5, max: 6.5, more: true },
      { id: "tall", label: "Floor to floor, m", value: 3, min: 2.4, max: 8, more: true }, { id: "sill", label: "Sill, m high", value: 0.9, min: 0, max: 5, more: true }, { id: "head", label: "Top of the window, m", value: 2.1, min: 0.3, max: 8, more: true },
    ],
    tip: "Shade and insulation first: then a smaller machine is enough, for every summer to come.",
  },
  signals: {
    name: "Signals", heading: "How long should every road have green?",
    lead: "From the traffic counts: cycle and greens for each part of the day, and signals along a road that open one after the other.",
    files: [{ id: "file", label: "Open the list of roads", hint: "Junction, At m, Road, Phase, Width m, and one column with PCU an hour for each period. Also: Slope %, People cross m, Way (out or in), Green now s", accept: ".xlsx,.csv,.txt" }], example: { file: "signals.csv" }, choices: true,
    path: ["Open the list", "Set the speed and the limits", "Look at the sheets, download"],
    doing: "Trying every cycle and every offset.", set: "The signals", check: "What it brings", kinds: ["pdf", "dwg", "dxf", "xlsx"],
    fields: [
      { id: "speed", label: "Speed of the green wave, km/h", value: 40, min: 5, max: 100 }, { id: "favour", label: "Green wave", type: "select", value: "both", options: [["both", "The same both ways"]], wide: true },
      { id: "cycle", label: "Cycle, s, 0 finds it", value: 0, min: 0, max: 240, step: 5 }, { id: "longest", label: "Longest cycle, s", value: 120, min: 30, max: 240, step: 5 },
      { id: "amber", label: "Amber, s", value: 3, min: 2, max: 5, step: 1, more: true }, { id: "red", label: "All red, s", value: 2, min: 0, max: 10, step: 1, more: true }, { id: "lost", label: "Lost in each phase, s", value: 2, min: 0, max: 10, more: true },
      { id: "minutes", label: "The peak lasts, minutes", value: 15, min: 1, max: 120, more: true }, { id: "give", label: "More waiting allowed for a wider wave, %", value: 10, min: 0, max: 100, more: true },
    ],
    tip: "Count in PCU: a bus or truck counts for more than a car, a two-wheeler for less. Right turns that wait for a gap need their own line.",
  },
  streets: {
    name: "Cost of streets", heading: "What do the streets cost?",
    lead: "From the widths and lengths: the layers of the road, the quantities and the money, by the official rate books.",
    files: [{ id: "file", label: "Open the list of streets", hint: "Excel or CSV: Street, Width m, Length m, and if you like Trucks a day and Paving. Or a drawing with the middle lines, the width in the layer name, like ROAD 18 M", accept: ".xlsx,.csv,.txt,.dwg,.dxf", optional: true }], typed: "Type the streets", example: { file: "streets.csv" }, choices: true,
    path: ["Open the list or type the streets", "Set the ground, the trucks and the prices", "Look at the sheets, download"],
    doing: "Adding up every layer.", set: "The streets", check: "The cost", kinds: ["pdf", "dwg", "dxf", "xlsx"],
    fields: [
      { id: "rows", label: "Streets: name, width m, length m, one a line", type: "area", wide: true, slow: true, value: "Main road, 18, 640\nPark lane, 9, 410", when: () => !chosen.file },
      { id: "books", label: "Rate book", type: "select", value: "ahmedabad", options: [["ahmedabad", "Ahmedabad"]] }, { id: "paving", label: "Paving", type: "select", value: "asphalt", options: [["asphalt", "Asphalt"]] },
      { id: "trucks", label: "Trucks and buses a day", value: 50, min: 0, max: 100000 }, { id: "cbr", label: "Strength of the ground, CBR %", value: 5, min: 1, max: 100 },
      { id: "bitumen", label: "Bitumen today, Rs a tonne", value: 0, min: 0, max: 10000000, hint: "not in any rate book" }, { id: "emulsion", label: "Bitumen emulsion, Rs a tonne", value: 0, min: 0, max: 10000000 },
      { id: "drain", label: "Storm water pipe", type: "select", value: "0", options: [["0", "None"]] }, { id: "sewer", label: "Sewer", type: "select", value: "0", options: [["0", "None"]] },
      { id: "use", label: "Along the streets", value: "homes", options: [["homes", "Homes"], ["shops", "Shops"], ["busy", "Busy market"]], more: true },
      { id: "growth", label: "More traffic each year, %", value: 5, min: 0, max: 20, more: true }, { id: "years", label: "The road lasts, years", value: 15, min: 5, max: 40, step: 1, more: true },
      { id: "damage", label: "Standard axles of a truck, 0 by the code", value: 0, min: 0, max: 20, more: true }, { id: "hills", label: "Hills", value: "no", options: [["no", "No"], ["yes", "Yes"]], more: true },
      { id: "deep", label: "Trenches, m deep", value: 1.5, min: 0.5, max: 1.5, more: true }, { id: "apart", label: "Manholes, m apart", value: 30, min: 5, max: 200, more: true }, { id: "gst", label: "GST, %", value: 18, min: 0, max: 50, more: true },
    ],
    tip: "A first estimate for a plan. The layers need a test of the ground and a count of the trucks.",
  },
  accidents: {
    name: "Accidents", heading: "Where do accidents happen, and is it chance?",
    lead: "From the accident list of the police: the bad places, ranked, the hours and the kinds, and black spots by the rule of the ministry.",
    files: [{ id: "file", label: "Open the accident list", hint: "Date, Time, Killed, Grievous, Minor, Vehicles, Kind, and X and Y, latitude and longitude, or Road and Chainage", accept: ".xlsx,.csv,.txt" }, { id: "plan", label: "Add the roads", hint: "middle lines, one layer for each road", accept: ".dwg,.dxf", optional: true }], example: { file: "accidents.csv", plan: "accident-roads.dxf" },
    path: ["Open the list and the roads", "Set the period", "Look at the places, download"],
    doing: "Putting every accident on its road.", set: "The period", check: "The places", kinds: ["pdf", "dwg", "dxf", "xlsx"],
    fields: [
      { id: "years", label: "Years counted", value: 3, min: 1, max: 30, step: 1 }, { id: "last", label: "Last day counted", type: "text", value: "", hint: "last accident", slow: true },
      { id: "changed", label: "The road was changed on", type: "text", value: "", hint: "a day, if any", slow: true },
      { id: "traffic", label: "Vehicles a day: road, number, one a line", type: "area", wide: true, slow: true, value: "", hint: "needs the roads" },
      { id: "piece", label: "Pieces of the road, m", value: 100, min: 10, max: 5000, more: true }, { id: "band", label: "An accident counts for, m to each side", value: 250, min: 10, max: 10000, more: true }, { id: "snap", label: "At most this far from a road, m", value: 30, min: 0, max: 1000, more: true },
      { id: "stretch", label: "Black spot: stretch, m", value: 500, min: 50, max: 10000, more: true }, { id: "serious", label: "Black spot: fatal or grievous accidents", value: 5, min: 1, max: 1000, step: 1, more: true }, { id: "deaths", label: "Black spot: deaths", value: 10, min: 1, max: 1000, step: 1, more: true },
    ],
    tip: "The list shows where to look, not why it happened. Police lists often miss accidents without a death.",
  },
  noise: {
    name: "Noise", heading: "How loud is the road?",
    lead: "Road noise around buildings, by day and by night, and what a wall would change.",
    files: [{ id: "file", label: "Open the drawing", hint: "buildings closed, roads as lines on their own layer", accept: ".dwg,.dxf", optional: true }], typed: "Type a road", example: { file: "street-noise.dxf" },
    path: ["Type the traffic", "Set the buildings or open them", "Try a wall and download"],
    doing: "Following the sound.", set: "The road", check: "The noise", kinds: ["pdf", "dwg", "dxf", "xlsx"],
    fields: [
      { id: "day_flow", label: "Vehicles an hour by day", value: 1200, min: 1, max: 20000 }, { id: "night_flow", label: "By night", value: 250, min: 1, max: 20000 },
      { id: "heavy", label: "Trucks and buses, %", value: 8, min: 0, max: 100 }, { id: "speed", label: "Speed, km/h", value: 50, min: 30, max: 130 },
      { id: "layer", label: "Layer of the roads", type: "text", value: "road", slow: true, when: hasFile },
      { id: "away", label: "Road to buildings, m", value: 15, min: 1, max: 1000, when: noFile }, { id: "blocks", label: "Buildings", value: 4, min: 0, max: 60, step: 1, when: noFile },
      { id: "wide", label: "A building, m wide", value: 20, min: 3, max: 300, when: noFile }, { id: "deep", label: "A building, m deep", value: 12, min: 3, max: 300, when: noFile }, { id: "gap", label: "Between them, m", value: 9, min: 0, max: 300, when: noFile }, { id: "long", label: "Stretch, m", value: 200, min: 20, max: 5000, when: noFile },
      { id: "floors", label: "Floors", value: 4, min: 1, max: 100, step: 1 }, { id: "homes", label: "Homes on a floor", value: 4, min: 0, max: 1000, step: 1 },
      { id: "zone", label: "Zone", value: "residential", options: [["residential", "Homes"], ["commercial", "Shops and offices"], ["industrial", "Industry"], ["silence", "Silence zone"]] },
      { id: "metric", label: "Show", value: "day", options: [["day", "Day"], ["night", "Night"], ["leq", "24 hours"], ["ldn", "Day and night, night counts more"]] },
      { id: "wall", label: "Try a wall, m high", value: 0, min: 0, max: 20 }, { id: "wall_away", label: "Road to wall, m", value: 6, min: 0.5, max: 1000, when: (v) => +v.wall },
      { id: "met_day", label: "Measured by day, dB(A)", type: "text", value: "", hint: "if known", slow: true, more: true }, { id: "met_night", label: "Measured by night, dB(A)", type: "text", value: "", hint: "if known", slow: true, more: true }, { id: "met_at", label: "Meter to road, m", value: 15, min: 1, max: 500, more: true, when: (v) => v.met_day || v.met_night },
      { id: "heavy_speed", label: "Speed of trucks, km/h", value: 40, min: 30, max: 80, more: true }, { id: "storey", label: "Floor to floor, m", value: 3, min: 2, max: 10, more: true }, { id: "family", label: "People in a home", value: 4.5, min: 0, max: 30, more: true },
      { id: "porous", label: "Ground", value: "false", options: [["false", "Hard"], ["true", "Soft, grass"]], more: true },
    ],
    tip: "The formula was made for German roads and knows no horns. A reading from your road makes the map much better.",
  },
  solar: {
    name: "Solar panels", heading: "What can the sun give on this roof?",
    lead: "Panels are laid out on the roof, shadows counted, and the electricity worked out month by month.",
    files: [{ id: "file", label: "Open the roof (CAD or PDF)", hint: "outline closed, tanks and rooms inside it", accept: CAD, optional: true }], typed: "Type the size",
    path: ["Open or type the roof", "Choose the town and the panel", "Check and download"],
    doing: "Laying the panels and following the sun.", set: "The roof", check: "The panels", kinds: ["pdf", "dwg", "dxf", "xlsx"], choices: true,
    fields: [
      { id: "width", label: "Roof, m east to west", value: 12, min: 1, max: 1000, when: noFile }, { id: "depth", label: "Roof, m north to south", value: 15, min: 1, max: 1000, when: noFile },
      { id: "place", label: "Town", value: "Ahmedabad", wide: true }, { id: "lat", label: "Latitude", value: 23, min: -66, max: 66, when: own },
      { id: "sun", label: "Sun on level ground, kWh a sq m a day, 12 months", type: "text", value: "", wide: true, slow: true, when: own }, { id: "air", label: "Air by day, °C, 12 months", type: "text", value: "", wide: true, slow: true, when: own },
      { id: "watts", label: "A panel, watts", value: 550, min: 10, max: 1000 }, { id: "tilt", label: "Tilt, degrees", type: "text", value: "", hint: "as the latitude", slow: true },
      { id: "faces", label: "Faces, degrees from north", value: 180, min: 0, max: 360 }, { id: "edge", label: "Free at the edge, m", value: 0.6, min: 0, max: 20 },
      { id: "things", label: "On the roof: x, y, width, depth, height, one a line", type: "area", wide: true, slow: true, value: "", hint: "2, 2, 3, 3, 2.5", when: noFile }, { id: "tall", label: "Things on the roof, m high", value: 3, min: 0.1, max: 60, when: hasFile },
      { id: "cost", label: "Cost, ₹", value: 0, min: 0 }, { id: "tariff", label: "Price of a unit, ₹", value: 0, min: 0, max: 100, when: priced },
      { id: "subsidy", label: "Subsidy, ₹", value: 0, min: 0, when: priced }, { id: "export", label: "Paid for a unit you give, ₹", value: 0, min: 0, max: 100, when: priced }, { id: "used", label: "Used in the house, %", value: 70, min: 0, max: 100, when: priced }, { id: "interest", label: "Interest, %", value: 8, min: 0, max: 50, when: priced }, { id: "life", label: "Years", value: 25, min: 1, max: 40, step: 1, when: priced },
      { id: "short", label: "Panel, short side, m", value: 1.134, min: 0.2, max: 3, more: true }, { id: "long", label: "Panel, long side, m", value: 2.278, min: 0.2, max: 4, more: true }, { id: "turn", label: "Roof turned, degrees", value: 0, min: -360, max: 360, more: true, when: noFile },
      { id: "dirt", label: "Lost by dust, %", value: 4, min: 0, max: 60, more: true }, { id: "warmer", label: "Day warmer than the mean, °C", value: 4, min: 0, max: 15, more: true }, { id: "noct", label: "Working heat of the cell, °C", value: 45, min: 25, max: 80, more: true }, { id: "heat", label: "Lost by heat, % a degree", value: -0.35, min: -1, max: 0, more: true },
    ],
    tip: "Sun and air of the towns come from NASA POWER. A structural engineer must check the roof, an electrical engineer the system.",
  },
  schedule: {
    name: "Schedule", heading: "Plan the days and the money",
    lead: "Open a list of works with their days and what comes before. You get the bars, the works that must not slip, and the money by month.",
    files: [{ id: "file", label: "Open the list of works", hint: "Excel or CSV with Code, Work, Days, After", accept: ".xlsx,.csv" }], example: { file: "programme.xlsx" }, preset: { crews: "Masons, 2" },
    path: ["Open the list", "Set the start, holidays and crews", "Check and download"],
    doing: "Putting the works in order.", set: "The dates", check: "The plan", kinds: ["pdf", "xlsx", "xml", "ics", "dwg", "dxf", "csv"],
    fields: [
      { id: "start", label: "Start", type: "date", value: "", slow: true }, { id: "week", label: "Working days", value: "6", options: [["6", "Monday to Saturday"], ["5", "Monday to Friday"], ["7", "Every day"]] },
      { id: "monsoon", label: "Monsoon", type: "text", value: "", hint: "2027-06-15 to 2027-09-30", wide: true, slow: true }, { id: "wet", label: "Digging in the rain, % of a dry day", value: 40, min: 1, max: 99, when: (v) => v.monsoon },
      { id: "holidays", label: "Holidays", type: "text", value: "", hint: "2027-01-26, 2027-11-08 to 2027-11-10", wide: true, slow: true },
      { id: "crews", label: "Crews there are, one a line", type: "area", value: "", hint: "Masons, 2", wide: true, slow: true },
      { id: "advance", label: "Advance, %", value: 10, min: 0, max: 100 }, { id: "kept", label: "Kept back, %", value: 5, min: 0, max: 100 }, { id: "every", label: "A bill every, days", value: 30, min: 1, max: 365, step: 1 }, { id: "wait", label: "Paid after, days", value: 30, min: 0, max: 365, step: 1 },
      { id: "release", label: "Kept money paid after, days", value: 180, min: 0, max: 2000, step: 1, more: true }, { id: "runs", label: "Tries with luck and bad luck", value: 300, min: 0, max: 2000, step: 1, more: true },
    ],
  },
  street: {
    name: "Street design", heading: "Design a street for its width",
    lead: "Type the width. Footpaths, cycle tracks, trees and lanes are fitted by the Indian road codes.",
    typed: "Design a street", next: ["Test this street at a junction", (v) => (v.wide >= 6 && v.wide <= 50 ? `/roads?${new URLSearchParams({ street: v.wide, use: v.use, lanes: v.lanes, cycle: v.cycle, parking: v.parking })}` : "")], path: ["Type the width", "Choose what matters", "Check and download the street"],
    doing: "Drawing the street.", set: "The street", check: "The design", kinds: ["pdf", "dwg", "dxf", "xlsx", "dae"],
    fields: [
      { id: "wide", label: "Width of the street, m", value: 30, min: 2, max: 150 },
      { id: "use", label: "Along the street", value: "homes", options: [["homes", "Homes"], ["shops", "Shops"], ["busy", "Busy market"]] },
      { id: "cycle", label: "Cycle tracks", value: "auto", options: [["auto", "If they fit"], ["yes", "Always"], ["no", "No"]] },
      { id: "parking", label: "Parking", value: "auto", options: [["auto", "If it fits"], ["yes", "Always"], ["no", "No"]] },
      { id: "lanes", label: "Lanes each way", value: "0", options: [["0", "By the width"], ["1", "1"], ["2", "2"], ["3", "3"], ["4", "4"]] },
    ],
  },
};
function shownValues() { return Object.fromEntries((tool.fields || []).filter((f) => !f.hidden && !(f.when && !f.when(values))).map((f) => [f.id, values[f.id]])); }
function noFile() { return !chosen.file; }
function hasFile() { return !!chosen.file; }
function own2(v) { return v.vehicle === "own"; }
function idf(v) { return v.rain === "idf"; }
function priced(v) { return +v.cost > 0; }
function own(v) { return v.place === "own"; }

const tool = TOOLS[location.pathname.slice(1)], base = `/api${location.pathname}`;
const sheet = Sheet($("canvas")), chosen = {}, values = {};
let lists = {};
var made = null; let solid = null, asked = 0, timer = 0;

document.title = `${tool.name}, plan2cad`;
const mine = Object.keys(Work.TOOLS).find((id) => Work.TOOLS[id].page === location.pathname), at = Work.SCALES.findIndex((s) => s.tools.includes(mine)); // the scale this tool belongs to
if (Work.TOOLS[mine].pic) { $("sample").src = `/static/examples/${Work.TOOLS[mine].pic}.svg`; $("sample").hidden = false; }
$("heading").textContent = tool.heading; $("lead").textContent = tool.lead;
$("path").replaceChildren(...tool.path.map((t, n) => el("li", {}, el("b", { textContent: n + 1 }), el("span", { textContent: t }))));
if (tool.set) $("setname").textContent = tool.set;
if (tool.check) $("checkname").textContent = tool.check;
if (!tool.files?.length) $("private").hidden = true;

function say(text) { $("message").textContent = text; $("message").hidden = !text; }
function working(text) { $("doing").textContent = text; $("working").hidden = !text; $("working").classList.toggle("again", !!made); $("empty").hidden = !!text || !!made; }
function called(text) { $("filename").textContent = text; Studio.title(); } // what is on the table

// ---- the first screen
function start() {
  const boxes = (tool.files || []).filter((f) => !f.later).map((f) => {
    const input = el("input", { type: "file", accept: f.accept, multiple: !!f.many }), name = el("small");
    const label = el("label", { className: "button big filebox" }, f.label, name, input);
    input.onchange = () => { take(f.id, input.files[0], input.files); input.value = ""; };
    label.ondragover = (e) => { e.preventDefault(); label.classList.add("over"); };
    label.ondragleave = () => label.classList.remove("over");
    label.ondrop = (e) => { e.preventDefault(); e.stopPropagation(); label.classList.remove("over"); take(f.id, e.dataTransfer.files[0], e.dataTransfer.files); };
    f.show = () => {
      const got = chosen[f.id];
      name.textContent = !got ? f.hint || "" : f.many ? got.length > 2 ? `${got.length} drawings` : got.map((x) => x.name).join(", ") : got.name;
      label.classList.toggle("primary", !got && !((tool.go || tool.place) && f.optional));
    };
    f.show();
    return label;
  });
  const row = el("div", { className: "row" }, ...boxes);
  if (tool.typed) row.append(el("button", { className: boxes.length ? "big" : "big primary", textContent: tool.typed, onclick: run }));
  if (tool.go) { row.classList.add("wrap"); $("go")?.remove(); row.append(el("button", { id: "go", className: "big primary", textContent: tool.go, disabled: true, onclick: run })); ready(); }
  if (tool.example) row.append(el("button", { className: "big", textContent: "Try an example", onclick: example }));
  $("start").replaceChildren(row);
  if (tool.place) finder(row);
}
// A place by its name. The words go to the map search of OpenStreetMap.
function finder(row) {
  const query = el("input", { type: "search", placeholder: "Area, road or latitude, longitude", ariaLabel: "Place" }), list = el("ul", { className: "places" });
  const ask = el("form", { className: "finder" }, query, el("button", { className: "big primary", textContent: "Search" }));
  ask.onsubmit = async (e) => {
    e.preventDefault(); say("");
    if (query.value.trim().length < 2) return query.focus();
    list.replaceChildren(el("li", { textContent: "Searching..." }));
    try {
      const reply = await fetch(`/api/roads/search?q=${encodeURIComponent(query.value.trim())}`), found = await reply.json();
      if (!reply.ok) throw new Error(found.detail);
      list.replaceChildren(...found.map((p) => el("li", {}, el("button", { textContent: p.name, onclick: () => go(p) }))));
      if (!found.length) list.replaceChildren(el("li", { textContent: "Nothing found. Try the area with the city, or paste the numbers from Google Maps." }));
      if (found.length === 1) go(found[0]);
    } catch (err) { list.replaceChildren(); say(err.message || "The map search did not answer. Try again in a minute."); }
  };
  row.append(el("button", { className: "big", textContent: "Try an example", onclick: () => go(tool.place) }));
  $("start").prepend(ask, list);
}
function go(p) {
  Object.assign(values, { lat: p.lat, lon: p.lon, x: 0, y: 0, paint: "", spots: "" });
  const name = p.name.split(",").slice(0, 2).join(",");
  called(name); $("title").value = `${tool.name}, ${name}`.slice(0, 80); fields(); run();
}
function ready() { if ($("go")) $("go").disabled = !tool.files.every((f) => f.optional || chosen[f.id]); }
function take(id, file, all) {
  if (!file) return;
  const kind = tool.files.find((f) => f.id === id);
  const fits = (x) => kind.accept.split(",").some((e) => x.name.toLowerCase().endsWith(e));
  if (![...(kind.many ? all : [file])].every(fits)) return say(`Open one of these: ${kind.accept.replaceAll(".", "").replaceAll(",", ", ").toUpperCase()}.`);
  say(""); chosen[id] = kind.many ? [...(chosen[id] || []), ...all].slice(0, 12) : file; kind.show?.();
  called(Object.values(chosen).filter((f) => f.name).map((f) => f.name).join(" and "));
  if (tool.go) return ready();
  if (tool.files.every((f) => f.optional || chosen[f.id])) run();
}
async function example() {
  try {
    for (const [id, name] of Object.entries(tool.example)) {
      const files = await Promise.all([name].flat().map(async (n) => {
        const reply = await fetch(`/static/examples/${n}`);
        if (!reply.ok) throw new Error();
        return new File([await reply.blob()], n);
      }));
      chosen[id] = Array.isArray(name) ? files : files[0]; tool.files.find((f) => f.id === id).show?.();
    }
    called("Example"); Object.assign(values, tool.preset); fields(); run();
  } catch { say("The example could not be loaded. Check that the server is running."); }
}

// ---- the choices
function fields() {
  const all = tool.fields || [], open = document.activeElement?.id;
  const make = (f) => {
    values[f.id] ??= f.value;
    if (f.hidden) return (f.box = el("span", { hidden: true }));
    if (f.by) { f.options = lists[f.id]?.[values[f.by]] || []; if (!f.options.some(([v]) => v === values[f.id])) values[f.id] = f.options[0]?.[0] ?? ""; }
    const input = f.options
      ? el("select", {}, ...f.options.map(([v, t]) => new Option(t, v, false, String(v) === String(values[f.id]))))
      : f.type === "area" ? el("textarea", { value: values[f.id], rows: 3, placeholder: f.hint || "", spellcheck: false }) : el("input", { type: f.type || "number", value: values[f.id], ...(f.min !== undefined ? { min: f.min } : {}), ...(f.max !== undefined ? { max: f.max } : {}), step: f.step ?? "any", ...(f.hint ? { placeholder: f.hint } : {}) });
    input.id = `f-${f.id}`;
    input[f.slow ? "onchange" : "oninput"] = () => { values[f.id] = input.value; if (f.quiet) return; if (f.sets) { Object.assign(values, f.sets[input.value]); fields(); } if (!input.checkValidity()) return; clearTimeout(timer); timer = setTimeout(() => { if (all.some((x) => x.by === f.id)) fields(); else layoutFields(); if (made) run(); }, f.options ? 0 : 450); };
    const label = el("label", { className: f.wide ? "wide" : "" }, f.label, input);
    f.box = label;
    return label;
  };
  const later = (tool.files || []).filter((f) => f.later).map((f) => {
    const input = el("input", { type: "file", accept: f.accept });
    input.onchange = () => { take(f.id, input.files[0]); fields(); };
    return el("label", { className: "button filebox wide" }, chosen[f.id]?.name || f.label, el("small", { textContent: chosen[f.id] ? "Open another list" : f.hint }), input);
  });
  $("fields").replaceChildren(...later, ...all.filter((f) => !f.more).map(make));
  $("fields2").replaceChildren(...all.filter((f) => f.more).map(make));
  $("extra").hidden = !all.some((f) => f.more);
  if (tool.tip) $("fields").append(el("p", { className: "note wide", textContent: tool.tip }));
  layoutFields(); if (open?.startsWith("f-")) $(open)?.focus();
}
function layoutFields() { for (const f of tool.fields || []) f.box.hidden = f.hidden || !!f.when && !f.when(values); }
$("fields").onsubmit = (e) => e.preventDefault();

function form() {
  const f = new FormData();
  for (const [id, file] of Object.entries(chosen)) for (const one of [file].flat()) f.append(id, one);
  if (made?.sheets) f.append("sheet", made.sheet);
  for (const x of tool.fields || []) if (values[x.id] !== "" && values[x.id] !== undefined && !(x.when && !x.when(values))) f.append(x.id, values[x.id]);
  return f;
}
async function call(url, body) {
  let reply;
  try { reply = await fetch(url, { method: "POST", body }); } catch { throw new Error("The server does not answer. Start it and try again."); }
  if (reply.ok) return reply;
  const detail = await reply.json().then((d) => d.detail, () => null);
  throw new Error(typeof detail === "string" ? detail : Array.isArray(detail) ? `Check the value of ${detail.map((d) => d.loc.at(-1)).join(", ").replaceAll("_", " ")}.` : "Something went wrong. Try again.");
}

// ---- the answer
async function run() {
  const mine = ++asked;
  say(""); working(tool.doing);
  try {
    const data = await (await call(base, form())).json();
    if (mine !== asked) return;
    made = data; working(""); show();
  } catch (e) {
    if (mine !== asked) return;
    working(""); say(e.message); if (!made) sections(false);
  }
}
function sections(on) { $("found").hidden = !on; $("setting").hidden = !(tool.fields || []).length; }
function show() {
  const first = $("canvas").hidden && $("solid").hidden; sections(true);
  $("empty").hidden = true; if ($("solid").hidden) $("canvas").hidden = false;
  $("sheets").hidden = !(made.sheets?.length > 1);
  if (first && !Studio.narrow) Studio.show("work"); // on a phone the drawing comes first
  layoutFields(); sheet.set(made.art, made.box);
  $("sheets").replaceChildren(...(made.sheets || []).map((name, n) => el("button", { textContent: name, ariaPressed: String(made.sheet === n + 1), onclick: () => { made.sheet = n + 1; run(); } })));
  const place = (c) => made.spots?.find((s) => c.text.startsWith(`${s.title.split(" ")[0]} `)); // "3." to its cloud
  $("checks").replaceChildren(...(made.checks || []).map((c) => el("li", { className: c.ok === null ? "ask" : c.ok ? "good" : "bad" }, el("b", { textContent: c.ok === null ? "?" : c.ok ? "✓" : "✗" }), el(place(c) ? "button" : "span", place(c) ? { type: "button", onclick: () => { flat(); sheet.focus(place(c).box); } } : {}, c.text, ...(c.why ? [el("small", { textContent: c.why })] : [])))));
  $("spots").replaceChildren(...(made.spots || []).filter((s) => !(made.checks || []).some((c) => place(c) === s)).map((s) => el("li", {}, el("button", { onclick: () => { flat(); sheet.focus(s.box); } }, el("b", { textContent: s.title }), el("span", { textContent: s.text })))));
  options(made.options);
  $("tables").replaceChildren(...(made.tables || []).map(table));
  $("notes").replaceChildren(...(made.notes || []).map((t) => el("li", { textContent: t })));
  const kinds = (made.kinds || tool.kinds);
  $("files").replaceChildren(el("div", { className: "row" }, ...kinds.map((k, n) => el("button", { className: n ? "" : "primary", textContent: NAMES[k], onclick: (e) => save(k, e.target) }))));
  if (tool.next) {
    const [text, url] = tool.next, go = url({ ...Object.fromEntries(tool.fields.map((f) => [f.id, f.value])), ...values });
    $("next").hidden = !go; Object.assign($("next").firstElementChild, { textContent: text, href: go });
  }
  if (made.view && !$("solid").hidden) solid?.set(made.view); else if (!made.view) flat();
  const measured = Object.fromEntries(Object.entries(made.facts || {})), typed = values.place === "own" ? {} : Project.typed(shownValues());
  if (Object.keys(measured).length || Object.keys(typed).length) Project.offer($("found"), { typed, measured, source: tool.name });
  $("swipe").hidden = !tool.swipe; Studio.hand(); Studio.title(); remember();
  for (const f of tool.fields || []) if (made.used?.[f.id] !== undefined && !values[f.id]) f.box.querySelector("input").placeholder = made.used[f.id];
}
// Other answers to the same question, as small pictures. A click puts one of them on the drawing.
function options(o) {
  $("options").hidden = !o; if (!o) return $("options").replaceChildren();
  const svg = (tag, attrs, ...kids) => { const e = document.createElementNS("http://www.w3.org/2000/svg", tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); e.append(...kids); return e; };
  const thin = Math.max(o.box[2], o.box[3]) / 300;
  $("options").replaceChildren(el("h3", { textContent: o.title }), el("div", { className: "cards" }, ...o.list.map((c) => {
    const on = c.key === o.chosen;
    return el("button", { type: "button", className: "card", ariaPressed: String(on), onclick: () => { if (!on) { values[o.field] = c.key; run(); } } },
      svg("svg", { viewBox: o.box.join(" "), "aria-hidden": "true" }, ...c.parts.map(([d, fill, edge]) => svg("path", { d, fill, "fill-rule": "evenodd", stroke: edge || "none", "stroke-width": edge ? thin : 0 }))),
      el("b", { textContent: c.name }), ...c.rows.map(([what, value, best]) => el("span", {}, el("small", { textContent: what }), el(best ? "strong" : "i", { textContent: value }))));
  })), el("p", { className: "note", textContent: "Click one to see it on the drawing and in 3D. The best figure of each kind is bold." }));
}
function table(t) {
  const cells = (row, tag) => el("tr", {}, ...row.map((c) => el(tag, { className: tag === "td" && /^[^\d]{4}/.test(c) ? "word" : "", textContent: typeof c === "number" ? t.digits ? Number.isInteger(c) && t.rows.every((r) => Number.isInteger(r[row.indexOf(c)])) ? c : c.toFixed(t.digits) : c.toLocaleString("en-IN", { maximumFractionDigits: 2 }) : c })));
  const long = t.rows.length > 14, body = el("table", { className: "grid" }, ...(t.head ? [cells(t.head, "th")] : []), ...t.rows.map((r) => cells(r, "td")));
  const roll = el("div", { className: "roll" }, body);
  return long || t.wide ? el("details", {}, el("summary", { textContent: `${t.title} (${t.rows.length})` }), roll) : el("div", {}, el("h3", { textContent: t.title }), (t.head || t.rows[0] || []).length > 5 ? roll : body);
}
async function save(kind, button) {
  button.disabled = true; say(""); working("Writing the file...");
  try {
    const f = form();
    f.append("kind", kind); f.append("title", $("title").value); f.append("date", new Date().toLocaleDateString("en-GB"));
    const blob = await (await call(`${base}/export`, f)).blob(), name = Object.entries(chosen).filter(([id, f]) => f.name && id !== "template").at(-1)?.[1]?.name.replace(/\.[^.]+$/, "");
    const a = el("a", { href: URL.createObjectURL(blob), download: `${name ? `${name}-` : ""}${location.pathname.slice(1)}${kind === "portal" ? "-portal.zip" : `.${kind}`}` });
    a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  } catch (e) { say(e.message); } finally { button.disabled = false; working(""); }
}

// ---- the shell round the drawing: its tools, its scale, what was done before
function flat() { $("solid").hidden = true; $("canvas").hidden = !made; Studio.hand(); }
function turn3d() {
  if (!$("solid").hidden) return flat();
  $("solid").hidden = false; $("canvas").hidden = true;
  solid ||= View3d($("solid"));
  if (!solid) { flat(); return say("This browser cannot show 3D. Download the file for SketchUp instead."); }
  solid.set(made.view); solid.rise(); Studio.hand();
}
function card(part) { // settings and results lie on one card: the button leads to its part of it
  if (Studio.shown === "work" && card.at === part) { card.at = ""; return Studio.show(""); }
  Studio.show("work"); card.at = part; Studio.hand();
  $(part).scrollIntoView({ block: part === "setting" ? "end" : "start", behavior: Studio.calm ? "auto" : "smooth" }); if (part === "setting") $("side").scrollTo({ top: 0 });
}
let noting = 0;
function remember() { // kept in this browser, to go on with later
  clearTimeout(noting); noting = setTimeout(() => {
    const files = Object.values(chosen).flat(), name = $("filename").textContent || tool.name; if (files.reduce((n, f) => n + f.size, 0) > 40e6) return;
    Studio.keep({ name, chosen: { ...chosen }, values: { ...values }, title: $("title").value, pic: $("canvas").hidden ? "" : Studio.picture($("canvas")) });
  }, 1200);
}
if (tool.swipe) $("swipe").querySelector("input").oninput = (e) => { const v = e.target.value / 100; sheet.swipe = v; sheet.draw(); };
$("groups").replaceChildren(...Object.entries(tool.groups || {}).map(([group, text]) => el("label", { className: "tick" }, el("input", { type: "checkbox", checked: true, onchange: (e) => sheet.hide(group, !e.target.checked) }), text)));
$("again").onclick = () => { location.reload(); };
$("issue").onclick = () => Studio.show(Studio.shown === "get" ? "" : "get");
$("stage").ondragover = (e) => { e.preventDefault(); $("stage").classList.add("drop"); };
$("stage").ondragleave = (e) => { if (!$("stage").contains(e.relatedTarget)) $("stage").classList.remove("drop"); };
$("stage").ondrop = (e) => { e.preventDefault(); $("stage").classList.remove("drop"); const next = (tool.files || []).find((f) => !chosen[f.id]) || tool.files?.at(-1); if (next) take(next.id, e.dataTransfer.files[0], e.dataTransfer.files); };
const wrong = () => (made?.checks || []).filter((c) => c.ok === false).length;
const local = [
  { id: "p-set", label: "Settings", icon: "spare", key: "S", name: "Settings of this drawing", work: () => card("setting") },
  { id: "p-found", label: "Results", icon: "check", key: "R", name: "What was found and worked out", work: () => card("found") },
  { id: "p-turn", label: "3D", icon: "model", key: "M", name: "See it in 3D", work: turn3d },
  { id: "p-seen", label: "Show", icon: "layers", key: "G", name: "What the drawing shows", work: () => Studio.show(Studio.shown === "seen" ? "" : "seen") },
  { id: "p-fit", label: "All", icon: "fit", key: "F", name: "See the whole drawing", work: () => whole() },
];
const whole = () => { if (solid && !$("solid").hidden) solid.home(); else if (made) sheet.fit(); };
function bar() {
  const open = Studio.shown;
  return local.filter((t) => (t.id !== "p-set" || tool.fields?.length) && (t.id !== "p-seen" || tool.groups) && (t.id !== "p-turn" || !made || made.view)).map((t) => ({ ...t, off: !made, count: t.id === "p-found" ? wrong() || 0 : 0,
    on: { "p-set": open === "work" && card.at === "setting", "p-found": open === "work" && card.at === "found", "p-turn": !$("solid").hidden, "p-seen": open === "seen" }[t.id] }));
}
// Click the side of a plot that lies at a road.
if (tool.sides) sheet.onpick = (x, y, reach) => {
  let best = null, near = reach;
  for (const s of made?.sides || []) for (let i = 0; i + 3 < s.points.length; i += 2) {
    const [a, b, c, d] = s.points.slice(i, i + 4), l = (c - a) ** 2 + (d - b) ** 2, t = l ? Math.max(0, Math.min(1, ((x - a) * (c - a) + (y - b) * (d - b)) / l)) : 0;
    const gap = Math.hypot(x - a - t * (c - a), y - b - t * (d - b));
    if (gap < near) { near = gap; best = s; }
  }
  if (!best) return;
  const on = new Set(made.sides.filter((s) => s.road).map((s) => s.n));
  if (on.has(best.n)) { if (on.size > 1) on.delete(best.n); } else on.add(best.n);
  if (made.checks[0]?.text.startsWith("The road was taken")) { on.clear(); on.add(best.n); }
  values[tool.sides] = [...on].join(","); run();
};
// Click a piece of land to give it another use.
if (tool === TOOLS.landuse) sheet.onpick = (x, y) => {
  const inside = (ring) => { let on = false; for (let i = 0, j = ring.length - 2; i < ring.length; j = i, i += 2) if (ring[i + 1] > y !== ring[j + 1] > y && x < (ring[j] - ring[i]) * (y - ring[i + 1]) / (ring[j + 1] - ring[i + 1]) + ring[i]) on = !on; return on; };
  const piece = made?.pieces.find((p) => p.rings.reduce((on, r) => on !== inside(r), false));
  if (!piece) return;
  const old = values.paint.split(";").filter(Boolean), at = piece.at.join(","), same = old.find((p) => p.startsWith(`${at},`));
  const rest = old.filter((p) => p !== same);
  if (same !== `${at},${values.brush}`) rest.push(`${at},${values.brush}`);
  values.paint = rest.join(";"); run();
};
else if (tool === TOOLS.green) sheet.onpick = (x, y) => {
  const old = values.spots.split(";").filter(Boolean), near = old.findIndex((p) => Math.hypot(p.split(",")[0] - x, p.split(",")[1] - y) < 25);
  if (near >= 0) old.splice(near, 1); else if (old.length < 20) old.push(`${Math.round(x * 10) / 10},${Math.round(y * 10) / 10}`);
  values.spots = old.join(";"); run();
};
// Click the start of the journeys, or the stops of a new line.
else if (tool === TOOLS.transit) sheet.onpick = (x, y) => {
  x = Math.round(x); y = Math.round(y);
  if (Math.max(Math.abs(x), Math.abs(y)) > 1000 * values.reach) return;
  if (values.brush === "start") values.spot = `${x},${y}`;
  else {
    const drawn = values.fresh.split("|").filter(Boolean).map((v) => v.split(";"));
    const near = (p) => Math.hypot(p.split(",")[0] - x, p.split(",")[1] - y) < 20 * values.reach;
    const old = drawn.findIndex((v) => v.some(near));
    if (old >= 0) { drawn[old] = drawn[old].filter((p) => !near(p)); }
    else if (values.brush === "next" || !drawn.length) { drawn.push([`${x},${y}`]); values.brush = "stop"; }
    else drawn[drawn.length - 1].push(`${x},${y}`);
    values.fresh = drawn.filter((v) => v.length).map((v) => v.join(";")).join("|");
  }
  run();
};
// Click a road to widen or close it.
else if (tool === TOOLS.demand) sheet.onpick = (x, y) => {
  const old = values.spots.split(";").filter(Boolean), near = old.findIndex((p) => Math.hypot(p.split(",")[0] - x, p.split(",")[1] - y) < 40 * values.reach);
  const same = near >= 0 && old.splice(near, 1)[0];
  if (!same || !same.endsWith(values.brush)) { if (old.length < 20) old.push(`${Math.round(x)},${Math.round(y)},${values.brush}`); }
  values.spots = old.join(";"); run();
};
else if (tool.place) sheet.onpick = (x, y) => {
  if (!made?.plot || made.sheets[made.sheet - 1].startsWith("Sun") || made.sheets[made.sheet - 1].startsWith("Wind")) return;
  if (Math.hypot(x, y) > 420) { // near the edge the map is read again around the new spot
    values.lat = +(values.lat + y / 111000).toFixed(6); values.lon = +(values.lon + x / 111320 / Math.cos(values.lat * Math.PI / 180)).toFixed(6); x = y = 0;
  }
  values.x = Math.round(x * 10) / 10; values.y = Math.round(y * 10) / 10; run();
};
Studio.start({
  paper: true,
  levels: [at], level: at, own: { [mine]: () => (made ? card("setting") : $("start").querySelector("input,button")?.focus()) },
  bar: { get [at]() { return bar(); } }, hints: { [at]: "Find a tool, a sheet or a setting" },
  title: () => ({ name: tool.name, line: $("filename").textContent || Work.SCALES[at].line }),
  count: () => { const n = wrong(), q = (made?.checks || []).filter((c) => c.ok === null).length; return made?.checks?.length ? { label: n ? `${n} to put right` : q ? `${q} to look at` : "Nothing wrong found", done: !n && !q, open: !n && !!q, work: () => { card.at = ""; card("found"); } } : null; },
  find: () => (made ? [...(made.sheets || []).map((name, n) => ({ name, where: "Sheet", icon: "sheets", lift: 20, work: () => { made.sheet = n + 1; run(); } })),
    ...(tool.fields || []).filter((f) => f.label && !f.box.hidden).map((f) => ({ name: f.label, where: "Setting", icon: "spare", work: () => { Studio.show("work"); if (f.more) $("extra").open = true; $(`f-${f.id}`).scrollIntoView({ block: "center" }); $(`f-${f.id}`).focus(); } }))] : []),
  ongo: () => whole(), onpanel: (now) => { if (!now) card.at = ""; },
  tour: [["This page does one job, and it lies at its own scale. Open your file or type the size, and the drawing comes onto this table.", null], ["Settings and results lie on one card. Change a number and the drawing follows.", () => made && Studio.show("work")], ["Drawings gives you the sheet as PDF, CAD, Excel and 3D. The rule at the right leads to all the other work.", null]],
});
Studio.rule({ read: () => null, write: () => {}, fit: whole });
Studio.wheel($("canvas"), () => bar().filter((t) => !t.off)); Studio.wheel($("solid"), () => bar().filter((t) => !t.off));
(async () => {
  start();
  if (tool.choices) {
    try { lists = await (await fetch(`${base}/choices`)).json(); } catch { say("The server does not answer. Start it and try again."); }
    for (const f of tool.fields) if (!f.by && Array.isArray(lists[f.id])) f.options = lists[f.id];
  }
  await Project.ready; for (const [id, v] of Object.entries(Project.settings())) { const f = (tool.fields || []).find((x) => x.id === id), list = f?.by ? null : f?.options; if (f && (!list?.length || list.some(([k]) => k === v))) values[id] = v; }
  fields();
  const old = await Studio.asked();
  if (old) { Object.assign(chosen, old.chosen); Object.assign(values, old.values); $("title").value = old.title || ""; for (const f of tool.files || []) f.show?.(); called(old.name); fields(); return run(); }
  const given = tool.files && await Handoff.take().catch(() => null);
  if (given) [given].flat().forEach((file, n) => tool.files[n] && take(tool.files[n].id, file));
})();
