/* ==========================================================================
   PharmaSignal — Universal Command Palette (Cmd+K / Ctrl+K)
   --------------------------------------------------------------------------
   Instant search and navigation across Drugs, Adverse Reactions, and Pages.
   Full keyboard accessibility (Arrows, Enter, Escape).
   ========================================================================== */
(function () {
  "use strict";

  function escapeHtml(str) {
    if (str === null || str === undefined) return "";
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  }

  var dialog, backdrop, input, resultsList, trigger;
  var debounceTimer = null;
  var selectedIndex = -1;
  var currentItems = [];

  function initCommandPalette() {
    dialog = document.getElementById("command-dialog");
    backdrop = document.getElementById("command-backdrop");
    input = document.getElementById("command-input");
    resultsList = document.getElementById("command-results");
    trigger = document.getElementById("command-trigger");

    if (!dialog || !input || !resultsList) return;

    if (trigger) {
      trigger.addEventListener("click", openPalette);
    }

    if (backdrop) {
      backdrop.addEventListener("click", closePalette);
    }

    // Keyboard Shortcuts: Cmd+K / Ctrl+K / '/'
    document.addEventListener("keydown", function (e) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        if (dialog.hidden) {
          openPalette();
        } else {
          closePalette();
        }
      } else if (e.key === "Escape" && !dialog.hidden) {
        e.preventDefault();
        closePalette();
      } else if (e.key === "/" && dialog.hidden && !isInputFocused()) {
        e.preventDefault();
        openPalette();
      }
    });

    // Arrow navigation inside input
    input.addEventListener("keydown", function (e) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        navigateItems(1);
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        navigateItems(-1);
      } else if (e.key === "Enter") {
        e.preventDefault();
        activateSelectedItem();
      }
    });

    // Real-time debounced query
    input.addEventListener("input", function () {
      var query = input.value.trim();
      clearTimeout(debounceTimer);
      if (!query) {
        renderDefaultResults();
        return;
      }
      debounceTimer = setTimeout(function () {
        performSearch(query);
      }, 150);
    });
  }

  function isInputFocused() {
    var active = document.activeElement;
    if (!active) return false;
    var tag = active.tagName.toLowerCase();
    return tag === "input" || tag === "textarea" || tag === "select" || active.isContentEditable;
  }

  function openPalette() {
    dialog.hidden = false;
    document.body.style.overflow = "hidden";
    input.value = "";
    selectedIndex = -1;
    renderDefaultResults();
    setTimeout(function () {
      input.focus();
    }, 50);
  }

  function closePalette() {
    dialog.hidden = true;
    document.body.style.overflow = "";
    if (trigger) trigger.focus();
  }

  /* Case files are read from the page that rendered them, not hard-coded
     here: home.html shows one only when the corpus holds the pair, so the
     palette inherits that guarantee instead of offering a dead link. */
  function caseFileItems() {
    return Array.prototype.slice
      .call(document.querySelectorAll(".ds-casefile"))
      .map(function (item) {
        var link = item.querySelector(".ds-casefile__title a");
        if (!link) return null;
        var verdict = item.querySelector(".ds-casefile__verdict .ds-verdict__label");
        return {
          type: "case",
          label: (link.textContent || "").trim(),
          sub: verdict ? (verdict.textContent || "").trim() : "Case file",
          url: link.getAttribute("href"),
          tag: "Case"
        };
      })
      .filter(function (item) { return item && item.url; });
  }

  function renderDefaultResults() {
    currentItems = [
      { type: "nav", label: "Signal Screener", sub: "Explore all screened FAERS drug-reaction pairs", url: "/signals", tag: "Page" },
      { type: "nav", label: "Data Quality & Ingestion Audit", sub: "Pipeline truth check and stage ledger", url: "/data-quality", tag: "Audit" },
      { type: "nav", label: "System API Health", sub: "PostgreSQL status, latest quarter, and server stats", url: "/api/health", tag: "System" }
    ].concat(caseFileItems());

    renderItemsHtml("Featured Navigation & Case Files");
  }

  function performSearch(query) {
    resultsList.innerHTML = '<div class="ds-command-loading">Searching FAERS vocabulary...</div>';

    var drugPromise = fetch("/api/search/drugs?q=" + encodeURIComponent(query) + "&limit=6")
      .then(function (r) { return r.ok ? r.json() : { items: [] }; })
      .catch(function () { return { items: [] }; });

    var eventPromise = fetch("/api/search/events?q=" + encodeURIComponent(query) + "&limit=6")
      .then(function (r) { return r.ok ? r.json() : { items: [] }; })
      .catch(function () { return { items: [] }; });

    Promise.all([drugPromise, eventPromise]).then(function (results) {
      var drugs = (results[0] && results[0].items) || [];
      var events = (results[1] && results[1].items) || [];

      currentItems = [];

      drugs.forEach(function (d) {
        currentItems.push({
          type: "drug",
          label: d.drug,
          sub: (d.max_cases ? d.max_cases.toLocaleString() : "0") + " cases in its largest screened pair",
          url: "/drugs/" + encodeURIComponent(d.drug),
          tag: "Drug"
        });
      });

      events.forEach(function (e) {
        currentItems.push({
          type: "event",
          label: e.event,
          sub: (e.max_cases ? e.max_cases.toLocaleString() : "0") + " cases in its largest screened pair",
          url: "/events/" + encodeURIComponent(e.event),
          tag: "Reaction"
        });
      });

      if (currentItems.length === 0) {
        resultsList.innerHTML =
          '<div class="ds-command-empty">' +
            'No matching drugs or reactions found for &ldquo;' + escapeHtml(query) + '&rdquo;.<br>' +
            '<span class="ds-meta">Press ESC to close or try typing another term.</span>' +
          '</div>';
      } else {
        renderItemsHtml("Search Results (" + currentItems.length + ")");
      }
    });
  }

  function renderItemsHtml(categoryTitle) {
    selectedIndex = currentItems.length > 0 ? 0 : -1;
    var html = '<div class="ds-command-category">' + escapeHtml(categoryTitle) + '</div>';

    currentItems.forEach(function (item, idx) {
      var isSelected = idx === selectedIndex;
      var tagClass = item.tag === "Drug" ? "ds-tag--drug"
        : (item.tag === "Reaction" ? "ds-tag--reaction"
        : (item.tag === "Case" ? "ds-tag--drug" : "ds-tag--page"));

      html +=
        '<a href="' + item.url + '" class="ds-command-item' + (isSelected ? ' is-selected' : '') + '" data-index="' + idx + '" role="option">' +
          '<div class="ds-command-item__main">' +
            '<span class="ds-command-item__title">' + escapeHtml(item.label) + '</span>' +
            '<span class="ds-command-item__sub">' + escapeHtml(item.sub) + '</span>' +
          '</div>' +
          '<span class="ds-command-tag ' + tagClass + '">' + escapeHtml(item.tag) + '</span>' +
        '</a>';
    });

    resultsList.innerHTML = html;

    // Add click listeners to items
    var itemElements = resultsList.querySelectorAll(".ds-command-item");
    itemElements.forEach(function (el) {
      el.addEventListener("mouseenter", function () {
        var idx = parseInt(el.getAttribute("data-index"), 10);
        setSelectedIndex(idx);
      });
    });
  }

  function navigateItems(delta) {
    if (currentItems.length === 0) return;
    var newIndex = selectedIndex + delta;
    if (newIndex < 0) newIndex = currentItems.length - 1;
    if (newIndex >= currentItems.length) newIndex = 0;
    setSelectedIndex(newIndex);
  }

  function setSelectedIndex(idx) {
    selectedIndex = idx;
    var elements = resultsList.querySelectorAll(".ds-command-item");
    elements.forEach(function (el, i) {
      if (i === idx) {
        el.classList.add("is-selected");
        el.scrollIntoView({ block: "nearest" });
      } else {
        el.classList.remove("is-selected");
      }
    });
  }

  function activateSelectedItem() {
    if (selectedIndex >= 0 && selectedIndex < currentItems.length) {
      window.location.href = currentItems[selectedIndex].url;
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initCommandPalette);
  } else {
    initCommandPalette();
  }
})();
