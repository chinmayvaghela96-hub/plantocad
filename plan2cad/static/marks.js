"use strict";
// A print that was corrected by hand, beside the plan. The server reads the pen and says what each
// mark asks for; this page shows how it was read, lets the user put it right, and hands every
// change to the usual preview. Nothing on the plan changes by itself.
function Marks({ source, ask, effect, change, zoom, ring, drawPicture, made, state, act, make, feet, autosave, get, draw }) {
  const el = (id) => document.getElementById(id);
  const now = () => get()?.print;
  const kinds = { cross: "Cross", strike: "Struck out", loop: "Circle", arrow: "Arrow", line: "Line", scribble: "Scribble", other: "Stroke" };
  let fixes = null, old = true, turn = 0, timer = 0, shown = null, file = null, spots = null, busy = false;
  const note = (text, bad) => { el("marksnote").textContent = text; el("marksnote").className = bad ? "bad" : "note"; };

  function overlay() { // the pen over the plan
    const p = now(); if (!p?.overlay) { shown = null; return; }
    if (shown?.from === p.overlay) return;
    const img = new Image(); shown = { from: p.overlay, img, ready: false };
    img.onload = () => { if (shown?.img === img) { shown.ready = true; draw(); } }; img.src = p.overlay;
  }
  function paint() {
    const p = now(); if (!p || Studio.shown !== "marks") return;
    overlay();
    if (shown?.ready && p.show !== false) drawPicture(shown.img, p.lies);
    if (spots) spots.forEach(([, b], n) => b && ring(b, String(n + 1)));
  }

  async function open(from, page = 0, pairs = []) {
    const mine = ++turn, p = get(); if (!p) return;
    file = from; spots = null; busy = true; list(); note("Reading the marked print: usually 10 to 20 s, longer for a large sheet...");
    try {
      const pdf = source(), got = await ask("marks", { file: from, page, spots: JSON.stringify(pairs), ...(pdf ? { plan_file: pdf.file, plan_page: pdf.page } : {}) });
      if (mine !== turn || get() !== p) return;
      if (!got.placed) { busy = false; list(); place(got, "The plan was not found on this picture. Show the same corners on both."); return; }
      if (p.print && !confirm(p.print.name === from.name ? "Use this new reading? How you corrected and decided the earlier one is lost. Changes of the plan stay." : `Put this print in place of ${p.print.name}? Its list is lost. Changes of the plan stay.`)) { note(p.print.notes.join(" ")); return; }
      const first = p.marksused || 0; // numbers go on, so that History never means two marks by one
      p.print = { name: from.name, page: got.page, pages: got.pages, typed: got.typed, placed: got.placed, notes: got.notes, overlay: got.overlay, lies: got.lies, show: true,
        groups: got.groups.map((g, n) => ({ ...g, first: g.text, state: "", checked: false, no: first + n + 1 })) };
      p.marksused = first + got.groups.length;
      fixes = null; old = true; busy = false; list(); autosave(); draw();
      if (!got.placed.sure) place(got, "Compare the pen with the plan. If it lies wrong, show the same corners on both.");
      await hold();
    } catch (e) { if (mine === turn) note(e.message, true); } finally { if (mine === turn) { busy = false; list(); } }
  }

  function place(got, text) { // two to four corners shown by hand, on the picture and on the plan
    if (!got.picture) return;
    const box = el("marksplace"), img = make("img", { src: got.picture, alt: "The marked print" }), at = make("div", { className: "spots" }, img);
    spots = []; const said = make("p", { className: "note" });
    const tell = () => {
      const open_ = spots.at(-1) && !spots.at(-1)[1];
      said.textContent = open_ ? `Now click corner ${spots.length} on the plan.` : `Click corner ${spots.length + 1} on this picture${spots.length < 4 ? ", best are four outer corners of the plan" : ""}. ${spots.length} shown.`;
      go.disabled = spots.filter((s) => s[1]).length < 2;
      at.querySelectorAll("b").forEach((b) => b.remove());
      spots.forEach(([a], n) => { const b = make("b", { textContent: n + 1 }); b.style.left = `${a[0] * 100}%`; b.style.top = `${a[1] * 100}%`; at.append(b); });
      draw();
    };
    img.onclick = (e) => { if (spots.at(-1) && !spots.at(-1)[1]) spots.pop(); if (spots.length >= 8) return; spots.push([[e.offsetX / img.clientWidth, e.offsetY / img.clientHeight], null]); tell(); };
    const go = act("Read it with these corners", () => { const pairs = spots.filter((s) => s[1]); spots = null; box.hidden = true; open(file, got.page, pairs); }, { className: "primary" });
    box.hidden = false; box.replaceChildren(make("p", { textContent: text }), at, said, make("div", { className: "row" }, go, act("Take the last one back", () => { spots.pop(); tell(); }), act(got.placed ? "It lies right" : "Leave it", () => { spots = null; box.hidden = true; draw(); })));
    box.tell = tell; tell();
    if (!got.placed) note(got.notes.join(" "), true);
  }
  function pick(p) { // a click on the plan, when a corner is waited for
    const last = spots?.at(-1); if (!last || last[1]) return false;
    last[1] = p; el("marksplace").tell(); return true;
  }

  const done = (g) => made(g.no).map((t) => (/^\d+ corrections$/.test(t) && g.asked) || t), closed = (g) => g.state || done(g).length;
  async function hold() { // what every mark asks for on the plan as it is now
    const p = now(); if (!p?.groups.length) { if (p) note(p.notes.join(" ")); return; }
    const mine = ++turn, at = state();
    try {
      const got = await ask("marks/hold", { feet: feet(), groups: JSON.stringify(p.groups.map(({ parts, text, read, box, high, checked }) => ({ parts, text, read: checked ? 1 : read, box, high }))) });
      if (mine !== turn || now() !== p) return;
      fixes = got.fixes; old = state() !== at; note(p.notes.join(" "));
    } catch (e) { if (mine === turn) note(e.message, true); }
    list(); if (old && fixes) changed();
  }
  function changed() { if (!now()) return; old = true; clearTimeout(timer); timer = setTimeout(hold, 400); }

  const label = (g, title) => `Mark ${g.no}: ${title}`.slice(0, 160);
  const steady = (g, f) => f?.state === "ready" && f.sure >= 0.75 && !closed(g);
  function one(g, n) {
    const f = fixes?.[n], changes = done(g), li = make("li"), again = () => { autosave(); hold(); };
    const doubt = !closed(g) && f && (f.state === "ask" || f.state === "stuck" || f.state === "ready" && f.sure < 0.75);
    li.className = closed(g) ? "kept" : doubt ? "open" : f?.state === "ready" ? "paper" : "";
    const badge = changes.length || g.state === "made" ? "Done" : g.state === "skipped" ? "Left as it is" : !f ? "" : f.state === "ready" ? (f.sure < 0.75 ? "Please check" : "Ready") : f.state === "ask" ? "One question" : f.state === "stuck" ? "Needs you" : "Nothing to change";
    const at = f?.at?.length ? f.at : g.box?.[0] || g.parts[0]?.box[0];
    const read = make("input", { value: g.text, maxLength: 300, placeholder: "no words", onchange: (e) => { g.text = e.target.value.trim(); g.checked = true; again(); } });
    read.setAttribute("aria-label", `Words of mark ${g.no}`);
    li.append(make("p", { className: "head" }, make("b", { textContent: g.no }), badge ? make("span", { className: "badge", textContent: badge }) : "", at ? act("Show", () => zoom(at)) : ""));
    if (g.crop) li.append(make("img", { className: "crop", src: g.crop, alt: `Mark ${g.no} on the print` }));
    li.append(make("label", { className: "answer" }, "Read as", read));
    if (g.parts.length) li.append(make("p", { className: "note", textContent: [...new Set(g.parts.map((q) => kinds[q.kind]))].join(", ") }));
    if (closed(g)) {
      li.append(make("p", { textContent: changes.length ? `${changes.join("; ")}.` : g.state === "made" ? "Done by hand." : "No change." }));
      if (!changes.length) li.append(act("Take it up again", () => { g.state = ""; again(); }, { className: "quiet" }));
      return li;
    }
    if (f) {
      if (f.title) li.append(make("p", { className: "said", textContent: `${f.title}.` }));
      if (f.why) li.append(make("p", { className: f.state === "stuck" ? "bad" : "note", textContent: f.why }));
      const go = (ops, title) => effect(ops, { choose: false }, label(g, title));
      const row = make("div", { className: "row fixes" });
      if (f.state === "ready") row.append(act("See the effect", () => go(f.ops, f.title), { disabled: old, className: f.sure < 0.75 ? "" : "primary" }));
      if (f.state === "ask") for (const c of f.choices) row.append(act(c.text, () => go(c.ops, c.text), { disabled: old, onmouseenter: () => c.at && zoom(c.at, true) }));
      row.append(act("Leave it as it is", () => { g.state = "skipped"; autosave(); list(); }), act("I did it by hand", () => { g.state = "made"; autosave(); list(); }));
      li.append(row);
    }
    return li;
  }

  function list() {
    const p = now(), box = el("markslist");
    el("marksdrop").hidden = !p; el("marksexample").hidden = !!p || busy || source()?.file.name !== "house.pdf"; el("marksfile").disabled = busy;
    if (!p) { box.replaceChildren(); el("markstop").replaceChildren(); el("markscount").textContent = ""; el("marksout").hidden = true; return; }
    const left = p.groups.filter((g) => !closed(g)).length, clear = fixes ? p.groups.map((g, n) => [g, fixes[n]]).filter(([g, f]) => steady(g, f)) : [];
    el("markscount").textContent = `(${p.groups.length - left} of ${p.groups.length} done)`;
    el("marksout").hidden = !p.groups.length;
    const top = [make("label", { className: "tick" }, make("input", { type: "checkbox", checked: p.show !== false, onchange: (e) => { p.show = e.target.checked; draw(); } }), " Show the pen on the plan")];
    if (p.pages > 1) top.push(make("p", { className: "note", textContent: `Page ${p.page} of ${p.pages} was read.` }));
    if (clear.length > 1) top.push(act(`See the effect of all ${clear.length} clear ones`, () => { clear.forEach(([g, f]) => { g.asked = f.title; }); effect(clear.flatMap(([, f]) => f.ops), { choose: false, said: clear.map(([g, f]) => `${g.no}: ${f.title}`) }, `Marks ${clear.map(([g]) => g.no).join(", ")}: ${clear.length} corrections`); }, { disabled: old }));
    if (!p.groups.length) top.push(make("p", { textContent: "No marks were found. Write with a coloured pen that the print itself does not use, and take the photo in good light." }));
    el("markstop").replaceChildren(...top); box.replaceChildren(...p.groups.map(one));
  }

  async function report(button, kind) {
    const p = now(); if (!p) return;
    button.disabled = true;
    try {
      const rows = p.groups.map((g, n) => ({ state: done(g).length || g.state === "made" ? "made" : g.state || "open", text: g.text, read: g.first, parts: g.parts.map((q) => q.kind), changes: done(g), why: closed(g) ? "" : fixes?.[n]?.why || "", at: fixes?.[n]?.at?.length ? fixes[n].at : g.box?.[0] || null, crop: kind === "docx" ? g.crop : "" }));
      const blob = await ask("marks/report", { rows: JSON.stringify(rows), title: "", name: p.name, kind });
      const link = make("a", { href: URL.createObjectURL(blob), download: `Corrections.${kind}` }); link.click(); setTimeout(() => URL.revokeObjectURL(link.href), 5000);
      note(rows.some((r) => r.state === "open") ? "Saved. Some marks are still open; the report says so." : "Saved.");
    } catch (e) { note(e.message, true); } finally { button.disabled = false; }
  }

  el("marksexample").onclick = async () => {
    const got = await fetch("/static/examples/house-marked.jpg").catch(() => null);
    if (got?.ok) open(new File([await got.blob()], "house-marked.jpg", { type: "image/jpeg" }));
  };
  el("marksfile").onchange = (e) => { const f = e.target.files[0]; e.target.value = ""; if (f) open(f); };
  el("marksdrop").onclick = () => { if (!confirm("Remove this print and its list? Changes of the plan stay.")) return; turn += 1; delete get().print; fixes = null; spots = null; el("marksplace").hidden = true; note(""); autosave(); list(); draw(); };
  el("marks").ontoggle = () => draw();
  for (const b of el("marksout").querySelectorAll("[data-kind]")) b.onclick = () => report(b, b.dataset.kind);
  return { changed, paint, pick, enter() { turn += 1; fixes = null; spots = null; file = null; busy = false; el("marksplace").hidden = true; note(""); list(); if (now()) hold(); } };
}
