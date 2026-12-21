"""Phase 5 MCP server tests (mocked; no SDK, network, or live host required)."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import mcp_server
from llm_adapter import LLMError
from mcp_server import MCPToolError, ResearchMCPHandlers, build_fastmcp_server, serve_stdio
from research_config import ResearchConfig
from run_store import RunStore


def _fake_state(run_id="run-test-1", topic="Test topic"):
    return {
        "run_id": run_id,
        "topic": topic,
        "report": "# Report\n\nBody text.",
        "pages": [
            {
                "title": "Example Paper",
                "url": "https://example.com/paper",
                "domain": "example.com",
                "year": 2024,
                "authors": ["A U Thor"],
                "venue": "Journal of Examples",
            }
        ],
        "verification": [{"id": 1, "status": "Verified"}],
        "verification_counts": {"Verified": 1},
        "report_path": "/tmp/report.md",
        "issues": [],
        "plan": {"queries": ["query one"]},
    }


class HandlerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = RunStore(Path(self.tmp.name) / "runs.sqlite")
        self.runner_calls = []

        def fake_runner(topic, follow_up="", config=None, logger=None, client=None, **kwargs):
            self.runner_calls.append(
                {"topic": topic, "follow_up": follow_up, "config": config, "client": client}
            )
            return _fake_state(topic=topic)

        self.handlers = ResearchMCPHandlers(
            run_store=self.store,
            config=ResearchConfig.from_env({}),
            research_runner=fake_runner,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def seed(self, run_id="run-test-1", state=None, summary=None):
        self.store.save_run(
            run_id,
            state if state is not None else _fake_state(run_id),
            status="completed",
            summary=summary if summary is not None else {"topic": "Test topic"},
        )

    def test_start_research_success_persists_and_returns_summary(self) -> None:
        result = self.handlers.start_research("  Test topic  ", depth="quick")
        self.assertEqual(result["run_id"], "run-test-1")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["sources"], 1)
        self.assertEqual(result["claims"], 1)
        self.assertEqual(self.runner_calls[0]["topic"], "Test topic")
        record = self.store.get_run("run-test-1")
        self.assertIsNotNone(record)
        self.assertEqual(record["status"], "completed")

    def test_start_validation_errors(self) -> None:
        with self.assertRaises(MCPToolError):
            self.handlers.start_research("")
        with self.assertRaises(MCPToolError):
            self.handlers.start_research("x" * 2001)
        with self.assertRaises(MCPToolError):
            self.handlers.start_research("Topic", depth="banana")
        with self.assertRaises(MCPToolError):
            self.handlers.start_research("Topic", provider="nope")
        with self.assertRaises(MCPToolError):
            self.handlers.start_research("Topic", model="has space")
        with self.assertRaises(MCPToolError):
            self.handlers.start_research("Topic", max_iterations=99)
        with self.assertRaises(MCPToolError):
            self.handlers.start_research("Topic", max_iterations=True)
        self.assertEqual(self.runner_calls, [])

    def test_start_runner_errors_are_sanitized(self) -> None:
        def failing(topic, **kwargs):
            raise LLMError("provider authentication failed (HTTP 401)")

        handlers = ResearchMCPHandlers(run_store=self.store, research_runner=failing)
        with self.assertRaises(MCPToolError) as caught:
            handlers.start_research("Topic")
        self.assertIn("authentication failed", str(caught.exception))

        def exploding(topic, **kwargs):
            raise RuntimeError("boom SECRET-VALUE")

        handlers = ResearchMCPHandlers(run_store=self.store, research_runner=exploding)
        with self.assertRaises(MCPToolError) as caught:
            handlers.start_research("Topic")
        self.assertEqual(str(caught.exception), "research failed")
        self.assertNotIn("SECRET-VALUE", str(caught.exception))

    def test_status_unknown_and_invalid_id(self) -> None:
        self.seed()
        status = self.handlers.get_research_status("run-test-1")
        self.assertEqual(status["status"], "completed")
        with self.assertRaises(MCPToolError):
            self.handlers.get_research_status("missing-run")
        with self.assertRaises(MCPToolError):
            self.handlers.get_research_status("../etc/passwd")

    def test_report_retrieval_and_unavailable(self) -> None:
        self.seed()
        report = self.handlers.get_research_report("run-test-1")
        self.assertIn("Body text.", report["content"])
        self.assertFalse(report["truncated"])
        self.seed("run-empty", state={"run_id": "run-empty", "topic": "T", "pages": []})
        with self.assertRaises(MCPToolError):
            self.handlers.get_research_report("run-empty")
        with self.assertRaises(MCPToolError):
            self.handlers.get_research_report("run-test-1", format="pdf")

    def test_list_runs_bounded_and_no_secret_fields(self) -> None:
        self.seed("run-a", summary={"topic": "Alpha", "api_key": "SECRET"})
        self.seed("run-b", summary={"topic": "Beta"})
        result = self.handlers.list_research_runs(10)
        self.assertEqual(result["count"], 2)
        self.assertNotIn("SECRET", json.dumps(result))
        limited = self.handlers.list_research_runs(1)
        self.assertEqual(limited["count"], 1)
        with self.assertRaises(MCPToolError):
            self.handlers.list_research_runs("not-a-number")

    def test_export_markdown_bibtex_ris(self) -> None:
        self.seed()
        md = self.handlers.export_research_report("run-test-1", "markdown")
        self.assertIn("Body text.", md["content"])
        bib = self.handlers.export_research_report("run-test-1", "bibtex")
        self.assertIn("Example Paper", bib["content"])
        ris = self.handlers.export_research_report("run-test-1", "ris")
        self.assertIn("Example Paper", ris["content"])
        with self.assertRaises(MCPToolError):
            self.handlers.export_research_report("run-test-1", "docx")

    def test_export_pdf_base64_with_mocked_exporter(self) -> None:
        self.seed()

        def fake_export(markdown, path, *, title="Research Report"):
            Path(path).write_bytes(b"%PDF-fake")
            return str(path)

        with mock.patch.object(mcp_server, "export_pdf", fake_export):
            result = self.handlers.export_research_report("run-test-1", "pdf")
        import base64

        self.assertTrue(base64.b64decode(result["content_base64"]).startswith(b"%PDF-fake"))
        self.assertEqual(result["size_bytes"], len(b"%PDF-fake"))

    def test_export_bibtex_without_pages_fails(self) -> None:
        self.seed("run-nopages", state={"run_id": "run-nopages", "topic": "T", "report": "# R", "pages": []})
        with self.assertRaises(MCPToolError):
            self.handlers.export_research_report("run-nopages", "bibtex")

    def test_provider_capabilities_no_secrets(self) -> None:
        result = self.handlers.get_provider_capabilities()
        self.assertEqual(result["provider"], "9router")
        self.assertIn("capabilities", result)
        self.assertNotIn("api_key", json.dumps(result).lower())
        cfg = ResearchConfig.from_env(
            {"RESEARCH_LLM_PROVIDER": "anthropic", "RESEARCH_LLM_MODEL": "env-claude"}
        )
        handlers = ResearchMCPHandlers(run_store=self.store, config=cfg)
        with mock.patch.dict("os.environ", {}, clear=True):
            result = handlers.get_provider_capabilities()
        self.assertEqual(result["provider"], "anthropic")
        self.assertFalse(result["health"]["ok"])
        self.assertNotIn("sk-", json.dumps(result))

    def test_resources(self) -> None:
        self.seed()
        runs = self.handlers.read_resource("research://runs")
        self.assertEqual(runs["runs"][0]["run_id"], "run-test-1")
        detail = self.handlers.read_resource("research://runs/run-test-1")
        self.assertEqual(detail["status"], "completed")
        self.assertEqual(detail["plan"]["queries"], ["query one"])
        report = self.handlers.read_resource("research://runs/run-test-1/report")
        self.assertIn("Body text.", report["content"])
        config_status = self.handlers.read_resource("research://configuration/status")
        self.assertEqual(config_status["provider"], "9router")
        with self.assertRaises(MCPToolError):
            self.handlers.read_resource("research://unknown")
        with self.assertRaises(MCPToolError):
            self.handlers.read_resource("research://runs/../secret")

    def test_prompts(self) -> None:
        deep = self.handlers.get_prompt("deep_research", {"topic": "Quantum sensors"})
        self.assertIn("Quantum sensors", deep["messages"][0]["content"]["text"])
        review = self.handlers.get_prompt("academic_literature_review", {"topic": "Graph neural nets"})
        self.assertIn("Graph neural nets", review["messages"][0]["content"]["text"])
        check = self.handlers.get_prompt("fact_check", {"claim": "The sky is blue"})
        self.assertIn("The sky is blue", check["messages"][0]["content"]["text"])
        with self.assertRaises(MCPToolError):
            self.handlers.get_prompt("deep_research", {})
        with self.assertRaises(MCPToolError):
            self.handlers.get_prompt("nope", {"topic": "x"})


class RunStoreListTests(unittest.TestCase):
    def test_list_runs_limit_and_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RunStore(Path(tmp) / "runs.sqlite")
            for run_id in ("run-1", "run-2", "run-3"):
                store.save_run(run_id, {"run_id": run_id, "topic": "T"}, status="completed", summary={"topic": "T"})
            self.assertEqual(len(store.list_runs(2)), 2)
            self.assertEqual(len(store.list_runs(50)), 3)
            self.assertEqual(store.list_runs(50)[0]["run_id"], "run-3")


class StdioTransportTests(unittest.TestCase):
    def test_stdio_round_trip_stdout_is_protocol_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RunStore(Path(tmp) / "runs.sqlite")
            store.save_run(
                "run-test-1", _fake_state(), status="completed", summary={"topic": "Test topic"}
            )
            handlers = ResearchMCPHandlers(run_store=store)

            def fake_runner(topic, **kwargs):
                return _fake_state(topic=topic)

            handlers._runner = fake_runner
            requests = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "ping"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "list_research_runs", "arguments": {"limit": 5}},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {"name": "get_research_status", "arguments": {"run_id": "missing"}},
                },
                {"jsonrpc": "2.0", "id": 6, "method": "resources/list"},
                {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "resources/read",
                    "params": {"uri": "research://runs/run-test-1/report"},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 8,
                    "method": "prompts/get",
                    "params": {"name": "fact_check", "arguments": {"claim": "Water is wet"}},
                },
                {"jsonrpc": "2.0", "id": 9, "method": "bogus/method"},
            ]
            incoming = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\nnot-json\n")
            outgoing = io.StringIO()
            serve_stdio(handlers, instream=incoming, outstream=outgoing)
            lines = [line for line in outgoing.getvalue().splitlines() if line.strip()]
            parsed = [json.loads(line) for line in lines]
            ids = [entry.get("id") for entry in parsed]
            self.assertEqual(ids, [1, 2, 3, 4, 5, 6, 7, 8, 9, None])
            by_id = {entry.get("id"): entry for entry in parsed if entry.get("id") is not None}
            self.assertEqual(by_id[1]["result"]["serverInfo"]["name"], "Researchly")
            tool_names = [tool["name"] for tool in by_id[3]["result"]["tools"]]
            self.assertIn("start_research", tool_names)
            self.assertIn("export_research_report", tool_names)
            list_result = json.loads(by_id[4]["result"]["content"][0]["text"])
            self.assertEqual(list_result["count"], 1)
            self.assertFalse(by_id[4]["result"]["isError"])
            self.assertTrue(by_id[5]["result"]["isError"])
            self.assertIn("Body text.", by_id[7]["result"]["contents"][0]["text"])
            self.assertEqual(by_id[9]["error"]["code"], -32601)


    def test_protocol_version_negotiation(self) -> None:
        handlers = ResearchMCPHandlers(run_store=RunStore(":memory:") if False else None)
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}},
            {"jsonrpc": "2.0", "id": 3, "method": "initialize", "params": {}},
        ]
        incoming = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
        outgoing = io.StringIO()
        serve_stdio(handlers, instream=incoming, outstream=outgoing)
        parsed = [json.loads(line) for line in outgoing.getvalue().splitlines() if line.strip()]
        by_id = {entry["id"]: entry for entry in parsed}
        self.assertEqual(by_id[1]["result"]["protocolVersion"], "2024-11-05")
        self.assertEqual(by_id[2]["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(by_id[3]["result"]["protocolVersion"], "2025-11-25")

    def test_resources_list_vs_templates_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RunStore(Path(tmp) / "runs.sqlite")
            store.save_run(
                "run-test-1", _fake_state(), status="completed", summary={"topic": "Test topic"}
            )
            handlers = ResearchMCPHandlers(run_store=store)
            requests = [
                {"jsonrpc": "2.0", "id": 1, "method": "resources/list"},
                {"jsonrpc": "2.0", "id": 2, "method": "resources/templates/list"},
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "resources/read",
                    "params": {"uri": "research://runs/run-test-1"},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "resources/read",
                    "params": {"uri": "research://runs/run-test-1/report"},
                },
            ]
            incoming = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
            outgoing = io.StringIO()
            serve_stdio(handlers, instream=incoming, outstream=outgoing)
            parsed = [json.loads(line) for line in outgoing.getvalue().splitlines() if line.strip()]
            by_id = {entry["id"]: entry for entry in parsed}
            uris = [r["uri"] for r in by_id[1]["result"]["resources"]]
            self.assertEqual(uris, ["research://runs", "research://configuration/status"])
            self.assertTrue(all("{" not in uri for uri in uris))
            templates = [t["uriTemplate"] for t in by_id[2]["result"]["resourceTemplates"]]
            self.assertIn("research://runs/{run_id}", templates)
            self.assertIn("research://runs/{run_id}/report", templates)
            detail = json.loads(by_id[3]["result"]["contents"][0]["text"])
            self.assertEqual(detail["plan"]["queries"], ["query one"])
            self.assertIn("Body text.", by_id[4]["result"]["contents"][0]["text"])
            self.assertEqual(by_id[4]["result"]["contents"][0]["mimeType"], "text/markdown")

    def test_write_line_to_binary_sink(self) -> None:
        import io as _io

        from mcp_server import _write_line

        sink = _io.BytesIO()
        _write_line(sink, {"jsonrpc": "2.0", "id": 1, "result": {"ok": True}})
        parsed = json.loads(sink.getvalue().decode("utf-8"))
        self.assertEqual(parsed["id"], 1)
        self.assertTrue(parsed["result"]["ok"])

    def test_fastmcp_absent_returns_none(self) -> None:
        server = build_fastmcp_server(ResearchMCPHandlers())
        if server is None:
            self.assertIsNone(server)
        else:
            self.assertTrue(hasattr(server, "run"))


if __name__ == "__main__":
    unittest.main()
