"""Config, reauth and options flows, against a real Home Assistant."""

from __future__ import annotations

import logging
from collections.abc import Generator
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.svenskalag.api import SvenskalagAuthError, SvenskalagError
from custom_components.svenskalag.const import (
    CONF_ALLOW_AUTOMATIONS,
    CONF_DAYS_AHEAD,
    CONF_DOMAIN,
    CONF_MISSING_INVITE_DAYS,
    CONF_PASSWORD,
    CONF_TEAM_SLUG,
    CONF_TOKEN,
    CONF_UPDATE_HOURS,
    CONF_USERNAME,
    DOMAIN,
    SUBENTRY_TYPE_TEAM,
)

from .conftest import (
    TEST_DOMAIN,
    TEST_PASSWORD,
    TEST_SLUG,
    TEST_TOKEN,
    TEST_USERNAME,
)


@pytest.fixture(autouse=True)
def no_entry_setup() -> Generator[AsyncMock]:
    """Flow tests stop at the flow. Setting the entry up is test_init.py's job."""
    with patch(
        "custom_components.svenskalag.async_setup_entry", return_value=True
    ) as setup:
        yield setup


@pytest.fixture(autouse=True)
def public_teams() -> Generator[AsyncMock]:
    """No club menu by default: the first team is typed in."""
    with patch(
        "custom_components.svenskalag.config_flow._async_fetch_public_club_teams",
        new_callable=AsyncMock,
        return_value=None,
    ) as teams:
        yield teams


@pytest.fixture
def check_login() -> Generator[AsyncMock]:
    with patch(
        "custom_components.svenskalag.config_flow._async_check_login",
        new_callable=AsyncMock,
    ) as login:
        yield login


async def _start(hass: HomeAssistant, step: str) -> str:
    """Open the flow, pick a menu option, return the flow id."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": step}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == step
    return result["flow_id"]


# --- Person key ---------------------------------------------------------------


async def test_token_flow_creates_entry(
    hass: HomeAssistant, mock_api: AsyncMock
) -> None:
    flow_id = await _start(hass, "token")
    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_TOKEN: f"  {TEST_TOKEN}  "}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Svenskalag – Test Person"
    assert result["data"] == {CONF_TOKEN: TEST_TOKEN}
    assert result["result"].unique_id == "test person"


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (SvenskalagAuthError("nej"), "invalid_auth"),
        (SvenskalagError("nere"), "cannot_connect"),
    ],
)
async def test_token_flow_errors_then_recovers(
    hass: HomeAssistant,
    mock_api: AsyncMock,
    error: Exception,
    expected: str,
) -> None:
    flow_id = await _start(hass, "token")
    mock_api.side_effect = error
    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_TOKEN: TEST_TOKEN}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": expected}

    # The same flow can be retried once the problem is gone.
    mock_api.side_effect = None
    mock_api.return_value = {"person": {"firstName": "Test", "lastName": "Person"}}
    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_TOKEN: TEST_TOKEN}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_token_flow_aborts_when_already_configured(
    hass: HomeAssistant, mock_api: AsyncMock, token_entry: MockConfigEntry
) -> None:
    token_entry.add_to_hass(hass)
    flow_id = await _start(hass, "token")
    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_TOKEN: TEST_TOKEN}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


# --- Username and password ----------------------------------------------------


async def test_credentials_flow_creates_entry_with_team(
    hass: HomeAssistant, check_login: AsyncMock
) -> None:
    flow_id = await _start(hass, "credentials")
    result = await hass.config_entries.flow.async_configure(
        flow_id,
        {
            CONF_DOMAIN: f" https://{TEST_DOMAIN}/ ",
            CONF_USERNAME: f" {TEST_USERNAME} ",
            CONF_PASSWORD: TEST_PASSWORD,
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "team"

    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_TEAM_SLUG: f"/{TEST_SLUG}/"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        CONF_DOMAIN: TEST_DOMAIN,
        CONF_USERNAME: TEST_USERNAME,
        CONF_PASSWORD: TEST_PASSWORD,
    }
    check_login.assert_awaited_once_with(
        TEST_DOMAIN, TEST_SLUG, TEST_USERNAME, TEST_PASSWORD
    )

    entry = result["result"]
    assert entry.unique_id == f"{TEST_DOMAIN}/{TEST_USERNAME}"
    (subentry,) = entry.subentries.values()
    assert subentry.subentry_type == SUBENTRY_TYPE_TEAM
    assert subentry.unique_id == TEST_SLUG
    assert subentry.data == {CONF_TEAM_SLUG: TEST_SLUG}
    # Name guessed from the slug when none is given.
    assert subentry.title == "Innebandy P2016"


async def test_first_team_is_picked_from_the_club_menu(
    hass: HomeAssistant, check_login: AsyncMock, public_teams: AsyncMock
) -> None:
    public_teams.return_value = [
        {"slug": TEST_SLUG, "name": "Innebandy | P2016", "members_count": None},
        {
            "slug": "exempelklubb-innebandy-innebandyf2017",
            "name": "Innebandy | F2017",
            "members_count": None,
        },
    ]
    flow_id = await _start(hass, "credentials")
    result = await hass.config_entries.flow.async_configure(
        flow_id,
        {
            CONF_DOMAIN: TEST_DOMAIN,
            CONF_USERNAME: TEST_USERNAME,
            CONF_PASSWORD: TEST_PASSWORD,
        },
    )
    assert result["step_id"] == "team"
    public_teams.assert_awaited_once_with(TEST_DOMAIN)

    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_TEAM_SLUG: TEST_SLUG}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (subentry,) = result["result"].subentries.values()
    assert subentry.unique_id == TEST_SLUG


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (SvenskalagAuthError("nej"), "invalid_auth"),
        (SvenskalagError("nere"), "cannot_connect"),
    ],
)
async def test_credentials_flow_team_step_errors(
    hass: HomeAssistant,
    check_login: AsyncMock,
    error: Exception,
    expected: str,
) -> None:
    flow_id = await _start(hass, "credentials")
    await hass.config_entries.flow.async_configure(
        flow_id,
        {
            CONF_DOMAIN: TEST_DOMAIN,
            CONF_USERNAME: TEST_USERNAME,
            CONF_PASSWORD: TEST_PASSWORD,
        },
    )
    check_login.side_effect = error
    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_TEAM_SLUG: TEST_SLUG}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "team"
    assert result["errors"] == {"base": expected}


async def test_club_name_is_searched_and_picked(
    hass: HomeAssistant, check_login: AsyncMock, public_teams: AsyncMock
) -> None:
    clubs = [
        {
            "slug": "exempelscout",
            "name": "Exempel Scoutkår",
            "sport": "Scouting",
            "commune": "Exempelby",
        },
        {"slug": "exempelgk", "name": "Exempel GK", "sport": "Golf", "commune": None},
    ]
    with patch(
        "custom_components.svenskalag.config_flow._async_search_clubs",
        new_callable=AsyncMock,
        return_value=clubs,
    ) as search:
        flow_id = await _start(hass, "credentials")
        result = await hass.config_entries.flow.async_configure(
            flow_id,
            {
                CONF_DOMAIN: " exempel ",
                CONF_USERNAME: TEST_USERNAME,
                CONF_PASSWORD: TEST_PASSWORD,
            },
        )
    search.assert_awaited_once_with("exempel")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "club"

    result = await hass.config_entries.flow.async_configure(
        flow_id, {"club": "exempelscout"}
    )
    assert result["step_id"] == "team"
    public_teams.assert_awaited_once_with("www.svenskalag.se/exempelscout")

    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_TEAM_SLUG: "exempelscout-gruppa"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_DOMAIN] == "www.svenskalag.se/exempelscout"


@pytest.mark.parametrize(
    ("outcome", "errors"),
    [
        ([], {CONF_DOMAIN: "no_club_found"}),
        (SvenskalagError("nere"), {"base": "cannot_connect"}),
    ],
)
async def test_club_search_errors_stay_on_the_login_form(
    hass: HomeAssistant, outcome: object, errors: dict[str, str]
) -> None:
    mock = AsyncMock()
    if isinstance(outcome, Exception):
        mock.side_effect = outcome
    else:
        mock.return_value = outcome
    with patch("custom_components.svenskalag.config_flow._async_search_clubs", mock):
        flow_id = await _start(hass, "credentials")
        result = await hass.config_entries.flow.async_configure(
            flow_id,
            {
                CONF_DOMAIN: "finnsinte",
                CONF_USERNAME: TEST_USERNAME,
                CONF_PASSWORD: TEST_PASSWORD,
            },
        )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "credentials"
    assert result["errors"] == errors


async def test_credentials_flow_aborts_when_already_configured(
    hass: HomeAssistant, web_entry: MockConfigEntry
) -> None:
    web_entry.add_to_hass(hass)
    flow_id = await _start(hass, "credentials")
    result = await hass.config_entries.flow.async_configure(
        flow_id,
        {
            CONF_DOMAIN: TEST_DOMAIN,
            CONF_USERNAME: TEST_USERNAME.upper(),
            CONF_PASSWORD: TEST_PASSWORD,
        },
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


# --- Reauth -------------------------------------------------------------------


async def test_reauth_with_new_token(
    hass: HomeAssistant, mock_api: AsyncMock, token_entry: MockConfigEntry
) -> None:
    token_entry.add_to_hass(hass)
    result = await token_entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_TOKEN: "slc_nynyckel"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert token_entry.data[CONF_TOKEN] == "slc_nynyckel"


async def test_reauth_with_wrong_password_shows_error(
    hass: HomeAssistant, check_login: AsyncMock, web_entry: MockConfigEntry
) -> None:
    web_entry.add_to_hass(hass)
    result = await web_entry.start_reauth_flow(hass)
    check_login.side_effect = SvenskalagAuthError("nej")

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "fel"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}
    assert web_entry.data[CONF_PASSWORD] == TEST_PASSWORD


async def test_reauth_with_new_password_saves_and_reloads(
    hass: HomeAssistant,
    check_login: AsyncMock,
    mock_web_client: AsyncMock,
    web_entry: MockConfigEntry,
) -> None:
    web_entry.add_to_hass(hass)
    result = await web_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    # Home Assistant adds its own "name" placeholder; only ours is checked.
    assert result["description_placeholders"]["account"] == web_entry.title

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "nytt-losenord"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert web_entry.data[CONF_PASSWORD] == "nytt-losenord"


async def test_reauth_on_loaded_entry_reloads_once(
    hass: HomeAssistant,
    check_login: AsyncMock,
    mock_web_client: AsyncMock,
    web_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    web_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(web_entry.entry_id)
    await hass.async_block_till_done()
    old_coordinators = dict(web_entry.runtime_data)
    result = await web_entry.start_reauth_flow(hass)

    import custom_components.svenskalag as integration

    with patch.object(
        integration, "async_setup_entry", wraps=integration.async_setup_entry
    ) as setup:
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_PASSWORD: "nytt-losenord"}
        )
        await hass.async_block_till_done()

    assert result["reason"] == "reauth_successful"
    # Set up again exactly once, with the new password.
    assert setup.call_count == 1
    assert web_entry.state is ConfigEntryState.LOADED
    assert web_entry.data[CONF_PASSWORD] == "nytt-losenord"
    assert web_entry.runtime_data.keys() == old_coordinators.keys()
    assert all(
        web_entry.runtime_data[key] is not old_coordinators[key]
        for key in old_coordinators
    )
    # No deprecation warning about a listener together with reloading.
    assert not [
        record
        for record in caplog.records
        if record.levelno >= logging.WARNING and "listener" in record.getMessage()
    ]


async def test_add_second_team(
    hass: HomeAssistant, check_login: AsyncMock, web_entry: MockConfigEntry
) -> None:
    web_entry.add_to_hass(hass)
    with patch(
        "custom_components.svenskalag.config_flow._async_fetch_club_teams",
        new_callable=AsyncMock,
        return_value=None,  # no admin rights: free-text slug
    ):
        result = await hass.config_entries.subentries.async_init(
            (web_entry.entry_id, SUBENTRY_TYPE_TEAM), context={"source": SOURCE_USER}
        )
        assert result["type"] is FlowResultType.FORM

        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], {CONF_TEAM_SLUG: "exempelklubb-innebandy-innebandyf2017"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert len(web_entry.subentries) == 2


async def test_add_team_that_already_exists_aborts(
    hass: HomeAssistant, check_login: AsyncMock, web_entry: MockConfigEntry
) -> None:
    web_entry.add_to_hass(hass)
    with patch(
        "custom_components.svenskalag.config_flow._async_fetch_club_teams",
        new_callable=AsyncMock,
        return_value=None,
    ):
        result = await hass.config_entries.subentries.async_init(
            (web_entry.entry_id, SUBENTRY_TYPE_TEAM), context={"source": SOURCE_USER}
        )
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], {CONF_TEAM_SLUG: TEST_SLUG}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    check_login.assert_not_awaited()


# --- Options ------------------------------------------------------------------


async def test_options_flow_sets_update_hours(
    hass: HomeAssistant, token_entry: MockConfigEntry
) -> None:
    token_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(token_entry.entry_id)
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_UPDATE_HOURS: 6}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert token_entry.options == {
        CONF_UPDATE_HOURS: 6,
        CONF_DAYS_AHEAD: 180,
        CONF_MISSING_INVITE_DAYS: 14,
        CONF_ALLOW_AUTOMATIONS: False,
    }


async def test_options_flow_allows_automations(
    hass: HomeAssistant, token_entry: MockConfigEntry
) -> None:
    token_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(token_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_UPDATE_HOURS: 12, CONF_ALLOW_AUTOMATIONS: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert token_entry.options[CONF_ALLOW_AUTOMATIONS] is True


async def test_options_flow_sets_windows(
    hass: HomeAssistant, token_entry: MockConfigEntry
) -> None:
    token_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(token_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_UPDATE_HOURS: 12, CONF_DAYS_AHEAD: 60, CONF_MISSING_INVITE_DAYS: 7},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert token_entry.options[CONF_DAYS_AHEAD] == 60
    assert token_entry.options[CONF_MISSING_INVITE_DAYS] == 7


@pytest.mark.parametrize(
    "options",
    [
        {CONF_DAYS_AHEAD: 5},
        {CONF_DAYS_AHEAD: 1000},
        {CONF_MISSING_INVITE_DAYS: 0},
        {CONF_MISSING_INVITE_DAYS: 90},
    ],
)
async def test_options_flow_rejects_windows_out_of_range(
    hass: HomeAssistant, token_entry: MockConfigEntry, options: dict[str, int]
) -> None:
    token_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(token_entry.entry_id)
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {CONF_UPDATE_HOURS: 12, **options}
        )
