"""Projection seam.

Reports must never invent numbers. A projector either returns a number with a
known source, or ``None`` so the caller can say "no projection available".

Two implementations exist:

* :class:`RecordedPointsBaseline` — last recorded actual points from the local
  DB. Cheap, honest, and labelled as a baseline, not a forecast.
* :class:`OpenProbProjector` — the intended integration point for OpenProb
  forecast contracts. Note: there is **no ``openmodel`` package** in this
  estate; the forecast contract is ``openprob`` (public) with private
  implementations such as ``openprob-rc`` (which already ships an NHL
  independent-Poisson baseline). Wiring it here is future work.
"""

from __future__ import annotations

import sqlite3
from typing import Optional, Protocol, runtime_checkable


@runtime_checkable
class Projector(Protocol):
    name: str

    def project(
        self, conn: sqlite3.Connection, player_key: str, week: int
    ) -> Optional[float]: ...


class RecordedPointsBaseline:
    """Most recent recorded points for a player. A baseline, not a forecast."""

    name = "recorded-points-baseline"

    def project(
        self, conn: sqlite3.Connection, player_key: str, week: int
    ) -> Optional[float]:
        row = conn.execute(
            """
            SELECT points FROM roster_entries
            WHERE player_key=? AND points IS NOT NULL AND week<=?
            ORDER BY week DESC LIMIT 1
            """,
            (player_key, week),
        ).fetchone()
        return float(row["points"]) if row and row["points"] is not None else None


class OpenProbProjector:
    """Adapter for OpenProb-format forecasts (not wired yet)."""

    name = "openprob"

    def project(
        self, conn: sqlite3.Connection, player_key: str, week: int
    ) -> Optional[float]:
        raise NotImplementedError(
            "OpenProb projections are not wired yet. Emit an openprob Forecast for the "
            "player's stat line (or fantasy points) and map its expectation here. "
            "See PLAN.md section 'Projections & simulation'."
        )


def default_projector() -> Projector:
    return RecordedPointsBaseline()
