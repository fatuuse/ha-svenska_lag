"""Setup, unload, sensorer, kalender, repairs och diagnostik."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
)
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from custom_components.innebandy.const import (
    CONF_EVENTS,
    CONF_OBJECT_ID,
    CONF_OBJECT_NAME,
    CONF_PLAYERS,
    CONF_TYPE,
    DOMAIN,
    EVENT_MATCH_CHANGED,
    EVENT_MATCH_EVENT,
    MatchStatus,
)
from custom_components.innebandy.exceptions import IbisApiError, IbisConnectionError
from custom_components.innebandy.models import (
    GoalEvent,
    MatchDetail,
    Standings,
    StandingsRow,
    TeamInfo,
)

from .conftest import make_match


@pytest.fixture
def entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="venue_222222",
        title="Testhallen",
        data={
            CONF_TYPE: "venue",
            CONF_OBJECT_ID: 222222,
            CONF_OBJECT_NAME: "Testhallen",
        },
    )
    entry.add_to_hass(hass)
    return entry


async def test_setup_och_unload(
    hass: HomeAssistant, entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    next_match = hass.states.get("sensor.testhallen_next_match")
    assert next_match is not None
    assert next_match.attributes["home_team"] == "Testlag A"
    assert hass.states.get("sensor.testhallen_live_match").state == "unknown"
    assert hass.states.get("calendar.testhallen_calendar") is not None

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_live_match_visar_stallning(
    hass: HomeAssistant, entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    mock_api["get_venue_matches"].return_value = [
        make_match(status=MatchStatus.IN_PROGRESS, home_score=2, away_score=1)
    ]
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get("sensor.testhallen_live_match").state == "2 – 1"


async def test_natverksfel_ger_retry(
    hass: HomeAssistant, entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    mock_api["get_venue_matches"].side_effect = IbisConnectionError("timeout")
    await hass.config_entries.async_setup(entry.entry_id)

    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_404_skapar_repairs_issue(
    hass: HomeAssistant, entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    mock_api["get_venue_matches"].side_effect = IbisApiError(404, "")
    await hass.config_entries.async_setup(entry.entry_id)

    registry = ir.async_get(hass)
    assert registry.async_get_issue(DOMAIN, f"object_not_found_{entry.entry_id}")


async def test_diagnostik_utan_namn_och_id(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    entry: MockConfigEntry,
    mock_api: dict[str, AsyncMock],
) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    diag = await get_diagnostics_for_config_entry(hass, hass_client, entry)

    text = str(diag)
    assert "Testhallen" not in text
    assert "222222" not in text
    assert diag["data"]["match_count"] == 1
    assert diag["entry"]["season_in_use"] == 44


def _goal(event_id: int, home: int) -> GoalEvent:
    return GoalEvent(
        event_id=event_id,
        match_id=1,
        period=1,
        minute=5,
        second=0,
        scorer_id=333333,
        scorer_name="Spelare Test",
        assist_id=444444,
        assist_name="Spelare Assist",
        team_name="Testlag A",
        is_home_team=True,
        home_goals=home,
        away_goals=0,
    )


async def _refresh(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Kör en uppdatering direkt, oberoende av timern."""
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()


async def test_nya_mal_skickar_event_men_inte_gamla(
    hass: HomeAssistant, entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    mock_api["get_venue_matches"].return_value = [
        make_match(status=MatchStatus.IN_PROGRESS, home_score=1, away_score=0)
    ]
    mock_api["get_match_detail"].return_value = MatchDetail(goals=(_goal(1, 1),))
    # Hallar har matchhändelser avstängda som standard.
    hass.config_entries.async_update_entry(entry, options={CONF_EVENTS: True})
    events = async_capture_events(hass, EVENT_MATCH_EVENT)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert events == []  # mål före start skickas inte

    assert mock_api["get_match_detail"].await_count == 1
    # Nytt mål: ställningen ändras, då hämtas detaljerna igen.
    mock_api["get_venue_matches"].return_value = [
        make_match(status=MatchStatus.IN_PROGRESS, home_score=2, away_score=0)
    ]
    mock_api["get_match_detail"].return_value = MatchDetail(
        goals=(_goal(1, 1), _goal(2, 2))
    )
    await _refresh(hass, entry)
    assert mock_api["get_match_detail"].await_count == 2

    coordinator = entry.runtime_data.coordinator
    assert coordinator.last_update_success, repr(coordinator.last_exception)
    assert coordinator.data.live_match is not None, "ingen live-match i data"
    assert coordinator.data.live_attributes.get("last_goal"), (
        f"matchdetaljer saknas i data: {coordinator.data.live_attributes}"
    )
    assert [(e.data["type"], e.data["player"]) for e in events] == [
        ("goal", "Spelare Test"),
        ("assist", "Spelare Assist"),
    ]
    assert events[0].data["score"] == "2 – 0"
    # Eventen säger vilken post de kommer från.
    assert events[0].data["entry_id"] == entry.entry_id
    assert events[0].data["name"] == "Testhallen"
    # Händelseentiteten visar senaste händelsen.
    state = hass.states.get("event.testhallen_match_events")
    assert state is not None
    assert state.attributes["event_type"] == "assist"
    assert state.attributes["player"] == "Spelare Assist"


async def test_slutsignal_och_flyttad_match(
    hass: HomeAssistant, entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    live = make_match(status=MatchStatus.IN_PROGRESS, home_score=1, away_score=0)
    later = make_match(match_id=2)
    mock_api["get_venue_matches"].return_value = [live, later]
    events = async_capture_events(hass, EVENT_MATCH_EVENT)
    changes = async_capture_events(hass, EVENT_MATCH_CHANGED)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    mock_api["get_venue_matches"].return_value = [
        replace(live, status=MatchStatus.FINISHED),
        replace(later, venue="Annan hall"),
    ]
    await _refresh(hass, entry)

    assert [e.data["type"] for e in events] == ["match_ended"]
    assert [(c.data["change"], c.data["new"]) for c in changes] == [
        ("venue", "Annan hall")
    ]
    assert changes[0].data["name"] == "Testhallen"
    state = hass.states.get("event.testhallen_match_events")
    assert state.attributes["event_type"] == "match_changed"


async def test_lag_tabell_spelare_och_senaste_resultat(
    hass: HomeAssistant, mock_api: dict[str, AsyncMock]
) -> None:
    mock_api["get_team_matches"].return_value = [
        make_match(
            status=MatchStatus.FINISHED,
            dt=dt_util.utcnow() - timedelta(days=1),
            home_score=4,
            away_score=2,
            home_team_id=111111,
            away_team_id=222222,
        )
    ]
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="team_111111",
        title="Testlag A",
        data={CONF_TYPE: "team", CONF_OBJECT_ID: 111111, CONF_OBJECT_NAME: "Testlag A"},
        options={CONF_PLAYERS: [333333]},
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert (
        hass.states.get("sensor.testlag_a_last_result").state
        == "Testlag A 4 – 2 Testlag B"
    )
    last = hass.states.get("sensor.testlag_a_last_result")
    assert last.attributes["outcome"] == "win"
    # Senaste utfall är avstängd som standard.
    assert hass.states.get("sensor.testlag_a_last_outcome") is None
    outcome = er.async_get(hass).async_get("sensor.testlag_a_last_outcome")
    assert outcome is not None
    assert outcome.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    standings = hass.states.get("sensor.testlag_a_standings_testserien")
    assert standings.state == "1"
    assert standings.attributes["points"] == 9
    squad = hass.states.get("sensor.testlag_a_squad")
    assert squad.state == "2"
    assert squad.attributes["players"][0] == {
        "name": "Spelare Test",
        "number": 7,
        "position": "Center",
        "captain": True,
        "matches": 3,
        "goals": 4,
        "assists": 2,
        "points": 6,
    }
    assert squad.attributes["leaders"] == [
        {"name": "Ledare Test", "role": "Huvudtränare"}
    ]
    player = hass.states.get("sensor.testlag_a_spelare_test")
    assert player.state == "6"
    assert player.attributes["goals"] == 4


async def test_ny_tavling_ger_ny_tabellsensor(
    hass: HomeAssistant, mock_api: dict[str, AsyncMock]
) -> None:
    def table(competition_id: int, name: str) -> Standings:
        row = StandingsRow(111111, "Testlag A", 1, 3, 1, 1, 0, 0, 2, 1, 1)
        return Standings(competition_id, name, (row,))

    mock_api["get_standings"].side_effect = table
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="team_111111",
        title="Testlag A",
        data={CONF_TYPE: "team", CONF_OBJECT_ID: 111111, CONF_OBJECT_NAME: "Testlag A"},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.testlag_a_standings_testserien") is not None

    mock_api["team_info"].return_value = TeamInfo(
        competitions={900001: "Testserien", 900002: "Testcupen"}
    )
    coordinator = entry.runtime_data.coordinator
    coordinator._slow_fetched_at = None  # tvinga hämtning av tabeller
    await _refresh(hass, entry)

    assert hass.states.get("sensor.testlag_a_standings_testcupen") is not None


async def test_handelser_avstangda_hamtar_inga_detaljer(
    hass: HomeAssistant, mock_api: dict[str, AsyncMock]
) -> None:
    mock_api["get_venue_matches"].return_value = [
        make_match(status=MatchStatus.IN_PROGRESS, home_score=1, away_score=0)
    ]
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="venue_222222",
        title="Testhallen",
        data={
            CONF_TYPE: "venue",
            CONF_OBJECT_ID: 222222,
            CONF_OBJECT_NAME: "Testhallen",
        },
        options={CONF_EVENTS: False},
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert mock_api["get_match_detail"].await_count == 0
