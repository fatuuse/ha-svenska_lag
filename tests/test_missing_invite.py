"""Tests for the "missing_invites" list computed in coordinator._process.

Runs with pytest, or directly with: python3 tests/test_missing_invite.py
Relies on the shared Home Assistant stubs installed by conftest.py.
"""

from __future__ import annotations

import pathlib
import sys
import types
from datetime import UTC, datetime, timedelta

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG_DIR = ROOT / "custom_components" / "svenskalag"

if __name__ == "__main__":
    # Standalone run: install the same stubs pytest's conftest.py provides.
    sys.path.insert(0, str(ROOT / "tests"))
    import conftest  # noqa: F401  (installs the stubs as a side effect)

pkg = types.ModuleType("svenskalag")
pkg.__path__ = [str(PKG_DIR)]
sys.modules.setdefault("svenskalag", pkg)

from svenskalag import coordinator as co

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def _activity(**overrides) -> dict:
    start = overrides.pop("start", NOW + timedelta(days=5))
    base = {
        "id": 1,
        "title": "Match mot X",
        "type": "Match",
        "team": "P2015",
        "is_game": True,
        "opponent": "X",
        "is_home": True,
        "start": start,
        "end": start + timedelta(hours=1),
        "location": "Exempelvallen",
        "gathering_at": None,
        "gathering_location": None,
        "cancelled": False,
        "postponed": False,
        "reply_deadline": None,
        "withdraw_deadline": None,
        "attending": None,
        "replied_at": None,
        "invited_at": None,
        "planned_invite_at": None,
        "recipients": None,
        "invitation_message": None,
        "type_id": None,
        "team_id": 51754,
        "reply_comment": None,
        "reply_url": None,
        "web_url": None,
        "attending_count": None,
        "attending_leaders": None,
        "attending_players": None,
        "member_replies": None,
    }
    base.update(overrides)
    return base


def _raw(activities: list[dict]) -> dict:
    raw_activities = []
    for a in activities:
        raw = {
            "id": a["id"],
            "title": a["title"],
            "typeName": a["type"],
            "teamName": a["team"],
            "isGame": a["is_game"],
            "opponent": a["opponent"],
            "isHome": a["is_home"],
            "startsAt": a["start"].isoformat(),
            "endsAt": a["end"].isoformat() if a["end"] else None,
            "location": a["location"],
            "isCancelled": a["cancelled"],
            "isPostponed": a["postponed"],
            "teamId": a["team_id"],
        }
        invitation: dict = {}
        if a["invited_at"] is not None:
            invitation["invitedAt"] = a["invited_at"].isoformat()
        if a["planned_invite_at"] is not None:
            invitation["plannedAt"] = a["planned_invite_at"].isoformat()
        raw["invitation"] = invitation
        if a["member_replies"] is not None:
            raw["memberReplies"] = a["member_replies"]
        if a["reply_deadline"] is not None:
            raw["replyDeadline"] = a["reply_deadline"].isoformat()
        raw_activities.append(raw)
    return {"person": {"firstName": "Test"}, "activities": raw_activities}


def _process(
    activities: list[dict], window_days: int = 14, **raw_extra: object
) -> co.SvenskalagData:
    # The shared conftest stub's parse_datetime always returns None (nothing
    # else in the suite needs it to actually parse), so swap in a real ISO
    # parser for the duration of this test.
    original_now = co.dt_util.now
    original_parse = co.dt_util.parse_datetime
    co.dt_util.now = lambda: NOW
    co.dt_util.parse_datetime = lambda value: datetime.fromisoformat(value)
    try:
        return co.SvenskalagCoordinator._process(
            {**_raw(activities), **raw_extra}, window_days
        )
    finally:
        co.dt_util.now = original_now
        co.dt_util.parse_datetime = original_parse


def test_activity_without_invite_within_window_is_flagged():
    activity = _activity(start=NOW + timedelta(days=5), invited_at=None)
    data = _process([activity])
    assert len(data.missing_invites) == 1
    assert data.missing_invites[0]["title"] == "Match mot X"


def test_activity_with_invite_sent_is_not_flagged():
    activity = _activity(
        start=NOW + timedelta(days=5), invited_at=NOW - timedelta(days=1)
    )
    data = _process([activity])
    assert data.missing_invites == []


def test_activity_further_out_than_the_window_is_not_flagged():
    activity = _activity(
        start=NOW + timedelta(days=co.MISSING_INVITE_WINDOW_DAYS + 1), invited_at=None
    )
    data = _process([activity])
    assert data.missing_invites == []


def test_activity_right_at_the_window_edge_is_flagged():
    activity = _activity(
        start=NOW + timedelta(days=co.MISSING_INVITE_WINDOW_DAYS), invited_at=None
    )
    data = _process([activity])
    assert len(data.missing_invites) == 1


def test_cancelled_activity_is_never_flagged():
    activity = _activity(start=NOW + timedelta(days=5), invited_at=None, cancelled=True)
    data = _process([activity])
    assert data.missing_invites == []


def test_training_before_a_match_does_not_hide_the_matchs_missing_invite():
    training = _activity(
        id=1,
        title="Träning",
        is_game=False,
        start=NOW + timedelta(days=2),
        invited_at=NOW - timedelta(days=1),
    )
    match = _activity(
        id=2, title="Match mot Y", start=NOW + timedelta(days=10), invited_at=None
    )
    data = _process([training, match])
    titles = {a["title"] for a in data.missing_invites}
    assert titles == {"Match mot Y"}


def test_a_closer_match_does_not_hide_a_further_matchs_missing_invite():
    """The scenario discussed with the user: two matches, only the nearer one
    is ever "next_match", but both should still be caught by this list."""
    near_match = _activity(
        id=1,
        title="Match A",
        start=NOW + timedelta(days=3),
        invited_at=NOW - timedelta(days=1),
    )
    far_match = _activity(
        id=2, title="Match B", start=NOW + timedelta(days=10), invited_at=None
    )
    data = _process([near_match, far_match])
    titles = {a["title"] for a in data.missing_invites}
    assert titles == {"Match B"}


def test_window_follows_the_configured_days():
    activity = _activity(start=NOW + timedelta(days=10), invited_at=None)
    assert len(_process([activity], window_days=14).missing_invites) == 1
    assert _process([activity], window_days=7).missing_invites == []
    far = _activity(start=NOW + timedelta(days=25), invited_at=None)
    assert len(_process([far], window_days=30).missing_invites) == 1


def test_family_member_without_answer_needs_reply():
    unanswered = _activity(
        start=NOW + timedelta(days=3),
        member_replies=[
            {"name": "Test Barn A", "response": "yes"},
            {"name": "Test Barn B", "response": "unanswered"},
        ],
    )
    answered = _activity(
        id=2,
        start=NOW + timedelta(days=4),
        member_replies=[{"name": "Test Barn A", "response": "no"}],
    )
    data = _process([unanswered, answered])
    assert [a["id"] for a in data.needs_reply] == [unanswered["id"]]


def test_passed_deadline_does_not_need_reply():
    activity = _activity(
        start=NOW + timedelta(days=3),
        reply_deadline=NOW - timedelta(hours=1),
        member_replies=[{"name": "Test Barn A", "response": "unanswered"}],
    )
    assert _process([activity]).needs_reply == []


def test_no_invite_access_flags_nothing():
    # Not an admin on the team: no activity has an invitation date.
    activity = _activity(start=NOW + timedelta(days=5), invited_at=None)
    data = _process([activity], invitesVisible=False)
    assert data.missing_invites == []
    assert data.invites_visible is False


def test_invite_access_is_assumed_when_not_reported():
    # The person key client doesn't report it.
    activity = _activity(start=NOW + timedelta(days=5), invited_at=None)
    data = _process([activity])
    assert data.invites_visible is True
    assert len(data.missing_invites) == 1


_TESTS = [
    test_no_invite_access_flags_nothing,
    test_invite_access_is_assumed_when_not_reported,
    test_family_member_without_answer_needs_reply,
    test_passed_deadline_does_not_need_reply,
    test_activity_without_invite_within_window_is_flagged,
    test_activity_with_invite_sent_is_not_flagged,
    test_activity_further_out_than_the_window_is_not_flagged,
    test_activity_right_at_the_window_edge_is_flagged,
    test_cancelled_activity_is_never_flagged,
    test_training_before_a_match_does_not_hide_the_matchs_missing_invite,
    test_a_closer_match_does_not_hide_a_further_matchs_missing_invite,
    test_window_follows_the_configured_days,
]


def _run() -> None:
    failures = 0
    for test in _TESTS:
        try:
            test()
        except AssertionError as err:
            failures += 1
            print(f"FAIL {test.__name__}: {err}")
        else:
            print(f"PASS {test.__name__}")
    total = len(_TESTS)
    print(f"\n{total - failures}/{total} passed")
    if failures:
        sys.exit(1)


if __name__ == "__main__":
    _run()
