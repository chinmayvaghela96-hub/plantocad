"use strict";
const $ = (id) => document.getElementById(id);
const LAYERS = [ // on the sheet of paper every layer has its own ink
  ["A-WALL", "Walls", "#26211c", 2.1], ["A-DOOR", "Doors", "#a8501c", 1.5],
  ["A-GLAZ", "Windows", "#1f6f8c", 1.5], ["A-ANNO-DIMS", "Dimensions", "#a3324a", 1],
  ["A-ANNO-TEXT", "Text", "#33684a", 1], ["A-PATT", "Tiles and patterns", "#ab9f88", 0.8],
  ["A-OTHER", "Furniture and other", "#6f5f93", 1],
];
const inks = (wall, door, glass, dims, text, tiles, other) => ({ "A-WALL": wall, "A-DOOR": door, "A-GLAZ": glass, "A-ANNO-DIMS": dims, "A-ANNO-TEXT": text, "A-PATT": tiles, "A-OTHER": other });
const PAPER = Object.fromEntries(LAYERS.map(([id, , color]) => [id, color])), WIDE = Object.fromEntries(LAYERS.map(([id, , , width]) => [id, width]));
// The model lies on the table: what is on its floors is drawn in dark ink, what lies round it in the ink of the table.
const FLOORED = inks("#4c4338", "#6d4a2c", "#2c5a6b", "#6b3a30", "#3a322a", "#0000001a", "#6f604f");
const TABLE = { night: inks("#e9e4d8", "#d9b48e", "#a9c4cf", "#c9a99b", "#d6d0c4", "#ffffff20", "#a39c90"), day: inks("#3b352d", "#8a4c22", "#2c5f74", "#8b4535", "#3f3a33", "#0000001f", "#6d665b") };
const SIGN = { chosen: "#b7561f", unsure: "#c97b14", told: "#3f7f9c", change: "#cf3d26", bad: "#a3240f", ink: "#21201e", paper: "#f7f5ef" };
const canvas = $("canvas"), ctx = canvas.getContext("2d"), stage = $("stage");

let file = null, plan = null, mm = null, byId = new Map(), boxes = new Map();
let view = { x: 0, y: 0, k: 1 }, hidden = new Set(), selected = new Set(), history = [];
let refit = false, marks = null, asked = 0, askTimer = 0, photo = null;
let readPages = new Map(), floors = [], solid = null, here = null, lowering = false; // here: where the plan of now stands in the model
const modes = { 4: true, 5: false, 6: false }, cuts = { 4: 1, 5: 0.52, 6: 0.52 }, dimmer = new Studio.Spring(0, 7); // pages already read, and the storeys, lowest first
let ownSizes = false, mode = "pan", picks = [], band = null, focus = null, snap = null, dirty = false, frame = 0, errand = null;

// ---- geometry ------------------------------------------------------------
function outline(i) {
  if (i.kind === "arc" || i.kind === "circle") {
    const a0 = i.kind === "arc" ? i.a0 : 0;
    const sweep = i.kind === "arc" ? (((i.a1 - i.a0) % 360) + 360) % 360 : 360;
    const n = Math.max(6, Math.ceil(sweep / 6));
    return Array.from({ length: n + 1 }, (_, s) => {
      const a = ((a0 + (sweep * s) / n) * Math.PI) / 180;
      return [i.c[0] + i.r * Math.cos(a), i.c[1] + i.r * Math.sin(a)];
    });
  }
  if (i.kind === "text") {
    const a = (i.rot * Math.PI) / 180, c = Math.cos(a), s = Math.sin(a), [x, y] = i.pts[0];
    return [[0, 0], [i.w, 0], [i.w, i.h], [0, i.h], [0, 0]].map(([u, v]) => [x + u * c - v * s, y + u * s + v * c]);
  }
  return i.closed ? [...i.pts, i.pts[0]] : i.pts;
}
function boundsOf(points) {
  const b = [Infinity, Infinity, -Infinity, -Infinity];
  for (const [x, y] of points) { b[0] = Math.min(b[0], x); b[1] = Math.min(b[1], y); b[2] = Math.max(b[2], x); b[3] = Math.max(b[3], y); }
  return b;
}
let lens = null; // the view of a picture that is being made ahead, with its own height
const toScreen = ([x, y]) => { const v = lens || view; return [(x - v.x) * v.k, (lens ? v.h : canvas.clientHeight) - (y - v.y) * v.k]; };
const toPlan = ([x, y]) => [x / view.k + view.x, (canvas.clientHeight - y) / view.k + view.y];
function segmentDistance([px, py], [ax, ay], [bx, by]) {
  const dx = bx - ax, dy = by - ay, l = dx * dx + dy * dy;
  const t = l ? Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / l)) : 0;
  return Math.hypot(px - ax - t * dx, py - ay - t * dy);
}

// ---- drawing -------------------------------------------------------------
// All that stands still is painted once into a larger picture, a little at a time, and that picture is
// moved and scaled while the hand moves. When the view rests a sharp one takes its place.
const AHEAD = 0.18, SLICE = 6; // the border made ahead, and the milliseconds of work in one frame
let scene = null, work = null, spareCanvas = null, stale = true, former = null, seen = { x: 0, y: 0, k: 0 }, rested = 0, settle = 0;
const melt = new Studio.Spring(1, 9);
function draw() { if (!frame) frame = requestAnimationFrame(() => { frame = 0; paint(); }); }
function redraw() { stale = true; draw(); }
Studio.lit(redraw);

function material(paint, side = 512) { const c = document.createElement("canvas"); c.width = c.height = side; paint(c.getContext("2d"), side); return c; }
let seed = 40; const random = () => ((seed = seed * 16807 % 2147483647) / 2147483647);
const WOOD = material((c, n) => { // three metres of boards
  const board = n / 16;
  for (let y = 0; y < 16; y++) for (let x = -random() * n / 2; x < n; x += n / 1.6) {
    const a = random(); c.fillStyle = `rgb(${208 + a * 22},${178 + a * 24},${141 + a * 30})`; c.fillRect(x, y * board, n / 1.6 - 1.2, board - 1);
    for (let i = 0; i < 9; i++) { c.fillStyle = i % 2 ? "#fff9de24" : "#55351e10"; c.fillRect(x + random() * n / 1.8, y * board + random() * board, n * 0.12, 1); }
  }
}), TILE = material((c, n) => { c.fillStyle = "#c3bbad"; c.fillRect(0, 0, n, n); for (let y = 0; y < 5; y++) for (let x = 0; x < 5; x++) { c.fillStyle = random() > 0.5 ? "#ded7ca" : "#e3dcd0"; c.fillRect(x * n / 5 + 1, y * n / 5 + 1, n / 5 - 2, n / 5 - 2); } }),
  SCREED = material((c, n) => { c.fillStyle = "#e4dccd"; c.fillRect(0, 0, n, n); for (let i = 0; i < 900; i++) { c.fillStyle = i % 2 ? "#ffffff30" : "#6b5a4512"; c.fillRect(random() * n, random() * n, 3, 2); } });
const floorOf = (name) => (/toil|bath|\bw\.?c\b|wash|kitch|util|pantry|store|sto\b|dress|powder/i.test(name) ? TILE : /balc|terr|deck|park|stair|lift|duct|shaft|porch|otta|open|garage|void/i.test(name) || !name ? SCREED : WOOD);

function* lines(pen, ink, reach, thin = 1) { // the drawing itself, and what was added to it
  let n = 0;
  for (const i of plan.items) {
    if (!(++n % 160)) yield;
    if (hidden.has(i.layer)) continue;
    const b = boxes.get(i.id);
    if (!b || b.box[0] > reach[2] || b.box[2] < reach[0] || b.box[1] > reach[3] || b.box[3] < reach[1]) continue;
    pen.strokeStyle = pen.fillStyle = ink[i.layer];
    if (i.kind === "text") {
      const size = (i.h / 0.72) * lens.k;
      if (size < 3 || i.outline) continue;
      const [x, y] = toScreen(i.pts[0]);
      pen.save(); pen.translate(x, y); pen.rotate((-i.rot * Math.PI) / 180);
      pen.font = `500 ${size}px Studio, system-ui, sans-serif`;
      const natural = pen.measureText(i.text).width;
      if (natural && i.w) pen.scale((i.w * lens.k) / natural, 1);
      pen.fillText(i.text, 0, 0); pen.restore();
      continue;
    }
    pen.lineWidth = WIDE[i.layer] * thin;
    pen.setLineDash(i.dashed ? [6, 4] : []);
    pen.beginPath();
    b.points.forEach((p, k) => { const [x, y] = toScreen(p); k ? pen.lineTo(x, y) : pen.moveTo(x, y); });
    pen.stroke();
  }
  pen.setLineDash([]);
}
function outlines(pen, shapes, to) { pen.beginPath(); for (const shape of shapes) for (const ring of shape) { ring.forEach((p, n) => { const [x, y] = toScreen(to(p)); n ? pen.lineTo(x, y) : pen.moveTo(x, y); }); pen.closePath(); } }
function* picture(pen, model) {
  const reach = [lens.x, lens.y, lens.x + lens.w / lens.k, lens.y + lens.h / lens.k], shown = photo && $("photo").checked;
  const under = () => { const b = plan.picture.box, [px, py] = toScreen([b[0], b[3]]); pen.globalAlpha = 0.42; pen.drawImage(photo, px, py, (b[2] - b[0]) * lens.k, (b[3] - b[1]) * lens.k); pen.globalAlpha = 1; };
  if (!model) { // the sheet of paper, as it was given
    const b = plan.extent ||= boundsOf([...boxes.values()].flatMap((o) => [[o.box[0], o.box[1]], [o.box[2], o.box[3]]])), m = Math.max(b[2] - b[0], b[3] - b[1]) * 0.045, [x0, y0] = toScreen([b[0] - m, b[3] + m]), [x1, y1] = toScreen([b[2] + m, b[1] - m]);
    pen.save(); pen.shadowColor = "#0007"; pen.shadowBlur = 46; pen.shadowOffsetY = 20; pen.fillStyle = "#f6f2e9"; pen.fillRect(x0, y0, x1 - x0, y1 - y0); pen.restore();
    if (shown) under();
    yield* lines(pen, PAPER, reach);
    if (marks) paintMarks(pen, PAPER);
    return;
  }
  const { rooms, elements, to, metre } = model, solid = elements.filter((e) => e.kind !== "way");
  const table = TABLE[Studio.day ? "day" : "night"], size = metre * lens.k; // points of the picture in one metre
  if (!lens.still || !here.level) yield* lines(pen, table, reach, 0.9);
  if (marks) paintMarks(pen, table);
  const floors = rooms.map((r) => [r.ring, ...r.holes]), all = solid.map((e) => e.shape), walls = solid.filter((e) => e.kind === "wall" || e.kind === "block").map((e) => e.shape);
  yield;
  // The slab with its shadow on the table, then the floors, the shadows of the walls, and the walls.
  if (!lens.still) { pen.save(); pen.shadowColor = Studio.day ? "#0000004d" : "#000000a6"; pen.shadowBlur = Math.min(90, size * 0.9); pen.shadowOffsetX = size * 0.16; pen.shadowOffsetY = size * 0.4; pen.fillStyle = "#d9cfbd"; outlines(pen, [...floors, ...all], to); pen.fill(); pen.restore(); }
  yield;
  for (const r of rooms) {
    const stuff = pen.createPattern(floorOf(r.names[0] || ""), "repeat"), [x, y] = toScreen(to([0, 0])), k = size * 3 / 512;
    stuff.setTransform(new DOMMatrix([k, 0, 0, k, x, y])); pen.fillStyle = stuff; outlines(pen, [[r.ring, ...r.holes]], to); pen.fill("evenodd");
  }
  yield;
  const openings = solid.filter((e) => e.kind === "door" || e.kind === "window");
  for (const e of openings) { pen.fillStyle = e.kind === "door" ? "#c99c6b" : "#b5cfd6"; outlines(pen, [e.shape], to); pen.fill("evenodd"); }
  pen.save(); outlines(pen, [...floors, ...openings.map((e) => e.shape)], to); pen.clip();
  for (const [blur, dx, dy, dark] of [[0.34, 0.2, 0.24, "#33211159"], [0.07, 0.04, 0.05, "#3321116b"]]) { pen.shadowColor = dark; pen.shadowBlur = Math.min(60, size * blur); pen.shadowOffsetX = size * dx; pen.shadowOffsetY = size * dy; pen.fillStyle = "#fff9eb"; outlines(pen, walls, to); pen.fill(); }
  pen.restore(); yield;
  pen.fillStyle = "#fff9eb"; pen.strokeStyle = "#4c4338"; pen.lineWidth = Math.max(0.7, Math.min(1.5, size * 0.02)); pen.lineJoin = "round"; outlines(pen, walls, to); pen.fill(); 
  if (shown) under();
  yield;
  pen.save(); outlines(pen, [...floors, ...all], to); pen.clip();
  yield* lines(pen, FLOORED, reach, 0.72);
  if (marks) paintMarks(pen, FLOORED);
  pen.restore();
  for (const e of solid) if (e.locked) { pen.strokeStyle = SIGN.ink; pen.lineWidth = 2; outlines(pen, [e.shape], to); pen.stroke(); }
}
function prepare(w, h, d) { // a new picture for the view of now
  const mw = Math.round(w * AHEAD), mh = Math.round(h * AHEAD), size = [w + 2 * mw, h + 2 * mh], spare = work?.canvas || spareCanvas || document.createElement("canvas"); spareCanvas = null;
  if (spare.width !== Math.round(size[0] * d) || spare.height !== Math.round(size[1] * d)) { spare.width = Math.round(size[0] * d); spare.height = Math.round(size[1] * d); }
  const pen = spare.getContext("2d"), model = Edit.scene(), own = { x: view.x - mw / view.k, y: view.y - mh / view.k, k: view.k, w: size[0], h: size[1] };
  pen.resetTransform(); pen.clearRect(0, 0, spare.width, spare.height); pen.setTransform(d, 0, 0, d, 0, 0);
  stale = false; work = { canvas: spare, lens: own, steps: picture(pen, model), kind: model ? "model" : "paper", d };
}
function advance(budget) { // some more of the picture; true when it is whole
  const end = performance.now() + budget; lens = work.lens;
  try { for (;;) { if (work.steps.next().done) return true; if (performance.now() > end) return false; } } finally { lens = null; }
}
function lay(s, h, alpha) { // a ready picture, where it belongs now
  const r = view.k / s.lens.k, d = devicePixelRatio || 1, x = (s.lens.x - view.x) * view.k, y = h - (s.lens.y + s.lens.h / s.lens.k - view.y) * view.k;
  const snapped = Math.abs(r - 1) < 1e-6 ? [Math.round(x * d) / d, Math.round(y * d) / d] : [x, y];
  ctx.globalAlpha = alpha; ctx.drawImage(s.canvas, ...snapped, s.lens.w * r, s.lens.h * r); ctx.globalAlpha = 1;
}
function paint() {
  const w = canvas.clientWidth, h = canvas.clientHeight, d = devicePixelRatio || 1;
  if (canvas.width !== Math.round(w * d) || canvas.height !== Math.round(h * d)) { canvas.width = Math.round(w * d); canvas.height = Math.round(h * d); stale = true; }
  ctx.setTransform(d, 0, 0, d, 0, 0);
  ctx.clearRect(0, 0, w, h);
  if (!plan || !w || !h) { scene = former = null; return; }
  const time = performance.now();
  if (view.x !== seen.x || view.y !== seen.y || view.k !== seen.k) { seen = { ...view }; rested = time; }
  const off = !scene || Math.abs(scene.lens.k - view.k) > 1e-9 * view.k || Math.abs(scene.lens.x + w * AHEAD / view.k - view.x) * view.k > w * AHEAD * 0.4 || Math.abs(scene.lens.y + h * AHEAD / view.k - view.y) * view.k > h * AHEAD * 0.4;
  const bare = scene && (view.k / scene.lens.k > 1.6 || view.k / scene.lens.k < 0.75 || view.x < scene.lens.x || view.y < scene.lens.y || view.x + w / view.k > scene.lens.x + scene.lens.w / scene.lens.k || view.y + h / view.k > scene.lens.y + scene.lens.h / scene.lens.k);
  if (stale || (!work && off && (!scene || bare || time - rested > 90))) prepare(w, h, d);
  if (work && advance(scene ? SLICE : 40)) {
    const done = { canvas: work.canvas, lens: work.lens, kind: work.kind }, old = scene;
    if (old && old.kind !== done.kind) { former = old; melt.cut(0).to(1); } // paper becomes model, or the other way round
    scene = done; work = null; if (old && !former) spareCanvas = old.canvas;
  }
  if (former) { melt.step(1 / 60, Studio.calm); if (melt.x === 1) former = null; }
  if (former) lay(former, h, 1 - melt.x);
  if (scene) lay(scene, h, former ? melt.x : 1);
  clearTimeout(settle);
  if (work || former) draw(); else if (off) settle = setTimeout(draw, 100); else settle = setTimeout(bearings, 60);
  Studio.measured();
  over(w, h);
}
function over(w, h) { // what follows the hand
  for (const id of selected) { const b = boxes.get(id), i = byId.get(id); if (!b || hidden.has(i.layer)) continue; ctx.strokeStyle = SIGN.chosen; ctx.lineWidth = WIDE[i.layer] + 2; ctx.beginPath(); b.points.forEach((p, n) => { const [x, y] = toScreen(p); n ? ctx.lineTo(x, y) : ctx.moveTo(x, y); }); ctx.stroke(); }
  if (dimmer.x > 0.01 && Edit.on) { // at the scale of a room the others step back
    const b = Edit.inside()?.box; if (b) { const [x0, y0] = toScreen([b[0], b[3]]), [x1, y1] = toScreen([b[2], b[1]]), m = 0.32 * Edit.scene().metre * view.k; ctx.globalAlpha = 0.62 * dimmer.x; ctx.fillStyle = Studio.day ? "#dfddd6" : "#2b2926"; ctx.beginPath(); ctx.rect(0, 0, w, h); ctx.roundRect(x0 - m, y0 - m, x1 - x0 + 2 * m, y1 - y0 + 2 * m, m * 0.5); ctx.fill("evenodd"); ctx.globalAlpha = 1; }
  }
  if (Edit.on) Edit.paint();
  if (focus) {
    const b = boundsOf(focus.map(toScreen));
    ctx.strokeStyle = SIGN.change; ctx.lineWidth = 2.5; ctx.beginPath(); ctx.roundRect(b[0] - 12, b[1] - 12, b[2] - b[0] + 24, b[3] - b[1] + 24, 8); ctx.stroke();
  }
  if (mode === "measure") {
    const ends = snap && picks.length < 2 ? [...picks, snap] : picks;
    ctx.strokeStyle = ctx.fillStyle = SIGN.chosen; ctx.lineWidth = 2; ctx.beginPath();
    ends.forEach((p, n) => { const [x, y] = toScreen(p); n ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
    ctx.stroke();
    for (const p of ends) { const [x, y] = toScreen(p); ctx.beginPath(); ctx.arc(x, y, 5, 0, 7); ctx.fill(); }
  }
  if (band) { ctx.strokeStyle = SIGN.chosen; ctx.lineWidth = 1; ctx.fillStyle = `${SIGN.chosen}22`; const r = [band[0][0], band[0][1], band[1][0] - band[0][0], band[1][1] - band[0][1]]; ctx.fillRect(...r); ctx.strokeRect(...r); }
}
// ---- marking -------------------------------------------------------------
const wants = (part) => document.querySelector(`[data-part=${part}]`).checked;
function paintMarks(pen, ink) {
  const h = marks.h * lens.k, size = h / 0.72, MARK = ink["A-ANNO-DIMS"], TAG = ink["A-DOOR"], AREA = ink["A-ANNO-TEXT"];
  const write = (text, [x, y], turn, color) => {
    if (size < 5) return;
    pen.save(); pen.translate(x, y); pen.rotate(turn); pen.fillStyle = color;
    pen.font = `${size}px Studio, system-ui, sans-serif`; pen.textAlign = "center"; pen.textBaseline = "middle";
    pen.fillText(text, 0, 0); pen.restore();
  };
  pen.lineWidth = 1;
  if (wants("dims")) for (const d of marks.dims) {
    const a = (d.angle * Math.PI) / 180, u = [Math.cos(a), Math.sin(a)], n = [-u[1], u[0]];
    const drop = (p) => { const s = (d.line[0] - p[0]) * n[0] + (d.line[1] - p[1]) * n[1]; return [[p[0] + n[0] * s, p[1] + n[1] * s], s]; };
    const [p, sp] = drop(d.a), [q, sq] = drop(d.b), t = 0.5 * marks.h;
    pen.strokeStyle = MARK; pen.beginPath();
    const stroke = (from, to) => { pen.moveTo(...toScreen(from)); pen.lineTo(...toScreen(to)); };
    stroke(p, q);
    for (const [from, to, s] of [[d.a, p, sp], [d.b, q, sq]]) {
      const way = Math.sign(s);
      if (Math.abs(s) > marks.h) stroke([from[0] + n[0] * way * 0.8 * marks.h, from[1] + n[1] * way * 0.8 * marks.h], [to[0] + n[0] * way * t, to[1] + n[1] * way * t]);
      stroke([to[0] - (u[0] + n[0]) * t, to[1] - (u[1] + n[1]) * t], [to[0] + (u[0] + n[0]) * t, to[1] + (u[1] + n[1]) * t]);
    }
    pen.stroke();
    const mid = [(p[0] + q[0]) / 2 + n[0] * marks.h, (p[1] + q[1]) / 2 + n[1] * marks.h];
    write(d.text, toScreen(d.at || mid), -a, MARK);
  }
  if (wants("tags")) for (const g of marks.tags) if (!g.own) {
    const [x, y] = toScreen(g.at);
    pen.strokeStyle = TAG; pen.beginPath(); pen.arc(x, y, 1.25 * h, 0, 7); pen.stroke();
    write(g.text, [x, y], 0, TAG);
  }
  if (wants("rooms")) for (const r of marks.rooms) write(r.text, toScreen(r.at), 0, AREA);
}
function askMarks(wait = 0) {
  clearTimeout(askTimer);
  const turn = ++asked;
  if (!mm || !plan.items.some((i) => i.layer === "A-WALL")) { marks = null; return schedule(); }
  askTimer = setTimeout(async () => {
    const form = drawing(); form.append("units", $("units").value);
    let found = null, trouble = "";
    try { found = await (await call("/api/marks", form)).json(); } catch (e) { trouble = e.message; }
    if (turn !== asked) return; // a newer request is on its way
    marks = found; schedule(trouble); if (refit && !inModel() && Studio.level === 5) Edit.on ? lay_(5) : fit(); refit = false; redraw();
  }, wait);
}
function schedule(trouble = "") {
  const table = $("schedule"), rows = marks ? marks.table : [];
  $("marknote").className = trouble ? "bad" : "";
  $("marknote").textContent = trouble || (!marks ? "Set the scale and the walls first."
    : `${ownSizes && !wants("dims") ? "The plan already shows its sizes, so none were added. Tick Sizes to add ours. " : `${marks.dims.length} sizes, `}${marks.tags.length} doors and windows, ${marks.rooms.length} rooms. ${marks.warnings.join(" ")}`);
  table.replaceChildren(...rows.map((cells, n) => {
    const tr = document.createElement("tr");
    tr.append(...cells.map((c) => Object.assign(document.createElement(n ? "td" : "th"), { textContent: n ? c : c[0] + c.slice(1).toLowerCase() })));
    return tr;
  }));
  table.hidden = $("assumed").hidden = rows.length < 2 || !wants("schedule");
}
for (const box of document.querySelectorAll("[data-part]")) box.onchange = () => { schedule(); redraw(); };
$("units").onchange = () => askMarks();
$("area").onchange = () => { const again = Edit.on; Edit.leave(); zoomTo(plan.areas[$("area").value].box, 0.12); askMarks(); floorList(); if (again) Edit.enter(); };

const camera = Studio.glider(() => ({ ...view }), (v) => { Object.assign(view, v); draw(); });
function framed(b, pad = 0.04) { // the view in which this box fills the free part of the screen
  const f = Studio.free(), W = canvas.clientWidth, H = canvas.clientHeight, w = Math.max(80, W - f.left - f.right), h = Math.max(80, H - f.top - f.bottom);
  const bw = Math.max(b[2] - b[0], 1e-6), bh = Math.max(b[3] - b[1], 1e-6), k = Math.min(w / bw, h / bh) * (1 - 2 * pad);
  return { k, x: (b[0] + b[2]) / 2 - (f.left + w / 2) / k, y: (b[1] + b[3]) / 2 - (f.bottom + h / 2) / k };
}
function zoomTo(b, pad = 0.04, now = false) { const up = inModel(); coast.v = null; camera.to(framed(b, pad), now || !scene || up); if (up) flat(); }
function reveal(b) { // what is well in view stays where it is; else the drawing moves only as far as it must
  const f = Studio.free(), v = camera.aim || view, W = canvas.clientWidth, H = canvas.clientHeight, x0 = (b[0] - v.x) * v.k, x1 = (b[2] - v.x) * v.k, y0 = H - (b[3] - v.y) * v.k, y1 = H - (b[1] - v.y) * v.k, w = x1 - x0, h = y1 - y0;
  if (inModel() || w > W - f.left - f.right || h > H - f.top - f.bottom || Math.max(w, h) < 60) return zoomTo(b);
  const by = (low, high, min, max) => (low < min ? min - low : high > max ? max - high : 0), dx = by(x0, x1, f.left, W - f.right), dy = by(y0, y1, f.top, H - f.bottom);
  if (dx || dy) { coast.v = null; camera.to({ k: v.k, x: v.x - dx / v.k, y: v.y + dy / v.k }); } else draw();
}
const fit = (now) => plan && zoomTo(boundsOf([
  ...[...boxes.values()].flatMap((b) => [[b.box[0], b.box[1]], [b.box[2], b.box[3]]]),
  ...(marks && wants("dims") ? marks.dims.map((d) => d.at || d.line) : []),
]), 0.04, now === true);
// ---- the three scales of this page: all floors, one floor, one room ------------------------------------
const inModel = () => !$("solid").hidden && !lowering;
let known = {}; // the floor of now, measured once
function floorBox() {
  const s = Edit.scene(); if (!s) return plan.extent ||= boundsOf([...boxes.values()].flatMap((o) => [[o.box[0], o.box[1]], [o.box[2], o.box[3]]]));
  if (known.of !== s.elements) known = { of: s.elements, box: boundsOf(s.elements.filter((e) => e.kind !== "way").flatMap((e) => e.shape[0]).map(s.to)) };
  return known.box;
}
let sized_ = {}; // the floor with the sizes round it, printed or ours: they are seen too
function withSizes() {
  const f = floorBox(), own = marks && wants("dims") ? marks.dims : null; if (sized_.f === f && sized_.own === own) return sized_.box;
  const r = 0.3 * Math.max(f[2] - f[0], f[3] - f[1]), near = [];
  for (const i of plan.items) if (/DIM/.test(i.layer) && !hidden.has(i.layer)) { const b = boxes.get(i.id)?.box; if (b && b[0] > f[0] - r && b[1] > f[1] - r && b[2] < f[2] + r && b[3] < f[3] + r) near.push([b[0], b[1]], [b[2], b[3]]); }
  sized_ = { f, own, box: boundsOf([[f[0], f[1]], [f[2], f[3]], ...near, ...(own || []).map((d) => d.at || d.line)]) }; return sized_.box;
}
function stops() { // how many millimetres lie in one point of the screen at each of them
  if (!plan || !mm) return []; if (inModel()) return stopsIn(); const k = framed(withSizes(), 0.03).k, room = Math.max(k * 1.5, framed([0, 0, 5200 / mm, 5200 / mm]).k); return [[4, mm / k * 1.45], [5, mm / k], [6, mm / room]];
}
function goTo(n) { // the plan flies there, or the model does
  if (!plan) return; dimmer.to(n === 6 ? 1 : 0); Studio.run((dt, still) => { const more = dimmer.step(dt, still); draw(); return more; });
  if (n > 4) modes[n] = modes[11 - n]; // a floor and its rooms are looked at the same way
  if (modes[n] && mm) { if (inModel()) return posed(n); lay_(n); return threeD(); }
  if (n === 6 && Edit.on) Edit.settle(); lay_(n);
}
function lay_(n) { // on the table
  if (Studio.shown === "cut") Studio.show("");
  const b = n === 6 ? Edit.on && Edit.inside()?.box : withSizes(), f = b || withSizes(), m = n === 6 ? 900 / (mm || 1) : 0;
  const next = framed([f[0] - m, f[1] - m, f[2] + m, f[3] + m], n === 6 ? 0.02 : 0.03); if (n === 4) { const k = next.k / 1.45, W = canvas.clientWidth / 2, H = canvas.clientHeight / 2; next.x += W / next.k - W / k; next.y += H / next.k - H / k; next.k = k; }
  const up = inModel(); coast.v = null; camera.to(next, up || !scene); if (up) flat();
}
function leaned(on) { modes[Studio.level] = on; if (Studio.level > 4) modes[11 - Studio.level] = on; if (!plan) return ask4(); face(on); on ? (inModel() || threeD()) : flat(); Studio.hand(); }
const threeD = () => (made3d ? show3d(made3d) : build($("solidview"), show3d).then(() => { if (!inModel()) face(false); }));
function seat_(n) { // the part of the model one looks at, at the scale of a floor or of a room
  const room = n === 6 && Edit.on && Edit.inside(), z = solid.floors[solid.level] ?? 0, s = here, m = room ? 0.5 : 0, b = room ? room.box : floorBox();
  const box = [(b[0] - s.zero[0]) / s.per, (b[1] - s.zero[1]) / s.per, (b[2] - s.zero[0]) / s.per, (b[3] - s.zero[1]) / s.per];
  return { room: room && box, at: [[box[0] - m, box[1] - m, z, box[2] + m, box[3] + m, z + (room ? 0.6 : 1.2)], room ? 0.42 : 0.36, room ? 0.7 : 0.74, z + 0.5] };
}
function posed(n, w = 5.2) { // the same three scales in the model
  if (n === 6 && Edit.on) Edit.settle(); solid.open(n > 4 && solid.groups > 1); $("cut").value = cuts[n]; cutAt();
  if (n === 4 || !here) { solid.focus(null); return solid.home(w, here ? solid.scaleOf(...seat_(5).at) / 1.3 : undefined); }
  const seat = seat_(n); solid.focus(seat.room || null); solid.seat(...seat.at, w);
}
function stopsIn() { // and how many millimetres lie in one point there
  if (!here) return []; const floor = solid.scaleOf(...seat_(5).at), room = Math.max(floor * 1.5, solid.scaleOf(...seat_(6).at)); return [[4, 1300 / floor], [5, 1000 / floor], [6, 1000 / room]];
}
let rest = 0;
function bearings() { // the scale one came to by hand has its name and its tools too
  if (!plan || !mm || camera.moving || press || lowering) return; const at = stops(), s = inModel() ? solid.perPoint : mm / view.k, n = Studio.level; if (at.length < 3) return Studio.title();
  let i = s < at[1][1] ? 1 : 0; const u = at[i][0] + Math.log(s / at[i][1]) / Math.log(at[i + 1][1] / at[i][1]);
  if (Math.abs(u - n) > 0.62) { const next = Studio.clamp(Math.round(u), 4, 6); if (next !== n) { modes[next] = inModel(); if (next !== 6) dimmer.to(0); Studio.enter(next); } }
  Studio.title();
}
function closeUp(perPoint, now) { // to a scale: about the chosen thing, or about the middle of the screen
  const k = mm / perPoint, W = canvas.clientWidth, H = canvas.clientHeight, spot = !now && Edit.spot(), c = spot || toPlan([W / 2, H / 2]);
  camera.to({ k, x: c[0] - W / 2 / k, y: c[1] - H / 2 / k }, now);
}

// ---- panel ---------------------------------------------------------------
function say(text) {  $("message").hidden = !text; $("message").textContent = text || ""; }
function hint(text) {
  if (text?.endsWith("...")) return sketch($("hint"), text); // work that needs the whole table
  $("hint").classList.remove("sketch"); $("hint").hidden = !text; $("hint").textContent = text || "";
}
function panel() {
  const s = plan.scale, line = $("scale");
  line.className = s.proven && mm ? "good" : "bad";
  const sheet = plan.type === "pdf" && mm ? ` Sheet is 1:${+(mm / (25.4 / 72)).toFixed(1)}.` : "";
  line.textContent = !mm ? s.note
    : s.source === "user" ? `Set by you.${sheet}` + (s.of ? ` ${s.agree} of ${s.of} written sizes agree.` : "")
    : s.source === "note" ? s.note + sheet
    : s.source === "rooms" && !s.proven ? s.note + sheet
    : s.source === "rooms" ? `Found from the room sizes: ${s.agree} of ${s.of} rooms fit the walls exactly.${sheet}`
    : s.source === "bar" ? `Found from the scale bar on the sheet.${sheet} ${s.note}`
    : s.source === "paper" ? `Found from the written sizes: ${s.agree} of ${s.of} fit the walls.`
    : s.agree ? `${s.agree} of ${s.of} written sizes agree.${sheet} ${s.note}`
    : `Taken from the file's units. No written sizes were found to confirm it.`;

  $("meta").hidden = false; $("meta").className = `quiet${s.proven && mm ? "" : " bad"}`; $("meta").textContent = !mm ? "The size is not known yet" : [plan.type === "pdf" ? `Sheet 1:${+(mm / (25.4 / 72)).toFixed(1)}` : "", s.source === "user" ? "size set by you" : s.agree ? `${s.agree} of ${s.of} ${s.source === "rooms" ? "rooms fit" : "written sizes agree"}` : s.proven ? "size found" : "check the size"].filter(Boolean).join(", ").replace(/^./, (c) => c.toUpperCase());
  const list = $("issues"); list.replaceChildren();
  $("count").textContent = plan.issues.length ? `(${plan.issues.length})` : "";
  if (!plan.issues.length) { const li = document.createElement("li"); li.textContent = mm ? "Nothing suspicious was found. Still look it over before you issue it." : "Set the scale first."; list.append(li); }
  for (const issue of plan.issues) {
    const li = document.createElement("li"), b = document.createElement("button");
    b.textContent = issue.message;
    b.onclick = () => {
      focus = issue.at.length ? issue.at : null; selected = new Set(issue.ids);
      if (focus) { const x = boundsOf(focus), m = Math.max(x[2] - x[0], x[3] - x[1], 20 / view.k) * 1.2; zoomTo([x[0] - m, x[1] - m, x[2] + m, x[3] + m]); }
      layers();
    };
    li.append(b); list.append(li);
  }
  for (const id of ["issue", "dwg", "dxf", "model", "bim", "see", "solidview", "sheetpdf", "sheetdxf", "xlsx"]) $(id).disabled = !mm;
  layers();
}
function layers() {
  const list = $("layers"); list.replaceChildren();
  $("selection").textContent = selected.size ? `${selected.size} selected. Press Move to put ${selected.size > 1 ? "them" : "it"} on a layer.` : "Click a line to change its layer.";
  for (const [id, name, color] of LAYERS) {
    const li = document.createElement("li"), label = document.createElement("label");
    const check = Object.assign(document.createElement("input"), { type: "checkbox", checked: !hidden.has(id) });
    check.onchange = () => { check.checked ? hidden.delete(id) : hidden.add(id); redraw(); };
    const swatch = document.createElement("i"); swatch.style.background = color;
    const count = document.createElement("small"); count.textContent = plan.items.filter((i) => i.layer === id).length;
    label.append(check, swatch, name, count); li.append(label);
    if (selected.size) {
      const move = document.createElement("button"); move.textContent = "Move";
      move.setAttribute("aria-label", `Move selection to ${name}`);
      move.onclick = () => assign(id); li.append(move);
    }
    list.append(li);
  }
  if (!Edit.on) { $("editundo").disabled = !history.length; $("editredo").disabled = true; }
  if (selected.size && !Edit.on) Studio.show("lines"); else Studio.hand();
  draw();
}
function assign(layer) {
  history.push([...selected].map((id) => [id, byId.get(id).layer]));
  for (const id of selected) byId.get(id).layer = layer;
  selected.clear(); dirty = true; Edit.touched(); $("report").textContent = ""; $("check").hidden = true; stale = true; layers(); askMarks(400);
}
const undoLayer = () => { stale = true; for (const [id, layer] of history.pop() || []) byId.get(id).layer = layer; Edit.touched(); layers(); askMarks(400); };

// ---- server --------------------------------------------------------------
async function call(url, form) {
  let res;
  try { res = await fetch(url, { method: "POST", body: form }); }
  catch { throw new Error("Could not reach the server. Check that it is running."); }
  if (!res.ok) {
    const detail = (await res.json().catch(() => ({}))).detail;
    throw new Error(typeof detail === "string" ? detail : "Something went wrong with this drawing.");
  }
  return res;
}
function drawing(scale = mm) {
  const form = new FormData();
  form.append("drawing", new Blob([JSON.stringify({ items: plan.items, mm_per_unit: scale, page_size: plan.page_size, box: plan.areas[$("area").value]?.box, ...Edit.payload(plan, +$("area").value || 0) })], { type: "application/json" }), "drawing.json");
  return form;
}
function load(result, keepView) {
  plan = { ...plan, ...result }; mm = plan.scale.mm_per_unit;
  if (plan.page) readPages.set(plan.page, plan);
  byId = new Map(plan.items.map((i) => [i.id, i]));
  boxes = new Map(plan.items.map((i) => { const points = outline(i); return [i.id, { points, box: boundsOf(points) }]; }));
  selected.clear(); history = []; focus = null; dirty = false; $("report").textContent = ""; $("check").hidden = true;
  $("empty").hidden = true; $("view").hidden = false;
  $("area").replaceChildren(...plan.areas.map((a, n) => new Option(`${a.name || n + 1}: ${a.size_m[0].toFixed(1)} x ${a.size_m[1].toFixed(1)} m`, n)));
  $("plans").hidden = plan.areas.length < 2;
  marks = null; panel();
  if (!keepView) {
    // A plan that already carries its own sizes does not get them twice.
    ownSizes = plan.items.filter((i) => i.layer === "A-ANNO-DIMS" && i.kind !== "text").length >= 6;
    document.querySelector("[data-part=dims]").checked = !ownSizes;
    $("units").value = plan.units; scene = null; fit(true); refit = true;
  }
  askMarks(); redraw();
}
function underlay(picture) {
  photo = null; $("under").hidden = !picture;
  if (picture) { const image = new Image(); image.onload = () => { photo = image; redraw(); }; image.src = picture.data; }
}
$("photo").onchange = redraw;
async function read(from, page) {
  const form = new FormData(); form.append("file", from); form.append("page", page);
  return (await call("/api/read", form)).json();
}
async function open(next, page = 0) {  // 0: the first page with a floor plan
  if (!next) return;
  if (/\.p2c$/i.test(next.name)) return Edit.openProject(next);
  if (Edit.on) Edit.leave();
  hint(/\.(jpe?g|png|tiff?|bmp|webp)$/i.test(next.name) ? "Reading the picture. This can take up to a minute..." : "Reading the drawing..."); say("");
  try {
    const fresh = next !== file, result = (!fresh && readPages.get(page)) || await read(next, page);
    if (fresh) readPages = new Map();
    if (fresh) Edit.fresh();
    file = next; plan = null; marks = null; stop(); flat(); $("filename").textContent = file.name;
    underlay(result.picture); load(result); say(result.warnings.join(" "));
    if (fresh && !typedHeight) $("height").value = 3;
    if (fresh) findFloors(result); else floorList();
    $("pages").hidden = result.pages < 2;
    $("page").replaceChildren(...Array.from({ length: result.pages }, (_, n) => new Option(`${n + 1} of ${result.pages}`, n + 1, false, n + 1 === result.page)));
    hint("");
  } catch (e) {
    hint(""); say(e.message); if (plan) $("page").value = plan.page;
    return;
  }
  arrive();
}
async function arrive() { // straight to the work: only a size in doubt has to be looked at first
  const walls = plan.items.some((i) => i.layer === "A-WALL"), sure = mm && plan.scale.proven && walls;
  modes[5] = modes[6] = false; Studio.enter(5); Studio.show(sure ? "" : "size"); $("sizeok").hidden = !mm;
  if (sure && await Edit.enter()) lay_(5);
  if (errand) { const id = errand; errand = null; Studio.use(id); }
}
for (const id of ["file", "file2"]) $(id).onchange = (e) => { open(e.target.files[0]); e.target.value = ""; };
for (const b of document.querySelectorAll("[data-example]")) b.onclick = async () => {
  b.disabled = true;
  try {
    const reply = await fetch("/static/examples/" + b.dataset.example);
    if (!reply.ok) throw new Error();
    open(new File([await reply.blob()], b.dataset.example));
  } catch { say("The example could not be loaded. Check that the server is running."); }
  b.disabled = false;
};
$("page").onchange = (e) => open(file, +e.target.value);
stage.ondragover = (e) => { e.preventDefault(); stage.classList.add("drop"); };
stage.ondragleave = () => stage.classList.remove("drop");
stage.ondrop = (e) => { e.preventDefault(); stage.classList.remove("drop"); open(e.dataTransfer.files[0]); };

function save(blob, extension) {
  const link = document.createElement("a"), url = URL.createObjectURL(blob);
  link.href = url; link.download = file.name.replace(/\.[^.]+$/, "") + extension; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
async function busy(button, work) {
  button.disabled = true; say("");
  try { await work(); } catch (e) { say(e.message); }
  button.disabled = false;
}
for (const kind of ["dwg", "dxf"]) $(kind).onclick = (e) => busy(e.target, async () => {
  const form = drawing(); form.append("kind", kind);
  if (plan.type === "dxf") form.append("original", file);
  if (marks) form.append("parts", [...document.querySelectorAll("[data-part]:checked")].map((b) => b.dataset.part).join(","));
  form.append("units", $("units").value);
  save(await (await call("/api/export/dxf", form)).blob(), `-clean.${kind}`);
});
// ---- 3D and whole buildings ----------------------------------------------
// A floor is { name, times } with a page of this file, or with the plan of another file.
function findFloors(result) {
  floors = (result.floors || []).map((f) => ({ ...f, times: f.times || 1 }));
  const storeys = floors.reduce((s, f) => s + f.times, 0);
  $("offer").hidden = storeys < 2;
  $("offer").firstElementChild.textContent = `This file has ${storeys} floors: ${floors.map((f) => f.name).join(", ")}.`;
  floorList();
}
function floorList() {
  const many = floors.length > 1;
  $("floorcount").textContent = many ? `(${floors.length})` : "";
  $("floornote").textContent = floors.length ? "Top floor first. The number is how often a floor repeats." : "To stack a building, add the plan of every floor, lowest first.";
  $("floors").replaceChildren(...floors.map((f, n) => {
    const li = document.createElement("li"), button = (text, label, work, off) => { const b = Object.assign(document.createElement("button"), { textContent: text, disabled: off, onclick: work }); b.setAttribute("aria-label", `${label} ${f.name}`); return b; };
    const name = Object.assign(document.createElement("input"), { className: "name", value: f.name, maxLength: 40, onchange: () => { f.name = name.value.trim() || `Floor ${n + 1}`; floorList(); } });
    const times = Object.assign(document.createElement("input"), { className: "times", type: "number", min: 1, max: 60, value: f.times, onchange: () => { f.times = Math.max(1, Math.min(60, Math.round(+times.value) || 1)); times.value = f.times; } });
    name.setAttribute("aria-label", "Floor name"); times.setAttribute("aria-label", `How often ${f.name} repeats`);
    li.append(name, times, button("\u2191", "Move up", () => { floors.splice(n, 2, floors[n + 1], f); floorList(); }, n === floors.length - 1), button("\u00d7", "Remove", () => { floors.splice(n, 1); floorList(); }));
    if (n && (f.sure === false || f.shift)) {
      const line = document.createElement("div"); line.className = "shift"; line.append("Move it");
      ["right", "back"].forEach((way, k) => {
        const box = Object.assign(document.createElement("input"), { type: "number", step: 0.05, value: f.shift?.[k] || 0, onchange: () => { f.shift ||= [0, 0]; f.shift[k] = +box.value || 0; } });
        const label = document.createElement("label"); label.append(box, ` m ${way}`); line.append(label);
      });
      li.append(line);
    }
    return li;
  }).reverse());
  const here = +$("area").value || 0;
  $("addthis").disabled = !plan || floors.some((f) => f.page === plan.page && (f.area ?? here) === here);
}
$("addthis").onclick = () => {
  const n = +$("area").value || 0;
  floors.push({ name: plan.areas[n]?.name || `Floor ${floors.length + 1}`, times: plan.areas[n]?.times || 1, page: plan.page, area: n }); floorList();
};
$("addfile").onchange = async (e) => {
  const next = e.target.files[0]; e.target.value = "";
  if (!next) return;
  hint(`Reading ${next.name}...`); say("");
  try {
    const result = await read(next, 0);
    if (!result.scale.mm_per_unit) throw new Error(`The size of ${next.name} is not known. Open that file by itself, set its size and download the DXF, then add the DXF here.`);
    if (!floors.length && mm) $("addthis").click();
    floors.push({ name: result.areas[0]?.name || next.name.replace(/\.[^.]+$/, "").slice(0, 40), times: 1, plan: result, area: 0 }); floorList();
  } catch (error) { say(error.message); }
  hint("");
};
async function building() {
  const mine = file, list = floors.length > 1 || floors[0]?.times > 1 ? floors : [{ name: plan.areas[$("area").value]?.name || "Floor", times: 1, plan, area: +$("area").value || 0 }];
  const parts = [], notes = [], used = [];
  for (const [n, f] of list.entries()) {
    if (f.page && !readPages.has(f.page)) {
      hint(`Reading ${f.name}, ${n + 1} of ${list.length}. A detailed plan can take a minute...`);
      const result = await read(mine, f.page);
      if (file !== mine) return null; // another file was opened meanwhile
      readPages.set(f.page, result);
    }
    const p = f.page ? readPages.get(f.page) : f.plan, scale = p.scale.mm_per_unit;
    if (!scale) throw new Error(`The size of ${f.name} is not known yet. ${f.page ? `Choose page ${f.page}, set` : "Set"} its size, then build again.`);
    if (!p.scale.proven) notes.push(`Check the size of ${f.name}.`);
    const same = p.areas.findIndex((a) => a.level !== null && a.level === f.level), taken = same < 0 && f.area == null && list.some((o) => o !== f && o.page && o.page === f.page && p.areas.some((a) => a.level !== null && a.level === o.level));
    // Never build one floor from the plan of another on the same page.
    if (taken) { notes.push(`${f.name} was not found on page ${f.page}, so it is not in the 3D. Add it with "Add this plan" after choosing it.`); continue; }
    const area = p.areas[f.area ?? Math.max(0, same)]; used.push(f);
    // Only what the 3D needs: small details stay here, but not arrowheads.
    const least = 150 / scale, bare = (i) => Object.fromEntries(Object.entries(i).filter(([, v]) => v || v === 0)), long = (i) => i.pts.some((q, n) => n && Math.hypot(q[0] - i.pts[n - 1][0], q[1] - i.pts[n - 1][1]) >= (i.pts.length <= 4 ? least / 3 : least));
    const items = p.items.filter((i) => ["A-WALL", "A-DOOR", "A-GLAZ"].includes(i.layer) || i.kind === "text" || (i.kind === "poly" && !i.outline && long(i))).map(bare);
    parts.push({ name: f.name, times: f.times, items, mm_per_unit: scale, box: area?.box, shift: f.shift, ...Edit.payload(p, p.areas.indexOf(area)) });
  }
  hint(list.length > 1 ? "Stacking the floors\u2026" : "Building the model\u2026");
  const form = new FormData();
  form.append("floors", new Blob([JSON.stringify(parts)], { type: "application/json" }), "floors.json"); form.append("wall_height_m", $("height").value); form.append("rail_height_m", $("rail").value); form.append("find_height", !typedHeight); form.append("dashed_roof", $("dashed").checked);
  const made = await (await call("/api/building", form)).json();
  made.used = used; made.floors.forEach((f, n) => { used[n].sure = f.sure; }); floorList();
  if (!typedHeight) $("height").value = made.wall_height_m;
  const doors = made.floors.reduce((s, f) => s + f.doors * f.times, 0), windows = made.floors.reduce((s, f) => s + f.windows * f.times, 0);
  $("report").textContent = [`${list.length > 1 ? `${made.view.groups.length - 1} floors, ` : ""}${doors} doors, ${windows} windows.`, ...fitted(made), ...notes, ...made.warnings].join(" ");
  compared(made, used, mine);
  return made;
}
// The software laid its own 3D back over the drawing: how much agrees, and where to look.
function compared(made, list, mine) {
  const scores = $("scores"), doubts = $("doubts"), all = [];
  scores.replaceChildren(); doubts.replaceChildren(); $("check").hidden = false;
  made.floors.forEach((f, n) => {
    const li = document.createElement("li"), name = document.createElement("span"), bar = document.createElement("meter"), value = document.createElement("b");
    name.textContent = f.name; bar.max = 100; bar.low = 70; bar.high = 85; bar.optimum = 100; bar.value = f.check.score; value.textContent = `${f.check.score}%`;
    li.title = f.check.checks.map((c) => `${c.ok} of ${c.of} ${c.says}`).join("\n");
    li.append(name, bar, value); scores.append(li);
    for (const d of f.check.doubts.slice(0, 4)) all.push([f.name, d, list[n]]);
  });
  for (const [name, d, f] of all.slice(0, 16)) {
    const li = document.createElement("li"), button = document.createElement("button");
    button.textContent = made.floors.length > 1 ? `${name}: ${d.text}` : d.text[0].toUpperCase() + d.text.slice(1);
    button.onclick = () => {
      const own = f.page ? readPages.get(f.page) : f.plan;
      if (file !== mine || !plan || own.page !== plan.page || own.type !== plan.type) return hint(`This is on page ${own.page || 1} of ${f.name}. Choose that page to see it.`);
      flat(); focus = [d.drawn]; const m = 2500 / (mm || 1);
      zoomTo([d.drawn[0] - m, d.drawn[1] - m, d.drawn[0] + m, d.drawn[1] + m]); draw();
    };
    li.append(button); doubts.append(li);
  }
}
// What was built from the drawn lines, and how it compares with the sizes written on the plan.
function fitted(made) {
  const feet = $("units").value === "ft", size = (v) => (feet ? `${(v / 25.4).toFixed(1)} in` : `${Math.round(v)} mm`);
  const stairs = new Set(made.stairs.map((s) => `Stairs: ${s.risers} steps, ${size(s.width_m * 1000)} wide, ${size(s.tread_mm)} deep and ${size(s.riser_mm)} high.`));
  const outside = made.floors.reduce((n, f) => n + f.times * f.places.filter((p) => p.kind === "outside").length, 0);
  const sizes = made.floors.flatMap((f) => f.sizes), met = sizes.filter((s) => s.off_mm !== null), rest = sizes.filter((s) => s.off_mm === null);
  return [...stairs, outside && `Balconies, terraces and decks: ${outside}.`, made.railing_m && `Railings: ${made.railing_m.toFixed(1)} m.`,
    made.dashed_roof?.built && `The dashed outline on ${made.dashed_roof.floor} was built as roof: ${made.dashed_roof.size_m.map((v) => size(v * 1000)).join(" x ")} over all.`,
    met.length && `${met.length} of ${sizes.length} written sizes agree with the 3D within ${size(20)}.`,
    met.length && rest.length && `Not found in the 3D at the written size, because the room is open on a side, the size is rounded or a wall is wrong, so look at: ${rest.slice(0, 12).map((s) => s.text).join(", ")}${rest.length > 12 ? " and more" : ""}.`].filter(Boolean);
}
// Until someone types a wall height, the drawn stairs decide it.
let typedHeight = false;
$("height").addEventListener("input", () => { typedHeight = true; });
async function build(button, work) {
  if (!$("height").reportValidity() || !$("rail").reportValidity()) return;
  await busy(button, async () => { try { const made = await building(); if (made) work(made); } finally { hint(""); } });
}
let made3d = null; // the model of now, until the plan changes
function flat() {
  if ($("solid").hidden || lowering) return;
  const done = () => { lowering = false; $("solid").hidden = true; canvas.style.opacity = ""; draw(); };
  face(false); if (Studio.shown === "cut") Studio.show("");
  if (plan && solid && !Studio.calm) { lowering = true; solid.lower(done, here && stood(camera.aim || view)); } else done();
}
function face(three) { $("flat").setAttribute("aria-pressed", !three); $("solidview").setAttribute("aria-pressed", three); Studio.hand(); Studio.measured(); }
// The model of the plan of now has the same ground, so the one grows out of the other on the spot.
const stood = (v) => ({ x: (v.x + canvas.clientWidth / 2 / v.k - here.zero[0]) / here.per, y: (v.y + canvas.clientHeight / 2 / v.k - here.zero[1]) / here.per, s: v.k * here.per });
function standing(made) {
  const area = +$("area").value || 0, list = made.used || [], n = list.length < 2 ? 0 : list.findIndex((f) => (f.page ? f.page === plan.page : f.plan === plan) && (f.area ?? area) === area), f = made.floors[n];
  return f?.zero ? { zero: f.zero, per: f.per, level: f.level || 0, n } : null;
}
function carpet() { // the drawing itself as the floor of the model
  const model = Edit.scene(); if (!model) return null; const c = document.createElement("canvas"), side = 2048, b = floorBox(), m = here.level ? 0 : 0.12 * Math.max(b[2] - b[0], b[3] - b[1]), w = Math.max(b[2] - b[0], b[3] - b[1]) + 2 * m, x = (b[0] + b[2] - w) / 2, y = (b[1] + b[3] - w) / 2;
  c.width = c.height = side; const old = lens; lens = { x, y, k: side / w, w: side, h: side, still: true };
  try { for (const _ of picture(c.getContext("2d"), model)); } finally { lens = old; }
  return { canvas: c, box: [(x - here.zero[0]) / here.per, (y - here.zero[1]) / here.per, (x + w - here.zero[0]) / here.per, (y + w - here.zero[1]) / here.per] };
}
function show3d(made) {
  const was = inModel(); $("solid").hidden = false;
  solid ||= View3d($("solid"), { high: () => made3d?.wall_height_m, onmove: () => { Studio.measured(); if (Studio.shown) Studio.place(true); clearTimeout(rest); rest = setTimeout(bearings, 90); }, onclick: (p, g) => { if (here && Edit.on) Edit.click(toScreen([here.zero[0] + g[0] * here.per, here.zero[1] + g[1] * here.per])); } });
  if (!solid) { $("solid").hidden = true; throw new Error("This browser cannot show 3D. Download the DAE instead."); }
  stop(); lowering = false; $("offer").hidden = true; face(true); here = standing(made);
  if (made !== solid.made) { solid.made = made3d = made; solid.set(made.view, { level: here?.level ?? 0, sheet: here && carpet(), keep: was }); }
  if (!was) { const from = here && stood(view); canvas.style.opacity = 0; solid.rise(from, (w) => posed(Studio.level, w)); }
  const { groups } = made.view, storeys = groups.length > 1 ? groups.slice(0, -1) : [];
  const buttons = [["Whole building", Infinity], ...storeys.map((name, n) => [name, n])].map(([text, n]) => {
    const b = Object.assign(document.createElement("button"), { textContent: text, onclick: () => { solid.upTo(n); for (const o of buttons) o.setAttribute("aria-pressed", o === b); } });
    b.setAttribute("aria-pressed", n === Infinity); return b;
  });
  $("levels").replaceChildren(...buttons); $("levels").hidden = $("levelhead").hidden = !storeys.length;
  if (!was) $("solid").focus({ preventScroll: true });
}
function remodel() { Cost.follow(); made3d = null; if (inModel()) { clearTimeout(remodel.t); remodel.t = setTimeout(() => inModel() && build($("solidview"), show3d), 320); } } // the model follows a change of the plan
function cutAt() { if (!solid) return; const f = +$("cut").value, z = solid.cut(f); $("cutting").querySelector("output").textContent = f >= 1 ? "whole" : `${z.toFixed(2)} m`; }
$("cut").oninput = () => { cuts[Studio.level] = +$("cut").value; cutAt(); };
for (const id of ["see", "stack"]) $(id).onclick = () => { made3d = null; modes[4] = true; Studio.go(4); };
$("offer").lastElementChild.onclick = () => $("stack").click();
$("solidview").onclick = () => leaned(true);
$("flat").onclick = () => leaned(false);
$("model").onclick = (e) => build(e.target, (made) => save(new Blob([made.dae], { type: "model/vnd.collada+xml" }), floors.length > 1 ? "-building.dae" : ".dae"));
$("bim").onclick = (e) => build(e.target, (made) => save(new Blob([made.ifc], { type: "application/x-step" }), floors.length > 1 ? "-building.ifc" : ".ifc"));

for (const kind of ["pdf", "dxf"]) $("sheet" + kind).onclick = (e) => busy(e.target, async () => {
  if (!$("height").reportValidity() || !$("plinth").reportValidity()) return;
  const form = drawing(), today = new Date().toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
  const values = { kind, units: $("units").value, paper: $("paper").value, wall_height_m: $("height").value, plinth_m: $("plinth").value, project: $("project").value, by: $("by").value, date: today };
  for (const [name, value] of Object.entries(values)) form.append(name, value);
  save(await (await call("/api/export/sheets", form)).blob(), `-sheets.${kind}`);
});

$("xlsx").onclick = (e) => busy(e.target, async () => {
  if (!$("height").reportValidity() || !$("plinth").reportValidity()) return;
  const form = drawing();
  for (const [name, value] of [["wall_height_m", $("height").value], ["plinth_m", $("plinth").value], ["project", $("project").value]]) form.append(name, value);
  save(await (await call("/api/export/boq", form)).blob(), "-quantities.xlsx");
});

// ---- scale ---------------------------------------------------------------
function parseLength(text) {
  const t = text.trim().replace(/[’′]/g, "'").replace(/[”″]|''/g, '"');
  let m = t.match(/^(\d+(?:\.\d+)?)\s*(mm|cm|m)$/i);
  if (m) return m[1] * { mm: 1, cm: 10, m: 1000 }[m[2].toLowerCase()];
  m = t.match(/^(?:(\d+(?:\.\d+)?)\s*(?:'|ft)\s*-?\s*)?(?:(\d+(?:\.\d+)?)?(?:\s*(\d+)\/([1-9]\d*))?\s*(?:"|in)?)?$/i);
  if (!m || !(m[1] || /"|in$/i.test(t))) return null;
  return ((+m[1] || 0) * 12 + (+m[2] || 0) + (m[3] ? m[3] / m[4] : 0)) * 25.4 || null;
}
function stop() { mode = "pan"; picks = []; snap = null; band = null; $("known").hidden = true; $("box").setAttribute("aria-pressed", false); hint(""); draw(); }
$("measure").onclick = () => { stop(); mode = "measure"; hint("Click one end of a line you know the length of"); };
$("known").onsubmit = (e) => {
  e.preventDefault();
  if (Edit.edited(plan)) return say("The size cannot change after the plan was edited. Take the edits back in History first.");
  const real = parseLength($("length").value);
  if (!real) return say("Type a length with its unit, such as 12'-6\", 3.8 m or 3800 mm.");
  const scale = real / Math.hypot(picks[0][0] - picks[1][0], picks[0][1] - picks[1][1]);
  if (dirty && !confirm("Changing the scale sorts the layers again and drops your layer changes. Continue?")) return;
  busy(e.submitter || $("measure"), async () => {
    load(await (await call("/api/scale", drawing(scale))).json(), true); stop(); $("sizeok").hidden = !mm;
  });
};
$("box").onclick = () => { const on = mode !== "box"; stop(); if (on) { mode = "box"; $("box").setAttribute("aria-pressed", true); hint("Drag a box around the lines to select"); } };

// ---- mouse ---------------------------------------------------------------
const at = (e) => { const r = canvas.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
function nearest(p, reach = 8) {
  let best = null, d = reach;
  const [x, y] = toPlan(p), m = reach / view.k;
  for (const i of plan.items) {
    const b = boxes.get(i.id);
    if (hidden.has(i.layer) || b.box[0] > x + m || b.box[2] < x - m || b.box[1] > y + m || b.box[3] < y - m) continue;
    for (let n = 1; n < b.points.length; n++) { const s = segmentDistance([x, y], b.points[n - 1], b.points[n]) * view.k; if (s < d) { d = s; best = i; } }
  }
  return best;
}
function corner(p) {
  let best = null, d = 12;
  const q = toPlan(p);
  for (const i of plan.items) if (i.kind === "poly" && !hidden.has(i.layer)) for (const c of i.pts) { const s = Math.hypot(c[0] - q[0], c[1] - q[1]) * view.k; if (s < d) { d = s; best = c; } }
  return best;
}
let press = null; const fingers = new Map(), coast = { v: null };
const zoomer = new Studio.Spring(0, 26); let anchor = null;
function zoomAt(p, k) { const before = toPlan(p); view.k = k; const after = toPlan(p); view.x += before[0] - after[0]; view.y += before[1] - after[1]; draw(); }
function glide() { // the drawing runs out softly when it is let go
  Studio.run((dt) => { if (!coast.v) return false; view.x -= coast.v[0] * dt / view.k; view.y += coast.v[1] * dt / view.k; const f = Math.exp(-dt * 6); coast.v = [coast.v[0] * f, coast.v[1] * f]; if (Math.hypot(...coast.v) < 12) coast.v = null; draw(); });
}
canvas.onpointerdown = (e) => {
  if (!plan) return;
  camera.stop(); coast.v = null; anchor = null; fingers.set(e.pointerId, at(e));
  if (fingers.size === 2) { Edit.cancel(); press = band = null; return; }
  if (e.button > 1) return;
  if (Edit.on && Edit.down(e)) { Studio.hush(true); return; }
  refit = false; canvas.setPointerCapture(e.pointerId); press = { p: at(e), x: view.x, y: view.y, moved: false, trace: [] };
  if (mode === "box" || (e.shiftKey && mode === "pan")) band = [press.p, press.p];
};
canvas.onpointermove = (e) => {
  if (!plan) return;
  const p = at(e);
  if (fingers.has(e.pointerId)) {
    if (fingers.size === 2) { // two fingers: move and zoom at once
      const [a, b] = [...fingers.values()].map((q) => [...q]); fingers.set(e.pointerId, p); const [c, d] = [...fingers.values()], mid = (u, v) => [(u[0] + v[0]) / 2, (u[1] + v[1]) / 2], gap = (u, v) => Math.max(10, Math.hypot(u[0] - v[0], u[1] - v[1])), m0 = mid(a, b), m1 = mid(c, d);
      view.x -= (m1[0] - m0[0]) / view.k; view.y += (m1[1] - m0[1]) / view.k; refit = false; return zoomAt(m1, view.k * gap(c, d) / gap(a, b));
    }
    fingers.set(e.pointerId, p);
  }
  if (Edit.on && !press && Edit.move(e)) return;
  if (mode === "measure" && picks.length < 2) { snap = corner(p); draw(); }
  if (!press) return;
  if (!press.moved && Math.hypot(p[0] - press.p[0], p[1] - press.p[1]) > 4) { press.moved = true; Studio.hush(true); }
  if (band) band[1] = p;
  else if (press.moved) { view.x = press.x - (p[0] - press.p[0]) / view.k; view.y = press.y + (p[1] - press.p[1]) / view.k; press.trace.push([performance.now(), ...p]); if (press.trace.length > 6) press.trace.shift(); }
  draw();
};
canvas.onpointerup = (e) => {
  Studio.hush(false); const two = fingers.size > 1; fingers.delete(e.pointerId);
  if (!press || two) { press = null; return; }
  const p = at(e), { moved, trace } = press; press = null;
  if (band) {
    const b = boundsOf(band.map(toPlan)); band = null;
    if (moved) for (const i of plan.items) { const x = boxes.get(i.id).box; if (!hidden.has(i.layer) && x[0] >= b[0] && x[1] >= b[1] && x[2] <= b[2] && x[3] <= b[3]) selected.add(i.id); }
    if (mode === "box") stop();
    return layers();
  }
  if (moved) {
    const first = trace[0], last = trace.at(-1), time = last && (last[0] - first[0]) / 1000;
    if (time > 0.01 && performance.now() - last[0] < 60 && !Studio.calm) { coast.v = [(last[1] - first[1]) / time, (last[2] - first[2]) / time]; glide(); }
    return;
  }
  if (Edit.on) return Edit.click(p);
  if (mode === "measure" && picks.length < 2) {
    const c = corner(p);
    if (!c) return hint("Click closer to the end of a line, so the size is exact");
    picks.push(c);
    if (picks.length === 1) hint("Now click the other end");
    else if (Math.hypot(picks[0][0] - picks[1][0], picks[0][1] - picks[1][1]) === 0) { picks.pop(); }
    else { hint("Type the real length in the panel"); Studio.show("size"); $("known").hidden = false; $("length").focus(); }
    return draw();
  }
  const hit = nearest(p); focus = null;
  if (!e.ctrlKey && !e.metaKey) { const only = hit && selected.has(hit.id) && selected.size === 1; selected.clear(); if (hit && !only) selected.add(hit.id); }
  else if (hit) selected.has(hit.id) ? selected.delete(hit.id) : selected.add(hit.id);
  layers();
};
canvas.onpointercancel = (e) => { Studio.hush(false); fingers.delete(e.pointerId); Edit.cancel(); press = band = null; draw(); };
canvas.addEventListener("wheel", (e) => {
  if (!plan) return;
  e.preventDefault(); refit = false; camera.stop(); coast.v = null;
  if (!anchor) zoomer.cut(Math.log(view.k));
  anchor = at(e); zoomer.to(zoomer.aim - Math.max(-200, Math.min(200, e.deltaY)) * (e.ctrlKey ? 0.006 : 0.0015));
  Studio.run((dt, still) => { if (!anchor) return false; const more = zoomer.step(dt, still); zoomAt(anchor, Math.exp(zoomer.x)); if (!more || zoomer.x === zoomer.aim) { anchor = null; return false; } });
}, { passive: false });
addEventListener("keydown", (e) => {
  if (Edit.on) return;
  if (e.key === "Escape" && plan) { stop(); selected.clear(); focus = null; layers(); }
  if (e.key === "z" && (e.ctrlKey || e.metaKey) && e.target.tagName !== "INPUT" && history.length) { e.preventDefault(); undoLayer(); }
});
new ResizeObserver(draw).observe(canvas);
$("meta").onclick = () => Studio.use("size");
$("sizeok").onclick = async () => { Studio.show(""); if (await Edit.enter()) lay_(5); };
