"""Binary sensors for Svenskalag."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import SvenskalagEntity

NEEDS_REPLY = BinarySensorEntityDescription(
    key="needs_reply",
    translation_key="needs_reply",
)
MISSING_INVITE = BinarySensorEntityDescription(
    key="missing_invite",
    translation_key="missing_invite",
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    for subentry_id, coordinator in entry.runtime_data.items():
        async_add_entities(
            [
                NeedsReplyBinarySensor(coordinator, NEEDS_REPLY),
                MissingInviteBinarySensor(coordinator, MISSING_INVITE),
            ],
            config_subentry_id=subentry_id or None,
        )


class NeedsReplyBinarySensor(SvenskalagEntity, BinarySensorEntity):
    """On when there are invitations without a reply before the deadline."""

    @property
    def is_on(self) -> bool:
        return len(self.coordinator.data.needs_reply) > 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "activities": [
                {
                    "title": a["title"],
                    "start": a["start"].isoformat() if a["start"] else None,
                    "reply_deadline": a["reply_deadline"].isoformat()
                    if a["reply_deadline"]
                    else None,
                    "withdraw_deadline": a["withdraw_deadline"].isoformat()
                    if a["withdraw_deadline"]
                    else None,
                    "reply_url": a["reply_url"],
                }
                for a in self.coordinator.data.needs_reply
            ]
        }


class MissingInviteBinarySensor(SvenskalagEntity, BinarySensorEntity):
    """On when an upcoming activity has no invitation sent within the lead time.

    A missing invitation date does not always mean nothing was sent (see the
    calendar's own comment on this), but within this short a window before
    the activity it is a useful heads-up.
    """

    @property
    def is_on(self) -> bool:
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
