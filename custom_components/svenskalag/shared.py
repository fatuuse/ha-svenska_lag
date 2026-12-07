"""En API-klient delad mellan alla config entries.

Alla poster använder samma klient: ett token, en handshake och en kort
GET-cache. Bevakas både en hall och ett lag som spelar där hämtas samma
match eller tävling bara en gång. Klienten lagras i hass.data eftersom den
inte hör till en enskild config entry; den tas bort när sista posten
laddas ur. Sessionen stängs av Home Assistant vid avstängning.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.util.hass_dict import HassKey

from .api import IbisApiClient
from .auth import IbisAuth
from .const import DOMAIN


@dataclass
class SharedClient:
    """Klienten och vilka poster som använder den."""

    client: IbisApiClient
    entry_ids: set[str] = field(default_factory=set)


DATA_SHARED: HassKey[SharedClient] = HassKey(DOMAIN)


@callback
def async_get_shared_client(hass: HomeAssistant, entry_id: str) -> IbisApiClient:
    """Hämta (eller skapa) den delade klienten och registrera posten."""
    shared = hass.data.get(DATA_SHARED)
    if shared is None:
        session = async_create_clientsession(hass)
        shared = SharedClient(IbisApiClient(session, IbisAuth(session)))
        hass.data[DATA_SHARED] = shared
    shared.entry_ids.add(entry_id)
    return shared.client


@callback
def async_release_shared_client(hass: HomeAssistant, entry_id: str) -> None:
    """Avregistrera posten; ta bort klienten när ingen använder den."""
    shared = hass.data.get(DATA_SHARED)
    if shared is None:
        return
    shared.entry_ids.discard(entry_id)
    if not shared.entry_ids:
        hass.data.pop(DATA_SHARED)
