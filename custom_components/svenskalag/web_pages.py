"""Page parsing shared by the web client: page JSON, menus and bracket scanning.

Split out of web_client.py. Pure parsing: no network access and no Home
Assistant state, so it is tested without a running instance.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from typing import Any, Final

# URL month names. Hardcoded so the system locale does not matter.
MONTHS_SV = (
    "januari",
    "februari",
    "mars",
    "april",
    "maj",
    "juni",
    "juli",
    "augusti",
    "september",
    "oktober",
    "november",
    "december",
)


# eventTypeId values, taken from the activity edit form.
EVENT_TYPES = {
    1: "Träning",
    5: "Tävling",
    6: "Cup",
    7: "Match",
    10: "Läger",
    2: "Möte",
    8: "Utbildning",
    9: "Arbetspass",
    4: "Övrigt",
}


VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "source",
        "track",
        "wbr",
    }
)


_INIT_RE = re.compile(r"^\s*vm\.init\((.*)\)\s*;?\s*$", re.DOTALL)


_SCRIPT_RE = re.compile(
    r"<script\b[^>]*>(.*?)</script[^>]*>", re.DOTALL | re.IGNORECASE
)


class _PageParser(HTMLParser):
    """Collects team activity links, the <body> attributes and ng-init values."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: list[str] = []
        self.body_attrs: dict[str, str | None] = {}
        self.activity_hrefs: list[str] = []
        # Every data-ng-init/ng-init value on the page, in document order.
        self.init_values: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        if tag == "body" and not self.body_attrs:
            self.body_attrs = attr
        for name in ("data-ng-init", "ng-init"):
            value = attr.get(name)
            if value:
                self.init_values.append(value)
        # Same selector as the scraper: .//td/a[@class="invisible-link"]
        href = attr.get("href")
        if (
            tag == "a"
            and attr.get("class") == "invisible-link"
            and "td" in self._stack
            and href
        ):
            self.activity_hrefs.append(href)
        if tag not in VOID_TAGS:
            self._stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in self._stack:
            idx = len(self._stack) - 1 - self._stack[::-1].index(tag)
            del self._stack[idx:]


def _find_matching_bracket(
    text: str, start: int, opening: str = "[", closing: str = "]"
) -> int | None:
    """Return the index of the bracket that closes the one at `start`, or None."""
    depth = 0
    quote: str | None = None
    escaped = False

    for index in range(start, len(text)):
        char = text[index]

        if escaped:
            escaped = False
            continue
        if char == "\\" and quote is not None:
            escaped = True
            continue
        if char in ("'", '"'):
            if quote is None:
                quote = char
            elif quote == char:
                quote = None
            continue
        if quote is not None:
            continue

        if char == opening:
            depth += 1
        elif char == closing:
            depth -= 1
            if depth == 0:
                return index

    return None


def _count_top_level_entries(text: str) -> int:
    """Count entries in an array body. Commas inside nested [] or {} are ignored.

    A trailing comma does not add an entry.
    """
    if not text.strip():
        return 0

    count = 1
    bracket_depth = 0
    brace_depth = 0
    quote: str | None = None
    escaped = False
    last_significant = ""

    for char in text:
        if escaped:
            escaped = False
            last_significant = char
            continue
        if char == "\\" and quote is not None:
            escaped = True
            continue
        if char in ("'", '"'):
            if quote is None:
                quote = char
            elif quote == char:
                quote = None
            last_significant = char
            continue
        if quote is not None:
            continue

        if char == "[":
            bracket_depth += 1
        elif char == "]":
            bracket_depth -= 1
        elif char == "{":
            brace_depth += 1
        elif char == "}":
            brace_depth -= 1
        elif char == "," and bracket_depth == 0 and brace_depth == 0:
            count += 1

        if not char.isspace():
            last_significant = char

    if last_significant == "," and bracket_depth == 0 and brace_depth == 0:
        count -= 1
    return count


def _split_top_level(text: str) -> list[str]:
    """Split an array body on commas that are not inside strings, [] or {}."""
    entries: list[str] = []
    current: list[str] = []
    bracket_depth = 0
    brace_depth = 0
    quote: str | None = None
    escaped = False

    for char in text:
        if escaped:
            escaped = False
            current.append(char)
            continue
        if char == "\\" and quote is not None:
            escaped = True
            current.append(char)
            continue
        if char in ("'", '"'):
            if quote is None:
                quote = char
            elif quote == char:
                quote = None
            current.append(char)
            continue
        if quote is None:
            if char == "[":
                bracket_depth += 1
            elif char == "]":
                bracket_depth -= 1
            elif char == "{":
                brace_depth += 1
            elif char == "}":
                brace_depth -= 1
            elif char == "," and bracket_depth == 0 and brace_depth == 0:
                entries.append("".join(current))
                current = []
                continue
        current.append(char)

    entries.append("".join(current))
    return [entry.strip() for entry in entries if entry.strip()]


def _extract_int_field(entry: str, key: str) -> int | None:
    """Return the integer value of `key:<n>` in a JS object literal entry."""
    match = re.search(rf"""["']?{re.escape(key)}["']?\s*:\s*(-?\d+)""", entry)
    return int(match.group(1)) if match else None


def _extract_string_field(entry: str, key: str) -> str | None:
    """Return the decoded value of `key:"..."` (or `key:'...'`) in entry."""
    match = re.search(
        rf"""["']?{re.escape(key)}["']?\s*:\s*(["'])((?:\\.|(?!\1).)*)\1""", entry
    )
    return html.unescape(match.group(2)) if match else None


def _extract_bracket_field(
    entry: str, key: str, opening: str = "[", closing: str = "]"
) -> str | None:
    """Return the inner body of `key:[...]` (or `key:{...}`) in entry, or None."""
    match = re.search(
        rf"""["']?{re.escape(key)}["']?\s*:\s*{re.escape(opening)}""", entry
    )
    if not match:
        return None
    start = match.end() - 1
    end = _find_matching_bracket(entry, start, opening, closing)
    if end is None:
        return None
    return entry[start + 1 : end]


_NAV_START_RE = re.compile(r'id="navigation"')


_NAV_END_RE = re.compile(r'id="grouped-navigation"|</nav>')


# One match per sport/section toggle or per team link in the club menu.
_NAV_ITEM_RE = re.compile(
    r'<a[^>]*class="dropdown-toggle"[^>]*>\s*(?P<group>[^<]+?)\s*<span class="caret">'
    r'|<li class="(?P<cls>[^"]*)">\s*<a\s+href="/(?P<slug>[a-z0-9-]+)"[^>]*>'
    r"(?P<label>.*?)</a>",
    re.DOTALL,
)


_TAG_RE = re.compile(r"<[^>]+>")


# Fields on an edit page naming people. Dropped before a page is kept.
_PERSONAL_SERIES_KEYS: Final = ("addedByUserFullName", "scheduleEditedByUserFullName")


# Menu icons; their title attribute holds raw markup ("<nobr>Dold sida</nobr>").
_ICON_RE = re.compile(r"<i\b.*?</i>", re.DOTALL)


_TITLE_RE = re.compile(r"<title>(.*?)</title>", re.DOTALL | re.IGNORECASE)


def _page_title(html_text: str) -> str | None:
    """The page's <title>, unescaped and trimmed, or None."""
    match = _TITLE_RE.search(html_text)
    if match is None:
        return None
    return " ".join(html.unescape(match.group(1)).split()) or None


def _parse_club_nav_teams(html_text: str) -> list[dict[str, Any]] | None:
    """Return every team page in the club from the site's top menu.

    Every logged-in page carries the club menu: one dropdown per sport or
    section, listing all its team pages, including hidden (class "hidden")
    and internal (lock icon) ones. Names get the section in front when they
    don't already start with it ("Bordtennis – Turkos"), and a note for
    hidden or internal pages. Returns [{"slug", "name", "members_count"}],
    or None if the menu isn't there.
    """
    start = _NAV_START_RE.search(html_text)
    if start is None:
        return None
    end = _NAV_END_RE.search(html_text, start.end())
    nav = html_text[start.end() : end.start() if end else len(html_text)]

    teams: list[dict[str, Any]] = []
    seen: set[str] = set()
    group: str | None = None
    for match in _NAV_ITEM_RE.finditer(nav):
        if match.group("group"):
            group = html.unescape(match.group("group")).strip()
            continue
        slug = match.group("slug")
        label = match.group("label")
        name = html.unescape(_TAG_RE.sub("", _ICON_RE.sub("", label))).strip()
        # The club logo link sits before the first section and has no text.
        if group is None or not name or slug in seen:
            continue
        seen.add(slug)
        if not name.lower().startswith(group.lower()):
            name = f"{group} – {name}"
        if "hidden" in match.group("cls").split():
            name = f"{name} (dold)"
        elif "fa-lock" in label:
            name = f"{name} (intern)"
        teams.append({"slug": slug, "name": name, "members_count": None})
    return teams or None


_NEWS_URL_RE = re.compile(r"/nyheter/(\d+)/([^/?#]+)")


def _extract_meta_content(html_text: str, property_name: str) -> str | None:
    """Return the decoded content of <meta property="property_name" content="..."/>."""
    match = re.search(
        rf"""<meta property=["']{re.escape(property_name)}["'] content=["']([^"']*)["']""",
        html_text,
    )
    return html.unescape(match.group(1)) if match else None


def _parse_latest_news(final_url: str, html_text: str) -> dict[str, Any] | None:
    """Parse the article "/nyheter" redirects to into id/title/teaser/url.

    GET .../nyheter redirects straight to the latest article, so final_url
    (the URL after following that redirect) carries the article's id and
    slug. Returns None if final_url is not a news article (no news yet, or
    the site's redirect behaviour changed).
    """
    match = _NEWS_URL_RE.search(final_url)
    if not match:
        return None
    return {
        "id": int(match.group(1)),
        "title": _extract_meta_content(html_text, "og:title"),
        "teaser": _extract_meta_content(html_text, "og:description"),
        "url": final_url,
    }


_TEAM_STATS_ROW_RE = re.compile(
    r'<tr>\s*<td[^>]*class="text-narrow"[^>]*>(?P<season>.*?)</td>\s*'
    r"<td>(?P<played>\d+)</td>\s*"
    r'<td class="hidden-sm">(?P<wins>\d+)</td>\s*'
    r'<td class="hidden-sm">(?P<draws>\d+)</td>\s*'
    r'<td class="hidden-sm">(?P<losses>\d+)</td>\s*'
    r'<td[^>]*class="hidden-sm">(?P<overtime_wins>\d+)</td>\s*'
    r"<td>(?P<goal_diff>[^<]*)</td>\s*"
    r"<td>(?P<points>[^<]*)</td>\s*"
    r"</tr>",
    re.DOTALL,
)


def _parse_team_stats(html_text: str) -> list[dict[str, Any]] | None:
    """Parse the "Lagstatistik" table on .../statistik/lag into one row per season.

    Each row: {"season": str, "played": int, "wins": int, "draws": int,
    "losses": int, "overtime_wins": int, "goal_diff": str, "points": int | None}.
    "points" is None for "-", shown before any games have points (e.g. a
    season that has not started). The table lists the current/latest season
    first, same order as shown on the page. None if the table is missing
    entirely (site format changed, or this team has no stats page).
    """
    rows = list(_TEAM_STATS_ROW_RE.finditer(html_text))
    if not rows:
        return None

    result: list[dict[str, Any]] = []
    for row in rows:
        season = html.unescape(_TAG_RE.sub("", row.group("season"))).strip()
        points_text = row.group("points").strip()
        result.append(
            {
                "season": season,
                "played": int(row.group("played")),
                "wins": int(row.group("wins")),
                "draws": int(row.group("draws")),
                "losses": int(row.group("losses")),
                "overtime_wins": int(row.group("overtime_wins")),
                "goal_diff": row.group("goal_diff").strip(),
                "points": int(points_text) if points_text.isdigit() else None,
            }
        )
    return result
