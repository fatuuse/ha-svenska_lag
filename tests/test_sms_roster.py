"""Tests for the SMS recipient roster parser in web_client.py.

Runs with pytest, or directly with: python3 tests/test_sms_roster.py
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

# A minimal, invented stand-in for the "Nytt SMS" page's embedded roleItems
# payload. Field names and shape mirror the real page (unquoted JS object
# literal, memberTypeId 1=player, 2=leader, 4=guardian nested per player),
# but every id and name here is made up.
FAKE_SMS_PAGE = """
<html><head><script>
var initData = {smsData:{roleItems:[
  {id:3,name:"Styrelsemedlemmar",namePluralFixed:"Styrelsemedlemmar",active:true,
   teams:[{id:9999,name:"Styrelsen",recipients:[]}]},
  {id:1,name:"Spelare  & målsmän",namePluralFixed:"Spelare & målsmän",active:true,
   teams:[
     {id:111,name:"Fel lag",recipients:[
       {userId:5001,memberId:1,teamId:111,memberTypeId:1,fullName:"Fel Spelare",
        guardians:[{userId:5002,memberId:2,teamId:111,memberTypeId:4,
                    fullName:"Fel Målsman",guardians:[]}]}
     ]},
     {id:222,name:"Rätt lag",recipients:[
       {userId:1001,memberId:10,teamId:222,memberTypeId:1,fullName:"Spelare Ett",
        guardians:[
          {userId:1002,memberId:11,teamId:222,memberTypeId:4,fullName:"Målsman A",guardians:[]},
          {userId:1003,memberId:12,teamId:222,memberTypeId:4,fullName:"Målsman B",guardians:[]}
        ]},
       {userId:1004,memberId:13,teamId:222,memberTypeId:1,fullName:"Spelare Utan Malsman",
        guardians:[]}
     ]}
   ]},
  {id:2,name:"Ledare",namePluralFixed:"Ledare",active:true,
   teams:[
     {id:222,name:"Rätt lag",recipients:[
       {userId:2001,memberId:20,teamId:222,memberTypeId:2,fullName:"Ledare Ett",
        guardians:[{userId:2002,memberId:21,teamId:222,memberTypeId:4,
                    fullName:"Ledarens Målsman",guardians:[]}]}
     ]}
   ]},
  {id:5,name:"Volontärer",namePluralFixed:"Volontärer",active:true,
   teams:[{id:222,name:"Rätt lag",recipients:[]}]}
]}};
</script></head><body></body></html>
"""


def test_parses_players_for_the_requested_team_only():
    roster = wc._parse_sms_roster(FAKE_SMS_PAGE, 222)
    assert roster is not None
    player_ids = {p["user_id"] for p in roster["players"]}
    assert player_ids == {1001, 1004}
    # The other team's player (5001) must not leak in.
    assert 5001 not in player_ids


def test_parses_guardians_nested_per_player():
    roster = wc._parse_sms_roster(FAKE_SMS_PAGE, 222)
    by_id = {p["user_id"]: p["guardian_ids"] for p in roster["players"]}
    assert sorted(by_id[1001]) == [1002, 1003]
    assert by_id[1004] == []


def test_parses_leaders_ignoring_their_nested_guardians_field():
    roster = wc._parse_sms_roster(FAKE_SMS_PAGE, 222)
    leader_ids = {leader["user_id"] for leader in roster["leaders"]}
    assert leader_ids == {2001}
    # A leader's own "guardians" entry (2002) must never surface as a player
    # or leader recipient in its own right.
    all_ids = leader_ids | {p["user_id"] for p in roster["players"]}
    assert 2002 not in all_ids


def test_empty_recipients_list_is_handled():
    roster = wc._parse_sms_roster(FAKE_SMS_PAGE, 9999)
    assert roster == {"players": [], "leaders": []}


def test_unknown_team_id_returns_empty_roster_not_none():
    roster = wc._parse_sms_roster(FAKE_SMS_PAGE, 424242)
    assert roster == {"players": [], "leaders": []}


def test_missing_role_items_returns_none():
    assert wc._parse_sms_roster("<html><body>no data here</body></html>", 222) is None


# --- _parse_latest_news -----------------------------------------------------
# All data below is invented; it does not come from any real capture.

FAKE_NEWS_PAGE = (
    "<html><head>"
    '<meta property="og:title" content="Dags f&#246;r ny s&#228;song" />'
    '<meta property="og:description" content="Vi k&#246;r ig&#229;ng snart." />'
    "</head><body></body></html>"
)
FAKE_NEWS_URL = "https://example.se/exempel-innebandy/nyheter/123456/dags-for-ny-sasong"


def test_parses_id_title_and_teaser_from_the_redirect_target():
    news = wc._parse_latest_news(FAKE_NEWS_URL, FAKE_NEWS_PAGE)
    assert news == {
        "id": 123456,
        "title": "Dags för ny säsong",
        "teaser": "Vi kör igång snart.",
        "url": FAKE_NEWS_URL,
    }


def test_non_news_url_returns_none():
    assert (
        wc._parse_latest_news("https://example.se/exempel-innebandy", "<html></html>")
        is None
    )


# --- _parse_club_nav_teams ----------------------------------------------------
# All data below is invented; it does not come from any real capture.

FAKE_MENU_PAGE = """
<html><body>
<div class="system-nav"><a href="/exempelsk-innebandy-innebandyp2016">Hemsida</a></div>
<nav class="navbar"><div id="navigation"><ul class="nav navbar-nav">
<li class=""><a href="/exempelsk"><img src="logo.png"></a></li>
<li class="dropdown "><a href="#" class="dropdown-toggle" data-toggle="dropdown">Innebandy <span class="caret"></span></a>
<ul class="dropdown-menu">
  <li class="  "><a href="/exempelsk-innebandy">Innebandysektionen</a></li>
  <li class="  hidden "><a href="/exempelsk-innebandy-gammal"><i class="fa fa-eye-slash" data-html="true" title="<nobr>Dold sida</nobr>"></i>Innebandy | Gammal</a></li>
  <li class="active  "><a href="/exempelsk-innebandy-innebandyp2016">Innebandy | P2016</a></li>
  <li class="  "><a href="/exempelsk-innebandy-ledare"><i class="fa fa-lock text-muted"></i>Ledargrupp</a></li>
</ul></li>
<li class="dropdown "><a href="#" class="dropdown-toggle" data-toggle="dropdown">Bordtennis <span class="caret"></span></a>
<ul class="dropdown-menu"><li class="  "><a  href="/exempelsk-bordtennis-gron">Gr&#246;n</a></li></ul></li>
</ul></div>
<div id="grouped-navigation"><a href="/exempelsk-innebandy-innebandyp2016/kontrollpanelen/">Start</a></div>
</nav></body></html>
"""


def _menu_teams() -> dict[str, str]:
    teams = wc._parse_club_nav_teams(FAKE_MENU_PAGE)
    assert teams is not None
    return {team["slug"]: team["name"] for team in teams}


def test_menu_lists_every_team_in_every_section():
    assert set(_menu_teams()) == {
        "exempelsk-innebandy",
        "exempelsk-innebandy-gammal",
        "exempelsk-innebandy-innebandyp2016",
        "exempelsk-innebandy-ledare",
        "exempelsk-bordtennis-gron",
    }


def test_menu_names_get_section_and_notes():
    names = _menu_teams()
    assert names["exempelsk-innebandy-innebandyp2016"] == "Innebandy | P2016"
    assert names["exempelsk-innebandy"] == "Innebandysektionen"
    assert names["exempelsk-bordtennis-gron"] == "Bordtennis – Grön"
    assert names["exempelsk-innebandy-gammal"] == "Innebandy | Gammal (dold)"
    assert names["exempelsk-innebandy-ledare"] == "Innebandy – Ledargrupp (intern)"


def test_links_outside_the_club_menu_are_ignored():
    names = _menu_teams()
    assert "exempelsk" not in names  # club logo
    assert not any("kontrollpanelen" in slug for slug in names)


def test_page_without_menu_returns_none():
    assert wc._parse_club_nav_teams("<html><body>no menu</body></html>") is None


LOGIN_PAGE = "<html><body><form>Logga in</form></body></html>"
SIGNED_IN_SMS_PAGE = FAKE_SMS_PAGE.replace("<body>", "<body><a>Logga ut</a>")


class _SessionClient(wc.SvenskalagWebClient):
    """The SMS page, or the login page while the session has expired."""

    def __init__(self, *, expired: bool, expired_answer: str = "login") -> None:
        super().__init__(None, "www.exempelklubb.se", "exempelklubb-p15", "u", "p")  # type: ignore[arg-type]
        self._logged_in = True
        self.expired = expired
        self.expired_answer = expired_answer
        self.logins = 0
        self.fetches = 0

    async def async_login(self):
        self.logins += 1
        self.expired = False
        self._logged_in = True

    async def _fetch(self, url, post_data=None):
        self.fetches += 1
        if not self.expired:
            return url, SIGNED_IN_SMS_PAGE
        if self.expired_answer == "no_access":
            raise wc.NoAccess("Ingen behörighet")
        return "https://www.exempelklubb.se/logga-in", LOGIN_PAGE


def _roster(client):
    import asyncio

    return asyncio.run(client._async_fetch_sms_roster(222))


def test_sms_roster_with_live_session_needs_no_login():
    client = _SessionClient(expired=False)
    assert _roster(client) is not None
    assert (client.logins, client.fetches) == (0, 1)


def test_sms_roster_logs_in_again_when_the_session_expired():
    client = _SessionClient(expired=True)
    roster = _roster(client)
    assert roster is not None and len(roster["players"]) == 2
    assert (client.logins, client.fetches) == (1, 2)


def test_sms_roster_logs_in_again_after_no_access_from_an_expired_session():
    client = _SessionClient(expired=True, expired_answer="no_access")
    assert _roster(client) is not None
    assert client.logins == 1


if __name__ == "__main__":
    failures = 0
    tests = [
        (name, fn)
        for name, fn in sorted(globals().items())
        if name.startswith("test_") and callable(fn)
    ]
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except AssertionError as err:
            failures += 1
            print(f"FAIL {name}: {err!r}")
        except Exception as err:  # noqa: BLE001
            failures += 1
            print(f"ERROR {name}: {err!r}")
    print(f"\n{len(tests) - failures}/{len(tests)} passed")
    sys.exit(1 if failures else 0)
