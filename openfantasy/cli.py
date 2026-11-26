"""Command line interface: ``python -m openfantasy <command>``."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import webbrowser
from datetime import datetime, timezone
from typing import Any, Optional

from openfantasy import __version__, config, providers, reports
from openfantasy import sync as sync_mod
from openfantasy.oauth import store as token_store
from openfantasy.oauth import yahoo as yahoo_oauth
from openfantasy.providers.base import ProviderError
from openfantasy.store import db


def _write_last_raw(provider: Any) -> Optional[str]:
    """Persist a provider's last payload so a parsing mismatch can be fixed."""
    payload = getattr(provider, "last_raw", None)
    if not payload:
        return None
    try:
        target = config.debug_dir() / f"{provider.info.key}-last-raw.json"
        target.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    except OSError:
        return None
    return str(target)


YAHOO_APP_HELP = """\
Yahoo OAuth needs an app registration (one-time, free).

1. Open: https://developer.yahoo.com/apps/create/
     Application Name   openfantasy
     Application Type   Installed Application  (uses callback 'oob')
                        or Web Application + callback domain 'localhost'
     API Permissions    Fantasy Sports -> Read  (or Read/Write)
2. Copy the Client ID (Consumer Key) and Client Secret (Consumer Secret).
   If you chose a Web Application, also set YAHOO_REDIRECT_URI=https://localhost
   in openfantasy/.env so the callback URL matches what you registered.
"""


def _capture_credentials() -> bool:
    """Prompt for whatever app credentials are missing and persist them to ``.env``."""
    print(YAHOO_APP_HELP)
    client_id = config.setting("YAHOO_CLIENT_ID")
    client_secret = config.setting("YAHOO_CLIENT_SECRET")
    redirect = config.setting("YAHOO_REDIRECT_URI")
    try:
        if not client_id:
            client_id = input("Client ID (Consumer Key): ").strip()
        if not client_secret:
            client_secret = getpass.getpass("Client Secret (hidden): ").strip()
        if not redirect:
            redirect = input("Callback URI [oob]: ").strip() or "oob"
    except EOFError:
        print("\nNo terminal input available. Set these in openfantasy/.env instead:")
        print("  YAHOO_CLIENT_ID=...")
        print("  YAHOO_CLIENT_SECRET=...")
        print("  YAHOO_REDIRECT_URI=oob")
        print("Then re-run:  openfantasy auth yahoo")
        return False
    if not client_id or not client_secret:
        print("Both the Client ID and Client Secret are required.")
        return False
    values = {"YAHOO_CLIENT_ID": client_id, "YAHOO_CLIENT_SECRET": client_secret}
    if not config.setting("YAHOO_REDIRECT_URI"):
        values["YAHOO_REDIRECT_URI"] = redirect
    try:
        path = config.write_env(values)
    except OSError as exc:
        print(f"Could not write credentials to {config.env_path()}: {exc}")
        return False
    os.environ.update(values)
    print(f"\nSaved to {path} (mode 0600, git-ignored).")
    return True


def _print(payload: Any) -> None:
    print(json.dumps(payload, indent=2, default=str))


def _iso(ts: Optional[float]) -> Optional[str]:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


# -- doctor -----------------------------------------------------------------


def cmd_doctor(_: argparse.Namespace) -> int:
    token = token_store.load("yahoo")
    client_id = config.setting("YAHOO_CLIENT_ID")
    client_secret = config.setting("YAHOO_CLIENT_SECRET")

    with db.session() as conn:
        counts = {
            table: conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
            for table in ("leagues", "teams", "roster_entries", "free_agents")
        }

    next_steps = []
    if not client_id or not client_secret:
        next_steps.append(
            "Create a Yahoo app at https://developer.yahoo.com/apps/create/ "
            "(auth yahoo will prompt for the two values)"
        )
    if not token:
        next_steps.append("Run: openfantasy auth yahoo")
    elif token.expired():
        next_steps.append("Yahoo token expired; it will auto-refresh on next call")
    if not counts["leagues"]:
        next_steps.append(
            "Run: openfantasy sync --league <league_key> --team <team_key>"
        )

    _print(
        {
            "version": __version__,
            "home": str(config.home_dir()),
            "db": str(config.db_path()),
            "providers": [
                {
                    "key": i.key,
                    "status": i.status,
                    "requires_auth": i.requires_auth,
                }
                for i in providers.available()
            ],
            "yahoo": {
                "client_id_set": bool(client_id),
                "client_secret_set": bool(client_secret),
                "redirect_uri": yahoo_oauth.redirect_uri(),
                "scope": yahoo_oauth.scope(),
                "token_present": token is not None,
                "token_expired": token.expired() if token else None,
                "token_expires_at": _iso(token.expires_at) if token else None,
            },
            "synced": counts,
            "next": next_steps or ["Ready: sync and generate reports"],
        }
    )
    return 0


# -- auth -------------------------------------------------------------------


def cmd_auth(args: argparse.Namespace) -> int:
    if args.provider != "yahoo":
        print(
            f"OAuth is implemented for yahoo only so far; '{args.provider}' is a scaffold."
        )
        return 2

    if not config.setting("YAHOO_CLIENT_ID") or not config.setting(
        "YAHOO_CLIENT_SECRET"
    ):
        if not _capture_credentials():
            return 2

    if getattr(args, "redirect", None):
        os.environ["YAHOO_REDIRECT_URI"] = args.redirect

    url, _state = yahoo_oauth.build_authorization_url()
    print("\nOpen this URL in a browser and approve access:\n")
    print(f"  {url}\n")
    print(
        f"redirect_uri = {yahoo_oauth.redirect_uri()}   scope = {yahoo_oauth.scope()}\n"
    )
    if not args.no_browser and sys.stdin.isatty():
        try:
            if webbrowser.open(url):
                print("(Opened in your default browser.)\n")
        except Exception:  # noqa: BLE001 - opening a browser is best-effort
            pass
    print("After approving, Yahoo shows a code (redirect_uri=oob) or sends you to")
    print(
        "your redirect URL with ?code=... — paste either the code or the whole URL.\n"
    )

    pasted = args.code
    if not pasted:
        try:
            pasted = input("Paste code or callback URL: ")
        except EOFError:
            print("\nNo terminal input available. Re-run non-interactively with:")
            print("  openfantasy auth yahoo --code '<code>'")
            return 2

    try:
        token = yahoo_oauth.exchange_code(yahoo_oauth.extract_code(pasted))
    except Exception as exc:  # noqa: BLE001 - surface the real OAuth error
        print(f"OAuth failed: {exc}")
        return 1

    print(f"\nAuthenticated. Access token valid until {_iso(token.expires_at)}.")
    print("Verifying against the Yahoo Fantasy API...\n")

    provider = providers.get("yahoo")
    try:
        leagues = provider.leagues(sport=args.sport)
    except Exception as exc:  # noqa: BLE001
        print(f"Token saved, but the league lookup failed: {exc}")
        raw = _write_last_raw(provider)
        if raw:
            print(f"The unparsed payload is saved at {raw}")
            print("Paste it back and the response parser can be corrected.")
        print("Re-run 'openfantasy leagues' after the cause is resolved.")
        return 0

    if not leagues:
        print("No leagues found for this account/season.")
        return 0

    print(f"Found {len(leagues)} league(s):")
    for league in leagues:
        print(
            f"  {league['league_key']:<24} {league.get('season', ''):<6} "
            f"{league.get('name', '')}  [{league.get('sport')}]"
        )

    league_key = leagues[0]["league_key"]
    should_sync = args.sync
    if (
        not should_sync
        and not args.no_prompt
        and sys.stdin.isatty()
        and len(leagues) >= 1
    ):
        try:
            answer = (
                input(f"\nSync {league_key} into the local database now? [Y/n] ")
                .strip()
                .lower()
            )
        except EOFError:
            answer = "n"
        should_sync = answer in ("", "y", "yes")

    if should_sync:
        print()
        try:
            summary = sync_mod.sync_league(
                provider_key="yahoo",
                league_key=league_key,
                team_key=args.team,
                sport=args.sport,
                raw=True,
            )
        except Exception as exc:  # noqa: BLE001 - keep the token, report the failure
            print(f"Sync failed: {exc}")
            print("Your token is saved. Re-run once fixed:")
            print(f"  openfantasy sync --league {league_key} --raw")
            return 1
        _print(summary)
        print("\nNext:  openfantasy report weekly")
        return 0

    print("\nNext:")
    print(f"  openfantasy sync --league {league_key}")
    print("  openfantasy report weekly")
    return 0


def cmd_logout(args: argparse.Namespace) -> int:
    removed = token_store.delete(args.provider)
    print(f"{'Removed' if removed else 'No'} stored token for {args.provider}.")
    return 0


# -- live provider calls ----------------------------------------------------


def cmd_leagues(args: argparse.Namespace) -> int:
    if args.saved:
        with db.session() as conn:
            _print(db.list_leagues(conn))
        return 0
    leagues = providers.get(args.provider).leagues(sport=args.sport)
    if args.json:
        _print(leagues)
        return 0
    if not leagues:
        print("No leagues returned.")
        return 0
    print(f"{'league_key':<24} {'season':<6} {'sport':<4} name")
    for league in leagues:
        print(
            f"{league.get('league_key', ''):<24} {str(league.get('season', '')):<6} "
            f"{league.get('sport', ''):<4} {league.get('name', '')}"
        )
    return 0


def _resolve_league(args: argparse.Namespace) -> Optional[str]:
    if getattr(args, "league", None):
        return args.league
    with db.session() as conn:
        saved = db.list_leagues(conn)
    if len(saved) == 1:
        print(f"Using the only synced league: {saved[0]['league_key']}")
        return saved[0]["league_key"]
    live = providers.get(getattr(args, "provider", "yahoo")).leagues(
        sport=getattr(args, "sport", None)
    )
    if len(live) == 1:
        print(f"Using the only league on the account: {live[0]['league_key']}")
        return live[0]["league_key"]
    print("Pass --league. Options:")
    for league in live or saved:
        key = league.get("league_key")
        print(
            f"  {key:<24} {str(league.get('season', '')):<6} {league.get('name', '')}"
        )
    return None


def cmd_sync(args: argparse.Namespace) -> int:
    league_key = _resolve_league(args)
    if not league_key:
        return 2
    summary = sync_mod.sync_league(
        provider_key=args.provider,
        league_key=league_key,
        team_key=args.team,
        week=args.week,
        sport=args.sport,
        rosters=args.rosters,
        free_agents=not args.no_free_agents,
        raw=args.raw,
    )
    _print(summary)
    return 0


# -- reports ----------------------------------------------------------------


def _resolve_team(args: argparse.Namespace) -> Optional[str]:
    if getattr(args, "team", None):
        return args.team
    with db.session() as conn:
        team = db.my_team(conn)
        if team:
            return team["team_key"]
        teams = (
            db.list_teams(conn, args.league) if getattr(args, "league", None) else []
        )
    if len(teams) == 1:
        return teams[0]["team_key"]
    print("Pass --team <team_key> (see 'openfantasy teams --league <key>').")
    return None


def cmd_teams(args: argparse.Namespace) -> int:
    with db.session() as conn:
        _print(db.list_teams(conn, args.league))
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    with db.session() as conn:
        if args.kind == "trade":
            if not args.give or not args.get:
                print(
                    "Usage: openfantasy report trade --give <player> --give <player> "
                    "--get <player> [--league <key>]"
                )
                return 2
            _print(reports.trade_compare(conn, args.league, args.give, args.get))
            return 0

        team_key = _resolve_team(args)
        if not team_key:
            return 2

        if args.kind == "health":
            _print(reports.roster_health(conn, team_key, args.week))
        elif args.kind == "waivers":
            _print(reports.waiver_targets(conn, team_key, args.week, args.limit))
        elif args.kind == "weekly":
            _print(reports.weekly_report(conn, team_key, args.week))
        else:  # pragma: no cover - argparse constrains choices
            print(f"Unknown report kind '{args.kind}'")
            return 2
    return 0


def cmd_sql(args: argparse.Namespace) -> int:
    with db.session() as conn:
        _print(db.read_only_query(conn, args.query))
    return 0


# -- servers ----------------------------------------------------------------


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run("openfantasy.api.http:app", host=args.host, port=args.port)
    return 0


def cmd_mcp(_: argparse.Namespace) -> int:
    from openfantasy.mcp.server import mcp

    mcp.run()
    return 0


# -- parser -----------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="openfantasy", description=__doc__)
    parser.add_argument(
        "--version", action="version", version=f"openfantasy {__version__}"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def provider_arg(p: argparse.ArgumentParser) -> None:
        p.add_argument("--provider", default="yahoo", choices=providers.keys())

    def sport_arg(p: argparse.ArgumentParser) -> None:
        p.add_argument("--sport", default="nfl", help="nfl, nba, mlb, nhl")

    doctor = sub.add_parser("doctor", help="show configuration and sync status")
    doctor.set_defaults(func=cmd_doctor)

    auth = sub.add_parser("auth", help="authenticate with a provider")
    auth.add_argument("provider", nargs="?", default="yahoo")
    auth.add_argument("--code", help="authorization code (for non-interactive use)")
    auth.add_argument("--team", help="your team_key (marks it as yours)")
    auth.add_argument(
        "--sync", action="store_true", help="sync the first league after login"
    )
    auth.add_argument(
        "--no-browser", action="store_true", help="do not try to open a browser"
    )
    auth.add_argument("--no-prompt", action="store_true", help="never ask questions")
    auth.add_argument(
        "--redirect",
        help="callback URI for this run (oob, or the https:// URL you registered)",
    )
    sport_arg(auth)
    auth.set_defaults(func=cmd_auth)

    logout = sub.add_parser("logout", help="delete a stored token")
    logout.add_argument("provider", nargs="?", default="yahoo")
    logout.set_defaults(func=cmd_logout)

    leagues = sub.add_parser("leagues", help="list leagues (live, or --saved)")
    provider_arg(leagues)
    sport_arg(leagues)
    leagues.add_argument("--saved", action="store_true", help="read the local database")
    leagues.add_argument("--json", action="store_true")
    leagues.set_defaults(func=cmd_leagues)

    sync = sub.add_parser("sync", help="pull a league into the local database")
    provider_arg(sync)
    sport_arg(sync)
    sync.add_argument("--league", help="league_key (auto-detected if unambiguous)")
    sync.add_argument("--team", help="your team_key (marks it as yours)")
    sync.add_argument("--week", type=int)
    sync.add_argument("--rosters", choices=("all", "mine"), default="all")
    sync.add_argument("--no-free-agents", action="store_true")
    sync.add_argument(
        "--raw", action="store_true", help="also dump unparsed payloads for debugging"
    )
    sync.set_defaults(func=cmd_sync)

    teams = sub.add_parser("teams", help="list synced teams for a league")
    teams.add_argument("--league", required=True)
    teams.set_defaults(func=cmd_teams)

    report = sub.add_parser("report", help="generate a report")
    report.add_argument("kind", choices=("health", "waivers", "weekly", "trade"))
    report.add_argument("--team")
    report.add_argument("--league")
    report.add_argument("--week", type=int)
    report.add_argument("--limit", type=int, default=10)
    report.add_argument("--give", action="append", help="player you send (trade)")
    report.add_argument("--get", action="append", help="player you receive (trade)")
    report.set_defaults(func=cmd_report)

    sql = sub.add_parser("sql", help="run a read-only query against the local db")
    sql.add_argument("query")
    sql.set_defaults(func=cmd_sql)

    serve = sub.add_parser("serve", help="run the HTTP API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.set_defaults(func=cmd_serve)

    mcp = sub.add_parser("mcp", help="run the MCP server (stdio)")
    mcp.set_defaults(func=cmd_mcp)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except config.ConfigError as exc:
        print(f"Configuration error: {exc}")
        return 2
    except yahoo_oauth.AuthRequired as exc:
        print(f"Not authenticated: {exc}")
        return 3
    except ProviderError as exc:
        print(f"Provider error: {exc}")
        return 4
    except KeyboardInterrupt:
        print("\nCancelled.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
