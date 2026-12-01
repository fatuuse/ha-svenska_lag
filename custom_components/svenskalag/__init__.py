"""The Svenskalag integration.

Two kinds of config entries are supported:
- Person key (API): one entry, one person.
- Username and password: one entry per username, with one subentry per team.
  Each team gets its own coordinator and devices.
"""

from __future__ import annotations

import logging

import aiohttp
import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import (
    ConfigEntryError,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import SvenskalagApi, SvenskalagError
from .const import (
    CONF_DOMAIN,
    CONF_PASSWORD,
    CONF_TEAM_SLUG,
    CONF_TOKEN,
    CONF_USERNAME,
    DOMAIN,
    ISSUE_LEGACY_ENTRY_FORMAT,
    MAX_SMS_LENGTH,
    SERVICE_SEND_SMS,
    SmsRecipientType,
)
from .coordinator import SvenskalagCoordinator
from .web_client import SvenskalagWebClient

_LOGGER = logging.getLogger(__name__)

# This integration is only set up from config entries, never from YAML.
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SEND_SMS_SCHEMA = vol.Schema(
    {
        vol.Required("device_id"): cv.string,
        vol.Required("recipient_type"): vol.In(list(SmsRecipientType)),
        vol.Required("message"): vol.All(
            cv.string, vol.Length(min=1, max=MAX_SMS_LENGTH)
        ),
        vol.Required("sender_no"): cv.string,
        vol.Required("confirm"): cv.boolean,
    }
)

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CALENDAR,
]


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload when options change, so the new interval takes effect."""
    await hass.config_entries.async_reload(entry.entry_id)


def _web_coordinator(
    hass: HomeAssistant,
    entry: ConfigEntry,
    subentry_id: str | None,
    team_slug: str,
) -> SvenskalagCoordinator:
    # Each team gets its own session, so cookies from one team do not affect another.
    session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar())
    entry.async_on_unload(session.close)
    client = SvenskalagWebClient(
        session,
        entry.data[CONF_DOMAIN],
        team_slug,
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
    )
    return SvenskalagCoordinator(hass, entry, client, subentry_id, team_slug)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Svenskalag from a config entry."""
    coordinators: dict[str, SvenskalagCoordinator] = {}

    if CONF_TOKEN in entry.data:
        api = SvenskalagApi(async_get_clientsession(hass), entry.data[CONF_TOKEN])
        coordinators[""] = SvenskalagCoordinator(hass, entry, api, None, None)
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
            "Den här posten använder det gamla formatet med ett lag per post, "
            "vilket inte längre stöds. Ta bort den och lägg till inloggningen "
            "igen, lägg sedan till lagen."
        )
    else:
        for subentry in entry.subentries.values():
            coordinators[subentry.subentry_id] = _web_coordinator(
                hass, entry, subentry.subentry_id, subentry.data[CONF_TEAM_SLUG]
            )

    for coordinator in coordinators.values():
        await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinators
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


def _find_coordinator(
    hass: HomeAssistant, device_id: str
) -> SvenskalagCoordinator | None:
    """Find the team coordinator behind a Svenskalag device."""
    device = dr.async_get(hass).async_get(device_id)
    if device is None:
        return None
    for entry_id in device.config_entries:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN:
            continue
        for coordinator in (entry.runtime_data or {}).values():
            if (DOMAIN, coordinator.stats_key) in device.identifiers:
                return coordinator
    return None


async def _async_handle_send_sms(hass: HomeAssistant, call: ServiceCall) -> None:
    """Send an SMS for a team, but only on behalf of a Home Assistant administrator.

    Service calls carry the identity of whoever triggered them. Calls with no
    signed-in user (for example an automation with no "run as" user) are
    refused, since there is then no administrator to check. Call this from a
    dashboard button, a script run by an admin, or Developer Tools > Services
    while signed in as an admin.
    """
    user_id = call.context.user_id
    if user_id is None:
        raise ServiceValidationError(
            "SMS kan bara skickas av en inloggad administratör i Home Assistant, "
            "till exempel via en instrumentpanelsknapp eller Utvecklarverktyg."
        )
    user = await hass.auth.async_get_user(user_id)
    if user is None or not user.is_admin:
        raise ServiceValidationError(
            "Bara administratörer i Home Assistant får skicka SMS via Svenskalag."
        )

    if not call.data["confirm"]:
        raise ServiceValidationError("Sätt confirm: true för att skicka SMS:et.")

    coordinator = _find_coordinator(hass, call.data["device_id"])
    if coordinator is None:
        raise ServiceValidationError(
            "Hittade inget Svenskalag-lag för den valda enheten."
        )
    if not coordinator.api.supports_admin:
        raise ServiceValidationError(
            "SMS kan bara skickas för ett lag inloggat med användarnamn och lösenord."
        )
    if coordinator.data is None or coordinator.data.team_id is None:
        raise ServiceValidationError(
            "Lagets id på sajten är inte känt ännu. Vänta på nästa uppdatering "
            "och försök igen."
        )

    recipient_type = SmsRecipientType(call.data["recipient_type"])
    try:
        await coordinator.api.async_send_sms(
            recipient_type,
            call.data["message"],
            team_id=coordinator.data.team_id,
            sender_no=call.data["sender_no"],
        )
    except SvenskalagError as err:
        raise HomeAssistantError(str(err)) from err

    # Never log the message text or any phone number, only who and how many.
    _LOGGER.info(
        "SMS sent to %s for team %s, requested by admin user %s",
        recipient_type,
        coordinator.team_slug,
        user_id,
    )


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the SMS service once, shared by every Svenskalag login."""
    if not hass.services.has_service(DOMAIN, SERVICE_SEND_SMS):
        hass.services.async_register(
            DOMAIN,
            SERVICE_SEND_SMS,
            lambda call: _async_handle_send_sms(hass, call),
            schema=SEND_SMS_SCHEMA,
        )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
