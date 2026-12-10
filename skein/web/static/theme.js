// Applies the saved theme, chat-list state and width before the page paints (no flash).
// Dark is the default; "system" follows the computer's setting. app.js stores values as
// JSON (with quotes), so both forms are read.
(function () {
  var t = null, w = null;
  try {
    // Skein used to be called aqua: carry over what this browser kept under the old names.
    for (var i = localStorage.length - 1; i >= 0; i--) {
      var k = localStorage.key(i);
      if (k && k.indexOf("aqua-") === 0) {
        var nk = "skein-" + k.slice(5);
        if (localStorage.getItem(nk) === null) localStorage.setItem(nk, localStorage.getItem(k));
        localStorage.removeItem(k);
      }
    }
    t = localStorage.getItem("skein-theme");
    if (localStorage.getItem("skein-side") === "\"collapsed\"" || localStorage.getItem("skein-side") === "collapsed") document.documentElement.dataset.side = "collapsed";
    w = parseInt(localStorage.getItem("skein-side-w"), 10);
    // Accent colour and text size, from Settings → Appearance.
    var a = (localStorage.getItem("skein-accent") || "").replace(/"/g, "");
    var z = (localStorage.getItem("skein-size") || "").replace(/"/g, "");
    if (/^(blue|violet|amber|rose|slate|steel)$/.test(a)) document.documentElement.dataset.accent = a;
    if (/^(small|large|larger)$/.test(z)) document.documentElement.dataset.size = z;
    // The look: silk (frosted) or plain. With no choice saved, the brand's --look decides; Silk
    // brings the steel accent unless another colour was picked.
    var l = (localStorage.getItem("skein-look") || "").replace(/"/g, "");
    if (!l) l = getComputedStyle(document.documentElement).getPropertyValue("--look").trim();
    if (l === "silk") {
      document.documentElement.dataset.look = "silk";
      if (localStorage.getItem("skein-accent") === null) document.documentElement.dataset.accent = "steel";
    }
  } catch (e) {}
  if (t) t = t.replace(/"/g, "");
  if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
  else if (t !== "system") document.documentElement.dataset.theme = "dark";
  if (w >= 200 && w <= 440) document.documentElement.style.setProperty("--side-w", w + "px");
  // The browser's own bar follows the theme (app.js refines it from the brand's colours).
  var dark = document.documentElement.dataset.theme === "dark" ||
    (!document.documentElement.dataset.theme && typeof matchMedia === "function" && matchMedia("(prefers-color-scheme: dark)").matches);
  var meta = document.getElementById ? document.getElementById("themeColor") : null;
  var silk = document.documentElement.dataset.look === "silk";
  if (meta) meta.setAttribute("content", silk ? (dark ? "#0f1318" : "#c9d0d6") : (dark ? "#121715" : "#e3e2da"));
})();
