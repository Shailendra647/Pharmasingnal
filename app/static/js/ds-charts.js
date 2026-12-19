/* ==========================================================================
   PharmaSignal — shared chart module (Phase 2)
   --------------------------------------------------------------------------
   Hand-written SVG. No charting library, no build step, no CDN: this file is
   a plain script that exposes `window.DS.chart`.

   Contract for every chart:
     * nice 1/2/5 x 10^n ticks, axis labelled with its unit;
     * light horizontal rules only, direct labels instead of a legend;
     * reference lines (1, 2 ...) drawn and annotated, dashed;
     * colours come from CSS classes, never from inline hex values;
     * each chart carries an accessible text summary and a "view as table"
       toggle built from the same numbers that were plotted;
     * the same numbers are the only source of the drawing - nothing is
       estimated or invented.

   API
     DS.chart.line(container, {points, caption, summary, yLabel, refs, yMin, yMax})
     DS.chart.bars(container, {bars, overlay, caption, summary, yLabel, refs})
     DS.chart.forest(container, {rows, caption, summary, xLabel, refs})
     DS.chart.sparkline(container, {values, summary})
     DS.chart.smallMultiples(container, {panels, caption, summary, yLabel, yMax})
     DS.chart.niceTicks(min, max, count)
     DS.chart.format(value, digits)
   ========================================================================== */
(function () {
  "use strict";

  var SVG_NS = "http://www.w3.org/2000/svg";
  var uid = 0;

  function nextId(prefix) {
    uid += 1;
    return (prefix || "ds") + "-" + uid;
  }

  function svgEl(name, attrs) {
    var node = document.createElementNS(SVG_NS, name);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        if (attrs[key] !== undefined && attrs[key] !== null) {
          node.setAttribute(key, String(attrs[key]));
        }
      });
    }
    return node;
  }

  function htmlEl(name, className, text) {
    var node = document.createElement(name);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  /* --- numbers --------------------------------------------------------- */

  function format(value, digits) {
    if (value === null || value === undefined || value === "") return "–";
    var n = Number(value);
    if (!isFinite(n)) return "–";
    var d = digits === undefined ? autoDigits(n) : digits;
    return n.toLocaleString("en-US", {
      minimumFractionDigits: d,
      maximumFractionDigits: d
    });
  }

  function autoDigits(n) {
    var abs = Math.abs(n);
    if (abs >= 1000) return 0;
    if (abs >= 100) return 1;
    return 2;
  }

  /** Nice tick values: steps of 1, 2 or 5 x 10^n covering [min, max]. */
  function niceTicks(min, max, count) {
    var want = Math.max(2, count || 4);
    var lo = Number(min);
    var hi = Number(max);
    if (!isFinite(lo) || !isFinite(hi) || hi === lo) {
      lo = isFinite(lo) ? lo : 0;
      hi = lo + 1;
    }
    var span = hi - lo;
    var raw = span / want;
    var magnitude = Math.pow(10, Math.floor(Math.log(raw) / Math.LN10));
    var normalised = raw / magnitude;
    var step = (normalised <= 1 ? 1 : normalised <= 2 ? 2 : normalised <= 5 ? 5 : 10) * magnitude;
    var first = Math.ceil(lo / step) * step;
    var ticks = [];
    for (var v = first; v <= hi + step * 1e-9; v += step) {
      ticks.push(Number(v.toFixed(10)));
    }
    if (ticks.length < 2) ticks = [lo, hi];
    return ticks;
  }

  function measureText(text, size) {
    var probe = document.getElementById("ds-measure-probe");
    if (!probe) {
      probe = svgEl("svg", { id: "ds-measure-probe", width: 0, height: 0 });
      probe.setAttribute("aria-hidden", "true");
      probe.style.position = "absolute";
      probe.style.left = "-9999px";
      document.body.appendChild(probe);
    }
    var node = svgEl("text", { x: 0, y: 0, "font-size": size || 11 });
    node.textContent = text;
    probe.appendChild(node);
    var width = 0;
    try {
      width = node.getComputedTextLength();
    } catch (err) {
      width = String(text).length * 6;
    }
    probe.removeChild(node);
    return width;
  }

  /* --- frame ----------------------------------------------------------- */

  function figure(container, options) {
    container.innerHTML = "";
    var capId = nextId("cap");
    var fig = htmlEl("figure", "ds-chart__figure");
    var mount = htmlEl("div", "ds-chart__plot");
    var caption = htmlEl("figcaption", "ds-chart__caption");
    caption.id = capId;
    if (options.caption) {
      caption.appendChild(htmlEl("strong", null, options.caption + " "));
    }
    caption.appendChild(document.createTextNode(options.summary || ""));
    fig.appendChild(mount);
    fig.appendChild(caption);
    container.appendChild(fig);
    container.classList.add("ds-chart", "ds-reveal");
    return { figure: fig, mount: mount, caption: caption, capId: capId };
  }

  function newSvg(mount, capId, ariaLabel, height) {
    var svg = svgEl("svg", {
      viewBox: "0 0 " + (mount.width || 640) + " " + height,
      role: "img",
      "aria-labelledby": capId,
      focusable: "false"
    });
    if (ariaLabel) svg.appendChild(svgEl("title", null)).textContent = ariaLabel;
    svg.setAttribute("preserveAspectRatio", "xMidYMid meet");
    svg.style.maxWidth = "100%";
    mount.appendChild(svg);
    return svg;
  }

  function tableToggle(mount, headers, rows) {
    var details = htmlEl("details", "ds-chart__table");
    details.appendChild(htmlEl("summary", null, "View as table"));
    var wrap = htmlEl("div", "ds-table-wrap");
    var table = htmlEl("table", "ds-table ds-table--compact");
    // A data table needs a name: without a caption the toggle opened an
    // anonymous table for screen readers.
    table.appendChild(htmlEl("caption", "ds-visually-hidden",
      "The same values as the chart, as a table"));
    var thead = htmlEl("thead");
    var headRow = htmlEl("tr");
    headers.forEach(function (label, index) {
      var th = htmlEl("th", index === 0 ? null : "num", label);
      th.setAttribute("scope", "col");
      headRow.appendChild(th);
    });
    thead.appendChild(headRow);
    var tbody = htmlEl("tbody");
    rows.forEach(function (row) {
      var tr = htmlEl("tr");
      row.forEach(function (cell, index) {
        tr.appendChild(htmlEl("td", index === 0 ? null : "num", cell));
      });
      tbody.appendChild(tr);
    });
    table.appendChild(thead);
    table.appendChild(tbody);
    wrap.appendChild(table);
    details.appendChild(wrap);
    mount.parentNode.insertBefore(details, mount.nextSibling);
    return details;
  }

  function yAxisLabel(svg, text, width, height) {
    if (!text) return;
    var t = svgEl("text", {
      x: 0,
      y: 0,
      transform: "translate(11," + (height / 2).toFixed(1) + ") rotate(-90)",
      "text-anchor": "middle"
    });
    t.textContent = text;
    svg.appendChild(t);
  }

  function xAxisLabel(svg, text, width, height) {
    if (!text) return;
    var t = svgEl("text", {
      x: (width / 2).toFixed(1),
      y: height - 2,
      "text-anchor": "middle"
    });
    t.textContent = text;
    svg.appendChild(t);
  }

  /* --- line ------------------------------------------------------------ */

  function line(container, spec) {
    var points = (spec.points || []).filter(function (p) {
      return p && p.y !== null && p.y !== undefined && isFinite(Number(p.y));
    });
    var height = spec.height || 240;
    var frame = figure(container, {
      caption: spec.caption,
      summary:
        spec.summary ||
        autoLineSummary(points, spec.digits)
    });
    var width = 640;
    var values = points.map(function (p) {
      return Number(p.y);
    });
    var refs = spec.refs || [];
    refs.forEach(function (r) {
      if (isFinite(Number(r.value))) values.push(Number(r.value));
    });
    var yMin = spec.yMin !== undefined ? spec.yMin : Math.min.apply(null, values.length ? values : [0]);
    var yMax = spec.yMax !== undefined ? spec.yMax : Math.max.apply(null, values.length ? values : [1]);
    if (spec.yMin === undefined && spec.yMax === undefined) {
      var padY = (yMax - yMin) * 0.12 || Math.abs(yMax) * 0.12 || 1;
      yMin = Math.max(0, yMin - padY);
      yMax = yMax + padY;
    }

    var ticks = niceTicks(yMin, yMax, 4);
    yMin = Math.min(yMin, ticks[0]);
    yMax = Math.max(yMax, ticks[ticks.length - 1]);

    var labels = points.map(function (p) {
      return p.x === undefined ? "" : String(p.x);
    });
    var tickLabels = ticks.map(function (v) {
      return format(v, spec.digits);
    });
    /* The gutter holds two things: the rotated axis title at x = 11 and the
       tick labels, which end 8 px before the plot. Reserving only the label
       width put the title inside the label column, so "Reports" printed on
       top of "100.0" (measured: title 702–714, label 701–732). The title
       needs its own ~18 px, hence the extra 16 on top of the 14 px gap. */
    var left = Math.max.apply(
      null,
      tickLabels.map(function (label) {
        return measureText(label, 11);
      })
    ) + 30;

    var pad = { top: 14, right: 16, bottom: spec.xLabel ? 44 : 28, left: left };
    var plotW = width - pad.left - pad.right;
    var plotH = height - pad.top - pad.bottom;

    var svg = newSvg(frame.mount, frame.capId, spec.ariaLabel, height);
    var x = function (index) {
      return pad.left + (points.length <= 1 ? plotW / 2 : (plotW * index) / (points.length - 1));
    };
    var y = function (value) {
      return pad.top + plotH - ((value - yMin) / (yMax - yMin || 1)) * plotH;
    };

    ticks.forEach(function (value) {
      svg.appendChild(
        svgEl("line", {
          class: "ds-grid-line",
          x1: pad.left,
          x2: pad.left + plotW,
          y1: y(value).toFixed(1),
          y2: y(value).toFixed(1)
        })
      );
      var label = svgEl("text", {
        x: pad.left - 8,
        y: (y(value) + 4).toFixed(1),
        "text-anchor": "end"
      });
      label.textContent = format(value, spec.digits);
      svg.appendChild(label);
    });

    svg.appendChild(
      svgEl("line", {
        class: "ds-axis-line",
        x1: pad.left,
        x2: pad.left + plotW,
        y1: (pad.top + plotH).toFixed(1),
        y2: (pad.top + plotH).toFixed(1)
      })
    );

    refs.forEach(function (ref) {
      var value = Number(ref.value);
      if (!isFinite(value) || value < yMin || value > yMax) return;
      svg.appendChild(
        svgEl("line", {
          class: "ds-ref-line",
          x1: pad.left,
          x2: pad.left + plotW,
          y1: y(value).toFixed(1),
          y2: y(value).toFixed(1)
        })
      );
      if (ref.label) {
        var rl = svgEl("text", {
          class: "ds-ref-label",
          x: pad.left + plotW,
          y: (y(value) - 5).toFixed(1),
          "text-anchor": "end"
        });
        rl.textContent = ref.label;
        svg.appendChild(rl);
      }
    });

    var step = labels.length > 10 ? Math.ceil(labels.length / 8) : 1;
    labels.forEach(function (label, index) {
      if (index % step !== 0 && index !== labels.length - 1) return;
      var t = svgEl("text", {
        x: x(index).toFixed(1),
        y: (pad.top + plotH + 16).toFixed(1),
        "text-anchor": "middle"
      });
      t.textContent = label;
      svg.appendChild(t);
    });

    if (points.length) {
      var d = points
        .map(function (p, index) {
          return (index === 0 ? "M" : "L") + x(index).toFixed(1) + " " + y(Number(p.y)).toFixed(1);
        })
        .join(" ");
      svg.appendChild(svgEl("path", { class: "ds-series-line", d: d }));
      points.forEach(function (p, index) {
        if (String(p.muted) === "true" || p.muted) {
          svg.appendChild(
            svgEl("circle", { class: "ds-dot ds-dot--hollow", cx: x(index).toFixed(1), cy: y(Number(p.y)).toFixed(1), r: 3 })
          );
        } else {
          svg.appendChild(
            svgEl("circle", { class: "ds-dot", cx: x(index).toFixed(1), cy: y(Number(p.y)).toFixed(1), r: 2.5 })
          );
        }
      });
    }

    yAxisLabel(svg, spec.yLabel, width, height);
    xAxisLabel(svg, spec.xLabel, width, height);

    tableToggle(
      frame.mount,
      [spec.xLabel || "Quarter", spec.yLabel || "Value"],
      points.map(function (p) {
        return [p.x === undefined ? "" : String(p.x), format(p.y, spec.digits)];
      })
    );
    return frame.figure;
  }

  function autoLineSummary(points, digits) {
    if (!points.length) return "No values to plot.";
    var first = points[0];
    var last = points[points.length - 1];
    var values = points.map(function (p) {
      return Number(p.y);
    });
    return (
      points.length +
      " points, from " +
      format(first.y, digits) +
      " in " +
      first.x +
      " to " +
      format(last.y, digits) +
      " in " +
      last.x +
      "; range " +
      format(Math.min.apply(null, values), digits) +
      " to " +
      format(Math.max.apply(null, values), digits) +
      "."
    );
  }

  /* --- bars (+ optional overlay line) ---------------------------------- */

  function bars(container, spec) {
    var items = (spec.bars || []).filter(function (b) {
      return b && isFinite(Number(b.y));
    });
    var overlay = (spec.overlay || []).filter(function (p) {
      return p && isFinite(Number(p.y));
    });
    var height = spec.height || 240;
    var frame = figure(container, {
      caption: spec.caption,
      summary:
        spec.summary ||
        autoBarsSummary(items, spec.digits)
    });
    var width = 640;
    var values = items.map(function (b) {
      return Number(b.y);
    });
    overlay.forEach(function (p) {
      values.push(Number(p.y));
    });
    var yMax = spec.yMax !== undefined ? spec.yMax : Math.max.apply(null, values.concat([1]));
    var ticks = niceTicks(0, yMax, 4);
    yMax = Math.max(yMax, ticks[ticks.length - 1]);
    var tickLabels = ticks.map(function (v) {
      return format(v, spec.digits);
    });
    /* Same gutter rule as the line chart: title column plus labels, so the
       rotated title cannot print over the tick values. */
    var left =
      Math.max.apply(
        null,
        tickLabels.map(function (label) {
          return measureText(label, 11);
        })
      ) + 30;
    var pad = { top: 14, right: 16, bottom: spec.xLabel ? 44 : 28, left: left };
    var plotW = width - pad.left - pad.right;
    var plotH = height - pad.top - pad.bottom;
    var svg = newSvg(frame.mount, frame.capId, spec.ariaLabel, height);
    var band = items.length ? plotW / items.length : plotW;
    var y = function (value) {
      return pad.top + plotH - (value / (yMax || 1)) * plotH;
    };

    ticks.forEach(function (value) {
      svg.appendChild(
        svgEl("line", {
          class: "ds-grid-line",
          x1: pad.left,
          x2: pad.left + plotW,
          y1: y(value).toFixed(1),
          y2: y(value).toFixed(1)
        })
      );
      var label = svgEl("text", { x: pad.left - 8, y: (y(value) + 4).toFixed(1), "text-anchor": "end" });
      label.textContent = format(value, spec.digits);
      svg.appendChild(label);
    });
    svg.appendChild(
      svgEl("line", {
        class: "ds-axis-line",
        x1: pad.left,
        x2: pad.left + plotW,
        y1: (pad.top + plotH).toFixed(1),
        y2: (pad.top + plotH).toFixed(1)
      })
    );

    var barW = Math.max(2, Math.min(28, band * 0.55));
    items.forEach(function (item, index) {
      var cx = pad.left + band * index + band / 2;
      svg.appendChild(
        svgEl("rect", {
          class: item.hollow ? "ds-bar ds-bar--hollow" : "ds-bar",
          x: (cx - barW / 2).toFixed(1),
          y: y(Number(item.y)).toFixed(1),
          width: barW.toFixed(1),
          height: Math.max(0, pad.top + plotH - y(Number(item.y))).toFixed(1)
        })
      );
      var step = items.length > 10 ? Math.ceil(items.length / 8) : 1;
      if (index % step !== 0 && index !== items.length - 1) return;
      var t = svgEl("text", {
        x: cx.toFixed(1),
        y: (pad.top + plotH + 16).toFixed(1),
        "text-anchor": "middle"
      });
      t.textContent = item.x === undefined ? "" : String(item.x);
      svg.appendChild(t);
    });

    if (overlay.length) {
      var d = overlay
        .map(function (p, index) {
          var cx = pad.left + band * index + band / 2;
          return (index === 0 ? "M" : "L") + cx.toFixed(1) + " " + y(Number(p.y)).toFixed(1);
        })
        .join(" ");
      svg.appendChild(svgEl("path", { class: "ds-series-line ds-series-line--muted", d: d }));
      overlay.forEach(function (p, index) {
        var cx = pad.left + band * index + band / 2;
        svg.appendChild(
          svgEl("circle", { class: "ds-dot ds-dot--hollow", cx: cx.toFixed(1), cy: y(Number(p.y)).toFixed(1), r: 2.5 })
        );
      });
    }

    (spec.refs || []).forEach(function (ref) {
      var value = Number(ref.value);
      if (!isFinite(value) || value < 0 || value > yMax) return;
      svg.appendChild(
        svgEl("line", {
          class: "ds-threshold-line",
          x1: pad.left,
          x2: pad.left + plotW,
          y1: y(value).toFixed(1),
          y2: y(value).toFixed(1)
        })
      );
      if (ref.label) {
        var rl = svgEl("text", { class: "ds-ref-label", x: pad.left + plotW, y: (y(value) - 5).toFixed(1), "text-anchor": "end" });
        rl.textContent = ref.label;
        svg.appendChild(rl);
      }
    });

    yAxisLabel(svg, spec.yLabel, width, height);
    xAxisLabel(svg, spec.xLabel, width, height);

    tableToggle(
      frame.mount,
      [spec.xLabel || "Group", spec.yLabel || "Value"],
      items.map(function (item) {
        return [item.x === undefined ? "" : String(item.x), format(item.y, spec.digits)];
      })
    );
    return frame.figure;
  }

  function autoBarsSummary(items, digits) {
    if (!items.length) return "No values to plot.";
    var total = items.reduce(function (sum, item) {
      return sum + Number(item.y);
    }, 0);
    var max = items.reduce(function (best, item) {
      return Number(item.y) > Number(best.y) ? item : best;
    }, items[0]);
    return (
      items.length +
      " groups. Largest: " +
      max.x +
      " (" +
      format(max.y, digits) +
      "). Sum of plotted bars: " +
      format(total, digits) +
      "."
    );
  }

  /* --- forest (dot and whisker on a log axis) -------------------------- */

  function forest(container, spec) {
    var rows = (spec.rows || []).filter(function (r) {
      return r && isFinite(Number(r.estimate));
    });
    var height = spec.height || Math.max(140, rows.length * 34 + 52);
    var frame = figure(container, {
      caption: spec.caption,
      summary:
        spec.summary ||
        autoForestSummary(rows, spec.digits)
    });
    var width = 640;
    var digits = spec.digits === undefined ? 2 : spec.digits;
    var refs = spec.refs || [{ value: 1, label: "1" }, { value: 2, label: "2" }];
    var lows = rows.map(function (r) {
      return Number(r.lo);
    }).filter(isFinite);
    var highs = rows.map(function (r) {
      return Number(r.hi);
    }).filter(isFinite);
    refs.forEach(function (r) {
      if (isFinite(Number(r.value)) && Number(r.value) > 0) lows.push(Number(r.value));
    });
    var minV = Math.min.apply(null, lows.length ? lows : [0.5]);
    var maxV = Math.max.apply(null, highs.length ? highs : [2]);
    if (spec.xMin !== undefined) minV = spec.xMin;
    if (spec.xMax !== undefined) maxV = spec.xMax;
    minV = Math.max(minV, 0.05);
    var logMin = Math.log(minV) / Math.LN10;
    var logMax = Math.log(maxV) / Math.LN10;
    if (logMax - logMin < 0.3) {
      logMin -= 0.15;
      logMax += 0.15;
    }

    var labelWidth = rows.reduce(function (widest, row) {
      return Math.max(widest, measureText(row.label || "", 11));
    }, 0) + 12;
    var pad = { top: 16, right: 22, bottom: 40, left: Math.min(220, Math.max(88, labelWidth)) };
    var plotW = width - pad.left - pad.right;
    var plotH = height - pad.top - pad.bottom;
    var svg = newSvg(frame.mount, frame.capId, spec.ariaLabel, height);
    var x = function (value) {
      var l = Math.log(Math.max(0.0001, value)) / Math.LN10;
      return pad.left + ((l - logMin) / (logMax - logMin || 1)) * plotW;
    };

    var logTicks = decadeTicks(minV, maxV);
    logTicks.forEach(function (value) {
      svg.appendChild(
        svgEl("line", {
          class: "ds-grid-line",
          x1: x(value).toFixed(1),
          x2: x(value).toFixed(1),
          y1: pad.top,
          y2: (pad.top + plotH).toFixed(1)
        })
      );
      var label = svgEl("text", { x: x(value).toFixed(1), y: (pad.top + plotH + 15).toFixed(1), "text-anchor": "middle" });
      label.textContent = format(value, value < 1 ? 1 : 0);
      svg.appendChild(label);
    });

    svg.appendChild(
      svgEl("line", {
        class: "ds-axis-line",
        x1: pad.left,
        x2: pad.left + plotW,
        y1: (pad.top + plotH).toFixed(1),
        y2: (pad.top + plotH).toFixed(1)
      })
    );

    rows.forEach(function (row, index) {
      var cy = pad.top + (plotH / (rows.length || 1)) * (index + 0.5);
      var label = svgEl("text", { x: 0, y: (cy + 4).toFixed(1), "text-anchor": "start" });
      label.textContent = row.label || "";
      svg.appendChild(label);

      svg.appendChild(
        svgEl("line", {
          class: "ds-grid-line",
          x1: pad.left,
          x2: pad.left + plotW,
          y1: cy.toFixed(1),
          y2: cy.toFixed(1)
        })
      );

      if (isFinite(Number(row.lo)) && isFinite(Number(row.hi))) {
        svg.appendChild(
          svgEl("line", {
            class: "ds-whisker",
            x1: x(Number(row.lo)).toFixed(1),
            x2: x(Number(row.hi)).toFixed(1),
            y1: cy.toFixed(1),
            y2: cy.toFixed(1)
          })
        );
      }
      svg.appendChild(
        svgEl("circle", {
          class: row.hollow ? "ds-dot ds-dot--hollow" : "ds-dot",
          cx: x(Number(row.estimate)).toFixed(1),
          cy: cy.toFixed(1),
          r: 3.2
        })
      );
    });

    refs.forEach(function (ref) {
      var value = Number(ref.value);
      if (!isFinite(value) || value <= 0 || value < minV || value > maxV) return;
      svg.appendChild(
        svgEl("line", {
          class: "ds-ref-line",
          x1: x(value).toFixed(1),
          x2: x(value).toFixed(1),
          y1: pad.top,
          y2: (pad.top + plotH).toFixed(1)
        })
      );
      if (ref.label) {
        var rl = svgEl("text", { class: "ds-ref-label", x: x(value).toFixed(1), y: (pad.top - 5).toFixed(1), "text-anchor": "middle" });
        rl.textContent = ref.label;
        svg.appendChild(rl);
      }
    });

    xAxisLabel(svg, spec.xLabel || "Ratio (log scale)", width, height);

    tableToggle(
      frame.mount,
      ["Row", "Estimate", "Lower bound", "Upper bound"],
      rows.map(function (row) {
        return [
          row.label || "",
          format(row.estimate, digits),
          format(row.lo, digits),
          format(row.hi, digits)
        ];
      })
    );
    return frame.figure;
  }

  function decadeTicks(min, max) {
    var ticks = [];
    var start = Math.floor(Math.log(min) / Math.LN10);
    var end = Math.ceil(Math.log(max) / Math.LN10);
    for (var decade = start; decade <= end; decade += 1) {
      [1, 2, 5].forEach(function (mult) {
        var value = mult * Math.pow(10, decade);
        if (value >= min * 0.999 && value <= max * 1.001) ticks.push(value);
      });
    }
    return ticks;
  }

  function autoForestSummary(rows, digits) {
    if (!rows.length) return "No estimates to plot.";
    var d = digits === undefined ? 2 : digits;
    var crossing = rows.filter(function (r) {
      return isFinite(Number(r.lo)) && Number(r.lo) <= 1;
    }).length;
    return (
      rows.length +
      " estimates on a log axis; " +
      crossing +
      " have a lower bound at or below 1. Each row is an estimate with its interval; reference lines mark 1 and 2."
    );
  }

  /* --- sparkline ------------------------------------------------------- */

  function sparkline(container, spec) {
    var values = (spec.values || []).map(Number).filter(isFinite);
    container.innerHTML = "";
    container.classList.add("ds-spark");
    if (values.length < 2) {
      container.textContent = "–";
      return container;
    }
    var width = 88;
    var height = 22;
    var min = Math.min.apply(null, values);
    var max = Math.max.apply(null, values);
    var svg = svgEl("svg", {
      viewBox: "0 0 " + width + " " + height,
      role: "img",
      "aria-label": spec.summary || "Trend of " + values.length + " points, from " + format(values[0]) + " to " + format(values[values.length - 1]) + "."
    });
    svg.setAttribute("preserveAspectRatio", "none");
    var x = function (index) {
      return 1 + ((width - 2) * index) / (values.length - 1);
    };
    var y = function (value) {
      return height - 2 - ((value - min) / (max - min || 1)) * (height - 4);
    };
    var d = values
      .map(function (value, index) {
        return (index === 0 ? "M" : "L") + x(index).toFixed(1) + " " + y(value).toFixed(1);
      })
      .join(" ");
    svg.appendChild(svgEl("path", { class: "ds-series-line", d: d }));
    svg.appendChild(
      svgEl("circle", {
        class: "ds-dot",
        cx: x(values.length - 1).toFixed(1),
        cy: y(values[values.length - 1]).toFixed(1),
        r: 1.8
      })
    );
    container.appendChild(svg);
    return container;
  }

  /* --- small multiples (one x axis, one y scale) ----------------------- */

  function smallMultiples(container, spec) {
    var panels = spec.panels || [];
    container.innerHTML = "";
    container.classList.add("ds-chart", "ds-reveal");
    var figureNode = htmlEl("figure", "ds-chart__figure");
    var grid = htmlEl("div", "ds-chart__grid");
    figureNode.appendChild(grid);

    var sharedMax = spec.yMax;
    if (sharedMax === undefined) {
      sharedMax = 1;
      panels.forEach(function (panel) {
        (panel.bars || []).forEach(function (bar) {
          sharedMax = Math.max(sharedMax, Number(bar.y) || 0);
        });
      });
    }

    panels.forEach(function (panel) {
      var cell = htmlEl("div", "ds-chart__panel");
      if (panel.title) cell.appendChild(htmlEl("p", "ds-chart__panel-title", panel.title));
      var mount = htmlEl("div");
      cell.appendChild(mount);
      grid.appendChild(cell);
      bars(mount, {
        bars: panel.bars || [],
        overlay: panel.overlay || [],
        yMax: sharedMax,
        height: 150,
        xLabel: panel.xLabel,
        yLabel: panel.yLabel,
        caption: null,
        summary: panel.summary || autoBarsSummary(panel.bars || [])
      });
      var inner = mount.querySelector(".ds-chart");
      if (inner) inner.classList.remove("ds-reveal");
    });

    var caption = htmlEl("figcaption", "ds-chart__caption");
    if (spec.caption) caption.appendChild(htmlEl("strong", null, spec.caption + " "));
    caption.appendChild(document.createTextNode(spec.summary || panels.length + " panels share one x axis and one y scale, so panel heights are comparable."));
    figureNode.appendChild(caption);
    container.appendChild(figureNode);
    return figureNode;
  }

  /* A table-cell dot-and-whisker: 120×20, log axis, the same reference lines
     as the full forest plot. The numbers live in the aria-label and in the
     table columns next to it; the mark is never the only source. */
  function miniForest(container, spec) {
    var estimate = Number(spec.estimate);
    var lo = Number(spec.lo);
    var hi = Number(spec.hi);
    container.innerHTML = "";
    container.classList.add("ds-ci");
    if (!isFinite(estimate) || !isFinite(lo) || !isFinite(hi) || lo <= 0 || hi <= 0) {
      container.textContent = "–";
      return container;
    }
    var width = spec.width || 120;
    var height = 20;
    var pad = 6;
    var domainLo = Math.log10(Math.min(lo, 1) / 1.15);
    var domainHi = Math.log10(Math.max(hi, 2) * 1.15);
    var x = function (value) {
      var t = (Math.log10(value) - domainLo) / (domainHi - domainLo || 1);
      return pad + t * (width - 2 * pad);
    };
    var mid = height / 2;
    var svg = svgEl("svg", {
      viewBox: "0 0 " + width + " " + height,
      role: "img",
      "aria-label":
        spec.summary ||
        "Estimate " + format(estimate, 2) + ", interval " + format(lo, 2) + " to " + format(hi, 2) + "."
    });
    [1, 2].forEach(function (ref) {
      svg.appendChild(
        svgEl("line", {
          class: "ds-ref-line",
          x1: x(ref).toFixed(1),
          x2: x(ref).toFixed(1),
          y1: 2,
          y2: height - 2
        })
      );
    });
    svg.appendChild(
      svgEl("line", {
        class: "ds-whisker",
        x1: x(lo).toFixed(1),
        x2: x(hi).toFixed(1),
        y1: mid,
        y2: mid
      })
    );
    svg.appendChild(
      svgEl("circle", {
        class: "ds-dot" + (spec.hollow ? " ds-dot--hollow" : ""),
        cx: x(estimate).toFixed(1),
        cy: mid,
        r: 2.4
      })
    );
    container.appendChild(svg);
    return container;
  }


  /* Two stacked panels on ONE x axis: case counts above, the pair's
     per-quarter PRR below. Mixing the two on a single y axis would make both
     unreadable (cases in thousands, ratios around 8), so they share x only.
     Bars below the case floor are hollow. The pooled PRR is a dashed rule. */
  function quarterly(container, spec) {
    var quarters = spec.quarters || [];
    var cases = spec.cases || [];
    var ratios = spec.prr || [];
    var floor = spec.floor === undefined ? 3 : spec.floor;
    var pooled = Number(spec.pooled);
    var width = 640;
    var topH = 120;
    var gap = 18;
    var lineH = 78;
    var bottom = 26;
    var height = 10 + topH + gap + lineH + bottom;

    var frame = figure(container, {
      caption: spec.caption,
      summary: spec.summary || autoQuarterlySummary(quarters, cases, ratios, pooled)
    });

    var caseTicks = niceTicks(0, Math.max.apply(null, cases.concat([1])), 3);
    var caseMax = caseTicks[caseTicks.length - 1];
    var caseLabels = caseTicks.map(function (v) { return format(v); });
    var left = Math.max.apply(null, caseLabels.map(function (label) {
      return measureText(label, 11);
    })) + 14;

    var plotW = width - left - 16;
    var band = quarters.length ? plotW / quarters.length : plotW;
    var svg = newSvg(frame.mount, frame.capId, spec.ariaLabel, height);

    function xCenter(index) { return left + band * (index + 0.5); }

    // --- case bars -----------------------------------------------------
    caseTicks.forEach(function (tick) {
      var y = 10 + topH - (tick / (caseMax || 1)) * topH;
      svg.appendChild(svgEl("line", { class: "ds-chart__grid", x1: left, x2: width - 16, y1: y, y2: y }));
      var label = svgEl("text", { class: "ds-chart__tick", x: left - 6, y: y + 3.5, "text-anchor": "end" });
      label.textContent = format(tick);
      svg.appendChild(label);
    });

    quarters.forEach(function (quarter, index) {
      var value = Number(cases[index] || 0);
      var barH = (value / (caseMax || 1)) * topH;
      var barW = Math.max(2, band * 0.46);
      svg.appendChild(svgEl("rect", {
        class: "ds-bar" + (value < floor ? " ds-bar--hollow" : ""),
        x: (xCenter(index) - barW / 2).toFixed(1),
        y: (10 + topH - barH).toFixed(1),
        width: barW.toFixed(1),
        height: Math.max(0.5, barH).toFixed(1)
      }));
    });

    var casesLabel = svgEl("text", { class: "ds-chart__axis-label", x: 0, y: 10 + 8 });
    casesLabel.textContent = spec.yLabel || "Cases";
    svg.appendChild(casesLabel);

    // --- quarterly PRR panel -------------------------------------------
    var lineTop = 10 + topH + gap;
    var ratioValues = ratios.filter(function (value) { return isFinite(value); });
    var ratioMax = Math.max.apply(null, ratioValues.concat([2.4, pooled + 0.4]));
    ratioMax = Math.ceil(ratioMax * 1.1 * 2) / 2;

    [1, 2].forEach(function (ref) {
      if (ref > ratioMax) return;
      var y = lineTop + lineH - (ref / ratioMax) * lineH;
      svg.appendChild(svgEl("line", { class: "ds-chart__grid", x1: left, x2: width - 16, y1: y, y2: y }));
      var label = svgEl("text", { class: "ds-chart__tick", x: width - 16, y: y - 4, "text-anchor": "end" });
      label.textContent = ref === 2 ? "2 (screen)" : "1 (no difference)";
      svg.appendChild(label);
    });

    if (isFinite(pooled)) {
      var py = lineTop + lineH - (pooled / ratioMax) * lineH;
      svg.appendChild(svgEl("line", {
        class: "ds-ref-line", x1: left, x2: width - 16, y1: py, y2: py
      }));
      var pooledLabel = svgEl("text", { class: "ds-chart__tick", x: left + 4, y: py - 4 });
      pooledLabel.textContent = "pooled PRR " + format(pooled, 2);
      svg.appendChild(pooledLabel);
    }

    var path = "";
    ratios.forEach(function (value, index) {
      if (!isFinite(value)) return;
      var y = lineTop + lineH - (value / ratioMax) * lineH;
      path += (path ? " L" : "M") + xCenter(index).toFixed(1) + " " + y.toFixed(1);
    });
    if (path) svg.appendChild(svgEl("path", { class: "ds-series-line", d: path }));
    ratios.forEach(function (value, index) {
      if (!isFinite(value)) return;
      var y = lineTop + lineH - (value / ratioMax) * lineH;
      svg.appendChild(svgEl("circle", {
        class: "ds-dot" + (Number(cases[index] || 0) < floor ? " ds-dot--hollow" : ""),
        cx: xCenter(index).toFixed(1), cy: y.toFixed(1), r: 2.2
      }));
    });

    var prrLabel = svgEl("text", { class: "ds-chart__axis-label", x: 0, y: lineTop + 8 });
    prrLabel.textContent = "Quarterly PRR";
    svg.appendChild(prrLabel);

    // --- shared x labels ------------------------------------------------
    quarters.forEach(function (quarter, index) {
      var label = svgEl("text", {
        class: "ds-chart__tick", x: xCenter(index).toFixed(1),
        y: height - 8, "text-anchor": "middle"
      });
      label.textContent = quarter;
      svg.appendChild(label);
    });
    if (spec.xLabel) xAxisLabel(svg, spec.xLabel, width, height);
    return frame.figure;
  }

  function autoQuarterlySummary(quarters, cases, prr, pooled) {
    var total = cases.reduce(function (sum, value) { return sum + Number(value || 0); }, 0);
    var hollow = cases.filter(function (value) { return Number(value) < 3; }).length;
    return (
      total.toLocaleString("en-US") + " cases across " + quarters.length +
      " quarters" + (hollow ? ", " + hollow + " of them below the 3-case floor" : "") +
      "; quarterly PRR ranges " + format(Math.min.apply(null, prr.filter(isFinite)), 2) +
      " to " + format(Math.max.apply(null, prr.filter(isFinite)), 2) +
      (isFinite(pooled) ? "; pooled PRR " + format(pooled, 2) : "") + "."
    );
  }

  window.DS = window.DS || {};
  window.DS.chart = {
    line: line,
    bars: bars,
    forest: forest,
    sparkline: sparkline,
    quarterly: quarterly,
    miniForest: miniForest,
    smallMultiples: smallMultiples,
    niceTicks: niceTicks,
    format: format
  };
})();
