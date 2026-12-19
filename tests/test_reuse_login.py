"""The add-team dialog reuses a running login instead of logging in again.

Runs with pytest, or directly with: python3 tests/test_reuse_login.py
"""

from __future__ import annotations

import asyncio
import importlib
import pathlib
import sys
from types import SimpleNamespace

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import conftest  # noqa: F401  (stubs for standalone runs)
import test_config_flow_naming

cf = test_config_flow_naming.cf
wc = importlib.import_module("svenskalag.web_client")

TEAM = "exempelklubb-fotboll-fotbollf2016"
OTHER = "exempelklubb-fotboll-fotbollp2014"


class _Client(wc.SvenskalagWebClient):
    def __init__(self, logged_in: bool) -> None:
        super().__init__(None, "www.exempelklubb.se", TEAM, "u", "p")  # type: ignore[arg-type]
        self._logged_in = logged_in
        self.asked = 0

    async def async_get_club_teams(self):
        self.asked += 1
        return [
            {"slug": TEAM, "name": "Fotboll F2016"},
            {"slug": OTHER, "name": "Fotboll P2014"},
        ]


def test_running_logged_in_client_is_found():
    client = _Client(logged_in=True)
    assert cf._running_client(_Entry(client)) is client


def test_client_without_login_is_not_used():
    assert cf._running_client(_Entry(_Client(logged_in=False))) is None


def test_entry_not_loaded_has_no_client():
    assert cf._running_client(SimpleNamespace()) is None
    assert cf._running_client(SimpleNamespace(runtime_data=None)) is None


def test_team_list_comes_from_the_running_login():
    client = _Client(logged_in=True)
    entry = _Entry(client)
    flow = cf.SvenskalagTeamSubentryFlow()

    async def fail(*args, **kwargs):
        raise AssertionError("logged in again")

    original = cf._async_fetch_club_teams
    cf._async_fetch_club_teams = fail
    try:
        teams = asyncio.run(flow._async_available_teams(entry, {TEAM}))
    finally:
        cf._async_fetch_club_teams = original
    assert teams == [{"slug": OTHER, "name": "Fotboll P2014"}]
    assert client.asked == 1


def test_falls_back_to_a_new_login_without_a_running_client():
    entry = _Entry()
    flow = cf.SvenskalagTeamSubentryFlow()
    calls: list[str] = []

    async def fetch(domain, team, username, password):
        calls.append(team)
        return [{"slug": OTHER, "name": "Fotboll P2014"}]

    original = cf._async_fetch_club_teams
    cf._async_fetch_club_teams = fetch
    try:
        teams = asyncio.run(flow._async_available_teams(entry, {TEAM}))
    finally:
        cf._async_fetch_club_teams = original
    assert calls == [TEAM]
    assert teams == [{"slug": OTHER, "name": "Fotboll P2014"}]


class _Entry(SimpleNamespace):
    def __init__(self, *clients) -> None:
        super().__init__(
            runtime_data={
                f"sub{i}": SimpleNamespace(api=c) for i, c in enumerate(clients)
            },
            data={
                cf.CONF_DOMAIN: "www.exempelklubb.se",
                cf.CONF_USERNAME: "u",
                cf.CONF_PASSWORD: "p",
            },
        )


if __name__ == "__main__":
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"PASS {name}")
    print("All tests passed")
