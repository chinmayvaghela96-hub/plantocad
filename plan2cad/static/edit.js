"use strict";
// Editing the plan: walls, doors and windows as things that can be taken hold of. The server checks
// every change; this page keeps the history, so nothing is lost when either of them stops.
const Edit = (() => {
  const NAMES = { wall: "Wall", door: "Door", window: "Window", block: "Solid part", way: "Open passage" };
  let on = false, tool = "select", token = "", version = 0, now = null; // now: the edited area of this page
  let chosen = null, room = null, drag = null, ghost = null, trial = null, trying = false, wanted = null;
  let start = null, over = null, rooms = [], doubts = [], pending = null, queue = Promise.resolve(), lookTimer = 0;
  let checked = null, checkTimer = 0; // what the check of the whole plan found, and whether it still holds
  let hover = null, pointer = null, digits = "", scrubbing = false; // what lies under the pointer, and a size typed while drawing
  let sending = false; // the copy for the server always holds the walls once there is a history
  let project = null, saveTimer = 0, typed = { wall: 0.1, door: 0.9, window: 1.2 };

  // ---- small helpers -----------------------------------------------------
  const make = (tag, more = {}, ...inside) => { const e = Object.assign(document.createElement(tag), more); e.append(...inside); return e; };
  const feet = () => $("units").value === "ft";
  function size(m) { // metres to the units of the page
    if (!feet()) return `${Math.round(m * 1000)}`;
    const total = Math.round((m / 0.0254) * 8) / 8, f = Math.floor(total / 12), i = Math.floor(total - f * 12), part = Math.round((total - f * 12 - i) * 8);
    const cut = part ? ` ${part % 4 === 0 ? "1/2" : part % 2 === 0 ? `${part / 2}/4` : `${part}/8`}` : "";
    return `${f}'-${i}${cut}"`;
  }
  const unit = () => (feet() ? "" : " mm");
  const area = (a) => (feet() ? `${(a * 10.7639).toFixed(1)} sq ft` : `${(a + 1e-6).toFixed(2)} m\u00b2`);
  function length(text) { // what was typed, in metres; a bare number is in millimetres
    const t = text.trim();
    if (/^\d+(\.\d+)?$/.test(t) && !feet()) return +t / 1000;
    const got = parseLength(/^\d+(\.\d+)?$/.test(t) ? `${t}'` : t);
    return got ? got / 1000 : null;
  }
  const add = (a, b, k = 1) => [a[0] + b[0] * k, a[1] + b[1] * k], dot = (a, b) => a[0] * b[0] + a[1] * b[1];
  const gap = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
  const way = (e) => { const l = gap(e.a, e.b) || 1; return [(e.b[0] - e.a[0]) / l, (e.b[1] - e.a[1]) / l]; };
  const normal = (e) => { const d = way(e); return [-d[1], d[0]]; };
  const middle = (e) => (e.kind === "block" ? centre(e.shape[0]) : [(e.a[0] + e.b[0]) / 2, (e.a[1] + e.b[1]) / 2]);
  const centre = (ring) => { const b = boundsOf(ring); return [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2]; };
  const drawn = (p) => [p[0] * now.model.per + now.model.origin[0], p[1] * now.model.per + now.model.origin[1]];
  const real = (p) => [(p[0] - now.model.origin[0]) / now.model.per, (p[1] - now.model.origin[1]) / now.model.per];
  const screen = (p) => toScreen(drawn(p)), under = (p) => real(toPlan(p));
  const pixel = () => 1 / (view.k * now.model.per); // metres on the plan in one point of the screen
  function within(p, rings) {
    let odd = false;
    for (const ring of rings) for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      const [x, y] = ring[i], [u, v] = ring[j];
      if (y > p[1] !== v > p[1] && p[0] < ((u - x) * (p[1] - y)) / (v - y) + x) odd = !odd;
    }
    return odd;
  }
  const byName = () => (now.index ||= new Map(now.model.elements.map((e) => [e.id, e])));
  const get = (id) => byName().get(id);

  // ---- what the rest of the page asks ------------------------------------
  const key = (n) => String(n);
  function edited(p) { return !!p?.edits && Object.values(p.edits).some((e) => e.at !== 0); }
  function payload(p, n) {
    const e = p.edits?.[key(n)];
    const cut = [...new Set(Object.values(p.edits || {}).flatMap((x) => trail(x, x.at).flatMap((s) => s.cut || [])))];
    return e && (e.at !== 0 || (sending && e === now && e.last)) ? { model: e.model, cut } : cut.length ? { cut } : {};
  }
  function touched() { token = ""; autosave(); }

  // ---- history: a tree, so taking something back never loses it ----------
  // Step 0 is the plan as read. Every other step knows the one before it.
  function trail(e, id) { const out = []; for (let s = e.steps[id]; s && s.id; s = e.steps[s.from]) out.unshift(s); return out; }
  const place = (d, items) => { // puts a difference into the lines of the page
    const gone = new Set(d.gone), set = new Map(d.set.map((i) => [i.id, i]));
    const left = items.filter((i) => !gone.has(i.id) && !set.has(i.id));
    return left.concat(d.set).sort((a, b) => a.id - b.id); // the order in which the plan was read
  };
  function shape(d) { // the same for the walls and openings
    const gone = new Set(d.gone), set = new Set(d.set.map((e) => e.id));
    now.model = { ...now.model, elements: now.model.elements.filter((e) => !gone.has(e.id) && !set.has(e.id)).concat(d.set), count: d.count };
    now.index = null;
  }
  function relines(d) {
    plan.items = place(d, plan.items);
    for (const id of d.gone) { byId.delete(id); boxes.delete(id); }
    for (const i of d.set) { byId.set(i.id, i); const points = outline(i); boxes.set(i.id, { points, box: boundsOf(points) }); }
  }
  function go(to) { // from the step of now to any other: back to where they part, then forward
    const here = trail(now, now.at).map((s) => s.id), there = trail(now, to).map((s) => s.id), moves = [];
    let n = 0; while (n < here.length && here[n] === there[n]) n++;
    for (const id of here.slice(n).reverse()) moves.push(now.steps[id].back);
    for (const id of there.slice(n)) moves.push(now.steps[id].on);
    for (const m of moves) { shape(m.model); relines(m.items); }
    now.at = to;
    if (to && now.steps[to]) for (const s of trail(now, to)) now.steps[s.from].next = s.id; // where redo goes
    // One step can be told to the server; for more it gets the whole plan again.
    if (scrubbing) { scrubbing.push(...moves); } else if (moves.length === 1 && token) {
      const sent = { version, step: JSON.stringify(moves[0]) };
      queue = queue.then(() => ask("restore", sent)).then((r) => { if (r) version = r.version; });
    } else if (moves.length) token = "";
    after();
  }
  function after() { // the page follows a change of the plan
    pending = null; trial = ghost = null; numbered = []; $("ask").hidden = true;
    if (chosen && !get(chosen)) chosen = null;
    room = hover = null; panel(); redraw(); askMarks(700); autosave(); remodel(); thread(); $("report").textContent = ""; $("check").hidden = true;
    clearTimeout(lookTimer); lookTimer = setTimeout(look, 250);
    letter.changed(); options.changed(); prints.changed();
    if (checked) { checked.old = true; audited(); clearTimeout(checkTimer); if (checked.follow) checkTimer = setTimeout(audit, 400); }
  }

  // ---- the server --------------------------------------------------------
  async function post(url, values) {
    const form = new FormData(); for (const [k, v] of Object.entries(values)) form.append(k, v);
    let res;
    try { res = await fetch(`/api/edit/${url}`, { method: "POST", body: form }); } catch { throw new Error("Could not reach the server. Your changes are kept on this computer. Start it again and go on."); }
    if (!res.ok) { const d = (await res.json().catch(() => ({}))).detail; throw Object.assign(new Error(typeof d === "string" ? d : "This change could not be made."), { status: res.status }); }
    return /json/.test(res.headers.get("content-type") || "") ? res.json() : res.blob();
  }
  async function begin() { // sends the plan and gets it back as walls, doors and windows
    let form; sending = true; try { form = drawing(); } finally { sending = false; }
    const got = await (await call("/api/edit/start", form)).json();
    token = got.token; version = got.version;
    return got;
  }
  // Every call that needs the copy on the server; when that copy is gone, the plan is sent again.
  async function ask(url, values) {
    for (let tries = 0; ; tries++) {
      try {
        if (!token) await begin();
        return await post(url, { ...values, token, version });
      } catch (e) {
        if (tries || ![409, 410].includes(e.status)) throw e;
        token = "";
        if (url === "restore") { await begin(); return { version }; } // the sent plan holds it already
      }
    }
  }
  async function look() {
    const mine = now;
    try {
      await queue; const r = await ask("look", {});
      if (mine !== now || !on) return;
      rooms = r.rooms; doubts = r.doubts; panel(); redraw(); thread();
    } catch (e) { say(e.message); }
  }

  // ---- the whole check ---------------------------------------------------
  async function audit() {
    const mine = now, go = $("auditgo"); go.disabled = true; $("auditnote").textContent = "Checking the plan...";
    try {
      await queue;
      const got = await ask("audit", { about: about(), ...rulesNow() });
      if (mine !== now || !on) return;
      checked = { ...got, step: now.at }; checked.old = got.version !== version; audited(); draw(); thread();
    } catch (e) { checked = null; audited(); $("auditnote").textContent = e.message; } finally { go.disabled = false; }
  }
  const LEVEL = { high: "Must be put right", medium: "Look at it", low: "Tidy up" };
  function audited() {
    const list = $("auditlist"), found = checked?.findings || [];
    list.replaceChildren(); $("auditcount").textContent = checked ? `(${found.length})` : ""; $("auditgo").textContent = checked ? "Check again" : "Check now";
    if (!checked) { $("auditnote").textContent = ""; return; }
    $("auditnote").textContent = checked.old ? "The plan has changed since this check." : (found.length ? "" : "Nothing wrong was found. Still look it over before you issue it. ") + (checked.skipped.length ? `Not checked: ${checked.skipped.join("; ")}.` : "");
    for (const f of found.slice(0, 300)) {
      const item = make("li", { className: f.level }, act(f.text, () => { if (!f.at) return; const m = Math.max(2.2, f.reach * 1.3), [x, y] = f.at; chosen = room = null; focus = [drawn(f.at)]; zoomTo([...drawn([x - m, y - m]), ...drawn([x + m, y + m])]); panel(); }), make("small", { textContent: `${LEVEL[f.level]}. ${f.why ? `${f.why}.` : ""}` }));
      if (f.fix) item.append(make("small", { textContent: `${f.fix}.` }));
      if (f.spots) {  // one place after the other
        let n = -1; const go = act("Show the first", () => { n = (n + 1) % f.spots.length; const [x, y] = f.spots[n]; chosen = room = null; focus = [drawn([x, y])]; zoomTo([...drawn([x - 2.5, y - 2.5]), ...drawn([x + 2.5, y + 2.5])]); panel(); go.textContent = f.spots.length > 1 ? `Next (${n + 1} of ${f.spots.length})` : "Show it again"; });
        item.append(go);
      }
      if (f.ops.length) item.append(act("Fix it", () => { checked.follow = true; change(f.ops, { text: `Fixed: ${f.text}`.slice(0, 90), choose: false }); }, { disabled: checked.old, title: checked.old ? "Check again first" : "You can undo it" }));
      list.append(item);
    }
  }

  // ---- figures of the project, and what a change does to them -------------
  const FIGURES = [["place", "Building rules", "place"], ["zone", "Zone", "zone"], ["use", "Building", [["house", "House"], ["flats", "Flats"], ["shops", "Shops and offices"]]],
    ["road", "Road width, m"], ["plot", "Plot area, sq m"], ["floors", "Floors like this one"], ["others", "Counted area of the other floors, sq m"], ["tall", "Floor to floor, m"]];
  const RATES = [["walls", "Brick or block work, cu m"], ["plaster_in", "Inside plaster, sq m"], ["plaster_out", "Outside plaster, sq m"], ["paint_in", "Inside paint, sq m"], ["paint_out", "Outside paint, sq m"], ["floor", "Flooring, sq m"], ["skirting", "Skirting, m"], ["doors", "One door"], ["windows", "One window"]];
  const START = { road: 9, floors: 1, tall: 3, use: "house" };
  let books = null;
  const figures = () => (plan.figures ||= {});
  const about = () => JSON.stringify({ units: plan.units, type: plan.type, proven: !!plan.scale.proven, box: plan.areas[$("area").value]?.box || null });
  function rulesNow() { const f = { ...START, ...figures() }; return { place: f.place || "", use: f.use, tall: f.tall }; }
  async function project_() {
    if (!books) try { books = await (await fetch("/api/rules/choices")).json(); } catch { books = null; }
    const f = figures(), put = (home, name, v) => { if (v === "") delete home[name]; else home[name] = v; if (checked) { checked.old = true; audited(); } letter.changed(); autosave(); };
    $("figurelist").replaceChildren(...FIGURES.map(([name, label, kind]) => {
      const list = kind === "place" ? [["", "Leave out"], ...(books?.place || [])] : kind === "zone" ? books?.zone?.[f.place] || [] : kind;
      if (kind === "zone" && !list.length) return "";
      const input = list ? make("select", {}, ...list.map(([v, t]) => new Option(t, v, false, v === (f[name] ?? START[name] ?? "")))) : make("input", { type: "number", min: 0, step: "any", value: f[name] ?? START[name] ?? "" });
      if (kind === "zone" && !list.some(([v]) => v === f.zone)) f.zone = list[0][0];
      input.onchange = () => { if (!input.checkValidity()) return input.reportValidity(); put(f, name, input.value); if (name === "place") { delete f.zone; project_(); } };
      return make("label", {}, label, input);
    }));
    f.rates ||= {};
    $("ratelist").lastElementChild.replaceChildren(...RATES.map(([name, label]) => { const input = make("input", { type: "number", min: 0, step: "any", value: f.rates[name] ?? "" }); input.onchange = () => input.checkValidity() && put(f.rates, name, input.value); return make("label", {}, label, input); }));
  }
  const NUMBER = { move: "by", thick: "thick", slide: "by", width: "width", room: "size" }; // changes whose size can be typed again
  async function effect(steps, options, text) {
    const box = $("ask"), n = steps.length === 1 && NUMBER[steps[0].op]; flat();
    box.hidden = false; box.className = "effect"; box.replaceChildren(make("p", { textContent: "Working out the effect..." })); 
    let got; try { got = await ask("impact", { change: JSON.stringify(steps), about: about(), site: JSON.stringify({ ...figures(), cost: Cost.asked() }) }); } catch (e) { box.hidden = true; ghost = trial = null; draw(); return say(e.message); }
    if (!on) return;
    ghost = null;
    if (got.refused) { trial = null; draw(); return refuse(got.refused); }
    trial = got.step; draw();
    const close = () => { box.hidden = true; trial = null; draw(); }, same = (r) => r.was === r.now;
    const rows = [], row = (what, was, next, more = "") => rows.push(make("tr", {}, make("th", { scope: "row", textContent: what }), make("td", { textContent: was }), make("td", { textContent: next }), make("td", { className: "note", textContent: more })));
    const show_ = (v, u) => (v === null || v === undefined ? "" : u === "sq m" && feet() ? `${(v * 10.7639).toFixed(1)} sq ft` : `${v.toLocaleString("en-IN", { maximumFractionDigits: 3 })}${u === "%" ? "%" : u ? ` ${u}` : ""}`);
    for (const r of got.rooms) row(r.name, r.was ? area(r.was.area) : "none", r.now ? area(r.now.area) : "gone", r.was && r.now ? [r.was.wide !== r.now.wide || r.was.deep !== r.now.deep ? `${size(r.now.wide)} x ${size(r.now.deep)}${unit()}` : "", r.was.glass !== r.now.glass ? `windows ${size(r.now.glass)}${unit()} wide` : "", r.was.doors !== r.now.doors ? `${r.now.doors} doors` : ""].filter(Boolean).join(", ") : "");
    for (const r of got.areas) if (!same(r)) row(r.what, show_(r.was, r.unit), show_(r.now, r.unit));
    for (const r of got.site) row(r.what, show_(r.was, r.unit), show_(r.now, r.unit), [r.limit !== null ? `limit ${show_(r.limit, r.unit)}${r.most && r.most !== r.limit ? `, up to ${show_(r.most, r.unit)} when paid for` : ""}` : "", r.clause].filter(Boolean).join(", "));
    for (const r of got.openings) row(r.what, r.was, r.now);
    for (const r of got.amounts) row(r.what, show_(r.was, r.unit), show_(r.now, r.unit));
    if (got.cost.book) { if (Math.abs(got.cost.by) >= 1) row("Cost", "", `${rupees(got.cost.by)} with GST`, `${got.cost.floors > 1 ? `${rupees(got.cost.all)} on ${got.cost.floors} floors. ` : ""}${got.cost.rows.map((r) => `${r.what} ${rupees(r.by)}`).join(", ")}. Rates: ${got.cost.book}`); } else if (got.cost.by !== null) row("Cost by your rates", "", `${got.cost.by > 0 ? "+" : ""}${got.cost.by.toLocaleString("en-IN", { maximumFractionDigits: 0 })}`, got.cost.without.length ? `without ${got.cost.without.join(", ").toLowerCase()}` : "");
    const part = (title, list) => (list.length ? [make("h4", { textContent: title }), make("ul", {}, ...list)] : []);
    const issue = (f) => make("li", { className: f.level === "high" ? "stop" : "" }, act(f.text, () => f.at && show({ at: f.at })));
    const buttons = make("div", { className: "row" }, act("Make the change", () => { box.hidden = true; trial = null; change(steps, { ...options, force: true, sure: true, text }); }, { className: got.ok ? "primary" : "" }), act("Leave it", close, { className: got.ok ? "" : "primary" }));
    const again = n ? sized("Try another size", Math.abs(steps[0][n]), (v) => effect([{ ...steps[0], [n]: n === "by" ? v * (Math.sign(steps[0][n]) || 1) : v }], options)) : "";
    const made = got.drawings.filter((d) => d.by === "made"), check = got.drawings.filter((d) => d.by === "check"), told = (d) => make("li", { textContent: `${d.name}: ${d.why}.` });
    box.replaceChildren(make("p", { textContent: `${text || words(steps)}: the effect` }), peel(), ...(options.said ? [make("ul", {}, ...options.said.map((t) => make("li", { textContent: t })))] : []), ...part("This would be a mistake", got.problems.filter((p) => p.level === "stop").map((p) => make("li", { className: "stop" }, act(p.text, () => show(p))))),
      rows.length ? make("table", {}, make("thead", {}, make("tr", {}, ...["", "Now", "After", ""].map((t) => make("th", { textContent: t })))), make("tbody", {}, ...rows)) : make("p", { className: "note", textContent: "No area, size or amount changes." }),
      ...part("New things to put right", got.new.map(issue)), ...part("Put right by it", got.solved.map((f) => make("li", { textContent: f.text }))), ...part("Have to be looked at again by somebody", check.map(told)),
      make("details", {}, make("summary", { textContent: `Drawings made anew (${made.length})` }), make("ul", {}, ...made.map(told))),
      ...(got.missing.length ? [make("p", { className: "note", textContent: `Not worked out. ${got.missing.join(". ")}.` })] : []), again, buttons);
    
  }

  // ---- typed changes ------------------------------------------------------
  let numbered = []; // the numbered answers to a question, on the plan
  let told = [], toldAt = 0; // what was typed before, for the arrow keys
  async function say_(text, answers = [], because = "") { // because: the objection it answers
    const label = because ? `${because}: ${text}` : text;
    const box = $("ask"); flat();
    box.hidden = false; box.className = "effect"; box.replaceChildren(make("p", { textContent: "Reading it..." })); 
    let got; try { await queue; got = await ask("say", { text, answers: JSON.stringify(answers), chosen: JSON.stringify(chosen ? [chosen] : []), feet: feet() }); } catch (e) { box.hidden = true; return say(e.message); }
    if (!on) return;
    say(""); focus = null; ghost = null; numbered = []; trial = got.step || null;
    const done = () => { $("saytext").value = ""; }, close = () => { box.hidden = true; trial = focus = null; numbered = []; draw(); $("saytext").focus({ preventScroll: true }); };
    const list = got.said.length ? make("ul", {}, ...got.said.map((t) => make("li", { textContent: t }))) : "";
    if (got.call) {
      let n = 0; while (n < got.times && (got.call === "undo" ? now.at !== 0 : now.steps[now.at].next)) { got.call === "undo" ? undo() : redo(); n++; }
      done(); if (n < got.times) refuse(n ? `Only ${n} could be taken.` : `There is nothing to ${got.call}.`);
      return;
    }
    if (got.refused || got.ask) {
      trial = null; const before = got.said.length ? [make("p", { className: "note", textContent: "Understood so far. Nothing is changed yet:" }), list] : [];
      const choices = got.ask?.choices || [];
      box.className = got.refused ? "stop" : "warn";
      box.replaceChildren(...before, make("p", { textContent: got.refused || got.ask.text }),
        choices.length ? make("ul", { className: "choices" }, ...choices.map((c, n) => { const at = () => { numbered.forEach((m, k) => { m.on = k === n; }); draw(); }; return make("li", {}, make("button", { textContent: `${n + 1}. ${c.text}`, onmouseenter: at, onfocus: at, onclick: () => say_(text, [...answers, n], because) })); })) : make("p", { className: "note", textContent: "Change your sentence and press Enter." }),
        make("div", { className: "row" }, act("Leave it", close)));
      if (choices.length) { const all = choices.map((c) => c.at), m = 0.6; numbered = all.map((at) => ({ at })); reveal([...drawn([Math.min(...all.map((p) => p[0])) - m, Math.min(...all.map((p) => p[1])) - m]), ...drawn([Math.max(...all.map((p) => p[0])) + m, Math.max(...all.map((p) => p[1])) + m])]); }
      box.scrollIntoView({ block: "nearest" });
      return draw();
    }
    if (!got.steps.length) { box.className = "warn"; box.replaceChildren(list, make("p", { textContent: "Nothing has to be changed for this." }), make("div", { className: "row" }, act("OK", () => { done(); close(); }))); return draw(); }
    const stops = (got.problems || []).filter((p) => p.level === "stop"), warns = (got.problems || []).filter((p) => p.level !== "stop");
    const go_ = (force) => { box.hidden = true; trial = null; done(); change(got.steps, { sure: true, force, choose: false, text: label }); };
    const doubts = got.doubts || [];
    if ($("effects").checked && !stops.length && !doubts.length) { done(); return effect(got.steps, { choose: false, said: got.said }, label); }
    const rows = (got.rooms || []).filter((r) => r.names[0]).map((r) => { const old = rooms.find((q) => q.names[0] === r.names[0] && within(q.at, [r.ring, ...r.holes])); return old && Math.abs(old.area - r.area) > 0.004 ? make("li", { textContent: `${r.names[0]}: ${area(old.area)}, then ${area(r.area)}` }) : ""; }).filter(Boolean);
    box.className = stops.length ? "stop" : doubts.length ? "warn" : "effect";
    box.replaceChildren(make("p", { textContent: stops.length ? "This would make a mistake:" : doubts.length ? "Is this what you mean?" : "This will be changed:" }), peel(), ...(stops.length ? [spotted(stops)] : []), list, ...(doubts.length ? [make("h4", { textContent: "Not certain" }), make("ul", {}, ...doubts.map((t) => make("li", { textContent: t })))] : []), ...(rows.length ? [make("h4", { textContent: "Rooms" }), make("ul", {}, ...rows)] : []), ...(warns.length ? [make("h4", { textContent: "Please check" }), spotted(warns)] : []),
      make("div", { className: "row" }, act(stops.length ? "Change it anyway" : doubts.length ? "Yes, change it" : "Make the change", () => go_(!!stops.length), { className: stops.length || doubts.length ? "" : "primary" }), act("Show the full effect", () => effect(got.steps, { choose: false, said: got.said }, text)), act("Leave it", close, { className: stops.length || doubts.length ? "primary" : "" })));
    price(got.steps, box);
    if (trial) { const seen = [...trial.set, ...trial.gone.map(get).filter(Boolean)].filter((e) => e.kind !== "way"); if (seen.length) { const b = boundsOf(seen.flatMap((e) => e.shape[0])), m = 0.3; focus = null; reveal([...drawn([b[0] - m, b[1] - m]), ...drawn([b[2] + m, b[3] + m])]); } }
    draw(); box.scrollIntoView({ block: "nearest" });
    if (matchMedia("(pointer: fine)").matches) box.querySelector(".primary")?.focus({ preventScroll: true });
  }
  async function price(steps, box) { // what it costs comes a moment later, the question does not wait for it
    const line = make("p", { className: "note price", textContent: "" }); box.lastElementChild.before(line);
    if (Object.keys(figures().rates || {}).length) return; // then only the full effect knows
    try { if (!token) return line.remove(); const c = await post("price", { token, version, change: JSON.stringify(steps), site: JSON.stringify({ ...figures(), cost: Cost.asked() }) }); line.textContent = Math.abs(c.by) < 1 ? "It costs the same." : `${rupees(c.by)} with GST${c.floors > 1 ? `, ${rupees(c.all)} on ${c.floors} floors` : ""}, by the rate book.`; } catch { line.remove(); }
  }
  const rupees = (v) => `${v > 0 ? "+" : v < 0 ? "\u2212" : ""}\u20b9${Math.abs(Math.round(v)).toLocaleString("en-IN")}`;
  function examples() { // sentences that hold for this very plan
    const names = [...new Set([...rooms].sort((a, b) => b.area - a.area).map((r) => r.names[0]).filter((t) => t && /^[^\d]{3,}/.test(t)))].map((t) => t.replace(/[(\d].*$/, "").trim().toLowerCase()).filter((t, i, a) => t && a.indexOf(t) === i);
    const [a, b = a] = names; if (!a) return ["delete this wall", "make this wall 200 thick", "undo"];
    return [`make the ${a} 300 wider`, `move the top wall of the ${a} up by 200`, `add a window 1200 wide in the ${b}, 600 from the left`, `split the ${a} with a vertical wall 2 m from the left and put a door in it`, `rename ${b} to Study`, `lock all outer walls`, "undo"];
  }
  $("say").onsubmit = async (e) => { e.preventDefault(); const text = $("saytext").value.trim(); if (!text) return $("saytext").focus(); if (!plan) return ask4(); if (!await enter()) return; if (told.at(-1) !== text) told.push(text); toldAt = told.length; say_(text); };
  $("saytext").onkeydown = (e) => {
    if (e.key === "Escape") { $("ask").hidden = true; trial = focus = null; numbered = []; draw(); e.target.blur(); canvas.focus({ preventScroll: true }); }
    const step = { ArrowUp: -1, ArrowDown: 1 }[e.key]; if (!step || !told.length) return;
    e.preventDefault(); toldAt = Math.max(0, Math.min(told.length, toldAt + step)); e.target.value = told[toldAt] || "";
  };

  // ---- the timeline: every step as a small picture, and the needle that runs through them ------------
  const pictures = new Map(); let threadTimer = 0;
  const thread = () => { clearTimeout(threadTimer); threadTimer = setTimeout(Studio.thread, 60); };
  const line_ = () => { const out = [0, ...trail(now, now.at).map((s) => s.id)]; for (let s = now.steps[now.at].next; s; s = now.steps[s]?.next) out.push(s); return out; }; // back and forward from here
  function before(id) { // the walls as they were at another step, without going there
    let list = now.model.elements; const apply = (d) => { const gone = new Set([...d.gone, ...d.set.map((e) => e.id)]); list = list.filter((e) => !gone.has(e.id)).concat(d.set); };
    const here = trail(now, now.at).map((s) => s.id), there = trail(now, id).map((s) => s.id); let n = 0; while (n < here.length && here[n] === there[n]) n++;
    for (const k of here.slice(n).reverse()) apply(now.steps[k].back.model); for (const k of there.slice(n)) apply(now.steps[k].on.model);
    return list;
  }
  function small(id) {
    const name = `${key(+$("area").value || 0)}/${plan.page}/${id}`; if (pictures.has(name)) return pictures.get(name);
    const c = make("canvas", { width: 224, height: 96 }), pen = c.getContext("2d"), list = before(id).filter((e) => e.kind !== "way"); if (!list.length) return c;
    const b = boundsOf(list.flatMap((e) => e.shape[0])), k = Math.min(204 / (b[2] - b[0] || 1), 84 / (b[3] - b[1] || 1)), put = ([x, y]) => [112 + (x - (b[0] + b[2]) / 2) * k, 48 - (y - (b[1] + b[3]) / 2) * k];
    const paths = (shapes, fill) => { pen.fillStyle = fill; pen.beginPath(); for (const s of shapes) for (const r of s) { r.forEach((p, i) => pen[i ? "lineTo" : "moveTo"](...put(p))); pen.closePath(); } pen.fill(); };
    pen.fillStyle = "#37342f"; pen.fillRect(0, 0, 224, 96); if (id === now.at) paths(rooms.map((r) => [r.ring]), "#c9a77d"); paths(list.filter((e) => e.kind === "door" || e.kind === "window").map((e) => e.shape), "#d9b48e"); paths(list.filter((e) => e.kind === "wall" || e.kind === "block").map((e) => e.shape), "#fff4dc");
    pictures.set(name, c); return c;
  }
  function steps_() { // for the thread below: every step, the names of versions, and how to go there
    if (!on) return null; const all = line_();
    return { at: all.indexOf(now.at), list: all.map((id) => ({ id, text: now.versions[id] ? `${now.versions[id]}: ${now.steps[id].text}` : now.steps[id].text, named: !!now.versions[id], pic: () => { const c = make("canvas", { width: 224, height: 96 }); c.getContext("2d").drawImage(small(id), 0, 0); return c; } })),
      go: (id) => { if (id !== now.at) go(id); },
      scrub: (yes) => { // the server follows once, when the hand lets go
        if (yes) { scrubbing = []; return; } if (!scrubbing) return; const moves = scrubbing; scrubbing = false;
        if (moves.length > 8) token = ""; else if (token) for (const m of moves) { queue = queue.then(() => ask("restore", { version, step: JSON.stringify(m) })).then((r) => { if (r) version = r.version; }); } after();
      } };
  }

  // ---- in and out --------------------------------------------------------
  let entering = null;
  const enter = () => (on ? Promise.resolve(true) : entering ||= begun().finally(() => { entering = null; }));
  async function begun() {
    if (!plan) { ask4(); return false; } if (!mm) { Studio.show("size"); say("Set the size first."); return false; }
    const n = key(+$("area").value || 0), mine = plan;
    hint("Finding the walls, doors and windows\u2026"); say("");
    try {
      const known = plan.edits?.[n], had = known && known.last;
      token = ""; now = known || null;
      const got = await begin();
      if (plan !== mine) return false; // another page was opened meanwhile
      plan.edits ||= {};
      now = known || (plan.edits[n] = { model: got.model, steps: { 0: { id: 0, text: "Plan as read" } }, at: 0, last: 0, versions: {} });
      if (!had) now.model = got.model;
      now.index = null; rooms = got.rooms; doubts = got.doubts;
    } catch (e) { say(e.message); return false; } finally { hint(""); }
    checked = null; audited(); project_(); letter.enter(); options.enter(); prints.enter();
    Cost.fresh(); stop(); on = true; tool = "select"; chosen = room = hover = null; selected.clear(); focus = null;
    document.body.classList.add("editing"); $("box").hidden = true;
    pick("select"); panel(); redraw(); thread(); return true;
  }
  function leave() {
    if (!on) return;
    cancel(); on = false; chosen = room = hover = null; start = null; trial = ghost = null; numbered = []; pending = null; $("ask").hidden = true;
    document.body.classList.remove("editing"); $("box").hidden = false; $("editundo").disabled = $("editredo").disabled = true; canvas.style.cursor = ""; hint(""); redraw(); thread();
  }
  function fresh() { leave(); token = ""; now = null; project = null; made3d = null; if (solid) solid.made = null; stay = null; pictures.clear(); $("saveproject").hidden = true; }

  // ---- changes -----------------------------------------------------------
  const words = (steps) => {
    const s = steps[0], e = s.id && get(s.id), name = e ? NAMES[e.kind].toLowerCase() : "";
    const told = { move: () => `Moved a wall ${size(Math.abs(s.by))}${unit()}`, thick: () => `Wall ${size(s.thick)}${unit()} thick`, end: () => "Changed the end of a wall", slide: () => `Moved a ${name}`,
      width: () => `${NAMES[e?.kind] || "Opening"} ${size(s.width)}${unit()} wide`, kind: () => `Made it a ${s.kind}`, add_wall: () => "Added a wall", add_opening: () => `Added a ${s.kind}`, delete: () => `Deleted a ${name}`,
      cut: () => "Took a piece out of a wall", shift: () => "Moved a solid part", swing: () => "Turned a door", lock: () => (s.on ? `Locked a ${name}` : `Unlocked a ${name}`), confirm: () => `Confirmed a ${name}`, room: () => `Room made ${size(s.size)}${unit()}`,
      write: () => `Wrote \u201c${s.text}\u201d`, erase: () => "Erased a line or a word", carry: () => "Moved a line or a word", join: () => "Closed a corner", stretch: () => "Made a wall longer", size: () => "Added a size", label: () => `Wrote \u201c${s.text}\u201d` }[s.op];
    return (told ? told() : "Changed the plan") + (steps.length > 1 ? ` and ${steps.length - 1} more` : "");
  };
  function change(steps, options = {}) { // one step after the other, however fast they come
    const text = options.text || words(steps);
    if ($("effects").checked && !options.sure && !steps.some((s) => s.op === "lock" || s.op === "confirm")) return effect(steps, options, text);
    queue = queue.then(async () => {
      if (!on) return;
      let got;
      try { got = await ask("apply", { change: JSON.stringify(steps), force: !!options.force }); } catch (e) { ghost = trial = null; draw(); return say(e.message); }
      say("");
      if (!got.ok) {
        ghost = trial = null; draw();
        return got.refused ? refuse(got.refused) : question(steps, got, text);
      }
      version = got.version;
      const id = ++now.last, from = now.at;
      now.steps[id] = { id, from, text, when: Date.now(), cut: got.drawn.cut, on: { model: got.step, items: { set: got.drawn.set, gone: got.drawn.gone } }, back: got.undo };
      now.steps[from].next = id; now.at = id;
      shape(got.step); relines({ set: got.drawn.set, gone: got.drawn.gone });
      const added = got.step.set.filter((e) => e.state === "added" && e.kind !== "way");
      after();
      if (options.choose !== false && added.length === 1 && steps.at(-1).op.startsWith("add")) { chosen = added[0].id; panel(); draw(); }
      const notes = [...got.problems.filter((p) => p.level !== "stop"), ...got.drawn.notes];
      if (notes.length) tell(notes);
      return got;
    }).catch((e) => say(e.message));
    return queue;
  }
  let share = 0.5; // how much of the proposal lies on the plan: 0 is the plan of now, 1 the plan after it
  function peel() {
    share = 0.62; if (!trial) return "";
    const slide = make("input", { type: "range", min: 0, max: 1, step: 0.01, value: share, ariaLabel: "From the plan of now to the plan after the change" }); slide.oninput = () => { share = +slide.value; draw(); };
    return make("label", { className: "peel" }, "Now", slide, "After");
  }
  function refuse(text) { const box = $("ask"); box.hidden = false; box.className = "stop"; box.replaceChildren(make("p", { textContent: text }), make("div", { className: "row" }, make("button", { textContent: "OK", onclick: () => { box.hidden = true; } }))); }
  function spotted(problems) { // many of the same kind take one line, and the rest opens on a click
    const one = (p) => make("li", { className: p.level }, make("button", { textContent: p.text, onclick: () => show(p) })), kinds = new Map();
    for (const p of problems) { const k = p.level + p.text.replace(/[\d.,x ]+/g, " "); kinds.set(k, [...(kinds.get(k) || []), p]); }
    return make("ul", {}, ...[...kinds.values()].flatMap((ps) => ps.length < 4 ? ps.map(one) : [one(ps[0]), make("li", { className: ps[0].level }, make("details", { className: "more" }, make("summary", { textContent: `${ps.length - 1} more like this` }), make("ul", {}, ...ps.slice(1).map(one))))]));
  }
  function tell(notes) { const box = $("ask"); box.hidden = false; box.className = "warn"; box.replaceChildren(make("p", { textContent: "Done. Please check:" }), spotted(notes), make("div", { className: "row" }, make("button", { textContent: "OK", onclick: () => { box.hidden = true; focus = null; draw(); } }))); }
  function question(steps, got, text) {
    const box = $("ask"); box.hidden = false; box.className = "stop"; trial = got.step;
    box.replaceChildren(make("p", { textContent: "This change would make a mistake:" }), peel(), spotted(got.problems.filter((p) => p.level === "stop")), make("div", { className: "row" },
      make("button", { className: "primary", textContent: "Do not change", onclick: () => { box.hidden = true; trial = null; draw(); } }),
      make("button", { textContent: "Change it anyway", onclick: () => { box.hidden = true; change(steps, { force: true, text }); } })));
    draw(); 
  }
  function show(p) {
    const m = 2.2, [x, y] = p.at; focus = [drawn(p.at)];
    chosen = p.ids?.find((i) => get(i)) || null; room = null;
    zoomTo([...drawn([x - m, y - m]), ...drawn([x + m, y + m])]); panel();
  }
  // While the mouse moves only the newest place is asked for.
  function attempt(steps) {
    wanted = steps;
    if (trying) return;
    trying = true;
    queue = queue.then(async () => {
      while (wanted && on) {
        const s = wanted; wanted = null;
        try { const got = await ask("try", { change: JSON.stringify(s) }); if (drag || ghost) { trial = got.step; ghost && (ghost.problem = got.refused || got.problems.find((p) => p.level === "stop")?.text || ""); ghost && (ghost.rooms = got.rooms || []); draw(); } } catch (e) { say(e.message); }
      }
    }).finally(() => { trying = false; });
  }

  // ---- pointing ----------------------------------------------------------
  function hit(p, reach = 7) {
    const q = under(p), r = reach * pixel(), found = [];
    for (const e of now.model.elements) {
      if (e.kind === "way") continue;
      const inside = within(q, e.shape);
      let d = inside ? 0 : Infinity;
      if (!inside) for (const ring of e.shape) for (let i = 1; i < ring.length; i++) d = Math.min(d, segmentDistance(q, ring[i - 1], ring[i]));
      if (d <= r) found.push([(e.kind === "door" || e.kind === "window" ? 0 : e.kind === "wall" ? 1 : 2) + d, e]);
    }
    return found.sort((a, b) => a[0] - b[0])[0]?.[1] || null;
  }
  const handles = (e) => (e.locked || e.kind === "block" || e.kind === "way" ? [] : [["a", e.a], ["b", e.b]]);
  // Faces of other walls that run the same way: a wall that is dragged stops at them.
  function lined(e, off) {
    const n = normal(e), base = dot(n, e.a), half = e.thick / 2; let best = null, d = 9 * pixel();
    for (const o of now.model.elements) {
      if (o.kind !== "wall" || o.id === e.id || Math.abs(dot(way(o), n)) > 0.002) continue;
      const c = dot(n, o.a);
      for (const f of [c - o.thick / 2, c + o.thick / 2]) for (const s of [-half, half]) { const x = Math.abs(base + off + s - f); if (x < d) { d = x; best = f - s - base; } }
    }
    return best;
  }
  const grid = () => (feet() ? 0.0127 : 0.01);
  const round = (v) => Math.round(v / grid()) * grid();
  function down(e) {
    if (e.button || tool !== "select" || e.shiftKey) return false;
    const p = at(e), sel = chosen && get(chosen);
    if (sel) for (const [name, q] of handles(sel)) if (gap(screen(q), p) < (e.pointerType === "touch" ? 20 : 10)) return grab(e, { e: sel, end: name, from: under(p) });
    const found = hit(p, e.pointerType === "touch" ? 14 : 6);
    if (!found || found.id !== chosen || found.locked) return false; // the first click selects, the next one drags
    return grab(e, { e: found, from: under(p) });
  }
  function grab(e, what) {
    drag = { ...what, id: e.pointerId, p: at(e), moved: false }; canvas.setPointerCapture(e.pointerId);
    canvas.addEventListener("pointermove", pull); canvas.addEventListener("pointerup", drop); return true;
  }
  // Digits typed while something is dragged or drawn are its exact size; the hand gives the direction.
  const typedSize = () => (digits ? length(digits) : null);
  function planned(q) { // what the drag means as a change
    const { e, end, from } = drag, d = way(e), n = normal(e), by = add(q, from, -1), exact = typedSize();
    if (exact !== null && e.kind !== "block") {
      if (e.kind === "wall" && !end) { const off = exact * (Math.sign(dot(by, n)) || 1); return { steps: [{ op: "move", id: e.id, by: off }], off: add([0, 0], n, off), text: `${size(exact)}${unit()}` }; }
      if (e.kind === "wall") { const far = end === "a" ? e.b : e.a, to = add(far, d, end === "a" ? -exact : exact); return { steps: [{ op: "end", id: e.id, end, to }], a: end === "a" ? to : e.a, b: end === "b" ? to : e.b, text: `${size(exact)}${unit()}` }; }
      if (!end) { const t = exact * (Math.sign(dot(by, d)) || 1); return { steps: [{ op: "slide", id: e.id, by: slides(e) * t }], off: add([0, 0], d, t), text: `${size(exact)}${unit()}` }; }
      const low = (slides(e) > 0) === (end === "b"); return { steps: [{ op: "width", id: e.id, width: exact, keep: low ? "low" : "high" }], a: end === "a" ? add(e.b, d, -exact) : e.a, b: end === "b" ? add(e.a, d, exact) : e.b, text: `${size(exact)}${unit()}` };
    }
    if (e.kind === "wall" && !end) { let off = round(dot(by, n)); const s = lined(e, dot(by, n)); if (s !== null) off = s; return { steps: [{ op: "move", id: e.id, by: off }], off: add([0, 0], n, off), text: `${size(Math.abs(off))}${unit()}`, still: Math.abs(off) < 1e-6 }; }
    if (e.kind === "block") { const to = [round(by[0]), round(by[1])]; return { steps: [{ op: "shift", id: e.id, by: to }], off: to, text: `${size(Math.hypot(...to))}${unit()}`, still: !to[0] && !to[1] }; }
    const t = round(dot(by, d));
    if (e.kind === "wall") { const to = add(e[end], d, t); return { steps: [{ op: "end", id: e.id, end, to }], a: end === "a" ? to : e.a, b: end === "b" ? to : e.b, text: `${size(gap(end === "a" ? to : e.a, end === "b" ? to : e.b))}${unit()}`, still: Math.abs(t) < 1e-6 }; }
    if (!end) return { steps: [{ op: "slide", id: e.id, by: slides(e) * t }], off: add([0, 0], d, t), text: `${size(Math.abs(t))}${unit()}`, still: Math.abs(t) < 1e-6 };
    const width = gap(e.a, e.b) + (end === "b" ? t : -t), low = (slides(e) > 0) === (end === "b");
    return { steps: [{ op: "width", id: e.id, width, keep: low ? "low" : "high" }], a: end === "a" ? add(e.a, d, t) : e.a, b: end === "b" ? add(e.b, d, t) : e.b, text: `${size(width)}${unit()}`, still: Math.abs(t) < 1e-6 };
  }
  const slides = (o) => { const w = get(o.host); return w && dot(way(w), way(o)) < 0 ? -1 : 1; }; // an opening may be read against its wall
  function pull(e) {
    if (!drag || e.pointerId !== drag.id) return;
    if (gap(at(e), drag.p) > 3) drag.moved = true;
    if (!drag.moved) return;
    pointer = at(e);
    ghost = planned(under(at(e))); if (ghost.still) trial = null; else attempt(ghost.steps); draw();
  }
  function drop(e) {
    const was = drag, made = ghost; cancel(); Studio.hush(false); fingers.delete(e.pointerId);
    if (!was?.moved || !made || made.still) return draw();
    ghost = made; change(made.steps); // the preview stays until the answer is there
  }
  function cancel() {
    canvas.removeEventListener("pointermove", pull); canvas.removeEventListener("pointerup", drop);
    drag = null; ghost = trial = wanted = null; digits = "";
  }
  function snapTo(p) { // the best place for the end of a new wall: ends and faces of walls, then square to the start
    const q = under(p), r = 11 * pixel(); let best = null, d = r;
    for (const e of now.model.elements) if (e.kind === "wall") for (const c of [e.a, e.b]) { const x = gap(q, c); if (x < d) { d = x; best = c; } }
    if (best) return best;
    let to = q;
    if (start) { const b = add(q, start, -1), lines = [[1, 0], [0, 1], ...now.model.elements.filter((e) => e.kind === "wall").slice(0, 40).flatMap((e) => [way(e), normal(e)])]; for (const l of lines) { const t = dot(b, l), off = Math.abs(dot(b, [-l[1], l[0]])); if (Math.abs(t) > 0.1 && off < Math.max(r, Math.abs(t) * 0.05)) { to = add(start, l, round(t)); break; } } }
    // On a wall: its middle line, along the direction already found.
    for (const e of now.model.elements) if (e.kind === "wall" && within(to, e.shape)) {
      const n = normal(e), off = dot(n, add(e.a, to, -1));
      if (!start) return add(to, n, off);
      const b = add(to, start, -1), l = Math.hypot(...b) || 1, u = [b[0] / l, b[1] / l], c = dot(n, u);
      return Math.abs(c) > 0.2 ? add(to, u, off / c) : to;
    }
    return start ? to : [round(q[0]), round(q[1])];
  }
  const lead = () => { const l = gap(start, over) || 1, exact = typedSize(); return exact === null ? over : add(start, [(over[0] - start[0]) / l, (over[1] - start[1]) / l], exact); }; // the end of the new wall
  function put(q) { const from = start; start = null; over = null; digits = ""; return change([{ op: "add_wall", a: from, b: q, thick: typed.wall }]); }
  function digit(e) { // a size typed while the hand draws
    if (!(drag?.moved || (tool === "wall" && start && over))) return false;
    const k = e.key;
    if (/^[\d.'" /-]$/.test(k) && (digits || /[\d.]/.test(k))) digits += k; else if (k === "Backspace" && digits) digits = digits.slice(0, -1); else if (k === "Enter" && digits && typedSize()) { if (drag) { const was = drag; drag = was; const made = planned(under(pointer)); cancel(); Studio.hush(false); fingers.clear(); ghost = made; change(made.steps); } else put(lead()); e.preventDefault(); return true; } else return false;
    e.preventDefault(); if (drag) { ghost = planned(under(pointer)); attempt(ghost.steps); } draw(); return true;
  }
  function onWall(p) { // the wall under the mouse and the nearest place on its middle line
    const e = hit(p, 14); if (!e) return null;
    const w = e.kind === "wall" ? e : get(e.host); if (!w) return null;
    const d = way(w), t = round(dot(add(under(p), w.a, -1), d));
    return { wall: w, at: add(w.a, d, Math.max(0, Math.min(gap(w.a, w.b), t))) };
  }
  function move(e) {
    if (drag) return true;
    const p = at(e);
    pointer = p; if (tool !== "select") hover = null;
    if (tool === "wall") { over = snapTo(p); draw(); return false; }
    if (tool === "door" || tool === "window") { over = onWall(p); draw(); return false; }
    const sel = chosen && get(chosen), f = e.pointerType === "touch" ? null : hit(p, 6); pointer = p;
    if ((f?.id || null) !== hover) { hover = f?.id || null; draw(); } else if (hover) draw();
    canvas.style.cursor = sel && handles(sel).some(([, q]) => gap(screen(q), p) < 10) ? "grab" : f ? (f.id === chosen && !f.locked ? "move" : "pointer") : "";
    return false;
  }
  function click(p) {
    if (prints.pick(under(p))) return;
    focus = null;
    if (tool === "wall") {
      const q = snapTo(p);
      if (!start) { start = q; panel(); return draw(); }
      if (gap(start, q) < 0.05) return;
      over = q; return put(lead());
    }
    if (tool === "door" || tool === "window") {
      const w = onWall(p); if (!w) return refuse(`Click on the wall where the ${tool} goes.`);
      return change([{ op: "add_opening", kind: tool, wall: w.wall.id, at: w.at, width: typed[tool] }]);
    }
    const e = hit(p); room = null; chosen = e ? e.id : null;
    if (!e) { const q = under(p); room = rooms.find((r) => within(q, [r.ring, ...r.holes])) || null; if (room) { if (Studio.level === 6 && stay && real_(stay) !== room) { hold(room); goTo(6); Studio.title(); } room = { ...room, click: q }; } }
    panel(); draw(); item();
  }
  // The room one is in at the scale of a room: the one in hand, or the one in the middle of the screen.
  let stay = null; const real_ = (p) => rooms.find((o) => within(p, [o.ring, ...o.holes])) || null;
  function middle_() { const f = Studio.free(); return under([(f.left + canvas.clientWidth - f.right) / 2, (f.top + canvas.clientHeight - f.bottom) / 2]); }
  function settle() {
    const e = chosen && get(chosen); let r = room && real_(room.click);
    if (!r && e) for (const k of [1, -1]) r ||= real_(e.kind === "block" ? middle(e) : add(middle(e), normal(e), k * (e.thick / 2 + 0.2)));
    r ||= (stay && real_(stay)) || real_(middle_()) || rooms.reduce((a, b) => (!a || b.area > a.area ? b : a), null); stay = r ? r.at : null;
  }
  function inside() { const r = stay && real_(stay); if (!r) return null; const b = boundsOf(r.ring); return { name: r.names[0] || "Room", area: r.area, box: [...drawn([b[0], b[1]]), ...drawn([b[2], b[3]])] }; }
  function about_() { const r = (stay && real_(stay)) || real_(middle_()); return r && { name: r.names[0] || "Room", area: area(r.area) }; }
  function hold(r) { stay = r.at; }
  // The instrument of the thing in hand lies beside it, and goes when nothing is in hand.
  function spot_() {
    if (inModel() && here) { // beside the thing in the model
      const e = chosen && get(chosen), at = e ? middle(e) : room?.click; if (!at) return null; const q = drawn(at), z = solid.floors[here.level] ?? 0, [x, y] = solid.P((q[0] - here.zero[0]) / here.per, (q[1] - here.zero[1]) / here.per, z + (e ? 1 : 0)); return { x, y, half: 46 };
    }
    const e = chosen && get(chosen), ring_ = e ? e.shape[0] : room?.ring; if (!ring_) return null; const b = boundsOf(ring_.map(screen));
    if (!e) { const [x, y] = screen(room.click); return { x, y, half: 70 }; }
    return { x: Math.max(40, Math.min(canvas.clientWidth - 40, (b[0] + b[2]) / 2)), y: Math.max(80, Math.min(canvas.clientHeight - 80, (b[1] + b[3]) / 2)), half: Math.min((b[2] - b[0]) / 2, canvas.clientWidth * 0.16) };
  }
  function item() { if (chosen || room || tool !== "select") { if (tool !== "select" || Studio.shown !== "unsure") Studio.show("item", tool === "select" ? { at: spot_ } : {}); } else if (Studio.shown === "item") Studio.show(""); }
  function pick(next) {
    tool = next; start = over = null; ghost = trial = null; if (next !== "select") chosen = room = null;
    digits = ""; canvas.style.cursor = next === "select" ? "" : "crosshair"; panel(); draw(); item(); Studio.hand();
  }

  // ---- the clear size of a room at the place that was clicked ------------
  function clear(at, d) {
    const out = [null, null], n = [-d[1], d[0]], level = dot(n, at);
    for (const e of now.model.elements) {
      if (e.kind === "way") continue;
      const ts = [];
      for (const ring of e.shape) for (let i = 1; i < ring.length; i++) { const a = dot(n, ring[i - 1]) - level, b = dot(n, ring[i]) - level; if (a > 0 !== b > 0) ts.push(dot(d, add(ring[i - 1], add(ring[i], ring[i - 1], -1), a / (a - b))) - dot(d, at)); }
      if (!ts.length) continue;
      const lo = Math.min(...ts), hi = Math.max(...ts);
      if (lo > 0 && (!out[1] || lo < out[1][0])) out[1] = [lo, e]; if (hi < 0 && (!out[0] || -hi < out[0][0])) out[0] = [-hi, e];
    }
    return out[0] && out[1] ? { size: out[0][0] + out[1][0], back: out[0], ahead: out[1], way: d } : null;
  }
  function axes(r) { // along the longest side of the room, and square to it, pointing right and up
    let best = [1, 0], l = 0;
    r.ring.forEach((p, i) => { const q = r.ring[(i + 1) % r.ring.length], x = gap(p, q); if (x > l) { l = x; best = [(q[0] - p[0]) / x, (q[1] - p[1]) / x]; } });
    const tidy = (d) => (Math.abs(d[0]) >= Math.abs(d[1]) ? d[0] < 0 : d[1] < 0) ? [-d[0], -d[1]] : d;
    const both = [tidy(best), tidy([-best[1], best[0]])]; return both.sort((a, b) => Math.abs(b[0]) - Math.abs(a[0]));
  }

  // ---- drawing -----------------------------------------------------------
  function ring(shape, fill, line, wide = 1.5) {
    ctx.beginPath();
    for (const r of shape) r.forEach((p, i) => { const [x, y] = screen(p); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
    if (fill) { ctx.fillStyle = fill; ctx.fill("evenodd"); } if (line) { ctx.strokeStyle = line; ctx.lineWidth = wide; ctx.stroke(); }
  }
  function label(text, [x, y], color = SIGN.ink) {
    ctx.font = "600 12.5px Measure, monospace"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    const w = ctx.measureText(text).width + 14; ctx.fillStyle = color; ctx.beginPath(); ctx.roundRect(x - w / 2, y - 11, w, 22, 4); ctx.fill(); ctx.fillStyle = SIGN.paper; ctx.fillText(text, x, y + 0.5); ctx.textAlign = "left"; ctx.textBaseline = "alphabetic";
  }
  function measured(c, at) { const p = screen(add(at, c.way, -c.back[0])), q = screen(add(at, c.way, c.ahead[0])); ctx.strokeStyle = SIGN.chosen; ctx.lineWidth = 1.5; ctx.beginPath(); ctx.moveTo(...p); ctx.lineTo(...q); ctx.stroke(); for (const s of [p, q]) { ctx.beginPath(); ctx.arc(...s, 3, 0, 7); ctx.fillStyle = SIGN.chosen; ctx.fill(); } return [(p[0] + q[0]) / 2, (p[1] + q[1]) / 2]; }
  function paint() {
    if (!now) return;
    prints.paint();
    const bad = new Set(doubts.flatMap((d) => d.ids || [])), b = boundsOf([[0, 0], [canvas.clientWidth, canvas.clientHeight]].map((p) => under(p)));
    for (const e of now.model.elements) {
      if (e.kind === "way" || (e.box ||= boundsOf(e.shape[0]))[0] > b[2] || e.box[2] < b[0] || e.box[1] > b[3] || e.box[3] < b[1]) continue;
      if (bad.has(e.id)) ring(e.shape, `${SIGN.unsure}66`, null);
    }
    if (room) {
      ring([room.ring, ...room.holes], `${SIGN.chosen}20`, SIGN.chosen);
      for (const d of axes(room)) { const c = clear(room.click, d); if (c) { const [x, y] = measured(c, room.click); const away = Math.abs(d[0]) > 0.7 ? [0, -16] : [44, 0]; label(size(c.size) + unit(), [x + away[0], y + away[1]]); } }
    }
    ctx.lineWidth = 2;
    for (const d of doubts) { const [x, y] = screen(d.at); if (x < -20 || y < -20 || x > canvas.clientWidth + 20 || y > canvas.clientHeight + 20) continue; ctx.beginPath(); ctx.arc(x, y, 8, 0, 7); ctx.fillStyle = d.level === "info" ? SIGN.told : "#a86208"; ctx.fill(); ctx.fillStyle = "#fff"; ctx.font = "700 12px Studio, system-ui"; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(d.level === "info" ? "i" : "?", x, y + 0.5); ctx.textAlign = "left"; ctx.textBaseline = "alphabetic"; }
    if (trial) changed();
    numbered.forEach((m, n) => label(String(n + 1), screen(m.at), m.on ? SIGN.change : SIGN.ink));
    const sel = chosen && get(chosen);
    if (sel) {
      ring(sel.shape, `${SIGN.chosen}66`, SIGN.chosen, 2.5);
      if (!ghost) for (const [, p] of handles(sel)) { const [x, y] = screen(p); ctx.fillStyle = SIGN.paper; ctx.strokeStyle = SIGN.chosen; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(x, y, 6, 0, 7); ctx.fill(); ctx.stroke(); }
    }
    if (ghost && (drag || trial)) {
      const e = drag?.e || sel; if (!e) return;
      const s = ghost.off ? e.shape.map((r) => r.map((p) => add(p, ghost.off))) : box4(ghost.a, ghost.b, e.thick);
      ring(s, null, ghost.problem ? SIGN.bad : SIGN.change, 2);
      const [x, y] = screen(ghost.off ? add(middle(e), ghost.off) : [(ghost.a[0] + ghost.b[0]) / 2, (ghost.a[1] + ghost.b[1]) / 2]); label(ghost.text, [x, y - 24], ghost.problem ? SIGN.bad : SIGN.ink);
      for (const r of ghost.rooms || []) label(`${r.names[0] ? `${r.names[0]} ` : ""}${area(r.area)}`, screen(r.at), "#2f5e3a");
    }
    if (tool === "wall" && over) {
      const to = start ? lead() : over, [x, y] = screen(to);
      if (start) { // the wall, its size and angle at the pointer, and the lines it holds to
        const turn = ((Math.atan2(to[1] - start[1], to[0] - start[0]) * 180 / Math.PI) + 360) % 180, square = Math.min(turn % 90, 90 - turn % 90) < 0.05;
        if (square) guide(start, to); ring(box4(start, to, typed.wall), `${SIGN.change}55`, SIGN.change); label(`${size(gap(start, to))}${unit()}${square ? "" : `  ${turn.toFixed(1)}\u00b0`}${digits ? " \u23ce" : ""}`, [x + 8, y - 26]);
      }
      ctx.beginPath(); ctx.arc(x, y, 5, 0, 7); ctx.fillStyle = SIGN.change; ctx.fill();
    }
    if ((tool === "door" || tool === "window") && over) { const d = way(over.wall), h = typed[tool] / 2; ring(box4(add(over.at, d, -h), add(over.at, d, h), over.wall.thick), `${SIGN.change}88`, SIGN.change); const [x, y] = screen(over.at); label(`${size(typed[tool])}${unit()}`, [x, y - 30]); }
    const near = !drag && !trial && hover && hover !== chosen && get(hover);
    if (near) { ring(near.shape, null, SIGN.chosen, 1.5); label(`${NAMES[near.kind]} ${size(near.kind === "wall" ? near.thick : near.kind === "block" ? near.thick || 0 : gap(near.a, near.b))}${unit()}`, [Math.min(pointer[0] + 14, canvas.clientWidth - 80), pointer[1] - 24]); }
  }
  function guide(a, b) { const [x, y] = screen(a), [u, v] = screen(b), l = Math.hypot(u - x, v - y) || 1, far = 4000; ctx.save(); ctx.setLineDash([2, 6]); ctx.strokeStyle = SIGN.change; ctx.globalAlpha = 0.6; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(x - (u - x) / l * far, y - (v - y) / l * far); ctx.lineTo(x + (u - x) / l * far, y + (v - y) / l * far); ctx.stroke(); ctx.restore(); }
  function box4(a, b, thick) { const l = gap(a, b) || 1, n = [(-(b[1] - a[1]) / l) * (thick / 2), ((b[0] - a[0]) / l) * (thick / 2)]; return [[add(a, n), add(b, n), add(b, n, -1), add(a, n, -1), add(a, n)]]; }

  // ---- the panel ---------------------------------------------------------
  function sized(name, value, work, note = "") { // a size that can be typed over
    const input = make("input", { value: size(value), autocomplete: "off", inputMode: feet() ? "text" : "decimal" });
    input.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); set(); } if (e.key === "Escape") { input.value = size(value); input.blur(); } };
    dial(input, value, work);
    const set = () => { if (input.value.trim() === size(value)) return; const v = length(input.value); if (!v) return refuse(feet() ? "Type a size such as 12'-6\"." : "Type a size in millimetres, such as 3600."); work(v); };
    return make("form", { className: "sized", noValidate: true, onsubmit: (e) => { e.preventDefault(); set(); } }, make("label", {}, make("span", { textContent: `${name}${feet() ? "" : ", mm"}` }), input), make("button", { textContent: "Set" }), ...(note ? [make("small", { textContent: note })] : []));
  }
  function dial(input, value, work) { // a size also turns under the hand: drag it sideways
    let from = null;
    input.onpointerdown = (e) => { if (e.pointerType !== "mouse" || document.activeElement === input) return; from = { x: e.clientX, v: value, moved: false }; input.setPointerCapture(e.pointerId); };
    input.onpointermove = (e) => { if (!from) return; const d = e.clientX - from.x; if (Math.abs(d) > 4) from.moved = true; if (from.moved) { e.preventDefault(); from.v = Math.max(0.05, value + Math.round(d / 3) * (feet() ? 0.0254 : 0.01)); input.value = size(from.v); } };
    input.onpointerup = () => { const was = from; from = null; if (was?.moved && Math.abs(was.v - value) > 1e-6) { input.blur(); work(was.v); } };
    input.title = "Type a size, or drag sideways";
  }
  const act = (text, work, more = {}) => make("button", { textContent: text, onclick: work, ...more });
  function panel() {
    if (!now) return;
    const sel = chosen && get(chosen), box = $("chosen"); box.replaceChildren();
    $("edithelp").textContent = tool === "wall" ? (start ? "Click where the wall ends, or type its length and press Enter. Esc stops." : "Click where the wall starts. It snaps to other walls.") : tool === "door" || tool === "window" ? `Click on the wall where the ${tool} goes.` : sel ? "" : "";
    if (tool === "wall") box.append(sized("Thickness of the new wall", typed.wall, (v) => { typed.wall = v; panel(); }));
    if (tool === "door" || tool === "window") box.append(sized(`Width of the new ${tool}`, typed[tool], (v) => { typed[tool] = v; panel(); }));
    if (sel) {
      box.append(make("h3", { textContent: NAMES[sel.kind] + (sel.locked ? ", locked" : "") }));
      if (sel.why && sel.state === "read") box.append(make("p", { className: "bad", textContent: sel.why }));
      if (!sel.locked) {
        const long = gap(sel.a, sel.b), d = way(sel);
        if (sel.kind === "wall") {
          box.append(sized("Length", long, (v) => change([{ op: "end", id: sel.id, end: "b", to: add(sel.a, d, v) }])), sized("Thickness", sel.thick, (v) => change([{ op: "thick", id: sel.id, thick: v }])));
          for (const [n, name] of sidesOf(sel)) { const c = clear(add(middle(sel), n, sel.thick / 2 + 0.01), n); const free = c ? c.ahead[0] + 0.01 : null; if (free) box.append(sized(`Clear space ${name}`, free, (v) => change([{ op: "move", id: sel.id, by: (free - v) * Math.sign(dot(n, normal(sel))) }]), "Changing it moves this wall.")); }
        }
        if (sel.kind === "door" || sel.kind === "window") {
          const host = get(sel.host);
          if (!host) box.append(make("p", { className: "note", textContent: "It stands in no straight wall. Delete it and put a new one in the wall you mean." }));
          else {
            const h = way(host), ends = [dot(h, add(sel.a, host.a, -1)), dot(h, add(sel.b, host.a, -1))], lo = Math.min(...ends);
            box.append(sized("Width", long, (v) => change([{ op: "width", id: sel.id, width: v }])), sized("From the end of the wall", lo, (v) => change([{ op: "slide", id: sel.id, by: v - lo }])));
          }
          const row = make("div", { className: "row" }, act(sel.kind === "door" ? "Make it a window" : "Make it a door", () => change([{ op: "kind", id: sel.id, kind: sel.kind === "door" ? "window" : "door" }])));
          if (sel.kind === "door") row.append(act("Turn the door", () => { const all = ["a+", "b+", "b-", "a-"]; change([{ op: "swing", id: sel.id, swing: all[(all.indexOf(sel.swing || "a+") + 1) % 4] }]); }));
          box.append(row);
        }
      }
      const row = make("div", { className: "row" });
      if (!sel.locked && (sel.why || doubts.some((x) => x.ids?.includes(sel.id)))) row.append(act("It is right", () => change([{ op: "confirm", id: sel.id }]), { className: "primary" }));
      row.append(act(sel.locked ? "Unlock" : "Lock", () => change([{ op: "lock", id: sel.id, on: !sel.locked }])));
      if (!sel.locked) row.append(act("Delete", () => change([{ op: "delete", id: sel.id }]), { className: "danger" }));
      box.append(row);
    } else if (room) {
      box.append(make("h3", { textContent: room.names[0] || "Room" }), make("p", { textContent: area(room.area) }));
      for (const d of axes(room)) {
        const c = clear(room.click, d), flat_ = Math.abs(d[0]) > 0.7, [one, two] = flat_ ? ["left", "right"] : ["lower", "upper"];
        if (!c) continue;
        const which = make("select", { ariaLabel: "Which wall moves" }, new Option(`${two} wall moves`, "ahead"), new Option(`${one} wall moves`, "back"), new Option("both move", "both"));
        const form = sized(flat_ ? "Width where you clicked" : "Depth where you clicked", c.size, (v) => change([{ op: "room", at: room.click, way: d, size: v, side: which.value }])); form.append(which); box.append(form);
      }
      if (Studio.level !== 6) box.append(make("div", { className: "row" }, act("Go inside", () => { stay = room.at; Studio.show(""); chosen = room = null; Studio.go(6); })));
    }
    if (!on) return; Studio.hand(); if (Studio.shown === "item" && !sel && !room && tool === "select") Studio.show("");
    $("editundo").disabled = now.at === 0; $("editredo").disabled = !now.steps[now.at].next;
    $("unsurecount").textContent = doubts.length ? `(${doubts.length})` : "";
    $("unsurenote").textContent = doubts.length ? "The software is not sure here. Fix it, or say that it is right." : "Nothing doubtful was found. Still look it over before you issue it.";
    $("unsurelist").replaceChildren(...doubts.slice(0, 200).map((d) => make("li", { className: d.level }, act(d.text, () => show(d)))));
    const list = Object.values(now.steps), line = new Set(trail(now, now.at).map((s) => s.id));
    $("stepcount").textContent = list.length > 1 ? `(${list.length - 1})` : "";
    $("steplist").replaceChildren(...list.reverse().slice(0, 300).map((s) => {
      const b = act(s.text, () => { if (s.id !== now.at) go(s.id); }); if (s.id === now.at) b.setAttribute("aria-current", "step");
      if (s.when) b.append(make("small", { textContent: new Date(s.when).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) }));
      if (now.versions[s.id]) b.prepend(make("b", { textContent: `${now.versions[s.id]}: ` }));
      return make("li", { className: s.id === 0 || line.has(s.id) ? "" : "aside", title: line.has(s.id) || !s.id ? "" : "Not part of the plan now. Click to go back to it." }, b);
    }));
  }
  function sidesOf(w) { const n = normal(w), flat_ = Math.abs(n[0]) > 0.7; return [n, [-n[0], -n[1]]].map((v) => [v, flat_ ? (v[0] > 0 ? "on the right" : "on the left") : v[1] > 0 ? "above" : "below"]).filter(([v]) => clear(add(middle(w), v, w.thick / 2 + 0.01), v)); }

  // ---- keeping the work --------------------------------------------------
  // Everything lies in this browser until the user saves a project file. The five newest are kept.
  const base = (mode, work) => new Promise((done, fail) => {
    const open_ = indexedDB.open("plan2cad-work", 1);
    open_.onupgradeneeded = () => open_.result.createObjectStore("work", { keyPath: "id" });
    open_.onerror = () => fail(open_.error);
    open_.onsuccess = () => { const t = open_.result.transaction("work", mode), got = work(t.objectStore("work")); t.oncomplete = () => { open_.result.close(); done(got?.result); }; t.onerror = t.onabort = () => { open_.result.close(); fail(t.error); }; };
  });
  const pages = () => [...readPages.values()].includes(plan) || !plan?.page ? [...readPages.values()] : [...readPages.values(), plan];
  function content() { // all that is needed to go on exactly here
    const clean = (p) => ({ ...p, edits: p.edits && Object.fromEntries(Object.entries(p.edits).map(([n, e]) => [n, { ...e, index: null, model: { ...e.model, elements: e.model.elements.map(({ box, ...x }) => x) } }])) });
    return { format: "plan2cad project", version: 1, page: plan.page, area: +$("area").value || 0, units: $("units").value, height: $("height").value, typedHeight, floors: floors.map((f) => ({ ...f, plan: f.plan && clean(f.plan) })), plans: (pages().length ? pages() : [plan]).map(clean) };
  }
  // Colours only what truly appears (or, the other way round, goes): two pieces of one long wall
  // often just meet at another spot.
  const sheet = document.createElement("canvas");
  function only(these, but, fill, strong) {
    if (!these.length || strong < 0.02) return;
    sheet.width = canvas.width; sheet.height = canvas.height;
    const c = sheet.getContext("2d"), t = ctx.getTransform();
    const path = (shape) => { c.beginPath(); for (const r of shape) { r.forEach((p, i) => c[i ? "lineTo" : "moveTo"](...screen(p))); c.closePath(); } };
    c.setTransform(t); c.fillStyle = fill; c.strokeStyle = fill; c.lineWidth = 1.5; c.lineJoin = "round";
    for (const s of these) { path(s); c.fill("evenodd"); c.stroke(); }
    c.globalCompositeOperation = "destination-out"; c.lineWidth = 3;
    for (const s of but) { path(s); c.fill("evenodd"); c.stroke(); }
    ctx.save(); ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.globalAlpha = strong; ctx.drawImage(sheet, 0, 0); ctx.restore();
  }
  const peeled = () => ($("ask").hidden ? 0.62 : share); // red is new, grey was there before
  function changed() {
    const next = trial.set.filter((e) => e.kind !== "way"), was = [...trial.gone, ...next.map((e) => e.id)].map(get).filter((e) => e && e.kind !== "way");
    for (const wall of [true, false]) {
      const a = was.filter((e) => (e.kind === "wall") === wall).map((e) => e.shape), b = next.filter((e) => (e.kind === "wall") === wall).map((e) => e.shape);
      only(a, b, "#6f665a", 0.75 * (1 - peeled())); only(b, a, SIGN.change, 0.85 * peeled());
    }
  }
  function autosave() {
    if (!plan || !file) return;
    $("saveproject").hidden = false; clearTimeout(saveTimer);
    saveTimer = setTimeout(async () => {
      if (!plan || !file) return;
      project ||= crypto.randomUUID?.() || `${Date.now()}-${Math.random()}`;
      const steps = plan.edits ? Object.values(plan.edits).reduce((s, e) => s + e.last, 0) : 0;
      try {
        await base("readwrite", (s) => s.put({ id: project, name: file.name, when: Date.now(), steps, file, content: content(), pic: $("solid").hidden ? Studio.picture(canvas) : "" }));
        const all = await base("readonly", (s) => s.getAllKeys()); if (all.length > 5) { const rows = await base("readonly", (s) => s.getAll()); for (const r of rows.sort((a, b) => b.when - a.when).slice(5)) await base("readwrite", (s) => s.delete(r.id)); }
        $("saved").className = "note"; $("saved").textContent = `Kept in this browser at ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}. Save the project to keep it for good.`;
      } catch { $("saved").className = "bad"; $("saved").textContent = "This browser could not keep your work. Save the project now."; }
    }, 600);
  }
  function restore(from, saved) { // from a recovered session or a project file
    if (saved?.format !== "plan2cad project" || saved.version !== 1 || !Array.isArray(saved.plans) || !saved.plans.length) throw new Error("This is not a plan2cad project, or it was made by a newer version.");
    for (const p of saved.plans) {
      if (!Array.isArray(p.items) || !p.scale || !Array.isArray(p.areas) || !Array.isArray(p.issues)) throw new Error("This project file is damaged.");
      for (const e of Object.values(p.edits || {})) if (!e.steps?.[e.at] || !Array.isArray(e.model?.elements)) throw new Error("This project file is damaged.");
    }
    fresh(); file = from; plan = null; marks = null; $("ask").hidden = true; stop(); flat(); $("filename").textContent = from.name;
    readPages = new Map(); for (const p of saved.plans) if (p.page) readPages.set(p.page, p);
    const p = saved.plans.find((x) => x.page === saved.page) || saved.plans[0];
    underlay(p.picture); load(p); $("area").value = saved.area; $("units").value = saved.units === "ft" ? "ft" : "mm"; $("height").value = +saved.height || 3; typedHeight = !!saved.typedHeight;
    floors = Array.isArray(saved.floors) ? saved.floors : []; floorList(); askMarks(); $("offer").hidden = true;
    $("pages").hidden = !(p.pages > 1); $("page").replaceChildren(...Array.from({ length: p.pages || 1 }, (_, n) => new Option(`${n + 1} of ${p.pages}`, n + 1, false, n + 1 === p.page)));
    $("saveproject").hidden = false; say(""); hint("");
  }
  const base64 = async (blob) => new Promise((done, fail) => { const r = new FileReader(); r.onload = () => done(r.result.slice(r.result.indexOf(",") + 1)); r.onerror = () => fail(r.error); r.readAsDataURL(blob); });
  const through = async (blob, stream) => new Response(blob.stream().pipeThrough(stream)).blob();
  async function saveProject() {
    const data = { ...content(), file: { name: file.name, type: file.type, data: await base64(file) } };
    const blob = await through(new Blob([JSON.stringify(data)]), new CompressionStream("gzip"));
    save(new Blob([blob], { type: "application/gzip" }), ".p2c");
  }
  async function openProject(from) {
    hint("Opening the project..."); say("");
    try {
      let data; try { data = JSON.parse(await (await through(from, new DecompressionStream("gzip"))).text()); } catch { throw new Error("This is not a plan2cad project, or the file is damaged."); }
      if (typeof data.file?.name !== "string" || typeof data.file.data !== "string") throw new Error("This project file is damaged.");
      const bytes = Uint8Array.from(atob(data.file.data), (c) => c.charCodeAt(0));
      restore(new File([bytes], data.file.name, { type: data.file.type || "" }), data); await arrive();
    } catch (e) { hint(""); say(e.message); }
  }
  const again = async (r) => { try { restore(r.file, r.content); project = r.id; await arrive(); } catch (e) { say(e.message); } };
  async function projects() { try { return (await base("readonly", (s) => s.getAll())).map((r) => ({ name: r.name, when: r.when, pic: r.pic, about: r.steps ? `Plan with ${r.steps} change${r.steps > 1 ? "s" : ""}` : "Plan", work: () => again(r), drop: () => base("readwrite", (s) => s.delete(r.id)) })); } catch { return []; } }
  async function recent() {
    let rows = []; try { rows = await base("readonly", (s) => s.getAll()); } catch { return; }
    if (!rows?.length || plan) return;
    $("recent").hidden = false;
    $("recent").lastElementChild.replaceChildren(...rows.sort((a, b) => b.when - a.when).map((r) => {
      const li = make("li");
      li.append(act(r.name, () => again(r)), make("small", { textContent: `${r.steps ? `${r.steps} change${r.steps > 1 ? "s" : ""}, ` : ""}${Studio.ago(r.when)}` }),
        act("Remove", async () => { await base("readwrite", (s) => s.delete(r.id)); li.remove(); if (!$("recent").querySelector("li")) $("recent").hidden = true; }, { className: "quiet" }));
      return li;
    }));
  }

  const letter = Letter({ ask, about, figures, effect, say_, make, act, feet, autosave, get: () => plan, state: () => now?.at,
    made: (no) => trail(now, now.at).map((s) => s.text).filter((t) => t.startsWith(`Objection ${no}: `)).map((t) => t.slice(12 + no.length)),
    zoom: ([x, y], reach) => { const m = Math.max(2.2, reach * 1.3); chosen = room = null; focus = [drawn([x, y])]; zoomTo([...drawn([x - m, y - m]), ...drawn([x + m, y + m])]); panel(); } });

  const options = Options({ ask, about, figures, effect, act, make, feet, autosave, get: () => now, state: () => now?.at, chosen: () => chosen && get(chosen),
    zoom: ([x, y], reach) => { chosen = room = null; focus = [drawn([x, y])]; zoomTo([...drawn([x - reach, y - reach]), ...drawn([x + reach, y + reach])]); panel(); } });

  const prints = Marks({ source: () => (file && /\.pdf$/i.test(file.name) ? { file, page: plan.page || 1 } : null), ask, effect, act, make, feet, autosave, draw, get: () => now, state: () => now?.at,
    made: (no) => trail(now, now.at).map((s) => [/^Marks? ([\d, ]+): (.*)$/.exec(s.text), s.id]).filter(([m]) => m && m[1].split(", ").includes(String(no))).map(([m]) => m[2]),
    zoom: ([x, y], still) => { focus = [drawn([x, y])]; if (!still) { chosen = room = null; zoomTo([...drawn([x - 3, y - 3]), ...drawn([x + 3, y + 3])]); panel(); } else draw(); },
    ring: (p, text) => { const [x, y] = screen(p); ctx.beginPath(); ctx.arc(x, y, 11, 0, 7); ctx.fillStyle = SIGN.chosen; ctx.fill(); ctx.fillStyle = "#fff"; ctx.font = "700 13px Studio, system-ui"; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(text, x, y + 0.5); ctx.textAlign = "left"; ctx.textBaseline = "alphabetic"; },
    drawPicture: (img, [x0, y0, x1, y1]) => { const [a, b] = screen([x0, y1]), [c, d] = screen([x1, y0]); ctx.globalAlpha = 0.85; ctx.drawImage(img, a, b, c - a, d - b); ctx.globalAlpha = 1; } });

  // ---- buttons and keys --------------------------------------------------
  const undo = () => now.at !== 0 && go(now.steps[now.at].from), redo = () => now.steps[now.at].next && go(now.steps[now.at].next);
  $("auditgo").onclick = audit;
  $("effects").checked = localStorage.getItem("effects") === "1"; $("effects").onchange = () => localStorage.setItem("effects", $("effects").checked ? "1" : "0");
  $("editundo").onclick = () => (on ? undo() : undoLayer()); $("editredo").onclick = () => on && redo();
  $("saveproject").onclick = (e) => busy(e.currentTarget, saveProject);
  $("keepversion").onclick = () => { const name = $("versionname").value.trim(); if (!name) return $("versionname").focus(); now.versions[now.at] = name; $("versionname").value = ""; panel(); autosave(); };
  $("versionname").onkeydown = (e) => { if (e.key === "Enter") $("keepversion").click(); };
  // A question, a warning or an effect opens the panel by itself, and gives the place back afterwards.
  let earlier = ""; new MutationObserver(() => { const box = $("ask"); if (!box.hidden) { if (!box.dataset.panel.split(" ").includes(Studio.shown)) { earlier = ""; Studio.show("ask"); } } else if (Studio.shown === "ask") Studio.show(earlier); draw(); }).observe($("ask"), { attributes: true, attributeFilter: ["hidden"] });
  function choices(x, y) { // the tools round the pointer: first those for the thing under it
    const r = canvas.getBoundingClientRect(), p = [x - r.left, y - r.top], tools = [["wall", "Wall"], ["door", "Door"], ["window", "Window"]].map(([id, t]) => ({ label: t, icon: id, work: () => pick(id) }));
    const e = hit(p, 10); room = null; chosen = e ? e.id : null; panel(); draw();
    if (e) return [{ label: "Size", icon: "ruler", work: () => { item(); $("chosen").querySelector("input")?.select(); } }, ...(e.kind === "door" && !e.locked ? [{ label: "Turn", icon: "update", work: () => { const all = ["a+", "b+", "b-", "a-"]; change([{ op: "swing", id: e.id, swing: all[(all.indexOf(e.swing || "a+") + 1) % 4] }]); } }] : []), ...(e.kind === "wall" ? tools.slice(1) : []), { label: "Type it", icon: "type", work: () => Studio.use("type") }, { label: e.locked ? "Unlock" : "Lock", icon: "lock", work: () => change([{ op: "lock", id: e.id, on: !e.locked }]) }, { label: "Delete", icon: "trash", off: e.locked, work: () => change([{ op: "delete", id: e.id }]) }, { label: "Undo", icon: "undo", off: now.at === 0, work: undo }];
    return [{ label: "Room", icon: "areas", off: !rooms.some((o) => within(under(p), [o.ring, ...o.holes])), work: () => click(p) }, ...tools, { label: "Type it", icon: "type", work: () => Studio.use("type") }, { label: "Check", icon: "check", work: () => Studio.use("check") }, { label: "Undo", icon: "undo", off: now.at === 0, work: undo }, { label: "All", icon: "fit", work: () => fit() }];
  }
  $("units").addEventListener("change", () => on && (panel(), draw()));
  addEventListener("keydown", (e) => {
    if (!on || /INPUT|SELECT|TEXTAREA/.test(e.target.tagName) || document.querySelector("dialog[open]")) return;
    const k = e.key.toLowerCase(), sel = chosen && get(chosen);
    if (!e.ctrlKey && !e.metaKey && digit(e)) return;
    if (e.ctrlKey || e.metaKey) { if (k === "z") { e.preventDefault(); e.shiftKey ? redo() : undo(); } else if (k === "y") { e.preventDefault(); redo(); } else if (k === "s") { e.preventDefault(); $("saveproject").click(); } return; }
    if (k === "escape") { cancel(); digits = ""; if (start) { start = null; panel(); } else if (tool !== "select") pick("select"); else if (chosen || room || focus) { chosen = room = null; focus = null; panel(); } else return; e.preventDefault(); draw(); return; }
    if ((k === "delete" || k === "backspace") && sel && !sel.locked) { e.preventDefault(); change([{ op: "delete", id: sel.id }]); return; }
    const t = { v: "select", w: "wall", d: "door", n: "window" }[k]; if (t) { e.preventDefault(); return Studio.use(t); }
    const arrow = { arrowleft: [-1, 0], arrowright: [1, 0], arrowup: [0, 1], arrowdown: [0, -1] }[k];
    if (arrow && sel && !sel.locked) {
      e.preventDefault(); const step = (feet() ? 0.0254 : 0.01) * (e.shiftKey ? 10 : 1), by = (d) => { const t2 = dot(arrow, d); return Math.abs(t2) > 0.7 ? Math.sign(t2) * step : 0; };
      if (sel.kind === "wall") { const x = by(normal(sel)); if (x) change([{ op: "move", id: sel.id, by: x }]); }
      else if (sel.kind === "block") change([{ op: "shift", id: sel.id, by: [arrow[0] * step, arrow[1] * step] }]);
      else if (sel.host) { const x = by(way(get(sel.host))); if (x) change([{ op: "slide", id: sel.id, by: x }]); }
    }
  });
  addEventListener("beforeunload", (e) => { if (on && trying) e.preventDefault(); });
  // Where the finder can go on this very plan.
  const rooms_ = () => (on ? rooms.filter((r) => r.names[0]).map((r) => ({ name: r.names[0], icon: "areas", where: area(r.area), lift: 40, work: () => { chosen = null; room = { ...r, click: r.at }; const b = boundsOf(r.ring); stay = r.at; panel(); Studio.go(6); } })) : []);
  const spot = () => { const e = on && chosen && get(chosen); return e ? drawn(middle(e)) : on && room ? drawn(room.at) : null; };
  const scene = () => (on && now ? { rooms, elements: now.model.elements, to: drawn, metre: now.model.per } : null);
  return { keep: autosave, scene, spot, steps: steps_, settle, inside, about: about_, examples, choices, projects, rooms: () => rooms_(), pick, audit, look: () => letter, options, letter, prints, get tool() { return tool; }, get doubts() { return doubts.length; }, get checked() { return !!checked; }, get found() { return checked?.findings.length || 0; }, hold() { settle(); const r = stay && real_(stay); if (!r) return; chosen = null; room = { ...r, click: r.at }; panel(); draw(); item(); }, drop() { if (tool === "select" && (chosen || room)) { chosen = room = null; panel(); draw(); } }, get on() { return on; }, get state() { return now; }, get chosen() { return chosen; }, paint, down, move, click, cancel, payload, edited, touched, leave, enter, fresh, openProject, change, recent, screen, get idle() { return queue; } };
})();
// ---- this page in the shared room -----------------------------------------------------------------
const inEdit = (work) => async () => { if (!plan) return ask4(); flat(); if (await Edit.enter()) work(); };
const ask4 = () => say("Open a plan first.");
const panelOf = (name, edit = true) => (edit ? inEdit(() => Studio.show(name)) : () => { if (!plan) return ask4(); Studio.show(name); });
const paperOf = (name) => () => { if (!plan) return ask4(); flat(); Edit.leave(); Studio.show(name); };
const toggled = (name, work) => () => (Studio.shown === name ? Studio.show("") : work());
const leanTo = (work) => async () => { if (!plan || !mm) return plan ? Studio.show("size") : ask4(); if (!inModel()) { modes[Studio.level] = true; await threeD(); } if (inModel()) work(); };
const inHand = (id) => inEdit(() => { if (inModel()) flat(); Edit.pick(Edit.tool === id && id !== "select" ? "select" : id); });
Studio.start({
  levels: [4, 5, 6], level: 5, hint,
  bar: { 4: ["three", "floors", "lift", "cut", "model", "sheets", "amounts"], 5: ["select", "wall", "door", "window", "check", "options", "sizes"], 6: ["room", "select", "wall", "door", "window", "sizes", "cut"] },
  hints: { 4: "Show the ground floor", 5: "Make the kitchen 500 wider", 6: "Make it 300 wider" },
  out: () => ["cad", "model", "sheets", "amounts", "details", "approval"],
  own: {
    open: () => $("file").click(), size: toggled("size", panelOf("size", false)), lines: paperOf("lines"), sizes: toggled("sizes", panelOf("sizes", false)), floors: toggled("floors", panelOf("floors", false)),
    select: inHand("select"), wall: inHand("wall"), door: inHand("door"), window: inHand("window"),
    room: inEdit(() => { if (Studio.level !== 6) Studio.go(6); Edit.hold(); }), three: () => leaned(!inModel()),
    lift: leanTo(() => { if (solid.groups > 1) solid.open(!solid.isOpen); else say("This building has one floor here. Add the other floors under Floors."); Studio.hand(); }), cut: toggled("cut", leanTo(() => { cutAt(); Studio.show("cut"); })),
    type: () => Studio.find(), doubts: toggled("unsure", panelOf("unsure")), options: toggled("options", inEdit(() => { flat(); Studio.show("options"); Edit.options.look(); })), versions: toggled("versions", panelOf("versions")),
    check: toggled("audit", inEdit(() => { Studio.show("audit"); if (!Edit.checked) Edit.audit(); })), figures: toggled("figures", panelOf("figures")), cad: panelOf("cad", false), model: panelOf("model", false), sheets: panelOf("sheets", false), amounts: panelOf("amounts", false),
    marks: toggled("marks", inEdit(() => { flat(); Studio.show("marks"); draw(); })), letter: toggled("letter", panelOf("letter")),
  },
  active: (id) => { const p = { doubts: "unsure", check: "audit" }[id] || id; return ["wall", "door", "window"].includes(id) ? Edit.on && Edit.tool === id : id === "select" ? Edit.on && Edit.tool === id && !inModel() : id === "three" ? inModel() : id === "lift" ? inModel() && solid.isOpen : ["floors", "cut", "options", "sizes", "check"].includes(id) ? Studio.shown === p : undefined; },
  blocked: (id) => !plan && Studio.TOOLS[id]?.page === "/plan" && !["open", "recent"].includes(id),
  count: () => { if (!plan || !Edit.on) return null; const n = Edit.found + Edit.doubts; return Edit.checked ? { label: n ? `${n} to look at` : "All looked at", done: !n, work: () => Studio.use(Edit.found || !Edit.doubts ? "check" : "doubts") } : { label: Edit.doubts ? `${Edit.doubts} unsure` : "Check the plan", open: !Edit.doubts, work: () => Studio.use(Edit.doubts ? "doubts" : "check") }; },
  title: (n) => { if (!plan) return {}; const r = n === 6 && Edit.on && Edit.about(), name = file?.name || ""; return r ? { name: r.name, line: `${r.area}, ${name}` } : { line: name }; },
  trail: () => Edit.steps(), projects: () => Edit.projects(), find: () => [...Edit.rooms(), ...(plan ? [["Undo", "undo", () => $("editundo").click()], ["Redo", "redo", () => $("editredo").click()], ["Save the project", "save", () => $("saveproject").click()], ["Millimetres", "ruler", () => { $("units").value = "mm"; $("units").dispatchEvent(new Event("change")); }], ["Feet and inches", "ruler", () => { $("units").value = "ft"; $("units").dispatchEvent(new Event("change")); }]].map(([name, icon, work]) => ({ name, icon, work })) : [])],
  say: () => (plan ? { ok: true, small: "You see it before it is made", intro: "Say a change in plain English, one or more in a sentence. A bare number is in millimetres. Or type the name of a tool or a room.", examples: Edit.on ? Edit.examples() : [] } : null),
  ongo: (n) => goTo(n),
  onpanel: (now, was) => { Cost.panel(now); if (was === "lines" && now !== "lines" && plan && mm && !Edit.on) Edit.enter(); if (now !== "item") draw(); if (was === "marks" || was === "options") draw(); }, onhold: () => { press = null; Edit.cancel(); Studio.hush(false); }, holdesc: () => mode !== "pan",
  onclose: () => { if (Edit.on && Edit.tool !== "select") Edit.pick("select"); Edit.drop(); $("ask").hidden = true; focus = null; draw(); },
  keys: { m: () => leaned(!inModel()) },
  tour: [
    ["This is your drawing at the scale of one floor. Scroll to come closer, drag to move. The rule at the right leads from the whole building to one room.", () => plan && Studio.go(5)],
    ["The bar holds the tools of this scale. Choose Select and drag a wall, or click it and type its size. All tools opens the rest.", null],
    ["Or say it. Type a change in plain English in the same bar. You see what it does before it is made.", null],
    ["Check reads the whole plan and shows what to put right. Every change stays on the line below, and you can go back to any of them.", null],
    ["Model lets the same plan grow into 3D. Drawings gives you CAD, 3D files, sheets and amounts.", () => plan && mm && leaned(true)]],
});
Studio.wheel(canvas, (x, y) => (!plan ? [] : Edit.on ? Edit.choices(x, y) : [{ label: "Edit", icon: "select", work: () => Edit.enter() }, { label: "Size", icon: "ruler", work: () => { Studio.show("size"); $("measure").click(); } }, { label: "Area", icon: "box", work: () => $("box").click() }, { label: "Layers", icon: "layers", work: () => Studio.use("lines") }, { label: "All", icon: "fit", work: () => fit() }]));
Studio.wheel($("solid"), () => [{ label: "Plan", icon: "plan", work: () => leaned(false) }, { label: "Cut", icon: "cut", work: () => Studio.use("cut") }, { label: "One room", icon: "areas", work: () => Studio.go(6) }, { label: "One floor", icon: "floors", work: () => Studio.go(5) }, { label: "Building", icon: "model", work: () => Studio.go(4) }]);
Studio.rule({ read: () => (plan && mm ? (inModel() ? solid.perPoint : mm / view.k) : null), write: (perPoint, now) => { if (inModel()) solid.to({ s: 1000 / perPoint }, 16); else closeUp(perPoint, now); }, fit: () => { if (!plan) return; Studio.level === 6 ? Studio.go(5) : goTo(Studio.level); }, stops });
errand = Studio.wish(); { const at = /^#at=([456])$/.exec(location.hash); if (at) errand = null; }
if (errand && Studio.TOOLS[errand] && errand !== "open") $("purpose").textContent = `${Studio.TOOLS[errand].name}: open the plan first, and this comes up by itself.`;
document.fonts?.ready.then(redraw);
Handoff.take().then((f) => (f ? open(f) : errand === "recent" ? (errand = null, Studio.recent()) : Edit.recent())).catch(() => {});
