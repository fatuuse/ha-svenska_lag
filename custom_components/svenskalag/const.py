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

# Subentry type for one team under a username login
SUBENTRY_TYPE_TEAM: Final = "team"
DEFAULT_UPDATE_HOURS: Final = 12  # twice a day

# Faster polling around activities
ACTIVE_INTERVAL: Final = timedelta(minutes=5)
ACTIVE_BEFORE: Final = timedelta(minutes=60)
ACTIVE_AFTER: Final = timedelta(minutes=30)

API_BASE_URL: Final = "https://api.svenskalag.se"

# How far ahead to fetch activities. Covers a season.
DAYS_AHEAD: Final = 180
# How far ahead to read attendance and invite rows for the web client.
# Each is an extra request per activity series, so keep this short (4 weeks);
# the activity itself (time, location, cancelled) is unaffected either way.
DETAIL_LOOKAHEAD_DAYS: Final = 28
# How soon before an activity a missing invitation is flagged.
MISSING_INVITE_WINDOW_DAYS: Final = 14

# SMS service
SERVICE_SEND_SMS: Final = "send_sms"
MAX_SMS_LENGTH: Final = 320


class SmsRecipientType(StrEnum):
    """Who an SMS can be sent to."""

    PLAYERS = "players"
    LEADERS = "leaders"
    GUARDIANS = "guardians"


# Repair issue ids
ISSUE_LEGACY_ENTRY_FORMAT: Final = "legacy_entry_format"
