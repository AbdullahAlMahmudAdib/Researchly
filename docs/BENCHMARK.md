# Researchly Benchmark and Comparison Report

_Last reviewed: 2026-12-21. Sources were accessed on this date from the
public repositories linked below._

This report explains how Researchly was compared with other AI research
systems, what was measured, and — just as importantly — what was **not**
measured. It combines three different kinds of evidence and never mixes
them into a single ranking:

- **(A) Independently verified in this repository** — numbers reproduced
  by running Researchly's own offline benchmark (Section 2).
- **(B) Developer-published benchmarks** — numbers published by other
  projects about their own systems (Section 4). These use different
  datasets and metrics and are **not** directly comparable to Researchly.
- **(C) Feature audit** — qualitative comparison from public documentation
  (Section 3). Presence of a feature is marked, not quality-scored.

Researchly has **not** been entered into Deep Research Bench, and no
comparable live-model accuracy score is claimed for it. Product
capabilities are never compared against raw LLM accuracy scores.

## 1. Systems evaluated

| System | What it is | Public source |
| --- | --- | --- |
| **Researchly** (this project) | Local-first autonomous research CLI + MCP server with claim-level verification | This repository |
| **STORM / Co-STORM** (Stanford OVAL) | LLM system that researches a topic and writes Wikipedia-like articles with citations; Co-STORM adds human-in-the-loop collaborative discourse | https://github.com/stanford-oval/storm |
| **GPT Researcher** | Open deep-research agent: planner/execution agents, cited reports, multi-agent and recursive deep-research modes, MCP client support | https://github.com/assafelovic/gpt-researcher |
| **Open Deep Research** (LangChain) | Configurable LangGraph deep-research agent across many model providers, search tools and MCP servers; entered in Deep Research Bench | https://github.com/langchain-ai/open_deep_research |

## 2. (A) Verified internal benchmark — claim verification

Researchly's distinguishing mechanism is **claim-level verification**:
every extracted claim receives a status (Verified, Partially Verified,
Conflicting Evidence, Unsupported, Outdated) grounded in extracted
evidence. This benchmark measures that logic deterministically.

- **Dataset:** 12 questions, 60 claims (gold statuses fixed in
  `benchmarks/run_benchmark.py`), including a subset of 36 deliberately
  unsupported/unsafe claims.
- **Model:** a scripted adversarial model implemented in the benchmark —
  no live LLM, no network. This isolates verification-logic quality from
  LLM quality on purpose.
- **Metrics:**
  - *Exact status accuracy* = claims whose predicted status equals the
    gold status, divided by 60.
  - *Unsafe accepts* = unsupported claims the system incorrectly accepts
    as supported (of the 36 unsafe claims).
- **Conditions:** fully offline, deterministic; rerun anytime with
  `python3 benchmarks/run_benchmark.py`.
- **Verified result (reproduced 2026-12-21):**

| Engine version | Exact accuracy | Unsafe accepts |
| --- | --- | --- |
| Pre-upgrade baseline | 24/60 (40.0%) | 24 |
| Current engine | **60/60 (100%)** | **0** |

This compares Researchly against its own earlier baseline under identical
scripted conditions. It does **not** measure live-model research quality
and must not be read as a competitor comparison.

## 3. (C) Feature comparison (from public documentation)

`✓` documented · `◐` partial or different mechanism · `—` not documented
in the project's public README/docs at review date. This is a feature
presence audit, not a quality ranking.

| Dimension | Researchly | STORM | GPT Researcher | Open Deep Research |
| --- | --- | --- | --- | --- |
| Evidence extraction + source traceability | ✓ evidence items tied to claims, cited report | ✓ references collected for article | ✓ source-tracked summaries | ✓ search results summarized into report |
| Claim-level verification verdicts | ✓ per-claim status enum + critic | — (citations, no per-claim verdict) | — (context filtering, no claim verdicts) | — |
| Multi-step orchestration | ✓ planner → bounded loop → verify → critic | ✓ pre-writing + writing; Co-STORM discourse | ✓ planner/executor; recursive deep research | ✓ LangGraph supervisor workflow |
| LLM provider flexibility | ✓ 5 adapters, BYOK, local Ollama | ✓ via LiteLLM (many providers) | ✓ many providers / OpenAI-compatible | ✓ via `init_chat_model` (many providers) |
| MCP integration | ✓ Researchly **is** an MCP server (6 tools) + harness registration | — | ◐ MCP-client retrievers + separate MCP server repo | ◐ MCP-client tools/servers |
| Research history + reproducibility | ✓ local SQLite run store + memory, `run_id` | ◐ run outputs as files | ◐ memory/context; optional LangSmith | ◐ LangSmith experiments |
| Exports | ✓ Markdown, PDF, BibTeX, RIS | ◐ article text output | ✓ PDF, Word, Markdown | ◐ report text |
| Local-first / user data control | ✓ local SQLite, own keys, stdlib core | ✓ pip package, own API keys | ◐ self-hostable; external search APIs | ◐ self-hostable LangGraph app |

Reading guide: STORM is strongest as a cited-article writer, GPT
Researcher and Open Deep Research as general deep-research agents.
Researchly's verified niche is the combination of per-claim verification,
an MCP-server product surface other harnesses can call, and fully local
state — not raw report-generation accuracy, which depends on the model
the user configures.

## 4. (B) Published third-party benchmarks (context only)

These are the projects' own published numbers. Datasets and metrics
differ from Section 2, so no cross-project percentage comparison is made.

- **Open Deep Research** publishes [Deep Research Bench](https://github.com/Ayanami0730/deep_research_bench)
  results (100 PhD-level tasks; LLM-as-judge RACE score): e.g. default
  configuration 0.4309 and the leaderboard submission 0.4344, with a
  GPT-5 configuration at 0.4943 (see their README results table). These
  scores depend heavily on the chosen LLM configuration.
- **GPT Researcher** publishes a context-filtering evaluation (28
  research tasks, replayed sources): relevant-passage retention 73% for
  its Jev filter vs 46% for embeddings at similar cost (see their README
  “Smart Context Filtering” section). This measures passage filtering,
  not end-to-end research quality.
- **STORM** publishes research datasets and paper evaluations (FreshWiki,
  WildSeek; see https://github.com/stanford-oval/storm), rather than a
  single comparable leaderboard score.

## 5. Verified Researchly capabilities

- 309 automated tests pass (`python3 -m unittest discover -s tests`);
  Ruff clean.
- MCP STDIO server verified with OpenCode and the official MCP Python
  SDK client (protocol negotiation, tool listing/invocation, error
  handling); OpenCode and Claude Code harness registration verified
  against temporary/fake configs.
- Live provider validation verified once against a local 9Router route;
  the free route can rate-limit (HTTP 429), and paid-provider live
  probing was not run — report quality is provider-dependent.
- Windows/macOS execution is implemented in path handling but was not
  run during verification; Linux is the verified platform.

## 6. Reproduce

```bash
pipx install researchly        # or: venv + pip install researchly
researchly doctor
python3 benchmarks/run_benchmark.py   # Section 2 numbers (offline)
```
