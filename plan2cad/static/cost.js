"use strict";
// What the open floor costs. It is worked out again after every change while the panel is open.
const Cost = (() => {
  const $ = (id) => document.getElementById(id);
  const make = (tag, more = {}, ...inside) => { const e = Object.assign(document.createElement(tag), more); e.append(...inside); return e; };
  const rupees = (v) => `₹${Math.round(v).toLocaleString("en-IN")}`, plain = (v) => v.toLocaleString("en-IN", { maximumFractionDigits: v < 1 ? 4 : 2 });
  const NAMES = { brick: "Bricks", floor: "Floor", paint: "Paint inside" };
  let book = null, before = null, asked = 0, timer = 0, open = false;
  const wish = () => ((plan.figures ||= {}).cost ||= {}); // kept with the other figures of the project

  async function rates(body) {
    if (body instanceof FormData) return (book = await (await call("/api/cost/rates/file", body)).json());
    let reply; try { reply = await fetch("/api/cost/rates", body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); } catch { throw new Error("Could not reach the server. Check that it is running."); }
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
    $("wishes").replaceChildren(...lists, make("label", {}, "GST, %", gst), make("label", {}, "On the ground", ground));
  }
  function list() {
    const rows = book.items.map((r) => {
      const input = make("input", { type: "number", min: 0, step: "any", value: r.rate, ariaLabel: `Rate of ${r.text}`, title: r.source });
      input.onchange = async () => { if (!input.reportValidity()) return; try { await rates({ items: { [r.code]: input.value === "" ? null : +input.value } }); list(); work(); } catch (e) { say(e.message); } };
      const back = make("button", { type: "button", textContent: `Book: ${plain(r.printed)}`, title: "Back to the rate of the book" }); back.onclick = () => { input.value = ""; input.onchange(); };
      return make("tr", { className: r.own ? "own" : "" }, make("td", {}, r.text, make("small", { textContent: `${r.code}, per ${r.unit}` })), make("td", {}, input, r.own ? back : ""));
    });
    $("myrates").querySelector("div").replaceChildren(make("table", { className: "rates" }, make("tbody", {}, ...rows)), make("p", { className: "note" }, "Source: ", make("a", { href: book.url, target: "_blank", rel: "noreferrer", textContent: book.name }), `, ${book.publisher}, ${book.tax}.`));
  }
  function show(e) {
    const out = [make("div", { className: "sum" }, make("b", { textContent: rupees(e.total) }), make("span", { textContent: `with ${plain(e.gst)}% GST${e.each ? `, ${rupees(e.each)} per sq m of floor before tax` : ""}` }))];
    if (before !== null && Math.abs(e.total - before) >= 1) out[0].append(make("span", { className: "moved", textContent: `${e.total > before ? "+" : "−"}${rupees(Math.abs(e.total - before))} since the last change` }));
    for (const [part, cost] of e.parts) {
      const rows = e.lines.filter((x) => x.part === part).map((x) => make("tr", { title: x.items.map((r) => `${r.text}: ${plain(r.rate)}. ${r.source}`).join("\n") }, make("td", {}, x.text, make("small", { textContent: `${plain(x.amount)} ${x.unit} at ${x.rate === null ? "no rate" : plain(x.rate)}${x.items.some((r) => r.own) ? ", own rate" : ""}` })), make("td", { textContent: x.cost === null ? "" : rupees(x.cost) })));
      out.push(make("details", {}, make("summary", {}, make("span", { textContent: part }), make("span", { className: "money", textContent: rupees(cost) })), make("table", { className: "lines" }, make("tbody", {}, ...rows))));
    }
    out.push(buy(e.materials));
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
  function form(kind = "") {
    const f = drawing();
    for (const [name, value] of [["wall_height_m", $("height").value], ["plinth_m", $("plinth").value], ["project", $("project").value], ["wish", JSON.stringify(wish())], ["kind", kind]]) f.append(name, value);
    return f;
  }
  async function work() {
    if (!open || !plan) return;
    const mine = ++asked; $("costs").classList.add("again");
    try {
      if (!book) { await rates(); choices(); list(); }
      const got = await (await call("/api/cost/floor", form())).json();
      if (mine === asked) show(got);
    } catch (e) { if (mine === asked) $("costs").replaceChildren(make("p", { className: "note", textContent: e.message })); }
    if (mine === asked) $("costs").classList.remove("again");
  }
  $("priced").onclick = (e) => busy(e.target, async () => save(await (await call("/api/cost/floor", form("xlsx"))).blob(), "-estimate.xlsx"));
  $("myrates").querySelector("input[type=file]").onchange = async (e) => {
    const f = new FormData(); f.append("file", e.target.files[0]); e.target.value = "";
    try { const got = await rates(f); list(); work(); say(`${got.taken} ${got.taken === 1 ? "rate was" : "rates were"} taken over. ${got.notes.join(" ")}`); } catch (err) { say(err.message); }
  };
  return {
    panel(shown) { open = shown === "amounts"; if (open) { if (book) choices(); work(); } },
    follow() { clearTimeout(timer); timer = setTimeout(work, 350); },
    fresh() { before = null; },
  };
})();
