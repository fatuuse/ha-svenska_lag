"""Calendar entity for Svenskalag activities."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .entity import SvenskalagEntity
from .models import Activity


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
    for subentry_id, coordinator in entry.runtime_data.items():
        async_add_entities(
            [SvenskalagCalendar(coordinator, ACTIVITIES)],
            config_subentry_id=subentry_id or None,
        )


def _to_event(activity: Activity) -> CalendarEvent:
    title = activity["title"] or activity["type"] or "Aktivitet"
    if activity["cancelled"]:
        title = f"[Inställd] {title}"
    elif activity["postponed"]:
        title = f"[Flyttad] {title}"

    lines: list[str] = []
    if activity["team"]:
        lines.append(f"Lag: {activity['team']}")
    if activity["opponent"]:
        lines.append(f"Motståndare: {activity['opponent']}")
    if activity["gathering_at"]:
        lines.append(
            f"Samling: {dt_util.as_local(activity['gathering_at']).strftime('%H:%M')}"
        )
    if activity["gathering_location"]:
        lines.append(f"Samlingsplats: {activity['gathering_location']}")
    # Only what is known. A missing invitation date does not prove no invitation was sent.
    if activity["invited_at"]:
        sent = dt_util.as_local(activity["invited_at"]).strftime("%d %b %H:%M")
        recipients = activity["recipients"]
        suffix = f" till {recipients} st" if recipients is not None else ""
        lines.append(f"Kallelse skickad {sent}{suffix}")
    elif activity["planned_invite_at"]:
        planned = dt_util.as_local(activity["planned_invite_at"]).strftime(
            "%d %b %H:%M"
        )
        lines.append(f"Kallelse planerad {planned}")
    if activity["attending_count"] is not None:
        lines.append(f"Anmälda: {activity['attending_count']}")
    if activity["web_url"]:
        lines.append(activity["web_url"])

    return CalendarEvent(
        summary=title,
        start=activity["start"],
        end=activity["end"] or activity["start"],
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


def _activity_events(activity: Activity) -> list[CalendarEvent]:
    """All calendar events for one activity: an optional gathering event, then the activity."""
    gathering_event = _gathering_event(activity)
    events = [gathering_event] if gathering_event else []
    events.append(_to_event(activity))
    return events


class SvenskalagCalendar(SvenskalagEntity, CalendarEntity):
    """All activities as calendar events, plus a separate event per gathering time."""

    @property
    def event(self) -> CalendarEvent | None:
        now = dt_util.now()
        candidates: list[CalendarEvent] = []
        for activity in self.coordinator.data.activities:
            if activity["end"] and activity["end"] >= now:
                candidates.extend(_activity_events(activity))
        upcoming = sorted(
            (event for event in candidates if event.end >= now),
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
                for event in _activity_events(activity)
                if event.start and start_date <= event.start < end_date
            )
        return events
