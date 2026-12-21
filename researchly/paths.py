"""Platform-appropriate configuration and data directories for Researchly.

Overrides (checked first, in order):
- ``RESEARCHLY_CONFIG_DIR`` / ``RESEARCHLY_DATA_DIR``: exact directories.
- ``RESEARCHLY_HOME``: a single root; config goes to ``<root>/config`` and data
  to ``<root>/data``.

Existing engine environment variables still win over these defaults:
``RESEARCH_RUN_DB``, ``RESEARCH_REPORTS_DIR``, ``RESEARCH_CACHE_DIR`` and
``RESEARCH_MEMORY_DB``.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_DIR_NAME = "Researchly"


def _nonempty(value: str | None) -> str | None:
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _home() -> Path:
    return Path.home()


def _researchly_home() -> Path | None:
    raw = _nonempty(os.environ.get("RESEARCHLY_HOME"))
    return Path(raw).expanduser() if raw else None


def config_dir() -> Path:
    raw = _nonempty(os.environ.get("RESEARCHLY_CONFIG_DIR"))
    if raw:
        return Path(raw).expanduser()
    home = _researchly_home()
    if home is not None:
        return home / "config"
    if sys.platform == "win32":
        base = _nonempty(os.environ.get("APPDATA")) or str(_home() / "AppData" / "Roaming")
        return Path(base) / APP_DIR_NAME
    if sys.platform == "darwin":
        return _home() / "Library" / "Application Support" / APP_DIR_NAME / "config"
    base = _nonempty(os.environ.get("XDG_CONFIG_HOME")) or str(_home() / ".config")
    return Path(base) / "researchly"


def data_dir() -> Path:
    raw = _nonempty(os.environ.get("RESEARCHLY_DATA_DIR"))
    if raw:
        return Path(raw).expanduser()
    home = _researchly_home()
    if home is not None:
        return home / "data"
    if sys.platform == "win32":
        base = (
            _nonempty(os.environ.get("LOCALAPPDATA"))
            or _nonempty(os.environ.get("APPDATA"))
            or str(_home() / "AppData" / "Local")
        )
        return Path(base) / APP_DIR_NAME
    if sys.platform == "darwin":
        return _home() / "Library" / "Application Support" / APP_DIR_NAME / "data"
    base = _nonempty(os.environ.get("XDG_DATA_HOME")) or str(_home() / ".local" / "share")
    return Path(base) / "researchly"


def config_file() -> Path:
    return config_dir() / "config.json"


def credentials_file() -> Path:
    return config_dir() / "credentials.json"


def database_path() -> Path:
    return data_dir() / "research_runs.sqlite"


def memory_db_path() -> Path:
    return data_dir() / "research_memory.sqlite"


def reports_dir() -> Path:
    return data_dir() / "reports"


def cache_dir() -> Path:
    return data_dir() / "cache"


def ensure_app_dirs() -> None:
    """Create the Researchly config and data directories if missing."""
    config_dir().mkdir(parents=True, exist_ok=True)
    data_dir().mkdir(parents=True, exist_ok=True)


def runtime_env_defaults() -> dict[str, str]:
    """Engine environment defaults pointing at the Researchly data directory."""
    return {
        "RESEARCH_RUN_DB": str(database_path()),
        "RESEARCH_REPORTS_DIR": str(reports_dir()),
        "RESEARCH_CACHE_DIR": str(cache_dir()),
        "RESEARCH_MEMORY_DB": str(memory_db_path()),
    }


def apply_runtime_defaults(environ: dict[str, str] | None = None) -> dict[str, str]:
    """Apply :func:`runtime_env_defaults` with ``setdefault`` semantics."""
    env = os.environ if environ is None else environ
    for key, value in runtime_env_defaults().items():
        env.setdefault(key, value)
    return env


def is_first_run() -> bool:
    return not config_file().exists()
