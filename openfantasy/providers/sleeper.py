"""Sleeper adapter — scaffold.

Sleeper exposes a genuinely public, unauthenticated read API
(``https://api.sleeper.app/v1``) for leagues, rosters, users, matchups and the
player dictionary, plus a ``/projections`` endpoint. This is the easiest next
provider to make live and needs no OAuth.
"""

from __future__ import annotations

from openfantasy.providers import register
from openfantasy.providers.base import ProviderInfo, ScaffoldProvider


@register
class SleeperProvider(ScaffoldProvider):
    info = ProviderInfo(
        key="sleeper",
        name="Sleeper",
        sports=("nfl", "nba", "mlb"),
        requires_auth=False,
        status="scaffold",
        notes="Public read API; no auth. Good candidate to implement next.",
    )
