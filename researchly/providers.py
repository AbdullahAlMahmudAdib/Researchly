"""Provider catalog for the Researchly setup wizard and doctor.

This module only describes providers; the actual adapters live in
``llm_adapter.py``. The catalog must stay in sync with the providers supported
by ``create_llm_client`` (verified by tests).
"""

from __future__ import annotations

from dataclasses import dataclass

from research_config import FREE_MODEL

PROVIDER_ORDER: tuple[str, ...] = (
    "9router",
    "openai_compatible",
    "anthropic",
    "gemini",
    "ollama",
)


@dataclass(frozen=True)
class ProviderSpec:
    key: str
    label: str
    needs_key: bool
    needs_base_url: bool = False
    default_model: str | None = None
    default_base_url: str | None = None
    key_env: str | None = None
    sdk_package: str | None = None
    sdk_import: str | None = None


PROVIDERS: dict[str, ProviderSpec] = {
    "9router": ProviderSpec(
        key="9router",
        label="9Router",
        needs_key=False,
        default_model=FREE_MODEL,
        key_env="ROUTER_API_KEY",
    ),
    "openai_compatible": ProviderSpec(
        key="openai_compatible",
        label="OpenAI-compatible API",
        needs_key=True,
        needs_base_url=True,
        key_env="OPENAI_COMPATIBLE_API_KEY",
    ),
    "anthropic": ProviderSpec(
        key="anthropic",
        label="Anthropic",
        needs_key=True,
        key_env="ANTHROPIC_API_KEY",
        sdk_package="anthropic",
        sdk_import="anthropic",
    ),
    "gemini": ProviderSpec(
        key="gemini",
        label="Google Gemini",
        needs_key=True,
        key_env="GEMINI_API_KEY",
        sdk_package="google-genai",
        sdk_import="google.genai",
    ),
    "ollama": ProviderSpec(
        key="ollama",
        label="Ollama (Local LLM)",
        needs_key=False,
        default_base_url="http://localhost:11434",
        key_env=None,
    ),
}


def provider_choices() -> list[ProviderSpec]:
    return [PROVIDERS[key] for key in PROVIDER_ORDER]


def get_provider(key: str) -> ProviderSpec:
    normalised = str(key or "").strip().lower()
    if normalised not in PROVIDERS:
        raise ValueError(f"unsupported provider: {key}")
    return PROVIDERS[normalised]


def default_key_env(provider: str) -> str | None:
    spec = PROVIDERS.get(str(provider or "").strip().lower())
    return spec.key_env if spec else None


def provider_label(provider: str) -> str:
    spec = PROVIDERS.get(str(provider or "").strip().lower())
    return spec.label if spec else str(provider)
