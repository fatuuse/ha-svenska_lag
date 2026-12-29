"""Setup, entities, statistics, errors and unload, against a real Home Assistant."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import list_statistic_ids
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry, MockUser
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.svenskalag.api import SvenskalagAuthError, SvenskalagError
from custom_components.svenskalag.const import (
    CONF_DAYS_AHEAD,
    CONF_DOMAIN,
    CONF_PASSWORD,
    CONF_TEAM_SLUG,
    CONF_USERNAME,
    DOMAIN,
    ISSUE_LEGACY_ENTRY_FORMAT,
    SERVICE_REPLY,
    SERVICE_SEND_SMS,
)

from .conftest import (
    TEST_DOMAIN,
    TEST_PASSWORD,
    TEST_SLUG,
    TEST_USERNAME,
    raw_activities,
)


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _state(hass: HomeAssistant, platform: str, unique_id: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(platform, DOMAIN, unique_id)
    assert entity_id is not None, f"no {platform} with unique_id {unique_id}"
    state = hass.states.get(entity_id)
    assert state is not None, f"{entity_id} has no state"
    return state.state


# --- Person key ---------------------------------------------------------------


async def test_person_key_entry_sets_up_and_unloads(
    hass: HomeAssistant, mock_api: AsyncMock, token_entry: MockConfigEntry
) -> None:
    await _setup(hass, token_entry)
    assert token_entry.state is ConfigEntryState.LOADED
    mock_api.assert_awaited_once()

    key = token_entry.entry_id
    # 101 and 102 are upcoming; 103 has already happened.
    assert _state(hass, "sensor", f"{key}_upcoming_count") == "2"
    # 102 is a match within 14 days without an invitation.
    assert _state(hass, "binary_sensor", f"{key}_missing_invite") == "on"
    # Person key only: replies and membership. Web only: news, stats, admin.
    registry = er.async_get(hass)
    assert registry.async_get_entity_id(
        "sensor", DOMAIN, f"{key}_unanswered_invitations"
    )
    assert registry.async_get_entity_id("sensor", DOMAIN, f"{key}_card_valid_until")
    assert not registry.async_get_entity_id("sensor", DOMAIN, f"{key}_latest_news")
    assert not registry.async_get_entity_id("sensor", DOMAIN, f"{key}_sms_free")

    assert await hass.config_entries.async_unload(token_entry.entry_id)
    await hass.async_block_till_done()
    assert token_entry.state is ConfigEntryState.NOT_LOADED


async def test_statistics_are_written(
    hass: HomeAssistant,
    mock_api: AsyncMock,
    token_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The past activity (103) gives one value per series in the recorder.

    Regression: the ids used to include the uppercase entry id and the
    source was "recorder", so Home Assistant rejected every write.
    """
    await _setup(hass, token_entry)
    await hass.async_start()
    await async_wait_recording_done(hass)

    assert "Could not write statistics" not in caplog.text
    ids = {
        item["statistic_id"]
        for item in await get_instance(hass).async_add_executor_job(
            list_statistic_ids, hass
        )
    }
    key = token_entry.entry_id.lower()
    assert f"{DOMAIN}:attending_{key}" in ids
    assert f"{DOMAIN}:invited_{key}" in ids

    assert await hass.config_entries.async_unload(token_entry.entry_id)
    await hass.async_block_till_done()


# --- Username and password ----------------------------------------------------


async def test_disabled_news_sensor_skips_the_news_page(
    hass: HomeAssistant,
    mock_web_client: AsyncMock,
    web_entry: MockConfigEntry,
) -> None:
    await _setup(hass, web_entry)
    (subentry_id,) = web_entry.subentries
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{subentry_id}_latest_news"
    )
    assert entity_id is not None
    registry.async_update_entity(entity_id, disabled_by=er.RegistryEntryDisabler.USER)
    await hass.config_entries.async_reload(web_entry.entry_id)
    await hass.async_block_till_done()
    with patch(
        "custom_components.svenskalag.web_client.SvenskalagWebClient.async_get_latest_news",
        new_callable=AsyncMock,
        return_value=None,
    ) as news:
        coordinator = web_entry.runtime_data[subentry_id]
        await coordinator.async_refresh()
    assert not news.called


@pytest.mark.parametrize(
    ("sport", "event_types", "fetched"),
    [
        ("Innebandy", [1, 2, 5, 7], True),
        ("Scouting", [1, 2, 5], False),
        ("Friidrott", [1, 2, 5], False),
    ],
)
async def test_stats_page_only_for_team_sports(
    hass: HomeAssistant,
    mock_web_client: AsyncMock,
    web_entry: MockConfigEntry,
    sport: str,
    event_types: list[int],
    fetched: bool,
) -> None:
    mock_web_client.side_effect = lambda *args, **kwargs: {
        **raw_activities(),
        "profile": {"sport": sport, "eventTypes": event_types},
    }
    with patch(
        "custom_components.svenskalag.web_client.SvenskalagWebClient.async_get_team_stats",
        new_callable=AsyncMock,
        return_value=None,
    ) as stats:
        await _setup(hass, web_entry)
    assert stats.called is fetched


@pytest.mark.parametrize(
    ("profile", "enabled", "disabled"),
    [
        (
            {"sport": "Innebandy", "eventTypes": [1, 2, 5, 6, 7]},
            ["next_training_attendance", "next_match_attendance"],
            ["next_meeting", "next_competition", "team_stats"],
        ),
        (
            {"sport": "Friidrott", "eventTypes": [1, 2, 5]},
            ["next_training_attendance", "next_competition"],
            [
                "next_match_attendance",
                "next_match_invited",
                "next_meeting",
                "team_stats",
            ],
        ),
        (
            {"sport": "Scouting", "eventTypes": [1, 2, 5]},
            ["next_meeting"],
            [
                "next_training_attendance",
                "next_match_attendance",
                "next_competition",
                "team_stats",
            ],
        ),
        (
            None,
            ["next_training_attendance", "next_match_attendance"],
            ["next_meeting", "next_competition", "team_stats"],
        ),
    ],
)
async def test_team_kind_decides_enabled_sensors(
    hass: HomeAssistant,
    mock_web_client: AsyncMock,
    web_entry: MockConfigEntry,
    profile: dict | None,
    enabled: list[str],
    disabled: list[str],
) -> None:
    mock_web_client.side_effect = lambda *args, **kwargs: {
        **raw_activities(),
        "profile": profile,
    }
    await _setup(hass, web_entry)
    (subentry_id,) = web_entry.subentries
    registry = er.async_get(hass)
    for key in [*enabled, *disabled]:
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{subentry_id}_{key}"
        )
        assert entity_id is not None, key
        entry = registry.async_get(entity_id)
        assert entry is not None
        assert (entry.disabled_by is None) is (key in enabled), key


async def test_removed_reply_binary_sensor_is_cleaned_up(
    hass: HomeAssistant,
    mock_web_client: AsyncMock,
    web_entry: MockConfigEntry,
) -> None:
    web_entry.add_to_hass(hass)
    (subentry_id,) = web_entry.subentries
    registry = er.async_get(hass)
    old = registry.async_get_or_create(
        "binary_sensor",
        DOMAIN,
        f"{subentry_id}_needs_reply",
        config_entry=web_entry,
        config_subentry_id=subentry_id,
    )
    await hass.config_entries.async_setup(web_entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get(old.entity_id) is None


async def test_web_entry_gets_one_device_per_team(
    hass: HomeAssistant, mock_web_client: AsyncMock, web_entry: MockConfigEntry
) -> None:
    await _setup(hass, web_entry)
    assert web_entry.state is ConfigEntryState.LOADED

    (subentry_id,) = web_entry.subentries
    assert _state(hass, "sensor", f"{subentry_id}_upcoming_count") == "2"
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{subentry_id}_upcoming_count"
    )
    assert entity_id is not None
    entity = registry.async_get(entity_id)
    assert entity is not None
    assert entity.config_subentry_id == subentry_id
    # Web only: news and admin numbers. Unanswered invitations come from the
    # family's answers on the activity page.
    assert registry.async_get_entity_id("sensor", DOMAIN, f"{subentry_id}_latest_news")
    assert registry.async_get_entity_id(
        "sensor", DOMAIN, f"{subentry_id}_pending_invites"
    )
    assert registry.async_get_entity_id(
        "sensor", DOMAIN, f"{subentry_id}_unanswered_invitations"
    )

    assert await hass.config_entries.async_unload(web_entry.entry_id)
    await hass.async_block_till_done()
    assert web_entry.state is ConfigEntryState.NOT_LOADED


async def test_refresh_button_fetches_again(
    hass: HomeAssistant, mock_web_client: AsyncMock, web_entry: MockConfigEntry
) -> None:
    await _setup(hass, web_entry)
    (subentry_id,) = web_entry.subentries
    entity_id = er.async_get(hass).async_get_entity_id(
        "button", DOMAIN, f"{subentry_id}_refresh_data"
    )
    assert entity_id is not None
    calls = mock_web_client.await_count

    await hass.services.async_call(
        "button", "press", {"entity_id": entity_id}, blocking=True
    )
    await hass.async_block_till_done()
    assert mock_web_client.await_count > calls

    assert await hass.config_entries.async_unload(web_entry.entry_id)
    await hass.async_block_till_done()


async def test_service_for_unloaded_team_says_team_not_found(
    hass: HomeAssistant,
    mock_web_client: AsyncMock,
    web_entry: MockConfigEntry,
    hass_admin_user: MockUser,
) -> None:
    await _setup(hass, web_entry)
    (subentry_id,) = web_entry.subentries
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, subentry_id), config_entry_id=web_entry.entry_id
    )
    assert device is not None
    assert await hass.config_entries.async_unload(web_entry.entry_id)
    await hass.async_block_till_done()

    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN,
            "reply",
            {
                "device_id": device.id,
                "activity_id": 81000001,
                "response": "attending",
                "confirm": True,
            },
            blocking=True,
            context=Context(user_id=hass_admin_user.id),
        )
    assert err.value.translation_key == "team_not_found"


async def test_site_changed_issue_is_removed_on_unload(
    hass: HomeAssistant, mock_web_client: AsyncMock, web_entry: MockConfigEntry
) -> None:
    await _setup(hass, web_entry)
    (coordinator,) = web_entry.runtime_data.values()
    coordinator._open_site_issue()
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, coordinator._site_issue_id)

    assert await hass.config_entries.async_unload(web_entry.entry_id)
    await hass.async_block_till_done()
    assert issues.async_get_issue(DOMAIN, coordinator._site_issue_id) is None


async def test_removed_team_deletes_its_saved_pages(
    hass: HomeAssistant, mock_web_client: AsyncMock, web_entry: MockConfigEntry
) -> None:
    await _setup(hass, web_entry)
    (subentry_id,) = web_entry.subentries
    with patch(
        "custom_components.svenskalag.coordinator.SvenskalagCoordinator"
        ".async_remove_saved_pages",
        new_callable=AsyncMock,
    ) as remove:
        assert hass.config_entries.async_remove_subentry(web_entry, subentry_id)
        await hass.async_block_till_done()
    assert remove.await_count == 1
    assert web_entry.state is ConfigEntryState.LOADED
    assert web_entry.runtime_data == {}


async def test_reload_keeps_saved_pages_of_remaining_teams(
    hass: HomeAssistant, mock_web_client: AsyncMock, web_entry: MockConfigEntry
) -> None:
    await _setup(hass, web_entry)
    with patch(
        "custom_components.svenskalag.coordinator.SvenskalagCoordinator"
        ".async_remove_saved_pages",
        new_callable=AsyncMock,
    ) as remove:
        hass.config_entries.async_update_entry(
            web_entry, options={**web_entry.options, CONF_DAYS_AHEAD: 30}
        )
        await hass.async_block_till_done()
    assert not remove.called


async def test_reauth_on_loaded_entry_reloads_once(
    hass: HomeAssistant,
    mock_web_client: AsyncMock,
    web_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Here, not in test_config_flow.py: the real setup registers the listener."""
    await _setup(hass, web_entry)
    old_coordinators = dict(web_entry.runtime_data)
    result = await web_entry.start_reauth_flow(hass)

    import custom_components.svenskalag as integration

    with (
        patch(
            "custom_components.svenskalag.config_flow._async_check_login",
            new_callable=AsyncMock,
        ),
        patch.object(
            integration, "async_setup_entry", wraps=integration.async_setup_entry
        ) as setup,
    ):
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


# --- Errors -------------------------------------------------------------------


async def test_rejected_login_starts_reauth(
    hass: HomeAssistant, mock_api: AsyncMock, token_entry: MockConfigEntry
) -> None:
    mock_api.side_effect = SvenskalagAuthError("nej")
    await _setup(hass, token_entry)

    assert token_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == SOURCE_REAUTH


async def test_rejected_web_login_starts_reauth(
    hass: HomeAssistant, mock_web_client: AsyncMock, web_entry: MockConfigEntry
) -> None:
    mock_web_client.side_effect = SvenskalagAuthError("nej")
    await _setup(hass, web_entry)

    assert web_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == SOURCE_REAUTH
    assert flows[0]["context"]["entry_id"] == web_entry.entry_id


async def test_login_rejected_later_starts_reauth(
    hass: HomeAssistant, mock_web_client: AsyncMock, web_entry: MockConfigEntry
) -> None:
    """A password changed on the site after setup leads to reauth on refresh."""
    await _setup(hass, web_entry)
    assert web_entry.state is ConfigEntryState.LOADED

    mock_web_client.side_effect = SvenskalagAuthError("nej")
    (coordinator,) = web_entry.runtime_data.values()
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == [SOURCE_REAUTH]


async def test_each_team_gets_a_calendar(
    hass: HomeAssistant, mock_web_client: AsyncMock, web_entry: MockConfigEntry
) -> None:
    """Regression: newer HA reads initial_color from the calendar description."""
    await _setup(hass, web_entry)
    (subentry_id,) = web_entry.subentries
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "calendar", DOMAIN, f"{subentry_id}_activities"
    )
    assert entity_id is not None
    entry = registry.async_get(entity_id)
    assert entry is not None
    assert entry.device_id is not None
    assert hass.states.get(entity_id) is not None


async def test_calendar_range_follows_days_ahead_option(
    hass: HomeAssistant, mock_web_client: AsyncMock, web_entry: MockConfigEntry
) -> None:
    web_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(web_entry, options={CONF_DAYS_AHEAD: 30})
    await hass.config_entries.async_setup(web_entry.entry_id)
    await hass.async_block_till_done()

    start, end = mock_web_client.call_args.args[:2]
    assert (end - start).days == 31
    (coordinator,) = web_entry.runtime_data.values()
    assert coordinator.days_ahead == 30


async def test_unreachable_site_retries_setup(
    hass: HomeAssistant, mock_api: AsyncMock, token_entry: MockConfigEntry
) -> None:
    mock_api.side_effect = SvenskalagError("nere")
    await _setup(hass, token_entry)
    assert token_entry.state is ConfigEntryState.SETUP_RETRY


async def test_legacy_entry_format_raises_repair_issue(hass: HomeAssistant) -> None:
    """Old entries had one team per entry. They can't be set up any more."""
    legacy = MockConfigEntry(
        domain=DOMAIN,
        title="Gammal post",
        data={
            CONF_DOMAIN: TEST_DOMAIN,
            CONF_USERNAME: TEST_USERNAME,
            CONF_PASSWORD: TEST_PASSWORD,
            CONF_TEAM_SLUG: TEST_SLUG,
        },
    )
    await _setup(hass, legacy)

    assert legacy.state is ConfigEntryState.SETUP_ERROR
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, f"{ISSUE_LEGACY_ENTRY_FORMAT}_{legacy.entry_id}"
    )
    assert issue is not None
    assert issue.translation_key == ISSUE_LEGACY_ENTRY_FORMAT


# --- Services -----------------------------------------------------------------


async def test_reply_answers_show_without_a_full_refresh(
    hass: HomeAssistant, mock_web_client: AsyncMock, web_entry: MockConfigEntry
) -> None:
    await _setup(hass, web_entry)
    (coordinator,) = web_entry.runtime_data.values()
    activity = coordinator.data.activities[0]
    calls_before = mock_web_client.call_count
    replies = [{"name": "Test Barn A", "response": "yes"}]
    coordinator.async_apply_member_replies(activity["id"], replies)
    assert activity["member_replies"] == replies
    assert mock_web_client.call_count == calls_before


async def test_send_sms_service_is_registered(
    hass: HomeAssistant, mock_api: AsyncMock, token_entry: MockConfigEntry
) -> None:
    await _setup(hass, token_entry)
    assert hass.services.has_service(DOMAIN, SERVICE_SEND_SMS)
    assert hass.services.has_service(DOMAIN, SERVICE_REPLY)

    assert await hass.config_entries.async_unload(token_entry.entry_id)
    await hass.async_block_till_done()
