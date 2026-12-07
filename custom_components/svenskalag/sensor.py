"""Sensorer: matcher, senaste resultat, tabell och spelare.

Läser enbart förberäknad data från coordinatorn (IbisData).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import Outcome
from .coordinator import IbisCoordinator
from .entity import IbisEntity
from .models import AttrValue, IbisData
from .runtime import InnebandyConfigEntry

PARALLEL_UPDATES: Final = 0


@dataclass(frozen=True, kw_only=True)
class IbisSensorEntityDescription(SensorEntityDescription):
    """Värde, attribut och bild – alla läses ur IbisData."""

    value_fn: Callable[[IbisData], datetime | str | int | None]
    attributes_fn: Callable[[IbisData], dict[str, AttrValue]]
    picture_fn: Callable[[IbisData], str | None] = lambda _: None
    team_only: bool = False


SENSORS: Final[tuple[IbisSensorEntityDescription, ...]] = (
    IbisSensorEntityDescription(
        key="next_match",
        translation_key="nasta_match",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda d: d.next_match.dt if d.next_match else None,
        attributes_fn=lambda d: d.next_attributes,
        picture_fn=lambda d: d.next_picture,
    ),
    IbisSensorEntityDescription(
        key="live_match",
        translation_key="live_match",
        value_fn=lambda d: d.live_value,
        attributes_fn=lambda d: d.live_attributes,
        picture_fn=lambda d: d.live_picture,
    ),
    IbisSensorEntityDescription(
        key="last_result",
        translation_key="last_result",
        value_fn=lambda d: d.last_value,
        attributes_fn=lambda d: d.last_attributes,
        picture_fn=lambda d: d.last_picture,
    ),
    IbisSensorEntityDescription(
        key="squad",
        translation_key="squad",
        value_fn=lambda d: d.squad_count,
        attributes_fn=lambda d: d.squad_attributes,
        team_only=True,
    ),
    IbisSensorEntityDescription(
        key="last_outcome",
        translation_key="last_outcome",
        entity_registry_enabled_default=False,
        device_class=SensorDeviceClass.ENUM,
        options=[str(o) for o in Outcome],
        value_fn=lambda d: str(d.last_outcome) if d.last_outcome else None,
        attributes_fn=lambda d: {},
        team_only=True,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: InnebandyConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Tabellsensorer läggs till för varje tävling laget deltar i, även
    tävlingar som tillkommer under säsongen. Spelarsensorer skapas för
    spelarna i alternativen."""
    coordinator = entry.runtime_data.coordinator
    is_team = coordinator.team_id is not None
    entities: list[SensorEntity] = [
        IbisSensor(coordinator, desc)
        for desc in SENSORS
        if is_team or not desc.team_only
    ]
    entities += [
        IbisPlayerSensor(coordinator, pid, _player_name(coordinator.data, pid))
        for pid in sorted(coordinator.player_ids)
    ]
    async_add_entities(entities)

    known: set[int] = set()

    @callback
    def _add_new_standings() -> None:
        """Lägg till tabellsensorer för tävlingar som dykt upp sedan sist."""
        new = {
            cid: table.competition
            for cid, table in coordinator.data.standings.items()
            if cid not in known
        }
        if new:
            known.update(new)
            async_add_entities(
                IbisStandingsSensor(coordinator, cid, name) for cid, name in new.items()
            )

    _add_new_standings()
    entry.async_on_unload(coordinator.async_add_listener(_add_new_standings))


def _player_name(data: IbisData, player_id: int) -> str:
    stats = data.players.get(player_id)
    return stats.name if stats and stats.name else str(player_id)


class IbisSensor(IbisEntity, SensorEntity):
    """Sensor som läser ett värde ur coordinator.data."""

    entity_description: IbisSensorEntityDescription
    # Trupplistor ändras sällan och kan vara stora: sparas inte i historiken.
    _unrecorded_attributes = frozenset({"players", "leaders"})

    def __init__(
        self, coordinator: IbisCoordinator, description: IbisSensorEntityDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> datetime | str | int | None:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, AttrValue]:
        return self.entity_description.attributes_fn(self.coordinator.data)

    @property
    def entity_picture(self) -> str | None:
        return self.entity_description.picture_fn(self.coordinator.data)


STANDINGS_DESCRIPTION: Final = SensorEntityDescription(
    key="standings", translation_key="standings"
)
PLAYER_DESCRIPTION: Final = SensorEntityDescription(
    key="player",
    translation_key="player",
    state_class=SensorStateClass.MEASUREMENT,
)


class IbisStandingsSensor(IbisEntity, SensorEntity):
    """Lagets placering i en tävling. Hela tabellen som attribut."""

    entity_description = STANDINGS_DESCRIPTION
    _unrecorded_attributes = frozenset({"table"})

    def __init__(
        self, coordinator: IbisCoordinator, competition_id: int, competition: str
    ) -> None:
        super().__init__(coordinator, f"standings_{competition_id}")
        self._competition_id = competition_id
        self._attr_translation_placeholders = {"competition": competition}

    @property
    def native_value(self) -> int | None:
        return self.coordinator.data.standings_values.get(self._competition_id)

    @property
    def extra_state_attributes(self) -> dict[str, AttrValue]:
        return self.coordinator.data.standings_attributes.get(self._competition_id, {})


class IbisPlayerSensor(IbisEntity, SensorEntity):
    """Poäng för en spelare under säsongen, mål och assist som attribut."""

    entity_description = PLAYER_DESCRIPTION

    def __init__(self, coordinator: IbisCoordinator, player_id: int, name: str) -> None:
        super().__init__(coordinator, f"player_{player_id}")
        self._player_id = player_id
        self._attr_translation_placeholders = {"player": name}

    @property
    def native_value(self) -> int | None:
        return self.coordinator.data.player_values.get(self._player_id)

    @property
    def extra_state_attributes(self) -> dict[str, AttrValue]:
        return self.coordinator.data.player_attributes.get(self._player_id, {})

    @property
    def entity_picture(self) -> str | None:
        return self.coordinator.data.player_pictures.get(self._player_id)
