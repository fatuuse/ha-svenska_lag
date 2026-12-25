"""Team kind from the calendar page, and which activity each sensor picks.

Runs with pytest, or directly with: python3 tests/test_team_kind.py
Relies on the shared Home Assistant stubs installed by conftest.py. The pages
are invented; the markup follows the real calendar filter and ad targeting.
"""

from __future__ import annotations

import importlib
import pathlib
import sys
from datetime import datetime, timedelta

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import conftest  # noqa: F401  (installs the stubs as a side effect)
import test_missing_invite as tmi

co = importlib.import_module("svenskalag.coordinator")
wc = importlib.import_module("svenskalag.web_client")
TeamKind = importlib.import_module("svenskalag.const").TeamKind

NOW = tmi.NOW


def _page(sport: str, options: list[tuple[str, str]]) -> str:
    opts = "".join(f'<option value="{v}">{n}</option>' for v, n in options)
    return (
        "<html><head><script>"
        f'googletag.pubads().setTargeting("Sport", "{sport}");'
        "</script></head><body>"
        f'<select id="EventTypeId" name="EventTypeId">{opts}</select>'
        '<select id="Year"><option value="2026">2026</option></select>'
        "</body></html>"
    )


BASE_TYPES = [
    ("-1", "F&#246;reningsaktiviteter"),
    ("9", "Arbetspass"),
    ("10", "L&#228;ger"),
    ("2", "M&#246;ten"),
    ("1", "Tr&#228;ningar"),
    ("5", "T&#228;vlingar"),
    ("8", "Utbildningar"),
    ("4", "&#214;vrigt"),
]
TEAM_TYPES = [*BASE_TYPES, ("6", "Cuper"), ("7", "Matcher"), ("75", "Matcher (Hemma)")]


def test_profile_of_team_sport_has_matches():
    profile = wc._parse_team_profile(_page("Innebandy", TEAM_TYPES))
    assert profile == {
        "sport": "Innebandy",
        "eventTypes": [1, 2, 4, 5, 6, 7, 8, 9, 10, 75],
    }
    assert co.team_kind(profile) is TeamKind.TEAM_SPORT


def test_profile_ignores_year_select_and_negative_values():
    profile = wc._parse_team_profile(_page("Friidrott", BASE_TYPES))
    assert profile is not None
    assert 2026 not in profile["eventTypes"]
    assert -1 not in profile["eventTypes"]
    assert co.team_kind(profile) is TeamKind.INDIVIDUAL_SPORT


def test_scouting_by_sport():
    profile = wc._parse_team_profile(_page("Scouting", BASE_TYPES))
    assert co.team_kind(profile) is TeamKind.SCOUTING


def test_page_without_profile():
    assert wc._parse_team_profile("<html><body>Inget här</body></html>") is None
    assert co.team_kind(None) is None


def test_sport_without_filter_still_counts():
    profile = wc._parse_team_profile(_page("Golf", []))
    assert profile == {"sport": "Golf", "eventTypes": []}
    assert co.team_kind(profile) is TeamKind.INDIVIDUAL_SPORT


def _process(activities: list[dict], profile: dict | None) -> co.SvenskalagData:
    raw = tmi._raw(activities)
    for item, activity in zip(raw["activities"], activities, strict=True):
        item["typeId"] = activity["type_id"]
    raw["profile"] = profile
    original_now, original_parse = co.dt_util.now, co.dt_util.parse_datetime
    co.dt_util.now = lambda: NOW
    co.dt_util.parse_datetime = lambda value: datetime.fromisoformat(value)
    try:
        return co.SvenskalagCoordinator._process(raw)
    finally:
        co.dt_util.now, co.dt_util.parse_datetime = original_now, original_parse


def _act(i: int, days: int, type_id: int | None, *, game: bool = False) -> dict:
    return tmi._activity(
        id=i,
        title=f"Aktivitet {i}",
        is_game=game,
        type_id=type_id,
        start=NOW + timedelta(days=days),
    )


def test_training_skips_meetings_and_competitions():
    data = _process(
        [_act(1, 1, 2), _act(2, 2, 5), _act(3, 3, 1), _act(4, 4, 7, game=True)],
        {"sport": "Friidrott", "eventTypes": [1, 2, 5]},
    )
    assert data.next_meeting is not None and data.next_meeting["id"] == 1
    assert data.next_competition is not None and data.next_competition["id"] == 2
    assert data.next_training is not None and data.next_training["id"] == 3
    assert data.next_match is not None and data.next_match["id"] == 4
    assert data.sport == "Friidrott"
    assert data.team_kind is TeamKind.INDIVIDUAL_SPORT


def test_untyped_non_match_is_still_training():
    data = _process([_act(1, 1, None)], None)
    assert data.next_training is not None and data.next_training["id"] == 1
    assert data.next_meeting is None
    assert data.next_competition is None
    assert data.team_kind is None


def test_match_typed_as_competition_is_not_a_competition():
    data = _process([_act(1, 1, 5, game=True)], None)
    assert data.next_competition is None


def test_title_says_cancelled():
    for title in (
        "Sportlov - inget scoutmöte",
        "Påsklov – inget scoutmöte",
        "Ingen träning idag",
        "Träning inställd",
        "Match INSTÄLLD",
    ):
        assert co.title_says_cancelled(title), title
    for title in (
        "Tampens scoutmöte - Knopar",
        "Ingen anmälan krävs - träning",
        "Ingenjörsträff",
        "Scoutmöte: ingen packning behövs",
        None,
    ):
        assert not co.title_says_cancelled(title), title


def test_placeholder_is_not_the_next_meeting():
    placeholder = _act(1, 1, 2)
    placeholder["title"] = "Sportlov - inget scoutmöte"
    meeting = _act(2, 8, 2)
    meeting["title"] = "Scoutmöte - Knopar"
    data = _process(
        [placeholder, meeting], {"sport": "Scouting", "eventTypes": [1, 2, 5]}
    )
    assert data.next_meeting is not None and data.next_meeting["id"] == 2
    assert data.upcoming_count == 1
    assert data.activities[0]["cancelled"] is True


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
