"use strict";
// All the work this program can do, and at which scale of the drawing table each piece of it lies.
// Every page has this table, so that everything can be found from everywhere.
const Work = (() => {
  const TOOLS = {
    open: { label: "Open", name: "Paper, PDF or CAD to a measured plan", page: "/plan", icon: "bring", pic: "plan", text: "A photo or scan of a paper plan, a PDF, DWG or DXF becomes clean, measured CAD.", words: "import scan photo trace convert upload file dwg dxf" },
    recent: { label: "Recent", name: "Recent work", icon: "history", text: "Go on where you stopped.", words: "last continue project saved" },
    survey: { label: "Survey", name: "Site survey to map", page: "/survey", icon: "site", pic: "survey", text: "Survey points become contours, cut and fill, and the ground in 3D.", words: "levels contour total station csv earthwork" },
    plot: { label: "What fits", name: "What can I build here?", page: "/plot", icon: "limits", pic: "plot", text: "Margins, floors, area and parking by the rules of the city.", words: "fsi margin setback envelope allowed permissible" },
    size: { label: "Size", name: "Check the size", page: "/plan", icon: "ruler", text: "See how the size was found, or set it from one length you know.", words: "scale measure calibrate length" },
    lines: { label: "Lines", name: "Lines and layers", page: "/plan", icon: "layers", text: "What was found, and every line on its layer.", words: "layer correct issues suspicious" },
    sizes: { label: "Sizes", name: "Sizes, tags and room areas", page: "/plan", icon: "areas", text: "Dimensions, door tags, room areas and the schedule.", words: "dimension tag schedule units feet millimetres" },
    floors: { label: "Floors", name: "Floors of the building", page: "/plan", icon: "floors", text: "Stack the plan of every floor into one building.", words: "storey stack building levels" },
    select: { label: "Select", key: "V", name: "Select and move walls, doors and windows", page: "/plan", icon: "select", text: "Drag a wall, or type its exact size.", words: "edit move wall change plan" },
    wall: { key: "W", label: "Wall", name: "Draw a wall", page: "/plan", icon: "wall", words: "add wall new" },
    door: { key: "D", label: "Door", name: "Put in a door", page: "/plan", icon: "door", words: "add door new" },
    window: { key: "N", label: "Window", name: "Put in a window", page: "/plan", icon: "window", words: "add window new" },
    type: { label: "Type it", name: "Type a change in plain English", page: "/plan", icon: "type", text: "“make the kitchen 500 wider”. You see it before anything changes.", words: "chat say command sentence ask" },
    doubts: { label: "Unsure", name: "Places the software is not sure of", page: "/plan", icon: "ask", words: "uncertain doubt confidence review" },
    options: { label: "Layouts", name: "Find other layouts of a flat", page: "/plan", icon: "layouts", text: "Other ways to lay out the same rooms between the same outer walls.", words: "alternatives design options variants" },
    versions: { label: "Versions", name: "History and versions", page: "/plan", icon: "history", text: "Every step is kept. Go back to any of them, or name one.", words: "undo history revision restore" },
    compare: { label: "Compare", name: "Compare two versions", page: "/compare", icon: "compare", pic: "compare", text: "Every change between two drawings is found, marked and listed.", words: "difference old new revision overlay" },
    check: { label: "Check", name: "Check the whole plan", page: "/plan", icon: "check", text: "Sizes, rooms, doors, walls, stairs and words.", words: "audit mistakes errors problems" },
    rules: { label: "Rules", name: "Check the building rules and correct", page: "/rules", icon: "rules", pic: "rules", text: "Finds what breaks the GDCR and puts the plan right.", words: "gdcr byelaw regulation compliance" },
    mistakes: { label: "Red clouds", name: "Find mistakes in a drawing file", page: "/audit", icon: "cloud", pic: "audit", text: "Wrong sizes, clashing doors and misspelt words, marked on the sheet.", words: "audit review errors cloud" },
    figures: { label: "Project", name: "Your project: rules, floors and rates", page: "/plan", icon: "spare", text: "The effect of a change on area, FSI and cost needs these figures.", words: "rates cost zone impact effect" },
    cad: { label: "CAD", name: "CAD drawing (DWG, DXF)", page: "/plan", icon: "file", text: "For AutoCAD, with sizes and tags on their own layers.", words: "download export autocad dwg dxf" },
    model: { label: "3D files", name: "3D model (SketchUp, Revit)", page: "/plan", icon: "model", text: "DAE for SketchUp, IFC for Revit.", words: "download export dae ifc sketchup revit bim" },
    sheets: { label: "Sheets", name: "Working drawings: plan, elevations, sections", page: "/plan", icon: "sheets", text: "Plan, four elevations and two sections on sheets.", words: "elevation section pdf print" },
    amounts: { label: "Cost", name: "Cost, quantities and areas (Excel)", page: "/plan", icon: "amounts", text: "Priced by the official rate book of Gujarat or your own rates.", words: "boq rate price rupees money sor bill quantity excel cost estimate" },
    details: { label: "Details", name: "Toilet, kitchen, stair, electrical details", page: "/details", icon: "details", pic: "details", text: "A detail sheet for every room, from your floor plan.", words: "enlarged bathroom electrical" },
    approval: { label: "Approval", name: "Approval drawings with Form 6A", page: "/approval", icon: "stamp", pic: "approval", text: "The whole set for the building permission.", words: "permission submission municipal auda amc form" },
    marks: { label: "Marked print", name: "Take over a marked print", page: "/plan", icon: "pen", text: "A photo of a print with corrections becomes changes you look at first.", words: "redline handwritten corrections markup comments" },
    letter: { label: "Letter", name: "Answer an objection letter", page: "/plan", icon: "letter", text: "Every objection is measured on this plan. You decide each answer.", words: "rejection query government scrutiny reply" },
    update: { label: "Update set", name: "Update the whole set", page: "/update", icon: "update", pic: "update", text: "One plan changed: every other drawing follows by itself.", words: "revise coordinate xref" },
    site: { label: "Sun, wind", name: "Site analysis", page: "/site", icon: "sun", pic: "site", text: "Sun, wind, shadows, ground and surroundings from an address.", words: "shadow climate context" },
    landuse: { label: "Land use", name: "Land use map", page: "/landuse", icon: "landuse", pic: "landuse", text: "From an address or your plots, with the areas in hectares.", words: "zoning map colour" },
    layout: { label: "Cut plots", name: "Cut land into plots", page: "/layout", icon: "plots", pic: "layout", text: "Streets, numbered plots, common plot and area table.", words: "subdivision layout" },
    scheme: { label: "TP scheme", name: "Town planning scheme", page: "/scheme", icon: "scheme", pic: "scheme", text: "Original plots to final plots, with Form F filled in.", words: "tp scheme readjustment pooling" },
    parking: { label: "Parking", name: "Parking layout", page: "/parking", icon: "parking", pic: "parking", text: "The most cars around your columns, with ramp and two-wheelers.", words: "basement cars bays" },
    junction: { label: "Junction", name: "Fix a junction", page: "/roads", icon: "junction", pic: "junction", text: "See what is wrong and get the design that moves traffic best.", words: "traffic signal roundabout simulate crossroads" },
    count: { label: "Count", name: "Count traffic from a video", page: "/roads", icon: "film", text: "Every two-wheeler, auto, car, bus and truck, and where each one turns.", words: "video camera vehicles survey" },
    highway: { label: "Road design", name: "Road design", page: "/highway", icon: "road", pic: "highway", text: "Curves, levels, long and cross sections, earthwork.", words: "alignment profile vertical horizontal" },
    street: { label: "Street", name: "Design a street", page: "/street", icon: "cut", pic: "street", text: "Footpaths, cycle tracks, trees and lanes that fit.", words: "cross section footpath cycle" },
    marking: { label: "Marking", name: "Mark a road", page: "/marking", icon: "marking", pic: "road", text: "Lanes, arrows and stop lines on your CAD drawing.", words: "lane paint arrow thermoplastic" },
    report: { label: "Drawings", name: "Junction report, CAD, 3D and figures", page: "/roads", icon: "file", text: "Report for the client, CAD, 3D and Excel of the junction.", words: "download pdf dxf kmz" },
    three: { label: "In 3D", name: "See the building in 3D", page: "/plan", icon: "model", text: "The plan grows into its model, measured from the drawing.", words: "model view turn rise" },
    lift: { label: "Open up", key: "O", name: "Lift the upper floors off", page: "/plan", icon: "layers", words: "explode open floors apart" },
    cut: { label: "Cut", key: "X", name: "Cut the model at a height", page: "/plan", icon: "cut", words: "section slice height" },
    room: { label: "Its size", key: "E", name: "Change the size of a room", page: "/plan", icon: "ruler", text: "Type the size. You see which wall moves.", words: "wider deeper bigger smaller" },
    furniture: { label: "Furniture", name: "Show or hide the furniture", page: "/plan", icon: "box", words: "sofa bed hide" },
  };
  // From the city to the room: seven scales, and at each one the tools that belong to it. The first ones
  // stand in the bar; all of them are in the list of the scale. ratio: where the scale begins on the rule.
  const SCALES = [
    { id: "city", name: "City", line: "Who owns what, and which street goes where", ratio: 60000, tools: ["scheme", "landuse", "highway"] },
    { id: "near", name: "Neighbourhood", line: "Sun, wind, ground and what stands round the plot", ratio: 4000, tools: ["site", "landuse", "layout", "survey", "scheme"] },
    { id: "site", name: "Site", line: "Junctions, streets and the lines on them", ratio: 600, tools: ["junction", "count", "report", "street", "highway", "marking", "survey"] },
    { id: "plot", name: "Plot", line: "What the rules allow, and where the building stands", ratio: 220, tools: ["plot", "parking", "layout", "approval", "survey"] },
    { id: "building", name: "Building", line: "All floors, one over the other", ratio: 140, tools: ["three", "floors", "lift", "cut", "model", "sheets", "amounts", "compare", "update", "approval"] },
    { id: "floor", name: "Floor", line: "Drawn to the millimetre", ratio: 90, tools: ["open", "select", "wall", "door", "window", "check", "options", "sizes", "marks", "letter", "type", "doubts", "figures", "size", "lines", "versions", "rules", "mistakes", "cad", "details", "recent"] },
    { id: "room", name: "Room", line: "One room, and all that is in it", ratio: 35, tools: ["room", "select", "wall", "door", "window", "sizes", "cut", "details", "figures"] },
  ];
  const ICONS = {
    down: "M6 9l6 6 6-6", next: "M9 5l7 7-7 7", close: "M5 5l14 14M19 5 5 19", search: "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0Zm-2 5 6 6",
    sun: "M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0ZM12 1v3m0 16v3M1 12h3m16 0h3M4 4l2 2m12 12 2 2M4 20l2-2M18 6l2-2", moon: "M20 15A9 9 0 0 1 9 4a9 9 0 1 0 11 11Z",
    issue: "M6 18 19 5M7 5h12v12", undo: "M8 5 2 11l6 6M3 11h11a7 7 0 0 1 7 7", redo: "M16 5l6 6-6 6m5-6H10a7 7 0 0 0-7 7",
    plan: "M3 3h18v18H3zM3 13h6m3 0h9M9 3v5m0 5v8m7-8V9", model: "M12 2 22 7.5v10L12 23 2 17.5v-10ZM2 7.5 12 13l10-5.5M12 13v10",
    select: "M5 2l15 11-7.2.6L9 21Z", type: "M2 5h20v14H2zM6 10l3 2-3 2m6 0h5", check: "M4 13l5 5L21 5M4 6h6M15 18h6", compare: "M3 5h6v14H3zM15 5h6v14h-6zM12 2v20",
    fit: "M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6", plus: "M5 12h14M12 5v14", minus: "M5 12h14", layers: "M2 7l10-5 10 5-10 5ZM2 12l10 5 10-5M2 17l10 5 10-5",
    history: "M3 4v6h6M3 10a9 9 0 1 1 2 8M12 7v5l4 2", file: "M5 2h9l5 5v15H5ZM14 2v6h5M9 13h6m-6 4h4", bring: "M12 2v13m-5-5 5 5 5-5M3 15v6h18v-6",
    play: "M6 4l14 8-14 8Z", pause: "M8 4v16M16 4v16", site: "M2 6l7-3 6 3 7-3v15l-7 3-6-3-7 3zm7-3v15m6-12v15", road: "M8 2 3 22M16 2l5 20M12 3v4m0 4v3m0 4v4",
    cut: "M2 12h20M5 9V4h14v5M5 15v5h14v-5", pen: "M4 16 17 3l4 4L8 20l-5 1zm10-10 4 4", letter: "M2 5h20v14H2zM2 6l10 8 10-8", areas: "M3 3h18v18H3zM3 9h18M9 9v12M14 16l3-3m-2 6 4-4",
    rules: "M6 3h12v18H6zM9 7h6m-6 4h6m-6 4h3", parking: "M8 20V4h5a5 5 0 0 1 0 10H8", spare: "M3 5h18M3 12h18M3 19h18M8 3v4m8 3v4M10 17v4", ruler: "M2 8h20v8H2zM6 8v3m4-3v5m4-5v3m4-3v5",
    floors: "M4 4h16v4H4zM4 10h16v4H4zM4 16h16v4H4z", wall: "M2 7h20v10H2zM8 7v5M15 7v5M5 12v5M12 12v5M18 12v5", door: "M5 21V4M5 4a17 17 0 0 1 14 17M2 21h20", window: "M2 9h20v6H2zM2 12h20M12 9v6",
    ask: "M8 9a4 4 0 1 1 5.5 3.7c-1 .5-1.5 1.200-1.500 2.300M12 19v.5", layouts: "M3 3h8v11H3zM13 3h8v6h-8zM13 11h8v10h-8zM3 16h8v5H3z", cloud: "M6 18a4 4 0 0 1-1-8 5 5 0 0 1 9-3 5 5 0 0 1 6 6 3 3 0 0 1-2 5Z",
    sheets: "M3 7h14v14H3zM7 7V3h14v14h-4M6 17h8", amounts: "M4 20V10m5 10V4m5 16v-7m5 7V7M2 20h20", details: "M16 10a6 6 0 1 1-12 0 6 6 0 0 1 12 0Zm-1.500 4.500L21 21M10 7v6M7 10h6", stamp: "M9 3h6l-1 8h5v4H5v-4h5ZM4 20h16",
    update: "M20 11a8 8 0 0 0-14-5L3 9m0-6v6h6M4 13a8 8 0 0 0 14 5l3-3m0 6v-6h-6", limits: "M3 3h18v18H3zM8 8h8v8H8zM3 3l5 5m13-5-5 5M3 21l5-5m13 5-5-5", landuse: "M3 3h18v18H3zM3 12h9M12 3v18M12 15h9M3 3l9 9",
    plots: "M3 3h18v18H3zM3 9h18M3 15h18M9 3v6m6-6v6M9 15v6m6-6v6", scheme: "M4 20 7 4l13 3-2 13ZM5 13l14 1M12 5l-1 15", junction: "M9 2v7H2m13-7v7h7M9 22v-7H2m13 7v-7h7M12 11v2m-1-1h2",
    film: "M3 5h18v14H3zM7 5v14m10-14v14M3 12h4m10 0h4", marking: "M3 21 8 3m13 18L16 3M12 21v-5m0-3V9m0-3V3", place: "M12 22S5 14 5 9a7 7 0 1 1 14 0c0 5-7 13-7 13Zm0-10a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z",
    today: "M3 5h18v16H3zM3 10h18M8 2v5m8-5v5M8 15l3 3 5-5", star: "M12 3l2.700 6 6.300.600-4.800 4.300 1.400 6.400L12 17l-5.600 3.300 1.400-6.400L3 9.600 9.300 9Z", trash: "M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14", lock: "M5 11h14v10H5zM8 11V7a4 4 0 0 1 8 0v4", more: "M5 12h.01M12 12h.01M19 12h.01",
    save: "M4 3h13l3 3v15H4zM8 3v6h8V3M7 21v-8h10v8", photo: "M3 6h5l2-3h4l2 3h5v14H3zM12 16.500a3.500 3.500 0 1 0 0-7 3.500 3.500 0 0 0 0 7Z", box: "M3 3h4M10 3h4M17 3h4v4M21 10v4M21 17v4h-4M14 21h-4M7 21H3v-4M3 14v-4M3 7V3",
  };
  ICONS.say = "M5 7l5 5-5 5M12 17h7";
  // The light that was chosen last, before anything is painted.
  try { const t = JSON.parse(localStorage.getItem("p2c.light")); if (t) document.documentElement.dataset.theme = t; } catch { /* the light of the computer */ }
  return { TOOLS, SCALES, ICONS };
})();
