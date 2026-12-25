"""Answering an invitation: the web client's reply call and the reply service.

Runs with pytest, or directly with: python3 tests/test_reply.py
The answer box below follows the real markup of invites/attendancebox; names
and ids are invented.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import pathlib
import sys
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import conftest  # noqa: F401  (stubs for standalone runs)
import test_config_flow_naming  # noqa: F401  (registers the svenskalag package)

wc = importlib.import_module("svenskalag.web_client")
act = importlib.import_module("svenskalag.web_activity")
const = importlib.import_module("svenskalag.const")
ReplyChoice = const.ReplyChoice

TEAM = "exempelklubb-innebandy-p2015"
ACTIVITY = 81000001
MEMBER_A = "9100001"
MEMBER_B = "9100002"
BADGES = {"yes": ("success", "Kommer"), "no": ("danger", "Kan ej")}


def _member_block(member_id: str, name: str, state: str) -> str:
    if state in BADGES:
        kind, label = BADGES[state]
        badge = f'<span class="sl-badge sl-badge-{kind} rounded">{label}</span>'
    else:
        badge = '<span class="sl-badge rounded">Ej svarat</span>'
    edit = ""
    if state in BADGES:
        accept = " active" if state == "yes" else ""
        decline = " active" if state == "no" else ""
        edit = (
            '<tr class="row-expandable"><td colspan="4">'
            '<div class="edit-reply-buttons">'
            '<label class="reply-button primary active">Ändra svar</label>'
            f'<label class="reply-button decline active" data-memberid="{member_id}">'
            "Ta bort svar</label></div>"
            '<div class="reply-buttons">'
            f'<label class="reply-button accept{accept}">Kommer</label>'
            f'<label class="reply-button decline{decline}">Kan ej</label>'
            "</div></td></tr>"
        )
    return (
        f'<tbody data-memberid="{member_id}">'
        '<tr class="row-clickable reply-status"><td></td>'
        f"<td><b>{name}</b><br /></td><td>{badge}</td></tr>{edit}</tbody>"
    )


def _box(states: dict[str, str]) -> str:
    names = {MEMBER_A: "Test Barn A", MEMBER_B: "Test Barn B"}
    blocks = "".join(_member_block(m, names[m], s) for m, s in states.items())
    others = (
        '<div id="attendanceList"><table><tbody data-memberid="9199999">'
        "<tr><td><b>Annan Spelare</b></td></tr></tbody></table></div>"
    )
    return (
        f'<table class="content-block-table">{blocks}</table><h3>Anmälda</h3>{others}'
    )


class _Client(wc.SvenskalagWebClient):
    """Fakes the site: the answer box reflects each saved answer."""

    def __init__(self, states: dict[str, str], *, expired: bool = False) -> None:
        super().__init__(None, "www.exempelklubb.se", TEAM, "u", "p")  # type: ignore[arg-type]
        self._logged_in = True
        self.states = dict(states)
        self.expired = expired
        self.logins = 0
        self.posts: list[tuple[str, dict[str, str]]] = []
        self.post_reply = '{"status":"OK"}'

    async def async_login(self) -> None:
        self.logins += 1
        self.expired = False
        self._logged_in = True

    async def _fetch(self, url, post_data=None):
        assert "/invites/attendancebox" in url
        assert f"scheduleid={ACTIVITY}" in url
        return url, (_box({}) if self.expired else _box(self.states))

    async def _async_post_form(self, url, form):
        self.posts.append((url, dict(form)))
        path = urlsplit(url).path
        if path.endswith("/invites/savereply"):
            self.states[form["memberId"]] = (
                "yes" if form["attending"] == "true" else "no"
            )
            return url, self.post_reply
        member = path.rsplit("/", 1)[-1]
        self.states[member] = "unanswered"
        return url, "OK"


def _run(coro):
    return asyncio.run(coro)


def test_attending_posts_the_form_and_returns_new_answers():
    client = _Client({MEMBER_A: "unanswered", MEMBER_B: "no"})
    replies = _run(
        client.async_reply(ACTIVITY, ReplyChoice.ATTENDING, "test barn a", "kommer")
    )
    url, form = client.posts[0]
    assert urlsplit(url).path == f"/{TEAM}/invites/savereply"
    assert dict(parse_qsl(urlsplit(url).query, keep_blank_values=True)) == {"code": ""}
    assert form == {
        "memberId": MEMBER_A,
        "scheduleId": str(ACTIVITY),
        "attending": "true",
        "comment": "kommer",
    }
    assert replies == [
        {"name": "Test Barn A", "response": "yes"},
        {"name": "Test Barn B", "response": "no"},
    ]
    # The cache holds the new answers, so the next refresh keeps them.
    assert client._reply_cache[ACTIVITY][1][0]["response"] == "yes"


def test_not_attending_without_comment():
    client = _Client({MEMBER_A: "yes"})
    replies = _run(client.async_reply(ACTIVITY, ReplyChoice.NOT_ATTENDING))
    _, form = client.posts[0]
    assert form["attending"] == "false"
    assert "comment" not in form
    assert replies == [{"name": "Test Barn A", "response": "no"}]


def test_no_reply_takes_the_answer_back():
    client = _Client({MEMBER_A: "yes", MEMBER_B: "yes"})
    replies = _run(client.async_reply(ACTIVITY, ReplyChoice.NO_REPLY, "Test Barn B"))
    url, form = client.posts[0]
    assert urlsplit(url).path == f"/{TEAM}/invites/removeattendance/{MEMBER_B}"
    assert f"scheduleid={ACTIVITY}" in url
    assert form == {}
    assert replies[1] == {"name": "Test Barn B", "response": "unanswered"}


def test_person_is_required_when_several_are_invited():
    client = _Client({MEMBER_A: "unanswered", MEMBER_B: "unanswered"})
    try:
        _run(client.async_reply(ACTIVITY, ReplyChoice.ATTENDING))
    except act.ReplyPersonNotFound as err:
        assert err.names == ["Test Barn A", "Test Barn B"]
    else:
        raise AssertionError("expected ReplyPersonNotFound")
    assert client.posts == []


def test_unknown_person_is_refused_and_others_on_the_page_are_not_offered():
    client = _Client({MEMBER_A: "unanswered"})
    try:
        _run(client.async_reply(ACTIVITY, ReplyChoice.ATTENDING, "Annan Spelare"))
    except act.ReplyPersonNotFound as err:
        assert err.names == ["Test Barn A"]
    else:
        raise AssertionError("expected ReplyPersonNotFound")
    assert client.posts == []


def test_not_invited_after_a_fresh_login():
    client = _Client({})
    try:
        _run(client.async_reply(ACTIVITY, ReplyChoice.ATTENDING))
    except act.ReplyNotInvited:
        pass
    else:
        raise AssertionError("expected ReplyNotInvited")
    assert client.logins == 1


def test_expired_session_logs_in_again():
    client = _Client({MEMBER_A: "unanswered"}, expired=True)
    replies = _run(client.async_reply(ACTIVITY, ReplyChoice.ATTENDING))
    assert client.logins == 1
    assert replies == [{"name": "Test Barn A", "response": "yes"}]


def test_unexpected_answer_from_the_site_is_an_error():
    client = _Client({MEMBER_A: "unanswered"})
    client.post_reply = "<html>login</html>"
    try:
        _run(client.async_reply(ACTIVITY, ReplyChoice.ATTENDING))
    except wc.SvenskalagError as err:
        assert not isinstance(err, act.ReplyPersonNotFound)
    else:
        raise AssertionError("expected SvenskalagError")


def test_parser_reads_all_three_states_from_the_box():
    replies = act._parse_member_replies(_box({MEMBER_A: "no", MEMBER_B: "unanswered"}))
    assert [(r["name"], r["response"]) for r in replies] == [
        ("Test Barn A", "no"),
        ("Test Barn B", "unanswered"),
    ]
    assert json.dumps(replies)  # plain data, safe for attributes


_TESTS = [
    test_attending_posts_the_form_and_returns_new_answers,
    test_not_attending_without_comment,
    test_no_reply_takes_the_answer_back,
    test_person_is_required_when_several_are_invited,
    test_unknown_person_is_refused_and_others_on_the_page_are_not_offered,
    test_not_invited_after_a_fresh_login,
    test_expired_session_logs_in_again,
    test_unexpected_answer_from_the_site_is_an_error,
    test_parser_reads_all_three_states_from_the_box,
]

if __name__ == "__main__":
    failures = 0
    for test in _TESTS:
        try:
            test()
            print(f"PASS {test.__name__}")
        except AssertionError as err:
            failures += 1
            print(f"FAIL {test.__name__}: {err}")
    if failures:
        raise SystemExit(f"{failures} test(s) failed")
    print("All tests passed")
