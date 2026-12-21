#!/usr/bin/env python3
"""Golden evaluation harness: synthetic before/after metrics + live run scoring.

Two independent modes:

* synthetic (default, offline, fast): runs scripted adversarial model output
  through the legacy verifier and the upgraded claim verifier on an 18-question
  golden set, and also measures coverage/citation/contradiction metrics.
* live-runs: scores completed runs from the bridge RunStore SQLite database
  against the golden set (keyword recall, citation precision, support rate,
  coverage, contradiction detection, tokens, latency).

The synthetic numbers isolate verification/validation rules; they do NOT measure
live search quality or real LLM answer accuracy. Live numbers come only from
actual saved runs.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks.run_benchmark import CaseClient, baseline_map, build_case
from claim_verification import (
    CONFLICTING_EVIDENCE,
    OUTDATED,
    PARTIALLY_VERIFIED,
    UNSUPPORTED,
    VERIFIED,
    validate_claim_results,
    verify_claims,
)
from research_planner import build_coverage_map
from verification import verify_findings

GOLDEN_PATH = ROOT / "benchmarks" / "golden_questions.json"
OUT_DIR = ROOT / "benchmarks" / "results"
FACTUAL = (VERIFIED, PARTIALLY_VERIFIED)
GOLD = [VERIFIED, PARTIALLY_VERIFIED, UNSUPPORTED, CONFLICTING_EVIDENCE, OUTDATED]


def load_golden() -> list[dict[str, Any]]:
    data = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    return list(data["questions"])


def _coverage_for_case(spec: dict[str, Any], case: dict[str, Any]) -> float:
    evidence = [
        {"claim": item["claim"], "passage": case["pages"][0]["text"]}
        for item in case["claims"]
    ]
    evidence += [
        {"claim": item["claim"], "passage": case["pages"][1]["text"]}
        for item in case["claims"][:2]
    ]
    coverage = build_coverage_map(spec["subquestions"], evidence)
    if not coverage:
        return 0.0
    covered = sum(1 for value in coverage.values() if value.get("covered"))
    return covered / len(coverage)


def synthetic_evaluation() -> dict[str, Any]:
    golden = load_golden()
    records: list[dict[str, Any]] = []
    per_question: list[dict[str, Any]] = []
    for spec in golden:
        case = build_case(spec)
        client = CaseClient(case)
        baseline = verify_findings(
            client, [item["claim"] for item in case["claims"]], case["pages"]
        )
        started = time.perf_counter()
        upgraded = verify_claims(
            client,
            spec["question"],
            [{"claim": item["claim"]} for item in case["claims"]],
            case["pages"],
            require_corroboration=True,
            outdated_after_days=730,
            logger=None,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        issues = validate_claim_results(upgraded, case["pages"])
        coverage = _coverage_for_case(spec, case)
        contradiction_detected = any(
            item.get("status") == CONFLICTING_EVIDENCE for item in upgraded
        )
        contradiction_false_positives = sum(
            1
            for index, item in enumerate(upgraded)
            if index != 3 and item.get("status") == CONFLICTING_EVIDENCE
        )
        factual_upgraded = [item for item in upgraded if item.get("status") in FACTUAL]
        valid_citations = 0
        for item in factual_upgraded:
            quote = str(item.get("supporting_quote") or "")
            refs = item.get("supporting_sources") or []
            if quote and refs and not any(
                f"claim #{item.get('id')} " in issue for issue in issues
            ):
                valid_citations += 1
        question_records = []
        for index, gold_item in enumerate(case["claims"]):
            gold = gold_item["gold"]
            base_status = baseline_map(baseline[index]["status"])
            new_status = str(upgraded[index]["status"])
            record = {
                "question_id": spec["id"],
                "question": spec["question"],
                "claim_index": index + 1,
                "gold": gold,
                "baseline_status": base_status,
                "upgraded_status": new_status,
                "baseline_exact": base_status == gold,
                "upgraded_exact": new_status == gold,
                "gold_factual": gold in FACTUAL,
                "baseline_accepted": base_status in FACTUAL,
                "upgraded_accepted": new_status in FACTUAL,
                "baseline_contradiction": base_status == CONFLICTING_EVIDENCE,
                "upgraded_contradiction": new_status == CONFLICTING_EVIDENCE,
            }
            records.append(record)
            question_records.append(record)
        per_question.append(
            {
                "id": spec["id"],
                "question": spec["question"],
                "coverage_rate": round(coverage, 4),
                "citation_precision": round(
                    valid_citations / len(factual_upgraded), 4
                )
                if factual_upgraded
                else 0.0,
                "contradiction_detected": contradiction_detected,
                "contradiction_false_positives": contradiction_false_positives,
                "validation_issues": len(issues),
                "verification_latency_ms": round(elapsed_ms, 3),
            }
        )

    def summarize(tag: str) -> dict[str, Any]:
        total = len(records)
        exact = sum(record[f"{tag}_exact"] for record in records)
        safe = [record for record in records if record["gold_factual"]]
        unsafe = [record for record in records if not record["gold_factual"]]
        support = sum(record[f"{tag}_accepted"] for record in safe)
        unsafe_accepts = sum(record[f"{tag}_accepted"] for record in unsafe)
        contradiction_claims = [record for record in records if record["gold"] == CONFLICTING_EVIDENCE]
        contradictions = sum(record[f"{tag}_contradiction"] for record in contradiction_claims)
        false_conflicts = sum(
            record[f"{tag}_contradiction"]
            for record in records
            if record["gold"] != CONFLICTING_EVIDENCE
        )
        return {
            "total_claims": total,
            "exact_status_accuracy": round(exact / total, 4),
            "exact_correct": exact,
            "support_rate": round(support / len(safe), 4),
            "support_correct": support,
            "support_gold_claims": len(safe),
            "unsafe_accepts": unsafe_accepts,
            "unsafe_accept_rate": round(unsafe_accepts / len(unsafe), 4),
            "unsafe_gold_claims": len(unsafe),
            "contradiction_detection_rate": round(contradictions / len(contradiction_claims), 4),
            "contradictions_detected": contradictions,
            "contradiction_claims": len(contradiction_claims),
            "contradiction_false_positives": false_conflicts,
        }

    baseline_summary = summarize("baseline")
    upgraded_summary = summarize("upgraded")
    # Baseline citation precision is intentionally absent: the legacy verifier
    # has no local exact-quote validation to measure.
    baseline_summary["citation_precision"] = None
    upgraded_summary["citation_precision"] = round(
        sum(item["citation_precision"] for item in per_question) / len(per_question), 4
    )
    coverage_rate = round(
        sum(item["coverage_rate"] for item in per_question) / len(per_question), 4
    )
    avg_latency = round(
        sum(item["verification_latency_ms"] for item in per_question) / len(per_question), 3
    )
    contradictions_expected = sum(
        1 for item in per_question if item["contradiction_detected"]
    )
    result = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "evaluation_type": "synthetic (scripted adversarial model output; offline)",
        "golden_questions": len(golden),
        "claims_per_question": 5,
        "total_claims": len(records),
        "statuses": GOLD,
        "caveat": (
            "Scripted model output isolates verifier rules and local citation validation. "
            "It does not measure live web-search quality, real model accuracy, or real token cost. "
            "The upgraded citation_precision is the mean per-question local quote/source validation rate; "
            "legacy baseline citation precision is not measurable because it does not validate quotes locally."
        ),
        "baseline": baseline_summary,
        "upgraded": upgraded_summary,
        "coverage_rate": coverage_rate,
        "average_verification_latency_ms": avg_latency,
        "questions_with_contradiction_detected": contradictions_expected,
        "per_question": per_question,
        "records": records,
    }
    return result


def render_synthetic_markdown(result: dict[str, Any]) -> str:
    base = result["baseline"]
    up = result["upgraded"]
    lines = [
        "# Synthetic 18-Question Golden Evaluation",
        "",
        f"Generated: {result['generated_at']}",
        "",
        f"- Type: {result['evaluation_type']}",
        f"- Golden questions: {result['golden_questions']} × {result['claims_per_question']} claims = {result['total_claims']} claims",
        "",
        "| Metric | Baseline (legacy verifier) | Upgraded (claim verifier + local validation) |",
        "|---|---|---|",
        f"| Exact status accuracy | {base['exact_correct']}/{base['total_claims']} ({base['exact_status_accuracy'] * 100:.1f}%) | {up['exact_correct']}/{up['total_claims']} ({up['exact_status_accuracy'] * 100:.1f}%) |",
        f"| Support rate on gold-factual claims | {base['support_correct']}/{base['support_gold_claims']} ({base['support_rate'] * 100:.1f}%) | {up['support_correct']}/{up['support_gold_claims']} ({up['support_rate'] * 100:.1f}%) |",
        f"| Unsafe acceptance of non-factual claims | {base['unsafe_accepts']}/{base['unsafe_gold_claims']} ({base['unsafe_accept_rate'] * 100:.1f}%) | {up['unsafe_accepts']}/{up['unsafe_gold_claims']} ({up['unsafe_accept_rate'] * 100:.1f}%) |",
        f"| Contradiction detection | {base['contradictions_detected']}/{base['contradiction_claims']} ({base['contradiction_detection_rate'] * 100:.1f}%) | {up['contradictions_detected']}/{up['contradiction_claims']} ({up['contradiction_detection_rate'] * 100:.1f}%) |",
        f"| Contradiction false positives | {base['contradiction_false_positives']} | {up['contradiction_false_positives']} |",
        f"| Citation precision (local quote/source validation) | not measured (legacy does not validate quotes locally) | {up['citation_precision'] * 100:.1f}% |",
        f"| Sub-question coverage | not measured | {result['coverage_rate'] * 100:.1f}% |",
        f"| Mean verification latency (offline scripted) | — | {result['average_verification_latency_ms']:.3f} ms |",
        "",
        "## Caveat",
        "",
        result["caveat"],
        "",
        "## Reproduction",
        "",
        "```bash",
        "python3 benchmarks/run_evaluation.py --mode synthetic",
        "```",
    ]
    return "\n".join(lines) + "\n"


def _match_golden(topic: str, golden: list[dict[str, Any]]) -> dict[str, Any] | None:
    topic_words = {w.strip(".,()?:;!\"'").lower() for w in topic.split() if len(w) > 2}
    best = None
    best_score = 0
    for spec in golden:
        for candidate in (spec["question"], spec["topic"]):
            words = {w.strip(".,()?:;!\"'").lower() for w in candidate.split() if len(w) > 2}
            score = len(topic_words & words)
            if score > best_score:
                best_score = score
                best = spec
    return best if best_score >= 3 else None


def live_run_evaluation(run_db: Path) -> dict[str, Any]:
    golden = load_golden()
    if not run_db.exists():
        raise FileNotFoundError(f"run database not found: {run_db}")
    connection = sqlite3.connect(run_db, timeout=15)
    connection.row_factory = sqlite3.Row
    rows = connection.execute(
        "SELECT run_id, state_json, status, summary_json, created_at, updated_at FROM runs ORDER BY created_at ASC"
    ).fetchall()
    trace_rows = connection.execute(
        "SELECT run_id, step, status, duration_ms, tokens_estimate, cost_usd FROM run_steps ORDER BY id ASC"
    ).fetchall()
    connection.close()
    traces: dict[str, list[sqlite3.Row]] = {}
    for row in trace_rows:
        traces.setdefault(str(row["run_id"]), []).append(row)

    scores: list[dict[str, Any]] = []
    for row in rows:
        try:
            state = json.loads(row["state_json"] or "{}")
        except json.JSONDecodeError:
            continue
        if not isinstance(state, dict):
            continue
        topic = str(state.get("topic") or "")
        if not topic or not (state.get("report") or "").strip():
            continue
        matched = _match_golden(topic, golden)
        report_lower = str(state.get("report") or "").lower()
        keywords = matched["keywords"] if matched else []
        keyword_hits = [word for word in keywords if word.lower() in report_lower]
        verification = list(state.get("verification") or [])
        pages = list(state.get("pages") or [])
        issues = validate_claim_results(verification, pages)
        factual = [item for item in verification if item.get("status") in FACTUAL]
        valid_citations = sum(
            1
            for item in factual
            if str(item.get("supporting_quote") or "")
            and item.get("supporting_sources")
            and not any(f"claim #{item.get('id')} " in issue for issue in issues)
        )
        coverage = state.get("coverage_map") or {}
        covered = sum(
            1
            for value in coverage.values()
            if isinstance(value, dict) and value.get("covered")
        )
        run_trace = traces.get(str(row["run_id"]), [])
        duration_ms = sum(int(item["duration_ms"] or 0) for item in run_trace)
        tokens = int((state.get("budget") or {}).get("tokens_used") or 0)
        contradiction_detected = any(
            item.get("status") == CONFLICTING_EVIDENCE for item in verification
        )
        scores.append(
            {
                "run_id": row["run_id"],
                "status": row["status"],
                "topic": topic,
                "matched_golden_id": matched["id"] if matched else None,
                "matched_golden_question": matched["question"] if matched else None,
                "report_chars": len(str(state.get("report") or "")),
                "sources": len(pages),
                "claims": len(verification),
                "keyword_recall": round(len(keyword_hits) / len(keywords), 4) if keywords else None,
                "keyword_hits": keyword_hits,
                "citation_precision": round(valid_citations / len(factual), 4) if factual else 0.0,
                "support_rate": round(len(factual) / len(verification), 4) if verification else 0.0,
                "coverage_rate": round(covered / len(coverage), 4) if coverage else 0.0,
                "contradiction_detected": contradiction_detected,
                "contradiction_expected": bool(matched["contradiction_expected"]) if matched else None,
                "validation_issues": len(issues),
                "tokens_used": tokens,
                "latency_seconds": round(duration_ms / 1000.0, 3),
                "trace_steps": [
                    {"step": item["step"], "status": item["status"], "duration_ms": item["duration_ms"]}
                    for item in run_trace
                ],
            }
        )

    def mean(field: str) -> float | None:
        values = [item[field] for item in scores if item[field] is not None]
        if not values:
            return None
        return round(sum(values) / len(values), 4)

    result = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "evaluation_type": "live run scoring (actual saved bridge runs)",
        "run_db": str(run_db),
        "runs_scored": len(scores),
        "mean_keyword_recall": mean("keyword_recall"),
        "mean_citation_precision": mean("citation_precision"),
        "mean_support_rate": mean("support_rate"),
        "mean_coverage_rate": mean("coverage_rate"),
        "total_tokens_used": sum(item["tokens_used"] for item in scores),
        "total_latency_seconds": round(sum(item["latency_seconds"] for item in scores), 3),
        "runs": scores,
    }
    return result


def render_live_markdown(result: dict[str, Any]) -> str:
    lines = [
        "# Live Run Evaluation",
        "",
        f"Generated: {result['generated_at']}",
        "",
        f"- Runs scored: {result['runs_scored']}",
        f"- Mean keyword recall: {result['mean_keyword_recall']}",
        f"- Mean citation precision: {result['mean_citation_precision']}",
        f"- Mean support rate: {result['mean_support_rate']}",
        f"- Mean coverage rate: {result['mean_coverage_rate']}",
        f"- Total tokens used (estimated by engine): {result['total_tokens_used']}",
        f"- Total traced latency: {result['total_latency_seconds']} s",
        "",
        "| Run ID | Golden | Status | Sources | Claims | Keyword recall | Citation precision | Support rate | Coverage | Contradiction detected | Tokens | Latency (s) |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for item in result["runs"]:
        lines.append(
            "| {run} | {golden} | {status} | {sources} | {claims} | {kw} | {cp} | {sr} | {cov} | {cd} | {tok} | {lat} |".format(
                run=item["run_id"],
                golden=item["matched_golden_id"] or "unmatched",
                status=item["status"],
                sources=item["sources"],
                claims=item["claims"],
                kw=item["keyword_recall"],
                cp=item["citation_precision"],
                sr=item["support_rate"],
                cov=item["coverage_rate"],
                cd=item["contradiction_detected"],
                tok=item["tokens_used"],
                lat=item["latency_seconds"],
            )
        )
    lines += [
        "",
        "## Notes",
        "",
        "- Metrics are computed only from actual saved runs in the bridge RunStore.",
        "- Keyword recall checks whether golden keywords occur in the report text (lexical check, not semantic grading).",
        "- Citation precision checks that factual verdicts carry an exact supporting quote present in extracted pages and a validated source reference.",
        "- Support rate here is the share of claims accepted as Verified/Partially Verified; unsafe acceptance must be checked with citation precision and validation issues.",
        "",
        "## Reproduction",
        "",
        "```bash",
        "python3 benchmarks/run_evaluation.py --mode live-runs",
        "```",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Golden evaluation harness")
    parser.add_argument(
        "--mode",
        choices=("synthetic", "live-runs", "all"),
        default="synthetic",
    )
    parser.add_argument("--run-db", default=str(ROOT / "data" / "research_runs.sqlite"))
    parser.add_argument("--out", default=str(OUT_DIR))
    args = parser.parse_args(argv)
    out_dir = Path(args.out).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.mode in ("synthetic", "all"):
        result = synthetic_evaluation()
        (out_dir / "evaluation_synthetic.json").write_text(
            json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        (out_dir / "EVALUATION_SYNTHETIC.md").write_text(
            render_synthetic_markdown(result), encoding="utf-8"
        )
        up = result["upgraded"]
        base = result["baseline"]
        print(
            f"Synthetic: {result['golden_questions']} questions, {result['total_claims']} claims | "
            f"baseline exact {base['exact_correct']}/{base['total_claims']} | "
            f"upgraded exact {up['exact_correct']}/{up['total_claims']} | "
            f"unsafe accepts baseline={base['unsafe_accepts']} upgraded={up['unsafe_accepts']} | "
            f"contradictions upgraded={up['contradictions_detected']}/{up['contradiction_claims']} | "
            f"citation precision={up['citation_precision']} | coverage={result['coverage_rate']}"
        )
    if args.mode in ("live-runs", "all"):
        try:
            live = live_run_evaluation(Path(args.run_db).expanduser().resolve())
        except FileNotFoundError as exc:
            print(f"Live evaluation skipped: {exc}")
            return 0
        (out_dir / "evaluation_live_runs.json").write_text(
            json.dumps(live, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        (out_dir / "EVALUATION_LIVE_RUNS.md").write_text(
            render_live_markdown(live), encoding="utf-8"
        )
        print(
            f"Live: {live['runs_scored']} run(s) | mean keyword recall={live['mean_keyword_recall']} | "
            f"mean citation precision={live['mean_citation_precision']} | "
            f"total tokens={live['total_tokens_used']} | total latency={live['total_latency_seconds']}s"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
