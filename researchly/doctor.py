"""Installation, configuration, database and provider health checks."""

from __future__ import annotations

import importlib.util
import os
import sqlite3
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import __version__, config_store, paths
from .providers import PROVIDERS, provider_label
from .validation import sanitize_message, validate_configuration

PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"


@dataclass
class Check:
    status: str
    name: str
    detail: str


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:  # noqa: BLE001 - missing parent package raises
        return False


def _check_python() -> Check:
    version = ".".join(str(part) for part in sys.version_info[:3])
    return Check(PASS, "Python", f"{version} (Researchly requires >= 3.11)")


def _check_config() -> tuple[list[Check], dict | None]:
    checks: list[Check] = []
    target = paths.config_file()
    if not target.exists():
        checks.append(
            Check(
                WARN,
                "Configuration",
                f"no config at {target}; run `researchly setup` (defaults to 9router)",
            )
        )
        return checks, None
    try:
        cfg = config_store.load_config()
    except config_store.ConfigError as exc:
        checks.append(Check(FAIL, "Configuration", str(exc)))
        return checks, None
    checks.append(
        Check(
            PASS,
            "Configuration",
            f"{target} (provider={provider_label(cfg['provider'])}, model={cfg.get('model')})",
        )
    )
    if not str(cfg.get("model") or "").strip():
        checks.append(Check(FAIL, "Model", "no model configured"))
    spec = PROVIDERS.get(str(cfg.get("provider") or ""))
    if spec is None:
        checks.append(Check(FAIL, "Provider", f"unsupported provider: {cfg.get('provider')}"))
    elif spec.needs_base_url and not str(cfg.get("base_url") or "").strip():
        checks.append(
            Check(
                FAIL,
                "Base URL",
                f"base_url is required for {provider_label(cfg['provider'])}; "
                "run `researchly config set base_url <url>`",
            )
        )
    elif spec.needs_key:
        env_name = config_store.credential_env_name(cfg) or spec.key_env
        has_env = bool(env_name and os.environ.get(env_name))
        has_stored = bool(config_store.load_secret(cfg["provider"]))
        if has_env or has_stored:
            source = "environment variable" if has_env else "stored credential"
            checks.append(Check(PASS, "Credentials", f"present ({source})"))
        else:
            checks.append(
                Check(
                    FAIL,
                    "Credentials",
                    f"no API key found; set {env_name} or rerun `researchly setup`",
                )
            )
    elif cfg.get("provider") == "9router":
        env_key = any(
            os.environ.get(name)
            for name in ("ROUTER_API_KEY", "NINEROUTER_API_KEY", "9ROUTER_API_KEY")
        )
        local_db = Path(os.environ.get("ROUTER_DB_PATH", str(Path.home() / ".9router" / "db" / "data.sqlite")))
        if env_key:
            checks.append(Check(PASS, "Credentials", "9Router key present in environment"))
        elif local_db.exists():
            checks.append(Check(PASS, "Credentials", "9Router local key database detected"))
        else:
            checks.append(
                Check(
                    WARN,
                    "Credentials",
                    "no 9Router key detected; the local 9Router router may still accept requests",
                )
            )
    else:
        checks.append(Check(PASS, "Credentials", "no API key required for this provider (Ollama)"))
    return checks, cfg


def _check_optional_dependencies(cfg: dict | None) -> list[Check]:
    checks: list[Check] = []
    checks.append(
        Check(
            PASS if _module_available("mcp") else WARN,
            "MCP SDK",
            "official `mcp` SDK installed (FastMCP transport)"
            if _module_available("mcp")
            else "not installed; the built-in stdio JSON-RPC fallback is used (`pip install 'researchly[mcp]'`)",
        )
    )
    keyring_present = _module_available("keyring")
    if keyring_present and config_store.keyring_available():
        checks.append(Check(PASS, "Secure credentials", "OS keyring available"))
    elif keyring_present:
        checks.append(Check(WARN, "Secure credentials", "keyring package present but no usable backend"))
    else:
        checks.append(
            Check(
                WARN,
                "Secure credentials",
                "keyring not installed; API keys can still use environment variables",
            )
        )
    provider = str((cfg or {}).get("provider") or "")
    spec = PROVIDERS.get(provider)
    if spec and spec.sdk_import and spec.sdk_package:
        if _module_available(spec.sdk_import):
            checks.append(Check(PASS, "Provider SDK", f"{spec.sdk_package} installed"))
        else:
            checks.append(
                Check(
                    FAIL,
                    "Provider SDK",
                    f"{spec.sdk_package} is not installed; `pip install 'researchly[{provider}]'`",
                )
            )
    return checks


def _check_storage() -> list[Check]:
    checks: list[Check] = []
    try:
        paths.ensure_app_dirs()
        probe = paths.data_dir() / f".write-test-{os.getpid()}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        checks.append(Check(PASS, "Data directory", f"{paths.data_dir()} (writable)"))
    except OSError as exc:
        checks.append(Check(FAIL, "Data directory", f"{paths.data_dir()} is not writable: {exc}"))
    db_path = paths.database_path()
    if db_path.exists():
        try:
            connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
            try:
                count = connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
            finally:
                connection.close()
            checks.append(Check(PASS, "Run database", f"{db_path} ({count} run(s))"))
        except Exception as exc:  # noqa: BLE001
            checks.append(Check(FAIL, "Run database", f"{db_path} unreadable: {type(exc).__name__}"))
    else:
        checks.append(
            Check(PASS, "Run database", f"{db_path} not created yet (created on first run)")
        )
    try:
        reports = paths.reports_dir()
        reports.mkdir(parents=True, exist_ok=True)
        probe = reports / f".write-test-{os.getpid()}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        checks.append(Check(PASS, "Reports directory", f"{reports} (writable)"))
    except OSError as exc:
        checks.append(Check(FAIL, "Reports directory", f"{paths.reports_dir()} is not writable: {exc}"))
    return checks


def _check_harnesses() -> list[Check]:
    from .integrations.detection import detect_all

    checks: list[Check] = []
    for harness in detect_all():
        if harness.installed:
            detail = harness.command or ""
            if harness.version:
                detail += f" ({harness.version})"
            if harness.config_path:
                detail += f"; config: {harness.config_path}"
            if harness.model:
                detail += (
                    f"; harness model: {harness.model} "
                    "(information only: MCP servers cannot use a host harness model)"
                )
            checks.append(Check(PASS, harness.label, detail))
        else:
            checks.append(Check(WARN, harness.label, "not detected on PATH"))
    return checks


def _check_live(cfg: dict | None) -> Check:
    if cfg is None:
        return Check(FAIL, "Live provider probe", "no configuration found; run `researchly setup`")
    result = validate_configuration(cfg)
    if result.ok:
        return Check(
            PASS,
            "Live provider probe",
            f"{provider_label(result.provider)} / {result.model}: {result.message}",
        )
    return Check(
        FAIL,
        "Live provider probe",
        f"{result.category}: {sanitize_message(result.message)}",
    )


def collect_checks(*, live: bool = False) -> list[Check]:
    checks: list[Check] = []
    checks.append(_check_python())
    checks.append(Check(PASS, "Researchly", __version__))
    config_checks, cfg = _check_config()
    checks.extend(config_checks)
    checks.extend(_check_optional_dependencies(cfg))
    checks.extend(_check_storage())
    checks.extend(_check_harnesses())
    if live:
        checks.append(_check_live(cfg))
    return checks


def run_doctor(*, live: bool = False, io: Callable[[str], None] | None = None) -> int:
    output = io or print
    output("Researchly doctor" + (" (live)" if live else ""))
    output("=" * 60)
    checks = collect_checks(live=live)
    for check in checks:
        output(f"[{check.status}] {check.name}: {check.detail}")
    failures = sum(1 for check in checks if check.status == FAIL)
    warnings = sum(1 for check in checks if check.status == WARN)
    output("=" * 60)
    output(
        f"{len(checks)} check(s): {len(checks) - failures - warnings} passed, "
        f"{warnings} warning(s), {failures} failure(s)"
    )
    if not live:
        output("Tip: run `researchly doctor --live` for a real provider connectivity test.")
    return 1 if failures else 0
