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
from .const import PRESENCE_DAYS, SmsRecipientType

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
        _LOGGER.debug("Login accepted for team %s on %s", self._team_slug, self._domain)

    async def _fetch_month_links(
        self, year: int, month: int, report: dict[str, Any]
    ) -> list[str]:
        url = self._month_url(year, month)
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

    async def async_send_sms(
        self, recipient_type: SmsRecipientType, message: str
    ) -> None:
        """Send an SMS to one recipient group (players, leaders or guardians).

        NOT YET IMPLEMENTED. The send endpoint itself is known
        (POST /api/v1/<team>/messaging/sms/send with userIds and
        guardianIdsByUser), but how the site maps "players", "leaders" and
        "guardians" to member ids is not yet confirmed. Calling this always
        fails until that mapping is known, so the permission and validation
        checks around it can be built and tested before the send itself is
        wired up.
        """
        raise SvenskalagError(
            "SMS-sändning är inte implementerad ännu: mappningen från mottagartyp "
            "till medlems-id:n på sajten är inte bekräftad."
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

    async def async_get_my_activities(self, start: date, end: date) -> dict[str, Any]:
        """Return activities in the same shape as the /me/activities API."""
        if not self._logged_in:
            await self.async_login()

        tz = dt_util.get_default_time_zone()
        report: dict[str, Any] = {
            "started": dt_util.now().isoformat(),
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

            invite_info = await self._async_invite_info(activity_id)
            page_report.update(
                ok=True, occurrences=len(schedules), invites=len(invite_info)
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
        now = dt_util.now()
        for activity in activities:
            starts = datetime.fromisoformat(activity["startsAt"])
            if (
                activity["isCancelled"]
                or starts < now
                or starts > now + timedelta(days=PRESENCE_DAYS)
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
