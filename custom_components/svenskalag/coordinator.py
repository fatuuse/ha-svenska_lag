"""DataUpdateCoordinator – enda plats där API-anrop och beräkning sker."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, TypeVar

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import IbisApiClient
from .const import (
    CURRENT_SEASON_ID,
    DOMAIN,
    EVENT_MATCH_CHANGED,
    EVENT_MATCH_EVENT,
    POLL_INTERVAL_IDLE,
    POLL_INTERVAL_NEAR,
    POLL_PROFILES,
    SEASON_AUTO,
    SLOW_REFRESH_INTERVAL,
    ObjectType,
)
from .exceptions import IbisApiError, IbisAuthError, IbisConnectionError, IbisError
from .models import (
    IbisData,
    IbisEvent,
    Match,
    MatchChange,
    MatchDetail,
    PlayerStats,
    Standings,
    TeamInfo,
)
from .summaries import (
    active_competition_ids,
    build_ibis_data,
    detail_due,
    goal_events,
    is_active,
    merge_by_id,
    newly_finished,
    next_update_seconds,
    penalty_events,
    schedule_changes,
    status_events,
)

if TYPE_CHECKING:
    from .runtime import InnebandyConfigEntry

_LOGGER = logging.getLogger(__name__)

_T = TypeVar("_T")


class IbisCoordinator(DataUpdateCoordinator[IbisData]):
    """Hämtar all data och förbereder det entities behöver.

    Entity-klasser får aldrig anropa IbisApiClient själva – all I/O och
    all filtrering/sortering sker här (eller i summaries.py).

    Tre nivåer:
    - matcher: var 15:e minut, var 30:e sekund kring och under match
      (lag: bara livematches för de aktiva tävlingarna),
    - matchdetaljer (mål, utvisningar, skott): för pågående matcher,
    - tabell och spelarstatistik (lag): var 6:e timme och efter slutsignal.
    """

    config_entry: InnebandyConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: InnebandyConfigEntry,
        client: IbisApiClient,
        object_type: ObjectType,
        object_id: int,
        object_name: str,
        season_id: int = SEASON_AUTO,
        players: frozenset[int] = frozenset(),
        live_interval: int | None = None,
        events_enabled: bool | None = None,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=POLL_INTERVAL_IDLE),
        )
        self.client = client
        self.object_type = object_type
        self._object_id = object_id
        self.team_id = object_id if object_type is ObjectType.TEAM else None
        self.object_name = object_name
        self._season_option = season_id
        self.season_id = season_id or CURRENT_SEASON_ID
        self.player_ids = players
        self.profile = POLL_PROFILES[object_type]
        self.live_interval = live_interval or self.profile.live_interval
        self.events_enabled = (
            self.profile.events if events_enabled is None else events_enabled
        )
        self._polls_since_detail: dict[int, int] = {}
        self._not_found_issue_id = f"object_not_found_{entry.entry_id}"

        self._last_full_fetch = 0.0
        self._slow_fetched_at: float | None = None
        self._standings: dict[int, Standings] = {}
        self._player_stats: dict[int, PlayerStats] = {}
        self._team_info: TeamInfo | None = None
        self._details: dict[int, MatchDetail] = {}
        # Händelse-ID:n som redan skickats. Vid första uppdateringen efter
        # start markeras befintliga händelser som sedda utan att skickas, så
        # att en omstart mitt i en match inte ger en flod av notiser.
        self._seen_event_ids: set[int] = set()
        # Händelser från senaste uppdateringen, för händelseentiteten.
        self.new_events: tuple[IbisEvent, ...] = ()
        self.new_changes: tuple[MatchChange, ...] = ()

    async def _async_setup(self) -> None:
        """Körs en gång före första uppdateringen."""
        if self._season_option == SEASON_AUTO:
            try:
                season = await self.client.get_current_season()
            except IbisError as err:
                _LOGGER.debug("Säsong kunde inte hämtas: %s", type(err).__name__)
                season = None
            self.season_id = season or CURRENT_SEASON_ID
            _LOGGER.debug("Använder säsong %d", self.season_id)
        if self.client.auth.signing_available:
            ir.async_delete_issue(self.hass, DOMAIN, "signing_missing")
            return
        _LOGGER.warning("signing.py saknas – API:et avvisar osignerade anrop")
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            "signing_missing",
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key="signing_missing",
        )

    # ------------------------------------------------------------ update

    async def _async_update_data(self) -> IbisData:
        requests_before = self.client.stats.requests
        previous = self.data.matches if self.data else ()
        now = dt_util.utcnow()
        try:
            matches = await self._fetch_matches(previous, now)
        except IbisApiError as err:
            if err.status == 404:
                self._create_not_found_issue()
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="api_error",
                translation_placeholders={"status": str(err.status)},
            ) from err
        except IbisConnectionError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="connection_error"
            ) from err
        except IbisAuthError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="auth_error"
            ) from err

        ir.async_delete_issue(self.hass, DOMAIN, self._not_found_issue_id)

        await self._update_details(previous, matches)
        if self._slow_due(previous, matches):
            await self._update_slow_data(refresh_team=newly_finished(previous, matches))

        data = build_ibis_data(
            matches,
            now,
            team_id=self.team_id,
            team_name=self.object_name if self.team_id is not None else None,
            details=self._details,
            standings=self._standings,
            players=self._player_stats,
            team_info=self._team_info,
        )
        self._fire_events(previous, matches)

        active = any(is_active(m, now) for m in matches)
        interval = next_update_seconds(
            matches, now, self.live_interval, self.profile.near, self.profile.far
        )
        self.update_interval = timedelta(seconds=interval)
        _LOGGER.debug(
            "%s: %d matcher, %d kommande, live=%s, aktiv=%s, %d anrop, nästa om %ds",
            self.object_type,
            len(data.matches),
            data.upcoming_count,
            data.live_match is not None,
            active,
            self.client.stats.requests - requests_before,
            interval,
        )
        return data

    async def _fetch_matches(
        self, previous: tuple[Match, ...], now: datetime
    ) -> list[Match]:
        """Full hämtning, eller kring/under match bara livematches för de
        aktiva tävlingarna (filtrerat på lag eller hall).

        Full hämtning görs ändå om en aktiv match saknar tävlings-ID, om en
        pågående match försvunnit ur livematches eller om förra fulla
        hämtningen är äldre än 15 minuter.
        """
        stale = time.monotonic() - self._last_full_fetch > self.profile.full_fetch
        active = [m for m in previous if is_active(m, now)]
        active_ids = active_competition_ids(previous, now)
        if active and not stale and all(m.competition_id for m in active):
            fresh = await self.client.get_live_matches(
                active_ids,
                team_id=self.team_id,
                venue_id=self._object_id if self.team_id is None else None,
            )
            fresh_ids = {m.match_id for m in fresh}
            if all(m.match_id in fresh_ids for m in previous if m.is_live):
                _LOGGER.debug("Snabbpolling: %d tävling(ar)", len(active_ids))
                return merge_by_id(previous, fresh)

        if self.object_type is ObjectType.VENUE:
            matches = await self.client.get_venue_matches(
                self.season_id, self._object_id
            )
        else:
            matches = await self.client.get_team_matches(
                self.season_id, self._object_id
            )
        self._last_full_fetch = time.monotonic()
        return matches

    async def _update_details(
        self, previous: tuple[Match, ...], matches: list[Match]
    ) -> None:
        """Matchdetaljer för pågående matcher, bara när något kan ha hänt.

        Hämtas om detaljer saknas, om ställning eller status ändrats, och
        annars var DETAIL_EVERY:e pollning. Avstängt om händelser är av.
        Fel behåller gamla detaljer.
        """
        live = [m for m in matches if m.is_live] if self.events_enabled else []
        live_ids = {m.match_id for m in live}
        self._details = {k: v for k, v in self._details.items() if k in live_ids}
        self._polls_since_detail = {
            k: v for k, v in self._polls_since_detail.items() if k in live_ids
        }
        before = {m.match_id: m for m in previous}
        due = [
            m
            for m in live
            if detail_due(
                m,
                before.get(m.match_id),
                m.match_id in self._details,
                self._polls_since_detail.get(m.match_id, 0),
            )
        ]
        due_ids = {m.match_id for m in due}
        for m in live:
            if m.match_id not in due_ids:
                self._polls_since_detail[m.match_id] = (
                    self._polls_since_detail.get(m.match_id, 0) + 1
                )
        results = await asyncio.gather(
            *(self.client.get_match_detail(m.match_id) for m in due),
            return_exceptions=True,
        )
        for match, result in zip(due, results, strict=True):
            if isinstance(result, BaseException):
                _LOGGER.debug("Matchdetaljer saknas: %s", type(result).__name__)
            else:
                self._details[match.match_id] = result
                self._polls_since_detail[match.match_id] = 0

    def _slow_due(self, previous: tuple[Match, ...], matches: list[Match]) -> bool:
        if self.team_id is None:
            return False
        if self._slow_fetched_at is None:
            return True
        elapsed = time.monotonic() - self._slow_fetched_at
        if elapsed > SLOW_REFRESH_INTERVAL:
            return True
        if not self._standings and elapsed > POLL_INTERVAL_NEAR:
            return True  # förra hämtningen gav inga tabeller: försök igen
        return newly_finished(previous, matches)

    async def _update_slow_data(self, refresh_team: bool = False) -> None:
        """Trupp, tabell och spelarstatistik. Fel behåller gammal data."""
        team_id = self.team_id
        if team_id is None:
            return
        info = await self._safe(
            self.client.team_info(self.season_id, team_id, refresh=refresh_team)
        )
        if info is None:
            return
        self._team_info = info
        competitions = info.competitions
        tables = await asyncio.gather(
            *(
                self.client.get_standings(cid, name)
                for cid, name in competitions.items()
            ),
            return_exceptions=True,
        )
        for table in tables:
            if isinstance(table, BaseException):
                _LOGGER.debug("Tabell saknas: %s", type(table).__name__)
            elif table.rows:
                self._standings[table.competition_id] = table
        if self.player_ids:
            stats = await self._safe(
                self.client.get_player_stats(list(competitions), set(self.player_ids))
            )
            if stats is not None:
                self._player_stats = stats
        self._slow_fetched_at = time.monotonic()
        _LOGGER.debug(
            "Långsam data: %d tabeller, %d av %d spelare",
            len(self._standings),
            len(self._player_stats),
            len(self.player_ids),
        )

    async def _safe(self, call: Awaitable[_T]) -> _T | None:
        try:
            return await call
        except IbisError as err:
            _LOGGER.debug("Hämtning misslyckades: %s", type(err).__name__)
            return None

    async def async_refresh_now(self, include_standings: bool = False) -> None:
        """Uppdatera direkt (tjänsten innebandy.refresh).

        include_standings tvingar även fram tabell och spelarstatistik.
        """
        if include_standings:
            self._slow_fetched_at = None
        await self.async_refresh()

    # ------------------------------------------------------------ events

    @callback
    def _fire_events(self, previous: tuple[Match, ...], matches: list[Match]) -> None:
        """Skicka nya händelser på eventbussen (inte vid första uppdateringen).

        Varje event får postens ID och namn, så att en automation kan lyssna
        på alla lag och hallar och ändå se vilken det gäller. Händelserna
        sparas också i new_events/new_changes för händelseentiteten.
        """
        self.new_events = ()
        self.new_changes = ()
        first_update = self.data is None
        by_id = {m.match_id: m for m in matches}
        events: list[IbisEvent] = []
        for match_id, detail in self._details.items():
            match = by_id[match_id]
            new_goals = [
                g for g in detail.goals if g.event_id not in self._seen_event_ids
            ]
            new_penalties = [
                p for p in detail.penalties if p.event_id not in self._seen_event_ids
            ]
            self._seen_event_ids.update(g.event_id for g in new_goals)
            self._seen_event_ids.update(p.event_id for p in new_penalties)
            events += goal_events(match, new_goals) + penalty_events(
                match, new_penalties
            )
        # Behåll bara ID:n för matcher som fortfarande pågår, så att mängden
        # inte växer över säsongen.
        live_ids = {g.event_id for d in self._details.values() for g in d.goals}
        live_ids |= {p.event_id for d in self._details.values() for p in d.penalties}
        self._seen_event_ids &= live_ids
        if first_update:
            return

        events = status_events(previous, matches) + events
        changes = schedule_changes(previous, matches)
        self.new_events = tuple(events)
        self.new_changes = tuple(changes)
        source = self.event_source
        for event in events:
            self.hass.bus.async_fire(EVENT_MATCH_EVENT, event.as_event_data() | source)
        for change in changes:
            self.hass.bus.async_fire(
                EVENT_MATCH_CHANGED, change.as_event_data() | source
            )
        if events or changes:
            _LOGGER.debug("%d match-event, %d ändringar", len(events), len(changes))

    @property
    def event_source(self) -> dict[str, str]:
        """Vilken post ett event kommer från."""
        return {
            "entry_id": self.config_entry.entry_id,
            "name": self.object_name,
            "object_type": str(self.object_type),
        }

    @callback
    def _create_not_found_issue(self) -> None:
        """Repairs-issue när hallen/laget inte hittas (kräver användaråtgärd)."""
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self._not_found_issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key="object_not_found",
            translation_placeholders={"name": self.object_name},
        )
