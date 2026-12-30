"""Home Assistant services for Svenskalag: send_sms and reply."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr

from .api import SvenskalagError
from .const import (
    DOMAIN,
    MAX_REPLY_COMMENT_LENGTH,
    MAX_SMS_LENGTH,
    SERVICE_REPLY,
    SERVICE_SEND_SMS,
    ReplyChoice,
    SmsRecipientType,
)
from .coordinator import SvenskalagCoordinator
from .web_activity import ReplyNotInvited, ReplyPersonNotFound

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

_LOGGER = logging.getLogger(__name__)

SEND_SMS_SCHEMA = vol.Schema(
    {
        vol.Required("device_id"): cv.string,
        vol.Required("recipient_type"): vol.In(list(SmsRecipientType)),
        vol.Required("message"): vol.All(
            cv.string, vol.Length(min=1, max=MAX_SMS_LENGTH)
        ),
        vol.Required("sender_no"): cv.string,
        vol.Optional("member_user_id"): vol.All(vol.Coerce(int), vol.Range(min=1)),
        vol.Required("confirm"): cv.boolean,
    }
)

REPLY_SCHEMA = vol.Schema(
    {
        vol.Required("device_id"): cv.string,
        vol.Required("activity_id"): vol.All(vol.Coerce(int), vol.Range(min=1)),
        vol.Required("response"): vol.In(list(ReplyChoice)),
        vol.Optional("person"): cv.string,
        vol.Optional("comment"): vol.All(
            cv.string, vol.Length(max=MAX_REPLY_COMMENT_LENGTH)
        ),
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
        # runtime_data is unset after a failed setup and stale after unload.
        if (
            entry is None
            or entry.domain != DOMAIN
            or entry.state is not ConfigEntryState.LOADED
        ):
            continue
        for coordinator in entry.runtime_data.values():
            if (DOMAIN, coordinator.stats_key) in device.identifiers:
                return coordinator
    return None


async def _async_authorize(
    hass: HomeAssistant, call: ServiceCall, prefix: str
) -> SvenskalagCoordinator:
    """Who may run a service, then which team it is for.

    A signed-in user must be a Home Assistant administrator. A call with no
    user (an automation that runs by itself) is allowed only when the login's
    "Allow services from automations" option is on. confirm must be true
    either way. prefix picks the translated messages (sms or reply).
    """
    coordinator: SvenskalagCoordinator | None = None
    user_id = call.context.user_id
    if user_id is None:
        coordinator = _find_coordinator(hass, call.data["device_id"])
        if coordinator is None or not getattr(coordinator, "allow_automations", False):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key=f"{prefix}_needs_user"
            )
    else:
        user = await hass.auth.async_get_user(user_id)
        if user is None or not user.is_admin:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key=f"{prefix}_needs_admin"
            )
    if not call.data["confirm"]:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key=f"{prefix}_needs_confirm"
        )
    if coordinator is None:
        coordinator = _find_coordinator(hass, call.data["device_id"])
    if coordinator is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="team_not_found"
        )
    return coordinator


async def _async_handle_send_sms(hass: HomeAssistant, call: ServiceCall) -> None:
    """Send an SMS for a team, on behalf of an administrator or an allowed automation.

    Service calls carry the identity of whoever triggered them. A signed-in
    user must be a Home Assistant administrator (a dashboard button, a script
    they run, or Developer Tools > Actions). An automation that runs by itself
    carries no user and is refused unless the login allows automations. See
    _async_authorize.
    """
    coordinator = await _async_authorize(hass, call, "sms")
    if not coordinator.api.supports_admin:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="sms_needs_web_login"
        )
    if coordinator.data is None or coordinator.data.team_id is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="team_id_unknown"
        )

    recipient_type = SmsRecipientType(call.data["recipient_type"])
    extra: dict[str, int] = {}
    if recipient_type is SmsRecipientType.MEMBER:
        member_user_id = call.data.get("member_user_id")
        if member_user_id is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="sms_member_required"
            )
        extra["member_user_id"] = member_user_id
    try:
        await coordinator.api.async_send_sms(
            recipient_type,
            call.data["message"],
            team_id=coordinator.data.team_id,
            sender_no=call.data["sender_no"],
            **extra,
        )
    except SvenskalagError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="sms_failed",
            translation_placeholders={"error": str(err)},
        ) from err

    # The balance just changed; read it now rather than wait up to a week.
    await coordinator.async_refresh_sms_balance()

    # Never log the message text or any phone number, only who and how many.
    _LOGGER.info(
        "SMS sent to %s for team %s, requested by %s",
        recipient_type,
        coordinator.team_slug,
        call.context.user_id or "an automation",
    )


async def _async_handle_reply(hass: HomeAssistant, call: ServiceCall) -> None:
    """Answer an invitation for a family member.

    Same guards as send_sms (see _async_authorize), because the answer is
    sent to the club under the account's name.
    """
    coordinator = await _async_authorize(hass, call, "reply")
    async_reply = getattr(coordinator.api, "async_reply", None)
    if async_reply is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="reply_needs_web_login"
        )
    activity_id = call.data["activity_id"]
    if coordinator.data is None or not any(
        activity["id"] == activity_id for activity in coordinator.data.activities
    ):
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="activity_not_found",
            translation_placeholders={"activity_id": str(activity_id)},
        )

    try:
        replies = await async_reply(
            activity_id,
            ReplyChoice(call.data["response"]),
            call.data.get("person"),
            call.data.get("comment"),
        )
    except ReplyPersonNotFound as err:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="reply_person_not_found",
            translation_placeholders={"names": ", ".join(err.names)},
        ) from err
    except ReplyNotInvited as err:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="reply_not_invited"
        ) from err
    except SvenskalagError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="reply_failed",
            translation_placeholders={"error": str(err)},
        ) from err

    coordinator.async_apply_member_replies(activity_id, replies)
    # Never log names or comments, only what and by whom.
    _LOGGER.info(
        "Reply %s saved for activity %s on team %s, requested by %s",
        call.data["response"],
        activity_id,
        coordinator.team_slug,
        call.context.user_id or "an automation",
    )


def _make_service_handler(
    hass: HomeAssistant,
    handler: Callable[[HomeAssistant, ServiceCall], Awaitable[None]],
) -> Callable[[ServiceCall], Awaitable[None]]:
    """Wrap a service coroutine in a real coroutine function so HA awaits it."""

    async def _service(call: ServiceCall) -> None:
        await handler(hass, call)

    return _service


def async_register_services(hass: HomeAssistant) -> None:
    """Register the services once, shared by every Svenskalag login."""
    if not hass.services.has_service(DOMAIN, SERVICE_SEND_SMS):
        hass.services.async_register(
            DOMAIN,
            SERVICE_SEND_SMS,
            _make_service_handler(hass, _async_handle_send_sms),
            schema=SEND_SMS_SCHEMA,
        )
    if not hass.services.has_service(DOMAIN, SERVICE_REPLY):
        hass.services.async_register(
            DOMAIN,
            SERVICE_REPLY,
            _make_service_handler(hass, _async_handle_reply),
            schema=REPLY_SCHEMA,
        )
