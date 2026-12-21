#!/usr/bin/env python3
"""Researchly CLI (autonomous evidence-aware research engine).

Pipeline: topic -> memory recall -> structured plan -> bounded search/extract/
critique loop (max 3 iterations by default, repeats filtered) -> claim-level
verification -> final critique -> 11-section professional report -> save report
and SQLite memory -> optional follow-up questions.

Only the configured LLM provider is used (default: free 9Router DeepSeek
route; selectable via RESEARCH_LLM_PROVIDER). Legacy behavior from the original project is
preserved in ~/ai-research-assistant; this module now runs the upgraded engine.
"""
from __future__ import annotations

import argparse
import sys
import time
from dataclasses import replace
from pathlib import Path

from advanced_research import followup_state, run_advanced_research
from agent_core import PROJECT_ROOT
from llm_adapter import create_llm_client
from research_config import ResearchConfig


class Logger:
    def __init__(self) -> None:
        self.start = time.monotonic()
        self.step_number = 0

    def step(self, title: str) -> None:
        self.step_number += 1
        elapsed = time.monotonic() - self.start
        print(f"\n[STEP {self.step_number} | {elapsed:5.1f}s] {title}", flush=True)

    def info(self, message: str) -> None:
        print(f"  -> {message}", flush=True)

    def warning(self, message: str) -> None:
        print(f"  !! {message}", flush=True)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Research a topic with the configured free model and Playwright MCP: "
            "planning, bounded iterative research, claim-level verification, "
            "local SQLite memory, and follow-up questions."
        )
    )
    parser.add_argument("--topic", help="research topic; prompted interactively when omitted")
    parser.add_argument(
        "--out",
        default=str(PROJECT_ROOT / "reports"),
        help="directory for the generated markdown report (default: ./reports)",
    )
    parser.add_argument(
        "--follow-up",
        action="append",
        default=[],
        metavar="QUESTION",
        help="ask a follow-up question after the report; repeat for multiple questions",
    )
    parser.add_argument(
        "--memory-db",
        default=None,
        help="path to the local SQLite memory database (default: data/research_memory.sqlite)",
    )
    parser.add_argument("--no-memory", action="store_true", help="disable local research memory")
    parser.add_argument("--no-verify", action="store_true", help="skip claim verification")
    parser.add_argument(
        "--max-iterations",
        type=int,
        default=None,
        help="maximum research loop iterations (1-5; default from RESEARCH_MAX_ITERATIONS or 3)",
    )
    return parser.parse_args(argv)


def _print_followup(question: str, answer: str) -> None:
    print(f"\nQ: {question}\nA: {answer}", flush=True)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    topic = (args.topic or "").strip()
    if not topic:
        try:
            topic = input("Research topic: ").strip()
        except EOFError:
            topic = ""
    if not topic:
        print('No topic provided. Use --topic "..." or enter one interactively.', file=sys.stderr)
        return 2

    log = Logger()
    print("Researchly — autonomous evidence-aware engine", flush=True)
    print(
        "Features: bounded research loop | claim-level verification | "
        "11-section report | SQLite memory | follow-up questions",
        flush=True,
    )
    log.info(f"Topic: {topic}")

    try:
        config = ResearchConfig.from_env()
        config = replace(
            config,
            memory_db=args.memory_db or config.memory_db,
            reports_dir=args.out,
        )
        client = create_llm_client(config, logger=log)
        model_info = client.get_model_info()
        log.info(
            f"AI model: {model_info.model} via {model_info.provider} adapter ({model_info.adapter})"
        )
        state = run_advanced_research(
            topic,
            config=config,
            no_memory=args.no_memory,
            no_verify=args.no_verify,
            max_iterations=args.max_iterations,
            logger=log,
            client=client,
        )
    except KeyboardInterrupt:
        print("\nInterrupted by user.", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001 - top-level CLI error boundary
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1

    markdown = str(state.get("report") or "")
    counts = state.get("verification_counts") or {}
    if counts:
        log.info(
            "Verification summary: "
            + ", ".join(f"{key}={value}" for key, value in counts.items())
        )
    issues = list(state.get("issues") or [])
    if issues:
        log.warning(
            f"Report saved with {len(issues)} validation warning(s): " + "; ".join(issues)
        )
    else:
        log.info(
            f"Report validated: {len(state.get('pages') or [])} source(s) and "
            f"{len(state.get('verification') or [])} claim record(s) present"
        )
    iterations = state.get("iteration_log") or []
    if iterations:
        log.info(
            "Iteration decisions: "
            + " -> ".join(
                f"{item.get('iteration')}:{item.get('decision')} ({item.get('reason')})"
                for item in iterations
            )
        )

    print("\n" + "=" * 78, flush=True)
    print(markdown.rstrip(), flush=True)
    print("=" * 78, flush=True)

    follow_ups = list(args.follow_up or [])
    if follow_ups or (not args.follow_up and sys.stdin.isatty()):
        log.step("Answering follow-up questions from the report and sources")
        questions = list(follow_ups)
        if not questions:
            print("Enter follow-up questions about this report (blank to finish).", flush=True)
            while True:
                try:
                    question = input("Follow-up question: ").strip()
                except (EOFError, KeyboardInterrupt):
                    print()
                    break
                if not question or question.lower() in {"exit", "quit", "bye"}:
                    break
                questions.append(question)
        for question in questions:
            try:
                state["follow_up"] = question
                state = followup_state(client, state, config, logger=log)
                _print_followup(question, str(state.get("follow_up_answer") or ""))
            except Exception as exc:  # noqa: BLE001 - report remains usable
                log.warning(f"Follow-up question failed ({exc})")

    elapsed = time.monotonic() - log.start
    report_path = Path(str(state.get("report_path") or ""))
    print(
        f"\nDone in {elapsed:.1f}s — {len(state.get('pages') or [])} source pages — "
        f"report: {report_path}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
