"""Händelseentitet per hall/lag: avspark, mål, assist, utvisning, periodpaus,
periodstart, slutsignal och matchändring.

Entiteten syns i automationsredigeraren (trigger: entitet → händelse) och
gör det möjligt att välja händelsetyp utan att skriva YAML.
"""

from __future__ import annotations

from typing import Final

from homeassistant.components.event import EventEntity, EventEntityDescription
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import EVENT_ENTITY_TYPES, MATCH_CHANGED
from .coordinator import IbisCoordinator
from .entity import IbisEntity
from .runtime import InnebandyConfigEntry

PARALLEL_UPDATES: Final = 0

MATCH_EVENTS_DESCRIPTION: Final = EventEntityDescription(
    key="match_events",
    translation_key="match_events",
    event_types=EVENT_ENTITY_TYPES,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: InnebandyConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([IbisMatchEventEntity(entry.runtime_data.coordinator)])


class IbisMatchEventEntity(IbisEntity, EventEntity):
    """Utlöses en gång per ny händelse från coordinatorn."""

    entity_description = MATCH_EVENTS_DESCRIPTION

    def __init__(self, coordinator: IbisCoordinator) -> None:
        super().__init__(coordinator, "match_events")

    @callback
    def _handle_coordinator_update(self) -> None:
        coordinator = self.coordinator
        for event in coordinator.new_events:
            self._trigger_event(str(event.type), event.as_event_data())
            self.async_write_ha_state()
        for change in coordinator.new_changes:
            self._trigger_event(MATCH_CHANGED, change.as_event_data())
            self.async_write_ha_state()
        super()._handle_coordinator_update()
