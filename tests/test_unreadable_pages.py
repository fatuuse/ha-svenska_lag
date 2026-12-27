"""The web client stops when activity pages can't be read.

Runs with pytest, or directly with: python3 tests/test_unreadable_pages.py
Home Assistant and aiohttp are stubbed if they are not installed. All slugs
and ids below are invented.
"""

from __future__ import annotations

import asyncio
import logging
import pathlib
import sys
import types
from datetime import UTC, date, datetime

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

TEAM = "exempelklubb-innebandy-innebandyp2016"
NOW = datetime(2026, 12, 11, 8, 0, tzinfo=UTC)
# A series page without vm.init data, like after a site layout change.
BROKEN_PAGE = "<html><body><div>ny layout</div></body></html>"


class _FakeClient(wc.SvenskalagWebClient):
    """Real loop logic; month links and page fetches are canned."""

    def __init__(self, links: list[str]) -> None:
        super().__init__(None, "www.exempelklubb.se", TEAM, "u", "p")  # type: ignore[arg-type]
        self._logged_in = True
        self._links = links
        self.fetched: list[str] = []

    async def _fetch_month_links(self, year, month, report):
        return self._links if (year, month) == (2026, 12) else []

    async def _fetch(self, url, post_data=None):
        self.fetched.append(url)
        return url, BROKEN_PAGE


def _run(client: _FakeClient):
    wc.dt_util.now = lambda: NOW
    wc.dt_util.get_default_time_zone = lambda: UTC
    return asyncio.run(
        client.async_get_my_activities(date(2026, 12, 10), date(2027, 6, 1))
    )


def _links(kind: str, count: int, first: int) -> list[str]:
    return [f"/{TEAM}/{kind}/{first + i}/x" for i in range(count)]


def test_stops_after_a_few_unreadable_pages_and_fails_the_update():
    client = _FakeClient(_links("aktivitet", 25, 800000))
    try:
        _run(client)
    except wc.SvenskalagError:
        pass
    else:
        raise AssertionError("expected SvenskalagError")
    # 25 occurrence links, but only MAX_UNREADABLE_PAGES were tried, each at
    # the team URL and then the club-level URL.
    assert len(client.fetched) == 2 * wc.MAX_UNREADABLE_PAGES
    skipped = [p for p in client.last_report["activity_pages"] if p.get("skipped")]
    assert len(skipped) == 25 - wc.MAX_UNREADABLE_PAGES


def test_each_kind_gets_its_own_limit():
    client = _FakeClient(_links("aktivitet", 10, 800000) + _links("match", 10, 900000))
    try:
        _run(client)
    except wc.SvenskalagError:
        pass
    else:
        raise AssertionError("expected SvenskalagError")
    assert len(client.fetched) == 2 * 2 * wc.MAX_UNREADABLE_PAGES


_ROOT_PAGE = (
    '<html><body data-ng-init="vm.init({&quot;scheduleId&quot;:{id},'
    "&quot;schedules&quot;:[],&quot;scheduleText&quot;:&quot;Tr&#228;ning&quot;,"
    "&quot;eventTypeId&quot;:1,&quot;scheduleDate&quot;:&quot;2026-12-20&quot;,"
    "&quot;startTime&quot;:&quot;17:00&quot;,&quot;endTime&quot;:&quot;18:15&quot;})"
    '"></body></html>'
)


class _RootOnly(_FakeClient):
    """Team edit pages lack the data; club-level ones (/kalender/...) have it."""

    async def _fetch(self, url, post_data=None):
        self.fetched.append(url)
        if "presence" in url or "invites" in url:
            return url, ""
        if url.startswith("https://www.exempelklubb.se/kalender/"):
            ident = url.rsplit("/", 1)[-1]
            return url, _ROOT_PAGE.replace("{id}", ident)
        return url, BROKEN_PAGE

    async def _async_invite_info(self, activity_id, is_game=False):
        return {}

    async def _async_fetch_admin(self, *args, **kwargs):
        return None

    async def _async_attendance(self, *args, **kwargs):
        return None, None


def test_activity_pages_go_straight_to_the_club_level_url():
    client = _RootOnly(_links("aktivitet", 3, 800000))
    result = _run(client)
    assert len(result["activities"]) == 3
    edit_fetches = [u for u in client.fetched if "redigera" in u]
    # No wasted team URL try first, even right after a restart.
    assert len(edit_fetches) == 3
    assert all(f"/{TEAM}/" not in u for u in edit_fetches)


def test_activity_pages_switch_back_to_the_team_url_if_the_site_reverts():
    class _TeamOnly(_RootOnly):
        async def _fetch(self, url, post_data=None):
            if url.startswith("https://www.exempelklubb.se/kalender/"):
                self.fetched.append(url)
                return url, BROKEN_PAGE
            if f"/{TEAM}/kalender/redigera-aktivitet/" in url:
                self.fetched.append(url)
                ident = url.rsplit("/", 1)[-1]
                return url, _ROOT_PAGE.replace("{id}", ident)
            return await super()._fetch(url, post_data)

    client = _TeamOnly(_links("aktivitet", 3, 800000))
    result = _run(client)
    assert len(result["activities"]) == 3
    edit_fetches = [u for u in client.fetched if "redigera" in u]
    # First page: club URL (fails), then team URL. The rest: team URL only.
    assert len(edit_fetches) == 4
    assert all(f"/{TEAM}/" in u for u in edit_fetches[1:])


def test_match_pages_keep_the_team_url_when_activity_pages_fall_back():
    class _Mixed(_RootOnly):
        async def _fetch(self, url, post_data=None):
            if "/match/redigera/" in url:
                self.fetched.append(url)
                ident = url.rsplit("/", 1)[-1]
                return url, _ROOT_PAGE.replace("{id}", ident)
            return await super()._fetch(url, post_data)

    client = _Mixed(_links("aktivitet", 2, 800000) + _links("match", 2, 900000))
    _run(client)
    match_fetches = [u for u in client.fetched if "/match/redigera/" in u]
    assert len(match_fetches) == 2
    assert all(f"/{TEAM}/match/" in u for u in match_fetches)


class _TwoMonths(_RootOnly):
    """December (this month) has 2 links, March 2 more."""

    async def _fetch_month_links(self, year, month, report):
        if (year, month) == (2026, 12):
            return _links("aktivitet", 2, 800000)
        if (year, month) == (2027, 3):
            return _links("aktivitet", 2, 810000)
        return []


def _edit_fetches(client):
    return [u for u in client.fetched if "redigera" in u]


def test_first_update_without_saved_pages_defers_far_months():
    client = _TwoMonths([])
    client.defer_far_pages = True
    _run(client)
    fetched = _edit_fetches(client)
    assert not any("/81000" in u for u in fetched)
    assert client.pages_deferred is True


def test_follow_up_update_reads_the_deferred_pages_only():
    client = _TwoMonths([])
    client.defer_far_pages = True
    _run(client)
    before = len(_edit_fetches(client))
    client.defer_far_pages = False
    _run(client)
    new = _edit_fetches(client)[before:]
    # The two December pages are saved; only March's are read now.
    assert len(new) == 2
    assert all("/81000" in u for u in new)
    assert client.pages_deferred is False


def test_saved_pages_survive_export_and_import_without_names():
    client = _TwoMonths([])
    _run(client)
    saved = client.export_page_cache()
    assert len(saved) == 4

    restored = _TwoMonths([])
    restored.import_page_cache(saved)
    _run(restored)
    assert _edit_fetches(restored) == []

    page = (
        '<html><body data-ng-init="vm.init({&quot;scheduleId&quot;:1,'
        "&quot;schedules&quot;:[],&quot;scheduleDate&quot;:&quot;2026-12-20&quot;,"
        "&quot;startTime&quot;:&quot;10:00&quot;,&quot;endTime&quot;:&quot;11:00&quot;,"
        "&quot;addedByUserFullName&quot;:&quot;Testa Testsson&quot;})"
        '"></body></html>'
    )

    class _Named(_RootOnly):
        async def _fetch(self, url, post_data=None):
            if "redigera" in url and "/kalender/" in url:
                return url, page
            return await super()._fetch(url, post_data)

    named = _Named(_links("aktivitet", 1, 800000))
    _run(named)
    assert "Testa Testsson" not in str(named.export_page_cache())


def test_broken_saved_entries_are_ignored():
    client = _FakeClient([])
    client.import_page_cache(
        {"a": {"fetched_at": "inte ett datum", "series": {}, "schedules": []}, "b": 5}
    )
    assert client.export_page_cache() == {}


class _CountMonths(_RootOnly):
    def __init__(self) -> None:
        super().__init__([])
        self.months: list[tuple[int, int]] = []

    async def _fetch_month_links(self, year, month, report):
        self.months.append((year, month))
        return []


def test_far_months_are_read_weekly_near_months_every_update():
    client = _CountMonths()
    _run(client)  # 2026-12-10 .. 2027-06-01: December to June, all read
    assert len(client.months) == 7
    client.months.clear()

    _run(client)  # same day: only December and January again
    assert client.months == [(2026, 12), (2027, 1)]
    client.months.clear()

    week_later = NOW + wc.FAR_MONTH_MAX_AGE
    wc.dt_util.now = lambda: week_later
    asyncio.run(client.async_get_my_activities(date(2026, 12, 17), date(2027, 6, 8)))
    assert len(client.months) == 7


def test_expired_session_fetches_this_month_twice_not_three_times():
    logged_out = "<html><body>Logga in</body></html>"
    logged_in = '<html><body><a href="/lag/logga-ut">Logga ut</a></body></html>'

    class _Expired(_FakeClient):
        def __init__(self):
            super().__init__([])
            self._session_ok = False
            self.posts = 0

        async def _fetch_month_links(self, year, month, report):
            return await wc.SvenskalagWebClient._fetch_month_links(
                self, year, month, report
            )

        async def _fetch(self, url, post_data=None):
            self.fetched.append(url)
            if post_data is not None:
                self.posts += 1
                self._session_ok = True
                return url, "{}"
            return url, logged_in if self._session_ok else logged_out

    client = _Expired()
    client._logged_in = True  # thinks it is, but the site says no
    report = {"months": []}
    wc.dt_util.now = lambda: NOW
    asyncio.run(client._fetch_month_links(2026, 12, report))
    december = [u for u in client.fetched if u.endswith("/kalender/2026/december")]
    # One logged-out try, one for the login check (reused), none more.
    assert len(december) == 2
    assert client.posts == 1
    assert report["months"][0]["relogin"] is True


def test_page_with_empty_schedules_list_is_one_occurrence():
    page = _ROOT_PAGE.replace("{id}", "800123")
    _, schedules = wc._parse_activity_page(page)
    assert len(schedules) == 1
    assert schedules[0]["id"] == 800123
    assert schedules[0]["scheduleDate"] == "2026-12-20T17:00:00"
    assert schedules[0]["scheduleToDate"] == "2026-12-20T18:15:00"


def test_one_bad_page_among_readable_ones_is_just_skipped():
    good = (
        '<html><body data-ng-init="vm.init({&quot;scheduleId&quot;:{id},'
        "&quot;scheduleDate&quot;:&quot;2026-12-20&quot;,"
        "&quot;startTime&quot;:&quot;10:00&quot;,&quot;endTime&quot;:&quot;11:00&quot;})"
        '"></body></html>'
    )

    class _Mixed(_FakeClient):
        async def _fetch(self, url, post_data=None):
            self.fetched.append(url)
            if "/redigera/" in url and url.endswith("900000"):
                return url, BROKEN_PAGE
            ident = url.rstrip("/").rsplit("/", 1)[-1]
            if "presence" in url or "invites" in url:
                return url, ""
            return url, good.replace("{id}", ident)

        async def _async_invite_info(self, activity_id, is_game=False):
            return {}

        async def _async_fetch_admin(self, *args, **kwargs):
            return None

        async def _async_attendance(self, *args, **kwargs):
            return None, None

    client = _Mixed(_links("match", 4, 900000))
    result = _run(client)
    # 900000 failed, the other three were read.
    assert len(result["activities"]) == 3


class _Attendance(_RootOnly):
    """Every activity is readable; attendance answers come from a dict."""

    def __init__(self, links: list[str], counts: dict[int, int | None]) -> None:
        super().__init__(links)
        self.counts = counts
        self.attendance_ids: list[int] = []

    async def _async_attendance(self, activity_id, *args, **kwargs):
        self.attendance_ids.append(activity_id)
        return self.counts.get(activity_id), None


class _Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def _warnings_while(client: _FakeClient) -> list[str]:
    handler = _Records()
    logger = logging.getLogger(wc.__name__)
    logger.addHandler(handler)
    old_level = logger.level
    logger.setLevel(logging.DEBUG)
    try:
        _run(client)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)
    return [
        r.getMessage()
        for r in handler.records
        if r.levelno >= logging.WARNING and "attendance" in r.getMessage()
    ]


def test_one_activity_without_attendance_list_is_not_a_warning():
    links = _links("aktivitet", 3, 810000)
    client = _Attendance(links, {810000: 4, 810001: None, 810002: 7})
    assert _warnings_while(client) == []
    assert len(client.attendance_ids) == 3


def test_no_attendance_list_on_any_page_is_one_warning():
    client = _Attendance(_links("aktivitet", 3, 820000), {})
    warnings = _warnings_while(client)
    assert len(warnings) == 1
    assert "3 presence pages" in warnings[0]


def test_activity_with_cancelled_title_skips_the_attendance_page():
    cancelled = _ROOT_PAGE.replace("Tr&#228;ning", "Tr&#228;ning inst&#228;lld")

    class _Cancelled(_Attendance):
        async def _fetch(self, url, post_data=None):
            if url.startswith("https://www.exempelklubb.se/kalender/") and (
                url.endswith("830000")
            ):
                self.fetched.append(url)
                return url, cancelled.replace("{id}", "830000")
            return await super()._fetch(url, post_data)

    client = _Cancelled(_links("aktivitet", 2, 830000), {830001: 5})
    _run(client)
    assert client.attendance_ids == [830001]


class _PresencePages(_FakeClient):
    """Real _async_attendance; the presence page body is canned."""

    def __init__(self, body: str) -> None:
        super().__init__([])
        self.body = body

    async def _fetch(self, url, post_data=None):
        self.fetched.append(url)
        return url, self.body


def test_removed_page_gives_no_count_and_keeps_presence_on():
    client = _PresencePages("<h1>Aktiviteten &#228;r borttagen</h1>")
    assert asyncio.run(client._async_attendance(850000)) == (None, None)
    assert "presence" not in client._denied
    assert len(client.fetched) == 1


def test_no_invite_access_skips_presence_pages():
    client = _PresencePages("<h1>Aktiviteten &#228;r borttagen</h1>")
    client._denied.add("invites")
    assert asyncio.run(client._async_attendance(850001)) == (None, None)
    assert asyncio.run(client._async_attendance(850002)) == (None, None)
    assert client.fetched == []
    assert "presence" in client._denied


def test_removed_activity_page_is_recognised():
    from svenskalag.web_activity import page_says_deleted

    assert page_says_deleted("<h1>Aktiviteten är borttagen</h1>")
    assert page_says_deleted("<h1>Aktiviteten &#228;r borttagen</h1>")
    assert not page_says_deleted("<h1>Träning</h1>")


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
