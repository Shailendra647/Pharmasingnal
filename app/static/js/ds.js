/* ==========================================================================
   PharmaSignal — design-system behaviour (Phase 2)
   --------------------------------------------------------------------------
   Two behaviours, both progressive: if this file fails to load, the definition
   popovers still open on hover and keyboard focus, and charts simply appear.

   * Definition popovers: hover and :focus-within open them in CSS; this adds
     a tap/click toggle (touch screens have no hover) and Escape to close,
     returning focus to the term. Mutually exclusive: opening one closes the
     others.
   * Reveal: the one purposeful moment. Elements marked .ds-reveal fade and
     lift 6px once, when they first enter the viewport. Honours
     prefers-reduced-motion (no observer is installed then).
   ========================================================================== */
(function () {
  "use strict";

  var OPEN_ATTR = "data-open";

  function popoverFor(term) {
    var wrapper = term.closest(".ds-dfn");
    return wrapper ? wrapper.querySelector(".ds-dfn__pop") : null;
  }

  function closeAll(except) {
    document.querySelectorAll('.ds-dfn[' + OPEN_ATTR + '="true"]').forEach(function (node) {
      if (node !== except) node.removeAttribute(OPEN_ATTR);
    });
  }

  function closeFrom(term) {
    var wrapper = term.closest(".ds-dfn");
    if (!wrapper) return false;
    var wasOpen = wrapper.getAttribute(OPEN_ATTR) === "true";
    wrapper.removeAttribute(OPEN_ATTR);
    return wasOpen;
  }

  document.addEventListener("click", function (event) {
    var term = event.target.closest("[data-dfn]");
    if (!term) {
      closeAll(null);
      return;
    }
    var wrapper = term.closest(".ds-dfn");
    if (!wrapper) return;
    var open = wrapper.getAttribute(OPEN_ATTR) === "true";
    closeAll(wrapper);
    if (open) {
      wrapper.removeAttribute(OPEN_ATTR);
    } else {
      wrapper.setAttribute(OPEN_ATTR, "true");
    }
  });

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape") return;
    var term = document.activeElement && document.activeElement.closest
      ? document.activeElement.closest("[data-dfn]")
      : null;
    // Escape also blurs the term: the popover opens on :focus-visible, so
    // removing the click flag alone would leave it on screen.
    if (term) {
      closeFrom(term);
      term.blur();
      event.preventDefault();
      return;
    }
    if (document.querySelector('.ds-dfn[' + OPEN_ATTR + '="true"]')) {
      closeAll(null);
    }
  });

  document.addEventListener("focusout", function (event) {
    var term = event.target.closest ? event.target.closest("[data-dfn]") : null;
    if (!term) return;
    var wrapper = term.closest(".ds-dfn");
    if (!wrapper) return;
    // Keep it open while focus is still inside the popover itself.
    window.setTimeout(function () {
      if (!wrapper.contains(document.activeElement)) wrapper.removeAttribute(OPEN_ATTR);
    }, 0);
  });

  function initReveal() {
    var nodes = document.querySelectorAll(".ds-reveal");
    if (!nodes.length) return;
    var reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduced || typeof window.IntersectionObserver !== "function") {
      nodes.forEach(function (node) {
        node.classList.add("is-in");
      });
      return;
    }
    var observer = new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) return;
          entry.target.classList.add("is-in");
          observer.unobserve(entry.target);
        });
      },
      { rootMargin: "0px 0px -8% 0px", threshold: 0.05 }
    );
    nodes.forEach(function (node) {
      observer.observe(node);
    });
  }

  window.DS = window.DS || {};
  window.DS.ui = {
    init: function () {
      initReveal();
    },
    closeDefinitions: function () {
      closeAll(null);
    }
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", window.DS.ui.init);
  } else {
    window.DS.ui.init();
  }
})();
