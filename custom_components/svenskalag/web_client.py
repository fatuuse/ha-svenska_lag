"""Username and password access to a Svenskalag team site.

Mirrors the scraper's flow: log in through the team's /logga-in form, read
the team's monthly calendar pages for activity links, and read each activity
page. The activity page carries its data as JSON inside
data-ng-init="vm.init({...})". That JSON has the series settings and a
"schedules" list with one entry per occurrence, including invitation status.

This is web scraping, not a documented API, so it may break if the site
changes.
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from typing import Any, Final
from urllib.parse import urljoin, urlparse

import aiohttp
from homeassistant.util import dt as dt_util

from .admin_page import parse_admin_page, parse_invitations_by_person
from .api import SvenskalagAuthError, SvenskalagError
from .const import (
    DETAIL_LOOKAHEAD_DAYS,
    DETAIL_MAX_AGE,
    EDIT_PAGE_FAR_MAX_AGE,
    EDIT_PAGE_NEAR_DAYS,
    EDIT_PAGE_NEAR_MAX_AGE,
    FAR_MONTH_MAX_AGE,
    MAX_UNREADABLE_PAGES,
    PRE_START_REFRESH,
    SHARED_PAGE_MAX_AGE,
    SMS_BALANCE_MAX_AGE,
    SmsRecipientType,
)

_LOGGER = logging.getLogger(__name__)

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


def _activity_from_link(url: str, team_slug: str) -> tuple[str, bool] | None:
    """Return (activity id, is_match) for this team's activity links, otherwise None.

    Real links look like /<team>/aktivitet/<id>/<name> for trainings and
    /<team>/match/<id>/<opponent> for matches. Links to other teams and other
    pages (news, members) return None.
    """
    parts = [part for part in urlparse(url).path.split("/") if part]
    if len(parts) < 3 or parts[0] != team_slug:
        return None
    kind, ident = parts[1], parts[2]
    if kind not in ("aktivitet", "match") or not ident.isdigit():
        return None
    return ident, kind == "match"


def _to_aware_iso(value: Any, tz) -> str | None:
    """Parse a timestamp from the site and return it as ISO 8601 with timezone."""
    if not value or not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    return parsed.isoformat()


def _months_between(first: date, last: date) -> list[tuple[int, int]]:
    """Every (year, month) from the month of `first` through the month of `last`."""
    months: list[tuple[int, int]] = []
    year, month = first.year, first.month
    while (year, month) <= (last.year, last.month):
        months.append((year, month))
        month += 1
        if month > 12:
            month = 1
            year += 1
    return months


def _months_in_window(today: date) -> list[tuple[int, int]]:
    """Previous month through two months ahead, as (year, month)."""
    months: list[tuple[int, int]] = []
    for offset in range(-1, 3):
        year, month = today.year, today.month + offset
        while month < 1:
            month += 12
            year -= 1
        while month > 12:
            month -= 12
            year += 1
        months.append((year, month))
    return months


def _single_occurrence(data: dict[str, Any]) -> dict[str, Any]:
    """Turn a single-occurrence page (for example a match) into a schedule entry."""
    day = data.get("scheduleDate")
    start, end = data.get("startTime"), data.get("endTime")
    return {
        "id": data.get("scheduleId"),
        "text": data.get("scheduleText"),
        "scheduleDate": f"{day}T{start}:00" if day and start else day,
        "scheduleToDate": f"{day}T{end}:00" if day and end else None,
        "place": data.get("place"),
        "recipients": None,
        "firstInvite": None,
        "secondInvite": None,
        "message": None,
    }


def _parse_activity_page(html: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return (series settings, schedules) from an activity edit page."""
    parser = _PageParser()
    parser.feed(html)
    # Historically on <body>; accept vm.init(...) on any element in case the
    # site moves it.
    if not parser.init_values:
        raise SvenskalagError("Aktivitetssidan saknar förväntad data (data-ng-init)")
    match = next(
        (m for value in parser.init_values if (m := _INIT_RE.match(value))), None
    )
    if not match:
        raise SvenskalagError("Aktivitetssidans data hade ett oväntat format")
    try:
        data = json.loads(match.group(1))
    except ValueError as err:
        raise SvenskalagError(
            f"Aktivitetssidans data är inte giltig JSON: {err}"
        ) from err
    schedules = data.get("schedules")
    if not schedules and data.get("scheduleDate"):
        # Matches, and activities with no linked occurrences ("schedules": []),
        # have one occurrence: the page itself.
        schedules = [_single_occurrence(data)]
    if not isinstance(schedules, list):
        raise SvenskalagError("Aktivitetssidans data saknar schemalista")
    return data, schedules


def _has_schedule_within(
    schedules: list[dict[str, Any]],
    now: datetime,
    tz: Any,
    days: int = DETAIL_LOOKAHEAD_DAYS,
) -> bool:
    """Whether at least one occurrence starts within `days` (or already started).

    Series with none within DETAIL_LOOKAHEAD_DAYS are far enough out that
    their invite rows are not worth an extra request: _map_schedule falls
    back to the schedule's own `firstInvite` field, already on the page.
    """
    cutoff = now + timedelta(days=days)
    for schedule in schedules:
        start_iso = _to_aware_iso(schedule.get("scheduleDate"), tz)
        if start_iso is not None and datetime.fromisoformat(start_iso) <= cutoff:
            return True
    return False


def _refresh_points(start: datetime, end: datetime | None) -> list[datetime]:
    """When an activity's attendance and invites are worth reading again."""
    return [start - PRE_START_REFRESH, start, end or start]


def _is_due(fetched_at: datetime | None, now: datetime, points: list[datetime]) -> bool:
    """Read again if never read, older than DETAIL_MAX_AGE, or a refresh point
    has passed since it was read."""
    if fetched_at is None or now - fetched_at >= DETAIL_MAX_AGE:
        return True
    return any(fetched_at < point <= now for point in points)


def _schedule_points(schedules: list[dict[str, Any]], tz: Any) -> list[datetime]:
    points: list[datetime] = []
    for schedule in schedules:
        start_iso = _to_aware_iso(schedule.get("scheduleDate"), tz)
        if start_iso is None:
            continue
        end_iso = _to_aware_iso(schedule.get("scheduleToDate"), tz)
        points += _refresh_points(
            datetime.fromisoformat(start_iso),
            datetime.fromisoformat(end_iso) if end_iso else None,
        )
    return points


def _map_schedule(
    series: dict[str, Any],
    schedule: dict[str, Any],
    team_slug: str,
    is_game: bool,
    web_url: str,
    tz,
    invite: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Convert one occurrence in a series into the API's activity shape.

    invite is the summary from the invites endpoint (see _summarize_invites).
    When it is missing, the schedule's own fields are used instead.
    """
    start = _to_aware_iso(schedule.get("scheduleDate"), tz)
    if start is None:
        return None
    start_dt = datetime.fromisoformat(start)

    gathering_at = None
    gathering_minutes = series.get("gatheringTime")
    if isinstance(gathering_minutes, str) and gathering_minutes.isdigit():
        gathering_at = (
            start_dt - timedelta(minutes=int(gathering_minutes))
        ).isoformat()

    info = invite or {}
    recipients = info.get("recipients")
    schedule_recipients = schedule.get("recipients")
    if recipients is None and isinstance(schedule_recipients, list):
        recipients = len(schedule_recipients)

    invited_at = _to_aware_iso(info.get("invitedAt"), tz) or _to_aware_iso(
        schedule.get("firstInvite"), tz
    )
    event_type_id = series.get("eventTypeId")
    type_name = (
        EVENT_TYPES.get(event_type_id) if isinstance(event_type_id, int) else None
    )
    return {
        "id": schedule.get("id"),
        "title": schedule.get("text") or series.get("scheduleText"),
        "typeId": event_type_id,
        "typeName": type_name,
        "teamName": team_slug,
        "isGame": is_game,
        "opponent": series.get("opponent"),
        "isHome": series.get("isHomeMatch"),
        "startsAt": start,
        "endsAt": _to_aware_iso(schedule.get("scheduleToDate"), tz) or start,
        "location": schedule.get("place") or series.get("place"),
        "gatheringAt": gathering_at,
        "gatheringLocation": series.get("gatheringPlace") or None,
        "isCancelled": False,
        "isPostponed": False,
        # Left out: the site's "reply by" setting is relative and not yet mapped.
        "replyDeadline": None,
        "reply": None,
        "webUrl": web_url,
        "invitation": {
            "invitedAt": invited_at,
            "plannedAt": _to_aware_iso(info.get("plannedAt"), tz),
            "secondInviteAt": _to_aware_iso(schedule.get("secondInvite"), tz),
            "recipients": recipients,
            "reminders": info.get("reminders", 0),
            "message": schedule.get("message"),
        },
        # Filled in for upcoming activities from the presence page.
        "attendingCount": None,
        "attendingLeaders": None,
        "attendingPlayers": None,
    }


_ATTENDING_MEMBERS_RE = re.compile(
    r"""["']?attendingMembers["']?\s*[:=]\s*\[""",
    re.IGNORECASE,
)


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


def _parse_attending_count(html: str) -> tuple[int | None, list[str]]:
    """Return (number attending, found keys) from the presence page.

    Looks for the attendingMembers array in the head scripts and counts its
    top-level entries. This is not a JavaScript parser. Returns (None, []) if
    the field is missing, and (None, [...]) if the array is incomplete.
    """
    head = html.split("</head>", 1)[0]

    for match in _SCRIPT_RE.finditer(head):
        script = match.group(1)
        member_match = _ATTENDING_MEMBERS_RE.search(script)
        if not member_match:
            continue

        # The match ends just after the opening bracket.
        array_start = member_match.end() - 1
        array_end = _find_matching_bracket(script, array_start)
        if array_end is None:
            return None, ["attendingMembers"]

        array_content = script[array_start + 1 : array_end]
        return _count_top_level_entries(array_content), ["attendingMembers"]

    return None, []


_MEMBER_TYPES_RE = re.compile(
    r"""["']?(?:memberTypeIds|memberTypes)["']?\s*:\s*\[([^\]]*)\]""",
    re.IGNORECASE,
)
# The presence page's real attendee records carry a single memberTypeId (int)
# and isLeader/isPlayer booleans, not the memberTypeIds/memberTypes array
# above. That array form is kept as a fallback in case another page uses it.
_IS_LEADER_RE = re.compile(r"""["']?isLeader["']?\s*:\s*(true|false)""", re.IGNORECASE)
_MEMBER_TYPE_ID_RE = re.compile(r"""["']?memberTypeId["']?\s*:\s*(\d+)""")
_FIELD_NAME_RE = re.compile(r"""["']?([A-Za-z_]\w*)["']?\s*:""")
# Member type ids from the activity page: 1 = Spelare, 2 = Ledare.
LEADER_TYPE_ID = 2
PLAYER_TYPE_ID = 1
# Member type id on the "Nytt SMS" page's recipients: 4 = a player's own
# guardian (always nested inside that player's "guardians" list, never a
# top-level recipient on its own). Confirmed against real site traffic.
GUARDIAN_TYPE_ID = 4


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


def _parse_sms_recipients(entries_text: str) -> list[dict[str, Any]]:
    """Parse one role/team's recipients array body from the "Nytt SMS" page.

    Returns a list of {"user_id": int, "member_type_id": int,
    "guardian_ids": list[int]}. Field meanings confirmed against real site
    traffic: memberTypeId is 1 for a player, 2 for a leader; a player's own
    nested "guardians" list holds that player's guardians (memberTypeId 4),
    which never appear as their own top-level recipient entries.
    """
    recipients: list[dict[str, Any]] = []
    for entry in _split_top_level(entries_text):
        user_id = _extract_int_field(entry, "userId")
        member_type_id = _extract_int_field(entry, "memberTypeId")
        if user_id is None or member_type_id is None:
            continue
        guardian_ids: list[int] = []
        guardians_body = _extract_bracket_field(entry, "guardians")
        if guardians_body:
            for guardian_entry in _split_top_level(guardians_body):
                guardian_id = _extract_int_field(guardian_entry, "userId")
                if guardian_id is not None:
                    guardian_ids.append(guardian_id)
        recipients.append(
            {
                "user_id": user_id,
                "member_type_id": member_type_id,
                "guardian_ids": guardian_ids,
            }
        )
    return recipients


def _parse_sms_roster(
    html: str, team_id: int
) -> dict[str, list[dict[str, Any]]] | None:
    """Return one team's SMS recipients from the "Nytt SMS" page.

    Returns {"players": [...], "leaders": [...]}, each entry
    {"user_id": int, "guardian_ids": list[int]} (always [] for a leader).
    Returns None if the page carries no roleItems payload at all (site
    format changed, or the admin lacks rights to send SMS).
    """
    start = html.find("roleItems:")
    if start == -1:
        return None
    start += len("roleItems:")
    while start < len(html) and html[start] != "[":
        start += 1
    end = _find_matching_bracket(html, start)
    if end is None:
        return None
    roles_body = html[start + 1 : end]

    players: dict[int, list[int]] = {}
    leaders: set[int] = set()
    for role_entry in _split_top_level(roles_body):
        teams_body = _extract_bracket_field(role_entry, "teams")
        if not teams_body:
            continue
        for team_entry in _split_top_level(teams_body):
            if _extract_int_field(team_entry, "id") != team_id:
                continue
            recipients_body = _extract_bracket_field(team_entry, "recipients")
            if not recipients_body:
                continue
            for recipient in _parse_sms_recipients(recipients_body):
                if recipient["member_type_id"] == PLAYER_TYPE_ID:
                    players.setdefault(recipient["user_id"], recipient["guardian_ids"])
                elif recipient["member_type_id"] == LEADER_TYPE_ID:
                    leaders.add(recipient["user_id"])

    return {
        "players": [
            {"user_id": uid, "guardian_ids": gids} for uid, gids in players.items()
        ],
        "leaders": [{"user_id": uid, "guardian_ids": []} for uid in leaders],
    }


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


def _entry_member_types(entry: str) -> set[int] | None:
    """Member type ids for one attending member, or None if the entry has no type field."""
    match = _MEMBER_TYPES_RE.search(entry)
    if not match:
        return None
    body = match.group(1)
    if "{" in body:
        ids = re.findall(r"""["']?id["']?\s*:\s*(\d+)""", body)
    else:
        ids = re.findall(r"\d+", body)
    return {int(value) for value in ids}


def _entry_is_leader(entry: str) -> bool | None:
    """Whether one attending member is a leader (ledare), or None if unknown.

    isLeader is used first, since it already matches the site's own
    leader/player split and the real presence pages carry it. Falls back to
    a single memberTypeId, then to the older memberTypeIds/memberTypes array
    form, for pages that use a different shape.
    """
    is_leader_match = _IS_LEADER_RE.search(entry)
    if is_leader_match:
        return is_leader_match.group(1).lower() == "true"

    type_id_match = _MEMBER_TYPE_ID_RE.search(entry)
    if type_id_match:
        return int(type_id_match.group(1)) == LEADER_TYPE_ID

    member_types = _entry_member_types(entry)
    if member_types is None:
        return None
    return LEADER_TYPE_ID in member_types


def _parse_attendance_breakdown(html: str) -> dict[str, Any] | None:
    """Split the attending members into leaders and players.

    Players are everyone who is not a leader. That matches the activity page,
    which says "deltagare" means everyone except leaders. Returns None if the
    presence data is missing. leaders and players are None if the member
    entries have no member type field.
    """
    head = html.split("</head>", 1)[0]
    for match in _SCRIPT_RE.finditer(head):
        script = match.group(1)
        member_match = _ATTENDING_MEMBERS_RE.search(script)
        if not member_match:
            continue
        array_start = member_match.end() - 1
        array_end = _find_matching_bracket(script, array_start)
        if array_end is None:
            return None

        entries = _split_top_level(script[array_start + 1 : array_end])
        fields = (
            sorted({name for name in _FIELD_NAME_RE.findall(entries[0])})
            if entries
            else []
        )
        leader_flags = [_entry_is_leader(entry) for entry in entries]
        if any(flag is None for flag in leader_flags):
            return {
                "total": len(entries),
                "leaders": None,
                "players": None,
                "fields": fields,
            }

        leaders = sum(1 for flag in leader_flags if flag)
        return {
            "total": len(entries),
            "leaders": leaders,
            "players": len(entries) - leaders,
            "fields": fields,
        }
    return None


def _summarize_invites(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize one occurrence's invite rows from the invites endpoint.

    invitedAt is the latest initial invite that was sent. Reminders are counted
    separately. plannedAt is the next invite not sent yet, such as an automatic
    one scheduled in advance. Dates are compared as ISO strings.
    """
    sent_initial = sorted(
        (
            r
            for r in rows
            if r.get("isSent") and not r.get("isReminder") and r.get("date")
        ),
        key=lambda r: r["date"],
    )
    reminders = sum(1 for r in rows if r.get("isSent") and r.get("isReminder"))
    planned = sorted(
        (r for r in rows if not r.get("isSent") and r.get("date")),
        key=lambda r: r["date"],
    )
    last = sent_initial[-1] if sent_initial else None
    return {
        "invitedAt": last["date"] if last else None,
        "recipients": last.get("sentToAmount") if last else None,
        "reminders": reminders,
        "plannedAt": planned[0]["date"] if planned else None,
    }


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
_TAG_RE = re.compile(r"<[^>]+>")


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


@dataclass
class SharedAccountData:
    """Pages that belong to the login, not to a team, shared by its teams.

    "Mina sidor > Kallelser" is the same for every team of a login, so it is
    fetched once and reused by the other teams for SHARED_PAGE_MAX_AGE.
    """

    pending_invites: dict[str, int] | None = None
    fetched_at: datetime | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class SvenskalagWebClient:
    """Logs in with username and password and reads the team pages."""

    supports_replies = False
    supports_admin = True

    def __init__(
        self,
        session: aiohttp.ClientSession,
        domain: str,
        team_slug: str,
        username: str,
        password: str,
        shared: SharedAccountData | None = None,
    ) -> None:
        self._session = session
        self._shared = shared or SharedAccountData()
        # Set by the coordinator for the first update without saved pages:
        # read only this and next month's activity pages. pages_deferred tells
        # it whether any were left for a follow-up update.
        self.defer_far_pages = False
        self.pages_deferred = False
        # Set by the coordinator before each update: read the SMS page only
        # while the SMS balance sensor is enabled.
        self.fetch_sms_balance = False
        # Last SMS balance read: (fetched at, numbers). See SMS_BALANCE_MAX_AGE.
        self._sms_balance: tuple[datetime, dict[str, Any]] | None = None
        # Activity links of months after next: (year, month) -> (read at, links).
        self._month_cache: dict[tuple[int, int], tuple[datetime, list[str]]] = {}
        # Last invite rows per edit page id and attendance per occurrence id,
        # with when they were read. See DETAIL_MAX_AGE and _is_due.
        self._invite_cache: dict[str, tuple[datetime, dict[int, dict[str, Any]]]] = {}
        self._presence_cache: dict[
            Any, tuple[datetime, int | None, dict[str, Any] | None]
        ] = {}
        self._domain = domain
        self._team_slug = team_slug
        self._username = username
        self._password = password
        self._logged_in = False
        # The page fetched to verify a fresh login, reused by the first
        # matching month lookup below instead of being fetched twice.
        self._verified_month_cache: tuple[int, int, str, str] | None = None
        # Parsed edit pages by link: (fetched at, series, schedules). See
        # EDIT_PAGE_* in const.py for how long an entry is reused.
        self._page_cache: dict[
            str, tuple[datetime, dict[str, Any], list[dict[str, Any]]]
        ] = {}
        # Per kind (match pages vs. activity pages): set once the team-scoped
        # edit pages stop carrying the data and the club-level path (no team
        # slug) has been seen to work. Match pages still work per team.
        self._use_root_edit_pages: dict[bool, bool] = {True: False, False: False}
        # Step-by-step report from the last update. Shown in diagnostics.
        self.last_report: dict[str, Any] = {}

    def _url(self, path: str) -> str:
        return f"https://{self._domain}/{self._team_slug}/{path}"

    def _month_url(self, year: int, month: int) -> str:
        return self._url(f"kalender/{year}/{MONTHS_SV[month - 1]}")

    async def _fetch(
        self, url: str, post_data: dict[str, str] | None = None
    ) -> tuple[str, str]:
        """Return (final_url, body). Raises SvenskalagError on failure."""
        timeout = aiohttp.ClientTimeout(total=30)
        method = "GET" if post_data is None else "POST"
        started = time.monotonic()
        try:
            request = (
                self._session.get(url, timeout=timeout)
                if post_data is None
                else self._session.post(url, data=post_data, timeout=timeout)
            )
            async with request as resp:
                text = await resp.text()
                _LOGGER.debug(
                    "%s %s -> %s, %d bytes, %.0f ms",
                    method,
                    url,
                    resp.status,
                    len(text),
                    (time.monotonic() - started) * 1000,
                )
                if resp.status >= 400:
                    raise SvenskalagError(f"HTTP {resp.status} från {url}")
                return str(resp.url), text
        except SvenskalagError:
            raise
        except (aiohttp.ClientError, TimeoutError) as err:
            raise SvenskalagError(f"Anropet till {url} misslyckades: {err}") from err

    @staticmethod
    def _is_authenticated(final_url: str, html: str) -> bool:
        # Same check as the scraper: a logged-in page has "Logga ut" and is not the login URL.
        return "Logga ut" in html and "logga-in" not in final_url.lower()

    async def async_login(self) -> None:
        self._logged_in = False
        _, body = await self._fetch(
            self._url("logga-in"),
            post_data={"UserName": self._username, "UserPass": self._password},
        )
        try:
            payload = json.loads(body)
        except ValueError as err:
            raise SvenskalagError("Inloggningssvaret var inte JSON") from err
        if isinstance(payload, dict) and payload.get("error"):
            raise SvenskalagAuthError(str(payload["error"]))

        today = dt_util.now().date()
        final_url, html = await self._fetch(self._month_url(today.year, today.month))
        if not self._is_authenticated(final_url, html):
            raise SvenskalagAuthError("Inloggningen godkändes inte av sajten")
        self._logged_in = True
        # The caller is about to fetch this same month again; hand it the page
        # we just verified with instead of making it fetch it a second time.
        self._verified_month_cache = (today.year, today.month, final_url, html)
        _LOGGER.debug("Login accepted for team %s on %s", self._team_slug, self._domain)

    async def _fetch_month_links(
        self, year: int, month: int, report: dict[str, Any]
    ) -> list[str]:
        url = self._month_url(year, month)
        cached = self._verified_month_cache
        self._verified_month_cache = None  # one-time reuse only
        if cached is not None and cached[0] == year and cached[1] == month:
            final_url, html = cached[2], cached[3]
        else:
            final_url, html = await self._fetch(url)
        relogin = False
        if not self._is_authenticated(final_url, html):
            # The session may have expired. Log in once more and retry.
            relogin = True
            await self.async_login()
            final_url, html = await self._fetch(url)
            if not self._is_authenticated(final_url, html):
                raise SvenskalagAuthError("Sessionen är inte inloggad")

        parser = _PageParser()
        parser.feed(html)
        links = {urljoin(final_url, href) for href in parser.activity_hrefs}
        own = [link for link in links if _activity_from_link(link, self._team_slug)]
        report["months"].append(
            {
                "month": f"{year}-{month:02d}",
                "html_bytes": len(html),
                "relogin": relogin,
                "invisible_link_in_html": "invisible-link" in html,
                "td_links": len(parser.activity_hrefs),
                "links": len(links),
                "own": len(own),
                # Raw hrefs from the calendar, to see the link format. Contain no personal data.
                "sample_hrefs": parser.activity_hrefs[:5],
            }
        )
        _LOGGER.debug(
            "Month %s sample hrefs: %s",
            f"{year}-{month:02d}",
            parser.activity_hrefs[:5],
        )
        return sorted(own)

    def export_page_cache(self) -> dict[str, Any]:
        """The saved edit pages, JSON-ready, for storing between restarts."""
        return {
            url: {
                "fetched_at": fetched_at.isoformat(),
                "series": series,
                "schedules": schedules,
            }
            for url, (fetched_at, series, schedules) in self._page_cache.items()
        }

    def import_page_cache(self, data: dict[str, Any]) -> None:
        """Restore edit pages saved by export_page_cache. Bad entries are dropped."""
        for url, item in data.items():
            try:
                fetched_at = datetime.fromisoformat(item["fetched_at"])
                series, schedules = item["series"], item["schedules"]
            except (KeyError, TypeError, ValueError):
                continue
            if isinstance(series, dict) and isinstance(schedules, list):
                self._page_cache[url] = (fetched_at, series, schedules)

    def _cached_page(
        self, url: str, now: datetime, tz: Any
    ) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
        """A cached edit page that is still fresh enough, else None.

        Pages with an occurrence within EDIT_PAGE_NEAR_DAYS are reused for
        EDIT_PAGE_NEAR_MAX_AGE, others for EDIT_PAGE_FAR_MAX_AGE.
        """
        entry = self._page_cache.get(url)
        if entry is None:
            return None
        fetched_at, series, schedules = entry
        near = _has_schedule_within(schedules, now, tz, EDIT_PAGE_NEAR_DAYS)
        max_age = EDIT_PAGE_NEAR_MAX_AGE if near else EDIT_PAGE_FAR_MAX_AGE
        if now - fetched_at >= max_age:
            return None
        return series, schedules

    def _edit_page_url(self, activity_id: str, is_game: bool, *, root: bool) -> str:
        path = (
            f"match/redigera/{activity_id}"
            if is_game
            else f"kalender/redigera-aktivitet/{activity_id}"
        )
        # Club-level form: the same path straight under the domain, no team slug.
        return f"https://{self._domain}/{path}" if root else self._url(path)

    async def _async_activity_page(
        self, activity_id: str, is_game: bool
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Fetch and parse one edit page.

        Tries the team-scoped URL first. If that page no longer carries the
        activity data, the club-level URL is tried, and used directly from
        then on if it works.
        """
        if self._use_root_edit_pages[is_game]:
            _, page = await self._fetch(
                self._edit_page_url(activity_id, is_game, root=True)
            )
            return _parse_activity_page(page)
        _, page = await self._fetch(
            self._edit_page_url(activity_id, is_game, root=False)
        )
        try:
            return _parse_activity_page(page)
        except SvenskalagError as team_err:
            _, page = await self._fetch(
                self._edit_page_url(activity_id, is_game, root=True)
            )
            try:
                result = _parse_activity_page(page)
            except SvenskalagError:
                raise team_err from None
            _LOGGER.debug(
                "Team %s pages lack data; using club-level pages",
                "match" if is_game else "activity",
            )
            self._use_root_edit_pages[is_game] = True
            return result

    async def _async_invite_info(self, schedule_id: str) -> dict[int, dict[str, Any]]:
        """Read invite rows for every occurrence in a series. One request per series."""
        url = (
            f"https://{self._domain}/api/v1/{self._team_slug}"
            f"/schedules/invites/activities?scheduleId={schedule_id}"
        )
        try:
            _, body = await self._fetch(url)
            payload = json.loads(body)
        except (SvenskalagError, ValueError) as err:
            _LOGGER.warning(
                "Could not read invites for series %s: %s", schedule_id, err
            )
            return {}
        if not isinstance(payload, dict):
            return {}
        summaries: dict[int, dict[str, Any]] = {}
        for item in payload.get("activities") or []:
            occurrence_id = item.get("id")
            if isinstance(occurrence_id, int):
                summaries[occurrence_id] = _summarize_invites(
                    item.get("inviteRows") or []
                )
        return summaries

    async def _async_attendance(
        self, activity_id: int
    ) -> tuple[int | None, dict[str, Any] | None]:
        """Return (total attending, breakdown) for one activity's presence page.

        breakdown splits the total into leaders and players when the member
        type is present on each entry; otherwise its leaders/players are None.
        Fetches the page once and parses it both ways.
        """
        url = self._url(f"controlpanel/presence/chooseparticipants/{activity_id}")
        try:
            _, html = await self._fetch(url)
        except SvenskalagError as err:
            _LOGGER.warning(
                "Could not read attendance for activity %s: %s", activity_id, err
            )
            self.last_report.setdefault("presence", []).append(
                {"id": activity_id, "error": str(err)}
            )
            return None, None

        count, keys = _parse_attending_count(html)
        breakdown = _parse_attendance_breakdown(html)
        self.last_report.setdefault("presence", []).append(
            {
                "id": activity_id,
                "count": count,
                "keys": keys[:20],
                "breakdown": breakdown,
            }
        )
        _LOGGER.debug(
            "Attendance for activity %s: %s (breakdown: %s)",
            activity_id,
            count,
            breakdown,
        )
        if count is None:
            _LOGGER.warning(
                "No attendingMembers for activity %s. initData keys found: %s",
                activity_id,
                keys,
            )
        return count, breakdown

    async def _async_post_json(
        self, url: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """POST a JSON body and return the parsed JSON response body."""
        timeout = aiohttp.ClientTimeout(total=30)
        started = time.monotonic()
        try:
            async with self._session.post(url, json=payload, timeout=timeout) as resp:
                text = await resp.text()
                _LOGGER.debug(
                    "POST %s -> %s, %d bytes, %.0f ms",
                    url,
                    resp.status,
                    len(text),
                    (time.monotonic() - started) * 1000,
                )
                if resp.status >= 400:
                    raise SvenskalagError(f"HTTP {resp.status} från {url}")
                try:
                    return json.loads(text) if text else {}
                except ValueError as err:
                    raise SvenskalagError(f"Svaret från {url} var inte JSON") from err
        except SvenskalagError:
            raise
        except (aiohttp.ClientError, TimeoutError) as err:
            raise SvenskalagError(f"Anropet till {url} misslyckades: {err}") from err

    async def _async_send_sms_payload(
        self,
        *,
        message: str,
        sender_no: str,
        user_ids: list[int],
        include_guardians: bool,
        guardian_ids_by_user: dict[str, list[int]],
        guardians_only_user_ids: list[int],
    ) -> None:
        """POST the confirmed messaging/sms/send payload shape.

        Confirmed against real site traffic (captured browser requests):
        POST /api/v1/<team>/messaging/sms/send with a JSON body of exactly
        these fields; a successful send responds {"success": true}.
        """
        url = f"https://{self._domain}/api/v1/{self._team_slug}/messaging/sms/send"
        payload = {
            "smsContent": message,
            "smsSenderNo": sender_no,
            "userIds": user_ids,
            "includeGuardians": include_guardians,
            "guardianIdsByUser": guardian_ids_by_user,
            "guardiansOnlyUserIds": guardians_only_user_ids,
            "preselected": False,
        }
        result = await self._async_post_json(url, payload)
        if not isinstance(result, dict) or not result.get("success"):
            raise SvenskalagError(f"SMS-sändning misslyckades: {result}")

    async def _async_fetch_sms_roster(
        self, team_id: int
    ) -> dict[str, list[dict[str, Any]]] | None:
        """Fetch the "Nytt SMS" page and parse this team's recipients from it."""
        _, html = await self._fetch(self._url("sms/skicka"))
        return _parse_sms_roster(html, team_id)

    async def async_send_sms(
        self,
        recipient_type: SmsRecipientType,
        message: str,
        *,
        team_id: int,
        sender_no: str,
    ) -> None:
        """Send an SMS to one recipient group (players, leaders or guardians).

        team_id is the team's numeric site id (not the slug) — the same
        value already read per activity as "team_id" during calendar
        scraping. sender_no is the sender's own verified mobile number, as
        shown in a dropdown on the site's own SMS page; this integration has
        no way to look that up yet, so the caller must supply it.

        Recipient mapping, confirmed against real site traffic (including a
        live test send during development):
        - players / leaders: sent directly to their own userId, no
          guardians involved.
        - guardians: sent to each player's own userId *and* their
          guardians' userIds together (includeGuardians=true with
          guardianIdsByUser filled in) — a live send confirmed this reaches
          both the player and their guardians. Reaching only the guardians,
          without also notifying the player (the guardiansOnlyUserIds
          field), was not exercised by that test and is not used here.
        """
        roster = await self._async_fetch_sms_roster(team_id)
        if roster is None:
            raise SvenskalagError(
                "Kunde inte läsa medlemslistan på SMS-sidan "
                "(sidans format kan ha ändrats, eller kontot saknar rättighet)."
            )

        guardian_ids_by_user: dict[str, list[int]] = {}
        if recipient_type is SmsRecipientType.PLAYERS:
            user_ids = [player["user_id"] for player in roster["players"]]
        elif recipient_type is SmsRecipientType.LEADERS:
            user_ids = [leader["user_id"] for leader in roster["leaders"]]
        elif recipient_type is SmsRecipientType.GUARDIANS:
            players_with_guardians = [
                player for player in roster["players"] if player["guardian_ids"]
            ]
            user_ids = [player["user_id"] for player in players_with_guardians]
            guardian_ids_by_user = {
                str(player["user_id"]): player["guardian_ids"]
                for player in players_with_guardians
            }
        else:
            raise SvenskalagError(f"Okänd mottagartyp: {recipient_type}")

        if not user_ids:
            raise SvenskalagError("Ingen mottagare hittades för den valda gruppen.")

        await self._async_send_sms_payload(
            message=message,
            sender_no=sender_no,
            user_ids=user_ids,
            include_guardians=recipient_type is SmsRecipientType.GUARDIANS,
            guardian_ids_by_user=guardian_ids_by_user,
            guardians_only_user_ids=[],
        )

    async def _async_fetch_admin(self, report: dict[str, Any]) -> dict[str, Any] | None:
        """Read the SMS balance and the invitations left to answer.

        Two pages: "Nytt SMS" (needs admin rights) and "Mina sidor > Kallelser"
        (any logged-in member). A missing page or missing rights is not an error.
        """
        admin: dict[str, Any] = {}
        if self.fetch_sms_balance:
            cached = self._sms_balance
            if cached is not None and dt_util.now() - cached[0] < SMS_BALANCE_MAX_AGE:
                admin.update(cached[1])
            else:
                admin.update(await self.async_get_sms_balance() or {})
        per_person = await self._async_pending_invites()
        admin["pending_invites"] = (
            sum(per_person.values()) if per_person is not None else None
        )
        # Counts only, so the report is safe to show in diagnostics.
        report["admin"] = admin or {"parsed": False}
        _LOGGER.debug("Admin numbers: %s", report["admin"])
        if all(value is None for value in admin.values()):
            return None
        # Names, so added after the report and log line above.
        if per_person is not None:
            admin["pending_invites_per_person"] = per_person
        return admin

    async def async_get_sms_balance(self) -> dict[str, Any] | None:
        """Read the SMS balance now, and remember it. None if unavailable."""
        try:
            _, page = await self._fetch(self._url("sms/skicka"))
        except SvenskalagError as err:
            _LOGGER.debug("SMS page not available: %s", err)
            return None
        balance = parse_admin_page(page)
        if balance is not None:
            self._sms_balance = (dt_util.now(), balance)
        return balance

    async def _async_pending_invites(self) -> dict[str, int] | None:
        """Invitations left to answer per person on the login, shared by its teams."""
        shared = self._shared
        async with shared.lock:
            now = dt_util.now()
            if (
                shared.fetched_at is not None
                and now - shared.fetched_at < SHARED_PAGE_MAX_AGE
            ):
                return shared.pending_invites
            try:
                _, page = await self._fetch(self._url("minasidor/kallelser"))
            except SvenskalagError as err:
                _LOGGER.debug("Invitations page not available: %s", err)
                return None
            shared.pending_invites = parse_invitations_by_person(page)
            shared.fetched_at = now
            return shared.pending_invites

    async def async_get_latest_news(self) -> dict[str, Any] | None:
        """Return the team's latest news article, or None if there is none.

        GET .../nyheter redirects straight to the latest article, so one
        request is enough. Login is not required to read news, but this is
        only called after a successful login, same as the other pages.
        """
        try:
            final_url, page = await self._fetch(self._url("nyheter"))
        except SvenskalagError as err:
            _LOGGER.debug("News page not available: %s", err)
            return None
        return _parse_latest_news(final_url, page)

    async def async_get_club_teams(self) -> list[dict[str, Any]] | None:
        """Return every team page in the club, or None if the list can't be read.

        Used by the config flow to offer a dropdown of teams instead of
        manual slug entry. Read from the club menu on "Mina sidor > Kallelser",
        which any logged-in member can open; returns None rather than raising
        when unavailable, since the caller falls back to manual entry.
        """
        try:
            _, page = await self._fetch(self._url("minasidor/kallelser"))
        except SvenskalagError as err:
            _LOGGER.debug("Club team list not available: %s", err)
            return None
        return _parse_club_nav_teams(page)

    async def async_get_public_club_teams(self) -> list[dict[str, Any]] | None:
        """Return the club's public team pages, without logging in.

        The club start page (https://<domain>/) carries the same club menu as
        every other page. Logged out, hidden and internal pages are left out.
        Used by the config flow before any team slug is known.
        """
        try:
            _, page = await self._fetch(f"https://{self._domain}/")
        except SvenskalagError as err:
            _LOGGER.debug("Public club menu not available: %s", err)
            return None
        return _parse_club_nav_teams(page)

    async def async_get_team_stats(self) -> list[dict[str, Any]] | None:
        """Return the team's season-by-season stats table, or None if there is none.

        GET .../statistik/lag. Login is not required to read it, but this is
        only called after a successful login, same as the other pages.
        """
        try:
            _, page = await self._fetch(self._url("statistik/lag"))
        except SvenskalagError as err:
            _LOGGER.debug("Team stats page not available: %s", err)
            return None
        return _parse_team_stats(page)

    async def async_get_my_activities(self, start: date, end: date) -> dict[str, Any]:
        """Return activities in the same shape as the /me/activities API."""
        if not self._logged_in:
            await self.async_login()

        tz = dt_util.get_default_time_zone()
        now = dt_util.now()
        report: dict[str, Any] = {
            "started": now.isoformat(),
            "range": [start.isoformat(), end.isoformat()],
            "months": [],
            "links_total": 0,
            "activity_pages": [],
            "presence": [],
            "dropped": {"no_start": 0, "out_of_range": 0},
        }
        self.last_report = report

        urls: set[str] = set()
        # Links seen only in months after next can wait when pages are deferred.
        near_links: set[str] = set()
        near_months = set(_months_between(now.date(), now.date() + timedelta(days=31)))
        months = _months_between(start, end)
        for year, month in months:
            if (year, month) in near_months:
                links = await self._fetch_month_links(year, month, report)
                near_links.update(links)
            else:
                saved_month = self._month_cache.get((year, month))
                if saved_month is not None and now - saved_month[0] < FAR_MONTH_MAX_AGE:
                    links = saved_month[1]
                    report["months"].append(
                        {"month": f"{year}-{month:02d}", "cached": True}
                    )
                else:
                    links = await self._fetch_month_links(year, month, report)
                    self._month_cache[(year, month)] = (now, links)
            urls.update(links)
        for stale_month in self._month_cache.keys() - set(months):
            del self._month_cache[stale_month]
        far_links = urls - near_links
        report["links_total"] = len(urls)
        self.pages_deferred = False

        # One series page covers every occurrence in its series, so skip links
        # whose id has already been seen as an occurrence.
        seen_ids: set[int] = set()
        activities: list[dict[str, Any]] = []
        # Per kind (match pages vs. activity pages): how many read and failed.
        # A layout change breaks every page of a kind, and then nothing is
        # "covered by series", so every occurrence link would be fetched.
        parsed_pages = {True: 0, False: 0}
        failed_pages = {True: 0, False: 0}
        for url in sorted(urls):
            parsed = _activity_from_link(url, self._team_slug)
            if parsed is None:
                continue
            activity_id, is_game = parsed
            if (
                parsed_pages[is_game] == 0
                and failed_pages[is_game] >= MAX_UNREADABLE_PAGES
            ):
                report["activity_pages"].append(
                    {"id": activity_id, "skipped": "pages_unreadable"}
                )
                continue
            if activity_id.isdigit() and int(activity_id) in seen_ids:
                report["activity_pages"].append(
                    {"id": activity_id, "skipped": "covered_by_series"}
                )
                continue

            cached = self._cached_page(url, now, tz)
            if cached is None and self.defer_far_pages and url in far_links:
                self.pages_deferred = True
                report["activity_pages"].append(
                    {"id": activity_id, "skipped": "deferred"}
                )
                continue
            page_report: dict[str, Any] = {"id": activity_id, "is_game": is_game}
            report["activity_pages"].append(page_report)
            try:
                if cached is not None:
                    series, schedules = cached
                    page_report["cached"] = True
                else:
                    series, schedules = await self._async_activity_page(
                        activity_id, is_game
                    )
                    # Not needed, and not to be kept: who created/edited it.
                    for key in _PERSONAL_SERIES_KEYS:
                        series.pop(key, None)
                    self._page_cache[url] = (now, series, schedules)
            except SvenskalagError as err:
                failed_pages[is_game] += 1
                page_report.update(ok=False, reason=str(err))
                _LOGGER.warning("Skipping activity %s: %s", activity_id, err)
                continue
            parsed_pages[is_game] += 1

            needs_invite_info = _has_schedule_within(schedules, now, tz)
            invite_info: dict[int, dict[str, Any]] = {}
            if needs_invite_info:
                saved = self._invite_cache.get(activity_id)
                if _is_due(
                    saved[0] if saved else None, now, _schedule_points(schedules, tz)
                ):
                    invite_info = await self._async_invite_info(activity_id)
                    self._invite_cache[activity_id] = (now, invite_info)
                else:
                    invite_info = saved[1] if saved else {}
                    page_report["invites_cached"] = True
            page_report.update(
                ok=True,
                occurrences=len(schedules),
                invites=len(invite_info),
                invite_fetch_skipped=not needs_invite_info,
            )
            for schedule in schedules:
                schedule_id = schedule.get("id")
                if isinstance(schedule_id, int):
                    seen_ids.add(schedule_id)
                mapped = _map_schedule(
                    series,
                    schedule,
                    self._team_slug,
                    is_game,
                    url,
                    tz,
                    invite_info.get(schedule_id)
                    if isinstance(schedule_id, int)
                    else None,
                )
                if mapped is None:
                    report["dropped"]["no_start"] += 1
                    continue
                day = datetime.fromisoformat(mapped["startsAt"]).date()
                if start <= day <= end:
                    activities.append(mapped)
                else:
                    report["dropped"]["out_of_range"] += 1

        # Forget pages whose links are gone from the calendar (past, deleted).
        for stale in self._page_cache.keys() - urls:
            del self._page_cache[stale]

        if not any(parsed_pages.values()) and any(failed_pages.values()):
            # Nothing readable at all: fail the update so entities keep their
            # last values instead of showing an empty calendar.
            raise SvenskalagError(
                "Inga aktivitetssidor gick att läsa; sajten har troligen ändrats"
            )

        # Attendance is only read for activities within DETAIL_LOOKAHEAD_DAYS
        # (or ended less than a day ago), at most once a day, plus at each
        # refresh point (an hour before start, start, end).
        seen_activity_ids: set[Any] = set()
        for activity in activities:
            starts = datetime.fromisoformat(activity["startsAt"])
            ends = datetime.fromisoformat(activity["endsAt"] or activity["startsAt"])
            if (
                activity["isCancelled"]
                or ends < now - DETAIL_MAX_AGE
                or starts > now + timedelta(days=DETAIL_LOOKAHEAD_DAYS)
            ):
                continue
            seen_activity_ids.add(activity["id"])
            saved_presence = self._presence_cache.get(activity["id"])
            if saved_presence is None or _is_due(
                saved_presence[0], now, _refresh_points(starts, ends)
            ):
                count, breakdown = await self._async_attendance(activity["id"])
                self._presence_cache[activity["id"]] = (now, count, breakdown)
            else:
                _, count, breakdown = saved_presence
            activity["attendingCount"] = count
            activity["attendingLeaders"] = (
                breakdown.get("leaders") if breakdown else None
            )
            activity["attendingPlayers"] = (
                breakdown.get("players") if breakdown else None
            )

        for stale in self._presence_cache.keys() - seen_activity_ids:
            del self._presence_cache[stale]
        for stale_page in self._invite_cache.keys() - {
            parsed[0]
            for link in urls
            if (parsed := _activity_from_link(link, self._team_slug)) is not None
        }:
            del self._invite_cache[stale_page]

        admin = await self._async_fetch_admin(report)
        report["in_range"] = len(activities)
        report["finished"] = dt_util.now().isoformat()
        _LOGGER.debug(
            "Fetched %d activities in range %s to %s",
            len(activities),
            start,
            end,
        )
        return {
            "person": {"firstName": self._username, "lastName": ""},
            "activities": activities,
            "admin": admin,
        }
