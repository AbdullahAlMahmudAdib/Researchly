"""OpenCode MCP integration.

OpenCode stores local MCP servers in ``opencode.json`` under
``mcp.servers.<name>`` with ``type: "local"``, ``command: [...]`` and an optional
``environment`` mapping (the schema verified in Phase 6/7). Registration edits
only that entry, preserves every other key (providers, models, agents, other
MCP servers), writes atomically, and creates a backup first.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .. import paths

DEFAULT_SERVER_NAME = "researchly"


@dataclass(frozen=True)
class RegisterResult:
    ok: bool
    status: str
    message: str
    backup: str | None = None
    verified: bool = False


class OpencodeConfigError(RuntimeError):
    pass


def config_path(
    scope: str = "global",
    *,
    base_env: dict[str, str] | None = None,
    cwd: str | Path | None = None,
) -> Path:
    env = os.environ if base_env is None else base_env
    override = str(env.get("RESEARCHLY_OPENCODE_CONFIG") or "").strip()
    if override:
        return Path(override).expanduser()
    normalised = str(scope or "global").strip().lower()
    if normalised in {"project", "local"}:
        root = Path(cwd) if cwd is not None else Path.cwd()
        return root / "opencode.json"
    if sys.platform == "win32":
        appdata = str(env.get("APPDATA") or "").strip()
        base = Path(appdata) if appdata else paths._home() / "AppData" / "Roaming"  # type: ignore[attr-defined]
        return base / "opencode" / "opencode.json"
    xdg = str(env.get("XDG_CONFIG_HOME") or "").strip()
    base = Path(xdg) if xdg else paths._home() / ".config"  # type: ignore[attr-defined]
    return base / "opencode" / "opencode.json"


def _load(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # surface a clean config error
        raise OpencodeConfigError(f"cannot parse {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise OpencodeConfigError(f"{path} must contain a JSON object")
    return data


def _backup(path: Path) -> Path | None:
    if not path.exists():
        return None
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    candidate = path.with_name(f"{path.name}.bak-researchly-{stamp}")
    counter = 1
    while candidate.exists():
        candidate = path.with_name(f"{path.name}.bak-researchly-{stamp}-{counter}")
        counter += 1
    shutil.copy2(path, candidate)
    return candidate


def _write_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = None
    if path.exists():
        try:
            mode = path.stat().st_mode & 0o777
        except OSError:
            mode = None
    payload = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(payload, encoding="utf-8")
    if mode is not None:
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
    else:
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    os.replace(tmp, path)


def server_entry(command: list[str], env: dict[str, str] | None = None) -> dict[str, Any]:
    return {
        "type": "local",
        "command": list(command),
        "environment": dict(env or {}),
    }


def read_configured_model(path: str | Path | None = None) -> str | None:
    target = Path(path) if path is not None else config_path("global")
    try:
        data = _load(target)
    except OpencodeConfigError:
        return None
    model = data.get("model")
    return str(model) if model else None


def _servers(data: dict[str, Any]) -> dict[str, Any]:
    mcp = data.get("mcp")
    if mcp is None:
        return {}
    if not isinstance(mcp, dict):
        raise OpencodeConfigError("'mcp' must be a JSON object")
    servers = mcp.get("servers")
    if servers is None:
        return {}
    if not isinstance(servers, dict):
        raise OpencodeConfigError("'mcp.servers' must be a JSON object")
    return servers


def is_registered(
    name: str = DEFAULT_SERVER_NAME,
    *,
    path: str | Path | None = None,
    scope: str = "global",
) -> bool:
    target = Path(path) if path is not None else config_path(scope)
    try:
        data = _load(target)
        return name in _servers(data)
    except OpencodeConfigError:
        return False


def register(
    name: str = DEFAULT_SERVER_NAME,
    command: list[str] | None = None,
    env: dict[str, str] | None = None,
    *,
    scope: str = "global",
    path: str | Path | None = None,
    force: bool = False,
    dry_run: bool = False,
) -> RegisterResult:
    from . import detection

    target = Path(path) if path is not None else config_path(scope)
    effective_command = list(command) if command is not None else detection.mcp_command()
    effective_env = dict(env) if env is not None else detection.mcp_env()
    entry = server_entry(effective_command, effective_env)

    try:
        data = _load(target)
        servers = _servers(data)
    except OpencodeConfigError as exc:
        return RegisterResult(False, "error", str(exc))

    existing = servers.get(name)
    if isinstance(existing, dict):
        same_command = existing.get("command") == effective_command
        same_env = (existing.get("environment") or {}) == effective_env
        if same_command and same_env:
            return RegisterResult(
                True,
                "already",
                f"'{name}' is already registered in {target} (no changes).",
                verified=True,
            )
        if not force:
            return RegisterResult(
                False,
                "exists",
                f"'{name}' already exists in {target} with different settings; "
                "use --force to update it.",
            )

    status = "updated" if name in servers else "added"
    if dry_run:
        action = "add" if status == "added" else "update"
        return RegisterResult(
            True,
            "dry-run",
            f"would {action} '{name}' in {target}: "
            + " ".join(effective_command)
            + f" (env keys: {', '.join(sorted(effective_env)) or 'none'})",
        )

    backup_path = _backup(target)
    data.setdefault("mcp", {})
    if not isinstance(data["mcp"], dict):
        return RegisterResult(False, "error", "'mcp' must be a JSON object")
    data["mcp"].setdefault("servers", {})
    if not isinstance(data["mcp"]["servers"], dict):
        return RegisterResult(False, "error", "'mcp.servers' must be a JSON object")
    data["mcp"]["servers"][name] = entry
    try:
        _write_atomic(target, data)
    except OSError as exc:
        return RegisterResult(False, "error", f"could not write {target}: {exc}")
    verified = False
    try:
        reloaded = _load(target)
        verified = _servers(reloaded).get(name) == entry
    except OpencodeConfigError:
        verified = False
    if not verified:
        return RegisterResult(
            False,
            "error",
            f"wrote {target} but verification failed",
            backup=str(backup_path) if backup_path else None,
        )
    return RegisterResult(
        True,
        status,
        f"Registered '{name}' in {target}",
        backup=str(backup_path) if backup_path else None,
        verified=True,
    )


def unregister(
    name: str = DEFAULT_SERVER_NAME,
    *,
    scope: str = "global",
    path: str | Path | None = None,
) -> RegisterResult:
    target = Path(path) if path is not None else config_path(scope)
    try:
        data = _load(target)
        servers = _servers(data)
    except OpencodeConfigError as exc:
        return RegisterResult(False, "error", str(exc))
    if name not in servers:
        return RegisterResult(True, "absent", f"'{name}' is not registered in {target}.")
    backup_path = _backup(target)
    data["mcp"]["servers"].pop(name, None)
    try:
        _write_atomic(target, data)
    except OSError as exc:
        return RegisterResult(False, "error", f"could not write {target}: {exc}")
    return RegisterResult(
        True,
        "removed",
        f"Removed '{name}' from {target}",
        backup=str(backup_path) if backup_path else None,
        verified=True,
    )
