"""Config flow: välj typ → sök på namn → välj bland träffar.

Flödet använder en egen aiohttp-session (egen cookiejar för handshake).
HA stänger den vid avstängning; integrationen får inte stänga den själv.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Final

import voluptuous as vol
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .api import IbisApiClient
from .auth import IbisAuth
from .const import (
    CONF_EVENTS,
    CONF_LIVE_INTERVAL,
    CONF_OBJECT_ID,
    CONF_OBJECT_NAME,
    CONF_PLAYERS,
    CONF_SEASON_ID,
    CONF_TYPE,
    CURRENT_SEASON_ID,
    DOMAIN,
    LIVE_INTERVAL_OPTIONS,
    POLL_PROFILES,
    SEASON_AUTO,
    ObjectType,
)
from .exceptions import IbisApiError, IbisAuthError, IbisConnectionError
from .summaries import parse_player_ids, search_label

_LOGGER = logging.getLogger(__name__)

CONF_SEARCH_TEXT: Final = "search_text"
CONF_CHOICE: Final = "choice"
# Högst så många sökträffar får ett räknat antal matcher.
MAX_COUNTED: Final = 10


class InnebandyConfigFlow(ConfigFlow, domain=DOMAIN):
    """Tre steg: typ, sökning, val bland sökträffar."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> InnebandyOptionsFlow:
        return InnebandyOptionsFlow()

    def __init__(self) -> None:
        self._object_type: ObjectType = ObjectType.VENUE
        self._results: list[dict[str, Any]] = []
        self._client: IbisApiClient | None = None
        self._match_counts: dict[int, int] = {}

    def _api(self) -> IbisApiClient:
        """Signerad klient, en per flöde (återanvänder token och session)."""
        if self._client is None:
            session = async_create_clientsession(self.hass)
            self._client = IbisApiClient(session, IbisAuth(session))
        return self._client

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Byt hall/lag utan att ta bort integrationen."""
        entry = self._get_reconfigure_entry()
        self._object_type = ObjectType(entry.data[CONF_TYPE])
        return await self.async_step_search()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            self._object_type = ObjectType(user_input[CONF_TYPE])
            return await self.async_step_search()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_TYPE): SelectSelector(
                        SelectSelectorConfig(
                            options=[t.value for t in ObjectType],
                            translation_key="object_type",
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )

    async def async_step_search(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            search_text = str(user_input.get(CONF_SEARCH_TEXT, "")).strip()
            if not search_text:
                errors[CONF_SEARCH_TEXT] = "empty_search"
            else:
                try:
                    client = self._api()
                    if self._object_type is ObjectType.VENUE:
                        self._results = await client.search_venues(search_text)
                    else:
                        self._results = await client.search_teams(search_text)
                except IbisApiError as err:
                    _LOGGER.debug("Sökning misslyckades: HTTP %d", err.status)
                    errors["base"] = "search_failed"
                except (IbisConnectionError, IbisAuthError) as err:
                    _LOGGER.debug("Sökning misslyckades: %s", type(err).__name__)
                    errors["base"] = "cannot_connect"
                else:
                    _LOGGER.debug("Sökning gav %d träffar", len(self._results))
                    if self._results and self._object_type is ObjectType.VENUE:
                        await self._count_venue_matches(client)
                    if not self._results:
                        errors[CONF_SEARCH_TEXT] = "no_results"
                    else:
                        return await self.async_step_pick()

        return self.async_show_form(
            step_id="search",
            data_schema=vol.Schema({vol.Required(CONF_SEARCH_TEXT): str}),
            errors=errors,
        )

    async def _count_venue_matches(self, client: IbisApiClient) -> None:
        """Antal matcher i säsongen per hall, så att likadana namn går att
        skilja åt. Fel ger inget antal för den hallen."""
        ids = [
            int(r["ObjectID"]) for r in self._results[:MAX_COUNTED] if r.get("ObjectID")
        ]
        try:
            season = await client.get_current_season() or CURRENT_SEASON_ID
        except (IbisApiError, IbisConnectionError, IbisAuthError):
            season = CURRENT_SEASON_ID
        results = await asyncio.gather(
            *(client.get_venue_matches(season, venue_id) for venue_id in ids),
            return_exceptions=True,
        )
        self._match_counts = {
            venue_id: len(result)
            for venue_id, result in zip(ids, results, strict=True)
            if not isinstance(result, BaseException)
        }
        self._results.sort(
            key=lambda r: -self._match_counts.get(int(r.get("ObjectID") or 0), -1)
        )
        _LOGGER.debug("Matcher per sökträff: %s", sorted(self._match_counts.values()))

    async def async_step_pick(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        names = {
            str(r["ObjectID"]): str(r.get("Name") or r["ObjectID"])
            for r in self._results
            if r.get("ObjectID")
        }
        choices = {
            str(r["ObjectID"]): search_label(
                r, self._match_counts.get(int(r["ObjectID"]))
            )
            for r in self._results
            if r.get("ObjectID")
        }

        if user_input is not None:
            chosen = str(user_input[CONF_CHOICE])
            name = names.get(chosen)
            if name is None or not chosen.isdigit():
                errors["base"] = "invalid_choice"
            else:
                chosen_id = int(chosen)
                unique_id = f"{self._object_type}_{chosen_id}"
                await self.async_set_unique_id(unique_id)
                if (
                    self.source != SOURCE_RECONFIGURE
                    or self._get_reconfigure_entry().unique_id != unique_id
                ):
                    self._abort_if_unique_id_configured()
                try:
                    client = self._api()
                    if self._object_type is ObjectType.VENUE:
                        validated = await client.validate_venue(chosen_id)
                    else:
                        season = await client.get_current_season()
                        validated = await client.validate_team(
                            season or CURRENT_SEASON_ID, chosen_id
                        )
                except (IbisApiError, IbisConnectionError, IbisAuthError) as err:
                    _LOGGER.debug("Validering misslyckades: %s", type(err).__name__)
                    errors["base"] = "cannot_connect"
                else:
                    data = {
                        CONF_TYPE: self._object_type.value,
                        CONF_OBJECT_ID: chosen_id,
                        CONF_OBJECT_NAME: name,
                    }
                    if validated is None:
                        errors["base"] = "not_found"
                    elif self.source == SOURCE_RECONFIGURE:
                        return self.async_update_reload_and_abort(
                            self._get_reconfigure_entry(),
                            unique_id=unique_id,
                            title=name,
                            data=data,
                        )
                    else:
                        return self.async_create_entry(title=name, data=data)

        return self.async_show_form(
            step_id="pick",
            data_schema=vol.Schema({vol.Required(CONF_CHOICE): vol.In(choices)}),
            errors=errors,
        )


class InnebandyOptionsFlow(OptionsFlow):
    """Alternativ: säsong, live-intervall, händelser och (för lag) spelare.
    Ändring laddar om entry."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        is_team = self.config_entry.data.get(CONF_TYPE) == ObjectType.TEAM
        profile = POLL_PROFILES[ObjectType.TEAM if is_team else ObjectType.VENUE]
        errors: dict[str, str] = {}
        options = self.config_entry.options
        players_text = " ".join(str(p) for p in options.get(CONF_PLAYERS, []))

        if user_input is not None:
            data: dict[str, Any] = {
                CONF_SEASON_ID: user_input[CONF_SEASON_ID],
                CONF_LIVE_INTERVAL: int(user_input[CONF_LIVE_INTERVAL]),
                CONF_EVENTS: bool(user_input[CONF_EVENTS]),
            }
            if is_team:
                players_text = str(user_input.get(CONF_PLAYERS, ""))
                players = parse_player_ids(players_text)
                if players is None:
                    errors[CONF_PLAYERS] = "invalid_players"
                else:
                    data[CONF_PLAYERS] = players
            if not errors:
                return self.async_create_entry(data=data)

        schema: dict[Any, Any] = {
            vol.Required(
                CONF_SEASON_ID, default=options.get(CONF_SEASON_ID, SEASON_AUTO)
            ): vol.All(vol.Coerce(int), vol.Range(min=SEASON_AUTO)),
            vol.Required(
                CONF_LIVE_INTERVAL,
                default=str(options.get(CONF_LIVE_INTERVAL, profile.live_interval)),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=[str(v) for v in LIVE_INTERVAL_OPTIONS],
                    translation_key="live_interval",
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                CONF_EVENTS, default=options.get(CONF_EVENTS, profile.events)
            ): BooleanSelector(),
        }
        if is_team:
            schema[vol.Optional(CONF_PLAYERS, default=players_text)] = str
        return self.async_show_form(
            step_id="init", data_schema=vol.Schema(schema), errors=errors
        )
