(function () {
  var KEY = "theme";

  function current() {
    var t = document.documentElement.dataset.theme;
    if (t === "light" || t === "dark") return t;
    return matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }

  function syncToggle() {
    var btn = document.querySelector(".theme-toggle");
    if (!btn) return;
    var next = current() === "dark" ? "light" : "dark";
    btn.setAttribute("aria-label", "Switch to " + next + " theme");
    btn.setAttribute("data-offers", next);
  }

  function setTheme(next) {
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem(KEY, next);
    } catch (e) {}
    syncToggle();
  }

  document.addEventListener("click", function (event) {
    var btn = event.target.closest && event.target.closest(".theme-toggle");
    if (!btn) return;
    setTheme(current() === "dark" ? "light" : "dark");
  });

  document.addEventListener("DOMContentLoaded", syncToggle);
  syncToggle();
})();
