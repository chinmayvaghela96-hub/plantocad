"use strict";
// A small 3D view: drag to turn, pinch or scroll to zoom, two fingers or right drag to move.
function View3d(canvas) {
  const gl = canvas.getContext("webgl", { antialias: true });
  if (!gl) return null;
  const VERTEX = `attribute vec3 p, n; attribute vec4 c; uniform mat4 m; uniform float grow; varying vec4 color;
    void main() { gl_Position = m * vec4(p.xy, p.z * grow, 1.0);
      float light = 0.86 + 0.14 * n.z + 0.07 * n.x - 0.03 * n.y;
      color = vec4(c.rgb * min(light, 1.0), c.a); }`;
  const FRAGMENT = "precision mediump float; varying vec4 color; void main() { gl_FragColor = color; }";
  const program = gl.createProgram();
  for (const [kind, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]]) {
    const shader = gl.createShader(kind); gl.shaderSource(shader, source); gl.compileShader(shader); gl.attachShader(program, shader);
  }
  gl.linkProgram(program); gl.useProgram(program);
  const slot = (name) => gl.getAttribLocation(program, name), matrix = gl.getUniformLocation(program, "m"), growth = gl.getUniformLocation(program, "grow");
  const SIZE = 10 * 4, INK = [0.11, 0.15, 0.2, 1];
  let grow = 1, span = 30, runs = [], buffer = null, top = Infinity, frame = 0, low = [0, 0, 0], high = [1, 1, 1];
  let eye = { a: -1, e: 0.7, d: 30, at: [0, 0, 0] };

  function set(view) {
    const data = []; runs = []; low = [Infinity, Infinity, Infinity]; high = low.map((v) => -v);
    const add = (points, normal, color) => { for (const p of points) data.push(...p, ...normal, ...color); };
    for (const glass of [false, true]) for (const part of view.parts) {
      const color = view.colors[part.material];
      if (color[3] < 1 !== glass) continue;
      const at = (i) => part.points.slice(3 * i, 3 * i + 3), start = data.length / 10;
      for (let i = 0; i < part.triangles.length; i += 3) {
        const [a, b, c] = part.triangles.slice(i, i + 3).map(at), u = b.map((v, k) => v - a[k]), w = c.map((v, k) => v - a[k]);
        const n = [u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]], l = Math.hypot(...n) || 1;
        add([a, b, c], n.map((v) => v / l), color);
      }
      const middle = data.length / 10;
      add(part.edges.map(at), [0, 0, 1], INK);
      runs.push({ group: part.group, glass, start, middle, end: data.length / 10 });
      for (let i = 0; i < part.points.length; i++) { low[i % 3] = Math.min(low[i % 3], part.points[i]); high[i % 3] = Math.max(high[i % 3], part.points[i]); }
    }
    if (buffer) gl.deleteBuffer(buffer);
    buffer = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buffer); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(data), gl.STATIC_DRAW);
    for (const [name, size, offset] of [["p", 3, 0], ["n", 3, 12], ["c", 4, 24]]) { gl.enableVertexAttribArray(slot(name)); gl.vertexAttribPointer(slot(name), size, gl.FLOAT, false, SIZE, offset); }
    top = Infinity; home();
  }
  function home() {
    const wide = canvas.clientWidth / Math.max(canvas.clientHeight, 1);
    const reach = Math.hypot(...high.map((v, k) => v - low[k])) / 2;
    eye = { a: -1.05, e: 0.62, d: reach / Math.sin(0.3) / Math.min(1, wide) * 0.92, at: high.map((v, k) => (v + low[k]) / 2) };
    span = eye.d;
    draw();
  }
  const axes = () => {
    const { a, e } = eye, back = [Math.cos(e) * Math.cos(a), Math.cos(e) * Math.sin(a), Math.sin(e)];
    return [[-Math.sin(a), Math.cos(a), 0], [-Math.sin(e) * Math.cos(a), -Math.sin(e) * Math.sin(a), Math.cos(e)], back];
  };
  function draw() { if (!frame) frame = requestAnimationFrame(() => { frame = 0; paint(); }); }
  function paint() {
    const d = devicePixelRatio || 1, w = Math.round(canvas.clientWidth * d), h = Math.round(canvas.clientHeight * d);
    if (!w || !h || !runs.length) return;
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    const [right, up, back] = axes(), from = eye.at.map((v, k) => v + back[k] * eye.d);
    const dot = (u, v) => u[0] * v[0] + u[1] * v[1] + u[2] * v[2], f = 1 / Math.tan(0.3), near = eye.d / 50, far = eye.d * 6 + 200;
    const sx = f / (w / h), z = (far + near) / (near - far), zw = 2 * far * near / (near - far);
    const row = [[...right, -dot(right, from)], [...up, -dot(up, from)], [...back, -dot(back, from)]], m = [];
    for (let c = 0; c < 4; c++) m.push(sx * row[0][c], f * row[1][c], z * row[2][c] + (c === 3 ? zw : 0), -row[2][c]);
    gl.viewport(0, 0, w, h); gl.clearColor(0.955, 0.965, 0.975, 1); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.enable(gl.DEPTH_TEST); gl.enable(gl.POLYGON_OFFSET_FILL); gl.polygonOffset(1, 1);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA); gl.uniformMatrix4fv(matrix, false, new Float32Array(m)); gl.uniform1f(growth, grow);
    const shown = runs.filter((r) => r.group <= top);
    gl.disable(gl.BLEND); gl.depthMask(true);
    for (const r of shown) { if (!r.glass) gl.drawArrays(gl.TRIANGLES, r.start, r.middle - r.start); gl.drawArrays(gl.LINES, r.middle, r.end - r.middle); }
    gl.enable(gl.BLEND); gl.depthMask(false);
    for (const r of shown) if (r.glass) gl.drawArrays(gl.TRIANGLES, r.start, r.middle - r.start);
    gl.depthMask(true);
  }
  function turn(dx, dy) { eye.a -= dx * 0.008; eye.e = Math.max(-0.2, Math.min(1.5707, eye.e + dy * 0.008)); draw(); }
  function move(dx, dy) {
    const [right, up] = axes(), k = 2 * eye.d * Math.tan(0.3) / canvas.clientHeight;
    eye.at = eye.at.map((v, i) => v - right[i] * dx * k + up[i] * dy * k); draw();
  }
  function zoom(factor) { eye.d = Math.max(1, Math.min(2000, eye.d * factor)); draw(); }

  const fingers = new Map();
  canvas.onpointerdown = (e) => { canvas.setPointerCapture(e.pointerId); fingers.set(e.pointerId, [e.clientX, e.clientY]); };
  canvas.onpointermove = (e) => {
    const old = fingers.get(e.pointerId);
    if (!old) return;
    const now = [e.clientX, e.clientY], dx = now[0] - old[0], dy = now[1] - old[1];
    if (fingers.size === 1) e.buttons & 6 || e.shiftKey ? move(dx, dy) : turn(dx, dy);
    else {
      const other = [...fingers].find(([id]) => id !== e.pointerId)[1];
      const gap = (p) => Math.max(20, Math.hypot(p[0] - other[0], p[1] - other[1]));
      zoom(gap(old) / gap(now)); move(dx / 2, dy / 2);
    }
    fingers.set(e.pointerId, now);
  };
  canvas.onpointerup = canvas.onpointercancel = (e) => fingers.delete(e.pointerId);
  canvas.oncontextmenu = (e) => e.preventDefault();
  canvas.addEventListener("wheel", (e) => { e.preventDefault(); zoom(Math.exp(Math.max(-200, Math.min(200, e.deltaY)) * 0.0015)); }, { passive: false });
  canvas.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: [-20, 0], ArrowRight: [20, 0], ArrowUp: [0, -20], ArrowDown: [0, 20] }[e.key];
    if (step) { e.preventDefault(); e.shiftKey ? move(...step) : turn(...step); }
    else if (e.key === "+" || e.key === "=") zoom(0.85); else if (e.key === "-") zoom(1.18);
  });
  canvas.addEventListener("webglcontextlost", (e) => e.preventDefault());
  new ResizeObserver(draw).observe(canvas);
  return { set, home, pose(to) { grow = to.grow; eye.a = to.a; eye.e = to.e; eye.d = span * to.far; draw(); }, upTo(group) { top = group; draw(); } };
}
