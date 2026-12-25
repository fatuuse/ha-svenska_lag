"""Calendar entity for Svenskalag activities."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .entity import SvenskalagEntity
from .models import Activity, title_says_cancelled


@dataclass(frozen=True, kw_only=True)
class SvenskalagCalendarDescription(EntityDescription):
    """Calendar description with the fields CalendarEntity reads.

    Newer Home Assistant reads entity_description.initial_color when the
    calendar is registered (CalendarEntityDescription). That class is missing
    in the oldest supported release, so the field is declared here instead.
    """

    initial_color: str | None = None


ACTIVITIES = SvenskalagCalendarDescription(
    key="activities",
    translation_key="activities",
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    for coordinator in entry.runtime_data.values():
        async_add_entities(
            [SvenskalagCalendar(coordinator, ACTIVITIES)],
            config_subentry_id=coordinator.subentry_id,
        )


# Activities without an end time (common on the web pages) still need one:
# a calendar event must end after it starts.
DEFAULT_EVENT_DURATION: Final = timedelta(minutes=30)


def _event_end(activity: Activity) -> datetime | None:
    """The activity's end, or start plus DEFAULT_EVENT_DURATION when missing or not after start."""
    start = activity["start"]
    if start is None:
        return None
    end = activity["end"]
    if end is not None and end > start:
        return end
    return start + DEFAULT_EVENT_DURATION


def _short_datetime(value: datetime) -> str:
    """Local "14/12 20:59". Built by hand: %-d is a glibc extension and
    Home Assistant OS runs on musl, where it isn't guaranteed."""
    local = dt_util.as_local(value)
    return f"{local.day}/{local.month} {local:%H:%M}"


def _to_event(activity: Activity, own_team: str | None = None) -> CalendarEvent:
    """One activity as an event. own_team: this calendar's team, left out of the text."""
    title = activity["title"] or activity["type"] or "Aktivitet"
    # A placeholder like "Sportlov - inget scoutmöte" already says it.
    if activity["cancelled"] and not title_says_cancelled(activity["title"]):
        title = f"[Inställd] {title}"
    elif activity["postponed"]:
        title = f"[Flyttad] {title}"

    lines: list[str] = []
    # The calendar already belongs to its team; only name another team.
    if activity["team"] and activity["team"] != own_team:
        lines.append(f"Lag: {activity['team']}")
    if activity["opponent"]:
        lines.append(f"Motståndare: {activity['opponent']}")
    # Only a gathering before the start says anything beyond the start time.
    if (
        activity["gathering_at"]
        and activity["start"]
        and activity["gathering_at"] < activity["start"]
    ):
        lines.append(
            f"Samling: {dt_util.as_local(activity['gathering_at']).strftime('%H:%M')}"
        )
    if activity["gathering_location"]:
        lines.append(f"Samlingsplats: {activity['gathering_location']}")
    # Only what is known. A missing invitation date does not prove no invitation was sent.
    if activity["invited_at"]:
        sent = _short_datetime(activity["invited_at"])
        recipients = activity["recipients"]
        suffix = f" till {recipients} st" if recipients is not None else ""
        lines.append(f"Kallelse skickad {sent}{suffix}")
    elif activity["planned_invite_at"]:
        planned = _short_datetime(activity["planned_invite_at"])
        lines.append(f"Kallelse planerad {planned}")
    if activity["attending_count"] is not None:
        lines.append(f"Anmälda: {activity['attending_count']}")
    if activity["web_url"]:
        lines.append(activity["web_url"])

    return CalendarEvent(
        summary=title,
        start=activity["start"],
        end=_event_end(activity),
        location=activity["location"],
        description="\n".join(lines) or None,
    )


def _gathering_event(activity: Activity) -> CalendarEvent | None:
    """A separate event for the gathering (samling) before an activity, if one is set.

    Runs from the gathering time to the activity's own start time. Skipped
    for a cancelled or postponed activity, since there is nothing to gather
    for, and whenever the gathering time is missing or not before the start.
    """
    gathering_at = activity["gathering_at"]
    start = activity["start"]
    if (
        not gathering_at
        or not start
        or gathering_at >= start
        or activity["cancelled"]
        or activity["postponed"]
    ):
        return None

    title = activity["title"] or activity["type"] or "Aktivitet"
    lines = [f"Samling inför: {title}"]
    if activity["gathering_location"]:
        lines.append(f"Samlingsplats: {activity['gathering_location']}")
    elif activity["location"]:
        lines.append(f"Plats: {activity['location']}")

    return CalendarEvent(
        summary=f"Samling: {title}",
        start=gathering_at,
        end=start,
        location=activity["gathering_location"] or activity["location"],
        description="\n".join(lines),
    )


def _activity_events(
    activity: Activity, own_team: str | None = None
) -> list[CalendarEvent]:
    """All calendar events for one activity: an optional gathering event, then the activity."""
    gathering_event = _gathering_event(activity)
    events = [gathering_event] if gathering_event else []
    events.append(_to_event(activity, own_team))
    return events


class SvenskalagCalendar(SvenskalagEntity, CalendarEntity):
    """All activities as calendar events, plus a separate event per gathering time."""

    @property
    def event(self) -> CalendarEvent | None:
        now = dt_util.now()
        upcoming = sorted(
            (
                event
                for activity in self.coordinator.data.activities
                if activity["start"] is not None
                for event in _activity_events(activity, self.coordinator.team_slug)
                if event.end > now
            ),
            key=lambda event: event.start,
        )
        return upcoming[0] if upcoming else None

    async def async_get_events(
        self,
        hass: HomeAssistant,
        start_date: datetime,
        end_date: datetime,
    ) -> list[CalendarEvent]:
        events: list[CalendarEvent] = []
        for activity in self.coordinator.data.activities:
            if not activity["start"]:
                continue
            events.extend(
                event
                for event in _activity_events(activity, self.coordinator.team_slug)
                # Everything that overlaps the asked range, not only what starts in it.
                if event.start < end_date and event.end > start_date
            )
        return events
