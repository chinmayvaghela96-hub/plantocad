"use strict";
// A drawing on a canvas: move it, zoom it, show and hide its groups. Points are x, y with y up.
function Sheet(canvas) {
  const ctx = canvas.getContext("2d");
  let art = [], box = [0, 0, 1, 1], view = { x: 0, y: 0, k: 1 }, frame = 0, asked = false;
  const hidden = new Set(), css = (c) => typeof c === "string" ? c : `rgb(${c.map((v) => Math.round(v * 255)).join(" ")})`;
  const sheet = { swipe: null, top: 0, bottom: 0, onpick: null, set, fit, focus, hide, draw };

  function set(next, bounds) {
    const same = art.length && box.every((v, i) => v === bounds[i]);
    box = bounds;
    art = next.map((a) => {
      if (!a.points) return a;
      const path = new Path2D(), p = a.points, step = a.kind === "lines" ? 4 : 0;
      if (step) for (let i = 0; i < p.length; i += 4) { path.moveTo(p[i], p[i + 1]); path.lineTo(p[i + 2], p[i + 3]); }
      else for (const ring of Array.isArray(p[0][0]) ? p : [p]) { ring.forEach((q, i) => i ? path.lineTo(q[0], q[1]) : path.moveTo(q[0], q[1])); if (a.kind === "area" || a.closed) path.closePath(); }
      return { ...a, path };
    });
    if (same) draw(); else fit();
  }
  function hide(group, off) { off ? hidden.add(group) : hidden.delete(group); draw(); }
  function fit() { focus(box, 0.9); }
  function focus([a, b, c, d], share = 0.45) {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return void (asked = true);
    asked = false;
    const k = share * Math.min(w / Math.max(c - a, 1e-9), (h - sheet.top - sheet.bottom) / Math.max(d - b, 1e-9));
    view = { x: (a + c) / 2, y: (b + d) / 2 + (sheet.top - sheet.bottom) / 2 / k, k };
    draw();
  }
  function draw() { if (!frame) frame = requestAnimationFrame(() => { frame = 0; paint(); }); }
  function paint() {
    if (asked) return fit();
    const dpr = devicePixelRatio || 1, w = Math.round(canvas.clientWidth * dpr), h = Math.round(canvas.clientHeight * dpr), k = view.k * dpr;
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, w, h);
    const split = sheet.swipe === null ? null : sheet.swipe * w;
    for (const a of art) {
      if (hidden.has(a.group)) continue;
      ctx.save();
      if (split !== null && (a.group === "old" || a.group === "new")) { ctx.beginPath(); a.group === "new" ? ctx.rect(0, 0, split, h) : ctx.rect(split, 0, w - split, h); ctx.clip(); }
      if (a.path) {
        ctx.setTransform(k, 0, 0, -k, w / 2 - view.x * k, h / 2 + view.y * k);
        if (a.kind === "area") { ctx.fillStyle = css(a.color); ctx.globalAlpha = a.alpha ?? 1; ctx.fill(a.path, "evenodd"); ctx.globalAlpha = 1; }
        if (a.kind !== "area" || a.edge) {
          ctx.strokeStyle = css(a.edge || a.color); ctx.lineWidth = (a.width || 1) * dpr / k; ctx.lineCap = ctx.lineJoin = "round";
          ctx.setLineDash(a.dash ? [7 * dpr / k, 5 * dpr / k] : []); ctx.stroke(a.path);
        }
      } else if (a.kind === "text") write(a, k, w, h, dpr);
      ctx.restore();
    }
    if (split !== null && split > 0 && split < w) { ctx.fillStyle = "#1259c3"; ctx.fillRect(split - dpr, 0, 2 * dpr, h); }
  }
  function write(a, k, w, h, dpr) {
    const size = a.px ? a.px * dpr : a.size * k;
    if (size < 3.5 * dpr) return;
    const x = w / 2 + (a.at[0] - view.x) * k, y = h / 2 - (a.at[1] - view.y) * k;
    if (x < -w || x > 2 * w || y < -h || y > 2 * h) return;
    ctx.translate(x, y); ctx.rotate(-(a.turn || 0) * Math.PI / 180);
    ctx.font = `${a.bold ? "600 " : ""}${size / 0.72}px system-ui`; ctx.textAlign = a.align || "center"; ctx.textBaseline = "middle";
    if (a.halo) { ctx.strokeStyle = "#fff"; ctx.lineWidth = size * 0.35; ctx.lineJoin = "round"; ctx.strokeText(a.text, 0, 0); }
    ctx.fillStyle = css(a.color || "#1d2733"); ctx.fillText(a.text, 0, 0);
  }
  const world = (x, y) => [view.x + (x - canvas.clientWidth / 2) / view.k, view.y - (y - canvas.clientHeight / 2) / view.k];
  function zoom(x, y, by) {
    const [wx, wy] = world(x, y); view.k *= by;
    const [nx, ny] = world(x, y); view.x += wx - nx; view.y += wy - ny; draw();
  }
  const fingers = new Map(); let moved = 0;
  canvas.onwheel = (e) => { e.preventDefault(); zoom(e.offsetX, e.offsetY, Math.exp(-e.deltaY * 0.0015)); };
  canvas.onpointerdown = (e) => { canvas.setPointerCapture(e.pointerId); fingers.set(e.pointerId, [e.offsetX, e.offsetY]); moved = fingers.size > 1 ? 99 : 0; };
  canvas.onpointermove = (e) => {
    const old = fingers.get(e.pointerId);
    if (!old) return;
    const now = [e.offsetX, e.offsetY], other = [...fingers].find(([id]) => id !== e.pointerId)?.[1];
    fingers.set(e.pointerId, now); moved += Math.hypot(now[0] - old[0], now[1] - old[1]);
    if (other) { const gap = (p) => Math.max(10, Math.hypot(p[0] - other[0], p[1] - other[1])); zoom((now[0] + other[0]) / 2, (now[1] + other[1]) / 2, gap(now) / gap(old)); }
    const share = other ? 2 : 1;
    view.x -= (now[0] - old[0]) / view.k / share; view.y += (now[1] - old[1]) / view.k / share; draw();
  };
  canvas.onpointerup = (e) => { if (fingers.delete(e.pointerId) && !fingers.size && moved < 5) sheet.onpick?.(...world(e.offsetX, e.offsetY), 14 / view.k); };
  canvas.onpointercancel = (e) => fingers.delete(e.pointerId);
  canvas.onkeydown = (e) => {
    const step = { ArrowLeft: [-40, 0], ArrowRight: [40, 0], ArrowUp: [0, 40], ArrowDown: [0, -40] }[e.key];
    if (step) { e.preventDefault(); view.x += step[0] / view.k; view.y += step[1] / view.k; draw(); }
    else if (e.key === "+" || e.key === "=") zoom(canvas.clientWidth / 2, canvas.clientHeight / 2, 1.25);
    else if (e.key === "-") zoom(canvas.clientWidth / 2, canvas.clientHeight / 2, 0.8);
  };
  new ResizeObserver(draw).observe(canvas);
  return sheet;
}
