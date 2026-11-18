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

  function placePopup(event) {
    var popup = event.target.closest && event.target.closest(".prov, .definition-help");
    if (!popup && event.target.closest) {
      var term = event.target.closest(".definition-term");
      popup = term && term.querySelector(".definition-help");
    }
    if (!popup || window.matchMedia("(max-width: 768px)").matches) return;
    popup.classList.remove("is-above", "is-left");
    window.requestAnimationFrame(function () {
      var tip = popup.querySelector(".prov__tip, .definition-help__card");
      if (!tip) return;
      var bounds = tip.getBoundingClientRect();
      if (bounds.right > window.innerWidth - 8) {
        popup.classList.add("is-left");
      }
      if (bounds.bottom > window.innerHeight - 8) {
        popup.classList.add("is-above");
      }
    });
  }

  function closeDefinitionHelp(except) {
    document.querySelectorAll(".definition-help.is-open").forEach(function (help) {
      if (help === except) return;
      help.classList.remove("is-open");
      var button = help.querySelector(".definition-help__trigger");
      if (button) button.setAttribute("aria-expanded", "false");
    });
  }

  document.addEventListener("click", function (event) {
    var trigger = event.target.closest && event.target.closest(".definition-help__trigger");
    if (!trigger) {
      closeDefinitionHelp(null);
      return;
    }
    var help = trigger.closest(".definition-help");
    if (!help) return;
    var opening = !help.classList.contains("is-open");
    closeDefinitionHelp(help);
    help.classList.toggle("is-open", opening);
    help.classList.toggle("is-dismissed", !opening);
    trigger.setAttribute("aria-expanded", opening ? "true" : "false");
    placePopup(event);
  });

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape") return;
    document.querySelectorAll(".definition-help").forEach(function (help) {
      var wasOpen = help.classList.contains("is-open") || help.matches(":hover");
      help.classList.remove("is-open");
      help.classList.toggle("is-dismissed", wasOpen);
      var trigger = help.querySelector(".definition-help__trigger");
      if (trigger) trigger.setAttribute("aria-expanded", "false");
    });
  });

  document.addEventListener("focusout", function (event) {
    var help = event.target.closest && event.target.closest(".definition-help");
    if (!help || (event.relatedTarget && help.contains(event.relatedTarget))) return;
    help.classList.remove("is-open", "is-dismissed");
    var trigger = help.querySelector(".definition-help__trigger");
    if (trigger) trigger.setAttribute("aria-expanded", "false");
  });

  document.addEventListener("pointerout", function (event) {
    var help = event.target.closest && event.target.closest(".definition-help");
    if (!help || (event.relatedTarget && help.contains(event.relatedTarget))) return;
    if (help.contains(document.activeElement)) return;
    help.classList.remove("is-dismissed");
  });

  document.addEventListener("focusin", placePopup);
  document.addEventListener("pointerover", placePopup);

  /* Phone and tablet: the rail folds into one menu sheet. Escape, a chosen
     destination or a return to desktop width closes it; focus goes back to the
     button that opened it. */
  var menu = document.querySelector(".rail__menu");
  var rail = menu && menu.closest(".rail");
  var main = document.getElementById("main-content");
  function setMenu(open, restoreFocus) {
    if (!menu || !rail) return;
    rail.classList.toggle("is-open", open);
    if (main) main.inert = open;
    document.documentElement.classList.toggle("nav-open", open);
    menu.setAttribute("aria-expanded", open ? "true" : "false");
    if (!open && restoreFocus) menu.focus();
    if (open) {
      var current = rail.querySelector(".rail__link[aria-current='page']") || rail.querySelector(".rail__link");
      if (current) current.focus();
    }
  }
  if (menu) {
    menu.addEventListener("click", function () {
      setMenu(menu.getAttribute("aria-expanded") !== "true", true);
    });
    rail.addEventListener("click", function (event) {
      if (event.target.closest && event.target.closest(".rail__link")) setMenu(false, false);
    });
    document.addEventListener("keydown", function (event) {
      if (menu.getAttribute("aria-expanded") !== "true") return;
      if (event.key === "Escape") setMenu(false, true);
      if (event.key === "Tab") {
        var targets = Array.from(rail.querySelectorAll('a[href],button:not([disabled]),input:not([disabled])')).filter(function (e) { return e.getClientRects().length; });
        var first = targets[0], last = targets[targets.length - 1];
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
      }
    });
    window.matchMedia("(min-width: 961px)").addEventListener("change", function (query) {
      if (query.matches) setMenu(false, false);
    });
  }

  /* "/" jumps to the quick plate check from anywhere that is not already a text
     field, the way most search-led tools do. On a phone the field sits in the
     closed menu sheet, so the shortcut opens the sheet first. */
  var lookup = document.getElementById("rail-plate");
  if (lookup) {
    document.addEventListener("keydown", function (event) {
      if (event.key !== "/" || event.defaultPrevented) return;
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      var target = event.target;
      var typing = target && target.closest &&
        target.closest("input, textarea, select, [contenteditable]");
      if (typing) return;
      event.preventDefault();
      if (menu && menu.getAttribute("aria-expanded") !== "true" && !lookup.getClientRects().length) {
        setMenu(true, false);
      }
      lookup.focus();
      lookup.select();
    });
  }
})();
