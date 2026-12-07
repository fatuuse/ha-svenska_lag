"""Rena datamodeller – inga aiohttp- eller homeassistant-importer.

Detta gör modellerna (och all logik som bara jobbar med dem) testbara
utan nätverk och utan en körande Home Assistant-instans.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .const import LIVE_STATUSES, ChangeType, EventType, MatchStatus, Outcome

AttrRow = dict[str, str | int | bool | None]
AttrValue = str | int | float | bool | list[str] | list[AttrRow] | None


@dataclass(frozen=True, slots=True)
class Match:
    """En match, parsad från API:ets råa JSON."""

    match_id: int
    status: MatchStatus
    dt: datetime | None
    home_team: str
    away_team: str
    home_score: int | None
    away_score: int | None
    has_final: bool
    cancelled: bool
    postponed: bool
    time_missing: bool
    venue: str
    competition: str
    season_id: int
    broadcast_url: str | None
    competition_id: int | None = None
    home_team_id: int | None = None
    away_team_id: int | None = None
    home_logo: str | None = None
    away_logo: str | None = None
    ticket_url: str | None = None
    referees: tuple[str, ...] = ()
    spectators: int | None = None
    venue_latitude: float | None = None
    venue_longitude: float | None = None
    period_scores: tuple[tuple[int, int], ...] = ()
    venue_id: int | None = None
    home_team_short: str = ""
    away_team_short: str = ""
    age_category: str = ""
    category: str = ""

    @property
    def is_live(self) -> bool:
        return self.status in LIVE_STATUSES

    @property
    def is_finished(self) -> bool:
        return self.status is MatchStatus.FINISHED

    @property
    def is_upcoming(self) -> bool:
        """Matchen är inte avslutad, inställd eller flyttad."""
        return not self.is_finished and not self.cancelled and not self.postponed

    @property
    def score_str(self) -> str | None:
        if self.home_score is not None and self.away_score is not None:
            return f"{self.home_score} – {self.away_score}"
        return None

    @property
    def title(self) -> str:
        return f"{self.home_team} – {self.away_team}"


@dataclass(frozen=True, slots=True)
class GoalEvent:
    """Ett mål i en match, parsat från Match.Events."""

    event_id: int
    match_id: int
    period: int
    minute: int
    second: int
    scorer_id: int | None
    scorer_name: str
    assist_id: int | None
    assist_name: str | None
    team_name: str
    is_home_team: bool
    home_goals: int
    away_goals: int


@dataclass(frozen=True, slots=True)
class PenaltyEvent:
    """En utvisning i en match, parsad från Match.Events."""

    event_id: int
    match_id: int
    period: int
    minute: int
    second: int
    player_id: int | None
    player_name: str
    penalty: str
    team_name: str


@dataclass(frozen=True, slots=True)
class MatchDetail:
    """Detaljer för en pågående match (från matches/{id})."""

    goals: tuple[GoalEvent, ...] = ()
    penalties: tuple[PenaltyEvent, ...] = ()
    shots_home: int | None = None
    shots_away: int | None = None


@dataclass(frozen=True, slots=True)
class EventTypeIds:
    """Händelsetyp-ID:n från /matcheventtypes. Tomma om okända."""

    goal: frozenset[int] = frozenset()
    penalty: frozenset[int] = frozenset()


@dataclass(frozen=True, slots=True)
class StandingsRow:
    """En rad i en tabell."""

    team_id: int
    team_name: str
    position: int
    points: int
    played: int
    wins: int
    draws: int
    losses: int
    goals_for: int
    goals_against: int
    goal_diff: int


@dataclass(frozen=True, slots=True)
class Standings:
    """Tabell för en tävling."""

    competition_id: int
    competition: str
    rows: tuple[StandingsRow, ...]


@dataclass(frozen=True, slots=True)
class PlayerStats:
    """Spelarstatistik, summerad över lagets tävlingar."""

    player_id: int
    name: str
    team: str
    matches: int
    goals: int
    assists: int
    points: int
    penalty_minutes: int
    image_url: str | None


@dataclass(frozen=True, slots=True)
class SquadPlayer:
    """En spelare i truppen. Medvetet utan ålder, födelseår, bild och ID:n."""

    name: str
    number: int | None
    position: str
    captain: bool
    matches: int
    goals: int
    assists: int
    points: int


@dataclass(frozen=True, slots=True)
class TeamLeader:
    """En ledare. Bara namn och roll – aldrig personnummer eller kontaktuppgifter."""

    name: str
    role: str


@dataclass(frozen=True, slots=True)
class TeamInfo:
    """Lagobjektet från seasons/{s}/teams/{t}, tolkat."""

    competitions: dict[int, str]
    players: tuple[SquadPlayer, ...] = ()
    leaders: tuple[TeamLeader, ...] = ()


@dataclass(frozen=True, slots=True)
class IbisEvent:
    """Data för ett innebandy_match_event."""

    type: EventType
    match: str
    match_id: int
    score: str | None
    period: int | None = None
    time: str | None = None
    event_id: int | None = None
    player: str | None = None
    player_id: int | None = None
    team: str | None = None
    penalty: str | None = None

    def as_event_data(self) -> dict[str, str | int | None]:
        """Eventdata som skickas på Home Assistants eventbuss."""
        return {
            "type": str(self.type),
            "match": self.match,
            "match_id": self.match_id,
            "score": self.score,
            "period": self.period,
            "time": self.time,
            "event_id": self.event_id,
            "player": self.player,
            "player_id": self.player_id,
            "team": self.team,
            "penalty": self.penalty,
        }


@dataclass(frozen=True, slots=True)
class MatchChange:
    """Data för ett innebandy_match_changed."""

    change: ChangeType
    match: str
    match_id: int
    old: str | None
    new: str | None

    def as_event_data(self) -> dict[str, str | int | None]:
        return {
            "change": str(self.change),
            "match": self.match,
            "match_id": self.match_id,
            "old": self.old,
            "new": self.new,
        }


@dataclass(frozen=True, slots=True)
class CalendarEntry:
    """En kalenderhändelse, färdig att visas (HA-fri motsvarighet till
    CalendarEvent)."""

    start: datetime
    end: datetime
    summary: str
    description: str
    location: str


@dataclass(frozen=True, slots=True)
class IbisData:
    """Förberäknad data från coordinatorn.

    Entities ska bara läsa fälten här – ingen filtrering, sortering
    eller tidsjämförelse i entity-properties.
    """

    matches: tuple[Match, ...]
    live_match: Match | None
    next_match: Match | None
    upcoming_count: int
    live_value: str | None = None
    current_entry: CalendarEntry | None = None
    calendar_entries: tuple[CalendarEntry, ...] = ()
    last_match: Match | None = None
    last_value: str | None = None
    last_outcome: Outcome | None = None
    next_attributes: dict[str, AttrValue] = field(default_factory=dict)
    live_attributes: dict[str, AttrValue] = field(default_factory=dict)
    last_attributes: dict[str, AttrValue] = field(default_factory=dict)
    calendar_attributes: dict[str, AttrValue] = field(default_factory=dict)
    next_picture: str | None = None
    live_picture: str | None = None
    last_picture: str | None = None
    standings: dict[int, Standings] = field(default_factory=dict)
    own_rows: dict[int, StandingsRow] = field(default_factory=dict)
    standings_attributes: dict[int, dict[str, AttrValue]] = field(default_factory=dict)
    standings_values: dict[int, int] = field(default_factory=dict)
    players: dict[int, PlayerStats] = field(default_factory=dict)
    player_values: dict[int, int] = field(default_factory=dict)
    player_pictures: dict[int, str] = field(default_factory=dict)
    player_attributes: dict[int, dict[str, AttrValue]] = field(default_factory=dict)
    squad_count: int | None = None
    squad_attributes: dict[str, AttrValue] = field(default_factory=dict)
