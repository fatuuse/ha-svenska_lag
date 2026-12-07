"""Ren parsing av API:ets JSON till Match. Inga aiohttp/HA-importer.

Separerad från api.py så att den kan testas utan nätverksbibliotek.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Final
from zoneinfo import ZoneInfo

from .const import CURRENT_SEASON_ID, MatchStatus
from .models import (
    EventTypeIds,
    GoalEvent,
    Match,
    MatchDetail,
    PenaltyEvent,
    PlayerStats,
    SquadPlayer,
    Standings,
    StandingsRow,
    TeamInfo,
    TeamLeader,
)

# API:et skickar MatchDateTime utan tidszon ("2026-09-26T13:00:00") –
# tiden är svensk lokal tid. Normaliseras alltid till UTC så att
# jämförelser mot datetime.utcnow()/dt_util.utcnow() aldrig kraschar
# på naive-vs-aware (TypeError).
# ZoneInfo läses från disk en gång när modulen importeras. HA importerar
# integrationer utanför event-loopen, så det blockerar inte. Modulen ska vara
# fri från homeassistant-importer, därför inte dt_util.get_time_zone().
API_TIMEZONE: Final = ZoneInfo("Europe/Stockholm")


def parse_match(raw: dict[str, Any]) -> Match:
    """Parsa ett rått match-objekt från api.innebandy.se."""
    dt = _parse_datetime(raw.get("MatchDateTime", ""))

    try:
        status = MatchStatus(raw.get("MatchStatus", 0))
    except ValueError:
        status = MatchStatus.UNKNOWN

    referees = tuple(
        str(name) for name in (raw.get("Referee1"), raw.get("Referee2")) if name
    )
    periods = sorted(
        (r for r in raw.get("IntermediateResults") or [] if isinstance(r, dict)),
        key=lambda r: _int(r.get("Period")),
    )

    return Match(
        match_id=raw.get("MatchID", 0),
        status=status,
        dt=dt,
        home_team=str(raw.get("HomeTeam") or "").strip(),
        away_team=str(raw.get("AwayTeam") or "").strip(),
        home_score=raw.get("GoalsHomeTeam"),
        away_score=raw.get("GoalsAwayTeam"),
        has_final=bool(raw.get("HasFinalResult")),
        cancelled=bool(raw.get("Cancelled")),
        postponed=bool(raw.get("Postponed")),
        time_missing=bool(raw.get("MatchTimeMissing")),
        venue=(raw.get("Venue") or "").strip(),
        competition=str(raw.get("CompetitionName") or "").strip(),
        season_id=raw.get("SeasonID", CURRENT_SEASON_ID),
        broadcast_url=raw.get("BroadcastUrl") or None,
        competition_id=raw.get("CompetitionID"),
        home_team_id=_optional_id(raw.get("HomeTeamID")),
        away_team_id=_optional_id(raw.get("AwayTeamID")),
        home_logo=raw.get("HomeTeamLogotypeUrl") or None,
        away_logo=raw.get("AwayTeamLogotypeUrl") or None,
        ticket_url=raw.get("TicketUrl") or None,
        referees=referees,
        spectators=_optional_id(raw.get("Spectators")),
        venue_latitude=_optional_float(raw.get("VenueLatitude")),
        venue_longitude=_optional_float(raw.get("VenueLongitude")),
        venue_id=_optional_id(raw.get("VenueID")),
        home_team_short=str(raw.get("HomeTeamShortName") or "").strip(),
        away_team_short=str(raw.get("AwayTeamShortName") or "").strip(),
        age_category=str(raw.get("AgeCategoryName") or "").strip(),
        category=str(raw.get("CategoryName") or "").strip(),
        period_scores=tuple(
            (_int(r.get("GoalsHomeTeam")), _int(r.get("GoalsAwayTeam")))
            for r in periods
        ),
    )


def parse_matches(raw_list: Any) -> list[Match]:
    """Parsa en lista av matcher. Returnerar tom lista på oväntad form."""
    if not isinstance(raw_list, list):
        return []
    return [parse_match(m) for m in raw_list]


def _parse_datetime(dt_str: str) -> datetime | None:
    """Parsa MatchDateTime och normalisera till UTC (aware).

    API:et skickar '0001-01-01T00:00:00' när tid saknas och lokal svensk
    tid (utan suffix) i övriga fall.
    """
    if not dt_str or dt_str.startswith("0001"):
        return None
    try:
        dt = datetime.fromisoformat(dt_str)
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=API_TIMEZONE).astimezone(UTC)
    return dt.astimezone(UTC)


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _optional_id(value: Any) -> int | None:
    return value if isinstance(value, int) and value > 0 else None


def _optional_float(value: Any) -> float | None:
    if isinstance(value, int | float) and not isinstance(value, bool) and value:
        return float(value)
    return None


def parse_event_type_ids(raw: Any) -> EventTypeIds:
    """Känn igen mål- och utvisningstyper i /matcheventtypes på namnet.

    Specen listar inte namnen, så matchningen är medvetet bred. Hittas
    inget används reservlogiken i parse_match_detail.
    """
    goal: set[int] = set()
    penalty: set[int] = set()
    for row in raw if isinstance(raw, list) else []:
        if not isinstance(row, dict):
            continue
        type_id = _optional_id(row.get("MatchEventTypeID"))
        name = str(row.get("Name") or "").lower()
        if type_id is None:
            continue
        if name.startswith(("mål", "goal")):
            goal.add(type_id)
        elif "utvisning" in name or "penalty" in name:
            penalty.add(type_id)
    return EventTypeIds(goal=frozenset(goal), penalty=frozenset(penalty))


def _sorted_events(raw_match: dict[str, Any]) -> list[dict[str, Any]]:
    events = [e for e in raw_match.get("Events") or [] if isinstance(e, dict)]
    events.sort(
        key=lambda e: (
            _int(e.get("Period")),
            _int(e.get("Minute")),
            _int(e.get("Second")),
            _int(e.get("MatchEventID")),
        )
    )
    return events


def _goal(event: dict[str, Any], score: tuple[int, int]) -> GoalEvent:
    return GoalEvent(
        event_id=_int(event.get("MatchEventID")),
        match_id=_int(event.get("MatchID")),
        period=_int(event.get("Period")),
        minute=_int(event.get("Minute")),
        second=_int(event.get("Second")),
        scorer_id=_optional_id(event.get("PlayerID")),
        scorer_name=str(event["PlayerName"]),
        assist_id=_optional_id(event.get("PlayerAssistID")),
        assist_name=event.get("PlayerAssistName") or None,
        team_name=str(event.get("MatchTeamName") or ""),
        is_home_team=bool(event.get("IsHomeTeam")),
        home_goals=score[0],
        away_goals=score[1],
    )


def _penalty(event: dict[str, Any]) -> PenaltyEvent:
    name = event.get("PlayerName") or event.get("PersonName") or ""
    return PenaltyEvent(
        event_id=_int(event.get("MatchEventID")),
        match_id=_int(event.get("MatchID")),
        period=_int(event.get("Period")),
        minute=_int(event.get("Minute")),
        second=_int(event.get("Second")),
        player_id=_optional_id(event.get("PlayerID")),
        player_name=str(name),
        penalty=str(event.get("PenaltyName") or event.get("PenaltyCode") or ""),
        team_name=str(event.get("MatchTeamName") or ""),
    )


def parse_match_detail(
    raw_match: Any, type_ids: EventTypeIds | None = None
) -> MatchDetail:
    """Mål, utvisningar och skott ur ett match-objekt från matches/{id}.

    Mål: händelsetyp från /matcheventtypes om den är känd, annars en
    händelse där ställningen ökar och en spelare är angiven.
    Utvisning: känd utvisningstyp eller ifylld PenaltyCode.
    """
    if not isinstance(raw_match, dict):
        return MatchDetail()
    ids = type_ids or EventTypeIds()
    goals: list[GoalEvent] = []
    penalties: list[PenaltyEvent] = []
    previous = (0, 0)
    for event in _sorted_events(raw_match):
        score = (_int(event.get("GoalsHomeTeam")), _int(event.get("GoalsAwayTeam")))
        type_id = _int(event.get("MatchEventTypeID"))
        if ids.goal:
            is_goal = type_id in ids.goal
        else:
            is_goal = sum(score) > sum(previous)
        if sum(score) > sum(previous):
            previous = score
        if is_goal and event.get("PlayerName"):
            goals.append(_goal(event, score))
        elif type_id in ids.penalty or event.get("PenaltyCode"):
            penalties.append(_penalty(event))

    shots = [s for s in raw_match.get("ShotsOnGoal") or [] if isinstance(s, dict)]
    return MatchDetail(
        goals=tuple(goals),
        penalties=tuple(penalties),
        shots_home=sum(_int(s.get("ShotsHomeTeam")) for s in shots) if shots else None,
        shots_away=sum(_int(s.get("ShotsAwayTeam")) for s in shots) if shots else None,
    )


def parse_goal_events(raw_match: Any) -> list[GoalEvent]:
    """Mål ur Match.Events, i tidsordning (reservlogik utan typ-ID:n)."""
    return list(parse_match_detail(raw_match).goals)


def parse_standings(raw: Any, competition_id: int, competition: str) -> Standings:
    """Tabell ur competitions/{id}/standings.

    Specen anger ett objekt med StandingsRows, men svaret kan också vara en
    lista – av rader eller av tabeller (t.ex. en per grupp). Alla former
    tolkas; rader från flera tabeller slås ihop.
    """
    rows: list[StandingsRow] = []
    for row in _standings_rows(raw):
        if not isinstance(row, dict) or not _optional_id(row.get("TeamID")):
            continue
        played = _int(row.get("PlayedMatchesHome")) + _int(row.get("PlayedMatchesAway"))
        goals_for = _int(row.get("GoalsScoredHome")) + _int(row.get("GoalsScoredAway"))
        goals_against = _int(row.get("GoalsAgainstHome")) + _int(
            row.get("GoalsAgainstAway")
        )
        rows.append(
            StandingsRow(
                team_id=_int(row.get("TeamID")),
                team_name=str(row.get("TeamName") or ""),
                position=_int(row.get("Position")),
                points=_int(row.get("Points")),
                played=played,
                wins=_int(row.get("WinsHome")) + _int(row.get("WinsAway")),
                draws=_int(row.get("DrawsHome")) + _int(row.get("DrawsAway")),
                losses=_int(row.get("LossesHome")) + _int(row.get("LossesAway")),
                goals_for=goals_for,
                goals_against=goals_against,
                goal_diff=goals_for - goals_against,
            )
        )
    rows.sort(key=lambda r: (r.position or 999, r.team_name))
    return Standings(competition_id, competition, tuple(rows))


def _standings_rows(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, dict):
        if "StandingsRows" in raw:
            return [r for r in raw.get("StandingsRows") or [] if isinstance(r, dict)]
        for key in ("Standings", "Groups", "Tables"):
            if isinstance(raw.get(key), list):
                return _standings_rows(raw[key])
        return []
    if isinstance(raw, list):
        rows: list[dict[str, Any]] = []
        for item in raw:
            if isinstance(item, dict) and "TeamID" in item:
                rows.append(item)
            else:
                rows.extend(_standings_rows(item))
        return rows
    return []


def parse_player_stats(raws: list[Any], player_ids: set[int]) -> dict[int, PlayerStats]:
    """Summera playerstatistics över flera tävlingar för valda spelare."""
    result: dict[int, PlayerStats] = {}
    for raw in raws:
        rows = raw.get("PlayerStatisticsRows") if isinstance(raw, dict) else None
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            player_id = _int(row.get("PlayerID"))
            if player_id not in player_ids:
                continue
            old = result.get(player_id)
            result[player_id] = PlayerStats(
                player_id=player_id,
                name=str(row.get("PlayerName") or (old.name if old else "")),
                team=str(row.get("TeamName") or (old.team if old else "")),
                matches=_int(row.get("MatchesPlayed")) + (old.matches if old else 0),
                goals=_int(row.get("GoalsScored")) + (old.goals if old else 0),
                assists=_int(row.get("Assists")) + (old.assists if old else 0),
                points=_int(row.get("Points")) + (old.points if old else 0),
                penalty_minutes=_int(row.get("PenaltyMinutes"))
                + (old.penalty_minutes if old else 0),
                image_url=row.get("ImageUrl") or (old.image_url if old else None),
            )
    return result


def parse_team_info(raw: Any) -> TeamInfo:
    """Tävlingar, trupp och ledare ur lagobjektet.

    Bara de fält som behövs för sensorerna tas med. Ålder, födelseår,
    bilder, person-ID, personnummer och kontaktuppgifter läses aldrig.
    """
    if not isinstance(raw, dict):
        return TeamInfo(competitions={})
    competitions = {
        comp_id: str(comp.get("Name") or comp.get("CompetitionName") or comp_id)
        for comp in raw.get("Competitions") or []
        if isinstance(comp, dict)
        and (comp_id := _optional_id(comp.get("CompetitionID")))
    }
    players = [
        SquadPlayer(
            name=str(p.get("Name") or "").strip(),
            number=_optional_id(p.get("ShirtNo")),
            position=str(p.get("Position") or "").strip(),
            captain=bool(p.get("Captain")),
            matches=_int(p.get("Matches")),
            goals=_int(p.get("Goals")),
            assists=_int(p.get("Assists")),
            points=_int(p.get("Points")),
        )
        for p in raw.get("Players") or []
        if isinstance(p, dict) and p.get("Name")
    ]
    players.sort(key=lambda p: (p.number is None, p.number or 0, p.name))
    leaders = [
        TeamLeader(
            name=str(t.get("Name") or "").strip(),
            role=str(t.get("RoleName") or "").strip(),
        )
        for t in raw.get("TeamPersons") or []
        if isinstance(t, dict) and t.get("Name")
    ]
    return TeamInfo(competitions, tuple(players), tuple(leaders))
