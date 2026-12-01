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


# --- _parse_club_teams --------------------------------------------------------
# All data below is invented; it does not come from any real capture.

FAKE_CLUB_TEAMS_PAGE = """
<html><head><script>
var groupsData = {optGroups:[
  {text:"Exempel SK",items:[
    {value:1001,text:"Föreningen",identifier:"exempelsk",visibility:"Public",membersCount:50,subGroups:[]}
  ]},
  {text:"Innebandy",items:[
    {value:1002,text:"Innebandysektionen",identifier:"exempelsk-innebandy",visibility:"Public",membersCount:10,subGroups:[]},
    {value:1003,text:"Innebandy | P2015",identifier:"exempelsk-innebandy-innebandyp2015",visibility:"Public",membersCount:22,subGroups:[]}
  ]}
]};
</script></head><body></body></html>
"""


def test_parses_teams_across_every_group():
    teams = wc._parse_club_teams(FAKE_CLUB_TEAMS_PAGE)
    assert teams is not None
    slugs = {t["slug"] for t in teams}
    assert slugs == {
        "exempelsk",
        "exempelsk-innebandy",
        "exempelsk-innebandy-innebandyp2015",
    }


def test_parses_name_id_and_members_count():
    teams = wc._parse_club_teams(FAKE_CLUB_TEAMS_PAGE)
    by_slug = {t["slug"]: t for t in teams}
    team = by_slug["exempelsk-innebandy-innebandyp2015"]
    assert team["name"] == "Innebandy | P2015"
    assert team["team_id"] == 1003
    assert team["members_count"] == 22


def test_missing_opt_groups_returns_none():
    assert wc._parse_club_teams("<html><body>no data</body></html>") is None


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
