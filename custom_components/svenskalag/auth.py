"""Autentisering mot api.innebandy.se."""

from __future__ import annotations

import asyncio
import importlib
import logging
from datetime import UTC, datetime, timedelta
from types import ModuleType

import aiohttp

from .const import HANDSHAKE_URL, STARTKIT_URL, TOKEN_EXPIRY_BUFFER
from .exceptions import IbisAuthError, IbisConnectionError

try:
    _signing: ModuleType | None = importlib.import_module(f"{__package__}.signing")
except ImportError:  # signing.py får utelämnas när koden delas
    _signing = None

_LOGGER = logging.getLogger(__name__)


class IbisAuth:
    """Hanterar startkit + handshake, token-förnyelse och signering."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self._session = session
        self._token: str | None = None
        self._expires_at: datetime | None = None
        self._session_secret: str | None = None
        self._clock_offset_ms: int = 0
        # Klienten delas mellan config entries: bara en förnyelse åt gången.
        self._lock = asyncio.Lock()

    @property
    def token_expires_at(self) -> datetime | None:
        """Tokenets utgångstid (för diagnostik, aldrig själva tokenet)."""
        return self._expires_at

    @property
    def has_session_secret(self) -> bool:
        """True om handshake gav en signeringshemlighet."""
        return self._session_secret is not None

    @property
    def signing_available(self) -> bool:
        """True om signing.py finns med i koden."""
        return _signing is not None

    def _token_valid(self) -> bool:
        return bool(
            self._token
            and self._expires_at
            and datetime.now(UTC)
            < self._expires_at - timedelta(seconds=TOKEN_EXPIRY_BUFFER)
        )

    async def ensure_token(self) -> str:
        """Returnera ett giltigt token; hämta nytt vid behov.

        Låset gör att samtidiga anropare väntar på samma förnyelse i stället
        för att hämta var sitt token.
        """
        if not self._token_valid():
            async with self._lock:
                if not self._token_valid():
                    await self._refresh()
        if self._token is None:
            raise IbisAuthError("inget token efter startkit")
        return self._token

    async def refresh(self) -> None:
        """Tvinga fram nytt token + handshake (t.ex. vid signature_refresh)."""
        async with self._lock:
            await self._refresh()

    async def _refresh(self) -> None:
        try:
            async with self._session.get(STARTKIT_URL) as resp:
                if not resp.ok:
                    body = await resp.text()
                    _LOGGER.debug("startkit HTTP %d: %s", resp.status, body[:200])
                    raise IbisAuthError(f"startkit HTTP {resp.status}")
                data = await resp.json()
            self._token = data["accessToken"]
        except (aiohttp.ClientError, TimeoutError) as err:
            raise IbisConnectionError(str(err)) from err
        except (KeyError, TypeError) as err:
            raise IbisAuthError("startkit saknar accessToken") from err

        self._expires_at = datetime.now(UTC) + timedelta(minutes=28)
        _LOGGER.debug(
            "Nytt token hämtat (giltigt till %s)", self._expires_at.isoformat()
        )
        await self._handshake()

    async def _handshake(self) -> None:
        """POST /auth/handshake – ger ss (signeringshemlighet), st (servertid) och vf.

        Session-cookien från svaret behövs på alla signerade anrop; aiohttp-
        sessionens cookiejar sköter det automatiskt. Utan signing.py spars
        ingen hemlighet och anropen går osignerade (API:et avvisar dem).
        """
        if self._token is None:
            return
        headers = {"Authorization": f"Bearer {self._token}"}
        try:
            async with self._session.post(
                HANDSHAKE_URL, headers=headers, data=b""
            ) as resp:
                if not resp.ok:
                    body = await resp.text()
                    _LOGGER.debug("handshake HTTP %d: %s", resp.status, body[:200])
                    return
                data = await resp.json()
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.debug("handshake misslyckades (ignoreras): %s", err)
            return

        if _signing is not None:
            self._session_secret, self._clock_offset_ms, verified = (
                _signing.extract_session(data)
            )
            _LOGGER.debug("handshake OK (verifierad=%s)", verified)
        else:
            _LOGGER.debug("handshake OK (signering avstängd – signing.py saknas)")

    def get_headers(self) -> dict[str, str]:
        if not self._token:
            return {}
        return {"Authorization": f"Bearer {self._token}"}

    def signed_headers(self, method: str, path: str, body: str = "") -> dict[str, str]:
        """Bearer-header + X-Signature/X-Timestamp/X-Nonce för ett anrop.

        method  HTTP-verb versalt
        path    hela pathname+query, t.ex. "/v2/api/public/venues/222222"
        body    exakt request-body som text, "" för GET
        """
        headers = self.get_headers()
        if _signing is None or not self._session_secret:
            return headers
        headers.update(
            _signing.build_signed_headers(
                method, path, body, self._session_secret, self._clock_offset_ms
            )
        )
        return headers
