"""Design-system token tests (Phase 2).

These pin the two contracts that a stylesheet is otherwise free to break
silently:

1. Contrast. Every documented text/background pair is checked in both themes
   by converting the OKLCH tokens to sRGB and computing the WCAG ratio. The
   brief's raw amber fails AA on paper on purpose — the test asserts that, so
   the darker ``--v-review-ink`` variant cannot be mistaken for decoration
   and quietly dropped.
2. Self-hosting. No CSS file may fetch anything from the network, and every
   @font-face must point at a font file that exists in the repository.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[2] / "app" / "static"
TOKENS = STATIC / "css" / "tokens.css"
BASE = STATIC / "css" / "base.css"
COMPONENTS = STATIC / "css" / "components.css"
FONTS = STATIC / "fonts"

THEMES = {"light": 'data-theme="light"', "dark": 'data-theme="dark"'}

# (foreground, background, minimum ratio)
PAIRS = [
    ("ink", "paper", 7.0),          # body copy — AAA
    ("ink-2", "paper", 4.5),        # secondary copy and table headers
    ("ink-3", "paper", 4.5),        # meta lines
    ("link", "paper", 4.5),         # links are underlined as well
    ("link-hover", "paper", 4.5),
    ("chart-axis-text", "paper", 4.5),
    ("focus", "paper", 3.0),        # focus ring is a non-text indicator
    ("v-consistent-ink", "v-consistent-bg", 4.5),
    ("v-review-ink", "v-review-bg", 4.5),
    ("v-artifact-ink", "v-artifact-bg", 4.5),
    ("v-neutral-ink", "v-neutral-bg", 4.5),
    ("v-consistent-ink", "paper", 4.5),
    ("v-review-ink", "paper", 4.5),
    ("v-artifact-ink", "paper", 4.5),
    ("v-neutral-ink", "paper", 4.5),
]


# --- colour maths --------------------------------------------------------

def oklch_to_srgb(value: str) -> tuple[float, float, float]:
    """OKLCH (L%, C, h) -> sRGB in 0..1, using the OKLab matrices."""
    match = re.match(r"oklch\(\s*([\d.]+)%\s+([\d.]+)\s+([\d.]+)\s*\)", value.strip())
    assert match, f"not an opaque OKLCH colour: {value!r}"
    lightness = float(match.group(1)) / 100
    chroma = float(match.group(2))
    hue = math.radians(float(match.group(3)))
    a = chroma * math.cos(hue)
    b = chroma * math.sin(hue)

    l_ = lightness + 0.3963377774 * a + 0.2158037573 * b
    m_ = lightness - 0.1055613458 * a - 0.0638541728 * b
    s_ = lightness - 0.0894841775 * a - 1.2914855480 * b
    l, m, s = l_**3, m_**3, s_**3

    linear = (
        4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
        -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
        -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s,
    )

    def gamma(channel: float) -> float:
        channel = min(1.0, max(0.0, channel))
        if channel <= 0.0031308:
            return 12.92 * channel
        return 1.055 * channel ** (1 / 2.4) - 0.055

    return tuple(gamma(channel) for channel in linear)  # type: ignore[return-value]


def relative_luminance(rgb: tuple[float, float, float]) -> float:
    def linearise(channel: float) -> float:
        if channel <= 0.04045:
            return channel / 12.92
        return ((channel + 0.055) / 1.055) ** 2.4

    r, g, b = (linearise(channel) for channel in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(first: str, second: str) -> float:
    a = relative_luminance(oklch_to_srgb(first))
    b = relative_luminance(oklch_to_srgb(second))
    high, low = max(a, b), min(a, b)
    return (high + 0.05) / (low + 0.05)


# --- token extraction ----------------------------------------------------

def root_tokens() -> dict[str, str]:
    """Tokens from the base `:root` block (theme-independent structure)."""
    text = TOKENS.read_text(encoding="utf-8")
    start = text.index(":root {")
    block = text[start : text.index("\n}", start)]
    return {
        name: value.strip()
        for name, value in re.findall(r"(--[\w-]+):\s*([^;]+);", block)
    }


def theme_tokens(theme: str) -> dict[str, str]:
    """Tokens from the explicit `:root[data-theme="X"]` block."""
    text = TOKENS.read_text(encoding="utf-8")
    marker = THEMES[theme]
    start = text.index(f":root[{marker}] {{")
    block = text[start : text.index("\n}", start)]
    return {
        name: value.strip()
        for name, value in re.findall(r"(--[\w-]+):\s*([^;]+);", block)
    }


@pytest.mark.parametrize("theme", sorted(THEMES))
@pytest.mark.parametrize("foreground,background,minimum", PAIRS)
def test_documented_pairs_meet_contrast(theme, foreground, background, minimum):
    tokens = theme_tokens(theme)
    colour = tokens[f"--{foreground}"]
    surface = tokens[f"--{background}"]
    ratio = contrast(colour, surface)
    assert ratio >= minimum, (
        f"{theme}: --{foreground} on --{background} is {ratio:.2f}:1, "
        f"needs {minimum}:1"
    )


@pytest.mark.parametrize("theme", sorted(THEMES))
def test_neutrals_are_tinted_not_pure(theme):
    tokens = theme_tokens(theme)
    for name in ("--paper", "--ink"):
        channels = [round(c * 255) for c in oklch_to_srgb(tokens[name])]
        assert all(0 < c < 255 for c in channels), f"{theme}: {name} is pure black/white"


def test_brief_amber_needs_its_ink_variant_on_paper():
    """On light paper the brief's amber is a fill, not text: it fails AA.

    If this ever passes, the -ink variants could be simplified — until then a
    badge label must use them.
    """
    tokens = theme_tokens("light")
    fill = contrast(tokens["--v-review"], tokens["--paper"])
    ink = contrast(tokens["--v-review-ink"], tokens["--paper"])
    assert fill < 4.5 < ink


def test_in_dark_the_amber_fill_is_already_text_safe():
    tokens = theme_tokens("dark")
    fill = contrast(tokens["--v-review"], tokens["--paper"])
    assert fill >= 4.5


def test_light_and_dark_define_the_same_token_names():
    light = set(theme_tokens("light"))
    dark = set(theme_tokens("dark"))
    assert light == dark, f"missing in dark: {light - dark}; extra: {dark - light}"


def test_required_tokens_exist():
    tokens = root_tokens()
    for name in (
        "--paper", "--paper-2", "--paper-3", "--ink", "--ink-2", "--ink-3",
        "--rule", "--rule-2", "--link", "--focus",
        "--font-serif", "--font-sans", "--font-mono",
        "--fs-display", "--fs-h1", "--fs-h2", "--fs-h3", "--fs-body",
        "--measure", "--r-2", "--chart-line", "--chart-grid",
    ):
        assert name in tokens, f"missing token {name}"


def test_no_legacy_hues_or_cdn_requests():
    legacy = ("#06b6d4", "#8b5cf6", "#7c3aed", "#a855f7")
    for path in (TOKENS, BASE, COMPONENTS):
        text = path.read_text(encoding="utf-8").lower()
        for hue in legacy:
            assert hue not in text, f"{path.name} still references {hue}"
        # No colour *value* may be a legacy accent name.
        named = re.findall(r"(?::|,\s*)\s*(cyan|violet|indigo|magenta)\b", text)
        assert not named, f"{path.name} uses a legacy accent: {named}"
        for match in re.findall(r"url\((https?://[^)]+)\)", text):
            pytest.fail(f"{path.name} fetches an external asset: {match}")


def test_font_faces_are_local_files_that_exist():
    css = BASE.read_text(encoding="utf-8")
    urls = re.findall(r'url\("(/static/fonts/[^"]+)"\)', css)
    assert urls, "base.css declares no self-hosted font faces"
    for url in urls:
        path = STATIC / url[len("/static/") :]
        assert path.is_file(), f"missing font file {path}"
        assert path.stat().st_size > 5000, f"{path} looks truncated"
    assert "fonts.googleapis.com" not in css
    assert "fonts.gstatic.com" not in css


def test_font_licences_are_present():
    notices = list(FONTS.glob("OFL-*.txt"))
    assert len(notices) >= 2, "both self-hosted families need their OFL notice"
