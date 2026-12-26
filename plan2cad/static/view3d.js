"use strict";
// The 3D of every page. One camera: seen from straight above it is the drawing itself, and when the
// camera leans over, the model grows out of that drawing. Scroll comes closer, drag moves, the right
// button (or two fingers) leans and turns.
function View3d(canvas, config = {}) {
  const gl = canvas.getContext("webgl", { antialias: true, alpha: true, stencil: true, premultipliedAlpha: true });
  if (!gl) return null;
  const PROJECT = `
    uniform vec4 V, T; uniform vec3 C; uniform vec2 K; uniform float Z, rise;
    vec4 project(vec3 p) {
      vec2 q = p.xy - C.xy; float z = p.z * rise + Z - C.z;
      float u = q.x * T.x - q.y * T.y, v = q.x * T.y + q.y * T.x, d = v * T.w - z * T.z, w = 1. + K.x * d;
      return vec4(V.x * u + V.z * w, V.y * (v * T.z + z * T.w) + V.w * w, K.y * d, w);
    }`;
  const FOCUS = `uniform vec4 room; uniform vec3 desk; uniform float focus; varying vec2 at;
    vec3 lit(vec3 q) { vec2 d = max(max(room.xy - at, at - room.zw), 0.); return mix(q, desk, focus * smoothstep(.02, .55, max(d.x, d.y))); }
    float grain() { return fract(52.982 * fract(dot(gl_FragCoord.xy, vec2(.06711, .00584)))); }`;
  const SHADERS = {
    solid: [`attribute vec3 p, n; attribute vec4 c; varying vec4 color; varying float z; varying vec2 at;
      void main() { float light = .74 + .26 * n.z + .13 * n.x - .11 * n.y; color = vec4(c.rgb * light, c.a); z = p.z; at = p.xy; gl_Position = project(p); }`,
    `varying vec4 color; varying float z; uniform float cut, seen; uniform vec3 cap; ${FOCUS}
      void main() { float g = grain(); if (z > cut || g > seen) discard; vec3 q = color.a > .99 && !gl_FrontFacing ? cap : color.rgb; gl_FragColor = vec4(lit(q) + (g - .5) * .014, 1.) * color.a; }`],
    line: [`attribute vec3 p; varying float z; varying vec2 at; void main() { z = p.z; at = p.xy; gl_Position = project(p); gl_Position.z -= .0006 * gl_Position.w; }`,
      `varying float z; uniform float cut, seen, dark; uniform vec3 ink; ${FOCUS} void main() { if (z > cut || grain() > seen) discard; gl_FragColor = vec4(lit(ink), 1.) * dark; }`],
    shade: [`attribute vec3 p; uniform vec2 sun; void main() { vec4 q = project(vec3(p.xy + sun * p.z * rise, 0.)); gl_Position = q; }`, `uniform float dark; void main() { gl_FragColor = vec4(0., 0., 0., dark); }`],
    sheet: [`attribute vec3 p; attribute vec2 k; varying vec2 uv, at; void main() { uv = k; at = p.xy; gl_Position = project(p); }`,
      `uniform sampler2D paper; uniform float seen; varying vec2 uv; ${FOCUS} void main() { vec4 q = texture2D(paper, uv) * seen; gl_FragColor = vec4(lit(q.rgb / max(q.a, .001)) * q.a, q.a); }`],
  };
  const prog = {};
  for (const [name, [vs, fs]] of Object.entries(SHADERS)) {
    const p = gl.createProgram();
    for (const [type, src] of [[gl.VERTEX_SHADER, "precision highp float;" + PROJECT + vs], [gl.FRAGMENT_SHADER, "precision highp float;" + fs]]) { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw Error(gl.getShaderInfoLog(s)); gl.attachShader(p, s); }
    gl.linkProgram(p); if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw Error(gl.getProgramInfoLog(p));
    const u = {}, a = {};
    for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i++) { const n = gl.getActiveUniform(p, i).name; u[n] = gl.getUniformLocation(p, n); }
    for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_ATTRIBUTES); i++) { const n = gl.getActiveAttrib(p, i).name; a[n] = gl.getAttribLocation(p, n); }
    prog[name] = { p, u, a };
  }
  // The colours of the materials in this room; what is not named here keeps its own.
  const PAINT = { wall: [1, 0.976, 0.92], floor: [0.85, 0.81, 0.74], door: [0.62, 0.42, 0.26], glass: [0.6, 0.78, 0.84], stair: [0.9, 0.86, 0.78], rail: [0.3, 0.28, 0.26] };
  const SIZE = 10 * 4, clamp = Studio.clamp, step = (v, a, b) => { const t = clamp((v - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); };
  const S = (x, w = 6) => new Studio.Spring(x, w);
  const cam = { x: S(0), y: S(0), z: S(0), l: S(3), az: S(0), t: S(0) }, grow = S(1), apart = S(0), cut = S(1, 12), dim = S(0), paper = S(0, 7);
  let runs = [], buffer = null, sheet = null, low = [0, 0, 0], high = [1, 1, 1], floorZ = [], groups = 1, seen = [], room = [0, 0, 1, 1], level = 0, now = null, mid = [0, 0], loop = false, done = null;

  function set(view, more = {}) {
    const data = [], add = (p, n, c) => data.push(p[0], p[1], p[2], n[0], n[1], n[2], c[0], c[1], c[2], c[3]);
    runs = []; low = [Infinity, Infinity, Infinity]; high = low.map((v) => -v); floorZ = [];
    for (const glass of [false, true]) for (const part of view.parts) {
      const given = view.colors[part.material]; if (given[3] < 1 !== glass) continue;
      const color = [...(PAINT[part.material] || given.slice(0, 3)), given[3]], q = part.points, start = data.length / 10, g = part.group;
      for (let i = 0; i < part.triangles.length; i += 3) {
        const [a, b, c] = [0, 1, 2].map((k) => { const j = 3 * part.triangles[i + k]; return [q[j], q[j + 1], q[j + 2]]; });
        const u = [b[0] - a[0], b[1] - a[1], b[2] - a[2]], w = [c[0] - a[0], c[1] - a[1], c[2] - a[2]], n = [u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]], l = Math.hypot(...n) || 1;
        n[0] /= l; n[1] /= l; n[2] /= l; add(a, n, color); add(b, n, color); add(c, n, color);
      }
      const middle = data.length / 10;
      for (const i of part.edges) add([q[3 * i], q[3 * i + 1], q[3 * i + 2]], [0, 0, 1], [0, 0, 0, 1]);

      runs.push({ group: g, glass, start, middle, end: data.length / 10 });
      for (let i = 0; i < q.length; i++) { low[i % 3] = Math.min(low[i % 3], q[i]); high[i % 3] = Math.max(high[i % 3], q[i]); if (i % 3 === 2 && part.material === "floor") floorZ[g] = Math.max(floorZ[g] ?? -Infinity, q[i]); }
    }
    if (!runs.length) { low = [0, 0, 0]; high = [1, 1, 1]; }
    groups = Math.max(1, ...runs.map((r) => r.group + 1)); seen = Array.from({ length: groups }, () => S(1, 9)); level = more.level ?? 0;
    buffer ||= gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buffer); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(data), gl.STATIC_DRAW);
    laid(more.sheet); if (!more.keep) { cut.cut(1); apart.cut(0); dim.cut(0); } wake();
  }
  function laid(next) { // the drawing on its floor: { canvas, box } in metres of the model
    if (sheet) { gl.deleteTexture(sheet.texture); gl.deleteBuffer(sheet.buffer); sheet = null; }
    if (!next) return;
    const [x0, y0, x1, y1] = next.box, z = (floorZ[level] ?? 0) + 0.012, texture = gl.createTexture(), corners = gl.createBuffer();
    gl.bindTexture(gl.TEXTURE_2D, texture); gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, next.canvas);
    const even = (n) => (n & (n - 1)) === 0, mips = even(next.canvas.width) && even(next.canvas.height); if (mips) gl.generateMipmap(gl.TEXTURE_2D);
    for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, mips ? gl.LINEAR_MIPMAP_LINEAR : gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v);
    const fine = gl.getExtension("EXT_texture_filter_anisotropic"); if (fine) gl.texParameteri(gl.TEXTURE_2D, fine.TEXTURE_MAX_ANISOTROPY_EXT, 4);
    gl.bindBuffer(gl.ARRAY_BUFFER, corners); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([x0, y0, z, 0, 1, x1, y0, z, 1, 1, x1, y1, z, 1, 0, x0, y0, z, 0, 1, x1, y1, z, 1, 0, x0, y1, z, 0, 0]), gl.STATIC_DRAW);
    sheet = { texture, buffer: corners }; paper.cut(1);
  }

  // ---- the camera ------------------------------------------------------------------------------------
  function look() {
    const W = canvas.clientWidth, H = canvas.clientHeight, s = Math.exp(cam.l.x), t = cam.t.x, G = Math.sin(t), reach = H / s, k = 1 / (2.4 * reach);
    now = { W, H, s, F: Math.cos(t), G, A: Math.cos(cam.az.x), B: Math.sin(cam.az.x), k: k * G, c: Math.max(k * G * 0.5, 1 / (7 * reach + 300)) };
  }
  function P(x, y, z = 0) {
    const dx = x - cam.x.x, dy = y - cam.y.x, h = z * grow.x - cam.z.x, { A, B, F, G, k, s, W, H } = now, u = dx * A - dy * B, v = dx * B + dy * A, w = 1 + k * (v * G - h * F);
    return [W / 2 + mid[0] + s * u / w, H / 2 + mid[1] - s * (v * F + h * G) / w, w];
  }
  function ground(px, py, z = cam.z.x) {
    const { A, B, F, G, k, s, W, H } = now, a = (px - W / 2 - mid[0]) / s, b = (H / 2 + mid[1] - py) / s, h = z - cam.z.x, v = (b * (1 - k * h * F) - h * G) / (F - b * k * G), u = a * (1 + k * (v * G - h * F));
    return [cam.x.x + u * A + v * B, cam.y.x - u * B + v * A];
  }
  const all = () => Object.values(cam);
  function to(next, w = 5.2, hard = false) {
    for (const k of ["x", "y", "z", "az", "t"]) if (next[k] !== undefined) { cam[k].w = w; const v = k === "az" ? turnTo(next.az) : next[k]; hard ? cam[k].cut(v) : cam[k].to(v); }
    if (next.s) { cam.l.w = w; hard ? cam.l.cut(Math.log(next.s)) : cam.l.to(Math.log(next.s)); }
    if (hard) look(); wake();
  }
  const turnTo = (a) => { const f = cam.az.x, r = Math.PI * 2; return f + ((((a - f + Math.PI) % r) + r) % r) - Math.PI; };
  function fitted(box, az, t, z) { // the scale and place at which this box fills the free part of the screen
    const f = Studio.free(), W = canvas.clientWidth, H = canvas.clientHeight, w = Math.max(120, W - f.left - f.right), h = Math.max(120, H - f.top - f.bottom), was = all().map((v) => [v, v.x]), g = grow.x;
    mid = [f.left + w / 2 - W / 2, f.top + h / 2 - H / 2]; grow.x = 1;
    let s = Math.min(w / (box[3] - box[0] || 1), h / (box[4] - box[1] || 1)), x = (box[0] + box[3]) / 2, y = (box[1] + box[4]) / 2;
    for (let i = 0; i < 7; i++) {
      cam.x.x = x; cam.y.x = y; cam.z.x = z; cam.az.x = az; cam.t.x = t; cam.l.x = Math.log(s); look();
      const q = []; for (const a of [0, 3]) for (const b of [1, 4]) for (const c of [2, 5]) q.push(P(box[a], box[b], box[c]));
      const l = Math.min(...q.map((p) => p[0])), r = Math.max(...q.map((p) => p[0])), u = Math.min(...q.map((p) => p[1])), d = Math.max(...q.map((p) => p[1]));
      const c = ground((l + r) / 2, (u + d) / 2); x = c[0]; y = c[1]; s *= clamp(Math.min(w * 0.94 / (r - l), h * 0.94 / (d - u)), 0.4, 2.2);
    }
    for (const [v, x0] of was) v.x = x0; grow.x = g; look(); return { x, y, z, s, az, t };
  }
  const whole = () => [...low, ...high];
  function seat(box, az, t, z, w, most = Infinity) { const f = mid, next = fitted(box, az, t, z); next.s = Math.min(next.s, most); if (now) slide(f); to(next, w); }
  function scaleOf(box, az, t, z) { const f = mid, { s } = fitted(box, az, t, z); mid = f; look(); return s; } // points per metre with this box in view
  function home(w, most) { const flatness = (high[2] - low[2]) / Math.max(high[0] - low[0], high[1] - low[1], 1); seat(whole(), config.az ?? 0.5, config.lean ?? (flatness < 0.12 ? 0.86 : 1), clamp(high[2] * 0.4, 0, 60), w, most); }
  function plan(at) { return at || { ...fitted([low[0], low[1], 0, high[0], high[1], 0], 0, 0, 0), t: 0, az: 0, z: 0 }; }
  // From the drawing up into the model, and back down into it. `at` is what the drawing showed: x, y, s.
  function rise(at, go = home) { done = null; const from = { t: 0, az: 0, z: 0, ...plan(at) }; look(); to(from, 5, true); if (at) { sliding = false; mid = [0, 0]; } grow.cut(0); look(); grow.w = 5.2; grow.to(1); paper.cut(sheet ? 1 : 0); go(5.2); wake(); }
  const slid = [S(0, 5.2), S(0, 5.2)]; let sliding = false;
  function slide(from, toward = mid) { sliding = true; slid.forEach((v, i) => { v.cut(from[i]); v.to(toward[i]); }); mid = [...from]; }
  function lower(end, at) { done = end; const f = mid, next = plan(at); mid = f; dim.to(0); cut.to(1); apart.to(0); grow.w = 6; grow.to(0); to({ t: 0, az: 0, z: 0, ...next }, 6); if (at) slide(f, [0, 0]); if (Studio.calm) { settle(); } wake(); }
  const landed = () => { const s = Math.exp(cam.l.x), off = (v, k = 1) => Math.abs(v.x - v.aim) * k; return Math.max(off(grow, 300), off(cam.t, 300), off(cam.az, 300), off(cam.l, 500), off(cam.x, s), off(cam.y, s), sliding ? Math.max(off(slid[0]), off(slid[1])) : 0) < 1.2; };
  function settle() { for (const v of [...all(), grow, apart, cut, dim, paper, ...slid, ...seen]) v.cut(v.aim); }

  // ---- drawing it ------------------------------------------------------------------------------------
  let scale = 1, slow = 0;
  const tall = () => config.high?.() || 3;
  function wake() { if (!loop) { loop = true; Studio.run(beat); } }
  function beat(dt, still) {
    let more = false; for (const v of [...all(), grow, apart, cut, dim, paper, ...seen]) more = v.step(dt, still) || more;
    if (sliding) { const a = slid[0].step(dt, still), b = slid[1].step(dt, still); mid = [slid[0].x, slid[1].x]; sliding = a || b; more ||= sliding; }
    if (done && more && landed()) { settle(); mid = slid.map((v) => v.x); sliding = more = false; } // the last hundredths of the way are not worth waiting for
    slow = more ? slow * 0.9 + dt * 1000 * 0.1 : 0; if (more && slow > 27 && scale > 0.55) { scale *= 0.85; slow = 16; }
    const rest = !more && scale < 1; if (rest) scale = 1; // sharp again as soon as it stands still
    paint(); config.onmove?.();
    if (!more) { loop = false; const end = done; done = null; end?.(); }
    return more;
  }
  function use(name) {
    const { p, u } = prog[name], { W, H, s, F, G, A, B, k, c } = now; gl.useProgram(p);
    gl.uniform4f(u.V, 2 * s / W, 2 * s / H, 2 * mid[0] / W, -2 * mid[1] / H); gl.uniform4f(u.T, A, B, F, G); gl.uniform3f(u.C, cam.x.x, cam.y.x, cam.z.x); gl.uniform2f(u.K, k, c); gl.uniform1f(u.Z, 0); gl.uniform1f(u.rise, grow.x);
    if (u.focus) { gl.uniform1f(u.focus, dim.x); gl.uniform4f(u.room, ...room); gl.uniform3f(u.desk, ...desk()); }
    return prog[name];
  }
  const desk = () => (Studio.day ? [0.875, 0.868, 0.845] : [0.2, 0.193, 0.183]);
  let on = new Set();
  function feed(p, list, stride, buf) { gl.bindBuffer(gl.ARRAY_BUFFER, buf); const want = new Set(); for (const [name, n, o] of list) { const at = p.a[name]; if (at === undefined || at < 0) continue; want.add(at); gl.enableVertexAttribArray(at); gl.vertexAttribPointer(at, n, gl.FLOAT, false, stride, o); } for (const at of on) if (!want.has(at)) gl.disableVertexAttribArray(at); on = want; }
  function paint() {
    const d = Math.min(devicePixelRatio || 1, 2) * scale, w = Math.round(canvas.clientWidth * d), h = Math.round(canvas.clientHeight * d); if (!w || !h) return;
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    look(); gl.viewport(0, 0, w, h); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT | gl.STENCIL_BUFFER_BIT);
    if (!runs.length) return;
    gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    const lift = (g) => (g > level ? apart.x * (3 + (g - level) * 2.2) : 0), shown = runs.filter((r) => seen[r.group].x > 0.02 && (r.group <= level || apart.x < 0.98)), sure = step(grow.x, 0.02, 0.3);
    const part = (u, g) => { const base = floorZ[g] ?? 0, high_ = cut.x >= 1 ? 1e6 : g === level || groups === 1 ? base + cut.x * tall() : g > level ? -1e6 : 1e6; gl.uniform1f(u.Z, lift(g) * grow.x); gl.uniform1f(u.cut, high_); gl.uniform1f(u.seen, seen[g].x * (g > level ? 1 - apart.x : 1) * sure); };
    // The shadow on the table, each place darkened once.
    gl.disable(gl.DEPTH_TEST); gl.enable(gl.STENCIL_TEST); gl.stencilFunc(gl.EQUAL, 0, 255); gl.stencilOp(gl.KEEP, gl.KEEP, gl.INCR);
    const s = use("shade"); gl.uniform2f(s.u.sun, 0.5, -0.42); gl.uniform1f(s.u.dark, (Studio.day ? 0.17 : 0.4) * step(grow.x, 0, 0.4) * (1 - dim.x * 0.5)); feed(s, [["p", 3, 0]], SIZE, buffer);
    for (const r of shown) if (!r.glass && lift(r.group) < 0.5) gl.drawArrays(gl.TRIANGLES, r.start, r.middle - r.start);
    gl.disable(gl.STENCIL_TEST); gl.enable(gl.DEPTH_TEST); gl.depthMask(true);
    const solid = use("solid"); gl.uniform3f(solid.u.cap, 0.36, 0.32, 0.27); gl.enable(gl.POLYGON_OFFSET_FILL); gl.polygonOffset(1, 2); feed(solid, [["p", 3, 0], ["n", 3, 12], ["c", 4, 24]], SIZE, buffer);
    for (const r of shown) if (!r.glass) { part(solid.u, r.group); gl.drawArrays(gl.TRIANGLES, r.start, r.middle - r.start); }
    gl.disable(gl.POLYGON_OFFSET_FILL);
    if (sheet && paper.x > 0.01) { const q = use("sheet"); gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, sheet.texture); gl.uniform1i(q.u.paper, 0); gl.uniform1f(q.u.seen, paper.x); if (grow.x < 0.02) gl.disable(gl.DEPTH_TEST); feed(q, [["p", 3, 0], ["k", 2, 12]], 20, sheet.buffer); gl.drawArrays(gl.TRIANGLES, 0, 6); gl.enable(gl.DEPTH_TEST); }
    const line = use("line"); gl.uniform3f(line.u.ink, 0.2, 0.17, 0.14); gl.uniform1f(line.u.dark, 0.42 * sure); feed(line, [["p", 3, 0]], SIZE, buffer);
    for (const r of shown) { part(line.u, r.group); gl.drawArrays(gl.LINES, r.middle, r.end - r.middle); }
    const glass = use("solid"); gl.uniform3f(glass.u.cap, 0.36, 0.32, 0.27); gl.depthMask(false); feed(glass, [["p", 3, 0], ["n", 3, 12], ["c", 4, 24]], SIZE, buffer);
    for (const r of shown) if (r.glass) { part(glass.u, r.group); gl.drawArrays(gl.TRIANGLES, r.start, r.middle - r.start); }
    gl.depthMask(true);
  }

  // ---- the hand ----------------------------------------------------------------------------------------
  const stop = () => { for (const v of all()) v.cut(v.x); sliding = false; };
  function turn(dx, dy) { cam.az.w = cam.t.w = 16; cam.az.to(cam.az.aim + dx * 0.0062); cam.t.to(clamp(cam.t.aim - dy * 0.0062, 0, 1.48)); wake(); }
  function pan(a, b) { const p = ground(...a), q = ground(...b); cam.x.cut(cam.x.x + clamp(p[0] - q[0], -500, 500)); cam.y.cut(cam.y.x + clamp(p[1] - q[1], -500, 500)); wake(); }
  let spot = null;
  function zoom(factor, at) { cam.l.w = 16; const l = clamp(cam.l.aim + Math.log(factor), Math.log(0.02), Math.log(3000)); if (!at) { cam.l.to(l); return wake(); } const p = ground(...at); cam.l.cut(l); look(); const q = ground(...at); cam.x.cut(cam.x.x + p[0] - q[0]); cam.y.cut(cam.y.x + p[1] - q[1]); wake(); }
  const fingers = new Map(), here = (e) => { const r = canvas.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
  canvas.addEventListener("pointerdown", (e) => { canvas.setPointerCapture(e.pointerId); stop(); fingers.set(e.pointerId, here(e)); spot = { p: here(e), moved: false }; canvas.classList.add("grab"); });
  canvas.addEventListener("pointermove", (e) => {
    const old = fingers.get(e.pointerId); if (!old) return; const p = here(e);
    if (spot && Math.hypot(p[0] - spot.p[0], p[1] - spot.p[1]) > 4) spot.moved = true;
    if (fingers.size === 1) e.buttons & 6 || e.shiftKey ? turn(p[0] - old[0], p[1] - old[1]) : pan(old, p);
    else {
      const other = [...fingers].find(([id]) => id !== e.pointerId)[1], gap = (q) => Math.max(20, Math.hypot(q[0] - other[0], q[1] - other[1])), way = (q) => Math.atan2(q[1] - other[1], q[0] - other[0]), centre = (q) => [(q[0] + other[0]) / 2, (q[1] + other[1]) / 2];
      let bend = way(p) - way(old); if (Math.abs(bend) > Math.PI) bend = 0;
      zoom(gap(p) / gap(old), centre(p)); cam.az.cut(cam.az.x - bend); cam.t.cut(clamp(cam.t.x - (centre(p)[1] - centre(old)[1]) * 0.006, 0, 1.48));
    }
    fingers.set(e.pointerId, p);
  });
  const up = (e) => { fingers.delete(e.pointerId); if (!fingers.size) canvas.classList.remove("grab"); if (e.type === "pointerup" && spot && !spot.moved && !e.button) config.onclick?.(spot.p, ground(...spot.p, floorZ[level] ?? 0)); if (!fingers.size) spot = null; };
  canvas.addEventListener("pointerup", up); canvas.addEventListener("pointercancel", up); canvas.addEventListener("contextmenu", (e) => e.preventDefault());
  canvas.addEventListener("wheel", (e) => { e.preventDefault(); stop(); zoom(Math.exp(-clamp(e.deltaY, -200, 200) * (e.ctrlKey ? 0.006 : 0.0015)), here(e)); }, { passive: false });
  canvas.addEventListener("keydown", (e) => {
    const s = { ArrowLeft: [-26, 0], ArrowRight: [26, 0], ArrowUp: [0, -26], ArrowDown: [0, 26] }[e.key], c = [canvas.clientWidth / 2, canvas.clientHeight / 2];
    if (s) { e.preventDefault(); e.shiftKey ? pan(c, [c[0] - s[0] * 2, c[1] - s[1] * 2]) : turn(...s); } else if (e.key === "+" || e.key === "=") zoom(1.2); else if (e.key === "-") zoom(1 / 1.2);
  });
  canvas.addEventListener("webglcontextlost", (e) => e.preventDefault());
  new ResizeObserver(() => wake()).observe(canvas); Studio.lit(wake); look();
  return {
    set, home, seat, scaleOf, rise, lower, plan, to, fitted, laid, wake, P: (...p) => P(...p), ground,
    upTo(n) { seen.forEach((v, g) => v.to(g <= n ? 1 : 0)); wake(); },
    open: (yes, at = level) => { level = at; apart.w = 5; apart.to(yes ? 1 : 0); wake(); },
    cut(f) { cut.to(f); wake(); return f * tall(); },
    focus(box) { if (box) room = box; dim.to(box ? 1 : 0); wake(); },
    set level(n) { level = n; }, get level() { return level; }, get isOpen() { return apart.aim > 0; }, get perPoint() { return 1000 / Math.exp(cam.l.x); }, get floors() { return floorZ; }, get box() { return whole(); }, get groups() { return groups; },
  };
}
