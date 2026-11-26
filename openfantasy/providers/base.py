"""Provider contract shared by every vendor plugin."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Protocol, Sequence, runtime_checkable


class ProviderError(RuntimeError):
    """A provider could not fulfil a request (unsupported, unauthenticated, ...)."""


@dataclass(frozen=True)
class ProviderInfo:
    key: str
    name: str
    sports: Sequence[str]
    requires_auth: bool
    status: str  # "live" | "scaffold"
    notes: str = ""


@runtime_checkable
class FantasyProvider(Protocol):
    """Every vendor plugin implements this. Plain dicts, vendor-neutral keys."""

    info: ProviderInfo

    def leagues(self, sport: Optional[str] = None) -> list[dict[str, Any]]: ...

    def league_settings(self, league_key: str) -> dict[str, Any]: ...

    def teams(self, league_key: str) -> list[dict[str, Any]]: ...

    def roster(self, team_key: str, week: Optional[int] = None) -> dict[str, Any]: ...

    def scoreboard(self, league_key: str, week: int) -> list[dict[str, Any]]: ...

    def transactions(
        self, league_key: str, week: Optional[int] = None
    ) -> list[dict[str, Any]]: ...

    def free_agents(
        self, league_key: str, position: Optional[str] = None, count: int = 25
    ) -> list[dict[str, Any]]: ...


class ScaffoldProvider:
    """A registered vendor whose adapter is not implemented yet.

    Subclasses set ``info`` as a class attribute; every method raises a clear
    :class:`ProviderError` naming the missing capability.
    """

    info: ProviderInfo

    def _unimplemented(self, method: str) -> ProviderError:
        return ProviderError(
            f"{self.info.name} adapter is a scaffold; '{method}' is not implemented yet. "
            f"See PLAN.md (vendor plugins)."
        )

    def leagues(self, sport: Optional[str] = None):
        raise self._unimplemented("leagues")

    def league_settings(self, league_key: str):
        raise self._unimplemented("league_settings")

    def teams(self, league_key: str):
        raise self._unimplemented("teams")

    def roster(self, team_key: str, week: Optional[int] = None):
        raise self._unimplemented("roster")

    def scoreboard(self, league_key: str, week: int):
        raise self._unimplemented("scoreboard")

    def transactions(self, league_key: str, week: Optional[int] = None):
        raise self._unimplemented("transactions")

    def free_agents(
        self, league_key: str, position: Optional[str] = None, count: int = 25
    ):
        raise self._unimplemented("free_agents")
