"""Yahoo Fantasy Sports OAuth 2.0 (authorization-code flow).

Yahoo's Fantasy API uses OAuth 2.0 with a confidential client: a browser step
returns a short-lived ``code``, which the client exchanges (HTTP Basic auth) for
an access token (~1 hour) and a refresh token (~1 year, sliding renewal).

The redirect step is deliberately flexible:

* ``YAHOO_REDIRECT_URI=oob`` — Yahoo shows the code on screen; paste it back.
* any registered HTTPS callback — after login the browser lands on
  ``...?code=...``; paste either the whole URL or just the code.

:func:`extract_code` accepts a bare code, a full callback URL, or a URL pasted
with surrounding whitespace/quotes.
"""

from __future__ import annotations

import base64
import secrets
import time
import urllib.parse
from typing import Optional

from openfantasy import config, http
from openfantasy.oauth import store
from openfantasy.oauth.store import Token

AUTHORIZE_URL = "https://api.login.yahoo.com/oauth2/request_auth"
TOKEN_URL = "https://api.login.yahoo.com/oauth2/get_token"
DEFAULT_SCOPE = "fspt-r"
PROVIDER = "yahoo"


class AuthRequired(RuntimeError):
    """No usable Yahoo token; run ``openfantasy auth yahoo``."""


def client_credentials() -> tuple[str, str]:
    client_id = config.require(
        "YAHOO_CLIENT_ID",
        "Create an app at https://developer.yahoo.com/apps/ and put the Client ID "
        "and Secret in .env (see .env.example).",
    )
    client_secret = config.require("YAHOO_CLIENT_SECRET")
    return client_id, client_secret


def redirect_uri() -> str:
    return config.setting("YAHOO_REDIRECT_URI", "oob") or "oob"


def scope() -> str:
    return config.setting("YAHOO_SCOPE", DEFAULT_SCOPE) or DEFAULT_SCOPE


def build_authorization_url(
    client_id: Optional[str] = None,
    redirect: Optional[str] = None,
    requested_scope: Optional[str] = None,
    state: Optional[str] = None,
) -> tuple[str, str]:
    """Return ``(url, state)`` for the browser step."""
    client_id = client_id or config.require("YAHOO_CLIENT_ID")
    state = state or secrets.token_urlsafe(16)
    params = {
        "client_id": client_id,
        "redirect_uri": redirect or redirect_uri(),
        "response_type": "code",
        "scope": requested_scope or scope(),
        "state": state,
        "language": "en-us",
    }
    return f"{AUTHORIZE_URL}?{urllib.parse.urlencode(params)}", state


def extract_code(pasted: str) -> str:
    """Pull the authorization code out of a URL, query string or bare code."""
    candidate = (pasted or "").strip().strip('"').strip("'")
    if not candidate:
        raise ValueError("Empty authorization code.")
    if "code=" in candidate:
        query = candidate.split("?", 1)[1] if "?" in candidate else candidate
        values = urllib.parse.parse_qs(query)
        codes = values.get("code")
        if codes:
            return codes[0]
    if "?" in candidate:
        values = urllib.parse.parse_qs(candidate.split("?", 1)[1])
        codes = values.get("code")
        if codes:
            return codes[0]
    if candidate.lower().startswith("error="):
        raise ValueError(f"Yahoo returned an error: {candidate}")
    return candidate


def _basic_auth(client_id: str, client_secret: str) -> str:
    raw = f"{client_id}:{client_secret}".encode("utf-8")
    return "Basic " + base64.b64encode(raw).decode("ascii")


def _token_from_response(payload: dict) -> Token:
    expires_in = payload.get("expires_in")
    expires_at = time.time() + float(expires_in) if expires_in else None
    return Token(
        provider=PROVIDER,
        access_token=payload["access_token"],
        refresh_token=payload.get("refresh_token"),
        token_type=payload.get("token_type", "Bearer"),
        scope=payload.get("scope"),
        expires_at=expires_at,
    )


def exchange_code(code: str) -> Token:
    client_id, client_secret = client_credentials()
    payload = http.post_form(
        TOKEN_URL,
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri(),
        },
        headers={"Authorization": _basic_auth(client_id, client_secret)},
    )
    token = _token_from_response(payload)
    store.save(token)
    return token


def refresh(token: Optional[Token] = None) -> Token:
    token = token or store.load(PROVIDER)
    if token is None or not token.refresh_token:
        raise AuthRequired("No refresh token stored; run: openfantasy auth yahoo")
    client_id, client_secret = client_credentials()
    payload = http.post_form(
        TOKEN_URL,
        {
            "grant_type": "refresh_token",
            "refresh_token": token.refresh_token,
            "redirect_uri": redirect_uri(),
        },
        headers={"Authorization": _basic_auth(client_id, client_secret)},
    )
    refreshed = _token_from_response(payload)
    # Yahoo may or may not rotate the refresh token; keep the old one if absent.
    if not refreshed.refresh_token:
        refreshed.refresh_token = token.refresh_token
    store.save(refreshed)
    return refreshed


def get_valid_token() -> Token:
    token = store.load(PROVIDER)
    if token is None:
        raise AuthRequired("Not authenticated with Yahoo; run: openfantasy auth yahoo")
    if token.expired():
        token = refresh(token)
    return token


def access_token() -> str:
    return get_valid_token().access_token
