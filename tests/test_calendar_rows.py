"""Activities read straight from calendar month rows.

Runs with pytest, or directly with: python3 tests/test_calendar_rows.py
Home Assistant and aiohttp are stubbed if they are not installed. The team,
places, ids and page are invented; the row layout follows the real calendar.
"""

from __future__ import annotations

import asyncio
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


def _row(kind, ident, slug, cells, classes="clickable-row"):
    href = f"/{TEAM}/{kind}/{ident}/{slug}"
    tds = "".join(
        f'<td><a class="invisible-link" href="{href}"></a>'
        f'<a href="{href}">{cell}</a></td>'
        for cell in cells
    )
    return f'<tr class="{classes}">{tds}<td><a class="invisible-link" href="{href}"></a></td></tr>'


NAME_AND_PLACE = (
    '<span class="activity-name">Träning</span><br>'
    '<span class="text-muted small">Exempelhallen</span>'
)


def _day(number, weekday):
    return f'<span class="date"><b>{number}</b><span>{weekday}</span></span>'


DECEMBER = (
    "<html><body><table>"
    "<tr><th>Datum</th><th>Tid</th><th>Aktivitet</th></tr>"
    # Tomorrow: near, so the edit page is read for it.
    + _row(
        "aktivitet",
        800001,
        "traning",
        [_day(12, "Lör"), "17:00<br><span>18:15</span>", NAME_AND_PLACE],
    )
    # Nine days ahead: from the calendar row.
    + _row(
        "aktivitet",
        800002,
        "traning",
        [_day(20, "Sön"), "17:00<br><span>18:15</span>", NAME_AND_PLACE],
    )
    # Same day (no date cell), a cancelled match.
    + _row(
        "match",
        900001,
        "motstandar-ibk",
        [
            "",
            "10:00<br><span>11:00</span>",
            '<span class="activity-name">Motståndar-IBK</span>',
        ],
        classes="clickable-row danger",
    )
    # Ends after midnight.
    + _row(
        "aktivitet",
        800003,
        "nyarsfest",
        [
            _day(30, "Ons"),
            "23:30<br><span>00:30</span>",
            '<span class="activity-name">Möte inför nyår</span>',
        ],
    )
    + '<tr><td><a class="logout" href="/logga-ut">Logga ut</a></td></tr>'
    "</table></body></html>"
)

EDIT_PAGE = (
    '<html><body data-ng-init="vm.init({&quot;scheduleId&quot;:800001,'
    "&quot;schedules&quot;:[],&quot;scheduleText&quot;:&quot;Tr&#228;ning&quot;,"
    "&quot;eventTypeId&quot;:1,&quot;scheduleDate&quot;:&quot;2026-12-12&quot;,"
    "&quot;startTime&quot;:&quot;17:00&quot;,&quot;endTime&quot;:&quot;18:15&quot;,"
    "&quot;gatheringTime&quot;:&quot;15&quot;,"
    "&quot;place&quot;:&quot;Exempelhallen&quot;})"
    '"></body></html>'
)


class _Client(wc.SvenskalagWebClient):
    def __init__(self) -> None:
        super().__init__(None, "www.exempelklubb.se", TEAM, "u", "p")  # type: ignore[arg-type]
        self._logged_in = True
        self.fetched: list[str] = []

    async def _fetch(self, url, post_data=None):
        self.fetched.append(url)
        if url.endswith("/kalender/2026/december"):
            return url, DECEMBER
        if "/kalender/20" in url:
            return url, "<html><body><a>Logga ut</a></body></html>"
        if "redigera" in url:
            return url, EDIT_PAGE
        return url, ""

    async def _async_invite_info(self, activity_id, is_game=False):
        return {}

    async def _async_fetch_admin(self, *args, **kwargs):
        return None

    async def _async_attendance(self, *args, **kwargs):
        return None, None


def _run(client):
    wc.dt_util.now = lambda: NOW
    wc.dt_util.get_default_time_zone = lambda: UTC
    result = asyncio.run(
        client.async_get_my_activities(date(2026, 12, 10), date(2027, 6, 1))
    )
    return {a["id"]: a for a in result["activities"]}


# --- the row parser -------------------------------------------------------------


def test_rows_are_read_with_day_times_title_place_and_cancelled():
    parser = wc._CalendarRowParser()
    parser.feed(DECEMBER)
    rows = {row["href"].split("/")[3]: row for row in parser.rows}
    assert set(rows) == {"800001", "800002", "900001", "800003"}
    assert rows["800002"] == {
        "href": f"/{TEAM}/aktivitet/800002/traning",
        "day": 20,
        "start": "17:00",
        "end": "18:15",
        "title": "Träning",
        "location": "Exempelhallen",
        "cancelled": False,
    }
    # No date cell of its own: inherits the day above.
    assert rows["900001"]["day"] == 20
    assert rows["900001"]["cancelled"] is True
    assert rows["900001"]["location"] is None


def test_rows_without_an_activity_link_are_ignored():
    parser = wc._CalendarRowParser()
    parser.feed('<table><tr class="clickable-row"><td>17:00</td></tr></table>')
    assert parser.rows == []


# --- building activities ----------------------------------------------------------


def test_far_activities_come_from_the_calendar_without_edit_pages():
    client = _Client()
    activities = _run(client)
    edit_fetches = [u for u in client.fetched if "redigera" in u]
    # Only the activity tomorrow had its edit page read.
    assert len(edit_fetches) == 1
    assert edit_fetches[0].endswith("/800001")
    assert set(activities) == {800001, 800002, 900001, 800003}


def test_calendar_activity_fields():
    activity = _run(_Client())[800002]
    assert activity["title"] == "Träning"
    assert activity["typeName"] == "Träning"
    assert activity["isGame"] is False
    assert activity["location"] == "Exempelhallen"
    assert activity["startsAt"].startswith("2026-12-20T17:00")
    assert activity["endsAt"].startswith("2026-12-20T18:15")
    assert activity["isCancelled"] is False


def test_cancelled_match_from_the_calendar():
    match = _run(_Client())[900001]
    assert match["isGame"] is True
    assert match["typeName"] == "Match"
    assert match["isCancelled"] is True


def test_end_after_midnight_moves_to_the_next_day():
    activity = _run(_Client())[800003]
    assert activity["endsAt"].startswith("2026-12-31T00:30")
    # Title doesn't start with a known type... but this one does ("Möte").
    assert activity["typeName"] == "Möte"


def test_near_activity_keeps_edit_page_details():
    activity = _run(_Client())[800001]
    # Gathering comes only from the edit page.
    assert activity["gatheringAt"] is not None
    assert activity["gatheringAt"].startswith("2026-12-12T16:45")


# --- family members' answers on the activity page --------------------------

ACTIVITY_PAGE = """
<html><body><div id="attendanceBox"><div class="content-block">
<table class="content-block-table">
  <tbody data-memberid="111">
    <tr><td><b>Testa Förälder</b></td></tr>
    <tr class="reply-status"><td><span class="sl-badge">Kallad</span>
      <span class="sl-badge sl-badge-success">Kommer</span></td></tr>
  </tbody>
  <tbody data-memberid="222">
    <tr><td><b>Alva</b></td></tr>
    <tr class="reply-status"><td><span class="sl-badge">Kallad</span>
      <span class="sl-badge">Ej svarat</span></td></tr>
    <tr><td><label class="reply-button accept">Kommer</label>
      <label class="reply-button decline">Kan ej</label></td></tr>
  </tbody>
  <tbody data-member-id="333">
    <tr><td><b>Bo</b></td></tr>
    <tr><td><label class="reply-button decline active">Kan ej</label>
      <input class="comment" value="Sjuk"></td></tr>
  </tbody>
</table></div></div></body></html>
"""


def test_member_answers_from_badges_and_active_buttons():
    assert wc._parse_member_replies(ACTIVITY_PAGE) == [
        {"member_id": "111", "name": "Testa Förälder", "response": "yes"},
        {"member_id": "222", "name": "Alva", "response": "unanswered"},
        {"member_id": "333", "name": "Bo", "response": "no"},
    ]


def test_page_without_member_blocks_gives_no_answers():
    assert wc._parse_member_replies("<html><body>Ingen anmälan</body></html>") == []


def test_full_attendance_list_is_not_read_as_family():
    # Own block says you can't sign up; below it the "Anmälda" list of everyone.
    page = """
<div id="attendanceBox"><div class="content-block"><header><h3>Anmälan</h3></header>
<div class="content-block-content"><div class="no-items">Du kan inte anmäla dig</div></div>
</div>
<div class="content-block"><header><h3>Anmälda</h3></header>
<div id="attendanceList"><a class="accept active">Kommer<br />0+1</a></div>
<div class="tab-content"><div class="tab-pane active" id="tabYes"><table>
<tbody data-memberid="901"><tr class="reply-status"><td><b>Annan Ledare</b></td></tr></tbody>
</table></div>
<div class="tab-pane" id="tabNo"><table>
<tbody data-memberid="902"><tr><td><b>Någon Annan</b></td></tr></tbody>
</table></div></div></div></div>
"""
    assert wc._parse_member_replies(page) == []
    # Own blocks above the list are still read.
    own = ACTIVITY_PAGE.replace(
        "</table></div></div></body></html>", "</table></div></div>"
    )
    assert [m["name"] for m in wc._parse_member_replies(own + page)] == [
        "Testa Förälder",
        "Alva",
        "Bo",
    ]


class _WithReplies(_Client):
    async def _fetch(self, url, post_data=None):
        if "/aktivitet/" in url and "redigera" not in url:
            self.fetched.append(url)
            return url, ACTIVITY_PAGE
        return await super()._fetch(url, post_data)


def _activity_page_fetches(client):
    return [u for u in client.fetched if "/aktivitet/" in u and "redigera" not in u]


def test_answers_are_read_for_activities_within_a_week_only():
    client = _WithReplies()
    activities = _run(client)
    # 800001 is tomorrow; 800002 (9 days) and later are not read.
    assert [u.split("/")[-2] for u in _activity_page_fetches(client)] == ["800001"]
    assert activities[800001]["memberReplies"] == [
        {"name": "Testa Förälder", "response": "yes"},
        {"name": "Alva", "response": "unanswered"},
        {"name": "Bo", "response": "no"},
    ]
    assert "memberReplies" not in activities[800002]


def test_answers_are_read_at_most_once_a_day():
    client = _WithReplies()
    _run(client)
    _run(client)  # same time: reused
    assert len(_activity_page_fetches(client)) == 1
    later = NOW + wc.MEMBER_REPLIES_MAX_AGE
    wc.dt_util.now = lambda: later
    asyncio.run(client.async_get_my_activities(date(2026, 12, 11), date(2027, 6, 2)))
    assert len(_activity_page_fetches(client)) == 2


def test_answer_names_stay_out_of_the_report():
    client = _WithReplies()
    _run(client)
    assert "Alva" not in str(client.last_report)


# --- no rights to edit pages (a parent): calendar rows + activity page ----------

DENIED_PAGE = "<html><body>Du har inte behörighet. <a>Logga ut</a></body></html>"
PARENT_ACTIVITY_PAGE = (
    "<html><body><h1>Träning</h1>"
    '<b class="grey">Samling: 16:45, Exempelhallen entré</b><br />'
    "</body></html>"
)


class _Parent(_Client):
    async def _fetch(self, url, post_data=None):
        if "redigera" in url:
            self.fetched.append(url)
            return url, DENIED_PAGE
        if "/aktivitet/" in url:
            self.fetched.append(url)
            return url, PARENT_ACTIVITY_PAGE
        return await super()._fetch(url, post_data)


def _edit_fetches(client):
    return [u for u in client.fetched if "redigera" in u]


def test_denied_edit_page_falls_back_to_the_calendar_row():
    client = _Parent()
    activities = _run(client)  # no SvenskalagError
    near = activities[800001]
    assert near["startsAt"].startswith("2026-12-12T17:00")
    assert near["location"] == "Exempelhallen"
    # Gathering from the activity page, already read for the answers.
    assert near["gatheringAt"].startswith("2026-12-12T16:45")
    assert near["gatheringLocation"] == "Exempelhallen entré"
    assert client.last_report["calendar_fallbacks"] >= 1


def test_edit_pages_are_not_tried_again_once_found_unreadable():
    saved = wc.MAX_UNREADABLE_PAGES
    wc.MAX_UNREADABLE_PAGES = 1
    try:
        client = _Parent()
        _run(client)
        tried = len(_edit_fetches(client))
        assert tried >= 1
        assert "activities" in client.last_report["edit_pages_unavailable"]
        _run(client)
        assert len(_edit_fetches(client)) == tried
        assert 800001 in _run(client)
    finally:
        wc.MAX_UNREADABLE_PAGES = saved


class _NoAccessRedirect(_Parent):
    """As the site does it: edit pages redirect to "Ingen behörighet"."""

    async def _fetch(self, url, post_data=None):
        if "redigera" in url:
            self.fetched.append(url)
            return (
                f"https://www.exempelklubb.se/{TEAM}/admin/ingen-behorighet?returnUrl=x",
                "<html><body><h1>Ingen behörighet</h1></body></html>",
            )
        return await super()._fetch(url, post_data)


def test_no_access_redirect_stops_edit_pages_after_one_try():
    client = _NoAccessRedirect()
    activities = _run(client)
    # One request: the other URL form is not tried, nor are other pages.
    assert len(_edit_fetches(client)) == 1
    assert "activities" in client.last_report["edit_pages_unavailable"]
    assert activities[800001]["gatheringLocation"] == "Exempelhallen entré"
    _run(client)
    assert len(_edit_fetches(client)) == 1


# --- counts from the activity page, when admin pages are closed -----------------

COUNTS_PAGE = (
    "<html><body>"
    '<b class="grey">Samling: 16:45</b>'
    "Endast kallade kan anm&#228;la sig. 21 personer &#228;r kallade."
    '<div id="attendanceList">'
    '<a data-id="0" class="btn btn-default accept active" href="#tabYes">Kommer<br />12+3</a>'
    '<a data-id="1" class="btn btn-default decline " href="#tabNo">Kan ej<br />2+1</a>'
    '<a data-id="2" class="btn btn-default no-answer " href="#tabNoAnswer">Kallade<br />3+0</a>'
    "</div></body></html>"
)


def test_counts_are_read_from_the_activity_page():
    assert wc._parse_activity_counts(COUNTS_PAGE) == {
        "attending_members": 12,
        "attending_leaders": 3,
        "declined_members": 2,
        "declined_leaders": 1,
        "unanswered_members": 3,
        "unanswered_leaders": 0,
        "invited": 21,
    }
    assert wc._parse_activity_counts("Kallade var 5 personer") == {}
    assert wc._parse_activity_counts("4 personer var kallade") == {"invited": 4}


class _ParentNoAdmin(_Parent):
    """Parent: presence and invite pages closed; the activity page has counts."""

    def __init__(self) -> None:
        super().__init__()
        self.presence_tries = 0

    async def _fetch(self, url, post_data=None):
        if "/aktivitet/" in url and "redigera" not in url:
            self.fetched.append(url)
            return url, COUNTS_PAGE
        if "controlpanel/presence" in url or "/schedules/invites/" in url:
            self.presence_tries += 1
            raise wc.NoAccess("Ingen behörighet")
        return await super()._fetch(url, post_data)

    # Use the real presence/invite readers (the base test client stubs them).
    _async_attendance = wc.SvenskalagWebClient._async_attendance
    _async_invite_info = wc.SvenskalagWebClient._async_invite_info
    _async_fetch_invite_info = wc.SvenskalagWebClient._async_fetch_invite_info


def test_closed_presence_and_invites_use_activity_page_counts_and_stop_asking():
    client = _ParentNoAdmin()
    near = _run(client)[800001]
    assert near["attendingCount"] == 15
    assert near["attendingPlayers"] == 12
    assert near["attendingLeaders"] == 3
    assert near["invitation"]["recipients"] == 21
    assert set(client.last_report["no_access"]) >= {"presence", "invites"}
    tries = client.presence_tries
    later = NOW + wc.MEMBER_REPLIES_MAX_AGE
    wc.dt_util.now = lambda: later
    asyncio.run(client.async_get_my_activities(date(2026, 12, 11), date(2027, 6, 2)))
    assert client.presence_tries == tries  # not asked again


INVITES_JSON = (
    '{"activities":[{"id":800001,"inviteRows":[{"isSent":true,"isReminder":false,'
    '"date":"2026-12-09T20:00:00","sentToAmount":14}]},'
    '{"id":800002,"inviteRows":[]}]}'
)


class _InviteCounter(_Client):
    def __init__(self) -> None:
        super().__init__()
        self.invite_urls: list[str] = []

    async def _fetch(self, url, post_data=None):
        if "/schedules/invites/" in url:
            self.invite_urls.append(url)
            return url, INVITES_JSON
        return await super()._fetch(url, post_data)

    _async_invite_info = wc.SvenskalagWebClient._async_invite_info
    _async_fetch_invite_info = wc.SvenskalagWebClient._async_fetch_invite_info


def test_invites_are_read_once_per_kind_per_update():
    client = _InviteCounter()
    client._invite_round = {}

    async def ask() -> list[dict]:
        return [
            await client._async_invite_info("800001", False),
            await client._async_invite_info("800002", False),
            await client._async_invite_info("900001", True),
            await client._async_invite_info("900002", True),
        ]

    answers = asyncio.run(ask())
    assert len(client.invite_urls) == 2
    assert answers[0] is answers[1]
    assert answers[0][800001]["recipients"] == 14
    assert answers[0][800002]["invitedAt"] is None
    assert set(answers[0]) == {800001, 800002}


def test_invites_are_read_again_on_the_next_update():
    client = _InviteCounter()
    near = _run(client)[800001]
    # Two trainings and a match in the window: one request per kind.
    ids = [url.rsplit("=", 1)[-1] for url in client.invite_urls]
    assert len(ids) == 2
    assert sum(i.startswith("8") for i in ids) == 1
    assert sum(i.startswith("9") for i in ids) == 1
    assert near["invitation"]["recipients"] == 14
    client._invite_cache.clear()
    _run(client)
    assert len(client.invite_urls) == 4


def test_type_is_found_inside_a_title_word():
    assert wc._type_id_from_title("Scoutmöte Grupp A - Baka", False) == 2
    assert wc._type_id_from_title("Ledarträning", False) == 1
    assert wc._type_id_from_title("Julfest", False) is None
    assert wc._type_id_from_title("Motståndar-IBK", True) == 7


def test_gathering_text_variants():
    assert wc._parse_gathering('<b class="grey">Samling: 18:00</b>') == (
        wc.time_of_day(18, 0),
        None,
    )
    assert wc._parse_gathering(
        '<b class="grey">Samling: 9.30, Exempelplan - vid kiosken</b>'
    ) == (wc.time_of_day(9, 30), "Exempelplan - vid kiosken")
    assert wc._parse_gathering("<b>Ingen samling</b>") is None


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
