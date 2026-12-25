"""Shared fixtures for the real Home Assistant tests.

All names, ids, domains and slugs below are invented test data.
"""

from __future__ import annotations

from collections.abc import Generator
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.svenskalag.const import (
    CONF_DOMAIN,
    CONF_PASSWORD,
    CONF_TEAM_SLUG,
    CONF_TOKEN,
    CONF_USERNAME,
    DOMAIN,
    SUBENTRY_TYPE_TEAM,
)

TEST_DOMAIN = "www.exempelklubb.se"
TEST_USERNAME = "testanvandare"
TEST_PASSWORD = "testlosenord"
TEST_SLUG = "exempelklubb-innebandy-innebandyp2016"
TEST_TOKEN = "slc_testnyckel"
# Uppercase on purpose: real entry ids are uppercase ULIDs, and external
# statistic ids must be lowercase. See statistics.py.
TOKEN_ENTRY_ID = "01TESTENTRY00000000000000AB"


@pytest.fixture(autouse=True)
def mock_bluetooth_adapters() -> Generator[None]:
    """Replace the harness's Bluetooth fixture; this integration has no Bluetooth.

    The harness patches habluetooth.util.recover_adapter in every test, and
    newer habluetooth releases no longer have it, so every test failed at
    setup. A same-named fixture here takes precedence over the plugin's.
    """
    yield


@pytest.fixture(autouse=True)
def auto_setup(recorder_mock: Any, enable_custom_integrations: None) -> None:
    """Every test needs both.

    Recorder is an after_dependency (statistics are written when it runs), so
    it is mocked for every test, and recorder_mock has to come before
    enable_custom_integrations (which pulls in hass).
    """


def raw_activities() -> dict[str, Any]:
    """Activities in the /me/activities shape, relative to now.

    - 101: training in 3 days, invitation sent
    - 102: match in 10 days, no invitation yet (missing invite)
    - 103: training 20 hours ago, with recipients and attendance (statistics)
    """
    now = dt_util.now()

    def iso(delta: timedelta) -> str:
        return (now + delta).isoformat()

    return {
        "person": {"firstName": "Test", "lastName": "Person"},
        "activities": [
            {
                "id": 101,
                "title": "Träning",
                "typeName": "Träning",
                "teamName": "Exempellaget",
                "isGame": False,
                "startsAt": iso(timedelta(days=3)),
                "endsAt": iso(timedelta(days=3, hours=1)),
                "location": "Exempelhallen",
                "isCancelled": False,
                "invitation": {
                    "invitedAt": iso(timedelta(days=-1)),
                    "recipients": 12,
                },
                "attendingCount": 7,
            },
            {
                "id": 102,
                "title": "Match",
                "typeName": "Match",
                "teamName": "Exempellaget",
                "isGame": True,
                "opponent": "Motståndar-IBK",
                "startsAt": iso(timedelta(days=10)),
                "endsAt": iso(timedelta(days=10, hours=1)),
                "isCancelled": False,
            },
            {
                "id": 103,
                "title": "Träning",
                "typeName": "Träning",
                "teamName": "Exempellaget",
                "isGame": False,
                "startsAt": iso(timedelta(hours=-20)),
                "endsAt": iso(timedelta(hours=-19)),
                "isCancelled": False,
                "invitation": {
                    "invitedAt": iso(timedelta(days=-3)),
                    "recipients": 10,
                },
                "attendingCount": 8,
            },
        ],
    }


@pytest.fixture
def token_entry() -> MockConfigEntry:
    """A person key (API) login."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Svenskalag – Test Person",
        data={CONF_TOKEN: TEST_TOKEN},
        unique_id="test person",
        entry_id=TOKEN_ENTRY_ID,
    )


@pytest.fixture
def web_entry() -> MockConfigEntry:
    """A username login with one team."""
    return MockConfigEntry(
        domain=DOMAIN,
        title=f"Svenskalag – {TEST_USERNAME}",
        data={
            CONF_DOMAIN: TEST_DOMAIN,
            CONF_USERNAME: TEST_USERNAME,
            CONF_PASSWORD: TEST_PASSWORD,
        },
        unique_id=f"{TEST_DOMAIN}/{TEST_USERNAME}",
        subentries_data=[
            ConfigSubentryData(
                data={CONF_TEAM_SLUG: TEST_SLUG},
                subentry_type=SUBENTRY_TYPE_TEAM,
                title="Innebandy P2016",
                unique_id=TEST_SLUG,
            )
        ],
    )


@pytest.fixture
def mock_api() -> Generator[AsyncMock]:
    """The person key client, with no network access."""
    with (
        patch(
            "custom_components.svenskalag.api.SvenskalagApi.async_get_my_activities",
            new_callable=AsyncMock,
        ) as activities,
        patch(
            "custom_components.svenskalag.api.SvenskalagApi.async_get_membership_periods",
            new_callable=AsyncMock,
            return_value={"membershipPeriods": []},
        ),
    ):
        activities.side_effect = lambda *args, **kwargs: raw_activities()
        yield activities


@pytest.fixture
def mock_web_client() -> Generator[AsyncMock]:
    """The username/password client, with no network access."""
    base = "custom_components.svenskalag.web_client.SvenskalagWebClient"
    with (
        patch(f"{base}.async_get_my_activities", new_callable=AsyncMock) as activities,
        patch(
            f"{base}.async_get_latest_news", new_callable=AsyncMock, return_value=None
        ),
        patch(
            f"{base}.async_get_team_stats", new_callable=AsyncMock, return_value=None
        ),
    ):
        activities.side_effect = lambda *args, **kwargs: raw_activities()
        yield activities
