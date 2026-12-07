"""Tjänsten innebandy.refresh – uppdatera direkt i stället för att vänta."""

from __future__ import annotations

import asyncio
from typing import Final

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN
from .runtime import InnebandyConfigEntry

SERVICE_REFRESH: Final = "refresh"
ATTR_CONFIG_ENTRY_ID: Final = "config_entry_id"
ATTR_INCLUDE_STANDINGS: Final = "include_standings"

REFRESH_SCHEMA: Final = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Optional(ATTR_INCLUDE_STANDINGS, default=False): cv.boolean,
    }
)


def _target_entries(
    hass: HomeAssistant, entry_id: str | None
) -> list[InnebandyConfigEntry]:
    """Vald post, eller alla laddade poster om ingen anges."""
    if entry_id is None:
        return [
            entry
            for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.state is ConfigEntryState.LOADED
        ]
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="entry_not_found",
            translation_placeholders={"entry_id": entry_id},
        )
    if entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="entry_not_loaded",
            translation_placeholders={"name": entry.title},
        )
    return [entry]


async def _async_refresh(call: ServiceCall) -> None:
    entries = _target_entries(call.hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
    include_standings: bool = call.data[ATTR_INCLUDE_STANDINGS]
    await asyncio.gather(
        *(
            entry.runtime_data.coordinator.async_refresh_now(include_standings)
            for entry in entries
        )
    )


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Registrera tjänsterna en gång (från async_setup)."""
    hass.services.async_register(
        DOMAIN, SERVICE_REFRESH, _async_refresh, schema=REFRESH_SCHEMA
    )
