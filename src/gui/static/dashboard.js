(function () {
  async function loadEvidence(panel) {
    if (panel.dataset.loaded === "true" || panel.dataset.loading === "true") return;
    var url = panel.dataset.evidenceUrl;
    var status = panel.querySelector("[data-role='evidence-status']");
    var output = panel.querySelector(".evidence-json");
    if (!url || !status || !output) return;
    panel.dataset.loading = "true";
    status.textContent = "Loading the complete evidence record…";
    output.hidden = true;
    try {
      var response = await fetch(url, { headers: { Accept: "application/json" } });
      var document = await response.json();
      if (!response.ok) throw new Error(document.message || "Evidence could not load.");
      output.textContent = JSON.stringify(document, null, 2);
      output.hidden = false;
      status.textContent = "Complete evidence record loaded.";
      panel.dataset.loaded = "true";
    } catch (error) {
      status.textContent = error instanceof Error ? error.message : "Evidence could not load.";
    } finally {
      delete panel.dataset.loading;
    }
  }

  document.addEventListener("toggle", function (event) {
    var panel = event.target.closest && event.target.closest("details[data-evidence-url]");
    if (panel && panel.open) loadEvidence(panel);
  }, true);
})();
