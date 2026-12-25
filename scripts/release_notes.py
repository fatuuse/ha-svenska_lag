"""Print one version's section of CHANGELOG.md, for the GitHub release notes.

Usage: python scripts/release_notes.py 0.3.8 [CHANGELOG.md]

Finds the heading for the version (## 0.3.8, ## v0.3.8, ## [0.3.8], with or
without a date after it, at heading level 2 or 3) and prints everything up to
the next heading of the same or a higher level. Exit code 1 when the file or
the section is missing or empty, so the workflow can keep the generated notes.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path


def section(changelog: str, version: str) -> str | None:
    """The body under the version's heading, stripped; None if not found."""
    wanted = version.lstrip("v")
    heading = re.compile(
        rf"^(#{{2,3}})\s*\[?v?{re.escape(wanted)}\]?(?:\s|$|[-–—(])", re.MULTILINE
    )
    match = heading.search(changelog)
    if match is None:
        return None
    level = len(match.group(1))
    line_end = changelog.find("\n", match.start())
    start = len(changelog) if line_end == -1 else line_end + 1
    end_pattern = re.compile(rf"^#{{1,{level}}}\s", re.MULTILINE)
    end_match = end_pattern.search(changelog, start)
    body = changelog[start : end_match.start() if end_match else len(changelog)]
    body = body.strip()
    return body or None


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    path = Path(argv[2] if len(argv) > 2 else "CHANGELOG.md")
    if not path.is_file():
        print(f"{path} not found", file=sys.stderr)
        return 1
    body = section(path.read_text(encoding="utf-8"), argv[1])
    if body is None:
        print(f"No section for {argv[1]} in {path}", file=sys.stderr)
        return 1
    print(body)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
