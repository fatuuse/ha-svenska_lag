"""Data coordinator for Svenskalag."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    SiteChangedError,
    SvenskalagAuthError,
    SvenskalagClient,
    SvenskalagError,
)
from .const import (
    BOUNDARY_DELAY,
    CONF_ALLOW_AUTOMATIONS,
    CONF_DAYS_AHEAD,
    CONF_MISSING_INVITE_DAYS,
    CONF_UPDATE_HOURS,
    DAYS_AHEAD,
    DEFAULT_UPDATE_HOURS,
    DEFERRED_PAGES_DELAY,
    DOMAIN,
    ISSUE_SITE_CHANGED,
    MISSING_INVITE_WINDOW_DAYS,
    PRE_START_REFRESH,
    SPORT_SCOUTING,
    TYPE_COMPETITION,
    TYPE_MATCH,
    TYPE_MEETING,
    TYPE_TRAINING,
    TeamKind,
)
from .membership import card_valid_until, current_period, parse_iso
from .models import Activity, title_says_cancelled
from .statistics import async_import_activity_stats

_LOGGER = logging.getLogger(__name__)


@dataclass
class SvenskalagData:
    """Processed data shared by all entities."""

    person_name: str | None
    team_id: int | None = None
    activities: list[Activity] = field(default_factory=list)
    next_activity: Activity | None = None
    next_training: Activity | None = None
    next_match: Activity | None = None
    next_meeting: Activity | None = None
    next_competition: Activity | None = None
    sport: str | None = None
    team_kind: TeamKind | None = None
    upcoming_count: int = 0
    needs_reply: list[Activity] = field(default_factory=list)
    missing_invites: list[Activity] = field(default_factory=list)
    # False when the login can't see invitations (not a team admin).
    invites_visible: bool = True
    membership_period_name: str | None = None
    membership_period_end: datetime | None = None
    card_valid_until: datetime | None = None
    admin: dict[str, Any] | None = None
    latest_news: dict[str, Any] | None = None
    team_stats: list[dict[str, Any]] | None = None


def _parse(value: str | None) -> datetime | None:
    return dt_util.parse_datetime(value) if value else None


def needs_reply_now(activity: Activity, now: datetime) -> bool:
    """Whether an upcoming invitation still waits for an answer.

    Person key: the person's own answer is missing and the deadline hasn't
    passed. Username and password: someone in the family is "Ej svarat" on
    the activity page (member_replies, read for activities within 7 days).
    """
    deadline = activity["reply_deadline"]
    if deadline is not None and deadline <= now:
        return False
    if activity["attending"] is None and deadline is not None:
        return True
    return any(
        reply.get("response") == "unanswered"
        for reply in activity["member_replies"] or []
    )


def _normalize(raw: dict[str, Any]) -> Activity:
    reply = raw.get("reply") or {}
    invitation = raw.get("invitation") or {}
    return {
        "id": raw.get("id"),
        "title": raw.get("title"),
        "type": raw.get("typeName"),
        "team": raw.get("teamName"),
        "is_game": raw.get("isGame", False),
        "opponent": raw.get("opponent"),
        "is_home": raw.get("isHome"),
        "start": _parse(raw.get("startsAt")),
        "end": _parse(raw.get("endsAt")),
        "location": raw.get("location"),
        "gathering_at": _parse(raw.get("gatheringAt")),
        "gathering_location": raw.get("gatheringLocation"),
        "cancelled": bool(raw.get("isCancelled", False))
        or title_says_cancelled(raw.get("title")),
        "postponed": raw.get("isPostponed", False),
        "reply_deadline": _parse(raw.get("replyDeadline")),
        "withdraw_deadline": _parse(raw.get("withdrawDeadline")),
        "attending": reply.get("attending"),
        "replied_at": _parse(reply.get("repliedAt")),
        "invited_at": _parse(invitation.get("invitedAt")),
        "planned_invite_at": _parse(invitation.get("plannedAt")),
        "recipients": invitation.get("recipients"),
        "invitation_message": invitation.get("message"),
        "type_id": raw.get("typeId"),
        "team_id": raw.get("teamId"),
        "reply_comment": reply.get("comment"),
        "reply_url": invitation.get("replyUrl"),
        "web_url": raw.get("webUrl"),
        "attending_count": raw.get("attendingCount"),
        "attending_leaders": raw.get("attendingLeaders"),
        "attending_players": raw.get("attendingPlayers"),
        "member_replies": raw.get("memberReplies"),
    }


def team_kind(profile: dict[str, Any] | None) -> TeamKind | None:
    """Team sport if the calendar offers Matcher, scouting by sport, else individual.

    None when the page gave neither (person key logins, unreadable pages).
    """
    if not profile:
        return None
    if TYPE_MATCH in (profile.get("eventTypes") or []):
        return TeamKind.TEAM_SPORT
    if (profile.get("sport") or "").casefold() == SPORT_SCOUTING:
        return TeamKind.SCOUTING
    return TeamKind.INDIVIDUAL_SPORT


def _is_training(activity: Activity) -> bool:
    """A training, or a non-match without a known type (older behaviour)."""
    if activity["is_game"]:
        return False
    return activity["type_id"] in (None, TYPE_TRAINING)


def next_refresh_delay(
    activities: list[Activity], now: datetime, normal: timedelta
) -> timedelta:
    """Time until the next refresh.

    Normally `normal`, but one refresh is squeezed in just after each of an
    activity's refresh points (BOUNDARY_DELAY later): PRE_START_REFRESH
    before its start, its start, and its end. Whichever comes first.
    """
    boundaries = [
        moment + BOUNDARY_DELAY
        for activity in activities
        if not activity["cancelled"] and activity["start"] is not None
        for moment in (
            activity["start"] - PRE_START_REFRESH,
            activity["start"],
            activity["end"] or activity["start"],
        )
        if moment + BOUNDARY_DELAY > now
    ]
    if not boundaries:
        return normal
    return min(normal, min(boundaries) - now)


PAGE_STORE_VERSION = 1


def _page_store_key(stats_key: str) -> str:
    return f"{DOMAIN}.pages_{stats_key}"


async def async_remove_page_stores(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the saved edit pages of every team of a removed login."""
    for subentry_id in entry.subentries:
        await Store[dict[str, Any]](
            hass, PAGE_STORE_VERSION, _page_store_key(subentry_id)
        ).async_remove()


class SvenskalagCoordinator(DataUpdateCoordinator[SvenskalagData]):
    """Fetches activities, derives sensor values, and writes statistics."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        api: SvenskalagClient,
        subentry_id: str | None,
        team_slug: str | None,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(hours=self._configured_hours(entry)),
        )
        self.api = api
        self.subentry_id = subentry_id
        self.team_slug = team_slug
        # Keys statistics and entity ids. Person key logins have no subentry.
        self.stats_key = subentry_id or entry.entry_id
        # Options are read once; changing them reloads the entry.
        self.days_ahead = self._configured_days(entry, CONF_DAYS_AHEAD, DAYS_AHEAD)
        self.missing_invite_days = self._configured_days(
            entry, CONF_MISSING_INVITE_DAYS, MISSING_INVITE_WINDOW_DAYS
        )
        # A Repairs issue is shown while the team's pages can't be read.
        self._site_issue_id = f"{ISSUE_SITE_CHANGED}_{self.stats_key}"
        self._site_issue_open = False
        # Lets send_sms and reply run without a signed-in user (automations).
        self.allow_automations = bool(entry.options.get(CONF_ALLOW_AUTOMATIONS, False))
        # Web client edit pages, saved so a restart doesn't refetch them all.
        self._page_store: Store[dict[str, Any]] | None = (
            Store(hass, PAGE_STORE_VERSION, _page_store_key(self.stats_key))
            if hasattr(api, "import_page_cache")
            else None
        )

    @staticmethod
    def _configured_days(entry: ConfigEntry, key: str, default: int) -> int:
        return int(entry.options.get(key, default))

    @staticmethod
    def _configured_hours(entry: ConfigEntry) -> int:
        return int(entry.options.get(CONF_UPDATE_HOURS, DEFAULT_UPDATE_HOURS))

    def _next_interval(self, activities: list[Activity]) -> timedelta:
        """The normal interval, or sooner if an activity starts or ends before then."""
        return next_refresh_delay(
            activities,
            dt_util.now(),
            timedelta(hours=self._configured_hours(self.config_entry)),
        )

    def _sensor_disabled(self, key: str) -> bool:
        """Whether this team's sensor exists and the user has turned it off.

        False before the sensor is registered (first setup), so its first
        value is fetched. Turning it back on reloads the entry.
        """
        registry = er.async_get(self.hass)
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{self.stats_key}_{key}"
        )
        entry = registry.async_get(entity_id) if entity_id else None
        return entry is not None and entry.disabled_by is not None

    def _sms_sensor_enabled(self) -> bool:
        """Whether this team's "SMS kvar" sensor exists and is enabled."""
        registry = er.async_get(self.hass)
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{self.stats_key}_sms_free"
        )
        entry = registry.async_get(entity_id) if entity_id else None
        return entry is not None and entry.disabled_by is None

    @callback
    def async_apply_member_replies(
        self, activity_id: int, replies: list[dict[str, Any]]
    ) -> None:
        """Show answers saved by the reply service without a full refresh."""
        if self.data is None:
            return
        # The next_* fields point at the same activity dicts as this list.
        for activity in self.data.activities:
            if activity["id"] == activity_id:
                activity["member_replies"] = replies
        now = dt_util.now()
        self.data.needs_reply = [
            a
            for a in self.data.activities
            if a["start"]
            and a["start"] >= now
            and not a["cancelled"]
            and needs_reply_now(a, now)
        ]
        self.async_update_listeners()

    async def async_refresh_sms_balance(self) -> None:
        """Read the SMS balance now (after sending), without a full update."""
        if (
            not hasattr(self.api, "async_get_sms_balance")
            or not self._sms_sensor_enabled()
        ):
            return
        balance = await self.api.async_get_sms_balance()
        if balance is None or self.data is None:
            return
        self.data.admin = {**(self.data.admin or {}), **balance}
        # Listeners only: async_set_updated_data would move the next refresh.
        self.async_update_listeners()

    async def _async_setup(self) -> None:
        """Before the first update: restore saved edit pages.

        Without any (first start, or the file is gone) the first update reads
        only the nearest months' pages, so Home Assistant's startup isn't held
        up; the rest come in a follow-up update.
        """
        if self._page_store is None:
            return
        api: Any = self.api
        saved = await self._page_store.async_load()
        # Saved as {"pages": …, "cookies": […]}; older versions saved the pages alone.
        if saved and isinstance(saved.get("pages"), dict):
            pages = saved["pages"]
            api.import_session(saved.get("cookies") or [])
        else:
            pages = saved or {}
        if pages:
            api.import_page_cache(pages)
        else:
            api.defer_far_pages = True

    async def async_shutdown(self) -> None:
        """Stop, and take down this team's Repairs issue (unload or removal)."""
        await super().async_shutdown()
        self._close_site_issue()

    async def async_remove_saved_pages(self) -> None:
        """Delete this team's saved pages and cookies; the team was removed.

        Uses the coordinator's own Store, so a pending delayed save is
        cancelled too and can't write the file back.
        """
        if self._page_store is not None:
            await self._page_store.async_remove()

    @callback
    def _open_site_issue(self) -> None:
        """Tell the user in Repairs that the team's pages can't be read."""
        if self._site_issue_open:
            return
        self._site_issue_open = True
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self._site_issue_id,
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_SITE_CHANGED,
            translation_placeholders={
                "team": self.team_slug or self.config_entry.title
            },
        )

    @callback
    def _close_site_issue(self) -> None:
        """Remove the Repairs issue once the pages can be read again."""
        if not self._site_issue_open:
            return
        self._site_issue_open = False
        ir.async_delete_issue(self.hass, DOMAIN, self._site_issue_id)

    def _stored_web_data(self) -> dict[str, Any]:
        """What is kept in .storage between restarts: pages and login cookies."""
        api: Any = self.api
        return {"pages": api.export_page_cache(), "cookies": api.export_session()}

    async def _async_update_data(self) -> SvenskalagData:
        today = dt_util.now().date()
        if hasattr(self.api, "fetch_sms_balance"):
            self.api.fetch_sms_balance = self._sms_sensor_enabled()
        try:
            raw = await self.api.async_get_my_activities(
                today - timedelta(days=1),
                today + timedelta(days=self.days_ahead),
            )
        except SvenskalagAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN,
                translation_key="login_rejected",
                translation_placeholders={"error": str(err)},
            ) from err
        except SvenskalagError as err:
            if isinstance(err, SiteChangedError):
                self._open_site_issue()
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        self._close_site_issue()

        data = self._process(raw, self.missing_invite_days)
        (
            data.membership_period_name,
            data.membership_period_end,
            data.card_valid_until,
        ) = await self._async_fetch_membership()
        # Pages that only feed one sensor are skipped while it is turned off.
        if not self._sensor_disabled("latest_news"):
            data.latest_news = await self._async_fetch_news()
        # Series points only exist for team sports; skip the page for others.
        if data.team_kind in (
            None,
            TeamKind.TEAM_SPORT,
        ) and not self._sensor_disabled("team_stats"):
            data.team_stats = await self._async_fetch_team_stats()
        self.update_interval = self._next_interval(data.activities)
        if self._page_store is not None:
            api: Any = self.api
            if api.pages_deferred:
                self.update_interval = min(self.update_interval, DEFERRED_PAGES_DELAY)
            api.defer_far_pages = False
            self._page_store.async_delay_save(self._stored_web_data, 60)
        _LOGGER.debug(
            "Update done: %d activities, %d upcoming, %d need reply, "
            "team kind %s (sport %s), next update in %s",
            len(data.activities),
            data.upcoming_count,
            len(data.needs_reply),
            data.team_kind or "unknown",
            data.sport or "unknown",
            self.update_interval,
        )

        try:
            async_import_activity_stats(self.hass, self.stats_key, data.activities)
        except Exception:  # statistics must not break sensors
            _LOGGER.exception("Could not write statistics")
        return data

    async def _async_fetch_membership(
        self,
    ) -> tuple[str | None, datetime | None, datetime | None]:
        """Membership periods are only available with a person key. Other clients return nothing."""
        fetch = getattr(self.api, "async_get_membership_periods", None)
        if fetch is None:
            return None, None, None
        try:
            raw = await fetch()
        except SvenskalagError as err:
            _LOGGER.warning("Could not read membership periods: %s", err)
            return None, None, None
        periods = raw.get("membershipPeriods") or []
        now = dt_util.now()
        period = current_period(periods, now)
        if period is None:
            return None, None, card_valid_until(periods, now)
        return (
            period.get("name"),
            parse_iso(period.get("endDate")),
            card_valid_until(periods, now),
        )

    async def _async_fetch_news(self) -> dict[str, Any] | None:
        """News is only available via web scraping. The person-key client has no source for it."""
        fetch = getattr(self.api, "async_get_latest_news", None)
        if fetch is None:
            return None
        try:
            return await fetch()
        except SvenskalagError as err:
            _LOGGER.warning("Could not read latest news: %s", err)
            return None

    async def _async_fetch_team_stats(self) -> list[dict[str, Any]] | None:
        """Team stats are only available via web scraping. The person-key client has no source for it."""
        fetch = getattr(self.api, "async_get_team_stats", None)
        if fetch is None:
            return None
        try:
            return await fetch()
        except SvenskalagError as err:
            _LOGGER.warning("Could not read team stats: %s", err)
            return None

    @staticmethod
    def _process(
        raw: dict[str, Any], missing_invite_days: int = MISSING_INVITE_WINDOW_DAYS
    ) -> SvenskalagData:
        now = dt_util.now()
        person = raw.get("person") or {}
        name = (
            " ".join(
                p for p in (person.get("firstName"), person.get("lastName")) if p
            ).strip()
            or None
        )

        activities = sorted(
            (_normalize(a) for a in raw.get("activities", [])),
            key=lambda a: a["start"] or now,
        )

        upcoming = [
            a
            for a in activities
            if a["start"] and a["start"] >= now and not a["cancelled"]
        ]

        needs_reply = [a for a in upcoming if needs_reply_now(a, now)]

        team_id = next(
            (a["team_id"] for a in activities if a["team_id"] is not None), None
        )

        invites_visible = raw.get("invitesVisible", True) is not False
        invite_window = now + timedelta(days=missing_invite_days)
        missing_invites = [
            a
            for a in upcoming
            if invites_visible
            and a["invited_at"] is None
            and a["start"] <= invite_window
        ]

        return SvenskalagData(
            person_name=name,
            team_id=team_id,
            activities=activities,
            next_activity=upcoming[0] if upcoming else None,
            next_training=next((a for a in upcoming if _is_training(a)), None),
            next_match=next((a for a in upcoming if a["is_game"]), None),
            next_meeting=next(
                (a for a in upcoming if a["type_id"] == TYPE_MEETING), None
            ),
            next_competition=next(
                (
                    a
                    for a in upcoming
                    if a["type_id"] == TYPE_COMPETITION and not a["is_game"]
                ),
                None,
            ),
            sport=(raw.get("profile") or {}).get("sport"),
            team_kind=team_kind(raw.get("profile")),
            upcoming_count=len(upcoming),
            needs_reply=needs_reply,
            missing_invites=missing_invites,
            invites_visible=invites_visible,
            admin=raw.get("admin"),
        )
