"""Tests for _has_schedule_within in web_client.py.

Runs with pytest, or directly with: python3 tests/test_detail_lookahead.py
Home Assistant and aiohttp are stubbed if they are not installed, so the
function can be tested on its own. All activity/series ids below are
invented, not real data.
"""

from __future__ import annotations

import pathlib
import sys
import types
from datetime import UTC, datetime, timedelta

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG_DIR = ROOT / "custom_components" / "svenskalag"


def _load_web_client():
    try:
        import homeassistant.util.dt  # noqa: F401
    except ImportError:
        ha = types.ModuleType("homeassistant")
        util = types.ModuleType("homeassistant.util")
        dt = types.ModuleType("homeassistant.util.dt")
        dt.now = lambda: None
        dt.get_default_time_zone = lambda: None
        dt.parse_datetime = lambda value: None
        util.dt = dt
        sys.modules.update(
            {
                "homeassistant": ha,
                "homeassistant.util": util,
                "homeassistant.util.dt": dt,
            }
        )
    try:
        import aiohttp
    except ImportError:
        aiohttp = types.ModuleType("aiohttp")
        aiohttp.ClientError = type("ClientError", (Exception,), {})
        aiohttp.ClientSession = object
        aiohttp.ClientTimeout = lambda **kwargs: None
        aiohttp.CookieJar = object
        sys.modules["aiohttp"] = aiohttp

    # Load the package without running its __init__.py (which needs Home Assistant).
    pkg = types.ModuleType("svenskalag")
    pkg.__path__ = [str(PKG_DIR)]
    sys.modules.setdefault("svenskalag", pkg)
    from svenskalag import web_client

    return web_client


wc = _load_web_client()

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


def _schedule(days_from_now: float) -> dict:
    when = NOW + timedelta(days=days_from_now)
    return {"id": 1, "scheduleDate": when.isoformat()}


def test_no_schedules_is_false():
    assert wc._has_schedule_within([], NOW, UTC) is False


def test_occurrence_tomorrow_is_true():
    assert wc._has_schedule_within([_schedule(1)], NOW, UTC) is True


def test_occurrence_just_inside_the_window_is_true():
    # DETAIL_LOOKAHEAD_DAYS is 28; a hair under that should still count.
    assert (
        wc._has_schedule_within([_schedule(wc.DETAIL_LOOKAHEAD_DAYS - 0.01)], NOW, UTC)
        is True
    )


def test_occurrence_just_outside_the_window_is_false():
    assert (
        wc._has_schedule_within([_schedule(wc.DETAIL_LOOKAHEAD_DAYS + 1)], NOW, UTC)
        is False
    )


def test_far_future_series_is_false():
    assert wc._has_schedule_within([_schedule(90)], NOW, UTC) is False


def test_one_near_occurrence_among_many_far_ones_is_true():
    schedules = [_schedule(60), _schedule(90), _schedule(5), _schedule(120)]
    assert wc._has_schedule_within(schedules, NOW, UTC) is True


def test_missing_schedule_date_is_ignored():
    assert wc._has_schedule_within([{"id": 1}], NOW, UTC) is False


def test_past_occurrence_counts_too():
    # The function only answers "is it worth an invite-info request", not
    # whether the occurrence is upcoming; a past date is still "within".
    assert wc._has_schedule_within([_schedule(-5)], NOW, UTC) is True


if __name__ == "__main__":
    failures = 0
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            try:
                func()
                print(f"PASS {name}")
            except AssertionError:
                failures += 1
                print(f"FAIL {name}")
    if failures:
        raise SystemExit(f"{failures} test(s) failed")
    print("All tests passed")
