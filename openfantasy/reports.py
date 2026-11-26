"""Reports computed from the local store.

These are deliberately data-derived. Where a real projection is required and no
projector is wired, a report says so instead of inventing a number.
"""

from __future__ import annotations

import re
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Optional

from openfantasy.store import db

BENCH_SLOTS = {"BN", "IR", "IR+", "IL", "IL+", "NA"}
SLOT_ALIASES = {
    "W/R/T": "FLEX",
    "R/W/T": "FLEX",
    "W/R": "FLEX",
    "W/T": "FLEX",
    "R/T": "FLEX",
    "UTIL": "FLEX",
    "Q/W/R/T": "SUPERFLEX",
    "SUPER_FLEX": "SUPERFLEX",
}


def _slot_base(value: Optional[str]) -> str:
    text = (value or "").upper().strip()
    text = re.sub(r"\d+$", "", text)
    return SLOT_ALIASES.get(text, text)


def _points(row: Mapping[str, Any]) -> Optional[float]:
    value = row.get("points")
    return float(value) if value is not None else None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# -- league context ---------------------------------------------------------


def _record(team: Mapping[str, Any]) -> Optional[str]:
    wins, losses, ties = team.get("wins"), team.get("losses"), team.get("ties")
    if wins is None and losses is None:
        return None
    line = f"{wins or 0}-{losses or 0}"
    return f"{line}-{ties}" if ties else line


def league_context(
    conn: sqlite3.Connection, league_key: str, team_key: str
) -> dict[str, Any]:
    """Standings plus a read on whether the record reflects scoring or luck.

    Deliberately comparative: a losing record with top-half scoring is a very
    different problem from a losing record with bottom-half scoring, and trading
    talent away is the wrong fix for the first one.
    """
    table = db.league_table(conn, league_key)
    if not table:
        return {}
    mine = next((t for t in table if t["team_key"] == team_key), None)
    if mine is None:
        return {}

    scored = sorted(
        (t for t in table if t.get("points_for") is not None),
        key=lambda t: t["points_for"],
        reverse=True,
    )
    count = len(scored)
    points_rank = next(
        (i + 1 for i, t in enumerate(scored) if t["team_key"] == team_key), None
    )
    median = scored[count // 2]["points_for"] if scored else None

    position = next(
        (i + 1 for i, t in enumerate(table) if t["team_key"] == team_key), None
    )
    notes: list[str] = []
    if points_rank and count and position:
        if points_rank <= (count + 1) // 2 and position > (count + 1) // 2:
            notes.append(
                f"You rank {points_rank}/{count} in points scored but {position}/{count} "
                "in the table: your scoring is fine and the record is the outlier "
                "(close losses / schedule). Fixing this with a talent-dumping trade "
                "usually makes it worse."
            )
        elif points_rank > (count + 1) // 2:
            notes.append(
                f"You rank {points_rank}/{count} in points scored: the team is not "
                "putting up league-average points, so this is a talent/lineup problem "
                "rather than bad luck."
            )

    return {
        "teams": len(table),
        "record": _record(mine),
        "position": position,
        "points_for": mine.get("points_for"),
        "points_against": mine.get("points_against"),
        "points_for_rank": points_rank,
        "points_for_median": median,
        "playoff_seed": mine.get("playoff_seed"),
        "table": [
            {
                "team_key": t["team_key"],
                "name": t.get("name"),
                "manager": t.get("manager"),
                "is_mine": bool(t.get("is_mine")),
                "record": _record(t),
                "points_for": t.get("points_for"),
                "rank": t.get("rank"),
            }
            for t in table
        ],
        "notes": notes,
    }


# -- roster health ----------------------------------------------------------


def roster_health(
    conn: sqlite3.Connection, team_key: str, week: Optional[int] = None
) -> dict[str, Any]:
    team = db.get_team(conn, team_key)
    if not team:
        return {
            "error": f"Unknown team_key '{team_key}'. Run 'openfantasy sync' first."
        }

    league = db.get_league(conn, team["league_key"]) or {}
    if week is None:
        row = conn.execute(
            "SELECT MAX(week) AS week FROM roster_entries WHERE team_key=?",
            (team_key,),
        ).fetchone()
        week = row["week"] if row else None
    entries = db.roster(conn, team_key, week)

    required: Counter[str] = Counter()
    for slot in league.get("roster_positions") or []:
        base = _slot_base(slot.get("position"))
        if base in BENCH_SLOTS or not base:
            continue
        required[base] += int(slot.get("count") or 0)

    starters = [e for e in entries if e.get("is_starter")]
    bench = [e for e in entries if not e.get("is_starter")]

    filled: Counter[str] = Counter(_slot_base(e.get("slot")) for e in starters)
    expected = sum(required.values())
    positions = {
        pos: {
            "required": req,
            "starting": filled.get(pos, 0),
            "short": max(0, req - filled.get(pos, 0)),
            "bench": sum(1 for e in bench if e.get("position") == pos),
        }
        for pos, req in sorted(required.items())
    }

    injuries = [
        {
            "name": e.get("name"),
            "slot": e.get("slot"),
            "status": e.get("injury_note") or e.get("status"),
        }
        for e in entries
        if e.get("injury_note") or (e.get("status") and e.get("status") != "OK")
    ]

    swaps = _suggested_swaps(starters, bench)

    notes = [
        "Points shown are recorded actual points from the last synced week, not projections.",
    ]
    if expected and len(starters) < expected:
        notes.append(
            f"{expected - len(starters)} starting slot(s) are empty — this is the "
            "single biggest lever on a losing record."
        )

    return {
        "team": {
            "team_key": team["team_key"],
            "name": team.get("name"),
            "manager": team.get("manager"),
        },
        "league": {
            "league_key": league.get("league_key"),
            "name": league.get("name"),
            "season": league.get("season"),
        },
        "week": week,
        "expected_starters": expected,
        "filled_starters": len(starters),
        "empty_starter_slots": max(0, expected - len(starters)),
        "positions": positions,
        "injuries": injuries,
        "bench_outscoring_starters": swaps,
        "roster_size": len(entries),
        "league_context": league_context(conn, team["league_key"], team_key),
        "notes": notes,
    }


def _suggested_swaps(
    starters: Iterable[Mapping[str, Any]], bench: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    starters = [e for e in starters if _points(e) is not None]
    bench = [e for e in bench if _points(e) is not None]
    if not starters or not bench:
        return []
    swaps = []
    for position in {e.get("position") for e in starters}:
        at_pos = [e for e in starters if e.get("position") == position]
        bench_pos = [e for e in bench if e.get("position") == position]
        if not at_pos or not bench_pos:
            continue
        weakest = min(at_pos, key=lambda e: _points(e) or 0)
        strongest = max(bench_pos, key=lambda e: _points(e) or 0)
        gain = (_points(strongest) or 0) - (_points(weakest) or 0)
        if gain > 0:
            swaps.append(
                {
                    "position": position,
                    "bench": strongest.get("name"),
                    "bench_points": _points(strongest),
                    "starter": weakest.get("name"),
                    "starter_points": _points(weakest),
                    "gain": round(gain, 2),
                }
            )
    swaps.sort(key=lambda s: s["gain"], reverse=True)
    return swaps


# -- player resolution ------------------------------------------------------


def resolve_player(
    conn: sqlite3.Connection, identifier: str
) -> Optional[dict[str, Any]]:
    row = conn.execute(
        "SELECT * FROM players WHERE player_key=?", (identifier,)
    ).fetchone()
    if row is None:
        row = conn.execute(
            "SELECT * FROM players WHERE lower(name)=lower(?) LIMIT 1", (identifier,)
        ).fetchone()
    if row is None:
        row = conn.execute(
            "SELECT * FROM players WHERE lower(name) LIKE ? ORDER BY length(name) LIMIT 1",
            (f"%{identifier.lower()}%",),
        ).fetchone()
    if row is None:
        return None
    player = dict(row)
    points = conn.execute(
        """
        SELECT week, points FROM roster_entries
        WHERE player_key=? AND points IS NOT NULL
        ORDER BY week DESC LIMIT 1
        """,
        (player["player_key"],),
    ).fetchone()
    player["points"] = points["points"] if points else None
    player["points_week"] = points["week"] if points else None
    return player


# -- trade analysis ---------------------------------------------------------


def trade_compare(
    conn: sqlite3.Connection,
    league_key: Optional[str],
    give: Iterable[str],
    get: Iterable[str],
) -> dict[str, Any]:
    give_players = [resolve_player(conn, item) for item in give]
    get_players = [resolve_player(conn, item) for item in get]

    missing = [
        item
        for item, player in list(zip(give, give_players)) + list(zip(get, get_players))
        if player is None
    ]

    def summarise(players: list[Optional[dict[str, Any]]]) -> dict[str, Any]:
        known = [p for p in players if p]
        points = [p["points"] for p in known if p.get("points") is not None]
        return {
            "players": known,
            "recorded_points_total": round(sum(points), 2) if points else None,
            "players_missing_points": sum(1 for p in known if p.get("points") is None),
        }

    give_summary = summarise(give_players)
    get_summary = summarise(get_players)

    delta = None
    verdict = "insufficient data"
    if (
        give_summary["recorded_points_total"] is not None
        and get_summary["recorded_points_total"] is not None
    ):
        delta = round(
            get_summary["recorded_points_total"]
            - give_summary["recorded_points_total"],
            2,
        )
        verdict = (
            "favours you" if delta > 0 else "favours them" if delta < 0 else "even"
        )

    caveats = [
        "Compares last recorded weekly points only; it is not a rest-of-season projection.",
        "Positional scarcity, playoff schedule and injury outlook are not modelled here.",
    ]

    payload = {
        "generated_at": _now(),
        "league_key": league_key,
        "give": give_summary,
        "get": get_summary,
        "recorded_delta": delta,
        "verdict": verdict,
        "unresolved": missing,
        "caveats": caveats,
    }
    db.add_report(conn, "trade", payload, league_key)
    return payload


# -- waiver wire ------------------------------------------------------------


def waiver_targets(
    conn: sqlite3.Connection,
    team_key: str,
    week: Optional[int] = None,
    limit: int = 10,
) -> dict[str, Any]:
    health = roster_health(conn, team_key, week)
    if "error" in health:
        return health
    league_key = health["league"]["league_key"]

    short_positions = [
        pos for pos, info in health["positions"].items() if info["short"] > 0
    ]
    # FLEX/SUPERFLEX shortage can be filled by RB/WR/TE.
    expanded = set(short_positions)
    if "FLEX" in expanded:
        expanded.update({"RB", "WR", "TE"})
    if "SUPERFLEX" in expanded:
        expanded.update({"QB", "RB", "WR", "TE"})

    pool = db.free_agents(conn, league_key, limit=max(limit * 5, 50))
    if expanded:
        preferred = [p for p in pool if p.get("position") in expanded]
        others = [p for p in pool if p.get("position") not in expanded]
        pool = preferred + others

    targets = pool[:limit]
    payload = {
        "generated_at": _now(),
        "team_key": team_key,
        "league_key": league_key,
        "short_positions": sorted(expanded) or None,
        "targets": [
            {
                "player_key": p["player_key"],
                "name": p.get("name"),
                "position": p.get("position"),
                "pro_team": p.get("pro_team"),
                "recorded_points": p.get("points"),
                "status": p.get("status"),
            }
            for p in targets
        ],
        "notes": [
            "Free agents are as of the last sync; re-run 'openfantasy sync' first.",
            "Ranked by last recorded points, not by projection.",
        ],
    }
    db.add_report(conn, "waivers", payload, league_key, team_key)
    return payload


# -- scoreboard & weekly ----------------------------------------------------


def matchup_for(
    conn: sqlite3.Connection, league_key: str, team_key: str, week: int
) -> Optional[dict[str, Any]]:
    row = conn.execute(
        "SELECT * FROM matchups WHERE league_key=? AND team_key=? AND week=?",
        (league_key, team_key, week),
    ).fetchone()
    return dict(row) if row else None


def weekly_report(
    conn: sqlite3.Connection, team_key: str, week: Optional[int] = None
) -> dict[str, Any]:
    health = roster_health(conn, team_key, week)
    if "error" in health:
        return health
    league_key = health["league"]["league_key"]
    week = health["week"] or db.latest_week(conn, league_key) or 0

    payload = {
        "generated_at": _now(),
        "week": week,
        "health": health,
        "matchup": matchup_for(conn, league_key, team_key, week),
        "waiver_targets": waiver_targets(conn, team_key, week),
        "recent_transactions": db.recent_transactions(conn, league_key, limit=10),
    }
    db.add_report(conn, "weekly", payload, league_key, team_key)
    return payload
