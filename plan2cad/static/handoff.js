"use strict";
// Hands a chosen file from the home page to the page that opens it. It stays in this browser.
const Handoff = (() => {
  const store = (mode, work) => new Promise((done, fail) => {
    const ask = indexedDB.open("plan2cad", 1);
    ask.onupgradeneeded = () => ask.result.createObjectStore("files");
    ask.onerror = () => fail(ask.error);
    ask.onsuccess = () => {
      const job = ask.result.transaction("files", mode), got = work(job.objectStore("files"));
      job.oncomplete = () => { ask.result.close(); done(got.result); };
      job.onerror = () => { ask.result.close(); fail(job.error); };
    };
  });
  return {
    give: (file) => store("readwrite", (s) => s.put(file, "next")),
    async take() {
      if (location.hash !== "#open") return null;
      window.history.replaceState(null, "", location.pathname);
      const file = await store("readonly", (s) => s.get("next"));
      await store("readwrite", (s) => s.delete("next"));
      return file || null;
    },
  };
})();

// A plan that draws itself while the user waits. An empty text ends it.
function sketch(box, text) {
  box.hidden = !text; box.classList.toggle("sketch", !!text);
  if (!text) return;
  const line = document.createElement("p"); line.textContent = text;
  box.innerHTML = '<svg viewBox="0 0 120 90" aria-hidden="true"><path pathLength="1" d="M10 80V10H110V80H70M50 80H10M10 45H45M60 45H110M60 45V10"/><path pathLength="1" d="M50 80A20 20 0 0 1 70 60V80"/><path pathLength="1" d="M45 45A15 15 0 0 1 60 30"/></svg>'; box.append(line);
}
