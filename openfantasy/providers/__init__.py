"""Provider registry.

Vendor modules register themselves with :func:`register`. Import is lazy so a
broken optional adapter never prevents the core from starting.
"""

from __future__ import annotations

from typing import Optional

from openfantasy.providers.base import FantasyProvider, ProviderInfo

_REGISTRY: dict[str, type] = {}
_LOADED = False


def register(cls: type) -> type:
    info = getattr(cls, "info", None)
    if not isinstance(info, ProviderInfo):
        raise TypeError(f"{cls.__name__} must define a ProviderInfo 'info'")
    _REGISTRY[info.key] = cls
    return cls


def _ensure_loaded() -> None:
    global _LOADED
    if _LOADED:
        return
    from openfantasy.providers import espn, sleeper, yahoo  # noqa: F401

    _LOADED = True


def keys() -> list[str]:
    _ensure_loaded()
    return sorted(_REGISTRY)


def available() -> list[ProviderInfo]:
    _ensure_loaded()
    return [_REGISTRY[key].info for key in keys()]


def get(key: str) -> FantasyProvider:
    _ensure_loaded()
    try:
        cls = _REGISTRY[key]
    except KeyError as exc:
        raise KeyError(
            f"Unknown provider '{key}'. Known: {', '.join(keys()) or 'none'}"
        ) from exc
    return cls()


def info(key: str) -> Optional[ProviderInfo]:
    _ensure_loaded()
    cls = _REGISTRY.get(key)
    return cls.info if cls else None
