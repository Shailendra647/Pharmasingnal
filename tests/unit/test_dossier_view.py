"""The permalink view renders the stored report without trusting it as HTML.

The panel draws its dossier in the browser; a permalink has to render the same
stored text with no script at all, because it may be printed or saved as a PDF.
These pin the two pieces that make that safe: a small markdown subset that
escapes before it decorates, and the DailyMed rewrite the panel also applies.
"""
from __future__ import annotations

from app.services.dossier_view import label_page_url, summary_html


def test_the_summary_renders_headings_bullets_and_bold():
    html = str(summary_html("# Report\n## 1. Evidence\n- **PRR:** 9.18\nPlain line"))
    # The page already has its own H1.
    assert "# Report" not in html
    assert "<h4>1. Evidence</h4>" in html
    assert '<ul class="ds-dossier-list">' in html
    assert "<li><strong>PRR:</strong> 9.18</li>" in html
    assert "<p>Plain line</p>" in html


def test_stored_text_can_never_become_markup():
    html = str(summary_html('<img src=x onerror="alert(1)"> **<b>**'))
    assert "<img" not in html
    assert "&lt;img" in html
    assert "<b>" not in html


def test_a_missing_summary_says_so():
    assert "No summary was stored" in str(summary_html(None))


def test_a_label_citation_links_to_its_dailymed_page():
    set_id = "01234567-89ab-cdef-0123-456789abcdef"
    source = f"https://dailymed.nlm.nih.gov/dailymed/services/v2/spls/{set_id}.xml"
    assert label_page_url(source) == (
        "https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=" + set_id)
    # Anything that is not an SPL service URL is handed back untouched.
    assert label_page_url("https://example.test/label") == "https://example.test/label"
    assert label_page_url(None) == ""
