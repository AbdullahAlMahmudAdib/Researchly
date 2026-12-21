"""Phase 2 hardening tests: idempotent save/follow-up, approval state machine, auth."""
from __future__ import annotations

import http.client
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
TESTS = Path(__file__).resolve().parent
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

from test_upgrades import FakeBrowser, FakeClient, NullLogger

from advanced_research import (
    followup_state,
    resume_research,
    save_state,
    start_research,
)
from memory import ResearchMemory
from n8n_bridge import (
    LOGGER,
    BridgeHandler,
    BridgeServer,
    _adv_approve,
    _adv_resume,
    _adv_save,
)
from research_config import ResearchConfig
from research_state import new_state
from run_store import RunStore


def _request(url: str, payload: dict | None = None, token: str | None = None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(
        url, data=data, headers=headers, method="POST" if payload is not None else "GET"
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode())


def _save_state(tmp: str, run_id: str = "run-save-1") -> dict:
    return {
        "topic": "MCP protocol",
        "run_id": run_id,
        "report": "# Report\n\nVerified text\n",
        "pages": [
            {
                "title": "Spec",
                "url": "https://example.org/spec",
                "text": "text",
                "published_date": "2024-01-01",
                "source_type": "primary",
            }
        ],
        "memory_db": str(Path(tmp) / "memory.sqlite"),
        "reports_dir": str(Path(tmp) / "reports"),
        "run_db": str(Path(tmp) / "runs.sqlite"),
    }


class IdempotentSaveTests(unittest.TestCase):
    def test_save_three_times_produces_one_of_everything(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            payload = _save_state(tmp)
            with mock.patch.dict(os.environ, {"RESEARCH_RUN_DB": payload["run_db"]}, clear=False):
                for _ in range(3):
                    result = _adv_save(dict(payload), logger=NullLogger())
            memory = ResearchMemory(payload["memory_db"])
            self.assertEqual(memory.count(), 1)
            with sqlite3.connect(payload["run_db"]) as conn:
                runs = conn.execute("SELECT COUNT(*), MIN(status) FROM runs").fetchone()
            self.assertEqual(runs[0], 1)
            self.assertEqual(runs[1], "saved")
            reports = list((Path(tmp) / "reports").glob("*.md"))
            self.assertEqual(len(reports), 1)
            self.assertEqual(result["memory_id"], memory.find_exact_topic("MCP protocol")["id"])
            store = RunStore(payload["run_db"])
            self.assertEqual(store.get_run(payload["run_id"])["state"]["run_id"], payload["run_id"])

    def test_timeout_then_retry_over_http(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            payload = _save_state(tmp, run_id="run-timeout-1")
            state = {"fail_first": True}

            class FlakyHandler(BridgeHandler):
                def do_POST(self) -> None:
                    if (
                        state["fail_first"]
                        and self.path.split("?", 1)[0].rstrip("/") == "/api/advanced/save"
                    ):
                        state["fail_first"] = False
                        length = int(self.headers.get("Content-Length", "0"))
                        raw = self.rfile.read(length) if length > 0 else b"{}"
                        _adv_save(dict(json.loads(raw.decode("utf-8"))), LOGGER)
                        self.close_connection = True
                        return
                    super().do_POST()

            server = BridgeServer(("127.0.0.1", 0), FlakyHandler, ("127.0.0.1/32",))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            port = server.server_address[1]
            try:
                with mock.patch.dict(
                    os.environ,
                    {"RESEARCH_RUN_DB": payload["run_db"], "RESEARCH_BRIDGE_TOKEN": ""},
                    clear=False,
                ):
                    with self.assertRaises(
                        (http.client.RemoteDisconnected, urllib.error.URLError, ConnectionError)
                    ):
                        _request(f"http://127.0.0.1:{port}/api/advanced/save", payload)
                    memory = ResearchMemory(payload["memory_db"])
                    self.assertEqual(memory.count(), 1)
                    status, body = _request(
                        f"http://127.0.0.1:{port}/api/advanced/save", payload
                    )
                    self.assertEqual(status, 200)
                    self.assertEqual(body["memory_id"], memory.find_exact_topic("MCP protocol")["id"])
                    self.assertEqual(memory.count(), 1)
                    with sqlite3.connect(payload["run_db"]) as conn:
                        self.assertEqual(conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 1)
                    self.assertEqual(
                        len(list((Path(tmp) / "reports").glob("*.md"))), 1
                    )
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


class FollowupIdempotencyTests(unittest.TestCase):
    def test_same_run_and_followup_id_does_not_duplicate_or_recall_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ResearchConfig(
                memory_db=str(Path(tmp) / "memory.sqlite"),
                reports_dir=str(Path(tmp) / "reports"),
                run_db=str(Path(tmp) / "runs.sqlite"),
            )
            state = new_state("MCP protocol", config=cfg)
            state["run_id"] = "run-followup-1"
            state["report"] = "# Report\n\nVerified text\n"
            state["pages"] = [
                {"title": "Spec", "url": "https://example.org/spec", "text": "MCP uses JSON-RPC."}
            ]
            state = save_state(state, cfg, logger=NullLogger())
            state["follow_up"] = "What transport does MCP use?"
            state["follow_up_id"] = "f-1"
            calls = {"n": 0}

            def fake_answer(*args, **kwargs):
                calls["n"] += 1
                return f"answer {calls['n']}"

            with mock.patch("advanced_research.answer_follow_up", side_effect=fake_answer):
                first = followup_state(FakeClient(), dict(state), cfg, logger=NullLogger())
                second = followup_state(FakeClient(), dict(state), cfg, logger=NullLogger())
            self.assertEqual(first["follow_up_answer"], "answer 1")
            self.assertEqual(second["follow_up_answer"], "answer 1")
            self.assertEqual(calls["n"], 1)
            memory = ResearchMemory(cfg.memory_db)
            stored = memory.followups(int(state["memory_id"]))
            self.assertEqual(len(stored), 1)
            self.assertEqual(stored[0]["follow_up_id"], "f-1")


class ApprovalResumeTests(unittest.TestCase):
    def _cfg(self, tmp: str) -> ResearchConfig:
        return ResearchConfig(
            max_iterations=1,
            max_sources=2,
            min_sources=1,
            max_claims=5,
            require_corroboration=False,
            max_critique_rounds=0,
            max_wall_seconds=60,
            max_total_tokens=100000,
            memory_db=str(Path(tmp) / "memory.sqlite"),
            reports_dir=str(Path(tmp) / "reports"),
            cache_dir=str(Path(tmp) / "cache"),
            run_db=str(Path(tmp) / "runs.sqlite"),
        )

    def _paused_state(self, tmp: str, run_id: str = "approval-run-1") -> dict:
        cfg = self._cfg(tmp)
        state = new_state("MCP protocol", config=cfg)
        state["run_id"] = run_id
        state["require_human_approval"] = True
        state["approved"] = False
        state["no_memory"] = True
        state = start_research(FakeClient(), state, cfg, logger=NullLogger())
        store = RunStore(cfg.run_db)
        store.save_run(run_id, state, status="pending_approval", summary={"topic": state["topic"]})
        return state

    def test_start_pauses_and_approve_edits_then_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = self._paused_state(tmp)
            self.assertTrue(state["paused"])
            self.assertEqual(state["approval_status"], "pending")
            self.assertIn("approval_expires_at", state)
            with mock.patch.dict(os.environ, {"RESEARCH_RUN_DB": self._cfg(tmp).run_db}):
                approved = _adv_approve(
                    {
                        "run_id": state["run_id"],
                        "decision": "approve",
                        "edited_queries": ["mcp edited query", "mcp second"],
                        "edited_subquestions": "What is MCP?\nWho maintains MCP?",
                        "resume": False,
                    },
                    logger=NullLogger(),
                )
                self.assertTrue(approved["approved"])
                self.assertEqual(approved["approval_status"], "approved")
                self.assertEqual(approved["plan"]["queries"], ["mcp edited query", "mcp second"])
                self.assertEqual(approved["pending_queries"], ["mcp edited query", "mcp second"])
                self.assertEqual(
                    approved["plan"]["subquestions"], ["What is MCP?", "Who maintains MCP?"]
                )
                self.assertEqual(len(approved["coverage_map"]), 2)
                again = _adv_approve(
                    {"run_id": state["run_id"], "decision": "approve", "resume": False},
                    logger=NullLogger(),
                )
                self.assertEqual(again["plan"]["queries"], ["mcp edited query", "mcp second"])
                store = RunStore(self._cfg(tmp).run_db)
                self.assertEqual(store.get_run(state["run_id"])["status"], "approved")

    def test_reject_ends_cleanly_and_double_reject_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = self._paused_state(tmp, "approval-run-reject")
            cfg = self._cfg(tmp)
            with mock.patch.dict(os.environ, {"RESEARCH_RUN_DB": cfg.run_db}):
                rejected = _adv_approve(
                    {"run_id": state["run_id"], "decision": "reject"}, logger=NullLogger()
                )
                again = _adv_approve(
                    {"run_id": state["run_id"], "decision": "reject"}, logger=NullLogger()
                )
            self.assertTrue(rejected["rejected"])
            self.assertFalse(rejected["approved"])
            self.assertEqual(rejected["approval_status"], "rejected")
            self.assertEqual(again["approval_status"], "rejected")
            self.assertEqual(RunStore(cfg.run_db).get_run(state["run_id"])["status"], "rejected")
            with self.assertRaises(ValueError):
                resume_research(FakeClient(), rejected, cfg, logger=NullLogger())

    def test_approval_expiry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)
            state = self._paused_state(tmp, "approval-run-expire")
            state["approval_expires_at"] = (
                datetime.now(UTC) - timedelta(hours=1)
            ).isoformat(timespec="seconds")
            RunStore(cfg.run_db).save_run(state["run_id"], state, status="pending_approval")
            with mock.patch.dict(os.environ, {"RESEARCH_RUN_DB": cfg.run_db}):
                expired = _adv_approve(
                    {"run_id": state["run_id"], "decision": "approve"}, logger=NullLogger()
                )
            self.assertEqual(expired["approval_status"], "expired")
            self.assertEqual(RunStore(cfg.run_db).get_run(state["run_id"])["status"], "expired")
            with self.assertRaises(ValueError):
                resume_research(FakeClient(), expired, cfg, logger=NullLogger())

    def test_timeout_expire_decision_ends_cleanly_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)
            state = self._paused_state(tmp, "approval-run-timeout")
            with mock.patch.dict(os.environ, {"RESEARCH_RUN_DB": cfg.run_db}):
                expired = _adv_approve(
                    {"run_id": state["run_id"], "decision": "expire"}, logger=NullLogger()
                )
                again = _adv_approve(
                    {"run_id": state["run_id"], "decision": "expire"}, logger=NullLogger()
                )
            self.assertEqual(expired["approval_status"], "expired")
            self.assertFalse(expired["approved"])
            self.assertFalse(expired["paused"])
            self.assertEqual(again["approval_status"], "expired")
            self.assertEqual(RunStore(cfg.run_db).get_run(state["run_id"])["status"], "expired")
            with self.assertRaises(ValueError):
                resume_research(FakeClient(), expired, cfg, logger=NullLogger())

    def test_expire_after_approval_is_a_noop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)
            state = self._paused_state(tmp, "approval-run-expire-noop")
            with mock.patch.dict(os.environ, {"RESEARCH_RUN_DB": cfg.run_db}):
                approved = _adv_approve(
                    {"run_id": state["run_id"], "decision": "approve", "resume": False},
                    logger=NullLogger(),
                )
                after = _adv_approve(
                    {"run_id": state["run_id"], "decision": "expire"}, logger=NullLogger()
                )
            self.assertTrue(approved["approved"])
            self.assertEqual(after["approval_status"], "approved")
            self.assertTrue(after["approved"])
            self.assertEqual(RunStore(cfg.run_db).get_run(state["run_id"])["status"], "approved")

    def test_approve_with_resume_calls_resume_from_stored_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = self._paused_state(tmp, "approval-run-resume")
            cfg = self._cfg(tmp)
            captured = {}

            def fake_resume(client, merged, config, logger=None):
                captured["state"] = dict(merged)
                merged["report"] = "# Resumed report\n"
                merged["run_id"] = merged["run_id"]
                return merged

            with mock.patch.dict(os.environ, {"RESEARCH_RUN_DB": cfg.run_db}), mock.patch(
                "n8n_bridge._llm_client", return_value=FakeClient()
            ), mock.patch("n8n_bridge.resume_research", side_effect=fake_resume):
                result = _adv_approve(
                    {"run_id": state["run_id"], "decision": "approve"}, logger=NullLogger()
                )
            self.assertEqual(result["report"], "# Resumed report\n")
            self.assertEqual(captured["state"]["run_id"], state["run_id"])
            self.assertTrue(captured["state"]["approved"])
            self.assertEqual(captured["state"]["plan"]["queries"], state["plan"]["queries"])

    def test_approval_resets_wall_clock_budget_for_resume(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)
            state = self._paused_state(tmp, "approval-run-wallclock")
            state["budget"]["started_at"] = time.time() - 10_000
            state["budget"]["exhausted_reason"] = "wall-clock limit exceeded (240s)"
            RunStore(cfg.run_db).save_run(state["run_id"], state, status="pending_approval")
            with mock.patch.dict(os.environ, {"RESEARCH_RUN_DB": cfg.run_db}):
                approved = _adv_approve(
                    {"run_id": state["run_id"], "decision": "approve", "resume": False},
                    logger=NullLogger(),
                )
            self.assertGreater(approved["budget"]["started_at"], time.time() - 60)
            self.assertNotIn("wall-clock", str(approved["budget"].get("exhausted_reason") or ""))
            stored = RunStore(cfg.run_db).get_run(state["run_id"])
            self.assertEqual(stored["status"], "approved")
            self.assertGreater(stored["state"]["budget"]["started_at"], time.time() - 60)

    def test_resume_resets_wall_clock_for_approved_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)
            state = self._paused_state(tmp, "approval-run-resume-wallclock")
            state["approved"] = True
            state["approval_status"] = "approved"
            state["paused"] = False
            state["budget"]["started_at"] = time.time() - 10_000
            state["budget"]["exhausted_reason"] = "wall-clock limit exceeded (240s)"
            RunStore(cfg.run_db).save_run(state["run_id"], state, status="approved")
            captured = {}

            def fake_resume(client, merged, config, logger=None):
                captured["budget"] = dict(merged.get("budget") or {})
                return merged

            with mock.patch.dict(os.environ, {"RESEARCH_RUN_DB": cfg.run_db}), mock.patch(
                "n8n_bridge._llm_client", return_value=FakeClient()
            ), mock.patch("n8n_bridge.resume_research", side_effect=fake_resume):
                _adv_resume({"run_id": state["run_id"]}, logger=NullLogger())
            self.assertGreater(captured["budget"]["started_at"], time.time() - 60)
            self.assertNotIn("wall-clock", str(captured["budget"].get("exhausted_reason") or ""))

    def test_resume_failure_marks_run_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)
            state = self._paused_state(tmp, "approval-run-failstatus")
            state["approved"] = True
            state["approval_status"] = "approved"
            state["paused"] = False
            state["max_iterations"] = 1
            RunStore(cfg.run_db).save_run(state["run_id"], state, status="approved")

            def empty_step(client, current, config=None, logger=None, browser_factory=None):
                current["iteration"] = int(current.get("iteration") or 0) + 1
                current["pages"] = []
                current["needs_more_research"] = False
                current["pending_queries"] = []
                return current

            with mock.patch(
                "advanced_research.run_research_step", side_effect=empty_step
            ), self.assertRaises(RuntimeError):
                resume_research(FakeClient(), state, cfg, logger=NullLogger())
            self.assertEqual(RunStore(cfg.run_db).get_run(state["run_id"])["status"], "failed")

    def test_adv_start_keeps_n8n_run_and_followup_ids_and_pauses(self) -> None:
        from n8n_bridge import _adv_start

        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)
            payload = {
                "topic": "MCP protocol",
                "run_id": "n8n-exec-42-abc",
                "follow_up": "What is JSON-RPC?",
                "follow_up_id": "n8n-exec-42-abc-followup",
                "require_human_approval": True,
                "depth": "quick",
                "max_iterations": 1,
                "no_memory": True,
                "memory_db": cfg.memory_db,
                "reports_dir": cfg.reports_dir,
                "cache_dir": cfg.cache_dir,
                "run_db": cfg.run_db,
            }
            with mock.patch.dict(os.environ, {"RESEARCH_RUN_DB": cfg.run_db}), mock.patch(
                "n8n_bridge._llm_client", return_value=FakeClient()
            ):
                result = _adv_start(payload, logger=NullLogger())
            self.assertEqual(result["run_id"], "n8n-exec-42-abc")
            self.assertEqual(result["follow_up_id"], "n8n-exec-42-abc-followup")
            self.assertTrue(result["paused"])
            self.assertEqual(result["approval_status"], "pending")
            record = RunStore(cfg.run_db).get_run("n8n-exec-42-abc")
            self.assertEqual(record["status"], "pending_approval")

    def test_resume_research_runs_pipeline_without_replanning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)
            state = self._paused_state(tmp, "approval-run-real-resume")
            state["approved"] = True
            state["approval_status"] = "approved"
            state["paused"] = False
            RunStore(cfg.run_db).save_run(state["run_id"], state, status="approved")

            class TrackingClient(FakeClient):
                def __init__(self):
                    super().__init__()
                    self.plan_calls = 0

                def chat(self, messages, **kwargs):
                    if "planning component" in messages[-1]["content"]:
                        self.plan_calls += 1
                    return super().chat(messages, **kwargs)

            client = TrackingClient()
            result = resume_research(
                client,
                dict(state),
                cfg,
                logger=NullLogger(),
                browser_factory=lambda logger=None: FakeBrowser(
                    {"mcp protocol": ["https://one.example.org/a"]}
                ),
            )
            self.assertEqual(client.plan_calls, 0)
            self.assertTrue(result["report"])
            self.assertTrue(result["report_path"])
            self.assertEqual(RunStore(cfg.run_db).get_run(state["run_id"])["status"], "completed")
            # A second resume of a completed run must return stored state, not rerun.
            second = resume_research(
                client,
                dict(state),
                cfg,
                logger=NullLogger(),
                browser_factory=lambda logger=None: FakeBrowser({}),
            )
            self.assertEqual(second["run_id"], result["run_id"])
            self.assertEqual(client.plan_calls, 0)


class AuthHardeningTests(unittest.TestCase):
    def test_health_is_minimal_without_token_and_no_token_echo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_db = str(Path(tmp) / "runs.sqlite")
            server = BridgeServer(("127.0.0.1", 0), BridgeHandler, ("127.0.0.1/32",))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            port = server.server_address[1]
            try:
                with mock.patch.dict(
                    os.environ,
                    {"RESEARCH_BRIDGE_TOKEN": "top-secret-token", "RESEARCH_RUN_DB": run_db},
                    clear=False,
                ):
                    status, body = _request(f"http://127.0.0.1:{port}/health")
                    self.assertEqual(status, 200)
                    self.assertTrue(body["auth_required"])
                    self.assertNotIn("model", body)
                    self.assertNotIn("memory_db", body)
                    status, body = _request(f"http://127.0.0.1:{port}/health", token="top-secret-token")
                    self.assertEqual(status, 200)
                    self.assertIn("model", body)
                    status, body = _request(f"http://127.0.0.1:{port}/health", token="wrong")
                    self.assertEqual(status, 200)
                    self.assertNotIn("model", body)
                    status, body = _request(
                        f"http://127.0.0.1:{port}/api/advanced/approve",
                        {"run_id": "missing"},
                        token="wrong",
                    )
                    self.assertEqual(status, 401)
                    self.assertNotIn("top-secret-token", json.dumps(body))
                    status, body = _request(
                        f"http://127.0.0.1:{port}/api/advanced/approve",
                        {"run_id": "missing"},
                        token="top-secret-token",
                    )
                    self.assertEqual(status, 500)
                    self.assertIn("unknown run_id", body["error"])
                    self.assertNotIn("top-secret-token", json.dumps(body))
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
