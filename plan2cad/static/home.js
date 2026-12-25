"use strict";
const $ = (id) => document.getElementById(id);
let chosen = null;

function status(text, bad) { $("status").textContent = text; $("status").className = bad ? "bad" : ""; }

async function look(files) {
  const file = files[0];
  if (!file) return;
  if (files.length > 1) {
    if (files.length > 2 || [...files].some((f) => !/\.(pdf|dwg|dxf)$/i.test(f.name))) return status("Drop one drawing, or two versions of one drawing (PDF, DWG or DXF).", true);
    status("Two drawings. Comparing them...");
    const pair = [...files].sort((a, b) => a.lastModified - b.lastModified);  // the older file is the old version
    try { await Handoff.give(pair); location.href = "/compare#open"; } catch (e) { status(e.message, true); }
    return;
  }
  chosen = file; $("ask").hidden = true; $("drop").classList.add("busy");
  status(`Looking at ${file.name}...`);
  try {
    const form = new FormData(); form.append("file", file);
    const reply = await fetch("/api/kind", { method: "POST", body: form }), data = await reply.json();
    if (!reply.ok) throw new Error(typeof data.detail === "string" ? data.detail : "This file could not be opened.");
    if (data.kind === "unsure") { status(""); $("ask").hidden = false; $("ask").querySelector("button").focus(); }
    else await go(data.kind);
  } catch (e) { status(e instanceof TypeError ? "The server does not answer. Start it and try again." : e.message, true); }
  $("drop").classList.remove("busy");
}
async function go(kind) {
  const [say, page] = { plan: ["A building", "plan"], road: ["A road", "marking"], survey: ["A site survey", "survey"] }[kind];
  status(`${say}. Opening it...`);
  await Handoff.give(chosen);
  location.href = `/${page}#open`;
}
$("file").onchange = (e) => { look([...e.target.files]); e.target.value = ""; };
for (const b of $("ask").querySelectorAll("button")) b.onclick = () => go(b.dataset.kind).catch((e) => status(e.message, true));
document.ondragover = (e) => { e.preventDefault(); $("drop").classList.add("over"); };
document.ondragleave = (e) => { if (!e.relatedTarget) $("drop").classList.remove("over"); };
document.ondrop = (e) => { e.preventDefault(); $("drop").classList.remove("over"); look([...e.dataTransfer.files]); };

// The licence. Nothing shows while the program is free to use.
function licence(now, wrong) {
  const box = $("licence"), forever = now.ok && now.name && now.left === null;
  box.hidden = !now.needed;
  if (!now.needed) return;
  const days = `${now.left} ${now.left === 1 ? "day" : "days"}`;
  $("licencesays").textContent = wrong || (now.name ? `Licence: ${now.name}.${forever ? "" : ` ${days} left.`}`
    : `${now.problem ? `${now.problem} ` : ""}${now.ok ? `Free trial: ${days} left.` : `${now.problem ? "" : "The free trial has ended. "}Your files are safe. Put in a licence key to go on.`}${now.computer ? ` This computer's code: ${now.computer}` : ""}`);
  $("licencesays").className = wrong || !now.ok ? "bad" : "note";
  box.querySelector(".row").hidden = Boolean(now.name) && (forever || now.left > 30);
}
fetch("/api/licence").then((r) => r.json()).then((now) => {
  licence(now);
  $("licence").onsubmit = async (e) => {
    e.preventDefault();
    const form = new FormData(); form.append("key", $("licencekey").value);
    try {
      const reply = await fetch("/api/licence", { method: "POST", body: form }), data = await reply.json();
      if (reply.ok) { now = data; $("licencekey").value = ""; }
      licence(now, reply.ok ? "" : data.detail);
    } catch { licence(now, "The program does not answer. Start it again."); }
  };
}).catch(() => {});

// The picture: a flat plan that rises into its 3D model, and lies down again.
(async () => {
  const solid = View3d($("rise"));
  if (!solid) return;
  solid.set(await (await fetch("/static/examples/house-view.json")).json());
  const still = matchMedia("(prefers-reduced-motion: reduce)"), ROUND = 14000;
  const smooth = (x) => { const t = Math.max(0, Math.min(1, x)); return t * t * (3 - 2 * t); };
  const show = (time) => {
    const t = still.matches ? 0.5 : (time % ROUND) / ROUND, up = smooth((t - 0.12) / 0.2) * (1 - smooth((t - 0.86) / 0.14));
    solid.pose({ a: -Math.PI / 2 + up * 0.55 + smooth((t - 0.2) / 0.8) * up * 0.5, e: 1.5707 - up * 0.92, grow: 0.002 + 0.998 * up, far: 1.02 + 0.14 * up });
    if (!still.matches && !document.hidden) requestAnimationFrame(show);
  };
  requestAnimationFrame(show);
  new ResizeObserver(() => solid.home()).observe($("rise"));
  document.addEventListener("visibilitychange", () => { if (!document.hidden) requestAnimationFrame(show); });
})();
