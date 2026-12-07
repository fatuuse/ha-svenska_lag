"""Diagnostik. Innehåller inga namn, ID:n, token eller hemligheter."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from .auth import IbisAuth
from .const import CONF_SEASON_ID, DOMAIN, SEASON_AUTO, MatchStatus
from .runtime import InnebandyConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: InnebandyConfigEntry
) -> dict[str, Any]:
    integration = await async_get_integration(hass, DOMAIN)
    coordinator = entry.runtime_data.coordinator
    client = coordinator.client
    auth: IbisAuth = client.auth
    data = coordinator.data
    interval = coordinator.update_interval

    status_counts = {status.name: 0 for status in MatchStatus}
    for match in data.matches if data else ():
        status_counts[match.status.name] += 1

    return {
        "integration_version": str(integration.version),
        "entry": {
            "version": entry.version,
            "object_type": str(coordinator.object_type),
            "season_option": entry.options.get(CONF_SEASON_ID, SEASON_AUTO),
            "season_in_use": coordinator.season_id,
        },
        "coordinator": {
            "last_update_success": coordinator.last_update_success,
            "last_exception": (
                repr(coordinator.last_exception) if coordinator.last_exception else None
            ),
            "update_interval_s": interval.total_seconds() if interval else None,
            "live_interval_s": coordinator.live_interval,
            "events_enabled": coordinator.events_enabled,
        },
        "auth": {
            "signing_available": auth.signing_available,
            "has_session_secret": auth.has_session_secret,
            "token_expires_at": (
                auth.token_expires_at.isoformat() if auth.token_expires_at else None
            ),
        },
        # Delad klient: räknarna gäller alla Innebandy-poster tillsammans.
        "api_stats_shared": asdict(client.stats),
        "data": {
            "match_count": len(data.matches) if data else 0,
            "upcoming_count": data.upcoming_count if data else 0,
            "has_live_match": bool(data and data.live_match),
            "has_next_match": bool(data and data.next_match),
            "matches_without_time": (
                sum(1 for m in data.matches if m.dt is None) if data else 0
            ),
            "status_counts": status_counts,
            "standings_count": len(data.standings) if data else 0,
            "has_own_standings_row": bool(data and data.own_rows),
            "players_configured": len(coordinator.player_ids),
            "players_found": len(data.players) if data else 0,
            "squad_count": data.squad_count if data else None,
            "has_last_match": bool(data and data.last_match),
        },
    }
