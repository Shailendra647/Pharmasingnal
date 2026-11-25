#!/usr/bin/env python3
"""Fail the gate when the suite skips anything that is not on the known list.

A skip is how a test disappears while the build stays green. The socket-DSN bug
in tests/conftest.py hid seven integration tests behind "PostgreSQL not
available" skips and nothing noticed, because a skipped test is neither a pass
nor a failure. require_database() now fails under CI, which covers that cause;
this covers the rest — any other skip, in code someone adds later.

The input is pytest's own `-rs` summary (a file, or stdin):

    SKIPPED [1] tests/unit/test_bootstrap.py:698: needs a pre-3.10 interpreter

Each entry in KNOWN_SKIPS is allowed exactly as many times as it is listed, so
a second copy of a known skip still fails. An entry that no longer skips is a
note, not a failure: that is good news, and only a person can decide it is gone
for good.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

# What this suite may skip on a Linux runner, and why. Adding a line here is a
# decision to run the suite smaller than it is; the reason has to say why that
# is acceptable, because the log prints it.
KNOWN_SKIPS: dict[tuple[str, str], int] = {
    ("tests/unit/test_bootstrap.py", "needs a pre-3.10 interpreter"): 1,
}

# `SKIPPED [2] path/to/test.py:123: reason`
_SKIPPED_LINE = re.compile(r"^SKIPPED \[(\d+)\] (\S+?):(\d+): (.*?)\s*$")


def parse_summary(text: str) -> list[tuple[str, str]]:
    """Every skip the summary lists, expanded by its count."""
    skips: list[tuple[str, str]] = []
    for line in text.splitlines():
        match = _SKIPPED_LINE.match(line)
        if not match:
            continue
        count, location, _line, reason = match.groups()
        skips.extend([(location, reason)] * int(count))
    return skips


def budget(skips: list[tuple[str, str]]) -> tuple[list, list]:
    """(unexplained, unused): skips no entry covers, entries that did not fire."""
    remaining = dict(KNOWN_SKIPS)
    unexplained: list[tuple[str, str]] = []
    for location, reason in skips:
        for entry in remaining:
            if remaining[entry] and entry[0] == location and reason.startswith(entry[1]):
                remaining[entry] -= 1
                break
        else:
            unexplained.append((location, reason))
    unused = [entry for entry, left in remaining.items() if left]
    return unexplained, unused


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    text = (Path(args[0]).read_text(encoding="utf-8", errors="replace")
            if args else sys.stdin.read())
    skips = parse_summary(text)
    unexplained, unused = budget(skips)

    for location, reason in unexplained:
        print(f"[skips] not on the budget: {location}: {reason}", file=sys.stderr)
    if unexplained:
        print(
            f"[skips] {len(unexplained)} unexpected skip(s). A test that cannot "
            "run here must fail (tests/conftest.py: require_database), not skip; "
            "if it genuinely cannot run on this platform, add it to KNOWN_SKIPS "
            "in scripts/check_skip_budget.py with its reason.",
            file=sys.stderr,
        )
        return 1
    for location, reason in unused:
        print(f"[skips] no longer skipping, prune the budget: {location} ({reason})")
    print(f"[skips] {len(skips)} skip(s), every one on the budget")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
