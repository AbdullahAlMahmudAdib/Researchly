"""First-run interactive setup wizard for Researchly."""

from __future__ import annotations

import getpass
import json
import urllib.request
from collections.abc import Callable
from typing import Any

from . import config_store, paths
from .providers import PROVIDER_ORDER, PROVIDERS, provider_choices, provider_label
from .validation import ValidationResult, validate_configuration

BANNER = """========================================
              RESEARCHLY
========================================
AI-Powered Autonomous Research Assistant"""

STEP_LABELS = {
    1: "Checking credentials",
    2: "Checking API connectivity",
    3: "Testing model response",
}


class SetupCancelled(Exception):
    """User cancelled the wizard."""


class SetupIO:
    """Injectable I/O so the wizard can be tested without a terminal."""

    def __init__(
        self,
        input_fn: Callable[[str], str] | None = None,
        secret_fn: Callable[[str], str] | None = None,
        output_fn: Callable[[str], None] | None = None,
    ) -> None:
        self.input_fn = input_fn or input
        self.secret_fn = secret_fn or getpass.getpass
        self.output_fn = output_fn or print

    def input(self, prompt: str) -> str:
        return self.input_fn(prompt)

    def secret(self, prompt: str) -> str:
        return self.secret_fn(prompt)

    def output(self, message: str = "") -> None:
        self.output_fn(message)


def _ask(io: SetupIO, prompt: str) -> str:
    try:
        return str(io.input(prompt)).strip()
    except (EOFError, KeyboardInterrupt) as exc:
        raise SetupCancelled from exc


def _ask_secret(io: SetupIO, prompt: str) -> str:
    try:
        return str(io.secret(prompt))
    except (EOFError, KeyboardInterrupt) as exc:
        raise SetupCancelled from exc


def _confirm(io: SetupIO, prompt: str, *, default: bool = False) -> bool:
    answer = _ask(io, prompt).lower()
    if not answer:
        return default
    if answer in {"q", "quit", "cancel"}:
        raise SetupCancelled
    return answer in {"y", "yes"}


def _select_provider(io: SetupIO, current: str | None = None) -> str:
    lines = [
        "",
        "Welcome! Let's configure your research engine.",
        "",
        "Select your LLM provider:",
        "",
    ]
    for index, spec in enumerate(provider_choices(), start=1):
        marker = " (current)" if spec.key == current else ""
        lines.append(f"{index}. {spec.label}{marker}")
    io.output("\n".join(lines))
    while True:
        raw = _ask(io, "Select provider: ")
        if raw.lower() in {"q", "quit", "cancel"}:
            raise SetupCancelled
        if raw.isdigit():
            position = int(raw)
            if 1 <= position <= len(PROVIDER_ORDER):
                return PROVIDER_ORDER[position - 1]
        if raw.lower() in PROVIDERS:
            return raw.lower()
        io.output("Please enter a number from 1 to 5 (or 'q' to cancel).")


def _list_ollama_models(base_url: str) -> list[str]:
    request = urllib.request.Request(
        base_url.rstrip("/") + "/api/tags",
        headers={"Accept": "application/json"},
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=4) as response:
        raw = response.read().decode("utf-8", "replace")
    data = json.loads(raw)
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, list):
        return []
    names: list[str] = []
    for item in models:
        if isinstance(item, dict):
            name = item.get("name") or item.get("model")
            if name:
                names.append(str(name))
    return names


def _configure_interactively(
    io: SetupIO, cfg: dict[str, Any]
) -> tuple[dict[str, Any], str | None]:
    provider = _select_provider(io, str(cfg.get("provider") or ""))
    spec = PROVIDERS[provider]
    updated = config_store.set_value(cfg, "provider", provider)

    if spec.needs_base_url:
        default = str(updated.get("base_url") or spec.default_base_url or "").strip()
        prompt = f"Base URL for {spec.label}" + (f" [{default}]" if default else "") + ": "
        while True:
            raw = _ask(io, prompt)
            if raw.lower() in {"q", "quit", "cancel"}:
                raise SetupCancelled
            value = raw or default
            if value:
                updated = config_store.set_value(updated, "base_url", value)
                break
            io.output("A base URL is required for this provider.")

    if provider == "ollama":
        default_url = str(
            updated.get("ollama_base_url") or spec.default_base_url or "http://localhost:11434"
        )
        raw_url = _ask(io, f"Ollama endpoint [{default_url}]: ")
        if raw_url.lower() in {"q", "quit", "cancel"}:
            raise SetupCancelled
        endpoint = raw_url or default_url
        updated = config_store.set_value(updated, "ollama_base_url", endpoint)
        try:
            models = _list_ollama_models(endpoint)
        except Exception as exc:  # noqa: BLE001 - local connectivity check
            io.output(
                f"Could not reach Ollama at {endpoint} ({type(exc).__name__}). "
                "Make sure `ollama serve` is running, then retry."
            )
        else:
            if models:
                io.output("Available local Ollama models: " + ", ".join(models))
            else:
                io.output("Ollama is reachable but reported no installed models.")
        while True:
            raw_model = _ask(io, "Ollama model (already installed locally): ")
            if raw_model.lower() in {"q", "quit", "cancel"}:
                raise SetupCancelled
            if raw_model:
                updated = config_store.set_value(updated, "model", raw_model)
                break
            io.output("A local model name is required (Researchly never downloads models).")
    else:
        default_model = str(updated.get("model") if updated.get("provider") == cfg.get("provider") else "") or (
            spec.default_model or ""
        )
        prompt = "Model" + (f" [{default_model}]" if default_model else "") + ": "
        while True:
            raw_model = _ask(io, prompt)
            if raw_model.lower() in {"q", "quit", "cancel"}:
                raise SetupCancelled
            model = raw_model or default_model
            if model:
                updated = config_store.set_value(updated, "model", model)
                break
            io.output("A model name is required for this provider.")

    secret: str | None = None
    if spec.needs_key:
        io.output(
            "\nHow do you want to provide your API key?\n"
            "1. Enter it now (hidden input; can be stored securely)\n"
            "2. Use an environment variable (recommended for CI/scripting)"
        )
        key_choice = _ask(io, "Choice [1]: ") or "1"
        if key_choice in {"2", "env", "environment"}:
            default_env = spec.key_env or ""
            name = _ask(io, f"Environment variable name [{default_env}]: ") or default_env
            if name.lower() in {"q", "quit", "cancel"}:
                raise SetupCancelled
            updated = config_store.set_value(updated, "api_key_env", name)
            io.output(
                f"Set {name} in your environment before running `researchly`."
            )
        else:
            while True:
                secret_value = _ask_secret(io, "Paste your API key:\n> ")
                if secret_value.strip().lower() in {"q", "quit", "cancel"}:
                    raise SetupCancelled
                if secret_value.strip():
                    secret = secret_value.strip()
                    break
                io.output("The API key must not be empty (or type 'q' to cancel).")
            updated = config_store.set_value(updated, "api_key_env", spec.key_env or None)
    return updated, secret


def _print_validation_progress(io: SetupIO, result: ValidationResult) -> None:
    io.output("Testing provider connection...\n")
    if result.ok:
        for step in (1, 2, 3):
            io.output(f"[{step}/3] {STEP_LABELS[step]}... OK")
        io.output("")
        io.output(f"Provider: {provider_label(result.provider)}")
        io.output(f"Model: {result.model}")
        io.output("")
        io.output("Connection successful!")
        return
    for step in range(1, max(1, result.step)):
        io.output(f"[{step}/3] {STEP_LABELS.get(step, 'Checking')}... OK")
    io.output(
        f"[{result.step}/3] {STEP_LABELS.get(result.step, 'Checking')}... FAILED"
    )
    if result.step < 3:
        io.output(f"[{result.step + 1}/3] {STEP_LABELS.get(result.step + 1, 'Checking')}... skipped")
        io.output("[3/3] Testing model response... skipped")
    io.output(f"Error ({result.category}): {result.message}")


def _validate_loop(
    io: SetupIO, cfg: dict[str, Any], secret: str | None
) -> bool:
    """Return True on success, False to restart provider/model selection."""
    while True:
        result = validate_configuration(cfg, secret=secret)
        _print_validation_progress(io, result)
        if result.ok:
            return True
        choice = _ask(
            io,
            "Connection failed. Retry / Change provider or model / Abort? [r/c/q]: ",
        ).lower()
        if choice in {"", "r", "retry"}:
            continue
        if choice in {"c", "change"}:
            return False
        raise SetupCancelled


def _send_value(io: SetupIO, cfg: dict[str, Any], secret: str | None) -> None:
    provider = str(cfg.get("provider") or "")
    spec = PROVIDERS.get(provider)
    if not spec or not secret:
        return
    env_name = config_store.credential_env_name(cfg) or spec.key_env
    if env_name and not cfg.get("api_key_env"):
        cfg["api_key_env"] = env_name
    existing = config_store.load_secret(provider)
    if existing and existing != secret and not _confirm(
        io, f"A stored API key already exists for {spec.label}. Replace it? [y/N]: "
    ):
        io.output("Keeping the existing stored credential.")
        return
    if not _confirm(io, "Save this API key securely? [Y/n]: ", default=True):
        io.output(
            f"Key not saved. Set {env_name or 'the provider API key environment variable'} "
            "in your environment before running research."
        )
        return
    result = config_store.store_secret(provider, secret, allow_file=False)
    if result.ok:
        io.output(f"API key {result.message}.")
        return
    io.output("Secure OS keyring storage is not available on this system.")
    if _confirm(
        io,
        "Store the key in a local Researchly credentials file with 0600 "
        "permissions instead? [y/N]: ",
    ):
        file_result = config_store.store_secret(provider, secret, allow_file=True)
        if file_result.ok:
            io.output(f"API key {file_result.message}.")
            return
        io.output(f"Could not store the key: {file_result.message}")
    else:
        io.output(
            f"Key not saved. Set {env_name or 'the provider API key environment variable'} "
            "in your environment before running research."
        )


def _offer_harness_integration(io: SetupIO) -> None:
    try:
        from .integrations.detection import detect_all
    except Exception:  # noqa: BLE001 - integration is optional
        return
    harnesses = detect_all()
    detected = [item for item in harnesses if item.installed]
    if not detected:
        return
    io.output("\nDetected AI harnesses:")
    for item in detected:
        io.output(f"[x] {item.label}")
    if not _confirm(io, "Configure MCP integration for an AI harness now? [y/N]: "):
        return
    io.output("1. OpenCode\n2. Claude Code CLI\n3. Both\n4. Skip")
    choice = _ask(io, "Select: ") or "4"
    targets: list[str] = []
    if choice in {"1", "opencode"}:
        targets = ["opencode"]
    elif choice in {"2", "claude", "claude_code"}:
        targets = ["claude"]
    elif choice in {"3", "both"}:
        targets = ["opencode", "claude"]
    else:
        return
    from .integrations import claude_code, opencode

    for target in targets:
        if target == "opencode":
            result = opencode.register()
        else:
            result = claude_code.register()
        io.output(f"{target}: {result.message}")


def run_setup(
    *,
    force: bool = False,
    io: SetupIO | None = None,
    non_interactive: bool = False,
    provider: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
    api_key_env: str | None = None,
    depth: str | None = None,
    max_iterations: int | None = None,
    offer_integration: bool = True,
    validate: bool = True,
) -> int:
    """Run the setup wizard. Returns a process exit code."""
    io = io or SetupIO()
    io.output(BANNER)
    io.output("")

    if config_store.config_exists() and not force:
        try:
            existing = config_store.load_config()
        except config_store.ConfigError as exc:
            io.output(f"Existing config could not be read: {exc}")
            existing = config_store.default_config()
        io.output(
            f"Existing configuration found: {provider_label(str(existing.get('provider')))} "
            f"/ {existing.get('model')}"
        )
        if not non_interactive:
            if not _confirm(io, "Reconfigure? [y/N]: "):
                io.output("Keeping existing configuration.")
                return 0
            cfg = existing
        else:
            cfg = existing
    else:
        cfg = config_store.default_config()

    try:
        if non_interactive:
            if not provider or not model:
                raise config_store.ConfigError(
                    "non-interactive setup requires --provider and --model"
                )
            spec = PROVIDERS.get(provider.strip().lower())
            if not spec:
                raise config_store.ConfigError(
                    "provider must be one of " + ", ".join(PROVIDER_ORDER)
                )
            cfg = config_store.set_value(cfg, "provider", provider)
            cfg = config_store.set_value(cfg, "model", model)
            if base_url:
                cfg = config_store.set_value(cfg, "base_url", base_url)
            if spec.needs_base_url and not cfg.get("base_url"):
                raise config_store.ConfigError("--base-url is required for this provider")
            if api_key_env:
                cfg = config_store.set_value(cfg, "api_key_env", api_key_env)
            elif spec.needs_key:
                cfg = config_store.set_value(cfg, "api_key_env", spec.key_env)
            if depth:
                cfg = config_store.set_value(cfg, "depth", depth)
            if max_iterations is not None:
                cfg = config_store.set_value(cfg, "max_iterations", max_iterations)
            secret: str | None = None
            while True:
                if validate:
                    result = validate_configuration(cfg, secret=None)
                    _print_validation_progress(io, result)
                    if not result.ok:
                        io.output("Setup is not complete: provider validation failed.")
                        return 1
                break
        else:
            secret = None
            while True:
                cfg, secret = _configure_interactively(io, cfg)
                if not validate:
                    break
                if _validate_loop(io, cfg, secret):
                    break
    except SetupCancelled:
        io.output("\nSetup cancelled. No changes were saved.")
        return 130
    except config_store.ConfigError as exc:
        io.output(f"Configuration error: {exc}")
        return 2

    if secret:
        _send_value(io, cfg, secret)
    cfg = config_store.mark_validated(cfg)
    paths.ensure_app_dirs()
    saved = config_store.save_config(cfg)
    io.output("")
    io.output("Your research engine is ready.")
    io.output(f"Configuration saved to: {saved}")
    if offer_integration and not non_interactive:
        _offer_harness_integration(io)
    return 0
