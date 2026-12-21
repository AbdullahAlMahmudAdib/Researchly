#!/usr/bin/env python3
"""Minimal stdio MCP client (newline-delimited JSON-RPC 2.0)."""
from __future__ import annotations

import json
import os
import select
import signal
import subprocess
import tempfile
import time
from typing import Any, Self


class MCPError(RuntimeError):
    """Raised when an MCP server cannot be started or a tool call fails."""


class StdioMCPClient:
    def __init__(self, command: list[str], cwd: str | None = None, env: dict[str, str] | None = None):
        self.command = command
        self._buf = b""
        self._next_id = 1
        self._stderr = tempfile.TemporaryFile(mode="w+b")  # noqa: SIM115 - kept open for the process lifetime
        try:
            self._proc = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=self._stderr,
                cwd=cwd,
                env=env,
                start_new_session=True,
            )
        except OSError as exc:
            self._stderr.close()
            raise MCPError(f"Could not start MCP server {command!r}: {exc}") from exc

    def _stderr_tail(self, limit: int = 1200) -> str:
        try:
            self._stderr.flush()
            self._stderr.seek(0)
            data = self._stderr.read().decode("utf-8", "replace").strip()
            return data[-limit:]
        except Exception:  # noqa: BLE001 - diagnostics must never mask the real error
            return ""

    def _send(self, message: dict[str, Any]) -> None:
        if self._proc.poll() is not None:
            raise MCPError(f"MCP server exited early (code {self._proc.returncode}). {self._stderr_tail()}")
        assert self._proc.stdin is not None
        try:
            self._proc.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
            self._proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise MCPError(f"MCP server closed its input: {exc}. {self._stderr_tail()}") from exc

    def _read_message(self, timeout: float) -> dict[str, Any] | None:
        deadline = time.monotonic() + timeout
        assert self._proc.stdout is not None
        while time.monotonic() < deadline:
            if b"\n" in self._buf:
                line, self._buf = self._buf.split(b"\n", 1)
                line = line.strip()
                if line:
                    try:
                        return json.loads(line)
                    except json.JSONDecodeError:
                        continue
            wait = min(0.25, max(0.0, deadline - time.monotonic()))
            ready, _, _ = select.select([self._proc.stdout], [], [], wait)
            if not ready:
                if self._proc.poll() is not None:
                    raise MCPError(
                        f"MCP server exited (code {self._proc.returncode}). {self._stderr_tail()}"
                    )
                continue
            chunk = os.read(self._proc.stdout.fileno(), 65536)
            if not chunk:
                raise MCPError(f"MCP server closed stdout. {self._stderr_tail()}")
            self._buf += chunk
        return None

    def _request(self, method: str, params: dict[str, Any] | None = None, timeout: float = 120) -> dict[str, Any]:
        request_id = self._next_id
        self._next_id += 1
        self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}})
        deadline = time.monotonic() + timeout

        while time.monotonic() < deadline:
            message = self._read_message(max(0.0, deadline - time.monotonic()))
            if message is None:
                break
            if message.get("id") == request_id and ("result" in message or "error" in message):
                if "error" in message:
                    err = message["error"]
                    raise MCPError(f"MCP {method} error: {err.get('message', err)}")
                return message.get("result", {})
            if "method" in message and "id" in message:
                # Server-to-client request that this small client does not implement.
                self._send(
                    {
                        "jsonrpc": "2.0",
                        "id": message["id"],
                        "error": {"code": -32601, "message": "Method not supported by client"},
                    }
                )
            # Notifications without an id are ignored.
        raise MCPError(f"Timed out after {timeout:.0f}s waiting for MCP {method}")

    def initialize(self, timeout: float = 90) -> dict[str, Any]:
        result = self._request(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "Researchly", "version": "2.0.1"},
            },
            timeout=timeout,
        )
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return result

    def list_tools(self, timeout: float = 60) -> list[dict[str, Any]]:
        result = self._request("tools/list", {}, timeout=timeout)
        return result.get("tools", [])

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None, timeout: float = 120) -> str:
        result = self._request(
            "tools/call",
            {"name": name, "arguments": arguments or {}},
            timeout=timeout,
        )
        content = result.get("content", [])
        text = "\n".join(
            part.get("text", "") for part in content if isinstance(part, dict) and part.get("type") == "text"
        ).strip()
        if result.get("isError"):
            raise MCPError(f"MCP tool {name} failed: {text[:600] or 'unknown error'}")
        return text

    def close(self) -> None:
        proc = getattr(self, "_proc", None)
        if proc is None:
            return
        try:
            if proc.poll() is None:
                try:
                    proc.stdin.close()  # type: ignore[union-attr]
                except Exception:  # noqa: BLE001, S110 - closing best effort
                    pass
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait(timeout=5)
        finally:
            try:
                self._stderr.close()
            except Exception:  # noqa: BLE001, S110 - cleanup best effort
                pass
            self._proc = None  # type: ignore[assignment]

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
