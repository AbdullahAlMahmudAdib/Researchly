"""Claude Code CLI MCP integration via the official ``claude mcp`` commands."""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass

from .opencode import RegisterResult

DEFAULT_SERVER_NAME = "researchly"
_SECRET_RE = re.compile(r"sk-[A-Za-z0-9_\-]{8,}")
_BEARER_RE = re.compile(r"\bBearer\s+[A-Za-z0-9._\-]+", re.IGNORECASE)


@dataclass(frozen=True)
class _CommandResult:
    returncode: int
    stdout: str
    stderr: str


def _sanitize(text: str, limit: int = 300) -> str:
    cleaned = _SECRET_RE.sub("[redacted]", str(text or ""))
    cleaned = _BEARER_RE.sub("[redacted]", cleaned)
    cleaned = " ".join(cleaned.split())
    return cleaned[:limit]


def _run(args: list[str], *, timeout: int = 30) -> _CommandResult:
    try:
        completed = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return _CommandResult(124, "", "command timed out")
    except OSError as exc:
        return _CommandResult(127, "", str(exc))
    return _CommandResult(completed.returncode, completed.stdout or "", completed.stderr or "")


def resolve_cli(cli: str = "claude") -> str | None:
    return shutil.which(cli)


def is_registered(name: str = DEFAULT_SERVER_NAME, *, cli: str = "claude") -> bool:
    executable = resolve_cli(cli)
    if not executable:
        return False
    result = _run([executable, "mcp", "get", name])
    return result.returncode == 0


def register(
    name: str = DEFAULT_SERVER_NAME,
    command: list[str] | None = None,
    env: dict[str, str] | None = None,
    *,
    scope: str = "user",
    force: bool = False,
    cli: str = "claude",
    dry_run: bool = False,
) -> RegisterResult:
    from . import detection

    executable = resolve_cli(cli)
    if not executable:
        return RegisterResult(False, "missing", "Claude Code CLI ('claude') was not found on PATH.")
    effective_command = list(command) if command is not None else detection.mcp_command()
    effective_env = dict(env) if env is not None else detection.mcp_env()
    if not effective_command:
        return RegisterResult(False, "error", "MCP command must not be empty.")

    already = is_registered(name, cli=cli)
    if already and not force:
        return RegisterResult(
            True,
            "already",
            f"'{name}' is already registered with Claude Code (no changes).",
            verified=True,
        )
    normalised_scope = str(scope or "user").strip().lower()
    if normalised_scope not in {"user", "project", "local"}:
        return RegisterResult(False, "error", "scope must be user, project, or local.")
    if dry_run:
        action = "replace" if already else "add"
        env_keys = ", ".join(sorted(effective_env)) or "none"
        return RegisterResult(
            True,
            "dry-run",
            f"would {action} '{name}' (scope={normalised_scope}, command="
            + " ".join(effective_command)
            + f", env keys: {env_keys})",
        )

    if already and force:
        removed = _run([executable, "mcp", "remove", name])
        if removed.returncode != 0:
            return RegisterResult(
                False,
                "error",
                "could not remove existing registration: "
                + _sanitize(removed.stderr or removed.stdout),
            )

    args = [executable, "mcp", "add", name, "-s", normalised_scope]
    for key, value in effective_env.items():
        args += ["-e", f"{key}={value}"]
    args += ["--", *effective_command]
    result = _run(args)
    if result.returncode != 0:
        return RegisterResult(
            False,
            "error",
            "claude mcp add failed: " + _sanitize(result.stderr or result.stdout),
        )
    verified = is_registered(name, cli=cli)
    if not verified:
        return RegisterResult(
            False,
            "error",
            f"claude mcp add reported success but '{name}' could not be verified; "
            "close and reopen Claude Code to refresh MCP servers, then check `claude mcp list`.",
        )
    return RegisterResult(
        True,
        "updated" if already else "added",
        f"Registered '{name}' with Claude Code (scope={normalised_scope}).",
        verified=True,
    )


def unregister(
    name: str = DEFAULT_SERVER_NAME,
    *,
    scope: str | None = None,
    cli: str = "claude",
) -> RegisterResult:
    executable = resolve_cli(cli)
    if not executable:
        return RegisterResult(False, "missing", "Claude Code CLI ('claude') was not found on PATH.")
    args = [executable, "mcp", "remove", name]
    if scope:
        args += ["-s", str(scope)]
    result = _run(args)
    if result.returncode != 0:
        return RegisterResult(
            False,
            "error",
            "claude mcp remove failed: " + _sanitize(result.stderr or result.stdout),
        )
    return RegisterResult(True, "removed", f"Removed '{name}' from Claude Code.", verified=True)
