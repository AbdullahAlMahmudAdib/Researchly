"""Persistent Researchly configuration and credential handling.

Non-secret settings live in ``config.json``. API keys are never written to that
file. Credentials can come from:

1. Environment variables (recommended; the config stores only the variable name).
2. The OS keyring (via the optional ``keyring`` package).
3. A local ``credentials.json`` file with ``0600`` permissions, only after the
   user explicitly consents (handled by the setup wizard).
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import paths
from .providers import PROVIDERS, default_key_env

CONFIG_VERSION = 1
KEYRING_SERVICE = "researchly"
ALLOWED_CONFIG_KEYS = (
    "provider",
    "model",
    "base_url",
    "api_key_env",
    "ollama_base_url",
    "depth",
    "max_iterations",
)
_SECRET_HINTS = ("key", "secret", "token", "password", "credential")
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_VALID_DEPTHS = ("quick", "standard", "deep")


class ConfigError(RuntimeError):
    """Raised for invalid or unreadable Researchly configuration."""


@dataclass(frozen=True)
class SecretStoreResult:
    ok: bool
    backend: str
    message: str


def default_config() -> dict[str, Any]:
    return {
        "version": CONFIG_VERSION,
        "provider": "9router",
        "model": PROVIDERS["9router"].default_model,
        "base_url": None,
        "api_key_env": None,
        "ollama_base_url": None,
        "depth": "standard",
        "max_iterations": None,
        "validated": False,
        "validated_at": None,
        "created_at": None,
    }


def config_exists(path: str | Path | None = None) -> bool:
    target = Path(path) if path is not None else paths.config_file()
    return target.exists()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _normalise(cfg: dict[str, Any]) -> dict[str, Any]:
    merged = default_config()
    for key, value in cfg.items():
        if key in merged or key == "version":
            merged[key] = value
    provider = str(merged.get("provider") or "9router").strip().lower()
    if provider not in PROVIDERS:
        raise ConfigError(f"unknown provider in config: {provider}")
    merged["provider"] = provider
    spec = PROVIDERS[provider]
    if not str(merged.get("model") or "").strip():
        merged["model"] = spec.default_model or ""
    merged["validated"] = bool(merged.get("validated"))
    return merged


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    target = Path(path) if path is not None else paths.config_file()
    if not target.exists():
        return default_config()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except Exception as exc:  # surface a clean config error
        raise ConfigError(f"cannot read config file {target}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("config file must contain a JSON object")
    return _normalise(raw)


def save_config(cfg: dict[str, Any], path: str | Path | None = None) -> Path:
    target = Path(path) if path is not None else paths.config_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    normalised = _normalise(dict(cfg))
    payload = json.dumps(normalised, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(payload, encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, target)
    return target


def set_value(cfg: dict[str, Any], key: str, value: Any) -> dict[str, Any]:
    key = str(key or "").strip().lower()
    if key not in ALLOWED_CONFIG_KEYS:
        kind = "secret-like " if any(hint in key for hint in _SECRET_HINTS) else ""
        raise ConfigError(f"unsupported {kind}configuration key: {key}")
    updated = _normalise(dict(cfg))
    old_provider = updated["provider"]
    if key == "provider":
        provider = str(value or "").strip().lower()
        if provider not in PROVIDERS:
            raise ConfigError(
                "provider must be one of " + ", ".join(PROVIDERS)
            )
        updated["provider"] = provider
        new_spec = PROVIDERS[provider]
        if provider != old_provider:
            # A model from a different provider is almost never valid. Use the
            # new provider's default when it has one; otherwise require the user
            # to set an explicit model.
            updated["model"] = new_spec.default_model or ""
    elif key == "model":
        model = str(value or "").strip()
        if not model:
            raise ConfigError("model must not be empty")
        updated["model"] = model
    elif key in {"base_url", "ollama_base_url"}:
        text = str(value or "").strip()
        updated[key] = text or None
    elif key == "api_key_env":
        name = str(value or "").strip()
        if name and not _ENV_NAME_RE.match(name):
            raise ConfigError("api_key_env must be a valid environment variable name")
        updated[key] = name or None
    elif key == "depth":
        depth = str(value or "").strip().lower()
        if depth not in _VALID_DEPTHS:
            raise ConfigError("depth must be one of quick, standard, deep")
        updated[key] = depth
    elif key == "max_iterations":
        if value in (None, "", "none", "None"):
            updated[key] = None
        else:
            try:
                number = int(value)
            except (TypeError, ValueError) as exc:
                raise ConfigError("max_iterations must be an integer 1-5") from exc
            if not 1 <= number <= 5:
                raise ConfigError("max_iterations must be between 1 and 5")
            updated[key] = number
    updated["validated"] = False
    updated["validated_at"] = None
    return updated


def unset_value(cfg: dict[str, Any], key: str) -> dict[str, Any]:
    key = str(key or "").strip().lower()
    if key in {"provider", "model"}:
        raise ConfigError(f"cannot unset required key: {key}")
    if key not in ALLOWED_CONFIG_KEYS:
        raise ConfigError(f"unsupported configuration key: {key}")
    updated = _normalise(dict(cfg))
    updated[key] = None
    updated["validated"] = False
    updated["validated_at"] = None
    return updated


def mark_validated(cfg: dict[str, Any]) -> dict[str, Any]:
    updated = _normalise(dict(cfg))
    updated["validated"] = True
    updated["validated_at"] = _now()
    if not updated.get("created_at"):
        updated["created_at"] = updated["validated_at"]
    return updated


def apply_to_env(cfg: dict[str, Any], environ: dict[str, str] | None = None) -> dict[str, str]:
    """Populate engine environment variables from config using ``setdefault``."""
    env = os.environ if environ is None else environ
    provider = str(cfg.get("provider") or "9router").strip().lower()
    env.setdefault("RESEARCH_LLM_PROVIDER", provider)
    if cfg.get("model"):
        env.setdefault("RESEARCH_MODEL", str(cfg["model"]))
    if cfg.get("base_url"):
        env.setdefault("RESEARCH_LLM_BASE_URL", str(cfg["base_url"]))
    if provider == "ollama" and cfg.get("ollama_base_url"):
        env.setdefault("OLLAMA_BASE_URL", str(cfg["ollama_base_url"]))
    if cfg.get("api_key_env"):
        env.setdefault("RESEARCH_LLM_API_KEY_ENV", str(cfg["api_key_env"]))
    paths.apply_runtime_defaults(env)
    return env


def env_for_config(cfg: dict[str, Any], base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Build a complete environment for a specific config (used for validation).

    Unlike :func:`apply_to_env`, values from ``cfg`` override stale values from
    the base environment so validating a new provider choice is accurate.
    """
    env = dict(os.environ if base_env is None else base_env)
    provider = str(cfg.get("provider") or "9router").strip().lower()
    env["RESEARCH_LLM_PROVIDER"] = provider
    model = str(cfg.get("model") or "").strip()
    if model:
        env["RESEARCH_MODEL"] = model
    else:
        env.pop("RESEARCH_MODEL", None)
    base_url = str(cfg.get("base_url") or "").strip()
    if base_url:
        env["RESEARCH_LLM_BASE_URL"] = base_url
    else:
        env.pop("RESEARCH_LLM_BASE_URL", None)
    ollama_url = str(cfg.get("ollama_base_url") or "").strip()
    if ollama_url:
        env["OLLAMA_BASE_URL"] = ollama_url
    else:
        env.pop("OLLAMA_BASE_URL", None)
    api_key_env = str(cfg.get("api_key_env") or "").strip()
    if api_key_env:
        env["RESEARCH_LLM_API_KEY_ENV"] = api_key_env
    else:
        env.pop("RESEARCH_LLM_API_KEY_ENV", None)
    for key, value in paths.runtime_env_defaults().items():
        env.setdefault(key, value)
    secret_name = credential_env_name(cfg)
    if secret_name and not env.get(secret_name):
        secret = load_secret(provider)
        if secret:
            env[secret_name] = secret
    return env


def credential_env_name(cfg: dict[str, Any]) -> str | None:
    explicit = str(cfg.get("api_key_env") or "").strip()
    if explicit:
        return explicit
    return default_key_env(str(cfg.get("provider") or ""))


def _keyring_module() -> Any | None:
    if str(os.environ.get("RESEARCHLY_DISABLE_KEYRING", "")).strip().lower() in {"1", "true", "yes"}:
        return None
    try:
        import keyring  # type: ignore[import-not-found]

        return keyring
    except Exception:  # noqa: BLE001 - optional dependency / backend failures
        return None


def keyring_available() -> bool:
    module = _keyring_module()
    if module is None:
        return False
    try:
        backend = module.get_keyring()
    except Exception:  # noqa: BLE001
        return False
    name = type(backend).__name__.lower()
    return "fail" not in name and "null" not in name


def _credentials_path(path: str | Path | None = None) -> Path:
    return Path(path) if path is not None else paths.credentials_file()


def _read_credentials(path: str | Path | None = None) -> dict[str, str]:
    target = _credentials_path(path)
    if not target.exists():
        return {}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - corrupt credential file is treated as empty
        return {}
    if not isinstance(data, dict):
        return {}
    providers = data.get("providers")
    if not isinstance(providers, dict):
        return {}
    return {str(k): str(v) for k, v in providers.items() if str(v)}


def _write_credentials(providers: dict[str, str], path: str | Path | None = None) -> None:
    target = _credentials_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"version": 1, "providers": providers}, indent=2, sort_keys=True) + "\n"
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(payload, encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, target)
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass


def store_secret(
    provider: str,
    secret: str,
    *,
    allow_file: bool = False,
    path: str | Path | None = None,
) -> SecretStoreResult:
    provider = str(provider or "").strip().lower()
    secret = str(secret or "")
    if not provider or not secret:
        raise ConfigError("provider and non-empty secret are required")
    module = _keyring_module()
    if module is not None:
        try:
            module.set_password(KEYRING_SERVICE, provider, secret)
            return SecretStoreResult(
                ok=True, backend="keyring", message="stored in the operating-system keyring"
            )
        except Exception:  # noqa: BLE001, S110 - fall through to optional file storage
            pass
    if not allow_file:
        return SecretStoreResult(
            ok=False,
            backend="none",
            message="secure keyring storage is unavailable; set an environment variable instead",
        )
    providers = _read_credentials(path)
    providers[provider] = secret
    _write_credentials(providers, path)
    return SecretStoreResult(
        ok=True,
        backend="file",
        message="stored in a local credentials file with owner-only permissions (0600)",
    )


def load_secret(provider: str, path: str | Path | None = None) -> str | None:
    provider = str(provider or "").strip().lower()
    module = _keyring_module()
    if module is not None:
        try:
            value = module.get_password(KEYRING_SERVICE, provider)
            if value:
                return str(value)
        except Exception:  # noqa: BLE001, S110 - fall through to file storage
            pass
    return _read_credentials(path).get(provider)


def delete_secret(provider: str, path: str | Path | None = None) -> bool:
    provider = str(provider or "").strip().lower()
    removed = False
    module = _keyring_module()
    if module is not None:
        try:
            if module.get_password(KEYRING_SERVICE, provider):
                module.delete_password(KEYRING_SERVICE, provider)
                removed = True
        except Exception:  # noqa: BLE001, S110 - keyring deletion is best-effort
            pass
    providers = _read_credentials(path)
    if provider in providers:
        providers.pop(provider)
        _write_credentials(providers, path)
        removed = True
    return removed


def inject_secret(cfg: dict[str, Any], environ: dict[str, str] | None = None) -> bool:
    env = os.environ if environ is None else environ
    provider = str(cfg.get("provider") or "").strip().lower()
    name = credential_env_name(cfg)
    if not name or env.get(name):
        return False
    secret = load_secret(provider)
    if not secret:
        return False
    env[name] = secret
    return True


def sanitized_config(cfg: dict[str, Any], path: str | Path | None = None) -> dict[str, Any]:
    provider = str(cfg.get("provider") or "9router").strip().lower()
    spec = PROVIDERS.get(provider)
    data = {
        "provider": provider,
        "provider_label": spec.label if spec else provider,
        "model": cfg.get("model"),
        "base_url": cfg.get("base_url"),
        "api_key_env": cfg.get("api_key_env"),
        "ollama_base_url": cfg.get("ollama_base_url"),
        "depth": cfg.get("depth"),
        "max_iterations": cfg.get("max_iterations"),
        "validated": bool(cfg.get("validated")),
        "validated_at": cfg.get("validated_at"),
        "credential_stored": bool(load_secret(provider)),
        "credential_env_configured": bool(
            os.environ.get(str(cfg.get("api_key_env") or ""))
            if cfg.get("api_key_env")
            else (os.environ.get(spec.key_env) if spec and spec.key_env else False)
        ),
        "config_path": str(Path(path) if path is not None else paths.config_file()),
        "data_dir": str(paths.data_dir()),
        "database": str(paths.database_path()),
        "reports_dir": str(paths.reports_dir()),
        "cache_dir": str(paths.cache_dir()),
        "memory_db": str(paths.memory_db_path()),
    }
    return data
