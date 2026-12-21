# Changelog

All notable changes to Researchly are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## 2.0.1 — Unreleased (release preparation)

- Licensing: shipped under the MIT License with SPDX `MIT` package metadata
  (`LICENSE` file added); the previously published 2.0.0 PyPI artifacts retain
  their original metadata until this release is published.
- Installation guidance: pipx is now the recommended installation method,
  with venv as the alternative and an explanation of the Ubuntu/Debian
  PEP 668 `externally-managed-environment` error and safe solutions.
- Provider documentation: 9Router model examples made generic (configure any
  model your instance offers); no specific model is recommended.
- Benchmark documentation: added `docs/BENCHMARK.md` describing the offline
  verification benchmark methodology and a feature comparison against
  STORM, GPT Researcher, and Open Deep Research.
- CI: added GitHub Actions workflow (lint, unit tests across Python
  3.11–3.14, build + twine check + MIT metadata verification).
- Documentation fixes: removed a broken sample-report link and corrected
  legacy clone-path examples.

No engine functionality changed in this release; it is a
licensing/documentation/CI patch release on top of 2.0.0.

## 2.0.0

- First PyPI release: autonomous evidence-aware research engine with the
  `researchly` CLI (`setup`, `ask`, `mcp`, `doctor`, `config`, `integrate`),
  local STDIO MCP server, provider adapters (9Router, OpenAI-compatible,
  Anthropic, Gemini, Ollama), and OpenCode / Claude Code harness integration.
  Published 2026-12-21.
