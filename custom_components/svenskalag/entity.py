"""Shared helpers for Svenskalag entities."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import SvenskalagCoordinator
from .models import Activity


class SvenskalagEntity(CoordinatorEntity[SvenskalagCoordinator]):
    """Base entity: one device per team, or one per person key login.

    Every entity is built from an EntityDescription, which carries its key,
    translation_key and device/state class. Platform-specific descriptions
    may add extra fields (see sensor.py's SvenskalagSensorDescription).
    """

    _attr_has_entity_name = True
    entity_description: EntityDescription

    def __init__(
        self, coordinator: SvenskalagCoordinator, description: EntityDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.stats_key}_{description.key}"
        enabled_by_default = getattr(description, "enabled_by_default", None)
        if callable(enabled_by_default):
            self._attr_entity_registry_enabled_default = enabled_by_default(
                coordinator.data.team_kind
            )
        team = coordinator.team_slug or coordinator.data.person_name
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.stats_key)},
            # Device names can't be translated; the brand alone is the fallback.
            name=f"Svenskalag {team}" if team else "Svenskalag",
            manufacturer="Svenskalag",
            entry_type=DeviceEntryType.SERVICE,
        )


def activity_attributes(activity: Activity) -> dict[str, Any]:
    """Flatten an activity into entity attributes."""
    return {
        # Pass this to svenskalag.reply to answer the invitation.
        "activity_id": activity["id"],
        "title": activity["title"],
        "type": activity["type"],
        "team": activity["team"],
        "is_game": activity["is_game"],
        "opponent": activity["opponent"],
        "is_home": activity["is_home"],
        "location": activity["location"],
        "gathering_at": activity["gathering_at"].isoformat()
        if activity["gathering_at"]
        else None,
        "gathering_location": activity["gathering_location"],
        "cancelled": activity["cancelled"],
        "postponed": activity["postponed"],
        "attending": activity["attending"],
        "reply_deadline": activity["reply_deadline"].isoformat()
        if activity["reply_deadline"]
        else None,
        "withdraw_deadline": activity["withdraw_deadline"].isoformat()
        if activity["withdraw_deadline"]
        else None,
        "reply_url": activity["reply_url"],
        "web_url": activity["web_url"],
        "type_id": activity["type_id"],
        "reply_comment": activity["reply_comment"],
        "replied_at": activity["replied_at"].isoformat()
        if activity["replied_at"]
        else None,
        "invitation_message": activity["invitation_message"],
        "attending_players": activity["attending_players"],
        "member_replies": activity["member_replies"],
        "attending_leaders": activity["attending_leaders"],
    }
