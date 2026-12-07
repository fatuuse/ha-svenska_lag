"""Innebandy-integration för Home Assistant. Tunn setup, ingen logik här."""

from __future__ import annotations

import logging

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration

from .const import (
    CONF_EVENTS,
    CONF_LIVE_INTERVAL,
    CONF_OBJECT_ID,
    CONF_OBJECT_NAME,
    CONF_PLAYERS,
    CONF_SEASON_ID,
    CONF_TYPE,
    DOMAIN,
    PLATFORMS,
    SEASON_AUTO,
    ObjectType,
)
from .coordinator import IbisCoordinator
from .runtime import IbisRuntimeData, InnebandyConfigEntry
from .services import async_setup_services
from .shared import async_get_shared_client, async_release_shared_client

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Tjänster registreras en gång, oberoende av config entries."""
    integration = await async_get_integration(hass, DOMAIN)
    _LOGGER.debug("Innebandy %s startar", integration.version)
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: InnebandyConfigEntry) -> bool:
    try:
        object_type = ObjectType(entry.data[CONF_TYPE])
        object_id = int(entry.data[CONF_OBJECT_ID])
    except (KeyError, ValueError, TypeError) as err:
        raise ConfigEntryError(
            translation_domain=DOMAIN, translation_key="invalid_entry_data"
        ) from err

    client = async_get_shared_client(hass, entry.entry_id)
    entry.async_on_unload(lambda: async_release_shared_client(hass, entry.entry_id))
    coordinator = IbisCoordinator(
        hass,
        entry,
        client,
        object_type=object_type,
        object_id=object_id,
        object_name=entry.data.get(CONF_OBJECT_NAME, str(object_id)),
        season_id=entry.options.get(CONF_SEASON_ID, SEASON_AUTO),
        players=frozenset(entry.options.get(CONF_PLAYERS, [])),
        live_interval=entry.options.get(CONF_LIVE_INTERVAL),
        events_enabled=entry.options.get(CONF_EVENTS),
    )
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = IbisRuntimeData(coordinator=coordinator)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_update_listener(
    hass: HomeAssistant, entry: InnebandyConfigEntry
) -> None:
    """Ladda om när options (säsong) ändras."""
    hass.config_entries.async_schedule_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: InnebandyConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_migrate_entry(hass: HomeAssistant, entry: InnebandyConfigEntry) -> bool:
    """Stub: endast version 1 finns. Nyare versioner kan inte nedgraderas."""
    return entry.version == 1
