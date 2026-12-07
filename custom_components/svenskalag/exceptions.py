"""Undantag för Innebandy-integrationen. Inga aiohttp/homeassistant-importer."""

from __future__ import annotations


class IbisError(Exception):
    """Basklass för alla fel från integrationens API-lager."""


class IbisApiError(IbisError):
    """HTTP-fel från api.innebandy.se, med statuskod."""

    def __init__(self, status: int, body: str) -> None:
        super().__init__(f"HTTP {status}: {body[:200]}")
        self.status = status
        self.body = body[:200]


class IbisConnectionError(IbisError):
    """Nätverksfel eller timeout vid anrop mot API:et."""


class IbisAuthError(IbisError):
    """Det gick inte att hämta token (startkit) från API:et."""
