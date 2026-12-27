"""Activity, presence and SMS pages: replies, gathering, counts, attendance and recipients.

Split out of web_client.py. Pure parsing: no network access and no Home
Assistant state, so it is tested without a running instance.
"""

from __future__ import annotations

import html
import re
from datetime import time as time_of_day
from html.parser import HTMLParser
from typing import Any, Final

from .api import SvenskalagError
from .web_pages import (
    _SCRIPT_RE,
    _count_top_level_entries,
    _extract_bracket_field,
    _extract_int_field,
    _find_matching_bracket,
    _split_top_level,
)

# The page the site shows for a removed activity or occurrence.
_DELETED_RE: Final = re.compile(r"Aktiviteten\s+(?:är|&#228;r|&auml;r)\s+borttagen")


def page_says_deleted(page: str) -> bool:
    """True if the page is the site's "Aktiviteten är borttagen" page."""
    return _DELETED_RE.search(page) is not None


class ReplyNotInvited(SvenskalagError):
    """No one on the account is invited to the activity, so there is no one to answer for."""


class ReplyPersonNotFound(SvenskalagError):
    """The named person isn't among those on the account invited to the activity."""

    def __init__(self, names: list[str]) -> None:
        super().__init__("Personen finns inte bland de kallade")
        self.names = names


class _MemberReplyParser(HTMLParser):
    """Each family member's answer on a logged-in activity page.

    One <tbody data-memberid="…"> per person on the account who is invited,
    the name in its first <b>, and either an active answer button
    (.reply-button.accept / .decline with "active" or "selected") or a badge
    (<span class="sl-badge">Kommer | Kan ej | Ej svarat</span>).
    Layout as also read by svenskalag-cli (MIT).
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.members: list[dict[str, Any]] = []
        self._member: dict[str, Any] | None = None
        self._capture: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        classes = (attr.get("class") or "").split()
        if tag == "tbody":
            member_id = attr.get("data-memberid") or attr.get("data-member-id")
            if member_id:
                self._member = {
                    "member_id": member_id,
                    "name": "",
                    "button": None,
                    "badges": [],
                    "_name_done": False,
                }
            return
        if self._member is None:
            return
        if tag == "b" and not self._member["_name_done"]:
            self._capture = "name"
        elif tag == "span" and "sl-badge" in classes:
            self._member["badges"].append("")
            self._capture = "badge"
        if "reply-button" in classes and ({"active", "selected"} & set(classes)):
            if "accept" in classes:
                self._member["button"] = "yes"
            elif "decline" in classes:
                self._member["button"] = "no"
        if tag == "input" and "checked" in attr and self._member["button"] is None:
            # A checked radio inside the answer label also marks the answer.
            value = (attr.get("value") or "").casefold()
            if value in ("1", "true", "yes", "accept"):
                self._member["button"] = "yes"
            elif value in ("0", "false", "no", "decline"):
                self._member["button"] = "no"

    def handle_endtag(self, tag: str) -> None:
        if self._member is None:
            return
        if tag == "b" and self._capture == "name":
            self._member["_name_done"] = True
            self._capture = None
        elif tag == "span" and self._capture == "badge":
            self._capture = None
        elif tag == "tbody":
            self._finish(self._member)
            self._member = None

    def handle_data(self, data: str) -> None:
        if self._member is None or self._capture is None:
            return
        if self._capture == "name":
            self._member["name"] += data
        else:
            self._member["badges"][-1] += data

    def _finish(self, member: dict[str, Any]) -> None:
        badges = [" ".join(b.split()).casefold() for b in member["badges"]]
        response = member["button"]
        if response is None:
            if "kommer" in badges:
                response = "yes"
            elif "kan ej" in badges or "kommer ej" in badges:
                response = "no"
            else:
                response = "unanswered"
        self.members.append(
            {
                "member_id": member["member_id"],
                "name": " ".join(member["name"].split()) or None,
                "response": response,
            }
        )


# The page's "Anmälda" list (everyone's answers, in tabs) also uses
# <tbody data-memberid>; only the part above it is about the account's own family.
_GATHERING_RE: Final = re.compile(
    r'<b class="grey">\s*Samling:\s*(\d{1,2})[:.](\d{2})\s*(?:,\s*([^<]*?))?\s*</b>'
)


def _parse_gathering(html_text: str) -> tuple[time_of_day, str | None] | None:
    """ "Samling: 18:00" or "Samling: 18:00, <place>" from an activity page."""
    match = _GATHERING_RE.search(html_text)
    if match is None:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        return None
    place = html.unescape(match.group(3) or "").strip() or None
    return time_of_day(hour, minute), place


_ANSWER_TAB_RE: Final = re.compile(
    r'class="[^"]*\b(accept|decline|no-answer)\b[^"]*"[^>]*>[^<]*<br\s*/?>\s*(\d+)\+(\d+)'
)


_INVITED_TOTAL_RE: Final = re.compile(
    r"(\d+)\s+personer\s+(?:är|var|&#228;r)\s+kallade"
)


def _parse_activity_counts(html_text: str) -> dict[str, int]:
    """Counts shown on an activity page to anyone who may sign up.

    "Kommer 16+3", "Kan ej 3+5", "Kallade 2+3" (members+leaders) and
    "32 personer är kallade". Only the keys found are returned.
    """
    counts: dict[str, int] = {}
    names = {"accept": "attending", "decline": "declined", "no-answer": "unanswered"}
    for kind, members, leaders in _ANSWER_TAB_RE.findall(html_text):
        key = names[kind]
        if f"{key}_members" not in counts:
            counts[f"{key}_members"] = int(members)
            counts[f"{key}_leaders"] = int(leaders)
    total = _INVITED_TOTAL_RE.search(html_text)
    if total:
        counts["invited"] = int(total.group(1))
    return counts


_ATTENDANCE_LIST_RE: Final = re.compile(
    r'id="attendanceList"|<h3>\s*Anm(?:&#228;|ä)lda\s*</h3>', re.IGNORECASE
)


def _parse_member_replies(html_text: str) -> list[dict[str, Any]]:
    """The account's own family members' answers, never the full attendance list."""
    cut = _ATTENDANCE_LIST_RE.search(html_text)
    parser = _MemberReplyParser()
    parser.feed(html_text[: cut.start()] if cut else html_text)
    return parser.members


def _pick_member(members: list[dict[str, Any]], person: str | None) -> dict[str, Any]:
    """The family member to answer for: by name, or the only one invited."""
    if person:
        wanted = person.strip().casefold()
        for member in members:
            if member["name"].strip().casefold() == wanted:
                return member
    elif len(members) == 1:
        return members[0]
    raise ReplyPersonNotFound([m["name"] for m in members])


_ATTENDING_MEMBERS_RE = re.compile(
    r"""["']?attendingMembers["']?\s*[:=]\s*\[""",
    re.IGNORECASE,
)


def _parse_attending_count(html: str) -> tuple[int | None, list[str]]:
    """Return (number attending, found keys) from the presence page.

    Looks for the attendingMembers array in the head scripts and counts its
    top-level entries. This is not a JavaScript parser. Returns (None, []) if
    the field is missing, and (None, [...]) if the array is incomplete.
    """
    head = html.split("</head>", 1)[0]

    for match in _SCRIPT_RE.finditer(head):
        script = match.group(1)
        member_match = _ATTENDING_MEMBERS_RE.search(script)
        if not member_match:
            continue

        # The match ends just after the opening bracket.
        array_start = member_match.end() - 1
        array_end = _find_matching_bracket(script, array_start)
        if array_end is None:
            return None, ["attendingMembers"]

        array_content = script[array_start + 1 : array_end]
        return _count_top_level_entries(array_content), ["attendingMembers"]

    return None, []


_MEMBER_TYPES_RE = re.compile(
    r"""["']?(?:memberTypeIds|memberTypes)["']?\s*:\s*\[([^\]]*)\]""",
    re.IGNORECASE,
)


# The presence page's real attendee records carry a single memberTypeId (int)
# and isLeader/isPlayer booleans, not the memberTypeIds/memberTypes array
# above. That array form is kept as a fallback in case another page uses it.
_IS_LEADER_RE = re.compile(r"""["']?isLeader["']?\s*:\s*(true|false)""", re.IGNORECASE)


_MEMBER_TYPE_ID_RE = re.compile(r"""["']?memberTypeId["']?\s*:\s*(\d+)""")


_FIELD_NAME_RE = re.compile(r"""["']?([A-Za-z_]\w*)["']?\s*:""")


# Member type ids from the activity page: 1 = Spelare, 2 = Ledare.
LEADER_TYPE_ID = 2


PLAYER_TYPE_ID = 1


# Member type id on the "Nytt SMS" page's recipients: 4 = a player's own
# guardian (always nested inside that player's "guardians" list, never a
# top-level recipient on its own). Confirmed against real site traffic.
GUARDIAN_TYPE_ID = 4


def _parse_sms_recipients(entries_text: str) -> list[dict[str, Any]]:
    """Parse one role/team's recipients array body from the "Nytt SMS" page.

    Returns a list of {"user_id": int, "member_type_id": int,
    "guardian_ids": list[int]}. Field meanings confirmed against real site
    traffic: memberTypeId is 1 for a player, 2 for a leader; a player's own
    nested "guardians" list holds that player's guardians (memberTypeId 4),
    which never appear as their own top-level recipient entries.
    """
    recipients: list[dict[str, Any]] = []
    for entry in _split_top_level(entries_text):
        user_id = _extract_int_field(entry, "userId")
        member_type_id = _extract_int_field(entry, "memberTypeId")
        if user_id is None or member_type_id is None:
            continue
        guardian_ids: list[int] = []
        guardians_body = _extract_bracket_field(entry, "guardians")
        if guardians_body:
            for guardian_entry in _split_top_level(guardians_body):
                guardian_id = _extract_int_field(guardian_entry, "userId")
                if guardian_id is not None:
                    guardian_ids.append(guardian_id)
        recipients.append(
            {
                "user_id": user_id,
                "member_type_id": member_type_id,
                "guardian_ids": guardian_ids,
            }
        )
    return recipients


def _parse_sms_roster(
    html: str, team_id: int
) -> dict[str, list[dict[str, Any]]] | None:
    """Return one team's SMS recipients from the "Nytt SMS" page.

    Returns {"players": [...], "leaders": [...]}, each entry
    {"user_id": int, "guardian_ids": list[int]} (always [] for a leader).
    Returns None if the page carries no roleItems payload at all (site
    format changed, or the admin lacks rights to send SMS).
    """
    start = html.find("roleItems:")
    if start == -1:
        return None
    start += len("roleItems:")
    while start < len(html) and html[start] != "[":
        start += 1
    end = _find_matching_bracket(html, start)
    if end is None:
        return None
    roles_body = html[start + 1 : end]

    players: dict[int, list[int]] = {}
    leaders: set[int] = set()
    for role_entry in _split_top_level(roles_body):
        teams_body = _extract_bracket_field(role_entry, "teams")
        if not teams_body:
            continue
        for team_entry in _split_top_level(teams_body):
            if _extract_int_field(team_entry, "id") != team_id:
                continue
            recipients_body = _extract_bracket_field(team_entry, "recipients")
            if not recipients_body:
                continue
            for recipient in _parse_sms_recipients(recipients_body):
                if recipient["member_type_id"] == PLAYER_TYPE_ID:
                    players.setdefault(recipient["user_id"], recipient["guardian_ids"])
                elif recipient["member_type_id"] == LEADER_TYPE_ID:
                    leaders.add(recipient["user_id"])

    return {
        "players": [
            {"user_id": uid, "guardian_ids": gids} for uid, gids in players.items()
        ],
        "leaders": [{"user_id": uid, "guardian_ids": []} for uid in leaders],
    }


def _entry_member_types(entry: str) -> set[int] | None:
    """Member type ids for one attending member, or None if the entry has no type field."""
    match = _MEMBER_TYPES_RE.search(entry)
    if not match:
        return None
    body = match.group(1)
    if "{" in body:
        ids = re.findall(r"""["']?id["']?\s*:\s*(\d+)""", body)
    else:
        ids = re.findall(r"\d+", body)
    return {int(value) for value in ids}


def _entry_is_leader(entry: str) -> bool | None:
    """Whether one attending member is a leader (ledare), or None if unknown.

    isLeader is used first, since it already matches the site's own
    leader/player split and the real presence pages carry it. Falls back to
    a single memberTypeId, then to the older memberTypeIds/memberTypes array
    form, for pages that use a different shape.
    """
    is_leader_match = _IS_LEADER_RE.search(entry)
    if is_leader_match:
        return is_leader_match.group(1).lower() == "true"

    type_id_match = _MEMBER_TYPE_ID_RE.search(entry)
    if type_id_match:
        return int(type_id_match.group(1)) == LEADER_TYPE_ID

    member_types = _entry_member_types(entry)
    if member_types is None:
        return None
    return LEADER_TYPE_ID in member_types


def _parse_attendance_breakdown(html: str) -> dict[str, Any] | None:
    """Split the attending members into leaders and players.

    Players are everyone who is not a leader. That matches the activity page,
    which says "deltagare" means everyone except leaders. Returns None if the
    presence data is missing. leaders and players are None if the member
    entries have no member type field.
    """
    head = html.split("</head>", 1)[0]
    for match in _SCRIPT_RE.finditer(head):
        script = match.group(1)
        member_match = _ATTENDING_MEMBERS_RE.search(script)
        if not member_match:
            continue
        array_start = member_match.end() - 1
        array_end = _find_matching_bracket(script, array_start)
        if array_end is None:
            return None

        entries = _split_top_level(script[array_start + 1 : array_end])
        fields = (
            sorted({name for name in _FIELD_NAME_RE.findall(entries[0])})
            if entries
            else []
        )
        leader_flags = [_entry_is_leader(entry) for entry in entries]
        if any(flag is None for flag in leader_flags):
            return {
                "total": len(entries),
                "leaders": None,
                "players": None,
                "fields": fields,
            }

        leaders = sum(1 for flag in leader_flags if flag)
        return {
            "total": len(entries),
            "leaders": leaders,
            "players": len(entries) - leaders,
            "fields": fields,
        }
    return None


def _summarize_invites(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize one occurrence's invite rows from the invites endpoint.

    invitedAt is the latest initial invite that was sent. Reminders are counted
    separately. plannedAt is the next invite not sent yet, such as an automatic
    one scheduled in advance. Dates are compared as ISO strings.
    """
    sent_initial = sorted(
        (
            r
            for r in rows
            if r.get("isSent") and not r.get("isReminder") and r.get("date")
        ),
        key=lambda r: r["date"],
    )
    reminders = sum(1 for r in rows if r.get("isSent") and r.get("isReminder"))
    planned = sorted(
        (r for r in rows if not r.get("isSent") and r.get("date")),
        key=lambda r: r["date"],
    )
    last = sent_initial[-1] if sent_initial else None
    return {
        "invitedAt": last["date"] if last else None,
        "recipients": last.get("sentToAmount") if last else None,
        "reminders": reminders,
        "plannedAt": planned[0]["date"] if planned else None,
    }
