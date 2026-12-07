"""Runtime-data lagrad på ConfigEntry.runtime_data (inte hass.data)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TypeAlias

from homeassistant.config_entries import ConfigEntry

from .coordinator import IbisCoordinator


@dataclass
class IbisRuntimeData:
    """Allt en config entry behöver under körning."""

    coordinator: IbisCoordinator


InnebandyConfigEntry: TypeAlias = ConfigEntry[IbisRuntimeData]
