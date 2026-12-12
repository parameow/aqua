// Skein app window. Talks to the local Skein server (skein/web/server.py).
(() => {
  "use strict";
  const BRAND = window.BRAND || { name: "Skein", suggestions: [] };
  const MD = window.SkeinMD;
  const $ = (id) => document.getElementById(id);
  const esc = MD.esc;
  const IS_MAC = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
  const MOD = IS_MAC ? "⌘" : "Ctrl";
  const ALT = IS_MAC ? "⌥" : "Alt";
  // Pins, tabs, drafts and recent folders are also kept in ~/.skein/ui-state.json, so they
  // survive another port or browser. The rest (theme, widths) belongs to this browser.
  const SYNCED = { "skein-pins": "pins", "skein-tabs": "tabs", "skein-drafts": "drafts", "skein-recent-folders": "recent_folders", "skein-archived": "archived", "skein-projects": "projects" };
  const syncQueue = {};
  let syncTimer = 0, syncReady = false;
  const store = {
    get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return d; } },
    set(k, v) {
      try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* storage full or blocked */ }
      if (SYNCED[k] && syncReady) {
        syncQueue[SYNCED[k]] = v;
        clearTimeout(syncTimer);
        syncTimer = setTimeout(flushSync, 400);
      }
    },
  };
  function flushSync() {
    const body = { ...syncQueue };
    for (const k of Object.keys(syncQueue)) delete syncQueue[k];
    if (Object.keys(body).length) api("/api/ui", body).catch(() => { /* kept in this browser anyway */ });
  }

  // ---- token: passed once in the URL fragment, then kept in localStorage ----
  const hashToken = new URLSearchParams(location.hash.slice(1)).get("t");
  if (hashToken) {
    localStorage.setItem("skein-token", hashToken);
    history.replaceState(null, "", location.pathname);
  }
  const TOKEN = localStorage.getItem("skein-token") || "";
  // Opened from a phone over Wi-Fi (not on the computer itself): see phone.py.
  const IS_PHONE_LINK = !["127.0.0.1", "localhost", "[::1]"].includes(location.hostname);
  const PHONE_OFFLINE = `Can't reach your computer. Check that it's on with ${BRAND.name} open, and that this phone is on the same Wi-Fi (or Tailscale).`;

  // ---- icons ----
  const P = {
    terminal: '<path d="M4 5h16v14H4z"/><path d="m8 10 2.5 2L8 14M13 14h3"/>',
    key: '<circle cx="8" cy="15" r="4"/><path d="m11 12 9-9M16 7l3 3M14 9l2 2"/>',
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
    shieldOk: '<path d="M12 3 5 6v5c0 4.5 3 8.3 7 10 4-1.7 7-5.5 7-10V6z"/><path d="m9 12 2 2 4-4"/>',
    bolt: '<path d="M13 3 5 14h6l-1 7 8-11h-6z"/>',
    back: '<path d="M15 6l-6 6 6 6"/>',
    chev: '<path d="m9 6 6 6-6 6"/>',
    archive: '<rect x="3" y="4" width="18" height="4" rx="1"/><path d="M5 8v10a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8M10 12h4"/>',
    chevDown: '<path d="m6 9 6 6 6-6"/>',
    sliders: '<path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx="16" cy="7" r="2"/><circle cx="10" cy="17" r="2"/>',
    team: '<circle cx="9" cy="8" r="3.2"/><path d="M3.5 19c.6-3.2 2.8-5 5.5-5s4.9 1.8 5.5 5"/><circle cx="17" cy="9.5" r="2.4"/><path d="M15.5 14.3c2.6-.4 4.4 1.2 5 4.2"/>',
    copy: '<rect x="8" y="8" width="12" height="12" rx="2.5"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>',
    retry: '<path d="M4 12a8 8 0 0 1 14-5.3L20 9M20 4v5h-5M20 12a8 8 0 0 1-14 5.3L4 15M4 20v-5h5"/>',
    edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="m13.5 6.5 4 4"/>',
    trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3"/>',
    download: '<path d="M12 4v11M7.5 10.5 12 15l4.5-4.5M5 19h14"/>',
    alert: '<path d="M12 4 2.8 19.5h18.4z"/><path d="M12 10v4.5M12 17.2v.1"/>',
    dot: '<circle cx="12" cy="12" r="2.2"/>',
    mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21"/>',
    stethoscope: '<path d="M6 3v6a4 4 0 0 0 8 0V3"/><path d="M10 13v2a5 5 0 0 0 10 0v-2"/><circle cx="20" cy="11" r="2"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    dots: '<circle cx="5" cy="12" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="19" cy="12" r="1.3"/>',
    chat: '<path d="M5 5h14a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H10l-5 4v-4a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    moon: '<path d="M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5z"/>',
    monitor: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>',
    cube: '<path d="M12 3 4 7.5v9L12 21l8-4.5v-9z"/><path d="M4 7.5 12 12l8-4.5M12 12v9"/>',
    coin: '<circle cx="12" cy="12" r="9"/><path d="M14.6 9.4c-.4-.9-1.4-1.4-2.6-1.4-1.5 0-2.6.8-2.6 2s1.1 1.7 2.6 2 2.6.8 2.6 2-1.1 2-2.6 2c-1.3 0-2.3-.6-2.7-1.5M12 6.5V8m0 8v1.5"/>',
    keyboard: '<rect x="2.5" y="6" width="19" height="12" rx="2"/><path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M7 14h10"/>',
    sidebar: '<rect x="3.5" y="4.5" width="17" height="15" rx="3"/><path d="M9.5 4.5v15"/>',
    up: '<path d="M12 19V5M6 11l6-6 6 6"/>',
    home: '<path d="M4 11 12 4l8 7v8a1 1 0 0 1-1 1h-5v-6h-4v6H5a1 1 0 0 1-1-1z"/>',
    pin: '<path d="M9 4h6l-1 5 3 3v2H7v-2l3-3z"/><path d="M12 14v6"/>',
    stop: '<rect x="6.5" y="6.5" width="11" height="11" rx="1.5"/>',
    unfold: '<path d="m7 9 5-5 5 5M7 15l5 5 5-5"/>',
    fold: '<path d="m7 4 5 5 5-5M7 20l5-5 5 5"/>',
    wrap: '<path d="M4 6h16M4 12h13a3 3 0 0 1 0 6h-4M4 18h5"/><path d="m15 16-2 2 2 2"/>',
    at: '<circle cx="12" cy="12" r="4"/><path d="M16 8v5a3 3 0 0 0 6 0v-1a10 10 0 1 0-4 8"/>',
    slash: '<path d="M15 4 9 20"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    plug: '<path d="M9 3v5M15 3v5M6.5 8h11v3.5a5.5 5.5 0 0 1-11 0zM12 17v4"/>',
    phone: '<rect x="6.5" y="2.5" width="11" height="19" rx="2.5"/><path d="M10.5 18.5h3"/>',
    list: '<path d="M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01"/>',
    ask: '<path d="M9.2 9a3 3 0 1 1 4.1 2.8c-.8.3-1.3 1-1.3 1.9v.3M12 17.5h.01"/><circle cx="12" cy="12" r="9"/>',
    thumbUp: '<path d="M7 11v9H4v-9zM7 11l4-7c1.4 0 2.3 1.2 2 2.5L12.5 10H18a2 2 0 0 1 2 2.3l-1.2 6A2 2 0 0 1 16.8 20H7"/>',
    thumbDown: '<path d="M7 13V4H4v9zM7 13l4 7c1.4 0 2.3-1.2 2-2.5L12.5 14H18a2 2 0 0 0 2-2.3l-1.2-6A2 2 0 0 0 16.8 4H7"/>',
    gauge: '<path d="M4 15a8 8 0 1 1 16 0M12 15l4-4"/>',
    proc: '<path d="M4 6h16v12H4zM8 10l2 2-2 2M12 14h4"/>',
    send: '<path d="M21 3 10 14M21 3l-7 18-4-7-7-4z"/>',
    discord: '<path d="M8 7c-1.5.3-2.8.8-4 1.6C2.7 12 2.4 15.3 2.8 18c1.4 1 2.9 1.7 4.4 2l1-1.8M16 7c1.5.3 2.8.8 4 1.6 1.3 3.4 1.6 6.7 1.2 9.4-1.4 1-2.9 1.7-4.4 2l-1-1.8M7 17.5c3.3 1.3 6.7 1.3 10 0M8 7.5c2.6-.8 5.4-.8 8 0"/><circle cx="9" cy="13" r="1.2"/><circle cx="15" cy="13" r="1.2"/>',
    undo: '<path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>',
    eye: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12Z"/><circle cx="12" cy="12" r="3"/>',
    external: '<path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
    image: '<rect x="3.5" y="4.5" width="17" height="15" rx="2"/><circle cx="9" cy="10" r="1.8"/><path d="m4 18 5-5 3.5 3.5L15 14l5 5"/>',
    thought: '<path d="M12 4a5 5 0 0 0-5 5c0 1.6.7 2.6 1.6 3.5.6.6.9 1.2.9 1.9V15h5v-.6c0-.7.3-1.3.9-1.9.9-.9 1.6-1.9 1.6-3.5a5 5 0 0 0-5-5ZM10 18h4M11 21h2"/>',
  };
  const icon = (name) => `<svg viewBox="0 0 24 24" aria-hidden="true">${P[name] || P.terminal}</svg>`;
  const TOOLS = {
    run_shell: ["terminal", "Ran", "Running"],
    read_file: ["file", "Read", "Reading"],
    write_file: ["filePlus", "Wrote", "Writing"],
    edit_file: ["pencil", "Edited", "Editing"],
    list_files: ["folder", "Listed", "Listing"],
    search_files: ["search", "Searched for", "Searching for"],
    memory: ["bulb", "Memory", "Updating memory"],
    skill_view: ["book", "Opened skill", "Opening skill"],
    skill_manage: ["book", "Skill", "Updating skill"],
    web_search: ["globe", "Searched the web for", "Searching the web for"],
    web_fetch: ["globe", "Read", "Reading"],
    delegate: ["team", "Asked", "Asking"],
    schedule: ["clock", "Scheduled", "Scheduling"],
    recall: ["search", "Searched past chats for", "Searching past chats for"],
    todo: ["list", "Checklist", "Updating the checklist"],
    ask_user: ["ask", "Asked", "Asking"],
    process: ["proc", "Background job", "Checking a background job"],
  };
  // How a run of finished steps is summed up: [one, many (n)]
  const STEP_WORDS = {
    read_file: ["Read a file", (n) => `Read ${n} files`],
    run_shell: ["Ran a command", (n) => `Ran ${n} commands`],
    list_files: ["Listed", (n) => `Listed ${n} folders`],
    search_files: ["Searched", (n) => `Searched ${n} times`],
    edit_file: ["Edited a file", (n) => `Edited ${n} files`],
    write_file: ["Wrote a file", (n) => `Wrote ${n} files`],
    memory: ["Updated memory", () => "Updated memory"],
    skill_view: ["Used a skill", (n) => `Used ${n} skills`],
    skill_manage: ["Updated a skill", (n) => `Updated ${n} skills`],
    web_search: ["Searched the web", (n) => `Searched the web ${n} times`],
    web_fetch: ["Read a web page", (n) => `Read ${n} web pages`],
    schedule: ["Scheduled a task", (n) => `Changed ${n} scheduled tasks`],
    recall: ["Searched past chats", (n) => `Searched past chats ${n} times`],
    process: ["Checked a background job", (n) => `Checked background jobs ${n} times`],
  };
  const HELPERS = [
    { key: "claude", name: "Claude", maker: "Anthropic", letter: "C", note: "Careful coding and big changes" },
    { key: "chatgpt", name: "ChatGPT", maker: "OpenAI", letter: "G", note: "Coding and reviews, via Codex" },
    { key: "antigravity", name: "Antigravity", maker: "Google", letter: "A", note: "Building apps with Gemini models" },
    { key: "gemini", name: "Gemini", maker: "Google", letter: "✦", note: "Huge files and research" },
  ];
  // The helpers' own logos (Simple Icons, CC0; Antigravity's from its website), drawn in white on their colour. Trademarks of
  // their owners, shown to say which company's agent is doing the work.
  const HELPER_LOGOS = {
    claude: "m4.7144 15.9555 4.7174-2.6471.079-.2307-.079-.1275h-.2307l-.7893-.0486-2.6956-.0729-2.3375-.0971-2.2646-.1214-.5707-.1215-.5343-.7042.0546-.3522.4797-.3218.686.0608 1.5179.1032 2.2767.1578 1.6514.0972 2.4468.255h.3886l.0546-.1579-.1336-.0971-.1032-.0972L6.973 9.8356l-2.55-1.6879-1.3356-.9714-.7225-.4918-.3643-.4614-.1578-1.0078.6557-.7225.8803.0607.2246.0607.8925.686 1.9064 1.4754 2.4893 1.8336.3643.3035.1457-.1032.0182-.0728-.164-.2733-1.3539-2.4467-1.445-2.4893-.6435-1.032-.17-.6194c-.0607-.255-.1032-.4674-.1032-.7285L6.287.1335 6.6997 0l.9957.1336.419.3642.6192 1.4147 1.0018 2.2282 1.5543 3.0296.4553.8985.2429.8318.091.255h.1579v-.1457l.1275-1.706.2368-2.0947.2307-2.6957.0789-.7589.3764-.9107.7468-.4918.5828.2793.4797.686-.0668.4433-.2853 1.8517-.5586 2.9021-.3643 1.9429h.2125l.2429-.2429.9835-1.3053 1.6514-2.0643.7286-.8196.85-.9046.5464-.4311h1.0321l.759 1.1293-.34 1.1657-1.0625 1.3478-.8804 1.1414-1.2628 1.7-.7893 1.36.0729.1093.1882-.0183 2.8535-.607 1.5421-.2794 1.8396-.3157.8318.3886.091.3946-.3278.8075-1.967.4857-2.3072.4614-3.4364.8136-.0425.0304.0486.0607 1.5482.1457.6618.0364h1.621l3.0175.2247.7892.522.4736.6376-.079.4857-1.2142.6193-1.6393-.3886-3.825-.9107-1.3113-.3279h-.1822v.1093l1.0929 1.0686 2.0035 1.8092 2.5075 2.3314.1275.5768-.3218.4554-.34-.0486-2.2039-1.6575-.85-.7468-1.9246-1.621h-.1275v.17l.4432.6496 2.3436 3.5214.1214 1.0807-.17.3521-.6071.2125-.6679-.1214-1.3721-1.9246L14.38 17.959l-1.1414-1.9428-.1397.079-.674 7.2552-.3156.3703-.7286.2793-.6071-.4614-.3218-.7468.3218-1.4753.3886-1.9246.3157-1.53.2853-1.9004.17-.6314-.0121-.0425-.1397.0182-1.4328 1.9672-2.1796 2.9446-1.7243 1.8456-.4128.164-.7164-.3704.0667-.6618.4008-.5889 2.386-3.0357 1.4389-1.882.929-1.0868-.0062-.1579h-.0546l-6.3385 4.1164-1.1293.1457-.4857-.4554.0608-.7467.2307-.2429 1.9064-1.3114Z",
    chatgpt: "M22.2819 9.8211a5.9847 5.9847 0 0 0-.5157-4.9108 6.0462 6.0462 0 0 0-6.5098-2.9A6.0651 6.0651 0 0 0 4.9807 4.1818a5.9847 5.9847 0 0 0-3.9977 2.9 6.0462 6.0462 0 0 0 .7427 7.0966 5.98 5.98 0 0 0 .511 4.9107 6.051 6.051 0 0 0 6.5146 2.9001A5.9847 5.9847 0 0 0 13.2599 24a6.0557 6.0557 0 0 0 5.7718-4.2058 5.9894 5.9894 0 0 0 3.9977-2.9001 6.0557 6.0557 0 0 0-.7475-7.0729zm-9.022 12.6081a4.4755 4.4755 0 0 1-2.8764-1.0408l.1419-.0804 4.7783-2.7582a.7948.7948 0 0 0 .3927-.6813v-6.7369l2.02 1.1686a.071.071 0 0 1 .038.052v5.5826a4.504 4.504 0 0 1-4.4945 4.4944zm-9.6607-4.1254a4.4708 4.4708 0 0 1-.5346-3.0137l.142.0852 4.783 2.7582a.7712.7712 0 0 0 .7806 0l5.8428-3.3685v2.3324a.0804.0804 0 0 1-.0332.0615L9.74 19.9502a4.4992 4.4992 0 0 1-6.1408-1.6464zM2.3408 7.8956a4.485 4.485 0 0 1 2.3655-1.9728V11.6a.7664.7664 0 0 0 .3879.6765l5.8144 3.3543-2.0201 1.1685a.0757.0757 0 0 1-.071 0l-4.8303-2.7865A4.504 4.504 0 0 1 2.3408 7.872zm16.5963 3.8558L13.1038 8.364 15.1192 7.2a.0757.0757 0 0 1 .071 0l4.8303 2.7913a4.4944 4.4944 0 0 1-.6765 8.1042v-5.6772a.79.79 0 0 0-.407-.667zm2.0107-3.0231l-.142-.0852-4.7735-2.7818a.7759.7759 0 0 0-.7854 0L9.409 9.2297V6.8974a.0662.0662 0 0 1 .0284-.0615l4.8303-2.7866a4.4992 4.4992 0 0 1 6.6802 4.66zM8.3065 12.863l-2.02-1.1638a.0804.0804 0 0 1-.038-.0567V6.0742a4.4992 4.4992 0 0 1 7.3757-3.4537l-.142.0805L8.704 5.459a.7948.7948 0 0 0-.3927.6813zm1.0976-2.3654l2.602-1.4998 2.6069 1.4998v2.9994l-2.5974 1.4997-2.6067-1.4997Z",
    antigravity: "M20.197 20.618C21.318 21.459 23 20.898 21.459 19.357C16.834 14.873 17.815 2.541 12.07 2.541C6.325 2.541 7.306 14.873 2.682 19.357C1 21.038 2.822 21.459 3.943 20.618C8.287 17.675 8.006 12.49 12.07 12.49C16.134 12.49 15.853 17.675 20.197 20.618Z",
    gemini: "M11.04 19.32Q12 21.51 12 24q0-2.49.93-4.68.96-2.19 2.58-3.81t3.81-2.55Q21.51 12 24 12q-2.49 0-4.68-.93a12.3 12.3 0 0 1-3.81-2.58 12.3 12.3 0 0 1-2.58-3.81Q12 2.49 12 0q0 2.49-.96 4.68-.93 2.19-2.55 3.81a12.3 12.3 0 0 1-3.81 2.58Q2.49 12 0 12q2.49 0 4.68.96 2.19.93 3.81 2.55t2.55 3.81",
  };
  const helperMark = (info) => HELPER_LOGOS[info.key]
    ? `<svg class="logo" viewBox="0 0 24 24" aria-hidden="true"><path d="${HELPER_LOGOS[info.key]}"/></svg>`
    : esc(info.letter);
  const helperInfo = (key) => HELPERS.find((h) => h.key === key) || { key, name: key, maker: "", letter: (key || "?")[0].toUpperCase() };

  // ---- API ----
  async function api(path, body) {
    const opts = { headers: { "X-Skein-Token": TOKEN } };
    if (body !== undefined) {
      opts.method = "POST";
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const r = await fetch(path, opts);
    const data = await r.json().catch(() => ({}));
    if (!r.ok) {
      const err = new Error(data.error || (r.status === 413 ? "That's too big to send." : `Request failed (${r.status})`));
      err.data = data;
      err.status = r.status;
      throw err;
    }
    return data;
  }

  // ---- state ----
  let S = null;                  // last /api/state, kept up to date by live events
  let lastError = null;
  let editing = -1;              // index of the user message being edited
  let turnStarted = 0;
  let doneUnseen = false;
  const openState = new Map();   // tool card key -> open?
  const thread = $("thread"), scroll = $("scroll"), input = $("input"), app = $("app");

  function toast(msg, ms = 3400) {
    const t = $("toast");
    t.textContent = msg;
    t.hidden = false;
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => { t.hidden = true; }, ms);
  }

  const nearBottom = () => scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 160;
  function toBottom(force, smooth) {
    if (force || nearBottom()) scroll.scrollTo({ top: scroll.scrollHeight, behavior: smooth ? "smooth" : "auto" });
  }

  function fmtDur(sec) {
    if (sec == null || isNaN(sec)) return "";
    if (sec < 10) return `${sec.toFixed(1)}s`;
    if (sec < 60) return `${Math.round(sec)}s`;
    const m = Math.floor(sec / 60), s = Math.round(sec % 60);
    return `${m}m ${String(s).padStart(2, "0")}s`;
  }
  const fmtNum = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e4 ? `${Math.round(n / 1e3)}k` : n >= 1e3 ? `${(n / 1e3).toFixed(1)}k` : String(n || 0));
  const fmtBytes = (b) => (!b ? "" : b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : `${Math.round(b / 1e6)} MB`);

  async function copyText(text, btn) {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }
    if (btn) {
      const label = btn.querySelector("span");
      const old = btn.innerHTML;
      btn.classList.add("ok");
      btn.innerHTML = icon("check") + (label ? "<span>Copied</span>" : "");
      setTimeout(() => { btn.classList.remove("ok"); btn.innerHTML = old; }, 1800);
    } else toast("Copied.");
  }

  // ---- markdown, memoised (the same reply is drawn many times) ----
  const mdCache = new Map();
  function md(text) {
    let html = mdCache.get(text);
    if (html === undefined) {
      html = MD.render(text);
      if (mdCache.size > 400) mdCache.delete(mdCache.keys().next().value);
      mdCache.set(text, html);
    }
    return html;
  }

  // =====================================================================
  // Rendering the conversation
  // =====================================================================
  // Cards rise in once, the first time they appear; a repaint never replays it.
  // History shown on load or when switching chats stands still.
  const entered = new Set();
  let enterQuiet = true;
  function enter(key) {
    if (entered.has(key)) return "";
    entered.add(key);
    return enterQuiet ? "" : " enter";
  }

  function welcome() {
    const icons = ["folder", "search", "bulb", "book"];
    const sugg = (BRAND.suggestions || []).map((s, n) =>
      `<button class="suggestion" type="button" data-n="${n}" title="${esc(s.text)}"><span class="sicon">${icon(P[s.icon] ? s.icon : icons[n % icons.length])}</span><strong>${esc(s.title)}</strong><span class="sdesc">${esc(s.text)}</span></button>`).join("");
    const recent = (S.sessions || []).slice(0, 5).map((r) =>
      `<button class="start-row" type="button" data-open="${esc(r.id)}" title="${esc(r.snippet || r.title)}">${icon(isPinned(r.id) ? "pin" : "chat")}<span>${esc(r.title)}</span><span class="meta">${esc(dayGroup(r.updated || 0))}</span></button>`).join("");
    const fresh = !thread.querySelector(".welcome");
    const c = S.config;
    const ask = c.approvals !== "auto";
    // The facts that decide what happens next, each one a switch.
    const facts = `<div class="start-facts">
        <button class="chip-ui" type="button" data-start="folder" title="Working folder: ${esc(S.cwd || "")}. Click to change.">${icon("folder")}<span class="mono">${esc(S.cwd_display || "~")}</span></button>
        <button class="chip-ui" type="button" data-fact="model" title="Switch model">${icon("cube")}<span class="mono">${esc(modelLabel(c))}</span><span class="soft">${esc(modelKind(c))}</span></button>
        <button class="chip-ui${ask ? "" : " warn"}" type="button" data-fact="safety" title="${ask ? "Click to let it act on its own" : "Click to make it ask first"}"><span class="dot"></span><span>${ask ? "Asks before it acts" : "Acts without asking"}</span></button>
      </div>`;
    return `<section class="welcome${fresh ? " enter" : ""}">
      <header class="start-head">
        <img src="${logoSrc()}" alt="" width="28" height="28">
        <h2>${esc(BRAND.prompt || "What should we get done?")}</h2>
        ${BRAND.tagline ? `<p class="start-sub">${esc(BRAND.tagline)}</p>` : ""}
        ${facts}
      </header>
      <div class="suggest" aria-label="Try asking">${sugg}</div>
      <div class="start-cols">
        <div class="start-col">
          <p class="start-label">Set up</p>
          <div class="start-list">
            <button class="start-row" type="button" data-start="team">${icon("team")}<span>Bring in Claude, ChatGPT and other helpers</span></button>
            <button class="start-row" type="button" data-start="memory">${icon("bulb")}<span>Tell ${esc(BRAND.name)} about yourself</span></button>
            <button class="start-row" type="button" data-start="skills">${icon("book")}<span>Teach it a skill</span></button>
          </div>
        </div>
        <div class="start-col recent-col">
          <p class="start-label">Recent</p>
          <div class="recent">${recent || '<p class="start-empty">Your chats will show up here.</p>'}</div>
        </div>
      </div>
    </section>`;
  }

  function statusPill(item) {
    if (item.status === "pending") return `<span class="status run"><span class="spinner" aria-hidden="true"></span>Running</span>`;
    if (item.status === "error") return `<span class="status err">${icon("x")}Failed</span>`;
    return `<span class="status ok">${icon("check")}Done</span>`;
  }
  function timeBadge(item) {
    if (item.status === "pending" && item.started) return `<span class="time" data-start="${item.started}">${fmtDur((Date.now() - item.started) / 1000)}</span>`;
    return item.elapsed >= 0.1 ? `<span class="time">${fmtDur(item.elapsed)}</span>` : "";  // instant steps show no time
  }
  function outputBlock(item, label) {
    if (!item.output) return "";
    const body = MD.looksLikeDiff(item.output) ? MD.diffHTML(item.output.replace(/\n$/, "").split("\n"), true) : `<pre class="out">${esc(item.output)}</pre>`;
    return `<div class="tb-head"><span>${esc(label || "Output")}</span><button class="copy" type="button" data-copy-out>${icon("copy")}<span>Copy</span></button></div>${body}`;
  }
  const isOpen = (key, dflt) => (openState.has(key) ? openState.get(key) : dflt);

  function delegateHTML(item) {
    const m = item.meta || {};
    const h = helperInfo(m.helper);
    const running = item.status === "pending";
    const cls = running ? "running" : item.status === "error" ? "error" : "done";
    const mode = m.mode === "work"
      ? `<span class="badge edit">${icon("pencil")}Can edit</span>`
      : `<span class="badge look">${icon("search")}Read-only</span>`;
    const folder = m.folder ? `<span class="d-folder">${icon("folder")}${esc(m.folder)}</span>` : "";
    let body = "";
    if (running && item.live) body = `<div class="tool-body">${liveBlock(item)}</div>`;
    if (item.output) {
      body = item.status === "error"
        ? `<div class="tool-body">${outputBlock(item, "What went wrong")}${S.running ? "" : `<div class="actions"><button class="btn small" type="button" data-helper-again="${esc(m.helper || "")}" data-task="${esc(m.task || "")}">${icon("retry")}Ask ${esc(m.helper_name || h.name)} again</button></div>`}</div>`
        : `<div class="tool-body"><div class="tb-head"><span>${esc(m.helper_name || h.name)}'s answer</span><button class="copy" type="button" data-copy-out>${icon("copy")}<span>Copy</span></button></div><div class="answer md">${md(item.output)}</div></div>`;
    }
    const open = isOpen(item._key, item.status === "done" || (running && !!item.live));
    return `<details class="tool delegate who-${esc(m.helper || "x")} ${cls}${enter(item._key)}" data-key="${item._key}"${open ? " open" : ""}>
      <summary><span class="who">${helperMark(h)}</span>
        <span class="d-main"><span class="d-line"><span class="d-name">${esc(m.helper_name || h.name)}</span>${m.maker || h.maker ? `<span class="badge">${esc(m.maker || h.maker)}</span>` : ""}${mode}</span>
          <span class="d-task">${esc(m.task || item.summary)}</span>${folder}</span>
        <span class="d-right">${statusPill(item)}${timeBadge(item)}</span>${body ? icon("chev").replace("<svg", '<svg class="chev"') : ""}</summary>${body}</details>`;
  }

  // The newest output of a running step, newest line at the bottom.
  function liveBlock(item) {
    const text = (item.live || "").slice(-6000).replace(/\n$/, "");
    return text ? `<pre class="live-out"><span>${esc(text)}</span></pre>` : "";
  }
  const FILE_TOOLS = new Set(["read_file", "write_file", "edit_file"]);
  const pathLink = (p) => `<span class="path-link" data-path="${esc(p)}" title="Preview or open ${esc(p)}">${esc(p)}</span>`;
  function undoHTML(item) {
    if (item.undo === "reverted") return `<span class="undone">Undone</span>`;
    if (item.undo === "ready" && item.status === "done" && item.id) return `<button class="undo-btn" type="button" data-undo="${esc(item.id)}" title="Put the file back the way it was before this change">${icon("undo")}<span>Undo</span></button>`;
    return "";
  }
  // The checklist the model keeps for long jobs: its latest state, ticked off as it goes.
  function todoHTML(item) {
    const lines = (item.output || "").split("\n");
    const head = lines[0] && lines[0].startsWith("Checklist:") ? lines.shift().replace("Checklist: ", "") : item.summary;
    const MARK = { "[x]": "done", "[>]": "now", "[ ]": "todo", "[~]": "dropped" };
    const rows = lines.map((l) => {
      const m = /^(\[.\]) (\S+)\. (.*)$/.exec(l);
      if (!m) return "";
      const st = MARK[m[1]] || "todo";
      return `<li class="${st}"><span class="box">${st === "done" ? icon("check") : st === "dropped" ? icon("x") : ""}</span><span>${esc(m[3])}</span></li>`;
    }).join("");
    if (!rows || item.status === "error") return "";
    return `<div class="todo-card${enter(item._key)}"><div class="todo-head">${icon("list")}<span>Plan</span><small>${esc(head)}</small></div><ul>${rows}</ul></div>`;
  }
  function toolHTML(item) {
    if (item.name === "delegate") return delegateHTML(item);
    if (item.name === "todo" && item.status !== "pending") { const h = todoHTML(item); if (h) return h; }
    const [ic, verb, verbIng] = TOOLS[item.name] || ["terminal", item.name, item.name];
    const running = item.status === "pending";
    const cls = running ? "running" : item.status === "error" ? "error" : "done";
    const meta = item.meta || {};
    const path = FILE_TOOLS.has(item.name) ? meta.path || item.summary : "";
    let body = "", extra = "";
    if (running && item.live) {
      body = liveBlock(item);
    } else if (item.name === "edit_file" && Array.isArray(meta.diff) && meta.diff.length) {
      extra = MD.diffStat(meta.diff).html;
      body = `<div class="tb-head">${pathLink(meta.path)}<button class="copy" type="button" data-copy-diff>${icon("copy")}<span>Copy</span></button></div>${MD.diffHTML(meta.diff)}`;
      if (item.status === "error") body += outputBlock(item, "Error");
    } else {
      if (item.name === "write_file" && meta.lines) extra = `<span class="diff-stat"><span class="a">+${meta.lines}</span></span>`;
      body = outputBlock(item, path && item.status !== "error" ? path : "");
      if (path && body) body = body.replace(`<span>${esc(path)}</span>`, pathLink(path));
    }
    const open = isOpen(item._key, running && !!item.live);
    return `<details class="tool ${cls}${item.undo === "reverted" ? " reverted" : ""}${enter(item._key)}" data-key="${item._key}"${open ? " open" : ""}>
      <summary><span class="ticon">${icon(ic)}</span><span class="verb">${esc(running ? verbIng : verb)}</span><span class="arg" title="${esc(item.summary)}">${esc(item.summary)}</span>${extra}${undoHTML(item)}${timeBadge(item)}${running || item.status === "error" ? statusPill(item) : ""}${body ? icon("chev").replace("<svg", '<svg class="chev"') : ""}</summary>
      ${body ? `<div class="tool-body">${body}</div>` : ""}</details>`;
  }

  function webHTML(item) {
    const [, verb] = TOOLS[item.name] || ["globe", item.name];
    return `<div class="web">${icon("globe")}<span>${esc(verb)} ${esc(item.summary)}</span></div>`;
  }

  const collapsible = (it) => it.kind === "web" || (it.kind === "tool" && it.status === "done" && !["delegate", "todo", "ask_user"].includes(it.name) && !it.undo);

  function groupHTML(run) {
    const counts = new Map();
    for (const it of run) counts.set(it.name, (counts.get(it.name) || 0) + 1);
    const phrases = [...counts].map(([name, n]) => {
      const w = STEP_WORDS[name];
      return w ? (n === 1 ? w[0] : w[1](n)) : `${(TOOLS[name] || [, name])[1]}${n > 1 ? ` ×${n}` : ""}`;
    });
    const icons = [...new Set(run.map((it) => (TOOLS[it.name] || ["terminal"])[0]))].slice(0, 3);
    const total = run.reduce((t, it) => t + (it.elapsed || 0), 0);
    const key = "g" + (run.find((it) => it._key) || { _key: run[0]._idx })._key;
    const open = isOpen(key, false);
    return `<details class="tool group" data-key="${key}"${open ? " open" : ""}>
      <summary><span class="stack">${icons.map((i) => `<span class="ticon">${icon(i)}</span>`).join("")}</span>
        <span class="verb">${run.length} steps</span><span class="arg" style="font-family:var(--font-text)">${esc(phrases.join(", "))}</span>
        ${total >= 0.1 ? `<span class="time">${fmtDur(total)}</span>` : ""}${icon("chev").replace("<svg", '<svg class="chev"')}</summary>
      <div class="group-list">${run.map((it) => (it.kind === "web" ? webHTML(it) : toolHTML(it))).join("")}</div></details>`;
  }

  function stepsHTML(steps) {
    let out = "", run = [];
    const flush = () => {
      if (run.length >= 3) out += groupHTML(run);
      else out += run.map((it) => (it.kind === "web" ? webHTML(it) : toolHTML(it))).join("");
      run = [];
    };
    for (const it of steps) {
      if (collapsible(it)) { run.push(it); continue; }
      flush();
      out += it.kind === "web" ? webHTML(it) : toolHTML(it);
    }
    flush();
    return `<div class="steps">${out}</div>`;
  }

  function isEditApproval(desc) { return /^Edit file .*:\n/.test(desc); }
  function approvalHTML(a) {
    let body;
    if (isEditApproval(a.description)) {
      const [head, ...lines] = a.description.split("\n");
      const path = head.replace(/^Edit file /, "").replace(/:$/, "");
      body = `<div class="diff-wrap"><div class="tb-head"><span>${esc(path)}</span>${MD.diffStat(lines).html}</div>${MD.diffHTML(lines)}</div>`;
    } else {
      body = `<pre class="cmd">${esc(a.description)}</pre>`;
    }
    const danger = a.description.startsWith("⚠ ");
    if (danger) {
      const [warn, ...rest] = a.description.slice(2).split("\n");
      body = `<p class="danger-why">${esc(warn)}</p><pre class="cmd">${esc(rest.join("\n"))}</pre>`;
    }
    return `<div class="approve${danger ? " danger" : ""}${enter("a" + a.id)}" data-approval="${esc(a.id)}">
      <div class="approve-head"><span class="ticon">${icon("shield")}</span><span>${danger ? "Check this one carefully" : `${esc(BRAND.name)} wants to do this`}</span><small>${danger ? "Press Y or N" : "Press Y, A or N"}</small></div>
      ${body}
      <div class="actions">
        <button class="btn primary" type="button" data-decision="allow">Allow <kbd>Y</kbd></button>
        ${danger ? "" : `<button class="btn" type="button" data-decision="always" title="Stop asking until you switch “Asks first” back on, or restart ${esc(BRAND.name)}">Always allow <kbd>A</kbd></button>`}
        <button class="btn ghost" type="button" data-decision="deny">Don't allow <kbd>N</kbd></button>
      </div></div>`;
  }

  function questionHTML(q) {
    const choices = (q.choices || []).map((c, n) => `<button class="btn${n === 0 ? " primary" : ""}" type="button" data-answer="${esc(c)}">${esc(c)}${n === 0 && q.choices.length > 1 ? ' <span class="rec">Recommended</span>' : ""}</button>`).join("");
    return `<div class="approve question${enter("q" + q.id)}" data-question="${esc(q.id)}">
      <div class="approve-head"><span class="ticon">${icon("ask")}</span><span>${esc(q.question)}</span></div>
      ${choices ? `<div class="actions choices">${choices}</div>` : ""}
      <form class="answer-form" data-answer-form><input type="text" maxlength="2000" placeholder="${choices ? "Or type your own answer…" : "Type your answer…"}" aria-label="Your answer"><button class="btn${choices ? "" : " primary"}" type="submit">Answer</button></form>
    </div>`;
  }

  function lastIndex(items, pred) {
    for (let i = items.length - 1; i >= 0; i--) if (pred(items[i])) return i;
    return -1;
  }

  // Reasoning above a reply: open while it streams in, a closed disclosure afterwards.
  function thoughtHTML(it) {
    if (!it.thinking) return "";
    const streaming = it.live && !it.text && !it.thinkMs;
    const secs = Math.max(1, Math.round((it.thinkMs || 0) / 1000));
    const label = streaming ? "Thinking…" : it.thinkMs ? `Thought for ${secs < 60 ? `${secs}s` : fmtDur(secs)}` : "Reasoning";
    const key = "th" + it._idx;
    const open = streaming || isOpen(key, false);
    return `<details class="thought${streaming ? " live" : ""}" data-key="${key}"${open ? " open" : ""}><summary>${streaming ? '<span class="spinner" aria-hidden="true"></span>' : icon("thought")}<span>${label}</span></summary><div class="thought-body">${esc(streaming ? it.thinking.slice(-2000) : it.thinking)}</div></details>`;
  }
  function picsHTML(it) {
    const n = it.localPics ? it.localPics.length : it.images || 0;
    if (!n) return "";
    const src = (k) => (it.localPics ? it.localPics[k] : `/api/image?s=${encodeURIComponent(S.session.id)}&msg=${it.msg}&n=${k}&t=${encodeURIComponent(TOKEN)}`);
    return `<div class="bubble-pics">${Array.from({ length: n }, (_, k) => `<img src="${esc(src(k))}" alt="Picture ${k + 1}" data-pic loading="lazy">`).join("")}</div>`;
  }

  // The thread is drawn as keyed chunks; only the chunks that changed are replaced, so a
  // selection, a scrolled code block or an open menu elsewhere survives a live update.
  function patchThread(chunks) {
    const old = new Map();
    for (const el of [...thread.children]) {
      if (el.dataset.chunk) old.set(el.dataset.chunk, el);
      else el.remove();
    }
    let prev = null;
    for (const c of chunks) {
      let el = old.get(c.key);
      if (!el || el._html !== c.html) {
        const tpl = document.createElement("template");
        tpl.innerHTML = c.html.trim();
        const fresh = tpl.content.firstElementChild;
        fresh.dataset.chunk = c.key;
        fresh._html = c.html;
        linkPaths(fresh);
        if (el) el.replaceWith(fresh);
        el = fresh;
      }
      old.delete(c.key);
      const want = prev ? prev.nextElementSibling : thread.firstElementChild;
      if (want !== el) thread.insertBefore(el, want);
      prev = el;
    }
    for (const el of old.values()) el.remove();
  }

  function renderThread() {
    const items = S.items || [];
    const approvals = S.approvals || [];
    if (!items.length && !S.running && !approvals.length && !lastError) {
      thread.innerHTML = welcome();
      enterQuiet = false;
      return;
    }
    let n = 0;
    items.forEach((it, i) => { it._idx = i; if (it.kind === "tool") it._key = "t" + n++; });
    const lastUser = lastIndex(items, (it) => it.kind === "user");
    const lastAi = lastIndex(items, (it) => it.kind === "assistant" && it.text);
    const chunks = [];
    let steps = [];
    const add = (key, html) => chunks.push({ key, html });
    const flush = () => { if (steps.length) { add("s" + steps[0]._idx, stepsHTML(steps)); steps = []; } };
    items.forEach((it, i) => {
      if (it.kind === "tool" || it.kind === "web") { steps.push(it); return; }
      flush();
      if (it.kind === "user") {
        if (i === editing) {
          add("u" + i, `<div class="msg-user" data-idx="${i}"><div class="edit-box"><textarea id="editBox" aria-label="Edit your message">${esc(it.text)}</textarea>
            ${i !== lastUser ? '<p class="fine">Everything after this message is replaced by the new reply. Changes already made to files stay (undo them from their steps first if you need to).</p>' : ""}
            <div class="actions"><button class="btn ghost small" type="button" data-act="edit-cancel">Cancel</button><button class="btn primary small" type="button" data-act="edit-send">Send</button></div></div></div>`);
          return;
        }
        const canEdit = !S.running && !it.images && !it.optimistic && (i === lastUser || it.msg != null);
        add("u" + i, `<div class="msg-user" data-idx="${i}">${picsHTML(it)}<div class="bubble">${bubbleHTML(it.text)}</div>
          <div class="msg-actions">${it.text ? `<button class="act" type="button" data-act="copy-msg" data-idx="${i}">${icon("copy")}<span>Copy</span></button>` : ""}${canEdit ? `<button class="act" type="button" data-act="edit">${icon("edit")}<span>Edit</span></button>` : ""}</div></div>`);
      } else if (it.kind === "assistant") {
        const live = it.live;
        const canRetry = i === lastAi && i > lastUser && !S.running;
        const next = items.slice(i + 1).find((x) => x.kind === "user" || (x.kind === "assistant" && x.text));
        const final = !next || next.kind === "user";  // the last words of a turn: the reply to rate
        const rate = it.local && final && it.msg != null && !(S.running && i === lastAi)
          ? `<span class="rate" title="Good answers can teach your own model (the cube button on the left)">
              <button class="act${it.rating === 1 ? " on" : ""}" type="button" data-rate="1" data-msg="${it.msg}" aria-pressed="${it.rating === 1}" aria-label="Good answer">${icon("thumbUp")}</button>
              <button class="act${it.rating === -1 ? " on" : ""}" type="button" data-rate="-1" data-msg="${it.msg}" aria-pressed="${it.rating === -1}" aria-label="Bad answer">${icon("thumbDown")}</button></span>` : "";
        const actions = live || !it.text ? "" : `<div class="msg-actions"><button class="act" type="button" data-act="copy-msg" data-idx="${i}">${icon("copy")}<span>Copy</span></button>${canRetry ? `<button class="act" type="button" data-act="retry">${icon("retry")}<span>Retry</span></button>` : ""}${rate}</div>`;
        add("m" + i, `<div class="msg-ai" data-idx="${i}"${live ? " data-live" : ""}><img src="${logoSrc()}" alt=""><div class="msg-body">${thoughtHTML(it)}<div class="md${live && it.text ? " streaming" : ""}">${md(it.text || "")}</div>${actions}</div></div>`);
      } else if (it.kind === "notice") {
        add("n" + i, `<div class="notice">${esc(it.message)}</div>`);
      } else if (it.kind === "resolved") {
        add("r" + i, `<div class="resolved ${it.ok ? "ok" : "no"}">${icon(it.ok ? "check" : "x")}<span>${esc(it.text)}</span></div>`);
      }
    });
    flush();
    for (const a of approvals) add("a" + a.id, approvalHTML(a));
    const questions = S.questions || [];
    for (const q of questions) add("q" + q.id, questionHTML(q));
    const last = items[items.length - 1];
    const busy = last && ((last.kind === "assistant" && last.live && (last.text || last.thinking)) || (last.kind === "tool" && last.status === "pending"));
    if (S.running && !approvals.length && !questions.length && !busy) add("typing", '<div class="typing" role="status"><span class="spinner" aria-hidden="true"></span>Working…</div>');
    if (lastError) {
      add("err", `<div class="error-card"><div><strong>The reply stopped with an error.</strong> ${esc(lastError)}</div>
        ${lastUser >= 0 && !S.running ? `<div class="actions"><button class="btn small" type="button" data-act="retry">${icon("retry")}Try again</button></div>` : ""}</div>`);
    }
    const stick = nearBottom();
    if (thread.querySelector(".welcome, .error-card:not([data-chunk])")) thread.innerHTML = "";
    patchThread(chunks);
    enterQuiet = false;
    markCursor();
    if (stick) toBottom(true);
    if (editing >= 0) {
      const box = $("editBox");
      if (box && document.activeElement !== box) { box.focus(); box.setSelectionRange(box.value.length, box.value.length); }
    }
  }

  // File paths written in backticks can be previewed, opened or shown in their folder.
  const PATH_EXT = /\.(txt|md|markdown|json|jsonc|ya?ml|toml|ini|cfg|conf|csv|tsv|log|xml|html?|css|scss|js|mjs|cjs|jsx|tsx?|py|rb|php|java|kt|go|rs|c|h|cpp|hpp|cs|swift|sh|bash|zsh|ps1|bat|cmd|sql|lua|vue|svelte|pdf|png|jpe?g|gif|svg|webp|ico|docx?|xlsx?|pptx?|odt|ods|zip|mp3|mp4|wav|env|lock|gitignore)$/i;
  function looksLikePath(t) {
    if (!t || t.length > 260 || /\n|:\/\/|^[-$>]|\s{2}|[<>|"*?]/.test(t)) return false;
    if (/^(~|\.{1,2}|[A-Za-z]:)?[\\/]/.test(t) && /[\w-]/.test(t)) return !/\s/.test(t) || /[\\/]/.test(t);
    return !/\s/.test(t) && (/[\\/]/.test(t) || PATH_EXT.test(t)) && /^[\w.~-]/.test(t);
  }
  function linkPaths(root) {
    root.querySelectorAll(".md :not(pre) > code").forEach((c) => {
      const t = c.textContent.trim();
      if (looksLikePath(t)) { c.classList.add("path-link"); c.dataset.path = t; c.title = "Preview, open or show in its folder"; }
    });
  }

  function markCursor() {
    const liveMd = thread.querySelector(".msg-ai[data-live] .md.streaming");
    if (!liveMd) return;
    let el = liveMd.lastElementChild;
    while (el && el.lastElementChild && /^(UL|OL|LI|BLOCKQUOTE|DIV|TABLE|TBODY|TR)$/.test(el.tagName)) el = el.lastElementChild;
    if (el && el.tagName !== "PRE" && !el.classList.contains("code")) el.classList.add("cursor");
  }

  // Only the live reply changes while text streams in: repaint just that.
  let frame = 0;
  function paintLive() {
    if (frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      const items = S.items;
      const it = items[items.length - 1];
      const el = thread.querySelector(".msg-ai[data-live] .md");
      if (!it || !it.live || !el) { renderThread(); return; }
      const stick = nearBottom();
      const th = el.parentElement.querySelector(".thought");
      if (it.thinking && (!th || th.classList.contains("live") !== (!it.text && !it.thinkMs))) { renderThread(); return; }
      if (th && th.classList.contains("live")) th.querySelector(".thought-body").textContent = it.thinking.slice(-2000);
      el.classList.toggle("streaming", !!it.text);
      el.innerHTML = MD.render(it.text);
      linkPaths(el);
      markCursor();
      if (stick) toBottom(true);
    });
  }

  // ---- sidebar and chrome ----
  function dayGroup(ts) {
    const d = new Date(ts * 1000), now = new Date();
    const start = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    const t = d.getTime();
    if (t >= start) return "Today";
    if (t >= start - 864e5) return "Yesterday";
    if (t >= start - 7 * 864e5) return "Previous 7 days";
    if (t >= start - 30 * 864e5) return "Previous 30 days";
    return "Older";
  }
  function highlightMatch(text, q) {
    if (!q) return esc(text);
    const i = text.toLowerCase().indexOf(q);
    if (i < 0) return esc(text);
    return esc(text.slice(0, i)) + `<mark>${esc(text.slice(i, i + q.length))}</mark>` + esc(text.slice(i + q.length));
  }
  // Pinned chats sit in their own group at the top of the list (kept in this browser).
  let pins = store.get("skein-pins", []);
  const isPinned = (id) => pins.includes(id);
  function togglePin(id) {
    pins = isPinned(id) ? pins.filter((x) => x !== id) : [id, ...pins];
    store.set("skein-pins", pins);
    renderSessions();
    if (thread.querySelector(".welcome")) renderThread();
  }
  // Archived chats leave the list (they're still found by search); projects group chats
  // under a name of your choosing. Both are kept in ~/.skein/ui-state.json too.
  let archived = store.get("skein-archived", []);
  let projects = store.get("skein-projects", {});
  let showArchived = false;
  const folded = new Set(store.get("skein-folded-projects", []));
  const isArchived = (id) => archived.includes(id);
  function setArchived(id, on) {
    archived = on ? [...archived.filter((x) => x !== id), id] : archived.filter((x) => x !== id);
    store.set("skein-archived", archived);
    if (on && isPinned(id)) togglePin(id);
    renderSessions();
    toast(on ? "Chat archived. Find it under Archived at the bottom of the list." : "Chat back in the list.");
  }
  function setProject(id, name) {
    projects = { ...projects };
    if (name) projects[id] = name.slice(0, 60); else delete projects[id];
    store.set("skein-projects", projects);
    renderSessions();
  }
  const projectNames = () => [...new Set(Object.values(projects))].sort((a, b) => a.localeCompare(b));
  function askProjectName() {
    return new Promise((resolve) => {
      let done = false;
      const el = openModal({
        title: "New project",
        body: `<form class="modal-body" id="projForm"><label class="lbl">Name<input class="field" id="projName" maxlength="60" placeholder="e.g. House move" autofocus></label><p class="fine">Chats in a project are grouped together in the list.</p></form>`,
        foot: `<button class="btn ghost" type="button" data-no>Cancel</button><button class="btn primary" type="submit" form="projForm">Create</button>`,
        onClose: () => { if (!done) resolve(""); },
      });
      el.querySelector("[data-no]").addEventListener("click", () => closeModal());
      el.querySelector("#projForm").addEventListener("submit", (e) => {
        e.preventDefault();
        const v = el.querySelector("#projName").value.trim();
        if (!v) return;
        done = true; closeModal(); resolve(v);
      });
    });
  }
  let renaming = null;
  const SOURCES = { telegram: ["send", "From Telegram"], discord: ["discord", "From Discord"], schedule: ["clock", "Scheduled task"] };
  function sessionRow(s, q, group) {
    const active = s.id === S.session.id ? " active" : "";
    if (renaming === s.id) return `<div class="session${active}" data-id="${esc(s.id)}"><input id="renameBox" value="${esc(s.title)}" aria-label="Chat name" maxlength="120"></div>`;
    const pin = group === "Pinned" ? icon("pin").replace("<svg", '<svg class="pin"') : "";
    const from = SOURCES[s.source];
    const src = from ? `<span class="src" title="${esc(from[1])}">${icon(from[0])}</span>` : "";
    return `<div class="session${active}" data-id="${esc(s.id)}">
        <button class="session-btn" type="button" data-session="${esc(s.id)}" title="${esc((from ? from[1] + ": " : "") + (s.snippet || s.title))}">${pin}${src}<span>${highlightMatch(s.title, q)}</span></button>
        <button class="session-more" type="button" data-more="${esc(s.id)}" aria-label="More for ${esc(s.title)}" aria-haspopup="menu">${icon("dots")}</button></div>`;
  }
  // Searching the list looks at titles at once, then inside every chat (what you wrote,
  // its replies, the commands it ran) and adds those as "In messages".
  let found = { q: "", results: [] }, findTimer = 0;
  function searchChats(q) {
    clearTimeout(findTimer);
    if (q.length < 2) { found = { q: "", results: [] }; return; }
    if (found.q === q) return;
    findTimer = setTimeout(async () => {
      try {
        const r = await api(`/api/search?q=${encodeURIComponent(q)}`);
        found = { q, results: r.results };
        if ($("sessionSearch").value.trim().toLowerCase() === q) renderSessions();
      } catch { /* the titles still match */ }
    }, 220);
  }
  function foundHTML(q, shown) {
    if (q.length < 2) return "";
    if (found.q !== q) return `<p class="searching">Searching inside chats…</p>`;
    const extra = found.results.filter((r) => !shown.has(r.id));
    if (!extra.length) return "";
    return `<p class="group-label">In messages</p><div class="found">${extra.map((r) => `<div class="session${r.id === S.session.id ? " active" : ""}" data-id="${esc(r.id)}"><button class="session-btn" type="button" data-session="${esc(r.id)}" title="${esc(r.match || r.title)}"><span>${esc(r.title)}</span>${r.match ? `<small>${highlightMatch(r.match, q)}</small>` : ""}</button></div>`).join("")}</div>`;
  }
  function renderSessions() {
    const q = $("sessionSearch").value.trim().toLowerCase();
    let list = S.sessions || [];
    if (q) list = list.filter((s) => s.title.toLowerCase().includes(q) || (s.snippet || "").toLowerCase().includes(q));
    searchChats(q);
    if (!list.length) {
      const more = foundHTML(q, new Set());
      $("sessions").innerHTML = more || `<p class="sessions-empty">${q ? "No chats match." : "Your chats will appear here."}</p>`;
      return;
    }
    // While searching, archived chats show too; otherwise they wait under "Archived".
    const hidden = q ? [] : list.filter((x) => isArchived(x.id));
    if (!q) list = list.filter((x) => !isArchived(x.id));
    const pinned = pins.map((id) => list.find((s) => s.id === id)).filter(Boolean);
    let html = "", group = null;
    for (const s of pinned) {
      if (group !== "Pinned") { html += `<p class="group-label">Pinned</p>`; group = "Pinned"; }
      html += sessionRow(s, q, "Pinned");
    }
    const rest = list.filter((x) => !isPinned(x.id));
    for (const name of projectNames()) {
      const inside = rest.filter((x) => projects[x.id] === name);
      if (!inside.length) continue;
      const shut = folded.has(name) && !q;
      html += `<button class="group-label project${shut ? " shut" : ""}" type="button" data-fold="${esc(name)}" aria-expanded="${!shut}">${icon("folder")}<span>${esc(name)}</span><span class="count">${inside.length}</span>${icon("chev").replace("<svg", '<svg class="chev"')}</button>`;
      if (!shut) html += inside.map((s) => sessionRow(s, q, name)).join("");
    }
    group = null;
    for (const s of rest.filter((x) => !projects[x.id] || !projectNames().includes(projects[x.id]))) {
      const g = dayGroup(s.updated || 0);
      if (g !== group) { html += `<p class="group-label">${g}</p>`; group = g; }
      html += sessionRow(s, q, g);
    }
    if (hidden.length) {
      html += `<button class="group-label project archived${showArchived ? "" : " shut"}" type="button" data-show-archived aria-expanded="${showArchived}">${icon("archive")}<span>Archived</span><span class="count">${hidden.length}</span>${icon("chev").replace("<svg", '<svg class="chev"')}</button>`;
      if (showArchived) html += hidden.map((s) => sessionRow(s, q, "Archived")).join("");
    }
    if (q) html += foundHTML(q, new Set(list.map((x) => x.id)));
    $("sessions").innerHTML = html;
    const box = $("renameBox");
    if (box) { box.focus(); box.select(); }
  }

  // ---- chats kept open as tabs, in the order they were opened (kept in this browser) ----
  let tabs = store.get("skein-tabs", []);
  const MAX_TABS = 8;
  function renderTabs() {
    const known = new Map((S.sessions || []).map((x) => [x.id, x]));
    const cur = S.session.id;
    tabs = tabs.filter((id) => known.has(id));
    if (known.has(cur) && !tabs.includes(cur)) tabs.push(cur);
    while (tabs.length > MAX_TABS) tabs.splice(tabs.findIndex((id) => id !== cur), 1);
    store.set("skein-tabs", tabs);
    const bar = $("chatTab").parentElement;
    bar.querySelectorAll(".tab.extra").forEach((el) => el.remove());
    const at = tabs.indexOf(cur);
    $("chatTab").style.order = at < 0 ? tabs.length : at;
    tabs.forEach((id, i) => {
      if (id === cur) return;
      const t = known.get(id).title;
      const el = document.createElement("div");
      el.className = "tab extra";
      el.style.order = i;
      el.dataset.tab = id;
      el.title = t;
      el.innerHTML = `${icon("chat")}<span class="tab-name">${esc(t)}</span><button class="tab-close" type="button" data-tab-close="${esc(id)}" aria-label="Close ${esc(t)}">${icon("x")}</button>`;
      bar.insertBefore(el, $("panelTab"));
    });
  }
  function closeTab(id) { tabs = tabs.filter((x) => x !== id); store.set("skein-tabs", tabs); renderTabs(); }

  function workText() {
    const sec = Math.max(0, Math.floor((Date.now() - (turnStarted || Date.now())) / 1000));
    return `Working… ${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`;
  }
  function updateDocTitle() {
    if (!S) return;
    const base = S.session.title ? `${S.session.title} · ${BRAND.name}` : BRAND.name;
    let t = base;
    if ((S.approvals || []).length) t = `● Needs your OK · ${base}`;
    else if ((S.questions || []).length) t = `● Has a question · ${base}`;
    else if (S.running) t = `Working… · ${base}`;
    else if (doneUnseen) t = `✓ Done · ${base}`;
    document.title = t;
    // The status bar carries the same news in colour: working, needs you, offline.
    const [state, text] = offline ? ["off", "Reconnecting…"]
      : (S.approvals || []).length ? ["ask", "Needs your OK"]
      : S.running ? ["work", workText()] : ["idle", "Ready"];
    $("statusBar").dataset.state = state;
    $("stateText").textContent = text;
  }

  // Where the model runs, in a word or two, and its name as people know it.
  function modelKind(c) { return { ollama: "on this PC", skein: "Skein Cloud" }[c.provider] || (c.claude_from_plan ? "Claude · plan" : "Claude"); }
  function modelLabel(c) { return c.provider === "skein" ? "Skein model" : c.model; }
  function renderChrome() {
    const c = S.config;
    $("modelKind").textContent = modelKind(c);
    $("modelPillName").textContent = modelLabel(c);
    $("modelPill").title = `Model: ${modelLabel(c)} (${{ ollama: "runs on this computer", skein: "on Skein Cloud, with your plan" }[c.provider] || (c.claude_from_plan ? "Claude, from your Skein plan" : "Claude, over the internet")}). Click to switch.`;
    $("folderName").textContent = S.cwd_display.split(/[\\/]/).filter(Boolean).pop() || S.cwd_display;
    $("folderPill").title = `Working folder: ${S.cwd}. Click to change.`;
    const ask = c.approvals !== "auto";
    const sp = $("safetyPill");
    sp.className = `sb-item ${ask ? "safe-ask" : "safe-auto"}`;
    $("safetyText").textContent = ask ? "Asks first" : "Acts on its own";
    $("safetyMark").setAttribute("d", ask ? "m9 12 2 2 4-4" : "M12 8v5M12 16.5v.01");
    sp.title = ask
      ? `${BRAND.name} asks before it runs commands or changes files. Click to let it act on its own.`
      : `${BRAND.name} runs commands and changes files without asking. Click to make it ask first.`;
    $("chatTitle").textContent = S.session.title || "New chat";
    const ctx = S.context || {};
    const pct = ctx.limit ? Math.min(100, Math.round((ctx.tokens / ctx.limit) * 100)) : 0;
    const cost = costOf(S.usage), local = S.config.provider !== "anthropic";
    $("usagePill").hidden = !ctx.tokens;
    $("ctxBar").firstElementChild.style.width = `${Math.max(pct, ctx.tokens ? 2 : 0)}%`;
    $("ctxBar").classList.toggle("high", pct >= 80);
    $("usageText").textContent = local || cost == null ? `${pct}%` : `${pct}% · ${fmtCost(cost)}`;
    $("usagePill").title = local
      ? `The model's memory of this chat is ${pct}% full (${fmtNum(ctx.tokens)} of ${fmtNum(ctx.limit)} tokens). Near 100% it starts forgetting the beginning: start a new chat, or raise the context size in Settings.`
      : `This chat fills ${pct}% of Claude's context (${fmtNum(ctx.tokens)} of ${fmtNum(ctx.limit)} tokens).${cost != null ? ` About ${fmtCost(cost)} so far.` : ""}`;
    input.placeholder = BRAND.placeholder || `Message ${BRAND.name}`;
    updateDocTitle();
    markRail();
    renderTabs();
  }

  function setRunning(on) {
    $("stop").hidden = !on;
    $("progress").hidden = !on;
    $("send").setAttribute("aria-label", on ? "Queue this message" : "Send");
    $("send").title = on ? `Queue: sends when ${BRAND.name} finishes` : "Send";
    setNote();
    updateDocTitle();
  }
  function setNote() {
    const note = $("composerNote");
    const running = S && S.running;
    note.textContent = running ? "Enter queues your message, Esc stops the reply" : "Enter to send, Shift Enter for a new line, / for commands";
  }

  function renderAll() {
    renderChrome();
    renderSessions();
    renderThread();
    setRunning(S.running);
    updateSend();
    if (!$("panel").hidden && (panel === "memory" ? !memEdit : panel === "skills" ? !skillView : panel === "team")) renderPanel();
  }

  async function refresh(scrollDown) {
    let next;
    try {
      next = await api("/api/state");
    } catch (e) {
      if (e.status === 401 && IS_PHONE_LINK) {
        localStorage.removeItem("skein-token");
        showPair("This phone isn't connected any more. Pair it again with the code on your computer.");
        return;
      }
      thread.innerHTML = IS_PHONE_LINK
        ? `<div class="error-card"><div><strong>${esc(PHONE_OFFLINE)}</strong></div></div>`
        : `<div class="error-card"><div><strong>Can't reach ${esc(BRAND.name)}.</strong> ${esc(e.message)}. Open it again from the ${esc(BRAND.name)} shortcut, or run <code>skein ui</code>.</div></div>`;
      return;
    }
    // Keep short notes ("Stopped.", "Allowed") that only exist on this page.
    if (S && S.session.id === next.session.id) {
      const times = new Map(S.items.filter((it) => it.thinkMs && it.thinking).map((it) => [it.thinking.trim(), it.thinkMs]));
      for (const it of next.items) if (it.thinking && times.has(it.thinking.trim())) it.thinkMs = times.get(it.thinking.trim());
      const notes = [];
      let real = 0;
      for (const it of S.items) {
        if (!it.transient) real++;
        else if (it.kind === "notice" || !it.ok) notes.push([real, it]);  // drop "Allowed" once the turn is over
      }
      for (let k = notes.length - 1; k >= 0; k--) {
        const [at, it] = notes[k];
        if (at <= next.items.length) next.items.splice(at, 0, it);
      }
    } else {
      openState.clear();
      entered.clear();
      enterQuiet = true;
      editing = -1;
    }
    if (next.running && !turnStarted) turnStarted = Date.now();
    S = next;
    if (!syncReady) adoptUi(S.ui);
    loadDraft(S.session.id);
    renderAll();
    if (thread.querySelector(".welcome")) scroll.scrollTop = 0;
    else if (scrollDown) toBottom(true);
  }

  // The first time the page loads: take pins, tabs, drafts and recent folders from
  // ~/.skein/ui-state.json, or hand this browser's over if the file has none yet.
  function adoptUi(ui) {
    ui = ui || {};
    const push = {};
    for (const [k, key] of Object.entries(SYNCED)) {
      if (ui[key] !== undefined) { try { localStorage.setItem(k, JSON.stringify(ui[key])); } catch { /* blocked */ } }
      else { const local = store.get(k, undefined); if (local !== undefined) push[key] = local; }
    }
    pins = store.get("skein-pins", []);
    archived = store.get("skein-archived", []);
    projects = store.get("skein-projects", {});
    tabs = store.get("skein-tabs", []);
    const d = store.get("skein-drafts", {});
    for (const k of Object.keys(drafts)) delete drafts[k];
    Object.assign(drafts, d);
    syncReady = true;
    if (Object.keys(push).length) api("/api/ui", push).catch(() => { /* kept in this browser anyway */ });
  }

  // =====================================================================
  // Live updates
  // =====================================================================
  const lastItem = () => S.items[S.items.length - 1];
  function endLive() {
    const it = lastItem();
    if (it && it.kind === "assistant" && it.live) {
      it.live = false;
      if (it.thinkStart && !it.thinkMs) it.thinkMs = Date.now() - it.thinkStart;
      if (!it.text.trim() && !it.thinking) S.items.pop();
    }
  }
  function liveAssistant() {
    let it = lastItem();
    if (it && it.kind === "assistant" && (it.live || !it.thinking || !it.text)) {
      if (!it.live) { it.live = true; it.sep = !!it.text; }
      return it;
    }
    it = { kind: "assistant", text: "", thinking: "", live: true };
    S.items.push(it);
    renderThread();
    return it;
  }
  const pendingTool = () => S.items.find((x) => x.kind === "tool" && x.status === "pending" && x.started);
  // The card a live event is about: by its id (also after a reload mid-step), else the running one.
  const toolFor = (ev) => (ev.id && S.items.find((x) => x.kind === "tool" && x.id === ev.id && x.status === "pending")) || pendingTool();
  function pushNote(note) { note.transient = true; S.items.push(note); }

  const handlers = {
    turn_start(ev) {
      lastError = null;
      stopAsked = false;
      turnStarted = Date.now();
      S.running = true;
      const last = lastItem();
      if (last && last.kind === "user" && last.optimistic && last.text === ev.text) last.optimistic = false;
      else S.items.push({ kind: "user", text: ev.text });
      editing = -1;
      setRunning(true);
      renderThread();
      toBottom(true);
    },
    text(ev) {
      const it = liveAssistant();
      if (it.sep) { it.text += "\n\n"; it.sep = false; }
      if (it.thinkStart && !it.thinkMs) it.thinkMs = Date.now() - it.thinkStart;
      it.text += ev.delta;
      paintLive();
    },
    thinking(ev) {
      let it = liveAssistant();
      if (it.text) { endLive(); it = { kind: "assistant", text: "", thinking: "", live: true }; S.items.push(it); }
      if (!it.thinkStart) it.thinkStart = Date.now();
      it.thinking += ev.delta;
      paintLive();
    },
    block_end() { endLive(); renderThread(); },
    tool_call(ev) {
      endLive();
      S.items.push({ kind: "tool", id: ev.id || "", name: ev.name, summary: ev.summary, meta: ev.meta || {}, status: "pending", output: "", live: "", started: Date.now() });
      renderThread();
      toBottom();
    },
    // A running step's output, as it arrives: only that card's box is touched.
    tool_output(ev) {
      const it = toolFor(ev);
      if (!it) return;
      const first = !it.live;
      it.live = ((it.live || "") + ev.delta).slice(-20000);
      const card = it._key && thread.querySelector(`details[data-key="${it._key}"]`);
      const box = card && card.querySelector(".live-out span");
      if (first || !box) { renderThread(); toBottom(); return; }
      box.textContent = it.live.slice(-6000).replace(/\n$/, "");
    },
    tool_result(ev) {
      const it = toolFor(ev);
      if (it) {
        it.status = ev.is_error ? "error" : "done";
        it.is_error = ev.is_error;
        it.output = ev.output;
        it.elapsed = ev.elapsed;
        it.live = "";
        if (ev.id) it.id = ev.id;
        if (ev.undo) it.undo = ev.undo;
        if (it.name === "delegate" && document.hidden) {
          const who = (it.meta && it.meta.helper_name) || "A helper";
          notify(ev.is_error ? `${who} couldn't finish` : `${who} finished`, String((it.meta && it.meta.task) || "").slice(0, 140));
        }
      }
      renderThread();
      toBottom();
    },
    web(ev) { endLive(); S.items.push({ kind: "web", name: ev.name, summary: ev.summary }); renderThread(); toBottom(); },
    notice(ev) {
      endLive(); pushNote({ kind: "notice", message: ev.message }); renderThread(); toBottom();
      if (/^Heads up: you've used/.test(ev.message)) notify("Spending limit", ev.message);
    },
    approval(ev) {
      endLive();
      S.approvals = (S.approvals || []).filter((a) => a.id !== ev.id).concat([{ id: ev.id, description: ev.description }]);
      renderThread();
      toBottom(true);
      updateDocTitle();
      thread.querySelector(`[data-approval="${CSS.escape(ev.id)}"] .btn.primary`)?.focus({ preventScroll: true });
      if (document.hidden) notify(`${BRAND.name} needs your OK`, ev.description.split("\n")[0]);
    },
    learned(ev) {
      toast(`${BRAND.name} ${ev.text}.`);
      if (panel === "memory" || panel === "skills") refresh().then(() => renderPanel());
    },
    question(ev) {
      endLive();
      S.questions = (S.questions || []).filter((q) => q.id !== ev.id).concat([{ id: ev.id, question: ev.question, choices: ev.choices || [] }]);
      renderThread();
      toBottom(true);
      updateDocTitle();
      const card = thread.querySelector(`[data-question="${CSS.escape(ev.id)}"]`);
      (card?.querySelector(".btn.primary[data-answer]") || card?.querySelector("input"))?.focus({ preventScroll: true });
      if (document.hidden) notify(`${BRAND.name} has a question`, ev.question);
    },
    question_answered(ev) {
      const before = (S.questions || []).length;
      S.questions = (S.questions || []).filter((q) => q.id !== ev.id);
      if (before !== S.questions.length) pushNote({ kind: "resolved", ok: !!ev.answer, text: ev.answer ? `You answered: ${ev.answer}` : "No answer" });
      renderThread();
      updateDocTitle();
    },
    approval_resolved(ev) {
      const before = (S.approvals || []).length;
      S.approvals = (S.approvals || []).filter((a) => a.id !== ev.id);
      if (before !== S.approvals.length) {
        const ok = ev.decision !== "deny";
        pushNote({ kind: "resolved", ok, text: ok ? (ev.decision === "always" ? "Allowed. It won't ask again until you switch “Asks first” back on" : "Allowed") : "Not allowed" });
      }
      renderThread();
      updateDocTitle();
    },
    settings() { refresh(); },
    gateway() { if (panel === "connections") renderPanel(); },
    phones_changed() { if (panel === "connections") renderPanel(); },
    voice_installed(ev) {
      toast(ev.ok ? "Voice messages are ready. Send your bot a voice note." : `Couldn't set up voice messages. ${ev.message || ""}`, 7000);
    },
    model_progress(ev) {
      if (!modelState) return;
      modelState.log = [...(modelState.log || []), ev.line].slice(-12);
      modelState.progress = ev.progress || {};
      if (panel === "model") paintModelLog();
    },
    model_done(ev) {
      toast(ev.message || (ev.ok ? "Your model is ready." : "Something went wrong."), ev.ok ? 5000 : 9000);
      if (panel === "model") renderPanel();
    },
    gateway_request(ev) {
      const where = ev.platform === "discord" ? "Discord" : "Telegram";
      toast(`${ev.name || "Someone"} on ${where} wants to talk to ${BRAND.name}. Open Connections to allow them.`, 7000);
      notify(`Someone wants to talk to ${BRAND.name}`, `${ev.name || "Someone"} on ${where}. Open Connections in ${BRAND.name} to allow them.`);
      if (panel === "connections") renderPanel();
    },
    gateway_chat() { refreshList(); },
    schedules() { if (panel === "scheduled") renderPanel(); },
    scheduled(ev) {
      toast(`⏰ ${ev.name}: ${ev.ok ? "done" : "had a problem"}.${ev.in_app ? " The result is in your chat list." : ""}`, 6000);
      notify(`⏰ ${ev.name}`, String(ev.text || "").replace(/[#*`>_~]/g, "").slice(0, 160));
      refreshList();
      if (panel === "scheduled") renderPanel();
    },
    async turn_end(ev) {
      endLive();
      lastError = ev.error || null;
      S.running = false;
      if (ev.usage) S.usage = ev.usage;
      if (ev.context != null && S.context) S.context.tokens = ev.context;
      const long = Date.now() - turnStarted > 12000;
      if (document.hidden) doneUnseen = true;
      await refresh(true);
      sendQueued();
      if (document.hidden && long) {
        const reply = [...S.items].reverse().find((it) => it.kind === "assistant");
        notify(lastError ? `${BRAND.name} hit a problem` : `${BRAND.name} finished`, lastError || (reply ? reply.text.replace(/[#*`>_~]/g, "").slice(0, 140) : "Your reply is ready."));
      }
    },
  };

  function notify(title, body) {
    if (!store.get("skein-notify", false) || !("Notification" in window) || Notification.permission !== "granted") return;
    try {
      const n = new Notification(title, { body, icon: "favicon.png", tag: "skein" });
      n.onclick = () => { window.focus(); n.close(); };
    } catch { /* not allowed here */ }
  }

  let bannerTimer = 0, offline = false, lostAt = 0;
  async function refreshList() {
    try { const st = await api("/api/state"); S.sessions = st.sessions; renderSessions(); } catch { /* next refresh catches up */ }
  }
  function connect() {
    const es = new EventSource(`/api/events?t=${encodeURIComponent(TOKEN)}`);
    let lost = false;
    es.onopen = () => {
      lostAt = 0;
      clearTimeout(bannerTimer);
      $("banner").hidden = true;
      if (offline) { offline = false; updateDocTitle(); }
      if (lost) refresh();
      lost = false;
    };
    es.onerror = () => {
      lost = true;
      clearTimeout(bannerTimer);
      lostAt = lostAt || Date.now();
      bannerTimer = setTimeout(() => {
        // On a phone, a long gap usually means the computer is off or away: say what to check.
        $("bannerText").textContent = IS_PHONE_LINK && Date.now() - lostAt > 5000 ? PHONE_OFFLINE : `Reconnecting to ${BRAND.name}…`;
        $("banner").hidden = false;
        offline = true;
        updateDocTitle();
      }, 900);
      if (es.readyState === EventSource.CLOSED) { es.close(); setTimeout(connect, 2500); }
    };
    es.onmessage = (m) => {
      let ev;
      try { ev = JSON.parse(m.data); } catch { return; }
      if (!S) return;
      const h = handlers[ev.type];
      if (h) h(ev);
    };
  }

  setInterval(() => {
    if (!S || !S.running) return;
    const now = Date.now();
    thread.querySelectorAll("[data-start]").forEach((el) => { el.textContent = fmtDur((now - +el.dataset.start) / 1000); });
    if (!offline && !(S.approvals || []).length) $("stateText").textContent = workText();
  }, 500);

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && doneUnseen) { doneUnseen = false; updateDocTitle(); }
  });

  // =====================================================================
  // Composer
  // =====================================================================
  let attachments = [];
  const promptHistory = store.get("skein-history", []);
  let histIdx = -1;

  function autosize() { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 240) + "px"; }
  function updateSend() { $("send").disabled = (!input.value.trim() && !attachments.length) || attachments.some((a) => a.reading); }
  const pictures = () => attachments.filter((a) => a.image);

  // Attached files travel inside the message as "name:" and a fenced block (see composeMessage);
  // in the bubble each one folds into a line you can open.
  function bubbleHTML(text) {
    const re = /(^|\n)([^\n`]{1,200}):\n(`{3,})[\w-]*\n([\s\S]*?)\n\3(?=\n|$)/g;
    let out = "", last = 0, m;
    while ((m = re.exec(text))) {
      out += esc(text.slice(last, m.index + m[1].length).replace(/\n+$/, ""));
      const lines = m[4].split("\n").length;
      out += `<details class="att"><summary>${icon("file")}<span>${esc(m[2])}</span><small>${lines.toLocaleString()} ${lines === 1 ? "line" : "lines"}</small></summary><pre>${esc(m[4])}</pre></details>`;
      last = re.lastIndex;
      while (text[last] === "\n") last++;
    }
    return out + esc(text.slice(last));
  }
  function fenceFor(text) {
    const longest = Math.max(2, ...(text.match(/`+/g) || []).map((s) => s.length));
    return "`".repeat(longest + 1);
  }
  function composeMessage() {
    let text = input.value.trim();
    for (const a of attachments) {
      if (a.image || a.reading) continue;
      const ext = DOC_EXT.test(a.name) ? "" : (a.name.match(/\.([\w]+)$/) || [, ""])[1].toLowerCase();
      const f = fenceFor(a.text);
      text += `${text ? "\n\n" : ""}${a.name}:\n${f}${ext}\n${a.text.replace(/\n$/, "")}\n${f}`;
    }
    return text;
  }

  // Drafts: what you typed stays with its chat, even after a reload.
  const drafts = store.get("skein-drafts", {});
  let draftFor = null, draftTimer = 0;
  function saveDraft() {
    clearTimeout(draftTimer);
    if (!draftFor) return;
    if (input.value.trim()) {
      delete drafts[draftFor];
      drafts[draftFor] = input.value;  // newest last, so the oldest go first when trimming
      const keys = Object.keys(drafts);
      for (const k of keys.slice(0, Math.max(0, keys.length - 50))) delete drafts[k];
    } else delete drafts[draftFor];
    store.set("skein-drafts", drafts);
  }
  function loadDraft(id) {
    if (draftFor === id) return;
    if (draftFor) saveDraft();
    draftFor = id;
    input.value = drafts[id] || "";
    histIdx = -1;
    autosize(); updateSend();
  }

  // Queue: what you send while it works goes out when the reply ends.
  let queue = [];
  let stopAsked = false;
  // Each queued entry: { text, pics } (pics: pictures waiting to go with it).
  function renderQueue() {
    $("queue").innerHTML = queue.map((q, i) =>
      `<div class="queued-msg"><b>Next</b><span title="Click to edit">${q.pics.length ? `${icon("image")} ` : ""}${esc((q.text || `${q.pics.length} picture${q.pics.length === 1 ? "" : "s"}`).replace(/\s+/g, " "))}</span><button class="icon-btn" type="button" data-unqueue="${i}" aria-label="Remove from the queue" title="Remove">${icon("x")}</button></div>`).join("");
  }
  function giveBack(q) {
    input.value = [q.text, input.value].filter((x) => x && x.trim()).join("\n\n");
    attachments.push(...q.pics);
    renderAttachments();
    autosize(); updateSend(); saveDraft();
  }
  function sendQueued() {
    if (!queue.length || (S && S.running)) return;
    if (stopAsked || lastError) {
      // The reply didn't finish: hand the queued words back instead of sending them blind.
      queue.splice(0).reverse().forEach(giveBack);
      renderQueue();
      toast("Your queued message is back in the box. Send it when you're ready.");
      stopAsked = false;
      return;
    }
    const next = queue.shift();
    renderQueue();
    post(next.text, next.pics);
  }
  $("queue").addEventListener("click", (e) => {
    const rm = e.target.closest("[data-unqueue]");
    const row = e.target.closest(".queued-msg");
    if (!row) return;
    const i = rm ? +rm.dataset.unqueue : [...$("queue").children].indexOf(row);
    const [q] = queue.splice(i, 1);
    renderQueue();
    if (!rm) { giveBack(q); input.focus(); }
  });
  function stopReply() {
    if (!S || !S.running) return;
    stopAsked = true;
    api("/api/stop", {}).catch((e) => toast(e.message));
  }

  async function send(text) {
    if (text === undefined && attachments.some((x) => x.reading)) { toast("Still reading the document. It'll be ready in a moment."); return; }
    if (!S) return;  // not connected yet (or opened without its link)
    const pics = text === undefined ? pictures() : [];
    text = expandQuick((text ?? composeMessage()).trim());
    if (!text && !pics.length) return;
    closeSuggest();
    if (input.value.trim()) {
      const typed = input.value.trim();
      if (promptHistory[0] !== typed) promptHistory.unshift(typed);
      promptHistory.length = Math.min(promptHistory.length, 100);
      store.set("skein-history", promptHistory);
    }
    histIdx = -1;
    input.value = "";
    attachments = [];
    renderAttachments();
    autosize(); updateSend(); saveDraft();
    if (S && S.running) { queue.push({ text, pics }); renderQueue(); return; }
    await post(text, pics);
  }
  async function post(text, pics = []) {
    lastError = null;
    turnStarted = Date.now();
    const opt = { kind: "user", text, optimistic: true, localPics: pics.length ? pics.map((p) => p.url) : null };
    S.items.push(opt);
    S.running = true;
    setRunning(true);
    renderThread();
    toBottom(true);
    try {
      await api("/api/chat", { text, images: pics.map((p) => ({ media_type: p.type, data: p.data })) });
    } catch (e) {
      S.items = S.items.filter((x) => x !== opt);
      S.running = false;
      setRunning(false);
      renderThread();
      giveBack({ text, pics });
      toast(e.message);
    }
  }

  async function retry(text, at) {
    if (!S || S.running) return;
    const idx = at ?? lastIndex(S.items, (it) => it.kind === "user");
    if (idx < 0) { toast("There's nothing to retry yet."); return; }
    const newText = text === undefined ? S.items[idx].text : text.trim();
    if (!newText) return;
    const saved = S.items;
    S.items = S.items.slice(0, idx).concat([{ kind: "user", text: newText, optimistic: true }]);
    editing = -1;
    lastError = null;
    S.running = true;
    setRunning(true);
    renderThread();
    toBottom(true);
    try {
      const body = text === undefined ? {} : { text: newText };
      if (at != null && at !== lastIndex(saved, (it) => it.kind === "user")) body.index = saved[at].msg;
      await api("/api/retry", body);
    } catch (e) {
      S.items = saved;
      S.running = false;
      setRunning(false);
      renderThread();
      toast(e.message);
    }
  }

  $("composer").addEventListener("submit", (e) => { e.preventDefault(); send(); });
  thread.addEventListener("submit", (e) => {
    const f = e.target.closest("[data-answer-form]");
    if (!f) return;
    e.preventDefault();
    answerQuestion(f.closest("[data-question]"), f.querySelector("input").value);
  });
  input.addEventListener("input", () => {
    autosize(); updateSend(); histIdx = -1; updateSuggest();
    clearTimeout(draftTimer);
    draftTimer = setTimeout(saveDraft, 300);
  });
  window.addEventListener("pagehide", saveDraft);
  // A long paste becomes an attachment, so the box stays readable.
  let pasteN = 0;
  input.addEventListener("paste", (e) => {
    const files = [...(e.clipboardData?.files || [])].filter((f) => IMAGE_TYPES.includes(f.type));
    if (files.length) { e.preventDefault(); addFiles(files); return; }  // a pasted screenshot
    const text = e.clipboardData ? e.clipboardData.getData("text/plain") : "";
    const lines = text.split("\n").length;
    if (text.length < 2500 && lines < 40) return;
    e.preventDefault();
    pasteN++;
    attachments.push({ name: `pasted-${pasteN}.txt`, label: `Pasted text, ${lines} line${lines === 1 ? "" : "s"}`, text });
    renderAttachments();
  });
  input.addEventListener("click", updateSuggest);
  input.addEventListener("blur", () => setTimeout(() => { if (document.activeElement !== input) closeSuggest(); }, 150));
  input.addEventListener("keydown", (e) => {
    if (suggest && suggestKey(e)) return;
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); return; }
    if (e.key === "ArrowUp" && !e.shiftKey && promptHistory.length && (input.value === "" || (histIdx >= 0 && input.value === promptHistory[histIdx]))) {
      if (histIdx < promptHistory.length - 1) {
        e.preventDefault();
        histIdx++;
        input.value = promptHistory[histIdx];
        autosize(); updateSend();
      }
      return;
    }
    if (e.key === "ArrowDown" && histIdx >= 0 && input.value === promptHistory[histIdx]) {
      e.preventDefault();
      histIdx--;
      input.value = histIdx >= 0 ? promptHistory[histIdx] : "";
      autosize(); updateSend();
    }
  });
  $("stop").addEventListener("click", stopReply);

  // ---- slash commands and @helpers ----
  const SLASH = [
    { cmd: "new", desc: "Start a new chat", icon: "plus", run: () => newChat() },
    { cmd: "team", desc: "Your AI team: Claude, ChatGPT, Gemini…", icon: "team", run: () => openPanel("team") },
    { cmd: "memory", desc: `What ${BRAND.name} remembers`, icon: "bulb", run: () => openPanel("memory") },
    { cmd: "skills", desc: "Procedures it has learned", icon: "book", run: () => openPanel("skills") },
    { cmd: "export", desc: "Download this chat as Markdown", icon: "download", run: () => exportChat() },
    { cmd: "folder", desc: "Change the working folder", icon: "folder", run: () => openFolderPicker() },
    { cmd: "model", desc: "Switch model", icon: "cube", run: () => openModelMenu($("modelPill")) },
    { cmd: "retry", desc: "Run your last message again", icon: "retry", run: () => retry() },
    { cmd: "theme", desc: "Switch between light, dark and system", icon: "moon", run: () => cycleTheme() },
    { cmd: "settings", desc: "Settings", icon: "sliders", run: () => openPanel("settings") },
  ];
  // Your own commands (Settings → Your commands): /name sends its instructions.
  function quickCommands() {
    return Object.entries((S && S.config.quick_commands) || {}).map(([cmd, prompt]) => ({ cmd, desc: prompt, icon: "bolt", run: () => send(prompt) }));
  }
  function expandQuick(text) {
    const m = text.match(/^\/([a-z0-9][a-z0-9_-]*)(?:\s+([\s\S]*))?$/i);
    const prompt = m && ((S && S.config.quick_commands) || {})[m[1].toLowerCase()];
    return prompt ? (prompt + (m[2] ? "\n\n" + m[2].trim() : "")).trim() : text;
  }
  let suggest = null; // { kind, items, active, el }
  let teamStatus = null; // helper key -> installed?
  async function loadTeam() {
    if (loadTeam.busy) return loadTeam.busy;
    loadTeam.busy = api("/api/team").then((t) => { teamStatus = Object.fromEntries(t.helpers.map((h) => [h.key, h.installed])); return t; })
      .catch(() => null).finally(() => { loadTeam.busy = null; });
    return loadTeam.busy;
  }
  function closeSuggest() { if (suggest) { suggest.el.remove(); suggest = null; } }
  function updateSuggest() {
    const v = input.value;
    const caret = input.selectionStart ?? v.length;
    const slash = v.match(/^\/(\w*)$/);
    const at = v.slice(0, caret).match(/(^|\s)@(\w*)$/);
    let kind = null, list = [];
    if (slash) {
      kind = "slash";
      const q = slash[1].toLowerCase();
      const all = [...quickCommands(), ...SLASH];
      list = [...all.filter((c) => c.cmd.startsWith(q)), ...all.filter((c) => !c.cmd.startsWith(q) && q.length > 1 && c.desc.toLowerCase().includes(q))];
    } else if (at) {
      kind = "at";
      const q = at[2].toLowerCase();
      if (!teamStatus) loadTeam().then(() => { if (suggest && suggest.kind === "at") updateSuggest(); });
      const ready = (h) => (teamStatus ? (teamStatus[h.key] ? 0 : 1) : 0);
      list = HELPERS.filter((h) => h.key.startsWith(q) || h.name.toLowerCase().startsWith(q)).sort((a, b) => ready(a) - ready(b));
    }
    if (!kind || !list.length) { closeSuggest(); return; }
    const active = suggest && suggest.kind === kind ? Math.min(suggest.active, list.length - 1) : 0;
    if (!suggest) {
      const el = document.createElement("div");
      el.className = "menu instant";
      el.setAttribute("role", "listbox");
      document.body.appendChild(el);
      el.addEventListener("mousedown", (e) => {
        const b = e.target.closest("[data-i]");
        if (!b) return;
        e.preventDefault();
        suggest.active = +b.dataset.i;
        pickSuggest();
      });
      suggest = { el };
    }
    Object.assign(suggest, { kind, items: list, active });
    const label = kind === "slash" ? "Commands" : "Hand this to a helper";
    suggest.el.innerHTML = `<div class="menu-label">${label}</div>` + list.map((it, i) => kind === "slash"
      ? `<button class="menu-item${i === active ? " active" : ""}" type="button" data-i="${i}" role="option">${icon(it.icon)}<span class="mi-main"><code>/${esc(it.cmd)}</code><small>${esc(it.desc)}</small></span></button>`
      : `<button class="menu-item${i === active ? " active" : ""}" type="button" data-i="${i}" role="option"><span class="who who-${it.key}" style="width:24px;height:24px;border-radius:var(--r-sm);display:grid;place-items:center;color:#fff;background:var(--who);font:600 12px var(--font-display)">${helperMark(it)}</span><span class="mi-main"><span>@${esc(it.key)} <small style="display:inline">· ${esc(it.name)} by ${esc(it.maker)}</small></span><small>${esc(it.note)}</small></span>${teamStatus ? `<span class="helper-tag${teamStatus[it.key] ? " ok" : ""}">${teamStatus[it.key] ? "Ready" : "Not set up"}</span>` : ""}</button>`).join("");
    const r = $("composerBox").getBoundingClientRect();
    const z = zoom();
    suggest.el.style.left = `${(r.left + 8) / z}px`;
    suggest.el.style.width = `${Math.min(380, (r.width - 16) / z)}px`;
    suggest.el.style.top = "auto";
    suggest.el.style.bottom = `${(window.innerHeight - r.top + 6) / z}px`;
  }
  function suggestKey(e) {
    const n = suggest.items.length;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      suggest.active = (suggest.active + (e.key === "ArrowDown" ? 1 : n - 1)) % n;
      updateSuggest();
      return true;
    }
    if ((e.key === "Enter" && !e.shiftKey) || e.key === "Tab") { e.preventDefault(); pickSuggest(); return true; }
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeSuggest(); return true; }
    return false;
  }
  function pickSuggest() {
    const it = suggest.items[suggest.active];
    const kind = suggest.kind;
    closeSuggest();
    if (kind === "slash") {
      input.value = "";
      autosize(); updateSend();
      it.run();
      return;
    }
    const caret = input.selectionStart;
    const before = input.value.slice(0, caret).replace(/@(\w*)$/, `@${it.key} `);
    input.value = before + input.value.slice(caret);
    input.setSelectionRange(before.length, before.length);
    input.focus();
    autosize(); updateSend();
  }

  // ---- attachments and drag-and-drop ----
  const TEXT_EXT = /\.(txt|md|markdown|csv|tsv|log|json|jsonc|yaml|yml|toml|ini|cfg|conf|env|xml|html?|css|scss|js|mjs|cjs|jsx|ts|tsx|py|rb|php|java|kt|go|rs|c|h|cpp|hpp|cs|swift|sh|bash|zsh|ps1|bat|cmd|sql|r|lua|pl|vue|svelte|tex|rst|srt|gitignore|dockerfile)$/i;
  const IMAGE_TYPES = ["image/png", "image/jpeg", "image/gif", "image/webp"];
  function renderAttachments() {
    $("attachments").innerHTML = attachments.map((a, i) =>
      `<span class="chip${a.image ? " pic" : ""}" title="${esc(a.label || a.name)}">${a.image ? `<img src="${esc(a.url)}" alt="">` : icon("file")}<span>${esc(a.label || a.name)}</span><button type="button" data-unattach="${i}" aria-label="Remove ${esc(a.label || a.name)}">${icon("x")}</button></span>`).join("");
    updateSend();
  }
  const readAsDataURL = (f) => new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(r.result); r.onerror = rej; r.readAsDataURL(f); });
  const DOC_EXT = /\.(pdf|docx|xlsx|xlsm|pptx|odt|ods|odp)$/i;
  async function addFiles(files) {
    const skipped = [];
    for (const f of files) {
      if (DOC_EXT.test(f.name || "")) {
        if (f.size > 20e6) { skipped.push(`${f.name} (over 20 MB)`); continue; }
        const chip = { name: f.name, text: "", label: `Reading ${f.name}…`, reading: true };
        attachments.push(chip);
        renderAttachments();
        try {
          const url = await readAsDataURL(f);
          const r = await api("/api/extract", { name: f.name, data: url.slice(url.indexOf(",") + 1) });
          Object.assign(chip, { text: r.text, label: f.name, reading: false });
        } catch (e) {
          attachments.splice(attachments.indexOf(chip), 1);
          toast(e.message, 7000);
        }
        continue;
      }
      if (IMAGE_TYPES.includes(f.type)) {
        if (f.size > 5e6 || pictures().length >= 8) { skipped.push(f.name || "picture"); continue; }
        try {
          const url = await readAsDataURL(f);
          const n = pictures().length + 1;
          attachments.push({ image: true, type: f.type, url, data: url.slice(url.indexOf(",") + 1), name: f.name && f.name !== "image.png" ? f.name : `Picture ${n}` });
        } catch { skipped.push(f.name || "picture"); }
        continue;
      }
      const isText = (f.type && /^text\/|json|xml|javascript|yaml|toml|x-sh/.test(f.type)) || TEXT_EXT.test(f.name) || (!f.type && !/\.\w+$/.test(f.name));
      if (!isText || f.size > 200000) { skipped.push(f.name); continue; }
      try {
        const text = await f.text();
        if (/\u0000/.test(text)) { skipped.push(f.name); continue; }
        attachments.push({ name: f.name, text });
      } catch { skipped.push(f.name); }
    }
    renderAttachments();
    input.focus();
    if (skipped.length) toast(`Couldn't add ${skipped.join(", ")}. You can add text files up to 200 KB, documents (PDF, Word, Excel, PowerPoint, OpenDocument) up to 20 MB, and pictures (PNG, JPEG, GIF, WebP) up to 5 MB, 8 at a time. For anything else, tell ${BRAND.name} where the file is.`, 6000);
  }
  $("attachments").addEventListener("click", (e) => {
    const b = e.target.closest("[data-unattach]");
    if (!b) return;
    attachments.splice(+b.dataset.unattach, 1);
    renderAttachments();
  });
  $("attachBtn").addEventListener("click", () => $("fileInput").click());
  $("fileInput").addEventListener("change", (e) => { addFiles([...e.target.files]); e.target.value = ""; });
  const main = $("main");
  let dragDepth = 0;
  const draggable = (e) => [...(e.dataTransfer?.types || [])].some((t) => t === "Files" || t === "text/uri-list");
  main.addEventListener("dragenter", (e) => { if (!draggable(e)) return; e.preventDefault(); dragDepth++; $("dropHint").hidden = false; $("composerBox").classList.add("drag"); });
  main.addEventListener("dragover", (e) => { if (draggable(e)) e.preventDefault(); });
  main.addEventListener("dragleave", () => { if (--dragDepth <= 0) { dragDepth = 0; $("dropHint").hidden = true; $("composerBox").classList.remove("drag"); } });
  main.addEventListener("drop", (e) => {
    if (!draggable(e)) return;
    e.preventDefault();
    dragDepth = 0;
    $("dropHint").hidden = true;
    $("composerBox").classList.remove("drag");
    const files = [...(e.dataTransfer.files || [])];
    if (files.length) { addFiles(files); return; }
    const uris = (e.dataTransfer.getData("text/uri-list") || "").split(/\r?\n/).filter((l) => l && !l.startsWith("#"));
    const paths = uris.map((u) => {
      if (!u.startsWith("file://")) return u;
      let p = decodeURIComponent(u.replace(/^file:\/\/[^/]*/, ""));
      if (/^\/[A-Za-z]:/.test(p)) p = p.slice(1).replace(/\//g, "\\");
      return p;
    });
    if (paths.length) {
      input.value += (input.value && !/\s$/.test(input.value) ? " " : "") + paths.join(" ");
      autosize(); updateSend(); input.focus();
    }
  });

  // =====================================================================
  // Clicks in the conversation
  // =====================================================================
  // Remember cards people open or close themselves (not the ones opened for them).
  thread.addEventListener("click", (e) => {
    const sum = e.target.closest("summary");
    if (!sum || e.defaultPrevented || e.target.closest("button, a, .path-link")) return;
    const d = sum.parentElement;
    if (d.dataset && d.dataset.key) openState.set(d.dataset.key, !d.open);
  });

  async function answerQuestion(card, answer) {
    answer = (answer || "").trim();
    if (!card || !answer || card.dataset.busy) return;
    card.dataset.busy = "1";
    card.querySelectorAll("button, input").forEach((b) => { b.disabled = true; });
    try { await api("/api/answer", { id: card.dataset.question, answer }); }
    catch (err) { toast(err.message); delete card.dataset.busy; card.querySelectorAll("button, input").forEach((b) => { b.disabled = false; }); }
  }

  async function rateReply(btn) {
    const msg = +btn.dataset.msg, want = +btn.dataset.rate;
    const item = (S.items || []).find((x) => x.kind === "assistant" && x.msg === msg);
    const value = item && item.rating === want ? 0 : want;
    try {
      await api("/api/rate", { session: S.session.id, index: msg, value });
      if (item) { if (value) item.rating = value; else delete item.rating; }
      renderThread();
      if (value === 1 && !store.get("skein-rated-once")) { store.set("skein-rated-once", true); toast("Thanks! Answers you like can teach your own model. See “Your own model” (the cube button on the left).", 5000); }
    } catch (err) { toast(err.message); }
  }

  async function decide(card, decision) {
    if (!card || card.dataset.busy) return;
    card.dataset.busy = "1";
    card.querySelectorAll("button").forEach((b) => { b.disabled = true; });
    try { await api("/api/approve", { id: card.dataset.approval, decision }); }
    catch (err) { toast(err.message); delete card.dataset.busy; card.querySelectorAll("button").forEach((b) => { b.disabled = false; }); }
  }

  thread.addEventListener("click", async (e) => {
    const t = e.target;
    const sug = t.closest(".suggestion");
    if (sug) { const s = BRAND.suggestions[+sug.dataset.n]; if (s) send(s.text); return; }
    const st = t.closest("[data-start]");
    if (st) { const k = st.dataset.start; if (k === "folder") openFolderPicker(); else if (k === "keys") showShortcuts(); else openPanel(k); return; }
    const fact = t.closest("[data-fact]");
    if (fact) { if (fact.dataset.fact === "model") openModelMenu(fact); else setApprovals(S.config.approvals === "auto" ? "ask" : "auto"); return; }
    const op = t.closest("[data-open]");
    if (op) { openSession(op.dataset.open); return; }
    const un = t.closest("[data-undo]");
    if (un) { e.preventDefault(); undoChange(un.dataset.undo); return; }
    const pl = t.closest(".path-link");
    if (pl) { e.preventDefault(); pathMenu(pl, pl.dataset.path); return; }
    const pic = t.closest("[data-pic]");
    if (pic) { openModal({ title: pic.alt || "Picture", cls: "pic-view", body: `<div class="modal-body"><img src="${esc(pic.src)}" alt=""></div>` }); return; }
    const dec = t.closest("[data-decision]");
    if (dec) { decide(dec.closest("[data-approval]"), dec.dataset.decision); return; }
    const ans = t.closest("[data-answer]");
    if (ans) { answerQuestion(ans.closest("[data-question]"), ans.dataset.answer); return; }
    const rt = t.closest("[data-rate]");
    if (rt) { rateReply(rt); return; }
    if (t.closest("[data-wrap-code]")) {
      const on = !thread.classList.contains("wrap-code");
      thread.classList.toggle("wrap-code", on);
      store.set("skein-wrap", on);
      return;
    }
    const cc = t.closest("[data-copy-code]");
    if (cc) { copyText(cc.closest(".code").querySelector("pre").textContent, cc); return; }
    const co = t.closest("[data-copy-out]");
    if (co) {
      e.preventDefault();
      const card = co.closest(".tool");
      const it = findTool(card.dataset.key);
      copyText(it ? it.output : card.querySelector(".tool-body pre, .tool-body .answer")?.textContent || "", co);
      return;
    }
    const cd = t.closest("[data-copy-diff]");
    if (cd) {
      e.preventDefault();
      const it = findTool(cd.closest(".tool").dataset.key);
      copyText(it ? it.meta.diff.join("\n") : "", cd);
      return;
    }
    const again = t.closest("[data-helper-again]");
    if (again) {
      if (S.running) return;
      input.value = `@${again.dataset.helperAgain} That didn't work. Please try it again: ${again.dataset.task}`;
      autosize(); updateSend();
      send();
      return;
    }
    const act = t.closest("[data-act]");
    if (!act) return;
    const a = act.dataset.act;
    if (a === "copy-msg") copyText(S.items[+act.dataset.idx].text, act);
    else if (a === "retry") retry();
    else if (a === "edit") { const at = Number(act.closest("[data-idx]")?.dataset.idx); editing = Number.isInteger(at) ? at : lastIndex(S.items, (it) => it.kind === "user"); renderThread(); $("editBox")?.focus(); }
    else if (a === "edit-cancel") { editing = -1; renderThread(); }
    else if (a === "edit-send") retry($("editBox").value, editing);
  });
  thread.addEventListener("keydown", (e) => {
    if (e.target.id !== "editBox") return;
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); retry(e.target.value, editing); }
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); editing = -1; renderThread(); input.focus(); }
  });
  function findTool(key) { return (S.items || []).find((it) => it._key === key); }

  scroll.addEventListener("scroll", () => {
    $("jump").classList.toggle("gone", nearBottom() || !!thread.querySelector(".welcome"));
  }, { passive: true });
  $("jump").addEventListener("click", () => toBottom(true, true));

  // ---- undo a file change ----
  async function undoChange(id, force = false) {
    try {
      const r = await api("/api/revert", { id, force });
      for (const it of S.items) if (it.kind === "tool" && it.id === id) it.undo = "reverted";
      renderThread();
      toast(`${r.display} is back the way it was. ${BRAND.name} will be told with your next message.`, 5000);
    } catch (e) {
      if (e.data && e.data.changed && !force) {
        if (await confirmModal("Undo anyway?", e.message, "Undo anyway", true)) undoChange(id, true);
      } else toast(e.message);
    }
  }

  // ---- files mentioned in the chat: preview, open, show in folder ----
  const OPENABLE = /\.(html?|pdf|txt|md|csv|json|png|jpe?g|gif|webp|svg|docx|xlsx|pptx|odt|ods|mp3|mp4|wav|log)$/i;
  function pathMenu(anchor, path) {
    const items = `<div class="menu-label" style="font-family:var(--font-mono);max-width:320px;overflow:hidden;text-overflow:ellipsis">${esc(path)}</div>
      <button class="menu-item" type="button" data-a="preview">${icon("eye")}<span class="mi-main">Preview</span></button>
      <button class="menu-item" type="button" data-a="reveal">${icon("folder")}<span class="mi-main">Show in folder</span></button>
      ${OPENABLE.test(path) ? `<button class="menu-item" type="button" data-a="open">${icon("external")}<span class="mi-main">Open</span></button>` : ""}
      <button class="menu-item" type="button" data-a="copy">${icon("copy")}<span class="mi-main">Copy path</span></button>`;
    openMenu(anchor, items, (b) => {
      const a = b.dataset.a;
      if (a === "preview") previewFile(path);
      else if (a === "copy") copyText(path);
      else openPath(path, a);
    });
  }
  async function openPath(path, action) {
    try {
      await api("/api/file/open", { path, action });
      toast(action === "open" ? "Opened it on your computer." : "Opened its folder.");
    } catch (e) { toast(e.message); }
  }
  async function previewFile(path) {
    let f;
    try { f = await api(`/api/file?path=${encodeURIComponent(path)}`); } catch (e) { toast(e.message); return; }
    const size = f.size != null ? `<span>${f.size < 1024 ? `${f.size} bytes` : f.size < 1e6 ? `${Math.round(f.size / 1024)} KB` : `${(f.size / 1e6).toFixed(1)} MB`}</span>` : "";
    let body;
    if (f.kind === "image") body = `<img src="${esc(f.data)}" alt="">`;
    else if (f.kind === "folder") body = `<ul>${f.entries.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>${f.more ? `<p class="fine">and ${f.more} more</p>` : ""}`;
    else if (f.kind === "binary") body = `<p class="empty">This file isn't text, so it can't be shown here. Open it instead.</p>`;
    else if (/\.(md|markdown)$/i.test(f.name)) body = `<div class="md">${MD.render(f.text)}</div>`;
    else body = `<pre>${esc(f.text)}</pre>`;
    const el = openModal({
      title: f.name,
      cls: "file-preview",
      body: `<div class="modal-body"><p class="file-meta"><code>${esc(f.display)}</code>${size}${f.truncated ? "<span>Showing the beginning</span>" : ""}</p>${body}</div>`,
      foot: `<button class="btn ghost" type="button" data-fa="reveal">${icon("folder")}Show in folder</button>${OPENABLE.test(f.name) ? `<button class="btn" type="button" data-fa="open">${icon("external")}Open</button>` : ""}<button class="btn primary" type="button" data-close-preview>Close</button>`,
    });
    el.addEventListener("click", (e) => {
      const b = e.target.closest("[data-fa]");
      if (b) openPath(f.path, b.dataset.fa);
      if (e.target.closest("[data-close-preview]")) closeModal();
    });
  }

  // =====================================================================
  // Menus, modals
  // =====================================================================
  let menu = null;
  function closeMenu() {
    if (!menu) return;
    menu.anchor?.setAttribute("aria-expanded", "false");
    menu.el.remove();
    menu = null;
  }
  function openMenu(anchor, html, onPick, opts = {}) {
    closeMenu();
    const el = document.createElement("div");
    el.className = "menu";
    el.setAttribute("role", "menu");
    el.innerHTML = html;
    document.body.appendChild(el);
    menu = { el, anchor };
    anchor?.setAttribute("aria-expanded", "true");
    position(el, anchor, opts);
    el.addEventListener("click", (e) => {
      const b = e.target.closest(".menu-item");
      if (!b || b.disabled) return;
      closeMenu();
      onPick(b, e);
    });
    el.addEventListener("keydown", (e) => {
      const list = [...el.querySelectorAll(".menu-item:not([disabled])")];
      const i = list.indexOf(document.activeElement);
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        list[(i + (e.key === "ArrowDown" ? 1 : list.length - 1) + (i < 0 ? 1 : 0)) % list.length]?.focus();
      }
      if (e.key === "Tab") closeMenu();
    });
    (el.querySelector(".menu-item.current") || el.querySelector(".menu-item"))?.focus({ preventScroll: true });
    return el;
  }
  // The window's text-size zoom (Settings → Appearance). Sizes measured on screen are divided
  // by it before they're written back as CSS, or menus land in the wrong place.
  const zoom = () => parseFloat(getComputedStyle(document.documentElement).zoom) || 1;
  function position(el, anchor, opts) {
    const r = anchor.getBoundingClientRect();
    const z = zoom();
    const w = el.offsetWidth * z, h = el.offsetHeight * z;
    if (opts.beside) {  // to the right of a rail button
      el.style.left = `${(r.right + 6) / z}px`;
      el.style.top = `${Math.max(8, Math.min(r.top, window.innerHeight - h - 8)) / z}px`;
      return;
    }
    let left = opts.alignRight ? r.right - w : r.left;
    left = Math.max(8, Math.min(left, window.innerWidth - w - 8));
    const box = anchor.closest("#composerBox");
    let top = r.bottom + 6;
    if (box) top = Math.max(8, box.getBoundingClientRect().top - h - 8);
    else if (top + h > window.innerHeight - 8) top = Math.max(8, r.top - h - 6);
    el.style.left = `${left / z}px`;
    el.style.top = `${top / z}px`;
  }
  document.addEventListener("mousedown", (e) => {
    if (menu && !menu.el.contains(e.target) && !menu.anchor?.contains(e.target)) closeMenu();
  });
  window.addEventListener("resize", () => {
    closeMenu(); closeSuggest();
    // From phone width back to a wide window: the drawer and its dimmer must not stay over the app.
    if (!narrow()) {
      app.classList.remove("side-open");
      if (!modal) $("scrim").hidden = true;
    } else if (!$("panel").hidden && !modal) $("scrim").hidden = false;
    if (typeof markRail === "function") markRail();
  });

  let modal = null;
  function openModal({ title, body, foot, cls = "", onClose }) {
    closeModal();
    closeMenu();
    const root = $("modalRoot");
    const returnFocus = document.activeElement;
    root.innerHTML = `<section class="modal ${cls}" role="dialog" aria-modal="true" aria-label="${esc(title || "")}">
      ${title ? `<header class="modal-head"><h2>${esc(title)}</h2><button class="icon-btn" type="button" data-close aria-label="Close">${icon("x")}</button></header>` : ""}
      ${body}${foot ? `<footer class="modal-foot">${foot}</footer>` : ""}</section>`;
    $("scrim").hidden = false;
    const el = root.firstElementChild;
    el.querySelector("[data-close]")?.addEventListener("click", () => closeModal());
    modal = { el, onClose, returnFocus };
    setTimeout(() => (el.querySelector("[autofocus]") || el.querySelector("input, button.primary, button"))?.focus(), 0);
    return el;
  }
  function closeModal() {
    if (!modal) return;
    const m = modal;
    modal = null;
    $("modalRoot").innerHTML = "";
    if ($("panel").hidden && !app.classList.contains("side-open")) $("scrim").hidden = true;
    m.onClose?.();
    if (m.returnFocus && document.contains(m.returnFocus)) m.returnFocus.focus({ preventScroll: true });
  }
  function confirmModal(title, text, okLabel, danger) {
    return new Promise((resolve) => {
      let done = false;
      const el = openModal({
        title,
        body: `<div class="modal-body"><p style="margin:4px 0 8px">${esc(text)}</p></div>`,
        foot: `<button class="btn ghost" type="button" data-no>Cancel</button><button class="btn ${danger ? "danger solid" : "primary"}" type="button" data-yes autofocus>${esc(okLabel)}</button>`,
        onClose: () => { if (!done) resolve(false); },
      });
      el.querySelector("[data-yes]").addEventListener("click", () => { done = true; closeModal(); resolve(true); });
      el.querySelector("[data-no]").addEventListener("click", () => closeModal());
    });
  }

  // =====================================================================
  // Sessions: new, open, rename, delete, export
  // =====================================================================
  async function newChat() {
    try {
      await api("/api/new", {});
      lastError = null;
      if (panel) closePanel();  // like a browser's +: you land in the new chat
      closeSide();
      await refresh();
      input.focus();
    } catch (e) { toast(e.message); }
  }
  async function openSession(id) {
    if (panel) closePanel();
    if (id === S.session.id) { closeSide(); return; }
    if (S.running) { toast(`${BRAND.name} is still working in this chat. Let it finish, or press Esc to stop it, then switch.`, 5000); return; }
    try { await api("/api/resume", { id }); lastError = null; closeSide(); await refresh(true); }
    catch (err) { toast(err.message); }
  }
  async function renameSession(id, title) {
    try {
      const r = await api("/api/session/rename", { id, title });
      const s = S.sessions.find((x) => x.id === id);
      if (s) s.title = r.title;
      if (id === S.session.id) S.session.title = r.title;
      renderChrome();
    } catch (e) { toast(e.message); }
  }
  async function deleteSession(id) {
    const s = S.sessions.find((x) => x.id === id);
    if (!(await confirmModal("Delete this chat?", `“${s ? s.title : "This chat"}” will be deleted from this computer. This can't be undone.`, "Delete", true))) return;
    try {
      const r = await api("/api/session/delete", { id });
      pins = pins.filter((x) => x !== id);
      tabs = tabs.filter((x) => x !== id);
      delete drafts[id];
      try { localStorage.setItem("skein-pins", JSON.stringify(pins)); localStorage.setItem("skein-tabs", JSON.stringify(tabs)); localStorage.setItem("skein-drafts", JSON.stringify(drafts)); } catch { /* blocked */ }
      toast(r.was_active ? "Chat deleted. Started a new one." : "Chat deleted.");
      await refresh();
    } catch (e) { toast(e.message); }
  }
  async function exportChat(id) {
    const sid = id || S.session.id;
    if (!id && !(S.items || []).some((it) => it.kind === "user")) { toast("There's nothing to export yet."); return; }
    try {
      const r = await api(`/api/session/export?id=${encodeURIComponent(sid)}`);
      const url = URL.createObjectURL(new Blob([r.markdown], { type: "text/markdown;charset=utf-8" }));
      const a = document.createElement("a");
      a.href = url;
      a.download = r.filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
      toast(`Saved ${r.filename} to your Downloads.`);
    } catch (e) { toast(e.message); }
  }
  const saved = () => (S.sessions || []).some((s) => s.id === S.session.id);
  function startRename(id) {
    renaming = id;
    renderSessions();
    if (!$("renameBox")) { app.classList.add("side-open"); renderSessions(); }
  }

  $("sessionSearch").addEventListener("input", renderSessions);
  $("sessionSearch").addEventListener("keydown", (e) => {
    if (e.key === "Escape" && e.target.value) { e.stopPropagation(); e.target.value = ""; renderSessions(); }
    if (e.key === "Enter") { const first = $("sessions").querySelector("[data-session]"); if (first) openSession(first.dataset.session); }
  });
  $("sessions").addEventListener("click", (e) => {
    const fold = e.target.closest("[data-fold]");
    if (fold) {
      const name = fold.dataset.fold;
      if (folded.has(name)) folded.delete(name); else folded.add(name);
      store.set("skein-folded-projects", [...folded]);
      renderSessions();
      return;
    }
    if (e.target.closest("[data-show-archived]")) { showArchived = !showArchived; renderSessions(); return; }
    const more = e.target.closest("[data-more]");
    if (more) {
      const id = more.dataset.more;
      const inProject = projects[id];
      const moveTo = projectNames().filter((n) => n !== inProject).map((n) => `<button class="menu-item" type="button" data-a="project" data-name="${esc(n)}">${icon("folder")}Move to ${esc(n)}</button>`).join("");
      openMenu(more, `<button class="menu-item" type="button" data-a="pin">${icon("pin")}${isPinned(id) ? "Unpin" : "Pin to top"}</button>
        <button class="menu-item" type="button" data-a="rename">${icon("edit")}Rename</button>
        ${moveTo}<button class="menu-item" type="button" data-a="new-project">${icon("folder")}${projectNames().length ? "New project…" : "Add to a project…"}</button>
        ${inProject ? `<button class="menu-item" type="button" data-a="unproject">${icon("x")}Take out of ${esc(inProject)}</button>` : ""}
        <button class="menu-item" type="button" data-a="archive">${icon("archive")}${isArchived(id) ? "Unarchive" : "Archive"}</button>
        <button class="menu-item" type="button" data-a="export">${icon("download")}Export as Markdown</button><hr>
        <button class="menu-item danger" type="button" data-a="delete">${icon("trash")}Delete</button>`, (b) => {
        if (b.dataset.a === "pin") togglePin(id);
        else if (b.dataset.a === "rename") startRename(id);
        else if (b.dataset.a === "project") setProject(id, b.dataset.name);
        else if (b.dataset.a === "new-project") askProjectName().then((name) => { if (name) setProject(id, name); });
        else if (b.dataset.a === "unproject") setProject(id, "");
        else if (b.dataset.a === "archive") setArchived(id, !isArchived(id));
        else if (b.dataset.a === "export") exportChat(id);
        else deleteSession(id);
      });
      return;
    }
    const b = e.target.closest("[data-session]");
    if (b) openSession(b.dataset.session);
  });
  $("sessions").addEventListener("keydown", (e) => {
    if (e.target.id !== "renameBox") return;
    if (e.key === "Enter") { e.preventDefault(); e.target.blur(); }
    if (e.key === "Escape") { e.stopPropagation(); e.target.dataset.cancel = "1"; e.target.blur(); }
  });
  $("sessions").addEventListener("focusout", (e) => {
    if (e.target.id !== "renameBox") return;
    const id = renaming;
    const value = e.target.value.trim();
    const cancel = e.target.dataset.cancel;
    renaming = null;
    const s = S.sessions.find((x) => x.id === id);
    if (!cancel && value && s && value !== s.title) renameSession(id, value).then(renderSessions);
    else renderSessions();
  });

  $("chatTitle").addEventListener("click", () => {
    if (!saved()) return;
    const h = $("chatTitle");
    const box = document.createElement("input");
    box.className = "chat-title-input";
    box.value = S.session.title || "";
    box.maxLength = 120;
    box.setAttribute("aria-label", "Chat name");
    h.hidden = true;
    h.after(box);
    box.focus();
    box.select();
    let cancel = false;
    box.addEventListener("keydown", (e) => {
      if (e.key === "Enter") box.blur();
      if (e.key === "Escape") { e.stopPropagation(); cancel = true; box.blur(); }
    });
    box.addEventListener("blur", async () => {
      const v = box.value.trim();
      box.remove();
      h.hidden = false;
      if (!cancel && v && v !== S.session.title) { await renameSession(S.session.id, v); renderSessions(); }
    });
  });
  $("exportBtn").addEventListener("click", () => exportChat());

  // Chat tabs: click to switch, × or a middle click to close.
  const tabbar = $("chatTab").parentElement;
  tabbar.addEventListener("click", (e) => {
    const x = e.target.closest("[data-tab-close]");
    if (x) { e.stopPropagation(); closeTab(x.dataset.tabClose); return; }
    const t = e.target.closest(".tab.extra");
    if (t) openSession(t.dataset.tab);
  });
  tabbar.addEventListener("auxclick", (e) => {
    const t = e.target.closest(".tab.extra");
    if (t && e.button === 1) { e.preventDefault(); closeTab(t.dataset.tab); }
  });
  tabbar.addEventListener("mousedown", (e) => { if (e.button === 1 && e.target.closest(".tab.extra")) e.preventDefault(); });

  // The chat list can be dragged wider or narrower; double-click puts it back.
  const resizer = $("sideResize");
  const SIDE_MIN = 200, SIDE_MAX = 440;
  function setSideW(w, keep) {
    w = Math.round(Math.max(SIDE_MIN, Math.min(SIDE_MAX, w)));
    document.documentElement.style.setProperty("--side-w", `${w}px`);
    resizer.setAttribute("aria-valuenow", String(w));
    if (keep) store.set("skein-side-w", w);
  }
  resizer.setAttribute("aria-valuemin", String(SIDE_MIN));
  resizer.setAttribute("aria-valuemax", String(SIDE_MAX));
  resizer.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const z = zoom();
    const startX = e.clientX, startW = $("side").getBoundingClientRect().width / z;
    resizer.setPointerCapture(e.pointerId);
    resizer.classList.add("dragging");
    document.documentElement.classList.add("resizing");
    const move = (ev) => setSideW(startW + (ev.clientX - startX) / z);
    const up = (ev) => {
      resizer.removeEventListener("pointermove", move);
      resizer.classList.remove("dragging");
      document.documentElement.classList.remove("resizing");
      const w = startW + (ev.clientX - startX) / z;
      if (Math.abs(ev.clientX - startX) < 3) { setSideW(startW); return; }  // a click, not a drag
      if (w < SIDE_MIN - 60) { setSideW(startW); toggleSidebar(); return; }  // dragged nearly shut: hide it
      setSideW(w, true);
    };
    resizer.addEventListener("pointermove", move);
    resizer.addEventListener("pointerup", up, { once: true });
    resizer.addEventListener("pointercancel", up, { once: true });
  });
  resizer.addEventListener("dblclick", resetSideW);
  resizer.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    setSideW($("side").getBoundingClientRect().width / zoom() + (e.key === "ArrowRight" ? 16 : -16), true);
  });
  function resetSideW() {
    document.documentElement.style.removeProperty("--side-w");
    try { localStorage.removeItem("skein-side-w"); } catch { /* storage blocked */ }
  }

  // =====================================================================
  // Sidebar, theme
  // =====================================================================
  const narrow = () => window.matchMedia("(max-width: 860px)").matches;
  function closeSide() {
    app.classList.remove("side-open");
    if (($("panel").hidden || !narrow()) && !modal) $("scrim").hidden = true;
    if (typeof markRail === "function") markRail();
  }
  function toggleSidebar() {
    if (narrow()) {
      if (app.classList.contains("side-open")) closeSide();
      else { app.classList.add("side-open"); $("scrim").hidden = false; }
      markRail();
      return;
    }
    const collapsed = document.documentElement.dataset.side === "collapsed";
    if (collapsed) delete document.documentElement.dataset.side;
    else document.documentElement.dataset.side = "collapsed";
    store.set("skein-side", collapsed ? "open" : "collapsed");
    markRail();
  }
  $("menuBtn").addEventListener("click", toggleSidebar);
  $("expandBtn").addEventListener("click", toggleSidebar);
  $("newChat").addEventListener("click", newChat);
  // More: the views you open now and then, kept off the rail so it stays short.
  const MORE_PANELS = [
    ["team", "team", "Team", "Bring in Claude, ChatGPT and other helpers"],
    ["memory", "bulb", "Memory", `What ${BRAND.name} remembers about you`],
    ["skills", "book", "Skills", "Ways of doing things it has learned"],
    ["model", "cube", "Your own model", "Train a model on answers you liked"],
    ["billing", "coin", "Billing", "What Claude has cost you, and a monthly limit"],
    ["account", "key", "Skein account", "Your plan, the Skein model and Claude"],
  ];
  $("moreBtn").addEventListener("click", (e) => {
    if (menu?.anchor === e.currentTarget) { closeMenu(); return; }
    const html = MORE_PANELS.map(([name, ic, label, sub]) => `<button class="menu-item${panel === name ? " active" : ""}" type="button" role="menuitem" data-open="${name}">${icon(ic)}<span class="mi-main">${label}<small>${esc(sub)}</small></span></button>`).join("");
    openMenu(e.currentTarget, html, (b) => { closeSide(); openPanel(b.dataset.open); }, { beside: true });
  });
  $("keysBtn").addEventListener("click", () => showShortcuts());
  // Phones: swipe in from the left edge to show the chat list, and swipe left to hide it.
  let swipe = null;
  document.addEventListener("touchstart", (e) => {
    if (!narrow() || e.touches.length !== 1 || modal) { swipe = null; return; }
    const t = e.touches[0], open = app.classList.contains("side-open");
    swipe = (open || t.clientX < 28) ? { x: t.clientX, y: t.clientY, open } : null;
  }, { passive: true });
  document.addEventListener("touchend", (e) => {
    if (!swipe) return;
    const t = e.changedTouches[0], dx = t.clientX - swipe.x, dy = t.clientY - swipe.y;
    const wasOpen = swipe.open;
    swipe = null;
    if (Math.abs(dx) < 60 || Math.abs(dy) > Math.abs(dx) * 0.7) return;  // a scroll, not a swipe
    if (!wasOpen && dx > 0) toggleSidebar();
    else if (wasOpen && dx < 0) closeSide();
  }, { passive: true });
  // Rail: the chat list button is lit while the list shows; a panel's button while its tab is open.
  function markRail() {
    const listShown = narrow() ? app.classList.contains("side-open") : document.documentElement.dataset.side !== "collapsed";
    $("expandBtn").classList.toggle("active", listShown && !panel);
    $("expandBtn").setAttribute("aria-pressed", String(listShown));
    document.querySelectorAll(".rail [data-panel]").forEach((b) => b.classList.toggle("active", b.dataset.panel === panel));
    $("moreBtn").classList.toggle("active", MORE_PANELS.some(([name]) => name === panel));
  }

  // The steel accent has a steel logo (a custom logo stays as it is: the server sends it for both).
  function logoSrc() { return document.documentElement.dataset.accent === "steel" ? "logo-steel.svg" : "logo.svg"; }
  function syncLogo() {
    const src = logoSrc();
    document.querySelectorAll('img[src="logo.svg"], img[src="logo-steel.svg"]').forEach((img) => { if (img.getAttribute("src") !== src) img.src = src; });
  }
  function getTheme() { return document.documentElement.dataset.theme || "system"; }
  function setTheme(t) {
    if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
    else { t = "system"; delete document.documentElement.dataset.theme; }
    store.set("skein-theme", t);
    showTheme();
    if (panel === "settings") renderPanel();
  }
  // The browser's bar takes the frame's colour.
  function showTheme() {
    const css = getComputedStyle(document.documentElement);
    const deep = css.getPropertyValue("--bar").trim() || css.getPropertyValue("--deep").trim();
    if (deep) $("themeColor").setAttribute("content", deep);
  }
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener?.("change", showTheme);
  function cycleTheme() {
    const next = { system: "light", light: "dark", dark: "system" }[getTheme()];
    setTheme(next);
    toast(`Theme: ${next === "system" ? "same as your computer" : next}.`);
  }

  // ---- safety ----
  async function setApprovals(mode) {
    try { await api("/api/settings", { approvals: mode }); await refresh(); toast(mode === "ask" ? `${BRAND.name} will ask before acting.` : `${BRAND.name} will act without asking. You can switch back any time.`); }
    catch (err) { toast(err.message); }
  }
  $("safetyPill").addEventListener("click", () => setApprovals(S.config.approvals === "auto" ? "ask" : "auto"));

  // ---- context and cost ----
  // price: dollars per million tokens [input, output, cache read, cache write]
  function costOf(u) {
    const p = S && S.price;
    if (!p || !u) return null;
    return ((u.input || 0) * p[0] + (u.output || 0) * p[1] + (u.cache_read || 0) * p[2] + (u.cache_write || 0) * p[3]) / 1e6;
  }
  const fmtCost = (d) => (d < 0.01 ? "<$0.01" : `$${d < 10 ? d.toFixed(2) : d.toFixed(0)}`);
  $("usagePill").addEventListener("click", (e) => {
    const u = S.usage || {};
    const ctx = S.context || {};
    const pct = ctx.limit ? Math.round((ctx.tokens / ctx.limit) * 100) : 0;
    const cost = costOf(u);
    const row = (k, v) => `<span>${k}</span><span>${(v || 0).toLocaleString()}</span>`;
    openMenu(e.currentTarget, `<div class="menu-label">This chat</div><div class="usage-grid">
      <span>Context used</span><span>${pct}%</span>
      ${row("Last request", ctx.tokens)}${row("Context size", ctx.limit)}
      <span class="total">Tokens sent</span><span class="total">${(u.input || 0).toLocaleString()}</span>
      ${row("Tokens written", u.output)}${row("Read from cache", u.cache_read)}${row("Written to cache", u.cache_write)}
      ${cost != null ? `<span class="total"><strong>Estimated cost</strong></span><span class="total"><strong>${fmtCost(cost)}</strong></span>` : ""}</div>
      <p class="fine" style="padding:0 12px 8px;max-width:300px">${{ ollama: "Runs on this computer, so it's free. When the context is nearly full, start a new chat or raise the context size in Settings.", skein: "Counts against your Skein plan's daily allowance. See what's left on the Skein account page." }[S.config.provider] || (S.config.claude_from_plan ? "Paid from your Skein plan's Claude allowance, at list prices." : "Counted since this chat was opened, at list prices. Your bill is the final word.")}</p>
      <button class="menu-item" type="button" data-open="billing">${icon("coin")}<span class="mi-main">Billing<small>All your spending and a monthly limit</small></span></button>`, (b) => openPanel(b.dataset.open), { alignRight: true });
  });

  // =====================================================================
  // Model switcher
  // =====================================================================
  let modelsCache = null;
  async function loadModels() {
    modelsCache = await api("/api/models");
    return modelsCache;
  }
  async function openModelMenu(anchor) {
    const c = S.config;
    openMenu(anchor, `<div class="menu-label">Models</div><p class="empty fine" style="padding:6px 10px">Looking for models…</p>`, () => {});
    let m;
    try { m = await loadModels(); } catch (e) { closeMenu(); toast(e.message); return; }
    if (!menu) return;
    const cur = (prov, name) => c.provider === prov && c.model === name;
    let html = `<div class="menu-label">Skein Cloud · with a Skein plan</div><button class="menu-item${c.provider === "skein" ? " current" : ""}" type="button" data-provider="skein" data-model="skein">${icon("key")}<span class="mi-main"><span>Skein model</span><small>Free to start, nothing to install</small></span><span class="mi-side">${c.provider === "skein" ? icon("check") : ""}</span></button>`;
    html += `<hr><div class="menu-label">On this computer · Ollama</div>`;
    if (!m.ollama.available) {
      html += `<p class="fine" style="padding:4px 10px 8px">Ollama isn't running at ${esc(m.ollama.host)}. Start Ollama, then try again.</p>`;
    } else if (!m.ollama.models.length) {
      html += `<p class="fine" style="padding:4px 10px 8px">No models downloaded yet. Run <code>ollama pull qwen3:8b</code>.</p>`;
    } else {
      html += m.ollama.models.map((x) => {
        const bits = [x.parameter_size, x.quantization, fmtBytes(x.size)].filter(Boolean).join(" · ");
        const on = cur("ollama", x.name);
        return `<button class="menu-item${on ? " current" : ""}" type="button" data-provider="ollama" data-model="${esc(x.name)}">${icon("monitor")}<span class="mi-main"><code>${esc(x.name)}</code><small>${esc(bits)}</small></span><span class="mi-side">${on ? icon("check") : ""}</span></button>`;
      }).join("");
    }
    html += `<hr><div class="menu-label">Claude · ${c.claude_from_plan ? "from your Skein plan" : "needs an API key"}</div>` + m.claude.map((x) => {
      const on = cur("anthropic", x.name);
      return `<button class="menu-item${on ? " current" : ""}" type="button" data-provider="anthropic" data-model="${esc(x.name)}">${icon("cube")}<span class="mi-main"><span>${esc(x.label)}</span><small>${esc(x.note)}</small></span><span class="mi-side">${on ? icon("check") : ""}</span></button>`;
    }).join("");
    html += `<hr><button class="menu-item" type="button" data-more-settings>${icon("sliders")}<span class="mi-main">More settings…</span></button>`;
    const anchorEl = anchor;
    openMenu(anchorEl, html, async (b) => {
      if (b.hasAttribute("data-more-settings")) { openPanel("settings"); return; }
      const provider = b.dataset.provider, model = b.dataset.model;
      if (provider === c.provider && (provider === "skein" || model === c.model)) return;
      if (S.running) { toast(`${BRAND.name} is busy. Stop it first.`); return; }
      if (provider === "skein" && !(await skeinReady())) return;
      const hadChat = (S.items || []).length > 0;
      try {
        await api("/api/settings", provider === "skein" ? { provider } : { provider, model });
        await refresh();
        toast(`Switched to ${modelLabel(S.config)}.${hadChat ? " Started a new chat." : ""}`);
      } catch (e) { toast(e.message); }
    });
  }
  $("modelPill").addEventListener("click", (e) => openModelMenu(e.currentTarget));

  // =====================================================================
  // Folder picker
  // =====================================================================
  const recentFolders = () => store.get("skein-recent-folders", []);
  function rememberFolder(p) {
    const list = [p, ...recentFolders().filter((x) => x !== p)].slice(0, 6);
    store.set("skein-recent-folders", list);
  }
  function crumbs(path) {
    const sep = path.includes("\\") ? "\\" : "/";
    const parts = path.split(/[\\/]/).filter(Boolean);
    const out = [];
    let acc = sep === "/" ? "" : "";
    if (sep === "/") out.push(["/", "/"]);
    parts.forEach((p, i) => {
      acc = sep === "/" ? `${acc}/${p}` : i === 0 ? `${p}\\` : `${acc.replace(/\\$/, "")}\\${p}`;
      out.push([p, acc]);
    });
    return out;
  }
  async function openFolderPicker() {
    let hidden = false;
    const el = openModal({
      title: "Working folder",
      body: `<div class="modal-body">
        <form class="fs-row" id="fsGo"><input class="field" id="fsPath" spellcheck="false" aria-label="Folder path" autofocus><button class="btn" type="submit">Go</button></form>
        <div class="crumbs" id="fsCrumbs"></div>
        <div class="fs-recent" id="fsRecent"></div>
        <div class="fs-list" id="fsList"></div></div>`,
      foot: `<label class="switch fine"><input type="checkbox" id="fsHidden"><span class="track"></span>Hidden folders</label>
        <span class="fine" style="margin-right:auto"></span>
        <button class="btn ghost" type="button" data-close-fs>Cancel</button><button class="btn primary" type="button" id="fsUse">Use this folder</button>`,
      cls: "folder-modal",
    });
    let current = null, asked = 0;
    async function go(path) {
      const mine = ++asked;  // only the latest request may fill the list
      $("fsList").innerHTML = `<p class="empty">Opening…</p>`;
      try {
        const r = await api(`/api/fs/list?path=${encodeURIComponent(path || "")}${hidden ? "&hidden=1" : ""}`);
        if (mine !== asked || !modal) return;
        current = r;
        $("fsPath").value = r.path;
        $("fsCrumbs").innerHTML = (r.roots.length > 1 ? r.roots.map((d) => `<button type="button" data-go="${esc(d)}">${esc(d)}</button>`).join("") + "<span>·</span>" : "")
          + `<button type="button" data-go="${esc(r.home)}" title="Home">${icon("home")}</button>`
          + crumbs(r.path).map(([label, p], i) => `${i ? icon("chev") : ""}<button type="button" data-go="${esc(p)}">${esc(label)}</button>`).join("");
        const rec = recentFolders().filter((p) => p !== r.path);
        $("fsRecent").innerHTML = rec.length ? rec.map((p) => `<button type="button" data-go="${esc(p)}" title="${esc(p)}">${esc(p)}</button>`).join("") : "";
        $("fsList").innerHTML = (r.parent ? `<button class="menu-item" type="button" data-go="${esc(r.parent)}">${icon("back")}<span class="mi-main">Up one level</span></button>` : "")
          + (r.dirs.length ? r.dirs.map((d) => `<button class="menu-item" type="button" data-go="${esc(d.path)}">${icon("folder")}<span class="mi-main">${esc(d.name)}</span>${icon("chev")}</button>`).join("")
            : `<p class="empty" style="padding:8px 10px">No folders inside.</p>`)
          + (r.truncated ? `<p class="fine" style="padding:8px 10px">Showing the first 500. Type a path above to go further.</p>` : "");
        el.querySelector(".modal-foot .fine:not(.switch)").textContent = r.path === S.cwd ? "You're working here now." : "";
      } catch (e) {
        if (mine === asked && modal) $("fsList").innerHTML = `<p class="empty" style="padding:8px 10px">${esc(e.message)}</p>`;
      }
    }
    el.addEventListener("click", async (e) => {
      const g = e.target.closest("[data-go]");
      if (g) { go(g.dataset.go); return; }
      if (e.target.closest("[data-close-fs]")) { closeModal(); return; }
      if (e.target.closest("#fsUse") && current) {
        if (current.path === S.cwd) { closeModal(); return; }
        try {
          const r = await api("/api/cwd", { path: current.path });
          rememberFolder(r.cwd);
          closeModal();
          await refresh();
          toast(`Now working in ${r.cwd_display}. Started a new chat.`);
        } catch (err) { toast(err.message); }
      }
    });
    $("fsGo").addEventListener("submit", (e) => { e.preventDefault(); go($("fsPath").value.trim()); });
    $("fsHidden").addEventListener("change", (e) => { hidden = e.target.checked; go(current ? current.path : S.cwd); });
    rememberFolder(S.cwd);
    go(S.cwd);
  }
  $("folderPill").addEventListener("click", openFolderPicker);

  // =====================================================================
  // Command palette
  // =====================================================================
  function commands() {
    const t = getTheme();
    const list = [
      { label: "New chat", icon: "plus", keys: IS_MAC ? "⌥ N" : "Alt N", run: newChat },
      { label: "Change working folder…", icon: "folder", run: openFolderPicker },
      { label: "Switch model…", icon: "cube", run: () => openModelMenu($("modelPill")) },
      { label: "Export chat as Markdown", icon: "download", run: () => exportChat() },
      { label: "Retry last message", icon: "retry", run: () => retry() },
      { label: S.config.approvals === "auto" ? "Ask before acting" : "Let it act without asking", icon: "shieldOk", run: () => setApprovals(S.config.approvals === "auto" ? "ask" : "auto") },
      { label: "Team", icon: "team", run: () => openPanel("team") },
      { label: "Memory", icon: "bulb", run: () => openPanel("memory") },
      { label: "Skills", icon: "book", run: () => openPanel("skills") },
      { label: "New skill", icon: "plus", run: () => { openPanel("skills"); skillView = { mode: "edit", name: null }; renderPanel(); } },
      { label: "Settings", icon: "sliders", run: () => openPanel("settings") },
      { label: "Theme: Light", icon: "sun", side: t === "light" ? "on" : "", run: () => setTheme("light") },
      { label: "Theme: Dark", icon: "moon", side: t === "dark" ? "on" : "", run: () => setTheme("dark") },
      { label: "Theme: Same as computer", icon: "monitor", side: t === "system" ? "on" : "", run: () => setTheme("system") },
      { label: "Show or hide sidebar", icon: "sidebar", keys: `${MOD} B`, run: toggleSidebar },
      { label: "Keyboard shortcuts", icon: "keyboard", keys: "?", run: showShortcuts },
    ];
    const hasSteps = !!thread.querySelector("details.tool");
    const reply = [...(S.items || [])].reverse().find((it) => it.kind === "assistant" && !it.live && it.text);
    if (S.running) list.unshift({ label: "Stop the reply", icon: "stop", keys: "Esc", run: stopReply });
    if (reply) list.splice(5, 0, { label: "Copy last reply", icon: "copy", run: () => copyText(reply.text) });
    if (hasSteps) list.push(
      { label: "Expand all steps", icon: "unfold", run: () => foldSteps(true) },
      { label: "Collapse all steps", icon: "fold", run: () => foldSteps(false) });
    list.push(
      { label: "Wrap long lines in code", icon: "wrap", side: thread.classList.contains("wrap-code") ? "on" : "", run: () => { const on = !thread.classList.contains("wrap-code"); thread.classList.toggle("wrap-code", on); store.set("skein-wrap", on); } },
      { label: "Reset chat list width", icon: "sidebar", run: resetSideW });
    if (tabs.filter((id) => id !== S.session.id).length) list.push({ label: "Close other chat tabs", icon: "x", run: () => { tabs = tabs.filter((id) => id === S.session.id); store.set("skein-tabs", tabs); renderTabs(); } });
    if (saved()) {
      list.splice(4, 0, { label: "Rename chat", icon: "edit", run: () => $("chatTitle").click() });
      list.splice(5, 0, { label: isPinned(S.session.id) ? "Unpin this chat" : "Pin this chat", icon: "pin", run: () => togglePin(S.session.id) });
      list.push({ label: "Delete this chat", icon: "trash", danger: true, run: () => deleteSession(S.session.id) });
    }
    return list;
  }
  function foldSteps(open) {
    thread.querySelectorAll("details.tool").forEach((d) => { d.open = open; if (d.dataset.key) openState.set(d.dataset.key, open); });
  }
  function openPalette() {
    const el = openModal({
      title: "",
      cls: "palette",
      body: `<div class="palette-input">${icon("search")}<input id="palQ" placeholder="Type a command or search chats" aria-label="Search commands and chats" autocomplete="off" spellcheck="false" autofocus></div>
        <div class="modal-body" id="palList" role="listbox"></div>`,
      foot: "",
    });
    el.insertAdjacentHTML("beforeend", `<div class="palette-foot"><span><kbd>↑</kbd><kbd>↓</kbd> move</span><span><kbd>Enter</kbd> open</span><span><kbd>Esc</kbd> close</span></div>`);
    let active = 0, entries = [];
    function draw() {
      const q = $("palQ").value.trim().toLowerCase();
      const cmds = commands().filter((c) => !q || c.label.toLowerCase().includes(q));
      let chats = (S.sessions || []).filter((s) => !q || s.title.toLowerCase().includes(q) || (s.snippet || "").toLowerCase().includes(q)).slice(0, q ? 12 : 6);
      if (q.length >= 2) {
        if (found.q === q) {
          const have = new Set(chats.map((c) => c.id));
          chats = chats.concat(found.results.filter((r) => !have.has(r.id)).slice(0, 8).map((r) => ({ id: r.id, title: r.title, snippet: r.match, updated: r.updated })));
        } else {
          searchChats(q);
          clearTimeout(draw.wait);
          draw.wait = setTimeout(() => { if (modal && $("palQ") && $("palQ").value.trim().toLowerCase() === q) draw(); }, 600);
        }
      }
      entries = [...cmds.map((c) => ({ type: "cmd", c })), ...chats.map((s) => ({ type: "chat", s }))];
      active = Math.min(active, Math.max(0, entries.length - 1));
      let html = "", i = 0;
      if (cmds.length) html += `<div class="menu-label">Commands</div>` + cmds.map((c) => `<button class="menu-item${i === active ? " active" : ""}${c.danger ? " danger" : ""}" type="button" data-i="${i++}">${icon(c.icon)}<span class="mi-main">${esc(c.label)}</span>${c.keys ? `<span class="mi-side"><kbd>${esc(c.keys)}</kbd></span>` : c.side ? `<span class="mi-side">${icon("check")}</span>` : ""}</button>`).join("");
      if (chats.length) html += `<div class="menu-label">${q ? "Chats" : "Recent chats"}</div>` + chats.map((s) => `<button class="menu-item${i === active ? " active" : ""}" type="button" data-i="${i++}">${icon("chat")}<span class="mi-main"><span>${highlightMatch(s.title, q)}</span>${s.snippet ? `<small>${esc(s.snippet)}</small>` : ""}</span><span class="mi-side">${esc(dayGroup(s.updated || 0))}</span></button>`).join("");
      if (!entries.length) html = `<p class="empty" style="padding:14px">Nothing matches.</p>`;
      $("palList").innerHTML = html;
      $("palList").querySelector(".active")?.scrollIntoView({ block: "nearest" });
    }
    function run(i) {
      const e = entries[i];
      if (!e) return;
      closeModal();
      if (e.type === "cmd") e.c.run();
      else openSession(e.s.id);
    }
    $("palQ").addEventListener("input", () => { active = 0; draw(); });
    $("palQ").addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); active = (active + (e.key === "ArrowDown" ? 1 : entries.length - 1)) % Math.max(1, entries.length); draw(); }
      if (e.key === "Enter") { e.preventDefault(); run(active); }
    });
    $("palList").addEventListener("click", (e) => { const b = e.target.closest("[data-i]"); if (b) run(+b.dataset.i); });
    $("palList").addEventListener("mousemove", (e) => {
      const b = e.target.closest("[data-i]");
      if (b && +b.dataset.i !== active) { active = +b.dataset.i; $("palList").querySelectorAll(".menu-item").forEach((x) => x.classList.toggle("active", +x.dataset.i === active)); }
    });
    draw();
  }
  $("paletteBtn").addEventListener("click", openPalette);

  function showShortcuts() {
    const rows = [
      [`${MOD} K`, "Commands and chats"],
      [IS_MAC ? "⌥ N  or  ⌘ ⇧ O" : "Alt N  or  Ctrl Shift O", "New chat"],
      [`${MOD} B`, "Show or hide the sidebar"],
      ["Enter", "Send"], ["Shift Enter", "New line"],
      ["↑ / ↓", "Previous messages you sent (in an empty box)"],
      ["/", "Quick actions"], ["@", "Hand part of the job to a helper"],
      ["Y / A / N", "Allow, allow everything, or refuse a request"],
      ["Enter while it works", "Queue a message for when it finishes"],
      ["Esc", "Close a menu or panel, or stop the reply"],
      [`${ALT} ↑ / ${ALT} ↓`, "Previous or next chat"],
      ["Middle click", "Close a chat tab"],
    ];
    openModal({
      title: "Keyboard shortcuts",
      body: `<div class="modal-body"><div class="usage-grid" style="grid-template-columns:1fr auto;font-size:14px">${rows.map(([k, d]) => `<span>${esc(d)}</span><span>${k.split("  or  ").map((x) => `<kbd>${esc(x)}</kbd>`).join(" or ")}</span>`).join("")}</div></div>`,
    });
  }

  // =====================================================================
  // Keyboard
  // =====================================================================
  const typingIn = (el) => el && (el.tagName === "TEXTAREA" || (el.tagName === "INPUT" && !["checkbox", "radio", "button"].includes(el.type)) || el.isContentEditable);
  document.addEventListener("keydown", (e) => {
    const mod = e.ctrlKey || e.metaKey;
    if (mod && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "k") { e.preventDefault(); if (modal) closeModal(); else openPalette(); return; }
    if ((mod && e.shiftKey && e.code === "KeyO") || (e.altKey && !mod && !e.shiftKey && e.code === "KeyN")) { e.preventDefault(); closeModal(); newChat(); return; }
    if (mod && !e.shiftKey && !e.altKey && (e.key.toLowerCase() === "b" || e.key === "\\")) { e.preventDefault(); toggleSidebar(); return; }
    if (e.key === "Escape") {
      if (menu) { closeMenu(); return; }
      if (modal) { closeModal(); return; }
      if (!$("panel").hidden) { closePanel(); return; }
      if (app.classList.contains("side-open")) { closeSide(); return; }
      if (S && S.running) { e.preventDefault(); stopReply(); }
      return;
    }
    if (!modal && e.altKey && !mod && !e.shiftKey && (e.key === "ArrowUp" || e.key === "ArrowDown") && !(IS_MAC && typingIn(document.activeElement))) {
      const ids = [...$("sessions").querySelectorAll("[data-session]")].map((b) => b.dataset.session);
      if (!ids.length) return;
      e.preventDefault();
      const i = ids.indexOf(S.session.id);
      const next = i < 0 ? ids[0] : ids[(i + (e.key === "ArrowDown" ? 1 : ids.length - 1)) % ids.length];
      openSession(next);
      return;
    }
    if (modal || mod || e.altKey) return;
    const active = document.activeElement;
    const approvals = (S && S.approvals) || [];
    if (approvals.length && ["y", "a", "n"].includes(e.key.toLowerCase()) && (!typingIn(active) || (active === input && !input.value))) {
      const card = thread.querySelector(`[data-approval="${CSS.escape(approvals[0].id)}"]`);
      if (card) {
        e.preventDefault();
        decide(card, { y: "allow", a: "always", n: "deny" }[e.key.toLowerCase()]);
        return;
      }
    }
    if (typingIn(active)) return;
    if (e.key === "?" ) { e.preventDefault(); showShortcuts(); return; }
    if (e.key === "/" && $("panel").hidden) { e.preventDefault(); input.focus(); input.value = "/"; autosize(); updateSend(); updateSuggest(); }
  });

  // =====================================================================
  // Side panel: team, memory, skills, settings
  // =====================================================================
  let panel = null, skillView = null, memEdit = null, memQuery = "";
  function openPanel(name) {
    panel = name;
    schedEdit = null;
    tokenFor = null;
    skillView = null;
    memEdit = null;
    memQuery = "";
    closeModal();
    closeMenu();
    app.classList.remove("side-open");
    $("panel").hidden = false;
    $("panel").scrollTop = 0;
    $("scrim").hidden = !narrow();
    const [ic, label] = PANEL_TABS[name] || ["book", name];
    $("panelTabIcon").innerHTML = icon(ic);
    $("panelTabName").textContent = label;
    $("panelTab").hidden = false;
    $("panelTab").classList.add("active");
    $("chatTab").classList.remove("active");
    markRail();
    renderPanel();
    (narrow() ? $("panelClose") : $("panelTabClose")).focus({ preventScroll: true });
  }
  function closePanel() {
    const was = panel;
    $("panel").hidden = true;
    if (!modal) $("scrim").hidden = true;
    panel = null;
    app.classList.remove("side-open");
    $("panelTab").hidden = true;
    $("chatTab").classList.add("active");
    markRail();
    if (was) (document.querySelector(`.rail [data-panel="${was}"]`) || $("moreBtn")).focus({ preventScroll: true });
  }
  const PANEL_TABS = { team: ["team", "Team"], memory: ["bulb", "Memory"], skills: ["book", "Skills"], scheduled: ["clock", "Scheduled"], connections: ["plug", "Connections"], model: ["cube", "Your model"], billing: ["coin", "Billing"], account: ["key", "Account"], settings: ["sliders", "Settings"] };
  document.querySelectorAll("[data-panel]").forEach((b) => b.addEventListener("click", () => (panel === b.dataset.panel ? closePanel() : openPanel(b.dataset.panel))));
  $("panelClose").addEventListener("click", closePanel);
  $("panelTabClose").addEventListener("click", (e) => { e.stopPropagation(); closePanel(); });
  // While a panel is open, the chat tab switches back to the chat instead of renaming it.
  $("chatTab").addEventListener("click", (e) => { if (panel) { e.stopPropagation(); closePanel(); input.focus(); } }, true);
  $("scrim").addEventListener("click", () => {
    if (modal) { closeModal(); return; }
    closePanel();
    closeSide();
  });

  // -- memory --
  function memorySection(target, title, sub) {
    const m = S.memory[target];
    const [used, limit] = m.usage.replace(" chars", "").split("/").map(Number);
    const pct = limit ? Math.min(100, Math.round((used / limit) * 100)) : 0;
    const q = memQuery.toLowerCase();
    const list = m.entries.filter((t) => !q || t.toLowerCase().includes(q));
    const rows = list.length
      ? `<ul class="entries">${list.map((t) => {
        if (memEdit && memEdit.target === target && memEdit.text === t) {
          return `<li class="entry editing"><textarea id="memEditBox" aria-label="Edit this memory">${esc(t)}</textarea>
            <div class="actions"><button class="btn primary small" type="button" data-mem-save>Save</button><button class="btn ghost small" type="button" data-mem-cancel>Cancel</button></div></li>`;
        }
        return `<li class="entry"><span>${highlightMatch(t, q)}</span>
          <button type="button" data-mem-edit="${esc(target)}" data-text="${esc(t)}" aria-label="Edit">${icon("edit")}</button>
          <button type="button" class="del" data-forget="${esc(target)}" data-text="${esc(t)}" aria-label="Forget this">${icon("x")}</button></li>`;
      }).join("")}</ul>`
      : `<p class="empty">${q ? "Nothing matches." : "Nothing yet."}</p>`;
    return `<section><h3>${esc(title)}</h3><p class="sub">${esc(sub)}</p>
      <div class="meter${pct > 90 ? " full" : ""}" title="${esc(m.usage)} used"><i style="width:${pct}%"></i></div>${rows}
      <form class="add-row" data-remember="${esc(target)}"><input class="field" name="text" placeholder="Add something to remember" aria-label="Add to ${esc(title)}"><button class="btn" type="submit">Add</button></form></section>`;
  }
  function memoryBody() {
    return memorySection("user", "About you", `What ${BRAND.name} knows about you. It updates this as it learns.`)
      + memorySection("memory", `${BRAND.name}'s notes`, "Facts about your computer, projects and lessons learned.")
      + `<p class="fine">Changes apply from your next new chat.</p>`;
  }

  // -- team --
  function cmdCopy(label, cmd) {
    return `<p class="fine">${esc(label)}</p><div class="cmd-copy"><code>${esc(cmd)}</code><button class="copy" type="button" data-copy-cmd="${esc(cmd)}">${icon("copy")}<span>Copy</span></button></div>`;
  }
  function helperCard(h, canOpen) {
    const info = helperInfo(h.key);
    const pill = h.installed ? '<span class="pill ok">Ready</span>' : '<span class="pill warn">Needs setup</span>';
    const exp = h.experimental ? '<span class="pill exp">Experimental</span>' : "";
    let actions;
    if (!h.installed) {
      actions = canOpen
        ? `<button class="btn primary" type="button" data-team-install="${esc(h.key)}">Install</button>`
        : cmdCopy("Install it by running this in a terminal:", h.install) + cmdCopy("Then sign in once:", h.login);
    } else {
      actions = (canOpen
        ? `<button class="btn" type="button" data-team-login="${esc(h.key)}">Sign in</button>`
        : cmdCopy("Sign in by running this once:", h.login))
        + `<button class="btn" type="button" data-team-test="${esc(h.key)}">Test</button>`;
    }
    return `<section class="helper who-${esc(h.key)}" data-key="${esc(h.key)}">
      <div class="helper-head"><span class="who">${helperMark(info)}</span><span class="hn"><strong>${esc(h.name)}</strong><span class="maker">${esc(h.product)} by ${esc(h.maker)}</span></span>${pill}${exp}</div>
      <p class="sub">Good at ${esc(h.good_at)}.</p>
      <p class="fine">Needs ${esc(h.account)}. Ask for it in a message with <code>@${esc(h.key)}</code>.</p>
      <div class="actions">${actions}</div>
      <p class="fine test-result" aria-live="polite"></p></section>`;
  }

  // -- connections: Telegram and Discord --
  let gwState = null, tokenFor = null;
  const PLATFORMS = {
    telegram: {
      name: "Telegram", icon: "send", hint: "123456789:AAF…",
      steps: [
        'In Telegram, open <a href="https://t.me/BotFather" target="_blank" rel="noreferrer">@BotFather</a> and send <code>/newbot</code>.',
        "Pick a name and a username for your bot. BotFather replies with a token: a long line like <code>123456789:AAF…</code>.",
        "Paste the token here and click Connect.",
        "Find your bot in Telegram and say hi. A code shows up here: click Allow.",
      ],
    },
    discord: {
      name: "Discord", icon: "discord", hint: "MTA4…",
      steps: [
        'Open the <a href="https://discord.com/developers/applications" target="_blank" rel="noreferrer">Discord Developer Portal</a> and click <b>New Application</b>.',
        "Under <b>Bot</b>, click <b>Reset Token</b> and copy it. On the same page, switch on <b>Message Content Intent</b>.",
        "Under <b>OAuth2</b>, in the URL Generator, tick <b>bot</b>, then <b>Send Messages</b> and <b>Read Message History</b>. Open the link it makes to add the bot to your server.",
        "Paste the token here and click Connect.",
        "Message the bot (directly, or @mention it in your server). A code shows up here: click Allow.",
      ],
    },
  };
  const spaced = (code) => `${code.slice(0, 3)} ${code.slice(3)}`;
  function tokenForm(p) {
    const info = PLATFORMS[p];
    return `<form class="fs-row token-form" data-gw-token="${p}"><input class="field" name="token" type="password" autocomplete="off" spellcheck="false" placeholder="Paste the bot token (${esc(info.hint)})" aria-label="${info.name} bot token"><button class="btn primary" type="submit">Connect</button></form>`;
  }
  function platformCard(p, g) {
    const info = PLATFORMS[p];
    const st = g.status[p] || { state: "off" };
    const on = g.configured[p];
    let pill = '<span class="pill">Not set up</span>';
    if (on) {
      pill = !g.active ? '<span class="pill">Saved</span>'
        : st.state === "connected" ? '<span class="pill ok">Connected</span>'
        : st.state === "error" ? '<span class="pill warn">Problem</span>'
        : '<span class="pill exp">Connecting…</span>';
    }
    const people = g.allowed.filter((a) => a.platform === p);
    const inner = on
      ? `${st.bot ? `<p class="fine">Your bot: <strong>${esc(st.bot)}</strong></p>` : ""}
         ${st.error ? `<p class="fine test-result bad">${esc(st.error)}</p>` : ""}
         <div class="people"><span class="lbl">Who can talk to it</span>${people.length
           ? people.map((a) => `<div class="req"><span class="req-who">${esc(a.name || a.user_id)}</span><button class="btn ghost small" type="button" data-gw-forget="${p}" data-user="${esc(a.user_id)}">Remove</button></div>`).join("")
           : `<p class="fine">Nobody yet. Message your bot to get a code, then allow it here.</p>`}</div>
         ${tokenFor === p ? tokenForm(p) : ""}
         <div class="actions"><button class="btn" type="button" data-gw-reconnect="${p}">${icon("retry")}Reconnect</button><button class="btn ghost" type="button" data-gw-change="${p}">New token</button><button class="btn ghost danger" type="button" data-gw-remove="${p}">Disconnect</button></div>`
      : `<ol class="howto">${info.steps.map((step) => `<li>${step}</li>`).join("")}</ol>${tokenForm(p)}`;
    return `<section class="helper plat-${p}"><div class="helper-head"><span class="who plat">${icon(info.icon)}</span><span class="hn"><strong>${info.name}</strong></span>${pill}</div>${inner}</section>`;
  }
  async function connectionsBody(body) {
    if (!gwState) body.innerHTML = '<p class="empty">Loading…</p>';
    try {
      [gwState, phState] = await Promise.all([api("/api/gateway"), IS_PHONE_LINK ? null : api("/api/phone").catch(() => null)]);
    } catch (e) { body.innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
    if (panel !== "connections") return;
    const g = gwState;
    const keep = document.activeElement && body.contains(document.activeElement) && document.activeElement.name === "token" ? document.activeElement.value : null;
    const waiting = g.pending.length ? `<section class="setting waiting"><span class="lbl">Waiting for you</span>${g.pending.map((r) => `<div class="req"><span class="req-who">${icon(PLATFORMS[r.platform].icon)}<strong>${esc(r.name)}</strong> on ${PLATFORMS[r.platform].name}<small>code ${esc(spaced(r.code))}</small></span><button class="btn primary small" type="button" data-gw-allow="${esc(r.code)}">Allow</button><button class="btn ghost small" type="button" data-gw-deny="${esc(r.code)}">Ignore</button></div>`).join("")}<p class="fine">Allow only people you know. Check the code matches the one your bot sent them.</p></section>` : "";
    body.innerHTML = `<p class="sub">Use ${esc(BRAND.name)} from your phone: in its browser, as an app on your home screen, or through a Telegram or Discord bot. Only people you allow can use it, and it asks before running commands or changing files, with Allow and Deny buttons.</p>
      ${g.active ? "" : `<p class="fine note-card">${icon("plug")}<span>Another copy of ${esc(BRAND.name)} is running these connections (<code>skein gateway</code>). Changes here apply there after you restart it.</span></p>`}
      ${phoneCard(phState)}
      ${waiting}
      ${Object.keys(PLATFORMS).map((p) => platformCard(p, g)).join("")}
      ${voiceCard(g)}
      <p class="fine">${esc(BRAND.name)} answers while this app (or <code>skein gateway</code>) is running on this computer. Chats from your phone show up in the chat list too. In a chat, send <code>/help</code> to see its commands.</p>`;
    if (keep !== null) { const f = body.querySelector("[data-gw-token] input"); if (f) { f.value = keep; f.focus(); } }
  }
  // -- the phone app: the app window in your phone's browser, over Wi-Fi --
  let phState = null, phoneTimer = 0;
  function phoneCard(ph) {
    if (IS_PHONE_LINK) {
      return `<section class="helper step phone-card"><div class="helper-head"><span class="who plat">${icon("phone")}</span><span class="hn"><strong>This phone is connected</strong><span class="maker">Phones are added and removed on your computer, here in Connections.</span></span><span class="pill ok">On</span></div></section>`;
    }
    if (!ph || !ph.available) return "";
    const head = `<div class="helper-head"><span class="who plat">${icon("phone")}</span><span class="hn"><strong>Phone app</strong><span class="maker">Use ${esc(BRAND.name)} in your phone's browser, or put it on your home screen like an app.</span></span>${ph.on ? '<span class="pill ok">On</span>' : '<span class="pill">Off</span>'}</div>`;
    if (!ph.on) {
      return `<section class="helper step phone-card">${head}
        <p class="fine">Your phone talks to this computer over your Wi-Fi. It pairs once with a code, and only phones you pair can get in.</p>
        ${ph.error ? `<p class="fine test-result bad">${esc(ph.error)}</p>` : ""}
        <div class="actions"><button class="btn primary small" type="button" data-phone-on>${icon("phone")}Turn on</button></div></section>`;
    }
    clearTimeout(phoneTimer);
    if (ph.expires_in) phoneTimer = setTimeout(() => { if (panel === "connections") renderPanel(); }, (ph.expires_in + 1) * 1000);
    const home = ph.addresses.filter((a) => !a.tailscale), away = ph.addresses.filter((a) => a.tailscale);
    const link = home[0] || away[0];
    const scan = link && window.SkeinQR ? `<div class="qr">${window.SkeinQR.svg(`${link.url}/#c=${ph.code}`, "QR code that connects your phone")}</div>` : "";
    const steps = link
      ? `<div class="pair-box">${scan}<ol class="howto">
          <li>Put your phone on the same Wi-Fi as this computer.</li>
          <li>Scan this square with your phone's camera. Or open <strong class="addr">${esc(link.url)}</strong> and type <strong class="pair-code">${esc(spaced(ph.code))}</strong>.</li>
          <li>Make it an app: on an iPhone, tap <b>Share</b> then <b>Add to Home Screen</b>. On Android, tap <b>⋮</b> then <b>Add to Home screen</b>.</li>
        </ol></div>
        <p class="fine">The code changes every 10 minutes and works once. <button class="linkish" type="button" data-phone-code>New code</button></p>`
      : `<p class="fine test-result bad">Couldn't find this computer's network address. Check it's connected to Wi-Fi or a cable.</p>`;
    const awayNote = away.length
      ? `<p class="fine">Away from home, with Tailscale on: <strong class="addr">${esc(away[0].url)}</strong></p>`
      : `<p class="fine">Away from home? Install <a href="https://tailscale.com/download" target="_blank" rel="noreferrer">Tailscale</a> (free) on this computer and your phone, and sign in on both. Its address then shows up here.</p>`;
    const people = ph.phones.length
      ? ph.phones.map((p) => `<div class="req"><span class="req-who">${icon("phone")}<strong>${esc(p.name)}</strong><small>last used ${esc(fmtWhen(new Date(p.last_seen * 1000).toISOString()))}</small></span><button class="btn ghost small" type="button" data-phone-remove="${esc(p.id)}">Remove</button></div>`).join("")
      : `<p class="fine">None yet.</p>`;
    const windows = /Windows/.test(navigator.userAgent) ? `<p class="fine">If Windows asks whether Python may use the network, tick <b>Private networks</b> and choose <b>Allow</b>.</p>` : "";
    return `<section class="helper step phone-card">${head}${steps}${awayNote}${windows}
      <div class="people"><span class="lbl">Paired phones</span>${people}</div>
      <div class="actions"><button class="btn ghost small" type="button" data-phone-off>Turn off</button></div></section>`;
  }
  async function phoneAction(action, data, done) {
    try {
      phState = await api(`/api/phone/${action}`, data);
      if (done) toast(done);
      renderPanel();
    } catch (err) { toast(err.message, 7000); }
  }
  // The screen a phone sees until it's paired: type (or scan) the code shown on the computer.
  function phoneModel() {
    const ua = navigator.userAgent;
    return /iPhone/.test(ua) ? "iPhone" : /iPad/.test(ua) ? "iPad" : /Android/.test(ua) ? "Android phone" : "Phone";
  }
  function showPair(message) {
    document.getElementById("pairScreen")?.remove();
    $("app").hidden = true;
    const screen = document.createElement("main");
    screen.className = "pair-screen";
    screen.id = "pairScreen";
    screen.innerHTML = `<div class="pair-card">
      <img src="${logoSrc()}" alt="" width="56" height="56">
      <h1>Connect this phone to ${esc(BRAND.name)}</h1>
      <p>On your computer, open ${esc(BRAND.name)}, click the plug on the left (<b>Connections</b>) and turn on <b>Phone app</b>. Scan the square it shows, or type its 6 digits here.</p>
      <form id="pairForm" autocomplete="off"><input class="field" id="pairCode" inputmode="numeric" autocomplete="one-time-code" maxlength="7" placeholder="123 456" aria-label="Code from your computer"><button class="btn primary" type="submit">Connect</button></form>
      <p class="fine" id="pairMsg" role="status">${esc(message || "")}</p></div>`;
    document.body.appendChild(screen);
    const form = screen.querySelector("#pairForm"), field = screen.querySelector("#pairCode"), msg = screen.querySelector("#pairMsg");
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const code = field.value.replace(/\D/g, "");
      if (code.length !== 6) { msg.textContent = "The code has 6 digits."; field.focus(); return; }
      msg.textContent = "Connecting…";
      try {
        const r = await fetch("/api/pair", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code, name: phoneModel() }) });
        const data = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(data.error || `That didn't work (${r.status}).`);
        localStorage.setItem("skein-token", data.token);
        location.replace(location.pathname);
      } catch (err) { msg.textContent = err.message; field.select(); }
    });
    const fromScan = () => {
      const code = new URLSearchParams(location.hash.slice(1)).get("c");
      if (!code) return false;
      history.replaceState(null, "", location.pathname);
      field.value = code;
      form.requestSubmit();
      return true;
    };
    window.addEventListener("hashchange", fromScan);
    if (!fromScan()) field.focus();
  }

  function voiceCard(g) {
    const state = g.voice ? '<span class="pill ok">Ready</span>' : g.voice_installing ? '<span class="pill">Setting up…</span>' : "";
    const why = g.voice === "command" ? "Uses the voice command in your settings." : g.voice ? "Speech is turned into text on this computer. Nothing is sent anywhere else." : "Send a voice note to your bot and it reads what you said. The speech is turned into text on this computer, so nothing is sent anywhere else. Setting it up downloads about 200 MB.";
    return `<section class="helper step voice-card"><div class="helper-head"><span class="who plat">${icon("mic")}</span><span class="hn"><strong>Voice messages</strong><span class="maker">${esc(why)}</span></span>${state}</div>
      ${g.voice || g.voice_installing ? "" : `<div class="actions"><button class="btn small" type="button" data-gw-voice>${icon("download")}Set up voice messages</button></div>`}</section>`;
  }
  async function gatewayAction(action, data, done) {
    try {
      gwState = await api(`/api/gateway/${action}`, data);
      if (done) toast(done);
      tokenFor = null;
      renderPanel();
    } catch (err) { toast(err.message, 6000); }
  }


  // -- your own model --
  let modelState = null;
  const BASE_NOTES = { "Qwen/Qwen3-0.6B": "tiny, for a quick test", "Qwen/Qwen3-1.7B": "small", "Qwen/Qwen3-4B": "good on a Mac or small card", "Qwen/Qwen3-8B": "best for 12–16 GB cards", "Qwen/Qwen3-14B": "needs 24 GB or more" };
  function paintModelLog() {
    const box = $("modelLog");
    if (!box || !modelState) return;
    const p = modelState.progress || {};
    const bar = $("modelBar");
    if (bar && p.total) {
      bar.hidden = false;
      bar.querySelector("i").style.width = `${Math.min(100, Math.round((p.step / p.total) * 100))}%`;
      bar.querySelector("small").textContent = `Step ${p.step} of ${p.total}${p.loss != null ? ` · loss ${Number(p.loss).toFixed(2)}` : ""}${p.eta ? ` · about ${p.eta >= 3600 ? `${Math.floor(p.eta / 3600)}h ${Math.round((p.eta % 3600) / 60)}m` : fmtDur(p.eta)} left` : ""}`;
    }
    box.textContent = (modelState.log || []).join("\n");
    box.hidden = !(modelState.log || []).length;
    box.scrollTop = box.scrollHeight;
  }
  // Train by itself: a switch, what it's waiting for, and how the last automatic run went.
  function autoTrainRow(m, name) {
    const a = m.auto || {}, last = a.last || {};
    const cpu = m.hardware_kind === "cpu";
    const when = last.tried ? new Date(last.tried).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" }) : "";
    return `<div class="auto-train">
      <div class="row-switch${cpu ? " off" : ""}"><span>Train automatically<small>At night, when you've given 👍 to 20 new answers, ${esc(BRAND.name)} trains “${esc(name)}” again by itself. Leave this app open. If a run fails, your model stays as it was.</small></span><label class="switch"><input type="checkbox" id="modelAuto"${a.on ? " checked" : ""}${cpu && !a.on ? " disabled" : ""}><span class="track"></span><span class="sr">Train automatically</span></label></div>
      ${a.on ? `<p class="fine auto-status">${icon("clock")}${esc(a.waiting || "Training now.")}</p>` : ""}
      ${when ? `<p class="fine auto-status ${last.ok ? "ok" : "bad"}">${icon(last.ok ? "check" : "alert")}Last automatic run, ${esc(when)}: ${esc(last.result || "")}</p>` : ""}
    </div>`;
  }
  async function modelBody(body) {
    if (!modelState) body.innerHTML = '<p class="empty">Checking your computer…</p>';
    try { modelState = await api("/api/model"); } catch (e) { body.innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
    if (panel !== "model") return;
    const m = modelState, ex = m.examples, need = m.min_examples, busy = m.busy;
    const pct = Math.min(100, Math.round((ex.examples / need) * 100));
    const ready = ex.examples >= need;
    const name = m.name || "loom";
    const using = m.using && [name, ...(m.old_names || [])].includes(m.using.split(":")[0]);
    const last = m.runs && m.runs[0];
    const slow = m.hardware_kind !== "nvidia";
    body.innerHTML = `<p class="sub">Make ${esc(BRAND.name)}'s local brain your own: <strong>${esc(name[0].toUpperCase() + name.slice(1))}</strong>. It starts from Qwen, a free open model, and learns from the answers you give a 👍. It runs on this computer, privately and for free.</p>
      <section class="helper step"><div class="helper-head"><span class="who plat">1</span><span class="hn"><strong>Make “${esc(name)}”</strong><span class="maker">A copy of your local Qwen model set up with ${esc(BRAND.name)}'s settings. Takes a few seconds.</span></span>${using ? '<span class="pill ok">In use</span>' : ""}</div>
        <div class="actions"><button class="btn small" type="button" data-model-make${busy ? " disabled" : ""}>${icon("cube")}Make it</button>${using ? "" : `<button class="btn small ghost" type="button" data-model-use="${esc(name)}">Use “${esc(name)}”</button>`}</div></section>
      <section class="helper step"><div class="helper-head"><span class="who plat">2</span><span class="hn"><strong>Teach it</strong><span class="maker">Give 👍 to replies from your local model that were just right. Each one becomes a lesson.</span></span></div>
        <div class="meter" role="progressbar" aria-valuemin="0" aria-valuemax="${need}" aria-valuenow="${Math.min(ex.examples, need)}" aria-label="Lessons collected"><i style="width:${pct}%"></i></div>
        <p class="fine"><strong>${ex.examples}</strong> of ${need} lessons collected${ex.disliked ? ` · ${ex.disliked} 👎` : ""}.${ex.from_claude ? ` ${ex.from_claude} liked ${ex.from_claude === 1 ? "reply" : "replies"} from Claude ${ex.from_claude === 1 ? "isn't" : "aren't"} used: Claude's terms don't allow training other models on its answers.` : ""}</p></section>
      <section class="helper step"><div class="helper-head"><span class="who plat">3</span><span class="hn"><strong>Train it</strong><span class="maker">${m.hardware_kind === "cpu" ? "This computer has no supported graphics card, so training would be very slow. It works best on a PC with an NVIDIA graphics card." : `Uses your ${esc(m.hardware)}. ${slow ? "Training works best on a PC with an NVIDIA graphics card." : "The first time, it downloads the training tools and Qwen (several GB)."}`}</span></span>${last ? `<span class="pill ok">Trained ${esc(last.finished || "")}</span>` : ""}</div>
        <label class="lbl">Start from<select class="field" id="modelBase"${busy ? " disabled" : ""}>${m.bases.map((b) => `<option value="${esc(b)}"${b === m.suggested_base ? " selected" : ""}>${esc(b.replace("Qwen/", ""))}${BASE_NOTES[b] ? ` (${BASE_NOTES[b]})` : ""}${b === m.suggested_base ? " · suggested" : ""}</option>`).join("")}</select></label>
        <div class="meter big" id="modelBar" hidden><i></i><small></small></div>
        <pre class="model-log mono" id="modelLog" hidden></pre>
        ${readyList(m.checks)}
        <div class="actions"><button class="btn small${ready ? " primary" : ""}" type="button" data-model-train${busy ? " disabled" : ""}>${busy === "train" ? '<span class="spinner" aria-hidden="true"></span>Training…' : `${icon("bolt")}Train`}</button><button class="btn small ghost" type="button" data-model-test${busy ? " disabled" : ""} title="Trains the smallest Qwen for 2 steps to show every step works here. Installs nothing.">${busy === "test" ? '<span class="spinner" aria-hidden="true"></span>Testing…' : "Test run"}</button>${busy === "make" ? '<span class="fine">Making “${esc(name)}”…</span>' : ""}</div>
        <p class="fine">${ready ? "Takes from about 20 minutes to a few hours. You can keep chatting meanwhile." : `Needs ${need - ex.examples} more ${need - ex.examples === 1 ? "lesson" : "lessons"} first.`} When it finishes, your trained model replaces “${esc(name)}” in Ollama.</p>
        ${autoTrainRow(m, name)}</section>
      <p class="fine">Qwen is made by Alibaba and shared under the Apache 2.0 licence, so the trained model is yours to keep and use. On another computer, run <code>skein model train</code>.</p>`;
    paintModelLog();
  }
  // ---- billing ----
  let billState = null;
  // =====================================================================
  // Skein account: the key for Skein Cloud, what the plan has left, and the plans
  // =====================================================================
  let acctState = null, acctEditing = false;
  const PLANS = [
    ["Free", 0, ["Skein model: 100,000 tokens a day, about 20 questions", "Use your own Claude, ChatGPT or Antigravity"]],
    ["Plus", 10, ["Skein model: 2 million tokens a day", "$3 of Claude a month included"]],
    ["Pro", 50, ["Skein model: 5 million tokens a day", "$25 of Claude a month included"]],
    ["Max", 100, ["Skein model: 10 million tokens a day", "$60 of Claude a month included"]],
  ];
  // Before switching to the Skein model: is there a key to use it with?
  async function skeinReady() {
    try { acctState = await api("/api/account"); } catch (e) { toast(e.message); return false; }
    if (!acctState.open) { toast("Skein Cloud isn't open yet. It's coming soon."); return false; }
    if (!acctState.has_key) { openPanel("account"); toast("Add your Skein key first. The free one is enough to start."); return false; }
    return true;
  }
  const tokens = (n) => n >= 1e6 ? `${+(n / 1e6).toFixed(1)} million` : (n || 0).toLocaleString();
  const when = (iso) => { const d = new Date(iso); return isNaN(d) ? "" : d.toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" }); };
  async function accountBody(body) {
    if (!acctState) body.innerHTML = '<p class="empty">Checking your plan…</p>';
    try { acctState = await api("/api/account"); } catch (e) { body.innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
    if (panel !== "account") return;
    const a = acctState, u = a.usage, c = S.config, link = (href, text) => href ? `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer">${text}</a>` : "";
    const meter = (part, whole, label) => `<div class="meter${whole && part / whole >= 0.8 ? " full" : ""}" role="progressbar" aria-label="${label}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${whole ? Math.min(100, Math.round(100 * part / whole)) : 0}"><i style="width:${whole ? Math.min(100, (100 * part) / whole) : 0}%"></i></div>`;
    const keyForm = `<form class="bill-form" id="acctForm"><label class="lbl">Your Skein key<input class="field" id="acctKey" type="password" autocomplete="off" spellcheck="false" maxlength="200" placeholder="Paste the key from your email"></label><button class="btn small primary" type="submit">Save</button>${a.has_key ? '<button class="btn small ghost" type="button" data-acct-cancel>Cancel</button>' : ""}</form>`;
    let plan = "";
    if (u) {
      const cl = u.claude || {};
      plan = `<section class="helper acct-plan">
        <div class="helper-head"><span class="hn"><strong>${esc(u.plan)} plan</strong><span class="maker">Key ${esc(a.key_hint)}</span></span></div>
        <div class="acct-row"><span>Skein model today</span><span>${tokens(u.used)} of ${tokens(u.allowance)} tokens</span></div>
        ${meter(u.used, u.allowance, "Skein model used today")}
        <p class="fine">Starts again ${esc(when(u.resets_at))}.</p>
        <div class="acct-row"><span>Claude this month</span><span>${cl.allowance ? `${money(cl.spent || 0)} of ${money(cl.allowance)}` : "Not included"}</span></div>
        ${cl.allowance ? meter(cl.spent || 0, cl.allowance, "Claude used this month") : `<p class="fine">Use your own Claude account, or move to a plan that includes Claude.</p>`}
        <div class="actions">
          ${c.provider === "skein" ? `<span class="fine">${icon("check")} Using the Skein model</span>` : `<button class="btn small primary" type="button" data-provider="skein">Use the Skein model</button>`}
          ${link(a.links.plans, "Change plan")}
        </div>
        ${cl.allowance ? `<div class="row-switch"><span>Use Claude from my plan<small>Instead of your own Anthropic account. Pick a Claude model from the model menu.</small></span><label class="switch"><input type="checkbox" id="acctClaude" ${c.claude_from_plan ? "checked" : ""}><span class="track"></span><span class="sr">Use Claude from my plan</span></label></div>` : ""}
      </section>`;
    }
    const keyPart = !a.open ? "" : (!a.has_key || acctEditing ? `<section class="helper">${keyForm}<p class="fine">${a.links.get_key ? `No key yet? ${link(a.links.get_key, "Get a free one")}: it takes a minute and needs only an email address.` : "Keys come by email when you pick a plan."}</p></section>`
      : `${a.error ? `<p class="notice-line">${icon("alert")}${esc(a.error)}</p>` : ""}${plan}<div class="actions"><button class="btn small ghost" type="button" data-acct-change>Use a different key</button><button class="btn small ghost" type="button" data-acct-forget>Forget this key</button></div>`);
    body.innerHTML = `<p class="sub">One key for the Skein model, and for Claude on plans that include it. Nothing to install and no other accounts. Everything else in ${esc(BRAND.name)} stays free.</p>
      ${a.open ? "" : `<section class="helper"><div class="helper-head"><span class="hn"><strong>Skein Cloud opens soon</strong><span class="maker">Until then, use Claude with your own account or a free model on this computer.</span></span></div></section>`}
      ${keyPart}
      <h3 class="bill-h">Plans</h3>
      <div class="plans">${PLANS.map(([name, price, perks]) => `<div class="plan${u && u.plan === name ? " current" : ""}"><strong>${name}</strong><span class="price">$${price}${price ? "<small>/month</small>" : ""}</span><ul>${perks.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>${u && u.plan === name ? '<span class="fine">Your plan</span>' : ""}</div>`).join("")}</div>
      <p class="fine">Every plan includes the whole app: helpers, Telegram and Discord, scheduled tasks and your own trained model. Claude is charged at Anthropic's list prices against your plan's allowance. ${link(a.links.plans, "See plans")}</p>`;
  }
  const money = (d) => (d >= 100 ? `$${Math.round(d).toLocaleString()}` : `$${(d || 0).toFixed(2)}`);
  const dayLabel = (iso, opts) => new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, opts);
  async function billingBody(body) {
    if (!billState) body.innerHTML = '<p class="empty">Adding it up…</p>';
    try { billState = await api("/api/billing"); } catch (e) { body.innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
    if (panel !== "billing") return;
    const b = billState, limit = b.limit, used = limit ? b.month / limit : 0;
    const local = S.config.provider === "ollama";
    const tile = (label, value, note = "") => `<div class="bill-tile"><span>${label}</span><strong>${money(value)}</strong>${note ? `<small>${note}</small>` : ""}</div>`;
    const rows = (list, label) => {
      if (!list.length) return "";
      const top = Math.max(...list.map((r) => r.cost), 0.0001);
      return `<h3 class="bill-h">${label}</h3><ul class="bill-rows">${list.map((r) => `<li><span class="bl">${esc(r.label)}</span><span class="bv">${money(r.cost)}</span><span class="bar" aria-hidden="true"><i style="width:${Math.max(1, (r.cost / top) * 100)}%"></i></span></li>`).join("")}</ul>`;
    };
    const helperRows = b.helpers.length ? `<h3 class="bill-h">Helper jobs this month</h3><ul class="bill-rows helpers">${b.helpers.map((h) => {
      const info = helperInfo(h.helper);
      return `<li class="who-${esc(h.helper)}"><span class="bl"><span class="who">${helperMark(info)}</span>${esc(info.name)}</span><span class="bv">${h.jobs} ${h.jobs === 1 ? "job" : "jobs"}${h.failed ? ` · ${h.failed} failed` : ""}</span><small>${Math.round(h.seconds / 60)} min of work, billed to your own ${esc(info.maker)} account</small></li>`;
    }).join("")}</ul>` : "";
    const models = b.models;
    body.innerHTML = `<p class="sub">What Claude has cost you, worked out from Anthropic's list prices. ${local ? "You're using a free local model right now, so new chats cost nothing." : "Local models are free."} Helpers like Claude Code and Codex bill your own subscriptions, so they're counted here but not priced.</p>
      <div class="bill-tiles">${tile("Today", b.today)}${tile("This week", b.week)}${tile(`In ${esc(b.month_name)}`, b.month, b.forecast > b.month ? `On pace for ${money(b.forecast)}` : "")}${tile("All time", b.all)}</div>
      <section class="helper bill-limit${limit && used >= b.warn_at ? " near" : ""}">
        <div class="helper-head"><span class="hn"><strong>Monthly limit</strong><span class="maker">${limit ? `${money(b.month)} of ${money(limit)} used in ${esc(b.month_name)}. ${used >= 1 ? `${esc(BRAND.name)} has stopped asking Claude until next month or until you raise the limit.` : `${esc(BRAND.name)} warns you at ${Math.round(b.warn_at * 100)}% and stops before going over.`}` : `No limit set. Set one and ${esc(BRAND.name)} warns you at ${Math.round(b.warn_at * 100)}% and stops before a request would go over, which matters most for scheduled tasks that run while you're away.`}</span></span></div>
        ${limit ? `<div class="meter${used >= b.warn_at ? " full" : ""}" role="progressbar" aria-label="Monthly limit used" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.min(100, Math.round(used * 100))}"><i style="width:${Math.min(100, used * 100)}%"></i></div>` : ""}
        <form class="bill-form" id="billForm"><label class="lbl">Limit per month, in US dollars<span class="money-field"><span aria-hidden="true">$</span><input class="field" id="billLimit" type="number" min="0" max="100000" step="1" inputmode="decimal" value="${limit || ""}" placeholder="No limit"></span></label><button class="btn small primary" type="submit">Save</button>${limit ? '<button class="btn small ghost" type="button" data-bill-clear>Remove limit</button>' : ""}</form>
      </section>
      ${billChart(b.days)}
      ${rows(b.chats, `Chats that cost the most in ${esc(b.month_name)}`)}
      ${b.sources.length > 1 ? rows(b.sources, "Where it was spent") : ""}
      ${models.length > 1 ? rows(models, "By model") : ""}
      ${helperRows}
      <p class="fine">These are estimates; your Anthropic bill is the final word. To add credit, see invoices or set a limit on the account itself, open <a href="https://console.anthropic.com/settings/billing" target="_blank" rel="noopener noreferrer">Billing in the Anthropic Console</a>.</p>`;
  }
  // Spending per day as thin bars, one per day, with a tooltip on each; a table view for screen readers.
  function billChart(days) {
    const W = 600, H = 150, top = 14, base = H - 22, n = days.length;
    const max = Math.max(...days.map((d) => d.cost), 0);
    if (!max) return `<h3 class="bill-h">Spending per day, last ${n} days</h3><p class="empty small">Nothing spent in the last ${n} days.</p>`;
    const step = W / n, bw = Math.max(3, step - 2);
    const nice = (v) => { const p = 10 ** Math.floor(Math.log10(v)); return [1, 2, 2.5, 5, 10].map((m) => m * p).find((x) => x >= v); };
    const ceil = nice(max), y = (v) => base - (v / ceil) * (base - top);
    const bars = days.map((d, i) => {
      const h = Math.max(d.cost > 0 ? 2 : 0, base - y(d.cost)), x = i * step + (step - bw) / 2;
      const label = `${dayLabel(d.day, { weekday: "short", day: "numeric", month: "short" })}: ${d.cost ? money(d.cost) : "nothing spent"}`;
      return `<g class="bill-day" data-tip="${esc(label)}"><rect class="hit" x="${i * step}" y="${top}" width="${step}" height="${base - top}"/>${h ? `<path class="mark" d="M${x},${base}V${base - h + Math.min(4, h)}q0,-${Math.min(4, h)} ${Math.min(4, bw / 2)},-${Math.min(4, h)}H${x + bw - Math.min(4, bw / 2)}q${Math.min(4, bw / 2)},0 ${Math.min(4, bw / 2)},${Math.min(4, h)}V${base}Z"/>` : ""}<title>${esc(label)}</title></g>`;
    }).join("");
    const first = days[0].day, last = days[n - 1].day;
    return `<h3 class="bill-h">Spending per day, last ${n} days</h3>
      <div class="bill-chart"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Spending per day for the last ${n} days. Highest day ${money(max)}.">
        <line class="grid" x1="0" x2="${W}" y1="${y(ceil)}" y2="${y(ceil)}"/><text class="tick" x="0" y="${y(ceil) - 4}">${money(ceil)}</text>
        <line class="axis" x1="0" x2="${W}" y1="${base}" y2="${base}"/>
        ${bars}
        <text class="tick" x="0" y="${H - 6}">${esc(dayLabel(first, { day: "numeric", month: "short" }))}</text><text class="tick end" x="${W}" y="${H - 6}">${esc(dayLabel(last, { day: "numeric", month: "short" }))}</text>
      </svg><div class="bill-tip" id="billTip" hidden></div></div>
      <details class="bill-table"><summary>Show as a table</summary><table><thead><tr><th>Day</th><th>Spent</th></tr></thead><tbody>${days.filter((d) => d.cost > 0).reverse().map((d) => `<tr><td>${esc(dayLabel(d.day, { weekday: "short", day: "numeric", month: "short" }))}</td><td>${money(d.cost)}</td></tr>`).join("")}</tbody></table></details>`;
  }
  $("panelBody").addEventListener("pointerover", (e) => {
    const g = e.target.closest?.(".bill-day"), tip = $("billTip");
    if (!tip) return;
    document.querySelectorAll(".bill-day.on").forEach((x) => x.classList.remove("on"));
    if (!g) { tip.hidden = true; return; }
    g.classList.add("on");
    const box = g.querySelector(".hit").getBoundingClientRect(), wrap = tip.parentElement.getBoundingClientRect();
    tip.textContent = g.dataset.tip;
    tip.hidden = false;
    const left = Math.min(Math.max(0, box.left - wrap.left + box.width / 2 - tip.offsetWidth / 2), wrap.width - tip.offsetWidth);
    tip.style.left = `${left}px`;
  });
  $("panelBody").addEventListener("pointerleave", () => { const tip = $("billTip"); if (tip) tip.hidden = true; document.querySelectorAll(".bill-day.on").forEach((x) => x.classList.remove("on")); });
  async function saveLimit(value) {
    try {
      await api("/api/settings", { monthly_limit: value });
      await refresh();
      toast(value ? `Monthly limit set to ${money(value)}.` : "Monthly limit removed.");
      renderPanel();
    } catch (err) { toast(err.message, 6000); }
  }
  $("panelBody").addEventListener("submit", async (e) => {
    if (e.target.id === "acctForm") {
      e.preventDefault();
      const key = $("acctKey").value.trim();
      if (!key) { $("acctKey").focus(); return; }
      const btn = e.target.querySelector("button[type=submit]");
      btn.disabled = true;
      try {
        acctState = await api("/api/account", { key });
        acctEditing = false;
        toast(acctState.usage ? `Key saved. You're on the ${acctState.usage.plan} plan.` : "Key saved.");
        renderPanel();
      } catch (err) { btn.disabled = false; toast(err.message, 6000); }
      return;
    }
    if (e.target.id !== "billForm") return;
    e.preventDefault();
    const raw = $("billLimit").value.trim();
    const value = raw === "" ? 0 : Number(raw);
    if (!Number.isFinite(value) || value < 0) { toast("Enter an amount in dollars, like 20."); return; }
    saveLimit(Math.round(value * 100) / 100);
  });

  // What would stop training here (disk, driver, Ollama…), checked before anything downloads.
  function readyList(checks) {
    const shown = (checks || []).filter((c) => c.name !== "Lessons");
    if (!shown.length) return "";
    const bad = shown.filter((c) => c.status === "fail" || c.status === "warn");
    const ic = { ok: "check", warn: "alert", fail: "x", info: "dot" };
    const row = (c) => `<li class="${esc(c.status)}"><span class="mark">${icon(ic[c.status] || "dot")}</span><span><strong>${esc(c.name)}</strong> ${esc(c.detail)}${c.fix ? `<small>${esc(c.fix)}</small>` : ""}</span></li>`;
    return `<details class="ready-list"${bad.some((c) => c.status === "fail") ? " open" : ""}><summary>${bad.length ? `${bad.length} ${bad.length === 1 ? "thing" : "things"} to check before training` : "This computer is ready to train"}</summary><ul class="checks">${shown.map(row).join("")}</ul></details>`;
  }
  async function modelAction(action, data) {
    try {
      modelState = await api(`/api/model/${action}`, data);
      if (action === "use") { await refresh(); toast(`Now using ${data.name}.`); }
      renderPanel();
    } catch (err) {
      if (err.status === 400 && action === "train" && /at least/.test(err.message) && await confirmModal("Train with fewer lessons?", `${err.message} You can train anyway to try it out, but it won't learn much.`, "Train anyway")) {
        return modelAction("train", { ...data, force: true });
      }
      toast(err.message, 7000);
    }
  }

  // -- setup check --
  async function openDoctor() {
    const el = openModal({ title: "Check my setup", body: '<div class="modal-body"><p class="empty">Checking…</p></div>', foot: '<button class="btn primary" type="button" data-close-doctor>Close</button>', cls: "doctor" });
    el.querySelector("[data-close-doctor]").addEventListener("click", () => closeModal());
    let r;
    try { r = await api("/api/doctor"); } catch (e) { el.querySelector(".modal-body").innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
    if (!modal || modal.el !== el) return;
    const ic = { ok: "check", warn: "alert", fail: "x", info: "dot" };
    const bad = r.checks.filter((c) => c.status === "fail").length, warn = r.checks.filter((c) => c.status === "warn").length;
    el.querySelector(".modal-body").innerHTML = `<p class="fine">${bad ? `${bad} ${bad === 1 ? "thing needs" : "things need"} fixing.` : warn ? "Working, with a few things to look at." : "Everything looks good."}</p>
      <ul class="checks">${r.checks.map((c) => `<li class="${esc(c.status)}"><span class="mark">${icon(ic[c.status] || "dot")}</span><span><strong>${esc(c.name)}</strong> ${esc(c.detail)}${c.fix ? `<small>${esc(c.fix)}</small>` : ""}</span></li>`).join("")}</ul>`;
  }

  // -- scheduled tasks --
  let schedState = null, schedEdit = null, whenTimer = 0;
  function fmtWhen(iso) {
    if (!iso) return "";
    const d = new Date(iso), now = new Date();
    const time = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    const tomorrow = new Date(now); tomorrow.setDate(now.getDate() + 1);
    const yesterday = new Date(now); yesterday.setDate(now.getDate() - 1);
    if (d.toDateString() === now.toDateString()) return `today at ${time}`;
    if (d.toDateString() === tomorrow.toDateString()) return `tomorrow at ${time}`;
    if (d.toDateString() === yesterday.toDateString()) return `yesterday at ${time}`;
    return `${d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" })} at ${time}`;
  }
  function jobCard(j) {
    const next = j.running ? "Running now…" : j.enabled && j.next_run ? `Next: ${fmtWhen(j.next_run)}` : "Paused";
    const last = j.last_run ? ` · Last ran ${fmtWhen(j.last_run)}${j.last_status && j.last_status !== "Done" ? `: ${esc(j.last_status)}` : ""}` : (j.last_status ? ` · ${esc(j.last_status)}` : "");
    return `<section class="helper job${j.enabled ? "" : " paused"}">
      <div class="helper-head"><span class="who plat">${icon("clock")}</span><span class="hn"><strong>${esc(j.name)}</strong><span class="maker">${esc(j.describe)} · to ${esc(j.deliver_label)}</span></span>
        <label class="switch" title="${j.enabled ? "On" : "Paused"}"><input type="checkbox" data-sched-toggle="${esc(j.id)}" ${j.enabled ? "checked" : ""}><span class="track"></span><span class="sr">Run ${esc(j.name)}</span></label></div>
      <p class="fine job-prompt">${esc(j.prompt)}</p>
      <p class="fine">${next}${last}</p>
      <div class="actions"><button class="btn small" type="button" data-sched-run="${esc(j.id)}"${j.running ? " disabled" : ""}>${icon("bolt")}Run now</button>${j.last_session ? `<button class="btn small" type="button" data-sched-open="${esc(j.last_session)}">${icon("chat")}Last result</button>` : ""}<button class="btn small ghost" type="button" data-sched-edit="${esc(j.id)}">${icon("edit")}Edit</button><button class="btn small ghost danger" type="button" data-sched-delete="${esc(j.id)}">${icon("trash")}Delete</button></div></section>`;
  }
  function scheduleForm() {
    const e = schedEdit;
    const targets = [...schedState.targets];
    const platform = (e.deliver || "app").split(":")[0];
    if (!targets.some((t) => t.value === platform)) targets.push({ value: platform, label: platform === "app" ? "The app" : platform[0].toUpperCase() + platform.slice(1) });
    return `<button class="back" type="button" data-sched-back>${icon("back")} All scheduled tasks</button>
      <h3>${e.kind === "summary" ? (e.id ? "Edit the daily summary" : "Daily summary") : e.id ? "Edit scheduled task" : "New scheduled task"}</h3>
      ${e.kind === "summary" ? `<p class="sub">A short note on what ${esc(BRAND.name)} did since the last one: your chats, scheduled tasks that ran or failed, helper jobs, what Claude cost and anything that needs you. ${esc(BRAND.name)} writes it from its own records, so it's free and uses no AI model.</p>` : ""}
      <form class="form-grid" id="schedForm">
        <label class="lbl">Name<input class="field" name="name" value="${esc(e.name || "")}" placeholder="e.g. Morning news" maxlength="80" autocomplete="off"></label>
        <label class="lbl"${e.kind === "summary" ? " hidden" : ""}>What should ${esc(BRAND.name)} do?<textarea class="field" name="prompt" rows="4" placeholder="e.g. Search the web for today's top tech news and give me 5 headlines, one line each."${e.kind === "summary" ? "" : " required"}>${esc(e.prompt || "")}</textarea><span class="fine">Write it as a full instruction: each run starts a fresh chat.</span></label>
        <label class="lbl">When<input class="field" name="when" value="${esc(e.when || "")}" placeholder="every weekday at 8am" required autocomplete="off" spellcheck="false"><span class="fine" id="whenCheck" aria-live="polite">Like "every day at 8am", "weekdays at 9:00", "every 2 hours", "mondays at 6pm" or "tomorrow at 9am".</span></label>
        <label class="lbl">Send the result to<select class="field" name="deliver">${targets.map((t) => `<option value="${esc(t.value)}"${platform === t.value ? " selected" : ""}>${esc(t.label)}</option>`).join("")}</select>${targets.length < 2 ? '<span class="fine">Connect Telegram or Discord (in Connections) and message your bot once to get results on your phone.</span>' : ""}</label>
        <p class="fine test-result bad" id="schedError"></p>
        <div class="actions"><button class="btn primary" type="submit">${e.id ? "Save" : "Schedule it"}</button><button class="btn ghost" type="button" data-sched-back>Cancel</button></div>
      </form>`;
  }
  function checkWhen(value) {
    clearTimeout(whenTimer);
    const out = $("whenCheck");
    if (!out) return;
    if (!value.trim()) { out.className = "fine"; return; }
    whenTimer = setTimeout(async () => {
      try {
        const r = await api("/api/schedule/check", { when: value });
        if (!$("whenCheck")) return;
        out.className = "fine test-result good";
        out.textContent = `${r.describe[0].toUpperCase()}${r.describe.slice(1)}. ${r.next_run ? `First run ${fmtWhen(r.next_run)}.` : ""}`;
      } catch (err) {
        if (!$("whenCheck")) return;
        out.className = "fine test-result bad";
        out.textContent = err.message;
      }
    }, 280);
  }
  async function scheduledBody(body) {
    if (!schedState) body.innerHTML = '<p class="empty">Loading…</p>';
    try { schedState = await api("/api/schedules"); } catch (e) { body.innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
    if (panel !== "scheduled") return;
    if (schedEdit) {
      if (body.querySelector("#schedForm")) return;  // don't wipe what's being typed
      body.innerHTML = scheduleForm();
      const form = $("schedForm");
      form.elements.when.addEventListener("input", (e) => checkWhen(e.target.value));
      if (form.elements.when.value) checkWhen(form.elements.when.value);
      (schedEdit.id ? form.elements.prompt : form.elements.name).focus();
      return;
    }
    const jobs = schedState.jobs;
    body.innerHTML = `<p class="sub">Things ${esc(BRAND.name)} does on its own, at the times you set. You can also just ask in a chat, like <em>"every weekday at 8am, send me the weather"</em>.</p>
      ${schedState.active ? "" : `<p class="fine note-card">${icon("clock")}<span>Another copy of ${esc(BRAND.name)} (<code>skein gateway</code>) runs these tasks.</span></p>`}
      <div class="actions"><button class="btn primary" type="button" data-sched-new>${icon("plus")}New scheduled task</button>${jobs.some((j) => j.kind === "summary") ? "" : `<button class="btn" type="button" data-sched-summary title="What ran, what it cost and what needs you. Free: no AI model is used.">${icon("clock")}Add a daily summary</button>`}</div>
      ${jobs.length ? jobs.map(jobCard).join("") : '<p class="empty">Nothing scheduled yet.</p>'}
      <p class="fine">Tasks run while this app (or <code>skein gateway</code>) is open. Nobody can approve anything during a run, so steps that need your OK are skipped and listed in the result, unless you let ${esc(BRAND.name)} act without asking.</p>`;
  }

  // -- skills --
  const SKILL_NAME = /^[a-z0-9][a-z0-9-]{0,63}$/;
  async function skillsBody(body) {
    if (skillView && skillView.mode === "view") {
      body.innerHTML = '<p class="empty">Loading…</p>';
      try {
        const s = await api(`/api/skill?name=${encodeURIComponent(skillView.name)}`);
        skillView.data = s;
        body.innerHTML = `<button class="back" type="button" data-skill-back>${icon("back")} All skills</button>
          <section><h3><code>${esc(s.name)}</code></h3><p class="sub">${esc(s.description)}</p><div class="md">${md(s.body)}</div></section>
          <div class="actions"><button class="btn" type="button" data-skill-edit>${icon("edit")}Edit</button><button class="btn danger" type="button" data-skill-delete="${esc(s.name)}">${icon("trash")}Delete</button></div>`;
      } catch (e) { body.innerHTML = `<button class="back" type="button" data-skill-back>${icon("back")} All skills</button><p class="empty">${esc(e.message)}</p>`; }
      return;
    }
    if (skillView && skillView.mode === "edit") {
      const s = skillView.data || { name: "", description: "", body: "" };
      const isNew = !skillView.name;
      body.innerHTML = `<button class="back" type="button" data-skill-back>${icon("back")} ${isNew ? "All skills" : "Back"}</button>
        <h3>${isNew ? "New skill" : `Edit <code>${esc(s.name)}</code>`}</h3>
        <form class="form-grid" id="skillForm">
          <label class="lbl">Name<input class="field" name="name" value="${esc(s.name)}" placeholder="e.g. tidy-downloads" spellcheck="false" autocomplete="off" required>
            <span class="fine">Lowercase letters, numbers and dashes.</span></label>
          <label class="lbl">When to use it<input class="field" name="description" value="${esc(s.description)}" placeholder="One line: what it does and when ${esc(BRAND.name)} should use it"></label>
          <div class="setting skill-editor"><div class="write-tabs"><span class="lbl">Steps</span>
            <div class="tabs" role="tablist" aria-label="Steps"><button type="button" role="tab" aria-selected="true" data-skill-tab="write">Write</button><button type="button" role="tab" aria-selected="false" data-skill-tab="preview">Preview</button></div></div>
            <textarea class="field mono" name="body" aria-label="Steps" placeholder="# How to…&#10;&#10;1. First…">${esc(s.body)}</textarea>
            <div class="preview md" id="skillPreview" hidden></div></div>
          <p class="fine test-result bad" id="skillError"></p>
          <div class="actions"><button class="btn primary" type="submit">${isNew ? "Create skill" : "Save"}</button><button class="btn ghost" type="button" data-skill-back>Cancel</button></div>
        </form>`;
      const form = $("skillForm");
      const preview = () => { $("skillPreview").innerHTML = form.elements.body.value.trim() ? MD.render(form.elements.body.value) : '<p class="empty">The steps will show here.</p>'; };
      form.addEventListener("click", (e) => {
        const tab = e.target.closest("[data-skill-tab]");
        if (!tab) return;
        const write = tab.dataset.skillTab === "write";
        form.querySelectorAll("[data-skill-tab]").forEach((b) => b.setAttribute("aria-selected", String(b === tab)));
        form.elements.body.hidden = !write;
        $("skillPreview").hidden = write;
        if (write) form.elements.body.focus(); else preview();
      });
      form.elements.name.addEventListener("input", (e) => {
        const v = e.target.value;
        $("skillError").textContent = v && !SKILL_NAME.test(v) ? "Use lowercase letters, numbers and dashes, starting with a letter or number." : "";
      });
      preview();
      form.elements.name.focus();
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const name = form.elements.name.value.trim();
        if (!SKILL_NAME.test(name)) { $("skillError").textContent = "Use lowercase letters, numbers and dashes, starting with a letter or number."; return; }
        if (!form.elements.body.value.trim()) { $("skillError").textContent = "Write the steps first."; return; }
        try {
          await api("/api/skill/save", { name, description: form.elements.description.value.trim(), body: form.elements.body.value, original: skillView.name || "" });
          toast(isNew ? `Created the skill ${name}.` : `Saved ${name}.`);
          skillView = { mode: "view", name };
          await refresh();
          renderPanel();
        } catch (err) { $("skillError").textContent = err.message; }
      });
      return;
    }
    body.innerHTML = `<p class="sub">Step-by-step procedures ${esc(BRAND.name)} wrote for itself after working out how to do something. It uses them when a similar task comes up. You can write your own too.</p>
      <div class="actions"><button class="btn primary" type="button" data-skill-new>${icon("plus")}New skill</button></div>
      <div class="skill-list">${S.skills.length ? S.skills.map((s) => `<button class="skill" type="button" data-skill="${esc(s.name)}"><strong>${esc(s.name)}</strong><span>${esc(s.description)}</span></button>`).join("")
        : `<p class="empty">No skills yet. They appear as ${esc(BRAND.name)} learns how to do things for you.</p>`}</div>`;
  }

  // -- settings --
  // Settings apply the moment they change, like the switches in the status bar. Nothing
  // waits on a Save button, so closing the panel never leaves a half-made change behind.
  const ACCENTS = [["jade", "Jade", "#9fc7b8"], ["blue", "Blue", "#9cc3e8"], ["violet", "Violet", "#c3b1ee"], ["amber", "Amber", "#e9c27d"], ["rose", "Rose", "#eba9b8"], ["slate", "Slate", "#b7c0c9"], ["steel", "Steel", "#9fb4c7"]];
  const PERSONALITY = {
    default: ["Default", "Clear, helpful and to the point."],
    concise: ["Concise", "As few words as will do. No pleasantries."],
    friendly: ["Friendly", "Warm and encouraging, in plain words."],
    teacher: ["Teacher", "Explains what it's doing and why, so you learn."],
    technical: ["Technical", "Precise and detailed, for experts."],
    creative: ["Creative", "Imaginative, with bold ideas and alternatives."],
    playful: ["Playful", "Cheerful, with jokes and the odd emoji."],
  };
  const TOOL_NOTES = { plan: "Checklists for long jobs, and questions when it needs a decision", shell: "Commands in the terminal, including ones that keep running", files: "Open, write and edit files", web: "Needs Claude", team: "Claude Code, Codex and others", recall: "Look back at earlier conversations" };
  function setLook(key, value) {
    const root = document.documentElement.dataset;
    store.set(`skein-${key}`, value);
    root[key] = value;
    if (value === "jade" || value === "normal" || value === "plain") delete root[key];
    // Silk comes with the steel accent, Plain with jade, unless you picked another colour.
    if (key === "look" && value === "silk" && !root.accent) setLook("accent", "steel");
    if (key === "look" && value === "plain" && root.accent === "steel") setLook("accent", "jade");
    syncLogo();
    showTheme();
    if (panel === "settings") renderPanel();
  }
  function settingsBody() {
    const c = S.config;
    const isOllama = c.provider === "ollama", isOpen = isOllama || c.provider === "skein";
    const theme = getTheme();
    const notifyOn = store.get("skein-notify", false) && "Notification" in window && Notification.permission === "granted";
    const models = modelsCache ? (isOllama ? modelsCache.ollama.models.map((m) => m.name) : modelsCache.claude.map((m) => m.name)) : (isOllama ? ["qwen3:8b", "qwen3:4b", "qwen3:14b"] : ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"]);
    const seg = (name, value, opts) => opts.map(([v, title, sub, ic]) => `<button type="button" data-${name}="${v}" aria-pressed="${value === v}"><strong>${ic ? icon(ic) : ""}${esc(title)}</strong>${sub ? `<span>${esc(sub)}</span>` : ""}</button>`).join("");
    const sw = (id, on, label, sub, disabled) => `<div class="row-switch${disabled ? " off" : ""}"><span>${esc(label)}${sub ? `<small>${esc(sub)}</small>` : ""}</span><label class="switch"><input type="checkbox" id="${id}" ${on ? "checked" : ""}${disabled ? " disabled" : ""}><span class="track"></span><span class="sr">${esc(label)}</span></label></div>`;
    const accent = document.documentElement.dataset.accent || "jade", size = store.get("skein-size", "normal");
    const look = document.documentElement.dataset.look === "silk" ? "silk" : "plain";
    const quick = Object.entries(c.quick_commands || {});
    const safe = c.safe_folders || [];
    const off = new Set(c.disabled_tools || []);
    return `<section class="setting"><span class="lbl">Appearance</span>
        <div class="seg compact" style="--n:3" role="group" aria-label="Theme">${seg("theme", theme, [["light", "Light", "", "sun"], ["dark", "Dark", "", "moon"], ["system", "System", "", "monitor"]])}</div>
        <div class="seg compact" style="--n:2" role="group" aria-label="Background">${seg("look", look, [["silk", "Silk", "Frosted glass over silk"], ["plain", "Plain", "Flat and solid"]])}</div>
        <div class="swatches" role="group" aria-label="Accent colour">${ACCENTS.map(([k, label, col]) => `<button type="button" class="swatch" data-accent="${k}" aria-pressed="${accent === k}" title="${label}" style="--sw:${col}"><span class="sr">${label}</span></button>`).join("")}<span class="fine">Accent colour</span></div>
        <div class="seg compact" style="--n:4" role="group" aria-label="Text size">${seg("size", size, [["small", "Small"], ["normal", "Normal"], ["large", "Large"], ["larger", "Larger"]])}</div></section>
      <section class="setting"><span class="lbl">Brain</span>
        <div class="seg" style="--n:3" role="group" aria-label="Model source">${seg("provider", c.provider, [["skein", "Skein model", "Hosted, with a Skein plan"], ["ollama", "On this PC", "Free, private, via Ollama"], ["anthropic", "Claude", c.claude_from_plan ? "From your Skein plan" : "Smartest, needs an API key"]])}</div></section>
      ${c.provider === "skein" ? `<section class="setting"><p class="fine">The Skein model runs on Skein Cloud and counts against your plan's daily allowance. <a href="#" data-open-account>See your plan</a>.</p></section>` : `<section class="setting"><label class="lbl" for="modelField">Model</label>
        <div class="fs-row" style="margin:0"><input class="field" id="modelField" value="${esc(isOllama ? c.ollama_model : c.claude_model)}" list="modelList" spellcheck="false" data-setting="model"><button class="btn" type="button" data-browse-models>Browse</button></div>
        <datalist id="modelList">${models.map((m) => `<option value="${esc(m)}">`).join("")}</datalist>
        <p class="fine">${isOllama ? "Download other models with <code>ollama pull name</code> first." : "Sonnet and Haiku cost less than Opus."} Press Enter to switch.</p></section>`}
      ${isOpen ? "" : `<section class="setting"><span class="lbl">Effort</span>
        <div class="seg compact" style="--n:5" role="group" aria-label="Effort">${seg("effort", c.effort, [["low", "Low"], ["medium", "Medium"], ["high", "High"], ["xhigh", "Higher"], ["max", "Max"]])}</div>
        <p class="fine">Higher effort thinks longer and costs more.</p></section>`}
      <section class="setting">
        ${sw("setAsk", c.approvals !== "auto", "Ask before running commands or changing files")}
        ${sw("setLearn", c.learning_reviews !== false, "Learn in the background", "Every so often it looks back over the chat and updates its memory and skills. Uses a little extra model time.")}
        ${sw("setThink", c.show_thinking, "Show its reasoning", isOpen ? "For models that think, such as Qwen 3 and the Skein model. Kept above each reply." : "A summary of Claude's thinking, kept above each reply.")}
        ${sw("setWeb", c.web_tools && !isOpen, "Search and read the web", isOpen ? "Needs Claude. Open models can't search the web here." : "", isOpen)}
        ${sw("setNotify", notifyOn, "Notify me when a long reply finishes", "While this window is in the background")}
        ${sw("setUpdates", c.update_check !== false, "Check for updates", "Once a day. When there's a new version, the status bar offers to install it.")}
      </section>
      <section class="setting"><label class="lbl" for="personalityField">Personality</label>
        <select class="field" id="personalityField">${(S.personalities || ["default"]).map((n) => `<option value="${esc(n)}"${c.personality === n ? " selected" : ""}>${esc(PERSONALITY[n] ? PERSONALITY[n][0] : n)}</option>`).join("")}</select>
        <p class="fine">${esc((PERSONALITY[c.personality] || ["", ""])[1])} Applies from your next new chat.</p></section>
      <section class="setting"><label class="lbl" for="soulBox">Your instructions</label>
        <textarea class="field" id="soulBox" rows="4" maxlength="${S.soul_limit || 4000}" placeholder="Anything ${esc(BRAND.name)} should always know or do. For example: Call me Sam. I live in Leeds and use a Mac. Answer in British English.">${esc(c.soul || "")}</textarea>
        <div class="actions"><button class="btn small" type="button" data-soul-save>Save instructions</button><span class="fine" id="soulCount">${(c.soul || "").length} / ${S.soul_limit || 4000}</span></div>
        <p class="fine">Kept in <code>~/.skein/SOUL.md</code>. Applies from your next new chat.</p></section>
      <section class="setting"><span class="lbl">What it can do</span>
        ${Object.entries(S.tool_groups || {}).filter(([g]) => g !== "web").map(([g, label]) => sw(`tool-${g}`, !off.has(g), label, TOOL_NOTES[g] || "")).join("")}
        <p class="fine">Switch off anything you don't want ${esc(BRAND.name)} to use. Applies from your next new chat.</p></section>
      <section class="setting"><span class="lbl">Your commands</span>
        <p class="fine">Shortcuts for things you ask often. Type <code>/name</code> here, or in Telegram and Discord.</p>
        ${quick.length ? `<div class="quick-list">${quick.map(([n, pr]) => `<div class="req"><span class="req-who"><code>/${esc(n)}</code><small>${esc(pr)}</small></span><button class="btn ghost small" type="button" data-quick-remove="${esc(n)}">Remove</button></div>`).join("")}</div>` : ""}
        <form class="quick-add" data-quick-add><input class="field" name="name" placeholder="name, e.g. standup" maxlength="24" spellcheck="false" autocomplete="off" aria-label="Command name"><input class="field" name="prompt" placeholder="What it asks, e.g. Summarise what I worked on yesterday" maxlength="2000" aria-label="What the command asks"><button class="btn" type="submit">${icon("plus")}Add</button></form></section>
      <section class="setting"><span class="lbl">Working folder</span>
        <div class="fs-row" style="margin:0"><code class="field" style="font-family:var(--font-mono);font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(S.cwd_display)}</code><button class="btn" type="button" data-change-folder>Change…</button></div>
        <p class="fine">Each chat keeps its own folder. A new chat starts in the last one you picked.</p></section>
      <section class="setting"><span class="lbl">Safe folders</span>
        <p class="fine">Keep ${esc(BRAND.name)} to the folders you list here: it won't open, change or search files anywhere else. Leave the list empty for no limit.</p>
        ${safe.length ? `<div class="quick-list safe-list">${safe.map((f, i) => `<div class="req"><span class="req-who"><code>${esc(f)}</code></span><button class="btn ghost small" type="button" data-safe-remove="${i}">Remove</button></div>`).join("")}</div>`
          : `<p class="fine">No limit right now. ${esc(BRAND.name)} can use any file your account can.</p>`}
        <form class="safe-add" data-safe-add><input class="field" name="path" placeholder="Full path, e.g. ${esc(S.cwd || "")}" spellcheck="false" autocomplete="off" aria-label="Folder to add"><button class="btn" type="submit">${icon("plus")}Add</button></form>
        ${safe.length && S.cwd_safe === false ? `<p class="fine">Your working folder isn't one of these, so every command there will ask you first.</p>` : ""}
        <p class="fine">${esc(BRAND.name)}'s own folder (<code>${esc(S.skein_home || "~/.skein")}</code>) is always allowed. Commands and helpers are different: they can reach any folder, so this can't lock them in. Instead, one that works outside these folders always asks you first, even when ${esc(BRAND.name)} isn't asking about anything else. Think of it as a guard rail, not a locked door.</p></section>
      <details class="adv"${isOllama ? " open" : ""}><summary>${icon("chev").replace("<svg", '<svg class="chev"')}Local model (Ollama)</summary>
        <div class="two">
          <label class="setting"><span class="lbl">Ollama address</span><input class="field" id="setHost" value="${esc(c.ollama_host)}" spellcheck="false" data-setting="ollama_host"></label>
          <label class="setting"><span class="lbl">Context size</span><input class="field" id="setCtx" type="number" min="2048" max="262144" step="1024" value="${esc(c.ollama_num_ctx)}" data-setting="ollama_num_ctx"></label>
        </div>
        <p class="fine" style="margin-top:8px">A bigger context lets it read more at once but needs more memory.</p></details>
      <section class="setting"><span class="lbl">Something not working?</span>
        <div class="actions"><button class="btn" type="button" data-doctor>${icon("stethoscope")}Check my setup</button></div>
        <p class="fine">Checks your model, internet connection, Telegram and Discord, and the tools ${esc(BRAND.name)} uses. Same as <code>skein doctor</code>.</p></section>
      <p class="fine">Changes apply right away. Switching the brain or model starts a new chat. Version ${esc(S.version)}.</p>`;
  }
  async function applySetting(body, done) {
    const switching = "provider" in body || "model" in body;
    if (switching && S.running) { toast(`${BRAND.name} is busy. Stop it first.`); renderPanel(); return; }
    const hadChat = (S.items || []).length > 0;
    try {
      await api("/api/settings", body);
      await refresh();
      if (panel === "settings" || panel === "account" || panel === "model") renderPanel();
      toast(done || (switching ? `Now using ${S.config.model}.${hadChat ? " Started a new chat." : ""}` : "Saved."));
    } catch (err) { toast(err.message); if (panel === "settings") renderPanel(); }
  }

  async function renderPanel() {
    const body = $("panelBody");
    if (panel === "memory") {
      $("panelTitle").textContent = "Memory";
      body.innerHTML = `<label class="search-field">${icon("search")}<input class="field" id="memSearch" type="search" placeholder="Search memories" value="${esc(memQuery)}" aria-label="Search memories"></label><div id="memSections" style="display:grid;gap:22px">${memoryBody()}</div>`;
      const box = $("memEditBox");
      if (box) { box.focus(); box.setSelectionRange(box.value.length, box.value.length); }
    } else if (panel === "skills") {
      $("panelTitle").textContent = "Skills";
      await skillsBody(body);
    } else if (panel === "team") {
      $("panelTitle").textContent = "Team";
      if (!body.querySelector(".helper")) body.innerHTML = '<p class="empty">Checking what\'s installed…</p>';
      let t;
      try { t = await api("/api/team"); } catch (e) { body.innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
      if (panel !== "team") return;
      teamStatus = Object.fromEntries(t.helpers.map((h) => [h.key, h.installed]));
      const ready = t.helpers.filter((h) => h.installed).length;
      body.innerHTML = `<p class="sub">${esc(BRAND.name)} plans the work and these AI agents do it. Ask for something big, like <em>"have Claude build it and ChatGPT review it"</em>, and ${esc(BRAND.name)} splits up the work, hands it out and checks the results. Each one runs on this computer with your own account at that company.</p>`
        + t.helpers.map((h) => helperCard(h, t.can_open_windows)).join("")
        + `<p class="fine">${ready ? `${ready} of ${t.helpers.length} ready.` : "None installed yet."} ${esc(BRAND.name)} asks you before a helper changes any files. New helpers join from your next new chat.</p>`
        + `<div class="actions"><button class="btn ghost" type="button" data-team-refresh>${icon("retry")}Check again</button></div>`;
    } else if (panel === "connections") {
      $("panelTitle").textContent = "Connections";
      await connectionsBody(body);
    } else if (panel === "scheduled") {
      $("panelTitle").textContent = "Scheduled";
      await scheduledBody(body);
    } else if (panel === "model") {
      $("panelTitle").textContent = "Your own model";
      await modelBody(body);
    } else if (panel === "billing") {
      $("panelTitle").textContent = "Billing";
      await billingBody(body);
    } else if (panel === "account") {
      $("panelTitle").textContent = "Skein account";
      await accountBody(body);
    } else if (panel === "settings") {
      $("panelTitle").textContent = "Settings";
      body.innerHTML = settingsBody();
      if (!modelsCache) loadModels().then(() => { if (panel === "settings" && !body.contains(document.activeElement)) renderPanel(); }).catch(() => {});
    }
  }

  $("panelBody").addEventListener("input", (e) => {
    if (e.target.id === "soulBox") { $("soulCount").textContent = `${e.target.value.length} / ${S.soul_limit || 4000}`; return; }
    if (e.target.id === "memSearch") {
      memQuery = e.target.value;
      $("memSections").innerHTML = memoryBody();
    }
  });
  // Text settings apply when you leave the field or press Enter; switches at once.
  $("panelBody").addEventListener("change", async (e) => {
    const t = e.target;
    if (t.dataset.schedToggle) {
      try { schedState = await api("/api/schedule/toggle", { id: t.dataset.schedToggle, enabled: t.checked }); renderPanel(); }
      catch (err) { toast(err.message, 6000); t.checked = !t.checked; }
      return;
    }
    if (t.id === "acctClaude") { applySetting({ claude_from_plan: t.checked }, t.checked ? "Claude now comes from your Skein plan. Started a new chat." : "Claude now uses your own Anthropic account. Started a new chat."); return; }
    if (t.id === "modelAuto") { applySetting({ auto_train: t.checked }, t.checked ? "Your model will train by itself at night when there are new lessons." : "Automatic training is off."); return; }
    if (panel !== "settings") return;
    if (t.id === "personalityField") { applySetting({ personality: t.value }, `Personality: ${PERSONALITY[t.value] ? PERSONALITY[t.value][0] : t.value}. It applies from your next new chat.`); return; }
    if (t.id && t.id.startsWith("tool-")) {
      const g = t.id.slice(5);
      const off = new Set(S.config.disabled_tools || []);
      if (t.checked) off.delete(g); else off.add(g);
      applySetting({ disabled_tools: [...off] }, `${S.tool_groups[g]}: ${t.checked ? "on" : "off"}. It applies from your next new chat.`);
      return;
    }
    if (t.dataset.setting) {
      const key = t.dataset.setting;
      const value = key === "ollama_num_ctx" ? parseInt(t.value, 10) : t.value.trim();
      if (value === "" || (key === "ollama_num_ctx" && isNaN(value))) { renderPanel(); return; }
      const current = { model: S.config.provider === "ollama" ? S.config.ollama_model : S.config.claude_model, ollama_host: S.config.ollama_host, ollama_num_ctx: S.config.ollama_num_ctx }[key];
      if (value !== current) applySetting({ [key]: value });
      return;
    }
    if (t.id === "setAsk") applySetting({ approvals: t.checked ? "ask" : "auto" }, t.checked ? `${BRAND.name} will ask before acting.` : `${BRAND.name} will act without asking. You can switch back any time.`);
    else if (t.id === "setLearn") applySetting({ learning_reviews: t.checked }, t.checked ? `${BRAND.name} will learn from your chats in the background.` : "Background learning is off.");
    else if (t.id === "setThink") applySetting({ show_thinking: t.checked }, t.checked ? "Its reasoning will show above each reply." : "Reasoning hidden.");
    else if (t.id === "setUpdates") applySetting({ update_check: t.checked }, t.checked ? `${BRAND.name} will check for updates once a day.` : "Update checks are off.");
    else if (t.id === "setWeb") applySetting({ web_tools: t.checked }, t.checked ? "Web search on. It applies from your next new chat." : "Web search off. It applies from your next new chat.");
    else if (t.id === "setNotify") {
      let on = t.checked;
      if (on && "Notification" in window && Notification.permission !== "granted") {
        const perm = await Notification.requestPermission().catch(() => "denied");
        if (perm !== "granted") { on = false; t.checked = false; toast("Your browser blocked notifications for this page."); }
      }
      store.set("skein-notify", on);
      if (on) toast("You'll get a notification when a long reply finishes.");
    }
  });
  $("panelBody").addEventListener("keydown", (e) => {
    if (e.target.id === "memEditBox") {
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("panelBody").querySelector("[data-mem-save]").click(); }
      if (e.key === "Escape") { e.stopPropagation(); memEdit = null; renderPanel(); }
    }
  });
  $("panelBody").addEventListener("click", async (e) => {
    const t = e.target;
    if (t.closest("[data-bill-clear]")) { saveLimit(0); return; }
    const forget = t.closest("[data-forget]");
    if (forget) {
      try { await api("/api/memory/delete", { target: forget.dataset.forget, text: forget.dataset.text }); await refresh(); renderPanel(); }
      catch (err) { toast(err.message); }
      return;
    }
    const me = t.closest("[data-mem-edit]");
    if (me) { memEdit = { target: me.dataset.memEdit, text: me.dataset.text }; renderPanel(); return; }
    if (t.closest("[data-mem-cancel]")) { memEdit = null; renderPanel(); return; }
    if (t.closest("[data-mem-save]")) {
      const value = $("memEditBox").value.trim();
      try {
        if (value !== memEdit.text) await api("/api/memory/edit", { target: memEdit.target, old: memEdit.text, new: value });
        memEdit = null;
        await refresh();
        renderPanel();
      } catch (err) { toast(err.message); }
      return;
    }
    const cmd = t.closest("[data-copy-cmd]");
    if (cmd) { copyText(cmd.dataset.copyCmd, cmd); return; }
    const sk = t.closest("[data-skill]");
    if (sk) { skillView = { mode: "view", name: sk.dataset.skill }; renderPanel(); return; }
    if (t.closest("[data-skill-new]")) { skillView = { mode: "edit", name: null }; renderPanel(); return; }
    if (t.closest("[data-skill-edit]")) { skillView = { mode: "edit", name: skillView.name, data: skillView.data }; renderPanel(); return; }
    if (t.closest("[data-skill-back]")) {
      skillView = skillView && skillView.mode === "edit" && skillView.name ? { mode: "view", name: skillView.name } : null;
      renderPanel();
      return;
    }
    const del = t.closest("[data-skill-delete]");
    if (del) {
      const name = del.dataset.skillDelete;
      if (!(await confirmModal("Delete this skill?", `${BRAND.name} will forget how to "${name}". This can't be undone.`, "Delete", true))) return;
      try { await api("/api/skill/delete", { name }); skillView = null; await refresh(); renderPanel(); toast(`Deleted ${name}.`); }
      catch (err) { toast(err.message); }
      return;
    }
    if (t.closest("[data-team-refresh]")) { renderPanel(); return; }
    const inst = t.closest("[data-team-install]");
    if (inst) {
      try {
        const r = await api("/api/team/install", { key: inst.dataset.teamInstall });
        toast(r.ok ? "Installing in a new window. Come back and click Check again when it's done." : r.error, 6000);
      } catch (err) { toast(err.message); }
      return;
    }
    const login = t.closest("[data-team-login]");
    if (login) {
      try {
        const r = await api("/api/team/login", { key: login.dataset.teamLogin });
        toast(r.ok ? "A sign-in window opened. Follow it, then close it and click Test." : r.error, 6000);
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
    const th = t.closest("button[data-theme]");
    if (th) { setTheme(th.dataset.theme); return; }
    const lk = t.closest("button[data-look]");
    if (lk) { setLook("look", lk.dataset.look); return; }
    const ac = t.closest("button[data-accent]");
    if (ac) { setLook("accent", ac.dataset.accent); return; }
    const sz = t.closest("button[data-size]");
    if (sz) { setLook("size", sz.dataset.size); return; }
    if (t.closest("[data-soul-save]")) { applySetting({ soul: $("soulBox").value }, $("soulBox").value.trim() ? "Saved. Your instructions apply from your next new chat." : "Instructions cleared."); return; }
    const sr = t.closest("[data-safe-remove]");
    if (sr) {
      const safe = [...(S.config.safe_folders || [])];
      const [gone] = safe.splice(Number(sr.dataset.safeRemove), 1);
      applySetting({ safe_folders: safe }, safe.length ? `Removed ${gone}.` : `Removed ${gone}. No safe folders now, so there's no limit.`);
      return;
    }
    const qr = t.closest("[data-quick-remove]");
    if (qr) {
      const q = { ...(S.config.quick_commands || {}) };
      delete q[qr.dataset.quickRemove];
      applySetting({ quick_commands: q }, `Removed /${qr.dataset.quickRemove}.`);
      return;
    }
    // connections
    const gw = (name) => t.closest(`[data-gw-${name}]`);
    if (t.closest("[data-model-make]")) { modelAction("make", {}); return; }
    if (t.closest("[data-model-train]")) { modelAction("train", { base: $("modelBase")?.value || "" }); return; }
    if (t.closest("[data-model-test]")) { modelAction("train", { test: true }); return; }
    const mu = t.closest("[data-model-use]");
    if (mu) { modelAction("use", { name: mu.dataset.modelUse }); return; }
    if (t.closest("[data-doctor]")) { openDoctor(); return; }
    if (t.closest("[data-phone-on]")) { phoneAction("enable", { on: true }, "Phone app is on. Scan the square with your phone."); return; }
    if (t.closest("[data-phone-off]")) { phoneAction("enable", { on: false }, "Phone app is off. Paired phones can't connect until you turn it back on."); return; }
    if (t.closest("[data-phone-code]")) { phoneAction("code", {}); return; }
    const rmPhone = t.closest("[data-phone-remove]");
    if (rmPhone) { phoneAction("remove", { id: rmPhone.dataset.phoneRemove }, "Phone removed. It can't connect any more."); return; }
    if (t.closest("[data-gw-voice]")) { gatewayAction("voice", {}, "Setting up voice messages. This can take a few minutes."); return; }
    if (gw("allow")) { gatewayAction("allow", { code: gw("allow").dataset.gwAllow }, "Allowed. They can talk to you now."); return; }
    if (gw("deny")) { gatewayAction("deny", { code: gw("deny").dataset.gwDeny }); return; }
    if (gw("forget")) {
      const b = gw("forget");
      if (!(await confirmModal("Remove this person?", `They won't be able to talk to ${BRAND.name} any more, unless you allow them again.`, "Remove", true))) return;
      gatewayAction("forget", { platform: b.dataset.gwForget, user_id: b.dataset.user }, "Removed.");
      return;
    }
    if (gw("reconnect")) { gatewayAction("reconnect", { platform: gw("reconnect").dataset.gwReconnect }, "Reconnecting…"); return; }
    if (gw("change")) { tokenFor = gw("change").dataset.gwChange; renderPanel(); return; }
    if (gw("remove")) {
      const p = gw("remove").dataset.gwRemove;
      if (!(await confirmModal(`Disconnect ${PLATFORMS[p].name}?`, `${BRAND.name} stops answering there and forgets the token and who was allowed. Your chats stay.`, "Disconnect", true))) return;
      gatewayAction("remove", { platform: p }, `Disconnected ${PLATFORMS[p].name}.`);
      return;
    }
    // scheduled tasks
    const sc = (name) => t.closest(`[data-sched-${name}]`);
    if (sc("new")) { schedEdit = { deliver: "app" }; renderPanel(); return; }
    if (sc("summary")) { schedEdit = { kind: "summary", name: "Daily summary", when: "every day at 9pm", deliver: "app" }; renderPanel(); return; }
    if (sc("back")) { schedEdit = null; renderPanel(); return; }
    if (sc("edit")) { schedEdit = { ...(schedState.jobs.find((j) => j.id === sc("edit").dataset.schedEdit) || {}) }; renderPanel(); return; }
    if (sc("run")) {
      try { schedState = await api("/api/schedule/run", { id: sc("run").dataset.schedRun }); toast("Running it now. You'll get the result when it's done."); renderPanel(); }
      catch (err) { toast(err.message); }
      return;
    }
    if (sc("open")) { openSession(sc("open").dataset.schedOpen); return; }
    if (sc("delete")) {
      const j = schedState.jobs.find((x) => x.id === sc("delete").dataset.schedDelete);
      if (!(await confirmModal("Delete this scheduled task?", `"${j ? j.name : "It"}" won't run again. Results it already sent stay in your chats.`, "Delete", true))) return;
      try { schedState = await api("/api/schedule/delete", { id: j.id }); renderPanel(); toast("Deleted."); }
      catch (err) { toast(err.message); }
      return;
    }
    const prov = t.closest("[data-provider]");
    if (prov) {
      const want = prov.dataset.provider;
      if (want !== S.config.provider && (want !== "skein" || await skeinReady())) applySetting({ provider: want });
      return;
    }
    if (t.closest("[data-open-account]")) { e.preventDefault(); openPanel("account"); return; }
    if (t.closest("[data-acct-change]")) { acctEditing = true; renderPanel(); setTimeout(() => $("acctKey")?.focus(), 0); return; }
    if (t.closest("[data-acct-cancel]")) { acctEditing = false; renderPanel(); return; }
    if (t.closest("[data-acct-forget]")) {
      if (!(await confirmModal("Forget your Skein key?", "This computer stops using your Skein plan. Your plan itself carries on, and you can add the key again later.", "Forget key", true))) return;
      try { acctState = await api("/api/account", { forget: true }); await refresh(); renderPanel(); toast("Key forgotten."); }
      catch (err) { toast(err.message); }
      return;
    }
    const eff = t.closest("[data-effort]");
    if (eff) {
      if (eff.dataset.effort !== S.config.effort) applySetting({ effort: eff.dataset.effort }, `Effort: ${eff.textContent.trim()}.`);
      return;
    }
    if (t.closest("[data-browse-models]")) { openModelMenu(t.closest("[data-browse-models]")); return; }
    if (t.closest("[data-change-folder]")) { openFolderPicker(); return; }
  });
  $("panelBody").addEventListener("submit", async (e) => {
    const tokenFormEl = e.target.closest("[data-gw-token]");
    if (tokenFormEl) {
      e.preventDefault();
      const token = tokenFormEl.elements.token.value.trim();
      if (!token) { tokenFormEl.elements.token.focus(); return; }
      gatewayAction("token", { platform: tokenFormEl.dataset.gwToken, token }, "Saved. Connecting…");
      return;
    }
    if (e.target.id === "schedForm") {
      e.preventDefault();
      const f = e.target.elements;
      let deliver = f.deliver.value;
      if (schedEdit.deliver && schedEdit.deliver.split(":")[0] === deliver) deliver = schedEdit.deliver;  // keep the chat it was set up in
      try {
        schedState = await api("/api/schedule/save", { id: schedEdit.id || "", name: f.name.value, prompt: f.prompt.value, when: f.when.value, deliver, ...(schedEdit.kind && !schedEdit.id ? { kind: schedEdit.kind } : {}) });
        const was = schedEdit.id;
        schedEdit = null;
        renderPanel();
        toast(was ? "Saved." : "Scheduled.");
      } catch (err) { $("schedError").textContent = err.message; }
      return;
    }
    const sa = e.target.closest("[data-safe-add]");
    if (sa) {
      e.preventDefault();
      const field = sa.elements.path, path = field.value.trim();
      if (!path) { field.focus(); return; }
      // Not applySetting: a typo in the path shouldn't wipe what you typed.
      try {
        await api("/api/settings", { safe_folders: [...(S.config.safe_folders || []), path] });
        await refresh();
        renderPanel();
        toast(`Added. ${BRAND.name} will only use files in your safe folders.`);
      } catch (err) { toast(err.message, 6000); field.focus(); }
      return;
    }
    const qa = e.target.closest("[data-quick-add]");
    if (qa) {
      e.preventDefault();
      const name = qa.elements.name.value.trim().replace(/^\//, "").toLowerCase(), prompt = qa.elements.prompt.value.trim();
      if (!name || !prompt) { (name ? qa.elements.prompt : qa.elements.name).focus(); return; }
      applySetting({ quick_commands: { ...(S.config.quick_commands || {}), [name]: prompt } }, `Added /${name}.`);
      return;
    }
    const form = e.target.closest("[data-remember]");
    if (!form) return;
    e.preventDefault();
    const text = form.elements.text.value.trim();
    if (!text) return;
    try { await api("/api/memory/add", { target: form.dataset.remember, text }); await refresh(); renderPanel(); }
    catch (err) { toast(err.message); }
  });

  // =====================================================================
  // Start
  // =====================================================================
  $("paletteKbd").textContent = `${MOD} K`;
  syncLogo();
  showTheme();
  thread.classList.toggle("wrap-code", store.get("skein-wrap", false));
  $("newChat").title = `New chat (${IS_MAC ? "⌥N" : "Alt+N"})`;
  input.placeholder = BRAND.placeholder || `Message ${BRAND.name}`;
  document.title = BRAND.name;
  if (!TOKEN && IS_PHONE_LINK) {
    showPair();
    return;
  }
  if (!TOKEN) {
    thread.innerHTML = `<div class="error-card"><div><strong>Open ${esc(BRAND.name)} from its shortcut.</strong> This page needs the link that <code>skein ui</code> opens.</div></div>`;
    return;
  }
  refresh(true).then(() => { if (S) connect(); });
  input.focus();
})();
