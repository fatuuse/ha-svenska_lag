"""Ren affärslogik – ingen aiohttp/homeassistant-import, helt testbar.

Coordinatorn anropar build_ibis_data() en gång per uppdatering. Entities
gör ingen egen filtrering/sortering/tidsjämförelse, de läser bara
resultatet (IbisData).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any, Final

from .const import (
    DETAIL_EVERY,
    MAX_MATCH_LENGTH,
    NEAR_WINDOW,
    POLL_INTERVAL_FAR,
    POLL_INTERVAL_MIN,
    POLL_INTERVAL_NEAR,
    PRE_MATCH_WINDOW,
    ChangeType,
    EventType,
    MatchStatus,
    Outcome,
)
from .models import (
    AttrRow,
    AttrValue,
    CalendarEntry,
    GoalEvent,
    IbisData,
    IbisEvent,
    Match,
    MatchChange,
    MatchDetail,
    PenaltyEvent,
    PlayerStats,
    Standings,
    StandingsRow,
    TeamInfo,
)

MATCH_DURATION: Final = timedelta(hours=2)
# Ställning under pågående match innan något mål registrerats.
NO_GOALS_SCORE: Final = "0 – 0"


# ------------------------------------------------------------ urval


def find_live_match(matches: Iterable[Match]) -> Match | None:
    """Första matchen som pågår (spel eller periodpaus), om någon."""
    return next((m for m in matches if m.is_live), None)


def find_upcoming(matches: Iterable[Match], now: datetime) -> list[Match]:
    """Kommande matcher (ej avslutade/inställda/flyttade), tidssorterade."""
    dated = [
        (m.dt, m) for m in matches if m.is_upcoming and m.dt is not None and m.dt > now
    ]
    dated.sort(key=lambda pair: pair[0])
    return [m for _, m in dated]


def find_last_finished(matches: Iterable[Match]) -> Match | None:
    """Senast spelade avslutade matchen."""
    dated = [(m.dt, m) for m in matches if m.is_finished and m.dt is not None]
    return max(dated, key=lambda pair: pair[0])[1] if dated else None


def outcome(match: Match | None, team_id: int | None) -> Outcome | None:
    """Vinst/oavgjort/förlust för det bevakade laget. None för hallar."""
    if (
        match is None
        or team_id is None
        or match.home_score is None
        or match.away_score is None
    ):
        return None
    if team_id == match.home_team_id:
        own, other = match.home_score, match.away_score
    elif team_id == match.away_team_id:
        own, other = match.away_score, match.home_score
    else:
        return None
    if own > other:
        return Outcome.WIN
    if own < other:
        return Outcome.LOSS
    return Outcome.DRAW


def is_active(match: Match, now: datetime) -> bool:
    """Pågår, eller är nära avspark/kan ha startat utan att status ändrats."""
    if match.is_live:
        return True
    if match.dt is None or match.is_finished or match.cancelled or match.postponed:
        return False
    start = match.dt - timedelta(seconds=PRE_MATCH_WINDOW)
    end = match.dt + timedelta(seconds=MAX_MATCH_LENGTH)
    return start <= now <= end


def next_update_seconds(
    matches: Iterable[Match],
    now: datetime,
    live_interval: int,
    near: int = POLL_INTERVAL_NEAR,
    far: int = POLL_INTERVAL_FAR,
) -> int:
    """Sekunder till nästa uppdatering.

    Under aktiv match: live-intervallet. Annars vakna när förfönstret före
    nästa match börjar, men uppdatera minst var near:e sekund om matchen är
    inom ett dygn och var far:e sekund annars (för att upptäcka ändringar).
    """
    matches = list(matches)
    if any(is_active(m, now) for m in matches):
        return live_interval
    pre = timedelta(seconds=PRE_MATCH_WINDOW)
    starts = [
        m.dt - pre
        for m in matches
        if m.is_upcoming and m.dt is not None and m.dt - pre > now
    ]
    if not starts:
        return far
    until = (min(starts) - now).total_seconds()
    cap = near if until <= NEAR_WINDOW else far
    return int(max(POLL_INTERVAL_MIN, min(until, cap)))


def detail_due(
    match: Match, previous: Match | None, has_detail: bool, polls_since: int
) -> bool:
    """Hämta matchdetaljer? Ja om de saknas, om ställning eller status
    ändrats, och annars var DETAIL_EVERY:e pollning (för utvisningar)."""
    if not has_detail or previous is None:
        return True
    if previous.score_str != match.score_str or previous.status != match.status:
        return True
    return polls_since + 1 >= DETAIL_EVERY


def active_competition_ids(matches: Iterable[Match], now: datetime) -> set[int]:
    """Tävlingar med en aktiv match (för snabb polling via livematches)."""
    return {m.competition_id for m in matches if m.competition_id and is_active(m, now)}


def merge_by_id(old: Iterable[Match], fresh: Iterable[Match]) -> list[Match]:
    """Ersätt matcher med samma ID, behåll övriga."""
    merged = {m.match_id: m for m in old}
    merged.update({m.match_id: m for m in fresh})
    return list(merged.values())


def matches_in_range(
    matches: tuple[Match, ...], start: datetime, end: datetime
) -> list[Match]:
    """Matcher vars tidsintervall [dt, dt+2h] överlappar [start, end].

    Inställda matcher och matcher utan känd tid utelämnas.
    """
    result: list[Match] = []
    for match in matches:
        if match.dt is None or match.cancelled:
            continue
        match_end = match.dt + MATCH_DURATION
        if match.dt > end or match_end < start:
            continue
        result.append(match)
    return result


_CLASS_RE: Final = re.compile(
    r"\b(Pojkar|Flickor|Pojk|Flick|Herrar|Damer|Mixed|Mix|P|F)\s*(\d{4}|\d{2})\b",
    re.IGNORECASE,
)
_CLASS_PREFIX: Final = {
    "pojkar": "P",
    "pojk": "P",
    "p": "P",
    "flickor": "F",
    "flick": "F",
    "f": "F",
}


def class_label(match: Match) -> str:
    """Kort klassbeteckning, t.ex. "P2015" ur "Pantamera Pojkar 2015 A Södra".

    Använder åldersklassen om API:et anger den, annars tävlingsnamnet.
    Tom sträng om ingen årskull hittas (t.ex. seniorserier).
    """
    for text in (match.age_category, match.category, match.competition):
        found = _CLASS_RE.search(text or "")
        if found:
            prefix = _CLASS_PREFIX.get(found.group(1).lower(), found.group(1).title())
            return f"{prefix}{found.group(2)}"
    return ""


def team_label(name: str, short: str) -> str:
    """Lagnamn med den extra information kortnamnet ger (t.ex. årskull).

    Kortnamnet används direkt om det innehåller hela namnet, läggs till
    inom parentes om det säger något annat, och ignoreras om det bara är en
    del av namnet.
    """
    if not short or short.lower() == name.lower():
        return name
    if not name or name.lower() in short.lower():
        return short
    if short.lower() in name.lower():
        return name
    return f"{name} ({short})"


def result_line(match: Match | None) -> str | None:
    """Resultat med lagnamn, t.ex. "Testlag A 4 – 2 Testlag B"."""
    if match is None or match.home_score is None or match.away_score is None:
        return None
    return (
        f"{match.home_team} {match.home_score} – {match.away_score} {match.away_team}"
    )


def calendar_title(
    match: Match, team_id: int | None = None, team_name: str | None = None
) -> str:
    """Hemmalag – bortalag, med årskull/lagbeteckning när den finns.

    Det bevakade laget visas med namnet från sökträffen (team_name), som
    är det namn användaren valde.
    """

    def label(side_id: int | None, name: str, short: str) -> str:
        if team_name and team_id is not None and side_id == team_id:
            return team_name
        return team_label(name, short)

    home = label(match.home_team_id, match.home_team, match.home_team_short)
    away = label(match.away_team_id, match.away_team, match.away_team_short)
    return f"{home} – {away}"


def calendar_entry(
    match: Match | None, team_id: int | None = None, team_name: str | None = None
) -> CalendarEntry | None:
    """Kalenderhändelse för en match. None om tid saknas."""
    if match is None or match.dt is None:
        return None
    summary = calendar_title(match, team_id, team_name)
    if cls := class_label(match):
        summary = f"{cls} · {summary}"
    if match.is_live:
        summary = f"🔴 {summary}"
    if match.score_str:
        summary = f"{summary} ({match.score_str})"
    parts = [match.competition] if match.competition else []
    class_name = match.age_category or match.category
    if class_name and class_name.lower() not in match.competition.lower():
        parts.append(class_name)
    description = " · ".join(parts)
    return CalendarEntry(
        start=match.dt,
        end=match.dt + MATCH_DURATION,
        summary=summary,
        description=description,
        location=match.venue,
    )


def entries_in_range(
    entries: tuple[CalendarEntry, ...], start: datetime, end: datetime
) -> list[CalendarEntry]:
    """Kalenderhändelser som överlappar [start, end]."""
    return [e for e in entries if e.start <= end and e.end >= start]


def pick_current_season(raw: Any) -> int | None:
    """Välj aktuell säsong ur /public/seasons.

    Enligt specen har Season fältet IsCurrentSeason. Saknas en markerad
    säsong används högsta SeasonID. None om inget kan tolkas.
    """
    if not isinstance(raw, list):
        return None
    seasons = [
        r for r in raw if isinstance(r, dict) and isinstance(r.get("SeasonID"), int)
    ]
    for season in seasons:
        if season.get("IsCurrentSeason"):
            return int(season["SeasonID"])
    return max((int(r["SeasonID"]) for r in seasons), default=None)


def parse_player_ids(text: str) -> list[int] | None:
    """Spelar-ID:n från fältet i alternativen ("1, 2 3"). None vid fel."""
    tokens = [t for t in text.replace(",", " ").split() if t]
    if not all(t.isdigit() and int(t) > 0 for t in tokens):
        return None
    return sorted({int(t) for t in tokens})


def filter_search_results(
    results: list[dict[str, Any]], query: str
) -> list[dict[str, Any]]:
    """Behåll träffar där alla ord i söktexten finns i namnet eller det
    relaterade objektet (t.ex. förening). Ger filtret inget används API:ets
    träffar som de är – API:et har redan sökt."""
    words = [w for w in query.lower().split() if w]

    def text(result: dict[str, Any]) -> str:
        return " ".join(
            str(result.get(key) or "") for key in ("Name", "SecondaryObjectName")
        ).lower()

    matching = [r for r in results if all(w in text(r) for w in words)]
    return matching or results


def search_label(result: Mapping[str, Any], match_count: int | None) -> str:
    """Etikett för en sökträff i config flow.

    Flera hallar kan heta likadant, så etiketten visar även relaterat
    objekt (t.ex. ort eller förening), antal matcher i säsongen och ID.
    """
    name = str(result.get("Name") or result.get("ObjectID"))
    parts = [name]
    secondary = result.get("SecondaryObjectName")
    if isinstance(secondary, str) and secondary.strip() and secondary != name:
        parts.append(f"– {secondary.strip()}")
    if match_count is not None:
        parts.append(f"({match_count})")
    parts.append(f"#{result.get('ObjectID')}")
    return " ".join(parts)


# ----------------------------------------------------------- attribut


def picture(match: Match | None, team_id: int | None) -> str | None:
    """Det bevakade lagets logga, annars hemmalagets."""
    if match is None:
        return None
    if team_id is not None and team_id == match.away_team_id:
        return match.away_logo
    return match.home_logo


def match_attributes(
    match: Match | None, detail: MatchDetail | None = None
) -> dict[str, AttrValue]:
    """Attribut för en match-sensor."""
    if match is None:
        return {}
    attrs: dict[str, AttrValue] = {
        "match": match.title,
        "home_team": match.home_team,
        "away_team": match.away_team,
        "competition": match.competition,
        "venue": match.venue,
    }
    optional: dict[str, AttrValue] = {
        "team_class": class_label(match) or None,
        "start_time": match.dt.isoformat() if match.dt else None,
        "score": match.score_str,
        "period_scores": [f"{h} – {a}" for h, a in match.period_scores] or None,
        "latitude": match.venue_latitude,
        "longitude": match.venue_longitude,
        "broadcast_url": match.broadcast_url,
        "ticket_url": match.ticket_url,
        "referees": list(match.referees) or None,
        "spectators": match.spectators,
    }
    if detail is not None:
        optional["shots_home"] = detail.shots_home
        optional["shots_away"] = detail.shots_away
        optional["penalties_home"] = sum(
            1 for p in detail.penalties if p.team_name == match.home_team
        )
        optional["penalties_away"] = sum(
            1 for p in detail.penalties if p.team_name == match.away_team
        )
        if detail.goals:
            last = detail.goals[-1]
            optional["last_goal"] = f"{last.scorer_name} ({last.team_name})"
    attrs.update({k: v for k, v in optional.items() if v is not None})
    return attrs


def calendar_attributes(
    live: Match | None, nxt: Match | None, upcoming_count: int
) -> dict[str, AttrValue]:
    """Attribut för kalenderentiteten."""
    return {
        "live_match": live.title if live else None,
        "live_score": live.score_str if live else None,
        "next_match": nxt.title if nxt else None,
        "next_match_time": nxt.dt.isoformat() if nxt and nxt.dt else None,
        "next_venue": nxt.venue if nxt else None,
        "next_competition": nxt.competition if nxt else None,
        "upcoming_count": upcoming_count,
    }


def own_standings_row(standings: Standings, team_id: int) -> StandingsRow | None:
    return next((r for r in standings.rows if r.team_id == team_id), None)


def standings_attributes(
    standings: Standings, own: StandingsRow | None
) -> dict[str, AttrValue]:
    """Lagets rad plus hela tabellen ("table" sparas inte i recordern)."""
    attrs: dict[str, AttrValue] = {"competition": standings.competition}
    if own is not None:
        attrs.update(
            {
                "points": own.points,
                "played": own.played,
                "wins": own.wins,
                "draws": own.draws,
                "losses": own.losses,
                "goals_for": own.goals_for,
                "goals_against": own.goals_against,
                "goal_diff": own.goal_diff,
                "teams": len(standings.rows),
            }
        )
    table: list[AttrRow] = [
        {
            "position": r.position,
            "team": r.team_name,
            "played": r.played,
            "points": r.points,
            "goal_diff": r.goal_diff,
        }
        for r in standings.rows
    ]
    attrs["table"] = table
    return attrs


def squad_attributes(info: TeamInfo) -> dict[str, AttrValue]:
    """Truppen och ledarna som attribut (sparas inte i historiken)."""
    players: list[AttrRow] = [
        {
            "name": p.name,
            "number": p.number,
            "position": p.position or None,
            "captain": p.captain,
            "matches": p.matches,
            "goals": p.goals,
            "assists": p.assists,
            "points": p.points,
        }
        for p in info.players
    ]
    leaders: list[AttrRow] = [
        {"name": leader.name, "role": leader.role or None} for leader in info.leaders
    ]
    return {"players": players, "leaders": leaders}


def player_attributes(stats: PlayerStats) -> dict[str, AttrValue]:
    return {
        "player": stats.name,
        "team": stats.team,
        "matches": stats.matches,
        "goals": stats.goals,
        "assists": stats.assists,
        "penalty_minutes": stats.penalty_minutes,
    }


def build_ibis_data(
    matches: list[Match],
    now: datetime,
    *,
    team_id: int | None = None,
    team_name: str | None = None,
    details: Mapping[int, MatchDetail] | None = None,
    standings: Mapping[int, Standings] | None = None,
    players: Mapping[int, PlayerStats] | None = None,
    team_info: TeamInfo | None = None,
) -> IbisData:
    """Beräkna allt entities visar – en gång per uppdatering."""
    details = details or {}
    standings = dict(standings or {})
    players = dict(players or {})
    upcoming = find_upcoming(matches, now)
    live = find_live_match(matches)
    nxt = upcoming[0] if upcoming else None
    last = find_last_finished(matches)
    own_rows = {
        cid: row
        for cid, table in standings.items()
        if team_id is not None and (row := own_standings_row(table, team_id))
    }
    return IbisData(
        matches=tuple(matches),
        live_match=live,
        next_match=nxt,
        upcoming_count=len(upcoming),
        live_value=(live.score_str or NO_GOALS_SCORE) if live else None,
        current_entry=calendar_entry(live or nxt, team_id, team_name),
        calendar_entries=tuple(
            entry
            for m in matches
            if not m.cancelled
            and (entry := calendar_entry(m, team_id, team_name)) is not None
        ),
        last_match=last,
        last_value=result_line(last),
        last_outcome=outcome(last, team_id),
        next_attributes=match_attributes(nxt),
        live_attributes=match_attributes(
            live, details.get(live.match_id) if live else None
        ),
        last_attributes=_last_attributes(last, team_id),
        calendar_attributes=calendar_attributes(live, nxt, len(upcoming)),
        next_picture=picture(nxt, team_id),
        live_picture=picture(live, team_id),
        last_picture=picture(last, team_id),
        standings=standings,
        own_rows=own_rows,
        standings_attributes={
            cid: standings_attributes(table, own_rows.get(cid))
            for cid, table in standings.items()
        },
        standings_values={cid: row.position for cid, row in own_rows.items()},
        players=players,
        player_values={pid: p.points for pid, p in players.items()},
        player_pictures={pid: p.image_url for pid, p in players.items() if p.image_url},
        player_attributes={pid: player_attributes(p) for pid, p in players.items()},
        squad_count=len(team_info.players) if team_info else None,
        squad_attributes=squad_attributes(team_info) if team_info else {},
    )


def _last_attributes(last: Match | None, team_id: int | None) -> dict[str, AttrValue]:
    attrs = match_attributes(last)
    result = outcome(last, team_id)
    if result is not None:
        attrs["outcome"] = str(result)
    return attrs


# -------------------------------------------------------------- events


def _event_time(minute: int, second: int) -> str:
    return f"{minute:02d}:{second:02d}"


def _goal_event(
    match: Match,
    goal: GoalEvent,
    event_type: EventType,
    player: str,
    player_id: int | None,
) -> IbisEvent:
    return IbisEvent(
        type=event_type,
        match=match.title,
        match_id=match.match_id,
        score=f"{goal.home_goals} – {goal.away_goals}",
        period=goal.period,
        time=_event_time(goal.minute, goal.second),
        event_id=goal.event_id,
        player=player,
        player_id=player_id,
        team=goal.team_name,
    )


def goal_events(match: Match, goals: Iterable[GoalEvent]) -> list[IbisEvent]:
    """Ett event för målskytten och ett för assisterande spelare (om någon)."""
    result: list[IbisEvent] = []
    for goal in goals:
        result.append(
            _goal_event(match, goal, EventType.GOAL, goal.scorer_name, goal.scorer_id)
        )
        if goal.assist_name:
            result.append(
                _goal_event(
                    match, goal, EventType.ASSIST, goal.assist_name, goal.assist_id
                )
            )
    return result


def penalty_events(match: Match, penalties: Iterable[PenaltyEvent]) -> list[IbisEvent]:
    return [
        IbisEvent(
            type=EventType.PENALTY,
            match=match.title,
            match_id=match.match_id,
            score=match.score_str,
            period=p.period,
            time=_event_time(p.minute, p.second),
            event_id=p.event_id,
            player=p.player_name or None,
            player_id=p.player_id,
            team=p.team_name,
            penalty=p.penalty or None,
        )
        for p in penalties
    ]


_STATUS_EVENTS: Final[dict[tuple[MatchStatus, MatchStatus], EventType]] = {
    (MatchStatus.PLANNED, MatchStatus.IN_PROGRESS): EventType.MATCH_STARTED,
    (MatchStatus.UNKNOWN, MatchStatus.IN_PROGRESS): EventType.MATCH_STARTED,
    (MatchStatus.IN_PROGRESS, MatchStatus.INTERMISSION): EventType.PERIOD_ENDED,
    (MatchStatus.INTERMISSION, MatchStatus.IN_PROGRESS): EventType.PERIOD_STARTED,
    (MatchStatus.IN_PROGRESS, MatchStatus.FINISHED): EventType.MATCH_ENDED,
    (MatchStatus.INTERMISSION, MatchStatus.FINISHED): EventType.MATCH_ENDED,
}


def status_events(old: Iterable[Match], new: Iterable[Match]) -> list[IbisEvent]:
    """Event för avspark, periodpaus, periodstart och slutsignal."""
    before = {m.match_id: m.status for m in old}
    result: list[IbisEvent] = []
    for match in new:
        previous = before.get(match.match_id)
        if previous is None:
            continue
        event_type = _STATUS_EVENTS.get((previous, match.status))
        if event_type is not None:
            result.append(
                IbisEvent(
                    type=event_type,
                    match=match.title,
                    match_id=match.match_id,
                    score=match.score_str,
                )
            )
    return result


def _changes(
    prev: Match, match: Match
) -> list[tuple[ChangeType, str | None, str | None]]:
    found: list[tuple[ChangeType, str | None, str | None]] = []
    if prev.dt != match.dt and not match.is_finished:
        found.append(
            (
                ChangeType.TIME,
                prev.dt.isoformat() if prev.dt else None,
                match.dt.isoformat() if match.dt else None,
            )
        )
    if prev.venue != match.venue and prev.venue and match.venue:
        found.append((ChangeType.VENUE, prev.venue, match.venue))
    if match.cancelled and not prev.cancelled:
        found.append((ChangeType.CANCELLED, None, None))
    if match.postponed and not prev.postponed:
        found.append((ChangeType.POSTPONED, None, None))
    return found


def schedule_changes(old: Iterable[Match], new: Iterable[Match]) -> list[MatchChange]:
    """Ändrad tid eller hall, eller nyss inställd/uppskjuten match."""
    before = {m.match_id: m for m in old}
    return [
        MatchChange(kind, match.title, match.match_id, old_value, new_value)
        for match in new
        if (prev := before.get(match.match_id)) is not None
        for kind, old_value, new_value in _changes(prev, match)
    ]


def newly_finished(old: Iterable[Match], new: Iterable[Match]) -> bool:
    """True om någon match blivit avslutad sedan förra uppdateringen."""
    before = {m.match_id: m.is_finished for m in old}
    return any(m.is_finished and before.get(m.match_id) is False for m in new)
