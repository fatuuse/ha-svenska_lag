"""The Svenskalag integration.

Two kinds of config entries are supported:
- Person key (API): one entry, one person.
- Username and password: one entry per username, with one subentry per team.
  Each team gets its own coordinator and devices.
"""

from __future__ import annotations

import asyncio
import logging

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import (
    async_create_clientsession,
    async_get_clientsession,
)
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration

from .api import SvenskalagApi
from .const import (
    CONF_DOMAIN,
    CONF_PASSWORD,
    CONF_TEAM_SLUG,
    CONF_TOKEN,
    CONF_USERNAME,
    DOMAIN,
    ISSUE_LEGACY_ENTRY_FORMAT,
    PERSON_KEY_COORDINATOR,
)
from .coordinator import SvenskalagCoordinator, async_remove_page_stores
from .services import async_register_services
from .web_client import SharedAccountData, SvenskalagWebClient

_LOGGER = logging.getLogger(__name__)

# This integration is only set up from config entries, never from YAML.
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CALENDAR,
]


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload when options, data or teams change.

    A removed team's saved pages and login cookies are deleted after the
    reload, once its coordinator has stopped.
    """
    running: dict[str, SvenskalagCoordinator] = getattr(entry, "runtime_data", {})
    removed = [
        coordinator
        for key, coordinator in running.items()
        if key != PERSON_KEY_COORDINATOR and key not in entry.subentries
    ]
    await hass.config_entries.async_reload(entry.entry_id)
    for coordinator in removed:
        _LOGGER.debug("Removing saved pages of removed team %s", coordinator.team_slug)
        await coordinator.async_remove_saved_pages()


def _web_coordinator(
    hass: HomeAssistant,
    entry: ConfigEntry,
    subentry_id: str | None,
    team_slug: str,
    shared: SharedAccountData,
) -> SvenskalagCoordinator:
    # Each team gets its own cookie jar, so one team's login doesn't affect
    # another. The session comes from Home Assistant: it shares HA's connection
    # pool and settings and is closed by HA when the entry unloads.
    session = async_create_clientsession(hass, cookie_jar=aiohttp.CookieJar())
    client = SvenskalagWebClient(
        session,
        entry.data[CONF_DOMAIN],
        team_slug,
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
        shared,
    )
    return SvenskalagCoordinator(hass, entry, client, subentry_id, team_slug)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Svenskalag from a config entry."""
    # Shows in debug logs which version is actually running (cached lookup).
    integration = await async_get_integration(hass, DOMAIN)
    _LOGGER.debug("Setting up Svenskalag %s", integration.version)
    coordinators: dict[str, SvenskalagCoordinator] = {}

    if CONF_TOKEN in entry.data:
        api = SvenskalagApi(async_get_clientsession(hass), entry.data[CONF_TOKEN])
        coordinators[PERSON_KEY_COORDINATOR] = SvenskalagCoordinator(
            hass, entry, api, None, None
        )
    elif CONF_TEAM_SLUG in entry.data:
        ir.async_create_issue(
            hass,
            DOMAIN,
            f"{ISSUE_LEGACY_ENTRY_FORMAT}_{entry.entry_id}",
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=ISSUE_LEGACY_ENTRY_FORMAT,
            translation_placeholders={"title": entry.title},
        )
        raise ConfigEntryError(
            translation_domain=DOMAIN, translation_key="legacy_entry_format"
        )
    else:
        # One per login: pages like Mina sidor > Kallelser are fetched once
        # and shared by all the login's teams.
        shared = SharedAccountData()
        for subentry in entry.subentries.values():
            coordinators[subentry.subentry_id] = _web_coordinator(
                hass, entry, subentry.subentry_id, subentry.data[CONF_TEAM_SLUG], shared
            )

    # All teams at once: one slow team shouldn't hold up the others.
    results = await asyncio.gather(
        *(c.async_config_entry_first_refresh() for c in coordinators.values()),
        return_exceptions=True,
    )
    errors = [result for result in results if isinstance(result, BaseException)]
    if errors:
        # A rejected login fails every team; asking for the password wins.
        raise next(
            (err for err in errors if isinstance(err, ConfigEntryAuthFailed)),
            errors[0],
        )

    entry.runtime_data = coordinators
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the services shared by every Svenskalag login. See services.py."""
    async_register_services(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete files this login left in .storage. See coordinator.py."""
    await async_remove_page_stores(hass, entry)
