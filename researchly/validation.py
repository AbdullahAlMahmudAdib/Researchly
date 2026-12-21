"""Provider/model validation shared by the setup wizard and ``researchly doctor``.

It reuses the existing adapters and their health checks; it does not implement a
second provider stack.
"""

from __future__ import annotations

import contextlib
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from llm_adapter import (
    LLMAuthenticationError,
    LLMConfigurationError,
    LLMConnectionError,
    LLMError,
    LLMModelUnavailableError,
    LLMRateLimitError,
    LLMResponseError,
    LLMTimeoutError,
    create_llm_client,
)
from research_config import ResearchConfig

from . import config_store

_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._\-]+", re.IGNORECASE),
    re.compile(r"(?i)(api[_-]?key|secret|token|password)\s*[=:]\s*\S+"),
)


class _NullLogger:
    def info(self, message: str) -> None:
        return None

    def warning(self, message: str) -> None:
        return None

    def step(self, title: str) -> None:
        return None


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    provider: str
    model: str
    step: int
    category: str
    message: str


def sanitize_message(text: Any, limit: int = 300) -> str:
    cleaned = str(text or "")
    for pattern in _SECRET_PATTERNS:
        cleaned = pattern.sub("[redacted]", cleaned)
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > limit:
        cleaned = cleaned[: limit - 3].rstrip() + "..."
    return cleaned


@contextlib.contextmanager
def patched_environ(new_env: dict[str, str]) -> Iterator[None]:
    """Temporarily replace ``os.environ`` so adapters see the exact config."""
    previous = dict(os.environ)
    os.environ.clear()
    os.environ.update({str(k): str(v) for k, v in new_env.items()})
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(previous)


def category_for_exception(exc: BaseException) -> str:
    message = str(exc or "").lower()
    if isinstance(exc, LLMConfigurationError):
        if "not installed" in message:
            return "missing_dependency"
        if "api key" in message or "authentication" in message:
            return "credentials"
        return "configuration"
    if isinstance(exc, LLMAuthenticationError):
        return "authentication"
    if isinstance(exc, LLMTimeoutError):
        return "timeout"
    if isinstance(exc, LLMConnectionError):
        return "network"
    if isinstance(exc, LLMRateLimitError):
        return "rate_limit"
    if isinstance(exc, LLMModelUnavailableError):
        return "invalid_model"
    if isinstance(exc, LLMResponseError):
        return "invalid_response"
    if isinstance(exc, LLMError):
        return "provider_error"
    if "rate limit" in message or "429" in message or "quota" in message or "usage limit" in message:
        return "rate_limit"
    if "model not found" in message or "model not installed" in message:
        return "invalid_model"
    if "http 401" in message or "http 403" in message:
        return "authentication"
    if "api key" in message or "unauthorized" in message or "authentication" in message:
        return "credentials"
    if "timed out" in message or "timeout" in message:
        return "timeout"
    if "connection" in message or "refused" in message or "unreachable" in message:
        return "network"
    return "unknown"


def category_for_detail(detail: str) -> str:
    text = str(detail or "").lower()
    if "model not installed" in text or "model not found" in text:
        return "invalid_model"
    if "sdk not installed" in text or "not installed" in text:
        return "missing_dependency"
    if "authentication" in text:
        return "authentication"
    if "api key not configured" in text or "credential" in text:
        return "credentials"
    if "rate limit" in text:
        return "rate_limit"
    if "timed out" in text or "timeout" in text:
        return "timeout"
    if "connection" in text or "unreachable" in text or "probe failed" in text:
        return "network"
    return "unknown"


def _result(
    ok: bool,
    provider: str,
    model: str,
    step: int,
    category: str,
    message: str,
) -> ValidationResult:
    return ValidationResult(
        ok=ok,
        provider=provider,
        model=model,
        step=step,
        category=category,
        message=sanitize_message(message),
    )


def validate_configuration(
    cfg: dict[str, Any],
    *,
    probe: bool = True,
    secret: str | None = None,
) -> ValidationResult:
    provider = str(cfg.get("provider") or "9router").strip().lower()
    model = str(cfg.get("model") or "")
    env = config_store.env_for_config(cfg)
    if secret:
        secret_name = config_store.credential_env_name(cfg)
        if secret_name:
            env[secret_name] = str(secret)
    with patched_environ(env):
        try:
            config = ResearchConfig.from_env()
            client = create_llm_client(config, logger=_NullLogger())
        except Exception as exc:  # noqa: BLE001 - converted to a sanitized result
            return _result(
                False,
                provider,
                model,
                1,
                category_for_exception(exc),
                str(exc) or "provider configuration failed",
            )
        try:
            health = client.health_check(probe=False)
        except Exception as exc:  # noqa: BLE001
            return _result(
                False, provider, model, 1, category_for_exception(exc), str(exc)
            )
        if not health.ok:
            return _result(
                False,
                provider,
                model,
                1,
                category_for_detail(health.detail),
                health.detail or "provider is not configured",
            )
        if not probe:
            return _result(True, provider, model, 0, "ok", "configured")
        try:
            probe_health = client.health_check(probe=True)
        except Exception as exc:  # noqa: BLE001
            return _result(
                False, provider, model, 2, category_for_exception(exc), str(exc)
            )
        if not probe_health.ok:
            # The 9Router adapter's probe asks for a single token. Reasoning
            # models can spend that token on reasoning and return empty text,
            # which the adapter reports as a generic "probe failed". Confirm
            # with a realistic short chat before declaring a network failure.
            if provider == "9router" and str(probe_health.detail or "").strip().lower() == "probe failed":
                try:
                    probe_text = client.chat(
                        [{"role": "user", "content": "Reply with the single word: pong"}],
                        max_tokens=8,
                        temperature=0.0,
                        retries=1,
                    )
                except Exception as exc:  # noqa: BLE001
                    return _result(
                        False, provider, model, 2, category_for_exception(exc), str(exc)
                    )
                if not str(probe_text or "").strip():
                    return _result(
                        False,
                        provider,
                        model,
                        2,
                        "invalid_response",
                        "provider returned an empty response",
                    )
            else:
                return _result(
                    False,
                    provider,
                    model,
                    2,
                    category_for_detail(probe_health.detail),
                    probe_health.detail or "provider connectivity check failed",
                )
        try:
            text = client.chat(
                [{"role": "user", "content": "Reply with the single word: pong"}],
                max_tokens=8,
                temperature=0.0,
                retries=1,
            )
        except Exception as exc:  # noqa: BLE001
            return _result(
                False, provider, model, 3, category_for_exception(exc), str(exc)
            )
        if not str(text or "").strip():
            return _result(
                False,
                provider,
                model,
                3,
                "invalid_response",
                "provider returned an empty response",
            )
        return _result(True, provider, model, 0, "ok", "connection successful")
