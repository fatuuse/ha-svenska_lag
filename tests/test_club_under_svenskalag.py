"""Clubs without a domain of their own: www.svenskalag.se/<club>.

Runs with pytest, or directly with: python3 tests/test_club_under_svenskalag.py
Home Assistant is stubbed. The club and its pages are invented.
"""

from __future__ import annotations

import asyncio
import importlib
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import conftest  # noqa: F401  (stubs for standalone runs)
import test_config_flow_naming

cf = test_config_flow_naming.cf
wc = importlib.import_module("svenskalag.web_client")
search = importlib.import_module("svenskalag.web_search")

CLUB_PAGE = """
<html><head><title>Exempel Scoutk&#229;r</title></head><body>
<nav class="navbar"><div id="navigation"><ul class="nav navbar-nav">
<li class="active"><a href="/exempelscout">Exempel Scoutk&#229;r</a></li>
<li class="dropdown "><a href="#" class="dropdown-toggle" data-toggle="dropdown">Avdelningar <span class="caret"></span></a>
<ul class="dropdown-menu">
  <li class="  "><a href="/exempelscout-sparare-gruppa">Sp&#229;rare Grupp A</a></li>
  <li class="  "><a href="/exempelscout-upptackare-gruppb">Uppt&#228;ckare Grupp B</a></li>
</ul></li>
</ul></div>
<div id="grouped-navigation"></div>
</nav></body></html>
"""


class _Club(wc.SvenskalagWebClient):
    def __init__(self, domain: str) -> None:
        super().__init__(None, domain, "", "", "")  # type: ignore[arg-type]
        self.fetched: list[str] = []

    async def _fetch(self, url, post_data=None):
        self.fetched.append(url)
        return url, CLUB_PAGE


def test_club_address_keeps_the_club_only_under_svenskalag():
    assert cf._clean_domain("https://www.svenskalag.se/exempelscout") == (
        "www.svenskalag.se/exempelscout"
    )
    assert cf._clean_domain("www.svenskalag.se/ExempelScout/kalender/") == (
        "www.svenskalag.se/exempelscout"
    )
    assert cf._clean_domain("svenskalag.se/exempelscout?x=1") == (
        "svenskalag.se/exempelscout"
    )
    # Own domains keep just the host, as before.
    assert (
        cf._clean_domain("https://www.exempelklubb.se/lag-a/") == "www.exempelklubb.se"
    )
    assert cf._clean_domain("www.svenskalag.se") == "www.svenskalag.se"


def test_team_pages_use_the_host_and_club_pages_the_club_root():
    client = _Club("www.svenskalag.se/exempelscout")
    client._team_slug = "exempelscout-sparare-gruppa"
    assert client._url("kalender") == (
        "https://www.svenskalag.se/exempelscout-sparare-gruppa/kalender"
    )
    assert client._edit_page_url("123", False, root=True) == (
        "https://www.svenskalag.se/exempelscout/kalender/redigera-aktivitet/123"
    )
    assert client._domain_matches("www.svenskalag.se")


def test_own_domain_club_root_is_unchanged():
    client = _Club("www.exempelklubb.se")
    assert client._edit_page_url("123", False, root=True) == (
        "https://www.exempelklubb.se/kalender/redigera-aktivitet/123"
    )


def test_team_picker_reads_the_club_page_and_lists_it_first():
    client = _Club("www.svenskalag.se/exempelscout")
    teams = asyncio.run(client.async_get_public_club_teams())
    assert client.fetched == ["https://www.svenskalag.se/exempelscout/"]
    assert teams is not None
    assert [t["slug"] for t in teams] == [
        "exempelscout",
        "exempelscout-sparare-gruppa",
        "exempelscout-upptackare-gruppb",
    ]
    assert teams[0]["name"] == "Exempel Scoutkår"


def test_own_domain_picker_does_not_add_a_club_entry():
    client = _Club("www.exempelklubb.se")
    teams = asyncio.run(client.async_get_public_club_teams())
    assert client.fetched == ["https://www.exempelklubb.se/"]
    assert teams is not None
    assert teams[0]["slug"] == "exempelscout-sparare-gruppa"


# --- the public club search (www.svenskalag.se/sok) -------------------------
# Same shape as the site's __data.json; the clubs are invented.

SEARCH_PAYLOAD = {
    "type": "data",
    "nodes": [
        {"type": "skip"},
        {
            "type": "data",
            "data": [
                {"results": 1, "totalCount": 16},
                [2, 11],
                {
                    "userName": 3,
                    "clubName": 4,
                    "sportName": 5,
                    "communeName": 6,
                    "headClubmarkId": 7,
                    "clubID": 8,
                },
                "exempelscout",
                "Exempel Scoutkår",
                "Scouting",
                "Exempelby",
                None,
                111,
                "Exempel IF",
                "exempelif",
                {
                    "userName": 10,
                    "clubName": 9,
                    "sportName": 7,
                    "communeName": 6,
                    "headClubmarkId": -1,
                },
                0,
                0,
                0,
                0,
                2,
            ],
        },
    ],
}


def test_search_payload_is_decoded():
    assert search._parse_club_search(SEARCH_PAYLOAD) == [
        {
            "slug": "exempelscout",
            "name": "Exempel Scoutkår",
            "sport": "Scouting",
            "commune": "Exempelby",
        },
        {
            "slug": "exempelif",
            "name": "Exempel IF",
            "sport": None,
            "commune": "Exempelby",
        },
    ]


def test_decoder_handles_refs_and_constants():
    root = search._decode_sveltekit([{"a": 1, "b": -1, "c": 2}, [3, 3], "x", "y"])
    assert root == {"a": ["y", "y"], "b": None, "c": "x"}


def test_search_ignores_odd_payloads_and_bad_slugs():
    assert search._parse_club_search({"nodes": [{"type": "data", "data": [5]}]}) == []
    assert search._parse_club_search("nej") == []
    bad = {
        "nodes": [
            {"type": "data", "data": [{"results": 1}, [2], {"userName": 3}, "../evil"]}
        ]
    }
    assert search._parse_club_search(bad) == []


def test_search_with_no_hits_and_a_leading_filter_node():
    payload = {
        "type": "data",
        "nodes": [
            {"type": "skip"},
            # Sent first when arriving from another page: the filter lists.
            {"type": "data", "data": [{"communes": 1, "sports": 1}, []]},
            {"type": "data", "data": [{"results": 1, "totalCount": 2}, [], 0]},
        ],
    }
    assert search._parse_club_search(payload) == []
    payload["nodes"][2] = SEARCH_PAYLOAD["nodes"][1]
    assert [c["slug"] for c in search._parse_club_search(payload)] == [
        "exempelscout",
        "exempelif",
    ]


class _Resp:
    status = 200

    async def text(self):
        import json

        return json.dumps(SEARCH_PAYLOAD)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class _Session:
    def __init__(self):
        self.urls = []

    def get(self, url, timeout=None):
        self.urls.append(url)
        return _Resp()


def test_search_calls_the_public_json_once():
    session = _Session()
    clubs = asyncio.run(search.async_search_clubs(session, "exempel å"))
    assert [c["slug"] for c in clubs] == ["exempelscout", "exempelif"]
    assert session.urls == [
        (
            "https://www.svenskalag.se/sok/__data.json?q=exempel+%C3%A5&page=1"
            "&communeId=&sportId="
        )
    ]


def test_flow_tells_names_from_addresses_and_labels_hits():
    assert cf._looks_like_address("www.exempelklubb.se")
    assert cf._looks_like_address("www.svenskalag.se/exempelscout")
    assert not cf._looks_like_address("exempel scoutkår")
    assert (
        cf._club_label({"name": "Exempel IF", "sport": None, "commune": "Exempelby"})
        == "Exempel IF – Exempelby"
    )
    assert cf._club_label({"name": "X", "sport": None, "commune": None}) == "X"


if __name__ == "__main__":
    import inspect

    for name, func in sorted(globals().items()):
        if name.startswith("test_") and inspect.isfunction(func):
            func()
    print("All tests passed")
