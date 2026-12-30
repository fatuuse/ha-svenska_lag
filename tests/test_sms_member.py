"""Tests for sending an SMS to one member (recipient_type "member").

Runs with pytest, or directly with: python3 tests/test_sms_member.py
All ids below are invented.
"""

from __future__ import annotations

import asyncio

from test_sms_roster import wc

ROSTER = {
    "players": [
        {"user_id": 1001, "guardian_ids": [1002, 1003]},
        {"user_id": 1004, "guardian_ids": []},
    ],
    "leaders": [{"user_id": 2001, "guardian_ids": []}],
}


class _FakeClient(wc.SvenskalagWebClient):
    def __init__(self) -> None:
        super().__init__(None, "www.exempelklubb.se", "exempelklubb-p15", "u", "p")  # type: ignore[arg-type]
        self.payloads: list[dict] = []

    async def _async_fetch_sms_roster(self, team_id):
        return ROSTER

    async def _async_post_json(self, url, payload):
        self.payloads.append(payload)
        return {"success": True}


def _send(client, **kwargs):
    return asyncio.run(
        client.async_send_sms(
            wc.SmsRecipientType.MEMBER,
            "Hej",
            team_id=222,
            sender_no="070-000 00 00",
            **kwargs,
        )
    )


def test_member_send_targets_only_that_user():
    client = _FakeClient()
    _send(client, member_user_id=1004)
    (payload,) = client.payloads
    assert payload["userIds"] == [1004]
    assert payload["includeGuardians"] is False
    assert payload["guardianIdsByUser"] == {}


def test_leader_can_be_chosen_as_member():
    client = _FakeClient()
    _send(client, member_user_id=2001)
    assert client.payloads[0]["userIds"] == [2001]


def test_member_not_in_roster_is_refused_without_sending():
    client = _FakeClient()
    try:
        _send(client, member_user_id=9999)
    except wc.SvenskalagError:
        pass
    else:
        raise AssertionError("expected SvenskalagError")
    assert client.payloads == []


def test_member_without_id_is_refused():
    client = _FakeClient()
    try:
        _send(client)
    except wc.SvenskalagError:
        pass
    else:
        raise AssertionError("expected SvenskalagError")
    assert client.payloads == []


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except AssertionError as err:
                failures += 1
                print(f"FAIL {name}: {err!r}")
    raise SystemExit(1 if failures else 0)
