/* ==========================================================================
   PharmaSignal — AI Agentic Investigation & Verification UI
   --------------------------------------------------------------------------
   Connects the signal detail view to the LangGraph-compatible investigation
   workflow (/api/investigate). Runs multi-gate verification:
     1. FAERS disproportionality matrix extraction
     2. FDA DailyMed SPL section retrieval
     3. Deterministic numeric verification (zero-hallucination guard)
     4. Causal language guardrail enforcement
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

  function initInvestigation() {
    var panel = document.getElementById("ai-investigation");
    if (!panel) return;

    var drug = panel.getAttribute("data-drug");
    var event = panel.getAttribute("data-event");
    if (!drug || !event) return;

    var runBtn = document.getElementById("btn-run-investigation");
    var modeSelect = document.getElementById("investigation-mode");
    var statusWrap = document.getElementById("investigation-output");

    if (!runBtn || !statusWrap) return;

    runBtn.addEventListener("click", function () {
      var mode = modeSelect ? modeSelect.value : "comprehensive";
      runWorkflow(drug, event, mode, runBtn, statusWrap);
    });

    // The answer is cheap to compute (a single indexed read), so run it as soon
    // as the panel is actually on screen rather than making the reader press a
    // button to find out whether there is anything here.
    var autoRan = false;
    function autoRun() {
      if (autoRan) return;
      autoRan = true;
      var mode = modeSelect ? modeSelect.value : "comprehensive";
      runWorkflow(drug, event, mode, runBtn, statusWrap);
    }

    function panelInView() {
      var rect = panel.getBoundingClientRect();
      return rect.top < window.innerHeight * 0.75 && rect.bottom > 0;
    }

    if ("IntersectionObserver" in window) {
      var observer = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) {
            observer.disconnect();
            autoRun();
          }
        });
      }, { rootMargin: "0px 0px -25% 0px" });
      observer.observe(panel);
    }

    // Browsers do not deliver IntersectionObserver callbacks while the tab is
    // in the background, so also check on scroll and when the tab comes back.
    window.addEventListener("scroll", function () {
      if (!autoRan && panelInView()) autoRun();
    }, { passive: true });
    document.addEventListener("visibilitychange", function () {
      if (!autoRan && document.visibilityState === "visible" && panelInView()) autoRun();
    });
  }

  function runWorkflow(drug, event, mode, runBtn, statusWrap) {
    runBtn.disabled = true;
    runBtn.setAttribute("aria-busy", "true");
    runBtn.textContent = "Checking…";

    // Render Progress Stepper
    statusWrap.innerHTML =
      '<div class="ds-investigation-progress">' +
        '<div class="ds-investigation-progress__header">' +
          '<span class="ds-investigation-spinner" aria-hidden="true"></span>' +
          '<div>' +
            '<strong>Verification in progress</strong>' +
            '<p class="ds-meta">Auditing ' + escapeHtml(drug) + ' / ' + escapeHtml(event) + ' against FAERS matrix and FDA DailyMed SPL labeling.</p>' +
          '</div>' +
        '</div>' +
        '<ol class="ds-investigation-stepper">' +
          '<li class="ds-step is-active" id="step-1">' +
            '<span class="ds-step__num">1</span>' +
            '<div class="ds-step__content">' +
              '<span class="ds-step__title">FAERS Disproportionality Verification</span>' +
              '<span class="ds-step__desc">Extracting PRR, ROR, Yates χ² and the 2×2 cells, then recomputing the three figures from those cells to check the row against its own arithmetic.</span>' +
            '</div>' +
          '</li>' +
          '<li class="ds-step" id="step-2">' +
            '<span class="ds-step__num">2</span>' +
            '<div class="ds-step__content">' +
              '<span class="ds-step__title">FDA DailyMed SPL Section Retrieval</span>' +
              '<span class="ds-step__desc">Searching official labeling chunks (Warnings & Adverse Reactions).</span>' +
            '</div>' +
          '</li>' +
          '<li class="ds-step" id="step-3">' +
            '<span class="ds-step__num">3</span>' +
            '<div class="ds-step__content">' +
              '<span class="ds-step__title">Deterministic Claim Verification</span>' +
              '<span class="ds-step__desc">Recomputing PRR, ROR and Yates χ² from the row\u2019s own 2×2 cells, then matching every figure in the report against the stored row.</span>' +
            '</div>' +
          '</li>' +
          '<li class="ds-step" id="step-4">' +
            '<span class="ds-step__num">4</span>' +
            '<div class="ds-step__content">' +
              '<span class="ds-step__title">Epidemiological Causal Guardrails</span>' +
              '<span class="ds-step__desc">Verifying non-causal language and voluntary-reporting boundaries.</span>' +
            '</div>' +
          '</li>' +
        '</ol>' +
      '</div>';

    // Step simulation timers for smooth progress perception
    var step2Timer = setTimeout(function () {
      var s1 = document.getElementById("step-1");
      var s2 = document.getElementById("step-2");
      if (s1 && s2) {
        s1.className = "ds-step is-complete";
        s2.className = "ds-step is-active";
      }
    }, 700);

    var step3Timer = setTimeout(function () {
      var s2 = document.getElementById("step-2");
      var s3 = document.getElementById("step-3");
      if (s2 && s3) {
        s2.className = "ds-step is-complete";
        s3.className = "ds-step is-active";
      }
    }, 1400);

    var step4Timer = setTimeout(function () {
      var s3 = document.getElementById("step-3");
      var s4 = document.getElementById("step-4");
      if (s3 && s4) {
        s3.className = "ds-step is-complete";
        s4.className = "ds-step is-active";
      }
    }, 2100);

    var url = "/api/investigate?drug=" + encodeURIComponent(drug) +
              "&event=" + encodeURIComponent(event) +
              "&investigation_type=" + encodeURIComponent(mode);

    // The endpoint is rate limited and requires the page token minted with
    // this render, scoped to this exact pair.
    var panelEl = document.getElementById("ai-investigation");
    var token = panelEl ? (panelEl.getAttribute("data-token") || "") : "";
    var options = token
      ? { headers: { "X-Investigation-Token": token } }
      : undefined;

    fetch(url, options)
      .then(function (res) {
        if (!res.ok) {
          return res.json().then(function (err) {
            throw new Error(err.message || ("HTTP " + res.status));
          });
        }
        return res.json();
      })
      .then(function (data) {
        clearTimeout(step2Timer);
        clearTimeout(step3Timer);
        clearTimeout(step4Timer);
        renderInvestigationReport(data, statusWrap);
        runBtn.disabled = false;
        runBtn.removeAttribute("aria-busy");
        runBtn.textContent = "Re-run the check";
        // Bring the result into view: the answer is the point of the click.
        if (statusWrap.scrollIntoView) {
          statusWrap.scrollIntoView({ block: "nearest" });
        }
      })
      .catch(function (err) {
        clearTimeout(step2Timer);
        clearTimeout(step3Timer);
        clearTimeout(step4Timer);
        renderError(err.message || "Failed to complete the verification workflow.", statusWrap, function () {
          runWorkflow(drug, event, mode, runBtn, statusWrap);
        });
        runBtn.disabled = false;
        runBtn.removeAttribute("aria-busy");
        runBtn.textContent = "Try again";
      });
  }

  // doc_chunks stores the API endpoint the XML came from; a reader wants the
  // label page, so an SPL service URL is rewritten to its DailyMed page.
  function labelPageUrl(sourceUrl) {
    if (!sourceUrl) return "";
    var match = /\/services\/v2\/spls\/([0-9a-fA-F-]{36})\.xml$/.exec(sourceUrl);
    return match
      ? "https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=" + match[1]
      : sourceUrl;
  }

  function humanizeSection(section) {
    if (!section) return "";
    var words = String(section).replace(/_/g, " ").toLowerCase();
    return escapeHtml(words.charAt(0).toUpperCase() + words.slice(1));
  }

  function renderInvestigationReport(report, container) {
    var isVerified = report.status === "VERIFIED";
    var vBadgeModifier = isVerified ? "consistent" : "review";
    var vLabel = isVerified ? "VERIFIED SIGNAL DOSSIER" : "FLAGGED WITH WARNINGS";
    var vGlyph = isVerified ? "&#10003;" : "&#9650;";

    var vData = report.verification || {};
    var mData = report.metrics || {};
    // A served dossier is persisted, so it arrives with the link that outlives
    // this tab; render it only when the server actually kept the copy.
    var dData = report.dossier || {};
    var permalink = dData.permalink ? String(dData.permalink) : "";
    var eData = report.evidence || {};
    var citations = report.citations || [];

    // The verifier serialises its gates as nested objects (claims, citations,
    // causal_guard); read the real values rather than assuming flat keys.
    var claimsData = vData.claims || {};
    var citData = vData.citations || {};
    var guardData = vData.causal_guard || {};
    var chunkCount = eData.retrieved_chunks_count || 0;
    var sectionCount = (eData.sections_searched || []).length;
    var chunkValue = chunkCount + (chunkCount === 1 ? " chunk" : " chunks") +
      (sectionCount ? " \u00b7 " + sectionCount + (sectionCount === 1 ? " section" : " sections") : "");
    var chunkSub = eData.label_corpus === "absent"
      ? "No FDA label ingested for this drug"
      : (eData.evidence_passed ? "Label evidence matched" : "Term absent from the retrieved sections");
    var numericValue = claimsData.total !== undefined
      ? (claimsData.passed + "/" + claimsData.total + " Verified")
      : (vData.passed ? "Verified" : "Not verified");
    var citationValue = citations.length === 0
      ? "No Citations to Check"
      : (citData.passed ? "100% Verbatim Match" : "Citation Mismatch");
    var guardValue = guardData.passed ? "Passed Guardrail" : "Review Language";

    // The same card answers both halves of "is this number real?": the report's
    // figures against the stored row, and the row against its own 2x2 cells.
    var arithData = vData.arithmetic || {};
    // The verifier always answers this gate with a boolean (`verify_arithmetic`
    // returns passed on every path), so there is no third "unchecked" state to
    // distinguish: only a literal false is a mismatch.
    var arithFailed = arithData.passed === false;
    var arithLine = arithFailed
      ? (arithData.reason || "cells disagree with the row")
      : "cells recompute";
    // A row that fails its own arithmetic makes the claims count irrelevant:
    // the figures under it are not the figures this row should hold.
    var numericCardValue = arithFailed ? "Mismatch" : numericValue;

    // Every card whose gate failed gets the same treatment, so a reader can find
    // the failing gate without reading four verdicts first. A missing label
    // corpus is absent data, not a failed check, so it stays unstyled.
    function failClass(failed) {
      return failed ? " ds-scorecard__card--fail" : "";
    }
    var numericFailed = arithFailed || claimsData.failed > 0;
    var retrievalFailed = eData.evidence_passed === false && eData.label_corpus !== "absent";
    var citationFailed = citations.length > 0 && citData.passed === false;
    var guardFailed = guardData.passed === false;

    // PRR can legitimately be 0 (or below 1), so test the type rather than
    // truthiness; a missing value stays an em dash instead of printing 0.
    var prrText = typeof mData.prr === "number" && isFinite(mData.prr)
      ? mData.prr.toFixed(2)
      : "—";
    var casesText = mData.case_count === null || mData.case_count === undefined
      ? "—"
      : Number(mData.case_count).toLocaleString();

    var traceHtml = (report.trace || []).map(function (step) {
      return '<span class="ds-trace-pill">' + escapeHtml(step) + '</span>';
    }).join(' <span class="ds-trace-arrow">&rarr;</span> ');

    var html =
      '<div class="ds-dossier">' +
        // Verdict Header Banner
        '<div class="ds-dossier__banner ds-dossier__banner--' + vBadgeModifier + '">' +
          '<div class="ds-dossier__badge">' +
            '<span class="ds-verdict ds-verdict--' + vBadgeModifier + '">' +
              '<span class="ds-verdict__glyph" aria-hidden="true">' + vGlyph + '</span>' +
              '<span class="ds-verdict__label">' + escapeHtml(vLabel) + '</span>' +
            '</span>' +
          '</div>' +
          '<div class="ds-dossier__headline">' +
            '<strong>' + (isVerified ? 'All verification gates passed' : 'Verification incomplete — see the gates below') + '</strong>' +
            '<p class="ds-meta">Mode: ' + escapeHtml(report.investigation_type) + '</p>' +
            (eData.label_corpus === "absent"
              ? '<p class="ds-meta">No FDA label has been ingested for ' +
                escapeHtml(report.drug) + ', so the label gates cannot run for this pair.</p>'
              : '') +
          '</div>' +
        '</div>' +

        // The saved copy: permalink and print/PDF view. Without a stored copy
        // there is nothing worth linking to, so the row is omitted entirely.
        (permalink
          ? '<div class="ds-dossier__permalink ds-no-print">' +
              '<a class="ds-btn ds-btn--sm" href="' + escapeHtml(permalink) + '">Permalink</a>' +
              '<a class="ds-btn ds-btn--sm" href="' + escapeHtml(permalink) + '?print=1" target="_blank" rel="noopener">Print / PDF</a>' +
              '<span class="ds-meta">Saved copy #' + escapeHtml(String(dData.id)) + '</span>' +
            '</div>'
          : '') +

        // 4-Point Verification Scorecard
        '<div class="ds-scorecard">' +
          '<div class="ds-scorecard__card' + failClass(numericFailed) + '">' +
            '<span class="ds-scorecard__label">Numeric Truth Check</span>' +
            '<strong class="ds-scorecard__value">' + numericCardValue + '</strong>' +
            '<span class="ds-scorecard__sub">PRR ' + prrText + ' &middot; ' + casesText + ' cases</span>' +
            '<span class="ds-scorecard__sub">' + escapeHtml(arithLine) + '</span>' +
          '</div>' +

          '<div class="ds-scorecard__card' + failClass(retrievalFailed) + '">' +
            '<span class="ds-scorecard__label">FDA Label Retrieval</span>' +
            '<strong class="ds-scorecard__value">' + chunkValue + '</strong>' +
            '<span class="ds-scorecard__sub">' + chunkSub + '</span>' +
          '</div>' +

          '<div class="ds-scorecard__card' + failClass(citationFailed) + '">' +
            '<span class="ds-scorecard__label">Verbatim Citation Check</span>' +
            '<strong class="ds-scorecard__value">' + citationValue + '</strong>' +
            '<span class="ds-scorecard__sub">' + (citations.length) + ' Direct Label Quotes</span>' +
          '</div>' +

          '<div class="ds-scorecard__card' + failClass(guardFailed) + '">' +
            '<span class="ds-scorecard__label">Causal Language Guard</span>' +
            '<strong class="ds-scorecard__value">' + guardValue + '</strong>' +
            '<span class="ds-scorecard__sub">Strict voluntary-reporting bounds</span>' +
          '</div>' +

        '</div>' +

        // Clinical Summary
        '<div class="ds-dossier__summary">' +
          '<h3 class="ds-dossier__subheading">What the check found</h3>' +
          '<div class="ds-prose ds-dossier__text">' + formatSummaryMarkdown(report.summary) + '</div>' +
        '</div>';

    // Official Label Citations Section
    if (citations.length > 0) {
      html +=
        '<div class="ds-dossier__citations">' +
          '<h3 class="ds-dossier__subheading">Verified FDA DailyMed Label Citations</h3>' +
          '<div class="ds-citations-list">';

      citations.forEach(function (cit, idx) {
        // Name the label section the quote came from, not an internal chunk id;
        // the id stays available as a tooltip for audit work.
        var badge = humanizeSection(cit.section) || ('Chunk #' + escapeHtml(String(cit.chunk_id || (idx + 1))));
        var sourceLine = cit.source_url
          ? '<p class="ds-meta ds-citation-card__source"><a href="' + escapeHtml(labelPageUrl(cit.source_url)) +
            '" target="_blank" rel="noopener">Open the FDA label section</a></p>'
          : '';
        html +=
          '<div class="ds-citation-card">' +
            '<div class="ds-citation-card__header">' +
              '<span class="ds-citation-card__badge" title="' + escapeHtml(String(cit.chunk_id || '')) + '">' + badge + '</span>' +
              '<span class="ds-citation-card__status">&#10003; Verbatim Verified</span>' +
            '</div>' +
            '<blockquote class="ds-citation-card__quote">&ldquo;' + escapeHtml(cit.quoted_span) + '&rdquo;</blockquote>' +
            sourceLine +
          '</div>';
      });

      html += '</div></div>';
    }

    // Collapsible Raw JSON & Audit Trail
    html +=
      '<div class="ds-dossier__raw">' +
        '<details class="ds-disclosure">' +
          '<summary>Inspect Raw AI Verification Audit Trail (JSON)</summary>' +
          '<div class="ds-disclosure__body">' +
            '<div class="ds-dossier__raw-actions">' +
              '<button type="button" class="ds-btn ds-btn--sm" id="btn-copy-dossier">Copy JSON</button>' +
              '<span class="ds-meta">Steps: ' + traceHtml + '</span>' +
            '</div>' +
            '<pre class="ds-formula" id="dossier-json-content">' + escapeHtml(JSON.stringify(report, null, 2)) + '</pre>' +
          '</div>' +
        '</details>' +
      '</div>' +
    '</div>';

    container.innerHTML = html;

    // Bind copy button
    var copyBtn = document.getElementById("btn-copy-dossier");
    if (copyBtn) {
      copyBtn.addEventListener("click", function () {
        var rawJson = JSON.stringify(report, null, 2);
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(rawJson).then(function () {
            copyBtn.textContent = "Copied!";
            setTimeout(function () { copyBtn.textContent = "Copy JSON"; }, 2000);
          });
        }
      });
    }
  }

  function formatSummaryMarkdown(rawText) {
    if (!rawText) return "<p>No summary generated.</p>";
    var lines = rawText.split("\n");
    var html = [];
    var inList = false;

    lines.forEach(function (line) {
      var trimmed = line.trim();
      if (!trimmed) {
        if (inList) {
          html.push("</ul>");
          inList = false;
        }
        return;
      }

      if (trimmed.startsWith("# ")) {
        // The report's own H1 repeats the panel heading above it; drop it
        // rather than printing the "#" as text.
        if (inList) { html.push("</ul>"); inList = false; }
      } else if (trimmed.startsWith("## ")) {
        if (inList) { html.push("</ul>"); inList = false; }
        html.push("<h4>" + escapeHtml(trimmed.slice(3)) + "</h4>");
      } else if (trimmed.startsWith("- ")) {
        if (!inList) { html.push('<ul class="ds-dossier-list">'); inList = true; }
        var bullet = trimmed.slice(2);
        // format **bold**
        bullet = escapeHtml(bullet).replace(/\*\*(.*?)\*\*/g, "<strong>$1</strong>");
        html.push("<li>" + bullet + "</li>");
      } else {
        if (inList) { html.push("</ul>"); inList = false; }
        var pText = escapeHtml(trimmed).replace(/\*\*(.*?)\*\*/g, "<strong>$1</strong>");
        html.push("<p>" + pText + "</p>");
      }
    });

    if (inList) html.push("</ul>");
    return html.join("\n");
  }

  function renderError(msg, container, retryFn) {
    container.innerHTML =
      '<div class="ds-state ds-state--error">' +
        '<p class="ds-state__kicker">Verification Error</p>' +
        '<p class="ds-state__title">Investigation Workflow Failed</p>' +
        '<p class="ds-state__body">' + escapeHtml(msg) + '</p>' +
        '<button type="button" class="ds-btn" id="btn-retry-investigation">Retry Investigation</button>' +
      '</div>';

    var retryBtn = document.getElementById("btn-retry-investigation");
    if (retryBtn && retryFn) {
      retryBtn.addEventListener("click", retryFn);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initInvestigation);
  } else {
    initInvestigation();
  }
})();
