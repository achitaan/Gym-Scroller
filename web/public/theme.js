// Runs before first paint so the page never flashes the wrong theme. Kept external so the CSP can forbid inline scripts.
(function () {
  var media = matchMedia("(prefers-color-scheme: dark)");
  function apply() {
    var choice = null;
    try { choice = localStorage.getItem("sa:theme"); } catch (e) { /* storage blocked: follow the system */ }
    var theme = choice === "light" || choice === "dark" ? choice : media.matches ? "dark" : "light";
    if (document.documentElement.dataset.theme === theme) return;
    document.documentElement.dataset.theme = theme;
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = theme === "dark" ? "#0e100f" : "#f3f4f2";
    dispatchEvent(new Event("sa:theme"));
  }
  apply();
  media.addEventListener("change", apply);
  addEventListener("sa:theme-choice", apply);
})();
