"""Tests for the team stats table parser (statistik/lag) in web_client.py.

Runs with pytest, or directly with: python3 tests/test_team_stats.py
All test data below is invented; it does not come from any real capture.
"""

from __future__ import annotations

import pathlib
import sys
import types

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

    pkg = types.ModuleType("svenskalag")
    pkg.__path__ = [str(PKG_DIR)]
    sys.modules.setdefault("svenskalag", pkg)
    from svenskalag import web_client

    return web_client


wc = _load_web_client()

# Invented stand-in for the "Lagstatistik" table on .../statistik/lag.
# Structure mirrors the real page (Bootstrap table, one row per season,
# newest first), but every team/series name and number here is made up.
TABLE_WITH_TWO_SEASONS = """
<table class="table table-stats m-t-20 table-default table-fixed">
    <thead>
        <tr>
            <th width="55%"><b>Säsong</b></th>
            <th><b>M</b></th>
            <th class="hidden-sm"><b>V</b></th>
            <th class="hidden-sm"><b>O</b></th>
            <th class="hidden-sm"><b>F</b></th>
            <th align="center" class="hidden-sm"><b>VÖ</b></th>
            <th><b>+/-</b></th>
            <th><b>P</b></th>
        </tr>
    </thead>
    <tbody>
        <tr>
            <td width="55%" class="text-narrow"><small class="label label-info label-sm">2026</small> Testserien A</td>
            <td>12</td>
            <td class="hidden-sm">8</td>
            <td class="hidden-sm">1</td>
            <td class="hidden-sm">3</td>
            <td class="hidden-sm">2</td>
            <td>34-21</td>
            <td>19</td>
        </tr>
        <tr>
            <td width="55%" class="text-narrow"><small class="label label-info label-sm">2025</small> Testserien B</td>
            <td>0</td>
            <td class="hidden-sm">0</td>
            <td class="hidden-sm">0</td>
            <td class="hidden-sm">0</td>
            <td class="hidden-sm">0</td>
            <td>0-0</td>
            <td>-</td>
        </tr>
    </tbody>
</table>
"""


def test_parses_every_season_row():
    result = wc._parse_team_stats(TABLE_WITH_TWO_SEASONS)
    assert result is not None
    assert len(result) == 2


def test_current_season_is_first_and_fully_parsed():
    result = wc._parse_team_stats(TABLE_WITH_TWO_SEASONS)
    current = result[0]
    assert current == {
        "season": "2026 Testserien A",
        "played": 12,
        "wins": 8,
        "draws": 1,
        "losses": 3,
        "overtime_wins": 2,
        "goal_diff": "34-21",
        "points": 19,
    }


def test_dash_points_before_the_season_has_started_is_none():
    result = wc._parse_team_stats(TABLE_WITH_TWO_SEASONS)
    assert result[1]["points"] is None


def test_no_table_returns_none():
    assert wc._parse_team_stats("<p>Ingen statistik</p>") is None


def test_season_label_tag_is_stripped_to_plain_text():
    result = wc._parse_team_stats(TABLE_WITH_TWO_SEASONS)
    for season in result:
        assert "<" not in season["season"]


if __name__ == "__main__":
    failures = 0
    tests = [
        (n, f)
        for n, f in sorted(globals().items())
        if n.startswith("test_") and callable(f)
    ]
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except AssertionError as err:
            failures += 1
            print(f"FAIL {name}: {err!r}")
    print(f"\n{len(tests) - failures}/{len(tests)} passed")
    sys.exit(1 if failures else 0)
