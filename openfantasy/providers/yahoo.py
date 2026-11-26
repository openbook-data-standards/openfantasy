"""Yahoo Fantasy adapter (live).

Endpoints are the public Fantasy Sports API v2 resource chains. Every response
is returned as a plain, vendor-neutral dict; the raw payload is kept on
``self.last_raw`` for debugging (``openfantasy sync --raw``).

Parsing is deliberately tolerant (see :mod:`openfantasy.normalize`): Yahoo nests
entities in arrays-of-singletons and keys collections numerically. Because the
exact live shape can only be confirmed against a real account, ``--raw`` exists
to capture payloads and refine extraction after first login.
"""

from __future__ import annotations

import time
import urllib.parse
from collections.abc import Mapping
from typing import Any, Optional

from openfantasy import http
from openfantasy.normalize import collect, collection, dig, first, merge, text
from openfantasy.oauth import yahoo as yahoo_oauth
from openfantasy.providers import register
from openfantasy.providers.base import ProviderError, ProviderInfo

API_BASE = "https://fantasysports.yahooapis.com/fantasy/v2"
BENCH_SLOTS = {"BN", "IR", "IR+", "IL", "IL+", "NA"}
RETRY_STATUSES = {500, 502, 503, 504}
MAX_RETRIES = 2
BACKOFF_SECONDS = 2.0


def _clean(mapping: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in mapping.items() if v is not None and v != "" and v != []}


def _num(value: Any) -> Optional[float]:
    if isinstance(value, Mapping):
        value = value.get("total")
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any) -> Optional[int]:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _standings_fields(team: Mapping[str, Any]) -> dict[str, Any]:
    """Flatten Yahoo's ``team_standings`` block into plain columns."""
    block = team.get("team_standings")
    block = block if isinstance(block, Mapping) else {}
    outcomes = block.get("outcome_totals")
    outcomes = outcomes if isinstance(outcomes, Mapping) else {}
    return _clean(
        {
            "wins": _as_int(outcomes.get("wins")),
            "losses": _as_int(outcomes.get("losses")),
            "ties": _as_int(outcomes.get("ties")),
            "points_for": _num(block.get("points_for"))
            or _num(team.get("team_points")),
            "points_against": _num(block.get("points_against")),
            "rank": _as_int(block.get("rank")),
            "playoff_seed": _as_int(block.get("playoff_seed")),
        }
    )


def _slot(player: Mapping[str, Any]) -> Optional[str]:
    selected = player.get("selected_position")
    if isinstance(selected, Mapping):
        pos = selected.get("position")
        return str(pos).upper() if pos else None
    if isinstance(selected, str):
        return selected.upper()
    return None


def _position(player: Mapping[str, Any]) -> Optional[str]:
    for key in ("display_position", "position"):
        value = player.get(key)
        if isinstance(value, str) and value:
            return value.upper()
    eligible = player.get("eligible_positions")
    entries = eligible if isinstance(eligible, list) else [eligible]
    for entry in entries:
        merged = merge(entry) if isinstance(entry, (Mapping, list)) else {}
        pos = merged.get("position")
        if isinstance(pos, str) and pos:
            return pos.upper()
    return None


def _player_summary(player: Mapping[str, Any]) -> dict[str, Any]:
    slot = _slot(player)
    return _clean(
        {
            "player_key": str(player.get("player_key")),
            "name": text(player.get("name")) or first(player, "full"),
            "position": _position(player),
            "slot": slot,
            "pro_team": player.get("editorial_team_abbr")
            or player.get("editorial_team_full_name"),
            "status": player.get("status"),
            "injury_note": player.get("injury_note") or player.get("status_full"),
            "points": _num(player.get("player_points")),
            "is_starter": (slot not in BENCH_SLOTS) if slot else None,
        }
    )


@register
class YahooProvider:
    info = ProviderInfo(
        key="yahoo",
        name="Yahoo Fantasy",
        sports=("nfl", "nba", "mlb", "nhl"),
        requires_auth=True,
        status="live",
        notes="OAuth 2.0 (fspt-r). Set YAHOO_CLIENT_ID / YAHOO_CLIENT_SECRET.",
    )

    def __init__(self, debug_raw: bool = False):
        self.debug_raw = debug_raw
        self.last_raw: Optional[dict] = None

    # -- transport ---------------------------------------------------------

    def _get(
        self, path: str, params: Optional[dict[str, Any]] = None
    ) -> dict[str, Any]:
        query = {"format": "json"}
        if params:
            query.update(params)
        url = f"{API_BASE}{path}?{urllib.parse.urlencode(query)}"

        token = yahoo_oauth.get_valid_token()
        refreshed = False
        attempt = 0
        while True:
            try:
                data = http.request_json(
                    url, headers={"Authorization": f"Bearer {token.access_token}"}
                )
                break
            except http.HttpError as exc:
                # A fresh token can only fix a 401. A 403 means the Yahoo *app* is
                # not entitled to the Fantasy API, which re-auth cannot change.
                if exc.status == 401 and not refreshed:
                    refreshed = True
                    token = yahoo_oauth.refresh()
                    continue
                if exc.status == 403:
                    raise ProviderError(
                        f"{exc}\n"
                        "Yahoo accepted the token but the *app* is not entitled to the "
                        "Fantasy API — this is a permission, not an auth failure, so "
                        "refreshing or re-authorizing will not fix it. Check API "
                        "Permissions at https://developer.yahoo.com/apps/; if it is "
                        "already listed, the app needs Yahoo's Fantasy API review."
                    ) from exc
                if exc.status in RETRY_STATUSES and attempt < MAX_RETRIES:
                    attempt += 1
                    time.sleep(BACKOFF_SECONDS * attempt)
                    continue
                raise ProviderError(str(exc)) from exc
        self.last_raw = data
        return data

    @staticmethod
    def _fc(data: Any) -> Any:
        return dig(data, "fantasy_content", default=data)

    def fetch_raw(self, path: str, params: Optional[dict[str, Any]] = None) -> Any:
        """Escape hatch for inspecting an endpoint before parsing is refined."""
        return self._get(path, params)

    # -- games & leagues ---------------------------------------------------

    def games(self) -> list[dict[str, Any]]:
        fc = self._fc(self._get("/users;use_login=1/games"))
        games = []
        for game in collect(fc, "game_key"):
            season = game.get("season")
            games.append(
                _clean(
                    {
                        "game_key": str(game.get("game_key")),
                        "code": game.get("code"),
                        "name": game.get("name"),
                        "season": str(season) if season is not None else None,
                        "is_offseason": game.get("is_offseason"),
                    }
                )
            )
        games.sort(
            key=lambda g: (str(g.get("season") or ""), str(g.get("code") or "")),
            reverse=True,
        )
        return games

    def leagues(self, sport: Optional[str] = None) -> list[dict[str, Any]]:
        result = []
        for game in self.games():
            if sport and game.get("code") != sport:
                continue
            for league in self._leagues_for_game(game["game_key"]):
                result.append(self._league_summary(league, game))
        return result

    def _leagues_for_game(self, game_key: str) -> list[dict[str, Any]]:
        fc = self._fc(
            self._get(f"/users;use_login=1/games;game_keys={game_key}/leagues")
        )
        return collect(fc, "league_key")

    @staticmethod
    def _league_summary(
        league: Mapping[str, Any], game: Mapping[str, Any]
    ) -> dict[str, Any]:
        season = league.get("season") or game.get("season")
        current_week = league.get("current_week")
        return _clean(
            {
                "provider": "yahoo",
                "league_key": league.get("league_key"),
                "league_id": league.get("league_id"),
                "name": league.get("name"),
                "sport": game.get("code"),
                "season": str(season) if season is not None else None,
                "game_key": game.get("game_key"),
                "num_teams": league.get("num_teams"),
                "scoring_type": league.get("scoring_type"),
                "league_type": league.get("league_type"),
                "draft_status": league.get("draft_status"),
                "current_week": str(current_week) if current_week is not None else None,
            }
        )

    # -- league detail -----------------------------------------------------

    def league_settings(self, league_key: str) -> dict[str, Any]:
        fc = self._fc(self._get(f"/league/{league_key}/settings"))
        league = merge(collect(fc, "league_key"))
        roster_positions = []
        for entry in collect(fc, "position"):
            pos = entry.get("position")
            if isinstance(pos, str) and entry.get("count") is not None:
                roster_positions.append(
                    {"position": pos.upper(), "count": int(entry.get("count") or 0)}
                )
        stat_categories = []
        for entry in collect(fc, "stat_id"):
            name = entry.get("name") or entry.get("display_name")
            if name:
                stat_categories.append({"stat_id": entry.get("stat_id"), "name": name})
        season = league.get("season")
        return _clean(
            {
                "provider": "yahoo",
                "league_key": league_key,
                "name": league.get("name"),
                "season": str(season) if season is not None else None,
                "num_teams": league.get("num_teams"),
                "scoring_type": league.get("scoring_type"),
                "roster_positions": roster_positions,
                "stat_categories": stat_categories,
            }
        )

    def teams(self, league_key: str) -> list[dict[str, Any]]:
        fc = self._fc(self._get(f"/league/{league_key}/teams"))
        teams = []
        for team in collect(fc, "team_key"):
            owned = team.get("is_owned_by_current_login")
            row = _clean(
                {
                    "provider": "yahoo",
                    "league_key": league_key,
                    "team_key": team.get("team_key"),
                    "team_id": team.get("team_id"),
                    "name": team.get("name"),
                    "manager": first(team, "nickname") or first(team, "manager_name"),
                    "waiver_priority": team.get("waiver_priority"),
                    "faab_budget": first(team, "faab_budget"),
                    "number_of_moves": team.get("number_of_moves"),
                    "number_of_trades": team.get("number_of_trades"),
                    "is_mine": bool(int(owned)) if owned is not None else None,
                }
            )
            row.update(_standings_fields(team))
            teams.append(row)
        teams.sort(key=lambda t: str(t.get("team_key")))
        return teams

    def standings(self, league_key: str) -> list[dict[str, Any]]:
        """Second source for records/rank; tolerant of an unexpected shape."""
        fc = self._fc(self._get(f"/league/{league_key}/standings"))
        rows = []
        for team in collect(fc, "team_key"):
            fields = _standings_fields(team)
            if not fields:
                continue
            rows.append({"team_key": team.get("team_key"), **fields})
        return rows

    # -- rosters & scoring -------------------------------------------------

    def roster(self, team_key: str, week: Optional[int] = None) -> dict[str, Any]:
        path = f"/team/{team_key}/roster"
        if week:
            path += f";week={week}"
        fc = self._fc(self._get(path))
        players = [_player_summary(p) for p in collect(fc, "player_key")]
        return _clean(
            {
                "provider": "yahoo",
                "team_key": team_key,
                "week": week,
                "players": players,
            }
        )

    def scoreboard(self, league_key: str, week: int) -> list[dict[str, Any]]:
        fc = self._fc(self._get(f"/league/{league_key}/scoreboard;week={week}"))
        matchups = []
        for matchup in collect(fc, "matchup"):
            raw_teams = matchup.get("teams")
            entries = (
                raw_teams if isinstance(raw_teams, list) else collection(raw_teams)
            )
            sides = []
            for entry in entries:
                team = merge(entry)
                if not team.get("team_key"):
                    found = collect(entry, "team_key")
                    if found:
                        team = {**team, **found[0]}
                sides.append(
                    _clean(
                        {
                            "team_key": team.get("team_key"),
                            "name": team.get("name"),
                            "points": _num(team.get("team_points")),
                            "projected": _num(team.get("team_projected_points")),
                        }
                    )
                )
            if len(sides) >= 2:
                matchups.append(
                    {
                        "provider": "yahoo",
                        "league_key": league_key,
                        "week": week,
                        "side1": sides[0],
                        "side2": sides[1],
                    }
                )
        return matchups

    def transactions(
        self, league_key: str, week: Optional[int] = None
    ) -> list[dict[str, Any]]:
        path = f"/league/{league_key}/transactions"
        if week:
            path += f";week={week}"
        fc = self._fc(self._get(path))
        out = []
        for tx in collect(fc, "transaction_key"):
            players = [
                {"player_key": str(p.get("player_key")), "name": text(p.get("name"))}
                for p in collect(tx, "player_key")
                if p is not tx
            ]
            week_value = tx.get("week")
            out.append(
                _clean(
                    {
                        "provider": "yahoo",
                        "transaction_key": tx.get("transaction_key"),
                        "type": tx.get("type"),
                        "status": tx.get("status"),
                        "timestamp": tx.get("timestamp"),
                        "week": str(week_value) if week_value is not None else None,
                        "players": players or None,
                    }
                )
            )
        return out

    def free_agents(
        self, league_key: str, position: Optional[str] = None, count: int = 25
    ) -> list[dict[str, Any]]:
        path = f"/league/{league_key}/players;status=A"
        if position:
            path += f";position={position}"
        path += f";count={count}"
        fc = self._fc(self._get(path))
        return [_player_summary(p) for p in collect(fc, "player_key")]
