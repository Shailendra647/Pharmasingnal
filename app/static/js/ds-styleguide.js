/* Sample charts and the theme buttons for the design-system page.
 *
 * This lived in an inline <script> until the Content-Security-Policy forbade
 * inline script; the code is unchanged, only served from a file (script-src
 * 'self'). The styleguide is the only page that renders sample data. */
(function () {
  "use strict";
  var quarters = ["Q1", "Q2", "Q3", "Q4", "Q5", "Q6"];

  window.DS.chart.line(document.getElementById("chart-line"), {
    points: [
      { x: quarters[0], y: 1.02 },
      { x: quarters[1], y: 1.18 },
      { x: quarters[2], y: 1.31 },
      { x: quarters[3], y: 0.96 },
      { x: quarters[4], y: 1.44 },
      { x: quarters[5], y: 1.52 }
    ],
    yLabel: "PRR",
    xLabel: "Quarter",
    refs: [{ value: 2, label: "screening threshold 2" }, { value: 1, label: "no difference 1" }],
    caption: "Sample line chart."
  });

  window.DS.chart.bars(document.getElementById("chart-bars"), {
    bars: [
      { x: quarters[0], y: 18 },
      { x: quarters[1], y: 26 },
      { x: quarters[2], y: 31 },
      { x: quarters[3], y: 2, hollow: true },
      { x: quarters[4], y: 44 },
      { x: quarters[5], y: 51 }
    ],
    overlay: [
      { x: quarters[0], y: 1.0 },
      { x: quarters[1], y: 1.2 },
      { x: quarters[2], y: 1.3 },
      { x: quarters[3], y: 0.9 },
      { x: quarters[4], y: 1.4 },
      { x: quarters[5], y: 1.5 }
    ],
    yLabel: "Cases",
    xLabel: "Quarter",
    caption: "Sample bars. Hollow bar marks a quarter below the case floor; the line is the per-quarter ratio."
  });

  window.DS.chart.forest(document.getElementById("chart-forest"), {
    rows: [
      { label: "All suspect drugs", estimate: 1.42, lo: 1.28, hi: 1.58 },
      { label: "Primary suspect only", estimate: 1.61, lo: 1.33, hi: 1.94 },
      { label: "Excluding co-reported drug", estimate: 1.12, lo: 0.94, hi: 1.33, hollow: true }
    ],
    caption: "Sample forest plot.",
    xLabel: "PRR (log scale)"
  });

  window.DS.chart.smallMultiples(document.getElementById("chart-multiples"), {
    panels: [
      {
        title: "REACTION Y",
        bars: [{ x: "Q1", y: 12 }, { x: "Q2", y: 18 }, { x: "Q3", y: 9 }],
        xLabel: "Quarter",
        yLabel: "Cases"
      },
      {
        title: "REACTION Z",
        bars: [{ x: "Q1", y: 4 }, { x: "Q2", y: 2, hollow: true }, { x: "Q3", y: 7 }],
        xLabel: "Quarter"
      }
    ],
    caption: "Sample small multiples."
  });

  window.DS.chart.sparkline(document.getElementById("spark-a"), { values: [12, 18, 9, 14, 22] });
  window.DS.chart.sparkline(document.getElementById("spark-b"), { values: [4, 2, 7, 9, 6] });
  window.DS.chart.sparkline(document.getElementById("spark-c"), { values: [1, 1, 0, 2, 1] });
  window.DS.chart.sparkline(document.getElementById("spark-demo"), { values: [3, 5, 4, 8, 6, 9] });

  document.querySelectorAll("[data-theme-set]").forEach(function (button) {
    button.addEventListener("click", function () {
      var value = button.getAttribute("data-theme-set");
      if (value === "system") {
        document.documentElement.removeAttribute("data-theme");
      } else {
        document.documentElement.setAttribute("data-theme", value);
      }
      document.querySelectorAll("[data-theme-set]").forEach(function (other) {
        other.setAttribute("aria-pressed", other === button ? "true" : "false");
      });
    });
  });
})();
