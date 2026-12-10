// Applies the saved theme before the page paints (no flash). Dark is the default;
// "system" follows the computer's setting.
(function () {
  var t = null;
  try {
    t = localStorage.getItem("aqua-theme");
    if (localStorage.getItem("aqua-side") === "collapsed") document.documentElement.dataset.side = "collapsed";
  } catch (e) { /* storage blocked */ }
  if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
  else if (t !== "system") document.documentElement.dataset.theme = "dark";
})();
