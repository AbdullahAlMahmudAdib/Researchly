"""Thin runner around the existing research engine for the Researchly CLI."""

from __future__ import annotations

import re
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, TextIO

from advanced_research import run_advanced_research
from exporters import export_pdf, format_bibtex, format_ris
from llm_adapter import create_llm_client
from research_config import ResearchConfig

EXPORT_FORMATS = ("markdown", "pdf", "bibtex", "ris")


class ReportExportError(RuntimeError):
    """Raised when a requested export format cannot be produced."""


class ConsoleLogger:
    """Progress logger that writes to a configurable stream (stderr by default)."""

    def __init__(self, stream: TextIO | None = None) -> None:
        self.stream = stream if stream is not None else sys.stderr
        self.start = time.monotonic()
        self.step_number = 0

    def step(self, title: str) -> None:
        self.step_number += 1
        elapsed = time.monotonic() - self.start
        print(f"\n[STEP {self.step_number} | {elapsed:5.1f}s] {title}", file=self.stream, flush=True)

    def info(self, message: str) -> None:
        print(f"  -> {message}", file=self.stream, flush=True)

    def warning(self, message: str) -> None:
        print(f"  !! {message}", file=self.stream, flush=True)


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return slug[:60].rstrip("-") or "report"


def run_research(
    question: str,
    *,
    depth: str | None = None,
    out_dir: str | Path | None = None,
    no_memory: bool = False,
    no_verify: bool = False,
    max_iterations: int | None = None,
    logger: Any = None,
    client: Any = None,
) -> dict[str, Any]:
    """Run one research question through the existing engine and return its state."""
    cfg = ResearchConfig.from_env()
    if depth:
        cfg = cfg.with_depth(depth)
    if out_dir:
        cfg = replace(cfg, reports_dir=str(out_dir))
    active_client = client or create_llm_client(cfg, logger=logger)
    return run_advanced_research(
        question,
        config=cfg,
        no_memory=no_memory,
        no_verify=no_verify,
        max_iterations=max_iterations,
        logger=logger,
        client=active_client,
    )


def display_report(state: dict[str, Any], *, stream: TextIO | None = None) -> None:
    target = stream if stream is not None else sys.stdout
    print("\n" + "=" * 78, file=target)
    print(str(state.get("report") or "").rstrip(), file=target)
    print("=" * 78, file=target, flush=True)


def export_report(
    state: dict[str, Any],
    fmt: str = "markdown",
    *,
    out_dir: str | Path | None = None,
) -> Path:
    """Write one export format for a completed run and return the file path."""
    normalised = str(fmt or "markdown").strip().lower()
    if normalised not in EXPORT_FORMATS:
        raise ReportExportError(
            "format must be one of " + ", ".join(EXPORT_FORMATS)
        )
    report = str(state.get("report") or "")
    if not report.strip():
        raise ReportExportError("report is empty; nothing to export")
    existing = state.get("exports") if isinstance(state.get("exports"), dict) else {}
    if out_dir is None:
        existing_path = existing.get(normalised)
        if existing_path and Path(str(existing_path)).exists():
            return Path(str(existing_path))
    report_path = Path(str(state.get("report_path") or ""))
    base = report_path.stem or f"{_slug(str(state.get('topic') or 'report'))}-{state.get('run_id') or ''}".strip("-")
    target_dir = Path(out_dir) if out_dir is not None else (report_path.parent if str(report_path) else Path.cwd())
    target_dir.mkdir(parents=True, exist_ok=True)
    try:
        if normalised == "markdown":
            path = target_dir / f"{base}.md"
            path.write_text(report.rstrip() + "\n", encoding="utf-8")
            return path
        if normalised == "bibtex":
            path = target_dir / f"{base}.bib"
            path.write_text(format_bibtex(list(state.get("pages") or [])), encoding="utf-8")
            return path
        if normalised == "ris":
            path = target_dir / f"{base}.ris"
            path.write_text(format_ris(list(state.get("pages") or [])), encoding="utf-8")
            return path
        path = target_dir / f"{base}.pdf"
        export_pdf(report, path, title=str(state.get("topic") or "Research Report")[:200])
        return path
    except ReportExportError:
        raise
    except Exception as exc:  # surface a clean export error
        raise ReportExportError(f"could not export {normalised}: {type(exc).__name__}") from exc
