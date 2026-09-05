(function () {
  function busy() {
    var status = document.getElementById("navigation-busy");
    if (status) status.hidden = false;
  }

  function idle() {
    var status = document.getElementById("navigation-busy");
    if (status) status.hidden = true;
  }

  document.addEventListener("submit", function (event) {
    if (event.defaultPrevented) return;
    var message = event.target.dataset && event.target.dataset.confirm;
    if (message && !window.confirm(message)) {
      event.preventDefault();
      return;
    }
    busy();
  });

  document.addEventListener("click", function (event) {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    var link = event.target.closest && event.target.closest("a[href]");
    if (!link || link.target === "_blank" || link.hasAttribute("download")) return;
    var next = new URL(link.href, window.location.href);
    if (next.origin !== window.location.origin) return;
    var current = new URL(window.location.href);
    if (next.pathname === current.pathname && next.search === current.search && next.hash) return;
    busy();
  });

  window.addEventListener("pageshow", function (event) {
    if (event.persisted) idle();
  });

  function placeProvenance(event) {
    var provenance = event.target.closest && event.target.closest(".prov");
    if (!provenance || window.matchMedia("(max-width: 768px)").matches) return;
    provenance.classList.remove("is-above", "is-left");
    window.requestAnimationFrame(function () {
      var tip = provenance.querySelector(".prov__tip");
      if (!tip) return;
      var bounds = tip.getBoundingClientRect();
      if (bounds.right > window.innerWidth - 8) {
        provenance.classList.add("is-left");
      }
      if (bounds.bottom > window.innerHeight - 8) {
        provenance.classList.add("is-above");
      }
    });
  }

  document.addEventListener("focusin", placeProvenance);
  document.addEventListener("pointerover", placeProvenance);
})();
