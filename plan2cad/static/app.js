"use strict";
const $ = (id) => document.getElementById(id);
const LAYERS = [
  ["A-WALL", "Walls", "#1d2733", 2.2], ["A-DOOR", "Doors", "#c25a00", 1.5],
  ["A-GLAZ", "Windows", "#0a86b8", 1.5], ["A-ANNO-DIMS", "Dimensions", "#c02748", 1],
  ["A-ANNO-TEXT", "Text", "#2b7a3f", 1], ["A-PATT", "Tiles and patterns", "#b3a98f", 0.8],
  ["A-OTHER", "Furniture and other", "#8a6bbf", 1],
];
const STYLE = Object.fromEntries(LAYERS.map(([id, name, color, width]) => [id, { name, color, width }]));
const MARK = "#b3001e", TAG = "#a34700", AREA = "#17693a";
const canvas = $("canvas"), ctx = canvas.getContext("2d"), stage = $("stage");

let file = null, plan = null, mm = null, byId = new Map(), boxes = new Map();
let view = { x: 0, y: 0, k: 1 }, hidden = new Set(), selected = new Set(), history = [];
let refit = false, marks = null, asked = 0, askTimer = 0, photo = null;
let readPages = new Map(), floors = [], solid = null; // pages already read, and the storeys, lowest first
let ownSizes = false, mode = "pan", picks = [], band = null, focus = null, snap = null, dirty = false, frame = 0;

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
const toScreen = ([x, y]) => [(x - view.x) * view.k, canvas.clientHeight - (y - view.y) * view.k];
const toPlan = ([x, y]) => [x / view.k + view.x, (canvas.clientHeight - y) / view.k + view.y];
function segmentDistance([px, py], [ax, ay], [bx, by]) {
  const dx = bx - ax, dy = by - ay, l = dx * dx + dy * dy;
  const t = l ? Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / l)) : 0;
  return Math.hypot(px - ax - t * dx, py - ay - t * dy);
}

// ---- drawing -------------------------------------------------------------
function draw() { if (!frame) frame = requestAnimationFrame(() => { frame = 0; paint(); }); }
function paint() {
  const w = canvas.clientWidth, h = canvas.clientHeight, d = devicePixelRatio || 1;
  if (canvas.width !== Math.round(w * d) || canvas.height !== Math.round(h * d)) { canvas.width = Math.round(w * d); canvas.height = Math.round(h * d); }
  ctx.setTransform(d, 0, 0, d, 0, 0);
  ctx.clearRect(0, 0, w, h);
  if (!plan) return;
  if (photo && $("photo").checked) {
    const b = plan.picture.box, [px, py] = toScreen([b[0], b[3]]);
    ctx.globalAlpha = 0.45; ctx.drawImage(photo, px, py, (b[2] - b[0]) * view.k, (b[3] - b[1]) * view.k); ctx.globalAlpha = 1;
  }
  const [vx0, vy1] = toPlan([0, 0]), [vx1, vy0] = toPlan([w, h]);
  for (const i of plan.items) {
    if (hidden.has(i.layer)) continue;
    const b = boxes.get(i.id);
    if (b.box[0] > vx1 || b.box[2] < vx0 || b.box[1] > vy1 || b.box[3] < vy0) continue;
    const style = STYLE[i.layer], on = selected.has(i.id);
    ctx.strokeStyle = ctx.fillStyle = on ? "#1259c3" : style.color;
    if (i.kind === "text") {
      const size = (i.h / 0.72) * view.k;
      if (size < 3 || i.outline) continue;
      const [x, y] = toScreen(i.pts[0]);
      ctx.save(); ctx.translate(x, y); ctx.rotate((-i.rot * Math.PI) / 180);
      ctx.font = `${size}px system-ui, sans-serif`;
      const natural = ctx.measureText(i.text).width;
      if (natural && i.w) ctx.scale((i.w * view.k) / natural, 1);
      ctx.fillText(i.text, 0, 0); ctx.restore();
      continue;
    }
    ctx.lineWidth = on ? style.width + 2 : style.width;
    ctx.setLineDash(i.dashed ? [6, 4] : []);
    ctx.beginPath();
    b.points.forEach((p, n) => { const [x, y] = toScreen(p); n ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
    ctx.stroke();
  }
  ctx.setLineDash([]);
  if (marks) paintMarks();
  if (focus) {
    const b = boundsOf(focus.map(toScreen));
    ctx.strokeStyle = "#a34700"; ctx.lineWidth = 2.5;
    ctx.strokeRect(b[0] - 10, b[1] - 10, b[2] - b[0] + 20, b[3] - b[1] + 20);
  }
  if (mode === "measure") {
    const marks = snap && picks.length < 2 ? [...picks, snap] : picks;
    ctx.strokeStyle = ctx.fillStyle = "#1259c3"; ctx.lineWidth = 2; ctx.beginPath();
    marks.forEach((p, n) => { const [x, y] = toScreen(p); n ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
    ctx.stroke();
    for (const p of marks) { const [x, y] = toScreen(p); ctx.beginPath(); ctx.arc(x, y, 5, 0, 7); ctx.fill(); }
  }
  if (band) { ctx.strokeStyle = "#1259c3"; ctx.lineWidth = 1; ctx.fillStyle = "#1259c31a"; const r = [band[0][0], band[0][1], band[1][0] - band[0][0], band[1][1] - band[0][1]]; ctx.fillRect(...r); ctx.strokeRect(...r); }
}
// ---- marking -------------------------------------------------------------
const wants = (part) => document.querySelector(`[data-part=${part}]`).checked;
function paintMarks() {
  const h = marks.h * view.k, size = h / 0.72;
  const write = (text, [x, y], turn, color) => {
    if (size < 5) return;
    ctx.save(); ctx.translate(x, y); ctx.rotate(turn); ctx.fillStyle = color;
    ctx.font = `${size}px system-ui, sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillText(text, 0, 0); ctx.restore();
  };
  ctx.lineWidth = 1;
  if (wants("dims")) for (const d of marks.dims) {
    const a = (d.angle * Math.PI) / 180, u = [Math.cos(a), Math.sin(a)], n = [-u[1], u[0]];
    const drop = (p) => { const s = (d.line[0] - p[0]) * n[0] + (d.line[1] - p[1]) * n[1]; return [[p[0] + n[0] * s, p[1] + n[1] * s], s]; };
    const [p, sp] = drop(d.a), [q, sq] = drop(d.b), t = 0.5 * marks.h;
    ctx.strokeStyle = MARK; ctx.beginPath();
    const stroke = (from, to) => { ctx.moveTo(...toScreen(from)); ctx.lineTo(...toScreen(to)); };
    stroke(p, q);
    for (const [from, to, s] of [[d.a, p, sp], [d.b, q, sq]]) {
      const way = Math.sign(s);
      if (Math.abs(s) > marks.h) stroke([from[0] + n[0] * way * 0.8 * marks.h, from[1] + n[1] * way * 0.8 * marks.h], [to[0] + n[0] * way * t, to[1] + n[1] * way * t]);
      stroke([to[0] - (u[0] + n[0]) * t, to[1] - (u[1] + n[1]) * t], [to[0] + (u[0] + n[0]) * t, to[1] + (u[1] + n[1]) * t]);
    }
    ctx.stroke();
    const mid = [(p[0] + q[0]) / 2 + n[0] * marks.h, (p[1] + q[1]) / 2 + n[1] * marks.h];
    write(d.text, toScreen(d.at || mid), -a, MARK);
  }
  if (wants("tags")) for (const g of marks.tags) if (!g.own) {
    const [x, y] = toScreen(g.at);
    ctx.strokeStyle = TAG; ctx.fillStyle = "#fff"; ctx.beginPath(); ctx.arc(x, y, 1.25 * h, 0, 7); ctx.fill(); ctx.stroke();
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
    marks = found; schedule(trouble); refit ? fit() : draw(); refit = false;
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
for (const box of document.querySelectorAll("[data-part]")) box.onchange = () => { schedule(); draw(); };
$("units").onchange = () => askMarks();
$("area").onchange = () => { const b = plan.areas[$("area").value].box; zoomTo(b, 0.18); askMarks(); floorList(); };

function zoomTo(b, pad = 0.06) {
  const bar = 56, w = canvas.clientWidth, h = canvas.clientHeight - bar; // keep clear of the buttons
  const bw = Math.max(b[2] - b[0], 1e-6), bh = Math.max(b[3] - b[1], 1e-6);
  view.k = Math.min(w / bw, h / bh) * (1 - 2 * pad);
  view.x = (b[0] + b[2]) / 2 - w / 2 / view.k; view.y = (b[1] + b[3]) / 2 - (h / 2 + bar) / view.k;
  draw();
}
const fit = () => plan && zoomTo(boundsOf([
  ...[...boxes.values()].flatMap((b) => [[b.box[0], b.box[1]], [b.box[2], b.box[3]]]),
  ...(marks && wants("dims") ? marks.dims.map((d) => d.at || d.line) : []),
]));

// ---- panel ---------------------------------------------------------------
function say(text) { $("message").hidden = !text; $("message").textContent = text || ""; }
function hint(text) {
  if (text?.endsWith("...")) return sketch($("hint"), text);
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
  for (const id of ["dwg", "dxf", "model", "see", "solidview", "sheetpdf", "sheetdxf"]) $(id).disabled = !mm;
  layers();
}
function layers() {
  const list = $("layers"); list.replaceChildren();
  $("selection").textContent = selected.size ? `${selected.size} selected. Press Move to put ${selected.size > 1 ? "them" : "it"} on a layer.` : "Click a line to change its layer.";
  for (const [id, name, color] of LAYERS) {
    const li = document.createElement("li"), label = document.createElement("label");
    const check = Object.assign(document.createElement("input"), { type: "checkbox", checked: !hidden.has(id) });
    check.onchange = () => { check.checked ? hidden.delete(id) : hidden.add(id); draw(); };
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
  $("undo").disabled = !history.length;
  if (selected.size) $("layerbox").open = true;
  draw();
}
function assign(layer) {
  history.push([...selected].map((id) => [id, byId.get(id).layer]));
  for (const id of selected) byId.get(id).layer = layer;
  selected.clear(); dirty = true; $("report").textContent = ""; $("check").hidden = true; layers(); askMarks(400);
}
$("undo").onclick = () => { for (const [id, layer] of history.pop() || []) byId.get(id).layer = layer; layers(); askMarks(400); };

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
  form.append("drawing", new Blob([JSON.stringify({ items: plan.items, mm_per_unit: scale, page_size: plan.page_size, box: plan.areas[$("area").value]?.box })], { type: "application/json" }), "drawing.json");
  return form;
}
function load(result, keepView) {
  plan = { ...plan, ...result }; mm = plan.scale.mm_per_unit;
  if (plan.page) readPages.set(plan.page, plan);
  byId = new Map(plan.items.map((i) => [i.id, i]));
  boxes = new Map(plan.items.map((i) => { const points = outline(i); return [i.id, { points, box: boundsOf(points) }]; }));
  selected.clear(); history = []; focus = null; dirty = false; $("report").textContent = ""; $("check").hidden = true;
  $("empty").hidden = true; $("side").hidden = $("tools").hidden = false;
  $("area").replaceChildren(...plan.areas.map((a, n) => new Option(`${a.name || n + 1}: ${a.size_m[0].toFixed(1)} x ${a.size_m[1].toFixed(1)} m`, n)));
  $("plans").hidden = plan.areas.length < 2;
  marks = null; panel();
  if (!keepView) {
    // A plan that already carries its own sizes does not get them twice.
    ownSizes = plan.items.filter((i) => i.layer === "A-ANNO-DIMS" && i.kind !== "text").length >= 6;
    document.querySelector("[data-part=dims]").checked = !ownSizes;
    $("units").value = plan.units; fit(); refit = true;
  }
  askMarks();
}
function underlay(picture) {
  photo = null; $("under").hidden = !picture;
  if (picture) { const image = new Image(); image.onload = () => { photo = image; draw(); }; image.src = picture.data; }
}
$("photo").onchange = draw;
async function read(from, page) {
  const form = new FormData(); form.append("file", from); form.append("page", page);
  return (await call("/api/read", form)).json();
}
async function open(next, page = 0) {  // 0: the first page with a floor plan
  if (!next) return;
  hint(/\.(jpe?g|png|tiff?|bmp|webp)$/i.test(next.name) ? "Reading the picture. This can take up to a minute..." : "Reading the drawing..."); say("");
  try {
    const fresh = next !== file, result = (!fresh && readPages.get(page)) || await read(next, page);
    if (fresh) readPages = new Map();
    file = next; plan = null; marks = null; stop(); flat(); $("filename").textContent = file.name;
    underlay(result.picture); load(result); say(result.warnings.join(" "));
    if (fresh && !typedHeight) $("height").value = 3;
    if (fresh) findFloors(result); else floorList();
    $("pages").hidden = result.pages < 2;
    $("page").replaceChildren(...Array.from({ length: result.pages }, (_, n) => new Option(`${n + 1} of ${result.pages}`, n + 1, false, n + 1 === result.page)));
    hint(mm ? "" : null);
  } catch (e) {
    hint("");
    $("side").hidden = false; say(e.message);
    if (plan) $("page").value = plan.page; else for (const s of $("side").querySelectorAll("section")) s.hidden = true;
    return;
  }
  for (const s of $("side").querySelectorAll("section")) s.hidden = false;
}
for (const id of ["file", "file2"]) $(id).onchange = (e) => { open(e.target.files[0]); e.target.value = ""; };
for (const b of document.querySelectorAll("[data-example]")) b.onclick = async () => {
  b.disabled = true;
  try {
    const reply = await fetch("/static/examples/" + b.dataset.example);
    if (!reply.ok) throw new Error();
    open(new File([await reply.blob()], b.dataset.example));
  } catch { $("side").hidden = false; say("The example could not be loaded. Check that the server is running."); }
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
  try { await work(); } catch (e) { say(e.message); $("side").scrollTop = 0; }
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
  $("floorbox").open = storeys > 1; $("offer").hidden = storeys < 2;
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
  } catch (error) { say(error.message); $("side").scrollTop = 0; }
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
    parts.push({ name: f.name, times: f.times, items, mm_per_unit: scale, box: area?.box, shift: f.shift });
  }
  hint(list.length > 1 ? "Stacking the floors..." : "Building the model...");
  const form = new FormData();
  form.append("floors", new Blob([JSON.stringify(parts)], { type: "application/json" }), "floors.json"); form.append("wall_height_m", $("height").value); form.append("rail_height_m", $("rail").value); form.append("find_height", !typedHeight); form.append("dashed_roof", $("dashed").checked);
  const made = await (await call("/api/building", form)).json();
  made.floors.forEach((f, n) => { used[n].sure = f.sure; }); floorList();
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
      $("stage").scrollIntoView({ block: "nearest" }); // on a phone the drawing is above the panel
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
function flat() {
  $("solid").hidden = $("levels").hidden = $("tools3d").hidden = true; canvas.hidden = false; $("tools").hidden = !plan; draw();
}
function show3d(made) {
  $("solid").hidden = false;
  solid ||= View3d($("solid"));
  if (!solid) { $("solid").hidden = true; throw new Error("This browser cannot show 3D. Download the DAE instead."); }
  stop(); canvas.hidden = $("tools").hidden = true; $("tools3d").hidden = false; $("offer").hidden = true;
  solid.set(made.view);
  const { groups } = made.view, storeys = groups.length > 1 ? groups.slice(0, -1) : [];
  const buttons = [["Whole building", Infinity], ...storeys.map((name, n) => [name, n])].map(([text, n]) => {
    const b = Object.assign(document.createElement("button"), { textContent: text, onclick: () => { solid.upTo(n); for (const o of buttons) o.setAttribute("aria-pressed", o === b); } });
    b.setAttribute("aria-pressed", n === Infinity); return b;
  });
  $("levels").replaceChildren(...buttons); $("levels").hidden = !storeys.length;
  if (innerWidth <= 760) stage.scrollIntoView({ behavior: "smooth" });
}
for (const id of ["see", "solidview"]) $(id).onclick = (e) => build(e.target, show3d);
$("offer").lastElementChild.onclick = (e) => build(e.target, show3d);
$("flat").onclick = flat;
$("home3d").onclick = () => solid.home();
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
  const real = parseLength($("length").value);
  if (!real) return say("Type a length with its unit, such as 12'-6\", 3.8 m or 3800 mm.");
  const scale = real / Math.hypot(picks[0][0] - picks[1][0], picks[0][1] - picks[1][1]);
  if (dirty && !confirm("Changing the scale sorts the layers again and drops your layer changes. Continue?")) return;
  busy(e.submitter || $("measure"), async () => {
    load(await (await call("/api/scale", drawing(scale))).json(), true); stop();
  });
};
$("box").onclick = () => { const on = mode !== "box"; stop(); if (on) { mode = "box"; $("box").setAttribute("aria-pressed", true); hint("Drag a box around the lines to select"); } };
$("fit").onclick = fit;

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
let press = null;
canvas.onpointerdown = (e) => {
  if (!plan) return;
  refit = false; canvas.setPointerCapture(e.pointerId); press = { p: at(e), x: view.x, y: view.y, moved: false };
  if (mode === "box" || (e.shiftKey && mode === "pan")) band = [press.p, press.p];
};
canvas.onpointermove = (e) => {
  if (!plan) return;
  const p = at(e);
  if (mode === "measure" && picks.length < 2) { snap = corner(p); draw(); }
  if (!press) return;
  if (Math.hypot(p[0] - press.p[0], p[1] - press.p[1]) > 4) press.moved = true;
  if (band) band[1] = p;
  else if (press.moved) { view.x = press.x - (p[0] - press.p[0]) / view.k; view.y = press.y + (p[1] - press.p[1]) / view.k; }
  draw();
};
canvas.onpointerup = (e) => {
  if (!press) return;
  const p = at(e), moved = press.moved; press = null;
  if (band) {
    const b = boundsOf(band.map(toPlan)); band = null;
    if (moved) for (const i of plan.items) { const x = boxes.get(i.id).box; if (!hidden.has(i.layer) && x[0] >= b[0] && x[1] >= b[1] && x[2] <= b[2] && x[3] <= b[3]) selected.add(i.id); }
    if (mode === "box") stop();
    return layers();
  }
  if (moved) return;
  if (mode === "measure" && picks.length < 2) {
    const c = corner(p);
    if (!c) return hint("Click closer to the end of a line, so the size is exact");
    picks.push(c);
    if (picks.length === 1) hint("Now click the other end");
    else if (Math.hypot(picks[0][0] - picks[1][0], picks[0][1] - picks[1][1]) === 0) { picks.pop(); }
    else { hint("Type the real length in the panel"); $("known").hidden = false; $("length").focus(); }
    return draw();
  }
  const hit = nearest(p); focus = null;
  if (!e.ctrlKey && !e.metaKey) { const only = hit && selected.has(hit.id) && selected.size === 1; selected.clear(); if (hit && !only) selected.add(hit.id); }
  else if (hit) selected.has(hit.id) ? selected.delete(hit.id) : selected.add(hit.id);
  layers();
};
canvas.onpointercancel = () => { press = band = null; draw(); };
canvas.addEventListener("wheel", (e) => {
  if (!plan) return;
  e.preventDefault(); refit = false;
  const p = at(e), before = toPlan(p);
  view.k *= Math.exp(-Math.max(-200, Math.min(200, e.deltaY)) * 0.0015);
  const after = toPlan(p); view.x += before[0] - after[0]; view.y += before[1] - after[1]; draw();
}, { passive: false });
addEventListener("keydown", (e) => {
  if (e.key === "Escape" && plan) { stop(); selected.clear(); focus = null; layers(); }
  if (e.key === "z" && (e.ctrlKey || e.metaKey) && e.target.tagName !== "INPUT" && history.length) { e.preventDefault(); $("undo").click(); }
});
new ResizeObserver(draw).observe(canvas);
Handoff.take().then((f) => f && open(f)).catch(() => {});
