"""Constants for the Svenskalag integration."""

from datetime import timedelta
from enum import StrEnum
from typing import Final

DOMAIN: Final = "svenskalag"

# Person key (API) auth
CONF_TOKEN: Final = "token"

# Username/password (web login) auth
CONF_DOMAIN: Final = "domain"
CONF_TEAM_SLUG: Final = "team_slug"
CONF_TEAM_NAME: Final = "team_name"
CONF_USERNAME: Final = "username"
CONF_PASSWORD: Final = "password"

# Options
CONF_UPDATE_HOURS: Final = "update_hours"
CONF_DAYS_AHEAD: Final = "days_ahead"
CONF_MISSING_INVITE_DAYS: Final = "missing_invite_days"
CONF_ALLOW_AUTOMATIONS: Final = "allow_automations"
# runtime_data key for a person key login, which has one coordinator and no subentry.
PERSON_KEY_COORDINATOR: Final = "person_key"

# Subentry type for one team under a username login
SUBENTRY_TYPE_TEAM: Final = "team"
DEFAULT_UPDATE_HOURS: Final = 12  # twice a day

# Faster polling around activities
# Extra refreshes at each activity's start and end, this long after it, so
# "next activity" sensors move on and attendance is read once more.
BOUNDARY_DELAY: Final = timedelta(minutes=1)
# One more refresh this long before each activity starts.
PRE_START_REFRESH: Final = timedelta(hours=1)

API_BASE_URL: Final = "https://api.svenskalag.se"

# How far ahead to fetch activities. Covers a season.
DAYS_AHEAD: Final = 180  # default; options: CONF_DAYS_AHEAD
DAYS_AHEAD_RANGE: Final = (14, 365)
# How far ahead to read attendance and invite rows for the web client.
# Each is an extra request per activity series, so keep this short (4 weeks);
# the activity itself (time, location, cancelled) is unaffected either way.
DETAIL_LOOKAHEAD_DAYS: Final = 28
# Attendance and invite rows are read at most this often per activity, plus
# once at each of its refresh points: PRE_START_REFRESH before start, start, end.
DETAIL_MAX_AGE: Final = timedelta(days=1)
# Web client: each family member's own answer ("Kommer", "Kan ej", not yet)
# is read from the activity page for activities this many days ahead, at most
# once a day per activity.
MEMBER_REPLIES_DAYS: Final = 7
MEMBER_REPLIES_MAX_AGE: Final = timedelta(days=1)
# Web client: give up on a kind of activity page (match/activity) after this
# many failures in a row with none read, instead of trying every occurrence.
MAX_UNREADABLE_PAGES: Final = 3
# Web client: activity edit pages (time, place, cancelled) are cached.
# Refetched at most once a day for activities within EDIT_PAGE_NEAR_DAYS,
# otherwise once a week. Attendance and invites are still read every update.
EDIT_PAGE_NEAR_DAYS: Final = 7
EDIT_PAGE_NEAR_MAX_AGE: Final = timedelta(days=1)
EDIT_PAGE_FAR_MAX_AGE: Final = timedelta(days=7)
# Web client: calendar month pages after next month change rarely and are
# read at most this often. This month and next are read every update.
FAR_MONTH_MAX_AGE: Final = timedelta(days=7)
# Web client: login-wide pages (Mina sidor > Kallelser) are fetched by the
# first team to refresh and reused by the login's other teams this long.
SHARED_PAGE_MAX_AGE: Final = timedelta(minutes=10)
# Web client: the SMS page is large (over 1 MB) and only gives the SMS
# balance, so it is read only while the "SMS kvar" sensor is enabled, at most
# this often, and right after the send_sms service has sent something.
SMS_BALANCE_MAX_AGE: Final = timedelta(days=7)
# Web client, first update without any saved pages: only activity pages from
# this month and the next are read, so Home Assistant's startup isn't held up.
# The rest follow in an extra update this long after.
DEFERRED_PAGES_DELAY: Final = timedelta(minutes=2)
# How soon before an activity a missing invitation is flagged.
MISSING_INVITE_WINDOW_DAYS: Final = 14  # default; options: CONF_MISSING_INVITE_DAYS
MISSING_INVITE_DAYS_RANGE: Final = (1, 60)

# SMS service
SERVICE_SEND_SMS: Final = "send_sms"
SERVICE_REPLY: Final = "reply"
MAX_REPLY_COMMENT_LENGTH: Final = 100  # the site's maxlength on the comment field
MAX_SMS_LENGTH: Final = 320


class SmsRecipientType(StrEnum):
    """Who an SMS can be sent to."""

    PLAYERS = "players"
    LEADERS = "leaders"
    GUARDIANS = "guardians"
    MEMBER = "member"


# Repair issue ids
ISSUE_LEGACY_ENTRY_FORMAT: Final = "legacy_entry_format"
ISSUE_SITE_CHANGED: Final = "site_changed"


class TeamKind(StrEnum):
    """What kind of team, which decides the sensors enabled by default."""

    TEAM_SPORT = "team_sport"
    INDIVIDUAL_SPORT = "individual_sport"
    SCOUTING = "scouting"


TYPE_TRAINING: Final = 1
TYPE_MEETING: Final = 2
TYPE_COMPETITION: Final = 5
TYPE_MATCH: Final = 7
SPORT_SCOUTING: Final = "scouting"


class ReplyChoice(StrEnum):
    """An answer to an invitation, as the reply service takes it."""

    ATTENDING = "attending"
    NOT_ATTENDING = "not_attending"
    NO_REPLY = "no_reply"
