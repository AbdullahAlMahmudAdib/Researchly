"""Local MCP server for Researchly (stdio transport).

The server exposes the existing research engine through MCP tools,
resources, and prompts. It runs locally per user installation, uses the
project's own configured LLM provider (see llm_adapter.py), and stores data
in the existing local SQLite RunStore.

Transport: when the official MCP Python SDK (FastMCP) is installed it is
used; otherwise a minimal stdlib JSON-RPC stdio transport implementing the
same tool/resource/prompt surface is used. In both cases stdout carries MCP
protocol messages only and all diagnostics go to stderr.
"""

from __future__ import annotations

import base64
import json
import re
import sys
import tempfile
from collections.abc import Callable
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from advanced_research import run_advanced_research
from exporters import export_pdf, format_bibtex, format_ris
from llm_adapter import LLMError, create_llm_client
from research_config import ResearchConfig
from run_store import RunStore

SERVER_NAME = "Researchly"
SERVER_VERSION = "2.0.0"
DEFAULT_PROTOCOL_VERSION = "2025-11-25"
SUPPORTED_PROTOCOL_VERSIONS = (
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)

SUPPORTED_PROVIDERS = {"9router", "openai_compatible", "ollama", "anthropic", "gemini"}
SUPPORTED_DEPTHS = {"quick", "standard", "deep"}
EXPORT_FORMATS = {"markdown", "pdf", "bibtex", "ris"}
MAX_TOPIC_CHARS = 2000
MAX_REPORT_CHARS = 200000
MAX_MODEL_CHARS = 200

_RUN_ID_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")


class MCPToolError(ValueError):
    """User-facing MCP tool error with a sanitized message."""


class StderrLogger:
    """Engine logger that writes to stderr so stdout stays protocol-only."""

    def __init__(self) -> None:
        self.step_number = 0

    def step(self, title: str) -> None:
        self.step_number += 1
        print("[mcp] STEP " + str(self.step_number) + " " + str(title), file=sys.stderr, flush=True)

    def info(self, message: str) -> None:
        print("[mcp] " + str(message), file=sys.stderr, flush=True)

    def warning(self, message: str) -> None:
        print("[mcp] WARN " + str(message), file=sys.stderr, flush=True)


def _safe_message(exc: Exception) -> str:
    text = str(exc).strip()
    return text[:500] if text else "internal error"


def _require_str(value: Any, field: str, max_len: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise MCPToolError(field + " is required")
    text = value.strip()
    if len(text) > max_len:
        raise MCPToolError(field + " is too long (max " + str(max_len) + " characters)")
    return text


def _optional_str(value: Any, field: str, max_len: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise MCPToolError(field + " must be a string")
    text = value.strip()
    if len(text) > max_len:
        raise MCPToolError(field + " is too long (max " + str(max_len) + " characters)")
    return text


def _validate_run_id(value: Any) -> str:
    run_id = _require_str(value, "run_id", 128)
    if not _RUN_ID_RE.match(run_id):
        raise MCPToolError("invalid run_id")
    return run_id


def _validate_limit(value: Any) -> int:
    if isinstance(value, bool):
        raise MCPToolError("limit must be an integer")
    try:
        limit = int(value)
    except (TypeError, ValueError):
        raise MCPToolError("limit must be an integer") from None
    return max(1, min(200, limit))


class ResearchMCPHandlers:
    """Transport-independent MCP tool/resource/prompt handlers."""

    def __init__(
        self,
        run_store: RunStore | None = None,
        config: ResearchConfig | None = None,
        research_runner: Callable[..., dict[str, Any]] | None = None,
    ):
        self._store = run_store
        self._config = config
        self._runner = research_runner or run_advanced_research

    def _cfg(self) -> ResearchConfig:
        return self._config or ResearchConfig.from_env()

    def _run_store(self) -> RunStore:
        if self._store is not None:
            return self._store
        return RunStore(self._cfg().resolved_run_db())

    def start_research(
        self,
        topic: Any = None,
        depth: Any = None,
        follow_up: Any = "",
        provider: Any = None,
        model: Any = None,
        max_iterations: Any = None,
    ) -> dict[str, Any]:
        """Start a research task and return its run id and compact summary."""
        topic_text = _require_str(topic, "topic", MAX_TOPIC_CHARS)
        follow_text = _optional_str(follow_up, "follow_up", MAX_TOPIC_CHARS)
        cfg = self._cfg()
        if depth is not None:
            depth_text = str(depth).strip().lower()
            if depth_text not in SUPPORTED_DEPTHS:
                raise MCPToolError("depth must be one of quick, standard, deep")
            cfg = cfg.with_depth(depth_text)
        if provider is not None:
            provider_text = str(provider).strip().lower()
            if provider_text not in SUPPORTED_PROVIDERS:
                raise MCPToolError("unsupported provider")
            cfg = replace(cfg, provider=provider_text)
        if model is not None:
            model_text = _require_str(model, "model", MAX_MODEL_CHARS)
            if any(ch.isspace() for ch in model_text):
                raise MCPToolError("model must not contain whitespace")
            cfg = replace(cfg, llm_model=model_text)
        if max_iterations is not None:
            if isinstance(max_iterations, bool):
                raise MCPToolError("max_iterations must be an integer between 1 and 5")
            try:
                iterations = int(max_iterations)
            except (TypeError, ValueError):
                raise MCPToolError("max_iterations must be an integer between 1 and 5") from None
            if not 1 <= iterations <= 5:
                raise MCPToolError("max_iterations must be an integer between 1 and 5")
            cfg = replace(cfg, max_iterations=iterations)
        logger = StderrLogger()
        try:
            client = create_llm_client(cfg, logger=logger)
            state = self._runner(topic_text, follow_up=follow_text, config=cfg, logger=logger, client=client)
        except MCPToolError:
            raise
        except (LLMError, ValueError) as exc:
            raise MCPToolError(_safe_message(exc)) from exc
        except Exception as exc:
            logger.warning("research failed: " + _safe_message(exc))
            raise MCPToolError("research failed") from exc
        if not isinstance(state, dict):
            raise MCPToolError("research failed")
        report = str(state.get("report") or "")
        counts = state.get("verification_counts")
        summary = {
            "topic": str(state.get("topic") or topic_text),
            "iteration": state.get("iteration", 0),
            "sources": len(state.get("pages") or []),
            "report_chars": len(report),
            "memory_id": state.get("memory_id"),
            "verification_counts": counts if isinstance(counts, dict) else {},
            "run_id": str(state.get("run_id") or ""),
            "report_path": str(state.get("report_path") or ""),
        }
        run_id = str(state.get("run_id") or "").strip()
        if run_id:
            try:
                self._run_store().save_run(
                    run_id, state, status="completed" if report.strip() else "finished", summary=summary
                )
            except Exception as exc:  # noqa: BLE001 - best-effort persistence must not fail a completed run
                logger.warning("run persistence failed: " + _safe_message(exc))
        return {
            "run_id": run_id,
            "status": "completed" if report.strip() else "finished",
            "report_path": summary["report_path"],
            "sources": summary["sources"],
            "claims": len(state.get("verification") or []),
            "verification_counts": summary["verification_counts"],
            "report_chars": summary["report_chars"],
            "issues": list(state.get("issues") or [])[:20],
        }

    def get_research_status(self, run_id: Any = None) -> dict[str, Any]:
        """Return status and summary for one run."""
        record = self._run_store().get_run(_validate_run_id(run_id))
        if record is None:
            raise MCPToolError("run not found")
        return {
            "run_id": record["run_id"],
            "status": record["status"],
            "summary": record.get("summary") or {},
            "created_at": record.get("created_at"),
            "updated_at": record.get("updated_at"),
        }

    def _record_state(self, run_id: Any) -> dict[str, Any]:
        record = self._run_store().get_run(_validate_run_id(run_id))
        if record is None:
            raise MCPToolError("run not found")
        state = record.get("state") or {}
        return state if isinstance(state, dict) else {}

    def get_research_report(self, run_id: Any = None, format: Any = "markdown") -> dict[str, Any]:
        """Return the completed Markdown report for a run."""
        fmt = str(format or "markdown").strip().lower()
        if fmt != "markdown":
            raise MCPToolError("get_research_report supports markdown; use export_research_report for other formats")
        state = self._record_state(run_id)
        report = str(state.get("report") or "")
        if not report.strip():
            raise MCPToolError("report unavailable")
        return {
            "run_id": str(state.get("run_id") or _validate_run_id(run_id)),
            "format": "markdown",
            "content": report[:MAX_REPORT_CHARS],
            "truncated": len(report) > MAX_REPORT_CHARS,
        }

    def list_research_runs(self, limit: Any = 20) -> dict[str, Any]:
        """List recent research runs (bounded)."""
        runs = self._run_store().list_runs(_validate_limit(limit))
        public = []
        for run in runs:
            summary = run.get("summary") or {}
            public.append(
                {
                    "run_id": run["run_id"],
                    "status": run["status"],
                    "topic": str(summary.get("topic") or ""),
                    "created_at": run.get("created_at"),
                    "updated_at": run.get("updated_at"),
                }
            )
        return {"runs": public, "count": len(public)}

    def export_research_report(self, run_id: Any = None, format: Any = "markdown") -> dict[str, Any]:
        """Export a report as Markdown, PDF (base64), BibTeX, or RIS."""
        fmt = str(format or "markdown").strip().lower()
        if fmt not in EXPORT_FORMATS:
            raise MCPToolError("format must be one of markdown, pdf, bibtex, ris")
        state = self._record_state(run_id)
        rid = str(state.get("run_id") or _validate_run_id(run_id))
        report = str(state.get("report") or "")
        pages = list(state.get("pages") or [])
        if fmt == "markdown":
            if not report.strip():
                raise MCPToolError("report unavailable")
            return {"run_id": rid, "format": fmt, "content": report[:MAX_REPORT_CHARS]}
        if fmt in {"bibtex", "ris"}:
            if not pages:
                raise MCPToolError("report unavailable: no sources stored for this run")
            content = format_bibtex(pages) if fmt == "bibtex" else format_ris(pages)
            return {"run_id": rid, "format": fmt, "content": content}
        if not report.strip():
            raise MCPToolError("report unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.pdf"
            export_pdf(report, path, title=str(state.get("topic") or "Research Report")[:200])
            data = path.read_bytes()
        return {
            "run_id": rid,
            "format": "pdf",
            "content_base64": base64.b64encode(data).decode("ascii"),
            "encoding": "base64",
            "size_bytes": len(data),
        }

    def get_provider_capabilities(self) -> dict[str, Any]:
        """Return configured provider capabilities without secrets."""
        try:
            client = create_llm_client(self._cfg(), logger=StderrLogger())
        except (LLMError, ValueError) as exc:
            raise MCPToolError(_safe_message(exc)) from exc
        info = client.get_model_info()
        caps = client.get_capabilities()
        health = client.health_check(probe=False)
        return {
            "provider": info.provider,
            "model": info.model,
            "adapter": info.adapter,
            "execution_mode": info.execution_mode,
            "capabilities": asdict(caps),
            "health": {"ok": health.ok, "detail": health.detail, "probed": health.probed},
        }

    def dispatch_tool(self, name: str, arguments: dict[str, Any] | None) -> dict[str, Any]:
        args = arguments or {}
        if name == "start_research":
            return self.start_research(
                topic=args.get("topic"),
                depth=args.get("depth"),
                follow_up=args.get("follow_up", ""),
                provider=args.get("provider"),
                model=args.get("model"),
                max_iterations=args.get("max_iterations"),
            )
        if name == "get_research_status":
            return self.get_research_status(args.get("run_id"))
        if name == "get_research_report":
            return self.get_research_report(args.get("run_id"), args.get("format", "markdown"))
        if name == "list_research_runs":
            return self.list_research_runs(args.get("limit", 20))
        if name == "export_research_report":
            return self.export_research_report(args.get("run_id"), args.get("format", "markdown"))
        if name == "get_provider_capabilities":
            return self.get_provider_capabilities()
        raise MCPToolError("tool not found")

    def list_resources(self) -> list[dict[str, Any]]:
        return [
            {"uri": "research://runs", "name": "Research runs", "mimeType": "application/json"},
            {"uri": "research://configuration/status", "name": "Provider configuration status", "mimeType": "application/json"},
        ]

    def list_resource_templates(self) -> list[dict[str, Any]]:
        return [
            {"uriTemplate": "research://runs/{run_id}", "name": "Research run", "mimeType": "application/json"},
            {"uriTemplate": "research://runs/{run_id}/report", "name": "Research report", "mimeType": "text/markdown"},
        ]

    def read_resource(self, uri: Any) -> dict[str, Any]:
        uri_text = str(uri or "")
        if uri_text == "research://runs":
            return {"runs": self.list_research_runs(50)["runs"]}
        if uri_text == "research://configuration/status":
            return self.get_provider_capabilities()
        prefix = "research://runs/"
        if uri_text.startswith(prefix):
            rest = uri_text[len(prefix):]
            if rest.endswith("/report"):
                return self.get_research_report(rest[: -len("/report")])
            rid = _validate_run_id(rest)
            status = self.get_research_status(rid)
            state = self._record_state(rid)
            plan = state.get("plan")
            return dict(status, plan=plan if isinstance(plan, dict) else {})
        raise MCPToolError("resource not found")

    def list_prompts(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "deep_research",
                "description": "Plan and run a deep, evidence-backed research task.",
                "arguments": [{"name": "topic", "description": "Research topic", "required": True}],
            },
            {
                "name": "academic_literature_review",
                "description": "Review academic literature on a topic.",
                "arguments": [{"name": "topic", "description": "Research topic", "required": True}],
            },
            {
                "name": "fact_check",
                "description": "Fact-check a single claim against evidence.",
                "arguments": [{"name": "claim", "description": "Claim to verify", "required": True}],
            },
        ]

    def get_prompt(self, name: Any, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = arguments or {}
        prompt_name = str(name or "")
        if prompt_name == "deep_research":
            topic = _require_str(args.get("topic"), "topic", MAX_TOPIC_CHARS)
            text = (
                "Research the following topic in depth using the available research tools. "
                "Start with start_research at depth 'deep', then report the key findings with "
                "their evidence and note any conflicts or gaps:\n\n" + topic
            )
            description = "Deep research task for topic: " + topic
        elif prompt_name == "academic_literature_review":
            topic = _require_str(args.get("topic"), "topic", MAX_TOPIC_CHARS)
            text = (
                "Review the academic literature on the following topic. Use start_research and "
                "emphasize peer-reviewed and primary sources, exact quoted evidence, and recency. "
                "Note disagreements between sources:\n\n" + topic
            )
            description = "Academic literature review for topic: " + topic
        elif prompt_name == "fact_check":
            claim = _require_str(args.get("claim"), "claim", MAX_TOPIC_CHARS)
            text = (
                "Fact-check the following claim against evidence. Use the research tools, "
                "quote supporting and contradicting passages exactly, and state a clear verdict "
                "with uncertainty where evidence is insufficient:\n\n" + claim
            )
            description = "Fact-check task for claim: " + claim
        else:
            raise MCPToolError("prompt not found")
        return {
            "description": description,
            "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
        }


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "start_research",
        "description": "Start a research task and return its run id and compact summary.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "topic": {"type": "string"},
                "depth": {"type": "string", "enum": ["quick", "standard", "deep"]},
                "follow_up": {"type": "string"},
                "provider": {"type": "string", "enum": ["9router", "openai_compatible", "ollama", "anthropic", "gemini"]},
                "model": {"type": "string"},
                "max_iterations": {"type": "integer"},
            },
            "required": ["topic"],
        },
    },
    {
        "name": "get_research_status",
        "description": "Get status and summary for a research run.",
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": {"type": "string"}},
            "required": ["run_id"],
        },
    },
    {
        "name": "get_research_report",
        "description": "Get the completed Markdown report for a run.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "format": {"type": "string", "enum": ["markdown"]},
            },
            "required": ["run_id"],
        },
    },
    {
        "name": "list_research_runs",
        "description": "List recent research runs, newest first (bounded).",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer"}},
        },
    },
    {
        "name": "export_research_report",
        "description": "Export a report as Markdown, BibTeX, RIS, or PDF (base64).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "format": {"type": "string", "enum": ["markdown", "pdf", "bibtex", "ris"]},
            },
            "required": ["run_id"],
        },
    },
    {
        "name": "get_provider_capabilities",
        "description": "Return configured provider capabilities without secrets.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _write_line(outstream: Any, payload: dict[str, Any]) -> None:
    line = json.dumps(payload, ensure_ascii=False) + "\n"
    try:
        outstream.write(line.encode("utf-8"))
    except TypeError:
        outstream.write(line)
    outstream.flush()


def serve_stdio(
    handlers: ResearchMCPHandlers | None = None,
    instream: Any = None,
    outstream: Any = None,
) -> None:
    """Minimal stdio JSON-RPC MCP transport (fallback when FastMCP is absent)."""
    handlers = handlers or ResearchMCPHandlers()
    source = instream if instream is not None else sys.stdin.buffer
    sink = outstream if outstream is not None else sys.stdout.buffer
    for raw_line in source:
        if isinstance(raw_line, bytes):
            line = raw_line.decode("utf-8", "replace").strip()
        else:
            line = str(raw_line).strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            _write_line(sink, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
            continue
        if not isinstance(request, dict):
            continue
        method = request.get("method")
        if method is None:
            continue
        request_id = request.get("id")
        params = request.get("params") or {}
        if not isinstance(params, dict):
            params = {}
        if "id" not in request:
            continue
        try:
            if method == "initialize":
                requested_version = str(params.get("protocolVersion") or "")
                negotiated_version = (
                    requested_version
                    if requested_version in SUPPORTED_PROTOCOL_VERSIONS
                    else DEFAULT_PROTOCOL_VERSION
                )
                result = {
                    "protocolVersion": negotiated_version,
                    "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOL_DEFINITIONS}
            elif method == "tools/call":
                tool_name = str(params.get("name") or "")
                arguments = params.get("arguments") or {}
                if not isinstance(arguments, dict):
                    arguments = {}
                try:
                    tool_result = handlers.dispatch_tool(tool_name, arguments)
                    result = {
                        "content": [{"type": "text", "text": json.dumps(tool_result, ensure_ascii=False)}],
                        "isError": False,
                    }
                except MCPToolError as exc:
                    result = {
                        "content": [{"type": "text", "text": _safe_message(exc)}],
                        "isError": True,
                    }
            elif method == "resources/list":
                result = {"resources": handlers.list_resources()}
            elif method == "resources/templates/list":
                result = {"resourceTemplates": handlers.list_resource_templates()}
            elif method == "resources/read":
                uri = str(params.get("uri") or "")
                resource = handlers.read_resource(uri)
                if uri.endswith("/report"):
                    text = str(resource.get("content") or "")
                    mime = "text/markdown"
                else:
                    text = json.dumps(resource, ensure_ascii=False)
                    mime = "application/json"
                result = {"contents": [{"uri": uri, "mimeType": mime, "text": text}]}
            elif method == "prompts/list":
                result = {"prompts": handlers.list_prompts()}
            elif method == "prompts/get":
                result = handlers.get_prompt(params.get("name"), params.get("arguments") or {})
            else:
                _write_line(
                    sink,
                    {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "method not found"}},
                )
                continue
        except MCPToolError as exc:
            _write_line(
                sink,
                {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32000, "message": _safe_message(exc)}},
            )
            continue
        except Exception as exc:  # noqa: BLE001 - transport boundary sanitizes unexpected failures
            print("[mcp] internal error: " + _safe_message(exc), file=sys.stderr, flush=True)
            _write_line(
                sink,
                {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32603, "message": "internal error"}},
            )
            continue
        _write_line(sink, {"jsonrpc": "2.0", "id": request_id, "result": result})


def build_fastmcp_server(handlers: ResearchMCPHandlers) -> Any | None:
    """Build a FastMCP server when the official SDK is installed, else None."""
    try:
        from mcp.server.fastmcp import FastMCP
    except Exception:  # noqa: BLE001 - SDK absence selects the stdio fallback transport
        return None
    try:
        server = FastMCP(SERVER_NAME)

        @server.tool()
        def start_research(
            topic: str,
            depth: str | None = None,
            follow_up: str = "",
            provider: str | None = None,
            model: str | None = None,
            max_iterations: int | None = None,
        ) -> dict[str, Any]:
            """Start a research task and return its run id and compact summary."""
            return handlers.start_research(topic, depth, follow_up, provider, model, max_iterations)

        @server.tool()
        def get_research_status(run_id: str) -> dict[str, Any]:
            """Get status and summary for a research run."""
            return handlers.get_research_status(run_id)

        @server.tool()
        def get_research_report(run_id: str, format: str = "markdown") -> dict[str, Any]:
            """Get the completed Markdown report for a run."""
            return handlers.get_research_report(run_id, format)

        @server.tool()
        def list_research_runs(limit: int = 20) -> dict[str, Any]:
            """List recent research runs, newest first (bounded)."""
            return handlers.list_research_runs(limit)

        @server.tool()
        def export_research_report(run_id: str, format: str = "markdown") -> dict[str, Any]:
            """Export a report as Markdown, PDF (base64), BibTeX, or RIS."""
            return handlers.export_research_report(run_id, format)

        @server.tool()
        def get_provider_capabilities() -> dict[str, Any]:
            """Return configured provider capabilities without secrets."""
            return handlers.get_provider_capabilities()

        @server.resource("research://runs")
        def runs_resource() -> str:
            return json.dumps(handlers.read_resource("research://runs"), ensure_ascii=False)

        @server.resource("research://configuration/status")
        def configuration_resource() -> str:
            return json.dumps(handlers.read_resource("research://configuration/status"), ensure_ascii=False)

        @server.resource("research://runs/{run_id}")
        def run_resource(run_id: str) -> str:
            return json.dumps(handlers.read_resource("research://runs/" + run_id), ensure_ascii=False)

        @server.resource("research://runs/{run_id}/report")
        def report_resource(run_id: str) -> str:
            return str(handlers.get_research_report(run_id)["content"])

        @server.prompt()
        def deep_research(topic: str) -> str:
            """Deep research task for a topic."""
            return str(handlers.get_prompt("deep_research", {"topic": topic})["messages"][0]["content"]["text"])

        @server.prompt()
        def academic_literature_review(topic: str) -> str:
            """Academic literature review for a topic."""
            return str(
                handlers.get_prompt("academic_literature_review", {"topic": topic})["messages"][0]["content"]["text"]
            )

        @server.prompt()
        def fact_check(claim: str) -> str:
            """Fact-check a claim against evidence."""
            return str(handlers.get_prompt("fact_check", {"claim": claim})["messages"][0]["content"]["text"])

        return server
    except Exception as exc:  # noqa: BLE001 - any SDK setup failure selects the stdio fallback
        print("[mcp] FastMCP setup failed (" + _safe_message(exc) + "); using stdio fallback", file=sys.stderr, flush=True)
        return None


def main() -> int:
    handlers = ResearchMCPHandlers()
    server = build_fastmcp_server(handlers)
    if server is not None:
        try:
            server.run(transport="stdio")
            return 0
        except Exception as exc:  # noqa: BLE001 - transport failure falls back to stdio JSON-RPC
            print("[mcp] FastMCP transport failed (" + _safe_message(exc) + "); using stdio fallback", file=sys.stderr, flush=True)
    serve_stdio(handlers)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
