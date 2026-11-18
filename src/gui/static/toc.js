/* "On this page" for long screens. A template drops one empty
   <nav data-jumpbar hidden> where the links belong; this fills it from the page's
   own second-level headings, so the list can never drift from the sections that are
   actually there (a section that is absent, collapsed or still loading is simply
   not listed). Without script the page is unchanged: the jump bar is a shortcut,
   never the only way to a section. */
(function () {
  var MIN_SECTIONS = 3;
  var MAX_LABEL = 44;

  function slug(text, taken) {
    var base = text.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40) || "section";
    var candidate = "sec-" + base;
    var n = 2;
    while (taken.has(candidate) || document.getElementById(candidate)) {
      candidate = "sec-" + base + "-" + n++;
    }
    taken.add(candidate);
    return candidate;
  }

  function label(heading) {
    var text = heading.textContent.replace(/\s+/g, " ").trim();
    return text.length > MAX_LABEL ? text.slice(0, MAX_LABEL - 1).trimEnd() + "…" : text;
  }

  function build(bar) {
    var scope = bar.closest("main") || document;
    var taken = new Set();
    /* A state box (empty, unavailable, error, loading) is content inside a section,
       not a section: its heading says what happened, so it is never a destination. */
    var STATE_BOX = "[class^='state-'], [class*=' state-'], .notice";
    var headings = Array.from(scope.querySelectorAll("h2")).filter(function (h) {
      return !h.closest("template") && !h.closest("nav") && !h.closest(STATE_BOX) &&
        h.getClientRects().length > 0;
    });
    if (headings.length < MIN_SECTIONS) return;

    var fragment = document.createDocumentFragment();
    var heading = document.createElement("span");
    heading.className = "jumpbar__label";
    heading.textContent = bar.dataset.label || "On this page";
    fragment.appendChild(heading);

    headings.forEach(function (h) {
      if (!h.id) h.id = slug(h.textContent, taken);
      var link = document.createElement("a");
      link.className = "jumpbar__link";
      link.href = "#" + h.id;
      link.textContent = label(h);
      fragment.appendChild(link);
    });

    bar.appendChild(fragment);
    bar.hidden = false;
  }

  function init() {
    document.querySelectorAll("[data-jumpbar]").forEach(build);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
