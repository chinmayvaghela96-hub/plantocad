"use strict";
// The project that all tools share. A tool starts with its figures, and gives back what it found when asked to.
const Project = (() => {
  const make = Studio.make, kept = Studio.kept;
  // Which setting of a tool is which figure of the project.
  const LINKS = {
    "/plot": { place: "plot.place", zone: "plot.zone", use: "building.use", road: "plot.road", floor: "building.storey" },
    "/approval": { place: "plot.place", zone: "plot.zone", use: "building.use", road: "plot.road", floors: "building.floors", tall: "building.storey" },
    "/rules": { place: "plot.place", zone: "plot.zone", use: "building.use", road: "plot.road", floors: "building.floors" },
    "/details": { floors: "building.floors", tall: "building.storey" },
    "/people": { family: "people.home" },
    "/needs": { people: "people.forecast" },
    "/storm": { roof: "building.floor_area" },
    "/air": { tall: "building.storey" },
    "/noise": { floors: "building.floors", storey: "building.storey", family: "people.home" },
    "/water": { homes: "building.homes", people: "people.home", town: "people.town", toilets: "building.toilets" },
  };
  const SCALES = [["city", "Town"], ["plot", "Plot"], ["building", "Building"], ["floor", "Floor"]];
  let now = null, box = null, linked = false; const heard = [];
  const ask = async (path = "", body) => {
    let r; try { r = await fetch(`/api/project${path}`, body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); } catch { throw new Error("The server does not answer. Start it and try again."); }
    const got = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(typeof got.detail === "string" ? got.detail : "The project could not be changed."), { status: r.status });
    return got;
  };
  const figure = (key) => now?.figures.find((f) => f.key === key);
  const said = (f, v = f.value) => (v === null || v === undefined ? "" : f.choices?.length ? (f.choices.find(([k]) => k === v)?.[1] ?? v) : typeof v === "number" ? `${f.unit === "₹" ? "₹" : ""}${v.toLocaleString("en-IN", { maximumFractionDigits: f.digits ?? 2 })}${f.unit && f.unit !== "₹" ? ` ${f.unit}` : ""}` : v);
  function take(p) { now = p; kept.set("project", p?.id || ""); name(); heard.forEach((f) => f(p)); if (box?.open) draw(); return p; }
  function name() { const b = document.getElementById("project-open"); if (b) { b.textContent = now ? now.name : "Project"; b.title = now ? `Project: ${now.name}` : "One project for all tools"; b.classList.toggle("has", !!now); } }
  async function act(how, where) { try { const p = await how(); take(p); return p; } catch (e) { if (e.status === 409) await ask(`/${now.id}`).then(take); tell(e.message, where); } }
  function tell(text, where) { const p = (where || box)?.querySelector(".wrong"); if (p) { p.textContent = text; p.hidden = !text; } }

  function open() {
    if (box) return;
    box = make("dialog", { className: "sheet project" }); document.body.append(box); box.onclose = () => { box.remove(); box = null; }; box.onclick = (e) => { if (e.target === box) box.close(); }; draw(); box.showModal();
  }
  function heading(text, ...more) { return make("div", { className: "heading" }, make("h2", { textContent: text }), ...more, Studio.button("", "close", () => box.close(), { ariaLabel: "Close", className: "x" })); }
  async function draw() {
    const top = box.scrollTop, wrong = make("p", { className: "wrong", role: "alert", hidden: true });
    if (!now) {
      const input = make("input", { id: "project-name", maxLength: 120, autocomplete: "off" }), go = make("form", { className: "fields" }, make("label", { className: "wide" }, "Name of a new project", input), make("button", { className: "primary", textContent: "Start it" }));
      go.onsubmit = (e) => { e.preventDefault(); act(() => ask("", { name: input.value })); };
      const list = make("ul", { className: "projects" }); box.replaceChildren(heading("Project"), make("p", { textContent: "Give the figures of a building once. Every tool starts with them, and what depends on a figure follows when it changes." }), wrong, go, list);
      try { const all = await ask(); if (!now && box) list.replaceChildren(...all.map((p) => make("li", {}, make("button", { type: "button", onclick: () => act(() => ask(`/${p.id}`)) }, make("b", { textContent: p.name }), make("small", { textContent: [`${p.figures} figures`, p.when && Studio.ago(Date.parse(p.when))].filter(Boolean).join(", ") }))))); } catch (e) { tell(e.message); }
      return;
    }
    const step = (way, icon, text) => Studio.button("", icon, () => act(() => ask(`/${now.id}/${way}`, { revision: now.revision })), { ariaLabel: text, title: text, className: "x", disabled: !now[way] });
    const moved = new Set(now.changed.map((c) => c.key));
    const row = (f) => {
      const id = `fact-${f.key.replace(".", "-")}`, own = !f.by;
      const put = (v) => act(() => ask(`/${now.id}/change`, { typed: { [f.key]: v === "" ? null : f.kind === "number" ? +v : v }, revision: now.revision, source: "Typed in the project" }));
      const input = !own ? make("output", { id, textContent: said(f) || "Not yet" }) : f.choices.length ? make("select", { id }, new Option("Not chosen", ""), ...f.choices.map(([k, t]) => new Option(t, k, false, k === f.value))) : make("input", { id, type: f.kind === "number" ? "number" : "text", step: "any", value: f.value ?? "", ...(f.kind === "number" ? { min: f.low, max: f.high } : {}) });
      if (own) input.onchange = () => { if (input.reportValidity()) put(input.value); };
      const from = [f.how === "measured" ? `Measured: ${f.source}` : "", f.note].filter(Boolean).join(". ");
      return make("li", { className: [own ? "own" : "", moved.has(f.key) ? "moved" : "", f.value === null ? "none" : ""].join(" ") }, make("label", { htmlFor: id }, f.label, own && f.unit ? make("i", { textContent: `, ${f.unit}` }) : ""), input,
        ...(from ? [make("small", { textContent: from })] : []),
        ...(f.other !== null ? [make("small", { className: "differs" }, `${f.other_source || "A tool"} says ${said(f, f.other)}. `, make("button", { type: "button", textContent: "Take that", onclick: () => put(f.other) }))] : []));
    };
    const parts = SCALES.map(([k, t]) => { const all = now.figures.filter((f) => f.scale === k), shown = all.filter((f) => !f.by || f.value !== null); return shown.length ? make("section", {}, make("h3", { textContent: t }), make("ul", { className: "figures" }, ...shown.map(row))) : ""; });
    const stops = Object.entries(now.stopped).map(([who, why]) => make("li", { textContent: `${who}: ${why}` }));
    const change = now.changed.length ? [make("p", { className: "note", role: "status", textContent: `${now.changed.length} ${now.changed.length === 1 ? "figure" : "figures"} changed: ${now.changed.map((c) => c.label.toLowerCase()).join(", ")}.` })] : [];
    const past = make("details", {}, make("summary", { textContent: "What was changed" }), make("ol", { className: "past" }, ...now.steps.map((s) => make("li", {}, make("b", { textContent: s.what }), make("small", { textContent: `${Studio.ago(Date.parse(s.when))}. ${s.changed.map((c) => `${c.label}: ${said(figure(c.key), c.before) || "none"} to ${said(figure(c.key), c.after) || "none"}`).join("; ")}` })))));
    box.replaceChildren(heading(now.name, step("back", "undo", "Undo"), step("again", "redo", "Redo")), wrong, ...change, ...(stops.length ? [make("ul", { className: "stops" }, ...stops)] : []), ...parts, ...(now.steps.length ? [past] : []),
      make("p", { className: "note", textContent: "Figures without a field are worked out. They are for planning: the professionals named in the tools have to check them." }), make("div", { className: "row" }, make("button", { type: "button", textContent: "Other project", onclick: () => { take(null); linked = false; draw(); } })));
    box.scrollTop = top;
  }

  // What a tool has found, offered to the project. Nothing goes in before it is asked for; after that it follows.
  function offer(place, given) {
    if (!place) return; let foot = place.querySelector(":scope > .offer"); if (!foot) { foot = make("div", { className: "offer" }); place.append(foot); }
    const typed = {}, measured = {}; let list = [];
    if (now) for (const [out, from] of [[typed, given.typed], [measured, given.measured]]) for (const [k, v] of Object.entries(from || {})) { const f = figure(k); if (f && v !== "" && v !== undefined && v !== null && f.value !== v && f.other !== v) { out[k] = v; list.push(`${f.label}: ${said(f, v)}`); } }
    const send = () => act(() => ask(`/${now.id}/change`, { typed, measured, source: given.source })).then((p) => { if (p) { linked = true; offer(place, given); } });
    if (!now) return foot.replaceChildren(Studio.button("Keep these figures in a project", "layers", open));
    if (!list.length) return foot.replaceChildren(make("p", { className: "note", textContent: `The same as in the project ${now.name}.` }));
    if (linked) return void send();
    foot.replaceChildren(Studio.button(`Take over into ${now.name}`, "layers", send), make("p", { className: "note", textContent: list.join("; ") }));
  }
  const ready = (async () => {
    const top = document.getElementById("top"); if (top) top.prepend(make("button", { id: "project-open", type: "button", textContent: "Project", onclick: open }));
    const id = kept.get("project", ""); if (id) await ask(`/${id}`).then((p) => take({ ...p, changed: [] }), (e) => { if (e.status) kept.set("project", ""); }); name();
  })();
  return {
    open, offer, ready, figure, heard: (f) => heard.push(f), get now() { return now; },
    // The settings of a tool that the project knows; the rest stays as it is.
    settings(page = location.pathname) { const out = {}; for (const [id, key] of Object.entries(LINKS[page] || {})) { const f = figure(key); if (f && f.value !== null) out[id] = typeof f.value === "number" ? f.value : String(f.value); } return out; },
    typed(values, page = location.pathname) { const out = {}; for (const [id, key] of Object.entries(LINKS[page] || {})) if (values[id] !== undefined && values[id] !== "") { const f = figure(key); if (!f || (f.choices.length && !f.choices.some(([k]) => k === values[id]))) continue; out[key] = f.kind === "number" ? +values[id] : values[id]; } return out; },
  };
})();
