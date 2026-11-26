"""SQLite store: one local database the API, MCP server and reports all read.

The schema is intentionally flat and vendor-neutral. Vendor keys (``league_key``,
``team_key``, ``player_key``) are stored as-is; the OpenBook mapping happens at
the reporting/model layer so a re-sync never rewrites canonical ids.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Optional, Sequence

from openfantasy import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS leagues (
    league_key      TEXT PRIMARY KEY,
    provider        TEXT NOT NULL,
    sport           TEXT,
    season          TEXT,
    name            TEXT,
    num_teams       INTEGER,
    scoring_type    TEXT,
    current_week    TEXT,
    roster_json     TEXT,
    stat_categories_json TEXT,
    synced_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS teams (
    team_key        TEXT PRIMARY KEY,
    league_key      TEXT NOT NULL,
    provider        TEXT,
    name            TEXT,
    manager         TEXT,
    waiver_priority INTEGER,
    faab_budget     REAL,
    is_mine         INTEGER DEFAULT 0,
    wins            INTEGER,
    losses          INTEGER,
    ties            INTEGER,
    points_for      REAL,
    points_against  REAL,
    rank            INTEGER,
    playoff_seed    INTEGER,
    synced_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_teams_league ON teams(league_key);

CREATE TABLE IF NOT EXISTS players (
    player_key      TEXT PRIMARY KEY,
    provider        TEXT,
    name            TEXT,
    position        TEXT,
    pro_team        TEXT,
    status          TEXT,
    injury_note     TEXT,
    updated_at      TEXT
);

CREATE TABLE IF NOT EXISTS roster_entries (
    team_key        TEXT NOT NULL,
    week            INTEGER NOT NULL,
    player_key      TEXT NOT NULL,
    slot            TEXT,
    position        TEXT,
    is_starter      INTEGER,
    points          REAL,
    PRIMARY KEY (team_key, week, player_key)
);
CREATE INDEX IF NOT EXISTS idx_roster_team_week ON roster_entries(team_key, week);

CREATE TABLE IF NOT EXISTS matchups (
    league_key      TEXT NOT NULL,
    week            INTEGER NOT NULL,
    team_key        TEXT NOT NULL,
    opponent_key    TEXT,
    points          REAL,
    opponent_points REAL,
    projected       REAL,
    opponent_projected REAL,
    synced_at       TEXT NOT NULL,
    PRIMARY KEY (league_key, week, team_key)
);

CREATE TABLE IF NOT EXISTS transactions (
    transaction_key TEXT PRIMARY KEY,
    league_key      TEXT,
    week            TEXT,
    type            TEXT,
    status          TEXT,
    players_json    TEXT,
    synced_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tx_league ON transactions(league_key, week);

CREATE TABLE IF NOT EXISTS free_agents (
    league_key      TEXT NOT NULL,
    player_key      TEXT NOT NULL,
    week            INTEGER,
    position        TEXT,
    points          REAL,
    synced_at       TEXT,
    PRIMARY KEY (league_key, player_key, week)
);

CREATE TABLE IF NOT EXISTS reports (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    kind            TEXT NOT NULL,
    league_key      TEXT,
    team_key        TEXT,
    payload_json    TEXT NOT NULL,
    created_at      TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect(path: Optional[Path] = None) -> sqlite3.Connection:
    target = Path(path) if path else config.db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    _migrate(conn)
    conn.commit()


# Columns added after the first release; ``ALTER TABLE`` is idempotent via PRAGMA.
_TEAM_COLUMNS: dict[str, str] = {
    "wins": "INTEGER",
    "losses": "INTEGER",
    "ties": "INTEGER",
    "points_for": "REAL",
    "points_against": "REAL",
    "rank": "INTEGER",
    "playoff_seed": "INTEGER",
}


def _migrate(conn: sqlite3.Connection) -> None:
    present = {row["name"] for row in conn.execute("PRAGMA table_info(teams)")}
    for name, decl in _TEAM_COLUMNS.items():
        if name not in present:
            conn.execute(f"ALTER TABLE teams ADD COLUMN {name} {decl}")


@contextmanager
def session(path: Optional[Path] = None) -> Iterator[sqlite3.Connection]:
    conn = connect(path)
    try:
        init_db(conn)
        yield conn
        conn.commit()
    finally:
        conn.close()


# -- writes -----------------------------------------------------------------


def upsert_league(conn: sqlite3.Connection, league: Mapping[str, Any]) -> None:
    conn.execute(
        """
        INSERT INTO leagues (league_key, provider, sport, season, name, num_teams,
                             scoring_type, current_week, roster_json,
                             stat_categories_json, synced_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(league_key) DO UPDATE SET
            provider=excluded.provider, sport=excluded.sport, season=excluded.season,
            name=excluded.name, num_teams=excluded.num_teams,
            scoring_type=excluded.scoring_type, current_week=excluded.current_week,
            roster_json=excluded.roster_json,
            stat_categories_json=excluded.stat_categories_json,
            synced_at=excluded.synced_at
        """,
        (
            league["league_key"],
            league.get("provider", "yahoo"),
            league.get("sport"),
            league.get("season"),
            league.get("name"),
            _int(league.get("num_teams")),
            league.get("scoring_type"),
            league.get("current_week"),
            json.dumps(league.get("roster_positions") or []),
            json.dumps(league.get("stat_categories") or []),
            _now(),
        ),
    )


def upsert_teams(conn: sqlite3.Connection, teams: Iterable[Mapping[str, Any]]) -> None:
    for team in teams:
        conn.execute(
            """
            INSERT INTO teams (team_key, league_key, provider, name, manager,
                               waiver_priority, faab_budget, is_mine, wins, losses,
                               ties, points_for, points_against, rank, playoff_seed,
                               synced_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(team_key) DO UPDATE SET
                league_key=excluded.league_key, provider=excluded.provider,
                name=excluded.name, manager=excluded.manager,
                waiver_priority=excluded.waiver_priority,
                faab_budget=excluded.faab_budget,
                is_mine=COALESCE(excluded.is_mine, teams.is_mine),
                wins=COALESCE(excluded.wins, teams.wins),
                losses=COALESCE(excluded.losses, teams.losses),
                ties=COALESCE(excluded.ties, teams.ties),
                points_for=COALESCE(excluded.points_for, teams.points_for),
                points_against=COALESCE(excluded.points_against, teams.points_against),
                rank=COALESCE(excluded.rank, teams.rank),
                playoff_seed=COALESCE(excluded.playoff_seed, teams.playoff_seed),
                synced_at=excluded.synced_at
            """,
            (
                team["team_key"],
                team["league_key"],
                team.get("provider", "yahoo"),
                team.get("name"),
                team.get("manager"),
                _int(team.get("waiver_priority")),
                _float(team.get("faab_budget")),
                _bool_int(team.get("is_mine")),
                _int(team.get("wins")),
                _int(team.get("losses")),
                _int(team.get("ties")),
                _float(team.get("points_for")),
                _float(team.get("points_against")),
                _int(team.get("rank")),
                _int(team.get("playoff_seed")),
                _now(),
            ),
        )


def save_roster(
    conn: sqlite3.Connection,
    team_key: str,
    week: int,
    players: Iterable[Mapping[str, Any]],
    provider: str = "yahoo",
) -> int:
    count = 0
    conn.execute(
        "DELETE FROM roster_entries WHERE team_key=? AND week=?", (team_key, week)
    )
    for player in players:
        player_key = player.get("player_key")
        if not player_key:
            continue
        conn.execute(
            """
            INSERT INTO players (player_key, provider, name, position, pro_team,
                                 status, injury_note, updated_at)
            VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(player_key) DO UPDATE SET
                name=excluded.name, position=excluded.position,
                pro_team=excluded.pro_team, status=excluded.status,
                injury_note=excluded.injury_note, updated_at=excluded.updated_at
            """,
            (
                player_key,
                provider,
                player.get("name"),
                player.get("position"),
                player.get("pro_team"),
                player.get("status"),
                player.get("injury_note"),
                _now(),
            ),
        )
        conn.execute(
            """
            INSERT INTO roster_entries (team_key, week, player_key, slot,
                                        position, is_starter, points)
            VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(team_key, week, player_key) DO UPDATE SET
                slot=excluded.slot, position=excluded.position,
                is_starter=excluded.is_starter, points=excluded.points
            """,
            (
                team_key,
                week,
                player_key,
                player.get("slot"),
                player.get("position"),
                _bool_int(player.get("is_starter")),
                _float(player.get("points")),
            ),
        )
        count += 1
    return count


def save_matchups(
    conn: sqlite3.Connection,
    league_key: str,
    week: int,
    matchups: Iterable[Mapping[str, Any]],
) -> int:
    count = 0
    for matchup in matchups:
        side1 = matchup.get("side1") or {}
        side2 = matchup.get("side2") or {}
        for me, them in ((side1, side2), (side2, side1)):
            if not me.get("team_key"):
                continue
            conn.execute(
                """
                INSERT INTO matchups (league_key, week, team_key, opponent_key,
                                      points, opponent_points, projected,
                                      opponent_projected, synced_at)
                VALUES (?,?,?,?,?,?,?,?,?)
                ON CONFLICT(league_key, week, team_key) DO UPDATE SET
                    opponent_key=excluded.opponent_key, points=excluded.points,
                    opponent_points=excluded.opponent_points,
                    projected=excluded.projected,
                    opponent_projected=excluded.opponent_projected,
                    synced_at=excluded.synced_at
                """,
                (
                    league_key,
                    week,
                    me.get("team_key"),
                    them.get("team_key"),
                    _float(me.get("points")),
                    _float(them.get("points")),
                    _float(me.get("projected")),
                    _float(them.get("projected")),
                    _now(),
                ),
            )
            count += 1
    return count


def save_transactions(
    conn: sqlite3.Connection, league_key: str, transactions: Iterable[Mapping[str, Any]]
) -> int:
    count = 0
    for tx in transactions:
        key = tx.get("transaction_key")
        if not key:
            continue
        conn.execute(
            """
            INSERT INTO transactions (transaction_key, league_key, week, type,
                                      status, players_json, synced_at)
            VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(transaction_key) DO UPDATE SET
                week=excluded.week, type=excluded.type, status=excluded.status,
                players_json=excluded.players_json, synced_at=excluded.synced_at
            """,
            (
                str(key),
                league_key,
                tx.get("week"),
                tx.get("type"),
                tx.get("status"),
                json.dumps(tx.get("players") or []),
                _now(),
            ),
        )
        count += 1
    return count


def save_free_agents(
    conn: sqlite3.Connection,
    league_key: str,
    week: Optional[int],
    players: Iterable[Mapping[str, Any]],
) -> int:
    count = 0
    conn.execute(
        "DELETE FROM free_agents WHERE league_key=? AND week IS ?", (league_key, week)
    )
    for player in players:
        key = player.get("player_key")
        if not key:
            continue
        conn.execute(
            """
            INSERT INTO free_agents (league_key, player_key, week, position,
                                     points, synced_at)
            VALUES (?,?,?,?,?,?)
            ON CONFLICT(league_key, player_key, week) DO UPDATE SET
                position=excluded.position, points=excluded.points,
                synced_at=excluded.synced_at
            """,
            (
                league_key,
                str(key),
                week,
                player.get("position"),
                _float(player.get("points")),
                _now(),
            ),
        )
        conn.execute(
            """
            INSERT INTO players (player_key, provider, name, position, pro_team,
                                 status, injury_note, updated_at)
            VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(player_key) DO UPDATE SET
                name=COALESCE(excluded.name, players.name),
                position=COALESCE(excluded.position, players.position),
                pro_team=COALESCE(excluded.pro_team, players.pro_team),
                updated_at=excluded.updated_at
            """,
            (
                str(key),
                "yahoo",
                player.get("name"),
                player.get("position"),
                player.get("pro_team"),
                player.get("status"),
                player.get("injury_note"),
                _now(),
            ),
        )
        count += 1
    return count


def add_report(
    conn: sqlite3.Connection,
    kind: str,
    payload: Mapping[str, Any],
    league_key: Optional[str] = None,
    team_key: Optional[str] = None,
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO reports (kind, league_key, team_key, payload_json, created_at)
        VALUES (?,?,?,?,?)
        """,
        (kind, league_key, team_key, json.dumps(payload, default=str), _now()),
    )
    return int(cursor.lastrowid or 0)


# -- reads ------------------------------------------------------------------


def list_leagues(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM leagues ORDER BY season DESC, name").fetchall()
    return [_league_row(row) for row in rows]


def get_league(conn: sqlite3.Connection, league_key: str) -> Optional[dict[str, Any]]:
    row = conn.execute(
        "SELECT * FROM leagues WHERE league_key=?", (league_key,)
    ).fetchone()
    return _league_row(row) if row else None


def _league_row(row: sqlite3.Row) -> dict[str, Any]:
    league = dict(row)
    league["roster_positions"] = json.loads(league.pop("roster_json") or "[]")
    league["stat_categories"] = json.loads(league.pop("stat_categories_json") or "[]")
    return league


def list_teams(conn: sqlite3.Connection, league_key: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM teams WHERE league_key=? ORDER BY team_key", (league_key,)
    ).fetchall()
    return [dict(row) for row in rows]


def get_team(conn: sqlite3.Connection, team_key: str) -> Optional[dict[str, Any]]:
    row = conn.execute("SELECT * FROM teams WHERE team_key=?", (team_key,)).fetchone()
    return dict(row) if row else None


def my_team(conn: sqlite3.Connection) -> Optional[dict[str, Any]]:
    row = conn.execute(
        "SELECT * FROM teams WHERE is_mine=1 ORDER BY synced_at DESC LIMIT 1"
    ).fetchone()
    return dict(row) if row else None


def league_table(conn: sqlite3.Connection, league_key: str) -> list[dict[str, Any]]:
    """Standings order: rank if the provider gave one, else wins then points."""
    rows = conn.execute(
        """
        SELECT team_key, name, manager, is_mine, wins, losses, ties,
               points_for, points_against, rank, playoff_seed
        FROM teams WHERE league_key=?
        ORDER BY COALESCE(rank, 999), COALESCE(wins, 0) DESC,
                 COALESCE(points_for, 0) DESC
        """,
        (league_key,),
    ).fetchall()
    return [dict(row) for row in rows]


def roster(
    conn: sqlite3.Connection, team_key: str, week: Optional[int] = None
) -> list[dict[str, Any]]:
    if week is None:
        row = conn.execute(
            "SELECT MAX(week) AS week FROM roster_entries WHERE team_key=?",
            (team_key,),
        ).fetchone()
        week = row["week"] if row and row["week"] is not None else None
    if week is None:
        return []
    rows = conn.execute(
        """
        SELECT r.*, p.name, p.pro_team, p.status, p.injury_note
        FROM roster_entries r LEFT JOIN players p ON p.player_key = r.player_key
        WHERE r.team_key=? AND r.week=?
        ORDER BY r.is_starter DESC, r.slot
        """,
        (team_key, week),
    ).fetchall()
    return [dict(row) for row in rows]


def latest_week(conn: sqlite3.Connection, league_key: str) -> Optional[int]:
    row = conn.execute(
        "SELECT MAX(week) AS week FROM matchups WHERE league_key=?", (league_key,)
    ).fetchone()
    return row["week"] if row and row["week"] is not None else None


def matchups(
    conn: sqlite3.Connection, league_key: str, week: int
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT m.*, t.name AS team_name
        FROM matchups m LEFT JOIN teams t ON t.team_key = m.team_key
        WHERE m.league_key=? AND m.week=? ORDER BY m.points DESC
        """,
        (league_key, week),
    ).fetchall()
    return [dict(row) for row in rows]


def free_agents(
    conn: sqlite3.Connection,
    league_key: str,
    position: Optional[str] = None,
    limit: int = 25,
) -> list[dict[str, Any]]:
    sql = """
        SELECT f.*, p.name, p.pro_team, p.status, p.injury_note
        FROM free_agents f LEFT JOIN players p ON p.player_key = f.player_key
        WHERE f.league_key=?
    """
    params: list[Any] = [league_key]
    if position:
        sql += " AND f.position=?"
        params.append(position.upper())
    sql += " ORDER BY COALESCE(f.points, -1) DESC LIMIT ?"
    params.append(limit)
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def recent_transactions(
    conn: sqlite3.Connection, league_key: str, limit: int = 25
) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM transactions WHERE league_key=? ORDER BY week DESC, synced_at DESC LIMIT ?",
        (league_key, limit),
    ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["players"] = json.loads(item.pop("players_json") or "[]")
        out.append(item)
    return out


def latest_reports(
    conn: sqlite3.Connection, kind: Optional[str] = None, limit: int = 10
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM reports"
    params: list[Any] = []
    if kind:
        sql += " WHERE kind=?"
        params.append(kind)
    sql += " ORDER BY created_at DESC LIMIT ?"
    params.append(limit)
    out = []
    for row in conn.execute(sql, params).fetchall():
        item = dict(row)
        item["payload"] = json.loads(item.pop("payload_json") or "{}")
        out.append(item)
    return out


FORBIDDEN = (
    "insert",
    "update",
    "delete",
    "drop",
    "alter",
    "create",
    "attach",
    "pragma",
)


def read_only_query(
    conn: sqlite3.Connection, sql: str, params: Sequence[Any] = ()
) -> list[dict[str, Any]]:
    """Run a single SELECT/WITH statement. Anything else is refused."""
    stripped = sql.strip().lower()
    if not stripped.startswith(("select", "with")):
        raise ValueError("Only SELECT/WITH statements are allowed.")
    for token in FORBIDDEN:
        if f" {token} " in f" {stripped} ":
            raise ValueError(f"Refusing statement containing '{token}'.")
    cursor = conn.execute(sql, params)
    return [dict(row) for row in cursor.fetchall()]


# -- coercion ---------------------------------------------------------------


def _int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _bool_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    return 1 if value else 0
