"""Encrypted-at-rest-by-permissions token store (0600 files under the config dir)."""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from openfantasy import config


@dataclass
class Token:
    provider: str
    access_token: str
    refresh_token: Optional[str] = None
    token_type: str = "Bearer"
    scope: Optional[str] = None
    expires_at: Optional[float] = None
    obtained_at: float = field(default_factory=time.time)

    def expired(self, skew: float = 60.0) -> bool:
        if self.expires_at is None:
            return False
        return time.time() >= (self.expires_at - skew)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Token":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})


def path_for(provider: str) -> Path:
    return config.tokens_dir() / f"{provider}.json"


def save(token: Token) -> Path:
    path = path_for(token.provider)
    payload = json.dumps(token.to_dict(), indent=2).encode("utf-8")
    # Write 0600 from creation so the secret is never briefly world-readable.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, payload)
    finally:
        os.close(fd)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def load(provider: str) -> Optional[Token]:
    path = path_for(provider)
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return Token.from_dict(data)


def delete(provider: str) -> bool:
    path = path_for(provider)
    if path.is_file():
        path.unlink()
        return True
    return False
