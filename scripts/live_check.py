"""Check the public Svenskalag pages the integration depends on.

No login and no secrets. Uses the integration's own parsers, so a change on
the site that would break the integration also fails here:

1. The club search (www.svenskalag.se/sok/__data.json) answers and parses.
2. A club page found by the search lists its teams.
3. A team's calendar month page shows the sport and the activity type filter,
   and the calendar rows parse.
4. Without a session the pages do not look logged in, so the login check
   still tells the two apart.

Run: python scripts/live_check.py   (needs aiohttp, Python 3.11+)
Exit code 0 when everything passes, 1 otherwise.
"""

from __future__ import annotations

import asyncio
import importlib
import sys
import types
from datetime import datetime, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo

import aiohttp

PKG_DIR = Path(__file__).resolve().parents[1] / "custom_components" / "svenskalag"
SEARCH_QUERIES = ("fotboll", "innebandy", "IF")
MAX_TEAMS_TRIED = 5
TIMEOUT = aiohttp.ClientTimeout(total=30)
USER_AGENT = "svenskalag-ha-live-check"
CLUB_HOST = "www.svenskalag.se"  # clubs without a domain of their own
TRAINING_TYPE = 1


def _load_package() -> types.ModuleType:
    """Import the integration's web client without Home Assistant.

    Only homeassistant.util.dt is used by the modules loaded here, so a small
    stand-in replaces it. The package's __init__ (which needs HA) is skipped.
    """
    zone = ZoneInfo("Europe/Stockholm")
    dt = types.ModuleType("homeassistant.util.dt")

    def now(time_zone: tzinfo | None = None) -> datetime:
        return datetime.now(time_zone or zone)

    def get_default_time_zone() -> tzinfo:
        return zone

    dt.now = now  # type: ignore[attr-defined]
    dt.get_default_time_zone = get_default_time_zone  # type: ignore[attr-defined]
    util = types.ModuleType("homeassistant.util")
    util.dt = dt  # type: ignore[attr-defined]
    sys.modules.setdefault("homeassistant", types.ModuleType("homeassistant"))
    sys.modules["homeassistant.util"] = util
    sys.modules["homeassistant.util.dt"] = dt

    package = types.ModuleType("svenskalag")
    package.__path__ = [str(PKG_DIR)]
    sys.modules["svenskalag"] = package
    importlib.import_module("svenskalag.web_search")
    return importlib.import_module("svenskalag.web_client")


wc = _load_package()
search = sys.modules["svenskalag.web_search"]


class CheckFailed(Exception):
    """A check that the integration relies on did not hold."""


async def _get(session: aiohttp.ClientSession, url: str) -> tuple[str, str]:
    async with session.get(url, timeout=TIMEOUT) as resp:
        if resp.status >= 400:
            raise CheckFailed(f"HTTP {resp.status} från {url}")
        return str(resp.url), await resp.text()


async def check_search(session: aiohttp.ClientSession) -> list[dict]:
    for query in SEARCH_QUERIES:
        try:
            clubs = await search.async_search_clubs(session, query)
        except wc.SvenskalagError as err:
            raise CheckFailed(f"Föreningssökningen: {err}") from err
        if clubs:
            print(f"OK  sökning '{query}': {len(clubs)} föreningar")
            return clubs
    raise CheckFailed(
        f"Föreningssökningen gav inga träffar för {SEARCH_QUERIES}: "
        "svaret har troligen bytt format"
    )


async def check_club_teams(
    session: aiohttp.ClientSession, clubs: list[dict]
) -> tuple[str, list[dict]]:
    for club in clubs[:MAX_TEAMS_TRIED]:
        domain = f"{CLUB_HOST}/{club['slug']}"
        client = wc.SvenskalagWebClient(session, domain, club["slug"], "", "")
        teams = await client.async_get_public_club_teams()
        if teams:
            print(f"OK  föreningssida: {len(teams)} lag")
            return domain, teams
    raise CheckFailed(
        "Ingen förening från sökningen visade någon laglista: "
        "menyn på föreningssidan har troligen ändrats"
    )


async def check_calendar(session: aiohttp.ClientSession, teams: list[dict]) -> str:
    today = datetime.now(ZoneInfo("Europe/Stockholm"))
    month = wc.MONTHS_SV[today.month - 1]
    problems: list[str] = []
    for team in teams[:MAX_TEAMS_TRIED]:
        url = f"https://{CLUB_HOST}/{team['slug']}/kalender/{today.year}/{month}"
        try:
            final_url, page = await _get(session, url)
        except (CheckFailed, aiohttp.ClientError, TimeoutError) as err:
            problems.append(f"{team['slug']}: {err}")
            continue
        profile = wc._parse_team_profile(page)
        if profile is None:
            problems.append(f"{team['slug']}: varken idrott eller typfilter hittades")
            continue
        if TRAINING_TYPE not in profile["eventTypes"]:
            problems.append(
                f"{team['slug']}: typfiltret saknar Träningar ({profile['eventTypes']})"
            )
            continue
        rows = wc._CalendarRowParser()
        rows.feed(page)
        if wc.SvenskalagWebClient._is_authenticated(final_url, page):
            raise CheckFailed(
                f"{team['slug']}: kalendern ser inloggad ut utan session; "
                "inloggningskontrollen skulle gå fel"
            )
        print(
            f"OK  kalender: idrott {profile['sport']!r}, "
            f"{len(profile['eventTypes'])} typer, {len(rows.rows)} rader"
        )
        return team["slug"]
    raise CheckFailed("Ingen lagkalender gick att läsa: " + "; ".join(problems))


async def check_logged_out(session: aiohttp.ClientSession, team: str) -> None:
    url = f"https://{CLUB_HOST}/{team}/minasidor/kallelser"
    async with session.get(url, timeout=TIMEOUT) as resp:
        final_url, page = str(resp.url), await resp.text()
    if wc.SvenskalagWebClient._is_authenticated(final_url, page):
        raise CheckFailed(
            "Mina sidor ser inloggad ut utan session; "
            "inloggningskontrollen skulle gå fel"
        )
    print("OK  utan session: sidorna ser utloggade ut")


async def main() -> int:
    headers = {"User-Agent": USER_AGENT}
    async with aiohttp.ClientSession(headers=headers) as session:
        try:
            clubs = await check_search(session)
            _, teams = await check_club_teams(session, clubs)
            team = await check_calendar(session, teams)
            await check_logged_out(session, team)
        except (CheckFailed, aiohttp.ClientError, TimeoutError) as err:
            print(f"FEL {err}")
            return 1
    print("Alla kontroller gick igenom")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
