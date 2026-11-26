"""CLI and HTTP surface smoke tests (no network)."""

import json

from openfantasy.cli import main


def test_doctor_reports_next_steps(capsys):
    assert main(["doctor"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["yahoo"]["token_present"] is False
    assert any("auth yahoo" in step for step in payload["next"])


def test_auth_without_credentials_prints_instructions(capsys, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda *_: (_ for _ in ()).throw(EOFError))
    assert main(["auth", "yahoo"]) == 2
    out = capsys.readouterr().out
    assert "Yahoo OAuth needs an app registration" in out
    assert "developer.yahoo.com/apps/create" in out


def test_auth_captures_credentials_then_logs_in(capsys, monkeypatch):
    answers = iter(["my-client-id", "", "code-123"])
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    monkeypatch.setattr("getpass.getpass", lambda *_: "my-client-secret")
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)

    from openfantasy import config
    from openfantasy.oauth import yahoo as yahoo_oauth
    from openfantasy.oauth.store import Token
    from openfantasy.providers import yahoo as yahoo_provider

    seen = {}

    def fake_exchange(code):
        seen["code"] = code
        return Token(provider="yahoo", access_token="access-123", refresh_token="r-1")

    monkeypatch.setattr(yahoo_oauth, "exchange_code", fake_exchange)
    monkeypatch.setattr(
        yahoo_provider.YahooProvider,
        "leagues",
        lambda self, sport=None: [
            {
                "league_key": "449.l.123",
                "season": "2025",
                "name": "Test",
                "sport": "nfl",
            }
        ],
    )

    assert main(["auth", "yahoo", "--no-browser"]) == 0
    out = capsys.readouterr().out
    assert seen["code"] == "code-123"
    assert "449.l.123" in out
    env_text = config.env_path().read_text()
    assert "YAHOO_CLIENT_ID=my-client-id" in env_text
    assert "YAHOO_CLIENT_SECRET=my-client-secret" in env_text
    assert "YAHOO_REDIRECT_URI=oob" in env_text
    assert config.env_path().stat().st_mode & 0o777 == 0o600


def test_auth_syncs_after_login(capsys, monkeypatch):
    monkeypatch.setenv("YAHOO_CLIENT_ID", "my-client-id")
    monkeypatch.setenv("YAHOO_CLIENT_SECRET", "my-client-secret")
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)

    from openfantasy import sync as sync_mod
    from openfantasy.oauth import yahoo as yahoo_oauth
    from openfantasy.oauth.store import Token
    from openfantasy.providers import yahoo as yahoo_provider

    monkeypatch.setattr(
        yahoo_oauth,
        "exchange_code",
        lambda code: Token(provider="yahoo", access_token="a", refresh_token="r"),
    )
    monkeypatch.setattr(
        yahoo_provider.YahooProvider,
        "leagues",
        lambda self, sport=None: [
            {"league_key": "449.l.99", "season": "2025", "name": "L", "sport": "nfl"}
        ],
    )
    called = {}

    def fake_sync(**kwargs):
        called.update(kwargs)
        return {"league_key": kwargs["league_key"], "teams": 10}

    monkeypatch.setattr(sync_mod, "sync_league", fake_sync)

    assert main(["auth", "yahoo", "--code", "abc", "--sync", "--no-browser"]) == 0
    out = capsys.readouterr().out
    assert called["league_key"] == "449.l.99"
    assert called["provider_key"] == "yahoo"
    assert "report weekly" in out


def test_api_health_and_empty_leagues():
    from fastapi.testclient import TestClient

    from openfantasy.api.http import app

    client = TestClient(app)
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["ok"] is True
    assert client.get("/leagues").json() == []


def test_mcp_tools_importable():
    from openfantasy.mcp.server import mcp

    assert mcp is not None
