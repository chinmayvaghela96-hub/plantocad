"use strict";
const $ = (id) => document.getElementById(id);
const canvas = $("canvas"), ctx = canvas.getContext("2d");
const COLORS = { two_wheeler: "#c2410c", auto: "#ca9a04", car: "#1259c3", bus: "#7c2d92", truck: "#475569" };
const NAMES = { two_wheeler: "Two-wheeler", auto: "Auto", car: "Car", bus: "Bus", truck: "Truck" };
const SHORT = { two_wheeler: "2-wh.", auto: "Auto", car: "Car", bus: "Bus", truck: "Truck", left: "Left %", straight: "Ahead %", right: "Right %" };

let place, options = [], counts = [], isSample = true, current = 0;
let shape = null, results = null, verdict = null, job = null, found = null, stale = false;
let view = { x: 0, y: 0, k: 4 }, showMap = true, picking = false;
let film = null, clock = 0, playing = false, last = 0, asked = 0, loading = 0, beat = 0, lively = null;
let watched = null, fitted = null; // the video the counts came from, and how close the simulation is to it
let past = [], later = [], kept = "", offer = null, answers = [];
// A street made on the street page comes along in the address.
const wanted = (() => {
  const q = new URLSearchParams(location.search), wide = Number(q.get("street"));
  if (!(wide >= 6 && wide <= 50)) return null;
  const one = (k, all) => (all.includes(q.get(k)) ? q.get(k) : all[0]);
  return { wide, use: one("use", ["homes", "shops", "busy"]), lanes: Number(one("lanes", ["0", "1", "2", "3", "4"])), cycle: one("cycle", ["auto", "yes", "no"]), parking: one("parking", ["auto", "yes", "no"]) };
})();
function addStreets() {
  options.push({ ...structuredClone(options[1]), name: `Streets of ${wanted.wide} m`, arms: place.arms.map(() => ({ extra: 0, free_left: false, street: { ...wanted } })) });
  current = options.length - 1;
}

const letter = (i) => String.fromCharCode(65 + i);
const el = (tag, props = {}, ...kids) => {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...kids);
  return e;
};

function say(text) { $("message").textContent = text || ""; $("message").hidden = !text; }

async function call(url, body) {
  let reply;
  try {
    reply = await fetch(url, body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } catch { throw new Error("The server did not answer. Check that it is running."); }
  if (reply.ok) return reply;
  if (reply.status >= 500) throw new Error("Something went wrong on the server. Try again, or try another file.");
  const detail = (await reply.json().catch(() => ({}))).detail;
  throw new Error(typeof detail === "string" ? detail : "One of the values is out of range. Check the numbers.");
}

// ---- place ----

async function load(url) {
  const mine = ++loading;
  say(""); $("hint").textContent = "Reading the map"; $("hint").hidden = false;
  try {
    const data = await (await call(url)).json();
    if (mine !== loading) return;
    ({ place, options, counts } = data);
    isSample = true; current = 0; results = verdict = job = film = found = lively = watched = fitted = null; playing = false; stale = false;
    $("filename").textContent = place.name;
    $("found").replaceChildren();
    $("warnings").replaceChildren(...place.warnings.map((w) => el("li", { textContent: w })));
    if (wanted) addStreets();
    past = []; later = []; kept = snapshot(); drop(); steps();
    tables(); option(); showResults(); showLive(); dispatchEvent(new Event("roads-place"));
    await redraw(true);
  } catch (e) { say(e.message); } finally { if (mine === loading) $("hint").hidden = true; }
}

$("search").onsubmit = async (event) => {
  event.preventDefault(); say("");
  const q = $("query").value.trim();
  if (q.length < 2) return;
  try {
    const list = await (await call("/api/roads/search?q=" + encodeURIComponent(q))).json();
    if (!list.length) say("Nothing found. Try another spelling, or a road name with the city.");
    $("found").replaceChildren(...list.map((p) => {
      const b = el("button", { type: "button", textContent: p.name });
      b.onclick = () => load(`/api/roads/junction?lat=${p.lat}&lon=${p.lon}`);
      return el("li", {}, b);
    }));
    if (list.length === 1) $("found").querySelector("button").click();
  } catch (e) { say(e.message); }
};

// ---- tables ----

function number(value, min, max, step, name, change) {
  const input = el("input", { type: "number", value, min, max, step });
  input.setAttribute("aria-label", name);
  input.onchange = () => {
    const n = Number(input.value);
    if (input.value === "" || !Number.isFinite(n)) { input.value = value; return; }
    input.value = value = Math.min(max, Math.max(min, step >= 1 ? Math.round(n) : n));
    change(value, input);
  };
  return input;
}

function grid(id, heads, rows) {
  $(id).replaceChildren(
    el("thead", {}, el("tr", {}, ...heads.map((h) => el("th", { scope: "col", textContent: h })))),
    el("tbody", {}, ...rows.map((r) => el("tr", {}, ...r.map((c) => el("td", {}, c))))));
}

const SIZES = [["lanes_in", "Lanes in", 0, 5, 1, "lanes"], ["lanes_out", "Lanes out", 0, 5, 1, "lanes"],
  ["lane_width", "Lane width", 2.5, 5, 0.05, "lane width"], ["median", "Median", 0, 15, 0.1, "median"],
  ["footpath", "Footpath", 0, 10, 0.1, "footpath"]];
function tables() {
  const sizes = SIZES;
  grid("arms", ["Road", ...sizes.map((s) => s[1])], place.arms.map((arm, i) => [
    `${letter(i)}: ${arm.name} (${arm.side})`,
    ...sizes.map(([key, title, min, max, step, guess]) => {
      const input = number(arm[key], min, max, step, `${title}, road ${letter(i)}`, (v) => {
        arm[key] = v;
        arm.known = [...(arm.known || []), key];
        const same = sizes.filter((s) => s[5] === guess).map((s) => s[0]);
        if (same.every((k) => arm.known.includes(k))) arm.assumed = arm.assumed.filter((a) => a !== guess);
        input.classList.remove("guess");
        changed();
      });
      if (arm.assumed.includes(guess)) input.classList.add("guess");
      return input;
    })]));
  const keys = Object.keys(SHORT);
  grid("counts", ["Road", ...keys.map((k) => SHORT[k])], place.arms.map((arm, i) => [
    letter(i),
    ...keys.map((k) => number(counts[i][k], 0, k in NAMES ? 6000 : 100, 1, `${NAMES[k] || SHORT[k]}, road ${letter(i)}`, (v) => {
      counts[i][k] = v; isSample = false; $("sample").hidden = true; changed(false);
    }))]));
  $("sample").hidden = !isSample;
}

// "Signal and extra lane" that becomes a roundabout is "Roundabout and extra lane"; a name that
// does not speak of the control was given by somebody, and stays.
const CONTROL = { signal: "Signal", roundabout: "Roundabout", none: "No control" };
function named(o, before) {
  if (o.control === before) return;
  const old = o.name.toLowerCase().indexOf(CONTROL[before].toLowerCase());
  if (old < 0) return;
  const now = old ? CONTROL[o.control].toLowerCase() : CONTROL[o.control];
  o.name = o.name.slice(0, old) + now + o.name.slice(old + CONTROL[before].length);
}
const OPTION = ["name", "control", "phases", "timing", "cycle", "walk", "island", "ring_lanes", "corner"];
function option() {
  const o = options[current];
  $("tabs").replaceChildren(...options.map((x, i) => {
    const b = el("button", { type: "button", textContent: `${i + 1}. ${x.name}` });
    b.setAttribute("aria-pressed", i === current);
    b.onclick = () => { current = i; drop(); option(); showResults(); redraw(); };
    return b;
  }));
  for (const key of OPTION) $(key).value = o[key] ?? 0;
  for (const label of document.querySelectorAll("[data-for]")) {
    const f = label.dataset.for;
    label.hidden = f === "equal" ? !(o.control === "signal" && o.timing === "equal") : f !== o.control;
  }
  const signal = o.control === "signal";
  const tick = (i, key, title, on) => {
    const box = el("input", { type: "checkbox", checked: !!o.arms[i][key], disabled: !place.arms[i].lanes_in });
    box.setAttribute("aria-label", `${title}, road ${letter(i)}`);
    box.onchange = () => { o.arms[i][key] = box.checked ? on : (key === "extra" ? 0 : false); changed(); };
    return box;
  };
  const street = (i) => {
    const input = el("input", { type: "number", min: 6, max: 50, step: 0.5, value: o.arms[i].street?.wide ?? "", placeholder: "as it is" });
    input.setAttribute("aria-label", `New street width, road ${letter(i)}`);
    input.onchange = () => {
      const n = Number(input.value);
      const wide = input.value === "" || !(n > 0) ? null : Math.min(50, Math.max(6, n));
      input.value = wide ?? "";
      o.arms[i].street = wide && { use: "homes", lanes: 0, cycle: "auto", parking: "auto", ...o.arms[i].street, wide };
      changed();
    };
    return input;
  };
  const today = !current; // the first option is the road as it is
  grid("changes", ["Road", ...(today ? [] : ["New street, m wide"]), "Extra lane coming in", ...(signal ? ["Left turn without waiting"] : [])],
    place.arms.map((_, i) => [letter(i), ...(today ? [] : [street(i)]), tick(i, "extra", "Extra lane", 1), ...(signal ? [tick(i, "free_left", "Free left turn", true)] : [])]));
  // A design can give a road other sizes; the ones of today stay as they are in step 2.
  const own = (i, [key, title, min, max, step]) => {
    const input = el("input", { type: "number", min, max, step, value: o.arms[i][key] ?? "", placeholder: +place.arms[i][key].toFixed(2), disabled: !!o.arms[i].street });
    input.setAttribute("aria-label", `${title} in this option, road ${letter(i)}`);
    input.onchange = () => {
      const n = Number(input.value);
      const v = input.value === "" || !Number.isFinite(n) ? null : Math.min(max, Math.max(min, step >= 1 ? Math.round(n) : n));
      input.value = v ?? ""; o.arms[i][key] = v; changed();
    };
    return input;
  };
  $("own").hidden = today;
  if (!today) grid("sizes", ["Road", ...SIZES.map((s) => s[1])], place.arms.map((_, i) => [letter(i), ...SIZES.map((s) => own(i, s))]));
}

for (const key of OPTION) {
  $(key).onchange = () => {
    const input = $(key), o = options[current];
    if (input.type === "number") {
      const n = input.value === "" ? NaN : Number(input.value);
      if (!Number.isFinite(n)) { input.value = o[key]; return; }
      o[key] = Math.min(Number(input.max), Math.max(Number(input.min), key === "ring_lanes" ? Math.round(n) : n));
    } else {
      const before = o.control;
      o[key] = input.value.trim() || o[key];
      named(o, before);
    }
    option();
    if (key !== "name") changed(); else { remember(); showResults(); }
  };
}

// ---- steps back, and changes that are typed ----

const snapshot = () => JSON.stringify([place, options, counts, isSample]);
function steps() { $("undo").disabled = !past.length; $("redo").disabled = !later.length; }
function remember() {
  const now = snapshot();
  if (now !== kept) { past.push(kept); if (past.length > 60) past.shift(); later = []; }
  kept = now; steps();
}
function step(from, to) {
  if (!from.length) return;
  to.push(kept); kept = from.pop();
  const [p, o, c, s] = JSON.parse(kept);
  Object.assign(place, p); options = o; counts = c; isSample = s; current = Math.min(current, options.length - 1);
  if (results) stale = true;
  film = null; playing = false; drop(); tables(); option(); showResults(); redraw(); steps();
}
$("undo").onclick = () => step(past, later);
$("redo").onclick = () => step(later, past);

function drop() { offer = null; answers = []; $("ask").hidden = true; }
const SAY = ["make it a roundabout with a 12 m island", "make it a signal, opposite roads together", "add a lane on road B", "free left on road A and C", "footpath 2.5 m on all roads", "widen the median on road D by 0.5 m", "give people 20 seconds to walk", "signal cycle 90 seconds", "make road B a street 24 m wide"];
$("sayhelp").querySelector("ul").replaceChildren(...SAY.map((t) => { const b = el("button", { type: "button", textContent: t }); b.onclick = () => { $("saytext").value = t; $("say").requestSubmit(); }; return el("li", {}, b); }));
$("saytext").oninput = () => { if (offer) { drop(); redraw(); } else drop(); };
$("say").onsubmit = (e) => { e.preventDefault(); answers = []; typed(); };
async function typed() {
  const text = $("saytext").value.trim(), box = $("ask"), mine = loading;
  if (!text || !place) return;
  say("");
  try {
    const got = await (await call("/api/roads/say", { place, option: options[current], text, answers, today: !current })).json();
    if (mine !== loading) return;
    const had = offer; offer = got.option ? got : null;
    box.hidden = false; box.className = got.refused ? "stop" : got.option ? "effect" : "";
    if (got.refused) box.replaceChildren(el("p", { textContent: got.refused }));
    else if (got.ask) box.replaceChildren(el("p", { textContent: got.ask.text }), el("ul", { className: "choices" }, ...got.ask.choices.map((c, i) => {
      const b = el("button", { type: "button", textContent: c }); b.onclick = () => { answers = [...answers, i]; typed(); }; return el("li", {}, b);
    })), ...(got.ask.choices.length ? [] : [el("p", { className: "note", textContent: "Add it to your sentence." })]));
    else {
      const yes = el("button", { type: "button", className: "primary", textContent: "Do it" }), no = el("button", { type: "button", textContent: "Cancel" });
      yes.onclick = () => { Object.assign(place, offer.place); const before = options[current].control; options[current] = offer.option; named(offer.option, before); drop(); $("saytext").value = ""; tables(); option(); changed(); };
      no.onclick = () => { drop(); redraw(); };
      box.replaceChildren(el("p", { textContent: current ? `In option ${current + 1}, ${options[current].name}` : "On today's road, so in every option" }), el("ul", {}, ...got.said.map((t) => el("li", { textContent: t }))), el("p", { className: "note", textContent: "The map shows how it would look." }), el("div", { className: "row" }, yes, no));
    }
    if (offer || had) redraw();
  } catch (e) { say(e.message); }
}

function changed(layout = true) {
  if (offer) drop();
  for (const o of options) o.greens = null; // tuned for other numbers
  remember();
  if (results) stale = true;
  film = null; playing = false; showResults();
  if (layout) redraw(); else paint();
}

async function redraw(fit = false) {
  const mine = ++asked;
  try {
    const next = await (await call("/api/roads/layout", { place: offer?.place || place, option: offer?.option || options[current] })).json();
    if (mine !== asked) return;
    shape = next; say("");
    $("streets").replaceChildren(...shape.streets.flatMap((t, i) => (t ? [el("li", { textContent: `Road ${letter(i)}, ${t}` })] : [])));
    $("conflicts").hidden = !shape.conflicts.length;
    $("conflicts").textContent = `This layout runs into ${shape.conflicts.length} building${shape.conflicts.length > 1 ? "s" : ""} on the map, shown in red.`;
  } catch (e) { if (mine === asked) { shape = null; say(e.message); } }
  if (fit) fitView(); else paint();
}

// ---- traffic now ----

localStorage.removeItem("tomtom"); // older versions kept a key here
fetch("/api/roads/live").then((r) => r.json()).then((r) => { $("now").hidden = !r.ready; }).catch(() => {});
$("live").onclick = async () => {
  say("");
  const mine = loading, button = $("live");
  button.disabled = true;
  try {
    const got = await (await call("/api/roads/live", { place })).json();
    if (mine !== loading) return;
    lively = { roads: got.roads, time: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) };
    showLive();
  } catch (e) { say(e.message); } finally { button.disabled = false; }
};
function showLive() {
  $("speeds").hidden = $("speeds-text").hidden = !lively;
  if (!lively) return;
  grid("speeds", ["Road", "Now, km/h", "Empty road, km/h", "Lost per km"], lively.roads.map((r, i) => [
    `${letter(i)}: ${place.arms[i].name}`, ...(!r ? ["no data", "", ""] : r.closed ? ["closed", r.free, ""] : [r.speed, r.free, `${r.lost} s`])]));
  $("speeds-text").textContent = `Measured at ${lively.time}. TomTom gives speeds, not the number of vehicles, so the count above is still yours to type.`;
}

// ---- comparing ----

const KIND = ["two_wheeler", "auto", "car", "bus", "truck"];
const limit = (id) => { const i = $(id), n = Number(i.value); return Math.min(+i.max, Math.max(+i.min, Number.isFinite(n) ? n : 0)); };
const growth = () => (1 + limit("growth") / 100) ** Math.round(limit("years"));
// The traffic that is tested: the count, grown to the year the design has to last to.
const grown = () => counts.map((c) => ({ ...c, ...Object.fromEntries(KIND.map((k) => [k, Math.min(6000, Math.round(c[k] * growth()))])) }));
const futureText = () => { $("future").textContent = growth() > 1 ? `Tested with ${Math.round((growth() - 1) * 100)}% more traffic than counted.` : "Tested with the traffic as counted."; };
for (const id of ["years", "growth"]) $(id).onchange = () => { $(id).value = limit(id); futureText(); changed(false); };
futureText();

const TEST = ["compare", "improve"];
$("compare").onclick = () => run("/api/roads/compare", () => ({ place, options, counts: grown(), video: watched?.video ?? null }), "Simulating traffic. This takes one to two minutes.");
$("improve").onclick = () => run("/api/roads/improve", () => ({ place, today: options[0], counts: grown(), video: watched?.video ?? null, counted: counts }), "Testing today's junction and many new designs. This takes about three to five minutes.");

async function run(url, body, text) {
  say(""); for (const id of TEST) $(id).disabled = true;
  $("stage-text").textContent = text; $("running").hidden = false; $("bar").value = 0;
  const from = loading, before = JSON.stringify([place, options, grown()]), used = JSON.stringify([place, grown()]);
  try {
    const name = (await (await call(url, body())).json()).job;
    let state;
    do {
      await new Promise((r) => setTimeout(r, 700));
      state = await (await call("/api/roads/compare/" + name)).json();
      $("bar").value = state.done;
      if (state.error) throw new Error(state.error);
    } while (!state.results);
    if (from !== loading) return;
    found = state.flaws ? { flaws: state.flaws, changes: state.changes, tried: state.tried } : null;
    if (found) { options = state.options; current = verdict0(state); drop(); option(); remember(); redraw(); }
    results = state.results; verdict = state.verdict; job = name; fitted = state.fit || null;
    stale = found ? JSON.stringify([place, grown()]) !== used : JSON.stringify([place, options, grown()]) !== before;
    showResults(); startFilm();
    $("results").scrollIntoView({ block: "start" });
  } catch (e) { if (e.message.startsWith("The video is gone")) watched = null; say(e.message); } finally { for (const id of TEST) $(id).disabled = false; $("running").hidden = true; }
}
const verdict0 = (state) => state.verdict.best ?? Math.min(1, state.options.length - 1);

const seconds = (r) => (r.delay > 300 ? "Jammed" : `${Math.round(r.delay)} s${r.overloaded ? ", too full" : ""}`);
const metres = (r, a) => (a.beyond ? `over ${Math.floor(a.queue / 10) * 10} m` : `${a.queue} m`);

function showResults() {
  $("report").disabled = !results || stale;
  $("report-text").textContent = !results ? "Press Find the best design first. The report needs its results." : stale ? "You changed something. Run the test again to make the report." : "Today, what is wrong, the new design, who drives where and the proof.";
  $("results").hidden = !results;
  $("play").hidden = !results || stale;
  film = results && !stale ? results[current].film : null;
  if (film && !film.frames.length) film = null;
  $("play").textContent = playing && film ? "Pause traffic" : "Play traffic";
  $("key").hidden = !film;
  if (!results) return;
  const best = verdict.best, title = (i) => options[i].name;
  const lines = (id, box, all) => { $(box).hidden = !all?.length || stale; $(id).replaceChildren(...(all || []).map((t) => el("li", { textContent: t }))); };
  lines("flaws", "found-flaws", found && (found.flaws.length ? found.flaws : ["Nothing serious: queues are short and nobody waits long."]));
  lines("new", "found-changes", found?.changes[current]);
  $("changes-title").textContent = `${title(current)}: what changes`;
  $("answer").textContent = stale ? "You changed something. Compare again to update these numbers."
    : best === null ? "No option copes with this traffic. In every one the queues keep growing."
    : found && best === 0 ? `Today's junction already copes well. None of ${found.tried} new designs was better.`
    : verdict.clear ? `${title(best)} gives the least delay for this traffic${found ? `: ${Math.round(results[best].delay)} seconds each. ${found.tried} designs were tried` : ""}.`
    : `${title(best)} is slightly ahead, but the difference is too small to be sure.`;
  $("answer").className = stale || best === null ? "bad" : "";
  grid("table", ["Option", "Average delay", "Longest queue", "Vehicles/hour passed"], results.map((r, i) => {
    const long = r.arms.reduce((a, b) => (b.queue > a.queue ? b : a));
    return [`${i + 1}. ${title(i)}`, seconds(r), metres(r, long), `${r.through} of ${r.wanted}`];
  }));
  if (best !== null && !stale) $("table").tBodies[0].rows[best].className = "best";
  const extra = results.some((r) => r.reserve !== undefined && r.reserve !== null) || results.some((r) => r.walking?.length);
  $("more").hidden = !extra;
  if (extra) grid("more", ["Option", "Copes with more traffic", "Longest wait to walk over"], results.map((r, i) => [`${i + 1}. ${title(i)}`,
    r.reserve === undefined || r.reserve === null ? (r.overloaded ? "no" : "not tested") : r.reserve >= 1 ? "at least 100%" : `${Math.round(r.reserve * 100)}%`,
    !r.signal ? "until there is a gap" : !r.walking?.length || r.walking.some((w) => w.wait === null) ? "green is too short" : `${Math.max(...r.walking.map((w) => w.wait))} s`]));
  const r = results[current];
  $("onfoot").replaceChildren(...(r.walking || []).map((w) => el("li", { textContent: `Walking over road ${letter(w.arm)}: ${w.words}.` })));
  $("proof").hidden = !fitted;
  if (fitted) {
    const heads = { flow: "Vehicles an hour", rush: "In 10 s while a queue drains", stopped: "Standing time, s", queue: "Queue, m" };
    $("proof-text").textContent = fitted.text; $("proof-text").className = fitted.good ? "" : "bad";
    grid("proof-table", ["Road", "Figure", "Seen", "Simulated", ""], fitted.pairs.map((p) => [letter(p.arm), heads[p.what], String(p.seen), String(p.simulated), p.good ? "close" : "apart"]));
    $("proof-notes").replaceChildren(...fitted.notes.map((n) => el("li", { textContent: n })));
  }
  $("detail-title").textContent = `${title(current)}, road by road`;
  grid("detail", ["Road", "Average delay", "Queue"], r.arms.map((a) => [
    `${letter(a.arm)}: ${a.name} (${a.side})`, a.delay > 300 ? "over 300 s" : `${Math.round(a.delay)} s`, metres(r, a)]));
  $("signal-text").textContent = r.signal ? `Signal cycle ${r.signal.cycle} s${r.signal.walk ? `, of which ${r.signal.walk} s with all traffic standing so that people can walk` : ""}. ` + r.signal.groups.map((g, n) => {
    const who = {};
    for (const m of g) (who[m.arm] ||= []).push(m.turn === "straight" ? "ahead" : m.turn);
    return `Green ${n + 1}: ${Object.entries(who).map(([a, t]) => `${letter(+a)} ${t.join(", ")}`).join("; ")}, ${Math.round(r.signal.greens[n])} s`;
  }).join(". ") + "." : "";
}

async function save(button, ending, url, body) {
  say(""); button.disabled = true;
  try {
    const blob = await (await call(url, body)).blob();
    const a = el("a", { href: URL.createObjectURL(blob), download: `${place.name} - ${options[current].name}.${ending}`.replace(/[\\/:*?"<>|]/g, " ") });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  } catch (e) { say(e.message); } finally { button.disabled = false; }
}

$("dxf").onclick = () => save($("dxf"), "dxf", "/api/roads/export", {
  place, option: options[current], counts: grown(), sample: isSample, job: stale ? null : job, index: current });
for (const kind of ["dae", "kmz"])
  $(kind).onclick = () => save($(kind), kind, `/api/roads/model?kind=${kind}`, { place, option: options[current] });

$("xlsx").onclick = () => save($("xlsx"), "xlsx", "/api/roads/quantities", {
  place, option: options[current], today: current ? options[0] : null });
const future = () => ({ years: growth() > 1 ? Math.round(limit("years")) : 0, growth: limit("growth") });
$("flowdxf").onclick = () => save($("flowdxf"), "traffic.dxf", "/api/roads/movements", { place, option: options[current], counts: grown(), sample: isSample, video: watched?.video ?? null, ...future() });
$("figures").onclick = () => save($("figures"), "figures.xlsx", "/api/roads/workbook", {
  place, options, counts: grown(), job: stale ? null : job, video: watched?.video ?? null, sample: isSample, date: new Date().toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }), ...future() });
$("report").onclick = () => save($("report"), "pdf", "/api/roads/report", {
  place, options, counts: grown(), job, chosen: current, sample: isSample, years: growth() > 1 ? Math.round(limit("years")) : 0, growth: limit("growth"),
  date: new Date().toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) });

// ---- map ----

const scaleAt = (lat) => {
  const p = lat * Math.PI / 180;
  return { ky: 111132.954 - 559.822 * Math.cos(2 * p) + 1.175 * Math.cos(4 * p),
    kx: 111412.84 * Math.cos(p) - 93.5 * Math.cos(3 * p) + 0.118 * Math.cos(5 * p) };
};
const toScreen = (x, y) => [canvas.clientWidth / 2 + (x - view.x) * view.k, canvas.clientHeight / 2 - (y - view.y) * view.k];
const toWorld = (px, py) => [view.x + (px - canvas.clientWidth / 2) / view.k, view.y - (py - canvas.clientHeight / 2) / view.k];
const tiles = new Map();

function drawTiles() {
  const { kx, ky } = scaleAt(place.lat), p = place.lat * Math.PI / 180;
  const z = Math.max(12, Math.min(19, Math.round(Math.log2(156543.03 * Math.cos(p) * view.k))));
  const n = 2 ** z;
  const tx = (lon) => (lon + 180) / 360 * n;
  const ty = (lat) => { const r = lat * Math.PI / 180; return (1 - Math.asinh(Math.tan(r)) / Math.PI) / 2 * n; };
  const lonAt = (x) => x / n * 360 - 180, latAt = (y) => Math.atan(Math.sinh(Math.PI * (1 - 2 * y / n))) * 180 / Math.PI;
  const [w, s] = toWorld(0, canvas.clientHeight), [e, t] = toWorld(canvas.clientWidth, 0);
  const x0 = Math.floor(tx(place.lon + w / kx)), x1 = Math.floor(tx(place.lon + e / kx));
  const y0 = Math.floor(ty(place.lat + t / ky)), y1 = Math.floor(ty(place.lat + s / ky));
  if ((x1 - x0 + 1) * (y1 - y0 + 1) > 80) return;
  ctx.globalAlpha = 0.55;
  for (let x = x0; x <= x1; x++) for (let y = y0; y <= y1; y++) {
    const url = `https://tile.openstreetmap.org/${z}/${x}/${y}.png`;
    let img = tiles.get(url);
    if (!img) {
      img = new Image();
      img.onload = () => { if (!playing) paint(); };
      img.src = url;
      tiles.set(url, img);
      if (tiles.size > 300) tiles.delete(tiles.keys().next().value);
    }
    if (!img.complete || !img.naturalWidth) continue;
    const [a, b] = toScreen((lonAt(x) - place.lon) * kx, (latAt(y) - place.lat) * ky);
    const [c, d] = toScreen((lonAt(x + 1) - place.lon) * kx, (latAt(y + 1) - place.lat) * ky);
    ctx.drawImage(img, a, b, c - a + 0.5, d - b + 0.5);
  }
  ctx.globalAlpha = 1;
}

const trace = (points, close) => {
  points.forEach(([x, y], i) => { const [a, b] = toScreen(x, y); i ? ctx.lineTo(a, b) : ctx.moveTo(a, b); });
  if (close) ctx.closePath();
};
const area = (rings, fill, line) => {
  ctx.beginPath(); rings.forEach((r) => trace(r, true));
  if (fill) { ctx.fillStyle = fill; ctx.fill("evenodd"); }
  if (line) { ctx.strokeStyle = line; ctx.lineWidth = 1; ctx.stroke(); }
};

// Which turns have green at a moment of the signal cycle: "G", "y" or nothing.
function lights(time) {
  const s = results && !stale && results[current].signal;
  if (!s || !film) return null;
  let t = time % (s.greens.reduce((a, g) => a + g + 5, 0) + (s.walk ? s.walk + 2 : 0));
  for (let n = 0; n < s.greens.length; n++) {
    if (t < s.greens[n] + 5) return { group: s.groups[n], state: t < s.greens[n] ? "G" : t < s.greens[n] + 3 ? "y" : "r" };
    t -= s.greens[n] + 5;
  }
  return { group: [], state: "r" }; // everybody stands and people walk
}

function paint() {
  const dpr = window.devicePixelRatio || 1, w = canvas.clientWidth, h = canvas.clientHeight;
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  if (!place) return;
  if (showMap) drawTiles();
  area(place.buildings, "#d9d2c5b0", "#a89f8e");
  if (!shape) return;
  const hit = shape.conflicts.map((c) => c.outline);
  area(shape.footpaths, "#c9cdd2", "#8b929a");
  area(shape.road, "#5b626b", "#2b3138");
  area(shape.medians, "#7da56f", "#4f7544");
  if (hit.length) area(hit, "#d4261a66", "#d4261a");
  const line = (points, color, width, dash = []) => {
    ctx.beginPath(); trace(points); ctx.strokeStyle = color; ctx.lineWidth = Math.max(0.8, width * view.k); ctx.setLineDash(dash.map((d) => d * view.k)); ctx.stroke(); ctx.setLineDash([]);
  };
  shape.marks.lanes.forEach((l) => line(l, "#fff", 0.12, [3, 3]));
  shape.marks.zebra.forEach((z) => area([z], "#fff"));
  shape.marks.stops.forEach((l) => line(l, "#fff", 0.35));
  if (shape.island) {
    shape.ring.forEach((r) => { ctx.beginPath(); ctx.arc(...toScreen(0, 0), r * view.k, 0, 7); ctx.strokeStyle = "#fff"; ctx.lineWidth = Math.max(0.8, 0.12 * view.k); ctx.setLineDash([2 * view.k, 2 * view.k]); ctx.stroke(); ctx.setLineDash([]); });
    ctx.beginPath(); ctx.arc(...toScreen(0, 0), shape.island * view.k, 0, 7); ctx.fillStyle = "#7da56f"; ctx.fill(); ctx.strokeStyle = "#4f7544"; ctx.stroke();
  }
  const now = film && lights(film.start + clock);
  for (const a of shape.marks.arrows) arrow(a, now);
  if (film?.frames.length) vehicles();
  shape.labels.forEach((p, i) => {
    const [x, y] = toScreen(...p);
    ctx.beginPath(); ctx.arc(x, y, 12, 0, 7); ctx.fillStyle = "#1d2733"; ctx.fill();
    ctx.fillStyle = "#fff"; ctx.font = "600 14px system-ui"; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(letter(i), x, y + 1);
  });
}

function arrow(a, now) {
  const [x, y] = a.at, [ux, uy] = a.way, at = (f, s) => [x + ux * f - uy * s, y + uy * f + ux * s];
  ctx.lineWidth = Math.max(1, 0.18 * view.k); ctx.lineJoin = "round";
  const free = options[current].arms[a.arm].free_left;
  const stroke = (points, turn) => {
    ctx.strokeStyle = "#fff";
    if (now) {
      const on = now.group.some((m) => m.arm === a.arm && (turn ? m.turn === turn : a.turns.includes(m.turn)));
      ctx.strokeStyle = (turn === "left" && free) || (!turn && free && a.turns.length === 1 && a.turns[0] === "left") ? "#4ade80"
        : !on || now.state === "r" ? "#ff6b5e" : now.state === "y" ? "#ffd166" : "#4ade80";
    }
    ctx.beginPath(); trace(points); ctx.stroke();
  };
  stroke([at(-2, 0), at(0, 0)]);
  for (const t of a.turns) {
    if (t === "straight") { stroke([at(0, 0), at(2, 0)], t); stroke([at(1.3, 0.35), at(2, 0), at(1.3, -0.35)], t); continue; }
    const s = t === "left" ? 1 : -1;
    stroke([at(0, 0), at(0.6, 0), at(0.6, s * 1.1)], t); stroke([at(0.95, s * 0.55), at(0.6, s * 1.1), at(0.25, s * 0.55)], t);
  }
}

function vehicles() {
  const n = Math.min(Math.floor(clock), film.frames.length - 1), t = clock - n;
  const now = film.frames[n], next = film.frames[n + 1] || [], ahead = new Map();
  for (let i = 0; i < next.length; i += 5) ahead.set(next[i], i);
  for (let i = 0; i < now.length; i += 5) {
    let [, kind, x, y, angle] = now.slice(i, i + 5);
    const j = ahead.get(now[i]);
    if (j !== undefined) {
      x += (next[j + 2] - x) * t; y += (next[j + 3] - y) * t;
      angle += (((next[j + 4] - angle) % 360 + 540) % 360 - 180) * t;
    }
    const [long, wide] = film.sizes[kind], [px, py] = toScreen(x, y);
    ctx.save(); ctx.translate(px, py); ctx.rotate(angle * Math.PI / 180);
    ctx.fillStyle = COLORS[film.kinds[kind]]; ctx.strokeStyle = "#fff"; ctx.lineWidth = 0.6;
    const w = Math.max(wide * view.k, 1.6), l = Math.max(long * view.k, 3);
    ctx.beginPath(); ctx.rect(-w / 2, 0, w, l); ctx.fill(); if (view.k > 3) ctx.stroke();
    ctx.restore();
  }
}

function tick(time) {
  if (!playing || !film?.frames.length) return;
  clock += Math.min(0.1, Math.max(0, time - last) / 1000) * 3; last = time;
  if (clock >= film.frames.length - 1) clock = 0;
  paint(); beat = requestAnimationFrame(tick);
}
function startFilm() {
  if (!film) return;
  clock = 0; playing = !matchMedia("(prefers-reduced-motion: reduce)").matches; last = performance.now();
  showResults(); paint(); cancelAnimationFrame(beat); if (playing) beat = requestAnimationFrame(tick);
}
$("play").onclick = () => { playing = !playing; last = performance.now(); showResults(); cancelAnimationFrame(beat); if (playing) beat = requestAnimationFrame(tick); };

function fitView() {
  const size = Math.min(canvas.clientWidth, canvas.clientHeight);
  view = { x: 0, y: 0, k: Math.max(1, size / 190) };
  paint();
}
$("fit").onclick = fitView;
$("map").onclick = () => { showMap = !showMap; $("map").setAttribute("aria-pressed", showMap); paint(); };
function pick(on) {
  picking = on; $("pick").setAttribute("aria-pressed", on);
  $("hint").hidden = !on; $("hint").textContent = "Drag the map, then click the middle of a junction";
  canvas.style.cursor = on ? "crosshair" : "";
  if (on) { showMap = true; $("map").setAttribute("aria-pressed", true); paint(); }
}
$("pick").onclick = () => pick(!picking);

let drag = null;
canvas.onpointerdown = (e) => { drag = { x: e.offsetX, y: e.offsetY, moved: false }; canvas.setPointerCapture(e.pointerId); };
canvas.onpointermove = (e) => {
  if (!drag) return;
  const dx = e.offsetX - drag.x, dy = e.offsetY - drag.y;
  if (!drag.moved && Math.hypot(dx, dy) < 4) return;
  drag.moved = true; view.x -= dx / view.k; view.y += dy / view.k; drag.x = e.offsetX; drag.y = e.offsetY;
  if (!playing) paint();
};
canvas.onpointerup = (e) => {
  const click = drag && !drag.moved; drag = null;
  if (!click || !picking || !place) return;
  const [x, y] = toWorld(e.offsetX, e.offsetY), { kx, ky } = scaleAt(place.lat);
  pick(false);
  load(`/api/roads/junction?lat=${(place.lat + y / ky).toFixed(6)}&lon=${(place.lon + x / kx).toFixed(6)}`);
};
canvas.onpointercancel = () => { drag = null; };
function zoom(f, px = canvas.clientWidth / 2, py = canvas.clientHeight / 2) {
  const [x, y] = toWorld(px, py);
  view.k = Math.min(60, Math.max(0.4, view.k * f));
  const [a, b] = toWorld(px, py); view.x += x - a; view.y += y - b;
  if (!playing) paint();
}
canvas.addEventListener("wheel", (e) => { e.preventDefault(); zoom(Math.exp(-e.deltaY * 0.0015), e.offsetX, e.offsetY); }, { passive: false });
canvas.onkeydown = (e) => {
  const step = 60 / view.k, move = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, step], ArrowDown: [0, -step] }[e.key];
  if (move) { view.x += move[0]; view.y += move[1]; paint(); } else if (e.key === "+" || e.key === "=") zoom(1.25); else if (e.key === "-") zoom(0.8); else return;
  e.preventDefault();
};
new ResizeObserver(() => paint()).observe(canvas);

$("key").replaceChildren(...Object.keys(NAMES).map((k) => { const i = el("i"); i.style.background = COLORS[k]; return el("span", {}, i, NAMES[k]); }));
load("/api/roads/sample");
