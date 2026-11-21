(function () {
  // Must equal gui.plate.WELL_FORMED: a stricter copy rejects plates before the server sees them.
  var WELL_FORMED = /^(?:[A-Z]{2}[0-9]{1,2}[A-Z]{1,3}[0-9]{4}|[0-9]{2}BH[0-9]{4}[A-Z]{1,2})$/;
  var RECENT_KEY = "setu-recent-plates";
  var VERDICT_CHIP = {
    INSURED: "insured",
    EXPIRED: "expired",
    NOT_COVERED: "not-covered",
    UNINSURED: "uninsured",
    STOLEN_OR_SCRAPPED: "stolen",
    INSUFFICIENT_EVIDENCE: "insufficient"
  };
  var SOURCE_TITLE = {
    anpr: "ANPR",
    insurance: "Insurance",
    rto: "RTO",
    theft: "Theft",
    morth: "MoRTH",
    mediator: "Setu"
  };

  function canonVrn(raw) {
    return String(raw).replace(/[^0-9a-z]/gi, "").toUpperCase();
  }

  function wellFormed(canon) {
    return WELL_FORMED.test(canon);
  }

  function paintCanonical(canon) {
    var el = document.getElementById("search-canonical");
    if (!el) return;
    el.classList.remove("is-idle");
    el.replaceChildren();
    var eye = document.createElement("span");
    eye.className = "eyebrow";
    eye.textContent = "Standard plate";
    el.appendChild(eye);
    el.appendChild(document.createTextNode(" " + canon));
  }

  function clearCanonical() {
    var el = document.getElementById("search-canonical");
    if (!el) return;
    el.replaceChildren();
    el.classList.add("is-idle");
  }

  function announce(text) {
    var live = document.getElementById("search-live");
    if (!live) return;
    live.textContent = text;
  }

  function resultsRoot() {
    return document.getElementById("search-results");
  }

  function cloneTemplate(id) {
    var tpl = document.getElementById(id);
    if (!tpl) return null;
    return tpl.content.cloneNode(true);
  }

  function fillSlot(root, name, text) {
    root.querySelectorAll("[data-slot='" + name + "']").forEach(function (node) {
      node.textContent = text;
    });
  }

  function stripExisting() {
    document.querySelectorAll("main [data-role='source-strip']").forEach(function (node) {
      node.remove();
    });
  }

  function chipFromPalette(state) {
    var palette = document.getElementById("chip-palette");
    if (!palette) return null;
    var match = palette.querySelector('[data-source-state="' + state + '"]');
    if (!match) return null;
    return match.cloneNode(true);
  }

  function renderStrip(sources) {
    stripExisting();
    var row = document.createElement("div");
    row.className = "chip-row";
    row.setAttribute("data-role", "source-strip");
    row.setAttribute("aria-label", "Source strip");
    (sources || []).forEach(function (item) {
      var chip = chipFromPalette(item.state || "pending");
      if (!chip) return;
      var name = chip.querySelector(".source-chip__name");
      if (name) {
        var key = String(item.source_id || "").toLowerCase();
        name.textContent = SOURCE_TITLE[key] || String(item.source_id || "").toUpperCase();
      }
      var latency = chip.querySelector(".source-chip__latency");
      if (item.latency_ms == null) {
        if (latency) latency.remove();
      } else if (latency) {
        latency.textContent = item.latency_ms + " ms";
      } else {
        var late = document.createElement("span");
        late.className = "source-chip__latency tnum";
        late.textContent = item.latency_ms + " ms";
        chip.appendChild(late);
      }
      row.appendChild(chip);
    });
    var results = resultsRoot();
    if (results && results.parentNode) {
      results.parentNode.insertBefore(row, results);
    }
  }

  function showLoading() {
    var root = resultsRoot();
    if (!root) return;
    stripExisting();
    root.replaceChildren();
    var frag = cloneTemplate("tpl-loading");
    if (frag) root.appendChild(frag);
    root.setAttribute("aria-busy", "true");
    announce("Querying five registries");
  }

  function showIdle() {
    var root = resultsRoot();
    if (!root) return;
    stripExisting();
    root.replaceChildren();
    var frag = cloneTemplate("tpl-idle");
    if (frag) root.appendChild(frag);
    root.removeAttribute("aria-busy");
    announce("Search cleared");
  }

  function unavailableSource(doc) {
    var sources = doc && Array.isArray(doc.sources) ? doc.sources : [];
    var silent = sources.find(function (item) {
      return item && item.state === "no-response";
    });
    var key = silent && silent.source_id ? String(silent.source_id).toLowerCase() : "mediator";
    return SOURCE_TITLE[key] || key.toUpperCase();
  }

  function showMalformed() {
    var root = resultsRoot();
    if (!root) return;
    stripExisting();
    root.replaceChildren();
    var frag = cloneTemplate("tpl-malformed");
    if (frag) root.appendChild(frag);
    root.removeAttribute("aria-busy");
    announce("The plate is not well-formed");
  }

  function verdictChip(verdict) {
    var status = VERDICT_CHIP[verdict];
    var palette = document.getElementById("verdict-palette");
    if (!status || !palette) return null;
    var match = palette.querySelector('[data-status="' + status + '"]');
    return match ? match.cloneNode(true) : null;
  }

  function showDocument(doc, attemptedQuery) {
    var root = resultsRoot();
    if (!root) return;
    root.removeAttribute("aria-busy");
    var kind = doc.kind;
    var canon = doc.canonical || "";
    if (doc.sources) renderStrip(doc.sources);
    else stripExisting();
    root.replaceChildren();
    if (kind === "not_found") {
      var missing = cloneTemplate("tpl-not-found");
      if (missing) {
        fillSlot(missing, "canonical", canon);
        var traceLink = missing.querySelector('[data-slot="trace-link"]');
        if (traceLink) traceLink.setAttribute("href", "/trace/" + encodeURIComponent(canon));
        root.appendChild(missing);
      }
      announce("No registry knows " + canon);
      return;
    }
    if (kind === "mapping_review") {
      var review = cloneTemplate("tpl-mapping-review");
      if (review) root.appendChild(review);
      var detail = root.querySelector("p");
      if (detail && doc.message) detail.textContent = doc.message;
      announce("Mapping review incomplete");
      return;
    }
    if (kind === "unavailable") {
      var silent = cloneTemplate("tpl-unavailable");
      if (silent) root.appendChild(silent);
      var sourceTitle = unavailableSource(doc);
      var heading = root.querySelector("h2");
      var retry = root.querySelector("a.btn");
      if (heading) heading.textContent = sourceTitle + " did not respond";
      if (retry) retry.href = "/search?q=" + encodeURIComponent(attemptedQuery || canon);
      announce(sourceTitle + " did not respond");
      return;
    }
    if (kind === "found") {
      remember(canon);
      announce(canon + " loaded");
      window.location.assign("/vehicle/" + encodeURIComponent(canon));
      return;
    }
    var err = cloneTemplate("tpl-error");
    if (err) root.appendChild(err);
    announce("Search could not run");
  }

  function remember(canon) {
    var items = [];
    try {
      items = JSON.parse(localStorage.getItem(RECENT_KEY) || "[]");
    } catch (e) {
      items = [];
    }
    if (!Array.isArray(items)) items = [];
    items = items.filter(function (item) { return item !== canon; });
    items.unshift(canon);
    items = items.slice(0, 5);
    try {
      localStorage.setItem(RECENT_KEY, JSON.stringify(items));
    } catch (e) {}
    renderRecent(items);
  }

  function renderRecent(items) {
    var section = document.getElementById("recent-searches");
    var list = section && section.querySelector(".recent__list");
    if (!section || !list) return;
    list.replaceChildren();
    if (!items.length) {
      section.hidden = true;
      return;
    }
    section.hidden = false;
    items.forEach(function (canon) {
      var li = document.createElement("li");
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn--ghost recent__item tnum";
      btn.textContent = canon;
      btn.addEventListener("click", function () {
        var input = document.getElementById("plate");
        if (input) input.value = canon;
        paintCanonical(canon);
        runSearch(canon);
      });
      li.appendChild(btn);
      list.appendChild(li);
    });
  }

  function runSearch(raw) {
    var canon = canonVrn(raw);
    paintCanonical(canon);
    if (!wellFormed(canon)) {
      showMalformed();
      return;
    }
    showLoading();
    fetch("/api/search?q=" + encodeURIComponent(raw))
      .then(function (response) {
        if (response.status === 401) {
          window.location.assign("/login?next=/search");
          return null;
        }
        return response.json().then(function (body) {
          return { ok: response.ok, body: body };
        });
      })
      .then(function (result) {
        if (!result) return;
        if (result.body && result.body.kind === "malformed") {
          showMalformed();
          return;
        }
        showDocument(result.body, raw);
      })
      .catch(function () {
        showDocument({ kind: "unavailable", canonical: canon }, raw);
      });
  }

  function boot() {
    var form = document.getElementById("search-form");
    var input = document.getElementById("plate");
    if (!form || !input) return;
    input.addEventListener("input", function () {
      var canon = canonVrn(input.value);
      if (canon) {
        paintCanonical(canon);
      } else {
        clearCanonical();
        showIdle();
      }
    });
    form.addEventListener("submit", function (event) {
      if (event.submitter && event.submitter.getAttribute("formaction") === "/context") return;
      event.preventDefault();
      runSearch(input.value);
    });
    try {
      renderRecent(JSON.parse(localStorage.getItem(RECENT_KEY) || "[]"));
    } catch (e) {}
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
