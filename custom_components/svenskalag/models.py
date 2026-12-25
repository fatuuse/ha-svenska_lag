"""Shared typed data structures used across the coordinator and entities."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Final, TypedDict


class Activity(TypedDict):
    """One training, match or other scheduled activity, after normalization.

    Built by coordinator._normalize from the site's raw (camelCase) JSON.
    Every entity, the calendar and the statistics writer read activities
    through this shape rather than a plain dict, so a typo in a key name is
    caught by mypy instead of surfacing as a KeyError at runtime.
    """

    id: int | None
    title: str | None
    type: str | None
    team: str | None
    is_game: bool
    opponent: str | None
    is_home: bool | None
    start: datetime | None
    end: datetime | None
    location: str | None
    gathering_at: datetime | None
    gathering_location: str | None
    cancelled: bool
    postponed: bool
    reply_deadline: datetime | None
    # Last moment to take back a yes (person key API only; None otherwise).
    withdraw_deadline: datetime | None
    attending: bool | None
    replied_at: datetime | None
    invited_at: datetime | None
    planned_invite_at: datetime | None
    recipients: int | None
    invitation_message: str | None
    type_id: int | None
    team_id: int | None
    reply_comment: str | None
    reply_url: str | None
    web_url: str | None
    attending_count: int | None
    attending_leaders: int | None
    attending_players: int | None
    # Web client: each family member's answer, for activities within a week.
    member_replies: list[dict[str, Any]] | None


# Calendar placeholders that say the activity doesn't happen, such as
# "Sportlov - inget scoutmöte", "Ingen träning idag" or "Träning inställd".
# "ingen"/"inget" must be followed by the activity word, so "Ingen anmälan
# krävs" is still a normal activity.
_NOT_HAPPENING_RE: Final = re.compile(
    r"\binst(?:ä|a)ll(?:d|t|da)\b"
    r"|\bing(?:en|et)\s+(?:scout)?(?:m(?:ö|o)te|tr(?:ä|a)ning|match|aktivitet"
    r"|tr(?:ä|a)ff|lektion|pass)",
    re.IGNORECASE,
)


def title_says_cancelled(title: str | None) -> bool:
    """Whether the title itself says the activity doesn't happen."""
    return bool(title and _NOT_HAPPENING_RE.search(title))
