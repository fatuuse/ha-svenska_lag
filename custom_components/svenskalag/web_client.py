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

import html
import json
import logging
import re
import time
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlparse

import aiohttp
from homeassistant.util import dt as dt_util

from .admin_page import parse_admin_page
from .api import SvenskalagAuthError, SvenskalagError
from .const import DETAIL_LOOKAHEAD_DAYS, SmsRecipientType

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
    """Collects team activity links and the <body> attributes."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: list[str] = []
        self.body_attrs: dict[str, str | None] = {}
        self.activity_hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        if tag == "body" and not self.body_attrs:
            self.body_attrs = attr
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
    init = parser.body_attrs.get("data-ng-init")
    if not init:
        raise SvenskalagError("Aktivitetssidan saknar förväntad data (data-ng-init)")
    match = _INIT_RE.match(init)
    if not match:
        raise SvenskalagError("Aktivitetssidans data hade ett oväntat format")
    try:
        data = json.loads(match.group(1))
    except ValueError as err:
        raise SvenskalagError(
            f"Aktivitetssidans data är inte giltig JSON: {err}"
        ) from err
    schedules = data.get("schedules")
    if schedules is None and data.get("scheduleDate"):
        # Matches have no schedules list. Their one occurrence is the page itself.
        schedules = [_single_occurrence(data)]
    if not isinstance(schedules, list):
        raise SvenskalagError("Aktivitetssidans data saknar schemalista")
    return data, schedules


def _has_schedule_within(
    schedules: list[dict[str, Any]], now: datetime, tz: Any
) -> bool:
    """Whether at least one occurrence starts within DETAIL_LOOKAHEAD_DAYS.

    Series with none are far enough out that their invite rows are not worth
    an extra request: _map_schedule falls back to the schedule's own
    `firstInvite` field, already on the page we already fetched.
    """
    cutoff = now + timedelta(days=DETAIL_LOOKAHEAD_DAYS)
    for schedule in schedules:
        start_iso = _to_aware_iso(schedule.get("scheduleDate"), tz)
        if start_iso is not None and datetime.fromisoformat(start_iso) <= cutoff:
            return True
    return False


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


def _parse_club_teams(html_text: str) -> list[dict[str, Any]] | None:
    """Return every team in the club from the "Nytt SMS" page's team switcher.

    The page embeds a club-wide "optGroups" list (grouped by sport/section)
    for its own team-switcher dropdown, covering every team in the club, not
    just the one the page was loaded under. Returns a flat list across every
    group: [{"slug": str, "name": str, "team_id": int,
    "members_count": int | None}, ...]. None if the page carries no such
    data at all (site format changed, or the login lacks admin rights).
    """
    start = html_text.find("optGroups:")
    if start == -1:
        return None
    start += len("optGroups:")
    while start < len(html_text) and html_text[start] != "[":
        start += 1
    end = _find_matching_bracket(html_text, start)
    if end is None:
        return None
    groups_body = html_text[start + 1 : end]

    teams: list[dict[str, Any]] = []
    for group_entry in _split_top_level(groups_body):
        items_body = _extract_bracket_field(group_entry, "items")
        if not items_body:
            continue
        for item in _split_top_level(items_body):
            slug = _extract_string_field(item, "identifier")
            name = _extract_string_field(item, "text")
            team_id = _extract_int_field(item, "value")
            if slug is None or name is None or team_id is None:
                continue
            teams.append(
                {
                    "slug": slug,
                    "name": name,
                    "team_id": team_id,
                    "members_count": _extract_int_field(item, "membersCount"),
                }
            )
    return teams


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
    ) -> None:
        self._session = session
        self._domain = domain
        self._team_slug = team_slug
        self._username = username
        self._password = password
        self._logged_in = False
        # The page fetched to verify a fresh login, reused by the first
        # matching month lookup below instead of being fetched twice.
        self._verified_month_cache: tuple[int, int, str, str] | None = None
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
        """Read the admin numbers. A missing page or missing rights is not an error."""
        try:
            _, page = await self._fetch(self._url("sms/skicka"))
        except SvenskalagError as err:
            report["admin"] = {"error": str(err)}
            _LOGGER.debug("Admin page not available: %s", err)
            return None
        admin = parse_admin_page(page)
        # The report holds only counts, so it is safe to show in diagnostics.
        report["admin"] = admin if admin is not None else {"parsed": False}
        _LOGGER.debug("Admin numbers: %s", report["admin"])
        return admin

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
        """Return every team in the club, or None if the list can't be read.

        Used by the config flow to offer a dropdown of teams instead of
        manual slug entry when adding another team. Reads the same "Nytt
        SMS" page used for admin numbers and SMS, so it needs the same admin
        rights; returns None rather than raising when unavailable, since the
        caller falls back to manual entry.
        """
        try:
            _, page = await self._fetch(self._url("sms/skicka"))
        except SvenskalagError as err:
            _LOGGER.debug("Club team list not available: %s", err)
            return None
        return _parse_club_teams(page)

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
        for year, month in _months_between(start, end):
            urls.update(await self._fetch_month_links(year, month, report))
        report["links_total"] = len(urls)

        # One series page covers every occurrence in its series, so skip links
        # whose id has already been seen as an occurrence.
        seen_ids: set[int] = set()
        activities: list[dict[str, Any]] = []
        for url in sorted(urls):
            parsed = _activity_from_link(url, self._team_slug)
            if parsed is None:
                continue
            activity_id, is_game = parsed
            if activity_id.isdigit() and int(activity_id) in seen_ids:
                report["activity_pages"].append(
                    {"id": activity_id, "skipped": "covered_by_series"}
                )
                continue

            edit_url = (
                self._url(f"match/redigera/{activity_id}")
                if is_game
                else self._url(f"kalender/redigera-aktivitet/{activity_id}")
            )
            page_report: dict[str, Any] = {"id": activity_id, "is_game": is_game}
            report["activity_pages"].append(page_report)
            try:
                _, page = await self._fetch(edit_url)
                series, schedules = _parse_activity_page(page)
            except SvenskalagError as err:
                page_report.update(ok=False, reason=str(err))
                _LOGGER.warning("Skipping activity %s: %s", activity_id, err)
                continue

            needs_invite_info = _has_schedule_within(schedules, now, tz)
            invite_info = (
                await self._async_invite_info(activity_id) if needs_invite_info else {}
            )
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

        # Attendance is only read for upcoming activities, to limit requests.
        for activity in activities:
            starts = datetime.fromisoformat(activity["startsAt"])
            if (
                activity["isCancelled"]
                or starts < now
                or starts > now + timedelta(days=DETAIL_LOOKAHEAD_DAYS)
            ):
                continue
            count, breakdown = await self._async_attendance(activity["id"])
            activity["attendingCount"] = count
            activity["attendingLeaders"] = (
                breakdown.get("leaders") if breakdown else None
            )
            activity["attendingPlayers"] = (
                breakdown.get("players") if breakdown else None
            )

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
