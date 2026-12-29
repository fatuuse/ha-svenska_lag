"""Minimal async client for the Svenskalag API (person key / Connection auth)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any, Final, Protocol, TypeVar, runtime_checkable

import aiohttp

from .const import API_BASE_URL, SmsRecipientType

_LOGGER = logging.getLogger(__name__)


class SvenskalagError(Exception):
    """Generic communication error."""


class SvenskalagAuthError(SvenskalagError):
    """The token was rejected."""


class SvenskalagTransientError(SvenskalagError):
    """A network error, timeout or 5xx answer: worth one more try."""


class SiteChangedError(SvenskalagError):
    """The pages no longer look as expected; the site has probably changed."""


# One retry for a GET that failed on the way (network, timeout, 5xx).
RETRY_DELAY: Final = 2.0

_T = TypeVar("_T")


async def async_get_with_retry(get: Callable[[], Awaitable[_T]], what: str) -> _T:
    """Run a GET; on a transient error wait RETRY_DELAY seconds and try once more.

    The coordinator retries a failed update later anyway; this only smooths
    over a single dropped request without failing the whole update.
    """
    try:
        return await get()
    except SvenskalagTransientError as err:
        _LOGGER.debug("Retrying %s after: %s", what, err)
        await asyncio.sleep(RETRY_DELAY)
        return await get()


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
        return await async_get_with_retry(lambda: self._get_once(path, params), path)

    async def _get_once(
        self, path: str, params: dict[str, str] | None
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
                if resp.status >= 500:
                    raise SvenskalagTransientError(f"HTTP {resp.status} från {path}")
                resp.raise_for_status()
                payload = await resp.json()
        except SvenskalagError:
            raise
        except aiohttp.ClientResponseError as err:
            raise SvenskalagError(f"Anropet till {path} misslyckades: {err}") from err
        except (aiohttp.ClientError, TimeoutError) as err:
            raise SvenskalagTransientError(
                f"Anropet till {path} misslyckades: {err}"
            ) from err
        except ValueError as err:
            # Broken JSON: not a network error, and not worth a retry.
            raise SvenskalagError(f"Svaret från {path} var inte JSON") from err
        if not isinstance(payload, dict):
            raise SvenskalagError(f"Oväntat svar från {path}")
        return payload
