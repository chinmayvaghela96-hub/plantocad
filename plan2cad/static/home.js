"use strict";
const $ = (id) => document.getElementById(id);
let chosen = null;

function status(text, bad) { $("status").textContent = text; $("status").className = bad ? "bad" : ""; if (text && Studio.shown !== "start") Studio.show("start"); }

async function look(files) {
  const file = files[0];
  if (!file) return;
  if (files.length > 1) {
    if (files.length > 2 || [...files].some((f) => !/\.(pdf|dwg|dxf)$/i.test(f.name))) return status("Drop one drawing, or two versions of one drawing (PDF, DWG or DXF).", true);
    status("Two drawings. Comparing them...");
    const pair = [...files].sort((a, b) => a.lastModified - b.lastModified);  // the older file is the old version
    try { await Handoff.give(pair); location.href = "/compare#open"; } catch (e) { status(e.message, true); }
    return;
  }
  chosen = file; $("which").hidden = true; $("starting").classList.add("waiting");
  status(`Looking at ${file.name}...`);
  try {
    const form = new FormData(); form.append("file", file);
    const reply = await fetch("/api/kind", { method: "POST", body: form }), data = await reply.json();
    if (!reply.ok) throw new Error(typeof data.detail === "string" ? data.detail : "This file could not be opened.");
    if (data.kind === "unsure") { status(""); $("which").hidden = false; $("which").querySelector("button").focus(); }
    else await go(data.kind);
  } catch (e) { status(e instanceof TypeError ? "The server does not answer. Start it and try again." : e.message, true); }
  $("starting").classList.remove("waiting");
}
async function go(kind) {
  const [say, page] = { plan: ["A building", "plan"], road: ["A road", "marking"], survey: ["A site survey", "survey"] }[kind];
  status(`${say}. Opening it...`);
  await Handoff.give(chosen);
  Studio.travel(`/${page}#open`, { plan: 5, marking: 2, survey: 1 }[page]);
}
$("file").onchange = (e) => { look([...e.target.files]); e.target.value = ""; };
for (const b of $("which").querySelectorAll("button")) b.onclick = () => go(b.dataset.kind).catch((e) => status(e.message, true));
document.ondragover = (e) => { e.preventDefault(); $("stage").classList.add("drop"); };
document.ondragleave = (e) => { if (!e.relatedTarget) $("stage").classList.remove("drop"); };
document.ondrop = (e) => { e.preventDefault(); $("stage").classList.remove("drop"); look([...e.dataTransfer.files]); };


// ---- the example project: one place, from the whole city to one room, seen by one camera --------------------------
const cam = World.cam, LOT = PLACE.plot, ease = Ink.step, TURN = Math.PI * 2, ink = $("ink"), pen = ink.getContext("2d");
const HOUSE = { x: -5.2, y: -2.29, floors: 3, pitch: 3.2, plinth: 0.6, now: 1 }, M = build(empty()), FLOOR_Z = HOUSE.plinth + HOUSE.pitch;
const RULES = { front: 2.5, rear: 3, side: 2, top: 16.5 }; // what the rules page gives for this plot on a 9 m road
const LINES = ["Ahmedabad, its main roads and the river", "What stands round the plot, and where the sun falls", "Panjrapole junction and its traffic", "What the rules allow, and where the house stands", "The house over all its floors", "First floor, drawn to the millimetre"];
let W = innerWidth, H = innerHeight, level = 0, model = false, room = "KITCHEN", film = 0, alive = false, held = null, moved = 0, last = [0, 0], pinch = null;
const modes = [false, true, true, false, true, false, true]; // drawing or model: what each scale was left as
const T = Object.fromEntries(["az", "t", "rise", "z", "lift", "quiet", "focus", "cut", "ox", "oy"].map((k) => [k, new Studio.Spring(k === "cut" ? 3.1 : 0, 6)]));
T.ox.w = T.oy.w = 9;

const fit = (w, h) => Math.min((W - (Studio.narrow ? 28 : 300)) / w, (H - (Studio.narrow ? 330 : 190)) / h);
function pose(i) {
  const c = World.corner(LOT, HOUSE.x + 5.245, HOUSE.y + 4.645), az = -LOT.turn;
  switch (i) {
    case 0: return { x: 300, y: -300, s: fit(23000, 17500), az: 0, lean: 0.62, z: 0 };
    case 1: return { x: -30, y: 0, s: fit(1250, 900), az: 0, lean: 0.86, z: 0, turn: -0.3 };
    case 2: return { x: 0, y: 0, s: fit(170, 118), az: 0, lean: 0.8, z: 0, turn: 0.35 };
    case 3: return { x: LOT.at[0], y: LOT.at[1], s: fit(29, 26), az, lean: 0.8, z: 1, turn: 0.45 };
    case 4: return { x: c[0], y: c[1], s: fit(20, 17.5), az, lean: 1.05, z: 4.6, turn: 0.62 };
    case 5: return { x: c[0], y: c[1], s: fit(14.4, 13.2), az, lean: 0.74, z: FLOOR_Z + 0.6, turn: 0.36 };
    default: { const [x, y, w, h] = bounds(M.rooms.find((r) => r.id === room).ring), p = World.corner(LOT, HOUSE.x + x + w / 2, HOUSE.y + y + h / 2); return { x: p[0], y: p[1], s: fit(w + 2.6, h + 2.6), az, lean: 0.7, z: FLOOR_Z + 0.5, turn: 0.42 }; }
  }
}
let poses = [], flight = null, zoom = null, glide = null;
const measure = () => { poses = LINES.concat("").map((_, i) => pose(i)); };
function scaleOf(s) { const l = Math.log(s); for (let i = 0; i < 6; i++) { const a = Math.log(poses[i].s), b = Math.log(poses[i + 1].s); if (l < b || i === 5) return clamp(i + (l - a) / (b - a), 0, 6); } return 6; }
const nearest = (a) => { const f = T.az.x; return f + ((a - f + Math.PI) % TURN + TURN) % TURN - Math.PI; };
function aim(w, soft) { // all that goes with a scale but the place itself
  const p = poses[level], to = { lift: level > 4 ? 1 : 0, quiet: [0, 0, 0, 0.25, 0.3, 0.88, 1][level], focus: level === 6 ? 1 : 0, cut: level > 4 ? 1.55 : 3.1, z: model ? p.z : 0 };
  if (!soft) Object.assign(to, { az: nearest(p.az + (model ? p.turn || 0 : 0)), t: model ? p.lean : 0, rise: model ? 1 : 0 });
  for (const k in to) { T[k].w = w; if (Studio.calm) T[k].cut(to[k]); else T[k].to(to[k]); }
}
function fly(to = {}) { // to the scale one is at now
  model = modes[level]; measure(); const p = { ...poses[level], ...to }, far = Math.abs(Math.log(p.s / cam.s)) + Math.hypot(p.x - cam.x, p.y - cam.y) * Math.min(cam.s, p.s) / W, w = clamp(13 / (1 + far * 0.24), 4.4, 10);
  zoom = glide = null; flight = { x: cam.x, y: cam.y, l: Math.log(cam.s), to: p, q: new Studio.Spring(0, w) }; flight.q.to(1); aim(w);
  if (Studio.calm) { flight.q.cut(1); for (const c of [$("world"), ink]) c.animate?.([{ opacity: 0 }, { opacity: 1 }], { duration: 140 }); } leaning(); wake();
}
function leaning() { for (const b of document.querySelectorAll("[data-lean]")) b.setAttribute("aria-pressed", +b.dataset.lean === +model); }
function lean(on) { model = modes[level] = on; measure(); aim(5.2); leaning(); wake(); }
function settled() { const u = scaleOf(cam.s), i = Math.round(u); if (i !== level && Math.abs(u - level) > 0.62) { modes[i] = model; level = i; Studio.enter(i); aim(5, true); leaning(); } }

// ---- the hand on it
const inHouse = (x, y, z) => { const g = World.ground(x, y, z), a = g[0] - LOT.at[0], b = g[1] - LOT.at[1], c = Math.cos(LOT.turn), s = Math.sin(LOT.turn); return [a * c + b * s - HOUSE.x, -a * s + b * c - HOUSE.y]; };
const onHouse = (x, y) => { const top = T.rise.x * (HOUSE.floors * HOUSE.pitch + HOUSE.plinth); return [0, 0.25, 0.5, 0.75, 1].some((k) => { const p = inHouse(x, y, top * k); return p[0] >= 0 && p[1] >= 0 && p[0] <= M.box[2] && p[1] <= M.box[3]; }); };
const roomAt = (x, y) => hit(inHouse(x, y, T.rise.x * FLOOR_Z), [], M.rooms, 0);
function pan(a, b) { World.refresh(); const g = World.ground(...a, T.z.x), q = World.ground(...b, T.z.x), d = [g[0] - q[0], g[1] - q[1]]; if (Math.hypot(...d) * cam.s < W) { cam.x += d[0]; cam.y += d[1]; } }
function hold(c, s) { World.refresh(); const g = World.ground(...c, T.z.x); cam.s = clamp(s, poses[0].s * 0.7, poses[6].s * 2.6); World.refresh(); const q = World.ground(...c, T.z.x); if (Math.hypot(g[0] - q[0], g[1] - q[1]) * cam.s < W) { cam.x += g[0] - q[0]; cam.y += g[1] - q[1]; } settled(); }
function closer(c, f) { flight = glide = null; if (Studio.calm) { hold(c, cam.s * f); return wake(); } zoom ||= { s: new Studio.Spring(Math.log(cam.s), 20) }; zoom.c = c; zoom.s.to(clamp(zoom.s.aim + Math.log(f), Math.log(poses[0].s * 0.7), Math.log(poses[6].s * 2.6))); wake(); }
const fingers = new Map();
ink.addEventListener("pointerdown", (e) => {
  ink.setPointerCapture(e.pointerId); const p = [e.clientX, e.clientY]; fingers.set(e.pointerId, p); last = p; moved = 0; flight = zoom = glide = null;
  if (fingers.size === 2) { const [a, b] = [...fingers.values()]; pinch = { d: dist(a, b), c: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2] }; held = null; return; }
  held = { turn: e.button > 0 || e.shiftKey, v: [0, 0], t: performance.now() };
});
ink.addEventListener("pointermove", (e) => {
  const p = [e.clientX, e.clientY]; if (fingers.has(e.pointerId)) fingers.set(e.pointerId, p);
  if (pinch && fingers.size === 2) { const [a, b] = [...fingers.values()], d = dist(a, b), c = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]; pan(pinch.c, c); hold(c, cam.s * d / pinch.d); pinch = { d, c }; return wake(); }
  if (!held) { ink.classList.toggle("hand", level > 4 ? !!roomAt(...p) : level > 2 && onHouse(...p)); return; }
  const dx = p[0] - last[0], dy = p[1] - last[1]; moved += Math.abs(dx) + Math.abs(dy); if (moved < 5) return;
  if (held.turn) { T.az.cut(T.az.x - dx * 0.006); T.t.cut(clamp(T.t.x - dy * 0.005, 0, 1.3)); const up = T.t.x > (model ? 0.03 : 0.09); if (up !== model) { model = modes[level] = up; T.rise.w = 6; T.rise.to(up ? 1 : 0); T.z.to(up ? poses[level].z : 0); leaning(); } }
  else { pan(last, p); const t = performance.now(), dt = Math.max(1, t - held.t); held.v = [mix(held.v[0], dx / dt, 0.4), mix(held.v[1], dy / dt, 0.4)]; held.t = t; }
  last = p; wake();
});
function up(e) {
  fingers.delete(e.pointerId); if (pinch) { if (fingers.size < 2) pinch = null; held = null; return; } if (!held) return; const h = held; held = null; if (e.type === "pointercancel") return;
  if (moved >= 5) { if (!h.turn && !Studio.calm && performance.now() - h.t < 60 && Math.hypot(...h.v) > 0.12) glide = h.v; return wake(); }
  if (h.turn || document.getElementById("wheel")) return; const p = [e.clientX, e.clientY];
  if (level > 4) { const r = roomAt(...p); if (r) { room = r.id; Studio.go(6); } } else if (level > 2 && onHouse(...p)) Studio.go(level + 1);
}
ink.addEventListener("pointerup", up); ink.addEventListener("pointercancel", up);
ink.addEventListener("wheel", (e) => { e.preventDefault(); const d = clamp(e.deltaY * (e.deltaMode === 1 ? 18 : 1), -240, 240); closer([e.clientX, e.clientY], Math.exp(-d * (e.ctrlKey ? 0.01 : 0.0026))); }, { passive: false });
ink.addEventListener("dblclick", (e) => { if (level < 3) Studio.go(level + 1); });
ink.addEventListener("keydown", (e) => {
  const d = { ArrowLeft: [70, 0], ArrowRight: [-70, 0], ArrowUp: [0, 70], ArrowDown: [0, -70] }[e.key];
  if (d) { flight = zoom = null; pan([W / 2, H / 2], [W / 2 + d[0], H / 2 + d[1]]); wake(); } else if (e.key === "+" || e.key === "=") closer([W / 2, H / 2], 1.3); else if (e.key === "-") closer([W / 2, H / 2], 1 / 1.3); else return;
  e.preventDefault();
});

// ---- every picture of it
const SUN = (() => { // the shadows of a winter afternoon in Ahmedabad: 21 December, four o'clock
  const rad = Math.PI / 180, dec = -23.44 * rad, la = 23.027 * rad, ha = (16 + 0.03 - (82.5 - 72.545) / 15 - 12) * Math.PI / 12, alt = Math.asin(Math.sin(la) * Math.sin(dec) + Math.cos(la) * Math.cos(dec) * Math.cos(ha));
  const e = -Math.cos(dec) * Math.sin(ha), n = Math.cos(la) * Math.sin(dec) - Math.sin(la) * Math.cos(dec) * Math.cos(ha), h = Math.hypot(e, n), k = Math.min(5, 1 / Math.tan(alt)); return [-e / h * k, -n / h * k];
})();
function cars() {
  if (cam.s < 1.1 || T.quiet.x > 0.4) return [];
  const f = results[0].film, at = film % f.frames.length, i = Math.floor(at), a = f.frames[i], b = f.frames[(i + 1) % f.frames.length], t = i === f.frames.length - 1 ? 0 : at - i, by = new Map(), list = []; for (let j = 0; j < b.length; j += 5) by.set(b[j], j);
  for (let j = 0; j < a.length; j += 5) { const k = by.get(a[j]), q = (n) => (k === undefined ? a[j + n] : mix(a[j + n], b[k + n], t)), da = k === undefined ? 0 : ((b[k + 4] - a[j + 4] + 540) % 360) - 180, z = f.sizes[a[j + 1]]; list.push([q(2), q(3), (90 - a[j + 4] - da * t) * Math.PI / 180, z[0], z[1], a[j + 1]]); }
  return list;
}
const FINE = [1, 0.8, 0.62, 0.5]; let beat = 0, before = 0, slow = 0, coarse = 0; // a slower computer gets fewer points while things move, and all of them at rest
function wake() { if (alive && !beat) beat = requestAnimationFrame(frame); }
function frame(t) {
  beat = 0; const gap = t - before, dt = clamp(gap / 1000, 0.001, 0.05), still = Studio.calm; before = t; let busy = false;
  if (gap < 200) { if (gap > 24) { if (++slow > 9 && coarse < 3) { coarse++; slow = 0; } } else slow = Math.max(0, slow - 0.34); }
  const f = Studio.free(); T.ox.to(Studio.narrow ? -16 : clamp((f.left - f.right) / 2, -40, 150)); T.oy.to(Studio.narrow ? (f.top - f.bottom) / 2 : -22);
  for (const k in T) if (T[k].step(dt, still)) busy = true;
  if (flight) {
    flight.q.step(dt, still); const q = flight.q.x, a = flight, b = a.to, s = Math.exp(mix(a.l, Math.log(b.s), q)), A = 1 / Math.exp(a.l), B = 1 / b.s, k = Math.abs(Math.log(A / B)) < 0.15 ? q : (1 / s - A) / (B - A);
    cam.s = s; cam.x = mix(a.x, b.x, k); cam.y = mix(a.y, b.y, k); if (q === 1 && !a.q.v) flight = null; busy = true;
  }
  cam.az = T.az.x; cam.t = T.t.x; cam.z = T.z.x; cam.ox = T.ox.x; cam.oy = T.oy.x;
  if (zoom) { zoom.s.step(dt, still); hold(zoom.c, Math.exp(zoom.s.x)); if (zoom.s.x === zoom.s.aim) zoom = null; busy = true; }
  if (glide) { pan([W / 2, H / 2], [W / 2 + glide[0] * dt * 1000, H / 2 + glide[1] * dt * 1000]); const k = Math.exp(-dt * 4.6); glide = glide.map((v) => v * k); if (Math.hypot(...glide) < 0.01) glide = null; busy = true; }
  if (level === 2 && !still && cam.s > 1.1 && !document.hidden) { film += dt * 3; busy = true; }
  const moving = busy || !!held, sharp = Math.min(2, devicePixelRatio || 1), day = Studio.day, rise = clamp(T.rise.x, 0, 1), h = { ...HOUSE, w: M.box[2], h: M.box[3] }, r = bounds(M.rooms.find((q) => q.id === room).ring);
  World.size(W, H, sharp * (moving ? FINE[coarse] : 1));
  World.frame({ room: [r[0], r[1], r[0] + r[2], r[1] + r[3]], focus: clamp(T.focus.x, 0, 1) * 0.82, plot: LOT, house: h, rise, lift: T.lift.x, cut: T.cut.x, lone: level > 4, quiet: clamp(T.quiet.x, 0, 1), use: 0, sunny: 1, sun: SUN, own: (level < 5 ? 1 : 1 - T.lift.x) * ease(cam.s, 0.6, 1.6), mark: -9, junction: [1], cars: cars(), volume: 0, margins: level === 3 ? 1 : 0,
    envelope: { x: -LOT.w / 2 + RULES.side, y: -LOT.h / 2 + RULES.rear, w: LOT.w - 2 * RULES.side, h: LOT.h - RULES.front - RULES.rear, top: RULES.top }, plain: coarse > 1 && moving && level === 1 });
  const pr = sharp * (moving ? Math.max(0.75, FINE[coarse]) : 1), a = Math.round(W * pr), b = Math.round(H * pr); if (ink.width !== a || ink.height !== b) { ink.width = a; ink.height = b; }
  Ink.begin(pen, pr, day); words(rise, h); Studio.measured();
  if (moving) wake(); else if (frame.was) wake(); frame.was = moving; // and once more, sharp
}
function words(rise, h) {
  const px = 1 / cam.s, quiet = T.quiet.x, e = (a, b) => ease(px, a, b), town = e(5, 11), streets = (1 - e(3, 6)) * (1 - ease(quiet, 0.1, 0.5)) * ease(px, 0.12, 0.3), lot = 1 - e(0.16, 0.5);
  Ink.junction([1], (1 - e(0.8, 1.6)) * (1 - ease(quiet, 0.1, 0.6)));
  if (town > 0.02) Ink.city(town, { names: true });
  if (lot < 0.98 && px < 5 && level < 4) {
    const q = World.P(...LOT.at, rise * 12), c = World.P(...LOT.at); pen.globalAlpha = (1 - lot) * (1 - e(3, 5)); Ink.word("The plot", q[0], q[1] - 16, { size: 13, weight: 600, colour: Ink.k.amber, keep: true });
    pen.beginPath(); pen.arc(c[0], c[1], 5, 0, 7); pen.fillStyle = Ink.k.amber; pen.fill(); pen.globalAlpha = 1;
  }
  if (level === 2) Ink.queues(results[0], D.junction_layouts[0], 1 - e(0.7, 1.2));
  if (streets > 0.02) Ink.streets(streets, { names: true, rise });
  const sheet = (1 - ease(rise, 0.04, 0.5)) * (1 - e(0.25, 0.6)), inside = level > 4;
  Ink.plot(lot * (1 - ease(quiet, 0.4, 0.8)), { margins: RULES, house: h, rules: level === 3, road: 9, far: level === 4, sheet });
  if (sheet > 0.01 || (inside && T.lift.x > 0.5)) Ink.plan(M, { house: h, z: rise * FLOOR_Z, sheet, rise, top: Math.min(3, T.cut.x), furniture: true, names: inside, only: level === 6 ? room : null, words: {}, dims: inside && rise < 0.02 });
  if (Studio.narrow) return;
  const x = W - 40, y = 96, n = [-Math.sin(cam.az), -Math.cos(cam.az)], k = Ink.k; pen.globalAlpha = 0.9; // which way is north
  pen.beginPath(); pen.arc(x, y, 12, 0, 7); pen.strokeStyle = k.dim; pen.lineWidth = 1; pen.stroke(); Ink.stroke([[x, y], [x + n[0] * 12, y + n[1] * 12]], k.amber, 2); Ink.word("N", x + n[0] * 21, y + n[1] * 21, { size: 11, colour: k.sub, keep: true }); pen.globalAlpha = 1;
}

// ---- the shell
measure();
const asked = /^#at=([0-6])$/.exec(location.hash), hash = location.hash; if (hash) history.replaceState(null, "", "/");
level = asked ? +asked[1] : 0; model = modes[level];
$("begin").onclick = () => Studio.show(Studio.shown === "start" ? "" : "start"); $("past").onclick = () => Studio.recent(); $("tosteps").onclick = () => Studio.show("steps");
for (const b of document.querySelectorAll("[data-lean]")) b.onclick = () => lean(b.dataset.lean === "1");
Studio.start({
  levels: [0, 1, 2, 3, 4, 5, 6], level, own: { open: () => { Studio.show("start"); $("file").click(); } },
  title: (n) => { const r = M.rooms.find((q) => q.id === room); return { name: n === 6 ? pretty(r.id) : Studio.SCALES[n].name, line: n === 6 ? `${r.area.toFixed(2)} m² on the first floor` : LINES[n] }; },
  onlevel: (n) => { level = n; }, ongo: (n) => { level = n; fly(); if (Studio.narrow) Studio.show(""); }, hints: Array(7).fill("Find a tool or a place"),
  find: () => M.rooms.map((r) => ({ name: pretty(r.id), where: "Room of the example", icon: "place", work: () => { room = r.id; Studio.go(6); } })),
  onpanel: () => wake(), onpast: (all) => {
    $("again").hidden = !all.length; $("again").append(...all.slice(0, 3).map((p) => Studio.button(p.name, "history", () => { location.href = `${p.page}#work=${encodeURIComponent(p.id)}`; }, { title: `${Object.values(Studio.TOOLS).find((t) => t.page === p.page)?.name || ""}, ${Studio.ago(p.when)}` })));
  },
  tour: [["All the work lies at its own scale, from the whole city to one room. This is an example project in Ahmedabad.", () => { Studio.show(""); Studio.go(0); }], ["Scroll to come closer, or press a scale at the right. The tools below change with it: here they are for streets and junctions.", () => Studio.go(2)], ["At the plot: what the rules allow, parking and the approval drawings.", () => Studio.go(3)], ["At the floor you bring in your plan, change it, check it and take the drawings away. Hold the right button to lean over and see it in 3D.", () => Studio.go(5)], ["Start with a drawing of your own, or type what you want to do in the line below.", () => { Studio.go(0); Studio.show("start"); }]],
});
Studio.rule({ read: () => 1000 / cam.s, write: (mm) => { flight = zoom = null; hold([W / 2 + cam.ox, H / 2 + cam.oy], 1000 / mm); wake(); }, fit: () => fly(), stops: () => poses.map((p, i) => [i, 1000 / p.s]) });
Studio.wheel(ink, () => Studio.SCALES[level].tools.slice(0, 7).map((id) => ({ ...Studio.TOOLS[id], name: Studio.TOOLS[id].name, work: () => Studio.use(id) })));
Studio.lit((day) => { World.light = day; wake(); });
addEventListener("resize", () => { W = innerWidth; H = innerHeight; measure(); fly(); });
document.addEventListener("visibilitychange", () => wake());
document.fonts?.ready.then(() => wake());

function open() { // the place is built after the page is there, so that one can start at once
  PLACE.city.places = PLACE.city.places.filter((p) => p[0] !== "Panjrapole").map((p) => [p[0].replace(/^./, (c) => c.toUpperCase()).replace(/ ?- ?/, ", "), ...p.slice(1)]);
  if (!World.start($("world"), PLACE)) { document.body.classList.add("flat"); return; } // without a graphics card every tool still works
  World.light = Studio.day; World.size(W, H, 1); const got = scene(M, 99, true); floorMap(M, got.casts); World.flat(got.faces, got.caps, wide); World.own(LOT, { ...HOUSE, w: M.box[2], h: M.box[3] });
  const p = poses[level]; Object.assign(cam, { x: p.x, y: p.y, s: p.s * (Studio.calm ? 1 : 0.72) }); if (model) { T.az.cut(p.az + (p.turn || 0)); T.t.cut(p.lean); T.rise.cut(1); T.z.cut(p.z); } else T.az.cut(p.az);
  alive = true; fly();
}
if (hash === "#steps") Studio.show("steps"); else if (hash === "#all") Studio.near(level); else if (!asked) Studio.show("start");
requestAnimationFrame(() => setTimeout(open, 0));

// The licence. Nothing shows while the program is free to use.
function licence(now, wrong) {
  const box = $("licence"), forever = now.ok && now.name && now.left === null;
  box.hidden = !now.needed; if (now.needed && !now.ok) Studio.show("start");
  if (!now.needed) return;
  const days = `${now.left} ${now.left === 1 ? "day" : "days"}`;
  $("licencesays").textContent = wrong || (now.name ? `Licence: ${now.name}.${forever ? "" : ` ${days} left.`}`
    : `${now.problem ? `${now.problem} ` : ""}${now.ok ? `Free trial: ${days} left.` : `${now.problem ? "" : "The free trial has ended. "}Your files are safe. Put in a licence key to go on.`}${now.computer ? ` This computer's code: ${now.computer}` : ""}`);
  $("licencesays").className = wrong || !now.ok ? "bad" : "note";
  box.querySelector(".row").hidden = Boolean(now.name) && (forever || now.left > 30);
}
fetch("/api/licence").then((r) => r.json()).then((now) => {
  licence(now);
  $("licence").onsubmit = async (e) => {
    e.preventDefault();
    const form = new FormData(); form.append("key", $("licencekey").value);
    try {
      const reply = await fetch("/api/licence", { method: "POST", body: form }), data = await reply.json();
      if (reply.ok) { now = data; $("licencekey").value = ""; }
      licence(now, reply.ok ? "" : data.detail);
    } catch { licence(now, "The program does not answer. Start it again."); }
  };
}).catch(() => {});

