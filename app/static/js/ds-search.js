/* ==========================================================================
   PharmaSignal — home search (Phase 3)
   --------------------------------------------------------------------------
   One input, two vocabularies. Suggestions come from /api/search/drugs and
   /api/search/events, i.e. from the normalized terms actually present in the
   database — nothing is hand-typed, so every suggestion is openable.

   Keyboard: ArrowUp/Down move, Enter opens the active suggestion, Escape
   closes the list without clearing the query. Without JavaScript the form
   still submits to the signals list, filtered by the typed drug name.
   ========================================================================== */
(function () {
  "use strict";

  var ENDPOINTS = {
    drug: { url: "/api/search/drugs?q=", field: "drug", path: "/drugs/", label: "drug" },
    event: { url: "/api/search/events?q=", field: "event", path: "/events/", label: "reaction" }
  };

  var form = document.getElementById("home-search");
  if (!form) return;

  var input = document.getElementById("search-input");
  var list = document.getElementById("search-list");
  var modes = Array.prototype.slice.call(document.querySelectorAll(".ds-search__mode"));
  var mode = "drug";
  // The server writes the drug placeholder from the vocabulary it has loaded
  // ("e.g. ATORVASTATIN"); keep it rather than overwriting it with an example
  // that may not exist in this corpus.
  var drugPlaceholder = input ? (input.getAttribute("placeholder") || "") : "";
  var items = [];
  var active = -1;
  var timer = null;
  var requestId = 0;

  function setMode(next) {
    mode = next;
    modes.forEach(function (button) {
      button.setAttribute("aria-pressed", button.getAttribute("data-mode") === next ? "true" : "false");
    });
    input.setAttribute("placeholder", next === "drug"
      ? drugPlaceholder
      : "Start typing a reaction term");
    input.setAttribute("name", ENDPOINTS[next].field);
    closeList();
    if (input.value.trim().length >= 2) {
      input.dispatchEvent(new Event("input"));
    }
  }

  function closeList() {
    list.hidden = true;
    list.innerHTML = "";
    items = [];
    active = -1;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  }

  function openList() {
    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
  }

  function highlight(index) {
    var options = list.querySelectorAll(".ds-combo__option");
    options.forEach(function (option, i) {
      var selected = i === index;
      option.setAttribute("aria-selected", selected ? "true" : "false");
      if (selected) {
        input.setAttribute("aria-activedescendant", option.id);
        option.scrollIntoView({ block: "nearest" });
      }
    });
    active = index;
  }

  function goTo(name) {
    var clean = String(name || "").trim().toUpperCase();
    if (!clean) return;
    window.location.href = ENDPOINTS[mode].path + encodeURIComponent(clean);
  }

  function render(results) {
    list.innerHTML = "";
    items = results;
    if (!results.length) {
      openList();
      var empty = document.createElement("li");
      empty.className = "ds-combo__option";
      empty.setAttribute("aria-disabled", "true");
      empty.textContent = "No match in the screened vocabulary for this " + ENDPOINTS[mode].label + ".";
      list.appendChild(empty);
      return;
    }
    results.forEach(function (item, index) {
      var name = item[ENDPOINTS[mode].field];
      var option = document.createElement("li");
      option.className = "ds-combo__option";
      option.id = "search-option-" + index;
      option.setAttribute("role", "option");
      option.setAttribute("aria-selected", "false");
      option.setAttribute("data-value", name);

      var label = document.createElement("span");
      label.textContent = name;
      var meta = document.createElement("span");
      meta.className = "ds-combo__meta";
      // max_cases is the largest screened pair's case count, not the term's
      // own report count, so the label says which number this is.
      meta.textContent = Number(item.max_cases || 0).toLocaleString("en-US") +
        " cases in its largest pair";
      option.appendChild(label);
      option.appendChild(meta);

      option.addEventListener("mousedown", function (event) {
        event.preventDefault();
        goTo(name);
      });
      list.appendChild(option);
    });
    openList();
  }

  modeButtons();
  function modeButtons() {
    modes.forEach(function (button) {
      button.addEventListener("click", function () {
        setMode(button.getAttribute("data-mode"));
        input.focus();
      });
    });
  }

  input.addEventListener("input", function () {
    var value = input.value.trim();
    window.clearTimeout(timer);
    if (value.length < 2) {
      closeList();
      return;
    }
    timer = window.setTimeout(function () {
      var current = ++requestId;
      fetch(ENDPOINTS[mode].url + encodeURIComponent(value) + "&limit=8", {
        headers: { Accept: "application/json" }
      })
        .then(function (response) {
          if (!response.ok) throw new Error("search failed");
          return response.json();
        })
        .then(function (payload) {
          if (current !== requestId) return; // a newer keystroke won
          render((payload && payload.items) || []);
        })
        .catch(function () {
          if (current !== requestId) return;
          closeList();
        });
    }, 200);
  });

  input.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      closeList();
      return;
    }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      if (!items.length) return;
      event.preventDefault();
      var delta = event.key === "ArrowDown" ? 1 : -1;
      var next = active < 0
        ? (delta === 1 ? 0 : items.length - 1)
        : (active + delta + items.length) % items.length;
      highlight(next);
      return;
    }
    if (event.key === "Enter") {
      if (active >= 0 && items[active]) {
        event.preventDefault();
        goTo(items[active][ENDPOINTS[mode].field]);
      }
    }
  });

  input.addEventListener("blur", function () {
    // Let a mousedown on an option win before the list disappears.
    window.setTimeout(closeList, 120);
  });

  form.addEventListener("submit", function (event) {
    if (!window.fetch) return; // no-JS fallback posts to /signals
    event.preventDefault();
    if (active >= 0 && items[active]) {
      goTo(items[active][ENDPOINTS[mode].field]);
      return;
    }
    goTo(input.value);
  });
})();
