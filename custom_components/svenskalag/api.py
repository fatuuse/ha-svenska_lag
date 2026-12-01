"""Minimal async client for the Svenskalag API (person key / Connection auth)."""

from __future__ import annotations

from datetime import date
from typing import Any, Protocol, runtime_checkable

import aiohttp

from .const import API_BASE_URL, SmsRecipientType


class SvenskalagError(Exception):
    """Generic communication error."""


class SvenskalagAuthError(SvenskalagError):
    """The token was rejected."""


@runtime_checkable
class SvenskalagClient(Protocol):
    """Common interface shared by the person-key API client and the web client.

    Both SvenskalagApi and SvenskalagWebClient implement this. Both also
    always implement async_send_sms (the person-key client's just raises,
    since supports_admin is False for it), so callers can rely on the
    method existing and check supports_admin instead of using getattr.
    Membership periods are only available on the person-key client, so that
    one is still looked up with hasattr rather than being part of this
    Protocol.
    """

    supports_replies: bool
    supports_admin: bool

    async def async_get_my_activities(
        self, start: date, end: date
    ) -> dict[str, Any]: ...

    async def async_send_sms(
        self,
        recipient_type: SmsRecipientType,
        message: str,
        *,
        team_id: int,
        sender_no: str,
    ) -> None: ...


class SvenskalagApi:
    """Wraps the endpoints we need."""

    # Personal replies and invitations are only available with a person key.
    supports_replies = True
    # The person-key API has no admin pages, so it cannot send SMS.
    supports_admin = False

    def __init__(self, session: aiohttp.ClientSession, token: str) -> None:
        self._session = session
        self._token = token

    async def async_get_my_activities(self, start: date, end: date) -> dict[str, Any]:
        """Return person + activities between start and end (inclusive)."""
        return await self._get(
            "/me/activities",
            params={"from": start.isoformat(), "to": end.isoformat()},
        )

    async def async_get_membership_periods(self) -> dict[str, Any]:
        """Return membership periods. Requires a person key."""
        return await self._get("/settings/membership-periods")

    async def async_send_sms(
        self,
        recipient_type: SmsRecipientType,
        message: str,
        *,
        team_id: int,
        sender_no: str,
    ) -> None:
        """The person-key API has no admin pages, so it cannot send SMS."""
        raise SvenskalagError(
            "SMS kan bara skickas för ett lag inloggat med användarnamn och lösenord."
        )

    async def _get(
        self, path: str, params: dict[str, str] | None = None
    ) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._token}"}
        try:
            async with self._session.get(
                f"{API_BASE_URL}{path}",
                headers=headers,
                params=params,
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                if resp.status in (401, 403):
                    raise SvenskalagAuthError(
                        f"Personnyckeln avvisades (HTTP {resp.status})"
                    )
                resp.raise_for_status()
                return await resp.json()
        except SvenskalagError:
            raise
        except (aiohttp.ClientError, TimeoutError) as err:
            raise SvenskalagError(f"Anropet till {path} misslyckades: {err}") from err
