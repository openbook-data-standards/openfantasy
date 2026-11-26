"""ESPN Fantasy adapter — scaffold.

ESPN has no official public API. Access is via its undocumented
``lm-api-reads.fantasy.espn.com`` endpoints, authenticated with the SWID and
``espn_s2`` cookies from a logged-in browser session.

Planned shape mirrors the Yahoo adapter: settings, teams, roster, scoreboard,
transactions, free agents. Not implemented yet.
"""

from __future__ import annotations

from openfantasy.providers import register
from openfantasy.providers.base import ProviderInfo, ScaffoldProvider


@register
class ESPNProvider(ScaffoldProvider):
    info = ProviderInfo(
        key="espn",
        name="ESPN Fantasy",
        sports=("nfl", "nba", "mlb", "nhl"),
        requires_auth=True,
        status="scaffold",
        notes="Unofficial API; needs SWID + espn_s2 cookies.",
    )
