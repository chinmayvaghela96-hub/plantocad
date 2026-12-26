"use strict";
const $ = (id) => document.getElementById(id);
const canvas = $("canvas"), ctx = canvas.getContext("2d");
const STUDS = { w: "#dfe5ea", y: "#ffc91f", r: "#ff5a4d", g: "#4fd17f" };
const AMOUNTS = [["Edge line", (s) => `${s.edge_m} m`], ["Dashes across openings", (s) => `${s.opening_m} m`], ["Lane line", (s) => `${s.lane_m} m`],
  ["Arrows", (s) => sum(s.arrows)], ["Cat eyes", (s) => sum(s.studs)], ["Zebra bars", (s) => s.zebra_bars], ["Stop lines", (s) => s.stop_lines], ["Road surface", (s) => `${s.road_area_m2} m²`]];
const sum = (o) => Object.values(o).reduce((a, b) => a + b, 0);

let file = null, plan = null, ways = [], picked = null, asked = 0;
let view = { x: 0, y: 0, k: 1 }, paths = {}, showBase = true;
let cut = 0, solid = null; // the section on show, and the 3D view
const FILES = ["dwg", "dxf", "pdf", "xlsx", "dae"], isCuts = () => plan?.kind === "sections";

const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
function say(text) { $("message").textContent = text || ""; $("message").hidden = !text; }

function form() {
  const f = new FormData();
  f.append("file", file);
  f.append("page", $("page").value || 1);
  if ($("kerb").value) f.append("kerb", JSON.stringify([$("kerb").value]));
  if ($("centre").value) f.append("centre", JSON.stringify($("centre").value === "-" ? [] : [$("centre").value]));
  f.append("unit", (/\.pdf$/i.test(file.name) ? $("scale").value : $("unit").value) || 0);
  f.append("arrows", $("arrows").value || 45);
  f.append("flip", $("flip").getAttribute("aria-pressed"));
  f.append("ways", JSON.stringify(ways));
  return f;
}

async function call(url, body) {
  let reply;
  try { reply = await fetch(url, { method: "POST", body }); } catch { throw new Error("The server did not answer. Check that it is running."); }
  if (reply.ok) return reply;
  if (reply.status >= 500) throw new Error("Something went wrong on the server. Try again, or try another file.");
  const detail = (await reply.json().catch(() => ({}))).detail;
  const error = new Error(typeof detail === "string" ? detail : detail?.text || "One of the values is out of range. Check the numbers.");
  if (detail?.layers) error.about = detail;
  throw error;
}

function choices(about, fresh) {
  if (!fresh) return;
  const layers = about.layers.map((l) => el("option", { value: l, textContent: l }));
  $("kerb").replaceChildren(el("option", { value: "", textContent: `Automatic${about.painted ? ": the painted road" : about.kerb ? ": " + about.kerb.join(", ") : ""}` }), ...layers);
  $("centre").replaceChildren(el("option", { value: "", textContent: `Automatic${about.centre ? ": " + (about.centre.join(", ") || "none") : ""}` }),
    el("option", { value: "-", textContent: "None" }), ...layers.map((l) => l.cloneNode(true)));
  $("page").replaceChildren(...Array.from({ length: about.pages }, (_, i) => el("option", { value: i + 1, textContent: i + 1 })));
  $("page").value = about.page;
  $("flip").hidden = !!about.painted; // the road itself is painted, so there is no wrong side
  $("pagebox").hidden = about.pages < 2;
  $("unitbox").hidden = about.kind === "pdf"; $("scalebox").hidden = about.kind !== "pdf";
}

async function mark(fresh, fit) {
  if (!file) return;
  const mine = ++asked;
  say(""); sketch($("hint"), "Reading the drawing. A big sheet takes up to a minute.");
  for (const name of FILES) $(name).disabled = true;
  try {
    const data = await (await call("/api/lanes/mark", form())).json();
    if (mine !== asked) return;
    plan = data;
    if (isCuts()) return showCuts(data);
    choices(data, fresh);
    $("notes").replaceChildren(...data.notes.map((n) => el("li", { textContent: n })));
    $("amounts").replaceChildren(...AMOUNTS.map(([name, of]) => el("tr", {}, el("td", { textContent: name }), el("td", { textContent: of(data.summary) }))));
    if (data.kind === "pdf") $("scale").placeholder = Math.round(data.unit);
    build();
    $("empty").hidden = true;
    if (fit) fitView();
    for (const name of FILES) $(name).disabled = false;
  } catch (e) {
    if (mine !== asked) return;
    if (fresh) plan = null;
    if (e.about) choices(e.about, fresh);
    say(e.message);
  } finally {
    if (mine === asked) { kind(); sketch($("hint"), ""); $("empty").hidden = !!plan; $("issue").disabled = !plan; sections(); paint(); Studio.hand(); Studio.title(); if (fresh && (!plan || !Studio.narrow) && ($("kerb").options.length || plan)) Studio.show("road"); if (plan) remember(); }
  }
}

// With no road found only the settings that could help stay on the page.
function sections(known = $("kerb").options.length > 0) {
  for (const s of $("side").querySelectorAll("section")) s.hidden = isCuts() ? s.id === "settings" || s.id === "oneway" : s.id === "cuts" || !plan && !(known && s.id === "settings");
  if (!plan && known) $("more").open = true;
}

// What is different for a sheet that shows a place cut open instead of from above.
function kind() {
  const cuts = isCuts();
  $("cadname").textContent = cuts ? "CAD drawing" : "Marked drawing";
  $("cadnote").textContent = cuts ? "Real size in metres. The height in CAD is the true level: Y 80 is level 80." : "Your own drawing is kept. The marking is on new layers that start with LM.";
  $("tablenote").textContent = cuts ? "Widths, levels and ground points. Type a length and the areas follow." : "Paint, arrows and cat eyes, with room for your rates.";
  $("get3d").hidden = !(cuts && plan.view);
  $("paintbox").hidden = cuts;
  if (!cuts) street(false);
}

function showCuts(data) {
  $("page2").replaceChildren(...Array.from({ length: data.pages }, (_, i) => el("option", { value: i + 1, textContent: i + 1 })));
  $("page2").value = data.page; $("cutpage").hidden = data.pages < 2;
  if (![...$("page").options].length) $("page").replaceChildren(...[...$("page2").options].map((o) => o.cloneNode(true)));
  $("page").value = data.page;
  $("cutlist").replaceChildren(...data.sections.map((s, n) => el("button", { textContent: s.title, onclick: () => pickCut(n) })));
  $("empty").hidden = true;
  const first = data.sections.findIndex((s) => s.strips.length);
  pickCut(Math.max(first, 0));
  for (const name of FILES) $(name).disabled = false;
}

function pickCut(n) {
  cut = n;
  const s = plan.sections[n], row = (...cells) => el("tr", {}, ...cells.map((c) => el("td", {}, c)));
  const mark = (ok, text) => el("span", { className: ok ? "good" : "bad", textContent: text });
  [...$("cutlist").children].forEach((b, i) => b.setAttribute("aria-pressed", i === n));
  $("cutproof").textContent = `Size proven: ${s.proof}.`;
  $("cutnotes").replaceChildren(...[...s.notes, ...plan.notes].map((t) => el("li", { textContent: t })));
  const rows = s.strips.map((v) => row(v.name || "Strip", `${v.width.toFixed(3)} m`));
  if (rows.length) rows.push(row(el("b", { textContent: "Total" }), el("b", { textContent: `${s.strips.reduce((a, v) => a + v.width, 0).toFixed(3)} m` })));
  for (const v of s.levels) rows.push(row(v.name.toLowerCase().replace(/^./, (c) => c.toUpperCase()), mark(v.ok, v.ok ? v.written.toFixed(3) : `${v.written.toFixed(3)}, drawn at ${v.drawn.toFixed(2)}`)));
  for (const w of s.water) rows.push(row("Water level", w.level.toFixed(2)), row("Deepest water", `${w.deep.toFixed(2)} m`), row("Water in the section", `${w.area.toFixed(1)} m²`));
  $("cuttable").replaceChildren(...rows);
  street(false); build(); fitView(); paint();
}

function street(on) {
  if (on) {
    $("solid").hidden = false;
    solid ||= View3d($("solid"));
    if (solid) { solid.set(plan.view); solid.rise(); } else { on = false; say("This browser cannot show 3D. Download the DAE instead."); }
  }
  $("solid").hidden = !on; canvas.hidden = on;
  Studio.hand();
}

function open(f) {
  if (!f) return;
  if (!/\.(dwg|dxf|pdf)$/i.test(f.name)) { return say("Open a DWG, DXF or PDF drawing."); }
  file = f; ways = []; picked = null; plan = null; paths = {};
  $("filename").textContent = f.name; Studio.title(); Studio.show("");
  $("title").value = f.name.replace(/\.[^.]+$/, "").slice(0, 80);
  for (const id of ["kerb", "centre", "page"]) $(id).replaceChildren();
  $("unit").value = "0"; $("scale").value = ""; $("scale").placeholder = "Automatic"; $("flip").setAttribute("aria-pressed", "false");
  $("notes").replaceChildren(); $("amounts").replaceChildren();
  show();
  mark(true, true);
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
const stage = $("stage");
stage.ondragover = (e) => { e.preventDefault(); stage.classList.add("drop"); };
stage.ondragleave = () => stage.classList.remove("drop");
stage.ondrop = (e) => { e.preventDefault(); stage.classList.remove("drop"); open(e.dataTransfer.files[0]); };
const reset = () => { ways = []; picked = null; show(); };
show();
$("page2").onchange = () => { $("page").value = $("page2").value; reset(); mark(true, true); };
$("page").onchange = () => { reset(); $("kerb").value = $("centre").value = ""; mark(true, true); };
for (const id of ["kerb", "unit", "scale"]) $(id).onchange = () => { reset(); mark(false, true); };
for (const id of ["centre", "arrows"]) $(id).onchange = () => mark(false, false);
$("flip").onclick = () => { $("flip").setAttribute("aria-pressed", $("flip").getAttribute("aria-pressed") !== "true"); reset(); mark(false, false); };
$("date").value = new Date().toLocaleDateString("en-GB");

for (const kind of FILES) $(kind).onclick = async (e) => {
  const button = e.target;
  button.disabled = true; say(""); sketch($("hint"), "Writing the file...");
  try {
    const f = form();
    f.append("kind", kind); f.append("title", $("title").value); f.append("date", $("date").value);
    const blob = await (await call("/api/lanes/export", f)).blob();
    const a = el("a", { href: URL.createObjectURL(blob), download: file.name.replace(/\.[^.]+$/, "") + `${isCuts() ? "-sections" : "-marked"}.${kind}` });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  } catch (err) { say(err.message); } finally { button.disabled = false; sketch($("hint"), ""); }
};

// ---- directions ----

const inside = (shape, [x, y]) => {
  let hit = false;
  for (let i = 0, j = shape.length - 1; i < shape.length; j = i++) {
    const [a, b] = shape[i], [c, d] = shape[j];
    if (b > y !== d > y && x < (c - a) * (y - b) / (d - b) + a) hit = !hit;
  }
  return hit;
};

function show() {
  $("ways").hidden = !picked;
  $("picked").textContent = picked ? `This road: ${picked.road.both ? "both ways, " : ""}${picked.road.lanes} ${picked.road.lanes > 1 ? "lanes" : "lane"}${picked.road.both ? " each way" : ""}, ${picked.road.length} m long.`
    : "Click a road on the drawing. Kerbs alone do not show which streets are one-way.";
}

$("ways").onclick = async (e) => {
  const way = e.target.dataset.way;
  if (way === undefined || !picked) return;
  const old = picked.shape, spot = picked.spot;
  ways = ways.filter(([x, y]) => !inside(old, [x, y]) && Math.hypot(x - spot[0], y - spot[1]) > 0.01);
  if (way) ways.push([...spot, way]);
  await mark(false, false);
  pick(spot);
};

function pick(spot) {
  if (isCuts()) return;
  const road = plan?.drawing.roads.find((r) => inside(r.shape, spot));
  picked = road ? { road, shape: road.shape, spot } : null;
  show(); paint();
  if (road) Studio.show("ways", { at: () => { const [x, y] = seen(spot); return { x, y, half: 20 }; } }); else if (Studio.shown === "ways") Studio.show("");
}

// ---- drawing ----

function build() {
  paths = {};
  if (isCuts()) return;
  for (const name of ["surface", "kerbs", "limits", "rest", "solid", "dashed", "lanes", "bars", "stops", "yellow", "shapes", "letters"]) {
    const p = paths[name] = new Path2D();
    for (const line of plan.drawing[name]) { line.forEach(([x, y], i) => i ? p.lineTo(x, y) : p.moveTo(x, y)); if (name === "shapes" || name === "surface") p.closePath(); }
  }
}

const glide = Studio.glider(() => ({ ...view }), (v) => { view = v; paint(); });
let paper = [0, 0, 1, 1]; // the sheet that lies on the table under the road
function fitView(now = true) {
  const all = isCuts() ? plan.sections[cut].art.filter((a) => a.kind !== "area").flatMap((a) => a.points) : null;
  const least = (i) => all.reduce((m, p) => Math.min(m, p[i]), Infinity), most = (i) => all.reduce((m, p) => Math.max(m, p[i]), -Infinity);
  const room = all ? (most(0) - least(0)) * 0.12 : 0; // words at both ends
  const [a, b, c, d] = all ? [least(0) - room, least(1), most(0) + room, most(1)] : plan.drawing.box;
  const f = Studio.free(), k = 0.94 * Math.min((canvas.clientWidth - f.left - f.right) / Math.max(c - a, 1), (canvas.clientHeight - f.top - f.bottom) / Math.max(d - b, 1)), more = Math.max(c - a, d - b) * 0.03;
  paper = [a - more, b - more, c + more, d + more];
  glide.to({ x: (a + c) / 2 - (f.left - f.right) / 2 / k, y: (b + d) / 2 + (f.top - f.bottom) / 2 / k, k }, now);
}

function paint() {
  const dpr = window.devicePixelRatio || 1, w = canvas.clientWidth, h = canvas.clientHeight;
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); }
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  if (!plan) return;
  const k = view.k * dpr; Studio.measured();
  { const x = canvas.width / 2 + (paper[0] - view.x) * k, y = canvas.height / 2 - (paper[3] - view.y) * k; ctx.save(); ctx.shadowColor = "#0007"; ctx.shadowBlur = 34 * dpr; ctx.shadowOffsetY = 14 * dpr; ctx.fillStyle = "#f6f2e9"; ctx.fillRect(x, y, (paper[2] - paper[0]) * k, (paper[3] - paper[1]) * k); ctx.restore(); }
  if (isCuts()) return paintCut(k, dpr);
  ctx.setTransform(k, 0, 0, -k, canvas.width / 2 - view.x * k, canvas.height / 2 + view.y * k);
  const line = (name, color, width, least = 0.8) => { ctx.strokeStyle = color; ctx.lineWidth = Math.max(width, least * dpr / k); ctx.stroke(paths[name]); };
  ctx.fillStyle = "#4d5863"; ctx.fill(paths.surface, "evenodd");
  if (picked) { ctx.beginPath(); picked.road.shape.forEach(([x, y], i) => i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)); ctx.fillStyle = "#b8741f"; ctx.fill(); }
  if (showBase) { line("rest", "#b9c1c9", 0); line("limits", "#e3b7b7", 0); }
  line("kerbs", "#16202b", 0.1);
  line("yellow", "#ffc91f", 0.15, 0.6); line("solid", "#fff", 0.15); ctx.setLineDash([0.5, 0.5]); line("dashed", "#fff", 0.2); ctx.setLineDash([]); line("lanes", "#fff", 0.15);
  line("bars", "#fff", 0.5); line("stops", "#fff", 0.3); line("letters", "#fff", 0.2);
  ctx.fillStyle = "#fff"; ctx.fill(paths.shapes);
  if (view.k > 6) {
    const r = Math.max(0.12, 1.4 * dpr / k);
    for (const [x, y, c] of plan.drawing.studs) { ctx.fillStyle = STUDS[c]; ctx.fillRect(x - r, y - r, 2 * r, 2 * r); }
  }
}

function paintCut(k, dpr) {
  const at = ([x, y]) => [canvas.width / 2 + (x - view.x) * k, canvas.height / 2 - (y - view.y) * k];
  const css = (c) => `rgb(${c.map((v) => Math.round(255 * v)).join(" ")})`;
  const trace = (points) => { ctx.beginPath(); points.forEach((p, i) => i ? ctx.lineTo(...at(p)) : ctx.moveTo(...at(p))); };
  const write = (text, x, y, size, turn, align, color) => {
    if (size * k < 4 * dpr) return;
    ctx.save(); ctx.translate(...at([x, y])); ctx.rotate(-turn * Math.PI / 180);
    ctx.font = `${size * k / 0.72}px Studio, system-ui`; ctx.fillStyle = color;
    ctx.textAlign = align === "middle" ? "center" : align; ctx.textBaseline = align === "center" ? "middle" : "alphabetic";
    ctx.fillText(text, 0, 0); ctx.restore();
  };
  for (const a of plan.sections[cut].art) {
    if (a.rest && !showBase) continue;
    const color = css(a.color);
    if (a.kind === "text") { write(a.text, ...a.points[0], a.size, a.turn, a.align, color); continue; }
    if (a.kind === "area") { trace(a.points); ctx.fillStyle = color; ctx.fill(); continue; }
    ctx.strokeStyle = color; ctx.lineWidth = Math.max(0.8, (a.width || 0.13) * 5) * dpr;
    if (a.kind === "line") { ctx.setLineDash(a.dash ? [6 * dpr, 4 * dpr] : []); trace(a.points); ctx.stroke(); ctx.setLineDash([]); continue; }
    const [[x0, y0], [x1]] = a.points, s = a.size, text = (x1 - x0).toFixed(3), y = a.line;
    for (const x of [x0, x1]) { trace([[x, y0 - 0.8 * s], [x, y - 0.6 * s]]); ctx.stroke(); trace([[x - 0.5 * s, y - 0.5 * s], [x + 0.5 * s, y + 0.5 * s]]); ctx.stroke(); }
    trace([[x0, y], [x1, y]]); ctx.stroke();
    write(text, (x0 + x1) / 2, x1 - x0 > 3.6 * s ? y + s : y - 1.3 * s, s, 0, "center", color);
  }
}

const seen = ([x, y]) => [canvas.clientWidth / 2 + (x - view.x) * view.k, canvas.clientHeight / 2 - (y - view.y) * view.k];
const world = (px, py) => [view.x + (px - canvas.clientWidth / 2) / view.k, view.y - (py - canvas.clientHeight / 2) / view.k];
function zoom(px, py, by) {
  glide.stop(); const [x, y] = world(px, py);
  view.k = Math.min(isCuts() ? 2000 : 200, Math.max(0.05, view.k * by));
  view.x = x - (px - canvas.clientWidth / 2) / view.k; view.y = y + (py - canvas.clientHeight / 2) / view.k;
  paint();
}
canvas.onwheel = (e) => { e.preventDefault(); zoom(e.offsetX, e.offsetY, Math.exp(-e.deltaY * 0.0015)); };
const fingers = new Map();
let moved = 0;
canvas.onpointerdown = (e) => { canvas.setPointerCapture(e.pointerId); fingers.set(e.pointerId, [e.offsetX, e.offsetY]); moved = fingers.size > 1 ? 99 : 0; };
canvas.onpointermove = (e) => {
  const old = fingers.get(e.pointerId);
  if (!old) return;
  const now = [e.offsetX, e.offsetY], other = [...fingers].find(([id]) => id !== e.pointerId)?.[1];
  fingers.set(e.pointerId, now);
  moved += Math.hypot(now[0] - old[0], now[1] - old[1]);
  glide.stop(); view.x -= (now[0] - old[0]) / view.k / fingers.size; view.y += (now[1] - old[1]) / view.k / fingers.size;
  if (other) zoom((now[0] + other[0]) / 2, (now[1] + other[1]) / 2, Math.hypot(now[0] - other[0], now[1] - other[1]) / Math.max(1, Math.hypot(old[0] - other[0], old[1] - other[1])));
  else paint();
};
canvas.onpointerup = (e) => { if (fingers.delete(e.pointerId) && !fingers.size && moved < 5) pick(world(e.offsetX, e.offsetY)); };
canvas.onpointercancel = (e) => fingers.delete(e.pointerId);
canvas.onkeydown = (e) => {
  const step = 60 / view.k, go = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, step], ArrowDown: [0, -step] }[e.key];
  if (go) { view.x += go[0]; view.y += go[1]; paint(); } else if (e.key === "+" || e.key === "=") zoom(canvas.clientWidth / 2, canvas.clientHeight / 2, 1.3);
  else if (e.key === "-") zoom(canvas.clientWidth / 2, canvas.clientHeight / 2, 1 / 1.3); else return;
  e.preventDefault();
};
function whole() { if (!plan) return; $("solid").hidden ? fitView(false) : solid.home(); }
function base() { showBase = !showBase; paint(); Studio.hand(); }
let noting = 0;
function remember() { clearTimeout(noting); noting = setTimeout(() => { if (file && plan && file.size < 40e6) Studio.keep({ name: file.name, file, ways, pic: canvas.hidden ? "" : Studio.picture(canvas) }); }, 1200); }
const card = (name) => () => Studio.show(Studio.shown === name ? "" : name);
const tools = () => [
  { id: "m-road", label: isCuts() ? "Sections" : "Road", icon: isCuts() ? "cut" : "road", key: "S", name: isCuts() ? "Check the sections" : "Check the road, its layers and units", off: !plan && !$("kerb").options.length, on: Studio.shown === "road", work: card("road") },
  ...(isCuts() ? [] : [{ id: "m-ways", label: "One way", icon: "next", key: "W", name: "Set one-way streets", off: !plan, on: Studio.shown === "ways", work: card("ways") }, { id: "m-paint", label: "Paint", icon: "amounts", key: "P", name: "Amounts of paint", off: !plan, on: Studio.shown === "paint", work: card("paint") }]),
  { id: "m-base", label: isCuts() ? "People" : "The rest", icon: "layers", key: "G", name: isCuts() ? "Show trees and people" : "Show the rest of the drawing", off: !plan || !$("solid").hidden, on: showBase, work: base },
  ...(isCuts() && plan.view ? [{ id: "m-street", label: "3D", icon: "model", key: "M", name: "See the street in 3D", on: !$("solid").hidden, work: () => { street($("solid").hidden); paint(); } }] : []),
  { id: "m-fit", label: "All", icon: "fit", key: "F", name: isCuts() ? "See the whole section" : "See the whole road", off: !plan, work: whole },
];
$("issue").onclick = card("get");
Studio.start({
  paper: true,
  levels: [2], level: 2, own: { marking: () => (plan ? card("road")() : $("file2").click()) }, bar: { get 2() { return tools(); } }, hints: { 2: "Find a tool" },
  title: () => ({ name: "Lane marking", line: file?.name || Work.SCALES[2].line }), ongo: whole, onpanel: () => {},
  tour: [["Open a road drawing that shows the kerbs. The lanes, arrows, stop lines and cat eyes are laid on it.", null], ["Kerbs alone do not show which streets are one-way. Click a road and set its direction.", null], ["Drawings gives you the marked CAD file, sheets to print and the amounts of paint.", null]],
});
Studio.rule({ read: () => (plan && $("solid").hidden ? 1000 / view.k : null), write: (mm) => { zoom(canvas.clientWidth / 2, canvas.clientHeight / 2, 1000 / mm / view.k); }, fit: whole, stops: () => (plan ? [[2, 1000 / view.k]] : []) });
Studio.wheel(canvas, () => tools().filter((t) => !t.off)); Studio.wheel($("solid"), () => tools().filter((t) => !t.off));
new ResizeObserver(paint).observe(canvas);
Studio.asked()?.then((old) => { if (old) { open(old.file); ways = old.ways || []; if (ways.length) mark(false, true); } });
Handoff.take().then((f) => f && open(f)).catch(() => {});
