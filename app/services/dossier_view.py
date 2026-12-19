"""Render a stored dossier for the permalink page, with no JavaScript at all.

The signal panel draws its dossier client-side from the API payload
(app/static/js/ds-investigation.js). A permalink has to survive the tab that
produced it: it may be opened directly, printed, or saved as a PDF, so the same
stored text is rendered here instead of being handed to a script.

Both helpers implement exactly what the panel already does and nothing more — a
small markdown subset for the workflow's summary, and the DailyMed page URL for
a label citation — so the two views cannot drift into different stories about
the same stored facts.
"""
from __future__ import annotations

import re

from markupsafe import Markup, escape

# **bold** is the only inline markup the workflow's summary uses.
_BOLD = re.compile(r"\*\*(.+?)\*\*")

# doc_chunks stores the SPL service endpoint the XML came from; a reader wants
# the label page. Same rewrite as labelPageUrl() in ds-investigation.js.
_SPL_SERVICE = re.compile(r"/services/v2/spls/([0-9a-fA-F-]{36})\.xml$")


def _inline(text: str) -> Markup:
    """Escape first, then add <strong> — stored text is never trusted as HTML."""
    escaped = str(escape(text))
    return Markup(_BOLD.sub(r"<strong>\1</strong>", escaped))


def summary_html(text: str | None) -> Markup:
    """The workflow's summary as headings, bullets and paragraphs.

    The report's own H1 repeats the page heading above it, so it is dropped
    rather than printed as a stray line (the panel does the same).
    """
    if not text:
        return Markup("<p>No summary was stored with this dossier.</p>")

    blocks: list[str] = []
    in_list = False
    for raw in str(text).splitlines():
        line = raw.strip()
        if not line:
            if in_list:
                blocks.append("</ul>")
                in_list = False
            continue
        if line.startswith("## "):
            if in_list:
                blocks.append("</ul>")
                in_list = False
            # h3, not h4: the page above is h1 with h2 sections, so an h4
            # skipped a level on every dossier permalink (measured: 1 skip).
            blocks.append(f"<h3>{_inline(line[3:])}</h3>")
        elif line.startswith("# "):
            if in_list:
                blocks.append("</ul>")
                in_list = False
        elif line.startswith("- "):
            if not in_list:
                blocks.append('<ul class="ds-dossier-list">')
                in_list = True
            blocks.append(f"<li>{_inline(line[2:])}</li>")
        else:
            if in_list:
                blocks.append("</ul>")
                in_list = False
            blocks.append(f"<p>{_inline(line)}</p>")
    if in_list:
        blocks.append("</ul>")
    return Markup("\n".join(blocks))


def label_page_url(source_url: str | None) -> str:
    """The DailyMed page for a stored SPL service URL; anything else unchanged."""
    if not source_url:
        return ""
    match = _SPL_SERVICE.search(str(source_url))
    if not match:
        return str(source_url)
    return ("https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid="
            + match.group(1))
