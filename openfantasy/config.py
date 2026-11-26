"""Configuration: environment, filesystem locations, credentials."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = PACKAGE_DIR.parent


class ConfigError(RuntimeError):
    """Raised when a required setting is missing."""


def env_path() -> Path:
    """Location of the ``.env`` file (``OPENFANTASY_ENV`` overrides it)."""
    override = os.environ.get("OPENFANTASY_ENV")
    if override:
        return Path(override).expanduser()
    return PROJECT_DIR / ".env"


def load_env(path: Optional[Path] = None) -> None:
    """Load ``.env`` into ``os.environ`` without overwriting existing values.

    Deliberately dependency-free; supports ``KEY=VALUE``, ``export KEY=VALUE``,
    comments and single/double quoted values.
    """
    env_path_ = Path(path) if path else env_path()
    if not env_path_.is_file():
        return
    for raw in env_path_.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :]
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def home_dir() -> Path:
    """Writable state directory (tokens, database)."""
    override = os.environ.get("OPENFANTASY_HOME")
    if override:
        path = Path(override).expanduser()
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        path = Path(base) / "openfantasy"
    path.mkdir(parents=True, exist_ok=True)
    return path


def data_dir() -> Path:
    path = home_dir() / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path


def tokens_dir() -> Path:
    path = home_dir() / "tokens"
    path.mkdir(parents=True, exist_ok=True)
    try:
        path.chmod(0o700)
    except OSError:
        pass
    return path


def db_path() -> Path:
    override = os.environ.get("OPENFANTASY_DB")
    return Path(override).expanduser() if override else data_dir() / "openfantasy.db"


def debug_dir() -> Path:
    """Where ``sync --raw`` writes captured provider payloads."""
    path = home_dir() / "debug"
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_env(updates: dict[str, str], path: Optional[Path] = None) -> Path:
    """Merge ``updates`` into ``.env``, preserving unrelated lines.

    Existing keys are replaced in place, new keys are appended, and the file is
    written ``0600`` because it holds OAuth client secrets.
    """
    target = Path(path) if path else env_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    existing = (
        target.read_text(encoding="utf-8").splitlines() if target.is_file() else []
    )
    pending = {k: str(v).strip() for k, v in updates.items()}
    out: list[str] = []
    for raw in existing:
        body = raw.strip()
        if body.startswith("export "):
            body = body[len("export ") :]
        key = (
            body.split("=", 1)[0].strip()
            if "=" in body and not body.startswith("#")
            else None
        )
        if key in pending:
            out.append(f"{key}={pending.pop(key)}")
        else:
            out.append(raw)
    out.extend(f"{key}={value}" for key, value in pending.items())
    text = "\n".join(out).rstrip("\n") + "\n"
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, text.encode("utf-8"))
    finally:
        os.close(fd)
    try:
        target.chmod(0o600)
    except OSError:
        pass
    return target


def setting(key: str, default: Optional[str] = None) -> Optional[str]:
    load_env()
    return os.environ.get(key, default)


def require(key: str, hint: str = "") -> str:
    value = setting(key)
    if not value:
        suffix = f"\n{hint}" if hint else ""
        raise ConfigError(f"Missing required setting {key}.{suffix}")
    return value
