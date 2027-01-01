"use strict";
// What the open floor costs. It is worked out again after every change while the panel is open.
const Cost = (() => {
  const $ = (id) => document.getElementById(id);
  const make = (tag, more = {}, ...inside) => { const e = Object.assign(document.createElement(tag), more); e.append(...inside); return e; };
  const rupees = (v) => `₹${Math.round(v).toLocaleString("en-IN")}`, plain = (v) => v.toLocaleString("en-IN", { maximumFractionDigits: v < 1 ? 4 : 2 });
  const NAMES = { brick: "Walls", floor: "Floor", paint: "Paint inside", plaster: "Plaster" };
  let last = null, turn = 0, later = 0; // the figure in the bar
  let book = null, listed = "", typed = "", used = [], before = null, asked = 0, timer = 0, open = false;
  const wish = () => ((plan.figures ||= {}).cost ||= {}); // kept with the other figures of the project

  const named = () => wish().book || "ahmedabad-2023-24";
  // The list shows the rates of this estimate, or what was searched for: a book holds up to 1,300.
  async function rates(body, id = named()) {
    if (body) body instanceof FormData ? body.append("book", id) : (body.book = id);
    if (body instanceof FormData) return (book = await (await call("/api/cost/rates/file", body)).json());
    let reply; try { reply = await fetch(body ? "/api/cost/rates" : `/api/cost/rates?${new URLSearchParams({ book: id, ...(typed || !used.length || id !== named() ? { words: typed } : { codes: used.join() }) })}`, body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); } catch { throw new Error("Could not reach the server. Check that it is running."); }
    const got = await reply.json().catch(() => ({})); if (!reply.ok) throw new Error(typeof got.detail === "string" ? got.detail : "The rates could not be read.");
    return (book = got);
  }
  function choices() {
    const put = (name, value) => { wish()[name] = value; Edit.keep?.(); work(); };
    const lists = Object.entries(book.choices).map(([name, list]) => {
      const box = make("select", {}, ...Object.entries(list).map(([v, t]) => new Option(t, v, false, v === wish()[name]))); box.onchange = () => put(name, box.value);
      return make("label", {}, NAMES[name], box);
    });
    const gst = make("input", { type: "number", min: 0, max: 50, step: "any", value: wish().gst ?? book.gst }); gst.onchange = () => gst.reportValidity() && put("gst", +gst.value);
    const ground = make("select", {}, new Option("Yes", "1"), new Option("No", "", false, wish().ground === false)); ground.onchange = () => put("ground", !!ground.value);
    const which = make("select", {}, ...book.books.filter((b) => b.floors).map((b) => new Option(b.name, b.id, false, b.id === named()))); which.onchange = () => { listed = ""; before = null; put("book", which.value); };
    $("wishes").replaceChildren(make("label", {}, "Rate book", which), ...lists, make("label", {}, "GST, %", gst), make("label", {}, "On the ground", ground));
  }
  async function list() {
    const at = listed || named(), got = book;
    const again = async (body) => { try { await rates(body, at); if (body && at === named()) work(); await rates(null, at); await list(); } catch (e) { say(e.message); } };
    const rows = got.items.map((r) => {
      const input = make("input", { type: "number", min: 0, step: "any", value: r.rate, ariaLabel: `Rate of ${r.text}`, title: r.source });
      input.onchange = () => input.reportValidity() && again({ items: { [r.code]: input.value === "" ? null : +input.value } });
      const back = make("button", { type: "button", textContent: `Book: ${plain(r.printed)}`, title: "Back to the rate of the book" }); back.onclick = () => { input.value = ""; input.onchange(); };
      return make("tr", { className: r.own ? "own" : "" }, make("td", {}, r.text, make("small", { textContent: `${r.code}, per ${r.unit}` }), r.doubt ? make("small", { className: "doubt", textContent: `${r.doubt}.` }) : ""), make("td", {}, input, r.own ? back : ""));
    });
    const which = make("select", { ariaLabel: "Rate book to look in" }, ...got.books.map((b) => new Option(b.name, b.id, false, b.id === at))); which.onchange = () => { listed = which.value; again(); };
    const find = make("input", { type: "search", value: typed, placeholder: `Search all ${got.all.toLocaleString("en-IN")} rates`, ariaLabel: "Search the rates" });
    let wait = 0; find.oninput = () => { clearTimeout(wait); wait = setTimeout(async () => { typed = find.value.trim(); await again(); const f = $("myrates").querySelector("input[type=search]"); f.focus(); f.setSelectionRange(f.value.length, f.value.length); }, 300); };
    const said = !got.items.length ? "No rate has all these words." : got.count > got.items.length ? `The first ${got.items.length} of ${got.count.toLocaleString("en-IN")}. Type more words to find yours.` : typed ? `${got.count} found.` : used.length && at === named() ? "The rates of this estimate." : "";
    $("myrates").querySelector("div").replaceChildren(which, find, make("p", { className: "note", textContent: said }), make("table", { className: "rates" }, make("tbody", {}, ...rows)), make("p", { className: "note" }, "Source: ", make("a", { href: got.url, target: "_blank", rel: "noreferrer", textContent: got.name }), `, ${got.publisher}, ${got.tax}.`));
  }
  function show(e) {
    const out = [make("div", { className: "sum" }, make("b", { textContent: rupees(e.total) }), make("span", { textContent: `with ${plain(e.gst)}% GST${e.each ? `, ${rupees(e.each)} per sq m of floor before tax` : ""}` }))];
    if (before !== null && Math.abs(e.total - before) >= 1) out[0].append(make("span", { className: "moved", textContent: `${e.total > before ? "+" : "−"}${rupees(Math.abs(e.total - before))} since the last change` }));
    for (const [part, cost] of e.parts) {
      const rows = e.lines.filter((x) => x.part === part).map((x) => make("tr", { title: x.items.map((r) => `${r.text}: ${plain(r.rate)}. ${r.source}`).join("\n") }, make("td", {}, x.text, make("small", { textContent: `${plain(x.amount)} ${x.unit} at ${x.rate === null ? "no rate" : plain(x.rate)}${x.items.some((r) => r.own) ? ", own rate" : ""}` })), make("td", { textContent: x.cost === null ? "" : rupees(x.cost) })));
      out.push(make("details", {}, make("summary", {}, make("span", { textContent: part }), make("span", { className: "money", textContent: rupees(cost) })), make("table", { className: "lines" }, make("tbody", {}, ...rows))));
    }
    out.push(buy(e.materials), ways(e.ways));
    out.push(...e.notes.map((t) => make("p", { className: "note", textContent: t })), make("p", { className: "note", textContent: e.not_in }));
    const was = [...$("costs").querySelectorAll("details")].map((d) => d.open);
    $("costs").replaceChildren(...out); [...$("costs").querySelectorAll("details")].forEach((d, n) => { d.open = !!was[n]; });
    before = e.total;
    Project.offer($("costs"), { measured: { "building.floor_area": Math.round(e.floor_area * 10) / 10, "cost.floor": e.net }, typed: { "cost.gst": e.gst }, source: "Floor plan" });
  }
  function buy(m) { // what has to be bought, and the losses that can be changed
    const rows = m.needs.map((n) => make("tr", { title: n.how }, make("td", {}, n.name, make("small", { textContent: `${plain(n.unit === "nos" ? Math.round(n.net) : n.net)} in the work, ${plain(n.waste)}% more to buy` })), make("td", { textContent: `${plain(n.buy)} ${n.unit === "bags of 50 kg" ? "bags" : n.unit}` })));
    const fields = Object.entries(m.loss).map(([k, v]) => {
      const box = make("input", { type: "number", min: 0, max: 50, step: "any", value: v });
      box.onchange = () => { if (!box.reportValidity() || box.value === "") return; (wish().loss ||= {})[k] = +box.value; Edit.keep?.(); work(); };
      return make("label", {}, `${m.names[k]} lost, %`, box);
    });
    const tiles = m.rooms.length ? [make("p", { className: "note", textContent: `Tiles laid out in ${m.rooms.length} ${m.rooms.length === 1 ? "room" : "rooms"}: ${m.rooms.reduce((s, r) => s + r.whole, 0)} whole, ${m.rooms.reduce((s, r) => s + r.cut, 0)} to cut.` })] : [];
    return make("details", {}, make("summary", {}, make("span", { textContent: "Materials to buy" })), make("table", { className: "lines" }, make("tbody", {}, ...rows)), ...tiles, make("div", { className: "fields" }, ...fields), ...m.notes.map((t) => make("p", { className: "note", textContent: t })));
  }
  function ways(w) { // other materials, and the cheapest mix within the limits
    const put = (more) => { Object.assign(wish(), more); Edit.keep?.(); choices(); work(); }, sign = (v) => (Math.abs(v) < 0.5 ? "the same" : `${v > 0 ? "+" : "−"}${rupees(Math.abs(v))}`);
    const free = wish().free || ["brick", "plaster"], tick = (text, on, run) => { const box = make("input", { type: "checkbox", checked: on }); box.onchange = () => run(box.checked); return make("label", { className: "tick" }, box, text); };
    const may = make("div", { className: "ticks" }, make("span", { textContent: "May change" }), ...w.groups.map((g) => tick(g.title, free.includes(g.id), (on) => put({ free: on ? [...free, g.id] : free.filter((x) => x !== g.id) }))));
    const limits = make("div", { className: "ticks" }, make("span", { textContent: "Limits" }), tick("Walls no warmer than now", wish().cool !== false, (on) => put({ cool: on })), tick("Columns carry the building", !!wish().frame, (on) => put({ frame: on })));
    const names = w.changed.map((id) => w.groups.find((g) => g.id === id).options.find((o) => o.name === w.choice[id]).text.toLowerCase());
    const best = make("div", { className: "best" }, make("p", { textContent: names.length ? `Cheapest within these limits: ${names.join(", ")}. ${rupees(w.best)} in all.` : "Within these limits nothing is cheaper than what you have." }));
    if (names.length) { const use = make("button", { type: "button", className: "primary", textContent: "Use it" }); use.onclick = () => put(w.choice); best.append(use); }
    const rows = w.groups.flatMap((g) => [make("tr", { className: "head" }, make("th", { colSpan: 2, textContent: g.title })), ...g.options.map((o) => {
      const now = o.name === (wish()[g.id] || Object.keys(book.choices[g.id])[0]), use = make("button", { type: "button", textContent: "Use", ariaLabel: `Use ${o.text}` }); use.onclick = () => put({ [g.id]: o.name });
      const facts = [o.u === null ? "" : `U ${o.u.toFixed(2)}, ${o.weight} kg per sq m.`, o.why, o.know].filter(Boolean).join(" ");
      return make("tr", { className: now ? "now" : o.allowed ? "" : "out" }, make("td", {}, o.text, facts ? make("small", { textContent: facts }) : ""), make("td", {}, now ? "in use" : sign(o.more), now ? "" : use));
    })]);
    return make("details", { className: "ways" }, make("summary", {}, make("span", { textContent: "Other materials" }), make("span", { className: "money", textContent: w.saved >= 1 ? `save ${rupees(w.saved)}` : "" })), may, limits, best, make("table", { className: "lines" }, make("tbody", {}, ...rows)), ...w.notes.map((t) => make("p", { className: "note", textContent: t })));
  }
  function form(kind = "") {
    const f = drawing();
    for (const [name, value] of [["wall_height_m", $("height").value], ["plinth_m", $("plinth").value], ["project", $("project").value], ["wish", JSON.stringify(wish())], ["kind", kind]]) f.append(name, value);
    return f;
  }
  async function work() {
    if (!open || !plan) return;
    const mine = ++asked; $("costs").classList.add("again");
    try {
      if (!book) { await rates(); choices(); }
      const got = await (await call("/api/cost/floor", form())).json();
      if (mine === asked) {
        show(got);
        const now = [...new Set(got.lines.flatMap((x) => x.items.map((r) => r.code)))].sort(), fresh = now.join() !== used.join() || book.id !== (listed || named()) || !$("myrates").querySelector("table");
        used = now; if (fresh) { await rates(null, listed || named()); await list(); }
      }
    } catch (e) { if (mine === asked) $("costs").replaceChildren(make("p", { className: "note", textContent: e.message })); }
    if (mine === asked) $("costs").classList.remove("again");
  }
  // The sum stands in the bar and follows every change, whether the panel is open or not.
  async function live() {
    const chip = $("livecost"), mine = ++turn;
    if (!plan || !mm) { chip.hidden = true; last = null; return; }
    try {
      const reply = await fetch("/api/cost/floor", { method: "POST", body: form("sum") }); if (!reply.ok) throw new Error();
      const got = await reply.json(); if (mine !== turn) return;
      const by = last === null ? 0 : got.total - last, floors = +(plan.figures?.floors) || 1;
      chip.replaceChildren(make("span", { textContent: rupees(got.total) }), Math.abs(by) >= 1 ? make("small", { className: by > 0 ? "more" : "less", textContent: `${by > 0 ? "+" : "−"}${rupees(Math.abs(by))}` }) : "");
      chip.title = `This floor with ${plain(got.gst)}% GST, by ${got.book}: walls, finishes, doors and windows.${floors > 1 ? ` ${floors} floors like it: ${rupees(got.total * floors)}.` : ""} Click for the amounts.`;
      chip.hidden = false; last = got.total;
    } catch { if (mine === turn) { chip.hidden = true; last = null; } } // no closed rooms yet: nothing to price
  }
  $("livecost").onclick = () => Studio.use("amounts");
  $("priced").onclick = (e) => busy(e.target, async () => save(await (await call("/api/cost/floor", form("xlsx"))).blob(), "-estimate.xlsx"));
  $("myrates").querySelector("input[type=file]").onchange = async (e) => {
    const f = new FormData(); f.append("file", e.target.files[0]); e.target.value = "";
    try { const got = await rates(f); work(); await rates(); await list(); say(`${got.taken} ${got.taken === 1 ? "rate was" : "rates were"} taken over. ${got.notes.join(" ")}`); } catch (err) { say(err.message); }
  };
  return {
    panel(shown) { open = shown === "amounts"; if (open) { if (book) choices(); work(); } },
    follow() { clearTimeout(timer); timer = setTimeout(work, 350); clearTimeout(later); later = setTimeout(live, 600); },
    fresh() { before = last = null; clearTimeout(later); later = setTimeout(live, 600); },
    asked: () => ({ ...wish(), height: +$("height").value, plinth: +$("plinth").value }),
  };
})();
