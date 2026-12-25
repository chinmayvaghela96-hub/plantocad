"use strict";
// Counts the traffic of the junction in a video. Uses the place, counts and helpers of roads.js.
{
  const box = $("film"), sheet = $("film-canvas"), pen = sheet.getContext("2d");
  const PARTS = ["pick", "draw", "run", "done"];
  let video = null, picture = null, lines = [], road = 0, from = null, to = null, result = null, line = 0, page = 0, turn = 0;

  const part = (name) => { for (const p of PARTS) $("film-" + p).hidden = p !== name; };
  const tell = (text) => { $("film-message").textContent = text || ""; $("film-message").hidden = !text; };
  const long = () => (result.minutes < 1.5 ? `${Math.round(result.minutes * 60)} seconds` : `${Math.round(result.minutes)} minutes`);
  const minutes = (s) => (s < 90 ? "about a minute" : `about ${Math.round(s / 60)} minutes`);

  $("film-open").onclick = () => { tell(""); if (!video) part("pick"); box.showModal(); };
  $("film-close").onclick = () => box.close();
  // Another junction has other roads: what was counted does not belong to it.
  const fresh = () => { if (video) fetch("/api/roads/video/" + video.video, { method: "DELETE" }).catch(() => {}); video = result = null; turn++; $("film-used").hidden = true; };

  // ---- the file ----

  $("film-file").onchange = () => { const f = $("film-file").files[0]; $("film-file").value = ""; if (f) read(f); };
  $("film-drop").ondragover = (e) => { e.preventDefault(); $("film-drop").classList.add("over"); };
  $("film-drop").ondragleave = () => $("film-drop").classList.remove("over");
  $("film-drop").ondrop = (e) => { e.preventDefault(); $("film-drop").classList.remove("over"); if (e.dataTransfer.files[0]) read(e.dataTransfer.files[0]); };

  async function read(file) {
    if (!place) { tell("Choose a junction first."); return; }
    tell(""); fresh();
    const mine = turn, words = $("film-drop").firstChild;
    words.textContent = "Reading the video";
    try {
      const reply = await fetch("/api/roads/video", { method: "POST", body: file, headers: { "Content-Type": "application/octet-stream" } })
        .catch(() => { throw new Error("The video could not be sent. Check that plan2cad is still open and that the disk has space, then try again."); });
      const got = await reply.json().catch(() => ({}));
      if (!reply.ok) throw new Error(typeof got.detail === "string" ? got.detail : "The video could not be read. Try another file.");
      if (mine !== turn) return;
      video = { ...got, of: place };
      const image = new Image();
      image.src = `/api/roads/video/${video.video}/picture`;
      await image.decode();
      picture = image; lines = place.arms.map(() => null); road = 0;
      sheet.width = image.naturalWidth; sheet.height = image.naturalHeight;
      $("film-time").textContent = video.seconds ? `Counting takes ${minutes(video.seconds * 3)}.` : "";
      part("draw"); draw();
    } catch (e) { tell(e.message); } finally { words.textContent = "Choose a video"; }
  }

  // ---- the lines ----

  const name = (i) => `${letter(i)}: ${place.arms[i].name} (${place.arms[i].side})`;
  const middle = (l) => [(l.a[0] + l.b[0]) / 2, (l.a[1] + l.b[1]) / 2];

  // The way into the junction: towards the middle of all lines, or of the picture, unless turned.
  function into(i) {
    const l = lines[i], others = lines.filter((x, j) => x && j !== i).map(middle);
    const heart = others.length ? [0, 1].map((k) => others.reduce((s, m) => s + m[k], 0) / others.length) : [0.5, 0.5];
    const w = sheet.width, h = sheet.height, m = middle(l);
    let n = [-(l.b[1] - l.a[1]) * h, (l.b[0] - l.a[0]) * w];
    const size = Math.hypot(...n) || 1;
    n = [n[0] / size, n[1] / size];
    if (n[0] * (heart[0] - m[0]) * w + n[1] * (heart[1] - m[1]) * h < 0) n = [-n[0], -n[1]];
    return l.turned ? [-n[0], -n[1]] : n;
  }

  function draw() {
    const left = lines.findIndex((l) => !l), drawn = lines.filter(Boolean).length;
    $("film-ask").textContent = lines[road]
      ? `Road ${name(road)} has its line. The arrow must point into the junction. Draw again to change it.`
      : `Drag a line across road ${name(road)}, from one edge to the other, close to the junction.`;
    $("film-roads").replaceChildren(...place.arms.map((_, i) => {
      const b = el("button", { type: "button", textContent: name(i) + (lines[i] ? " ✓" : "") });
      b.setAttribute("aria-pressed", i === road);
      b.onclick = () => { road = i; draw(); };
      return b;
    }));
    $("film-go").disabled = !drawn;
    $("film-go").textContent = left < 0 || !drawn ? "Start counting" : `Count ${drawn} of ${place.arms.length} roads`;
    $("film-turn").hidden = !lines[road]; $("film-skip").hidden = !!lines[road] || left < 0;
    pen.drawImage(picture, 0, 0);
    const u = sheet.width / 960;
    lines.forEach((l, i) => {
      if (!l) return;
      const [a, b] = [l.a, l.b].map((p) => [p[0] * sheet.width, p[1] * sheet.height]);
      const m = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], n = into(i), tip = [m[0] + n[0] * 46 * u, m[1] + n[1] * 46 * u];
      const side = (s) => [tip[0] - n[0] * 14 * u - n[1] * 9 * u * s, tip[1] - n[1] * 14 * u + n[0] * 9 * u * s];
      for (const [color, width] of [["#fff", 7], [i === road ? "#1259c3" : "#b91c1c", 3.5]]) {
        pen.strokeStyle = color; pen.lineWidth = width * u; pen.lineCap = pen.lineJoin = "round"; pen.beginPath();
        pen.moveTo(...a); pen.lineTo(...b); pen.moveTo(...m); pen.lineTo(...tip); pen.moveTo(...side(1)); pen.lineTo(...tip); pen.lineTo(...side(-1)); pen.stroke();
      }
      pen.fillStyle = i === road ? "#1259c3" : "#b91c1c"; pen.beginPath(); pen.arc(...a, 13 * u, 0, 7); pen.fill();
      pen.fillStyle = "#fff"; pen.font = `600 ${16 * u}px system-ui`; pen.textAlign = "center"; pen.textBaseline = "middle"; pen.fillText(letter(i), ...a);
    });
    if (from && to) {
      pen.strokeStyle = "#1259c3"; pen.lineWidth = 4 * u; pen.beginPath();
      pen.moveTo(from[0] * sheet.width, from[1] * sheet.height); pen.lineTo(to[0] * sheet.width, to[1] * sheet.height); pen.stroke();
    }
  }

  const spot = (e) => { const r = sheet.getBoundingClientRect(); return [[e.clientX - r.left, r.width], [e.clientY - r.top, r.height]].map(([v, m]) => Math.min(1, Math.max(0, v / m))); };
  sheet.onpointerdown = (e) => { from = spot(e); to = null; sheet.setPointerCapture(e.pointerId); };
  sheet.onpointermove = (e) => { if (from) { to = spot(e); draw(); } };
  sheet.onpointercancel = () => { from = to = null; draw(); };
  sheet.onpointerup = (e) => {
    if (!from) return;
    to = spot(e);
    if (Math.hypot((to[0] - from[0]) * sheet.width, (to[1] - from[1]) * sheet.height) > sheet.width / 40) {
      lines[road] = { a: from, b: to, turned: false };
      const next = lines.findIndex((l) => !l);
      if (next >= 0) road = next;
    }
    from = to = null; draw();
  };
  $("film-turn").onclick = () => { lines[road].turned = !lines[road].turned; draw(); };
  $("film-skip").onclick = () => {
    const free = lines.map((l, i) => (l ? -1 : i)).filter((i) => i >= 0);
    road = free[(free.indexOf(road) + 1) % free.length]; draw();
  };

  // ---- counting ----

  $("film-go").onclick = async () => {
    tell(""); part("run"); $("film-bar").value = 0; $("film-live").src = picture.src;
    const mine = turn, start = Date.now(), url = "/api/roads/video/" + video.video;
    try {
      const drawn = lines.map((l, arm) => l && { arm, a: l.a, b: l.b, into: into(arm) }).filter(Boolean);
      const id = (await (await call(url + "/count", { place, lines: drawn })).json()).job;
      let state, n = 0;
      do {
        await new Promise((r) => setTimeout(r, 1000));
        if (mine !== turn) return;
        state = await (await call("/api/roads/compare/" + id)).json();
        if (state.error) throw new Error(state.error === "The simulation failed. Change the layout or the traffic and try again." ? "The counting failed. Try again, or try another video." : state.error);
        $("film-bar").value = state.done; $("film-live").src = `${url}/picture?${n++}`;
        const gone = (Date.now() - start) / 1000;
        $("film-state").textContent = state.done > 0.02 && gone > 8 ? `Counting, ${Math.round(state.done * 100)}% done, ${minutes(gone / state.done * (1 - state.done))} left.` : "Counting.";
      } while (!state.results);
      result = state.results; line = page = 0; finish();
    } catch (e) { if (mine === turn) { tell(e.message); part(video ? "draw" : "pick"); if (video) draw(); } }
  };
  $("film-stop").onclick = () => { fresh(); part("pick"); };

  function finish() {
    part("done");
    const kinds = Object.keys(NAMES), total = result.seen.in;
    $("film-answer").textContent = total
      ? `${total} ${total === 1 ? "vehicle" : "vehicles"} came in over the lines in ${long()}. The table is that traffic for a full hour.`
      : `No vehicle came in over the lines in ${long()}. Look at the picture below: if some did, draw the lines again, across the whole road.`;
    $("film-use").disabled = !total;
    grid("film-table", ["Road", ...Object.keys(SHORT).map((k) => SHORT[k])], result.arms.map((arm) => [
      innerWidth < 700 ? letter(arm) : name(arm), ...Object.keys(SHORT).map((k) => String(result.counts[arm][k] ?? "–"))]));
    $("film-notes").replaceChildren(...result.notes.map((n) => el("li", { textContent: n })));
    $("film-key").replaceChildren(...kinds.flatMap((k) => { const s = el("span"); s.style.background = COLORS[k]; return [s, NAMES[k]]; }));
    check();
  }

  function check() {
    $("film-lines").replaceChildren(...result.arms.map((arm, i) => {
      const b = el("button", { type: "button", textContent: `Road ${letter(arm)}` });
      b.setAttribute("aria-pressed", i === line);
      b.onclick = () => { line = i; check(); };
      return b;
    }));
    $("film-check").src = `/api/roads/video/${video.video}/check?line=${line}&page=${page}`;
    $("film-page").textContent = `Minute ${page + 1} of ${result.pages}`;
    $("film-back").disabled = !page; $("film-next").disabled = page + 1 >= result.pages;
  }
  $("film-back").onclick = () => { page--; check(); };
  $("film-next").onclick = () => { page++; check(); };
  $("film-again").onclick = () => { tell(""); part("draw"); draw(); };
  $("film-use").onclick = () => {
    if (video.of !== place) { tell("You chose another junction. Count the video again for it."); return; }
    result.counts.forEach((c, i) => { if (c) Object.assign(counts[i], c); });
    const missing = place.arms.map((_, i) => i).filter((i) => !result.counts[i] && place.arms[i].lanes_in).map(letter);
    if (!missing.length) isSample = false; // a road without a count still has invented numbers
    tables(); changed(false); box.close();
    $("film-used").textContent = `Counted from a video of ${long()}.` + (missing.length ? ` ${missing.length > 1 ? "Roads" : "Road"} ${missing.join(", ")} ${missing.length > 1 ? "were" : "was"} not in it: type those numbers yourself.` : "");
    $("film-used").hidden = false;
  };
  addEventListener("roads-place", () => { fresh(); part("pick"); if (box.open) box.close(); });
}
