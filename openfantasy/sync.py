"""Pull a league from a provider into the local SQLite store."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from openfantasy import config, providers
from openfantasy.providers.base import ProviderError
from openfantasy.store import db


def capture_raw(
    provider: Any,
    league_key: str,
    team_key: Optional[str] = None,
    week: Optional[int] = None,
) -> dict[str, Any]:
    """Write unparsed provider payloads to the debug dir.

    Used when a live endpoint's shape does not match what the adapter expects:
    capture once, then refine the parser against the real JSON instead of
    guessing.
    """
    if not hasattr(provider, "fetch_raw"):
        return {"dir": None, "files": [], "errors": ["provider has no fetch_raw"]}

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = Path(config.debug_dir()) / f"{provider.info.key}-{stamp}"
    out_dir.mkdir(parents=True, exist_ok=True)

    targets: dict[str, str] = {
        "games": "/users;use_login=1/games",
        "league_settings": f"/league/{league_key}/settings",
        "teams": f"/league/{league_key}/teams",
    }
    if week:
        targets["scoreboard"] = f"/league/{league_key}/scoreboard;week={week}"
        targets["transactions"] = f"/league/{league_key}/transactions;week={week}"
    targets["free_agents"] = f"/league/{league_key}/players;status=A;count=25"
    if team_key:
        roster_path = f"/team/{team_key}/roster"
        if week:
            roster_path += f";week={week}"
        targets["roster"] = roster_path

    files: list[str] = []
    errors: list[str] = []
    for name, path in targets.items():
        try:
            payload = provider.fetch_raw(path)
        except Exception as exc:  # noqa: BLE001 - capture is best-effort
            errors.append(f"{name}: {exc}")
            continue
        target = out_dir / f"{name}.json"
        target.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        files.append(str(target))
    return {"dir": str(out_dir), "files": files, "errors": errors}


def sync_league(
    provider_key: str = "yahoo",
    league_key: Optional[str] = None,
    team_key: Optional[str] = None,
    week: Optional[int] = None,
    sport: str = "nfl",
    rosters: str = "all",
    free_agents: bool = True,
    free_agent_count: int = 50,
    raw: bool = False,
) -> dict[str, Any]:
    """Fetch settings, teams, rosters, scoreboard and transactions.

    ``rosters`` is ``"all"`` (needed for trade/waiver analysis) or ``"mine"``.
    """
    if not league_key:
        raise ValueError(
            "league_key is required (run 'openfantasy leagues' to find it)"
        )

    provider = providers.get(provider_key)
    warnings: list[str] = []

    with db.session() as conn:
        settings = provider.league_settings(league_key)
        settings["provider"] = provider_key
        settings.setdefault("sport", sport)
        db.upsert_league(conn, settings)

        teams = provider.teams(league_key)

        # Fill any record/rank gaps from the league standings endpoint.
        if hasattr(provider, "standings"):
            try:
                extra = {
                    row["team_key"]: row
                    for row in provider.standings(league_key)
                    if row.get("team_key")
                }
            except ProviderError as exc:
                extra = {}
                warnings.append(f"standings: {exc}")
            for team in teams:
                for key, value in (extra.get(team.get("team_key")) or {}).items():
                    if key != "team_key" and team.get(key) is None:
                        team[key] = value

        for team in teams:
            team.setdefault("league_key", league_key)
            team["provider"] = provider_key
            if team_key:
                team["is_mine"] = team.get("team_key") == team_key
            elif team.get("is_mine") is None:
                team.pop("is_mine", None)
        db.upsert_teams(conn, teams)

        target_week = week
        if target_week is None:
            current = settings.get("current_week")
            target_week = int(current) if str(current).isdigit() else 1

        if rosters == "mine" and team_key:
            roster_team_keys = [team_key]
        else:
            roster_team_keys = [t["team_key"] for t in teams]

        raw_capture: Optional[dict[str, Any]] = None
        if raw:
            mine = team_key or next(
                (t["team_key"] for t in teams if t.get("is_mine")), None
            )
            raw_capture = capture_raw(provider, league_key, mine, target_week)
            warnings.extend(f"raw {e}" for e in raw_capture.get("errors") or [])

        roster_sizes = {}
        for key in roster_team_keys:
            try:
                data = provider.roster(key, target_week)
            except ProviderError as exc:
                warnings.append(f"roster {key}: {exc}")
                continue
            roster_sizes[key] = db.save_roster(
                conn, key, target_week, data.get("players") or [], provider_key
            )

        matchup_count = 0
        try:
            matchups = provider.scoreboard(league_key, target_week)
            matchup_count = db.save_matchups(conn, league_key, target_week, matchups)
        except ProviderError as exc:
            warnings.append(f"scoreboard: {exc}")

        transaction_count = 0
        try:
            transactions = provider.transactions(league_key, target_week)
            transaction_count = db.save_transactions(conn, league_key, transactions)
        except ProviderError as exc:
            warnings.append(f"transactions: {exc}")

        free_agent_count_saved = 0
        if free_agents:
            try:
                agents = provider.free_agents(league_key, count=free_agent_count)
                free_agent_count_saved = db.save_free_agents(
                    conn, league_key, target_week, agents
                )
            except ProviderError as exc:
                warnings.append(f"free agents: {exc}")

        summary = {
            "provider": provider_key,
            "league_key": league_key,
            "league_name": settings.get("name"),
            "team_key": team_key,
            "week": target_week,
            "teams": len(teams),
            "rosters_synced": len(roster_sizes),
            "roster_entries": sum(roster_sizes.values()),
            "matchup_rows": matchup_count,
            "transactions": transaction_count,
            "free_agents": free_agent_count_saved,
            "warnings": warnings,
        }
        if raw_capture is not None:
            summary["raw"] = raw_capture
        db.add_report(conn, "sync", summary, league_key, team_key)
        return summary
