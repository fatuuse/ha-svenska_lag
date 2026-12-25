"""Config flow for Svenskalag.

A username and password login is one entry. Teams are added as subentries,
so the teams appear grouped under the login in Home Assistant.
Person key (API) logins are single entries without teams.
"""

from __future__ import annotations

import hashlib
from typing import Any, Final

import aiohttp
import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
from homeassistant.util import dt as dt_util

from .api import SvenskalagApi, SvenskalagAuthError, SvenskalagError
from .const import (
    CONF_ALLOW_AUTOMATIONS,
    CONF_DAYS_AHEAD,
    CONF_DOMAIN,
    CONF_MISSING_INVITE_DAYS,
    CONF_PASSWORD,
    CONF_TEAM_NAME,
    CONF_TEAM_SLUG,
    CONF_TOKEN,
    CONF_UPDATE_HOURS,
    CONF_USERNAME,
    DAYS_AHEAD,
    DAYS_AHEAD_RANGE,
    DEFAULT_UPDATE_HOURS,
    DOMAIN,
    MISSING_INVITE_DAYS_RANGE,
    MISSING_INVITE_WINDOW_DAYS,
    SUBENTRY_TYPE_TEAM,
)
from .web_client import SvenskalagWebClient
from .web_search import async_search_clubs

STEP_TOKEN_SCHEMA = vol.Schema({vol.Required(CONF_TOKEN): str})

STEP_CREDENTIALS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_DOMAIN): str,
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): str,
    }
)

STEP_TEAM_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_TEAM_SLUG): str,
        vol.Optional(CONF_TEAM_NAME): str,
    }
)

STEP_PASSWORD_SCHEMA = vol.Schema({vol.Required(CONF_PASSWORD): str})

CONF_CLUB: Final = "club"
# hassfest rejects URLs in translation strings, so the example is a placeholder.
EXAMPLE_DOMAIN: Final = "www.klubben.se"
CLUB_HOST: Final = "www.svenskalag.se"


def _clean_domain(value: str) -> str:
    """ "www.club.se", or "www.svenskalag.se/<club>" for clubs without a domain.

    Any further path (a team page, the calendar) is dropped: the host alone,
    plus the club's slug only on svenskalag.se.
    """
    value = value.strip()
    for prefix in ("https://", "http://"):
        value = value.removeprefix(prefix)
    host, _, path = value.strip("/").partition("/")
    host = host.lower()
    club = path.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if club and host.removeprefix("www.") == "svenskalag.se":
        return f"{host}/{club.lower()}"
    return host


def _clean_slug(value: str) -> str:
    return value.strip().strip("/")


def _default_team_name(slug: str) -> str:
    """A readable default name derived from the team slug.

    Svenskalag slugs are typically "<club>-<sport>-<sport><code>", for
    example "exempelklubb-fotboll-fotbollf2016". The last segment repeats an
    earlier segment (the sport) as a prefix, followed by a short team code
    such as "f2016". Stripping that shared prefix gives a readable name like
    "Fotboll F2016". Slugs that don't follow this pattern fall back to a
    plain capitalized form of the last segment.
    """
    parts = [part for part in slug.split("-") if part]
    if not parts:
        return slug

    last = parts[-1]
    earlier_parts = parts[:-1]
    matches = [part for part in earlier_parts if last.lower().startswith(part.lower())]
    if matches:
        prefix = max(matches, key=len)
        suffix = last[len(prefix) :]
        if suffix:
            return f"{prefix.capitalize()} {suffix.upper()}"
        return prefix.capitalize()

    return last.capitalize()


def _person_name(raw: dict[str, Any]) -> str | None:
    person = raw.get("person") or {}
    name = " ".join(p for p in (person.get("firstName"), person.get("lastName")) if p)
    return name.strip() or None


def _token_unique_id(name: str | None, token: str) -> str:
    """The person's name, as before; a short hash of the key when it has none.

    The hash keeps nameless logins apart without storing the key itself.
    """
    if name:
        return name.lower()
    return f"token-{hashlib.sha256(token.encode()).hexdigest()[:16]}"


def _token_entry_title(name: str | None) -> str:
    """Entry titles can't be translated, so fall back to the brand alone."""
    return f"Svenskalag – {name}" if name else "Svenskalag"


async def _async_check_login(
    domain: str, team: str, username: str, password: str
) -> None:
    """Log in to one team's site. Raises SvenskalagAuthError or SvenskalagError."""
    session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar())
    try:
        client = SvenskalagWebClient(session, domain, team, username, password)
        await client.async_login()
    finally:
        await session.close()


async def _async_search_clubs(query: str) -> list[dict[str, Any]]:
    """Clubs matching a name, from Svenskalag's public search. Raises SvenskalagError."""
    session = aiohttp.ClientSession()
    try:
        return await async_search_clubs(session, query)
    finally:
        await session.close()


def _looks_like_address(value: str) -> bool:
    """A site address has a dot ("www.club.se"); a club name to search for doesn't."""
    return "." in value


def _club_label(club: dict[str, Any]) -> str:
    details = ", ".join(part for part in (club["sport"], club["commune"]) if part)
    return f"{club['name']} – {details}" if details else club["name"]


async def _async_fetch_club_teams(
    domain: str, team: str, username: str, password: str
) -> list[dict[str, Any]] | None:
    """Log in to one team's site and read the club-wide team list.

    Returns None if login works but the list itself can't be read (the
    site's format changed) -- the caller falls back to manual slug entry
    then. Raises SvenskalagAuthError or SvenskalagError if the login itself
    fails.
    """
    session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar())
    try:
        client = SvenskalagWebClient(session, domain, team, username, password)
        await client.async_login()
        return await client.async_get_club_teams()
    finally:
        await session.close()


def _running_client(entry: ConfigEntry) -> SvenskalagWebClient | None:
    """A logged-in client of a team already set up under this login, if any.

    Login is per club, so any of the login's teams can read the club's team
    list without logging in again.
    """
    coordinators = getattr(entry, "runtime_data", None)
    if not isinstance(coordinators, dict):
        return None
    for coordinator in coordinators.values():
        api = getattr(coordinator, "api", None)
        if isinstance(api, SvenskalagWebClient) and api.logged_in:
            return api
    return None


async def _async_fetch_public_club_teams(domain: str) -> list[dict[str, Any]] | None:
    """The club's public team pages, read without logging in. None if unreadable."""
    session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar())
    try:
        client = SvenskalagWebClient(session, domain, "", "", "")
        return await client.async_get_public_club_teams()
    finally:
        await session.close()


def _team_schema(available_teams: list[dict[str, Any]]) -> vol.Schema:
    """A team-slug schema: a dropdown when the club's team list is known, else free text.

    The dropdown also takes a typed slug, for pages missing from the list
    (for example hidden ones, which a logged-out list leaves out).
    """
    if not available_teams:
        return STEP_TEAM_SCHEMA
    options = [
        SelectOptionDict(
            value=team["slug"],
            label=(
                f"{team['name']} ({team['members_count']} medl.)"
                if team["members_count"] is not None
                else team["name"]
            ),
        )
        for team in available_teams
    ]
    return vol.Schema(
        {
            vol.Required(CONF_TEAM_SLUG): SelectSelector(
                SelectSelectorConfig(
                    options=options,
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                    sort=True,
                )
            ),
            vol.Optional(CONF_TEAM_NAME): str,
        }
    )


class SvenskalagConfigFlow(
    ConfigFlow,  # type: ignore[call-arg]  # ConfigFlow's real __init_subclass__ accepts
    # domain=; mypy only sees this when homeassistant itself is installed, which our
    # tooling deliberately avoids (see pyproject.toml's test dependency group).
    domain=DOMAIN,
):
    """Handle a config flow for Svenskalag."""

    VERSION = 1
    _credentials: dict[str, str]
    # Set when the address field held a club name: the form input and the hits.
    _login_input: dict[str, Any]
    _club_hits: list[dict[str, Any]]

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        return {SUBENTRY_TYPE_TEAM: SvenskalagTeamSubentryFlow}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return SvenskalagOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="user", menu_options=["credentials", "token"]
        )

    async def async_step_credentials(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """First step: the login. The next step asks for the first team.

        The address field also takes a club's name: then the club is picked
        from Svenskalag's public search in a step of its own.
        """
        errors: dict[str, str] = {}
        if user_input is not None:
            address = user_input[CONF_DOMAIN].strip()
            if _looks_like_address(address):
                return await self._async_set_credentials(
                    _clean_domain(address), user_input
                )
            try:
                clubs = await _async_search_clubs(address)
            except SvenskalagError:
                errors["base"] = "cannot_connect"
            else:
                if clubs:
                    self._login_input = user_input
                    self._club_hits = clubs
                    return await self.async_step_club()
                errors[CONF_DOMAIN] = "no_club_found"
        return self.async_show_form(
            step_id="credentials",
            data_schema=self.add_suggested_values_to_schema(
                STEP_CREDENTIALS_SCHEMA,
                {k: v for k, v in (user_input or {}).items() if k != CONF_PASSWORD},
            ),
            errors=errors,
            description_placeholders={"example_domain": EXAMPLE_DOMAIN},
        )

    async def async_step_club(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the club among the search hits."""
        if user_input is not None:
            slug = user_input[CONF_CLUB]
            if any(club["slug"] == slug for club in self._club_hits):
                return await self._async_set_credentials(
                    f"{CLUB_HOST}/{slug}", self._login_input
                )
        options = [
            SelectOptionDict(value=club["slug"], label=_club_label(club))
            for club in self._club_hits
        ]
        return self.async_show_form(
            step_id="club",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_CLUB): SelectSelector(
                        SelectSelectorConfig(
                            options=options, mode=SelectSelectorMode.LIST
                        )
                    )
                }
            ),
        )

    async def _async_set_credentials(
        self, domain: str, user_input: dict[str, Any]
    ) -> ConfigFlowResult:
        username = user_input[CONF_USERNAME].strip()
        await self.async_set_unique_id(f"{domain}/{username}".lower())
        self._abort_if_unique_id_configured()
        self._credentials = {
            CONF_DOMAIN: domain,
            CONF_USERNAME: username,
            CONF_PASSWORD: user_input[CONF_PASSWORD],
        }
        return await self.async_step_team()

    async def async_step_team(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Second step: the first team. The login is checked against this team, and the entry is created with it."""
        errors: dict[str, str] = {}
        creds = self._credentials
        if user_input is not None:
            team = _clean_slug(user_input[CONF_TEAM_SLUG])
            team_name = user_input.get(
                CONF_TEAM_NAME, ""
            ).strip() or _default_team_name(team)
            try:
                await _async_check_login(
                    creds[CONF_DOMAIN], team, creds[CONF_USERNAME], creds[CONF_PASSWORD]
                )
            except SvenskalagAuthError:
                errors["base"] = "invalid_auth"
            except SvenskalagError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(
                    title=f"Svenskalag – {creds[CONF_USERNAME]}",
                    data=creds,
                    subentries=[
                        {
                            "subentry_type": SUBENTRY_TYPE_TEAM,
                            "title": team_name,
                            "unique_id": team,
                            "data": {CONF_TEAM_SLUG: team},
                        }
                    ],
                )
        if not hasattr(self, "_first_teams"):
            # Read once per flow; [] falls back to typing the slug.
            self._first_teams = (
                await _async_fetch_public_club_teams(creds[CONF_DOMAIN]) or []
            )
        return self.async_show_form(
            step_id="team", data_schema=_team_schema(self._first_teams), errors=errors
        )

    async def async_step_token(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            token = user_input[CONF_TOKEN].strip()
            try:
                name = await self._async_validate_token(token)
            except SvenskalagAuthError:
                errors["base"] = "invalid_auth"
            except SvenskalagError:
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(_token_unique_id(name, token))
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=_token_entry_title(name),
                    data={CONF_TOKEN: token},
                )
        return self.async_show_form(
            step_id="token", data_schema=STEP_TOKEN_SCHEMA, errors=errors
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        uses_token = CONF_TOKEN in entry.data
        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                if uses_token:
                    new_data = {CONF_TOKEN: user_input[CONF_TOKEN].strip()}
                    await self._async_validate_token(new_data[CONF_TOKEN])
                else:
                    password = user_input[CONF_PASSWORD]
                    # Check against one team, if the login has any.
                    team = next(
                        (sub.data[CONF_TEAM_SLUG] for sub in entry.subentries.values()),
                        None,
                    )
                    if team:
                        await _async_check_login(
                            entry.data[CONF_DOMAIN],
                            team,
                            entry.data[CONF_USERNAME],
                            password,
                        )
                    new_data = {CONF_PASSWORD: password}
            except SvenskalagAuthError:
                errors["base"] = "invalid_auth"
            except SvenskalagError:
                errors["base"] = "cannot_connect"
            else:
                if entry.state is ConfigEntryState.LOADED:
                    # The entry's update listener reloads it when data changes;
                    # reloading here too is deprecated (HA 2026.6) and later an
                    # error.
                    return self.async_update_and_abort(entry, data_updates=new_data)
                # Setup failed, so no listener is registered: reload here.
                return self.async_update_reload_and_abort(entry, data_updates=new_data)

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=STEP_TOKEN_SCHEMA if uses_token else STEP_PASSWORD_SCHEMA,
            errors=errors,
            # Several logins can exist (one per club); name the one that failed.
            description_placeholders={"account": entry.title},
        )

    def _get_reauth_entry(self) -> ConfigEntry:
        return self.hass.config_entries.async_get_entry(self.context["entry_id"])

    async def _async_validate_token(self, token: str) -> str | None:
        api = SvenskalagApi(async_get_clientsession(self.hass), token)
        today = dt_util.now().date()
        raw = await api.async_get_my_activities(today, today)
        return _person_name(raw)


class SvenskalagTeamSubentryFlow(ConfigSubentryFlow):
    """Add one team under an existing username login."""

    _available_teams_cache: list[dict[str, Any]]

    async def _async_available_teams(
        self, entry: ConfigEntry, existing_slugs: set[str]
    ) -> list[dict[str, Any]]:
        """Club teams not already added, cached for the life of this flow run.

        [] when the list can't be read (the site's format changed) -- the
        caller then falls back to manual slug entry.
        """
        if hasattr(self, "_available_teams_cache"):
            return self._available_teams_cache

        teams: list[dict[str, Any]] = []
        fetched: list[dict[str, Any]] | None = None
        if (client := _running_client(entry)) is not None:
            fetched = await client.async_get_club_teams()
        login_team = next(iter(existing_slugs), None)
        if not fetched and login_team is not None:
            try:
                fetched = await _async_fetch_club_teams(
                    entry.data[CONF_DOMAIN],
                    login_team,
                    entry.data[CONF_USERNAME],
                    entry.data[CONF_PASSWORD],
                )
            except SvenskalagError:
                fetched = None
        if fetched:
            teams = [t for t in fetched if t["slug"] not in existing_slugs]

        self._available_teams_cache = teams
        return teams

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        entry = self._get_entry()

        # Only username logins have teams. Person key logins do not.
        if CONF_USERNAME not in entry.data:
            return self.async_abort(reason="not_supported")

        existing_slugs = {sub.unique_id for sub in entry.subentries.values()}
        available_teams = await self._async_available_teams(entry, existing_slugs)

        errors: dict[str, str] = {}
        if user_input is not None:
            team = _clean_slug(user_input[CONF_TEAM_SLUG])
            catalog_name = next(
                (t["name"] for t in available_teams if t["slug"] == team), None
            )
            team_name = (
                user_input.get(CONF_TEAM_NAME, "").strip()
                or catalog_name
                or _default_team_name(team)
            )
            if team in existing_slugs:
                return self.async_abort(reason="already_configured")
            try:
                await _async_check_login(
                    entry.data[CONF_DOMAIN],
                    team,
                    entry.data[CONF_USERNAME],
                    entry.data[CONF_PASSWORD],
                )
            except SvenskalagAuthError:
                errors["base"] = "invalid_auth"
            except SvenskalagError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(
                    title=team_name,
                    data={CONF_TEAM_SLUG: team},
                    unique_id=team,
                )

        return self.async_show_form(
            step_id="user",
            data_schema=_team_schema(available_teams),
            errors=errors,
        )


class SvenskalagOptionsFlow(OptionsFlow):
    """Set how often data is fetched and how far ahead it looks."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        options = self.config_entry.options
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_UPDATE_HOURS,
                    default=options.get(CONF_UPDATE_HOURS, DEFAULT_UPDATE_HOURS),
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=24)),
                vol.Required(
                    CONF_DAYS_AHEAD, default=options.get(CONF_DAYS_AHEAD, DAYS_AHEAD)
                ): vol.All(
                    vol.Coerce(int),
                    vol.Range(min=DAYS_AHEAD_RANGE[0], max=DAYS_AHEAD_RANGE[1]),
                ),
                vol.Required(
                    CONF_MISSING_INVITE_DAYS,
                    default=options.get(
                        CONF_MISSING_INVITE_DAYS, MISSING_INVITE_WINDOW_DAYS
                    ),
                ): vol.All(
                    vol.Coerce(int),
                    vol.Range(
                        min=MISSING_INVITE_DAYS_RANGE[0],
                        max=MISSING_INVITE_DAYS_RANGE[1],
                    ),
                ),
                vol.Required(
                    CONF_ALLOW_AUTOMATIONS,
                    default=options.get(CONF_ALLOW_AUTOMATIONS, False),
                ): bool,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
