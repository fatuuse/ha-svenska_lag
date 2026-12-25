"""Sensors for Svenskalag."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, TeamKind
from .coordinator import SvenskalagCoordinator, SvenskalagData
from .entity import SvenskalagEntity, activity_attributes
from .models import Activity

PickActivity = Callable[[SvenskalagData], Activity | None]
PickValue = Callable[[SvenskalagData], datetime | None]


@dataclass(frozen=True, kw_only=True)
class SvenskalagSensorDescription(SensorEntityDescription):
    """Sensor description with the extra bits specific to this integration.

    pick selects which activity (next training/match) a sensor reads from;
    used by every sensor except MembershipDateSensor, which reads a plain
    datetime value via value_fn instead. field reads one precomputed field
    off the picked activity, or off the admin dict for the admin number
    sensors.
    """

    pick: PickActivity | None = None
    value_fn: PickValue | None = None
    field: str | None = None
    # Team kinds the sensor is enabled for by default; None means always.
    enabled_for: frozenset[TeamKind] | None = None
    # Default when the team kind is unknown (person key logins, unread pages).
    enabled_when_unknown: bool = True

    def enabled_by_default(self, kind: TeamKind | None) -> bool:
        """Whether a new sensor starts enabled for this kind of team."""
        if self.enabled_for is None:
            return True
        if kind is None:
            return self.enabled_when_unknown
        return kind in self.enabled_for


_SPORTS: Final = frozenset({TeamKind.TEAM_SPORT, TeamKind.INDIVIDUAL_SPORT})
_TEAM_SPORT: Final = frozenset({TeamKind.TEAM_SPORT})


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
    enabled_for=_SPORTS,
)
NEXT_MATCH_ATTENDANCE = SvenskalagSensorDescription(
    key="next_match_attendance",
    translation_key="next_match_attendance",
    state_class=SensorStateClass.MEASUREMENT,
    pick=lambda d: d.next_match,
    enabled_for=_TEAM_SPORT,
)
NEXT_TRAINING_INVITED = SvenskalagSensorDescription(
    key="next_training_invited",
    translation_key="next_training_invited",
    state_class=SensorStateClass.MEASUREMENT,
    pick=lambda d: d.next_training,
    enabled_for=_SPORTS,
)
NEXT_MATCH_INVITED = SvenskalagSensorDescription(
    key="next_match_invited",
    translation_key="next_match_invited",
    state_class=SensorStateClass.MEASUREMENT,
    pick=lambda d: d.next_match,
    enabled_for=_TEAM_SPORT,
)
NEXT_MEETING = SvenskalagSensorDescription(
    key="next_meeting",
    translation_key="next_meeting",
    device_class=SensorDeviceClass.TIMESTAMP,
    pick=lambda d: d.next_meeting,
    enabled_for=frozenset({TeamKind.SCOUTING}),
    enabled_when_unknown=False,
)
NEXT_COMPETITION = SvenskalagSensorDescription(
    key="next_competition",
    translation_key="next_competition",
    device_class=SensorDeviceClass.TIMESTAMP,
    pick=lambda d: d.next_competition,
    enabled_for=frozenset({TeamKind.INDIVIDUAL_SPORT}),
    enabled_when_unknown=False,
)
# Removed in 0.3.2; "not_attending" is an attribute of the invited sensors now.
REMOVED_SENSOR_KEYS: Final = ("next_training_not_attending", "next_match_not_attending")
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
LATEST_NEWS = SvenskalagSensorDescription(
    key="latest_news",
    translation_key="latest_news",
)
TEAM_STATS = SvenskalagSensorDescription(
    key="team_stats",
    translation_key="team_stats",
    state_class=SensorStateClass.MEASUREMENT,
    # Off for every team from the start: series points only exist for team
    # sports, and younger teams play without a table. Turn it on when needed.
    enabled_for=frozenset(),
    enabled_when_unknown=False,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    registry = er.async_get(hass)
    for coordinator in entry.runtime_data.values():
        # Drop sensors from older versions so they don't linger as unavailable.
        for key in REMOVED_SENSOR_KEYS:
            if entity_id := registry.async_get_entity_id(
                "sensor", DOMAIN, f"{coordinator.stats_key}_{key}"
            ):
                registry.async_remove(entity_id)
        entities: list[SensorEntity] = [
            NextActivitySensor(coordinator, NEXT_ACTIVITY),
            UpcomingCountSensor(coordinator, UPCOMING_COUNT),
            NextAttendanceSensor(coordinator, NEXT_TRAINING_ATTENDANCE),
            NextAttendanceSensor(coordinator, NEXT_MATCH_ATTENDANCE),
            NextInvitationSensor(coordinator, NEXT_TRAINING_INVITED),
            NextInvitationSensor(coordinator, NEXT_MATCH_INVITED),
            NextOfTypeSensor(coordinator, NEXT_MEETING),
            NextOfTypeSensor(coordinator, NEXT_COMPETITION),
        ]
        if coordinator.api.supports_replies:
            entities.append(
                UnansweredInvitationsSensor(coordinator, UNANSWERED_INVITATIONS)
            )
        if coordinator.api.supports_admin:
            entities += [
                AdminNumberSensor(coordinator, SMS_FREE),
                AdminNumberSensor(coordinator, PENDING_INVITES),
            ]
        if hasattr(coordinator.api, "async_get_membership_periods"):
            entities += [
                MembershipDateSensor(coordinator, MEMBERSHIP_PERIOD_END),
                MembershipDateSensor(coordinator, CARD_VALID_UNTIL),
            ]
        if hasattr(coordinator.api, "async_get_latest_news"):
            entities.append(LatestNewsSensor(coordinator, LATEST_NEWS))
        if hasattr(coordinator.api, "async_get_team_stats"):
            entities.append(TeamStatsSensor(coordinator, TEAM_STATS))
        async_add_entities(entities, config_subentry_id=coordinator.subentry_id)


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


class NextOfTypeSensor(SvenskalagEntity, SensorEntity):
    """Start of the next meeting or competition, with details as attributes."""

    entity_description: SvenskalagSensorDescription

    @property
    def _activity(self) -> Activity | None:
        pick = self.entity_description.pick
        assert pick is not None
        return pick(self.coordinator.data)

    @property
    def native_value(self) -> datetime | None:
        activity = self._activity
        return activity["start"] if activity else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        activity = self._activity
        return activity_attributes(activity) if activity else None


class UpcomingCountSensor(SvenskalagEntity, SensorEntity):
    """Number of upcoming (non-cancelled) activities in the fetch window."""

    entity_description: SvenskalagSensorDescription

    @property
    def native_value(self) -> int:
        return self.coordinator.data.upcoming_count

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"days_ahead": self.coordinator.days_ahead}


class NextAttendanceSensor(SvenskalagEntity, SensorEntity):
    """Number of people who answered yes to the next training or match."""

    entity_description: SvenskalagSensorDescription

    @property
    def _activity(self) -> Activity | None:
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


def _not_attending(activity: Activity) -> int | None:
    """Invited minus the yes answers, or None when either is unknown."""
    invited, attending = activity["recipients"], activity["attending_count"]
    if invited is None or attending is None:
        return None
    return max(invited - attending, 0)


class NextInvitationSensor(SvenskalagEntity, SensorEntity):
    """Invited count for the next training or match.

    The not_attending attribute is invited minus the yes answers. The page only
    lists yes answers, so people who answered no are included in it.
    """

    entity_description: SvenskalagSensorDescription

    @property
    def _activity(self) -> Activity | None:
        pick = self.entity_description.pick
        assert pick is not None
        return pick(self.coordinator.data)

    @property
    def native_value(self) -> int | None:
        activity = self._activity
        return activity["recipients"] if activity else None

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
            "not_attending": _not_attending(activity),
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
                    # Pass this to svenskalag.reply to answer.
                    "activity_id": a["id"],
                    "title": a["title"],
                    "start": a["start"].isoformat() if a["start"] else None,
                    "unanswered": [
                        r["name"]
                        for r in a["member_replies"] or []
                        if r.get("response") == "unanswered"
                    ],
                    "reply_deadline": a["reply_deadline"].isoformat()
                    if a["reply_deadline"]
                    else None,
                    "withdraw_deadline": a["withdraw_deadline"].isoformat()
                    if a["withdraw_deadline"]
                    else None,
                    "reply_url": a["reply_url"] or a["web_url"],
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
        if not admin:
            return None
        field = self.entity_description.field
        if field == "sms_free" and admin.get("sms_bought") is not None:
            return {"sms_bought": admin["sms_bought"]}
        if field == "pending_invites" and admin.get("pending_invites_per_person"):
            return {"per_person": admin["pending_invites_per_person"]}
        return None


class LatestNewsSensor(SvenskalagEntity, SensorEntity):
    """Title of the latest news article on the team's website."""

    entity_description: SvenskalagSensorDescription

    @property
    def native_value(self) -> str | None:
        news = self.coordinator.data.latest_news
        if not news or not news.get("title"):
            return None
        # Home Assistant truncates state strings at 255 characters anyway;
        # cut it here so the full title is still visible via the attribute.
        return news["title"][:255]

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        news = self.coordinator.data.latest_news
        if not news:
            return None
        return {
            "title": news.get("title"),
            "teaser": news.get("teaser"),
            "url": news.get("url"),
        }


class TeamStatsSensor(SvenskalagEntity, SensorEntity):
    """Points in the current season, from the team's season stats table.

    The table lists the current season first. Unknown before the table has
    any rows (team has no stats page, or the site format changed). The
    points value itself is unknown ("-") before the season has any games
    with recorded points, which is normal at the start of a season.
    """

    entity_description: SvenskalagSensorDescription

    @property
    def _current_season(self) -> dict[str, Any] | None:
        stats = self.coordinator.data.team_stats
        return stats[0] if stats else None

    @property
    def native_value(self) -> int | None:
        season = self._current_season
        return season["points"] if season else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        season = self._current_season
        if not season:
            return None
        return {
            "season": season["season"],
            "played": season["played"],
            "wins": season["wins"],
            "draws": season["draws"],
            "losses": season["losses"],
            "overtime_wins": season["overtime_wins"],
            "goal_diff": season["goal_diff"],
        }
