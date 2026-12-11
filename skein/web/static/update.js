// Updates (see skein/updates.py). When a newer Skein is out, a pill in the status bar says
// "Update ready — restart to install". Clicking it downloads the installer, checks it, closes
// Skein and installs; this page waits for Skein to come back and reloads. A copy installed with
// install.ps1 can't update itself: its pill opens a note saying how to update instead.
(() => {
  "use strict";
  // Only on this computer: phones can't install updates.
  if (!["127.0.0.1", "localhost"].includes(location.hostname)) return;
  let token = "";
  try { token = localStorage.getItem("skein-token") || ""; } catch (e) { /* private window */ }
  const bar = document.getElementById("statusBar");
  if (!token || !bar) return;

  const NAME = (window.BRAND && window.BRAND.name) || "Skein";
  const HIDDEN = "skein-update-hidden";
  const pill = document.createElement("button");
  pill.type = "button";
  pill.className = "sb-item update-pill";
  pill.hidden = true;
  bar.insertBefore(pill, document.getElementById("keysBtn"));
  let card = null, state = null, last = 0, installing = false, waitedFrom = 0, before = "";

  async function call(path, body) {
    const opts = { headers: { "X-Skein-Token": token } };
    if (body !== undefined) {
      opts.method = "POST";
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const r = await fetch(path, opts);
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || `Request failed (${r.status})`);
    return data;
  }
  const hiddenFor = () => { try { return localStorage.getItem(HIDDEN) || ""; } catch (e) { return ""; } };
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function show(text, title, busy) {
    pill.innerHTML = (busy ? '<span class="spinner" aria-hidden="true"></span>' : '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 19V6M6.5 11.5 12 6l5.5 5.5"/></svg>') + `<span>${esc(text)}</span>`;
    pill.title = title || text;
    pill.disabled = !!busy;
    pill.hidden = false;
  }

  function render() {
    const s = state;
    if (!s) return;
    if (installing || s.status === "downloading" || s.status === "installing") {
      const [done, total] = s.progress || [0, 0];
      show(s.status === "downloading" && total ? `Downloading the update… ${Math.min(99, Math.round((100 * done) / total))}%` : `Installing the update… ${NAME} reopens by itself`, "", true);
      return;
    }
    if (s.status === "error" && s.error && s.available && s.installer) { show("Update failed — try again", s.error); return; }
    if (!s.available || (!s.installer && hiddenFor() === s.latest)) { pill.hidden = true; return; }
    if (s.installer) show("Update ready — restart to install", `${NAME} ${s.latest} is ready (you have ${s.current}). ${NAME} closes for a moment and opens again.`);
    else show(`${NAME} ${s.latest} is out`, "How to update");
  }

  async function refresh() {
    last = Date.now();
    try { state = await call("/api/update"); } catch (e) { return; }
    render();
    // Skein looks for updates as it starts: ask again once that has finished.
    if (state.enabled && (!state.checked || state.status === "checking")) setTimeout(refresh, 5000);
  }

  function closeCard() { if (card) { card.remove(); card = null; } }
  function openNote() {
    closeCard();
    card = document.createElement("div");
    card.className = "update-card";
    card.setAttribute("role", "dialog");
    card.innerHTML = `<strong>${esc(NAME)} ${esc(state.latest)} is out</strong><p class="fine">${esc(state.note)}</p>`
      + `<div class="actions"><a class="btn small primary" href="${esc(state.page)}" target="_blank" rel="noopener noreferrer">Get the installer</a>`
      + `<button class="btn small ghost" type="button" data-hide>Don't show again for this version</button></div>`;
    card.querySelector("[data-hide]").addEventListener("click", () => {
      try { localStorage.setItem(HIDDEN, state.latest); } catch (e) { /* ignore */ }
      closeCard();
      render();
    });
    document.body.appendChild(card);
  }

  // After "restart to install": follow the download, then wait for Skein to come back newer.
  async function follow() {
    try {
      state = await call("/api/update");
      if (waitedFrom && state.current !== before) { location.reload(); return; }
      if (state.status === "error") { installing = false; render(); return; }
    } catch (e) {
      if (!waitedFrom) waitedFrom = Date.now(); // the server has closed: the installer is running
    }
    if (!waitedFrom && state && state.status === "installing") waitedFrom = Date.now();
    if (waitedFrom && Date.now() - waitedFrom > 5 * 60 * 1000) {
      installing = false;
      show(`${NAME} didn't come back`, `If ${NAME} doesn't open again by itself, open it from the Start menu.`);
      return;
    }
    render();
    setTimeout(follow, 1500);
  }

  pill.addEventListener("click", async () => {
    if (!state) return;
    if (!state.installer) { card ? closeCard() : openNote(); return; }
    try {
      before = state.current;
      state = await call("/api/update/install", {});
      installing = true;
      waitedFrom = 0;
      render();
      setTimeout(follow, 800);
    } catch (e) {
      show(e.message, e.message);
      setTimeout(render, 6000);
    }
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeCard(); });
  document.addEventListener("click", (e) => { if (card && !card.contains(e.target) && e.target !== pill && !pill.contains(e.target)) closeCard(); });
  // The server checks GitHub when it starts and once a day; ask it now and then.
  setTimeout(refresh, 2000);
  setInterval(() => { if (!installing) refresh(); }, 15 * 60 * 1000);
  window.addEventListener("focus", () => { if (!installing && Date.now() - last > 5 * 60 * 1000) refresh(); });
})();
