"""Unit tests for normalisation, OAuth helpers and the provider registry."""

import time

import pytest

from openfantasy import http, providers
from openfantasy.normalize import collect, collection, first, merge
from openfantasy.oauth import store
from openfantasy.oauth.store import Token
from openfantasy.oauth.yahoo import build_authorization_url, extract_code
from openfantasy.providers.base import ProviderError

# -- normalize --------------------------------------------------------------


def test_merge_list_of_singletons():
    assert merge([{"a": 1}, {"b": 2}, {"a": 3}]) == {"a": 3, "b": 2}


def test_merge_nested_lists():
    payload = {"player": [[{"player_key": "p.1"}, {"name": {"full": "Bijan"}}]]}
    assert merge(payload["player"])["name"]["full"] == "Bijan"


def test_merge_drops_count():
    assert merge({"0": {"a": 1}, "count": 1}) == {"0": {"a": 1}}


def test_collection_numeric():
    assert collection({"0": {"x": 1}, "1": {"x": 2}, "count": 2}) == [
        {"x": 1},
        {"x": 2},
    ]


def test_collection_respects_count():
    node = {"0": {"a": 1}, "1": {"a": 2}, "2": {"a": 3}, "count": 2}
    assert collection(node) == [{"a": 1}, {"a": 2}]


def test_collect_finds_nested_league():
    fc = {
        "users": {
            "0": {
                "user": [
                    {"guid": "g"},
                    {
                        "games": {
                            "0": {
                                "game": [
                                    {"game_key": "nfl"},
                                    {
                                        "leagues": {
                                            "0": {
                                                "league": [
                                                    {"league_key": "449.l.1"},
                                                    {"name": "L"},
                                                ]
                                            },
                                            "count": 1,
                                        }
                                    },
                                ]
                            }
                        }
                    },
                ]
            }
        }
    }
    leagues = collect(fc, "league_key")
    assert len(leagues) == 1
    assert leagues[0]["league_key"] == "449.l.1"
    assert leagues[0]["name"] == "L"


def test_first_is_depth_first():
    assert first({"a": {"b": {"nickname": "Dan"}}}, "nickname") == "Dan"
    assert first({"a": 1}, "missing") is None


# -- oauth ------------------------------------------------------------------


def test_extract_code_variants():
    assert extract_code("abc123") == "abc123"
    assert extract_code("https://localhost:8080/cb?code=xyz&state=s") == "xyz"
    assert extract_code("code=xyz") == "xyz"
    assert extract_code('  "https://x/cb?code=yy"  ') == "yy"


def test_extract_code_rejects_error():
    with pytest.raises(ValueError):
        extract_code("error=invalid_scope")


def test_build_authorization_url():
    url, state = build_authorization_url(
        client_id="cid", redirect="oob", requested_scope="fspt-r"
    )
    assert url.startswith("https://api.login.yahoo.com/oauth2/request_auth?")
    assert "client_id=cid" in url
    assert "redirect_uri=oob" in url
    assert "response_type=code" in url
    assert state in url


def test_token_store_roundtrip_and_permissions():
    token = Token(
        provider="yahoo",
        access_token="a",
        refresh_token="r",
        expires_at=time.time() + 3600,
    )
    path = store.save(token)
    assert (path.stat().st_mode & 0o777) == 0o600
    loaded = store.load("yahoo")
    assert loaded is not None
    assert loaded.access_token == "a"
    assert not loaded.expired()
    assert store.delete("yahoo") is True
    assert store.load("yahoo") is None


def test_token_expiry():
    assert Token(provider="x", access_token="a", expires_at=time.time() - 10).expired()
    assert not Token(provider="x", access_token="a").expired()


# -- registry ---------------------------------------------------------------


def test_registry_has_live_and_scaffold():
    infos = {i.key: i for i in providers.available()}
    assert infos["yahoo"].status == "live"
    assert infos["espn"].status == "scaffold"
    assert infos["sleeper"].requires_auth is False


def test_scaffold_provider_raises():
    with pytest.raises(ProviderError):
        providers.get("espn").leagues()


def test_unknown_provider_raises():
    with pytest.raises(KeyError):
        providers.get("does-not-exist")


# -- yahoo parsing ----------------------------------------------------------


def test_yahoo_teams_parse_standings(monkeypatch):
    from openfantasy.providers.yahoo import YahooProvider

    payload = {
        "fantasy_content": {
            "league": [
                {"league_key": "449.l.1"},
                {
                    "teams": {
                        "0": {
                            "team": [
                                [
                                    {"team_key": "449.l.1.t.1"},
                                    {"name": "Mine"},
                                    {"is_owned_by_current_login": 1},
                                ],
                                {
                                    "team_standings": {
                                        "rank": "3",
                                        "playoff_seed": "3",
                                        "outcome_totals": {
                                            "wins": "4",
                                            "losses": "5",
                                            "ties": "0",
                                            "percentage": ".444",
                                        },
                                        "points_for": "912.5",
                                        "points_against": "980.1",
                                    },
                                    "managers": [{"manager": {"nickname": "Dan"}}],
                                },
                            ]
                        },
                        "count": 1,
                    }
                },
            ]
        }
    }

    provider = YahooProvider()
    monkeypatch.setattr(provider, "_get", lambda path, params=None: payload)
    teams = provider.teams("449.l.1")

    assert len(teams) == 1
    team = teams[0]
    assert team["team_key"] == "449.l.1.t.1"
    assert team["is_mine"] is True
    assert team["manager"] == "Dan"
    assert team["wins"] == 4 and team["losses"] == 5 and team["ties"] == 0
    assert team["points_for"] == 912.5
    assert team["rank"] == 3


def test_yahoo_standings_endpoint_shape(monkeypatch):
    from openfantasy.providers.yahoo import YahooProvider

    payload = {
        "fantasy_content": {
            "league": {
                "standings": {
                    "0": {
                        "teams": {
                            "0": {
                                "team": [
                                    [{"team_key": "t.1"}],
                                    {
                                        "team_standings": {
                                            "rank": "1",
                                            "outcome_totals": {
                                                "wins": "7",
                                                "losses": "2",
                                                "ties": "0",
                                            },
                                            "points_for": "1000.0",
                                        }
                                    },
                                ]
                            },
                            "count": 1,
                        }
                    },
                    "count": 1,
                }
            }
        }
    }

    provider = YahooProvider()
    monkeypatch.setattr(provider, "_get", lambda path, params=None: payload)
    rows = provider.standings("449.l.1")

    assert rows == [
        {
            "team_key": "t.1",
            "wins": 7,
            "losses": 2,
            "ties": 0,
            "points_for": 1000.0,
            "rank": 1,
        }
    ]


# -- yahoo transport: refresh/retry policy ----------------------------------


def _yahoo_provider_with_token(monkeypatch, access_token="a"):
    from openfantasy.providers import yahoo as yahoo_transport

    monkeypatch.setattr(
        yahoo_transport.yahoo_oauth,
        "get_valid_token",
        lambda: Token(provider="yahoo", access_token=access_token),
    )
    return yahoo_transport, yahoo_transport.YahooProvider()


def test_yahoo_403_does_not_refresh(monkeypatch):
    """A 403 is app entitlement; refreshing would rotate the token for nothing."""
    transport, provider = _yahoo_provider_with_token(monkeypatch)

    def fail_403(*_args, **_kwargs):
        raise http.HttpError(403, "url", "not authorized")

    def refresh_forbidden(*_args, **_kwargs):
        raise AssertionError("refresh() must not be called on a 403")

    monkeypatch.setattr(transport.http, "request_json", fail_403)
    monkeypatch.setattr(transport.yahoo_oauth, "refresh", refresh_forbidden)

    with pytest.raises(ProviderError):
        provider._get("/users;use_login=1/games")


def test_yahoo_401_refreshes_once(monkeypatch):
    transport, provider = _yahoo_provider_with_token(monkeypatch)
    calls = {"refreshes": 0}

    def request(url, **_kwargs):
        if calls["refreshes"] == 0:
            raise http.HttpError(401, url, "expired")
        return {"ok": True}

    def refresh(*_args, **_kwargs):
        calls["refreshes"] += 1
        return Token(provider="yahoo", access_token="b")

    monkeypatch.setattr(transport.http, "request_json", request)
    monkeypatch.setattr(transport.yahoo_oauth, "refresh", refresh)

    assert provider._get("/x") == {"ok": True}
    assert calls["refreshes"] == 1
    assert provider.last_raw == {"ok": True}


def test_yahoo_5xx_retries_with_backoff(monkeypatch):
    transport, provider = _yahoo_provider_with_token(monkeypatch)
    sleeps: list[float] = []
    attempts = {"n": 0}

    def request(url, **_kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise http.HttpError(503, url, "busy")
        return {"ok": True}

    monkeypatch.setattr(transport.http, "request_json", request)
    monkeypatch.setattr(transport.time, "sleep", sleeps.append)

    assert provider._get("/x") == {"ok": True}
    assert attempts["n"] == 2
    assert sleeps == [transport.BACKOFF_SECONDS]
