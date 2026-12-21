#!/usr/bin/env python3
"""Local HTTP bridge that lets the n8n workflow run each research step visibly."""
from __future__ import annotations

import argparse
import hmac
import ipaddress
import json
import os
import re
import sys
import time
import traceback
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from advanced_research import (
    adversarial_critique_state,
    followup_state,
    report_state,
    resume_research,
    run_advanced_research,
    run_research_step,
    save_state,
    start_research,
    verify_state,
)
from agent_core import (
    MODEL,
    answer_follow_up,
    choose_candidates,
    generate_report,
    validate_report,
)
from browser_tools import BrowserSession, fetch_pages, search_web
from llm_adapter import create_llm_client
from memory import DEFAULT_DB, ResearchMemory, format_memory_context
from research_config import ResearchConfig
from research_planner import build_coverage_map, filter_new_queries, make_research_plan
from research_state import new_state
from run_store import RunStore
from verification import verify_report

MAX_BODY_BYTES = 5 * 1024 * 1024


class BridgeLogger:
    def step(self, title: str) -> None:
        print(f"[bridge] STEP {title}", flush=True)

    def info(self, message: str) -> None:
        print(f"[bridge] {message}", flush=True)

    def warning(self, message: str) -> None:
        print(f"[bridge] WARN {message}", flush=True)


LOGGER = BridgeLogger()


def compact_prior(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "id": record.get("id"),
            "topic": record.get("topic"),
            "created_at": record.get("created_at"),
            "score": record.get("score"),
        }
        for record in records
    ]


def require_topic(state: dict[str, Any]) -> str:
    topic = str(state.get("topic") or "").strip()
    if not topic:
        raise ValueError("state.topic must not be empty")
    return topic


def run_recall(state: dict[str, Any], logger: Any = None) -> dict[str, Any]:
    log = logger or LOGGER
    topic = require_topic(state)
    memory = ResearchMemory(state.get("memory_db"))
    prior = memory.find_relevant(topic, limit=2)
    state["prior"] = compact_prior(prior)
    state["memory_context"] = format_memory_context(prior) if prior else ""
    log.info(
        f"Memory recall for {topic!r}: {len(prior)} prior record(s) in {memory.path}"
    )
    return state


def run_plan(state: dict[str, Any], logger: Any = None) -> dict[str, Any]:
    log = logger or LOGGER
    topic = require_topic(state)
    client = _llm_client(logger=log, task="planner")
    plan = make_research_plan(client, topic, logger=log)
    state["plan"] = plan
    state["queries"] = list(plan.get("queries") or [])
    return state

def _advanced_config(state: dict[str, Any]) -> ResearchConfig:
    cfg = ResearchConfig.from_env()
    if state.get("depth"):
        cfg = cfg.with_depth(str(state.get("depth")))
    overrides: dict[str, Any] = {}
    if state.get("memory_db"):
        overrides["memory_db"] = str(state["memory_db"])
    if state.get("reports_dir"):
        overrides["reports_dir"] = str(state["reports_dir"])
    if state.get("cache_dir"):
        overrides["cache_dir"] = str(state["cache_dir"])
    if state.get("run_db"):
        overrides["run_db"] = str(state["run_db"])
    if state.get("max_iterations"):
        try:
            overrides["max_iterations"] = max(1, min(5, int(state["max_iterations"])))
        except (TypeError, ValueError):
            pass
    if state.get("max_critique_rounds") is not None:
        try:
            overrides["max_critique_rounds"] = max(0, min(5, int(state["max_critique_rounds"])))
        except (TypeError, ValueError):
            pass
    return replace(cfg, **overrides) if overrides else cfg


def _llm_client(
    cfg: ResearchConfig | None = None,
    logger: Any = None,
    *,
    task: str | None = None,
):
    return create_llm_client(cfg or ResearchConfig.from_env(), logger=logger, task=task)


def _run_store(db_path: str | None = None) -> RunStore:
    return RunStore(db_path)


def _require_approval(state: dict[str, Any]) -> None:
    if state.get("require_human_approval") and not state.get("approved"):
        raise ValueError(
            "human approval required: set state.approved=true (via /api/advanced/approve) "
            "before report/save/follow-up"
        )


def _persist_state(
    state: dict[str, Any],
    *,
    status: str | None = None,
    summary: dict[str, Any] | None = None,
) -> None:
    run_id = str(state.get("run_id") or "").strip()
    if not run_id:
        return
    try:
        store = _run_store(str(state.get("run_db") or "") or None)
        store.save_run(run_id, state, status=status, summary=summary)
    except Exception as exc:  # noqa: BLE001 - observability must not block work
        LOGGER.warning(f"Run store write failed for {run_id}: {exc}")


def _adv_start(state: dict[str, Any], logger: Any = None) -> dict[str, Any]:
    log = logger or LOGGER
    topic = require_topic(state)
    cfg = _advanced_config(state)
    client = _llm_client(cfg, log, task="planner")
    fresh = new_state(topic, str(state.get("follow_up") or ""), cfg)
    for key in (
        "memory_db", "reports_dir", "cache_dir", "run_db", "no_memory", "no_verify",
        "max_iterations", "max_critique_rounds", "depth", "source_types",
        "output_language", "audience", "citation_style", "domains_allow",
        "domains_deny", "date_range", "require_human_approval", "approved",
        "delivery_channel", "auto_followup_research", "run_id", "follow_up_id",
        "approval_status", "approval_requested_at", "approval_expires_at",
        "approved_at", "paused", "rejected", "edited_queries", "edited_subquestions",
    ):
        if key in state and state[key] is not None:
            fresh[key] = state[key]
    if state.get("require_human_approval") and "approved" not in state:
        fresh["approved"] = False
    if not fresh.get("max_iterations"):
        fresh["max_iterations"] = cfg.max_iterations
    log.step(f"Advanced start: recall + plan for {topic!r} (depth={fresh.get('depth')})")
    result = start_research(client, fresh, cfg, logger=log)
    _persist_state(
        result,
        status="pending_approval" if result.get("paused") else "planned",
    )
    return result

def _adv_step(state: dict[str, Any], logger: Any = None) -> dict[str, Any]:
    log = logger or LOGGER
    require_topic(state)
    cfg = _advanced_config(state)
    client = _llm_client(cfg, log, task="source_selection")
    result = run_research_step(client, state, cfg, logger=log)
    _persist_state(result, status="researching")
    return result

def _adv_verify(state: dict[str, Any], logger: Any = None) -> dict[str, Any]:
    log = logger or LOGGER
    require_topic(state)
    cfg = _advanced_config(state)
    client = _llm_client(cfg, log, task="claim_verification")
    result = verify_state(client, state, cfg, logger=log)
    _persist_state(result, status="verifying")
    return result

def _adv_critique(state: dict[str, Any], logger: Any = None) -> dict[str, Any]:
    log = logger or LOGGER
    require_topic(state)
    cfg = _advanced_config(state)
    client = _llm_client(cfg, log, task="critique")
    result = adversarial_critique_state(client, state, cfg, logger=log)
    _persist_state(result, status="critiquing")
    return result

def _adv_report(state: dict[str, Any], logger: Any = None) -> dict[str, Any]:
    log = logger or LOGGER
    require_topic(state)
    _require_approval(state)
    cfg = _advanced_config(state)
    client = _llm_client(cfg, log, task="report_writer")
    result = report_state(client, state, cfg, logger=log)
    _persist_state(result, status="reporting")
    return result

def _adv_save(state: dict[str, Any], logger: Any = None) -> dict[str, Any]:
    log = logger or LOGGER
    require_topic(state)
    _require_approval(state)
    result = save_state(state, _advanced_config(state), logger=log)
    _persist_state(result, status="saved")
    return result

def _adv_followup(state: dict[str, Any], logger: Any = None) -> dict[str, Any]:
    log = logger or LOGGER
    require_topic(state)
    _require_approval(state)
    cfg = _advanced_config(state)
    client = _llm_client(cfg, log, task="follow_up")
    result = followup_state(client, state, cfg, logger=log)
    _persist_state(result, status="completed")
    return result

def _clean_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        parts = re.split(r"[\n;]+", text)
        if len(parts) == 1 and "," in parts[0]:
            parts = parts[0].split(",")
        return [part.strip() for part in parts if part.strip()]
    return []


def _parse_iso(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _reset_wall_clock(state: dict[str, Any]) -> None:
    """Human approval wait time must not consume the research wall-clock budget."""
    budget = dict(state.get("budget") or {})
    if not budget:
        return
    budget["started_at"] = time.time()
    budget["started_at_iso"] = datetime.now(UTC).isoformat(timespec="seconds")
    if str(budget.get("exhausted_reason") or "").startswith("wall-clock"):
        budget["exhausted_reason"] = ""
    state["budget"] = budget


def _adv_approve(state: dict[str, Any], logger: Any = None) -> dict[str, Any]:
    log = logger or LOGGER
    run_id = str(state.get("run_id") or "").strip()
    if not run_id:
        raise ValueError("state.run_id is required for approval")
    store = _run_store()
    record = store.get_run(run_id)
    if record is None:
        raise ValueError(f"unknown run_id: {run_id}")
    merged = dict(record["state"])
    current_status = str(record["status"])
    summary = record.get("summary") or {"topic": merged.get("topic", "")}
    decision_raw = str(state.get("decision") or state.get("action") or "approve").strip().lower()
    if decision_raw in {"reject", "rejected", "deny", "denied"}:
        decision = "reject"
    elif decision_raw in {"expire", "expired", "timeout", "timed_out"}:
        decision = "expire"
    else:
        decision = "approve"
    if current_status == "expired" or merged.get("approval_status") == "expired":
        log.info(f"Run {run_id} approval request already expired; no change")
        return merged
    if current_status == "rejected" or merged.get("approval_status") == "rejected":
        log.info(f"Run {run_id} already rejected; no change")
        return merged
    if decision == "expire":
        if current_status in {"approved", "completed"}:
            log.info(f"Run {run_id} already {current_status}; expiry is a no-op")
            return merged
        merged["approved"] = False
        merged["rejected"] = False
        merged["approval_status"] = "expired"
        merged["paused"] = False
        store.save_run(run_id, merged, status="expired", summary=summary)
        log.info(f"Run {run_id} approval window closed (expired); run ended cleanly")
        return merged
    if current_status not in {"approved", "completed"}:
        expires = _parse_iso(merged.get("approval_expires_at"))
        if expires is not None and datetime.now(UTC) > expires:
            merged["approval_status"] = "expired"
            merged["paused"] = False
            merged["approved"] = False
            store.save_run(run_id, merged, status="expired", summary=summary)
            log.info(f"Run {run_id} approval request expired at {merged.get('approval_expires_at')}")
            return merged
    if decision == "reject":
        if current_status == "completed":
            raise ValueError("cannot reject a run that is already completed")
        merged["approved"] = False
        merged["rejected"] = True
        merged["approval_status"] = "rejected"
        merged["paused"] = False
        store.save_run(run_id, merged, status="rejected", summary=summary)
        log.info(f"Run {run_id} rejected; run ended cleanly")
        return merged
    already_approved = bool(merged.get("approved")) and str(merged.get("approval_status") or "") == "approved"
    if not already_approved:
        edited_queries = _clean_list(state.get("edited_queries"))
        edited_subquestions = _clean_list(state.get("edited_subquestions"))
        plan = dict(merged.get("plan") or {})
        if edited_queries:
            plan["queries"] = edited_queries
            merged["queries"] = edited_queries
            merged["pending_queries"] = filter_new_queries(
                list(merged.get("search_history") or []), edited_queries
            )
            merged["needs_more_research"] = bool(merged["pending_queries"])
            merged["edited_queries"] = edited_queries
        if edited_subquestions:
            plan["subquestions"] = edited_subquestions
            merged["edited_subquestions"] = edited_subquestions
            merged["coverage_map"] = build_coverage_map(
                edited_subquestions, list(merged.get("evidence") or [])
            )
        if plan:
            merged["plan"] = plan
        merged["approved"] = True
        merged["rejected"] = False
        merged["approval_status"] = "approved"
        merged["paused"] = False
        merged["approved_at"] = datetime.now(UTC).isoformat(timespec="seconds")
        _reset_wall_clock(merged)
        store.save_run(run_id, merged, status="approved", summary=summary)
        log.info(
            f"Run {run_id} approved"
            + (f" with {len(edited_queries)} edited quer(y/ies)" if edited_queries else "")
            + (f" and {len(edited_subquestions)} edited sub-question(s)" if edited_subquestions else "")
        )
    else:
        log.info(f"Run {run_id} already approved (idempotent)")
    resume_flag = bool(state.get("resume", True))
    if not resume_flag:
        return merged
    if not (merged.get("plan") or merged.get("pages")):
        return merged
    if current_status == "completed" and str(merged.get("report") or "").strip():
        return merged
    cfg = _advanced_config(merged)
    client = _llm_client(cfg, log, task="report_writer")
    return resume_research(client, merged, cfg, logger=log)


def _adv_resume(state: dict[str, Any], logger: Any = None) -> dict[str, Any]:
    log = logger or LOGGER
    run_id = str(state.get("run_id") or "").strip()
    if not run_id:
        raise ValueError("state.run_id is required for resume")
    store = _run_store()
    record = store.get_run(run_id)
    if record is None:
        raise ValueError(f"unknown run_id: {run_id}")
    merged = dict(record["state"])
    if record["status"] in {"rejected", "expired"}:
        merged["paused"] = False
        return merged
    if merged.get("require_human_approval") and not merged.get("approved"):
        raise ValueError("human approval has not been granted for this run")
    if merged.get("require_human_approval") and merged.get("approved"):
        _reset_wall_clock(merged)
    cfg = _advanced_config(merged)
    client = _llm_client(cfg, log, task="report_writer")
    return resume_research(client, merged, cfg, logger=log)

def _adv_run(state: dict[str, Any], logger: Any = None) -> dict[str, Any]:
    log = logger or LOGGER
    topic = require_topic(state)
    cfg = _advanced_config(state)
    return run_advanced_research(
        topic,
        follow_up=str(state.get("follow_up") or ""),
        config=cfg,
        no_memory=bool(state.get("no_memory")),
        no_verify=bool(state.get("no_verify")),
        max_iterations=state.get("max_iterations"),
        logger=log,
    )


def run_search(state: dict[str, Any], logger: Any = None) -> dict[str, Any]:
    log = logger or LOGGER
    queries = state.get("queries")
    if not isinstance(queries, list) or not queries:
        raise ValueError("state.queries must be a non-empty list")
    with BrowserSession(logger=log) as browser:
        state["candidates"] = search_web(browser, [str(q) for q in queries], logger=log)
    return state


def run_select(state: dict[str, Any], logger: Any = None) -> dict[str, Any]:
    log = logger or LOGGER
    topic = require_topic(state)
    candidates = state.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise ValueError("state.candidates must be a non-empty list")
    client = _llm_client(logger=log, task="source_selection")
    state["selected"] = choose_candidates(client, topic, candidates, limit=3, logger=log)
    return state


def run_extract(state: dict[str, Any], logger: Any = None) -> dict[str, Any]:
    log = logger or LOGGER
    candidates = state.get("candidates")
    selected = state.get("selected")
    if not isinstance(candidates, list) or not candidates:
        raise ValueError("state.candidates must be a non-empty list")
    if not isinstance(selected, list) or not selected:
        selected = candidates[:3]
    selected_urls = {item.get("url") for item in selected if isinstance(item, dict)}
    ordered = list(selected) + [
        item for item in candidates if isinstance(item, dict) and item.get("url") not in selected_urls
    ]
    with BrowserSession(logger=log) as browser:
        state["pages"] = fetch_pages(browser, ordered, logger=log)
    return state


def run_report(state: dict[str, Any], logger: Any = None) -> dict[str, Any]:
    log = logger or LOGGER
    topic = require_topic(state)
    pages = state.get("pages")
    if not isinstance(pages, list) or not pages:
        raise ValueError("state.pages must be a non-empty list")
    client = _llm_client(logger=log, task="report_writer")
    markdown, issues = generate_report(
        client,
        topic,
        pages,
        log,
        memory_context=state.get("memory_context") or None,
    )
    state["report"] = markdown
    state["issues"] = issues
    return state


def run_verify_save(state: dict[str, Any], logger: Any = None) -> dict[str, Any]:
    log = logger or LOGGER
    topic = require_topic(state)
    markdown = state.get("report")
    pages = state.get("pages")
    if not isinstance(markdown, str) or not markdown.strip():
        raise ValueError("state.report must be a non-empty string")
    if not isinstance(pages, list) or not pages:
        raise ValueError("state.pages must be a non-empty list")
    client = _llm_client(logger=log, task="claim_verification")
    verified, verification = verify_report(client, topic, markdown, pages, log)
    issues = sorted(set(state.get("issues") or []) | set(validate_report(verified, pages)))
    memory = ResearchMemory(state.get("memory_db"))
    memory_id = memory.save(topic, verified, pages, model=MODEL)
    state.update(
        {
            "verified_report": verified,
            "verification": verification,
            "issues": issues,
            "memory_id": memory_id,
            "memory_count": memory.count(),
        }
    )
    log.info(f"Verified and saved report to memory record #{memory_id}")
    return state


def run_followup(state: dict[str, Any], logger: Any = None) -> dict[str, Any]:
    log = logger or LOGGER
    topic = require_topic(state)
    question = str(state.get("follow_up") or "").strip()
    if not question:
        state["follow_up_answer"] = ""
        return state
    report = state.get("verified_report") or state.get("report") or ""
    if not isinstance(report, str) or not report.strip():
        raise ValueError("state.verified_report/state.report must be non-empty")
    memory_context = None
    try:
        memory = ResearchMemory(state.get("memory_db"))
        related = [
            item
            for item in memory.find_relevant(f"{topic} {question}", limit=3)
            if item.get("id") != state.get("memory_id")
        ][:1]
        if related:
            memory_context = format_memory_context(related)
    except Exception as exc:  # noqa: BLE001 - follow-up still works without memory
        log.warning(f"Follow-up memory lookup failed: {exc}")
    client = _llm_client(logger=log, task="follow_up")
    state["follow_up_answer"] = answer_follow_up(
        client,
        topic,
        report,
        question,
        pages=state.get("pages"),
        memory_context=memory_context,
        logger=log,
    )
    return state


ROUTES: dict[str, Callable[[dict[str, Any], Any], dict[str, Any]]] = {
    "/api/recall": run_recall,
    "/api/plan": run_plan,
    "/api/search": run_search,
    "/api/select": run_select,
    "/api/extract": run_extract,
    "/api/report": run_report,
    "/api/verify-save": run_verify_save,
    "/api/followup": run_followup,
    # Upgraded autonomous engine routes (additive; legacy routes stay compatible).
    "/api/advanced/start": _adv_start,
    "/api/advanced/step": _adv_step,
    "/api/advanced/verify": _adv_verify,
    "/api/advanced/critique": _adv_critique,
    "/api/advanced/report": _adv_report,
    "/api/advanced/save": _adv_save,
    "/api/advanced/followup": _adv_followup,
    "/api/advanced/run": _adv_run,
    "/api/advanced/approve": _adv_approve,
    "/api/advanced/resume": _adv_resume,
}


class BridgeServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler: type[BaseHTTPRequestHandler],
        allowed_cidrs: tuple[str, ...] = ("172.17.0.0/16",),
    ):
        super().__init__(server_address, handler)
        self.allowed_networks = [ipaddress.ip_network(cidr, strict=False) for cidr in allowed_cidrs]


class BridgeHandler(BaseHTTPRequestHandler):
    server_version = "ResearchBridge/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _client_allowed(self) -> bool:
        try:
            client_ip = ipaddress.ip_address(self.client_address[0])
        except ValueError:
            LOGGER.warning(f"denied client with invalid address: {self.client_address[0]!r}")
            return False
        if client_ip.is_loopback:
            return True
        if str(client_ip) == str(self.server.server_address[0]):
            return True
        if any(client_ip in network for network in getattr(self.server, "allowed_networks", [])):
            return True
        LOGGER.warning(f"denied client {client_ip}")
        return False

    def _authorized(self) -> bool:
        expected = os.environ.get("RESEARCH_BRIDGE_TOKEN", "").strip()
        if not expected:
            return True
        header = str(self.headers.get("Authorization") or "").strip()
        if not header.lower().startswith("bearer "):
            return False
        provided = header.split(" ", 1)[1].strip()
        return hmac.compare_digest(provided, expected)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if status == 401:
            self.send_header("WWW-Authenticate", 'Bearer realm="research-bridge"')
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if not self._client_allowed():
            self._send_json(403, {"error": "client not allowed"})
            return
        path = self.path.split("?", 1)[0].rstrip("/")
        if path == "/health":
            payload: dict[str, Any] = {
                "status": "ok",
                "service": "ai-research-assistant-bridge",
                "auth_required": bool(os.environ.get("RESEARCH_BRIDGE_TOKEN", "").strip()),
                "routes": sorted(ROUTES),
            }
            if self._authorized():
                payload.update({"model": MODEL, "memory_db": str(DEFAULT_DB)})
            self._send_json(200, payload)
            return
        if not self._authorized():
            self._send_json(401, {"error": "unauthorized"})
            return
        if path.startswith("/api/advanced/run/"):
            remainder = path[len("/api/advanced/run/"):]
            parts = [part for part in remainder.split("/") if part]
            if len(parts) == 1:
                try:
                    record = _run_store().get_run(parts[0])
                except Exception as exc:  # noqa: BLE001 - surface storage error
                    self._send_json(500, {"error": str(exc)})
                    return
                if record is None:
                    self._send_json(404, {"error": "run not found"})
                    return
                self._send_json(
                    200,
                    {
                        "run_id": record["run_id"],
                        "status": record["status"],
                        "summary": record["summary"],
                        "created_at": record["created_at"],
                        "updated_at": record["updated_at"],
                        "trace": _run_store().trace(record["run_id"]),
                    },
                )
                return
            if len(parts) == 2 and parts[1] == "state":
                record = _run_store().get_run(parts[0])
                if record is None:
                    self._send_json(404, {"error": "run not found"})
                    return
                self._send_json(200, {"run_id": record["run_id"], "state": record["state"]})
                return
        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:
        if not self._client_allowed():
            self._send_json(403, {"error": "client not allowed"})
            return
        if not self._authorized():
            self._send_json(401, {"error": "unauthorized"})
            return
        path = self.path.split("?", 1)[0].rstrip("/")
        handler = ROUTES.get(path)
        if handler is None:
            self._send_json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length > MAX_BODY_BYTES:
            self._send_json(413, {"error": "request body too large"})
            return
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._send_json(400, {"error": f"invalid JSON body: {exc}"})
            return
        if not isinstance(payload, dict):
            self._send_json(400, {"error": "JSON body must be an object"})
            return
        started = time.monotonic()
        try:
            state = dict(payload)
            result = handler(state, LOGGER)
            result.setdefault("step_ok", path)
            LOGGER.info(f"{path} completed in {time.monotonic() - started:.1f}s")
            self._send_json(200, result)
        except Exception as exc:  # noqa: BLE001 - report error to n8n
            traceback.print_exc()
            LOGGER.warning(f"{path} failed: {exc}")
            self._send_json(500, {"error": str(exc), "step_failed": path})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Local bridge for the n8n research workflow")
    parser.add_argument("--host", default="127.0.0.1", help="bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8788, help="bind port (default: 8788)")
    parser.add_argument(
        "--allow-cidr",
        action="append",
        default=["172.17.0.0/16"],
        help="client CIDR allowed to call the bridge (repeatable; default: Docker bridge 172.17.0.0/16)",
    )
    args = parser.parse_args(argv)
    server = BridgeServer((args.host, args.port), BridgeHandler, tuple(args.allow_cidr))
    print(
        f"[bridge] listening on http://{args.host}:{args.port} | model={MODEL} | memory={DEFAULT_DB}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[bridge] stopping", file=sys.stderr)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
