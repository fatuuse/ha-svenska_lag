"""Home Assistant services for Svenskalag (currently just send_sms)."""

from __future__ import annotations

import logging

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr

from .api import SvenskalagError
from .const import DOMAIN, MAX_SMS_LENGTH, SERVICE_SEND_SMS, SmsRecipientType
from .coordinator import SvenskalagCoordinator

_LOGGER = logging.getLogger(__name__)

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

    # The balance just changed; read it now rather than wait up to a week.
    await coordinator.async_refresh_sms_balance()

    # Never log the message text or any phone number, only who and how many.
    _LOGGER.info(
        "SMS sent to %s for team %s, requested by admin user %s",
        recipient_type,
        coordinator.team_slug,
        user_id,
    )


def async_register_services(hass: HomeAssistant) -> None:
    """Register the SMS service once, shared by every Svenskalag login."""
    if hass.services.has_service(DOMAIN, SERVICE_SEND_SMS):
        return
    hass.services.async_register(
        DOMAIN,
        SERVICE_SEND_SMS,
        lambda call: _async_handle_send_sms(hass, call),
        schema=SEND_SMS_SCHEMA,
    )
