// aqua app window. Talks to the local aqua server (aqua/web/server.py).
(() => {
  "use strict";
  const BRAND = window.BRAND || { name: "aqua", suggestions: [] };
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  // ---- token: passed once in the URL fragment, then kept in localStorage ----
  const hashToken = new URLSearchParams(location.hash.slice(1)).get("t");
  if (hashToken) {
    localStorage.setItem("aqua-token", hashToken);
    history.replaceState(null, "", location.pathname);
  }
  const TOKEN = localStorage.getItem("aqua-token") || "";

  // ---- icons ----
  const P = {
    terminal: '<path d="M4 5h16v14H4z"/><path d="m8 10 2.5 2L8 14M13 14h3"/>',
    file: '<path d="M7 3h7l4 4v14H7z"/><path d="M14 3v4h4"/>',
    filePlus: '<path d="M7 3h7l4 4v14H7z"/><path d="M14 3v4h4M12.5 11v6M9.5 14h6"/>',
    pencil: '<path d="M5 19l1-4L16 5l3 3L9 18z"/><path d="M14 7l3 3"/>',
    folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    search: '<circle cx="11" cy="11" r="6"/><path d="m20 20-4.5-4.5"/>',
    bulb: '<path d="M12 3a6 6 0 0 0-6 6c0 2.4 1.3 3.8 2.4 5 .8.8 1.1 1.6 1.1 2.5V18h5v-1.5c0-.9.3-1.7 1.1-2.5 1.1-1.2 2.4-2.6 2.4-5a6 6 0 0 0-6-6ZM10 21h4"/>',
    book: '<path d="M5 4.5A1.5 1.5 0 0 1 6.5 3H19v15H6.5A1.5 1.5 0 0 0 5 19.5v-15ZM5 19.5A1.5 1.5 0 0 0 6.5 21H19"/>',
    globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 2.7 3.8 5.7 3.8 9s-1.3 6.3-3.8 9c-2.5-2.7-3.8-5.7-3.8-9S9.5 5.7 12 3z"/>',
    check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
    x: '<path d="M6 6l12 12M18 6 6 18"/>',
    shield: '<path d="M12 3 5 6v5c0 4.5 3 8.3 7 10 4-1.7 7-5.5 7-10V6z"/><path d="M12 8v5M12 16.5v.01"/>',
    back: '<path d="M15 6l-6 6 6 6"/>',
    team: '<circle cx="9" cy="8" r="3.2"/><path d="M3.5 19c.6-3.2 2.8-5 5.5-5s4.9 1.8 5.5 5"/><circle cx="17" cy="9.5" r="2.4"/><path d="M15.5 14.3c2.6-.4 4.4 1.2 5 4.2"/>',
  };
  const icon = (name) => `<svg viewBox="0 0 24 24" aria-hidden="true">${P[name] || P.terminal}</svg>`;
  const TOOLS = {
    run_shell: ["terminal", "Ran"],
    read_file: ["file", "Read"],
    write_file: ["filePlus", "Wrote"],
    edit_file: ["pencil", "Edited"],
    list_files: ["folder", "Listed"],
    search_files: ["search", "Searched for"],
    memory: ["bulb", "Memory"],
    skill_view: ["book", "Opened skill"],
    skill_manage: ["book", "Skill"],
    web_search: ["globe", "Searched the web for"],
    web_fetch: ["globe", "Read"],
    delegate: ["team", "Asked"],
  };
  const RUNNING_VERB = { run_shell: "Running", read_file: "Reading", write_file: "Writing", edit_file: "Editing", list_files: "Listing", search_files: "Searching for", delegate: "Asking" };

  // ---- tiny markdown renderer (input is escaped first) ----
  function inline(s) {
    return s
      .replace(/`([^`]+)`/g, (_, c) => `<code>${c}</code>`)
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[^*])\*([^*\s][^*]*)\*/g, "$1<em>$2</em>")
      .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
  }
  function markdown(src) {
    const lines = String(src || "").replace(/\r/g, "").split("\n");
    let out = "", para = [], list = null, i = 0;
    const flushPara = () => { if (para.length) { out += `<p>${inline(esc(para.join("\n"))).replace(/\n/g, "<br>")}</p>`; para = []; } };
    const flushList = () => { if (list) { out += `<${list.tag}>${list.items.map((x) => `<li>${inline(esc(x))}</li>`).join("")}</${list.tag}>`; list = null; } };
    while (i < lines.length) {
      const line = lines[i];
      const fence = line.match(/^```(\S*)/);
      if (fence) {
        flushPara(); flushList();
        const code = [];
        i++;
        while (i < lines.length && !lines[i].startsWith("```")) code.push(lines[i++]);
        i++;
        out += `<pre><button class="copy" type="button">Copy</button><code>${esc(code.join("\n"))}</code></pre>`;
        continue;
      }
      const h = line.match(/^(#{1,6})\s+(.*)/);
      const ul = line.match(/^\s*[-*+]\s+(.*)/);
      const ol = line.match(/^\s*\d+[.)]\s+(.*)/);
      if (h) { flushPara(); flushList(); out += `<h${h[1].length > 2 ? 4 : 3}>${inline(esc(h[2]))}</h${h[1].length > 2 ? 4 : 3}>`; }
      else if (ul || ol) {
        flushPara();
        const tag = ul ? "ul" : "ol";
        if (!list || list.tag !== tag) { flushList(); list = { tag, items: [] }; }
        list.items.push((ul || ol)[1]);
      } else if (!line.trim()) { flushPara(); flushList(); }
      else { flushList(); para.push(line); }
      i++;
    }
    flushPara(); flushList();
    return out;
  }

  // ---- API ----
  async function api(path, body) {
    const opts = { headers: { "X-Aqua-Token": TOKEN } };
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

  // ---- state ----
  let S = null;            // last /api/state
  let live = null;         // the reply being streamed: {el, text, thinkingEl}
  let pendingTool = [];    // tool cards waiting for their result
  let lastError = null;
  const thread = $("thread"), scroll = $("scroll"), input = $("input");

  function toast(msg) {
    const t = $("toast");
    t.textContent = msg;
    t.hidden = false;
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => { t.hidden = true; }, 3200);
  }

  function nearBottom() { return scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 140; }
  function toBottom(force) { if (force || nearBottom()) scroll.scrollTop = scroll.scrollHeight; }

  // ---- rendering ----
  function welcome() {
    const hour = new Date().getHours();
    const hello = hour < 5 ? "Up late?" : hour < 12 ? "Good morning." : hour < 18 ? "Good afternoon." : "Good evening.";
    const sugg = (BRAND.suggestions || []).map((s, n) =>
      `<button class="suggestion" type="button" data-n="${n}"><strong>${esc(s.title)}</strong><span>${esc(s.text)}</span></button>`).join("");
    return `<section class="welcome">
      <div class="ripple" aria-hidden="true">
        <svg viewBox="0 96 800 204" preserveAspectRatio="xMidYMax slice">
          <defs>
            <linearGradient id="wa" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#5be0ec"/><stop offset="1" stop-color="#12b3c4"/></linearGradient>
            <linearGradient id="wb" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#12b3c4"/><stop offset="1" stop-color="#0a7d8b"/></linearGradient>
            <linearGradient id="wc" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#0a6f7e"/><stop offset="1" stop-color="#05303b"/></linearGradient>
          </defs>
          <ellipse class="ring" cx="400" cy="214" rx="120" ry="26" stroke-width="2.5"/>
          <ellipse class="ring r2" cx="400" cy="214" rx="120" ry="26" stroke-width="2.5"/>
          <ellipse class="ring r3" cx="400" cy="214" rx="120" ry="26" stroke-width="2.5"/>
          <path d="M0 222 C90 204 170 206 260 220 S440 238 540 222 S700 202 800 214 V300 H0Z" fill="url(#wa)" opacity=".55"/>
          <path d="M0 246 C110 230 200 236 300 248 S480 262 580 246 S720 230 800 240 V300 H0Z" fill="url(#wb)" opacity=".85"/>
          <path d="M0 272 C120 260 230 264 330 274 S520 286 620 272 S740 262 800 268 V300 H0Z" fill="url(#wc)"/>
          <g transform="translate(373 112) scale(.86)">
            <path d="M32 3C32 3 11 27.5 11 41.5a21 21 0 0 0 42 0C53 27.5 32 3 32 3Z" fill="url(#wa)"/>
            <path d="M12.5 46c6-4.5 12.5-4.5 19.5 0s13.5 4.5 19.5 0c-1.6 9.6-9.7 16.5-19.5 16.5S14.1 55.6 12.5 46Z" fill="#0a7d8b"/>
            <path d="M20.5 36.5c.8-5.5 4.3-11 8-15.8" fill="none" stroke="#fff" stroke-opacity=".8" stroke-width="3.2" stroke-linecap="round"/>
          </g>
        </svg>
      </div>
      <h2>${esc(hello)} ${esc(BRAND.prompt || "What should we get done?")}</h2>
      <p class="lead">${esc(BRAND.tagline || "")} It can run commands, work with your files and remember what matters to you.</p>
      <div class="suggest">${sugg}</div>
    </section>`;
  }

  function toolHTML(item) {
    const [ic, verb] = TOOLS[item.name] || ["terminal", item.name];
    const running = item.status === "pending";
    const shownVerb = running ? (RUNNING_VERB[item.name] || verb) : verb;
    const state = running ? '<span class="spinner" aria-label="Running"></span>' : item.status === "error" ? icon("x") : icon("check");
    const out = item.output ? `<pre>${esc(item.output)}</pre>` : "";
    const cls = running ? "" : item.status === "error" ? "error" : "done";
    return `<details class="tool ${cls}"><summary><span class="ticon">${icon(ic)}</span><span class="verb">${esc(shownVerb)}</span><span class="arg">${esc(item.summary)}</span><span class="state">${state}</span></summary>${out}</details>`;
  }

  function itemHTML(item) {
    if (item.kind === "user") return `<div class="msg-user">${esc(item.text)}</div>`;
    if (item.kind === "assistant") return `<div class="msg-ai"><img src="logo.svg" alt=""><div class="md">${markdown(item.text)}</div></div>`;
    if (item.kind === "tool") return toolHTML(item);
    if (item.kind === "web") {
      const [, verb] = TOOLS[item.name] || ["globe", item.name];
      return `<div class="web">${icon("globe")}<span>${esc(verb)} ${esc(item.summary)}</span></div>`;
    }
    return "";
  }

  function approvalHTML(a) {
    return `<div class="approve" data-approval="${esc(a.id)}">
      <div class="approve-head">${icon("shield")}<span>${esc(BRAND.name)} wants to do this</span></div>
      <pre>${esc(a.description)}</pre>
      <div class="actions">
        <button class="btn primary" type="button" data-decision="allow">Allow</button>
        <button class="btn" type="button" data-decision="always">Allow everything this session</button>
        <button class="btn ghost" type="button" data-decision="deny">Don't allow</button>
      </div></div>`;
  }

  function renderThread() {
    live = null;
    pendingTool = [];
    const items = S.items || [];
    let html = items.length || S.running ? items.map(itemHTML).join("") : welcome();
    html += (S.approvals || []).map(approvalHTML).join("");
    if (S.running && !(S.approvals || []).length) html += '<div class="typing" aria-label="Working"><i></i><i></i><i></i></div>';
    if (lastError) html += `<div class="error-card"><strong>Something went wrong.</strong> ${esc(lastError)}</div>`;
    thread.innerHTML = html;
    pendingTool = [...thread.querySelectorAll(".tool:not(.done):not(.error)")];
  }

  function renderSide() {
    $("wordmark").textContent = BRAND.name;
    document.title = BRAND.name;
    const list = S.sessions || [];
    $("sessions").innerHTML = list.length
      ? list.map((s) => `<button class="session${s.id === S.session.id ? " active" : ""}" type="button" data-session="${esc(s.id)}" title="${esc(s.title)}">${esc(s.title)}</button>`).join("")
      : '<p class="sessions-empty">Your chats will appear here.</p>';
    $("modelName").textContent = S.config.model;
    $("modelKind").textContent = S.config.provider === "ollama" ? "on this PC" : "Claude";
    $("chatTitle").textContent = S.session.title || "New chat";
    $("askToggle").checked = S.config.approvals !== "auto";
    $("composerNote").textContent = S.config.approvals === "auto"
      ? `${BRAND.name} will run commands and change files without asking.`
      : `${BRAND.name} asks before it runs commands or changes files.`;
  }

  function setRunning(on) {
    $("send").hidden = on;
    $("stop").hidden = !on;
  }

  function renderAll() {
    renderSide();
    renderThread();
    setRunning(S.running);
    updateSend();
    if (!$("panel").hidden) renderPanel();
  }

  async function refresh(scrollDown) {
    try {
      S = await api("/api/state");
    } catch (e) {
      thread.innerHTML = `<div class="error-card"><strong>Can't reach ${esc(BRAND.name)}.</strong> ${esc(e.message)}. Open it again from the ${esc(BRAND.name)} shortcut, or run <code>aqua ui</code>.</div>`;
      return;
    }
    renderAll();
    if (thread.querySelector(".welcome")) scroll.scrollTop = 0;
    else if (scrollDown) toBottom(true);
  }

  // ---- live updates ----
  function removeTyping() { thread.querySelectorAll(".typing").forEach((n) => n.remove()); }
  function addTyping() { removeTyping(); thread.insertAdjacentHTML("beforeend", '<div class="typing" aria-label="Working"><i></i><i></i><i></i></div>'); }

  function liveReply() {
    if (!live) {
      thread.querySelector(".welcome")?.remove();
      removeTyping();
      thread.insertAdjacentHTML("beforeend", '<div class="msg-ai"><img src="logo.svg" alt=""><div class="md"></div></div>');
      const el = thread.lastElementChild.querySelector(".md");
      live = { el, text: "", thinking: "" };
    }
    return live;
  }

  let frame = 0;
  function paintLive() {
    if (frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      if (!live) return;
      const stick = nearBottom();
      const think = live.thinking ? `<div class="thinking-text">${esc(live.thinking)}</div>` : "";
      live.el.innerHTML = think + markdown(live.text);
      const last = live.el.lastElementChild;
      if (last && live.text) last.classList.add("cursor");
      if (stick) toBottom(true);
    });
  }

  function endLive() {
    if (live) {
      live.el.querySelectorAll(".cursor").forEach((n) => n.classList.remove("cursor"));
      if (!live.text.trim() && !live.thinking) live.el.parentElement.remove();
    }
    live = null;
  }

  const handlers = {
    turn_start(ev) {
      lastError = null;
      const last = thread.lastElementChild;
      if (!(last && last.classList.contains("typing") && last.previousElementSibling?.dataset.optimistic === ev.text)) {
        thread.querySelector(".welcome")?.remove();
        thread.insertAdjacentHTML("beforeend", `<div class="msg-user">${esc(ev.text)}</div>`);
        addTyping();
      }
      setRunning(true);
      toBottom(true);
    },
    text(ev) { liveReply().text += ev.delta; paintLive(); },
    thinking(ev) { liveReply().thinking += ev.delta; paintLive(); },
    block_end() { endLive(); },
    tool_call(ev) {
      endLive();
      removeTyping();
      thread.insertAdjacentHTML("beforeend", toolHTML({ name: ev.name, summary: ev.summary, status: "pending" }));
      pendingTool.push(thread.lastElementChild);
      toBottom();
    },
    tool_result(ev) {
      const card = pendingTool.shift();
      if (card) card.outerHTML = toolHTML({ name: ev.name, summary: card.querySelector(".arg").textContent, status: ev.is_error ? "error" : "done", output: ev.output });
      addTyping();
      toBottom();
    },
    web(ev) {
      endLive();
      thread.insertAdjacentHTML("beforeend", itemHTML({ kind: "web", name: ev.name, summary: ev.summary }));
      toBottom();
    },
    notice(ev) {
      endLive();
      thread.insertAdjacentHTML("beforeend", `<div class="notice">${esc(ev.message)}</div>`);
      toBottom();
    },
    approval(ev) {
      endLive();
      removeTyping();
      thread.insertAdjacentHTML("beforeend", approvalHTML(ev));
      toBottom(true);
      thread.querySelector(`[data-approval="${CSS.escape(ev.id)}"] .btn.primary`)?.focus({ preventScroll: true });
    },
    approval_resolved(ev) {
      const card = thread.querySelector(`[data-approval="${CSS.escape(ev.id)}"]`);
      if (!card) return;
      const ok = ev.decision !== "deny";
      card.outerHTML = `<div class="resolved">${icon(ok ? "check" : "x")}<span>${ok ? (ev.decision === "always" ? "Allowed, and won't ask again this session" : "Allowed") : "Not allowed"}</span></div>`;
      if (ok) addTyping();
    },
    settings() { refresh(); },
    turn_end(ev) {
      endLive();
      lastError = ev.error || null;
      refresh(true);
    },
  };

  function connect() {
    const es = new EventSource(`/api/events?t=${encodeURIComponent(TOKEN)}`);
    let opened = false;
    es.onopen = () => { if (opened) refresh(); opened = true; };
    es.onmessage = (m) => {
      let ev;
      try { ev = JSON.parse(m.data); } catch { return; }
      (handlers[ev.type] || (() => {}))(ev);
    };
  }

  // ---- composer ----
  function autosize() { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 220) + "px"; }
  function updateSend() { $("send").disabled = !input.value.trim(); }
  async function send(text) {
    text = (text ?? input.value).trim();
    if (!text || (S && S.running)) return;
    input.value = "";
    autosize(); updateSend();
    lastError = null;
    thread.querySelector(".welcome")?.remove();
    thread.querySelector(".error-card")?.remove();
    thread.insertAdjacentHTML("beforeend", `<div class="msg-user" data-optimistic="${esc(text)}">${esc(text)}</div>`);
    addTyping();
    setRunning(true);
    if (S) S.running = true;
    toBottom(true);
    try {
      await api("/api/chat", { text });
    } catch (e) {
      setRunning(false);
      if (S) S.running = false;
      removeTyping();
      toast(e.message);
    }
  }
  $("composer").addEventListener("submit", (e) => { e.preventDefault(); send(); });
  input.addEventListener("input", () => { autosize(); updateSend(); });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
  });
  $("stop").addEventListener("click", () => api("/api/stop", {}).catch((e) => toast(e.message)));

  // ---- clicks in the conversation ----
  thread.addEventListener("click", async (e) => {
    const sug = e.target.closest(".suggestion");
    if (sug) { const s = BRAND.suggestions[+sug.dataset.n]; if (s) send(s.text); return; }
    const dec = e.target.closest("[data-decision]");
    if (dec) {
      const card = dec.closest("[data-approval]");
      card.querySelectorAll("button").forEach((b) => { b.disabled = true; });
      try { await api("/api/approve", { id: card.dataset.approval, decision: dec.dataset.decision }); }
      catch (err) { toast(err.message); card.querySelectorAll("button").forEach((b) => { b.disabled = false; }); }
      return;
    }
    const copy = e.target.closest(".copy");
    if (copy) {
      const code = copy.parentElement.querySelector("code").textContent;
      navigator.clipboard?.writeText(code).then(() => { copy.textContent = "Copied"; setTimeout(() => { copy.textContent = "Copy"; }, 1400); });
    }
  });

  // ---- sidebar ----
  const app = $("app");
  function closeSide() { app.classList.remove("side-open"); if ($("panel").hidden) $("scrim").hidden = true; }
  $("menuBtn").addEventListener("click", () => { app.classList.add("side-open"); $("scrim").hidden = false; });
  $("newChat").addEventListener("click", async () => {
    try { await api("/api/new", {}); lastError = null; closeSide(); await refresh(); input.focus(); }
    catch (e) { toast(e.message); }
  });
  $("sessions").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-session]");
    if (!b) return;
    try { await api("/api/resume", { id: b.dataset.session }); lastError = null; closeSide(); await refresh(true); }
    catch (err) { toast(err.message); }
  });
  $("askToggle").addEventListener("change", async (e) => {
    try { await api("/api/settings", { approvals: e.target.checked ? "ask" : "auto" }); await refresh(); }
    catch (err) { toast(err.message); e.target.checked = !e.target.checked; }
  });

  // ---- side panel: memory, skills, settings ----
  let panel = null, skillOpen = null;
  function openPanel(name) {
    panel = name; skillOpen = null;
    app.classList.remove("side-open");
    $("panel").hidden = false; $("scrim").hidden = false;
    renderPanel();
    $("panelClose").focus();
  }
  function closePanel() { $("panel").hidden = true; $("scrim").hidden = true; panel = null; app.classList.remove("side-open"); }
  document.querySelectorAll("[data-panel]").forEach((b) => b.addEventListener("click", () => openPanel(b.dataset.panel)));
  $("panelClose").addEventListener("click", closePanel);
  $("scrim").addEventListener("click", () => { closePanel(); closeSide(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { closePanel(); closeSide(); } });

  function memorySection(target, title, sub) {
    const m = S.memory[target];
    const [used, limit] = m.usage.replace(" chars", "").split("/").map(Number);
    const pct = limit ? Math.min(100, Math.round((used / limit) * 100)) : 0;
    const rows = m.entries.length
      ? `<ul class="entries">${m.entries.map((t) => `<li class="entry"><span>${esc(t)}</span><button type="button" data-forget="${esc(target)}" data-text="${esc(t)}" aria-label="Forget this">${icon("x")}</button></li>`).join("")}</ul>`
      : `<p class="empty">Nothing yet.</p>`;
    return `<section><h3>${esc(title)}</h3><p class="sub">${esc(sub)}</p>
      <div class="meter" title="${esc(m.usage)} used"><i style="width:${pct}%"></i></div>${rows}
      <form class="add-row" data-remember="${esc(target)}"><input class="field" name="text" placeholder="Add something to remember" aria-label="Add to ${esc(title)}"><button class="btn" type="submit">Add</button></form></section>`;
  }

  function helperCard(h, canOpen) {
    const pill = h.installed ? '<span class="pill ok">Installed</span>' : '<span class="pill">Not installed</span>';
    const exp = h.experimental ? '<span class="pill warn">Experimental</span>' : "";
    let actions;
    if (!h.installed) {
      actions = canOpen
        ? `<button class="btn primary" type="button" data-team-install="${esc(h.key)}">Install</button>`
        : `<p class="fine">Install it with: <code>${esc(h.install)}</code></p>`;
    } else {
      actions = (canOpen
        ? `<button class="btn" type="button" data-team-login="${esc(h.key)}">Sign in</button>`
        : `<p class="fine">Sign in by running <code>${esc(h.login)}</code> once.</p>`)
        + `<button class="btn" type="button" data-team-test="${esc(h.key)}">Test</button>`;
    }
    return `<section class="helper" data-key="${esc(h.key)}">
      <div class="helper-head"><strong>${esc(h.name)}</strong>${pill}${exp}</div>
      <p class="maker">${esc(h.product)} by ${esc(h.maker)}</p>
      <p class="sub">Good at ${esc(h.good_at)}.</p>
      <p class="fine">Needs ${esc(h.account)}.</p>
      <div class="actions">${actions}</div>
      <p class="fine test-result" aria-live="polite"></p></section>`;
  }

  async function renderPanel() {
    const body = $("panelBody");
    if (panel === "memory") {
      $("panelTitle").textContent = "Memory";
      body.innerHTML = memorySection("user", "About you", `What ${BRAND.name} knows about you. It updates this as it learns.`)
        + memorySection("memory", `${BRAND.name}'s notes`, "Facts about your computer, projects and lessons learned.")
        + `<p class="fine">Changes apply from your next new chat.</p>`;
    } else if (panel === "skills") {
      $("panelTitle").textContent = "Skills";
      if (skillOpen) {
        body.innerHTML = '<p class="empty">Loading…</p>';
        try {
          const s = await api(`/api/skill?name=${encodeURIComponent(skillOpen)}`);
          body.innerHTML = `<button class="back" type="button" data-skill-back>${icon("back")} All skills</button>
            <section><h3><code>${esc(s.name)}</code></h3><p class="sub">${esc(s.description)}</p><div class="md">${markdown(s.body)}</div></section>
            <div class="actions"><button class="btn danger" type="button" data-skill-delete="${esc(s.name)}">Delete this skill</button></div>`;
        } catch (e) { body.innerHTML = `<p class="empty">${esc(e.message)}</p>`; }
        return;
      }
      body.innerHTML = `<p class="sub">Step-by-step procedures ${esc(BRAND.name)} wrote for itself after working out how to do something. It uses them when a similar task comes up.</p>`
        + (S.skills.length ? S.skills.map((s) => `<button class="skill" type="button" data-skill="${esc(s.name)}"><strong>${esc(s.name)}</strong><span>${esc(s.description)}</span></button>`).join("")
          : `<p class="empty">No skills yet. They appear as ${esc(BRAND.name)} learns how to do things for you.</p>`);
    } else if (panel === "team") {
      $("panelTitle").textContent = "Team";
      body.innerHTML = '<p class="empty">Checking what\'s installed…</p>';
      let t;
      try { t = await api("/api/team"); } catch (e) { body.innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
      if (panel !== "team") return;
      const ready = t.helpers.filter((h) => h.installed).length;
      body.innerHTML = `<p class="sub">${esc(BRAND.name)} leads, and these AI agents do the heavy lifting. Ask for something big, like <em>"have Claude build it and ChatGPT review it"</em>, and ${esc(BRAND.name)} splits up the work, hands it out and checks the results. Each one runs on this computer with your own account at that company.</p>`
        + t.helpers.map((h) => helperCard(h, t.can_open_windows)).join("")
        + `<p class="fine">${ready ? `${ready} ready.` : "None installed yet."} ${esc(BRAND.name)} asks you before a helper changes any files. New helpers join from your next new chat.</p>`
        + `<div class="actions"><button class="btn ghost" type="button" data-team-refresh>Check again</button></div>`;
    } else if (panel === "settings") {
      $("panelTitle").textContent = "Settings";
      const c = S.config;
      const isOllama = c.provider === "ollama";
      body.innerHTML = `<section class="setting"><label class="lbl">Brain</label>
          <div class="seg" role="group" aria-label="Model source">
            <button type="button" data-provider="ollama" aria-pressed="${isOllama}"><strong>On this PC</strong><span>Free, private, via Ollama</span></button>
            <button type="button" data-provider="anthropic" aria-pressed="${!isOllama}"><strong>Claude</strong><span>Smartest, needs an API key</span></button>
          </div></section>
        <section class="setting"><label class="lbl" for="modelField">Model</label>
          <input class="field" id="modelField" value="${esc(isOllama ? c.ollama_model : c.claude_model)}" list="modelList" spellcheck="false">
          <datalist id="modelList">${(isOllama ? ["qwen3:8b", "qwen3:4b", "qwen3:14b"] : ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"]).map((m) => `<option value="${m}">`).join("")}</datalist>
          <p class="fine">${isOllama ? "Download other models with <code>ollama pull name</code> first." : "Sonnet and Haiku cost less than Opus."}</p></section>
        <section class="setting">
          <div class="row-switch"><span>Ask before running commands or changing files</span>
            <label class="switch"><input type="checkbox" id="setAsk" ${c.approvals !== "auto" ? "checked" : ""}><span class="track"></span></label></div>
          <div class="row-switch"><span>Show reasoning summaries (Claude)</span>
            <label class="switch"><input type="checkbox" id="setThink" ${c.show_thinking ? "checked" : ""}><span class="track"></span></label></div>
        </section>
        <div class="actions"><button class="btn primary" type="button" id="saveSettings">Save</button></div>
        <p class="fine">Changing the brain or model starts a new chat. Working folder: <code>${esc(S.cwd)}</code>. Version ${esc(S.version)}.</p>`;
    }
  }

  $("panelBody").addEventListener("click", async (e) => {
    const t = e.target;
    const forget = t.closest("[data-forget]");
    if (forget) {
      try { await api("/api/memory/delete", { target: forget.dataset.forget, text: forget.dataset.text }); await refresh(); }
      catch (err) { toast(err.message); }
      return;
    }
    const sk = t.closest("[data-skill]");
    if (sk) { skillOpen = sk.dataset.skill; renderPanel(); return; }
    if (t.closest("[data-skill-back]")) { skillOpen = null; renderPanel(); return; }
    const del = t.closest("[data-skill-delete]");
    if (del) {
      if (!confirm(`Delete the skill "${del.dataset.skillDelete}"?`)) return;
      try { await api("/api/skill/delete", { name: del.dataset.skillDelete }); skillOpen = null; await refresh(); }
      catch (err) { toast(err.message); }
      return;
    }
    if (t.closest("[data-team-refresh]")) { renderPanel(); return; }
    const inst = t.closest("[data-team-install]");
    if (inst) {
      try {
        const r = await api("/api/team/install", { key: inst.dataset.teamInstall });
        toast(r.ok ? "Installing in a new window. Come back and click Check again when it's done." : r.error);
      } catch (err) { toast(err.message); }
      return;
    }
    const login = t.closest("[data-team-login]");
    if (login) {
      try {
        const r = await api("/api/team/login", { key: login.dataset.teamLogin });
        toast(r.ok ? "A sign-in window opened. Follow it, then close it and click Test." : r.error);
      } catch (err) { toast(err.message); }
      return;
    }
    const test = t.closest("[data-team-test]");
    if (test) {
      const out = test.closest(".helper").querySelector(".test-result");
      test.disabled = true;
      out.className = "fine test-result";
      out.textContent = "Testing… this can take up to a minute.";
      try {
        const r = await api("/api/team/test", { key: test.dataset.teamTest });
        out.classList.add(r.ok ? "good" : "bad");
        out.textContent = r.ok ? "Working. It answered." : r.error;
      } catch (err) { out.classList.add("bad"); out.textContent = err.message; }
      test.disabled = false;
      return;
    }
    const prov = t.closest("[data-provider]");
    if (prov) {
      S.config.provider = prov.dataset.provider;
      renderPanel();
      return;
    }
    if (t.closest("#saveSettings")) {
      try {
        await api("/api/settings", {
          provider: S.config.provider,
          model: $("modelField").value,
          approvals: $("setAsk").checked ? "ask" : "auto",
          show_thinking: $("setThink").checked,
        });
        toast("Settings saved.");
        await refresh();
      } catch (err) { toast(err.message); await refresh(); }
    }
  });
  $("panelBody").addEventListener("submit", async (e) => {
    const form = e.target.closest("[data-remember]");
    if (!form) return;
    e.preventDefault();
    const text = form.elements.text.value.trim();
    if (!text) return;
    try { await api("/api/memory/add", { target: form.dataset.remember, text }); await refresh(); }
    catch (err) { toast(err.message); }
  });

  // ---- start ----
  input.placeholder = BRAND.placeholder || `Message ${BRAND.name}`;
  if (!TOKEN) {
    thread.innerHTML = `<div class="error-card"><strong>Open ${esc(BRAND.name)} from its shortcut.</strong> This page needs the link that <code>aqua ui</code> opens.</div>`;
    return;
  }
  refresh(true).then(connect);
  input.focus();
})();
