"""Tests for the local n8n bridge helper functions and health endpoint."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import n8n_bridge
from memory import ResearchMemory
from n8n_bridge import (
    BridgeHandler,
    BridgeServer,
    _advanced_config,
    compact_prior,
    require_topic,
    run_followup,
    run_recall,
)


class NullLogger:
    def info(self, message: str) -> None:
        return

    def warning(self, message: str) -> None:
        return


class BridgeHelperTests(unittest.TestCase):
    def test_compact_prior_strips_report_and_sources(self) -> None:
        rows = [
            {
                "id": 3,
                "topic": "MCP",
                "report": "long report text",
                "sources": [{"url": "https://example.com"}],
                "created_at": "2026-12-20T00:00:00+00:00",
                "score": 9.0,
            }
        ]
        compact = compact_prior(rows)
        self.assertEqual(
            compact,
            [
                {
                    "id": 3,
                    "topic": "MCP",
                    "created_at": "2026-12-20T00:00:00+00:00",
                    "score": 9.0,
                }
            ],
        )

    def test_require_topic(self) -> None:
        self.assertEqual(require_topic({"topic": "  MCP  "}), "MCP")
        with self.assertRaises(ValueError):
            require_topic({})
        with self.assertRaises(ValueError):
            require_topic({"topic": "   "})

    def test_run_recall_uses_sqlite_memory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            memory = ResearchMemory(Path(tmp) / "memory.sqlite")
            memory.save(
                "Model Context Protocol",
                "MCP is an open standard for AI context exchange. MCP security uses consent.",
            )
            state = run_recall(
                {"topic": "MCP security", "memory_db": str(memory.path)},
                logger=NullLogger(),
            )
        self.assertEqual(state["prior"][0]["topic"], "Model Context Protocol")
        self.assertIn("Previous topic: Model Context Protocol", state["memory_context"])

    def test_run_followup_without_question_is_noop(self) -> None:
        state = run_followup({"topic": "MCP", "follow_up": ""}, logger=NullLogger())
        self.assertEqual(state["follow_up_answer"], "")

    def test_health_endpoint(self) -> None:
        server = BridgeServer(("127.0.0.1", 0), BridgeHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as response:
                data = json.load(response)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        self.assertEqual(data["status"], "ok")
        self.assertIn("/api/verify-save", data["routes"])
        self.assertIn("/api/followup", data["routes"])
        self.assertIn("/api/advanced/start", data["routes"])
        self.assertIn("/api/advanced/run", data["routes"])

    def test_advanced_config_overrides(self) -> None:
        cfg = _advanced_config(
            {"memory_db": "/tmp/x.sqlite", "reports_dir": "/tmp/out", "max_iterations": 99}
        )
        self.assertEqual(cfg.memory_db, "/tmp/x.sqlite")
        self.assertEqual(cfg.reports_dir, "/tmp/out")
        self.assertEqual(cfg.max_iterations, 5)

    def test_advanced_run_route(self) -> None:
        server = BridgeServer(("127.0.0.1", 0), BridgeHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            body = json.dumps({"topic": "MCP protocol", "follow_up": "Why?"}).encode("utf-8")
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/advanced/run",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with (
                mock.patch.object(
                    n8n_bridge,
                    "run_advanced_research",
                    return_value={"topic": "MCP protocol", "report": "ok", "follow_up_answer": "answer"},
                ) as patched,
                urllib.request.urlopen(request, timeout=5) as response,
            ):
                data = json.load(response)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        self.assertEqual(data["step_ok"], "/api/advanced/run")
        self.assertEqual(data["topic"], "MCP protocol")
        self.assertEqual(patched.call_args.kwargs["follow_up"], "Why?")

    def test_advanced_route_requires_topic(self) -> None:
        server = BridgeServer(("127.0.0.1", 0), BridgeHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/advanced/start",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(request, timeout=5)
            data = json.load(ctx.exception)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        self.assertEqual(ctx.exception.code, 500)
        self.assertEqual(data["step_failed"], "/api/advanced/start")
        self.assertIn("topic", data["error"])


if __name__ == "__main__":
    unittest.main()
