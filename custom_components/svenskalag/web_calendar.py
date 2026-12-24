"""Calendar pages and activity series: rows, team profile and schedule mapping.

Split out of web_client.py. Pure parsing: no network access and no Home
Assistant state, so it is tested without a running instance.
"""

from __future__ import annotations

import html
import json
import re
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from typing import Any, Final
from urllib.parse import urlparse

from .api import SvenskalagError
from .const import (
    DETAIL_LOOKAHEAD_DAYS,
    DETAIL_MAX_AGE,
    PRE_START_REFRESH,
)
from .web_pages import _INIT_RE, EVENT_TYPES, _PageParser

_TIME_RE = re.compile(r"\b(\d{1,2})[:.](\d{2})\b")


class _CalendarRowParser(HTMLParser):
    """Reads activity rows from a calendar month page.

    Rows look like this (layout as also read by svenskalag-cli, MIT):
    <tr class="clickable-row [danger]">
      <td><a href="/<team>/aktivitet/<id>/..."><span class="date"><b>24</b>...</span></a></td>
      <td><a ...>07:05<br><span>07:50</span></a></td>
      <td><a ...><span class="activity-name">Name</span><br>
          <span class="text-muted small">Place</span></a></td>
    </tr>
    The day is only on the first row of each day; later rows inherit it.
    "danger" marks a cancelled activity.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict[str, Any]] = []
        self._day: int | None = None
        self._row: dict[str, Any] | None = None
        self._td = -1
        self._in_date = False
        self._capture: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        classes = (attr.get("class") or "").split()
        if tag == "tr":
            self._row = {
                "classes": classes,
                "href": None,
                "times": "",
                "title": "",
                "location": "",
                "day_text": "",
            }
            self._td = -1
            return
        if self._row is None:
            return
        if tag == "td":
            self._td += 1
        elif tag == "a" and self._row["href"] is None:
            href = attr.get("href") or ""
            if "/aktivitet/" in href or "/match/" in href:
                self._row["href"] = href
        elif tag == "span" and "date" in classes:
            self._in_date = True
        elif tag == "b" and self._in_date:
            self._capture = "day_text"
        elif tag == "span" and "activity-name" in classes:
            self._capture = "title"
        elif (
            tag == "span"
            and "text-muted" in classes
            and "small" in classes
            and self._td == 2
        ):
            self._capture = "location"

    def handle_endtag(self, tag: str) -> None:
        if tag in ("span", "b"):
            if tag == "span" and self._capture is None:
                self._in_date = False
            self._capture = None
        elif tag == "tr" and self._row is not None:
            self._finish_row(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if self._row is None:
            return
        if self._capture:
            self._row[self._capture] += data
        if self._td == 1:
            self._row["times"] += f" {data}"

    def _finish_row(self, row: dict[str, Any]) -> None:
        day_text = row["day_text"].strip()
        if day_text.isdigit():
            self._day = int(day_text)
        if "clickable-row" not in row["classes"] or not row["href"]:
            return
        times = [f"{int(h):02d}:{m}" for h, m in _TIME_RE.findall(row["times"])]
        self.rows.append(
            {
                "href": row["href"],
                "day": self._day,
                "start": times[0] if times else None,
                "end": times[1] if len(times) > 1 else None,
                "title": " ".join(row["title"].split()) or None,
                "location": " ".join(row["location"].split()) or None,
                "cancelled": "danger" in row["classes"],
            }
        )


_SPORT_RE: Final = re.compile(r'setTargeting\(\s*"Sport"\s*,\s*"([^"]*)"\s*\)')


_EVENT_TYPE_SELECT_RE: Final = re.compile(
    r'<select[^>]*id="EventTypeId"[^>]*>(.*?)</select>', re.DOTALL | re.IGNORECASE
)


_OPTION_VALUE_RE: Final = re.compile(r'<option[^>]*value="(\d+)"')


def _parse_team_profile(html_text: str) -> dict[str, Any] | None:
    """The team's sport and the activity types its calendar filter offers.

    The sport comes from the page's ad targeting ("Innebandy", "Scouting").
    Only team sports offer Matcher (7) in the filter. None if neither is found.
    """
    sport_match = _SPORT_RE.search(html_text)
    select = _EVENT_TYPE_SELECT_RE.search(html_text)
    type_ids = (
        sorted({int(v) for v in _OPTION_VALUE_RE.findall(select.group(1))})
        if select
        else []
    )
    sport = html.unescape(sport_match.group(1)).strip() if sport_match else ""
    if not sport and not type_ids:
        return None
    return {"sport": sport or None, "eventTypes": type_ids}


def _type_id_from_title(title: str | None, is_game: bool) -> int | None:
    """Best guess at the activity type from a calendar row (no type there)."""
    if is_game:
        return 7
    folded = (title or "").casefold()
    for type_id, name in EVENT_TYPES.items():
        if folded.startswith(name.casefold()):
            return type_id
    # Inside a word too ("Scoutmöte", "Ledarträning"): the earliest one wins.
    found = [
        (folded.find(name.casefold()), type_id)
        for type_id, name in EVENT_TYPES.items()
        if type_id != 4 and name.casefold() in folded
    ]
    return min(found)[1] if found else None


def _row_to_schedule(
    row: dict[str, Any], activity_id: int
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """(series, schedule) for _map_schedule from a calendar row, or None if incomplete."""
    if not row.get("date") or not row.get("start"):
        return None
    start = f"{row['date']}T{row['start']}:00"
    end = None
    if row.get("end"):
        end_day = date.fromisoformat(row["date"])
        if row["end"] <= row["start"]:  # ends after midnight
            end_day += timedelta(days=1)
        end = f"{end_day.isoformat()}T{row['end']}:00"
    series = {"scheduleText": row.get("title"), "eventTypeId": row.get("type_id")}
    schedule = {
        "id": activity_id,
        "text": row.get("title"),
        "scheduleDate": start,
        "scheduleToDate": end,
        "place": row.get("location"),
    }
    return series, schedule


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


def _all_before(schedules: list[dict[str, Any]], moment: datetime, tz: Any) -> bool:
    """Whether every occurrence with a known start began before `moment`."""
    starts = [
        datetime.fromisoformat(start_iso)
        for schedule in schedules
        if (start_iso := _to_aware_iso(schedule.get("scheduleDate"), tz)) is not None
    ]
    return bool(starts) and all(start < moment for start in starts)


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
