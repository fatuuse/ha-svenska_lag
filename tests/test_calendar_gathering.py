"""Tests for the separate "samling" (gathering) calendar event in calendar.py.

Runs with pytest, or directly with: python3 tests/test_calendar_gathering.py
Home Assistant is stubbed, since the real package is not installed in this
test environment. The `.entity` module is stubbed too, so importing
calendar.py does not pull in the coordinator/api/web_client chain.
"""

from __future__ import annotations

import pathlib
import sys
import types
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG_DIR = ROOT / "custom_components" / "svenskalag"


def _install_ha_stubs() -> types.ModuleType:
    """Install just enough of homeassistant to import calendar.py standalone.

    Returns the stub homeassistant.util.dt module, so tests can monkeypatch
    `now()` to control which event is "current".
    """
    if "homeassistant.components.calendar" in sys.modules:
        return sys.modules["homeassistant.util.dt"]

    ha = types.ModuleType("homeassistant")

    components = types.ModuleType("homeassistant.components")
    calendar_component = types.ModuleType("homeassistant.components.calendar")

    class CalendarEntity:
        pass

    class CalendarEvent:
        def __init__(self, *, summary, start, end, location=None, description=None):
            self.summary = summary
            self.start = start
            self.end = end
            self.location = location
            self.description = description

    calendar_component.CalendarEntity = CalendarEntity
    calendar_component.CalendarEvent = CalendarEvent

    config_entries = types.ModuleType("homeassistant.config_entries")

    class ConfigEntry:
        pass

    config_entries.ConfigEntry = ConfigEntry

    core = types.ModuleType("homeassistant.core")

    class HomeAssistant:
        pass

    core.HomeAssistant = HomeAssistant

    helpers = types.ModuleType("homeassistant.helpers")
    entity_mod = types.ModuleType("homeassistant.helpers.entity")

    @dataclass(frozen=True, kw_only=True)
    class EntityDescription:
        # Like the real class: a frozen dataclass that subclasses can extend.
        key: str
        translation_key: str | None = None
        device_class: str | None = None
        entity_registry_enabled_default: bool = True

    entity_mod.EntityDescription = EntityDescription

    entity_platform = types.ModuleType("homeassistant.helpers.entity_platform")
    entity_platform.AddEntitiesCallback = object

    util = types.ModuleType("homeassistant.util")
    dt_util = types.ModuleType("homeassistant.util.dt")
    dt_util.now = lambda: datetime.now(UTC)
    dt_util.as_local = lambda value: value

    sys.modules.update(
        {
            "homeassistant": ha,
            "homeassistant.components": components,
            "homeassistant.components.calendar": calendar_component,
            "homeassistant.config_entries": config_entries,
            "homeassistant.core": core,
            "homeassistant.helpers": helpers,
            "homeassistant.helpers.entity": entity_mod,
            "homeassistant.helpers.entity_platform": entity_platform,
            "homeassistant.util": util,
            "homeassistant.util.dt": dt_util,
        }
    )
    return dt_util


def _load_calendar():
    dt_util = _install_ha_stubs()

    # Load the module without running the package's __init__.py or the real
    # .entity module (which pulls in coordinator/api/web_client).
    pkg = types.ModuleType("svenskalag")
    pkg.__path__ = [str(PKG_DIR)]
    sys.modules.setdefault("svenskalag", pkg)

    entity_mod = types.ModuleType("svenskalag.entity")

    class SvenskalagEntity:
        def __init__(self, coordinator, description):
            self.coordinator = coordinator
            self.entity_description = description

    entity_mod.SvenskalagEntity = SvenskalagEntity
    sys.modules["svenskalag.entity"] = entity_mod

    from svenskalag import calendar

    return calendar, dt_util


cal, dt_util = _load_calendar()


def _activity(**overrides) -> dict:
    start = overrides.pop("start", datetime(2026, 12, 1, 18, 0, tzinfo=UTC))
    end = overrides.pop("end", start + timedelta(hours=1) if start else None)
    base = {
        "id": 1,
        "title": "Träning",
        "type": "Träning",
        "team": "P2015",
        "is_game": False,
        "opponent": None,
        "is_home": None,
        "start": start,
        "end": end,
        "location": "Exempelvallen",
        "gathering_at": None,
        "gathering_location": None,
        "cancelled": False,
        "postponed": False,
        "reply_deadline": None,
        "withdraw_deadline": None,
        "attending": None,
        "replied_at": None,
        "invited_at": None,
        "planned_invite_at": None,
        "recipients": None,
        "invitation_message": None,
        "type_id": None,
        "team_id": None,
        "reply_comment": None,
        "reply_url": None,
        "web_url": None,
        "attending_count": None,
        "attending_leaders": None,
        "attending_players": None,
        "member_replies": None,
    }
    base.update(overrides)
    return base


# --- _gathering_event -----------------------------------------------------


def test_calendar_description_has_initial_color():
    # Newer Home Assistant reads this when the calendar is registered.
    assert cal.ACTIVITIES.initial_color is None


def test_own_team_is_left_out_of_the_description():
    activity = _activity(team="exempelklubb-innebandy-p2015")
    own = cal._to_event(activity, "exempelklubb-innebandy-p2015")
    assert "Lag:" not in (own.description or "")
    other = cal._to_event(activity, "exempelklubb-innebandy-p2014")
    assert "Lag: exempelklubb-innebandy-p2015" in (other.description or "")


def test_gathering_line_only_when_before_start():
    start = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
    same = cal._to_event(_activity(start=start, gathering_at=start))
    assert "Samling:" not in (same.description or "")
    earlier = cal._to_event(
        _activity(start=start, gathering_at=start - timedelta(minutes=30))
    )
    assert "Samling: 17:30" in (earlier.description or "")


def test_invitation_date_is_numeric():
    activity = _activity(
        invited_at=datetime(2026, 12, 14, 20, 59, tzinfo=UTC), recipients=26
    )
    description = cal._to_event(activity).description or ""
    assert "Kallelse skickad 14/12 20:59 till 26 st" in description


def test_cancelled_prefix_not_repeated_for_placeholders():
    placeholder = cal._to_event(
        _activity(title="Sportlov - inget scoutmöte", cancelled=True)
    )
    assert placeholder.summary == "Sportlov - inget scoutmöte"
    cancelled = cal._to_event(_activity(title="Scoutmöte", cancelled=True))
    assert cancelled.summary == "[Inställd] Scoutmöte"


def test_gathering_event_created_when_before_start():
    start = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
    gathering_at = start - timedelta(minutes=30)
    activity = _activity(start=start, gathering_at=gathering_at)

    event = cal._gathering_event(activity)

    assert event is not None
    assert event.summary == "Samling: Träning"
    assert event.start == gathering_at
    assert event.end == start


def test_gathering_event_none_when_missing():
    activity = _activity(gathering_at=None)
    assert cal._gathering_event(activity) is None


def test_gathering_event_none_when_not_before_start():
    start = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
    activity = _activity(start=start, gathering_at=start)
    assert cal._gathering_event(activity) is None


def test_gathering_event_none_when_cancelled():
    start = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
    activity = _activity(
        start=start, gathering_at=start - timedelta(minutes=30), cancelled=True
    )
    assert cal._gathering_event(activity) is None


def test_gathering_event_none_when_postponed():
    start = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
    activity = _activity(
        start=start, gathering_at=start - timedelta(minutes=30), postponed=True
    )
    assert cal._gathering_event(activity) is None


def test_gathering_event_uses_gathering_location():
    start = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
    activity = _activity(
        start=start,
        gathering_at=start - timedelta(minutes=30),
        gathering_location="Omklädningsrum 2",
        location="Exempelvallen",
    )
    event = cal._gathering_event(activity)
    assert event.location == "Omklädningsrum 2"


# --- _activity_events -------------------------------------------------------


def test_activity_events_includes_gathering_and_main_event():
    start = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
    activity = _activity(start=start, gathering_at=start - timedelta(minutes=30))

    events = cal._activity_events(activity)

    assert len(events) == 2
    assert events[0].summary == "Samling: Träning"
    assert events[1].summary == "Träning"


def test_activity_events_only_main_without_gathering():
    activity = _activity(gathering_at=None)
    events = cal._activity_events(activity)
    assert len(events) == 1
    assert events[0].summary == "Träning"


# --- SvenskalagCalendar.async_get_events ------------------------------------


class _FakeData:
    def __init__(self, activities):
        self.activities = activities


class _FakeCoordinator:
    def __init__(self, activities, team_slug=None):
        self.data = _FakeData(activities)
        self.team_slug = team_slug


def _make_calendar(activities):
    coordinator = _FakeCoordinator(activities)
    return cal.SvenskalagCalendar(coordinator, cal.ACTIVITIES)


def test_async_get_events_returns_both_events_in_range():
    import asyncio

    start = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
    activity = _activity(start=start, gathering_at=start - timedelta(minutes=30))
    entity = _make_calendar([activity])

    events = asyncio.run(
        entity.async_get_events(
            None,
            datetime(2026, 12, 1, 0, 0, tzinfo=UTC),
            datetime(2026, 12, 2, 0, 0, tzinfo=UTC),
        )
    )

    summaries = {event.summary for event in events}
    assert summaries == {"Samling: Träning", "Träning"}


def test_async_get_events_includes_events_overlapping_the_range():
    import asyncio

    # Gathering starts the evening before and runs into the asked day.
    start = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    activity = _activity(start=start, gathering_at=start - timedelta(hours=16))
    entity = _make_calendar([activity])

    events = asyncio.run(
        entity.async_get_events(
            None,
            datetime(2026, 12, 1, 0, 0, tzinfo=UTC),
            datetime(2026, 12, 2, 0, 0, tzinfo=UTC),
        )
    )

    summaries = {event.summary for event in events}
    assert summaries == {"Träning", "Samling: Träning"}


def test_async_get_events_excludes_events_outside_the_range():
    import asyncio

    start = datetime(2026, 12, 3, 18, 0, tzinfo=UTC)
    entity = _make_calendar([_activity(start=start)])
    events = asyncio.run(
        entity.async_get_events(
            None,
            datetime(2026, 12, 1, 0, 0, tzinfo=UTC),
            datetime(2026, 12, 2, 0, 0, tzinfo=UTC),
        )
    )
    assert events == []


def test_missing_end_gets_a_default_length():
    start = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
    event = cal._to_event(_activity(start=start, end=None))
    assert event.end == start + cal.DEFAULT_EVENT_DURATION
    same = cal._to_event(_activity(start=start, end=start))
    assert same.end > same.start


def test_activity_without_start_is_skipped_by_the_event_property():
    entity = _make_calendar(
        [_activity(start=None, end=datetime(2099, 1, 1, tzinfo=UTC))]
    )
    assert entity.event is None


# --- SvenskalagCalendar.event ------------------------------------------------


def test_event_property_returns_gathering_during_gathering_window():
    start = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
    gathering_at = start - timedelta(minutes=30)
    activity = _activity(start=start, gathering_at=gathering_at)
    entity = _make_calendar([activity])

    dt_util.now = lambda: gathering_at + timedelta(minutes=5)
    try:
        event = entity.event
    finally:
        dt_util.now = lambda: datetime.now(UTC)

    assert event is not None
    assert event.summary == "Samling: Träning"


def test_event_property_returns_match_after_gathering_ends():
    start = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
    gathering_at = start - timedelta(minutes=30)
    activity = _activity(start=start, gathering_at=gathering_at)
    entity = _make_calendar([activity])

    dt_util.now = lambda: start + timedelta(minutes=5)
    try:
        event = entity.event
    finally:
        dt_util.now = lambda: datetime.now(UTC)

    assert event is not None
    assert event.summary == "Träning"


_TESTS = [
    test_cancelled_prefix_not_repeated_for_placeholders,
    test_own_team_is_left_out_of_the_description,
    test_gathering_line_only_when_before_start,
    test_invitation_date_is_numeric,
    test_calendar_description_has_initial_color,
    test_gathering_event_created_when_before_start,
    test_gathering_event_none_when_missing,
    test_gathering_event_none_when_not_before_start,
    test_gathering_event_none_when_cancelled,
    test_gathering_event_none_when_postponed,
    test_gathering_event_uses_gathering_location,
    test_activity_events_includes_gathering_and_main_event,
    test_activity_events_only_main_without_gathering,
    test_async_get_events_returns_both_events_in_range,
    test_async_get_events_includes_events_overlapping_the_range,
    test_async_get_events_excludes_events_outside_the_range,
    test_missing_end_gets_a_default_length,
    test_activity_without_start_is_skipped_by_the_event_property,
    test_event_property_returns_gathering_during_gathering_window,
    test_event_property_returns_match_after_gathering_ends,
]


def _run() -> None:
    failures = 0
    for test in _TESTS:
        try:
            test()
        except AssertionError as err:
            failures += 1
            print(f"FAIL {test.__name__}: {err}")
        else:
            print(f"PASS {test.__name__}")
    total = len(_TESTS)
    print(f"\n{total - failures}/{total} passed")
    if failures:
        sys.exit(1)


if __name__ == "__main__":
    _run()
