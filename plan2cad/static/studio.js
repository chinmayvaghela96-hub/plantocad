"use strict";
// The room around the drawing, the same on every page: the scale one is at, the tools that belong to it,
// one line to say or find anything, one card at a time, the thread of changes, and how things move.
// A page says with Studio.start() which scales it shows and what it can do; the rest leads to other pages.
const Studio = (() => {
  const { TOOLS, SCALES, ICONS } = Work, LAST = SCALES.length - 1;
  const by = (id) => document.getElementById(id), root = document.documentElement;
  const make = (tag, more = {}, ...inside) => { const e = Object.assign(document.createElement(tag), more); e.append(...inside); return e; };
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v)), mix = (a, b, t) => a + (b - a) * t;
  const calm = matchMedia("(prefers-reduced-motion: reduce)"), narrow = matchMedia("(max-width: 760px)");
  const kept = {
    get(k, other) { try { return JSON.parse(localStorage.getItem(`p2c.${k}`)) ?? other; } catch { return other; } },
    set(k, v) { try { localStorage.setItem(`p2c.${k}`, JSON.stringify(v)); } catch { /* a full or closed store only forgets */ } },
  };
  const mask = (name) => `url("data:image/svg+xml,${encodeURIComponent(`<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='#000' stroke-width='1.75' stroke-linecap='round' stroke-linejoin='round'><path d='${ICONS[name] || ICONS.spare}'/></svg>`)}")`;
  function icon(e, name) { e.dataset.icon = name; e.style.setProperty("--icon", mask(name)); return e; } // text set later leaves it alone
  const button = (text, name, work, more = {}) => { const b = make("button", { type: "button", onclick: work, ...more }, text); if (name) icon(b, name); return b; };

  // ---- how things move ---------------------------------------------------------------------------
  // One clock for the whole page. A spring can be sent somewhere else at any instant and keeps its speed.
  class Spring {
    constructor(x = 0, w = 20) { this.w = w; this.cut(x); }
    cut(x) { this.x = this.aim = x; this.v = 0; return this; }
    to(x) { this.aim = x; return this; }
    step(dt, still) {
      if (this.x === this.aim && !this.v) return false;
      const d = this.x - this.aim, c = this.v + this.w * d, k = Math.exp(-this.w * dt);
      this.x = this.aim + (d + c * dt) * k; this.v = (this.v - this.w * c * dt) * k;
      if (still || (Math.abs(this.x - this.aim) < 1e-4 * Math.max(1, Math.abs(this.aim)) && Math.abs(this.v) < 2e-3 * Math.max(1, Math.abs(this.aim)))) this.cut(this.aim);
      return true;
    }
  }
  const movers = new Set(); let beat = 0, last = 0;
  function run(work) { movers.add(work); if (!beat) { last = performance.now(); beat = requestAnimationFrame(tick); } }
  function tick(t) {
    beat = 0; const dt = clamp((t - last) / 1000, 0.001, 0.05); last = t;
    for (const work of [...movers]) if (work(dt, calm.matches) === false) movers.delete(work);
    if (movers.size && !beat) beat = requestAnimationFrame(tick);
  }
  // Takes a view { x, y, k } to another one: the size on a logarithmic way, the place with it.
  function glider(read, write) {
    const t = new Spring(1, 9); let from = null, to = null;
    const step = (dt, still) => {
      if (!to) return false;
      t.step(dt, still); const k = from.k * (to.k / from.k) ** t.x, near = Math.abs(to.k / from.k - 1) < 1e-3;
      // The point that stays still on the screen during a zoom, so that nothing swings about.
      const s = near ? t.x : (1 / from.k - 1 / k) / (1 / from.k - 1 / to.k);
      write({ x: mix(from.x, to.x, s), y: mix(from.y, to.y, s), k });
      if (t.x === 1 && !t.v) { to = null; return false; }
    };
    return { to(next, now = false) { if (now || calm.matches) { to = null; write(next); return; } const v = to ? clamp(t.v, 0, 4) : 0; from = read(); to = next; t.cut(0).to(1); t.v = v; run(step); }, stop() { to = null; }, get moving() { return !!to; }, get aim() { return to; } };
  }

  // ---- the light ---------------------------------------------------------------------------------
  const lit = [], bright = matchMedia("(prefers-color-scheme: light)");
  const isDay = () => root.dataset.theme === "light" || (!root.dataset.theme && bright.matches);
  function light() { const next = isDay() ? "dark" : "light"; kept.set("light", next); root.dataset.theme = next; relight(); }
  function relight() { const b = by("lamp"); if (b) { icon(b, isDay() ? "moon" : "sun"); b.title = b.ariaLabel = isDay() ? "Dark (L)" : "Light (L)"; } ticks(); for (const f of lit) f(isDay()); thread(); }
  bright.addEventListener("change", relight);

  // ---- work that can be opened again -------------------------------------------------------------
  // Every tool leaves what it was given here, with a small picture. It never leaves this browser.
  const shelf = (mode, work) => new Promise((done, fail) => {
    const ask = indexedDB.open("plan2cad-shelf", 1);
    ask.onupgradeneeded = () => ask.result.createObjectStore("work", { keyPath: "id" });
    ask.onerror = () => fail(ask.error);
    ask.onsuccess = () => { const job = ask.result.transaction("work", mode), got = work(job.objectStore("work")); job.oncomplete = () => { ask.result.close(); done(got?.result); }; job.onerror = job.onabort = () => { ask.result.close(); fail(job.error); }; };
  });
  const LEFT = 24; let past = [];
  async function keep(entry) {
    try {
      await shelf("readwrite", (s) => s.put({ when: Date.now(), page: location.pathname, ...entry, id: `${location.pathname} ${entry.name}` }));
      const rows = await shelf("readonly", (s) => s.getAll());
      for (const r of rows.sort((a, b) => b.when - a.when).slice(LEFT)) await shelf("readwrite", (s) => s.delete(r.id));
      past = rows.slice(0, LEFT);
    } catch { /* without a store the page works all the same */ }
  }
  const fetchOne = (id) => shelf("readonly", (s) => s.get(id)).catch(() => null);
  function asked() { // the work this page was opened for, from its address
    const m = /^#work=(.*)$/.exec(location.hash); if (!m) return null;
    window.history.replaceState(null, "", location.pathname); return fetchOne(decodeURIComponent(m[1]));
  }
  const ago = (when) => { const m = Math.round((Date.now() - when) / 60000); return m < 60 ? `${Math.max(1, m)} min ago` : m < 2880 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} days ago`; };
  function picture(canvas, wide = 224, high = 108) { // a small picture of what a canvas shows
    const c = make("canvas", { width: wide, height: high }), w = canvas.width, h = canvas.height; if (!w || !h) return "";
    const k = Math.max(wide / w, high / h), pen = c.getContext("2d"); pen.drawImage(canvas, (wide - w * k) / 2, (high - h * k) / 2, w * k, h * k);
    try { return c.toDataURL("image/webp", 0.8); } catch { return ""; } // a map of another server may not be copied
  }

  // ---- the card: one at a time, beside the thing it is about ----------------------------------------
  let config = { levels: [0], level: 0, own: {} }, level = 0, shown = "", seat = null;
  const dockX = new Spring(0, 16), dockY = new Spring(0, 16);
  const side = () => by("side"), panels = () => [...document.querySelectorAll("#side [data-panel]")];
  const has = (p, name) => p.dataset.panel.split(" ").includes(name);
  function show(panel, more = {}) {
    if (panel && !panels().some((p) => has(p, panel))) return;
    const was = shown; shown = panel || "";
    for (const p of panels()) p.classList.toggle("open", !!panel && has(p, panel));
    const box = side(); box.classList.toggle("shown", !!panel); box.dataset.showing = shown; seat = more.at || null;
    document.body.classList.toggle("carded", !!panel); document.body.classList.toggle("docked", !!panel && !seat);
    if (panel && was !== panel) { box.scrollTop = 0; box.classList.remove("in"); void box.offsetWidth; box.classList.add("in"); }
    place(!was); hand(); config.onpanel?.(shown, was);
  }
  function place(now = false) { // at the thing it belongs to, or at the left
    const box = side(); if (!box || narrow.matches || !shown) { if (box) box.style.transform = ""; return; }
    const W = innerWidth, H = innerHeight, w = box.offsetWidth, h = box.offsetHeight, under = Math.max(76, H - h - 124);
    let x = 24, y = clamp(H * 0.5 - h / 2, Math.min(168, under), under); const spot = seat?.();
    if (spot) { const gap = Math.max(26, spot.half + 22), R = W - 166; x = spot.x + gap; if (x + w > R) x = spot.x - gap - w; if (x < 24) x = spot.x > W / 2 ? 24 : R - w; y = clamp(spot.y - h / 2, 76, under); if (x < 260 && y < 168) y = Math.min(168, under); }
    for (const [s, v] of [[dockX, x], [dockY, y]]) now || calm.matches ? s.cut(v) : s.to(v);
    const put = () => { box.style.transform = `translate3d(${dockX.x.toFixed(1)}px,${dockY.x.toFixed(1)}px,0)`; }; put();
    run((dt, still) => { const a = dockX.step(dt, still), b = dockY.step(dt, still); put(); return a || b; });
  }
  function free() { // how much of each side of the drawing is covered, for fitting it in
    const W = innerWidth, H = innerHeight, box = side();
    if (narrow.matches) return { left: 14, right: 14, top: 96, bottom: shown && box?.offsetHeight ? Math.min(H * 0.6, box.offsetHeight + 176) : 176 };
    const open = shown && !seat && box?.offsetWidth ? box.offsetWidth + 50 : 0;
    return { left: Math.max(W > 1100 ? (config.paper ? 270 : 90) : 40, open), right: 184, top: 96, bottom: 130 };
  }

  // ---- the scale one is at --------------------------------------------------------------------------
  const here = (n) => config.levels.includes(n);
  function go(n, more = {}) { // to a scale of this page, or to what there is to do at that scale elsewhere
    if (!here(n)) return near(n);
    shut(); enter(n); config.ongo?.(n, more);
  }
  function enter(n) {
    const was = level; level = n; const box = by("where");
    if (was !== n || !box.dataset.on) { box.dataset.on = 1; box.className = ""; void box.offsetWidth; box.className = n >= was ? "up" : "down"; }
    title(); hand(was !== n); gauge();
    if (was !== n) config.onlevel?.(n, was);
  }
  function title() {
    const box = by("where"); if (!box) return; const t = config.title?.(level) || {}, set = (e, text) => { if (e.textContent !== text) e.textContent = text; };
    set(box.querySelector("h1"), t.name || SCALES[level].name); set(box.querySelector("p"), t.line ?? SCALES[level].line);
  }

  // ---- the hand: what one can do here ----------------------------------------------------------------
  // A tool is an id of the table (its work comes from config.own), or an object of its own.
  function tool(t) {
    const o = typeof t === "string" ? { id: t } : t, d = TOOLS[o.id] || {}, wire = o.wire && by(o.wire);
    return { label: d.label, name: d.name, icon: d.icon, key: d.key, work: wire ? () => wire.click() : () => use(o.id), on: wire?.hasAttribute("aria-pressed") ? wire.getAttribute("aria-pressed") === "true" : config.active?.(o.id), off: wire ? wire.disabled : config.blocked?.(o.id), gone: wire?.hidden, away: !wire && !o.work && !config.own[o.id] && o.id !== "recent", ...o };
  }
  const handy = () => (config.bar?.[level] || SCALES[level].tools.slice(0, 7)).map(tool).filter((t) => !t.gone);
  let handing = 0;
  function hand(fresh) { // asked for as often as one likes, done once
    if (fresh) return hold(true); if (!handing) handing = requestAnimationFrame(() => { handing = 0; hold(false); });
  }
  function hold(fresh) {
    const nav = by("tools"); if (!nav) return; const list = handy(), old = [...nav.children].slice(0, -1);
    if (fresh) { nav.className = ""; void nav.offsetWidth; nav.className = "new"; nav.scrollLeft = 0; }
    list.forEach((t, n) => {
      let b = old[n]; if (!b) { b = make("button", { type: "button" }, make("span")); nav.lastChild.before(b); }
      if (b.firstChild.textContent !== t.label) b.firstChild.textContent = t.label; b.title = t.key ? `${t.name || t.label} (${t.key})` : t.name || t.label; b.onclick = t.work; b.disabled = !!t.off; b.style.setProperty("--n", n);
      if (b.dataset.icon !== t.icon) icon(b, t.icon); b.classList.toggle("away", !!t.away);
      if (t.count) b.dataset.count = t.count; else delete b.dataset.count;
      if (t.on === undefined) b.removeAttribute("aria-pressed"); else b.setAttribute("aria-pressed", !!t.on);
    });
    for (const b of old.slice(list.length)) b.remove();
    nav.lastChild.style.setProperty("--n", list.length);
    const look = by("points"), n = config.count?.(); if (look && n) { look.hidden = false; look.querySelector("span").textContent = n.label; look.classList.toggle("done", !!n.done); look.classList.toggle("open", !!n.open); look.onclick = n.work; } else if (look) look.hidden = true;
    const input = by("saytext"), hint = config.hints?.[level]; if (input && hint && input.placeholder !== hint) input.placeholder = hint;
  }
  function use(id) { // a tool, wherever it lives
    const t = TOOLS[id]; shut();
    if (config.own[id]) return config.own[id]();
    if (id === "recent") return recent();
    if (!t?.page || t.page === location.pathname) return;
    travel(`${t.page}${["/plan", "/roads"].includes(t.page) ? `#do=${id}` : ""}`, SCALES.findIndex((s) => s.tools.includes(id)));
  }
  function wish() { const m = /^#do=(\w+)$/.exec(location.hash); if (m) window.history.replaceState(null, "", location.pathname); return m && TOOLS[m[1]] ? m[1] : null; }

  // ---- all tools of a scale, in a list beside the rule or above the bar --------------------------------
  let sheet = null;
  function shut() { if (sheet) { sheet.remove(); sheet = null; } }
  function row(t) {
    const d = TOOLS[t.id] || {}, b = button("", "", () => { shut(); t.work(); }, { className: "tool", disabled: !!t.off });
    b.append(d.pic ? make("img", { src: `/static/examples/${d.pic}.svg`, alt: "", width: 80, height: 50, loading: "lazy" }) : icon(make("i"), t.icon), make("b", { textContent: t.name || t.label }), make("small", { textContent: d.text || t.text || "" }));
    return b;
  }
  function board(key, heading, lines, from, up) { // a list of tools by the thing that was pressed
    const same = sheet?.dataset.key === key; shut(); if (same) return;
    sheet = make("div", { id: "near", role: "dialog", ariaLabel: heading }, make("h2", { textContent: heading }), ...lines); sheet.dataset.key = key; document.body.append(sheet);
    if (!narrow.matches && from) {
      const r = from.getBoundingClientRect(), w = sheet.offsetWidth, h = sheet.offsetHeight;
      if (up) { sheet.style.left = `${clamp(r.left + r.width / 2 - w / 2, 16, innerWidth - w - 16)}px`; sheet.style[r.top > innerHeight / 2 ? "bottom" : "top"] = `${r.top > innerHeight / 2 ? innerHeight - r.top + 14 : r.bottom + 8}px`; } else { sheet.style.right = `${innerWidth - r.left + 6}px`; sheet.style.top = `${clamp(r.top + r.height / 2 - h / 2, 14, Math.max(14, innerHeight - h - 14))}px`; }
    }
    sheet.querySelector("button:not(:disabled)")?.focus({ preventScroll: true });
  }
  function near(n, from = by("rule")?.querySelectorAll("li button")[n]) {
    const s = SCALES[n], known = past.map((p) => p.page), rank = (id) => { const i = known.indexOf(TOOLS[id].page); return i < 0 ? 99 : i; }; // what was used last comes first
    const list = [...s.tools].sort((a, b) => (["/plan", location.pathname].includes(TOOLS[a].page) || ["/plan", location.pathname].includes(TOOLS[b].page) ? 0 : rank(a) - rank(b))).map(tool);
    board(`s${n}`, s.name, [make("p", { textContent: s.line }), ...list.map(row), ...(location.pathname === "/" ? [] : [button(`See ${s.name.toLowerCase()} in the example project`, "place", () => travel(`/#at=${n}`, n), { className: "tool plain" })])], from, from?.closest("#hand"));
  }

  // ---- the line: say it, or find it ----------------------------------------------------------------------
  function match(q, text) {
    text = text.toLowerCase(); q = q.trim().toLowerCase(); if (!q) return 0;
    const at = text.indexOf(q); if (at >= 0) return 1000 - at + (at === 0 || text[at - 1] === " " ? 200 : 0);
    const words = q.split(/\s+/).filter((w) => w.length > 2 && text.includes(w)).length; return words ? 300 * words / q.split(/\s+/).length : -1;
  }
  let answers = null, rows = [], pick = -1, saying = false;
  function mark() { [...answers.querySelectorAll("button")].forEach((b, i) => { b.classList.toggle("on", i === pick); b.setAttribute("aria-selected", i === pick); }); }
  function listen() {
    const q = by("saytext").value.trim(), can = config.say?.(q) || null; rows = []; let intro = "";
    if (!q) {
      intro = can ? can.intro : "Type the name of a tool, a place or a file type.";
      for (const t of (can?.examples || []).slice(0, 4)) rows.push({ name: t, icon: "type", stay: true, work: () => { by("saytext").value = t; by("saytext").focus(); listen(); } });
      if (!rows.length) for (const t of handy().slice(0, 5)) rows.push({ name: t.name || t.label, icon: t.icon, work: t.work, small: t.key || "" });
    } else {
      const found = [];
      for (const [id, t] of Object.entries(TOOLS)) {
        const s = Math.max(match(q, t.label) + 8, match(q, t.name), match(q, t.words || "") - 130, match(q, t.text || "") - 280), at = SCALES.findIndex((x) => x.tools.includes(id));
        if (s > 100 && at >= 0) found.push({ s: s + (here(at) ? 12 : 0), name: t.name, icon: t.icon, small: SCALES[here(at) ? Math.max(at, 0) : at].name, work: () => use(id) });
      }
      SCALES.forEach((x, n) => { const s = match(q, x.name) + 60; if (s > 1000) found.push({ s, name: `Go to ${x.name.toLowerCase()}`, icon: "place", small: String(n + 1), work: () => go(n) }); });
      for (const r of config.find?.(q) || []) { const s = match(q, r.name) + (r.lift || 0); if (s > 100) found.push({ ...r, s, small: r.where }); }
      for (const p of past) { const s = match(q, p.name) - 60; if (s > 700) found.push({ s, name: p.name, icon: "history", small: ago(p.when), work: () => { location.href = `${p.page}#work=${encodeURIComponent(p.id)}`; } }); }
      found.sort((a, b) => b.s - a.s); const sure = found[0]?.s > 1190 && q.split(/\s+/).length < 4;
      const line = can?.ok ? [{ name: `“${q}”`, icon: "type", small: can.small || "Say it", say: true }] : [];
      rows = sure ? [...found.slice(0, 6), ...line] : [...line, ...found.filter((r) => !line.length || r.s > 600).slice(0, 6)];
      if (!rows.length) intro = "Nothing by that name. Try another word, such as “scale”, “parking” or “excel”.";
    }
    answers.replaceChildren(...(intro ? [make("p", { textContent: intro })] : []), ...rows.map((r) => { const b = button(r.name, r.icon, () => choose(r), { role: "option", tabIndex: -1 }); if (r.small) b.append(make("small", { textContent: r.small })); return b; }));
    answers.hidden = false; pick = q && rows.length ? 0 : -1; mark();
  }
  function choose(r) {
    if (r.stay) return r.work(); quiet();
    if (r.say) { saying = true; by("say").requestSubmit(); saying = false; return; }
    by("saytext").value = ""; by("saytext").blur(); r.work();
  }
  function quiet() { if (answers) answers.hidden = true; pick = -1; }
  function find(first) { shut(); const input = by("saytext"); if (first !== undefined) input.value = first; input.focus(); input.select(); listen(); }
  function buildHand() {
    const form = by("say") || make("form", { id: "say" }), input = by("saytext") || form.appendChild(make("input", { id: "saytext" }));
    Object.assign(form, { autocomplete: "off", noValidate: true }); form.classList.add("line");
    Object.assign(input, { type: "text", autocomplete: "off", spellcheck: false, ariaLabel: "Say what you want, or find a tool", title: "Ctrl K" }); input.setAttribute("enterkeyhint", "go"); if (!input.placeholder) input.placeholder = "Find a tool";
    form.replaceChildren(icon(make("i"), "say"), input);
    answers = make("div", { id: "answers", role: "listbox", ariaLabel: "Answers", hidden: true });
    const more = button("All", "more", (e) => near(level, e.currentTarget), { id: "more-tools", title: "All tools of this scale" }); more.replaceChildren(make("span", { textContent: "All tools" }));
    const box = make("div", { id: "hand" }, answers, make("div", { id: "bar" }, make("div", { id: "tools", role: "toolbar", ariaLabel: "Tools for this scale" }, more), form));
    document.body.append(box);
    box.addEventListener("submit", (e) => { // the line with the light on it is what Enter does
      if (saying) return; const r = rows[Math.max(0, pick)], open = !answers.hidden;
      if (open && r && !r.say) { e.preventDefault(); e.stopPropagation(); return choose(r); }
      if (!config.say) { e.preventDefault(); e.stopPropagation(); } quiet();
    }, true);
    input.addEventListener("input", listen); input.addEventListener("focus", listen); input.addEventListener("click", () => answers.hidden && listen());
    input.addEventListener("blur", () => setTimeout(() => { if (document.activeElement !== input) quiet(); }, 140));
    answers.addEventListener("pointerdown", (e) => e.preventDefault());
    input.addEventListener("keydown", (e) => {
      const n = rows.length, d = { ArrowDown: 1, ArrowUp: -1 }[e.key];
      if (d && !answers.hidden && n && (input.value.trim() || pick >= 0 || d > 0)) { e.preventDefault(); e.stopImmediatePropagation(); pick = (pick + d + n) % n; mark(); answers.querySelectorAll("button")[pick].scrollIntoView({ block: "nearest" }); }
      if (e.key === "Escape") { e.stopPropagation(); quiet(); input.blur(); document.querySelector("#stage canvas:not([hidden])")?.focus({ preventScroll: true }); }
    }, true);
  }
  async function recent() {
    const all = await shelf("readonly", (s) => s.getAll()).catch(() => []), projects = (await config.projects?.()) || [];
    const box = make("dialog", { className: "sheet" }, make("div", { className: "heading" }, make("h2", { textContent: "Recent work" }), button("", "close", () => box.close(), { ariaLabel: "Close", className: "x" })));
    const list = [...projects, ...all.map((r) => ({ name: r.name, when: r.when, pic: r.pic, about: Object.values(TOOLS).find((t) => t.page === r.page)?.name, work: () => { location.href = `${r.page}#work=${encodeURIComponent(r.id)}`; }, drop: () => shelf("readwrite", (s) => s.delete(r.id)) }))].sort((a, b) => b.when - a.when);
    box.append(list.length ? make("ul", { className: "recent" }, ...list.map((r) => { const li = make("li", {}, make("button", { type: "button", onclick: () => { box.close(); r.work(); } }, r.pic ? make("img", { src: r.pic, alt: "" }) : make("i"), make("b", { textContent: r.name }), make("small", { textContent: [r.about, ago(r.when)].filter(Boolean).join(", ") })), button("", "trash", async () => { await r.drop(); li.remove(); past = past.filter((p) => p.name !== r.name); }, { ariaLabel: `Remove ${r.name}`, title: "Remove from this list" })); return li; })) : make("p", { textContent: "Nothing yet. What you open is kept here, on this computer only." }));
    document.body.append(box); box.onclose = () => box.remove(); box.onclick = (e) => { if (e.target === box) box.close(); }; box.showModal();
  }

  // ---- the thread: every change, to pull back and forth ------------------------------------------------
  let steps = null, pull = null;
  const spot = (i, n) => clamp(100 * (i + 0.5) / Math.max(8, n), 2, 98);
  function thread() {
    const foot = by("thread"); if (!foot) return; steps = config.trail?.() || null;
    const n = steps?.list.length || 0; foot.hidden = n < 2; document.body.classList.toggle("threaded", n >= 2); if (n < 2) return;
    foot.firstChild.replaceChildren(...steps.list.map((s, i) => {
      const li = make("li", { className: [i === steps.at ? "now" : i > steps.at ? "later" : "", spot(i, n) > 85 ? "right" : "", s.named ? "named" : ""].join(" ") }); li.style.left = `${spot(i, n)}%`;
      const b = make("button", { type: "button", ariaLabel: `${s.text}${i === steps.at ? ", now" : ""}`, onclick: () => { if (!foot.skip) steps.go(s.id); } }), tip = make("span", {}, make("em", { textContent: s.text }));
      const fill = () => { if (tip.childNodes.length < 2 && s.pic) tip.prepend(s.pic()); }; b.onpointerenter = b.onfocus = fill; li.fill = fill; li.append(b, tip); return li;
    }));
  }
  function buildThread() {
    const foot = make("nav", { id: "thread", ariaLabel: "History", hidden: true }, make("ol")); document.body.append(foot);
    const at = (e) => { const r = foot.getBoundingClientRect(), n = steps.list.length; return Math.round(clamp((e.clientX - r.left) / r.width * Math.max(8, n) - 0.5, 0, n - 1)); };
    foot.addEventListener("pointerdown", (e) => { if (steps) pull = { x: e.clientX, on: false }; });
    foot.addEventListener("pointermove", (e) => {
      if (!pull) return; if (!pull.on) { if (Math.abs(e.clientX - pull.x) < 6) return; pull.on = true; foot.setPointerCapture(e.pointerId); foot.classList.add("pull"); steps.scrub?.(true); }
      const i = at(e); if (i !== pull.i) { pull.i = i; [...foot.firstChild.children].forEach((li, k) => { li.classList.toggle("now", k === i); li.classList.toggle("later", k > i); }); foot.firstChild.children[i].fill(); steps.go(steps.list[i].id); }
    });
    const end = () => { if (!pull) return; const was = pull; pull = null; foot.classList.remove("pull"); if (was.on) { steps.scrub?.(false); foot.skip = true; setTimeout(() => { foot.skip = false; thread(); }, 60); } };
    foot.addEventListener("pointerup", end); foot.addEventListener("pointercancel", end);
  }

  // ---- the wheel: the same tools, at the pointer, for a hand that knows them -----------------------------
  function wheel(canvas, choices) {
    let ring = null, timer = 0, from = null, best = -1;
    const end = () => { clearTimeout(timer); ring?.remove(); ring = null; best = -1; };
    const aim = (x, y) => { if (!ring) return; const dx = x - from[0], dy = y - from[1], n = ring.children.length; best = Math.hypot(dx, dy) < 26 ? -1 : Math.round(((Math.atan2(dy, dx) + Math.PI / 2) / (2 * Math.PI) * n + n)) % n; [...ring.children].forEach((b, i) => b.classList.toggle("at", i === best)); };
    function up(x, y) {
      const list = choices(x, y).slice(0, 8); if (list.length < 2) return;
      end(); ring = make("div", { id: "wheel", role: "menu" }); const R = narrow.matches ? 104 : 118, Q = R * 0.74;
      ring.style.left = `${clamp(x, R + 40, innerWidth - R - 40)}px`; ring.style.top = `${clamp(y, Q + 30, innerHeight - Q - 30)}px`; from = [parseFloat(ring.style.left), parseFloat(ring.style.top)];
      list.forEach((c, n) => { const a = n / list.length * 2 * Math.PI - Math.PI / 2, b = button(c.label, c.icon, () => { end(); c.work(); }, { role: "menuitem", title: c.name || c.label, disabled: !!c.off }); b.style.cssText += `;left:${(Math.cos(a) * R).toFixed(1)}px;top:${(Math.sin(a) * Q).toFixed(1)}px;--x:${(Math.cos(a) * R).toFixed(1)}px;--y:${(Math.sin(a) * Q).toFixed(1)}px;--n:${n}`; ring.append(b); });
      document.body.append(ring); ring.querySelector("button:not(:disabled)")?.focus({ preventScroll: true });
      setTimeout(() => addEventListener("pointerdown", away, { capture: true }), 0);
    }
    const away = (e) => { if (ring && !ring.contains(e.target)) { e.stopPropagation(); e.preventDefault(); end(); } if (!ring) removeEventListener("pointerdown", away, { capture: true }); };
    let turned = 0; // in the model the right button also turns: only a press without a turn opens the wheel
    canvas.addEventListener("contextmenu", (e) => { e.preventDefault(); if (!ring && turned < 5) up(e.clientX, e.clientY); });
    canvas.addEventListener("pointerdown", (e) => { turned = 0; from = [e.clientX, e.clientY]; if (e.button || !e.isPrimary) { clearTimeout(timer); return; } const [x, y] = from; timer = setTimeout(() => { timer = setTimeout(() => { if (turned > 2) return; config.onhold?.(); up(x, y); }, 40); }, 450); /* twice: on a busy computer the movement itself may arrive late */ });
    canvas.addEventListener("pointermove", (e) => { if (ring) return aim(e.clientX, e.clientY); if (from && e.buttons) turned = Math.max(turned, Math.hypot(e.clientX - from[0], e.clientY - from[1])); if (turned > (e.pointerType === "mouse" ? 2 : 6)) clearTimeout(timer); });
    canvas.addEventListener("pointerup", () => { clearTimeout(timer); if (ring && best >= 0) ring.children[best].click(); });
    canvas.addEventListener("pointercancel", () => clearTimeout(timer));
    addEventListener("keydown", (e) => {
      if (!ring) return; const list = [...ring.children], at = list.indexOf(document.activeElement);
      if (e.key === "Escape") { e.stopImmediatePropagation(); end(); canvas.focus({ preventScroll: true }); }
      const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key]; if (step) { e.preventDefault(); e.stopImmediatePropagation(); list[(at + step + list.length) % list.length].focus(); }
    }, true);
  }

  // ---- the scale rule: where one is ------------------------------------------------------------------------
  // The needle is the true scale on the screen: 1:50 there is 1:50 on paper.
  const MM = 25.4 / 96; let lens = null, ticks = () => {}, gauge = () => {}; // MM: one point of the screen, as browsers count it
  const stops = () => (lens?.stops?.() || []).filter(([, mm]) => mm > 0).sort((a, b) => a[0] - b[0]);
  function toU(mm) { // the place on the rule of a scale, by the scales this page is shown at
    const s = stops(); if (!mm || !s.length) return level; if (s.length === 1) return clamp(s[0][0] - Math.log(mm / s[0][1]) * 0.5, Math.max(0, s[0][0] - 0.8), Math.min(LAST, s[0][0] + 0.8));
    let i = 0; while (i < s.length - 2 && mm < s[i + 1][1]) i++; const [a, b] = [s[i], s[i + 1]], f = Math.log(mm / a[1]) / Math.log(b[1] / a[1]); return clamp(a[0] + (b[0] - a[0]) * f, Math.max(0, s[0][0] - 0.45), Math.min(LAST, s.at(-1)[0] + 0.45));
  }
  function toMm(u) { const s = stops(); if (s.length < 2) return s[0]?.[1] * Math.exp(2 * (s[0]?.[0] - u)); let i = 0; while (i < s.length - 2 && u > s[i + 1][0]) i++; const [a, b] = [s[i], s[i + 1]]; return a[1] * (b[1] / a[1]) ** ((u - a[0]) / (b[0] - a[0])); }
  const nice = (n) => { const p = 10 ** Math.max(0, Math.floor(Math.log10(n)) - 1); return Math.round(n / p) * p; };
  function buildRule() {
    const needle = make("div", { id: "needle", role: "slider", tabIndex: 0, ariaLabel: "Scale", ariaValueMin: 0, ariaValueMax: LAST }, make("output")), canvas = make("canvas", { id: "ticks" }), names = make("ol"); canvas.setAttribute("aria-hidden", "true");
    names.append(...SCALES.map((s, n) => { const li = make("li", {}, button(s.name, "", (e) => (here(n) ? go(n) : near(n, e.currentTarget)), { title: `${s.name} (${n + 1}): ${s.line}`, className: here(n) ? "" : "away" })); li.style.top = `${n / LAST * 100}%`; return li; }));
    const track = make("div", { id: "track" }, canvas, names, needle), lean = by("lean"); document.body.append(make("nav", { id: "rule", ariaLabel: "Scale" }, ...(lean ? [lean] : []), track));
    const at = new Spring(level, 14); let text = "", awake = 0, last = -1;
    const small = matchMedia("(max-width:760px)"), wake = () => { track.classList.add("awake"); clearTimeout(awake); awake = setTimeout(() => track.classList.remove("awake"), 3200); }; /* on a phone the names lie on the drawing: they show only while the scale is in use */
    const put = () => { needle.style.transform = `translateY(${(at.x / LAST * track.clientHeight).toFixed(1)}px)`; };
    gauge = () => {
      const mm = lens?.read(), u = mm ? toU(mm) : level, label = mm ? `1:${nice(mm / MM).toLocaleString("en-IN")}` : "";
      if (label !== text) { text = label; needle.firstChild.textContent = label; needle.ariaValueText = `${SCALES[level].name}${label ? `, ${label}` : ""}`; } needle.ariaValueNow = u.toFixed(1);
      if (last !== level) { last = level; wake(); }
      [...names.children].forEach((li, n) => { const b = li.firstChild; if (n === level) b.setAttribute("aria-current", "true"); else b.removeAttribute("aria-current"); });
      if (mm) { at.cut(u); put(); } else { at.to(u); run((dt, still) => { const more = at.step(dt, still); put(); return more; }); }
    };
    ticks = () => { const d = Math.min(2, devicePixelRatio || 1), w = canvas.clientWidth, h = canvas.clientHeight; if (!h) return; canvas.width = w * d; canvas.height = h * d; const g = canvas.getContext("2d"); g.scale(d, d); g.fillStyle = getComputedStyle(root).getPropertyValue("--dim"); for (let i = 0; i <= 60; i++) { const l = i % 10 === 0 ? w * 0.62 : i % 5 === 0 ? w * 0.36 : w * 0.2; g.globalAlpha = i % 10 ? 0.55 : 1; g.fillRect(w - l, Math.min(h - 1, i / 60 * h), l, 1); } };
    let grab = false; const put_ = (e) => { const r = track.getBoundingClientRect(), s = stops(), u = clamp((e.clientY - r.top) / r.height * LAST, s[0][0] - 0.4, s.at(-1)[0] + 0.4); lens.write(toMm(u), true); };
    track.addEventListener("pointerdown", (e) => { const slept = small.matches && !track.classList.contains("awake") && !e.target.closest("#needle"); wake(); if (slept) { e.preventDefault(); return; } if ((e.target.closest("li") && !e.target.closest("#needle")) || !lens?.read() || !stops().length) return; e.preventDefault(); grab = true; track.setPointerCapture(e.pointerId); put_(e); });
    track.addEventListener("pointermove", (e) => { if (grab) { put_(e); wake(); } }); for (const t of ["pointerup", "pointercancel"]) track.addEventListener(t, () => { grab = false; });
    needle.addEventListener("keydown", (e) => { const d = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1, PageDown: 1, PageUp: -1 }[e.key]; if (d) { e.preventDefault(); e.stopPropagation(); go(clamp(level + d, 0, LAST)); } });
    ticks(); gauge();
  }
  function rule(next) { lens = next; gauge(); } // read: millimetres of the real world in one point of the screen, or null

  // ---- from page to page: out to the city or in to the room, as one movement ---------------------------------
  function travel(href, to = level) { // the next page comes nearer or moves away, by the scales of the two
    try { sessionStorage.setItem("p2c.way", to === level || to < 0 ? "" : to > level ? "in" : "out"); } catch { /* it then only fades */ }
    location.href = href;
  }
  addEventListener("pagereveal", (e) => { try { const w = sessionStorage.getItem("p2c.way"); sessionStorage.removeItem("p2c.way"); if (e.viewTransition && w) e.viewTransition.types?.add(w); } catch { /* it then only fades */ } });

  // ---- shown round once, and nothing but the drawing ------------------------------------------------------------
  function guide(list, n = 0) {
    let g = by("guide"); if (!g) document.body.append(g = make("div", { id: "guide", role: "status" }));
    if (n < 0 || n >= list.length) { g.remove(); document.body.classList.remove("touring"); return; }
    const [text, work] = list[n]; work?.(); document.body.classList.add("touring"); const end = n === list.length - 1;
    g.replaceChildren(make("p", { textContent: text }), make("div", { className: "acts" }, button(end ? "Start working" : "Next", "", () => guide(list, n + 1), { className: "go" }), ...(n ? [button("Back", "", () => guide(list, n - 1))] : []), ...(end ? [] : [button("Leave", "", () => guide(list, -1))])));
    g.querySelector(".go").focus({ preventScroll: true });
  }
  function alone(on = !document.body.classList.contains("alone")) { document.body.classList.toggle("alone", on); if (on && !kept.get("alone", false)) { kept.set("alone", true); config.hint?.("Only the drawing. Press H or Esc to bring the tools back."); } }
  let hushed = 0;
  function hush(on) { clearTimeout(hushed); if (on) hushed = setTimeout(() => document.body.classList.add("busy"), 120); else document.body.classList.remove("busy"); }

  // ---- in the beginning ----------------------------------------------------------------------------------------
  function start(next) {
    config = { ...config, ...next }; config.own ||= {}; level = config.level ?? config.levels[0];
    buildRule(); buildHand(); buildThread();
    const top = by("top");
    if (top) {
      if (!by("points")) top.prepend(make("button", { id: "points", type: "button", hidden: true }, make("i"), make("span")));
      if (config.out) { const b = by("issue") || top.appendChild(make("button", { id: "issue", type: "button", textContent: "Drawings" })); b.onclick = () => board("out", config.outName || "Drawings to take away", config.out(level).map(tool).map(row), b, true); }
      top.append(button("", "sun", light, { id: "lamp" }));
      if (config.tour) top.append(button("", "ask", () => guide(config.tour), { id: "tour", title: "Show me round", ariaLabel: "Show me round" }));
    }
    for (const e of document.querySelectorAll("[data-icon]")) icon(e, e.dataset.icon);
    const box = side();
    if (box) {
      box.prepend(button("", "close", () => { show(""); config.onclose?.(); }, { id: "shut", className: "x", title: "Close (Esc)", ariaLabel: "Close" }));
      new ResizeObserver(() => { if (shown) place(); }).observe(box);
    }
    for (const id of (config.wires || [])) if (by(id)) new MutationObserver(() => hand()).observe(by(id), { attributes: true, attributeFilter: ["aria-pressed", "disabled", "hidden"] });
    const note = by("message"); if (note) note.addEventListener("click", (e) => { if (!e.target.closest("button,a")) note.hidden = true; });
    addEventListener("resize", () => { shut(); ticks(); gauge(); place(true); });
    addEventListener("pointerdown", (e) => { document.body.classList.remove("tabbed"); if (sheet && !sheet.contains(e.target) && !e.target.closest("#rule li,#more-tools,#issue")) shut(); }, true);
    addEventListener("keydown", (e) => {
      if (e.key === "Tab") document.body.classList.add("tabbed");
      const k = e.key.toLowerCase(), typing = /INPUT|SELECT|TEXTAREA/.test(e.target.tagName), dialog = document.querySelector("dialog[open]");
      if ((e.ctrlKey || e.metaKey) && k === "k") { e.preventDefault(); return dialog ? undefined : find(); }
      if (k === "escape" && sheet) { e.stopImmediatePropagation(); return shut(); }
      if (k === "escape" && document.body.classList.contains("alone")) { e.stopImmediatePropagation(); return alone(false); }
      if (k === "escape" && !dialog && !config.holdesc?.() && !e.defaultPrevented) { if (shown) { show(""); config.onclose?.(); } return; }
      if (typing || dialog || e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented) return;
      const n = +k - 1; if (k.length === 1 && n >= 0 && n <= LAST) { e.preventDefault(); return go(n); }
      const t = { h: alone, l: light, f: () => lens?.fit(), "/": find, ...config.keys }[k]; if (t) { e.preventDefault(); return t(); }
      const own = handy().find((x) => x.key?.toLowerCase() === k && !x.off); if (own) { e.preventDefault(); own.work(); }
    });
    relight(); enter(level);
    shelf("readonly", (s) => s.getAll()).then((all) => { past = all.sort((a, b) => b.when - a.when); config.onpast?.(past); }).catch(() => {});
  }
  return {
    TOOLS, SCALES, start, show, use, find, near, shut, go, enter, title, thread, hand, wheel, rule, keep, asked, wish, picture, free, icon, make, button, run, glider, Spring, clamp, mix, ago, kept, recent, place, guide,
    measured: () => gauge(), alone, hush, travel, lit: (f) => lit.push(f), tell(more) { config = { ...config, ...more }; },
    get day() { return isDay(); }, get calm() { return calm.matches; }, get narrow() { return narrow.matches; }, get shown() { return shown; }, get level() { return level; }, get past() { return past; },
  };
})();
