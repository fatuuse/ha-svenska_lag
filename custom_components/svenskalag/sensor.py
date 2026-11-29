"""Sensors for Svenskalag."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DAYS_AHEAD
from .coordinator import SvenskalagCoordinator, SvenskalagData
from .entity import SvenskalagEntity, activity_attributes

PickActivity = Callable[[SvenskalagData], dict[str, Any] | None]
PickValue = Callable[[SvenskalagData], datetime | None]


@dataclass(frozen=True, kw_only=True)
class SvenskalagSensorDescription(SensorEntityDescription):
    """Sensor description with the extra bits specific to this integration.

    pick selects which activity (next training/match) a sensor reads from;
    used by every sensor except MembershipDateSensor, which reads a plain
    datetime value via value_fn instead. field reads one precomputed field
    off the picked activity, or off the admin dict for the admin number
    sensors. mode distinguishes the two invitation sensors that share a pick
    function.
    """

    pick: PickActivity | None = None
    value_fn: PickValue | None = None
    field: str | None = None
    mode: str | None = None


NEXT_ACTIVITY = SvenskalagSensorDescription(
    key="next_activity",
    translation_key="next_activity",
    device_class=SensorDeviceClass.TIMESTAMP,
)
UPCOMING_COUNT = SvenskalagSensorDescription(
    key="upcoming_count",
    translation_key="upcoming_count",
    state_class=SensorStateClass.MEASUREMENT,
)
NEXT_TRAINING_ATTENDANCE = SvenskalagSensorDescription(
    key="next_training_attendance",
    translation_key="next_training_attendance",
    state_class=SensorStateClass.MEASUREMENT,
    pick=lambda d: d.next_training,
)
NEXT_MATCH_ATTENDANCE = SvenskalagSensorDescription(
    key="next_match_attendance",
    translation_key="next_match_attendance",
    state_class=SensorStateClass.MEASUREMENT,
    pick=lambda d: d.next_match,
)
NEXT_TRAINING_PLAYERS = SvenskalagSensorDescription(
    key="next_training_players",
    translation_key="next_training_players",
    state_class=SensorStateClass.MEASUREMENT,
    pick=lambda d: d.next_training,
    field="attending_players",
)
NEXT_TRAINING_LEADERS = SvenskalagSensorDescription(
    key="next_training_leaders",
    translation_key="next_training_leaders",
    state_class=SensorStateClass.MEASUREMENT,
    pick=lambda d: d.next_training,
    field="attending_leaders",
)
NEXT_MATCH_PLAYERS = SvenskalagSensorDescription(
    key="next_match_players",
    translation_key="next_match_players",
    state_class=SensorStateClass.MEASUREMENT,
    pick=lambda d: d.next_match,
    field="attending_players",
)
NEXT_MATCH_LEADERS = SvenskalagSensorDescription(
    key="next_match_leaders",
    translation_key="next_match_leaders",
    state_class=SensorStateClass.MEASUREMENT,
    pick=lambda d: d.next_match,
    field="attending_leaders",
)
NEXT_TRAINING_INVITED = SvenskalagSensorDescription(
    key="next_training_invited",
    translation_key="next_training_invited",
    state_class=SensorStateClass.MEASUREMENT,
    pick=lambda d: d.next_training,
    mode="invited",
)
NEXT_TRAINING_NOT_ATTENDING = SvenskalagSensorDescription(
    key="next_training_not_attending",
    translation_key="next_training_not_attending",
    state_class=SensorStateClass.MEASUREMENT,
    pick=lambda d: d.next_training,
    mode="not_attending",
)
NEXT_MATCH_INVITED = SvenskalagSensorDescription(
    key="next_match_invited",
    translation_key="next_match_invited",
    state_class=SensorStateClass.MEASUREMENT,
    pick=lambda d: d.next_match,
    mode="invited",
)
NEXT_MATCH_NOT_ATTENDING = SvenskalagSensorDescription(
    key="next_match_not_attending",
    translation_key="next_match_not_attending",
    state_class=SensorStateClass.MEASUREMENT,
    pick=lambda d: d.next_match,
    mode="not_attending",
)
UNANSWERED_INVITATIONS = SvenskalagSensorDescription(
    key="unanswered_invitations",
    translation_key="unanswered_invitations",
    state_class=SensorStateClass.MEASUREMENT,
)
SMS_FREE = SvenskalagSensorDescription(
    key="sms_free",
    translation_key="sms_free",
    state_class=SensorStateClass.MEASUREMENT,
    field="sms_free",
)
NEW_APPLICATIONS = SvenskalagSensorDescription(
    key="new_applications",
    translation_key="new_applications",
    state_class=SensorStateClass.MEASUREMENT,
    field="new_applications",
)
PENDING_INVITES = SvenskalagSensorDescription(
    key="pending_invites",
    translation_key="pending_invites",
    state_class=SensorStateClass.MEASUREMENT,
    field="pending_invites",
)
MEMBERSHIP_PERIOD_END = SvenskalagSensorDescription(
    key="membership_period_end",
    translation_key="membership_period_end",
    device_class=SensorDeviceClass.TIMESTAMP,
    value_fn=lambda d: d.membership_period_end,
)
CARD_VALID_UNTIL = SvenskalagSensorDescription(
    key="card_valid_until",
    translation_key="card_valid_until",
    device_class=SensorDeviceClass.TIMESTAMP,
    value_fn=lambda d: d.card_valid_until,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    for subentry_id, coordinator in entry.runtime_data.items():
        entities: list[SensorEntity] = [
            NextActivitySensor(coordinator, NEXT_ACTIVITY),
            UpcomingCountSensor(coordinator, UPCOMING_COUNT),
            NextAttendanceSensor(coordinator, NEXT_TRAINING_ATTENDANCE),
            NextAttendanceSensor(coordinator, NEXT_MATCH_ATTENDANCE),
            NextAttendanceSplitSensor(coordinator, NEXT_TRAINING_PLAYERS),
            NextAttendanceSplitSensor(coordinator, NEXT_TRAINING_LEADERS),
            NextAttendanceSplitSensor(coordinator, NEXT_MATCH_PLAYERS),
            NextAttendanceSplitSensor(coordinator, NEXT_MATCH_LEADERS),
            NextInvitationSensor(coordinator, NEXT_TRAINING_INVITED),
            NextInvitationSensor(coordinator, NEXT_TRAINING_NOT_ATTENDING),
            NextInvitationSensor(coordinator, NEXT_MATCH_INVITED),
            NextInvitationSensor(coordinator, NEXT_MATCH_NOT_ATTENDING),
        ]
        if coordinator.api.supports_replies:
            entities.append(
                UnansweredInvitationsSensor(coordinator, UNANSWERED_INVITATIONS)
            )
        if coordinator.api.supports_admin:
            entities += [
                AdminNumberSensor(coordinator, SMS_FREE),
                AdminNumberSensor(coordinator, NEW_APPLICATIONS),
                AdminNumberSensor(coordinator, PENDING_INVITES),
            ]
        if hasattr(coordinator.api, "async_get_membership_periods"):
            entities += [
                MembershipDateSensor(coordinator, MEMBERSHIP_PERIOD_END),
                MembershipDateSensor(coordinator, CARD_VALID_UNTIL),
            ]
        async_add_entities(entities, config_subentry_id=subentry_id or None)


class NextActivitySensor(SvenskalagEntity, SensorEntity):
    """Timestamp of the next activity, with details as attributes."""

    entity_description: SvenskalagSensorDescription

    @property
    def native_value(self):
        nxt = self.coordinator.data.next_activity
        return nxt["start"] if nxt else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        nxt = self.coordinator.data.next_activity
        return activity_attributes(nxt) if nxt else None


class UpcomingCountSensor(SvenskalagEntity, SensorEntity):
    """Number of upcoming (non-cancelled) activities in the fetch window."""

    entity_description: SvenskalagSensorDescription

    @property
    def native_value(self) -> int:
        return self.coordinator.data.upcoming_count

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"days_ahead": DAYS_AHEAD}


class NextAttendanceSensor(SvenskalagEntity, SensorEntity):
    """Number of people who answered yes to the next training or match."""

    entity_description: SvenskalagSensorDescription

    @property
    def _activity(self) -> dict[str, Any] | None:
        pick = self.entity_description.pick
        assert pick is not None
        return pick(self.coordinator.data)

    @property
    def native_value(self) -> int | None:
        activity = self._activity
        return activity["attending_count"] if activity else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        activity = self._activity
        if not activity:
            return None
        return {
            "title": activity["title"],
            "starts_at": activity["start"].isoformat() if activity["start"] else None,
            "location": activity["location"],
            "invited_at": activity["invited_at"].isoformat()
            if activity["invited_at"]
            else None,
            "players": activity["attending_players"],
            "leaders": activity["attending_leaders"],
        }


class MembershipDateSensor(SvenskalagEntity, SensorEntity):
    """A date from the membership periods: when the current period or the card ends."""

    entity_description: SvenskalagSensorDescription

    @property
    def native_value(self) -> datetime | None:
        value_fn = self.entity_description.value_fn
        assert value_fn is not None
        return value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        name = self.coordinator.data.membership_period_name
        return {"period": name} if name else None


class NextInvitationSensor(SvenskalagEntity, SensorEntity):
    """Invited count, or people invited but not yet attending, for the next training or match.

    "not_attending" is invited minus the yes answers. The page only lists yes answers,
    so people who answered no are included in this number.
    """

    entity_description: SvenskalagSensorDescription

    @property
    def _activity(self) -> dict[str, Any] | None:
        pick = self.entity_description.pick
        assert pick is not None
        return pick(self.coordinator.data)

    @property
    def native_value(self) -> int | None:
        activity = self._activity
        if not activity:
            return None
        if self.entity_description.mode == "invited":
            return activity["recipients"]
        invited, attending = activity["recipients"], activity["attending_count"]
        if invited is None or attending is None:
            return None
        return max(invited - attending, 0)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        activity = self._activity
        if not activity:
            return None
        return {
            "title": activity["title"],
            "starts_at": activity["start"].isoformat() if activity["start"] else None,
            "invited_at": activity["invited_at"].isoformat()
            if activity["invited_at"]
            else None,
            "invited": activity["recipients"],
            "attending": activity["attending_count"],
        }


class UnansweredInvitationsSensor(SvenskalagEntity, SensorEntity):
    """Upcoming invitations the person has not answered yet, before the reply deadline."""

    entity_description: SvenskalagSensorDescription

    @property
    def native_value(self) -> int:
        return len(self.coordinator.data.needs_reply)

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
                    "reply_url": a["reply_url"],
                }
                for a in self.coordinator.data.needs_reply
            ]
        }


class AdminNumberSensor(SvenskalagEntity, SensorEntity):
    """A number from the admin pages. Unknown when the login has no admin rights."""

    entity_description: SvenskalagSensorDescription

    def __init__(
        self,
        coordinator: SvenskalagCoordinator,
        description: SvenskalagSensorDescription,
    ) -> None:
        super().__init__(coordinator, description)
        # The SMS sensor starts disabled for new entries. Enable it under the entity's settings.
        self._attr_entity_registry_enabled_default = description.key != "sms_free"

    @property
    def native_value(self) -> int | None:
        admin = self.coordinator.data.admin
        field = self.entity_description.field
        assert field is not None
        return admin.get(field) if admin else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        admin = self.coordinator.data.admin
        if (
            self.entity_description.field == "sms_free"
            and admin
            and admin.get("sms_bought") is not None
        ):
            return {"sms_bought": admin["sms_bought"]}
        return None


class NextAttendanceSplitSensor(SvenskalagEntity, SensorEntity):
    """Players or leaders among those attending the next training or match.

    None when the presence page does not carry a member type per person,
    which happens if the site changes how it lists attendees.
    """

    entity_description: SvenskalagSensorDescription

    @property
    def native_value(self) -> int | None:
        pick = self.entity_description.pick
        field = self.entity_description.field
        assert pick is not None
        assert field is not None
        activity = pick(self.coordinator.data)
        return activity[field] if activity else None
