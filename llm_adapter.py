"""Universal LLM adapter interface (Phase 2).

The research engine talks to a small duck-typed text-chat contract. This
module formalizes that contract without changing engine behavior.

Retry ownership policy (single owner):
- The LLM adapter owns provider transport retries inside chat().
- Effective attempts per chat() call are the caller-requested retries value,
  capped by the configured adapter maximum when that maximum is positive.
- BudgetedClient calls the inner chat() exactly once and never retries.
- Engine, bridge, and workflow callers must not wrap chat() in another retry
  loop. Existing n8n HTTP retries apply only to idempotent bridge endpoints
  at the workflow layer and are untouched by this module.

Implemented providers: 9router (existing DeepSeek route, preserved),
openai_compatible (generic OpenAI Chat Completions-compatible HTTP), ollama
(local native HTTP API; never falls back to a cloud provider), anthropic and
gemini (official SDKs, lazily imported optional dependencies). Unknown
providers fail explicitly; no silent model or provider substitution happens.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Literal, Protocol, runtime_checkable

from agent_core import DEFAULT_MODEL, MODEL, ROUTER_URL, DeepSeekClient, extract_json, parse_router_body

SUPPORTED_PROVIDER = "9router"
OPENAI_COMPATIBLE_PROVIDER = "openai_compatible"
OLLAMA_PROVIDER = "ollama"
DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434"
ANTHROPIC_PROVIDER = "anthropic"
GEMINI_PROVIDER = "gemini"
DEFAULT_TIMEOUT_SECONDS = 180
DEFAULT_MAX_RETRIES = 3

TaskName = Literal[
    "planner",
    "query_generation",
    "source_selection",
    "evidence_extraction",
    "claim_verification",
    "critique",
    "report_writer",
    "follow_up",
]

ExecutionMode = Literal["engine", "host", "hybrid"]


class LLMError(RuntimeError):
    """Base adapter error. Subclasses RuntimeError for backward compatibility."""


class LLMConfigurationError(LLMError):
    """Raised when adapter configuration is missing or unsupported."""


class LLMUnavailableError(LLMError):
    """Raised when the selected provider cannot serve a request."""


class LLMTimeoutError(LLMUnavailableError):
    """Raised when the selected provider times out."""


class LLMResponseError(LLMError):
    """Raised when a provider response cannot be used as configured."""


class LLMUnsupportedCapabilityError(LLMError):
    """Raised when an adapter does not support the requested capability."""


class LLMAuthenticationError(LLMError):
    """Raised when the provider rejects configured credentials."""


class LLMRateLimitError(LLMUnavailableError):
    """Raised when the provider rate limit is exceeded after retries."""


class LLMInvalidRequestError(LLMError):
    """Raised when the provider rejects a request as invalid."""


class LLMConnectionError(LLMUnavailableError):
    """Raised when the provider endpoint cannot be reached."""


class LLMModelUnavailableError(LLMUnavailableError):
    """Raised when the configured model is unavailable at the provider."""


@dataclass(frozen=True)
class LLMUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    estimated: bool = True


@dataclass(frozen=True)
class LLMResponse:
    text: str
    model: str
    provider: str
    usage: LLMUsage | None = None
    finish_reason: str | None = None
    latency_ms: int | None = None


@dataclass(frozen=True)
class LLMCapabilities:
    provider: str
    adapter: str
    execution_mode: ExecutionMode = "engine"
    text_generation: bool = True
    structured_json: bool = False
    native_structured_json: bool = False
    streaming: bool = False
    tool_calling: bool = False
    usage_reporting: bool = False
    context_window: int | None = None


@dataclass(frozen=True)
class ModelInfo:
    provider: str
    model: str
    adapter: str
    execution_mode: ExecutionMode = "engine"
    context_window: int | None = None


@dataclass(frozen=True)
class HealthStatus:
    ok: bool
    provider: str
    model: str
    detail: str = ""
    probed: bool = False


def _coerce_execution_mode(value: Any) -> ExecutionMode:
    mode = str(value or "engine").strip().lower()
    if mode in {"engine", "host", "hybrid"}:
        return mode  # type: ignore[return-value]
    return "engine"


def _coerce_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _normalize_task_models(value: Any) -> tuple[tuple[str, str], ...]:
    if isinstance(value, dict):
        items = list(value.items())
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        return ()
    pairs: list[tuple[str, str]] = []
    for item in items:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            key = str(item[0]).strip().lower()
            model = str(item[1]).strip()
            if key and model:
                pairs.append((key, model))
    return tuple(pairs)


@dataclass(frozen=True)
class LLMSettings:
    provider: str = SUPPORTED_PROVIDER
    model: str = MODEL
    base_url: str = ROUTER_URL
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS
    max_retries: int = DEFAULT_MAX_RETRIES
    execution_mode: ExecutionMode = "engine"
    task_models: tuple[tuple[str, str], ...] = ()
    api_key_env: str | None = None

    @classmethod
    def from_config(cls, config: Any) -> LLMSettings:
        """Build settings from None, LLMSettings, or a ResearchConfig-like object."""
        if config is None:
            return cls()
        if isinstance(config, LLMSettings):
            return config
        timeout = _coerce_int(getattr(config, "llm_timeout_seconds", DEFAULT_TIMEOUT_SECONDS), DEFAULT_TIMEOUT_SECONDS)
        if timeout <= 0:
            timeout = DEFAULT_TIMEOUT_SECONDS
        retries = _coerce_int(getattr(config, "llm_max_retries", DEFAULT_MAX_RETRIES), DEFAULT_MAX_RETRIES)
        if retries < 0:
            retries = DEFAULT_MAX_RETRIES
        provider = str(getattr(config, "provider", SUPPORTED_PROVIDER) or SUPPORTED_PROVIDER).strip().lower()
        llm_model = getattr(config, "llm_model", None)
        model = str(llm_model or getattr(config, "model", MODEL) or MODEL)
        explicit_base = str(getattr(config, "llm_base_url", None) or "").rstrip("/")
        if provider == SUPPORTED_PROVIDER:
            base_url = explicit_base or str(getattr(config, "router_url", ROUTER_URL) or ROUTER_URL).rstrip("/")
        elif provider == OLLAMA_PROVIDER:
            # Precedence: explicit llm_base_url > OLLAMA_BASE_URL > local default.
            provider_base = str(getattr(config, "ollama_base_url", None) or "").rstrip("/")
            base_url = explicit_base or provider_base or DEFAULT_OLLAMA_BASE_URL
        else:
            # Other non-9Router providers require an explicitly configured base
            # URL; never silently reuse the local 9Router router URL for them.
            base_url = explicit_base
        api_key_env = getattr(config, "llm_api_key_env", None) or getattr(config, "api_key_env", None)
        return cls(
            provider=provider,
            model=model,
            base_url=base_url,
            timeout_seconds=timeout,
            max_retries=retries,
            execution_mode=_coerce_execution_mode(getattr(config, "execution_mode", "engine")),
            task_models=_normalize_task_models(getattr(config, "task_models", ())),
            api_key_env=str(api_key_env).strip() or None if api_key_env else None,
        )


@runtime_checkable
class LLMClient(Protocol):
    """Stable internal LLM contract used by the research engine."""

    model: str

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        retries: int = 3,
    ) -> str:
        """Required backward-compatible text generation method."""
        ...

    def generate(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        retries: int = 3,
    ) -> LLMResponse:
        """Optional response-returning generation."""
        ...

    def generate_structured(
        self,
        messages: list[dict[str, str]],
        *,
        schema: dict[str, Any] | None = None,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        retries: int = 3,
    ) -> Any:
        """Optional structured generation, defaulting to chat plus JSON parsing."""
        ...

    def stream(self, messages: list[dict[str, str]], **kwargs: Any) -> Iterator[str]:
        """Optional streaming generation."""
        ...

    def tool_call(
        self,
        messages: list[dict[str, str]],
        tools: list[dict[str, Any]],
        **kwargs: Any,
    ) -> LLMResponse:
        """Optional provider tool calling."""
        ...

    def health_check(self, *, probe: bool = False) -> HealthStatus:
        """Return config health, optionally performing a real provider probe."""
        ...

    def get_capabilities(self) -> LLMCapabilities:
        """Return explicit adapter capabilities."""
        ...

    def get_model_info(self) -> ModelInfo:
        """Return non-secret model and adapter information."""
        ...


def _check_schema(data: Any, schema: dict[str, Any] | None) -> None:
    if not schema:
        return
    expected_type = schema.get("type")
    if expected_type == "object" and not isinstance(data, dict):
        raise LLMResponseError("structured response is not an object")
    if expected_type == "array" and not isinstance(data, list):
        raise LLMResponseError("structured response is not an array")
    required = schema.get("required")
    if isinstance(required, (list, tuple)) and isinstance(data, dict):
        missing = [key for key in required if key not in data]
        if missing:
            raise LLMResponseError("structured response is missing required keys")


class BaseLLMClient:
    """Default adapter behaviors shared by concrete adapters."""

    provider: str = "unknown"
    adapter: str = "base"
    execution_mode: ExecutionMode = "engine"
    model: str = ""

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        retries: int = 3,
    ) -> str:
        raise NotImplementedError("chat() must be implemented by an adapter")

    def generate(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        retries: int = 3,
    ) -> LLMResponse:
        text = self.chat(messages, max_tokens=max_tokens, temperature=temperature, retries=retries)
        return LLMResponse(text=text, model=self.model, provider=self.provider)

    def generate_structured(
        self,
        messages: list[dict[str, str]],
        *,
        schema: dict[str, Any] | None = None,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        retries: int = 3,
    ) -> Any:
        response = self.generate(messages, max_tokens=max_tokens, temperature=temperature, retries=retries)
        try:
            data = extract_json(response.text)
        except Exception as exc:
            raise LLMResponseError("model response is not valid structured JSON") from exc
        _check_schema(data, schema)
        return data

    def stream(self, messages: list[dict[str, str]], **kwargs: Any) -> Iterator[str]:
        raise LLMUnsupportedCapabilityError("streaming is not supported by this adapter")

    def tool_call(
        self,
        messages: list[dict[str, str]],
        tools: list[dict[str, Any]],
        **kwargs: Any,
    ) -> LLMResponse:
        raise LLMUnsupportedCapabilityError("tool calling is not supported by this adapter")

    def health_check(self, *, probe: bool = False) -> HealthStatus:
        if not probe:
            return HealthStatus(
                ok=bool(self.model),
                provider=self.provider,
                model=self.model,
                detail="configured (not probed)",
                probed=False,
            )
        try:
            text = self.chat(
                [{"role": "user", "content": "ping"}],
                max_tokens=1,
                temperature=0.0,
                retries=1,
            )
        except Exception:  # noqa: BLE001 - health probe reports failure without leaking details
            return HealthStatus(
                ok=False,
                provider=self.provider,
                model=self.model,
                detail="probe failed",
                probed=True,
            )
        return HealthStatus(
            ok=bool(str(text).strip()),
            provider=self.provider,
            model=self.model,
            detail="probe succeeded" if str(text).strip() else "probe returned empty text",
            probed=True,
        )

    def get_capabilities(self) -> LLMCapabilities:
        return LLMCapabilities(
            provider=self.provider,
            adapter=self.adapter,
            execution_mode=self.execution_mode,
            text_generation=True,
            structured_json=True,
            native_structured_json=False,
            streaming=False,
            tool_calling=False,
            usage_reporting=False,
            context_window=None,
        )

    def get_model_info(self) -> ModelInfo:
        return ModelInfo(
            provider=self.provider,
            model=self.model,
            adapter=self.adapter,
            execution_mode=self.execution_mode,
            context_window=None,
        )


class DeepSeekRouterAdapter(BaseLLMClient):
    """First adapter preserving the existing DeepSeekClient behavior."""

    provider = SUPPORTED_PROVIDER
    adapter = "deepseek-router"

    def __init__(
        self,
        model: str | None = None,
        logger: Any = None,
        *,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        execution_mode: ExecutionMode = "engine",
        base_url: str | None = None,
    ):
        self._inner = DeepSeekClient(
            model=model, logger=logger, timeout_seconds=timeout_seconds, base_url=base_url
        )
        self.base_url = self._inner.base_url
        self.model = self._inner.model
        self.logger = logger
        self.timeout_seconds = self._inner.timeout_seconds
        retries = _coerce_int(max_retries, DEFAULT_MAX_RETRIES)
        self.max_retries = retries if retries >= 0 else DEFAULT_MAX_RETRIES
        self.execution_mode = _coerce_execution_mode(execution_mode)

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        retries: int = 3,
    ) -> str:
        # Retry ownership: this adapter is the single transport-retry layer.
        # The configured maximum caps caller-requested attempts; callers and
        # BudgetedClient must not add another retry loop around chat().
        effective_retries = retries
        if self.max_retries > 0:
            effective_retries = min(retries, self.max_retries)
        return self._inner.chat(
            messages,
            max_tokens=max_tokens,
            temperature=temperature,
            retries=effective_retries,
        )

    def get_capabilities(self) -> LLMCapabilities:
        return LLMCapabilities(
            provider=self.provider,
            adapter=self.adapter,
            execution_mode=self.execution_mode,
            text_generation=True,
            structured_json=True,
            native_structured_json=False,
            streaming=False,
            tool_calling=False,
            usage_reporting=False,
            context_window=None,
        )



def _retry_after_seconds(exc: Exception) -> float | None:
    response = getattr(exc, "response", None)
    headers = (
        getattr(response, "headers", None)
        or getattr(exc, "headers", None)
        or getattr(exc, "hdrs", None)
    )
    if headers is None:
        return None
    try:
        value = headers.get("Retry-After")
    except Exception:  # noqa: BLE001 - header access must never break error handling
        return None
    if value is None:
        return None
    try:
        seconds = float(str(value).strip())
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


def _exception_status(exc: Exception) -> int | None:
    for attr in ("status_code", "status", "code"):
        value = getattr(exc, attr, None)
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    response = getattr(exc, "response", None)
    if response is not None:
        for attr in ("status_code", "status"):
            try:
                return int(getattr(response, attr))
            except (TypeError, ValueError, AttributeError):
                continue
    return None


def _usage_from_data(data: dict[str, Any]) -> LLMUsage | None:
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return None
    input_tokens = usage.get("prompt_tokens", usage.get("input_tokens"))
    output_tokens = usage.get("completion_tokens", usage.get("output_tokens"))
    total_tokens = usage.get("total_tokens")
    if input_tokens is None and output_tokens is None and total_tokens is None:
        return None
    return LLMUsage(
        input_tokens=_coerce_int(input_tokens, 0) if input_tokens is not None else None,
        output_tokens=_coerce_int(output_tokens, 0) if output_tokens is not None else None,
        total_tokens=_coerce_int(total_tokens, 0) if total_tokens is not None else None,
        estimated=False,
    )


class OpenAICompatibleAdapter(BaseLLMClient):
    """Generic OpenAI Chat Completions-compatible HTTP adapter (stdlib only).

    Retry ownership: this adapter is the single retry layer. The HTTP call is
    retried only for transient failures (429/5xx/connection/timeout) up to the
    configured maximum. Authentication and invalid-request failures are never
    retried. BudgetedClient and engine callers must not add another retry loop.
    """

    provider = OPENAI_COMPATIBLE_PROVIDER
    adapter = "openai-compatible-http"
    _key_env_names = ("OPENAI_COMPATIBLE_API_KEY", "OPENAI_API_KEY", "LLM_API_KEY")

    def __init__(
        self,
        model: str | None = None,
        base_url: str | None = None,
        logger: Any = None,
        *,
        api_key: str | None = None,
        api_key_env: str | None = None,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        execution_mode: ExecutionMode = "engine",
    ):
        model_value = str(model or "").strip()
        if not model_value:
            raise LLMConfigurationError(
                "model is required for provider 'openai_compatible'; "
                "set RESEARCH_LLM_MODEL or RESEARCH_MODEL"
            )
        base = str(base_url or "").strip().rstrip("/")
        if not base:
            raise LLMConfigurationError(
                "base URL is required for provider 'openai_compatible'; "
                "set RESEARCH_LLM_BASE_URL"
            )
        self.model = model_value
        self.base_url = base
        self.logger = logger
        self._api_key = str(api_key) if api_key else None
        self._api_key_env = str(api_key_env).strip() or None if api_key_env else None
        timeout = _coerce_int(timeout_seconds, DEFAULT_TIMEOUT_SECONDS)
        self.timeout_seconds = timeout if timeout > 0 else DEFAULT_TIMEOUT_SECONDS
        retries = _coerce_int(max_retries, DEFAULT_MAX_RETRIES)
        self.max_retries = retries if retries >= 0 else DEFAULT_MAX_RETRIES
        self.execution_mode = _coerce_execution_mode(execution_mode)

    def _key(self) -> str:
        if self._api_key:
            return self._api_key
        names = (self._api_key_env,) if self._api_key_env else self._key_env_names
        for name in names:
            value = os.environ.get(name, "")
            if value:
                return value
        raise LLMConfigurationError(
            "API key not configured for provider 'openai_compatible'; set "
            + " or ".join(names)
        )

    def _effective_retries(self, retries: int) -> int:
        if self.max_retries > 0:
            return max(1, min(retries, self.max_retries))
        return max(1, retries)

    @staticmethod
    def _delay_for(attempt: int, retry_after: float | None) -> float:
        delay = float(min(20, 2 ** (attempt - 1) * 2))
        if retry_after is not None:
            delay = min(60.0, max(delay, retry_after))
        return delay

    def _request_data(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        retries: int = 3,
    ) -> dict[str, Any]:
        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        key = self._key()
        attempts = self._effective_retries(retries)
        last_error: LLMError | None = None
        for attempt in range(1, attempts + 1):
            request = urllib.request.Request(
                self.base_url + "/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "Authorization": "Bearer " + key,
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                    raw = response.read().decode("utf-8", "replace")
                try:
                    return parse_router_body(raw)
                except Exception as exc:
                    raise LLMResponseError("provider returned an unusable response body") from exc
            except LLMError:
                raise
            except urllib.error.HTTPError as exc:
                status = int(getattr(exc, "code", 0) or 0)
                if status in (401, 403):
                    raise LLMAuthenticationError(
                        "provider authentication failed (HTTP " + str(status) + ")"
                    ) from exc
                if status == 404:
                    raise LLMModelUnavailableError(
                        "provider model not found (HTTP 404); check the configured model"
                    ) from exc
                if status == 429:
                    last_error = LLMRateLimitError("provider rate limit exceeded (HTTP 429)")
                    retry_after = _retry_after_seconds(exc)
                elif status in (500, 502, 503, 504):
                    last_error = LLMUnavailableError("provider unavailable (HTTP " + str(status) + ")")
                    retry_after = _retry_after_seconds(exc)
                else:
                    raise LLMInvalidRequestError(
                        "provider rejected the request (HTTP " + str(status) + ")"
                    ) from exc
            except (TimeoutError, urllib.error.URLError) as exc:
                reason = getattr(exc, "reason", exc)
                reason_text = str(reason).lower()
                if isinstance(reason, TimeoutError) or "timed out" in reason_text or "timeout" in reason_text:
                    last_error = LLMTimeoutError("provider request timed out")
                else:
                    last_error = LLMConnectionError("provider connection failed")
                retry_after = None
            if attempt < attempts:
                time.sleep(self._delay_for(attempt, retry_after))
        if last_error is not None:
            raise last_error
        raise LLMUnavailableError("provider request failed")

    @staticmethod
    def _text_from_data(data: dict[str, Any]) -> str:
        choices = data.get("choices") or []
        if not choices:
            raise LLMResponseError("provider response contained no choices")
        message = choices[0].get("message") or {}
        content = str(message.get("content") or "").strip()
        if not content:
            raise LLMResponseError("provider returned an empty response")
        return content

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        retries: int = 3,
    ) -> str:
        data = self._request_data(
            messages, max_tokens=max_tokens, temperature=temperature, retries=retries
        )
        return self._text_from_data(data)

    def generate(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        retries: int = 3,
    ) -> LLMResponse:
        data = self._request_data(
            messages, max_tokens=max_tokens, temperature=temperature, retries=retries
        )
        return LLMResponse(
            text=self._text_from_data(data),
            model=self.model,
            provider=self.provider,
            usage=_usage_from_data(data),
        )

    def get_capabilities(self) -> LLMCapabilities:
        return LLMCapabilities(
            provider=self.provider,
            adapter=self.adapter,
            execution_mode=self.execution_mode,
            text_generation=True,
            structured_json=True,
            native_structured_json=False,
            streaming=False,
            tool_calling=False,
            usage_reporting=True,
            context_window=None,
        )

    def health_check(self, *, probe: bool = False) -> HealthStatus:
        if not probe:
            try:
                self._key()
            except LLMConfigurationError:
                return HealthStatus(
                    ok=False,
                    provider=self.provider,
                    model=self.model,
                    detail="api key not configured",
                    probed=False,
                )
            return HealthStatus(
                ok=True,
                provider=self.provider,
                model=self.model,
                detail="configured (not probed)",
                probed=False,
            )
        try:
            key = self._key()
        except LLMConfigurationError:
            return HealthStatus(
                ok=False, provider=self.provider, model=self.model,
                detail="api key not configured", probed=True,
            )
        request = urllib.request.Request(
            self.base_url + "/models",
            headers={"Accept": "application/json", "Authorization": "Bearer " + key},
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                response.read(1024)
        except urllib.error.HTTPError as exc:
            status = int(getattr(exc, "code", 0) or 0)
            detail = "probe failed: authentication failed" if status in (401, 403) else "probe failed"
            return HealthStatus(
                ok=False, provider=self.provider, model=self.model, detail=detail, probed=True
            )
        except Exception:  # noqa: BLE001 - health probe reports failure without leaking details
            return HealthStatus(
                ok=False, provider=self.provider, model=self.model, detail="probe failed", probed=True
            )
        return HealthStatus(
            ok=True, provider=self.provider, model=self.model, detail="probe succeeded", probed=True
        )



class OllamaAdapter(BaseLLMClient):
    """Local Ollama adapter using the native HTTP API (stdlib only).

    Local-only by construction: requests go only to the configured Ollama
    base URL. This adapter never falls back to a cloud provider, never reads
    cloud credentials, never sends an Authorization header, and never
    downloads models. Missing models surface as LLMModelUnavailableError
    with manual pull guidance.

    Retry ownership: this adapter is the single retry layer (same policy as
    the other adapters). BudgetedClient and engine callers must not retry.
    """

    provider = OLLAMA_PROVIDER
    adapter = "ollama-http"

    def __init__(
        self,
        model: str | None = None,
        base_url: str | None = None,
        logger: Any = None,
        *,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        execution_mode: ExecutionMode = "engine",
    ):
        model_value = str(model or "").strip()
        if not model_value:
            raise LLMConfigurationError(
                "model is required for provider 'ollama'; "
                "set RESEARCH_LLM_MODEL to an already-installed local model"
            )
        self.model = model_value
        self.base_url = str(base_url or DEFAULT_OLLAMA_BASE_URL).strip().rstrip("/")
        self.logger = logger
        timeout = _coerce_int(timeout_seconds, DEFAULT_TIMEOUT_SECONDS)
        self.timeout_seconds = timeout if timeout > 0 else DEFAULT_TIMEOUT_SECONDS
        retries = _coerce_int(max_retries, DEFAULT_MAX_RETRIES)
        self.max_retries = retries if retries >= 0 else DEFAULT_MAX_RETRIES
        self.execution_mode = _coerce_execution_mode(execution_mode)

    def _missing_model_message(self) -> str:
        return (
            "ollama model is not installed locally: "
            + self.model
            + "; pull it manually (for example: ollama pull "
            + self.model
            + ")"
        )

    def _effective_retries(self, retries: int) -> int:
        if self.max_retries > 0:
            return max(1, min(retries, self.max_retries))
        return max(1, retries)

    @staticmethod
    def _delay_for(attempt: int, retry_after: float | None) -> float:
        delay = float(min(20, 2 ** (attempt - 1) * 2))
        if retry_after is not None:
            delay = min(60.0, max(delay, retry_after))
        return delay

    @staticmethod
    def _body_indicates_missing_model(exc: urllib.error.HTTPError) -> bool:
        try:
            raw = exc.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 - body inspection must never break error mapping
            return False
        try:
            parsed = json.loads(raw)
        except Exception:  # noqa: BLE001 - fall back to raw-text inspection below
            text = raw.lower()
        else:
            text = str(parsed.get("error") or parsed) if isinstance(parsed, dict) else str(parsed)
            text = text.lower()
        return "model" in text and "not found" in text

    def _request_data(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        retries: int = 3,
    ) -> dict[str, Any]:
        # max_tokens/temperature are accepted for interface compatibility.
        # Step 3 sends the minimal native payload and does not map options.
        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": str(message.get("role") or "user"),
                    "content": str(message.get("content") or ""),
                }
                for message in messages
            ],
            "stream": False,
        }
        attempts = self._effective_retries(retries)
        last_error: LLMError | None = None
        for attempt in range(1, attempts + 1):
            request = urllib.request.Request(
                self.base_url + "/api/chat",
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                    raw = response.read().decode("utf-8", "replace")
                try:
                    data = json.loads(raw)
                except Exception as exc:
                    raise LLMResponseError("provider returned an unusable response body") from exc
                if not isinstance(data, dict):
                    raise LLMResponseError("provider returned an unusable response body")
                return data
            except LLMError:
                raise
            except urllib.error.HTTPError as exc:
                status = int(getattr(exc, "code", 0) or 0)
                if status in (401, 403):
                    raise LLMAuthenticationError(
                        "provider authentication failed (HTTP " + str(status) + ")"
                    ) from exc
                if status == 404:
                    raise LLMModelUnavailableError(self._missing_model_message()) from exc
                if status == 400:
                    if self._body_indicates_missing_model(exc):
                        raise LLMModelUnavailableError(self._missing_model_message()) from exc
                    raise LLMInvalidRequestError("provider rejected the request (HTTP 400)") from exc
                if status == 429:
                    last_error = LLMRateLimitError("provider rate limit exceeded (HTTP 429)")
                    retry_after = _retry_after_seconds(exc)
                elif status in (500, 502, 503, 504):
                    last_error = LLMUnavailableError("provider unavailable (HTTP " + str(status) + ")")
                    retry_after = _retry_after_seconds(exc)
                else:
                    raise LLMInvalidRequestError(
                        "provider rejected the request (HTTP " + str(status) + ")"
                    ) from exc
            except (TimeoutError, urllib.error.URLError) as exc:
                reason = getattr(exc, "reason", exc)
                reason_text = str(reason).lower()
                if isinstance(reason, TimeoutError) or "timed out" in reason_text or "timeout" in reason_text:
                    last_error = LLMTimeoutError("provider request timed out")
                else:
                    last_error = LLMConnectionError(
                        "ollama connection failed; check that the local ollama server is running"
                    )
                retry_after = None
            if attempt < attempts:
                time.sleep(self._delay_for(attempt, retry_after))
        if last_error is not None:
            raise last_error
        raise LLMUnavailableError("provider request failed")

    @staticmethod
    def _text_from_data(data: dict[str, Any]) -> str:
        message = data.get("message") or {}
        content = str(message.get("content") or "").strip()
        if not content:
            raise LLMResponseError("provider returned an empty response")
        return content

    @staticmethod
    def _usage_from_data(data: dict[str, Any]) -> LLMUsage | None:
        prompt_tokens = data.get("prompt_eval_count")
        completion_tokens = data.get("eval_count")
        if prompt_tokens is None and completion_tokens is None:
            return None
        total = None
        if prompt_tokens is not None and completion_tokens is not None:
            total = _coerce_int(prompt_tokens, 0) + _coerce_int(completion_tokens, 0)
        return LLMUsage(
            input_tokens=_coerce_int(prompt_tokens, 0) if prompt_tokens is not None else None,
            output_tokens=_coerce_int(completion_tokens, 0) if completion_tokens is not None else None,
            total_tokens=total,
            estimated=False,
        )

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        retries: int = 3,
    ) -> str:
        data = self._request_data(
            messages, max_tokens=max_tokens, temperature=temperature, retries=retries
        )
        return self._text_from_data(data)

    def generate(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        retries: int = 3,
    ) -> LLMResponse:
        data = self._request_data(
            messages, max_tokens=max_tokens, temperature=temperature, retries=retries
        )
        return LLMResponse(
            text=self._text_from_data(data),
            model=self.model,
            provider=self.provider,
            usage=self._usage_from_data(data),
        )

    def get_capabilities(self) -> LLMCapabilities:
        return LLMCapabilities(
            provider=self.provider,
            adapter=self.adapter,
            execution_mode=self.execution_mode,
            text_generation=True,
            structured_json=True,
            native_structured_json=False,
            streaming=False,
            tool_calling=False,
            usage_reporting=True,
            context_window=None,
        )

    def _model_listed(self, names: list[Any]) -> bool:
        requested_base = self.model.strip().split(":")[0]
        for name in names:
            listed = str(name or "").strip()
            if not listed:
                continue
            if listed == self.model.strip():
                return True
            if listed.split(":")[0] == requested_base:
                return True
        return False

    def health_check(self, *, probe: bool = False) -> HealthStatus:
        if not probe:
            return HealthStatus(
                ok=bool(self.model and self.base_url),
                provider=self.provider,
                model=self.model,
                detail="configured (not probed)",
                probed=False,
            )
        request = urllib.request.Request(
            self.base_url + "/api/tags",
            headers={"Accept": "application/json"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                raw = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            status = int(getattr(exc, "code", 0) or 0)
            detail = "probe failed: authentication failed" if status in (401, 403) else "probe failed"
            return HealthStatus(
                ok=False, provider=self.provider, model=self.model, detail=detail, probed=True
            )
        except Exception:  # noqa: BLE001 - health probe reports failure without leaking details
            return HealthStatus(
                ok=False, provider=self.provider, model=self.model, detail="probe failed", probed=True
            )
        try:
            data = json.loads(raw)
        except Exception:  # noqa: BLE001 - malformed probe body is a sanitized failure
            return HealthStatus(
                ok=False, provider=self.provider, model=self.model, detail="probe failed", probed=True
            )
        models = data.get("models") if isinstance(data, dict) else None
        if not isinstance(models, list):
            return HealthStatus(
                ok=False, provider=self.provider, model=self.model, detail="probe failed", probed=True
            )
        names = [
            item.get("name") or item.get("model")
            for item in models
            if isinstance(item, dict)
        ]
        if self._model_listed(names):
            return HealthStatus(
                ok=True,
                provider=self.provider,
                model=self.model,
                detail="probe succeeded; model installed locally",
                probed=True,
            )
        return HealthStatus(
            ok=False,
            provider=self.provider,
            model=self.model,
            detail="probe succeeded; model not installed locally (pull it manually)",
            probed=True,
        )



_RETRYABLE_ERROR_TYPES = (LLMRateLimitError, LLMUnavailableError, LLMConnectionError, LLMTimeoutError)


def _is_retryable_error(mapped: LLMError) -> bool:
    # Exact-type check: LLMModelUnavailableError subclasses LLMUnavailableError
    # but model-not-found must never be retried.
    return type(mapped) in _RETRYABLE_ERROR_TYPES


def _map_sdk_error(exc: Exception) -> LLMError:
    status = _exception_status(exc)
    name = type(exc).__name__.lower()
    if status in (401, 403) or "authentication" in name or "permission" in name:
        suffix = " (HTTP " + str(status) + ")" if status else ""
        return LLMAuthenticationError("provider authentication failed" + suffix)
    if status == 404 or "notfound" in name or "not_found" in name:
        return LLMModelUnavailableError("provider model not found; check the configured model")
    if status == 429 or "ratelimit" in name or "resourceexhausted" in name:
        return LLMRateLimitError("provider rate limit exceeded (HTTP 429)")
    if status == 400 or "badrequest" in name:
        return LLMInvalidRequestError("provider rejected the request (HTTP 400)")
    if isinstance(exc, TimeoutError) or "timeout" in name or "timedout" in name:
        return LLMTimeoutError("provider request timed out")
    if "connect" in name:
        return LLMConnectionError("provider connection failed")
    if status is not None and status >= 500:
        return LLMUnavailableError("provider unavailable (HTTP " + str(status) + ")")
    if "invalid" in name:
        return LLMInvalidRequestError("provider rejected the request")
    return LLMUnavailableError("provider unavailable")


class AnthropicAdapter(BaseLLMClient):
    """Anthropic Messages API adapter via the official SDK (lazy, optional).

    Retry ownership: this adapter is the single retry layer. The SDK client
    is constructed with max_retries=0 so the SDK never retries on its own.
    """

    provider = ANTHROPIC_PROVIDER
    adapter = "anthropic-sdk"
    _key_env_names = ("ANTHROPIC_API_KEY",)

    def __init__(
        self,
        model: str | None = None,
        logger: Any = None,
        *,
        api_key: str | None = None,
        api_key_env: str | None = None,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        execution_mode: ExecutionMode = "engine",
    ):
        model_value = str(model or "").strip()
        if not model_value:
            raise LLMConfigurationError(
                "model is required for provider 'anthropic'; "
                "set RESEARCH_LLM_MODEL or RESEARCH_MODEL"
            )
        self.model = model_value
        self.logger = logger
        self._api_key = str(api_key) if api_key else None
        self._api_key_env = str(api_key_env).strip() or None if api_key_env else None
        timeout = _coerce_int(timeout_seconds, DEFAULT_TIMEOUT_SECONDS)
        self.timeout_seconds = timeout if timeout > 0 else DEFAULT_TIMEOUT_SECONDS
        retries = _coerce_int(max_retries, DEFAULT_MAX_RETRIES)
        self.max_retries = retries if retries >= 0 else DEFAULT_MAX_RETRIES
        self.execution_mode = _coerce_execution_mode(execution_mode)
        self._client: Any = None

    def _key(self) -> str:
        if self._api_key:
            return self._api_key
        names = (self._api_key_env,) if self._api_key_env else self._key_env_names
        for name in names:
            value = os.environ.get(name, "")
            if value:
                return value
        raise LLMConfigurationError(
            "API key not configured for provider 'anthropic'; set " + " or ".join(names)
        )

    def _sdk_client(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            import anthropic
        except ImportError as exc:
            raise LLMConfigurationError(
                "anthropic SDK is not installed; install it with: pip install anthropic"
            ) from exc
        self._client = anthropic.Anthropic(
            api_key=self._key(),
            timeout=float(self.timeout_seconds),
            max_retries=0,
        )
        return self._client

    def _effective_retries(self, retries: int) -> int:
        if self.max_retries > 0:
            return max(1, min(retries, self.max_retries))
        return max(1, retries)

    @staticmethod
    def _delay_for(attempt: int, retry_after: float | None) -> float:
        delay = float(min(20, 2 ** (attempt - 1) * 2))
        if retry_after is not None:
            delay = min(60.0, max(delay, retry_after))
        return delay

    def _request_response(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        retries: int = 3,
    ) -> Any:
        system_parts: list[str] = []
        converted: list[dict[str, str]] = []
        for message in messages:
            role = str(message.get("role") or "user")
            content = str(message.get("content") or "")
            if role == "system":
                if content:
                    system_parts.append(content)
            else:
                converted.append(
                    {"role": "assistant" if role == "assistant" else "user", "content": content}
                )
        if not converted:
            raise LLMInvalidRequestError("at least one user or assistant message is required")
        client = self._sdk_client()
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": converted,
        }
        system_text = "\n\n".join(part for part in system_parts if part.strip())
        if system_text:
            kwargs["system"] = system_text
        attempts = self._effective_retries(retries)
        last_error: LLMError | None = None
        for attempt in range(1, attempts + 1):
            try:
                return client.messages.create(**kwargs)
            except Exception as exc:
                mapped = _map_sdk_error(exc)
                last_error = mapped
                if not _is_retryable_error(mapped):
                    raise mapped from exc
                if attempt < attempts:
                    time.sleep(self._delay_for(attempt, _retry_after_seconds(exc)))
        if last_error is not None:
            raise last_error
        raise LLMUnavailableError("provider request failed")

    @staticmethod
    def _text_from_response(response: Any) -> str:
        blocks = getattr(response, "content", None) or []
        texts = []
        for block in blocks:
            block_type = getattr(block, "type", None)
            if block_type == "text" or block_type is None:
                text = getattr(block, "text", None)
                if isinstance(text, str) and text:
                    texts.append(text)
        joined = "".join(texts).strip()
        if not joined:
            raise LLMResponseError("provider returned an empty response")
        return joined

    @staticmethod
    def _usage_from_response(response: Any) -> LLMUsage | None:
        usage = getattr(response, "usage", None)
        if usage is None:
            return None
        input_tokens = getattr(usage, "input_tokens", None)
        output_tokens = getattr(usage, "output_tokens", None)
        if input_tokens is None and output_tokens is None:
            return None
        total = None
        if input_tokens is not None and output_tokens is not None:
            total = _coerce_int(input_tokens, 0) + _coerce_int(output_tokens, 0)
        return LLMUsage(
            input_tokens=_coerce_int(input_tokens, 0) if input_tokens is not None else None,
            output_tokens=_coerce_int(output_tokens, 0) if output_tokens is not None else None,
            total_tokens=total,
            estimated=False,
        )

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        retries: int = 3,
    ) -> str:
        response = self._request_response(
            messages, max_tokens=max_tokens, temperature=temperature, retries=retries
        )
        return self._text_from_response(response)

    def generate(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        retries: int = 3,
    ) -> LLMResponse:
        response = self._request_response(
            messages, max_tokens=max_tokens, temperature=temperature, retries=retries
        )
        return LLMResponse(
            text=self._text_from_response(response),
            model=self.model,
            provider=self.provider,
            usage=self._usage_from_response(response),
        )

    def get_capabilities(self) -> LLMCapabilities:
        return LLMCapabilities(
            provider=self.provider,
            adapter=self.adapter,
            execution_mode=self.execution_mode,
            text_generation=True,
            structured_json=True,
            native_structured_json=False,
            streaming=False,
            tool_calling=False,
            usage_reporting=True,
            context_window=None,
        )

    def health_check(self, *, probe: bool = False) -> HealthStatus:
        if not probe:
            try:
                self._key()
            except LLMConfigurationError:
                return HealthStatus(
                    ok=False, provider=self.provider, model=self.model,
                    detail="api key not configured", probed=False,
                )
            return HealthStatus(
                ok=True, provider=self.provider, model=self.model,
                detail="configured (not probed)", probed=False,
            )
        try:
            client = self._sdk_client()
        except LLMConfigurationError as exc:
            detail = "sdk not installed" if "not installed" in str(exc) else "api key not configured"
            return HealthStatus(
                ok=False, provider=self.provider, model=self.model, detail=detail, probed=True
            )
        try:
            models = getattr(client, "models", None)
            list_fn = getattr(models, "list", None) if models is not None else None
            if callable(list_fn):
                result = list_fn()
                try:
                    next(iter(result))
                except StopIteration:
                    pass
            else:
                client.messages.create(
                    model=self.model, max_tokens=1,
                    messages=[{"role": "user", "content": "ping"}],
                )
        except Exception as exc:  # noqa: BLE001 - health probe failures are sanitized below
            mapped = _map_sdk_error(exc)
            detail = (
                "probe failed: authentication failed"
                if isinstance(mapped, LLMAuthenticationError)
                else "probe failed"
            )
            return HealthStatus(
                ok=False, provider=self.provider, model=self.model, detail=detail, probed=True
            )
        return HealthStatus(
            ok=True, provider=self.provider, model=self.model, detail="probe succeeded", probed=True
        )


class GeminiAdapter(BaseLLMClient):
    """Google Gemini adapter via the official google-genai SDK (lazy, optional).

    Retry ownership: this adapter is the single retry layer. No SDK-level
    retry configuration is applied by this project.
    """

    provider = GEMINI_PROVIDER
    adapter = "google-genai-sdk"
    _key_env_names = ("GEMINI_API_KEY", "GOOGLE_API_KEY")

    def __init__(
        self,
        model: str | None = None,
        logger: Any = None,
        *,
        api_key: str | None = None,
        api_key_env: str | None = None,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        execution_mode: ExecutionMode = "engine",
    ):
        model_value = str(model or "").strip()
        if not model_value:
            raise LLMConfigurationError(
                "model is required for provider 'gemini'; "
                "set RESEARCH_LLM_MODEL or RESEARCH_MODEL"
            )
        self.model = model_value
        self.logger = logger
        self._api_key = str(api_key) if api_key else None
        self._api_key_env = str(api_key_env).strip() or None if api_key_env else None
        timeout = _coerce_int(timeout_seconds, DEFAULT_TIMEOUT_SECONDS)
        self.timeout_seconds = timeout if timeout > 0 else DEFAULT_TIMEOUT_SECONDS
        retries = _coerce_int(max_retries, DEFAULT_MAX_RETRIES)
        self.max_retries = retries if retries >= 0 else DEFAULT_MAX_RETRIES
        self.execution_mode = _coerce_execution_mode(execution_mode)
        self._client: Any = None
        self._types: Any = None

    def _key(self) -> str:
        if self._api_key:
            return self._api_key
        names = (self._api_key_env,) if self._api_key_env else self._key_env_names
        for name in names:
            value = os.environ.get(name, "")
            if value:
                return value
        raise LLMConfigurationError(
            "API key not configured for provider 'gemini'; set " + " or ".join(names)
        )

    def _sdk_client(self) -> tuple[Any, Any]:
        if self._client is not None:
            return self._client, self._types
        try:
            from google import genai
            from google.genai import types as genai_types
        except ImportError as exc:
            raise LLMConfigurationError(
                "google-genai SDK is not installed; install it with: pip install google-genai"
            ) from exc
        key = self._key()
        try:
            http_options = genai_types.HttpOptions(timeout=int(self.timeout_seconds * 1000))
            client = genai.Client(api_key=key, http_options=http_options)
        except TypeError:
            client = genai.Client(api_key=key)
        self._client = client
        self._types = genai_types
        return client, genai_types

    def _effective_retries(self, retries: int) -> int:
        if self.max_retries > 0:
            return max(1, min(retries, self.max_retries))
        return max(1, retries)

    @staticmethod
    def _delay_for(attempt: int, retry_after: float | None) -> float:
        delay = float(min(20, 2 ** (attempt - 1) * 2))
        if retry_after is not None:
            delay = min(60.0, max(delay, retry_after))
        return delay

    def _request_response(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        retries: int = 3,
    ) -> Any:
        system_parts: list[str] = []
        raw_turns: list[dict[str, str]] = []
        for message in messages:
            role = str(message.get("role") or "user")
            content = str(message.get("content") or "")
            if role == "system":
                if content:
                    system_parts.append(content)
            else:
                raw_turns.append(
                    {"role": "model" if role == "assistant" else "user", "content": content}
                )
        if not raw_turns:
            raise LLMInvalidRequestError("at least one user or assistant message is required")
        client, types = self._sdk_client()
        contents = [
            types.Content(role=turn["role"], parts=[types.Part(text=turn["content"])])
            for turn in raw_turns
        ]
        system_text = "\n\n".join(part for part in system_parts if part.strip())
        config = types.GenerateContentConfig(
            system_instruction=system_text or None,
            max_output_tokens=max_tokens,
            temperature=temperature,
        )
        attempts = self._effective_retries(retries)
        last_error: LLMError | None = None
        for attempt in range(1, attempts + 1):
            try:
                return client.models.generate_content(
                    model=self.model, contents=contents, config=config
                )
            except Exception as exc:
                mapped = _map_sdk_error(exc)
                last_error = mapped
                if not _is_retryable_error(mapped):
                    raise mapped from exc
                if attempt < attempts:
                    time.sleep(self._delay_for(attempt, _retry_after_seconds(exc)))
        if last_error is not None:
            raise last_error
        raise LLMUnavailableError("provider request failed")

    @staticmethod
    def _text_from_response(response: Any) -> str:
        try:
            text = getattr(response, "text", None)
        except Exception:  # noqa: BLE001 - fall back to candidate parts below
            text = None
        if isinstance(text, str) and text.strip():
            return text.strip()
        candidates = getattr(response, "candidates", None) or []
        for candidate in candidates:
            content = getattr(candidate, "content", None)
            parts = getattr(content, "parts", None) or []
            joined = "".join(str(getattr(part, "text", "") or "") for part in parts).strip()
            if joined:
                return joined
        raise LLMResponseError("provider returned an empty response")

    @staticmethod
    def _usage_from_response(response: Any) -> LLMUsage | None:
        metadata = getattr(response, "usage_metadata", None)
        if metadata is None:
            return None
        input_tokens = getattr(metadata, "prompt_token_count", None)
        output_tokens = getattr(metadata, "candidates_token_count", None)
        total_tokens = getattr(metadata, "total_token_count", None)
        if input_tokens is None and output_tokens is None and total_tokens is None:
            return None
        return LLMUsage(
            input_tokens=_coerce_int(input_tokens, 0) if input_tokens is not None else None,
            output_tokens=_coerce_int(output_tokens, 0) if output_tokens is not None else None,
            total_tokens=_coerce_int(total_tokens, 0) if total_tokens is not None else None,
            estimated=False,
        )

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        retries: int = 3,
    ) -> str:
        response = self._request_response(
            messages, max_tokens=max_tokens, temperature=temperature, retries=retries
        )
        return self._text_from_response(response)

    def generate(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        retries: int = 3,
    ) -> LLMResponse:
        response = self._request_response(
            messages, max_tokens=max_tokens, temperature=temperature, retries=retries
        )
        return LLMResponse(
            text=self._text_from_response(response),
            model=self.model,
            provider=self.provider,
            usage=self._usage_from_response(response),
        )

    def get_capabilities(self) -> LLMCapabilities:
        return LLMCapabilities(
            provider=self.provider,
            adapter=self.adapter,
            execution_mode=self.execution_mode,
            text_generation=True,
            structured_json=True,
            native_structured_json=False,
            streaming=False,
            tool_calling=False,
            usage_reporting=True,
            context_window=None,
        )

    def health_check(self, *, probe: bool = False) -> HealthStatus:
        if not probe:
            try:
                self._key()
            except LLMConfigurationError:
                return HealthStatus(
                    ok=False, provider=self.provider, model=self.model,
                    detail="api key not configured", probed=False,
                )
            return HealthStatus(
                ok=True, provider=self.provider, model=self.model,
                detail="configured (not probed)", probed=False,
            )
        try:
            client, _types = self._sdk_client()
        except LLMConfigurationError as exc:
            detail = "sdk not installed" if "not installed" in str(exc) else "api key not configured"
            return HealthStatus(
                ok=False, provider=self.provider, model=self.model, detail=detail, probed=True
            )
        try:
            result = client.models.list()
            try:
                next(iter(result))
            except StopIteration:
                pass
        except Exception as exc:  # noqa: BLE001 - health probe failures are sanitized below
            mapped = _map_sdk_error(exc)
            detail = (
                "probe failed: authentication failed"
                if isinstance(mapped, LLMAuthenticationError)
                else "probe failed"
            )
            return HealthStatus(
                ok=False, provider=self.provider, model=self.model, detail=detail, probed=True
            )
        return HealthStatus(
            ok=True, provider=self.provider, model=self.model, detail="probe succeeded", probed=True
        )


def create_llm_client(
    config: Any = None,
    *,
    logger: Any = None,
    task: str | None = None,
) -> LLMClient:
    """Create the configured LLM client.

    Implemented providers: "9router" (existing default),
    "openai_compatible", "ollama", "anthropic", and "gemini". Unknown
    providers raise LLMConfigurationError explicitly; no substitution occurs.
    """
    settings = LLMSettings.from_config(config)
    provider = settings.provider.strip().lower() or SUPPORTED_PROVIDER
    task_model = dict(settings.task_models).get(str(task).strip().lower()) if task else None
    model = task_model or settings.model
    if provider == SUPPORTED_PROVIDER:
        return DeepSeekRouterAdapter(
            model=model,
            logger=logger,
            timeout_seconds=settings.timeout_seconds,
            max_retries=settings.max_retries,
            execution_mode=settings.execution_mode,
            base_url=settings.base_url,
        )
    if provider == OPENAI_COMPATIBLE_PROVIDER:
        if not settings.base_url.strip():
            raise LLMConfigurationError(
                "base URL is required for provider 'openai_compatible'; "
                "set RESEARCH_LLM_BASE_URL"
            )
        model_explicit = bool(
            task_model
            or getattr(config, "llm_model", None)
            or os.environ.get("RESEARCH_MODEL")
            or settings.model != DEFAULT_MODEL
        )
        if not model_explicit:
            raise LLMConfigurationError(
                "model is required for provider 'openai_compatible'; "
                "set RESEARCH_LLM_MODEL or RESEARCH_MODEL"
            )
        return OpenAICompatibleAdapter(
            model=model,
            base_url=settings.base_url,
            logger=logger,
            api_key_env=settings.api_key_env,
            timeout_seconds=settings.timeout_seconds,
            max_retries=settings.max_retries,
            execution_mode=settings.execution_mode,
        )
    if provider == OLLAMA_PROVIDER:
        model_explicit = bool(
            task_model
            or getattr(config, "llm_model", None)
            or os.environ.get("RESEARCH_MODEL")
            or settings.model != DEFAULT_MODEL
        )
        if not model_explicit:
            raise LLMConfigurationError(
                "model is required for provider 'ollama'; "
                "set RESEARCH_LLM_MODEL to an already-installed local model"
            )
        return OllamaAdapter(
            model=model,
            base_url=settings.base_url,
            logger=logger,
            timeout_seconds=settings.timeout_seconds,
            max_retries=settings.max_retries,
            execution_mode=settings.execution_mode,
        )
    if provider in (ANTHROPIC_PROVIDER, GEMINI_PROVIDER):
        model_explicit = bool(
            task_model
            or getattr(config, "llm_model", None)
            or os.environ.get("RESEARCH_MODEL")
            or settings.model != DEFAULT_MODEL
        )
        if not model_explicit:
            raise LLMConfigurationError(
                "model is required for provider '" + provider + "'; "
                "set RESEARCH_LLM_MODEL or RESEARCH_MODEL"
            )
        adapter_cls = AnthropicAdapter if provider == ANTHROPIC_PROVIDER else GeminiAdapter
        return adapter_cls(
            model=model,
            logger=logger,
            api_key_env=settings.api_key_env,
            timeout_seconds=settings.timeout_seconds,
            max_retries=settings.max_retries,
            execution_mode=settings.execution_mode,
        )
    raise LLMConfigurationError(
        "unsupported LLM provider (only '9router', 'openai_compatible', 'ollama', "
        "'anthropic' and 'gemini' are implemented); "
        "provider name length " + str(len(provider))
    )
