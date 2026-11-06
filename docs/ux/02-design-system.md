# Phase 2 — Design system

Status: **Phase 2 complete.** The system exists and is documented; the existing
pages have **not** been rebuilt on it (that is Phase 3), so the running
application still looks exactly as it did before this phase.

Date: 2026-11-03 · Branch: `ux-redesign`

## What the phase was asked to deliver

> “Direction: *a scientific journal meets a lab notebook.* Calm, precise,
> trustworthy, editorial. Light ‘paper’ theme by default; a properly DESIGNED
> dark theme via prefers-color-scheme (not an inversion). … Deliver: tokens
> file, base CSS, reusable components …, and a shared chart module. Then STOP.”

## Files

| File | What it is |
|---|---|
| `app/static/css/tokens.css` | Every token: colour (OKLCH), type scale, spacing, measure, radii, motion, chart colours. Light + dark + explicit `[data-theme]` overrides. |
| `app/static/css/base.css` | Self-hosted `@font-face`, document defaults, headings, links, focus, skip link, layout primitives (`.ds-shell`, `.ds-prose`, `.ds-two-col`), the one reveal animation, reduced-motion handling. |
| `app/static/css/components.css` | Page header, printed data table, verdict badge, definition popover, stat line, disclosure, skeleton, empty/error state, chart frame, sparkline, button. |
| `app/static/js/ds-charts.js` | Shared SVG chart module (`line`, `bars`, `forest`, `sparkline`, `smallMultiples`) with nice ticks, reference lines, accessible summary and a “view as table” toggle. |
| `app/static/js/ds.js` | Definition popovers (tap toggle, Escape, mutual exclusion) and the single reveal observer. Progressive: popovers still open on hover/focus without it. |
| `app/static/fonts/*.woff2` | Newsreader (upright + italic) and Public Sans, latin subset, with both `OFL-*.txt` notices. |
| `app/templates/styleguide.html` | Hidden reference page at `/styleguide`. |
| `app/api/__init__.py` | `GET /styleguide` — unlinked, `noindex`, reads no database. |
| `tests/unit/test_design_tokens.py` | Token contract: contrast maths, palette completeness, self-hosting, font files. |
| `tests/integration/test_styleguide.py` | The page: renders with an unreachable database, noindex, local assets, every verdict state shown, not linked from any template. |

## Where to look at it

`/styleguide` — deliberately not in the navigation and marked
`X-Robots-Tag: noindex, nofollow`. It is the visual contract: tokens, type
scale, table, verdict badges, checklist marks, definition popovers, stat line,
disclosure, skeleton/empty/error states, and four live chart types, with a
System/Light/Dark switch for checking both palettes (`[data-theme]`).

Its figures are **fixtures**, not database values, and the page says so. It
issues no query; the database URL is never touched (a test renders it against an
unreachable URL).

## Tokens

Surfaces and text (light → dark):

| Token | Light | Dark | Used for |
|---|---|---|---|
| `--paper` | `oklch(97.5% .01 85)` | `oklch(21% .014 255)` | page ground |
| `--paper-2` | `oklch(95% .012 85)` | `oklch(25% .015 255)` | row hover, code |
| `--paper-3` | `oklch(91.5% .013 85)` | `oklch(29% .016 255)` | skeleton |
| `--ink` | `oklch(24% .02 255)` | `oklch(93% .01 85)` | body text |
| `--ink-2` | `oklch(42% .02 255)` | `oklch(80% .012 85)` | secondary text, table headers |
| `--ink-3` | `oklch(48% .018 255)` | `oklch(73% .012 85)` | meta lines |
| `--rule` / `--rule-2` | `85% .012 85` / `70% .014 85` | `34% .016 255` / `45% .016 255` | hairlines, heavier rules |
| `--link` | `oklch(45% .09 250)` | `oklch(80% .08 250)` | the only accent |
| `--focus` | `oklch(48% .13 250)` | `oklch(78% .1 250)` | focus ring |

Verdict semantics — the brief's hues, plus a text-safe variant:

| State | Fill token | Text token | Glyph |
|---|---|---|---|
| consistent | `--v-consistent` `oklch(45% .08 165)` | `--v-consistent-ink` `oklch(40% .08 165)` | ● |
| review | `--v-review` `oklch(68% .14 75)` | `--v-review-ink` `oklch(46% .11 70)` | ▲ |
| artifact | `--v-artifact` `oklch(52% .17 30)` | `--v-artifact-ink` `oklch(46% .16 30)` | ■ |
| insufficient | `--v-neutral` `oklch(52% .01 255)` | `--v-neutral-ink` `oklch(46% .01 255)` | ○ |

**Why the extra `-ink` tokens.** The brief's amber at `L=68%` is 2.30:1 on
paper — fine as a swatch or a rule, unusable as a label. Badge text therefore
uses the same hue at a darker lightness: the hue (which carries the meaning) is
preserved, the lightness is not. In dark mode the fill is already light enough
that the variant is a formality, and the test asserts that too.

No cyan, violet or indigo appears anywhere: the legacy skin's accent family is
absent by construction (`test_no_legacy_hues_or_cdn_requests`).

## Type

- **Headlines:** Newsreader, variable, `font-optical-sizing: auto`.
- **UI/body:** Public Sans, variable.
- **Mono:** system monospace stack, only for identifiers, SQL and JSON.

Both families are self-hosted woff2 (latin subset only; other scripts fall back
to the stack), served from `/static/fonts/`, with the SIL OFL notice beside
each. No `@import`, no `fonts.googleapis.com` at runtime — asserted by test.

| Step | Size | Line-height | Use |
|---|---|---|---|
| display | `clamp(2.75rem, 2.1rem + 2.4vw, 3.5rem)` (44→56) | 1.04 | once per page |
| h1 | `clamp(2rem, 1.7rem + 1.2vw, 2.25rem)` (32→36) | 1.1 | page title |
| h2 | 24px | 1.25 | section |
| h3 | 19px | 1.35 | sub-section |
| body | 17px | 1.55 | prose, measure ≤ 64ch |
| small | 15px | 1.55 | table cells, notes |
| meta | 13px | 1.45 | labels, meta lines |

Steps between levels are ≈1.5×, 1.5×, 1.26×, 1.12×: dramatic at the top, quiet
at the bottom where table density matters. Numbers use
`font-variant-numeric: tabular-nums` and are right-aligned in tables.

## Layout & shape

`--shell: 78rem` with a fluid gutter; `--measure: 64ch`; `.ds-two-col` is an
asymmetric 30ch + 1fr grid collapsing to one column below 60rem. Radii stop at
4px. No shadows, no gradients, no glows: grouping is done with hairlines and
whitespace.

## Components

Each is a class contract, not a JS widget:

| Component | Class | Notes |
|---|---|---|
| Page header | `.ds-page-header` + `__title`, `__standfirst`, `.ds-eyebrow`, `.ds-meta` | eyebrow in caps, title in serif, standfirst, meta line with `·` separators |
| Data table | `.ds-table`, `.ds-table-wrap`, `.ds-table--compact`, `.num` | heavy rule top/bottom, hairline header rule, hover tint, no clipping; `caption` styled as a table label |
| Verdict badge | `.ds-verdict`, `--consistent/--review/--artifact/--insufficient`, `--plain` | glyph + label always; `--plain` for table cells |
| Checklist mark | `.ds-check`, `--pass/--review/--fail` | ✓ ▲ ✕ beside the check name |
| Definition term | `.ds-dfn` + `__term` (`<abbr>`) + `__pop` (`role="tooltip"`) | opens on hover and `:focus-visible` in CSS; JS adds tap toggle, Escape, one at a time |
| Stat line | `.ds-statline` + `__item`, `__label`, `__value`, `__note` | rules above/below; no card, no icon |
| Disclosure | `.ds-disclosure` (`<details>`/`<summary>`) | native, keyboard accessible, +/− marker |
| Skeleton | `.ds-skeleton--text/--block/--chart` (`--shimmer` optional) | shapes match the content arriving; static under reduced motion |
| Empty / error | `.ds-state`, `.ds-state--error` + `__kicker`, `__title`, `__body`, `__action` | always names a next action; error block is `role="alert"` |
| Button | `.ds-btn` | 2px radius, rule border; no filled primary, no gradient |
| Note | `.ds-note` | the “signal ≠ causation” line: plain type, hairline above, no banner |

Components are prefixed `ds-` so they can coexist with the legacy stylesheet
until Phase 3 replaces it. Loading `base.css` globally today would fight
`index.css` for `body`, headings and `.data-table`.

## Charts

`DS.chart.*` draws SVG by hand. Shared rules, enforced by the module rather
than by discipline:

- nice 1/2/5 × 10ⁿ ticks; axis labels carry the unit;
- light horizontal rules only; direct labels instead of a legend;
- threshold lines dashed and annotated (`refs`);
- log scale for ratios (`forest`), linear elsewhere;
- every chart exposes an accessible summary in `<figcaption>` (referenced by
  `aria-labelledby`) and a “View as table” `<details>` built from the plotted
  numbers — the table is never a second, hand-copied source of truth;
- colours come from CSS classes (`.ds-series-line`, `.ds-bar`, `.ds-dot`,
  `.ds-ref-line` …) reading `--chart-*` tokens, never inline hex;
- `smallMultiples` shares one x axis and one y scale so panel heights compare;
- the reveal is the only motion and is skipped under `prefers-reduced-motion`.

API: `line(container, {points, yLabel, xLabel, refs, yMin, yMax, caption, summary})`,
`bars(container, {bars, overlay, refs, …})`,
`forest(container, {rows: [{label, estimate, lo, hi, hollow}], refs})`,
`sparkline(container, {values, summary})`,
`smallMultiples(container, {panels, yMax})`, plus `niceTicks` and `format`.

## Accessibility — measured, not asserted

Contrast computed from the tokens by converting OKLCH → sRGB (OKLab matrices)
and applying the WCAG 2.1 formula; the same maths runs in
`tests/unit/test_design_tokens.py`.

| Pair | Light | Dark | Required |
|---|---|---|---|
| `--ink` on `--paper` | **15.30** | **14.41** | 7.0 (AAA) |
| `--ink-2` on `--paper` | 7.86 | 9.48 | 4.5 |
| `--ink-3` on `--paper` | 6.08 | 7.41 | 4.5 |
| `--link` on `--paper` | 6.90 | 9.53 | 4.5 |
| `--focus` ring on `--paper` | 6.08 | 8.90 | 3.0 |
| consistent ink on its fill | 7.49 | 6.96 | 4.5 |
| review ink on its fill | 6.26 | 7.73 | 4.5 |
| artifact ink on its fill | 6.31 | 6.63 | 4.5 |
| insufficient ink on its fill | 5.80 | 6.80 | 4.5 |
| brief amber fill on paper | **2.30** (fails, by design) | 11.4 (fine) | 4.5 |

Also: paper is `(250,246,239)` and ink `(25,32,41)` in light — no pure white or
black in the palette; the skip link is the first tab stop; focus is
`:focus-visible` with a 2px ring and 2px offset and is never removed; verdicts
carry a glyph and a text label so colour is never the only signal; the
definition popover is reachable by keyboard and closable with Escape; the
shimmer and the reveal both disappear under `prefers-reduced-motion`.

## Decisions that need your eye

1. **The CSS is not loaded globally yet.** Only `/styleguide` links the three
   new stylesheets. Loading `base.css` now would half-restyle the old UI and
   fight `index.css`, so Phase 3 swaps the `base.html` links and deletes
   `index.css` in one move.
2. **Verdict label wording is a placeholder.** “Reporting pattern artifact”,
   “Review as possibly confounded”, “Consistent across quarters”, “Insufficient
   evidence” match the brief's language; Phase 4 wires the real verdict service
   and the wording can change without touching a token.
3. **Two extra `-ink` verdict tokens** (explained above). If you would rather
   the badges use the brief's exact lightness and accept ~2.3:1 on paper, say
   so and I will remove them — I would argue against it.
4. **Fonts are the latin subset only** (Newsreader roman + italic, Public Sans
   roman), 305 KB total, no network requests. Cyrillic/Greek/CJK fall back to
   the system stack; add subsets only if the corpus needs them.
5. **The styleguide page uses a few inline layout styles** for swatch sizing.
   That is scaffolding for a reference page; the components themselves contain
   no literal colour, size or radius.

## Commits

| Step | Commit | Contents |
|---|---|---|
| Foundations | `df0f111` | fonts, `tokens.css`, `base.css` |
| Components | `a1301bc` | `components.css`, `ds.js` |
| Charts | `62f8e00` | `ds-charts.js` |
| Styleguide + tests | `0dcc660` | `styleguide.html`, `/styleguide` route, 47 new tests |
| This report | current commit | `docs/ux/02-design-system.md` |

## Verification

| Check | Result |
|---|---|
| `pytest tests/unit/test_design_tokens.py tests/integration/test_styleguide.py -q` | **exit 0, 47 passed** |
| `.venv/bin/python -m pytest -q` (full suite) | **exit 0, 553 passed**, no failures, no skips |
| `node --check app/static/js/ds-charts.js` and `ds.js` | both parse |
| `/styleguide` rendered against an unreachable database URL | 200, every asset served, ≥ 1 KB each |
| External requests in the page HTML | none |
| Committed blob for `app/api/__init__.py` | contains only the styleguide route; the unrelated path-converter hunks stayed out of every Phase 2 commit |

## Not done (deliberately)

- No screenshots or browser pass: Phase 6 owns screenshots and the
  accessibility sweep. Everything above is measured from tokens and markup.
- No print stylesheet (Phase 3, signal pages).
- No user-facing theme switch; dark follows `prefers-color-scheme`
  (`[data-theme]` exists for testing the styleguide).
- No icons, illustrations or logo; the brand mark is Phase 3's call.
