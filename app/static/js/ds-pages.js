/* ==========================================================================
   PharmaSignal — page charts (Phase 3)
   --------------------------------------------------------------------------
   Pages declare their data in the markup (data-* JSON) and this file hands it
   to the shared chart module. No query strings, no numbers invented here: the
   server writes what it read from the database.
   ========================================================================== */
(function () {
  "use strict";

  function readJSON(node, name) {
    try {
      return JSON.parse(node.getAttribute(name) || "[]");
    } catch (error) {
      return [];
    }
  }

  function initVolume() {
    var node = document.getElementById("drug-volume");
    if (!node || !window.DS || !window.DS.chart) return;
    var points = readJSON(node, "data-points");
    if (!points.length) {
      node.textContent = "No quarterly reports recorded for this drug.";
      return;
    }
    var total = points.reduce(function (sum, point) {
      return sum + Number(point.cases || 0);
    }, 0);
    var peak = points.reduce(function (best, point) {
      return Number(point.cases) > Number(best.cases) ? point : best;
    }, points[0]);
    window.DS.chart.bars(node, {
      bars: points.map(function (point) {
        return { x: point.quarter, y: Number(point.cases) };
      }),
      yLabel: "Reports",
      xLabel: "Quarter",
      caption: "Reports naming this drug, per quarter.",
      summary:
        total.toLocaleString("en-US") +
        " reports across " +
        points.length +
        " quarters; the highest quarter is " +
        peak.quarter +
        " with " +
        Number(peak.cases).toLocaleString("en-US") +
        "."
    });
  }

  function initRows() {
    if (!window.DS || !window.DS.chart) return;
    document.querySelectorAll(".ds-ci[data-estimate]").forEach(function (node) {
      window.DS.chart.miniForest(node, {
        estimate: Number(node.getAttribute("data-estimate")),
        lo: Number(node.getAttribute("data-lo")),
        hi: Number(node.getAttribute("data-hi")),
        summary: node.getAttribute("data-summary") || undefined
      });
    });
    document.querySelectorAll(".ds-spark[data-values]").forEach(function (node) {
      window.DS.chart.sparkline(node, {
        values: readJSON(node, "data-values"),
        summary: node.getAttribute("data-summary") || undefined
      });
    });
  }


  function initSignal() {
    if (!window.DS || !window.DS.chart) return;

    var forest = document.getElementById("signal-forest");
    if (forest) {
      var rows = readJSON(forest, "data-rows");
      if (rows.length) {
        window.DS.chart.forest(forest, {
          rows: rows,
          xLabel: "Ratio (log scale)",
          refs: [
            { value: 1, label: "1 (no difference)" },
            { value: 2, label: "2 (screen)" }
          ],
          caption: "PRR and ROR with 95% confidence intervals, all-suspect and primary-suspect."
        });
      } else {
        forest.textContent = "No interval is stored for this pair.";
      }
    }

    var quarterly = document.getElementById("signal-quarterly");
    if (quarterly) {
      var quarters = readJSON(quarterly, "data-quarters");
      if (quarters.length) {
        window.DS.chart.quarterly(quarterly, {
          quarters: quarters,
          cases: readJSON(quarterly, "data-cases"),
          prr: readJSON(quarterly, "data-prr"),
          pooled: Number(quarterly.getAttribute("data-pooled")),
          floor: Number(quarterly.getAttribute("data-floor") || 3),
          xLabel: "Quarter",
          yLabel: "Cases",
          caption: "Cases per quarter above; the pair's quarterly PRR below, on the same axis."
        });
      } else {
        quarterly.textContent = "No quarterly history is stored for this pair.";
      }
    }

    // Any copy button names its source: "Copy citation" and "Copy BibTeX"
    // share this, so the label it resets to is the one it started with.
    var copiers = document.querySelectorAll("button[data-target]");
    Array.prototype.forEach.call(copiers, function (button) {
      if (!navigator.clipboard) return;
      var label = button.textContent;
      button.addEventListener("click", function () {
        var target = document.getElementById(button.getAttribute("data-target"));
        if (!target) return;
        navigator.clipboard.writeText(target.textContent.trim()).then(function () {
          button.textContent = "Copied";
          window.setTimeout(function () { button.textContent = label; }, 2000);
        }).catch(function () {
          button.textContent = "Copy failed";
        });
      });
    });
  }

  // A stored dossier's permalink is its print view: the button opens the same
  // dialog as Ctrl+P, and ?print=1 (the panel's "Print / PDF" link) opens it
  // as soon as the page has rendered.
  function initDossierPrint() {
    var button = document.getElementById("btn-print-dossier");
    if (button) {
      button.addEventListener("click", function () { window.print(); });
    }
    if (typeof window.URLSearchParams === "function") {
      var params = new URLSearchParams(window.location.search);
      if (params.get("print") === "1") {
        window.addEventListener("load", function () { window.print(); });
      }
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    initVolume();
    initRows();
    initSignal();
    initDossierPrint();
  });
})();
