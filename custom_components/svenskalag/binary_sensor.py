"""Binary sensors for Svenskalag."""

from __future__ import annotations

from typing import Any, Final

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import SvenskalagEntity

# Removed in 0.3.5; the "Kallelser att svara på" sensor holds the same data.
REMOVED_BINARY_SENSOR_KEYS: Final = ("needs_reply",)
MISSING_INVITE = BinarySensorEntityDescription(
    key="missing_invite",
    translation_key="missing_invite",
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    registry = er.async_get(hass)
    for coordinator in entry.runtime_data.values():
        # Drop binary sensors from older versions so they don't linger.
        for key in REMOVED_BINARY_SENSOR_KEYS:
            if entity_id := registry.async_get_entity_id(
                "binary_sensor", DOMAIN, f"{coordinator.stats_key}_{key}"
            ):
                registry.async_remove(entity_id)
        async_add_entities(
            [MissingInviteBinarySensor(coordinator, MISSING_INVITE)],
            config_subentry_id=coordinator.subentry_id,
        )


class MissingInviteBinarySensor(SvenskalagEntity, BinarySensorEntity):
    """On when an upcoming activity has no invitation sent within the lead time.

    A missing invitation date does not always mean nothing was sent (see the
    calendar's own comment on this), but within this short a window before
    the activity it is a useful heads-up.
    """

    @property
    def is_on(self) -> bool | None:
        # Unknown, not off, when the login can't see invitations at all.
        if not self.coordinator.data.invites_visible:
            return None
        return len(self.coordinator.data.missing_invites) > 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "activities": [
                {
                    "title": a["title"],
                    "type": a["type"],
                    "is_game": a["is_game"],
                    "start": a["start"].isoformat() if a["start"] else None,
                    "planned_invite_at": a["planned_invite_at"].isoformat()
                    if a["planned_invite_at"]
                    else None,
                }
                for a in self.coordinator.data.missing_invites
            ]
        }
