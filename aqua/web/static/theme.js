// Applies the saved theme, chat-list state and width before the page paints (no flash).
// Dark is the default; "system" follows the computer's setting. app.js stores values as
// JSON (with quotes), so both forms are read.
(function () {
  var t = null, w = null;
  try {
    t = localStorage.getItem("aqua-theme");
    if (localStorage.getItem("aqua-side") === "\"collapsed\"" || localStorage.getItem("aqua-side") === "collapsed") document.documentElement.dataset.side = "collapsed";
    w = parseInt(localStorage.getItem("aqua-side-w"), 10);
  } catch (e) {}
  if (t) t = t.replace(/"/g, "");
  if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
  else if (t !== "system") document.documentElement.dataset.theme = "dark";
  if (w >= 200 && w <= 440) document.documentElement.style.setProperty("--side-w", w + "px");
})();
