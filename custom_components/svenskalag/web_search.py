"""Public club search on www.svenskalag.se (SvelteKit data endpoint).

Split out of web_client.py. Needs no login; used by the config flow and the
live check.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Final
from urllib.parse import urlencode

import aiohttp

from .api import SvenskalagError

_LOGGER = logging.getLogger(__name__)


CLUB_SEARCH_URL: Final = "https://www.svenskalag.se/sok/__data.json"


_CLUB_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def _decode_sveltekit(data: list[Any]) -> Any:
    """Rebuild a SvelteKit __data.json node ("devalue" format).

    The node is one flat list; numbers inside objects and lists point at other
    entries in it, starting from entry 0. Negative numbers stand for
    undefined and similar constants, and come back as None. Typed values
    (dates, maps) are not used by the search and come back as None too.
    """
    cache: dict[int, Any] = {}

    def hydrate(index: int, depth: int = 0) -> Any:
        if index < 0 or index >= len(data) or depth > 50:
            return None
        if index in cache:
            return cache[index]
        value = data[index]
        result: Any
        if isinstance(value, dict):
            result = {
                key: hydrate(ref, depth + 1) if isinstance(ref, int) else None
                for key, ref in value.items()
            }
        elif isinstance(value, list):
            if value and isinstance(value[0], str):
                result = None
            else:
                result = [
                    hydrate(ref, depth + 1) if isinstance(ref, int) else None
                    for ref in value
                ]
        else:
            result = value
        cache[index] = result
        return result

    return hydrate(0) if data else None


def _parse_club_search(payload: Any) -> list[dict[str, Any]]:
    """Clubs from the search's __data.json: [{"slug", "name", "sport", "commune"}]."""
    if not isinstance(payload, dict):
        return []
    for node in payload.get("nodes") or []:
        if not isinstance(node, dict) or node.get("type") != "data":
            continue
        data = node.get("data")
        root = _decode_sveltekit(data) if isinstance(data, list) else None
        if not isinstance(root, dict) or not isinstance(root.get("results"), list):
            continue
        clubs: list[dict[str, Any]] = []
        for hit in root["results"]:
            if not isinstance(hit, dict):
                continue
            slug = str(hit.get("userName") or "").strip().lower()
            if not _CLUB_SLUG_RE.match(slug):
                continue
            clubs.append(
                {
                    "slug": slug,
                    "name": str(hit.get("clubName") or slug),
                    "sport": hit.get("sportName") or None,
                    "commune": hit.get("communeName") or None,
                }
            )
        return clubs
    return []


async def async_search_clubs(
    session: aiohttp.ClientSession, query: str
) -> list[dict[str, Any]]:
    """Search Svenskalag's public club list, as www.svenskalag.se/sok does.

    No login. Raises SvenskalagError if the search can't be read.
    """
    params = urlencode({"q": query, "page": 1, "communeId": "", "sportId": ""})
    timeout = aiohttp.ClientTimeout(total=30)
    try:
        async with session.get(f"{CLUB_SEARCH_URL}?{params}", timeout=timeout) as resp:
            if resp.status >= 400:
                raise SvenskalagError(f"HTTP {resp.status} från föreningssökningen")
            text = await resp.text()
    except (aiohttp.ClientError, TimeoutError) as err:
        raise SvenskalagError(f"Föreningssökningen misslyckades: {err}") from err
    try:
        payload = json.loads(text)
    except ValueError as err:
        raise SvenskalagError("Föreningssökningen svarade inte med JSON") from err
    clubs = _parse_club_search(payload)
    _LOGGER.debug("Club search: %d hits", len(clubs))
    return clubs
