"""Kalenderentitet. Läser enbart förberäknad data."""

from __future__ import annotations

from datetime import datetime
from typing import Final

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import IbisCoordinator
from .entity import IbisEntity
from .models import AttrValue, CalendarEntry
from .runtime import InnebandyConfigEntry
from .summaries import entries_in_range

PARALLEL_UPDATES: Final = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: InnebandyConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([InnebandyCalendar(entry.runtime_data.coordinator)])


def _to_event(entry: CalendarEntry) -> CalendarEvent:
    """CalendarEntry → HA:s CalendarEvent (ren omvandling)."""
    return CalendarEvent(
        start=entry.start,
        end=entry.end,
        summary=entry.summary,
        description=entry.description,
        location=entry.location,
    )


class InnebandyCalendar(IbisEntity, CalendarEntity):
    """All filtrering/sortering sker i coordinatorn (via summaries.py)."""

    _attr_translation_key = "kalender"

    def __init__(self, coordinator: IbisCoordinator) -> None:
        super().__init__(coordinator, "calendar")

    @property
    def event(self) -> CalendarEvent | None:
        entry = self.coordinator.data.current_entry
        return _to_event(entry) if entry else None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        entries = self.coordinator.data.calendar_entries
        return [_to_event(e) for e in entries_in_range(entries, start_date, end_date)]

    @property
    def extra_state_attributes(self) -> dict[str, AttrValue]:
        return self.coordinator.data.calendar_attributes
