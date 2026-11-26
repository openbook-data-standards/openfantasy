"""Store and report tests against an isolated SQLite database."""

import pytest

from openfantasy import reports
from openfantasy.store import db


def seed(conn):
    db.upsert_league(
        conn,
        {
            "league_key": "l.1",
            "provider": "yahoo",
            "name": "Test League",
            "season": "2025",
            "num_teams": 2,
            "roster_positions": [
                {"position": "QB", "count": 1},
                {"position": "RB", "count": 2},
                {"position": "BN", "count": 2},
            ],
            "stat_categories": [],
        },
    )
    db.upsert_teams(
        conn,
        [
            {
                "team_key": "t.1",
                "league_key": "l.1",
                "name": "Mine",
                "manager": "Dan",
                "is_mine": True,
            },
            {
                "team_key": "t.2",
                "league_key": "l.1",
                "name": "Theirs",
                "manager": "Rival",
            },
        ],
    )
    db.save_roster(
        conn,
        "t.1",
        1,
        [
            {
                "player_key": "p.1",
                "name": "QB One",
                "position": "QB",
                "slot": "QB",
                "is_starter": True,
                "points": 20.0,
            },
            {
                "player_key": "p.2",
                "name": "RB Starter",
                "position": "RB",
                "slot": "RB1",
                "is_starter": True,
                "points": 10.0,
            },
            # RB2 deliberately empty
            {
                "player_key": "p.3",
                "name": "Bench RB",
                "position": "RB",
                "slot": "BN1",
                "is_starter": False,
                "points": 15.0,
            },
        ],
    )
    db.save_free_agents(
        conn,
        "l.1",
        1,
        [
            {"player_key": "fa.1", "name": "Free RB", "position": "RB", "points": 12.0},
        ],
    )


def test_roster_health_flags_empty_slot_and_bench_upgrade():
    with db.session() as conn:
        seed(conn)
    with db.session() as conn:
        health = reports.roster_health(conn, "t.1", 1)
    assert health["expected_starters"] == 3
    assert health["filled_starters"] == 2
    assert health["empty_starter_slots"] == 1
    assert health["positions"]["RB"]["short"] == 1
    swaps = health["bench_outscoring_starters"]
    assert swaps and swaps[0]["bench"] == "Bench RB"
    assert swaps[0]["gain"] == 5.0


def test_trade_compare_uses_recorded_points():
    with db.session() as conn:
        seed(conn)
    with db.session() as conn:
        result = reports.trade_compare(conn, "l.1", give=["QB One"], get=["Bench RB"])
    assert result["give"]["recorded_points_total"] == 20.0
    assert result["get"]["recorded_points_total"] == 15.0
    assert result["recorded_delta"] == -5.0
    assert result["verdict"] == "favours them"
    assert not result["unresolved"]


def test_waiver_targets_prefers_short_positions():
    with db.session() as conn:
        seed(conn)
    with db.session() as conn:
        result = reports.waiver_targets(conn, "t.1", 1, limit=5)
    assert "RB" in (result["short_positions"] or [])
    assert result["targets"][0]["name"] == "Free RB"


def test_my_team_from_seed():
    with db.session() as conn:
        seed(conn)
        assert db.my_team(conn)["team_key"] == "t.1"


def test_standings_persist_and_drive_context():
    with db.session() as conn:
        seed(conn)
        db.upsert_teams(
            conn,
            [
                {
                    "team_key": "t.1",
                    "league_key": "l.1",
                    "name": "Mine",
                    "wins": 3,
                    "losses": 6,
                    "ties": 0,
                    "points_for": 980.4,
                    "points_against": 1010.2,
                },
                {
                    "team_key": "t.2",
                    "league_key": "l.1",
                    "name": "Theirs",
                    "wins": 6,
                    "losses": 3,
                    "ties": 0,
                    "points_for": 700.1,
                    "points_against": 690.0,
                },
            ],
        )

    with db.session() as conn:
        context = reports.league_context(conn, "l.1", "t.1")
        health = reports.roster_health(conn, "t.1", 1)

    assert context["record"] == "3-6"
    # Second on points but last in the table -> luck, not talent.
    assert context["points_for_rank"] == 1
    assert context["position"] == 2
    assert any("outlier" in note for note in context["notes"])
    assert health["league_context"]["record"] == "3-6"
    # Upserts must not blank out previously stored values.
    with db.session() as conn:
        db.upsert_teams(
            conn, [{"team_key": "t.1", "league_key": "l.1", "name": "Mine"}]
        )
        assert db.get_team(conn, "t.1")["wins"] == 3


def test_read_only_query_guard():
    with db.session() as conn:
        seed(conn)
        assert (
            db.read_only_query(conn, "SELECT COUNT(*) AS n FROM leagues")[0]["n"] == 1
        )
        with pytest.raises(ValueError):
            db.read_only_query(conn, "DELETE FROM leagues")
        with pytest.raises(ValueError):
            db.read_only_query(conn, "SELECT 1; DROP TABLE leagues")
