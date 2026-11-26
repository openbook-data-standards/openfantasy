"""FastAPI app over the local store (read-mostly, plus an explicit /sync)."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Query

from openfantasy import __version__, config, providers, reports
from openfantasy import sync as sync_mod
from openfantasy.providers.base import ProviderError
from openfantasy.store import db

app = FastAPI(
    title="openfantasy",
    version=__version__,
    description="Vendor-neutral fantasy sports data, normalised to OpenBook Fantasy.",
)


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "version": __version__,
        "db": str(config.db_path()),
        "providers": [p.key for p in providers.available()],
    }


@app.get("/providers")
def list_providers() -> list[dict[str, Any]]:
    return [
        {
            "key": info.key,
            "name": info.name,
            "sports": list(info.sports),
            "requires_auth": info.requires_auth,
            "status": info.status,
            "notes": info.notes,
        }
        for info in providers.available()
    ]


@app.get("/leagues")
def leagues() -> list[dict[str, Any]]:
    with db.session() as conn:
        return db.list_leagues(conn)


@app.get("/leagues/{league_key}")
def league(league_key: str) -> dict[str, Any]:
    with db.session() as conn:
        found = db.get_league(conn, league_key)
    if not found:
        raise HTTPException(404, f"No synced league '{league_key}'")
    return found


@app.get("/leagues/{league_key}/teams")
def teams(league_key: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        return db.list_teams(conn, league_key)


@app.get("/leagues/{league_key}/scoreboard")
def scoreboard(league_key: str, week: Optional[int] = None) -> list[dict[str, Any]]:
    with db.session() as conn:
        target = week or db.latest_week(conn, league_key)
        if target is None:
            return []
        return db.matchups(conn, league_key, target)


@app.get("/leagues/{league_key}/standings")
def standings(league_key: str) -> list[dict[str, Any]]:
    with db.session() as conn:
        return db.league_table(conn, league_key)


@app.get("/leagues/{league_key}/waivers")
def league_waivers(
    league_key: str,
    position: Optional[str] = None,
    limit: int = Query(25, ge=1, le=200),
) -> list[dict[str, Any]]:
    with db.session() as conn:
        return db.free_agents(conn, league_key, position, limit)


@app.get("/teams/{team_key}/roster")
def team_roster(team_key: str, week: Optional[int] = None) -> dict[str, Any]:
    with db.session() as conn:
        team = db.get_team(conn, team_key)
        if not team:
            raise HTTPException(404, f"No synced team '{team_key}'")
        return {"team": team, "roster": db.roster(conn, team_key, week)}


@app.get("/teams/{team_key}/health")
def team_health(team_key: str, week: Optional[int] = None) -> dict[str, Any]:
    with db.session() as conn:
        return reports.roster_health(conn, team_key, week)


@app.get("/teams/{team_key}/context")
def team_context(team_key: str) -> dict[str, Any]:
    """Standings plus the luck-vs-talent read."""
    with db.session() as conn:
        team = db.get_team(conn, team_key)
        if not team:
            raise HTTPException(404, f"No synced team '{team_key}'")
        return {
            "team": team,
            "league_context": reports.league_context(
                conn, team["league_key"], team_key
            ),
        }


@app.get("/reports/trade")
def trade(
    give: list[str] = Query(...),
    get: list[str] = Query(...),
    league_key: Optional[str] = None,
) -> dict[str, Any]:
    with db.session() as conn:
        return reports.trade_compare(conn, league_key, give, get)


@app.get("/reports/waivers")
def waivers(
    team_key: str,
    week: Optional[int] = None,
    limit: int = Query(10, ge=1, le=100),
) -> dict[str, Any]:
    with db.session() as conn:
        return reports.waiver_targets(conn, team_key, week, limit)


@app.get("/reports/weekly")
def weekly(team_key: str, week: Optional[int] = None) -> dict[str, Any]:
    with db.session() as conn:
        return reports.weekly_report(conn, team_key, week)


@app.get("/reports/recent")
def recent(kind: Optional[str] = None, limit: int = Query(10, ge=1, le=100)):
    with db.session() as conn:
        return db.latest_reports(conn, kind, limit)


@app.post("/sync")
def sync_endpoint(
    league_key: str,
    team_key: Optional[str] = None,
    week: Optional[int] = None,
    provider_key: str = "yahoo",
    free_agents: bool = True,
) -> dict[str, Any]:
    try:
        return sync_mod.sync_league(
            provider_key=provider_key,
            league_key=league_key,
            team_key=team_key,
            week=week,
            free_agents=free_agents,
        )
    except ProviderError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.get("/sql")
def sql(
    q: str = Query(..., description="A single SELECT/WITH statement"),
) -> list[dict[str, Any]]:
    with db.session() as conn:
        try:
            return db.read_only_query(conn, q)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
