"""Tests for when the coordinator refreshes next, and for the edit page cache.

Runs with pytest, or directly with: python3 tests/test_refresh_schedule.py
Relies on the shared Home Assistant stubs installed by conftest.py.
All ids below are invented.
"""

from __future__ import annotations

import pathlib
import sys
import types
from datetime import UTC, datetime, timedelta

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG_DIR = ROOT / "custom_components" / "svenskalag"

if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "tests"))
    import conftest  # noqa: F401  (installs the stubs as a side effect)

pkg = types.ModuleType("svenskalag")
pkg.__path__ = [str(PKG_DIR)]
sys.modules.setdefault("svenskalag", pkg)

from svenskalag import coordinator as co
from svenskalag import web_client as wc

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
NORMAL = timedelta(hours=12)
DELAY = co.BOUNDARY_DELAY


def _activity(start: timedelta, end: timedelta | None = None, cancelled=False):
    return {
        "start": NOW + start,
        "end": NOW + end if end is not None else None,
        "cancelled": cancelled,
    }


# --- next_refresh_delay ------------------------------------------------------


def test_no_activities_uses_the_normal_interval():
    assert co.next_refresh_delay([], NOW, NORMAL) == NORMAL


def test_far_activity_uses_the_normal_interval():
    acts = [_activity(timedelta(days=2), timedelta(days=2, hours=1))]
    assert co.next_refresh_delay(acts, NOW, NORMAL) == NORMAL


PRE = co.PRE_START_REFRESH


def test_refreshes_an_hour_before_the_next_start():
    acts = [_activity(timedelta(hours=3), timedelta(hours=4))]
    assert co.next_refresh_delay(acts, NOW, NORMAL) == timedelta(hours=3) - PRE + DELAY


def test_refreshes_just_after_the_start_once_the_hour_before_has_passed():
    acts = [_activity(timedelta(minutes=30), timedelta(hours=2))]
    assert co.next_refresh_delay(acts, NOW, NORMAL) == timedelta(minutes=30) + DELAY


def test_refreshes_just_after_the_end_of_a_running_activity():
    acts = [_activity(timedelta(minutes=-30), timedelta(minutes=45))]
    assert co.next_refresh_delay(acts, NOW, NORMAL) == timedelta(minutes=45) + DELAY


def test_finished_activity_is_ignored():
    acts = [_activity(timedelta(hours=-3), timedelta(hours=-2))]
    assert co.next_refresh_delay(acts, NOW, NORMAL) == NORMAL


def test_cancelled_activity_is_ignored():
    acts = [_activity(timedelta(hours=1), timedelta(hours=2), cancelled=True)]
    assert co.next_refresh_delay(acts, NOW, NORMAL) == NORMAL


def test_activity_without_end_uses_its_start_once():
    acts = [_activity(timedelta(minutes=30))]
    assert co.next_refresh_delay(acts, NOW, NORMAL) == timedelta(minutes=30) + DELAY
    # Just after the start nothing else is left for it.
    later = NOW + timedelta(minutes=32)
    assert co.next_refresh_delay(acts, later, NORMAL) == NORMAL


def test_earliest_boundary_wins():
    acts = [
        _activity(timedelta(hours=5), timedelta(hours=6)),
        _activity(timedelta(hours=2), timedelta(hours=3)),
    ]
    assert co.next_refresh_delay(acts, NOW, NORMAL) == timedelta(hours=2) - PRE + DELAY


def test_refresh_right_at_the_start_moves_on_to_the_end():
    # The refresh scheduled for start + DELAY runs; the next one is the end.
    acts = [_activity(timedelta(minutes=-1), timedelta(minutes=89))]
    now = NOW + timedelta(seconds=1)
    assert co.next_refresh_delay(acts, now, NORMAL) == (
        timedelta(minutes=89) + DELAY - timedelta(seconds=1)
    )


# --- attendance/invites: once a day plus refresh points ----------------------

START = NOW + timedelta(hours=5)
END = START + timedelta(minutes=90)
POINTS = wc._refresh_points(START, END)


def test_never_read_is_due():
    assert wc._is_due(None, NOW, POINTS) is True


def test_read_this_morning_is_not_due_yet():
    assert wc._is_due(NOW - timedelta(hours=3), NOW, POINTS) is False


def test_read_a_day_ago_is_due():
    assert wc._is_due(NOW - wc.DETAIL_MAX_AGE, NOW, POINTS) is True


def test_due_once_at_each_refresh_point():
    read = NOW - timedelta(hours=3)
    for point in POINTS:
        just_after = point + timedelta(minutes=1)
        assert wc._is_due(read, just_after, POINTS) is True
        read = just_after
        # Read at that point: not due again until the next one.
        assert wc._is_due(read, just_after + timedelta(minutes=5), POINTS) is False


def test_refresh_points_are_an_hour_before_start_and_end():
    assert POINTS == [START - timedelta(hours=1), START, END]


# --- person key API fields -----------------------------------------------------


def test_withdraw_deadline_is_read_from_the_api():
    raw = {
        "id": 1,
        "title": "Träning",
        "startsAt": "2027-01-10T17:00:00+01:00",
        "endsAt": "2027-01-10T18:00:00+01:00",
        "replyDeadline": "2027-01-10T12:00:00+01:00",
        "withdrawDeadline": "2027-01-09T23:59:00+01:00",
    }
    original = co.dt_util.parse_datetime
    co.dt_util.parse_datetime = datetime.fromisoformat  # the stub returns None
    try:
        activity = co._normalize(raw)
    finally:
        co.dt_util.parse_datetime = original
    assert activity["withdraw_deadline"] is not None
    assert activity["withdraw_deadline"].isoformat().startswith("2027-01-09T23:59")


def test_missing_withdraw_deadline_is_none():
    activity = co._normalize({"id": 2, "startsAt": "2027-01-10T17:00:00+01:00"})
    assert activity["withdraw_deadline"] is None


# --- edit page cache ---------------------------------------------------------


def _client():
    client = wc.SvenskalagWebClient(None, "www.exempelklubb.se", "lag", "u", "p")  # type: ignore[arg-type]
    return client


def _schedules(days_from_now: float):
    when = NOW + timedelta(days=days_from_now)
    return [{"id": 1, "scheduleDate": when.isoformat()}]


def test_uncached_page_is_fetched():
    assert _client()._cached_page("/lag/aktivitet/1/x", NOW, UTC) is None


def test_near_page_is_reused_for_less_than_a_day():
    client = _client()
    client._page_cache["u"] = (NOW - timedelta(hours=23), {}, _schedules(3))
    assert client._cached_page("u", NOW, UTC) is not None


def test_near_page_is_refetched_after_a_day():
    client = _client()
    client._page_cache["u"] = (NOW - timedelta(days=1), {}, _schedules(3))
    assert client._cached_page("u", NOW, UTC) is None


def test_far_page_is_reused_for_most_of_a_week():
    client = _client()
    client._page_cache["u"] = (NOW - timedelta(days=6), {}, _schedules(20))
    assert client._cached_page("u", NOW, UTC) is not None


def test_far_page_is_refetched_after_a_week():
    client = _client()
    client._page_cache["u"] = (NOW - timedelta(days=7), {}, _schedules(20))
    assert client._cached_page("u", NOW, UTC) is None


def test_far_page_becomes_daily_once_it_comes_within_a_week():
    # Fetched 2 days ago when it was 9 days out; now 7 days out -> near.
    client = _client()
    client._page_cache["u"] = (NOW - timedelta(days=2), {}, _schedules(6.5))
    assert client._cached_page("u", NOW, UTC) is None


# --- Mina sidor > Kallelser shared between a login's teams ------------------

_INVITES = '<div class="cp-submenu"><a href="?userid=1">Till mig (2)</a></div>'


class _InvitesClient(wc.SvenskalagWebClient):
    def __init__(self, slug, shared, fetches, fail=False):
        super().__init__(None, "www.exempelklubb.se", slug, "u", "p", shared)  # type: ignore[arg-type]
        self._fetches = fetches
        self._fail = fail

    async def _fetch(self, url, post_data=None):
        self._fetches.append(url)
        if self._fail:
            raise wc.SvenskalagError("nere")
        return url, _INVITES


def _run_invites(*clients, now=NOW):
    import asyncio

    wc.dt_util.now = lambda: now

    async def go():
        return [await client._async_pending_invites() for client in clients]

    return asyncio.run(go())


def test_second_team_reuses_the_first_teams_invitations_page():
    shared, fetches = wc.SharedAccountData(), []
    a = _InvitesClient("lag-a", shared, fetches)
    b = _InvitesClient("lag-b", shared, fetches)
    assert _run_invites(a, b) == [{"Till mig": 2}, {"Till mig": 2}]
    assert len(fetches) == 1


def test_invitations_page_is_fetched_again_when_old():
    shared, fetches = wc.SharedAccountData(), []
    a = _InvitesClient("lag-a", shared, fetches)
    _run_invites(a)
    _run_invites(a, now=NOW + wc.SHARED_PAGE_MAX_AGE)
    assert len(fetches) == 2


def test_failed_fetch_is_not_shared():
    shared, fetches = wc.SharedAccountData(), []
    a = _InvitesClient("lag-a", shared, fetches, fail=True)
    b = _InvitesClient("lag-b", shared, fetches)
    assert _run_invites(a, b) == [None, {"Till mig": 2}]
    assert len(fetches) == 2


def test_past_page_is_reused_for_a_week_not_refetched_daily():
    # A December activity that already happened, still on this month's calendar.
    client = _client()
    client._page_cache["u"] = (NOW - timedelta(days=2), {}, _schedules(-10))
    assert client._cached_page("u", NOW, UTC) is not None
    client._page_cache["u"] = (NOW - timedelta(days=7), {}, _schedules(-10))
    assert client._cached_page("u", NOW, UTC) is None


def test_activity_from_today_is_still_near():
    client = _client()
    client._page_cache["u"] = (NOW - timedelta(days=1), {}, _schedules(-0.2))
    assert client._cached_page("u", NOW, UTC) is None


if __name__ == "__main__":
    failures = 0
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            try:
                func()
                print(f"PASS {name}")
            except AssertionError as err:
                failures += 1
                print(f"FAIL {name}: {err}")
    if failures:
        raise SystemExit(f"{failures} test(s) failed")
    print("All tests passed")
