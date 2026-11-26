"""MCP server over the local store (read-only tools, one sync tool).

Run with ``openfantasy mcp`` or point an MCP client at::

    command: python
    args:    ["-m", "openfantasy.mcp.server"]
"""

from __future__ import annotations

from typing import Any, Optional

from mcp.server.fastmcp import FastMCP

from openfantasy import providers, reports
from openfantasy import sync as sync_mod
from openfantasy.providers.base import ProviderError
from openfantasy.store import db

mcp = FastMCP("openfantasy")


def _guard(fn, *args, **kwargs) -> Any:
    try:
        return fn(*args, **kwargs)
    except (ProviderError, ValueError) as exc:
        return {"error": str(exc)}


@mcp.tool()
def fantasy_providers() -> list[dict[str, Any]]:
    """List vendor providers and whether each adapter is live or a scaffold."""
    return [
        {
            "key": i.key,
            "name": i.name,
            "sports": list(i.sports),
            "requires_auth": i.requires_auth,
            "status": i.status,
        }
        for i in providers.available()
    ]


@mcp.tool()
def fantasy_list_leagues() -> list[dict[str, Any]]:
    """List leagues synced into the local database."""
    with db.session() as conn:
        return db.list_leagues(conn)


@mcp.tool()
def fantasy_league_settings(league_key: str) -> dict[str, Any]:
    """Roster requirements and scoring categories for a synced league."""
    with db.session() as conn:
        found = db.get_league(conn, league_key)
    return found or {"error": f"No synced league '{league_key}'"}


@mcp.tool()
def fantasy_list_teams(league_key: str) -> list[dict[str, Any]]:
    """Teams in a league, including which one is yours (is_mine)."""
    with db.session() as conn:
        return db.list_teams(conn, league_key)


@mcp.tool()
def fantasy_my_team() -> dict[str, Any]:
    """The team you last synced as yours."""
    with db.session() as conn:
        team = db.my_team(conn)
    return team or {
        "error": "No team marked as yours. Run: openfantasy sync --team <team_key>"
    }


@mcp.tool()
def fantasy_team_roster(team_key: str, week: Optional[int] = None) -> dict[str, Any]:
    """Roster slots and players for a team, starters and bench."""
    with db.session() as conn:
        return {"roster": db.roster(conn, team_key, week)}


@mcp.tool()
def fantasy_scoreboard(
    league_key: str, week: Optional[int] = None
) -> list[dict[str, Any]]:
    """Weekly matchups and scores from the last sync."""
    with db.session() as conn:
        target = week or db.latest_week(conn, league_key)
        return db.matchups(conn, league_key, target) if target else []


@mcp.tool()
def fantasy_standings(league_key: str) -> list[dict[str, Any]]:
    """League table: record, points for/against and rank per team."""
    with db.session() as conn:
        return db.league_table(conn, league_key)


@mcp.tool()
def fantasy_league_context(team_key: str) -> dict[str, Any]:
    """Your standings position plus a luck-vs-talent read on the record."""
    with db.session() as conn:
        team = db.get_team(conn, team_key)
        if not team:
            return {"error": f"No synced team '{team_key}'"}
        return {
            "team": team,
            "league_context": reports.league_context(
                conn, team["league_key"], team_key
            ),
        }


@mcp.tool()
def fantasy_roster_health(team_key: str, week: Optional[int] = None) -> dict[str, Any]:
    """Empty starter slots, positional shortages, injuries and start/sit swaps."""
    with db.session() as conn:
        return reports.roster_health(conn, team_key, week)


@mcp.tool()
def fantasy_trade_compare(
    give: list[str], get: list[str], league_key: Optional[str] = None
) -> dict[str, Any]:
    """Compare last recorded points for players you give vs get (not a ROS forecast)."""
    with db.session() as conn:
        return reports.trade_compare(conn, league_key, give, get)


@mcp.tool()
def fantasy_waiver_targets(
    team_key: str, week: Optional[int] = None, limit: int = 10
) -> dict[str, Any]:
    """Free agents at positions where the team is short."""
    with db.session() as conn:
        return reports.waiver_targets(conn, team_key, week, limit)


@mcp.tool()
def fantasy_weekly_report(team_key: str, week: Optional[int] = None) -> dict[str, Any]:
    """One-shot weekly brief: health, matchup, waiver targets, recent transactions."""
    with db.session() as conn:
        return reports.weekly_report(conn, team_key, week)


@mcp.tool()
def fantasy_sql(query: str) -> list[dict[str, Any]]:
    """Run a single read-only SELECT/WITH statement against the local database."""
    with db.session() as conn:
        return _guard(db.read_only_query, conn, query)


@mcp.tool()
def fantasy_sync(
    league_key: str,
    team_key: Optional[str] = None,
    week: Optional[int] = None,
    provider_key: str = "yahoo",
) -> dict[str, Any]:
    """Pull fresh data from the provider into the local database."""
    return _guard(
        sync_mod.sync_league,
        provider_key=provider_key,
        league_key=league_key,
        team_key=team_key,
        week=week,
    )


if __name__ == "__main__":
    mcp.run()
