"""Tunn, typad API-klient för api.innebandy.se.

All parsing ligger i parsing.py och all beräkning i summaries.py –
den här klassen gör bara HTTP-anrop och returnerar parsade modeller.
Alla anrop mot /public/... signeras via auth.signed_headers() om
signing.py finns med; annars skickas bara Bearer-token.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Final
from urllib.parse import quote, urlsplit

import aiohttp

from .auth import IbisAuth
from .const import API_BASE, SEARCH_URL, SEASONS_URL, ObjectTypeId
from .exceptions import IbisApiError, IbisConnectionError
from .models import (
    EventTypeIds,
    Match,
    MatchDetail,
    PlayerStats,
    Standings,
    TeamInfo,
)
from .parsing import (
    parse_event_type_ids,
    parse_match_detail,
    parse_matches,
    parse_player_stats,
    parse_standings,
    parse_team_info,
)
from .summaries import filter_search_results, pick_current_season

_LOGGER = logging.getLogger(__name__)

SIGNATURE_REFRESH_ERROR: Final = "signature_refresh"
TRANSIENT_STATUSES: Final = (502, 503, 504)
TRANSIENT_RETRIES: Final = 3
TRANSIENT_BACKOFF: Final = 0.5
# GET-svar återanvänds så här länge (sekunder). Flera config entries som
# frågar efter samma sak samtidigt (t.ex. samma match eller tävling) gör då
# bara ett anrop. Kortare än det kortaste live-intervallet.
GET_CACHE_TTL: Final = 20
GET_CACHE_MAX: Final = 200
COMPETITIONS_TTL: Final = 6 * 3600  # sekunder; lagets tävlingar ändras sällan

__all__ = ["ApiStats", "IbisApiClient", "IbisApiError", "IbisConnectionError"]


@dataclass(slots=True)
class ApiStats:
    """Räknare för diagnostik. Innehåller aldrig token, body eller ID:n."""

    requests: int = 0
    retries: int = 0
    signature_refreshes: int = 0
    errors: int = 0
    last_status: int | None = None
    last_error: str | None = None
    last_duration_ms: int | None = None
    cache_hits: int = 0


def _describe(data: Any) -> str:
    """Kort beskrivning av ett svar för debugloggen (inga värden)."""
    if isinstance(data, list):
        return f"lista med {len(data)} poster"
    if isinstance(data, dict):
        return f"objekt med nycklar {sorted(data)[:10]}"
    return type(data).__name__


TEAM_FIELDS: Final = (
    "HomeTeam",
    "HomeTeamShortName",
    "AwayTeam",
    "AwayTeamShortName",
    "AgeCategoryName",
    "CategoryName",
    "CompetitionName",
)


def _log_team_fields(raw_matches: list[Any]) -> None:
    """Debug: visa lagfälten i första matchen (offentliga lag- och
    tävlingsnamn), så att det syns vilket fält som bär årskull/lag."""
    if _LOGGER.isEnabledFor(logging.DEBUG) and raw_matches:
        first = raw_matches[0] if isinstance(raw_matches[0], dict) else {}
        _LOGGER.debug(
            "Lagfält i första matchen: %s", {k: first.get(k) for k in TEAM_FIELDS}
        )


def _require_list(data: Any, what: str) -> list[Any]:
    """API:et ska svara med en lista. Annan form ger fel i stället för att
    tyst bli en tom lista (som annars kan ta bort alla matcher)."""
    _LOGGER.debug("%s: %s", what, _describe(data))
    if not isinstance(data, list):
        raise IbisApiError(200, f"unexpected response for {what}: {_describe(data)}")
    return data


def _encode_query(params: dict[str, str]) -> str:
    """URL-koda query med %20 för mellanslag (samma som webbklienten)."""
    return "&".join(
        f"{quote(key, safe='$')}={quote(value, safe='$')}"
        for key, value in params.items()
    )


class IbisApiClient:
    """HTTP-klient. Entity-klasser får aldrig anropa denna direkt –
    endast coordinatorn och config_flow (vid validering/sökning)."""

    def __init__(self, session: aiohttp.ClientSession, auth: IbisAuth) -> None:
        self._session = session
        self._auth = auth
        self.stats = ApiStats()
        self._cache: dict[str, tuple[float, Any]] = {}
        self._inflight: dict[str, asyncio.Future[Any]] = {}
        self._teams: dict[tuple[int, int], tuple[float, TeamInfo]] = {}
        self._event_type_ids: EventTypeIds | None = None

    @property
    def auth(self) -> IbisAuth:
        """Auth-objektet (för diagnostik)."""
        return self._auth

    async def _request(
        self,
        method: str,
        url: str,
        *,
        body: dict[str, Any] | None = None,
    ) -> Any:
        """Signerat anrop. Nätverksfel och timeouts blir IbisConnectionError."""
        try:
            return await self._request_once(method, url, body=body)
        except (aiohttp.ClientError, TimeoutError) as err:
            self.stats.errors += 1
            self.stats.last_error = type(err).__name__
            _LOGGER.debug("%s %s: nätverksfel %s", method, url, type(err).__name__)
            raise IbisConnectionError(str(err)) from err

    async def _request_once(
        self,
        method: str,
        url: str,
        *,
        body: dict[str, Any] | None = None,
    ) -> Any:
        """Följer upp signature_refresh (401) en gång och
        försöker igen med backoff vid tillfälliga fel (502/503/504)."""
        body_str = "" if body is None else json.dumps(body)
        split = urlsplit(url)
        path = split.path + ("?" + split.query if split.query else "")

        await self._auth.ensure_token()
        attempt = 0
        while True:
            headers = self._auth.signed_headers(method, path, body_str)
            if body_str:
                headers["Content-Type"] = "application/json"
            started = time.monotonic()
            self.stats.requests += 1
            async with self._session.request(
                method, url, headers=headers, data=body_str.encode("utf-8") or None
            ) as resp:
                duration_ms = int((time.monotonic() - started) * 1000)
                self.stats.last_status = resp.status
                self.stats.last_duration_ms = duration_ms
                _LOGGER.debug(
                    "%s %s -> HTTP %d (%d ms, signerad=%s)",
                    method,
                    path,
                    resp.status,
                    duration_ms,
                    "X-Signature" in headers,
                )
                if resp.status == 404:
                    return None
                if resp.status == 401 and attempt == 0:
                    text = await resp.text()
                    if SIGNATURE_REFRESH_ERROR in text:
                        self.stats.signature_refreshes += 1
                        _LOGGER.debug("signature_refresh – förnyar token")
                        await self._auth.refresh()
                        attempt += 1
                        continue
                if resp.status in TRANSIENT_STATUSES and attempt < TRANSIENT_RETRIES:
                    delay = TRANSIENT_BACKOFF * (2**attempt)
                    attempt += 1
                    self.stats.retries += 1
                    _LOGGER.debug(
                        "HTTP %d för %s – försök %d om %.1fs",
                        resp.status,
                        path,
                        attempt + 1,
                        delay,
                    )
                    await asyncio.sleep(delay)
                    continue
                if not resp.ok:
                    text = await resp.text()
                    self.stats.errors += 1
                    self.stats.last_error = f"HTTP {resp.status}"
                    _LOGGER.debug("HTTP %d för %s: %s", resp.status, path, text[:200])
                    raise IbisApiError(resp.status, text)
                return await resp.json()

    def _url_with_query(self, url: str, params: dict[str, str] | None = None) -> str:
        if not params:
            return url
        encoded = _encode_query(params)
        separator = "&" if urlsplit(url).query else "?"
        return f"{url}{separator}{encoded}"

    async def _get(self, url: str, *, params: dict[str, str] | None = None) -> Any:
        """GET med kort cache och delning av pågående anrop.

        Ett svar som är yngre än GET_CACHE_TTL återanvänds, och om samma
        URL redan hämtas väntar anroparen på det anropet i stället för att
        göra ett nytt. Fel cachas inte.
        """
        full = self._url_with_query(url, params)
        cached = self._cache.get(full)
        if cached and time.monotonic() - cached[0] < GET_CACHE_TTL:
            self.stats.cache_hits += 1
            return cached[1]
        pending = self._inflight.get(full)
        if pending is not None:
            self.stats.cache_hits += 1
            return await asyncio.shield(pending)
        task = asyncio.ensure_future(self._request("GET", full))
        self._inflight[full] = task
        try:
            data = await asyncio.shield(task)
        finally:
            self._inflight.pop(full, None)
        self._store(full, data)
        return data

    def _store(self, url: str, data: Any) -> None:
        now = time.monotonic()
        self._cache[url] = (now, data)
        if len(self._cache) > GET_CACHE_MAX:
            self._cache = {
                k: v for k, v in self._cache.items() if now - v[0] < GET_CACHE_TTL
            }

    async def get_current_season(self) -> int | None:
        """Aktuellt säsongs-ID, eller None om det inte kan avgöras."""
        season = pick_current_season(await self._get(SEASONS_URL))
        _LOGGER.debug("Aktuell säsong enligt API: %s", season)
        return season

    async def get_event_type_ids(self) -> EventTypeIds:
        """Mål- och utvisningstyper från /matcheventtypes (cachas)."""
        if self._event_type_ids is None:
            raw = await self._get(f"{API_BASE}/public/matcheventtypes")
            self._event_type_ids = parse_event_type_ids(raw)
            _LOGGER.debug(
                "Händelsetyper: %d mål, %d utvisning",
                len(self._event_type_ids.goal),
                len(self._event_type_ids.penalty),
            )
        return self._event_type_ids

    async def get_match_detail(self, match_id: int) -> MatchDetail:
        """Mål, utvisningar och skott för en match (matches/{id})."""
        try:
            type_ids = await self.get_event_type_ids()
        except IbisApiError:
            type_ids = EventTypeIds()
        data = await self._get(f"{API_BASE}/public/matches/{match_id}")
        return parse_match_detail(data, type_ids)

    async def get_standings(self, competition_id: int, name: str) -> Standings:
        data = await self._get(
            f"{API_BASE}/public/competitions/{competition_id}/standings"
        )
        table = parse_standings(data, competition_id, name)
        rows = data.get("StandingsRows") if isinstance(data, dict) else None
        first = rows[0] if isinstance(rows, list) and rows else None
        _LOGGER.debug(
            "competition %s standings: %s, StandingsRows: %s, nycklar i första"
            " raden: %s, %d rader tolkade",
            competition_id,
            _describe(data),
            _describe(rows),
            sorted(first)[:20] if isinstance(first, dict) else None,
            len(table.rows),
        )
        return table

    async def get_player_stats(
        self, competition_ids: list[int], player_ids: set[int]
    ) -> dict[int, PlayerStats]:
        """Statistik för valda spelare, summerad över tävlingarna."""
        raws = await asyncio.gather(
            *(
                self._get(f"{API_BASE}/public/competitions/{cid}/playerstatistics")
                for cid in competition_ids
            )
        )
        for cid, raw in zip(competition_ids, raws, strict=True):
            _LOGGER.debug("competition %s playerstatistics: %s", cid, _describe(raw))
        return parse_player_stats(list(raws), player_ids)

    async def get_live_matches(
        self,
        competition_ids: set[int],
        team_id: int | None = None,
        venue_id: int | None = None,
    ) -> list[Match]:
        """competitions/{id}/livematches – listar en match från 30 min före
        start till 40 min efter slut. Filtreras på lag eller hall."""
        results = await asyncio.gather(
            *(
                self._get(f"{API_BASE}/public/competitions/{cid}/livematches")
                for cid in competition_ids
            )
        )
        raw = [
            m
            for data in results
            for m in data or []
            if (
                team_id is None or team_id in (m.get("HomeTeamID"), m.get("AwayTeamID"))
            )
            and (venue_id is None or m.get("VenueID") == venue_id)
        ]
        return parse_matches(raw)

    async def search_venues(self, name: str) -> list[dict[str, Any]]:
        return await self._search(name, ObjectTypeId.VENUE)

    async def search_teams(self, name: str) -> list[dict[str, Any]]:
        return await self._search(name, ObjectTypeId.TEAM)

    async def _search(
        self, name: str, object_type: ObjectTypeId
    ) -> list[dict[str, Any]]:
        """POST /public/search med {"Query": ..., "IncludeExtendedInformation": true}.

        GET mot search ger 405 (Method Not Allowed) – endpointet tar emot
        söktermen i JSON-body och $filter i querysträngen.
        """
        url = self._url_with_query(
            SEARCH_URL, {"$filter": f"ObjectTypeID eq {object_type.value}"}
        )
        data = await self._request(
            "POST", url, body={"Query": name, "IncludeExtendedInformation": True}
        )
        if not isinstance(data, list):
            return []
        results = [r for r in data if isinstance(r, dict)]
        filtered = filter_search_results(results, name)
        _LOGGER.debug(
            "Sökning: %d träffar från API, %d efter filter", len(results), len(filtered)
        )
        return filtered

    async def validate_venue(self, venue_id: int) -> str | None:
        data = await self._get(f"{API_BASE}/public/venues/{venue_id}")
        return data.get("Name") if data else None

    async def validate_team(self, season_id: int, team_id: int) -> str | None:
        data = await self._get(f"{API_BASE}/public/seasons/{season_id}/teams/{team_id}")
        return data.get("Name") if data else None

    async def get_venue_matches(self, season_id: int, venue_id: int) -> list[Match]:
        url = f"{API_BASE}/public/seasons/{season_id}/venues/{venue_id}/matches"
        data = await self._get(url)
        if data is None:
            raise IbisApiError(404, "venue not found")
        raw = _require_list(data, "venue matches")
        _log_team_fields(raw)
        return parse_matches(raw)

    async def team_info(
        self, season_id: int, team_id: int, *, refresh: bool = False
    ) -> TeamInfo:
        """Lagobjektet (tävlingar, trupp, ledare), cachat i COMPETITIONS_TTL.

        refresh=True hämtar på nytt (t.ex. efter slutsignal, när spelarnas
        mål och poäng har ändrats).
        """
        key = (season_id, team_id)
        cached = self._teams.get(key)
        if not refresh and cached and time.monotonic() - cached[0] < COMPETITIONS_TTL:
            return cached[1]
        team = await self._get(f"{API_BASE}/public/seasons/{season_id}/teams/{team_id}")
        if team is None:
            raise IbisApiError(404, "team not found")
        info = parse_team_info(team)
        self._teams[key] = (time.monotonic(), info)
        _LOGGER.debug(
            "Lag har %d tävlingar, %d spelare, %d ledare (cachas %ds)",
            len(info.competitions),
            len(info.players),
            len(info.leaders),
            COMPETITIONS_TTL,
        )
        return info

    async def team_competitions(self, season_id: int, team_id: int) -> dict[int, str]:
        """Lagets tävlingar (ID → namn)."""
        return (await self.team_info(season_id, team_id)).competitions

    async def get_team_matches(self, season_id: int, team_id: int) -> list[Match]:
        """Lagets matcher, via lagets tävlingar.

        Endpointet /public/seasons/{s}/teams/{t}/matches finns inte (404).
        Lagobjektet innehåller "Competitions" – hämta competitions/{id}/matches
        parallellt och behåll matcher där laget är hemma- eller bortalag.
        Saknat lag ger IbisApiError(404), inte en tom lista.
        """
        ids = list(await self.team_competitions(season_id, team_id))
        results = await asyncio.gather(
            *(self._get(f"{API_BASE}/public/competitions/{cid}/matches") for cid in ids)
        )
        seen: set[int] = set()
        unique: list[dict[str, Any]] = []
        for cid, data in zip(ids, results, strict=True):
            _LOGGER.debug("competition %s matches: %s", cid, _describe(data))
            for raw in data or []:
                mid = raw.get("MatchID")
                if mid is None or mid in seen:
                    continue
                if team_id in (raw.get("HomeTeamID"), raw.get("AwayTeamID")):
                    seen.add(mid)
                    unique.append(raw)
        _log_team_fields(unique)
        return parse_matches(unique)
