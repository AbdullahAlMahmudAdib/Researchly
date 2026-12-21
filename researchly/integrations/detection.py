"""Harness detection and MCP launch command construction.

Model reuse note: MCP has no standard mechanism for a server to access the host
harness's current LLM, model list, or credentials. Researchly therefore keeps
its own provider configuration (BYOK). Detection reports the harness model for
information only; it is never treated as callable by the MCP server.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass

from .. import paths


@dataclass(frozen=True)
class Harness:
    key: str
    label: str
    installed: bool
    command: str | None = None
    config_path: str | None = None
    version: str | None = None
    model: str | None = None


def _which(name: str) -> str | None:
    return shutil.which(name)


def _version(command: str | None, *args: str) -> str | None:
    if not command:
        return None
    try:
        result = subprocess.run(
            [command, *args],
            capture_output=True,
            text=True,
            timeout=6,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    text = (result.stdout or result.stderr or "").strip()
    return text.splitlines()[0][:120] if text else None


def mcp_command() -> list[str]:
    """Return the command a harness should run to start the Researchly MCP server."""
    executable = shutil.which("researchly")
    if executable:
        return [executable, "mcp"]
    return [sys.executable, "-m", "researchly", "mcp"]


def mcp_env() -> dict[str, str]:
    """Non-secret environment for the registered MCP server."""
    env = dict(paths.runtime_env_defaults())
    for key in ("RESEARCHLY_HOME", "RESEARCHLY_CONFIG_DIR", "RESEARCHLY_DATA_DIR"):
        value = os.environ.get(key)
        if value:
            env[key] = value
    return env


def detect_opencode() -> Harness:
    from . import opencode

    command = _which("opencode")
    config_path = opencode.config_path("global", base_env=None)
    model = None
    try:
        model = opencode.read_configured_model(config_path)
    except Exception:  # noqa: BLE001 - informational only
        model = None
    return Harness(
        key="opencode",
        label="OpenCode",
        installed=bool(command),
        command=command,
        config_path=str(config_path),
        version=_version(command, "--version"),
        model=model,
    )


def detect_claude_code() -> Harness:
    command = _which("claude")
    return Harness(
        key="claude",
        label="Claude Code CLI",
        installed=bool(command),
        command=command,
        version=_version(command, "--version"),
    )


def detect_all() -> list[Harness]:
    return [detect_opencode(), detect_claude_code()]


def harness_by_key(key: str) -> Harness | None:
    key = str(key or "").strip().lower()
    if key == "opencode":
        return detect_opencode()
    if key in {"claude", "claude_code", "claudecode"}:
        return detect_claude_code()
    return None
