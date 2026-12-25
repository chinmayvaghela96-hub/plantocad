"use strict";
// The objection letter beside the plan. What is measured comes from the server each time the plan
// changes; this page keeps the letter, what the user corrected in it, and the answers.
function Letter({ ask, about, figures, effect, say_, zoom, made, state, act, make, feet, autosave, get }) {
  const el = (id) => document.getElementById(id);
  let topics = null, replies = null, old = true, running = false, again = false, reading = 0, timer = 0;
  const now = () => get()?.letter;
  const marks = { "": "No answer yet", changed: "Drawing corrected", explained: "Explain", attached: "Attach a paper" };
  const badge = { wrong: "Has to change", kept: "The plan has it", told: "From the letter only", open: "Look at it", paper: "Paper needed" };
  const number = (o, n) => o.number || String(n + 1);
  const units = [["m", "m"], ["sq m", "sq m"], ["%", "%"], ["", "number"]];

  async function know() {
    if (!topics) topics = await (await fetch("/api/edit/letter/topics")).json();
    return topics;
  }
  const note = (text, bad) => { el("letternote").textContent = text; el("letternote").className = bad ? "bad" : "note"; };

  async function open(file, text) {
    const turn = ++reading, p = get(); if (!p) return; // another plan or another letter may come in between
    note("Reading the letter...");
    try {
      await know();
      const form = new FormData(); if (file) form.append("file", file); else form.append("text", text);
      let res; try { res = await fetch("/api/edit/letter", { method: "POST", body: form }); } catch { throw new Error("Could not reach the server. Check that it is running."); }
      const got = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(typeof got.detail === "string" ? got.detail : "This letter could not be read.");
      if (turn !== reading || get() !== p) return;
      p.letter = { ...got, answers: got.objections.map(() => ({ mark: "", words: "", first: null })), head: p.letter?.head || {} };
      replies = null; old = true; list(); autosave(); await hold();
    } catch (e) { if (turn === reading) note(e.message, true); }
  }

  async function hold() { // every objection against the plan as it is now
    const mine = now(); if (!mine) return;
    if (running) { again = true; return; } // measured anew as soon as this one is back
    running = true; again = false; note("Measuring the plan...");
    try {
      const at = state(), sent = JSON.stringify(mine.objections), got = await ask("objections", { about: about(), site: JSON.stringify(figures()), asked: sent });
      if (now() !== mine || sent !== JSON.stringify(mine.objections)) { again = true; return; }
      replies = got.replies; old = state() !== at;
      mine.answers.forEach((a, n) => { a.first ||= replies[n].flatMap((r) => r.found); });
      note([...mine.notes, figures().place ? "" : "Choose the building rules under Your project, so that the letter can be compared with them."].filter(Boolean).join(" "));
    } catch (e) { note(e.message, true); } finally { running = false; if (again) setTimeout(hold); }
    list();
    if (old) changed();
  }
  function changed() { // the plan or the figures of the project are different now
    if (!now()) return;
    old = true; clearTimeout(timer); timer = setTimeout(hold, 500);
  }

  function read(o, n) { // what was understood, to be put right by hand
    const anew = () => { replies = null; now().answers[n].first = null; autosave(); hold(); };
    const rows = (o.asks.length ? o.asks : [{ topic: "none", need: null, have: null, unit: "", most: false, rooms: [], words: "" }]).map((a, k) => {
      const put = (name, v) => { if (!o.asks[k]) o.asks[k] = a; a[name] = v; if (name === "topic" && v === "none") o.asks.splice(k, 1); anew(); };
      const num = (name, label) => make("label", {}, label, make("input", { type: "number", min: 0, step: "any", value: a[name] ?? "", onchange: (e) => e.target.checkValidity() && put(name, e.target.value === "" ? null : +e.target.value) }));
      return make("div", { className: "asked" },
        make("label", { className: "wide" }, "About", make("select", { onchange: (e) => put("topic", e.target.value) }, new Option("Choose", "none", false, a.topic === "none"), ...topics.topics.map(([key, title]) => new Option(title, key, false, key === a.topic)))),
        num("have", "Shown, says the letter"), num("need", "Asked for"),
        make("label", {}, "Unit", make("select", { onchange: (e) => put("unit", e.target.value) }, ...units.map(([v, t]) => new Option(t, v, false, v === a.unit)))),
        make("label", {}, "It is", make("select", { onchange: (e) => put("most", e.target.value === "1") }, new Option("the least", "0", false, !a.most), new Option("the most", "1", false, a.most))),
        make("label", { className: "wide" }, "Rooms", make("input", { value: a.rooms.join(", "), placeholder: "all", onchange: (e) => put("rooms", e.target.value.split(",").map((t) => t.trim()).filter(Boolean)) })));
    });
    return make("details", { open: !o.asks.length }, make("summary", { textContent: o.asks.length ? "Read wrongly? Correct it" : "What is it about?" }), ...rows);
  }

  function one(o, n) {
    const no = number(o, n), a = now().answers[n], rs = replies?.[n] || [], li = make("li");
    const worst = ["wrong", "told", "open", "paper", "kept"].find((s) => rs.some((r) => r.state === s));
    li.className = worst || "";
    const at = rs.find((r) => r.at);
    li.append(make("p", { className: "head" }, make("b", { textContent: no }), worst ? make("span", { className: "badge", textContent: badge[worst] }) : "", at ? act("Show", () => zoom(at.at, at.reach)) : ""),
      make("p", { className: "said", textContent: o.text }));
    if (o.doubtful) li.append(make("p", { className: "note", textContent: "Hard to read on the scan. Compare it with the paper." }));
    for (const r of rs) {
      const lines = [...r.found.map((t) => make("li", { textContent: t })), ...(r.rule ? [make("li", { className: r.agrees === false ? "differs" : "", textContent: `Rule: ${r.rule}${r.clause ? `, ${r.clause}` : ""}` })] : []), ...r.todo.map((t) => make("li", { className: "todo", textContent: t }))];
      li.append(make("h4", { textContent: r.title }), make("ul", {}, ...lines));
      if (r.fixes.length) li.append(make("div", { className: "row fixes" }, ...r.fixes.map((f) => act(f.text, () => (f.ops.length ? effect(f.ops, { choose: false }, `Objection ${no}: ${f.text}`.slice(0, 160)) : say_(f.say, [], `Objection ${no}`)), { disabled: old, title: "You see the effect before it is made, and can undo it" }))));
    }
    const done = made(no); if (done.length) li.append(make("p", { className: "note", textContent: `Changed so far: ${done.join("; ")}.` }));
    const words = make("textarea", { rows: 2, maxLength: 4000, value: a.words, placeholder: { changed: "Add something, if needed", explained: "Why this is right as drawn", attached: "Which paper, number and date" }[a.mark] || "", hidden: !a.mark, onchange: (e) => { a.words = e.target.value.trim(); autosave(); sum(); } });
    words.setAttribute("aria-label", `Answer to objection ${no}`);
    li.append(make("label", { className: "answer" }, "Answer", make("select", { onchange: (e) => { a.mark = e.target.value; autosave(); list(); } }, ...Object.entries(marks).map(([v, t]) => new Option(t, v, false, v === a.mark)))), words);
    if (a.mark === "changed" && rs.some((r) => r.state === "wrong") && !old) li.append(make("p", { className: "bad", textContent: "The plan still measures wrong here." }));
    li.append(read(o, n));
    return li;
  }
  function sum() {
    const mine = now(), left = mine ? mine.answers.filter((a) => !a.mark).length : 0;
    el("lettercount").textContent = mine ? `(${mine.answers.length - left} of ${mine.answers.length} answered)` : "";
  }
  function list() {
    const mine = now(), box = el("letterlist"); sum();
    el("letterout").hidden = !mine; el("letterdrop").hidden = !mine;
    if (!mine) { box.replaceChildren(); note(""); return; }
    know().then(() => { if (now() === mine) box.replaceChildren(...mine.objections.map(one)); }).catch(() => note("Could not reach the server. Check that it is running.", true));
    for (const i of el("letterhead").querySelectorAll("[data-head]")) i.value = mine.head[i.dataset.head] || "";
  }

  async function report(button, kind) {
    const mine = now(); if (!mine) return;
    button.disabled = true;
    try {
      const done = Object.fromEntries(mine.objections.map((o, n) => [number(o, n), made(number(o, n))]).filter(([, t]) => t.length));
      const blob = await ask("objections/report", { about: about(), site: JSON.stringify(figures()), asked: JSON.stringify(mine.objections), answers: JSON.stringify(mine.answers.map((a) => ({ ...a, first: a.first || [] }))), head: JSON.stringify(mine.head), made: JSON.stringify(done), kind });
      const link = make("a", { href: URL.createObjectURL(blob), download: `Reply to objections.${kind}` }); link.click(); setTimeout(() => URL.revokeObjectURL(link.href), 5000);
      note(mine.answers.some((a) => !a.mark) ? "Saved as a draft. Some objections have no answer yet." : "Saved. Read every line before you sign.");
    } catch (e) { note(e.message, true); } finally { button.disabled = false; }
  }

  el("letterfile").onchange = (e) => { const f = e.target.files[0]; e.target.value = ""; if (f) open(f); };
  el("letterread").onclick = () => { const t = el("lettertext").value.trim(); if (!t) return el("lettertext").focus(); open(null, t); };
  el("letterdrop").onclick = () => { if (!confirm("Remove this letter and its answers? Changes of the plan stay.")) return; reading += 1; delete get().letter; replies = null; autosave(); list(); };
  for (const i of el("letterhead").querySelectorAll("[data-head]")) i.onchange = () => { now().head[i.dataset.head] = i.value.trim(); autosave(); };
  for (const b of el("letterout").querySelectorAll("[data-kind]")) b.onclick = () => report(b, b.dataset.kind);
  return { changed, enter() { replies = null; list(); if (now()) hold(); } };
}
