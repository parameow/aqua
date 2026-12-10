// Applies the saved Light/Dark choice before the page paints (no theme flash).
(function () {
  try {
    var t = localStorage.getItem("aqua-theme");
    if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
    if (localStorage.getItem("aqua-side") === "collapsed") document.documentElement.dataset.side = "collapsed";
  } catch (e) { /* storage blocked: follow the system */ }
})();
