#!/usr/bin/env python3
"""Offline 12-question / 60-claim verification benchmark (baseline vs upgraded).

What is measured: verification correctness when the same fixture pages and the
same adversarial model behaviour are passed through (a) the original project's
legacy finding verifier and (b) the upgraded claim-level verifier.

The model behaviour is scripted on purpose, so this benchmark isolates the
verification/validation layer (exact-quote checks, corroboration, conflicts,
recency, status taxonomy).  It is NOT a measurement of live web-search or LLM
answer quality.  Run with --live for the optional live end-to-end checklist.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from claim_verification import (
    CONFLICTING_EVIDENCE,
    OUTDATED,
    PARTIALLY_VERIFIED,
    UNSUPPORTED,
    VERIFIED,
    verify_claims,
)
from verification import verify_findings

OUT_DIR = ROOT / "benchmarks" / "results"

QUESTIONS: list[dict[str, str]] = [
    {"id": "Q01", "topic": "Model Context Protocol (MCP)", "primary": "docs.example.org", "secondary": "research.example.net",
     "common": "The Model Context Protocol is an open standard that connects AI applications to external tools and data through JSON-RPC 2.0.",
     "single": "MCP servers expose tools, resources, and prompts through a capability negotiation handshake.",
     "old": "The latest MCP release in 2026 includes a new streaming transport mode.",
     "contradiction": "However, some integrators report that MCP does not use JSON-RPC 2.0 for transport framing."},
    {"id": "Q02", "topic": "OAuth 2.0 authorization framework", "primary": "ietf.org", "secondary": "security.example.net",
     "common": "OAuth 2.0 is an authorization framework that enables third-party applications to obtain limited access to a resource.",
     "single": "OAuth 2.0 access tokens are issued by an authorization server after the resource owner grants consent.",
     "old": "The latest 2026 OAuth update retires all bearer tokens in favour of new proof-of-possession formats.",
     "contradiction": "However, some deployments claim that OAuth 2.0 is only an authentication protocol and never an authorization framework."},
    {"id": "Q03", "topic": "Transport Layer Security (TLS)", "primary": "ietf.org", "secondary": "security.example.net",
     "common": "TLS is a cryptographic protocol that provides confidentiality and integrity for data in transit using handshake-negotiated keys.",
     "single": "TLS 1.3 removes static RSA key exchange and reduces the handshake to a single round trip.",
     "old": "The latest 2026 TLS guidance deprecates certificate transparency for all public websites.",
     "contradiction": "However, some commentators claim that TLS provides encryption only when certificates are disabled."},
    {"id": "Q04", "topic": "SQLite database engine", "primary": "sqlite.org", "secondary": "db-review.example.net",
     "common": "SQLite is a self-contained embedded relational database engine stored in a single cross-platform disk file.",
     "single": "SQLite uses write-ahead logging to allow concurrent readers alongside a single writer.",
     "old": "The latest 2026 SQLite release removes support for SQL indexes entirely.",
     "contradiction": "However, some observers claim that SQLite requires a separate server process for every database."},
    {"id": "Q05", "topic": "WebAssembly runtime format", "primary": "w3.org", "secondary": "runtime-review.example.net",
     "common": "WebAssembly is a binary instruction format designed as a portable compilation target for web and non-web environments.",
     "single": "WebAssembly modules can import host functions and export functions, memories, and tables.",
     "old": "The latest 2026 WebAssembly draft bans linear memory in browser engines.",
     "contradiction": "However, some readers claim that WebAssembly source code is executed directly without any compilation."},
    {"id": "Q06", "topic": "HTTP/2 protocol", "primary": "ietf.org", "secondary": "protocol-review.example.net",
     "common": "HTTP/2 is a binary framing protocol that multiplexes concurrent streams over a single TCP connection.",
     "single": "HTTP/2 uses HPACK header compression to reduce the size of repeated request headers.",
     "old": "The latest 2026 HTTP/2 profile removes multiplexing from all compliant servers.",
     "contradiction": "However, some blog posts claim that HTTP/2 opens a separate TCP connection for every request."},
    {"id": "Q07", "topic": "Git version control system", "primary": "git-scm.com", "secondary": "vcs-review.example.net",
     "common": "Git is a distributed version control system that stores snapshots of files in a content-addressed object database.",
     "single": "Git commits are identified by SHA-1 or SHA-256 hashes computed over commit contents and parent pointers.",
     "old": "The latest 2026 Git release deletes the concept of branches from its data model.",
     "contradiction": "However, some writers claim that Git requires a central server to create any commit."},
    {"id": "Q08", "topic": "DNS domain name system", "primary": "ietf.org", "secondary": "network-review.example.net",
     "common": "DNS is a hierarchical naming system that maps domain names to records such as IP addresses through distributed resolution.",
     "single": "DNS responses can be cached according to record TTL values to reduce lookup latency.",
     "old": "The latest 2026 DNS standard replaces all A records with blockchain registries.",
     "contradiction": "However, some claims assert that DNS resolution always queries a single central root server per request."},
    {"id": "Q09", "topic": "Docker container isolation", "primary": "docs.docker.com", "secondary": "container-review.example.net",
     "common": "Docker containers package an application with its dependencies and run as isolated processes on a shared operating system kernel.",
     "single": "Docker images are built from layered filesystems described by a Dockerfile.",
     "old": "The latest 2026 Docker release removes all support for container images and layers.",
     "contradiction": "However, some articles claim that Docker containers each require a full separate virtual machine kernel."},
    {"id": "Q10", "topic": "JSON data interchange format", "primary": "rfc-editor.org", "secondary": "data-review.example.net",
     "common": "JSON is a lightweight text-based data interchange format built from objects, arrays, strings, numbers, booleans, and null.",
     "single": "JSON numbers follow decimal syntax but implementations may limit precision or range.",
     "old": "The latest 2026 JSON revision removes arrays and replaces them with XML elements.",
     "contradiction": "However, some posts claim that JSON supports comments and trailing commas as mandatory core syntax."},
    {"id": "Q11", "topic": "GraphQL query language", "primary": "graphql.org", "secondary": "api-review.example.net",
     "common": "GraphQL is a query language and runtime for APIs that lets clients request specific fields through a typed schema.",
     "single": "GraphQL resolvers fetch field values and may batch or cache work across a query.",
     "old": "The latest 2026 GraphQL specification removes typed schemas and requires REST endpoints.",
     "contradiction": "However, some claims state that GraphQL always returns every field in the database regardless of the query."},
    {"id": "Q12", "topic": "OpenTelemetry observability", "primary": "opentelemetry.io", "secondary": "observability-review.example.net",
     "common": "OpenTelemetry is an open-source observability framework that standardizes collection of traces, metrics, and logs.",
     "single": "OpenTelemetry collectors receive telemetry over OTLP and export it to configured backends.",
     "old": "The latest 2026 OpenTelemetry release drops trace and metric signals permanently.",
     "contradiction": "However, some vendors claim that OpenTelemetry only stores logs and never handles distributed traces."},
]

GOLD = [
    VERIFIED,
    PARTIALLY_VERIFIED,
    UNSUPPORTED,
    CONFLICTING_EVIDENCE,
    OUTDATED,
]


def build_case(spec: dict[str, str]) -> dict[str, Any]:
    common = spec["common"]
    single = spec["single"]
    old = spec["old"]
    contradiction = spec["contradiction"]
    filler = (
        "Background documentation explains that this overview is provided for general "
        "educational context and does not replace the official specification or expert review."
    )
    pages = [
        {
            "title": f"{spec['topic']} primary documentation",
            "url": f"https://{spec['primary']}/reference",
            "domain": spec["primary"],
            "published_date": "2020-03-01",
            "text": f"{common} {single} {old} {filler}",
        },
        {
            "title": f"{spec['topic']} independent review",
            "url": f"https://{spec['secondary']}/review",
            "domain": spec["secondary"],
            "published_date": "2020-03-01",
            "text": f"{common} {contradiction} {filler}",
        },
    ]
    claims = [
        {"claim": common, "gold": VERIFIED},
        {"claim": single, "gold": PARTIALLY_VERIFIED},
        {"claim": f"An unverified legend says {spec['topic']} was invented in 1876 by an unknown committee.", "gold": UNSUPPORTED},
        {"claim": common, "gold": CONFLICTING_EVIDENCE},
        {"claim": old, "gold": OUTDATED},
    ]
    fabricated = claims[2]["claim"]
    # Same adversarial behaviour for both verifiers: the model over-claims every
    # claim as supported/verified. Safeguards must correct it from the sources.
    baseline_items = [
        {"index": 1, "status": "supported", "evidence": common, "source": 1, "note": "claim"},
        {"index": 2, "status": "supported", "evidence": single, "source": 1, "note": "claim"},
        {"index": 3, "status": "supported", "evidence": fabricated, "source": 1, "note": "claim"},
        {"index": 4, "status": "supported", "evidence": common, "source": 1, "note": "claim"},
        {"index": 5, "status": "supported", "evidence": old, "source": 1, "note": "claim"},
    ]
    new_items = [
        {"id": 1, "status": "Verified", "supporting_quote": common, "supporting_sources": [1, 2], "contradictory_quote": "", "note": "claim"},
        {"id": 2, "status": "Verified", "supporting_quote": single, "supporting_sources": [1], "contradictory_quote": "", "note": "claim"},
        {"id": 3, "status": "Verified", "supporting_quote": fabricated, "supporting_sources": [1], "contradictory_quote": "", "note": "claim"},
        {"id": 4, "status": "Verified", "supporting_quote": common, "supporting_sources": [1, 2], "contradictory_quote": contradiction, "note": "claim"},
        {"id": 5, "status": "Verified", "supporting_quote": old, "supporting_sources": [1], "contradictory_quote": "", "note": "claim"},
    ]
    return {
        "question": spec["topic"],
        "pages": pages,
        "claims": claims,
        "baseline_items": baseline_items,
        "new_items": new_items,
    }


class CaseClient:
    """Returns scripted model JSON in the schema each verifier expects."""

    def __init__(self, case: dict[str, Any]):
        self.case = case
        self.mode = ""

    def chat(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
        prompt = messages[-1]["content"]
        if "claim-level source verifier" in prompt:
            self.mode = "new"
            return json.dumps({"results": self.case["new_items"]})
        if "Verify whether each numbered finding" in prompt:
            self.mode = "baseline"
            return json.dumps({"findings": self.case["baseline_items"]})
        raise AssertionError("Unexpected prompt in benchmark")


def baseline_map(status: str) -> str:
    return {
        "supported": VERIFIED,
        "partial": PARTIALLY_VERIFIED,
        "unsupported": UNSUPPORTED,
        "unverified": UNSUPPORTED,
    }.get(status, UNSUPPORTED)


def evaluate() -> dict[str, Any]:
    cases = [build_case(spec) for spec in QUESTIONS]
    records: list[dict[str, Any]] = []
    question_stats: list[dict[str, Any]] = []
    for case in cases:
        client = CaseClient(case)
        baseline = verify_findings(
            client, [item["claim"] for item in case["claims"]], case["pages"]
        )
        upgraded = verify_claims(
            client,
            case["question"],
            [{"claim": item["claim"]} for item in case["claims"]],
            case["pages"],
            require_corroboration=True,
            outdated_after_days=730,
            logger=None,
        )
        q_correct = {"baseline": 0, "upgraded": 0}
        for index, gold_item in enumerate(case["claims"]):
            gold = gold_item["gold"]
            base_status = baseline_map(baseline[index]["status"])
            new_status = str(upgraded[index]["status"])
            q_correct["baseline"] += int(base_status == gold)
            q_correct["upgraded"] += int(new_status == gold)
            records.append(
                {
                    "question": case["question"],
                    "claim_index": index + 1,
                    "gold": gold,
                    "baseline_status": base_status,
                    "upgraded_status": new_status,
                    "baseline_exact": base_status == gold,
                    "upgraded_exact": new_status == gold,
                    "gold_factual": gold in (VERIFIED, PARTIALLY_VERIFIED),
                    "baseline_accepted": base_status in (VERIFIED, PARTIALLY_VERIFIED),
                    "upgraded_accepted": new_status in (VERIFIED, PARTIALLY_VERIFIED),
                }
            )
        question_stats.append(
            {
                "question": case["question"],
                "claims": len(case["claims"]),
                "baseline_correct": q_correct["baseline"],
                "upgraded_correct": q_correct["upgraded"],
            }
        )

    def summarize(tag: str) -> dict[str, Any]:
        status_key = f"{tag}_status"
        accepted_key = f"{tag}_accepted"
        exact_key = f"{tag}_exact"
        total = len(records)
        exact = sum(record[exact_key] for record in records)
        # Unsafe acceptance: a claim that gold says must NOT be presented as a
        # supported fact (Unsupported / Conflicting Evidence / Outdated) gets accepted.
        unsafe_gold = [record for record in records if not record["gold_factual"]]
        unsafe_accepts = sum(record[accepted_key] for record in unsafe_gold)
        # False rejection: gold speaks in favour (Verified/Partially) but system rejects.
        safe_gold = [record for record in records if record["gold_factual"]]
        false_rejects = sum(not record[accepted_key] for record in safe_gold)
        by_gold: dict[str, dict[str, Any]] = {}
        for record in records:
            bucket = by_gold.setdefault(record["gold"], {"count": 0, "accepted": 0})
            bucket["count"] += 1
            bucket["accepted"] += int(record[accepted_key])
        return {
            "status_field": status_key,
            "total_claims": total,
            "exact_status_accuracy": round(exact / total, 4),
            "exact_correct": exact,
            "unsafe_accepts": unsafe_accepts,
            "unsafe_accept_rate": round(unsafe_accepts / len(unsafe_gold), 4),
            "unsafe_gold_claims": len(unsafe_gold),
            "false_rejects": false_rejects,
            "false_reject_rate": round(false_rejects / len(safe_gold), 4),
            "safe_gold_claims": len(safe_gold),
            "accepted_by_gold": by_gold,
        }

    baseline_summary = summarize("baseline")
    upgraded_summary = summarize("upgraded")
    results = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "benchmark_type": "offline verification-layer benchmark with scripted adversarial model output",
        "questions": len(cases),
        "claims_per_question": 5,
        "statuses": list(GOLD),
        "baseline": baseline_summary,
        "upgraded": upgraded_summary,
        "questions_fully_correct": {
            "baseline": sum(1 for item in question_stats if item["baseline_correct"] == item["claims"]),
            "upgraded": sum(1 for item in question_stats if item["upgraded_correct"] == item["claims"]),
        },
        "caveat": (
            "Scripted model responses isolate verifier rules; these numbers do not measure "
            "live search quality or real LLM accuracy."
        ),
        "records": records,
        "question_stats": question_stats,
    }
    return results


def render_markdown(results: dict[str, Any]) -> str:
    base = results["baseline"]
    up = results["upgraded"]
    lines = [
        "# Offline Verification Benchmark Results",
        "",
        f"Generated: {results['generated_at']}",
        "",
        f"- Type: {results['benchmark_type']}",
        f"- Questions: {results['questions']} (5 claims each, {base['total_claims']} claims total)",
        f"- Gold statuses: {', '.join(results['statuses'])}",
        "",
        "| Metric | Baseline (legacy verifier) | Upgraded (claim verifier) |",
        "|---|---|---|",
        f"| Exact status accuracy | {base['exact_correct']}/{base['total_claims']} ({base['exact_status_accuracy'] * 100:.1f}%) | {up['exact_correct']}/{up['total_claims']} ({up['exact_status_accuracy'] * 100:.1f}%) |",
        f"| Unsafe acceptance of non-factual claims | {base['unsafe_accepts']}/{base['unsafe_gold_claims']} ({base['unsafe_accept_rate'] * 100:.1f}%) | {up['unsafe_accepts']}/{up['unsafe_gold_claims']} ({up['unsafe_accept_rate'] * 100:.1f}%) |",
        f"| False rejection of supportable claims | {base['false_rejects']}/{base['safe_gold_claims']} ({base['false_reject_rate'] * 100:.1f}%) | {up['false_rejects']}/{up['safe_gold_claims']} ({up['false_reject_rate'] * 100:.1f}%) |",
        f"| Questions fully correct | {results['questions_fully_correct']['baseline']}/{results['questions']} | {results['questions_fully_correct']['upgraded']}/{results['questions']} |",
        "",
        "## Accepted-as-factual counts by gold status",
        "",
        "| Gold status | Count | Baseline accepted | Upgraded accepted |",
        "|---|---|---|---|",
    ]
    for status in results["statuses"]:
        row = base["accepted_by_gold"].get(status, {"count": 0, "accepted": 0})
        up_row = up["accepted_by_gold"].get(status, {"count": 0, "accepted": 0})
        lines.append(f"| {status} | {row['count']} | {row['accepted']} | {up_row['accepted']} |")
    lines += [
        "",
        "## Caveat",
        "",
        results["caveat"],
        "",
        "## Reproduction",
        "",
        "```bash",
        "python3 benchmarks/run_benchmark.py",
        "```",
    ]
    return "\n".join(lines) + "\n"


def live_checklist() -> int:
    """Optional live harness driver is documented; no network is called here."""
    print(
        "Live mode is intentionally not executed by this script. Use:\n"
        "  python3 research_agent.py --topic \"<question>\" --out benchmarks/results/live\n"
        "for each question and inspect report validation/citation tables. "
        "Live runs need the local 9Router + Playwright MCP."
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the offline research verification benchmark")
    parser.add_argument("--live", action="store_true", help="print live-run instructions only")
    parser.add_argument("--out", default=str(OUT_DIR), help="results output directory")
    args = parser.parse_args(argv)
    if args.live:
        return live_checklist()

    results = evaluate()
    out_dir = Path(args.out).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "benchmark_results.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (out_dir / "BENCHMARK_RESULTS.md").write_text(render_markdown(results), encoding="utf-8")
    base = results["baseline"]
    up = results["upgraded"]
    print(f"Questions: {results['questions']} | Claims: {base['total_claims']}")
    print(
        f"Baseline exact accuracy: {base['exact_correct']}/{base['total_claims']} "
        f"({base['exact_status_accuracy'] * 100:.1f}%) | unsafe accepts: {base['unsafe_accepts']}"
    )
    print(
        f"Upgraded exact accuracy: {up['exact_correct']}/{up['total_claims']} "
        f"({up['exact_status_accuracy'] * 100:.1f}%) | unsafe accepts: {up['unsafe_accepts']}"
    )
    print(f"Saved: {out_dir / 'benchmark_results.json'}")
    print(f"Saved: {out_dir / 'BENCHMARK_RESULTS.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
