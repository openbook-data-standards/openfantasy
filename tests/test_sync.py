"""End-to-end sync wiring against an in-memory fake provider (no network)."""

from openfantasy import providers, sync
from openfantasy.providers.base import ProviderInfo
from openfantasy.store import db


class FakeProvider:
    info = ProviderInfo(
        key="fake", name="Fake", sports=("nfl",), requires_auth=False, status="live"
    )

    def league_settings(self, league_key):
        return {
            "league_key": league_key,
            "name": "Fake League",
            "season": "2025",
            "num_teams": 2,
            "current_week": "3",
            "roster_positions": [
                {"position": "QB", "count": 1},
                {"position": "BN", "count": 1},
            ],
            "stat_categories": [],
        }

    def teams(self, league_key):
        return [
            {
                "team_key": "t.1",
                "league_key": league_key,
                "name": "Mine",
                "manager": "Dan",
                "is_mine": True,
            },
            {
                "team_key": "t.2",
                "league_key": league_key,
                "name": "Theirs",
                "manager": "Rival",
                "is_mine": False,
            },
        ]

    def roster(self, team_key, week=None):
        return {
            "players": [
                {
                    "player_key": f"p.{team_key}",
                    "name": "Player",
                    "position": "QB",
                    "slot": "QB",
                    "is_starter": True,
                    "points": 10.0,
                }
            ]
        }

    def scoreboard(self, league_key, week):
        return [
            {
                "side1": {"team_key": "t.1", "name": "Mine", "points": 10.0},
                "side2": {"team_key": "t.2", "name": "Theirs", "points": 5.0},
            }
        ]

    def transactions(self, league_key, week=None):
        return [
            {
                "transaction_key": "tx.1",
                "type": "trade",
                "status": "successful",
                "week": "3",
                "players": [{"player_key": "p.t.1", "name": "Player"}],
            }
        ]

    def free_agents(self, league_key, position=None, count=25):
        return [
            {
                "player_key": "fa.1",
                "name": "Free Agent",
                "position": "RB",
                "points": 7.0,
            }
        ]


def test_sync_persists_everything(monkeypatch):
    monkeypatch.setattr(providers, "get", lambda key: FakeProvider())

    summary = sync.sync_league(provider_key="fake", league_key="l.1", team_key="t.1")

    assert summary["teams"] == 2
    assert summary["rosters_synced"] == 2
    assert summary["matchup_rows"] == 2
    assert summary["transactions"] == 1
    assert summary["free_agents"] == 1
    assert summary["week"] == 3
    assert summary["warnings"] == []

    with db.session() as conn:
        assert db.my_team(conn)["team_key"] == "t.1"
        league = db.get_league(conn, "l.1")
        assert league["roster_positions"][0]["position"] == "QB"
        assert len(db.roster(conn, "t.1", 3)) == 1
        assert db.latest_week(conn, "l.1") == 3
        assert db.free_agents(conn, "l.1")[0]["name"] == "Free Agent"
        assert db.recent_transactions(conn, "l.1")[0]["type"] == "trade"


class RawProvider(FakeProvider):
    def fetch_raw(self, path, params=None):
        return {"path": path, "fantasy_content": {"shape": "live"}}


def test_raw_capture_writes_payloads(monkeypatch, tmp_path):
    monkeypatch.setattr(providers, "get", lambda key: RawProvider())

    summary = sync.sync_league(
        provider_key="fake", league_key="l.1", team_key="t.1", raw=True
    )

    assert summary["warnings"] == []
    raw = summary["raw"]
    assert raw["errors"] == []
    # games, settings, teams, scoreboard, transactions, free agents, roster
    assert len(raw["files"]) == 7
    assert raw["dir"].startswith(str(tmp_path / "home" / "debug"))
    import json

    payload = json.loads(open(raw["files"][0]).read())
    assert "path" in payload and "fantasy_content" in payload
