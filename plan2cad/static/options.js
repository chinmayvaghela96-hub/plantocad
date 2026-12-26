"use strict";
// Other layouts for a flat, beside the plan. The server finds, draws and measures them; this page
// asks what matters, shows the figures side by side and hands one layout to the usual preview.
function Options({ ask, about, figures, effect, act, make, zoom, chosen, feet, autosave, get, state }) {
  const el = (id) => document.getElementById(id);
  let flats = null, got = null, at = null, turn = 0, timer = 0;
  const wish = () => (get().layouts ||= { flat: 0, keep: [], areas: {}, kinds: {}, goals: {}, front: null, fixed: false, wheel: false, seed: 1 });
  const note = (text, bad) => { el("optionsnote").textContent = text; el("optionsnote").className = bad ? "bad" : "note"; };
  const goals = [["area", "Room sizes as today or as wished"], ["light", "Daylight"], ["air", "Air from two sides"], ["privacy", "Bed rooms and toilets away from the living room"], ["circulation", "Short ways"], ["cost", "Little building work"]];
  const kinds = { bed: "Bed room", living: "Living or dining", work: "Study or other room", kitchen: "Kitchen", toilet: "Toilet or bath", store: "Store or pooja", passage: "Passage", shaft: "Shaft, not a room" };
  const sq = (v) => (feet() ? `${(v * 10.7639).toFixed(0)} sq ft` : `${v.toFixed(1)} sq m`);
  const len = (v) => (feet() ? `${(v / 0.3048).toFixed(1)} ft` : `${v.toFixed(1)} m`);
  const sent = () => JSON.stringify(wish());

  async function look() { // which flats there are, and what each room is taken for
    if (!get() || Studio.shown !== "options") return;
    const mine = ++turn, was = state();
    if (!flats) note("Looking for the flats on this plan...");
    try {
      const r = await ask("options/flats", { about: about(), asked: sent() });
      if (mine !== turn) return;
      flats = r.flats; at = was; if (wish().flat >= flats.length) wish().flat = 0;
      note(flats.length ? "" : "No flat was found. At least three rooms have to hang together by doors.");
    } catch (e) { if (mine === turn) { flats = null; note(e.message, true); } }
    list();
  }

  function rooms(f) {
    const w = wish(), put = () => { got = null; autosave(); show(); };
    return make("table", {}, make("thead", {}, make("tr", {}, ...["Room", "Used as", feet() ? "Wished, sq ft" : "Wished, sq m", "Stays"].map((t) => make("th", { textContent: t })))), make("tbody", {}, ...f.rooms.map((r) => {
      const k = feet() ? 10.7639 : 1, stays = w.keep.includes(r.name);
      const size = make("input", { type: "number", min: 0, step: "any", placeholder: (r.area * k).toFixed(feet() ? 0 : 1), value: w.areas[r.name] ? +(w.areas[r.name] * k).toFixed(2) : "", disabled: stays || r.kind === "passage", onchange: (e) => { const v = +e.target.value / k; if (v >= 0.5) w.areas[r.name] = v; else { delete w.areas[r.name]; e.target.value = ""; } put(); } });
      size.setAttribute("aria-label", `Wished area of ${r.words}`);
      const use = make("select", { onchange: (e) => { w.kinds[r.name] = e.target.value; got = null; autosave(); look(); } }, ...Object.entries(kinds).map(([v, t]) => new Option(t, v, false, v === r.kind)));
      use.setAttribute("aria-label", `Use of ${r.words}`);
      const keep = make("input", { type: "checkbox", checked: stays, onchange: (e) => { w.keep = w.keep.filter((n) => n !== r.name); if (e.target.checked) w.keep.push(r.name); put(); list(); } });
      keep.setAttribute("aria-label", `${r.words} stays as it is`);
      return make("tr", { className: r.guess ? "guess" : "" }, make("th", { scope: "row" }, act(r.words, () => zoom(r.at, 3), { className: "link", title: r.guess ? "Has no name on the drawing. Its use was guessed from its doors and size." : "Show it" })), make("td", {}, use), make("td", {}, size), make("td", {}, keep));
    })));
  }

  function list() {
    const box = el("optionswish"), w = wish(), f = flats?.[w.flat];
    el("optionsgo").disabled = el("optionsmore").disabled = !f;
    if (!f) { box.replaceChildren(); show(); return; }
    const guessed = f.rooms.filter((r) => r.guess).length;
    box.replaceChildren(
      ...(flats.length > 1 ? [make("label", {}, "Flat", make("select", { onchange: (e) => { w.flat = +e.target.value; got = null; autosave(); list(); } }, ...flats.map((q, n) => new Option(`${n + 1}: ${sq(q.area)}, ${q.rooms.length} rooms`, n, false, n === w.flat))))] : []),
      make("details", { open: guessed > 0 }, make("summary", { textContent: `Rooms (${f.rooms.length})` }), ...(guessed ? [make("p", { className: "note", textContent: `${guessed} ${guessed > 1 ? "rooms have" : "room has"} no name on the drawing. Check what ${guessed > 1 ? "they are" : "it is"} used as.` })] : []), rooms(f)),
      make("p", {}, f.door ? "Front door: " : "The front door was not found. ", f.door ? act("Show it", () => zoom(f.door, 2), { className: "link" }) : "", " ", act("Use the chosen door", () => { const d = chosen(); if (!d || d.kind !== "door") return note("Click the front door on the plan first, then press this again.", true); w.front = [(d.a[0] + d.b[0]) / 2, (d.a[1] + d.b[1]) / 2]; got = null; autosave(); look(); }, { className: "quiet" })),
      make("details", {}, make("summary", { textContent: "What matters to you" }), ...goals.map(([key, text]) => make("label", { className: "goal" }, text, make("select", { onchange: (e) => { w.goals[key] = +e.target.value; got = null; autosave(); show(); } }, ...[["Not at all", 0], ["Normal", 1], ["A lot", 3]].map(([t, v]) => new Option(t, v, false, v === (w.goals[key] ?? 1))))))),
      make("label", { className: "tick" }, make("input", { type: "checkbox", checked: w.fixed, onchange: (e) => { w.fixed = e.target.checked; got = null; autosave(); show(); } }), " Keep every window where it is"),
      make("label", { className: "tick" }, make("input", { type: "checkbox", checked: w.wheel, onchange: (e) => { w.wheel = e.target.checked; got = null; autosave(); show(); } }), " For a wheelchair: new passages 1.2 m, new doors 0.9 m, one toilet to turn in"));
    show();
  }

  async function find() {
    const mine = ++turn, was = state(), began = Date.now(), button = el("optionsgo");
    button.disabled = true; got = null; show();
    const tick = setInterval(() => { if (mine === turn) note(`Trying layouts, then drawing and measuring the best ones: ${Math.round((Date.now() - began) / 1000)} s, usually 10 to 20 s.`); }, 500);
    try {
      const r = await ask("options/find", { about: about(), site: JSON.stringify(figures()), asked: sent() });
      if (mine !== turn) return;
      got = r; at = was; note(r.options.length ? `${r.options.length} ${r.options.length > 1 ? "layouts" : "layout"} from ${r.tries.toLocaleString("en-IN")} tries.` : r.why, !r.options.length);
    } catch (e) { if (mine === turn) note(e.message, true); } finally { clearInterval(tick); button.disabled = !flats?.[wish().flat]; }
    show();
  }

  function picture(option, rooms) {
    const all = rooms.flatMap((r) => r.ring), xs = all.map((p) => p[0]), ys = all.map((p) => p[1]), x = Math.min(...xs), y = Math.min(...ys), w = Math.max(...xs) - x, h = Math.max(...ys) - y;
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"); svg.setAttribute("viewBox", `${-0.3} ${-0.3} ${w + 0.6} ${h + 0.6}`); svg.setAttribute("role", "img"); svg.setAttribute("aria-label", option);
    for (const r of rooms) {
      const p = document.createElementNS(svg.namespaceURI, "polygon"); p.setAttribute("points", r.ring.map(([a, b]) => `${a - x},${y + h - b}`).join(" ")); p.setAttribute("class", `use-${r.kind}`);
      const t = document.createElementNS(svg.namespaceURI, "title"); t.textContent = `${r.words}, ${sq(r.area)}`; p.append(t); svg.append(p);
      const s = document.createElementNS(svg.namespaceURI, "text"), near = Math.max(w, h) / 26; s.setAttribute("x", r.at[0] - x); s.setAttribute("y", y + h - r.at[1]); s.setAttribute("font-size", near); s.setAttribute("text-anchor", "middle"); s.textContent = r.words.slice(0, 14); if (r.area > near * near * 4) svg.append(s);
    }
    return svg;
  }

  const lines = [["Rooms, without passages", (f) => f.usable, sq, 1], ["Passages", (f) => f.passage, sq, -1], ["Rooms with enough window", (f) => f.lit, (v, f) => `${v} of ${f.need_light}`, 1],
    ["Darkest room: window to floor", (f) => f.light, (v) => (v ? `1 : ${(1 / v).toFixed(1)}` : "none"), 1], ["Rooms with windows on two sides", (f) => f.through, String, 1], ["Bed rooms and toilets open to the living room", (f) => f.open_beds, String, -1],
    ["Way from the front door, average", (f) => f.walk, (v) => (v ? len(v) : "not known"), -1], ["Narrowest door", (f) => f.door, (v) => (v ? `${Math.round(v * 1000)} mm` : "none"), 1], ["Narrowest passage", (f) => f.way, (v) => (v ? `${Math.round(v * 1000)} mm` : "none"), 1],
    ["Rooms where a wheelchair can turn", (f) => f.turn, String, 1], ["Rules not kept in these rooms", (f) => f.breaks.length, String, -1], ["Walls to take down", (f) => f.pulled, len, 0], ["Walls to build", (f) => f.built, len, 0], ["Toilet or kitchen moves by", (f) => f.pipes, len, 0]];

  function show() {
    const box = el("optionslist");
    el("optionscount").textContent = got?.options.length ? `(${got.options.length})` : "";
    if (!got?.options.length) { box.replaceChildren(); return; }
    const old = at !== state(), names = got.options.map((_, n) => `Layout ${"ABCDEFGH"[n]}`), every = [got.today, ...got.options];
    const cards = got.options.map((o, n) => make("li", {}, make("h4", { textContent: names[n] }), picture(names[n], o.rooms), ...o.notes.map((t) => make("p", { className: "note", textContent: t })),
      ...(o.figures.breaks.length ? [make("details", {}, make("summary", { textContent: `Rules not kept (${o.figures.breaks.length})` }), make("ul", {}, ...o.figures.breaks.map((t) => make("li", { textContent: t }))))] : []),
      act("Show it on the plan", () => effect(o.ops, { choose: false }, names[n]), { className: "primary", disabled: old, title: "You see every effect before it is made, and can undo it" })));
    const best = (v, way) => { const known = v.filter((x) => x !== null && x !== undefined); return way && new Set(known).size > 1 ? (way > 0 ? Math.max(...known) : Math.min(...known)) : null; };
    const table = make("table", {}, make("thead", {}, make("tr", {}, make("th"), make("th", { textContent: "Today" }), ...names.map((t) => make("th", { textContent: t.slice(-1) })))), make("tbody", {}, ...lines.map(([title, value, text, way]) => {
      const v = every.map((o) => value(o.figures)), top = best(v, way), shown = every.map((o, n) => text(v[n], o.figures));
      return make("tr", {}, make("th", { scope: "row", textContent: title }), ...every.map((o, n) => make("td", { className: top !== null && shown[n] === shown[v.indexOf(top)] && new Set(shown).size > 1 ? "best" : "", textContent: n === 0 && way === 0 ? "" : shown[n] })));
    })));
    box.replaceChildren(...(old ? [make("p", { className: "bad", textContent: "The plan has changed since. Find layouts again before you use one." })] : []), make("div", { className: "wide", tabIndex: 0 }, table), make("ol", {}, ...cards),
      make("p", { className: "note", textContent: `The best figure of each row is bold. Outer walls, stairs and shafts stay. Areas, parking and FSI of the building do not change by moving inner walls. ${got.rules ? "" : "No building rules are chosen under Your project: window sizes were compared with the Gujarat rules. "}What carries the building was not checked: an engineer has to.` }));
  }

  el("options").addEventListener("toggle", look);
  el("optionsgo").onclick = () => { wish().seed = 1; find(); };
  el("optionsmore").onclick = () => { wish().seed = (wish().seed || 1) + 1; find(); };
  return { changed() { clearTimeout(timer); show(); if (flats) timer = setTimeout(look, 700); }, enter() { flats = got = null; turn += 1; note(""); list(); look(); }, look() { if (!flats) look(); } };
}
